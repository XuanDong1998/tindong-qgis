"""Nhãn của lớp đang bật “TCVN3 → Unicode”: hiện chữ Unicode trên bản đồ mà không đổi dữ liệu.

Cách làm: khi bật, biểu thức nhãn của lớp được bọc tạm trong tcvn3_unicode(…) (nhãn theo trường "X" thành
tcvn3_unicode("X")); khi tắt (hoặc tắt plugin) trả lại đúng nhãn gốc. Cấu hình nhãn khác (phông, vị trí, quy tắc…) giữ
nguyên. Plugin ghi nhớ chính xác chuỗi đã bọc: người dùng tự đổi nhãn trong lúc bật thì giữ nhãn mới của người dùng.

Lưu project trong lúc đang bật: plugin thay phần <labeling> của lớp trong tệp project bằng nhãn GỐC (bỏ phần bọc), nên
tệp .qgs/.qgz không chứa tcvn3_unicode() và mở được ở máy không cài plugin. Lưu kiểu lớp (Save Style), nhân bản lớp,
sao chép kiểu trong lúc bật thì mang theo nhãn đã bọc: nên tắt trước."""
from __future__ import annotations

from qgis.core import (QgsExpression, QgsPalLayerSettings, QgsProject, QgsReadWriteContext, QgsRuleBasedLabeling,
                       QgsVectorLayerSimpleLabeling)
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QObject
from ..core.log import note as _log_note

FUNC = "tcvn3_unicode"


def _is_text(layer, name: str) -> bool:
    from .attr_unicode import is_text_field

    i = layer.fields().indexOf(name)
    return i >= 0 and is_text_field(layer.fields().at(i))


def _settings_of(lab):
    """[(khóa, QgsPalLayerSettings (bản sao), hàm ghi lại)] của một cấu hình nhãn (đơn giản / theo quy tắc)."""
    if lab is None:
        return []
    t = lab.type()
    if t == "simple":
        sl = lab if isinstance(lab, QgsVectorLayerSimpleLabeling) else sip.cast(lab, QgsVectorLayerSimpleLabeling)
        return [("", QgsPalLayerSettings(sl.settings()), lambda s, sl=sl: sl.setSettings(s))]
    if t == "rule-based":
        rb = lab if isinstance(lab, QgsRuleBasedLabeling) else sip.cast(lab, QgsRuleBasedLabeling)
        out, todo = [], [rb.rootRule()]
        while todo:
            r = todo.pop()
            if r is None:
                continue
            st = r.settings()
            if st is not None:
                out.append((r.ruleKey(), QgsPalLayerSettings(st), lambda s, r=r: r.setSettings(s)))
            todo.extend(r.children())
        return out
    return []


class LabelWrap:
    """Nhãn của MỘT lớp: bọc / bỏ bọc biểu thức nhãn."""

    def __init__(self, layer):
        self.layer = layer
        self.done = {}  # khóa quy tắc ("" = nhãn đơn giản) → (trường/biểu thức gốc, là biểu thức?, chuỗi đã bọc)

    def alive(self) -> bool:
        try:
            return not sip.isdeleted(self.layer)
        except RuntimeError:
            return False

    def _wrap(self, key: str, s) -> bool:
        rec = self.done.get(key)
        if rec is not None and s.isExpression and s.fieldName == rec[2]:
            return False  # đã bọc
        name, is_expr = s.fieldName, bool(s.isExpression)
        if not name or (not is_expr and not _is_text(self.layer, name)):
            return False  # nhãn số / không có nhãn: để nguyên
        inner = name if is_expr else QgsExpression.quotedColumnRef(name)
        wrapped = f"{FUNC}({inner})"
        s.fieldName, s.isExpression = wrapped, True
        self.done[key] = (name, is_expr, wrapped)
        return True

    def _unwrap(self, key: str, s, forget: bool = True) -> bool:
        rec = self.done.get(key)
        if rec is None:
            return False
        if forget:
            del self.done[key]
        name, is_expr, wrapped = rec
        if s.fieldName != wrapped:
            return False  # người dùng đã đổi nhãn trong lúc bật: giữ nhãn của họ
        s.fieldName, s.isExpression = name, is_expr
        return True

    def apply(self) -> int:
        """Bọc mọi nhãn chưa bọc của lớp. Trả số nhãn vừa bọc."""
        if not self.alive():
            return 0
        n = 0
        for key, s, put in _settings_of(self.layer.labeling()):
            if self._wrap(key, s):
                put(s)
                n += 1
        if n:
            self.layer.triggerRepaint()
        return n

    def remove(self) -> int:
        """Trả lại nhãn gốc. Trả số nhãn đã trả lại."""
        n = 0
        if self.alive():
            for key, s, put in _settings_of(self.layer.labeling()):
                if self._unwrap(key, s):
                    put(s)
                    n += 1
            if n:
                self.layer.triggerRepaint()
        self.done.clear()
        return n

    def unwrapped_clone(self):
        """Bản sao cấu hình nhãn hiện tại với phần bọc đã bỏ (để ghi vào tệp project)."""
        if not self.alive() or self.layer.labeling() is None:
            return None
        c = self.layer.labeling().clone()
        for key, s, put in _settings_of(c):
            if self._unwrap(key, s, forget=False):
                put(s)
        return c


class LabelManager(QObject):
    """Bọc nhãn cho các lớp đang bật; khi lưu project ghi nhãn gốc."""

    def __init__(self, mgr):
        super().__init__(mgr)
        self.mgr = mgr
        self.wraps = {}  # id lớp → LabelWrap
        self._on = False

    def start(self):
        if not self._on:
            QgsProject.instance().writeMapLayer.connect(self._write_layer)
            self._on = True

    def stop(self):
        for w in list(self.wraps.values()):
            try:
                w.remove()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.tcvn_labels:LabelManager.stop", _td_e)
        self.wraps = {}
        if self._on:
            try:
                QgsProject.instance().writeMapLayer.disconnect(self._write_layer)
            except (TypeError, RuntimeError):
                pass
            self._on = False

    def update(self, st):
        """Bọc / bỏ bọc nhãn của lớp theo trạng thái chung của lớp và tùy chọn “nhãn”."""
        from .attr_unicode import expr_ok

        want = bool(self.mgr.running and self.mgr.opts.get("labels", True) and st.on and st.alive() and expr_ok())
        w = self.wraps.get(st.lid)
        if want:
            if w is None:
                w = self.wraps[st.lid] = LabelWrap(st.layer)
            w.apply()
        elif w is not None:
            self.wraps.pop(st.lid).remove()

    def forget(self, lid: str):
        self.wraps.pop(lid, None)  # lớp đang bị xóa: không cần trả nhãn

    def _write_layer(self, layer, elem, doc):
        """Đang ghi tệp project: thay <labeling> của lớp đang bọc bằng nhãn gốc."""
        try:
            w = self.wraps.get(layer.id()) if layer is not None else None
            if w is None or not w.done:
                return
            c = w.unwrapped_clone()
            if c is None:
                return
            old = elem.firstChildElement("labeling")
            if old.isNull():
                return
            elem.replaceChild(c.save(doc, QgsReadWriteContext()), old)
        except Exception as e:  # noqa: BLE001 — không bao giờ làm hỏng việc lưu project
            from .attr_unicode import log

            log(f"ghi nhãn gốc vào project: {e}")
