"""Chữ TCVN3 → Unicode trên biểu mẫu: hộp Feature Attributes (cả “Modify Attributes of Selected Features”) và dạng
biểu mẫu (Form view) của bảng thuộc tính — gồm biểu mẫu bên phải và danh sách đối tượng bên trái.

Trạng thái bật/tắt là của lớp (LayerState trong attr_unicode): tích ở hộp biểu mẫu hay ở bảng thì mọi chỗ cùng chuyển.

Cách làm an toàn dữ liệu cho ô nhập chữ:
- Ô nhập gốc của QGIS (QgsFilterLineEdit do QGIS quản lý) LUÔN giữ giá trị TCVN3. Plugin ẩn nó và đặt vào đúng chỗ một ô
  “đại diện” hiện chữ Unicode.
- Người dùng gõ vào ô đại diện; plugin đổi chữ vừa gõ về TCVN3 rồi đặt vào ô gốc như thể người dùng gõ ở đó, nên QGIS
  kiểm ràng buộc, lưu, Undo… như thường và chỉ nhận giá trị TCVN3. Gõ rồi trả về đúng chữ cũ: ô gốc nhận lại đúng
  từng byte cũ.
- Sửa nhiều đối tượng một lúc (Modify Attributes of Selected Features): chỉ chuyển giá trị sang ô gốc khi gõ xong ô
  (rời ô, Enter), để ô không bị đánh dấu “đã sửa” với giá trị dở dang rồi ghi cho mọi đối tượng đã chọn. Không gõ gì
  thì không ô nào bị đánh dấu sửa.
- Ký tự TCVN3 không có (ñ, ©, chữ Hán…): ô đại diện báo đỏ, ô gốc giữ giá trị cũ, không ghi.
- Bỏ tích: gỡ ô đại diện, hiện lại ô gốc.
Danh sách bên trái dạng biểu mẫu: biểu thức hiển thị được bọc tạm trong tcvn3_unicode() trên mô hình của danh sách
(không ghi vào cấu hình lớp)."""
from __future__ import annotations

import unicodedata

from qgis.core import Qgis
from qgis.gui import (QgsAttributeDialog, QgsAttributeEditorContext, QgsAttributeForm, QgsAttributeFormEditorWidget,
                      QgsFeatureListModel, QgsFilterLineEdit, QgsMessageBar)
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEvent, QObject, Qt, QTimer
from qgis.PyQt.QtWidgets import (QApplication, QBoxLayout, QCheckBox, QDialogButtonBox, QGridLayout,
                                 QHBoxLayout, QLineEdit, QMenuBar, QToolTip, QWidget)

from ..core import safe as K
from ..core import vnenc as V
from .attr_unicode import CHECKBOX_TEXT, TITLE, _guard, log
from ..core.log import note as _log_note
from ..i18n.qtx import QCheckBox as _td_QCheckBox
from ..i18n.qtx import tbar as _tdbar

FORM_DIALOG_CLASS = "QgsAttributeDialog"
SELECT_DIALOG_CLASS = "QgsSelectByFormDialog"  # hộp “Select Features by Value” (F3): biểu mẫu ở chế độ tìm
MARK_FORM = "tindong_tcvn3_form"
PROXY_NAME = "tdpub_tcvn3_proxy"
WRAP = "tcvn3_unicode({})"
ERR_STYLE = "QLineEdit { border: 1px solid #d32f2f; background: #fdecea; }"


def _mode(name: str):
    C = QgsAttributeEditorContext
    m = getattr(C, name, None)
    return m if m is not None else getattr(getattr(C, "Mode", None), name, None)


MULTI = _mode("MultiEditMode")
SEARCH_MODES = tuple(m for m in (_mode("SearchMode"), _mode("AggregateSearchMode")) if m is not None)


def same(a, b) -> bool:
    if a is None or b is None:
        return False
    try:
        return sip.unwrapinstance(a) == sip.unwrapinstance(b)
    except (TypeError, RuntimeError):
        return False


def _cast(w, cls):
    return w if isinstance(w, cls) else sip.cast(w, cls)


def _dead(o) -> bool:
    try:
        return o is None or sip.isdeleted(o)
    except RuntimeError:
        return True


def is_form_dialog(w) -> bool:
    try:
        return w is not None and not sip.isdeleted(w) and bool(w.inherits(FORM_DIALOG_CLASS)
                                                               or w.inherits(SELECT_DIALOG_CLASS))
    except (RuntimeError, AttributeError):
        return False


def form_dialogs() -> list:
    """Các hộp Feature Attributes đang hiện (là cửa sổ riêng)."""
    out = []
    for w in QApplication.topLevelWidgets():
        try:
            if w.isVisible() and is_form_dialog(w):
                out.append(w)
        except RuntimeError:
            continue
    return out


def _forms_in(parent) -> list:
    try:
        return [_cast(c, QgsAttributeForm) for c in parent.findChildren(QWidget)
                if c.metaObject().className() == "QgsAttributeForm"]
    except RuntimeError:
        return []


def dialog_form(dlg):
    """Biểu mẫu chính của một hộp Feature Attributes (hoặc hộp Select Features by Value)."""
    try:
        if dlg.inherits(FORM_DIALOG_CLASS):  # chỉ ép kiểu khi đúng là QgsAttributeDialog
            f = _cast(dlg, QgsAttributeDialog).attributeForm()
            if f is not None:
                return _cast(f, QgsAttributeForm)
    except (TypeError, RuntimeError, AttributeError):
        pass
    forms = _forms_in(dlg)
    return forms[0] if forms else None


# ---------- hộp ô tích chung ở cuối dòng “Actions” (2.1.2: “Gợi ý” và “TCVN3 → Unicode” cùng một chỗ) ----------
CORNER = "tdpub_form_corner"


def corner_box(dlg, create: bool = True):
    """Hộp chung chứa các ô tích của plugin trên hộp Feature Attributes; None nếu không đặt được."""
    if _dead(dlg):
        return None
    try:
        for w in dlg.findChildren(QWidget, CORNER):
            if not _dead(w):
                return w
    except RuntimeError:
        return None
    if not create:
        return None
    box = QWidget()
    box.setObjectName(CORNER)
    hl = QHBoxLayout(box)
    hl.setContentsMargins(6, 0, 6, 0)
    hl.setSpacing(14)
    hl.addStretch(1)      # hộp không có dòng “Actions”: các ô dồn về bên phải như ở góc dòng “Actions”
    mb = dlg.findChild(QMenuBar)
    lay = dlg.layout()
    if mb is not None and mb.isVisibleTo(dlg):
        mb.setCornerWidget(box, Qt.Corner.TopRightCorner)  # cuối dòng “Actions”
        box.show()
    elif lay is not None and lay.menuBar() is None:
        lay.setMenuBar(box)  # hộp không có dòng “Actions” (lớp không có hành động): đặt ở đầu hộp
    elif isinstance(lay, QGridLayout):
        lay.addWidget(box, lay.rowCount(), 0, 1, max(1, lay.columnCount()))
    elif lay is not None:
        lay.addWidget(box)
    else:
        box.deleteLater()
        return None
    return box


def _relayout(box):
    """QMenuBar không tự đo lại góc khi hộp góc thêm / bớt ô: đặt lại góc để dòng “Actions” chia chỗ lại."""
    try:
        box.adjustSize()
        mb = box.parentWidget()
        if isinstance(mb, QMenuBar) and mb.cornerWidget(Qt.Corner.TopRightCorner) is box:
            mb.setCornerWidget(box, Qt.Corner.TopRightCorner)
    except RuntimeError:
        pass


def add_to_corner(dlg, widget, first: bool = False):
    """Đặt một ô tích vào hộp chung (first: bên trái các ô đã có). Trả về hộp, hoặc None nếu không đặt được."""
    box = corner_box(dlg)
    if box is None:
        return None
    hl = box.layout()
    widget.setParent(box)
    if first:
        hl.insertWidget(1 if hl.count() and hl.itemAt(0).spacerItem() is not None else 0, widget)
    else:
        hl.addWidget(widget)
    widget.show()
    _relayout(box)
    return box


def drop_from_corner(widget):
    """Gỡ một ô tích khỏi hộp chung; hộp không còn ô nào thì gỡ luôn hộp."""
    if _dead(widget):
        return
    try:
        box = widget.parentWidget()
        widget.hide()
        widget.setParent(None)
        widget.deleteLater()
        if _dead(box) or box.objectName() != CORNER:
            return
        if any(not _dead(c) for c in box.findChildren(QCheckBox)):   # còn ô tích khác trong hộp
            _relayout(box)
            return
        mb = box.parentWidget()
        if isinstance(mb, QMenuBar) and mb.cornerWidget(Qt.Corner.TopRightCorner) is box:
            try:
                mb.setCornerWidget(None, Qt.Corner.TopRightCorner)
            except TypeError:
                pass
        box.hide()
        box.deleteLater()
    except RuntimeError:
        pass


def dual_view_form(dv, layer):
    """Biểu mẫu của dạng biểu mẫu (Form view) trong một bảng thuộc tính (bỏ qua biểu mẫu con của quan hệ)."""
    for f in _forms_in(dv):
        try:
            if f.layer() is not None and f.layer().id() == layer.id():
                return f
        except RuntimeError:
            continue
    return None


def owner_form(w):
    """Biểu mẫu gần nhất chứa widget (để bỏ qua ô của biểu mẫu con lồng trong biểu mẫu chính)."""
    try:
        p, n = w.parentWidget(), 0
        while p is not None and n < 80:
            if p.inherits("QgsAttributeForm"):
                return p
            p, n = p.parentWidget(), n + 1
    except RuntimeError:
        pass
    return None


def form_line_edits(form) -> list:
    """[(ô nhập chữ một dòng của QGIS, chỉ số trường)] trong biểu mẫu (không gồm biểu mẫu con)."""
    out = []
    try:
        kids = form.findChildren(QWidget)
    except RuntimeError:
        return out
    for c in kids:
        try:
            if c.metaObject().className() != "QgsAttributeFormEditorWidget" or not same(owner_form(c), form):
                continue
            eww = _cast(c, QgsAttributeFormEditorWidget).editorWidget()
            if eww is None:
                continue
            w = eww.widget()
            if w is None or not w.inherits("QLineEdit") or w.objectName() == PROXY_NAME:
                continue
            out.append((_cast(w, QLineEdit), int(eww.fieldIdx())))
        except (RuntimeError, TypeError, AttributeError):
            continue
    return out


class _Proxy(QObject):
    """Ô đại diện hiện chữ Unicode cho MỘT ô nhập chữ TCVN3 của QGIS."""

    def __init__(self, fp, le, fi: int):
        super().__init__(fp)
        self.fp, self.st, self.le, self.fi = fp, fp.st, le, fi
        self.name = fp.layer.fields().at(fi).name()
        self.flt = _cast(le, QgsFilterLineEdit) if le.inherits("QgsFilterLineEdit") else None
        parent = le.parentWidget()
        lay = parent.layout() if parent is not None else None
        idx = lay.indexOf(le) if lay is not None else -1
        if idx < 0 or not isinstance(lay, (QBoxLayout, QGridLayout)):
            raise ValueError(f"không đặt được ô đại diện cho «{self.name}»")
        px = QgsFilterLineEdit(parent)
        px.setObjectName(PROXY_NAME)
        if self.flt is not None:
            px.setNullValue(self.flt.nullValue())
            px.setShowClearButton(self.flt.showClearButton())
        px.setSizePolicy(le.sizePolicy())
        px.setMinimumSize(le.minimumSize())
        px.setMaximumSize(le.maximumSize())
        px.setAlignment(le.alignment())
        px.setFont(le.font())
        if isinstance(lay, QBoxLayout):
            lay.insertWidget(idx, px, lay.stretch(idx))
        else:
            r, c, rs, cs = lay.getItemPosition(idx)
            lay.addWidget(px, r, c, rs, cs)
        self.lay, self.px = lay, px
        try:
            QWidget.setTabOrder(le, px)
        except RuntimeError:
            pass
        self.orig = self.raw = le.text()   # giá trị QGIS đặt gần nhất / giá trị đang ở ô gốc
        self.orig_shown = self.shown = ""
        self._pushing = False
        self._pending = False
        self._error = ""
        self._removed = False
        # bạn gõ ngay khi hộp vừa mở, trước khi ô đại diện kịp gắn (chữ đang ở ô gốc là chữ bạn gõ); ô gốc đang
        # có tiêu điểm thì chuyển tiêu điểm sang ô đại diện, giữ chỗ con trỏ — trước đây ô gốc ẩn đi, tiêu điểm nhảy sang
        # ô khác và chữ gõ tiếp vào nhầm chỗ
        typed = bool(le.isModified())
        had_focus = le.hasFocus()
        cur = le.cursorPosition()
        le.textChanged.connect(self._le_changed)
        px.textEdited.connect(self._px_edited)
        px.editingFinished.connect(self._px_finished)
        px.cleared.connect(self._px_cleared)
        le.installEventFilter(self)
        self._display(le.text(), from_qgis=True)
        if typed:
            base = self._loaded_value()
            if base is not None:
                self.orig = base
                b = base if (not base or self._is_null_text(base)) else self.st.show_text(base)
                self.orig_shown = unicodedata.normalize("NFC", b) if isinstance(b, str) else ""
            else:
                self.orig, self.orig_shown = None, None
            self._commit(self.px.text(), final=False)
        self._mirror()
        self.update_visibility()
        if had_focus and self.use_proxy() and not _dead(px):
            px.setFocus(Qt.FocusReason.OtherFocusReason)
            px.setCursorPosition(min(cur, len(px.text())))

    def _loaded_value(self):
        """Giá trị QGIS nạp vào ô này (trước khi bạn gõ), dạng chữ như ô gốc hiện; None nếu không biết (sửa nhiều)."""
        try:
            if self._multi():
                return None
            f = self.fp.form.feature()
            if f is None or not f.isValid():
                return None
            v = f.attribute(self.fi)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.tcvn_forms:_Proxy._loaded_value", _td_e)
            return None
        if isinstance(v, str):
            return v
        if self.flt is not None:
            try:
                from qgis.core import NULL as _NULL

                if v is None or v == _NULL:
                    return self.flt.nullValue()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.tcvn_forms:_Proxy._loaded_value/null", _td_e)
        return None

    # ---------- hiển thị ----------
    def _is_null_text(self, text) -> bool:
        return self.flt is not None and text == self.flt.nullValue()

    def _display(self, raw, from_qgis: bool):
        shown = raw if (not raw or self._is_null_text(raw)) else self.st.show_text(raw)
        shown = unicodedata.normalize("NFC", shown) if isinstance(shown, str) else ""
        self.shown = shown
        if from_qgis:
            self.orig_shown = shown
        self.px.setText(shown)   # setText không phát textEdited: không bị coi là người dùng gõ
        self.px.setModified(False)
        self.px.setPlaceholderText(self.le.placeholderText())

    def _mirror(self):
        if self._removed or _dead(self.le) or _dead(self.px):
            return
        le, px = self.le, self.px
        px.setReadOnly(le.isReadOnly())
        px.setFrame(le.hasFrame())
        px.setEnabled(le.isEnabled())
        px.setStyleSheet(ERR_STYLE if self._error else le.styleSheet())
        px.setToolTip(K.tip(self._error) if self._error else le.toolTip())
        px.setPlaceholderText(le.placeholderText())

    def use_proxy(self) -> bool:
        """Ô đại diện chỉ thay ô gốc khi được phép sửa bằng Unicode, hoặc khi ô chỉ để xem (lớp không ở chế độ sửa)."""
        return bool(self.fp.mgr.opts.get("edit_unicode", True)) or self.le.isReadOnly()

    def update_visibility(self):
        if self._removed or _dead(self.le) or _dead(self.px):
            return
        if self.use_proxy():
            self.le.hide()
            self.px.show()
        else:
            if self._pending:
                self._px_finished()
            self.px.hide()
            self.le.show()

    def eventFilter(self, obj, ev):  # noqa: N802
        try:
            t = ev.type()
            if t in (QEvent.Type.ReadOnlyChange, QEvent.Type.EnabledChange, QEvent.Type.StyleChange,
                     QEvent.Type.ToolTipChange, QEvent.Type.FontChange):
                QTimer.singleShot(0, self._after_le_change)  # QGIS đổi khung ngay sau khi đổi chỉ-đọc
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.tcvn_forms:_Proxy.eventFilter", _td_e)
        return False

    @_guard
    def _after_le_change(self):
        self._mirror()
        self.update_visibility()

    def _set_error(self, why: str):
        self._error = why or ""
        self._mirror()
        if why and not _dead(self.px):
            try:
                QToolTip.showText(self.px.mapToGlobal(self.px.rect().bottomLeft()), K.tip(why), self.px)
            except RuntimeError:
                pass

    # ---------- đồng bộ ----------
    def _multi(self) -> bool:
        try:
            return MULTI is not None and self.fp.form.mode() == MULTI
        except RuntimeError:
            return False

    @_guard
    def _le_changed(self, text):
        if self._pushing or self._removed:
            return
        self.orig = self.raw = text   # QGIS đặt giá trị mới (đổi đối tượng, đặt lại, sau khi lưu…)
        self._pending = False
        self._error = ""
        self._display(text, from_qgis=True)
        self._mirror()

    def _push(self, raw: str):
        self._pushing = True
        try:
            self.le.setText(raw)   # như người dùng gõ vào ô gốc: QGIS ghi nhận thay đổi theo cách của nó
        finally:
            self._pushing = False
        self.raw = raw

    def _encode(self, text: str):
        """Chữ trên ô đại diện → (giá trị cho ô gốc, lý do nếu không đổi được)."""
        if self._is_null_text(text) or not text:
            return text, ""
        nfc = unicodedata.normalize("NFC", text)
        if self.orig_shown is not None and nfc == self.orig_shown and self.orig is not None:
            return self.orig, ""  # trả về đúng chữ ban đầu: giữ nguyên từng byte cũ
        if isinstance(self.orig, str) and V.has_unicode_vn(self.orig) and not self.fp.mgr.opts.get("input", True):
            return nfc, ""  # ô này vốn đã là Unicode (cột lẫn hai bảng mã), tắt “tự ghi TCVN3”: giữ Unicode như trước
        from ..core import tcvn_input as TI

        return TI.encode_for_column(nfc, self.st.codec, self.fp.layer.id())

    def _commit(self, text: str, final: bool) -> bool:
        raw_new, why = self._encode(text)
        if raw_new is None:
            self._set_error(f"Ký tự không có trong bảng mã TCVN3: {why}" if why else "Không đổi được sang TCVN3")
            if not self._multi() and self.orig is not None and self.le.text() != self.orig:
                self._push(self.orig)  # không để ô gốc giữ chữ gõ dở
            if final:
                self.fp.warn(f"Không ghi ô «{self.name}»: {why}. Ô giữ giá trị cũ.")
                self._error = ""
                self._display(self.le.text(), from_qgis=False)
                self._mirror()
            return False
        if self._error:
            self._set_error("")
        if raw_new != self.le.text():
            self._push(raw_new)
        self.shown = unicodedata.normalize("NFC", text) if text else text
        return True

    @_guard
    def _px_edited(self, text):
        # sửa nhiều đối tượng cũng chuyển ngay như gõ vào ô gốc. Trước đây chờ gõ xong ô mới chuyển: bạn đổi vùng
        # chọn (nhấp lô khác) trước khi ô mất tiêu điểm thì QGIS không thấy thay đổi, chữ gõ mất / không vào đủ các lô.
        self._commit(text, final=False)

    @_guard
    def _px_finished(self):
        if self._removed:
            return
        if self._pending or self._error:
            self._pending = False
            self._commit(self.px.text(), final=True)

    @_guard
    def _px_cleared(self):
        self._pending = False
        self._error = ""
        self._pushing = True
        try:
            if self.flt is not None:
                self.flt.clearValue()
            else:
                self.le.clear()
        finally:
            self._pushing = False
        self.raw = self.le.text()
        self._display(self.raw, from_qgis=False)
        self._mirror()

    def remove(self):
        if self._removed:
            return
        if self._pending:
            try:
                self._px_finished()
            except Exception as e:  # noqa: BLE001
                log(f"ghi ô đang gõ: {e}")
        self._removed = True
        if _dead(self.px):
            return  # ô đại diện đã bị hủy cùng biểu mẫu: ô gốc của QGIS cũng vậy, không chạm vào
        for sig, slot in ((getattr(self.le, "textChanged", None), self._le_changed),
                          (getattr(self.px, "textEdited", None), self._px_edited),
                          (getattr(self.px, "editingFinished", None), self._px_finished),
                          (getattr(self.px, "cleared", None), self._px_cleared)):
            try:
                if sig is not None:
                    sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        try:
            if not _dead(self.le):
                self.le.removeEventFilter(self)
                self.le.show()
            if not _dead(self.px):
                if not _dead(self.lay):
                    self.lay.removeWidget(self.px)
                self.px.hide()
                self.px.deleteLater()
        except RuntimeError:
            pass


class FormPatch(QObject):
    """Phần thêm vào MỘT biểu mẫu (hộp Feature Attributes hoặc dạng biểu mẫu của bảng)."""

    def __init__(self, mgr, form, dialog=None):
        super().__init__(form)
        self.mgr, self.form, self.dialog = mgr, form, dialog
        self.layer = form.layer()
        self.st = mgr.state(self.layer)
        self.proxies = {}
        from .tcvn_search import SearchProxies

        self.search = SearchProxies(self)  # ô tìm chữ khi biểu mẫu ở chế độ tìm (chọn / lọc bằng biểu mẫu, F3)
        self.cb = self.box = self._mb = None
        self.last_warning = ""
        self._removed = False
        if dialog is not None:
            self._add_checkbox()
            dialog.setProperty(MARK_FORM, True)
        self.st.changed.connect(self.refresh)
        self._buttons = []
        self._hook_buttons()
        form.destroyed.connect(self._form_destroyed)  # không dùng lambda: lambda nối tín hiệu có thể bị dọn rác
        try:
            form.modeChanged.connect(self._mode_changed)
        except (AttributeError, TypeError):
            pass
        self.refresh()

    def alive(self) -> bool:
        return not self._removed and not _dead(self) and not _dead(self.form)

    def _form_destroyed(self, *_a):
        self._removed = True
        self.mgr.forget(self)

    # ---------- ô tích trên dòng “Actions” của hộp ----------
    def _add_checkbox(self):
        cb = _td_QCheckBox(CHECKBOX_TEXT)
        cb.setToolTip("Hiện chữ TCVN3 (.VnTime) của lớp này thành chữ Unicode: hộp này, bảng thuộc tính và nhãn cùng "
                      "chuyển.\nGõ chữ Unicode bình thường; khi lưu plugin ghi lại đúng bảng mã TCVN3. Dữ liệu chỉ đổi "
                      "khi bạn sửa ô và bấm OK.")
        box = add_to_corner(self.dialog, cb)   # hộp chung với ô “Gợi ý” (bên trái)
        if box is None:
            cb.deleteLater()
            return
        self.cb, self.box = cb, box
        self._sync_cb()
        cb.toggled.connect(self._toggled)

    def _sync_cb(self):
        if self.cb is not None and not _dead(self.cb) and self.cb.isChecked() != self.st.on:
            self.cb.blockSignals(True)
            self.cb.setChecked(self.st.on)
            self.cb.blockSignals(False)

    @_guard
    def _toggled(self, on: bool):
        self.st.set_on(on)  # báo cho bảng, các hộp biểu mẫu khác và nhãn của lớp
        if on and not self.proxies:
            self.tip("Hộp này không có ô chữ TCVN3 (hoặc ô không phải kiểu Text Edit).")

    @_guard
    def _mode_changed(self, *_a):
        self.refresh()

    # ---------- gắn / gỡ ô đại diện ----------
    @_guard
    def refresh(self):
        if not self.alive():
            return
        self._sync_cb()
        want = {}
        if self.mgr.running and self.mgr.opts.get("forms", True) and self.st.on and self.st.alive():
            targets = self.st.target_fields()
            for le, fi in form_line_edits(self.form):
                if fi in targets and self.st.text_widget(fi):
                    want[sip.unwrapinstance(le)] = (le, fi)
        for k in list(self.proxies):
            if k not in want:
                self.proxies.pop(k).remove()
        for k, (le, fi) in want.items():
            if k in self.proxies:
                self.proxies[k].update_visibility()
                continue
            try:
                self.proxies[k] = _Proxy(self, le, fi)
            except Exception as e:  # noqa: BLE001
                log(f"ô đại diện: {e}", Qgis.MessageLevel.Info)
        self.refresh_search()

    def search_mode(self) -> bool:
        try:
            return bool(SEARCH_MODES) and self.form.mode() in SEARCH_MODES
        except RuntimeError:
            return False

    def refresh_search(self):
        """Biểu mẫu ở chế độ tìm: ô tìm chữ của cột TCVN3 hiện / nhận chữ Unicode."""
        from . import tcvn_search as TS

        on = (self.mgr.running and self.mgr.opts.get("forms", True) and self.st.on and self.st.alive()
              and self.search_mode())
        wrappers = [w for w in TS.search_wrappers(self.form) if same(TS.owner_form(w.widget()), self.form)] if on else []
        self.search.sync(self.st, wrappers, on)

    def _hook_buttons(self):
        """Bấm OK / Lưu (chuột, phím tắt): ghi nốt ô đang gõ dở trước khi QGIS lưu (sửa nhiều đối tượng chỉ chuyển giá
        trị khi gõ xong ô)."""
        hosts = [self.form] + ([self.dialog] if self.dialog is not None else [])
        seen = set()
        for h in hosts:
            try:
                for bb in h.findChildren(QDialogButtonBox):
                    for b in bb.buttons():
                        k = sip.unwrapinstance(b)
                        if k in seen:
                            continue
                        seen.add(k)
                        b.pressed.connect(self.commit_pending)
                        self._buttons.append(b)
            except RuntimeError:
                continue

    @_guard
    def commit_pending(self):
        for p in list(self.proxies.values()):
            if p._pending:
                p._px_finished()

    def proxy_for(self, name: str):
        for p in self.proxies.values():
            if p.name == name:
                return p
        return None

    def remove(self):
        if self._removed:
            return
        for p in list(self.proxies.values()):
            try:
                p.remove()
            except Exception as e:  # noqa: BLE001
                log(f"gỡ ô đại diện: {e}")
        self.proxies = {}
        self.search.remove()
        self._removed = True
        try:
            if not _dead(self.form):
                self.form.destroyed.disconnect(self._form_destroyed)
        except (TypeError, RuntimeError):
            pass
        try:
            self.st.changed.disconnect(self.refresh)
        except (TypeError, RuntimeError):
            pass
        for b in self._buttons:
            try:
                if not _dead(b):
                    b.pressed.disconnect(self.commit_pending)
            except (TypeError, RuntimeError):
                pass
        self._buttons = []
        try:
            if self.cb is not None and not _dead(self.cb):
                drop_from_corner(self.cb)   # hộp chung: còn ô “Gợi ý” thì giữ hộp
            self.cb = self.box = None
            if self.dialog is not None and not _dead(self.dialog):
                self.dialog.setProperty(MARK_FORM, None)
        except RuntimeError:
            pass
        self.mgr.forget(self)

    # ---------- thông báo ----------
    def tip(self, msg: str):
        w = self.cb if self.cb is not None and not _dead(self.cb) else None
        if w is None:
            return
        try:
            QToolTip.showText(w.mapToGlobal(w.rect().bottomLeft()), K.tip(msg), w)
        except RuntimeError:
            pass

    def warn(self, msg: str):
        self.last_warning = msg
        bar = None
        try:
            for c in self.form.findChildren(QWidget):
                if c.metaObject().className() == "QgsMessageBar" and same(owner_form(c), self.form):
                    bar = _cast(c, QgsMessageBar)
                    break
        except RuntimeError:
            bar = None
        if bar is None and self.mgr.iface is not None:
            bar = _tdbar(self.mgr.iface.messageBar())
        if bar is not None:
            bar.pushMessage(TITLE, K.esc(msg), Qgis.MessageLevel.Warning, 8)     # the message bar draws HTML
        self.tip(msg)


class ListWrap:
    """Danh sách đối tượng bên trái dạng biểu mẫu: biểu thức hiển thị bọc tạm trong tcvn3_unicode() trên mô hình của
    danh sách (không ghi vào lớp); tắt thì trả lại đúng biểu thức cũ."""

    def __init__(self, dv):
        self.dv = dv
        self.model = None
        self.orig = self.wrapped = None

    def _model(self):
        if self.model is not None and not _dead(self.model):
            return self.model
        self.model = None
        try:
            for c in self.dv.findChildren(QWidget):
                if c.metaObject().className() == "QgsFeatureListView":
                    m = c.model()
                    if m is not None and m.inherits("QgsFeatureListModel"):
                        self.model = _cast(m, QgsFeatureListModel)
                    break
        except RuntimeError:
            return None
        return self.model

    def set(self, on: bool):
        m = self._model()
        if m is None:
            return
        cur = m.displayExpression()
        if on:
            if not cur or (self.wrapped is not None and cur == self.wrapped):
                return
            w = WRAP.format(cur)
            if m.setDisplayExpression(w):
                self.orig, self.wrapped = cur, w
            else:
                m.setDisplayExpression(cur)
        else:
            if self.wrapped is not None and cur == self.wrapped:
                m.setDisplayExpression(self.orig)
            self.orig = self.wrapped = None

    def remove(self):
        try:
            self.set(False)
        except RuntimeError:
            pass
