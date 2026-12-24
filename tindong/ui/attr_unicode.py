"""Chữ TCVN3 → Unicode: bảng thuộc tính, dạng biểu mẫu của bảng, hộp Feature Attributes và nhãn của lớp.

Trạng thái bật/tắt và các cột đổi là của TỪNG LỚP (LayerState), dùng chung cho mọi chỗ: tích ở bảng thuộc tính, ở
hộp Feature Attributes hay chuột phải lớp thì bảng (dạng bảng và dạng biểu mẫu), hộp biểu mẫu và nhãn của lớp đó cùng
chuyển. Biểu mẫu: ui/tcvn_forms.py; nhãn: ui/tcvn_labels.py.

Nguyên tắc ở bảng thuộc tính: chỉ đổi cách VẼ chữ trên đúng bảng đang mở.
- Dữ liệu, lớp bản đồ, project, cấu hình lớp và QGIS không bị sửa. Trạng thái bật/tắt, cột đã chọn được lưu
  trong cài đặt của plugin trên máy, không ghi vào lớp hay project.
- Plugin gắn một bộ vẽ RIÊNG cho từng cột TCVN3 (QAbstractItemView.setItemDelegateForColumn). Bộ vẽ này kế
  thừa bộ vẽ gốc của bảng thuộc tính QGIS (QgsAttributeTableDelegate), nên chọn dòng, chữ NULL nghiêng, định
  dạng có điều kiện, khung ô đang chọn và trình sửa ô vẫn là của QGIS. Nó chỉ đổi chữ ngay lúc vẽ. Bỏ tích
  thì bộ vẽ riêng được gỡ, bảng trở lại nguyên như cũ.
- Sửa ô khi đang bật: ô sửa hiện chữ Unicode; khi ghi, plugin đổi ngược về TCVN3 rồi để QGIS ghi như thường
  (có Undo, Save, Rollback). Ký tự không có trong TCVN3 thì báo và không ghi ô đó.

Bảng thuộc tính của QGIS (QgsAttributeTableDialog) không có trong PyQGIS: plugin nhận ra nó theo tên lớp Qt,
khi bảng được kích hoạt (focusChanged) và bằng một lượt quét nhẹ 1,5 giây/lần (bảng gắn dock, bảng mở sẵn).
"""
from __future__ import annotations

import contextlib
import hashlib
import locale
import unicodedata

from qgis.core import NULL, Qgis, QgsExpression, QgsFeatureRequest, QgsMessageLog, QgsProject
from qgis.gui import (QgsAttributeTableDelegate, QgsAttributeTableFilterModel, QgsAttributeTableModel, QgsDualView,
                      QgsEditorWidgetWrapper, QgsFeatureSelectionModel, QgsMessageBar)
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEvent, QObject, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import (QAbstractItemDelegate, QApplication, QDockWidget, QHBoxLayout, QToolBar, QToolButton,
                                 QToolTip, QWidget)

from .. import settings as S
from ..core import safe as K
from ..core import tcvn_input as TI
from ..core import vnenc as V
from ..compat import global_pos
from ..core.log import note as _log_note
from ..i18n.qtx import QAction as _td_QAction, QCheckBox as _td_QCheckBox, QMenu as _td_QMenu, QToolButton as _td_QToolButton
from ..i18n.qtx import tbar as _tdbar

TITLE = "Forest and Parcel Toolkit"
DIALOG_CLASS = "QgsAttributeTableDialog"
MARK = "tindong_tcvn3"
P_UNI, P_SHOWN, P_RAW, P_COL = "_lrtt_tcvn3_uni", "_lrtt_tcvn3_shown", "_lrtt_tcvn3_raw", "_lrtt_tcvn3_col"
SAMPLE = 500                 # số đối tượng đọc mẫu để tự nhận cột TCVN3
EXTRA_MAX = 100000           # cột mà mẫu chỉ có chữ không dấu: đọc tiếp tối đa chừng này đối tượng…
EXTRA_SECONDS = 1.0          # …hoặc chừng này giây, dừng sớm khi đã đủ giá trị có dấu để kết luận
EXTRA_ENOUGH = 50
TEXT_WIDGETS = ("", "TextEdit")  # chỉ sửa bằng Unicode khi ô dùng ô nhập chữ thường
SCAN_MS = 1500
CHECKBOX_TEXT = "TCVN3 → Unicode"


def _role(cls, old: str, new: str):
    """Vai trò dữ liệu của bảng thuộc tính: CustomRole (QGIS 3.36 trở đi) hoặc tên cũ (3.34)."""
    cr = getattr(cls, "CustomRole", None)
    r = getattr(cr, new, None) if cr is not None else None
    if r is None:
        r = getattr(cls, old, None)
    return r


def _ival(v) -> int:
    return int(getattr(v, "value", v))


# Chỉ số trường của cột: có ở mọi bản QGIS 3.34 → 4.x. Cột nút hành động không có chỉ số trường (None).
FIELD_ROLE = _ival(_role(QgsAttributeTableModel, "FieldIndexRole", "FieldIndex"))
# Loại cột: QGIS 4.4 chuyển sang QgsAttributeTableModel.CustomRole.ColumnType; bản trước ở bộ lọc (TypeRole).
_type = _role(QgsAttributeTableModel, "ColumnTypeRole", "ColumnType")
if _type is None:
    _type = _role(QgsAttributeTableFilterModel, "TypeRole", "Type")
TYPE_ROLE = _ival(_type) if _type is not None else None
FIELD_COLUMN = 0  # ColumnTypeField / ColumnTypeValue.Field
NO_GEOMETRY = getattr(QgsFeatureRequest, "NoGeometry", None) or Qgis.FeatureRequestFlag.NoGeometry


def log(msg: str, level=Qgis.MessageLevel.Warning) -> None:
    QgsMessageLog.logMessage("TCVN3 → Unicode: " + msg, TITLE, level)


def _guard(fn):
    """Hàm nhận tín hiệu Qt: lỗi chỉ ghi nhật ký, không bật hộp lỗi Python hay làm hỏng bảng thuộc tính.

    Tín hiệu Qt có thể gửi THỪA tham số (VD nút bấm `clicked(bool)`). Với hàm thường PyQt tự bỏ phần thừa, nhưng với
    hàm bọc `*a` thì không: phần thừa được bỏ ở đây theo chữ ký của hàm gốc (lỗi 1.5.0: bấm OK của hộp lọc không chạy)."""
    import functools
    import inspect

    try:
        ps = list(inspect.signature(fn).parameters.values())
        varargs = any(p.kind == p.VAR_POSITIONAL for p in ps)
        npos = sum(1 for p in ps if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD))
    except (TypeError, ValueError):
        varargs, npos = True, 0

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        if not varargs and len(a) > npos:
            a = a[:npos]
        try:
            return fn(*a, **kw)
        except RuntimeError as e:  # đối tượng Qt đã bị xóa (đóng bảng, gỡ lớp)
            log(f"{fn.__name__}: {e}", Qgis.MessageLevel.Info)
        except Exception as e:  # noqa: BLE001
            log(f"{fn.__name__}: {e}")
        return None

    return wrapper


def is_text_field(f) -> bool:
    t = f.type()
    try:
        if _ival(t) == 10:  # QVariant::String == QMetaType::QString
            return True
    except (TypeError, ValueError):
        pass
    return f.typeName().lower() in ("string", "text", "varchar", "char", "character", "character varying", "memo")


def layer_key(layer) -> str:
    """Khóa nhớ trạng thái theo NGUỒN dữ liệu (băm, không lưu đường dẫn hay mật khẩu)."""
    src = f"{layer.providerType()}|{layer.publicSource()}"
    return hashlib.sha1(src.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def codec_for(layer) -> str | None:
    try:
        enc = layer.dataProvider().encoding()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.attr_unicode:codec_for", _td_e)
        enc = ""
    return V.py_codec(enc, locale.getpreferredencoding(False))


def is_table_dialog(w) -> bool:
    try:
        return w is not None and not sip.isdeleted(w) and bool(w.inherits(DIALOG_CLASS))
    except (RuntimeError, AttributeError):
        return False


def find_qgis_child(parent, class_name: str, py_type, object_name: str = ""):
    """Tìm widget con theo TÊN LỚP Qt rồi ép kiểu PyQGIS.

    Trên QGIS 3.44 (Windows) findChild(QgsDualView) trả None dù bảng có QgsDualView (đối tượng chỉ được bọc thành
    QStackedWidget): không tìm theo kiểu Python mà theo tên lớp, rồi sip.cast."""
    try:
        cands = [c for c in parent.findChildren(QWidget) if c.metaObject().className() == class_name]
    except RuntimeError:
        return None
    if object_name:
        cands.sort(key=lambda c: c.objectName() != object_name)
    if not cands:
        return None
    c = cands[0]
    return c if isinstance(c, py_type) else sip.cast(c, py_type)


def dialog_message_bar(dlg):
    """Thanh thông báo của chính hộp thoại bảng, nếu có.

    Bỏ qua thanh thông báo của biểu mẫu nằm trong QgsDualView (trang Form view, ẩn khi đang xem dạng bảng): đẩy cảnh
    báo vào đó thì người dùng không thấy. Không có thì trả None để dùng thanh thông báo của cửa sổ QGIS."""
    try:
        bars = [c for c in dlg.findChildren(QWidget) if c.metaObject().className() == "QgsMessageBar"]
    except RuntimeError:
        return None
    for b in bars:
        p, n, inside = b.parentWidget(), 0, False
        while p is not None and n < 50:
            if p.inherits("QgsDualView") or p.inherits("QgsAttributeForm"):
                inside = True
                break
            p, n = p.parentWidget(), n + 1
        if not inside:
            return b if isinstance(b, QgsMessageBar) else sip.cast(b, QgsMessageBar)
    return None


def table_parts(dlg):
    """(QgsDualView, thanh công cụ) của một bảng thuộc tính; None nếu chưa dựng xong."""
    dv = find_qgis_child(dlg, "QgsDualView", QgsDualView, "mMainView")
    tb = dlg.findChild(QToolBar, "mToolbar") or dlg.findChild(QToolBar)
    return dv, tb


# Truyền tùy chọn bằng tên: trên QGIS 3.44 (Windows), findChildren(kiểu, "", tùy_chọn) theo vị trí trả về rỗng.
DIRECT = Qt.FindChildOption.FindDirectChildrenOnly


def table_dialogs():
    """Mọi bảng thuộc tính đang mở: cửa sổ riêng (QGIS 3.30+ bọc bảng trong một QDialog), gắn dock, mở bằng mã.

    Mỗi bảng một lần (dock nổi vừa là cửa sổ vừa là con của cửa sổ chính)."""
    out, seen = [], set()

    def add(d):
        try:
            key = sip.unwrapinstance(d)
        except (TypeError, RuntimeError):
            return
        if key not in seen:
            seen.add(key)
            out.append(d)

    for w in QApplication.topLevelWidgets():
        try:
            if is_table_dialog(w):
                add(w)
                continue
            if w.inherits("QMainWindow"):
                hosts = [d.widget() for d in w.findChildren(QDockWidget, options=DIRECT)]
            elif w.isWindow() and w.isVisible():
                hosts = [w]
            else:
                continue
            for h in hosts:
                if h is None:
                    continue
                if is_table_dialog(h):
                    add(h)
                    continue
                for c in h.findChildren(QWidget, options=DIRECT):
                    if is_table_dialog(c):
                        add(c)
        except RuntimeError:
            continue
    return out


def _is_null(v) -> bool:
    if v is None or isinstance(v, (str, int, float)):
        return v is None
    try:
        return v == NULL or (callable(getattr(v, "isNull", None)) and v.isNull())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.attr_unicode:_is_null", _td_e)
        return False


def sample_detection(layer, limit: int = SAMPLE) -> dict:
    """Đọc mẫu tối đa `limit` đối tượng (không hình học), nhận cột chữ nào là TCVN3.

    Cột mà mẫu chỉ có chữ không dấu (vd Tinh_25 = "Gia Lai" ở 500 dòng đầu, "Qu¶ng Ng·i" ở dòng sau) chưa kết luận được:
    đọc tiếp riêng các cột đó (tối đa EXTRA_MAX đối tượng / EXTRA_SECONDS giây) cho tới khi gặp đủ giá trị có dấu."""
    import time

    fields = layer.fields()
    idx = [i for i in range(fields.count()) if is_text_field(fields.at(i))]
    if not idx:
        return {}
    req = QgsFeatureRequest()
    req.setFlags(NO_GEOMETRY)
    req.setSubsetOfAttributes(idx)
    req.setLimit(limit)
    vals = {i: [] for i in idx}
    seen = 0
    for ft in layer.getFeatures(req):
        seen += 1
        attrs = ft.attributes()
        for i in idx:
            v = attrs[i] if i < len(attrs) else None
            if isinstance(v, str):
                vals[i].append(v)
    det = {i: V.detect(vals[i]) for i in idx}
    undecided = [i for i in idx if det[i].n_text == 0]
    if undecided and seen >= limit:
        extra = {i: [] for i in undecided}
        req2 = QgsFeatureRequest()
        req2.setFlags(NO_GEOMETRY)
        req2.setSubsetOfAttributes(undecided)
        t0 = time.monotonic()
        for n, ft in enumerate(layer.getFeatures(req2), start=1):
            attrs = ft.attributes()
            for i in undecided:
                v = attrs[i] if i < len(attrs) else None
                if isinstance(v, str) and not v.isascii() and len(extra[i]) < EXTRA_ENOUGH:
                    extra[i].append(v)
            if n >= EXTRA_MAX or all(len(extra[i]) >= EXTRA_ENOUGH for i in undecided) or (
                    n % 1000 == 0 and time.monotonic() - t0 > EXTRA_SECONDS):
                break
        for i in undecided:
            if extra[i]:
                det[i] = V.detect(vals[i] + extra[i])
    return {fields.at(i).name(): det[i] for i in idx}


def feature_selection_model(view):
    sm = view.selectionModel()
    if sm is None:
        return None
    if isinstance(sm, QgsFeatureSelectionModel):
        return sm
    try:
        if sm.inherits("QgsFeatureSelectionModel"):
            return sip.cast(sm, QgsFeatureSelectionModel)
    except (TypeError, RuntimeError):
        pass
    return None


def expr_ok() -> bool:
    """Hàm biểu thức tcvn3_unicode() là của plugin này (đã đăng ký): mới bọc nhãn / danh sách đối tượng bằng nó."""
    from .. import exprfuncs

    return bool(exprfuncs._REGISTERED) and QgsExpression.isFunctionName("tcvn3_unicode")


NOT_CONVERTED = ((), frozenset(), frozenset())        # LayerState.conv: no conversion that waits for a save


class LayerState(QObject):
    """Trạng thái “TCVN3 → Unicode” của MỘT lớp: bật/tắt, cột chọn thêm / bỏ, cột tự nhận.

    Dùng chung cho mọi bảng thuộc tính, biểu mẫu và nhãn của lớp: đổi ở đâu thì `changed` báo cho mọi chỗ."""

    changed = pyqtSignal()

    def __init__(self, mgr, layer):
        super().__init__(mgr)
        self.mgr, self.layer = mgr, layer
        self.lid = layer.id()
        self.key = layer_key(layer)
        self.codec = codec_for(layer)
        st = S.tcvn_layer_state(self.key) if mgr.opts["remember"] else {"on": False, "include": [], "exclude": []}
        self.on = bool(st["on"])
        self.include, self.exclude = set(st["include"]), set(st["exclude"])
        self.detected = None  # {tên cột: Detection}
        self.dead = False
        self.conv, self.hand = self._conversions(), set()
        for sig, slot in self._signals():
            sig.connect(slot)

    def _signals(self) -> list:
        lyr = self.layer
        return [(lyr.updatedFields, self._fields_changed), (lyr.willBeDeleted, self._deleted),
                (lyr.styleChanged, self._restyled), (lyr.undoStack().indexChanged, self._undone),
                (lyr.afterRollBack, self._rolled_back), (lyr.afterCommitChanges, self._saved)]

    def alive(self) -> bool:
        try:
            return not self.dead and not sip.isdeleted(self.layer)
        except RuntimeError:
            return False

    def detach(self):
        self.dead = True
        try:
            if not sip.isdeleted(self.layer):
                for sig, slot in self._signals():
                    try:
                        sig.disconnect(slot)
                    except (TypeError, RuntimeError):
                        pass
        except RuntimeError:
            pass

    @_guard
    def _deleted(self, *_a):
        self.mgr.drop_state(self)

    @_guard
    def _fields_changed(self):
        self.detected = None
        self.changed.emit()

    # ---------- “Chuyển mã chữ” done in place, not saved yet: undo, redo and rollback change the encoding of its columns
    def _conversions(self) -> tuple:
        """(undo positions of the conversions in effect, the columns they took off TCVN3, the columns now in TCVN3)."""
        us, pos = self.layer.undoStack(), []

        def in_effect(p):
            if 0 < p <= us.index() and us.command(p - 1).text() == TI.CONVERT_TEXT:
                pos.append(p)
                return True
            return False
        off, to = TI.moved_columns(self.layer.id(), in_effect)
        return tuple(pos), frozenset(off), frozenset(to)

    def _set_conv(self, conv: tuple):
        if conv != self.conv:
            self.conv, self.hand = conv, set()

    # A tick says “this column is TCVN3”, an unticked box “it is not”: after a conversion that is no longer true, unless it
    # was set after it (hand). Until the save both are only set aside — undo brings them back.
    def ticked(self) -> set:
        return self.include - (self.conv[1] - self.hand)

    def unticked(self) -> set:
        return self.exclude - (self.conv[2] - self.hand)

    @_guard
    def _undone(self, *_a):
        if self.layer.undoStack().count() == 0:
            return      # emptied by a save or rollback: their own signals follow
        conv = self._conversions()
        if conv != self.conv:
            self._set_conv(conv)
            self.detected = None
            self.changed.emit()

    @_guard
    def _rolled_back(self, *_a):
        self._set_conv(NOT_CONVERTED)
        self.detected = None
        self.changed.emit()

    @_guard
    def _saved(self, *_a):
        """What the user had set for the converted columns is out of date for good."""
        yes, no = self.ticked(), self.unticked()
        self._set_conv(NOT_CONVERTED)
        if (yes, no) != (self.include, self.exclude):
            self.include, self.exclude = yes, no
            self.save()

    @_guard
    def _restyled(self):
        """Người dùng sửa kiểu / nhãn của lớp khi đang bật: bọc lại nhãn mới (nếu có)."""
        if self.on:
            self.mgr.labels.update(self)

    # ---------- bật / tắt, cột ----------
    def save(self):
        if self.mgr.opts["remember"]:
            S.save_tcvn_layer_state(self.key, self.on, self.include, self.exclude)

    def set_on(self, on: bool):
        on = bool(on)
        if on == self.on or not self.alive():
            return
        self.on = on
        self.save()
        self.changed.emit()

    def set_field(self, name: str, on: bool, auto: bool):
        self.hand.add(name)
        if on:
            self.exclude.discard(name)
            if not auto:
                self.include.add(name)
        else:
            self.include.discard(name)
            if auto:
                self.exclude.add(name)
        if on:
            self.on = True  # chọn cột nghĩa là muốn xem → bật luôn
        self.save()
        self.changed.emit()

    def redetect(self):
        """Read the data again; the columns ticked or unticked by hand stay as they are."""
        self._set_conv(self._conversions())
        self.detected = None
        self.changed.emit()

    def detection(self) -> dict:
        if self.detected is None:
            self.detected = sample_detection(self.layer)
        return self.detected

    def target_fields(self) -> set:
        """Chỉ số các trường đổi sang Unicode (tự nhận TCVN3 hoặc người dùng chọn)."""
        det = self.detection()
        include, exclude = self.ticked(), self.unticked()
        out = set()
        fields = self.layer.fields()
        for i in range(fields.count()):
            f = fields.at(i)
            if not is_text_field(f):
                continue
            n = f.name()
            if n in exclude:
                continue
            if n in include or (n in det and det[n].is_tcvn3):
                out.add(i)
        return out

    def text_widget(self, fi: int) -> bool:
        """Ô nhập của trường là ô chữ thường (Text Edit): mới cho sửa bằng chữ Unicode."""
        try:
            return self.layer.editorWidgetSetup(fi).type() in TEXT_WIDGETS
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.attr_unicode:LayerState.text_widget", _td_e)
            return False

    def show_text(self, text):
        if not isinstance(text, str) or not text or V.has_unicode_vn(text):
            return text
        return V.to_unicode(text, self.mgr.opts["smart_case"])


class _Delegate(QgsAttributeTableDelegate):
    """Bộ vẽ cho MỘT cột TCVN3: là bộ vẽ gốc của bảng thuộc tính QGIS, chỉ đổi chữ khi vẽ và khi sửa ô."""

    def __init__(self, patch, field_idx: int, parent):
        super().__init__(parent)
        self.patch = patch
        self.field_idx = field_idx

    def drawDisplay(self, painter, option, rect, text):  # noqa: N802
        with contextlib.suppress(Exception):  # không bao giờ làm hỏng việc vẽ bảng
            text = self.patch.show_text(text)
        QgsAttributeTableDelegate.drawDisplay(self, painter, option, rect, text)

    def helpEvent(self, event, view, option, index):  # noqa: N802
        try:
            if event is not None and event.type() == QEvent.Type.ToolTip and index.isValid():
                tip = index.data(Qt.ItemDataRole.ToolTipRole)
                if isinstance(tip, str) and tip:
                    QToolTip.showText(global_pos(event), K.tip(self.patch.show_text(tip)), view)
                    return True
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.attr_unicode:_Delegate.helpEvent", _td_e)
        return QgsAttributeTableDelegate.helpEvent(self, event, view, option, index)

    def setEditorData(self, editor, index):  # noqa: N802
        QgsAttributeTableDelegate.setEditorData(self, editor, index)
        try:
            self.patch.begin_edit(self, editor, index)
        except Exception as e:  # noqa: BLE001
            editor.setProperty(P_UNI, False)
            log(f"mở ô sửa: {e}")

    def setModelData(self, editor, model, index):  # noqa: N802
        uni = False
        try:
            uni = bool(editor.property(P_UNI))
            if self.patch.end_edit(self, editor, model, index):
                return
        except Exception as e:  # noqa: BLE001
            log(f"ghi ô: {e}")
            if uni:  # không để QGIS ghi chữ Unicode vào cột TCVN3
                self.patch.warn("Không ghi được ô vừa sửa (lỗi chuyển mã); ô giữ giá trị cũ.")
                return
        QgsAttributeTableDelegate.setModelData(self, editor, model, index)


class _Patch(QObject):
    """Phần thêm vào MỘT bảng thuộc tính: ô tích + nút ▾ trên thanh công cụ và bộ vẽ cho các cột TCVN3."""

    def __init__(self, mgr, dlg, dv, toolbar):
        super().__init__(dlg)
        self.mgr, self.dlg, self.dv, self.toolbar = mgr, dlg, dv, toolbar
        self.view = dv.tableView()
        self.layer = dv.masterModel().layer()
        self.st = mgr.state(self.layer)
        self.key = self.st.key
        self.codec = self.st.codec
        self.delegates = {}   # cột trên bảng → (bộ vẽ, chỉ số trường)
        self.form = None      # biểu mẫu của dạng biểu mẫu (Form view): tcvn_forms.FormPatch
        self.flist = None     # danh sách đối tượng bên trái dạng biểu mẫu: tcvn_forms.ListWrap
        from .tcvn_search import SearchProxies

        self.bar = SearchProxies(self)  # ô “Field Filter” ở đáy bảng
        self.last_warning = ""
        self._removed = False
        self._model = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self.apply)
        self._build()
        self._connect()
        dlg.setProperty(MARK, True)
        self._sync_cb()
        self.check_parts()
        if self.st.on:
            self.apply()

    # ---------- giao diện ----------
    def _build(self):
        box = QWidget()
        hl = QHBoxLayout(box)
        hl.setContentsMargins(6, 0, 0, 0)
        hl.setSpacing(0)
        self.cb = _td_QCheckBox(CHECKBOX_TEXT, box)
        self.cb.setToolTip("Hiện chữ TCVN3 (.VnTime) trong bảng này thành chữ Unicode.\n"
                           "Chỉ đổi cách hiển thị: dữ liệu, lớp, project không đổi. Bỏ tích để trở lại như cũ.\n"
                           "Nút ▾: chọn cột, sao chép chữ Unicode, tùy chọn.")
        self.opt = _td_QToolButton(box)
        self.opt.setText("▾")
        self.opt.setAutoRaise(True)
        self.opt.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.opt.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0px; }")
        self.opt.setToolTip("Chọn cột đổi sang Unicode, sao chép chữ Unicode, tùy chọn")
        self.menu = _td_QMenu(self.opt)
        self.menu.aboutToShow.connect(self._fill_menu)
        self.opt.setMenu(self.menu)
        hl.addWidget(self.cb)
        hl.addWidget(self.opt)
        self.box = box
        self.sep = self.toolbar.addSeparator()
        self.act = self.toolbar.addWidget(box)
        self.cb.toggled.connect(self._toggled)

    def _connect(self):
        fm = self.view.model()
        self._model = fm
        self._model_sigs = []
        if fm is not None:
            for sig in (fm.modelReset, fm.layoutChanged, fm.columnsInserted, fm.columnsRemoved, fm.columnsMoved,
                        fm.rowsInserted):
                sig.connect(self._schedule)
                self._model_sigs.append(sig)
        self.layer.updatedFields.connect(self._schedule)
        self.layer.willBeDeleted.connect(self.remove)
        self.view.willShowContextMenu.connect(self._context_menu)
        self.st.changed.connect(self._state_changed)

    def _disconnect(self):
        for sig in getattr(self, "_model_sigs", []):
            try:
                sig.disconnect(self._schedule)
            except (TypeError, RuntimeError):
                pass
        self._model_sigs = []
        pairs = []
        try:
            if not sip.isdeleted(self.layer):
                pairs += [(self.layer.updatedFields, self._schedule), (self.layer.willBeDeleted, self.remove)]
            pairs.append((self.st.changed, self._state_changed))
            if not sip.isdeleted(self.view):
                pairs.append((self.view.willShowContextMenu, self._context_menu))
        except RuntimeError:
            pass
        for sig, slot in pairs:
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass

    def _dead(self) -> bool:
        try:
            return (self._removed or sip.isdeleted(self) or sip.isdeleted(self.view) or sip.isdeleted(self.dlg)
                    or sip.isdeleted(self.layer))
        except RuntimeError:
            return True

    def on_dialog_destroyed(self, *_a):
        """Bảng thuộc tính bị đóng / hủy."""
        self._removed = True
        self.mgr.forget(self)

    # ---------- trạng thái (của lớp, dùng chung) ----------
    @property
    def opts(self) -> dict:
        return self.mgr.opts

    @property
    def include(self) -> set:
        return self.st.ticked()

    @property
    def exclude(self) -> set:
        return self.st.unticked()

    def is_on(self) -> bool:
        return not self._dead() and self.st.on

    def _sync_cb(self):
        if self.cb.isChecked() != self.st.on:
            self.cb.blockSignals(True)
            self.cb.setChecked(self.st.on)
            self.cb.blockSignals(False)

    @_guard
    def _toggled(self, on: bool):
        if self.view.model() is not self._model:  # bảng đã đổi mô hình (hiếm)
            self._disconnect()
            self._connect()
        if on != self.st.on:
            self.st.set_on(on)  # báo cho mọi bảng, biểu mẫu, nhãn của lớp (gồm cả bảng này)
        else:
            self.apply()
        if on and not self.delegates and self.view.model() is not None and self.view.model().rowCount() > 0:
            self.tip("Không thấy cột chữ TCVN3 trong lớp này. Bấm ▾ để chọn cột cần đổi.")

    @_guard
    def _state_changed(self):
        if self._dead():
            return
        self._sync_cb()
        self.apply()
        self.check_bar()  # ô Field Filter ở đáy bảng đổi ngay theo trạng thái của lớp

    @_guard
    def reload_options(self):
        if self._dead():
            return
        self.apply()

    def _schedule(self, *_a):
        if not self._dead():
            self._timer.start()

    def detection(self) -> dict:
        return self.st.detection()

    def target_fields(self) -> set:
        return self.st.target_fields()

    # ---------- dạng biểu mẫu (Form view) ----------
    def check_parts(self):
        """Gắn / gắn lại biểu mẫu và danh sách đối tượng của dạng biểu mẫu (QGIS có thể dựng lại biểu mẫu)."""
        if self._dead():
            return
        from . import tcvn_forms as TF

        form = TF.dual_view_form(self.dv, self.layer)
        if self.form is not None and (not self.form.alive() or not TF.same(self.form.form, form)):
            self.form.remove()
            self.form = None
        if form is not None and self.form is None and self.mgr.opts["forms"]:
            self.form = TF.FormPatch(self.mgr, form, None)
        if self.flist is None:
            self.flist = TF.ListWrap(self.dv)
        self.flist.set(self.st.on and self.mgr.opts["forms"] and expr_ok())
        self.check_bar()

    def check_bar(self):
        """Ô “Field Filter” ở đáy bảng (ô tìm không thuộc biểu mẫu nào): hiện / nhận chữ Unicode."""
        from . import tcvn_search as TS

        on = self.st.on and not self._dead()
        wrappers = [w for w in TS.search_wrappers(self.dlg) if TS.owner_form(w.widget()) is None] if on else []
        self.bar.sync(self.st, wrappers, on)

    def converted_fields(self) -> list:
        fields = self.layer.fields()
        return [fields.at(fi).name() for _, fi in sorted(self.delegates.values(), key=lambda x: x[1])]

    # ---------- gắn / gỡ bộ vẽ ----------
    @staticmethod
    def _field_of(fm, c: int):
        """Chỉ số trường của cột c trên bảng (None: cột nút hành động)."""
        ix = fm.index(0, c)
        if TYPE_ROLE is not None:
            t = fm.data(ix, TYPE_ROLE)
            if t is not None and _ival(t) != FIELD_COLUMN:
                return None
        fi = fm.data(ix, FIELD_ROLE)
        return fi if isinstance(fi, int) and not isinstance(fi, bool) and fi >= 0 else None

    @_guard
    def apply(self):
        if self._dead():
            return
        want = {}
        fm = self.view.model()
        if self.st.on and fm is not None and fm.rowCount() > 0:
            targets = self.target_fields()
            for c in range(fm.columnCount()):
                fi = self._field_of(fm, c)
                if fi is not None and fi in targets:
                    want[c] = fi
        fsm = feature_selection_model(self.view)
        for c, (_d, fi) in list(self.delegates.items()):
            if want.get(c) != fi:
                self._release(c)
        for c, fi in want.items():
            if c in self.delegates:
                if fsm is not None:
                    self.delegates[c][0].setFeatureSelectionModel(fsm)
                continue
            d = _Delegate(self, fi, self.view)
            if fsm is not None:
                d.setFeatureSelectionModel(fsm)
            self.view.setItemDelegateForColumn(c, d)
            self.delegates[c] = (d, fi)
        names = self.converted_fields()
        if self.st.on:
            self.cb.setToolTip(K.tip("Đang hiện chữ Unicode ở " + (", ".join(names) if names else "0 cột") +
                                     ".\nDữ liệu gốc không đổi. Bỏ tích để trở lại như cũ (cả biểu mẫu, nhãn của lớp)."
                                     "\nNút ▾: chọn cột, tùy chọn."))
        if self.flist is not None:
            self.flist.set(self.st.on and self.mgr.opts["forms"] and expr_ok())
        self.view.viewport().update()

    def _release(self, c: int):
        d, _fi = self.delegates.pop(c)
        try:
            self._close_editor(c, d)
        except Exception as e:  # noqa: BLE001
            log(f"đóng ô sửa: {e}")
        if not sip.isdeleted(self.view):
            self.view.setItemDelegateForColumn(c, None)
        d.deleteLater()

    def _close_editor(self, c: int, d):
        """Ô đang sửa (chữ Unicode) ở cột sắp gỡ bộ vẽ: ghi qua bộ vẽ này (đổi về TCVN3) rồi đóng, để QGIS không
        ghi nhầm chữ Unicode vào cột TCVN3 sau khi bộ vẽ đã gỡ."""
        v = self.view
        if sip.isdeleted(v):
            return
        for ed in v.viewport().findChildren(QWidget):
            if ed.property(P_UNI) and ed.property(P_COL) == c:
                d.commitData.emit(ed)
                d.closeEditor.emit(ed, QAbstractItemDelegate.EndEditHint.NoHint)

    @_guard
    def remove(self, *_a):
        if self._removed:
            return
        for c in list(self.delegates):
            try:
                self._release(c)
            except Exception as e:  # noqa: BLE001
                log(f"gỡ bộ vẽ: {e}")
        self._removed = True
        self._timer.stop()
        self._disconnect()
        try:
            if not sip.isdeleted(self.dlg):
                self.dlg.destroyed.disconnect(self.on_dialog_destroyed)
        except (TypeError, RuntimeError):
            pass
        for part in (self.form, self.flist, self.bar):
            if part is not None:
                try:
                    part.remove()
                except Exception as e:  # noqa: BLE001
                    log(f"gỡ dạng biểu mẫu: {e}")
        self.form = self.flist = None
        try:
            if not sip.isdeleted(self.toolbar):
                self.toolbar.removeAction(self.act)
                self.toolbar.removeAction(self.sep)
            if not sip.isdeleted(self.box):
                self.box.deleteLater()
            if not sip.isdeleted(self.dlg):
                self.dlg.setProperty(MARK, None)
        except RuntimeError:
            pass
        self.mgr.forget(self)
        if not sip.isdeleted(self):
            self.deleteLater()

    # ---------- chữ ----------
    def show_text(self, text):
        return self.st.show_text(text)

    def _text_widget(self, fi: int) -> bool:
        return self.st.text_widget(fi)

    def begin_edit(self, d, editor, index):
        """Ô sửa của cột TCVN3: hiện chữ Unicode (giá trị gốc ghi nhớ trên ô sửa để so khi ghi)."""
        editor.setProperty(P_UNI, False)
        if not (self.is_on() and self.opts["edit_unicode"] and self._text_widget(d.field_idx)):
            return
        eww = QgsEditorWidgetWrapper.fromWidget(editor)
        if eww is None:
            return
        raw = index.data(Qt.ItemDataRole.EditRole)
        if isinstance(raw, str):
            if V.has_unicode_vn(raw):
                # ô này đã là Unicode (cột lẫn hai bảng mã). 4.0.2: gõ sửa thì ghi TCVN3 cho khớp cả cột (Cài đặt “Chữ
                # Unicode gõ vào lớp TCVN3 → tự ghi TCVN3”); tắt thì sửa như thường, giữ Unicode như trước
                if not self.opts.get("input", True):
                    return
                shown = unicodedata.normalize("NFC", raw)
            else:
                shown = unicodedata.normalize("NFC", V.to_unicode(raw, self.opts["smart_case"]))
            if shown != raw:
                eww.setValues(shown, [])
        else:  # NULL: chữ gõ mới cũng ghi theo TCVN3 cho đồng bộ cả cột
            raw, shown = None, None
        editor.setProperty(P_UNI, True)
        editor.setProperty(P_COL, index.column())
        editor.setProperty(P_SHOWN, shown)
        editor.setProperty(P_RAW, raw)

    def end_edit(self, d, editor, model, index) -> bool:
        """True = đã xử lý xong (đã ghi hoặc không cần ghi); False = để QGIS ghi như thường."""
        if not editor.property(P_UNI):
            return False
        eww = QgsEditorWidgetWrapper.fromWidget(editor)
        if eww is None:
            return False
        new = eww.value()
        if not isinstance(new, str):  # NULL…: QGIS ghi như thường
            return False
        new_n = unicodedata.normalize("NFC", new)
        shown = editor.property(P_SHOWN)
        if shown is not None and new_n == shown:
            return True  # không sửa gì: không ghi, dữ liệu giữ nguyên từng byte
        from ..core import tcvn_input as TI

        raw_new, why = TI.encode_for_column(new_n, self.codec, self.layer.id())
        if raw_new is None:
            name = self.layer.fields().at(d.field_idx).name()
            self.warn(f"Không ghi ô «{name}»: {why}. Ô giữ giá trị cũ.")
            return True
        if raw_new == editor.property(P_RAW):
            return True
        eww.setValues(raw_new, [])
        QgsAttributeTableDelegate.setModelData(d, editor, model, index)
        eww.setValues(new_n, [])  # ô sửa (nếu còn mở) vẫn hiện chữ Unicode
        editor.setProperty(P_SHOWN, new_n)
        editor.setProperty(P_RAW, raw_new)
        return True

    # ---------- thông báo, menu, sao chép ----------
    def tip(self, msg: str):
        try:
            QToolTip.showText(self.cb.mapToGlobal(self.cb.rect().bottomLeft()), K.tip(msg), self.cb)
        except RuntimeError:
            pass

    def warn(self, msg: str):
        self.last_warning = msg
        bar = dialog_message_bar(self.dlg)
        if bar is None and self.mgr.iface is not None:
            bar = _tdbar(self.mgr.iface.messageBar())
        if bar is not None:
            bar.pushMessage(TITLE, K.esc(msg), Qgis.MessageLevel.Warning, 8)     # the message bar draws HTML
        self.tip(msg)

    @_guard
    def _context_menu(self, menu, index):
        if not self.is_on() or menu is None:
            return
        menu.addSeparator()
        # QGIS gửi chỉ số ô của mô hình GỐC (QgsAttributeTableModel), không phải cột trên bảng: xét theo chỉ số trường
        fi = index.data(FIELD_ROLE) if index is not None and index.isValid() else None
        if isinstance(fi, int) and fi in {f for _d, f in self.delegates.values()}:
            txt = self.show_text(index.data(Qt.ItemDataRole.DisplayRole))
            a = menu.addAction("Sao chép ô (chữ Unicode)")
            a.triggered.connect(lambda _c=False, t=txt: QApplication.clipboard().setText("" if t is None else str(t)))
        b = menu.addAction("Sao chép các dòng đang chọn (chữ Unicode)")
        b.triggered.connect(lambda _c=False: self.copy_rows())

    @_guard
    def copy_rows(self) -> int:
        """Sao chép các dòng đang chọn (các cột đang hiện, theo thứ tự trên bảng) dạng bảng tách tab, chữ Unicode."""
        ids = self.layer.selectedFeatureIds()
        if not ids:
            self.tip("Chưa chọn dòng nào trong bảng.")
            return 0
        fm = self.view.model()
        hdr = self.view.horizontalHeader()
        cols = []
        if fm is not None and fm.rowCount() > 0:
            for vis in range(hdr.count()):
                c = hdr.logicalIndex(vis)
                if self.view.isColumnHidden(c):
                    continue
                fi = self._field_of(fm, c)
                if fi is not None:
                    cols.append((fi, str(fm.headerData(c, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole) or "")))
        if not cols:
            fields = self.layer.fields()
            cols = [(i, fields.at(i).displayName()) for i in range(fields.count())]
        targets = {fi for _, fi in self.delegates.values()}

        def cell(s):        # no new cell or line, nothing a spreadsheet would run as a formula
            return K.cell(s.replace("\t", " ").replace("\r", " ").replace("\n", " "))

        lines = ["\t".join(cell(t) for _, t in cols)]
        req = QgsFeatureRequest()
        req.setFilterFids(ids)
        req.setFlags(NO_GEOMETRY)
        n = 0
        for ft in self.layer.getFeatures(req):
            row = []
            for fi, _t in cols:
                v = ft.attribute(fi)
                s = "" if _is_null(v) else str(v)
                if fi in targets:
                    s = self.show_text(s)
                row.append(cell(s))
            lines.append("\t".join(row))
            n += 1
        QApplication.clipboard().setText("\n".join(lines))
        self.tip(f"Đã sao chép {n} dòng (chữ Unicode). Dán vào Excel hoặc Word.")
        return n

    @_guard
    def _fill_menu(self):
        m = self.menu
        m.clear()
        h = m.addAction("Cột đổi sang chữ Unicode")
        h.setEnabled(False)
        det = self.detection()
        targets = self.target_fields()
        fields = self.layer.fields()
        n_text = 0
        for i in range(fields.count()):
            f = fields.at(i)
            if not is_text_field(f):
                continue
            n_text += 1
            name = f.name()
            d = det.get(name)
            auto = bool(d and d.is_tcvn3)
            a = m.addAction(name + ("    · tự nhận TCVN3" if auto else ""))
            a.setCheckable(True)
            a.setChecked(i in targets)
            a.toggled.connect(lambda on, n=name, au=auto: self.set_field(n, on, au))
        if not n_text:
            x = m.addAction("(lớp không có cột chữ)")
            x.setEnabled(False)
        m.addSeparator()
        r = m.addAction("Tự nhận lại cột TCVN3")
        r.triggered.connect(lambda _c=False: self.redetect())
        cp = m.addAction("Sao chép các dòng đang chọn (chữ Unicode)")
        cp.triggered.connect(lambda _c=False: self.copy_rows())
        m.addSeparator()
        m.setToolTipsVisible(True)
        sc = m.addAction("Tự viết hoa chữ có dấu theo từ")
        sc.setToolTip("TCVN3 không có mã cho chữ hoa có dấu (Ấ, Ễ…): khôi phục theo ngữ cảnh,\n"
                      "VD cả từ viết hoa “NGUYÔN” → “NGUYỄN”, tên riêng “NguyÔn ThÞ ¸nh” → “Nguyễn Thị Ánh”.")
        sc.setCheckable(True)
        sc.setChecked(self.opts["smart_case"])
        sc.toggled.connect(lambda on: self.mgr.set_option("smart_case", on))
        ed = m.addAction("Sửa ô: gõ Unicode, lưu lại TCVN3")
        ed.setToolTip("Bật: ô sửa hiện chữ Unicode, khi ghi đổi về TCVN3 cho cả cột cùng một bảng mã.\n"
                      "Tắt: sửa thẳng giá trị gốc như QGIS mặc định.")
        ed.setCheckable(True)
        ed.setChecked(self.opts["edit_unicode"])
        ed.toggled.connect(lambda on: self.mgr.set_option("edit_unicode", on))

    @_guard
    def set_field(self, name: str, on: bool, auto: bool):
        self.st.set_field(name, on, auto)

    @_guard
    def redetect(self):
        self.st.redetect()


class AttrTableUnicode(QObject):
    """Theo dõi bảng thuộc tính, hộp Feature Attributes đang mở và nhãn của các lớp: thêm ô tích TCVN3 → Unicode,
    giữ trạng thái chung theo từng lớp."""

    def __init__(self, iface=None):
        super().__init__()
        from .tcvn_labels import LabelManager

        self.iface = iface
        self.opts = S.tcvn_options()
        self.patches = []       # bảng thuộc tính
        self.forms = []         # hộp Feature Attributes (tcvn_forms.FormPatch)
        self.states = {}        # id lớp → LayerState
        self.labels = LabelManager(self)
        from .tcvn_input import InputGuard

        self.guard = InputGuard(self)  # trước khi lưu lớp, chữ Unicode ở cột TCVN3 → TCVN3 (mọi chỗ nhập)
        self.running = False
        self.layer_action = None
        self.menu_host = False  # True → mục nằm trong menu con “Forest and Parcel Toolkit ▸”, không đăng ký ở cấp đầu
        self._timer = QTimer(self)
        self._timer.setInterval(SCAN_MS)
        self._timer.timeout.connect(self.scan)

    def start(self):
        self.opts = S.tcvn_options()
        if self.running or not self.opts["enabled"]:
            return
        self.running = True
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._focus)
        QgsProject.instance().layersAdded.connect(self._layers_added)
        self.labels.start()
        if self.opts.get("input", True):
            self.guard.start()
        self._install_layer_action()
        self._layers_added(list(QgsProject.instance().mapLayers().values()))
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
                QgsProject.instance().layersAdded.disconnect(self._layers_added)
            except (TypeError, RuntimeError):
                pass
            self.running = False
        for p in list(self.patches):
            p.remove()
        self.patches = []
        for f in list(self.forms):
            f.remove()
        self.forms = []
        self.labels.stop()  # trả nhãn của mọi lớp về như cũ
        self.guard.stop()
        self._remove_layer_action()
        for st in list(self.states.values()):
            st.detach()
        self.states = {}

    def refresh_options(self):
        """Gọi sau khi lưu Cài đặt."""
        self._prune()
        self.opts = S.tcvn_options()
        if not self.opts["enabled"]:
            self.stop()
            return
        self.start()
        if self.opts.get("input", True):
            self.guard.start()
        else:
            self.guard.stop()
        for p in list(self.patches):
            p.reload_options()
            p.check_parts()
            if p.form is not None and not self.opts["forms"]:
                p.form.remove()
                p.form = None
        for f in list(self.forms):
            if not self.opts["forms"]:
                f.remove()
            else:
                f.refresh()
        for st in list(self.states.values()):
            self.labels.update(st)

    def set_option(self, name: str, value: bool):
        o = S.tcvn_options()
        o[name] = bool(value)
        S.save_tcvn_options(o["enabled"], o["smart_case"], o["edit_unicode"], o["remember"], o["forms"], o["labels"],
                            o.get("input", True))
        self.refresh_options()

    def forget(self, p):
        if p in self.patches:
            self.patches.remove(p)
        if p in self.forms:
            self.forms.remove(p)

    # ---------- trạng thái theo lớp ----------
    def state(self, layer) -> LayerState:
        st = self.states.get(layer.id())
        if st is None or not st.alive():
            st = LayerState(self, layer)
            self.states[layer.id()] = st
            st.changed.connect(self._on_state_changed)  # không dùng lambda: lambda nối tín hiệu có thể bị dọn rác
        return st

    def drop_state(self, st):
        if self.states.get(st.lid) is st:
            del self.states[st.lid]
        self.labels.forget(st.lid)
        st.detach()

    @_guard
    def _on_state_changed(self, *_a):
        st = self.sender()
        if isinstance(st, LayerState):
            self._state_changed(st)

    def _prune(self):
        """Bỏ phần đã gắn vào bảng / hộp đã đóng (đối tượng Qt của plugin bị hủy theo bảng / hộp)."""
        def ok(o):
            try:
                return not sip.isdeleted(o) and not getattr(o, "_removed", False)
            except RuntimeError:
                return False
        self.patches = [p for p in self.patches if ok(p)]
        self.forms = [f for f in self.forms if ok(f)]

    @_guard
    def _state_changed(self, st):
        self.labels.update(st)
        self._update_layer_action()

    @_guard
    def _layers_added(self, layers):
        """Lớp nạp vào (mở project): lớp đã nhớ trạng thái bật thì nhãn hiện chữ Unicode ngay."""
        if not self.running or not self.opts["remember"]:
            return
        for lyr in layers:
            try:
                if not hasattr(lyr, "fields") or lyr.id() in self.states:
                    continue
                if S.tcvn_layer_state(layer_key(lyr))["on"]:
                    self.labels.update(self.state(lyr))
            except Exception as e:  # noqa: BLE001
                log(f"lớp mới: {e}", Qgis.MessageLevel.Info)

    # ---------- chuột phải lớp ----------
    def _install_layer_action(self):
        if self.iface is None or self.layer_action is not None:
            return

        try:
            lt = Qgis.LayerType.Vector
        except AttributeError:
            from qgis.core import QgsMapLayerType

            lt = QgsMapLayerType.VectorLayer
        a = _td_QAction("Chữ TCVN3 → Unicode (bảng, biểu mẫu, nhãn)", self)
        a.setCheckable(True)
        a.setToolTip("Hiện chữ TCVN3 của lớp này thành Unicode ở bảng thuộc tính, hộp Feature Attributes và nhãn. "
                     "Chỉ đổi cách hiển thị, dữ liệu không đổi.")
        a.toggled.connect(self._layer_action_toggled)
        if not self.menu_host:
            try:
                self.iface.addCustomActionForLayerType(a, "", lt, True)
            except Exception as e:  # noqa: BLE001
                log(f"menu chuột phải lớp: {e}", Qgis.MessageLevel.Info)
                return
        self.layer_action = a
        try:
            self.iface.layerTreeView().currentLayerChanged.connect(self._update_layer_action)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.attr_unicode:AttrTableUnicode._install_layer_action", _td_e)
        self._update_layer_action()

    def _remove_layer_action(self):
        a, self.layer_action = self.layer_action, None
        if a is None or self.iface is None:
            return
        try:
            self.iface.layerTreeView().currentLayerChanged.disconnect(self._update_layer_action)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.attr_unicode:AttrTableUnicode._remove_layer_action", _td_e)
        try:
            self.iface.removeCustomActionForLayerType(a)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.attr_unicode:AttrTableUnicode._remove_layer_action", _td_e)
        a.deleteLater()

    def _current_vector(self):
        try:
            lyr = self.iface.activeLayer() if self.iface is not None else None
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.attr_unicode:AttrTableUnicode._current_vector", _td_e)
            return None
        return lyr if lyr is not None and hasattr(lyr, "fields") else None

    @_guard
    def _update_layer_action(self, *_a):
        a = self.layer_action
        if a is None:
            return
        lyr = self._current_vector()
        on = False
        if lyr is not None:
            st = self.states.get(lyr.id())
            on = st.on if st is not None else (self.opts["remember"] and S.tcvn_layer_state(layer_key(lyr))["on"])
        a.blockSignals(True)
        a.setChecked(bool(on))
        a.blockSignals(False)

    @_guard
    def _layer_action_toggled(self, on: bool):
        lyr = self._current_vector()
        if lyr is not None:
            self.state(lyr).set_on(on)

    # ---------- tìm bảng, hộp biểu mẫu ----------
    @_guard
    def _focus(self, _old, now):
        from . import tcvn_forms as TF

        w, n = now, 0
        while w is not None and n < 50:
            if is_table_dialog(w):
                if w.property(MARK):
                    for p in self.patches:
                        if not p._dead() and sip.unwrapinstance(p.dlg) == sip.unwrapinstance(w):
                            p.check_bar()  # vừa chọn Field Filter: thay ô tìm ngay, không chờ lượt quét
                            break
                else:
                    self.attach(w)
                return
            if TF.is_form_dialog(w):
                self.attach_form(w)
                return
            try:
                w = w.parentWidget()
            except RuntimeError:
                return
            n += 1

    @_guard
    def scan(self):
        from . import tcvn_forms as TF

        self._prune()
        for dlg in table_dialogs():
            if not dlg.property(MARK):
                self.attach(dlg)
        for p in list(self.patches):
            p.check_parts()
        if self.opts["forms"]:
            for dlg in TF.form_dialogs():
                if not dlg.property(TF.MARK_FORM):
                    self.attach_form(dlg)

    def form_patch(self, dlg):
        """Phần đã thêm vào một hộp Feature Attributes (None nếu chưa)."""
        from . import tcvn_forms as TF

        self._prune()
        for f in self.forms:
            if f.dialog is not None and TF.same(f.dialog, dlg):
                return f
        return None

    def attach_form(self, dlg):
        """Thêm ô tích vào một hộp Feature Attributes (một lần). Trả về phần đã thêm hoặc None."""
        from . import tcvn_forms as TF

        if not self.running or not self.opts["forms"] or not TF.is_form_dialog(dlg) or dlg.property(TF.MARK_FORM):
            return None
        form = TF.dialog_form(dlg)
        if form is None or form.layer() is None:
            return None
        try:
            fp = TF.FormPatch(self, form, dlg)
        except Exception as e:  # noqa: BLE001
            log(f"không thêm được vào hộp Feature Attributes: {e}")
            return None
        self.forms.append(fp)
        return fp

    def attach(self, dlg):
        """Thêm ô tích vào một bảng thuộc tính (một lần). Trả về phần đã thêm hoặc None."""
        if not self.running or not is_table_dialog(dlg) or dlg.property(MARK):
            return None
        dv, tb = table_parts(dlg)
        if dv is None or tb is None:
            return None
        mm = dv.masterModel()
        layer = mm.layer() if mm is not None else None
        if layer is None or dv.tableView() is None:
            return None  # bảng chưa nạp xong: lượt quét sau làm tiếp
        try:
            p = _Patch(self, dlg, dv, tb)
        except Exception as e:  # noqa: BLE001
            log(f"không thêm được vào bảng thuộc tính: {e}")
            return None
        self.patches.append(p)
        dlg.destroyed.connect(p.on_dialog_destroyed)
        return p
