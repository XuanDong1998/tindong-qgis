"""Tự zoom tới lô khi chọn dòng trong bảng thuộc tính của QGIS.

Mỗi bảng thuộc tính có thêm nút “Tự zoom” trên thanh công cụ (cạnh “Lọc kiểu Excel”): bật thì chọn dòng (bấm chuột,
phím mũi tên, Shift/Ctrl chọn nhiều, “Select by expression” mở từ bảng) là bản đồ tự đưa tới lô đang chọn. Bấm ▾ để
chỉnh: zoom vừa lô với khoảng đệm từ “sát lô” tới “rất xa” (thanh trượt), tỷ lệ cố định, hoặc chỉ dời bản đồ; giới hạn
không phóng gần hơn 1:x; nháy sáng lô. Chỉnh xong áp ngay cho lô đang chọn để thấy kết quả.

Chỉ phản ứng khi việc chọn xuất phát từ CHÍNH bảng đó (ô nhập liệu đang ở trong bảng): chọn trên bản đồ hay ở nơi khác
thì bản đồ không tự nhảy. Cách zoom dùng chung cho mọi bảng và lưu trong cài đặt plugin.
"""
from __future__ import annotations

from qgis.core import Qgis, QgsApplication, QgsCoordinateTransform, QgsProject, QgsRectangle
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QObject, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import (QActionGroup, QApplication, QHBoxLayout, QSlider, QToolButton, QVBoxLayout, QWidget,
                                 QWidgetAction)

from .. import settings as S
from .attr_unicode import _guard, is_table_dialog, log, table_dialogs, table_parts
from ..core.log import note as _log_note
from ..i18n.qtx import QAction as _td_QAction, QLabel as _td_QLabel, QMenu as _td_QMenu, QToolButton as _td_QToolButton

MARK = "tindong_zoom"
BTN_NAME = "tdpub_zoom_toolbutton"
SCAN_MS = 1500
DEBOUNCE_MS = 120
FLASH_MAX = 50  # nháy sáng tối đa ngần này lô (chọn nhiều quá thì bỏ nháy cho nhẹ)
BUTTON_TEXT = "Tự zoom"

MODE_TEXT = {
    "fit": "Zoom vừa lô, chừa khoảng đệm",
    "fixed": "Đưa lô vào giữa, giữ tỷ lệ cố định",
    "pan": "Chỉ dời tới lô, giữ tỷ lệ đang xem",
}


def _dead(o) -> bool:
    try:
        return o is None or sip.isdeleted(o)
    except RuntimeError:
        return True


def _same(a, b) -> bool:
    try:
        return a is not None and b is not None and sip.unwrapinstance(a) == sip.unwrapinstance(b)
    except (TypeError, RuntimeError):
        return False


def fmt_scale(x: float) -> str:
    return "1:" + f"{int(round(x)):,}".replace(",", ".")


def pad_text(p: float) -> str:
    if p <= 0:
        return "sát lô"
    return f"đệm {p:g}%"


def selection_extent(layer, canvas) -> QgsRectangle | None:
    """Khung bao các đối tượng đang chọn, đổi sang hệ tọa độ của bản đồ. None khi không chọn gì / không có hình."""
    if layer is None or layer.selectedFeatureCount() == 0:
        return None
    r = layer.boundingBoxOfSelected()
    if r is None or r.isNull():
        return None
    dst = canvas.mapSettings().destinationCrs()
    if layer.crs().isValid() and dst.isValid() and layer.crs() != dst:
        try:
            r = QgsCoordinateTransform(layer.crs(), dst, QgsProject.instance()).transformBoundingBox(r)
        except Exception:  # noqa: BLE001 — đổi hệ tọa độ hỏng (lớp sai hệ): không zoom
            return None
    return r


def zoom_to(canvas, r: QgsRectangle, opts: dict) -> None:
    """Đưa bản đồ tới khung `r` (hệ tọa độ bản đồ) theo `opts` (settings.zoom_options())."""
    c = r.center()
    mode = opts["mode"]
    if mode == "pan":
        canvas.setCenter(c)
    elif mode == "fixed":
        canvas.setCenter(c)
        canvas.zoomScale(float(opts["scale"]))
    else:
        size = max(r.width(), r.height())
        if size <= 0:  # một điểm: giữ tỷ lệ, chỉ đưa vào giữa (rồi xét giới hạn bên dưới)
            canvas.setCenter(c)
        else:
            m = size * float(opts["pad"]) / 100.0
            canvas.setExtent(QgsRectangle(r.xMinimum() - m, r.yMinimum() - m, r.xMaximum() + m, r.yMaximum() + m))
        lim = float(opts["min_scale"])
        if lim > 0 and canvas.scale() < lim:
            canvas.zoomScale(lim)
    canvas.refresh()


class TableZoom(QObject):
    """Tự zoom cho MỘT bảng thuộc tính: nút trên thanh công cụ + theo dõi việc chọn của lớp."""

    def __init__(self, mgr, dlg, dv, toolbar):
        super().__init__(dlg)
        self.mgr, self.dlg, self.dv, self.toolbar = mgr, dlg, dv, toolbar
        self.layer = dv.masterModel().layer()
        self._removed = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(DEBOUNCE_MS)
        self._timer.timeout.connect(self.zoom_now)
        self._build()
        self.layer.selectionChanged.connect(self._selection_changed)
        dlg.setProperty(MARK, True)

    # ---------- nút và menu ----------
    def _build(self):
        b = _td_QToolButton(self.toolbar)
        b.setObjectName(BTN_NAME)
        b.setCheckable(True)
        b.setText(BUTTON_TEXT)
        b.setIcon(QgsApplication.getThemeIcon("/mActionZoomToSelected.svg"))
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        m = _td_QMenu(b)
        head = _td_QAction("Khi chọn lô trong bảng, bản đồ sẽ:", m)
        head.setEnabled(False)
        m.addAction(head)
        self.g_mode = QActionGroup(m)
        self.g_mode.setExclusive(True)
        self.a_mode = {}
        for k in S.ZOOM_MODES:
            a = _td_QAction(MODE_TEXT[k], m)
            a.setCheckable(True)
            a.setData(k)
            self.g_mode.addAction(a)
            m.addAction(a)
            self.a_mode[k] = a
        self.g_mode.triggered.connect(lambda a: self._set(mode=a.data()))

        # thanh trượt khoảng đệm (gần ↔ xa)
        w = QWidget(m)
        v = QVBoxLayout(w)
        v.setContentsMargins(28, 4, 12, 6)
        self.pad_lbl = _td_QLabel()
        v.addWidget(self.pad_lbl)
        row = QHBoxLayout()
        row.addWidget(_td_QLabel("Gần hơn"))
        self.pad = QSlider(Qt.Orientation.Horizontal)
        self.pad.setRange(0, len(S.ZOOM_PADS) - 1)
        self.pad.setPageStep(1)
        self.pad.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.pad.setMinimumWidth(190)
        self.pad.setToolTip("Khoảng chừa quanh lô, tính theo cạnh dài của lô: kéo sang trái để zoom gần hơn, "
                            "sang phải để thấy rộng hơn. Áp ngay cho lô đang chọn.")
        row.addWidget(self.pad, 1)
        row.addWidget(_td_QLabel("Xa hơn"))
        v.addLayout(row)
        self.a_pad = QWidgetAction(m)
        self.a_pad.setDefaultWidget(w)
        m.addAction(self.a_pad)
        self.pad.setTracking(False)  # kéo: chỉ đổi chữ; thả chuột (hoặc phím) mới lưu và zoom lại một lần
        self.pad.sliderMoved.connect(self._pad_label)
        self.pad.valueChanged.connect(lambda i: self._set(pad=S.ZOOM_PADS[i]))

        self.m_scale = m.addMenu("Tỷ lệ cố định")
        self.g_scale = QActionGroup(self.m_scale)
        self.a_scale = {}
        for sc in S.ZOOM_SCALES:
            a = _td_QAction(fmt_scale(sc), self.m_scale)
            a.setCheckable(True)
            a.setData(float(sc))
            self.g_scale.addAction(a)
            self.m_scale.addAction(a)
            self.a_scale[float(sc)] = a
        self.m_scale.addSeparator()
        self.a_scale_cur = self.m_scale.addAction("Dùng tỷ lệ bản đồ đang xem")
        self.g_scale.triggered.connect(lambda a: self._set(scale=a.data(), mode="fixed"))
        self.a_scale_cur.triggered.connect(self._use_current_scale)

        self.m_min = m.addMenu("Không phóng gần hơn")
        self.g_min = QActionGroup(self.m_min)
        self.a_min = {}
        for sc in S.ZOOM_MIN_SCALES:
            a = _td_QAction("Không giới hạn" if sc == 0 else fmt_scale(sc), self.m_min)
            a.setCheckable(True)
            a.setData(float(sc))
            self.g_min.addAction(a)
            self.m_min.addAction(a)
            self.a_min[float(sc)] = a
        self.g_min.triggered.connect(lambda a: self._set(min_scale=a.data()))

        self.a_flash = _td_QAction("Nháy sáng lô sau khi zoom", m)
        self.a_flash.setCheckable(True)
        self.a_flash.toggled.connect(lambda on: self._set(flash=bool(on), apply=False))
        m.addAction(self.a_flash)
        m.addSeparator()
        self.a_now = m.addAction(QgsApplication.getThemeIcon("/mActionZoomToSelected.svg"), "Zoom tới lô đang chọn ngay")
        self.a_now.triggered.connect(self.zoom_now)
        m.aboutToShow.connect(self.sync)
        b.setMenu(m)
        b.toggled.connect(lambda on: self._set(on=bool(on), apply=bool(on)))
        self.btn, self.menu = b, m
        self.sep = self.toolbar.addSeparator()
        self.act = self.toolbar.addWidget(b)
        self.sync()

    def sync(self):
        """Đưa nút và menu về đúng cài đặt hiện tại (dùng chung mọi bảng)."""
        if self._removed or _dead(self.btn):
            return
        o = S.zoom_options()
        widgets = (self.btn, self.pad, self.a_flash, self.g_mode, self.g_scale, self.g_min)
        for w in widgets:
            w.blockSignals(True)
        try:
            self.btn.setChecked(o["on"])
            self.a_mode[o["mode"]].setChecked(True)
            i = min(range(len(S.ZOOM_PADS)), key=lambda k: abs(S.ZOOM_PADS[k] - o["pad"]))
            self.pad.setValue(i)
            self._pad_label(i)
            a = self.a_scale.get(float(o["scale"]))
            for x in self.a_scale.values():
                x.setChecked(x is a)
            self.m_scale.setTitle(f"Tỷ lệ cố định: {fmt_scale(o['scale'])}")
            a = self.a_min.get(float(o["min_scale"]))
            for x in self.a_min.values():
                x.setChecked(x is a)
            self.m_min.setTitle("Không phóng gần hơn: " + ("không giới hạn" if o["min_scale"] <= 0
                                                          else fmt_scale(o["min_scale"])))
            self.a_flash.setChecked(o["flash"])
        finally:
            for w in widgets:
                w.blockSignals(False)
        fit = o["mode"] == "fit"
        self.a_pad.setEnabled(fit)
        self.pad.setEnabled(fit)
        self.m_min.setEnabled(fit)  # tỷ lệ cố định: luôn chọn được (chọn là chuyển sang chế độ tỷ lệ cố định)
        how = {"fit": f"vừa lô, {pad_text(o['pad'])}" + (f", không gần hơn {fmt_scale(o['min_scale'])}"
                                                          if o["min_scale"] > 0 else ""),
               "fixed": f"tỷ lệ cố định {fmt_scale(o['scale'])}", "pan": "chỉ dời, giữ tỷ lệ"}[o["mode"]]
        self.btn.setToolTip(("BẬT" if o["on"] else "TẮT") + f" tự zoom khi chọn lô trong bảng ({how}).\n"
                            "Bấm ▾ để chỉnh mức zoom gần/xa, tỷ lệ cố định, nháy sáng.")

    def _pad_label(self, i: int):
        self.pad_lbl.setText(f"Khoảng đệm quanh lô: <b>{pad_text(S.ZOOM_PADS[int(i)])}</b>")

    def _set(self, apply: bool = True, **kw):
        """Lưu tùy chọn, cập nhật nút của mọi bảng; đang bật thì zoom lại ngay lô đang chọn để thấy kết quả."""
        S.save_zoom_options(**kw)
        self.mgr.options_changed(self)
        if apply and S.zoom_options()["on"]:
            self.zoom_now()

    def _use_current_scale(self):
        c = self.mgr.canvas()
        if c is not None:
            self._set(scale=float(round(c.scale())), mode="fixed")

    # ---------- chọn trong bảng → zoom ----------
    def _from_table(self) -> bool:
        """Ô nhập liệu đang nằm trong bảng này (kể cả hộp thoại con mở từ bảng, như Select by expression)."""
        w, n = QApplication.focusWidget(), 0
        while w is not None and n < 60:
            if _same(w, self.dlg):
                return True
            try:
                w = w.parentWidget()
            except RuntimeError:
                return False
            n += 1
        return False

    @_guard
    def _selection_changed(self, *_a):
        if self._removed or not self.mgr.opts["on"]:
            return
        if not self._from_table():
            return
        self._timer.start()

    @_guard
    def zoom_now(self, *_a):
        """Đưa bản đồ tới các lô đang chọn của lớp (không chọn gì thì thôi)."""
        if self._removed or _dead(self.layer):
            return
        canvas = self.mgr.canvas()
        if canvas is None:
            return
        r = selection_extent(self.layer, canvas)
        if r is None:
            return
        o = S.zoom_options()
        zoom_to(canvas, r, o)
        if o["flash"]:
            ids = self.layer.selectedFeatureIds()
            if 0 < len(ids) <= FLASH_MAX:
                try:
                    canvas.flashFeatureIds(self.layer, ids)
                except Exception as _td_e:  # noqa: BLE001
                    _log_note("ui.table_zoom:TableZoom.zoom_now", _td_e)

    # ---------- gỡ ----------
    def dead(self) -> bool:
        return self._removed or _dead(self.dlg) or _dead(self.layer)

    def remove(self):
        if self._removed:
            return
        self._removed = True
        self._timer.stop()
        try:
            self.layer.selectionChanged.disconnect(self._selection_changed)
        except (TypeError, RuntimeError):
            pass
        for a in (getattr(self, "act", None), getattr(self, "sep", None)):
            try:
                if a is not None and not _dead(self.toolbar):
                    self.toolbar.removeAction(a)
            except RuntimeError:
                pass
        try:
            if not _dead(self.btn):
                self.btn.deleteLater()
            if not _dead(self.dlg):
                self.dlg.setProperty(MARK, False)
        except RuntimeError:
            pass

    def on_dialog_destroyed(self, *_a):
        self._removed = True
        self.mgr.forget(self)


class TableZoomManager(QObject):
    """Theo dõi các bảng thuộc tính đang mở và gắn nút “Tự zoom” (một lần mỗi bảng)."""

    changed = pyqtSignal()

    def __init__(self, iface=None, canvas=None):
        super().__init__()
        self.iface = iface
        self._canvas = canvas
        self.opts = S.zoom_options()
        self.tables: list[TableZoom] = []
        self.running = False
        self._timer = QTimer(self)
        self._timer.setInterval(SCAN_MS)
        self._timer.timeout.connect(self.scan)

    def canvas(self):
        if self._canvas is not None and not _dead(self._canvas):
            return self._canvas
        try:
            return self.iface.mapCanvas() if self.iface is not None else None
        except (AttributeError, RuntimeError):
            return None

    def start(self):
        if self.running:
            return
        self.running = True
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._focus)
        self._timer.start()
        QTimer.singleShot(0, self.scan)

    def stop(self):
        if self.running:
            self._timer.stop()
            try:
                QApplication.instance().focusChanged.disconnect(self._focus)
            except (TypeError, RuntimeError, AttributeError):
                pass
            self.running = False
        for t in list(self.tables):
            t.remove()
        self.tables = []

    def refresh_options(self):
        """Sau khi đổi trong hộp Cài đặt: cập nhật nút trên mọi bảng đang mở."""
        self.options_changed(None)

    def options_changed(self, _src):
        self.opts = S.zoom_options()
        for t in list(self.tables):
            if not t.dead():
                t.sync()
        self.changed.emit()

    def forget(self, t):
        if t in self.tables:
            self.tables.remove(t)

    @_guard
    def _focus(self, _old, now):
        w, n = now, 0
        while w is not None and n < 50:
            if is_table_dialog(w):
                if not w.property(MARK):
                    self.attach(w)
                return
            try:
                w = w.parentWidget()
            except RuntimeError:
                return
            n += 1

    @_guard
    def scan(self):
        self.tables = [t for t in self.tables if not t.dead()]
        for dlg in table_dialogs():
            if not dlg.property(MARK):
                self.attach(dlg)

    def table_for(self, dlg):
        for t in self.tables:
            if not t.dead() and _same(t.dlg, dlg):
                return t
        return None

    def attach(self, dlg):
        if not self.running or dlg.property(MARK):
            return None
        dv, tb = table_parts(dlg)
        if dv is None or tb is None:
            return None
        mm = dv.masterModel()
        layer = mm.layer() if mm is not None else None
        if layer is None or not layer.isSpatial():
            return None
        try:
            t = TableZoom(self, dlg, dv, tb)
        except Exception as e:  # noqa: BLE001
            log(f"tự zoom: không gắn được vào bảng thuộc tính: {e}", Qgis.MessageLevel.Warning)
            return None
        self.tables.append(t)
        dlg.destroyed.connect(t.on_dialog_destroyed)
        return t
