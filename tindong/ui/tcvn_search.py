"""Chữ TCVN3 → Unicode cho các ô TÌM của QGIS:
- biểu mẫu chọn / lọc đối tượng của bảng thuộc tính (nút phễu “Select/filter features using form”, Ctrl+F);
- hộp “Select Features by Value” (F3);
- ô “Field Filter” ở đáy bảng thuộc tính (nút lọc ▸ Field Filter ▸ cột).

Mỗi ô tìm chữ của QGIS (QgsDefaultSearchWidgetWrapper: ô nhập có gợi ý giá trị + ô “Case sensitive”) của cột đang hiện
Unicode được thay bằng một ô “đại diện”:
- gõ chữ Unicode (có dấu hoặc không dấu); danh sách gợi ý hiện giá trị Unicode, tìm không cần dấu (“duc” → “Đức”);
- plugin đổi chữ vừa gõ sang TCVN3 đúng cách dữ liệu đang ghi (chữ hoa / thường của ă â đ ê ô ơ ư) rồi đặt vào ô gốc của
  QGIS (đang ẩn), nên biểu thức QGIS dựng (LIKE / ILIKE / =) so đúng với dữ liệu TCVN3; nút điều kiện bên cạnh
  (“Exclude Field” → “Contains”…) bật như khi gõ trực tiếp;
- chọn một gợi ý: ô gốc nhận đúng giá trị TCVN3 của dòng đó (so “bằng” khớp từng byte).
Bỏ tích “TCVN3 → Unicode” của lớp: gỡ ô đại diện, hiện lại ô gốc. Dữ liệu không đổi."""
from __future__ import annotations

import unicodedata

from qgis.gui import QgsDefaultSearchWidgetWrapper, QgsFilterLineEdit
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QObject, QStringListModel, Qt, QTimer
from qgis.PyQt.QtWidgets import QBoxLayout, QCompleter, QGridLayout

from ..core import colfilter as C
from ..core import vnenc as V
from .attr_unicode import _guard, log
from ..core.log import note as _log_note

WRAPPER_CLASS = "QgsDefaultSearchWidgetWrapper"
PROXY_NAME = "tdpub_tcvn3_search_proxy"
MAX_SUGGEST = 100


def _dead(o) -> bool:
    try:
        return o is None or sip.isdeleted(o)
    except RuntimeError:
        return True


def owner_form(w):
    try:
        p, n = w.parentWidget(), 0
        while p is not None and n < 80:
            if p.inherits("QgsAttributeForm"):
                return p
            p, n = p.parentWidget(), n + 1
    except RuntimeError:
        pass
    return None


def search_wrappers(root) -> list:
    """Các ô tìm chữ của QGIS (QgsDefaultSearchWidgetWrapper và lớp con như QgsTextEditSearchWidgetWrapper) nằm trong
    `root` (đối tượng Qt con, mọi cấp)."""
    out = []
    try:
        objs = root.findChildren(QObject)
    except RuntimeError:
        return out
    for o in objs:
        try:
            if not o.inherits(WRAPPER_CLASS):  # gồm QgsTextEditSearchWidgetWrapper (ô Text Edit) kế thừa lớp này
                continue
            w = o if isinstance(o, QgsDefaultSearchWidgetWrapper) else sip.cast(o, QgsDefaultSearchWidgetWrapper)
            le = w.lineEdit()
            if le is None or _dead(le):
                continue
            out.append(w)
        except (RuntimeError, TypeError, AttributeError):
            continue
    return out


def key(o):
    try:
        return sip.unwrapinstance(o)
    except (TypeError, RuntimeError):
        return id(o)


class SearchProxy(QObject):
    """Ô đại diện Unicode cho MỘT ô tìm chữ của QGIS trên cột TCVN3."""

    def __init__(self, owner, st, wrapper):
        super().__init__(owner)
        self.owner, self.st, self.w = owner, st, wrapper
        self.le = wrapper.lineEdit()
        self.fi = int(wrapper.fieldIndex())
        self.layer = wrapper.layer()
        self.name = self.layer.fields().at(self.fi).name()
        self.cb = wrapper.caseSensitiveCheckBox()
        le = self.le
        parent = le.parentWidget()
        lay = parent.layout() if parent is not None else None
        idx = lay.indexOf(le) if lay is not None else -1
        if idx < 0 or not isinstance(lay, (QBoxLayout, QGridLayout)):
            raise ValueError(f"không đặt được ô tìm đại diện cho «{self.name}»")
        px = QgsFilterLineEdit(parent)
        px.setObjectName(PROXY_NAME)
        px.setShowClearButton(True)
        px.setSizePolicy(le.sizePolicy())
        px.setMinimumSize(le.minimumSize())
        px.setMaximumSize(le.maximumSize())
        px.setFont(le.font())
        px.setPlaceholderText(le.placeholderText() or "Gõ chữ Unicode, có thể không dấu")
        px.setToolTip("Gõ chữ Unicode (có thể không dấu). Plugin đổi sang TCVN3 đúng như dữ liệu đang lưu để QGIS tìm.")
        if isinstance(lay, QBoxLayout):
            lay.insertWidget(idx, px, lay.stretch(idx))
        else:
            r, c, rs, cs = lay.getItemPosition(idx)
            lay.addWidget(px, r, c, rs, cs)
        self.lay, self.px, self.parent = lay, px, parent
        self._old_proxy = parent.focusProxy() if parent is not None else None
        try:
            if parent is not None and self._old_proxy is not None and key(self._old_proxy) == key(le):
                parent.setFocusProxy(px)  # QGIS đặt con trỏ vào ô tìm (Field Filter): vào ô đại diện, không vào ô ẩn
        except RuntimeError:
            pass
        self.model = QStringListModel(self)
        comp = QCompleter(self.model, px)
        comp.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setMaxVisibleItems(12)
        px.setCompleter(comp)
        self.comp = comp
        self._values = None   # {chữ hiện: [giá trị gốc]}
        self._raws = None
        self._pushing = False
        self._removed = False
        self._suggest_timer = QTimer(self)
        self._suggest_timer.setSingleShot(True)
        self._suggest_timer.setInterval(120)
        self._suggest_timer.timeout.connect(self._suggest)
        px.textEdited.connect(self._edited)
        px.returnPressed.connect(self._return)
        px.cleared.connect(self._cleared)
        comp.activated[str].connect(self._picked)
        le.textChanged.connect(self._le_changed)
        if self.cb is not None:
            self.cb.toggled.connect(self._recase)
        self._show(le.text())
        had_focus = le.hasFocus()
        le.hide()
        px.show()
        if had_focus:
            px.setFocus()

    # ---------- dữ liệu gợi ý ----------
    def values(self) -> dict:
        if self._values is None:
            vals = {}
            raws = []
            try:
                for r in self.layer.uniqueValues(self.fi):
                    if not isinstance(r, str) or not r:
                        continue
                    raws.append(r)
                    d = unicodedata.normalize("NFC", self.st.show_text(r))
                    vals.setdefault(d, []).append(r)
            except Exception as e:  # noqa: BLE001
                log(f"ô tìm: đọc giá trị «{self.name}»: {e}")
            self._values, self._raws = vals, raws
        return self._values

    def raws(self) -> list:
        self.values()
        return self._raws or []

    def case_sensitive(self) -> bool:
        try:
            return self.cb is not None and not _dead(self.cb) and self.cb.isChecked()
        except RuntimeError:
            return False

    # ---------- đồng bộ ----------
    def raw_for(self, text: str) -> str:
        n = unicodedata.normalize("NFC", text or "")
        if not n:
            return ""
        exact = self.values().get(n)
        if exact:
            return exact[0]  # đúng một giá trị có trong dữ liệu: dùng nguyên byte gốc
        return V.best_search_raw(n, self.raws(), self.case_sensitive())

    def _push(self, raw: str, user: bool = True):
        self._pushing = True
        try:
            self.le.setText(raw)  # QGIS dựng lại biểu thức từ chữ trong ô gốc
        finally:
            self._pushing = False
        if raw and user:
            try:
                self.w.valueChanged.emit()  # bật nút điều kiện (“Exclude Field” → “Contains”…) như khi gõ
            except RuntimeError:
                pass

    def _show(self, raw: str):
        shown = raw if not raw else unicodedata.normalize("NFC", self.st.show_text(raw))
        self.px.setText(shown)

    @_guard
    def _edited(self, text: str):
        self._push(self.raw_for(text))
        self._suggest_timer.start()

    @_guard
    def _suggest(self):
        if self._removed or _dead(self.px):
            return
        q = C.fold(self.px.text().strip())
        if not q:
            self.model.setStringList([])
            return
        hits = [d for d in self.values() if q in C.fold(d)]
        from .col_filter import collator

        col = collator()
        hits.sort(key=lambda d: (not C.fold(d).startswith(q), col.sortKey(d)))
        self.model.setStringList(hits[:MAX_SUGGEST])
        if hits and self.px.hasFocus():
            self.comp.complete()

    @_guard
    def _picked(self, text: str):
        n = unicodedata.normalize("NFC", text or "")
        raws = self.values().get(n)
        self.px.setText(n)
        self._push(raws[0] if raws else self.raw_for(n))

    @_guard
    def _return(self):
        if self.le.text() != self.raw_for(self.px.text()):
            self._push(self.raw_for(self.px.text()))
        self.le.returnPressed.emit()  # Field Filter ở đáy bảng: Enter để lọc

    @_guard
    def _cleared(self):
        self._push("", user=False)  # ô gốc rỗng → QGIS tắt điều kiện (“Exclude Field”)

    @_guard
    def _le_changed(self, text: str):
        if self._pushing or self._removed:
            return
        self._show(text)  # QGIS đặt lại ô (Reset form, chọn đối tượng khác…)

    @_guard
    def _recase(self, *_a):
        if self.px.text():
            self._push(self.raw_for(self.px.text()))

    def remove(self):
        if self._removed:
            return
        self._removed = True
        if _dead(self.px):
            # ô đại diện đã bị hủy cùng khung chứa (QGIS bỏ ô tìm, đổi cột Field Filter): ô gốc cũng đã bị hủy theo,
            # không chạm vào nữa (đối tượng do QGIS tạo, Python không biết đã bị hủy)
            return
        for sig, slot in ((getattr(self.px, "textEdited", None), self._edited),
                          (getattr(self.px, "returnPressed", None), self._return),
                          (getattr(self.px, "cleared", None), self._cleared),
                          (getattr(self.le, "textChanged", None), self._le_changed)):
            try:
                if sig is not None:
                    sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        try:
            if self.cb is not None and not _dead(self.cb):
                self.cb.toggled.disconnect(self._recase)
        except (TypeError, RuntimeError):
            pass
        try:
            if not _dead(self.parent) and self._old_proxy is not None and not _dead(self._old_proxy):
                self.parent.setFocusProxy(self._old_proxy)
            if not _dead(self.le):
                self.le.show()
            if not _dead(self.px):
                if not _dead(self.lay):
                    self.lay.removeWidget(self.px)
                self.px.hide()
                self.px.deleteLater()
        except RuntimeError:
            pass


class SearchProxies:
    """Tập ô đại diện của một nơi (một biểu mẫu tìm hoặc thanh Field Filter của một bảng)."""

    def __init__(self, owner):
        self.owner = owner
        self.items = {}  # khóa ô tìm → SearchProxy

    def sync(self, st, wrappers, on: bool):
        """Gắn ô đại diện cho các ô tìm của cột TCVN3 khi đang bật; gỡ ô không còn cần."""
        want = {}
        if on and st is not None:
            try:
                targets = st.target_fields()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.tcvn_search:SearchProxies.sync", _td_e)
                targets = set()
            for w in wrappers:
                try:
                    if int(w.fieldIndex()) in targets and w.layer() is not None and w.layer().id() == st.lid:
                        want[key(w)] = w
                except RuntimeError:
                    continue
        for k in list(self.items):
            p = self.items[k]
            if k not in want or p._removed or _dead(p.le) or _dead(p.px):
                self.items.pop(k).remove()
        for k, w in want.items():
            if k in self.items:
                continue
            try:
                self.items[k] = SearchProxy(self.owner, st, w)
            except Exception as e:  # noqa: BLE001
                log(f"ô tìm đại diện: {e}")

    def proxy_for(self, name: str):
        for p in self.items.values():
            if p.name == name:
                return p
        return None

    def remove(self):
        for p in list(self.items.values()):
            try:
                p.remove()
            except Exception as e:  # noqa: BLE001
                log(f"gỡ ô tìm đại diện: {e}")
        self.items = {}
