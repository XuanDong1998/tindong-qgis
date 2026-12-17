"""Gợi ý điền thuộc tính trên biểu mẫu QGIS: hộp Feature Attributes (vẽ lô mới, mở biểu mẫu, “Modify
Attributes of Selected Features” sửa nhiều lô) và dạng biểu mẫu (Form view) của bảng thuộc tính.

- Nút ▾ cạnh từng ô: danh sách gợi ý xếp theo độ tin cậy (tính từ hình, ranh xã 2025, lớp khác đang mở, số lô tiếp
  theo, theo chủ, lô bên cạnh, danh mục mã, hay dùng, lần trước) — bấm là điền, không phải gõ.
- Thanh “Gợi ý” trên đầu biểu mẫu: Điền chắc chắn (chỉ ô trống), Như lô bên cạnh ▾ (chép theo nhóm trường), Như lần
  trước, Hoàn lại (bỏ phần tự điền), ⚙ tùy chọn.
- Vẽ lô mới: tự điền ô chắc chắn (diện tích, xã / tỉnh, tiểu khu / khoảnh theo lớp ranh, số lô tiếp theo…) — bạn vẫn
  thấy và sửa trước khi bấm OK; nút ▾ của ô tự điền đổi thành ✓ xanh.
- Sửa nhiều lô: gợi ý “cho từng lô” (diện tích của mỗi lô, xã theo vị trí mỗi lô, số tiếp theo cho lô chưa có số) ghi
  thẳng vào lớp trong MỘT lệnh hoàn tác; ô trên biểu mẫu hiện “nhiều giá trị”.
Không đổi cấu hình biểu mẫu của lớp (không ghi vào project / QML). Giá trị ghi qua QgsAttributeForm.changeAttribute như
khi gõ tay (ràng buộc, Hoàn tác, TCVN3… của QGIS và plugin vẫn chạy). Không đưa giá trị cá nhân lên thông báo.
"""
from __future__ import annotations

from functools import partial

from qgis.core import QgsFeatureRequest, QgsGeometry, QgsProject, QgsVectorLayer
from qgis.gui import QgsAttributeFormEditorWidget
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QObject, Qt, QTimer
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import (QApplication, QBoxLayout, QCheckBox, QDialogButtonBox, QFrame, QHBoxLayout, QLineEdit,
                                 QListWidget, QListWidgetItem, QMenu, QToolButton, QVBoxLayout, QWidget)

from .. import settings as S
from ..core import fingerprint as FP
from ..core import form_suggest as FS
from ..core import vnsort as VS
from ..core.log import note as _log_note
from . import tcvn_forms as TF
from ..i18n.qtx import QAction as _td_QAction, QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QLabel as _td_QLabel, QMenu as _td_QMenu, QToolButton as _td_QToolButton
from ..i18n.qtx import tbar as _tdbar

TITLE = "Forest and Parcel Toolkit"
MARK = "tdpub_form_assist"
BTN = "tdpub_fa_btn"
BAR = "tdpub_fa_bar"
TOGGLE = "tdpub_fa_toggle"       # ô tích “Gợi ý” trên dòng “Actions” của hộp Feature Attributes
TOGGLE_TEXT = "Gợi ý"
# sửa nhiều lô — quá số lô này thì không tự tính “Điền chắc chắn” (tra ranh xã, lớp vùng cho từng lô làm hộp
# “Modify the Attributes of all Selected Features” sau Ctrl+A khựng nhiều giây); bấm nút mới tính.
MULTI_AUTO = 150
SCAN_MS = 1500
LOCAL = ("ogr", "memory", "spatialite", "postgres", "delimitedtext", "gpx", "mssql", "oracle", "virtual")
MAX_SPATIAL = 300000
ADD = TF._mode("AddFeatureMode")
OK_STYLE = "QToolButton { color: #2e7d32; font-weight: bold; }"
BAR_STYLE = ("QFrame#lrtt_fa_bar { background: #f1f8e9; border: 1px solid #c5e1a5; border-radius: 3px; }"
             "QFrame#lrtt_fa_bar QToolButton { padding: 1px 5px; }")


def _dead(o) -> bool:
    try:
        return o is None or sip.isdeleted(o)
    except RuntimeError:
        return True


def _local(layer) -> bool:
    try:
        return layer.dataProvider().name() in LOCAL and layer.featureCount() <= MAX_SPATIAL
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.form_assist:_local", _td_e)
        return False


# ================================================================== quản lý chung
class _Done(Exception):
    """Dừng sớm một lượt quét (không phải lỗi)."""


class FormAssist(QObject):
    """Tìm biểu mẫu đang mở (quét nhẹ 1,5 giây/lần + khi con trỏ nhập vào ô của biểu mẫu) và gắn phần gợi ý."""

    def __init__(self, iface=None, hub=None):
        super().__init__()
        self.iface, self.hub = iface, hub
        self.helpers: list = []
        self.running = False
        self._timer = QTimer(self)
        self._timer.setInterval(SCAN_MS)
        self._timer.timeout.connect(self.scan)

    @staticmethod
    def wanted() -> bool:
        """Chạy bộ quét khi bật gợi ý, hoặc khi chỉ cần hiện ô tích “Gợi ý” trên hộp để bật lại."""
        return bool(S.opt("fa_on")) or bool(S.opt("fa_toggle"))

    def start(self):
        if self.running or not self.wanted():
            return
        self.running = True
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._focus)
        try:
            QgsProject.instance().layerWillBeRemoved.connect(self._layer_removed)
        except (TypeError, RuntimeError):
            pass
        self._timer.start()
        QTimer.singleShot(0, self.scan)

    def stop(self):
        if self.running:
            self._timer.stop()
            try:
                QApplication.instance().focusChanged.disconnect(self._focus)
            except (TypeError, RuntimeError, AttributeError):
                pass
            try:
                QgsProject.instance().layerWillBeRemoved.disconnect(self._layer_removed)
            except (TypeError, RuntimeError):
                pass
            self.running = False
        for h in list(self.helpers):
            h.remove()
        self.helpers = []
        FS.drop()

    def refresh_options(self):
        if not self.wanted():
            self.stop()
            return
        self.start()
        on = bool(S.opt("fa_on"))
        for h in list(self.helpers):
            if not on and h.dlg is None:       # tắt gợi ý: biểu mẫu trong bảng thuộc tính không còn gì để giữ
                h.remove()
                continue
            h.rebuild()
            h.ensure_toggle()
        self.helpers = [h for h in self.helpers if not h._removed]

    def _layer_removed(self, lid):
        for h in list(self.helpers):           # biểu mẫu của lớp sắp gỡ: tháo phần gợi ý trước khi lớp bị hủy
            try:
                if h.layer_id == lid:
                    h.remove()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.form_assist:FormAssist._layer_removed", _td_e)
        self.helpers = [h for h in self.helpers if not h._removed]
        FS.drop(lid)

    # ---- nguồn phụ
    def admin(self):
        try:
            from . import admin_service as ASV

            svc = ASV.instance()
            return svc.index if svc is not None and svc.ready() else None
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.form_assist:admin", _td_e)
            return None

    def overlays(self) -> list:
        """Lớp vùng khác đang mở có trường vai trò hữu ích (tiểu khu, khoảnh, xã…) — tối đa 8 lớp."""
        if not S.opt("fa_overlay"):
            return []
        out = []
        for lyr in QgsProject.instance().mapLayers().values():
            if not isinstance(lyr, QgsVectorLayer) or not lyr.isValid() or not _local(lyr):
                continue
            if FP.layer_geom_kind(lyr) != "polygon":
                continue
            names = {FP.norm(n) for n in lyr.fields().names()}
            if not names & {"tk", "tieukhu", "khoanh", "xa", "tenxa", "tinh", "huyen", "thon", "tobando", "sothua",
                            "thuadat", "malr3", "ldlr", "loaicay", "namtr", "namtrong"}:
                continue
            out.append(lyr)
            if len(out) >= 8:
                break
        return out

    # ---- tìm biểu mẫu
    def scan(self):
        if not self.running:
            return
        self.helpers = [h for h in self.helpers if h.alive()]
        try:
            for dlg in TF.form_dialogs():
                form = TF.dialog_form(dlg)
                if form is not None:
                    self.attach(form, dlg)
            if not S.opt("fa_on"):             # chỉ đang hiện ô tích “Gợi ý”: không gắn vào bảng thuộc tính
                raise _Done
            from .attr_unicode import table_dialogs, table_parts

            for tdlg in table_dialogs():
                dv, _tb = table_parts(tdlg)
                if dv is None:
                    continue
                mm = dv.masterModel()
                lyr = mm.layer() if mm is not None else None
                if lyr is None:
                    continue
                form = TF.dual_view_form(dv, lyr)
                if form is not None:
                    self.attach(form, None)
        except _Done:
            pass
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.form_assist:scan", _td_e)
        for h in list(self.helpers):
            try:
                h.check()
            except RuntimeError:                # lớp / biểu mẫu đã bị hủy giữa hai lượt quét
                h._removed = True
                self.forget(h)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.form_assist:check", _td_e)

    def _focus(self, _old, new):
        if new is None or not S.opt("fa_on"):
            return
        try:
            form = TF.owner_form(new)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.form_assist:FormAssist._focus", _td_e)
            form = None
        if form is not None:
            QTimer.singleShot(0, partial(self._attach_focus, form))

    def _attach_focus(self, form):
        if _dead(form):
            return
        try:
            form = TF._cast(form, TF.QgsAttributeForm)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.form_assist:FormAssist._attach_focus", _td_e)
            return
        self.attach(form, None)

    def attach(self, form, dlg=None):
        if not self.running or _dead(form):
            return None
        try:
            if form.property(MARK) or form.layer() is None:
                return None
        except RuntimeError:
            return None
        try:
            h = FormHelper(self, form, dlg)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.form_assist:attach", e)
            return None
        self.helpers.append(h)
        return h

    def forget(self, h):
        if h in self.helpers:
            self.helpers.remove(h)

    def helper_for(self, form):
        for h in self.helpers:
            if h.alive() and TF.same(h.form, form):
                return h
        return None


# ================================================================== một biểu mẫu
class FormHelper(QObject):
    def __init__(self, mgr: FormAssist, form, dlg=None):
        super().__init__(form)
        self.mgr, self.form, self.dlg = mgr, form, dlg
        self.layer = form.layer()
        self.layer_id = self.layer.id()
        self.A = FS.assist_for(self.layer, mgr.admin(), mgr.overlays)
        self.A.ui_async = bool(S.opt("fa_bg"))    # lớp lớn — đọc thống kê ở luồng nền, QGIS không đứng chờ
        self.buttons: dict = {}
        self.bar = None
        self.auto: dict = {}          # trường → (giá trị cũ, Sug) đã tự điền
        self.status = None
        self.cert_btn = None
        self.undo_btn = None
        self.last_btn = None
        self._cert = {}
        self._removed = False
        self._did_auto = False
        self.toggle = None
        form.setProperty(MARK, True)
        form.destroyed.connect(self._destroyed)
        for sig, slot in (("modeChanged", self._mode_changed), ("widgetValueChanged", self._value_changed),
                          ("featureSaved", self._saved)):
            try:
                getattr(form, sig).connect(slot)
            except (AttributeError, TypeError):
                pass
        for sig in ("editingStarted", "editingStopped"):
            try:
                getattr(self.layer, sig).connect(self._edit_state)
            except (AttributeError, TypeError, RuntimeError):
                pass
        try:                                    # sửa nhiều lô — hộp theo vùng chọn: đếm lại ô chắc chắn
            self.layer.selectionChanged.connect(self._sel_changed)
        except (AttributeError, TypeError, RuntimeError):
            pass
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self._update_bar)
        self.rebuild()
        self.ensure_toggle()
        if self.mode() == ADD and S.opt("fa_on") and S.opt("fa_auto_new"):
            QTimer.singleShot(0, self.auto_fill)

    # ---- vòng đời
    def alive(self) -> bool:
        return not self._removed and not _dead(self) and not _dead(self.form) and not _dead(self.layer)

    def _destroyed(self, *_a):
        self._removed = True
        self.mgr.forget(self)

    def remove(self):
        if self._removed:
            return
        self._removed = True
        for sig, slot in (("editingStarted", self._edit_state), ("editingStopped", self._edit_state),
                          ("selectionChanged", self._sel_changed)):
            try:
                getattr(self.layer, sig).disconnect(slot)
            except (AttributeError, TypeError, RuntimeError):
                pass
        self._clear_ui()
        self._drop_toggle()
        if not _dead(self.form):
            try:
                self.form.setProperty(MARK, False)
            except RuntimeError:
                pass
        self.mgr.forget(self)
        if not _dead(self):
            self.deleteLater()

    def _clear_ui(self):
        for b in list(self.buttons.values()):
            if not _dead(b):
                b.setParent(None)
                b.deleteLater()
        self.buttons = {}
        if self.bar is not None and not _dead(self.bar):
            self.bar.setParent(None)
            self.bar.deleteLater()
        self.bar = None
        self.cert_btn = self.undo_btn = self.last_btn = self.status = None

    # ---- ô tích “Gợi ý” trên dòng “Actions”
    def _find_dialog(self):
        if self.dlg is not None and not _dead(self.dlg):
            return self.dlg
        try:
            win = self.form.window()
        except RuntimeError:
            return None
        if win is not None and TF.is_form_dialog(win) and TF.same(TF.dialog_form(win), self.form):
            return win
        return None

    def ensure_toggle(self):
        """Hộp Feature Attributes: đặt ô tích “Gợi ý” bên trái “TCVN3 → Unicode” — bật / tắt gợi ý ngay trên hộp."""
        if not self.alive():
            return
        if not S.opt("fa_toggle"):
            self._drop_toggle()
            return
        if self.toggle is not None and not _dead(self.toggle):
            self.sync_toggle()
            return
        dlg = self._find_dialog()
        if dlg is None:
            return
        self.dlg = dlg
        try:
            box = TF.corner_box(dlg, create=False)
            old = box.findChildren(QCheckBox, TOGGLE) if box is not None else []
            for o in old:                       # ô của lượt gắn trước (biểu mẫu được dựng lại): bỏ, tạo ô mới
                TF.drop_from_corner(o)
            cb = _td_QCheckBox(TOGGLE_TEXT)
            cb.setObjectName(TOGGLE)
            cb.setToolTip("Forest and Parcel Toolkit: bật / tắt gợi ý điền thuộc tính (thanh “Điền chắc chắn…” và nút ▾ cạnh ô) cho mọi "
                          "biểu mẫu.\nTắt: hộp như QGIS gốc, không tính gì thêm. Bật lại ngay tại đây.\nẨn ô này: Cài đặt ▸ "
                          "Biểu mẫu · Mã lô · Kiểu mẫu.")
            cb.setChecked(bool(S.opt("fa_on")))
            if TF.add_to_corner(dlg, cb, first=True) is None:
                cb.deleteLater()
                return
            cb.toggled.connect(self._toggle_clicked)
            self.toggle = cb
        except RuntimeError:
            self.toggle = None

    def sync_toggle(self):
        cb = self.toggle
        if cb is None or _dead(cb):
            return
        on = bool(S.opt("fa_on"))
        if cb.isChecked() != on:
            cb.blockSignals(True)
            cb.setChecked(on)
            cb.blockSignals(False)

    def _drop_toggle(self):
        cb, self.toggle = self.toggle, None
        if cb is not None and not _dead(cb):
            try:
                cb.toggled.disconnect(self._toggle_clicked)
            except (TypeError, RuntimeError):
                pass
            TF.drop_from_corner(cb)

    def _toggle_clicked(self, on: bool):
        hub = self.mgr.hub
        if hub is not None and hasattr(hub, "set_form_assist"):
            hub.set_form_assist(bool(on), quiet=True)    # lưu tùy chọn, đồng bộ menu, làm mới mọi biểu mẫu
        else:
            S.set_opt("fa_on", bool(on))
            self.mgr.refresh_options()
        if on and self.alive() and self.mode() == ADD and S.opt("fa_auto_new") and not self._did_auto:
            QTimer.singleShot(0, self.auto_fill)

    def mode(self):
        try:
            return self.form.mode()
        except RuntimeError:
            return None

    def multi(self) -> bool:
        return TF.MULTI is not None and self.mode() == TF.MULTI

    def usable(self) -> bool:
        try:
            return (self.mode() not in TF.SEARCH_MODES and self.form.editable() and self.layer.isEditable())
        except RuntimeError:
            return False

    def _mode_changed(self, *_a):
        QTimer.singleShot(0, self.rebuild)

    def _edit_state(self, *_a):
        QTimer.singleShot(0, self.rebuild)

    def check(self):
        """Gọi mỗi lượt quét: QGIS có thể dựng lại biểu mẫu (đổi trường) → gắn lại nút / thanh."""
        if not self.alive():
            return
        self.ensure_toggle()
        if not S.opt("fa_on"):                  # tắt gợi ý — chỉ giữ ô tích, không dựng chỉ mục gợi ý
            if self.buttons or (self.bar is not None and not _dead(self.bar)):
                self._clear_ui()
            return
        want = self.usable()
        swapped = self.A.poll()                 # thống kê vừa đọc xong ở luồng nền
        if want and not self.A.ensure_async():  # lần đầu / vừa đổi cấu trúc trường: đang đọc lớp ở luồng nền —
            self._wait_ready()                  # chưa dựng nút, QGIS không đứng chờ
            return
        if swapped:
            self._cert_key = None
            QTimer.singleShot(0, self._update_bar)
        bar_ok = not S.opt("fa_bar") or (self.bar is not None and not _dead(self.bar))
        if S.opt("fa_buttons"):
            if not self.A.fields:       # lượt quét 1,5 giây chỉ cần danh sách trường, không dựng lại thống kê
                self.A.ensure()
            expected = sum(1 for n, _w in self._editor_widgets()
                           if self.A.fields.get(n) is not None and not self.A.fields[n].derived)
            btn_ok = len(self.buttons) == expected and not any(_dead(b) for b in self.buttons.values())
        else:
            btn_ok = not self.buttons
        has_ui = bool(self.buttons) or (self.bar is not None and not _dead(self.bar))
        if (want and not (bar_ok and btn_ok)) or (not want and has_ui):
            self.rebuild()

    def _wait_ready(self):
        """hẹn kiểm lại khi luồng nền đọc xong lớp (0,2 giây một lần, chỉ một hẹn mỗi lúc)."""
        if getattr(self, "_waiting", False):
            return
        self._waiting = True

        def again():
            self._waiting = False
            if getattr(self, "_removed", False) or not self.alive():
                return
            if self.A.bg_alive():
                self._wait_ready()
                return
            try:
                self.check()
            except RuntimeError:
                pass
            except Exception as e:  # noqa: BLE001
                _log_note("ui.form_assist:_wait_ready", e)

        QTimer.singleShot(200, again)

    def rebuild(self):
        if not self.alive():
            return
        self._clear_ui()
        if not S.opt("fa_on") or not self.usable():
            return
        if not self.A.ensure_async():           # thống kê chưa sẵn — dựng nút khi luồng nền đọc xong
            self._wait_ready()
            return
        try:
            if S.opt("fa_bar"):
                self._add_bar()
            if S.opt("fa_buttons"):
                self._add_buttons()
            self._update_bar()
        except Exception as e:  # noqa: BLE001
            _log_note("ui.form_assist:rebuild", e)

    # ---- ô của biểu mẫu
    def _editor_widgets(self) -> list:
        out = []
        try:
            kids = self.form.findChildren(QWidget)
        except RuntimeError:
            return out
        flds = self.layer.fields()
        for c in kids:
            try:
                if c.metaObject().className() != "QgsAttributeFormEditorWidget" or not TF.same(TF.owner_form(c),
                                                                                                self.form):
                    continue
                w = TF._cast(c, QgsAttributeFormEditorWidget)
                eww = w.editorWidget()
                if eww is None:
                    continue
                i = int(eww.fieldIdx())
                if 0 <= i < flds.count():
                    out.append((flds.at(i).name(), w))
            except (RuntimeError, TypeError, AttributeError):
                continue
        return out

    def editor_for(self, name):
        for n, w in self._editor_widgets():
            if n == name:
                return w
        return None

    def _add_buttons(self):
        self.A.ensure()
        for name, w in self._editor_widgets():
            fi = self.A.fields.get(name)
            if fi is None or fi.derived:
                continue
            lay = w.layout()
            if lay is None:
                continue
            b = _td_QToolButton(w)
            b.setObjectName(BTN)
            b.setText("▾")
            b.setAutoRaise(True)
            b.setFixedWidth(20)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setToolTip(f"Gợi ý cho {name}: bấm để chọn, không phải gõ")
            m = _td_QMenu(b)
            m.setToolTipsVisible(True)
            m.aboutToShow.connect(partial(self._fill_menu, m, name))
            b.setMenu(m)
            b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            lay.addWidget(b)
            self.buttons[name] = b
            if name in self.auto:
                self._mark_auto(name)

    # ---- thanh trên đầu biểu mẫu
    def _add_bar(self):
        lay = self.form.layout()
        if not isinstance(lay, QBoxLayout):
            return
        bar = QFrame(self.form)
        bar.setObjectName(BAR)
        bar.setStyleSheet(BAR_STYLE)
        hl = QHBoxLayout(bar)
        hl.setContentsMargins(4, 1, 4, 1)
        hl.setSpacing(2)
        lab = _td_QLabel("<b>Gợi ý</b>")
        lab.setToolTip("Forest and Parcel Toolkit: gợi ý điền thuộc tính theo hình lô, ranh xã, lớp khác đang mở, lô bên cạnh, danh mục "
                       "mã và giá trị hay dùng. Bấm ▾ cạnh từng ô để chọn.")
        hl.addWidget(lab)
        self.cert_btn = self._tb(hl, "Điền chắc chắn", self.fill_certain,
                                 "Chỉ điền ô đang trống bằng gợi ý chắc chắn (diện tích tính từ hình, xã / tỉnh theo "
                                 "ranh 2025, tiểu khu / khoảnh theo lớp ranh, số lô tiếp theo, thông tin theo chủ…)")
        nb = self._tb(hl, "Như lô bên cạnh", None, "Chép thông tin của lô bên cạnh theo nhóm trường (vị trí, lô rừng, "
                                                   "chủ, thửa) — mã lô và diện tích không chép")
        m = _td_QMenu(nb)
        m.setToolTipsVisible(True)
        m.aboutToShow.connect(partial(self._fill_nb_menu, m))
        nb.setMenu(m)
        nb.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.last_btn = self._tb(hl, "Như lần trước", self.fill_last, "Điền các ô đang trống như lần nhập trước "
                                                                      "(trong phiên QGIS này) — mã lô, diện tích, tọa "
                                                                      "độ không chép")
        self.last_btn.setVisible(not self.multi())
        self.undo_btn = self._tb(hl, "Hoàn lại", self.undo_auto, "Trả các ô vừa tự điền về như trước")
        self.undo_btn.setVisible(False)
        self.status = _td_QLabel("")
        self.status.setStyleSheet("color: #33691e;")
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        hl.addWidget(self.status, 1)
        gear = self._tb(hl, "⚙", None, "Tùy chọn gợi ý")
        gm = _td_QMenu(gear)
        gm.aboutToShow.connect(partial(self._fill_gear, gm))
        gear.setMenu(gm)
        gear.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        lay.insertWidget(1 if lay.count() > 1 else 0, bar)
        self.bar = bar

    @staticmethod
    def _tb(hl, text, slot, tip):
        b = _td_QToolButton()
        b.setText(text)
        b.setAutoRaise(True)
        b.setToolTip(tip)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if slot is not None:
            b.clicked.connect(slot)
        hl.addWidget(b)
        return b

    def _value_changed(self, *_a):
        # sửa nhiều lô — gợi ý không phụ thuộc chữ đang gõ: không tính lại sau mỗi phím (gây giật khi chọn cả lớp)
        if self.alive() and not self.multi() and S.opt("fa_on"):
            self._timer.start()

    def _sel_changed(self, *_a):
        if self.alive() and self.multi() and S.opt("fa_on") and self.cert_btn is not None:
            self._timer.start()

    def _update_bar(self):
        if not self.alive() or self.cert_btn is None or _dead(self.cert_btn):
            return
        key = None
        if self.multi():
            try:
                key = (tuple(sorted(self.layer.selectedFeatureIds())), getattr(self.A, "gen", 0))
            except RuntimeError:
                return
            if key == getattr(self, "_cert_key", None):
                return
            if len(key[0]) > MULTI_AUTO:        # vùng chọn lớn — không tự tính, bấm mới tính
                self._cert_key, self._cert = key, {}
                self.cert_btn.setText("Điền chắc chắn…")
                self.cert_btn.setEnabled(True)
                self.cert_btn.setToolTip(f"Đang chọn {len(key[0]):,} lô: bấm để tính rồi điền các ô trống chắc chắn "
                                         "(có thể mất vài giây). Hộp không tự tính để mở nhanh.".replace(",", "."))
                return
        try:
            cert = self.A.certain(self.ctx())
        except Exception as e:  # noqa: BLE001
            _log_note("ui.form_assist:_update_bar", e)
            cert = {}
        self._cert_key = key
        self._cert = cert
        self.cert_btn.setText(f"Điền chắc chắn ({len(cert)})")
        self.cert_btn.setEnabled(bool(cert))
        if cert:
            lines = [f"{n} ← {s.label} ({s.note or FS.SOURCE_NAMES.get(s.source, s.source)})" for n, s in cert.items()]
            self.cert_btn.setToolTip("Điền các ô đang trống:\n" + "\n".join(lines[:20]))

    def say(self, text: str):
        if self.status is not None and not _dead(self.status):
            fm = self.status.fontMetrics()
            self.status.setText(fm.elidedText(text, Qt.TextElideMode.ElideRight, max(120, self.status.width() or 300)))
            self.status.setToolTip(text)
        elif self.mgr.iface is not None:
            try:
                _tdbar(self.mgr.iface.messageBar()).pushInfo(TITLE, text)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.form_assist:FormHelper.say", _td_e)

    # ---- bối cảnh
    def ctx(self) -> FS.Ctx:
        lyr = self.layer
        names = lyr.fields().names()
        if self.multi():
            sel = sorted(lyr.selectedFeatureIds())[:3000]
            key = (tuple(sel), getattr(self.A, "gen", 0))
            cached = getattr(self, "_ctx_cache", None)
            if cached is not None and cached[0] == key:
                return cached[1]
            # chỉ lấy lô CÒN trong lớp — vùng chọn có thể giữ mã đã xóa (lớp cùng tệp nạp hai lần…); ghi vào mã
            # không còn làm QGIS lưu lỗi “Feature … for attribute update not found” và bỏ dở việc lưu lô mới.
            fids, geoms = [], {}
            if sel:
                req = QgsFeatureRequest().setFilterFids(sel).setNoAttributes()
                for f in lyr.getFeatures(req):
                    fids.append(f.id())
                    if f.hasGeometry() and not f.geometry().isEmpty():
                        geoms[f.id()] = QgsGeometry(f.geometry())
            u = None
            if geoms:
                try:
                    u = QgsGeometry.unaryUnion(list(geoms.values())[:300])
                except Exception as _td_e:  # noqa: BLE001
                    _log_note("ui.form_assist:FormHelper.ctx", _td_e)
                    u = None
            ctx = FS.Ctx(u, None, {}, fids, geoms)
            self._ctx_cache = (key, ctx)
            return ctx
        try:
            f = self.form.currentFormFeature()
        except (AttributeError, RuntimeError):
            f = self.form.feature()
        base = self.form.feature()
        vals = {}
        try:
            attrs = f.attributes()
            vals = {n: attrs[i] for i, n in enumerate(names) if i < len(attrs)}
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.form_assist:FormHelper.ctx", _td_e)
        fid = base.id() if base.isValid() and base.id() >= 0 else None
        g = QgsGeometry(base.geometry()) if base.hasGeometry() else None
        if (g is None or g.isEmpty()) and fid is not None:
            try:
                ff = lyr.getFeature(fid)
                g = QgsGeometry(ff.geometry()) if ff.hasGeometry() else None
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.form_assist:FormHelper.ctx", _td_e)
                g = None
        return FS.Ctx(g, fid, vals)

    # ---- ghi giá trị
    def set_value(self, name, value, *_a) -> bool:
        try:
            self.form.changeAttribute(name, value)
            return True
        except Exception as e:  # noqa: BLE001
            _log_note("ui.form_assist:set_value", e)
            return False

    def _apply_action(self, name, sug, *_a):
        self.apply(name, sug)

    def apply(self, name, sug: FS.Sug):
        if sug.per:
            self.apply_per(name, sug)
            return
        if self.set_value(name, sug.value):
            self.auto.pop(name, None)
            self._unmark(name)
            fi = self.A.fields.get(name)
            shown = "" if fi is not None and fi.personal else f" = {sug.label}"
            self.say(f"Đã điền {name}{shown}")

    def apply_per(self, name, sug: FS.Sug):
        """Sửa nhiều lô: mỗi lô một giá trị, ghi thẳng vào lớp trong một lệnh hoàn tác."""
        lyr = self.layer
        i = lyr.fields().indexOf(name)
        if i < 0 or not sug.per:
            return
        from ..core import edit_guard as EG

        alive = set(EG.existing_fids(lyr, list(sug.per)))     # không ghi vào lô không còn trong lớp
        lyr.beginEditCommand(f"Forest and Parcel Toolkit: điền {name} cho từng lô")
        try:
            n = 0
            for fid, v in sug.per.items():
                if v is None or fid not in alive:
                    continue
                if lyr.changeAttributeValue(fid, i, v):
                    n += 1
            lyr.endEditCommand()
        except Exception as e:  # noqa: BLE001
            lyr.destroyEditCommand()
            self.say(f"Không ghi được: {e}")
            return
        w = self.editor_for(name)
        if w is not None:
            try:
                first = next(iter(sug.per.values()))
                w.initialize(first, len(set(map(str, sug.per.values()))) > 1)
            except Exception as e:  # noqa: BLE001
                _log_note("ui.form_assist:apply_per", e)
        self.say(f"Đã ghi {name} riêng cho {n} lô (Ctrl+Z trên lớp để bỏ)")

    def _mark_auto(self, name):
        b = self.buttons.get(name)
        if b is None or _dead(b):
            return
        old, sug = self.auto[name]
        b.setText("✓")
        b.setStyleSheet(OK_STYLE)
        b.setToolTip(f"Tự điền: {sug.label} ({sug.note or FS.SOURCE_NAMES.get(sug.source, sug.source)}). Bấm để "
                     "chọn giá trị khác.")

    def _unmark(self, name):
        b = self.buttons.get(name)
        if b is None or _dead(b):
            return
        b.setText("▾")
        b.setStyleSheet("")
        b.setToolTip(f"Gợi ý cho {name}: bấm để chọn, không phải gõ")

    # ---- các nút trên thanh
    def fill_certain(self, *_a, auto: bool = False):
        if not self.usable():
            return []
        n_sel = len(self.layer.selectedFeatureIds()) if self.multi() else 1
        big = n_sel > MULTI_AUTO
        if big:
            self.say(f"Đang tính cho {n_sel:,} lô…".replace(",", "."))
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ctx = self.ctx()
            cert = self.A.certain(ctx)
        finally:
            if big:
                QApplication.restoreOverrideCursor()
        done = []
        for name, sug in cert.items():
            if sug.per:
                self.apply_per(name, sug)
                done.append(name)
                continue
            if self.set_value(name, sug.value):
                self.auto[name] = (ctx.values.get(name), sug)
                self._mark_auto(name)
                done.append(name)
        if done:
            if self.multi():
                QTimer.singleShot(0, self._update_bar)      # đếm lại ô chắc chắn sau khi đã điền
            if self.undo_btn is not None and not _dead(self.undo_btn):
                self.undo_btn.setVisible(any(n in self.auto for n in done))
            self.say(("Đã tự điền " if auto else "Đã điền ") + f"{len(done)} ô chắc chắn: " + ", ".join(done) +
                     (" — xem lại trước khi bấm OK" if auto else ""))
        elif not auto:
            self.say("Không có ô trống nào có gợi ý chắc chắn")
        return done

    def auto_fill(self):
        if self._did_auto or not self.alive():
            return
        self._did_auto = True
        try:
            self.fill_certain(auto=True)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.form_assist:auto_fill", e)

    def undo_auto(self, *_a):
        n = 0
        for name, (old, _s) in list(self.auto.items()):
            if self.set_value(name, old):
                n += 1
            self._unmark(name)
        self.auto = {}
        if self.undo_btn is not None and not _dead(self.undo_btn):
            self.undo_btn.setVisible(False)
        self.say(f"Đã trả {n} ô về như trước")

    def fill_last(self, *_a):
        if self.multi():
            return
        if not self.A.last:
            self.say("Chưa có lần nhập trước trong phiên này")
            return
        ctx = self.ctx()
        vals = self.A.copy_from(self.A.last, set(FS.GROUP_NAMES))
        n = 0
        for name, v in vals.items():
            if not self.A.is_blank(name, ctx.values.get(name)) and not self.multi():
                continue
            if self.set_value(name, v):
                n += 1
        self.say(f"Đã điền {n} ô như lần trước (ô đã có giữ nguyên)" if n else "Các ô đã có giá trị — không điền gì")

    def copy_from(self, attrs: dict, groups: set, *_a):
        vals = self.A.copy_from(attrs, groups)
        n = sum(1 for name, v in vals.items() if self.set_value(name, v))
        self.say(f"Đã chép {n} ô: " + ", ".join(FS.GROUP_NAMES[g].split(" (")[0] for g in groups if g in FS.GROUP_NAMES))

    def _saved(self, feature):
        try:
            names = self.layer.fields().names()
            self.A.remember({n: feature.attribute(n) for n in names}, feature.id())
        except Exception as e:  # noqa: BLE001
            _log_note("ui.form_assist:_saved", e)

    # ---- menu
    def _fill_menu(self, m: QMenu, name: str):
        m.clear()
        mode = str(S.opt("fa_sort") or "value")
        try:
            ctx = self.ctx()
            sugs = self.A.suggestions(name, ctx, limit=40 if mode == "value" else FS.SCORE_MAX)
            fi = self.A.fields.get(name)
            counts = {k: n for k, _raw, n in self.A.stats.get(name, [])}
        except Exception as e:  # noqa: BLE001
            _log_note("ui.form_assist:_fill_menu", e)
            m.addAction("Không lấy được gợi ý").setEnabled(False)
            return
        if fi is not None and fi.codes is not None:
            a = m.addAction(f"Danh mục: {fi.codes[1]} (Sổ tay kiểm kê rừng)")
            a.setEnabled(False)
            m.addSeparator()
        if not sugs:
            if fi is not None and (fi.personal or fi.role in ("idno", "birth")):
                m.addAction("Ghi chủ rừng / chủ hộ trước: gợi ý theo các lô khác của chủ đó").setEnabled(False)
            else:
                m.addAction("Chưa có gợi ý cho ô này").setEnabled(False)
        # gợi ý theo ngữ cảnh (lô bên cạnh, theo chủ, tính từ hình, lần trước…) lên đầu; các giá trị xếp từ nhỏ
        # đến lớn / A → Z (Cài đặt hoặc ⚙ trên thanh gợi ý: “Hay dùng trước” = thứ tự cũ)
        top, vals = FS.menu_order(sugs, mode, counts)
        in_top = {id(x) for x in top}
        for k, s in enumerate(top):
            self._add_sug(m, name, s, bold=k == 0 and s.score >= 0.6)
        if top and vals:
            m.addSeparator()
            m.addAction(self._list_title(vals)).setEnabled(False)
        for k, s in enumerate(vals):
            note = None
            if id(s) in in_top:          # giá trị đã có trong lớp, cũng đứng đúng chỗ trong dãy xếp: ghi số lô
                n = counts.get(FS.value_key(s.value))
                note = f"{n} lô" if n else None
            self._add_sug(m, name, s, note=note, bold=not top and mode != "value" and k == 0 and s.score >= 0.6)
        m.addSeparator()
        if fi is not None and not fi.unique and len(self.A.stats.get(name, [])) > 8:
            n = len(self.A.stats.get(name, []))
            m.addAction(f"Tìm trong {n} giá trị đã có…", partial(self.pick_value, name))
        if fi is not None and fi.role == "lo" and self.mgr.hub is not None and hasattr(self.mgr.hub, "open_lotnum"):
            m.addAction("Đánh số lô cho cả lớp…", partial(self.mgr.hub.open_lotnum, self.layer))
        if fi is not None:
            m.addAction("Để trống ô này", partial(self.set_value, name, None))

    def _add_sug(self, m: QMenu, name: str, s, note=None, bold=False):
        note = note or s.note or FS.SOURCE_NAMES.get(s.source, s.source)
        a = _td_QAction(f"{s.label}\t{note}", m)
        a.setToolTip(f"{FS.SOURCE_NAMES.get(s.source, s.source)} · độ tin cậy {s.score:.2f}" +
                     (" (chắc chắn)" if s.certain else ""))
        if bold:
            f = QFont(a.font())
            f.setBold(True)
            a.setFont(f)
        a.triggered.connect(partial(self._apply_action, name, s))
        m.addAction(a)
        return a

    @staticmethod
    def _list_title(vals) -> str:
        kinds = {VS.value_key(x.value, x.label)[0] for x in vals}
        if kinds <= {0, 1}:
            return "Các giá trị · từ nhỏ đến lớn"
        if kinds <= {2, 3}:
            return "Các giá trị · A → Z"
        return "Các giá trị · từ nhỏ đến lớn, A → Z"

    def _fill_nb_menu(self, m: QMenu):
        m.clear()
        try:
            ctx = self.ctx()
            nbs = self.A.neighbours(ctx, 8)
            groups = self.A.groups_of()
        except Exception as e:  # noqa: BLE001
            _log_note("ui.form_assist:_fill_nb_menu", e)
            nbs, groups = [], {}
        if not nbs:
            m.addAction("Không có lô nào gần (trong khoảng 60 m)").setEnabled(False)
            return
        for nb in nbs:
            sm = m.addMenu(nb.label)
            sm.setToolTipsVisible(True)
            allg = {g for g in groups if g in FS.GROUP_NAMES}
            a = sm.addAction("Chép tất cả (trừ mã lô, diện tích, tọa độ)", partial(self.copy_from, nb.attrs, allg))
            a.setToolTip(", ".join(n for g in allg for n in groups.get(g, [])))
            sm.addSeparator()
            for g, title in FS.GROUP_NAMES.items():
                if not groups.get(g):
                    continue
                a = sm.addAction(f"Chép {title[0].lower() + title[1:]}", partial(self.copy_from, nb.attrs, {g}))
                a.setToolTip(", ".join(groups[g]))

    def _fill_gear(self, m: QMenu):
        m.clear()
        for key, text in (("fa_auto_new", "Tự điền ô chắc chắn khi vẽ lô mới"),
                          ("fa_buttons", "Hiện nút ▾ cạnh từng ô"),
                          ("fa_overlay", "Dùng lớp khác đang mở để gợi ý (ranh tiểu khu, khoảnh, xã…)")):
            a = m.addAction(text)
            a.setCheckable(True)
            a.setChecked(bool(S.opt(key)))
            a.toggled.connect(partial(self._set_opt, key))
        a = m.addAction("Xếp giá trị từ nhỏ đến lớn (A → Z)")    # ; bỏ tích: hay dùng trước (thứ tự cũ)
        a.setCheckable(True)
        a.setChecked(str(S.opt("fa_sort") or "value") == "value")
        a.toggled.connect(self._set_sort)
        m.addSeparator()
        m.addAction("Tắt gợi ý trên biểu mẫu", self._turn_off)

    def _set_opt(self, key, on, *_a):
        S.set_opt(key, bool(on))
        self.mgr.refresh_options()

    def _set_sort(self, on, *_a):
        S.set_opt("fa_sort", "value" if on else "score")

    def _turn_off(self, *_a):
        hub = self.mgr.hub
        if hub is not None and hasattr(hub, "set_form_assist"):
            hub.set_form_assist(False, quiet=True)
        else:
            S.set_opt("fa_on", False)
            self.mgr.refresh_options()
        if self.mgr.iface is not None:
            _tdbar(self.mgr.iface.messageBar()).pushInfo(TITLE, "Đã tắt gợi ý trên biểu mẫu. Bật lại: tích ô “Gợi ý” trên dòng "
                                                        "Actions của hộp thuộc tính, hoặc menu Lớp bản đồ ▸ Gợi ý điền "
                                                        "thuộc tính.")

    def pick_value(self, name, *_a):
        rows = FS.all_values_sorted(self.A.all_values(name), str(S.opt("fa_sort") or "value"))
        d = ValuePicker(self.form.window(), name, rows)
        if d.exec() and d.value is not ValuePicker.NONE:
            self.set_value(name, d.value)
            self.say(f"Đã điền {name}")


# ================================================================== hộp tìm giá trị
class ValuePicker(_td_QDialog):
    NONE = object()

    def __init__(self, parent, name: str, rows: list):
        super().__init__(parent)
        self.setWindowTitle(f"Chọn giá trị cho {name} — {TITLE}")
        self.resize(420, 480)
        self.value = self.NONE
        v = QVBoxLayout(self)
        self.q = QLineEdit()
        self.q.setPlaceholderText("Gõ vài chữ (không cần dấu)…")
        v.addWidget(self.q)
        self.lst = QListWidget()
        v.addWidget(self.lst, 1)
        for lab, raw, n in rows:
            it = QListWidgetItem(f"{lab}    ({n} lô)")
            it.setData(Qt.ItemDataRole.UserRole, raw)
            it.setData(Qt.ItemDataRole.UserRole + 1, FP.norm(lab))
            self.lst.addItem(it)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Điền")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.q.textChanged.connect(self._filter)
        self.lst.itemDoubleClicked.connect(self._ok)
        if self.lst.count():
            self.lst.setCurrentRow(0)

    def _filter(self, text):
        k = FP.norm(text)
        first = None
        for i in range(self.lst.count()):
            it = self.lst.item(i)
            hide = bool(k) and k not in (it.data(Qt.ItemDataRole.UserRole + 1) or "")
            it.setHidden(hide)
            if not hide and first is None:
                first = it
        if first is not None:
            self.lst.setCurrentItem(first)

    def _ok(self, *_a):
        it = self.lst.currentItem()
        if it is not None and not it.isHidden():
            self.value = it.data(Qt.ItemDataRole.UserRole)
            self.accept()


# chỉ để kiểm thử: chế độ biểu mẫu
MODES = {"add": ADD, "multi": TF.MULTI, "single": TF._mode("SingleEditMode")}
