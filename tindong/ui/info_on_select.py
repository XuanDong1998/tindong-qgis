"""Chọn lô là hiện bảng thông tin — MỘT bảng cho mỗi lớp.

Bấm chọn một lô trên bản đồ (công cụ Chọn của QGIS hoặc Chọn ở mọi lớp) là bảng thuộc tính (Feature Attributes) của
lớp đó hiện ra. Bấm lô khác CÙNG LỚP: vẫn bảng đó, chỉ đổi sang thông tin lô mới (không mở thêm cửa sổ). Bấm lô của
LỚP KHÁC: bảng riêng của lớp đó. Lớp đang sửa: ô vừa sửa ở lô trước được ghi vào lớp (bộ đệm sửa — như dạng biểu mẫu
của bảng thuộc tính QGIS, chưa lưu xuống tệp cho tới khi bạn lưu lớp) rồi mới chuyển; ghi không được (ô bắt buộc…)
thì giữ lô cũ và báo. Đóng bảng: lần chọn sau mở lại đúng chỗ, đúng cỡ.

Không bật khi đang vẽ / sửa đỉnh, khi chọn từ bảng thuộc tính hay theo biểu thức, khi kéo khung chọn nhiều lô. Bật
sẵn khi cài; bật / tắt: menu Lớp bản đồ hoặc Cài đặt."""
from __future__ import annotations

import time

from qgis.core import QgsProject, QgsVectorLayer
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEvent, QObject, Qt, QTimer

from .. import i18n as I18N
from .. import settings as S
from ..core.log import note as _log_note
from ..i18n.qtx import tbar as _tdbar

APP = "Forest and Parcel Toolkit"
CLICK_WINDOW = 0.8          # giây: lựa chọn đổi trong khoảng này sau khi nhả chuột trên bản đồ = chọn bằng bấm chuột
DRAG_PX = 5                 # kéo quá chừng này điểm ảnh = kéo khung (chọn nhiều) → không mở bảng
CASCADE = 28                # bảng của lớp khác mở lệch chừng này điểm ảnh nếu trùng chỗ một bảng đang mở
NAME = "featureactiondlg:{}:{}"   # tên QGIS đặt cho hộp Feature Attributes (lớp, đối tượng)


def _is_edit_tool(tool) -> bool:
    from qgis.gui import QgsMapTool

    flag = getattr(QgsMapTool, "EditTool", None)
    if flag is None:
        flag = QgsMapTool.Flag.EditTool
    try:
        return bool(tool.flags() & flag)
    except TypeError:
        return False


def _dead(o) -> bool:
    try:
        return o is None or sip.isdeleted(o)
    except (RuntimeError, TypeError):
        return True


def _null(v) -> bool:
    if v is None:
        return True
    try:
        return bool(v.isNull())
    except (AttributeError, TypeError):
        return False


def _same(a, b) -> bool:
    if _null(a) and (_null(b) or b == ""):
        return True
    if _null(b) and a == "":
        return True
    try:
        if a == b:
            return True
    except Exception as e:  # noqa: BLE001 — so sánh không được (kiểu lạ): so bằng chữ
        _log_note("ui.info_on_select:_same", e)
    return str(a) == str(b)


class InfoOnSelect(QObject):
    def __init__(self, iface, hub=None):
        super().__init__()
        self.iface = iface
        self.hub = hub
        self.canvas = iface.mapCanvas() if iface is not None else None
        self.watched: set = set()
        self.on = False
        self.last_release = 0.0
        self.press_pos = None
        self.dragged = False
        self.forms: dict = {}        # mã lớp → hộp Feature Attributes của lớp đó
        self.geoms: dict = {}        # mã lớp → vị trí, cỡ bảng lần trước
        self.opened = 0              # số bảng đã mở mới (kiểm thử)
        self.switched = 0            # số lần đổi lô trên bảng đang mở (kiểm thử)

    # ------------------------------------------------------------------------------------------ vòng đời
    def start(self) -> None:
        if self.on or self.canvas is None:
            return
        p = QgsProject.instance()
        p.layersAdded.connect(self._added)
        p.layersWillBeRemoved.connect(self._removed)
        self.canvas.viewport().installEventFilter(self)
        self._added(list(p.mapLayers().values()))
        self.on = True

    def stop(self) -> None:
        if not self.on:
            return
        for sig, slot in (("layersAdded", self._added), ("layersWillBeRemoved", self._removed)):
            try:
                getattr(QgsProject.instance(), sig).disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        try:
            self.canvas.viewport().removeEventFilter(self)
        except RuntimeError:
            pass
        for lid in list(self.watched):
            lyr = QgsProject.instance().mapLayer(lid)
            if lyr is not None:
                try:
                    lyr.selectionChanged.disconnect(self._sel_changed)
                except (TypeError, RuntimeError):
                    pass
        self.watched.clear()
        self.forms.clear()
        self.on = False

    def _added(self, layers) -> None:
        for lyr in layers:
            if isinstance(lyr, QgsVectorLayer) and lyr.isSpatial() and lyr.id() not in self.watched:
                lyr.selectionChanged.connect(self._sel_changed)
                self.watched.add(lyr.id())

    def _removed(self, ids) -> None:
        for lid in ids or []:
            self.watched.discard(lid)
            d = self.forms.pop(lid, None)
            if not _dead(d):
                try:
                    d.setObjectName("")
                    d.close()
                except RuntimeError:
                    pass

    # ------------------------------------------------------------------------------------------ bấm chuột
    def eventFilter(self, obj, ev):  # noqa: N802 (Qt)
        t = ev.type()
        try:
            if t == QEvent.Type.MouseButtonPress and ev.button() == Qt.MouseButton.LeftButton:
                self.press_pos = ev.pos()
                self.dragged = False
            elif t == QEvent.Type.MouseMove and self.press_pos is not None:
                d = ev.pos() - self.press_pos
                if abs(d.x()) + abs(d.y()) > DRAG_PX:
                    self.dragged = True
            elif t == QEvent.Type.MouseButtonRelease and ev.button() == Qt.MouseButton.LeftButton:
                self.last_release = time.monotonic()
                self.press_pos = None
        except (AttributeError, RuntimeError):
            pass
        return False

    def _sel_changed(self, *_a) -> None:
        if not S.opt("info_on_select"):
            return
        lyr = self.sender()
        if not isinstance(lyr, QgsVectorLayer):
            return
        if time.monotonic() - self.last_release > CLICK_WINDOW or self.dragged:
            return                                    # không phải bấm một lô trên bản đồ
        tool = self.canvas.mapTool() if self.canvas is not None else None
        if tool is None or _is_edit_tool(tool):
            return                                    # đang vẽ / sửa đỉnh
        if lyr.selectedFeatureCount() != 1:
            return
        fid = lyr.selectedFeatureIds()[0]
        lid = lyr.id()
        QTimer.singleShot(0, lambda: self.open(lid, fid))

    # ------------------------------------------------------------------------------------------ bảng thông tin
    def form_of(self, lid: str):
        """Bảng đang có của lớp (còn sống), hoặc None."""
        d = self.forms.get(lid)
        if _dead(d):
            self.forms.pop(lid, None)
            return None
        return d

    def open(self, lid: str, fid: int):
        """Hiện thông tin lô `fid` trên bảng của lớp `lid` (đổi lô nếu bảng đã mở, mở mới nếu chưa)."""
        lyr = QgsProject.instance().mapLayer(lid)
        if not isinstance(lyr, QgsVectorLayer) or self.iface is None:
            return None
        f = lyr.getFeature(fid)
        if not f.isValid():
            return None
        d = self.form_of(lid)
        if d is not None:
            return self._switch(d, lyr, f)
        return self._open_new(lyr, f)

    def _find_dialog(self, lyr, f, before):
        from qgis.PyQt.QtWidgets import QApplication

        name = NAME.format(lyr.id(), f.id())
        wins = list(QApplication.topLevelWidgets())
        for w in wins:
            try:
                if w.objectName() == name and type(w).__name__ == "QgsAttributeDialog":
                    return w
            except RuntimeError:
                continue
        seen = {id(w) for w in before}
        new = [w for w in wins if id(w) not in seen and type(w).__name__ == "QgsAttributeDialog"]
        return new[-1] if new else None

    def _open_new(self, lyr, f):
        from qgis.PyQt.QtWidgets import QApplication

        if not hasattr(self.iface, "openFeatureForm"):
            return None
        before = list(QApplication.topLevelWidgets())     # giữ tham chiếu: mã id của vỏ Python không bị dùng lại
        try:
            self.iface.openFeatureForm(lyr, f, False, False)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.info_on_select:open", e)
            return None
        d = self._find_dialog(lyr, f, before)
        del before
        if d is None:
            return None
        lid = lyr.id()
        self.forms[lid] = d
        self.opened += 1
        g = self.geoms.get(lid)
        try:
            if g is not None:
                d.setGeometry(g)
            else:
                self._cascade(d, lid)
        except RuntimeError:
            pass
        try:
            d.finished.connect(lambda _r, dd=d, i=lid: self._closed(i, dd))
        except (AttributeError, RuntimeError, TypeError):
            pass
        try:
            d.destroyed.connect(lambda *_a, i=lid: self._gone(i))
        except (AttributeError, RuntimeError, TypeError):
            pass
        return d

    def _cascade(self, d, lid: str) -> None:
        """Bảng của lớp khác mở đúng chỗ một bảng đang mở → lệch xuống, sang phải để thấy cả hai."""
        try:
            pos = d.pos()
            taken = {(o.pos().x(), o.pos().y()) for k, o in self.forms.items()
                     if k != lid and not _dead(o) and o.isVisible()}
            x, y, n = pos.x(), pos.y(), 0
            while (x, y) in taken and n < 12:
                x, y, n = x + CASCADE, y + CASCADE, n + 1
            if n:
                d.move(x, y)
        except RuntimeError:
            pass

    def dirty(self, d) -> bool:
        """Bảng có ô đã sửa khác giá trị của lô đang hiện (chỉ tính khi lớp đang sửa)."""
        try:
            form = d.attributeForm()
            lyr = form.layer()
            if lyr is None or not lyr.isEditable():
                return False
            cur, base = form.currentFormFeature(), form.feature()
            a, b = cur.attributes(), base.attributes()
            if len(a) != len(b):
                return True
            return any(not _same(x, y) for x, y in zip(a, b))
        except (AttributeError, RuntimeError, TypeError) as e:
            _log_note("ui.info_on_select:dirty", e)
            return False

    def _switch(self, d, lyr, f):
        """Đổi bảng đang mở của lớp sang lô `f` (ghi phần đã sửa ở lô trước vào bộ đệm sửa của lớp)."""
        try:
            form = d.attributeForm()
            if form.feature().id() == f.id():
                self._raise(d)
                return d
            if self.dirty(d):
                ok = False
                try:
                    ok = bool(form.save())
                except Exception as e:  # noqa: BLE001
                    _log_note("ui.info_on_select:save", e)
                if not ok:
                    self._say("Lô đang mở trên bảng thông tin có ô đã sửa nhưng chưa ghi được (xem ô báo đỏ) — sửa "
                              "hoặc bấm Cancel rồi chọn lô khác.")
                    self._raise(d)
                    return d
            form.setFeature(f)
            d.setObjectName(NAME.format(lyr.id(), f.id()))
            self._highlight(d, lyr, f)
            self._actions(d, f)
            self._assist(form)
            self.switched += 1
        except RuntimeError:
            self.forms.pop(lyr.id(), None)
            return self._open_new(lyr, f)
        except Exception as e:  # noqa: BLE001 — đổi lô hỏng: mở bảng mới như QGIS
            _log_note("ui.info_on_select:switch", e)
            return self._open_new(lyr, f)
        if not d.isVisible():
            g = self.geoms.get(lyr.id())
            if g is not None:
                d.setGeometry(g)
            d.show()
        self._raise(d)
        return d

    @staticmethod
    def _raise(d) -> None:
        try:
            d.raise_()
        except RuntimeError:
            pass

    def _highlight(self, d, lyr, f) -> None:
        """Viền tô sáng của bảng (QGIS vẽ cho lô lúc mở) chuyển sang lô mới."""
        if self.canvas is None or not f.hasGeometry():
            return
        try:
            from qgis.gui import QgsHighlight

            h = QgsHighlight(self.canvas, f.geometry(), lyr)
            try:
                h.applyDefaultStyle()
            except AttributeError:
                from qgis.PyQt.QtGui import QColor

                c = QColor(255, 0, 0)
                h.setColor(c)
                c.setAlpha(64)
                h.setFillColor(c)
            d.setHighlight(h)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.info_on_select:_highlight", e)

    @staticmethod
    def _actions(d, f) -> None:
        """Menu Actions của bảng chạy trên lô mới."""
        try:
            from qgis.gui import QgsActionMenu

            for m in d.findChildren(QgsActionMenu):
                m.setFeature(f)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.info_on_select:_actions", e)

    def _assist(self, form) -> None:
        """Thanh Gợi ý điền (nếu đang gắn trên bảng): tính lại cho lô mới."""
        fa = getattr(self.hub, "form_assist", None) if self.hub is not None else None
        if fa is None:
            return
        try:
            h = fa.helper_for(form)
            if h is None:
                return
            for name in list(getattr(h, "auto", {}) or {}):
                try:
                    h._unmark(name)
                except Exception as e:  # noqa: BLE001
                    _log_note("ui.info_on_select:_unmark", e)
            if isinstance(getattr(h, "auto", None), dict):
                h.auto.clear()
            h._cert_key = None
            if hasattr(h, "_ctx_cache"):
                h._ctx_cache = None
            QTimer.singleShot(0, h._update_bar)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.info_on_select:_assist", e)

    def _closed(self, lid: str, d) -> None:
        try:
            self.geoms[lid] = d.geometry()
        except RuntimeError:
            pass

    def _gone(self, lid: str) -> None:
        d = self.forms.get(lid)
        if _dead(d):
            self.forms.pop(lid, None)

    def _say(self, text: str) -> None:
        try:
            _tdbar(self.iface.messageBar()).pushWarning(APP, I18N.tr(text))
        except Exception as e:  # noqa: BLE001
            _log_note("ui.info_on_select:_say", e)
