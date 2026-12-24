"""Đối tượng này của lớp nào? — giao diện.

Muốn: chuột chỉ / nhấp vào dữ liệu nào cũng biết của lớp nào (ghi ở góc dưới), chọn đối tượng nào thì lớp đó tự sáng
trong bảng Lớp; biết đang chọn ở lớp nào, đang chỉ vào lớp nào.

1. Ô trên thanh trạng thái — đúng chỗ trống bạn khoanh, ngay sau ô thông báo của QGIS, trước Tọa độ:
   “Chỉ vào: lô 12a — lớp Lô rừng 2026 (+2 lớp dưới)” · “Đang chọn 3 — lớp Điểm BAP”.
   Rê chuột dừng trên bản đồ là cập nhật (lớp đọc từ máy); nhấp bằng bất kỳ công cụ nào cũng cập nhật. Nhấp vào ô: lớp
   đó sáng trong bảng Lớp (mở nhóm, cuộn tới) và đối tượng nháy trên bản đồ. Chuột phải ô: bật / tắt từng phần.
2. Chọn đối tượng ở bất kỳ lớp nào → lớp đó tự sáng trong bảng Lớp (bảng thuộc tính, Select by expression, plugin khác…).
   Không giành lớp hiện hành khỏi lớp đang sửa (đang vẽ, sửa đỉnh trên lớp khác vẫn yên).
3. Công cụ “Chọn ở mọi lớp (như MapInfo)”: nhấp chọn đối tượng lớp vẽ trên cùng tại điểm nhấp, bỏ chọn ở lớp khác, lớp
   sáng trong bảng Lớp, đối tượng nháy. Nhấp lại đúng chỗ: chọn đối tượng lớp bên dưới (vòng qua các lớp). Shift + nhấp:
   thêm / bớt. Kéo khung: chọn ở mọi lớp đang hiện. Esc hoặc nhấp chỗ trống: bỏ chọn ở các lớp đang hiện.
Không đọc, không ghi dữ liệu cá nhân: mô tả bỏ qua trường họ tên, CCCD, SĐT (core/layer_pick.describe).
"""
from __future__ import annotations

import time
from functools import partial

from qgis.core import QgsProject, QgsRectangle, QgsVectorLayer
from qgis.gui import QgsMapTool, QgsRubberBand
from qgis.PyQt.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QCursor, QFontMetrics
from qgis.PyQt.QtWidgets import QApplication, QBoxLayout, QFrame, QHBoxLayout, QLineEdit, QStatusBar, QWidget

from .. import settings as S
from ..core import layer_pick as LP
from ..core import safe as K
from ..core.log import note as _log_note
from ..i18n.qtx import QLabel as _td_QLabel, QMenu as _td_QMenu

OBJ = "TinDongLayerPointer"
HOVER_MS = 150            # rê chuột dừng ngần này mới hỏi
HOVER_BUDGET_MS = 35.0
CLICK_BUDGET_MS = 150.0   # nhấp bằng công cụ bất kỳ (chỉ lớp đọc từ máy)
PICK_BUDGET_MS = 1500.0   # công cụ Chọn ở mọi lớp (mọi lớp, kể cả lớp mạng)
LABEL_MAX_PX = 360          # ô “Chỉ vào …” rộng tối đa; ô “Đang chọn …” tối đa SEL_MAX_PX
SEL_MAX_PX = 280
LABEL_MIN_PX = 70           # thanh trạng thái chật: ô co lại (chữ cắt “…”), không đẩy mất ô thông báo của QGIS
FLASH_MAX = 200


def _en() -> bool:
    try:
        from .. import i18n as I18N

        return I18N.ui_lang() == "en"
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.layer_pick:_en", _td_e)
        return False


def _t(vi: str, en: str) -> str:
    return en if _en() else vi


# ---------------------------------------------------------------- sáng lớp trong bảng Lớp
def reveal(iface, layer) -> bool:
    """Sáng lớp trong bảng Lớp: mở các nhóm chứa lớp, đặt làm lớp hiện hành, cuộn tới. Trả True nếu làm được."""
    if iface is None or layer is None:
        return False
    try:
        node = QgsProject.instance().layerTreeRoot().findLayer(layer.id())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.layer_pick:reveal/find", _td_e)
        node = None
    if node is None:
        return False
    p = node.parent()
    while p is not None:
        try:
            if hasattr(p, "setExpanded") and not p.isExpanded():
                p.setExpanded(True)
            p = p.parent()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_pick:reveal/expand", _td_e)
            break
    try:
        iface.setActiveLayer(layer)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.layer_pick:reveal/active", _td_e)
        return False
    try:
        view = iface.layerTreeView()
        idx = view.node2index(node) if hasattr(view, "node2index") else view.layerTreeModel().node2index(node)
        if idx is not None and idx.isValid():
            view.scrollTo(idx)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.layer_pick:reveal/scroll", _td_e)
    return True


def flash(canvas, layer, ids) -> None:
    try:
        ids = [int(i) for i in list(ids)[:FLASH_MAX]]
        if ids:
            canvas.flashFeatureIds(layer, ids)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.layer_pick:flash", _td_e)


def status_message(iface, text: str, ms: int = 8000) -> None:
    """Chữ ở ô thông báo của thanh trạng thái QGIS."""
    try:
        sb = iface.statusBarIface() if hasattr(iface, "statusBarIface") else None
        if sb is None:
            sb = iface.mainWindow().statusBar()
        sb.showMessage(text, ms)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.layer_pick:status_message", _td_e)


def canvas_vector_layers(canvas) -> list:
    try:
        return [x for x in canvas.layers() if isinstance(x, QgsVectorLayer)]
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.layer_pick:canvas_vector_layers", _td_e)
        return []


def clear_visible(canvas, keep=None) -> int:
    """Bỏ chọn ở các lớp vector đang hiện trên bản đồ (trừ lớp keep). Trả số lớp đã bỏ chọn."""
    n = 0
    for lyr in canvas_vector_layers(canvas):
        if lyr is keep:
            continue
        try:
            if lyr.selectedFeatureCount():
                lyr.removeSelection()
                n += 1
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_pick:clear_visible", _td_e)
    return n


def _behavior(name: str):
    from qgis.core import Qgis

    sb = getattr(Qgis, "SelectBehavior", None)
    v = getattr(sb, name, None) if sb is not None else None
    return v if v is not None else getattr(QgsVectorLayer, name)


# ---------------------------------------------------------------- công cụ Chọn ở mọi lớp
class PickTool(QgsMapTool):
    """Chọn đối tượng ở mọi lớp đang hiện (như MapInfo): lớp vẽ trên cùng trước; nhấp lại đúng chỗ → lớp dưới."""

    def __init__(self, canvas, iface, pointer=None):
        super().__init__(canvas)
        self.iface = iface
        self.pointer = pointer
        self._press = None
        self._last = None        # {"keys", "pos", "i", "t"}: lần nhấp trước (để vòng qua các lớp)
        self.rb = None
        self.last_result = None  # (lớp, fid, i, n) — để kiểm thử
        try:
            from qgis.core import QgsApplication

            cur = getattr(getattr(QgsApplication, "Cursor", None), "Select", None)
            self.setCursor(QgsApplication.getThemeCursor(cur) if cur is not None else QCursor(Qt.CursorShape.ArrowCursor))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_pick:PickTool.cursor", _td_e)
            self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))

    # ---- chuột
    def canvasPressEvent(self, e):  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = QPoint(e.pos())

    def canvasMoveEvent(self, e):  # noqa: N802
        if self._press is None or not (e.buttons() & Qt.MouseButton.LeftButton):
            return
        if (e.pos() - self._press).manhattanLength() <= 4:
            return
        try:
            if self.rb is None:
                from qgis.core import QgsWkbTypes

                gt = getattr(getattr(QgsWkbTypes, "GeometryType", None), "PolygonGeometry", None)
                if gt is None:
                    from qgis.core import Qgis

                    gt = Qgis.GeometryType.Polygon
                self.rb = QgsRubberBand(self.canvas(), gt)
                self.rb.setColor(QColor(255, 140, 0, 60))
                self.rb.setStrokeColor(QColor(255, 140, 0, 220))
                self.rb.setWidth(1)
            r = QgsRectangle(self.toMapCoordinates(self._press), e.mapPoint())
            self.rb.setToGeometry(_rect_geom(r), None)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_pick:PickTool.move", _td_e)

    def canvasReleaseEvent(self, e):  # noqa: N802
        if e.button() != Qt.MouseButton.LeftButton:
            return
        press, self._press = self._press, None
        shift = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if press is not None and (e.pos() - press).manhattanLength() > 4:
            rect = QgsRectangle(self.toMapCoordinates(press), e.mapPoint())
            rect.normalize()
            self._clear_rb()
            self.pick_rect(rect, add=shift)
            return
        self.pick_point(e.mapPoint(), e.pos(), shift)

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() == Qt.Key.Key_Escape:
            n = clear_visible(self.canvas())
            self._last = None
            status_message(self.iface, _t(f"Đã bỏ chọn ở {n} lớp đang hiện.", f"Cleared the selection in {n} visible "
                                                                               f"layer(s)."))
            e.accept()
            return
        e.ignore()

    def deactivate(self):
        self._clear_rb()
        self._press = None
        super().deactivate()

    def _clear_rb(self):
        if self.rb is not None:
            try:
                self.canvas().scene().removeItem(self.rb)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.layer_pick:PickTool._clear_rb", _td_e)
            self.rb = None

    # ---- chọn
    def pick_point(self, map_pt, pos=None, shift: bool = False):
        """Nhấp tại map_pt: chọn đối tượng lớp trên cùng; nhấp lại đúng chỗ → lớp dưới. Trả (lớp, fid) hoặc None."""
        canvas = self.canvas()
        pos = QPoint(pos) if pos is not None else canvas.mapFromGlobal(QCursor.pos())
        probe = LP.hits_at(canvas, map_pt, hover=False, budget_ms=PICK_BUDGET_MS)
        if self.pointer is not None:
            self.pointer.show_probe(probe)
        keys = [(h.layer.id(), h.fid) for h in probe.hits]
        now = time.monotonic()
        st = self._last
        i = 0
        if st and keys and st["keys"] == keys and (pos - st["pos"]).manhattanLength() <= 3 and not shift:
            if now - st["t"] < QApplication.doubleClickInterval() / 1000.0:
                return None      # lần nhả thứ hai của nhấp đúp: giữ nguyên
            i = (st["i"] + 1) % len(keys)
        self._last = {"keys": keys, "pos": QPoint(pos), "i": i, "t": now}
        if not probe.hits:
            if not shift:
                n = clear_visible(canvas)
                status_message(self.iface, _t("Không có đối tượng tại điểm nhấp" + (f" — đã bỏ chọn ở {n} lớp." if n
                                                                                    else "."),
                                              "Nothing here" + (f" — cleared the selection in {n} layer(s)." if n
                                                                else ".")))
            self.last_result = None
            return None
        h = probe.hits[i]
        lyr = h.layer
        try:
            if shift:
                if h.fid in set(lyr.selectedFeatureIds()):
                    lyr.deselect(h.fid)
                else:
                    lyr.select(h.fid)
            else:
                clear_visible(canvas, keep=lyr)
                lyr.selectByIds([h.fid], _behavior("SetSelection"))
        except Exception as e:  # noqa: BLE001
            _log_note("ui.layer_pick:pick_point", e)
            return None
        reveal(self.iface, lyr)
        flash(canvas, lyr, [h.fid])
        n = len(probe.hits)
        desc = LP.describe(lyr, h.fid)
        if n > 1:
            tail = _t(f" · lớp {i + 1}/{n} tại điểm này (nhấp lại đúng chỗ: chọn lớp bên dưới)",
                      f" · layer {i + 1}/{n} at this spot (click again: select the layer below)")
        else:
            tail = ""
        status_message(self.iface, _t(f"Chọn: {desc} — lớp {lyr.name()}{tail}", f"Selected: {desc} — layer "
                                                                                f"{lyr.name()}{tail}"))
        self.last_result = (lyr, h.fid, i, n)
        return lyr, h.fid

    def pick_rect(self, rect, add: bool = False) -> list:
        """Kéo khung: chọn ở mọi lớp đang hiện (trong khoảng tỷ lệ). Trả [(lớp, số đối tượng chọn)] theo bảng Lớp."""
        from qgis.core import QgsCoordinateTransform

        canvas = self.canvas()
        dest = canvas.mapSettings().destinationCrs()
        ctx = QgsProject.instance().transformContext()
        layers, _sk = LP.visible_vector_layers(canvas)
        done = set()
        for lyr in layers:
            try:
                r = rect
                if lyr.crs().isValid() and dest.isValid() and lyr.crs() != dest:
                    r = QgsCoordinateTransform(dest, lyr.crs(), ctx).transformBoundingBox(rect)
                lyr.selectByRect(r, _behavior("AddToSelection" if add else "SetSelection"))
                done.add(lyr.id())
            except Exception as e:  # noqa: BLE001
                _log_note("ui.layer_pick:pick_rect", e)
        if not add:
            for lyr in canvas_vector_layers(canvas):
                if lyr.id() not in done and lyr.selectedFeatureCount():
                    lyr.removeSelection()
        summ = LP.selection_summary()
        if summ:
            reveal(self.iface, summ[0][0])
        status_message(self.iface, LP.selection_text(summ) or _t("Không có đối tượng trong khung.", "Nothing inside "
                                                                                                  "the box."))
        self._last = None
        return summ


def _rect_geom(r):
    from qgis.core import QgsGeometry

    return QgsGeometry.fromRect(r)


# ---------------------------------------------------------------- nhãn bấm được trên thanh trạng thái
class _ClickLabel(_td_QLabel):
    """Nhãn bấm được, chữ cắt “…” theo đúng bề rộng đang có (thanh trạng thái co giãn theo cửa sổ QGIS)."""

    def __init__(self, on_left, on_right, parent=None, max_px: int = LABEL_MAX_PX):
        super().__init__(parent)
        self.setTextFormat(Qt.TextFormat.PlainText)     # shows layer names and values: a tag in them must not be drawn
        self._left, self._right = on_left, on_right
        self.max_px = max_px
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.setMinimumWidth(LABEL_MIN_PX)
        from qgis.PyQt.QtWidgets import QSizePolicy

        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.full = ""

    def sizeHint(self):  # noqa: N802
        sh = super().sizeHint()
        fm = QFontMetrics(self.font())
        try:
            w = fm.horizontalAdvance(self.full)
        except AttributeError:
            w = fm.width(self.full)
        sh.setWidth(min(self.max_px, w + 6))
        return sh

    def minimumSizeHint(self):  # noqa: N802
        sh = super().minimumSizeHint()
        sh.setWidth(LABEL_MIN_PX)
        return sh

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self._elide()

    def _elide(self):
        fm = QFontMetrics(self.font())
        w = max(LABEL_MIN_PX, min(self.max_px, self.width() or self.max_px))
        t = fm.elidedText(self.full, Qt.TextElideMode.ElideRight, w)
        if t != self.text():
            self.setText(t)

    def mousePressEvent(self, e):  # noqa: N802
        try:
            if e.button() == Qt.MouseButton.LeftButton and self._left is not None:
                self._left()
            elif e.button() == Qt.MouseButton.RightButton and self._right is not None:
                self._right(e)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_pick:_ClickLabel.mousePressEvent", _td_e)
        e.accept()

    def set_full(self, text: str):
        self.full = text or ""
        fm = QFontMetrics(self.font())
        self.setText(fm.elidedText(self.full, Qt.TextElideMode.ElideRight, self.max_px))
        self.setVisible(bool(self.full))
        self.updateGeometry()
        self._elide()


# ---------------------------------------------------------------- ô “lớp nào?” trên thanh trạng thái
class LayerPointer(QObject):
    """Ô trên thanh trạng thái: lớp dưới con trỏ, lớp đang chọn; tự sáng lớp trong bảng Lớp khi chọn đối tượng."""

    def __init__(self, iface, hub=None):
        super().__init__()
        self.iface = iface
        self.hub = hub
        self.canvas = iface.mapCanvas() if iface is not None else None
        self.w = None
        self.l_ptr = self.l_sel = self.sep = None
        self.host = None
        self.where = ""
        self.running = False
        self.probe = LP.Probe()
        self.slow: set = set()
        self.hooked: dict = {}      # id lớp → (lớp, hàm nhận selectionChanged)
        self._changed: list = []
        self._pt = None
        self._press = None
        self._sel_cycle = 0
        self.reveals = 0            # số lần tự sáng lớp (kiểm thử)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(HOVER_MS)
        self.timer.timeout.connect(self._hover)
        self.sel_timer = QTimer(self)
        self.sel_timer.setSingleShot(True)
        self.sel_timer.setInterval(0)
        self.sel_timer.timeout.connect(self._sel_flush)
        self.warm_timer = QTimer(self)
        self.warm_timer.setSingleShot(True)
        self.warm_timer.setInterval(400)
        self.warm_timer.timeout.connect(self._warm)
        self._warm_layer = None

    # ---------- vòng đời ----------
    def start(self) -> bool:
        if self.running or self.canvas is None:
            return self.running
        self._build()
        if not self._insert():
            self._drop_widget()
            return False
        self.canvas.xyCoordinates.connect(self._moved)
        self.canvas.viewport().installEventFilter(self)
        proj = QgsProject.instance()
        proj.layersAdded.connect(self._layers_added)
        proj.layersWillBeRemoved.connect(self._layers_removed)
        self._layers_added(list(proj.mapLayers().values()))
        self.running = True
        self.refresh_selection()
        return True

    def stop(self):
        if not self.running:
            self._drop_widget()
            return
        self.running = False
        for t in (self.timer, self.sel_timer, self.warm_timer):
            t.stop()
        try:
            self.canvas.xyCoordinates.disconnect(self._moved)
        except (TypeError, RuntimeError):
            pass
        try:
            self.canvas.viewport().removeEventFilter(self)
        except RuntimeError:
            pass
        proj = QgsProject.instance()
        for sig, slot in ((proj.layersAdded, self._layers_added), (proj.layersWillBeRemoved, self._layers_removed)):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        for lid in list(self.hooked):
            self._unhook(lid)
        self._drop_widget()

    def forget(self):
        """QGIS đang đóng: lớp, bản đồ đã bị hủy — chỉ dừng hẹn giờ, bỏ tham chiếu."""
        self.running = False
        for t in (self.timer, self.sel_timer, self.warm_timer):
            try:
                t.stop()
            except RuntimeError:
                pass
        self.hooked = {}
        self.w = self.l_ptr = self.l_sel = self.sep = self.host = None

    def _build(self):
        w = QWidget()
        w.setObjectName(OBJ)
        h = QHBoxLayout(w)
        h.setContentsMargins(4, 0, 4, 0)
        h.setSpacing(6)
        self.l_ptr = _ClickLabel(self.click_pointer, self._menu, w)
        self.l_ptr.setObjectName("td_lp_pointer")
        self.sep = QFrame(w)
        self.sep.setFrameShape(QFrame.Shape.VLine)
        self.sep.setFrameShadow(QFrame.Shadow.Sunken)
        self.l_sel = _ClickLabel(self.click_selection, self._menu, w, SEL_MAX_PX)
        self.l_sel.setObjectName("td_lp_selection")
        for x in (self.l_ptr, self.sep, self.l_sel):
            h.addWidget(x)
            x.hide()
        w.setToolTip(_t("Forest and Parcel Toolkit — đối tượng dưới con trỏ thuộc lớp nào, lớp nào đang có đối tượng được chọn. Nhấp: "
                        "sáng lớp trong bảng Lớp. Chuột phải: tùy chọn.",
                        "Forest and Parcel Toolkit — which layer the feature under the pointer belongs to, which layers have selected "
                        "features. Click: highlight the layer in the Layers panel. Right-click: options."))
        self.w = w

    def _insert(self) -> bool:
        """Đặt ô vào thanh trạng thái: ngay sau ô thông báo của QGIS (chỗ trống bạn khoanh), trước Tọa độ."""
        sb = None
        try:
            sb = self.iface.statusBarIface() if hasattr(self.iface, "statusBarIface") else None
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_pick:_insert/iface", _td_e)
        if sb is None:
            try:
                sb = self.iface.mainWindow().statusBar()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.layer_pick:_insert/mw", _td_e)
                return False
        if sb is None:
            return False
        self.host = sb
        if isinstance(sb, QStatusBar):
            sb.addPermanentWidget(self.w, 0)
            self.where = "permanent"
            return True
        lay = sb.layout() if hasattr(sb, "layout") else None
        if isinstance(lay, QBoxLayout):
            for i in range(lay.count()):
                it = lay.itemAt(i)
                if it is not None and isinstance(it.widget(), QLineEdit):
                    lay.insertWidget(i + 1, self.w, 0)
                    self.where = "after_message"
                    return True
        try:
            sb.addPermanentWidget(self.w, 0)
            self.where = "permanent"
            return True
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_pick:_insert/add", _td_e)
            return False

    def _drop_widget(self):
        w, self.w = self.w, None
        if w is None:
            return
        try:
            host = self.host
            if isinstance(host, QStatusBar):
                host.removeWidget(w)
            elif host is not None and host.layout() is not None:
                host.layout().removeWidget(w)
            w.hide()
            w.setParent(None)
            w.deleteLater()
        except RuntimeError:
            pass
        self.l_ptr = self.l_sel = self.sep = None
        self.host = None

    # ---------- lớp: theo dõi vùng chọn ----------
    def _layers_added(self, layers):
        for lyr in layers or []:
            if isinstance(lyr, QgsVectorLayer) and lyr.id() not in self.hooked:
                slot = partial(self._sel_changed, lyr.id())
                try:
                    lyr.selectionChanged.connect(slot)
                    self.hooked[lyr.id()] = (lyr, slot)
                except (TypeError, RuntimeError) as e:
                    _log_note("ui.layer_pick:_layers_added", e)

    def _layers_removed(self, ids):
        for lid in ids or []:
            self._unhook(str(lid))
            self.slow.discard(str(lid))
        if self.probe.hits and any(h.layer.id() in set(map(str, ids or [])) for h in self.probe.hits):
            self.show_probe(LP.Probe())
        self.sel_timer.start()

    def _unhook(self, lid: str):
        item = self.hooked.pop(lid, None)
        if item is None:
            return
        try:
            item[0].selectionChanged.disconnect(item[1])
        except (TypeError, RuntimeError):
            pass

    def _sel_changed(self, lid, *_a):
        self._changed.append(lid)
        if self.running:
            self.sel_timer.start()

    def _sel_flush(self):
        try:
            changed, self._changed = list(dict.fromkeys(self._changed)), []
            summ = self.refresh_selection()
            if not changed or not S.opt("lp_reveal"):
                return
            cands = [lyr for lyr, _n in summ if lyr.id() in changed]
            if not cands:
                return
            target = cands[0]
            cur = self.iface.activeLayer()
            if cur is target:
                return
            if cur is not None and getattr(cur, "isEditable", lambda: False)() and cur.id() not in changed:
                return  # không giành lớp hiện hành khỏi lớp đang sửa
            if reveal(self.iface, target):
                self.reveals += 1
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_pick:_sel_flush", _td_e)

    def refresh_selection(self) -> list:
        summ = LP.selection_summary()
        if self.l_sel is not None:
            self.l_sel.set_full(LP.selection_text(summ))
            if summ:
                tip = "\n".join(f"{lyr.name()}: {n}" for lyr, n in summ[:20])
                self.l_sel.setToolTip(K.tip(
                    _t("Các lớp đang có đối tượng được chọn (theo bảng Lớp):\n", "Layers with selected features (Layers "
                                                                                 "panel order):\n") + tip
                    + _t("\nNhấp: sáng lớp trong bảng Lớp (nhấp tiếp: lớp sau).",
                         "\nClick: highlight the layer (click again: next layer).")))
        self._sync_sep()
        return summ

    def _sync_sep(self):
        if self.sep is not None and self.l_ptr is not None and self.l_sel is not None:
            self.sep.setVisible(bool(self.l_ptr.full) and bool(self.l_sel.full))

    # ---------- con trỏ ----------
    def _moved(self, pt):
        if not self.running or not S.opt("lp_hover"):
            return
        self._pt = pt
        self.timer.start()

    def _hover(self):
        if not self.running or self._pt is None:
            return
        try:
            if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
                return  # đang kéo bản đồ / vẽ
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_pick:_hover/buttons", _td_e)
        self.probe_at(self._pt, hover=True)

    def probe_at(self, map_pt, hover: bool = True, prefix: str | None = None) -> LP.Probe:
        budget = HOVER_BUDGET_MS if hover else CLICK_BUDGET_MS
        pr = LP.hits_at(self.canvas, map_pt, hover=True, budget_ms=budget, slow=self.slow)
        self.show_probe(pr, prefix)
        return pr

    def show_probe(self, pr, prefix: str | None = None):
        self.probe = pr
        if self.l_ptr is None:
            return
        self.l_ptr.set_full(LP.pointer_text(pr, prefix=prefix))
        self.l_ptr.setToolTip(K.tip(LP.pointer_tip(pr)))
        self._sync_sep()
        if pr.hits and not LP.is_warm(pr.hits[0].layer):
            self._warm_layer = pr.hits[0].layer
            self.warm_timer.start()

    def _warm(self):
        lyr, self._warm_layer = self._warm_layer, None
        if lyr is None or not self.running:
            return
        try:
            LP.warm(lyr)
            if self.probe.hits and self.probe.hits[0].layer is lyr:
                self.show_probe(self.probe)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_pick:_warm", _td_e)

    def eventFilter(self, obj, e):  # noqa: N802
        try:
            t = e.type()
            if t == QEvent.Type.Leave:
                self.timer.stop()
                if self.l_ptr is not None and not self._sticky():
                    self.show_probe(LP.Probe())
            elif t == QEvent.Type.MouseButtonPress and e.button() == Qt.MouseButton.LeftButton:
                self._press = QPoint(e.pos())
            elif t == QEvent.Type.MouseButtonRelease and e.button() == Qt.MouseButton.LeftButton:
                press, self._press = self._press, None
                if press is not None and (e.pos() - press).manhattanLength() <= 3 and not self._own_tool():
                    pt = self.canvas.getCoordinateTransform().toMapCoordinates(e.pos())
                    QTimer.singleShot(0, partial(self._click_probe, pt))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_pick:eventFilter", _td_e)
        return False

    def _sticky(self) -> bool:
        return False

    def _own_tool(self) -> bool:
        return isinstance(self.canvas.mapTool(), PickTool)

    def _click_probe(self, pt):
        if self.running:
            self.probe_at(pt, hover=False, prefix=_t("Nhấp vào", "Clicked"))

    # ---------- nhấp vào ô ----------
    def click_pointer(self):
        if not self.probe.hits:
            return
        h = self.probe.hits[0]
        reveal(self.iface, h.layer)
        flash(self.canvas, h.layer, [h.fid])

    def click_selection(self):
        summ = LP.selection_summary()
        if not summ:
            return
        i = self._sel_cycle % len(summ)
        self._sel_cycle += 1
        lyr = summ[i][0]
        reveal(self.iface, lyr)
        flash(self.canvas, lyr, lyr.selectedFeatureIds())

    def _menu(self, e=None):
        m = _td_QMenu(self.w)
        m.setToolTipsVisible(True)

        def toggle(key, on):
            S.set_opt(key, bool(on))
            if self.hub is not None and hasattr(self.hub, "sync_402"):
                self.hub.sync_402()

        a1 = m.addAction(_t("Hiện lớp dưới con trỏ khi rê chuột", "Show the layer under the pointer while hovering"))
        a1.setCheckable(True)
        a1.setChecked(bool(S.opt("lp_hover")))
        a1.toggled.connect(lambda on: toggle("lp_hover", on))
        a2 = m.addAction(_t("Tự sáng lớp trong bảng Lớp khi chọn đối tượng", "Highlight the layer in the Layers panel "
                                                                             "when features get selected"))
        a2.setCheckable(True)
        a2.setChecked(bool(S.opt("lp_reveal")))
        a2.toggled.connect(lambda on: toggle("lp_reveal", on))
        pick = getattr(self.hub, "a", {}).get("lp_pick") if self.hub is not None else None
        if pick is not None:
            m.addAction(pick)
        m.addSeparator()
        a3 = m.addAction(_t("Ẩn ô này (bật lại: menu Lớp bản đồ)", "Hide this box (turn on again: Map layers menu)"))
        a3.triggered.connect(lambda _c=False: self.hub.set_lp_status(False) if self.hub is not None else self.stop())
        try:
            from ..compat import global_pos

            pos = global_pos(e) if e is not None else QCursor.pos()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_pick:_menu/pos", _td_e)
            pos = QCursor.pos()
        self._last_menu = m
        m.popup(pos)
        return m
