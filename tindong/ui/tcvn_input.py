"""Lớp bảo vệ “gõ Unicode → ghi TCVN3” cho MỌI chỗ nhập.

Ô đại diện trên biểu mẫu và bộ vẽ ô của bảng (khi ô tích “TCVN3 → Unicode” đang bật) vẫn đổi ngay lúc gõ. Lớp bảo vệ này
chạy NGAY TRƯỚC KHI QGIS LƯU lớp (tín hiệu beforeCommitChanges), dù ô tích bật hay tắt, dù chữ vào từ đâu: bảng thuộc tính,
hộp Feature Attributes, sửa nhiều đối tượng, máy tính trường, thanh cập nhật nhanh, ô chọn có gõ, ô nhiều dòng, dán đối
tượng, gợi ý điền, plugin khác… Mọi ô chữ mới / đã sửa ở cột TCVN3 của lớp được xét (core/tcvn_input.plan); ô cần đổi được
đổi trong MỘT lệnh hoàn tác, rồi QGIS lưu như thường. Thanh thông báo ghi số ô đã đổi theo cột (không hiện giá trị: cột có
thể chứa họ tên). Ô lẫn hai bảng mã hoặc có ký tự bảng mã của lớp không ghi được: đổi phần chắc chắn, báo để bạn xem lại.
Không có lớp này, chữ Việt Unicode ngoài Latin-1 (ă, đ, ơ, ư, ạ…) lưu vào tệp cp1252 (shapefile, TAB WindowsLatin1)
thành dấu “?”.

Cột được xét: cột chữ (Text Edit, Unique Values, Hidden — không đụng Value Map, Value Relation… vì giá trị phải khớp danh
mục) mà dữ liệu ĐÃ LƯU là TCVN3 (đọc mẫu như ô tích TCVN3 → Unicode), cột bạn chọn thêm ở nút ▾ của bảng; cột chưa có chữ
có dấu (cột mới, cột trống) cũng được xét khi lớp có cột TCVN3 và không có cột nào là Unicode. Tắt: Cài đặt ▸ Bảng thuộc
tính ▸ “Chữ Unicode gõ vào lớp TCVN3 → tự ghi TCVN3 …” (thẻ Tự động · Khung · Hiển thị).
"""
from __future__ import annotations

from functools import partial

from qgis.core import Qgis, QgsFeatureRequest, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QObject

from ..core import tcvn_input as TI
from ..core.log import note as _log_note
from ..core.safe import esc
from .attr_unicode import NO_GEOMETRY, TITLE, _guard, codec_for, is_text_field, log, sample_detection
from ..i18n.qtx import tbar as _tdbar

ALLOWED_WIDGETS = ("", "TextEdit", "UniqueValues", "Hidden")
TEXT_MAX = 400          # tối đa số ô liệt kê lại để kiểm thử (last["cells"])


def _origin_ok(fields, i: int) -> bool:
    """Trường của nguồn dữ liệu hoặc thêm trong phiên sửa (không phải trường nối / trường biểu thức)."""
    try:
        o = fields.fieldOrigin(i)
        name = getattr(o, "name", None) or str(o)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.tcvn_input:_origin_ok", _td_e)
        return True
    return not any(k in str(name) for k in ("Join", "Expression"))


class InputGuard(QObject):
    """Theo dõi việc lưu của mọi lớp vector trong project; trước khi lưu, đổi chữ Unicode ở cột TCVN3 về TCVN3."""

    def __init__(self, mgr):
        super().__init__(mgr)
        self.mgr = mgr
        self.hooked: dict = {}      # id lớp → (lớp, [(tín hiệu, hàm)])
        self._det: dict = {}        # id lớp → (dấu, {tên cột: Detection}) theo dữ liệu ĐÃ LƯU
        self._uniq: dict = {}       # (id lớp, chỉ số) → tập giá trị đã lưu
        self.running = False
        self.last: dict = {}        # kết quả lần lưu gần nhất (để kiểm thử, gói chẩn đoán)

    # ---------- vòng đời ----------
    def start(self):
        if self.running:
            return
        self.running = True
        proj = QgsProject.instance()
        proj.layersAdded.connect(self._added)
        proj.layersWillBeRemoved.connect(self._removed)
        self._added(list(proj.mapLayers().values()))

    def stop(self):
        if not self.running:
            return
        self.running = False
        proj = QgsProject.instance()
        for sig, slot in ((proj.layersAdded, self._added), (proj.layersWillBeRemoved, self._removed)):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        for lid in list(self.hooked):
            self._unhook(lid)
        self._det, self._uniq = {}, {}

    def forget_all(self):
        """QGIS đang đóng: lớp đã bị hủy, chỉ bỏ tham chiếu."""
        self.running = False
        self.hooked, self._det, self._uniq = {}, {}, {}

    @_guard
    def _added(self, layers):
        for lyr in layers or []:
            if isinstance(lyr, QgsVectorLayer) and lyr.id() not in self.hooked:
                self._hook(lyr)

    @_guard
    def _removed(self, ids):
        for lid in ids or []:
            self._unhook(str(lid))

    def _hook(self, lyr):
        lid = lyr.id()
        pairs = [(lyr.beforeCommitChanges, partial(self._before, lid)),
                 (lyr.afterCommitChanges, partial(self._ended, lid)),
                 (lyr.afterRollBack, partial(self._ended, lid)),
                 (lyr.updatedFields, partial(self._after, lid))]
        ok = []
        for sig, slot in pairs:
            try:
                sig.connect(slot)
                ok.append((sig, slot))
            except (TypeError, RuntimeError, AttributeError) as e:
                _log_note("ui.tcvn_input:_hook", e)
        self.hooked[lid] = (lyr, ok)

    def _unhook(self, lid: str):
        item = self.hooked.pop(lid, None)
        if item is None:
            return
        for sig, slot in item[1]:
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._forget(lid)

    def _forget(self, lid: str):
        self._det.pop(lid, None)
        for k in [k for k in self._uniq if k[0] == lid]:
            self._uniq.pop(k, None)

    @_guard
    def _after(self, lid, *_a):
        """Đã lưu / bỏ sửa / đổi trường: dữ liệu đã lưu đổi — đọc lại mẫu khi cần."""
        self._forget(lid)
        TI.forget(lid)

    @_guard
    def _ended(self, lid, *_a):
        """Đã lưu / bỏ sửa: cột vừa chuyển mã được nhận lại từ dữ liệu đã lưu."""
        self._after(lid)
        TI.forget_converted(lid)

    @staticmethod
    def _converted(lyr) -> tuple[set, set]:
        """Phần “Chuyển mã chữ” vừa đổi tại chỗ (chưa lưu, chưa hoàn tác): xem core/tcvn_input.converted."""
        st = lyr.undoStack()
        return TI.converted(lyr.id(), lambda p: 0 < p <= st.index() and st.command(p - 1).text() == TI.CONVERT_TEXT)

    # ---------- cột TCVN3 ----------
    def _detection(self, lyr) -> dict:
        prov = lyr.dataProvider()
        try:
            stamp = (tuple(prov.fields().names()), int(prov.featureCount()))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.tcvn_input:_detection", _td_e)
            stamp = None
        hit = self._det.get(lyr.id())
        if hit is not None and hit[0] == stamp:
            return hit[1]
        try:
            det = sample_detection(prov)    # dữ liệu ĐÃ LƯU: chữ vừa gõ trong phiên sửa không làm lệch kết luận
        except Exception as e:  # noqa: BLE001
            log(f"đọc mẫu dữ liệu đã lưu: {e}", Qgis.MessageLevel.Info)
            det = {}
        self._det[lyr.id()] = (stamp, det)
        return det

    def targets(self, lyr) -> dict:
        """{chỉ số trường: tên} các cột chữ của lớp cần giữ TCVN3."""
        out = {}
        try:
            st = self.mgr.state(lyr)
            # a column converted to TCVN3 and not saved yet still looks like Unicode in the stored data
            include, exclude = set(st.include) | st.conv[2], st.unticked()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.tcvn_input:targets/state", _td_e)
            include, exclude = set(), set()
        off = self._converted(lyr)[0]      # cột vừa chuyển khỏi TCVN3: dữ liệu đã lưu còn là TCVN3 nhưng cột thì không
        exclude |= off
        det = self._detection(lyr)
        any_tcvn = any(d.is_tcvn3 for n, d in det.items() if n not in off)
        any_uni = bool(off) or any(d.n_uni > d.n_tcvn for d in det.values())
        if not any_tcvn and not include:
            return out
        fields = lyr.fields()
        for i in range(fields.count()):
            f = fields.at(i)
            n = f.name()
            if n in exclude or not is_text_field(f) or not _origin_ok(fields, i):
                continue
            try:
                w = lyr.editorWidgetSetup(i).type()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.tcvn_input:targets/widget", _td_e)
                w = ""
            if w not in ALLOWED_WIDGETS:
                continue
            d = det.get(n)
            undecided = d is None or (d.n_tcvn == 0 and d.n_uni == 0)
            if n in include or (d is not None and d.is_tcvn3) or (undecided and any_tcvn and not any_uni):
                out[i] = n
        return out

    def _existing(self, lyr, idx: int):
        def has(v) -> bool:
            key = (lyr.id(), idx)
            vals = self._uniq.get(key)
            if vals is None:
                vals = set()
                try:
                    prov = lyr.dataProvider()
                    if idx < prov.fields().count() and prov.fields().at(idx).name() == lyr.fields().at(idx).name():
                        vals = {x for x in prov.uniqueValues(idx, 200000) if isinstance(x, str)}
                except Exception as _td_e:  # noqa: BLE001
                    _log_note("ui.tcvn_input:_existing", _td_e)
                self._uniq[key] = vals
            return v in vals
        return has

    # ---------- trước khi lưu ----------
    @_guard
    def _before(self, lid, *_a):
        if not self.running or not self.mgr.opts.get("input", True):
            return
        item = self.hooked.get(lid)
        lyr = item[0] if item is not None else QgsProject.instance().mapLayer(lid)
        if lyr is None:
            return
        res = self.fix_layer(lyr)
        self.last = res
        self._report(lyr, res)

    def fix_layer(self, lyr) -> dict:
        """Đổi chữ Unicode ở cột TCVN3 trong phần đang sửa (chưa lưu) của lớp. Trả thống kê."""
        res = {"layer": lyr.name(), "doi": {}, "lan": {}, "khong": {}, "cells": []}
        eb = lyr.editBuffer() if lyr.isEditable() else None
        if eb is None:
            return res
        changed = eb.changedAttributeValues() or {}
        added = eb.addedFeatures() or {}
        if not changed and not added:
            return res
        cand = []          # (fid, chỉ số, giá trị mới)
        for fid, attrs in changed.items():
            for idx, v in (attrs or {}).items():
                if isinstance(v, str) and v and not v.isascii():
                    cand.append((int(fid), int(idx), v))
        for fid, f in added.items():
            try:
                attrs = f.attributes()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.tcvn_input:fix_layer/added", _td_e)
                continue
            for idx, v in enumerate(attrs):
                if isinstance(v, str) and v and not v.isascii():
                    cand.append((int(fid), idx, v))
        if not cand:
            return res
        tg = self.targets(lyr)
        wrote = self._converted(lyr)[1]    # chữ TCVN3 lệnh chuyển mã vừa ghi (“cỏ” ghi là “cá”): không phải chữ gõ
        cand = [c for c in cand if c[1] in tg and (c[0], c[2]) not in wrote]
        if not cand:
            return res
        olds = self._committed(lyr, cand)
        codec = codec_for(lyr)
        todo = []
        for fid, idx, v in cand:
            raw, kind = TI.plan(olds.get((fid, idx)), v, codec, self._existing(lyr, idx), lyr.id())
            if kind:
                res[kind][tg[idx]] = res[kind].get(tg[idx], 0) + 1
            if raw is not None:
                todo.append((fid, idx, v, raw))
        if todo:
            lyr.beginEditCommand("Forest and Parcel Toolkit: chữ Unicode → TCVN3 (khớp lớp)")
            try:
                for fid, idx, v, raw in todo:
                    lyr.changeAttributeValue(fid, idx, raw, v)
                    TI.note(lyr.id(), raw)
                    if len(res["cells"]) < TEXT_MAX:
                        res["cells"].append((fid, tg[idx]))
                lyr.endEditCommand()
            except Exception as e:  # noqa: BLE001
                lyr.destroyEditCommand()
                log(f"đổi chữ Unicode → TCVN3 trước khi lưu: {e}")
                res["doi"] = {}
                res["cells"] = []
        return res

    @staticmethod
    def _committed(lyr, cand) -> dict:
        """{(fid, chỉ số): giá trị đã lưu} của các ô cần xét (đối tượng mới: không có)."""
        out = {}
        fids = sorted({fid for fid, _i, _v in cand if fid >= 0})
        if not fids:
            return out
        prov = lyr.dataProvider()
        n_prov = prov.fields().count()
        idxs = sorted({i for _f, i, _v in cand if i < n_prov})
        if not idxs:
            return out
        try:
            req = QgsFeatureRequest().setFilterFids(fids)
            req.setFlags(NO_GEOMETRY)
            req.setSubsetOfAttributes(idxs)
            for f in prov.getFeatures(req):
                attrs = f.attributes()
                for i in idxs:
                    if i < len(attrs):
                        out[(int(f.id()), i)] = attrs[i]
        except Exception as e:  # noqa: BLE001
            log(f"đọc giá trị đã lưu: {e}", Qgis.MessageLevel.Info)
        return out

    def _report(self, lyr, res: dict):
        bar = None
        try:
            bar = _tdbar(self.mgr.iface.messageBar()) if self.mgr.iface is not None else None
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.tcvn_input:_report", _td_e)
        n_doi = sum(res["doi"].values())
        n_bad = sum(res["lan"].values()) + sum(res["khong"].values())
        if not n_doi and not n_bad:
            return
        name = lyr.name()

        def cols(d):
            return ", ".join(f"{k} {v}" for k, v in sorted(d.items()))

        if n_doi:
            msg = f"Đã ghi {n_doi} ô chữ Unicode thành TCVN3 cho khớp lớp «{name}» ({cols(res['doi'])})."
            log(msg, Qgis.MessageLevel.Info)
            if bar is not None and not n_bad:
                bar.pushMessage(TITLE, esc(msg), Qgis.MessageLevel.Info, 6)     # the bar draws HTML
        if n_bad:
            parts = []
            if res["khong"]:
                parts.append(f"có ký tự bảng mã của lớp không ghi được (lưu thành dấu ?): {cols(res['khong'])}")
            if res["lan"]:
                parts.append(f"lẫn chữ Unicode với chữ TCVN3 (đã đổi phần chữ Unicode chắc chắn): {cols(res['lan'])}")
            msg = (f"Lớp «{name}»: " + ("đã ghi " + str(n_doi) + " ô Unicode thành TCVN3; " if n_doi else "")
                   + "; ".join(parts) + ". Bạn xem lại các ô này (bật TCVN3 → Unicode rồi sửa).")
            log(msg)
            if bar is not None:
                bar.pushMessage(TITLE, esc(msg), Qgis.MessageLevel.Warning, 10)
