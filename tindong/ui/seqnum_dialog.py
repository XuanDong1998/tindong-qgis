"""Đánh số thứ tự lô (nhiều tiêu chí) — 4.7.0. Lõi: core/seqnum.py.

Dùng lại khung hộp của 4.6.0 (ui/cnbd_stt_dialog._Base: chọn lớp, tab Cài đặt / Xem trước, chỉ đối tượng đang chọn, Lưu
ngay, nhật ký .csv, OK chỉ bật khi xem trước còn mới, ghi trong MỘT lệnh hoàn tác, nút Khôi phục giá trị cũ) — không sửa
hộp cũ. Tiêu chí như hộp Sort của Excel: “Xếp theo … rồi theo …” (4 dòng), mỗi dòng chọn trường hoặc vị trí trên bản đồ,
chiều tăng / giảm, cách so (tự nhiên, số, chữ)."""
from __future__ import annotations

from qgis.core import QgsDistanceArea, QgsField, QgsProject
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QSpinBox, QWidget

from .. import settings as S
from ..compat import T_INT, T_STR
from ..core import cnbd_stt as C
from ..core import safe as K
from ..core import seqnum as Q
from ..core.log import note as _log_note
from . import attr_write as AW
from .cnbd_stt_dialog import (NONE, _Base, _combo, _n, _open, _Pos, combo_value, fill_combo, read_features,
                              vector_layers)
from ..i18n.qtx import QLabel as _td_QLabel

DIRS = (("Tăng dần (nhỏ → lớn, A → Z)", False), ("Giảm dần (lớn → nhỏ, Z → A)", True))
ROW_LABELS = ("Xếp theo", "rồi theo", "rồi theo", "rồi theo")


def _vn(v: float, d: int = 4) -> str:
    from ..core.coords import fmt_num

    return fmt_num(v, d)


class SeqDialog(_Base):
    KIND = "seq"
    SEL_DEFAULT = True       # có lô đang chọn → mặc định chỉ đánh số lô chọn (như Field Calculator)
    TITLE = "Đánh số thứ tự lô (nhiều tiêu chí)"
    INTRO = ("Xếp lô theo tối đa 4 tiêu chí như hộp Sắp xếp (Sort) của Excel — trường bất kỳ (nhỏ → lớn, A → Z hoặc "
             "ngược lại) hoặc vị trí trên bản đồ, diện tích — rồi ghi số thứ tự vào trường đích. Có thể đánh lại theo "
             "nhóm (mỗi khoảnh, mỗi xã), chỉ đánh lô chưa có số, cho lô cùng giá trị cùng số. Xem trước rồi mới ghi — "
             "một lần Ctrl+Z hoàn tác.")
    TONES = {"change": "#c8e6c9", "flag": "#fff3cd"}
    FILTER = "Chỉ hiện dòng có số mới khác số cũ"
    SEL_TIP = ("Chỉ các lô đang chọn được xếp và đánh số; lô khác giữ nguyên (số đã có của chúng vẫn được tính khi lấy "
               "số tiếp theo)")
    DST_DEFAULT = "STT"

    _names: list = []
    _presets: list = []

    def __init__(self, iface, layer=None, parent=None):
        super().__init__(iface, layer, parent)
        self.setObjectName("td_seq470")

    # ---------------------------------------------------------------- dựng hộp
    def build(self):
        f = self.form
        self.c_dst = _combo([], editable=True)
        self.dst_note = _td_QLabel("")
        self.dst_note.setStyleSheet("color:#555;")
        self.dst_note.setWordWrap(True)
        self.dst_note.setTextFormat(Qt.TextFormat.PlainText)
        self.c_preset = QComboBox()
        self.c_preset.setToolTip("Điền nhanh các dòng tiêu chí; sửa tiếp được")
        self.c_preset.activated.connect(lambda i: self._apply_preset(i))
        f.addRow("Trường ghi số thứ tự", self.c_dst)
        f.addRow("", self.dst_note)
        f.addRow("Mẫu nhanh", self.c_preset)
        self.crit = []
        shrink = QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        for i in range(Q.MAX_CRIT):
            ck = QComboBox()
            ck.setSizeAdjustPolicy(shrink)
            ck.setMinimumContentsLength(14)
            cd = QComboBox()
            for t, v in DIRS:
                cd.addItem(t, v)
            ch = QComboBox()
            for k, t in Q.HOW.items():
                ch.addItem(t, k)
            for c in (cd, ch):          # chữ dài: ô co lại (cắt bớt), danh sách xổ xuống vẫn đủ chữ
                c.setSizeAdjustPolicy(shrink)
                c.setMinimumContentsLength(8)
                c.view().setMinimumWidth(c.view().sizeHintForColumn(0) + 24)
            ch.setToolTip("Tự nhiên: 2 < 10, 2a < 2b, chữ theo bảng chữ cái tiếng Việt. Theo số: ô không phải số coi "
                          "như trống. Theo chữ: so từng ký tự như Excel (10 đứng trước 2)")
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(ck, 3)
            h.addWidget(cd, 2)
            h.addWidget(ch, 2)
            f.addRow(ROW_LABELS[i], row)
            ck.currentIndexChanged.connect(lambda _i, k=i: self._crit_ui(k))
            self.crit.append((ck, cd, ch))
        self.c_g1 = _combo([], none=NONE)
        self.c_g2 = _combo([], none=NONE)
        self.c_g1.setToolTip("Mỗi nhóm (ví dụ mỗi tiểu khu, mỗi khoảnh, mỗi xã) đánh lại từ số bắt đầu")
        self.c_g2.setToolTip("Nhóm thứ hai (ví dụ khoảnh trong tiểu khu)")
        gw = QWidget()
        gh = QHBoxLayout(gw)
        gh.setContentsMargins(0, 0, 0, 0)
        gh.addWidget(self.c_g1, 1)
        gh.addWidget(_td_QLabel("+"))
        gh.addWidget(self.c_g2, 1)
        f.addRow("Đánh lại từ đầu theo nhóm", gw)
        self.c_method = QComboBox()
        for k, t in Q.METHODS.items():
            self.c_method.addItem(t, k)
        self.c_method.setSizeAdjustPolicy(shrink)
        self.c_method.setMinimumContentsLength(24)
        self.c_method.setToolTip("Giữ số đã có: lô mới (ô số thứ tự còn trống) lấy số tiếp theo trong nhóm, không đánh "
                                 "lại lô cũ — như cập nhật sau khi tách, thêm lô")
        self.c_ties = QComboBox()
        for k, t in Q.TIES.items():
            self.c_ties.addItem(t, k)
        self.c_ties.setSizeAdjustPolicy(shrink)
        self.c_ties.setMinimumContentsLength(24)
        self.c_preset.setSizeAdjustPolicy(shrink)
        self.c_preset.setMinimumContentsLength(24)
        self.c_ties.setToolTip("Lô bằng nhau ở mọi tiêu chí: mỗi lô một số (xếp theo FID) hoặc chung một số — ví dụ "
                               "đánh STT hộ theo tên chủ hộ: các lô của cùng một hộ cùng một số")
        self.s_start = QSpinBox()
        self.s_start.setRange(-999_999_999, 999_999_999)
        self.s_step = QSpinBox()
        self.s_step.setRange(1, 100_000)
        self.c_nulls = QComboBox()
        self.c_nulls.addItem("Ô trống xếp cuối", True)
        self.c_nulls.addItem("Ô trống xếp đầu", False)
        sw = QWidget()
        sh = QHBoxLayout(sw)
        sh.setContentsMargins(0, 0, 0, 0)
        sh.addWidget(_td_QLabel("Bắt đầu từ"))
        sh.addWidget(self.s_start)
        sh.addWidget(_td_QLabel("bước"))
        sh.addWidget(self.s_step)
        sh.addStretch(1)
        f.addRow("Cách đánh", self.c_method)
        f.addRow("Lô cùng giá trị", self.c_ties)
        f.addRow("Số", sw)
        f.addRow("Ô trống", self.c_nulls)
        self.s_pad = QSpinBox()
        self.s_pad.setRange(0, 12)
        self.s_pad.setSpecialValueText("không")
        self.e_pre = QLineEdit()
        self.e_pre.setMaxLength(20)
        self.e_pre.setPlaceholderText("vd L")
        self.e_suf = QLineEdit()
        self.e_suf.setMaxLength(20)
        self.e_suf.setPlaceholderText("vd -TK")
        tw = QWidget()
        th = QHBoxLayout(tw)
        th.setContentsMargins(0, 0, 0, 0)
        th.addWidget(_td_QLabel("đệm số 0"))
        th.addWidget(self.s_pad)
        th.addWidget(_td_QLabel("tiền tố"))
        th.addWidget(self.e_pre, 1)
        th.addWidget(_td_QLabel("hậu tố"))
        th.addWidget(self.e_suf, 1)
        self.fmt_note = _td_QLabel("")
        self.fmt_note.setStyleSheet("color:#555;")
        self.fmt_note.setTextFormat(Qt.TextFormat.PlainText)
        f.addRow("Dạng chữ (trường chữ)", tw)
        f.addRow("", self.fmt_note)
        o = S.json_get("seq470_opts", {})
        self._set_combo(self.c_method, o.get("method", "all"))
        self._set_combo(self.c_ties, o.get("ties", "row"))
        self.s_start.setValue(int(o.get("start", 1)))
        self.s_step.setValue(max(1, int(o.get("step", 1))))
        self.c_nulls.setCurrentIndex(0 if o.get("nulls_last", True) else 1)
        self.s_pad.setValue(int(o.get("pad", 0)))
        self.e_pre.setText(str(o.get("prefix", "")))
        self.e_suf.setText(str(o.get("suffix", "")))
        self.c_dst.editTextChanged.connect(lambda _t: self._dst_ui())
        self.c_method.currentIndexChanged.connect(lambda _i: self._method_ui())
        for w in (self.s_pad, self.e_pre, self.e_suf, self.s_start):
            sig = getattr(w, "valueChanged", None) or getattr(w, "textChanged")
            sig.connect(lambda *_a: self._fmt_ui())
        self.watch(self.c_dst, self.c_g1, self.c_g2, self.c_method, self.c_ties, self.s_start, self.s_step,
                   self.c_nulls, self.s_pad, *[w for row in self.crit for w in row])
        for w in (self.e_pre, self.e_suf):
            w.textChanged.connect(lambda *_a: self._stale("Cài đặt đã đổi"))
        self._method_ui()

    @staticmethod
    def _set_combo(c, data):
        i = c.findData(data)
        if i >= 0:
            c.setCurrentIndex(i)

    # ---------------------------------------------------------------- trường
    def _spatial(self) -> bool:
        try:
            return self.layer is not None and self.layer.isSpatial()
        except RuntimeError:
            return False

    def _fill_crit(self, c: QComboBox, cur: str, allow_none: bool):
        c.blockSignals(True)
        c.clear()
        if allow_none:
            c.addItem(NONE, "")
        for k, t in Q.SPECIAL.items():
            if k in Q.SPATIAL and not self._spatial():
                continue
            c.addItem(t, k)
        c.insertSeparator(c.count())
        for n in self._names:
            c.addItem(n, n)
        i = c.findData(cur) if cur is not None else -1
        c.setCurrentIndex(i if i >= 0 else 0)
        c.blockSignals(False)

    def _crit_ui(self, k: int):
        ck, cd, ch = self.crit[k]
        key = ck.currentData() or ""
        special = key in Q.SPECIAL
        if not hasattr(self, "_was_special"):
            self._was_special = {}
        was = self._was_special
        ch.setEnabled(bool(key) and not special)
        if special:
            self._set_combo(ch, "num")
        elif was.get(k):                   # vừa đổi từ vị trí / diện tích sang trường: về cách so tự nhiên
            self._set_combo(ch, "nat")
        was[k] = special
        cd.setEnabled(bool(key))

    def _kind(self, name: str) -> str:
        lyr = self.layer
        if lyr is None or not name or lyr.fields().indexOf(name) < 0:
            return "text" if (self.s_pad.value() or self.e_pre.text() or self.e_suf.text()) else "int"
        return AW.kind_of(lyr.fields().field(name))

    def _dst_ui(self):
        name = combo_value(self.c_dst)
        lyr = self.layer
        k = self._kind(name)
        if lyr is None or not name:
            self.dst_note.setText("")
        elif lyr.fields().indexOf(name) < 0:
            self.dst_note.setText(f"Trường {name} chưa có — sẽ tạo ({'chữ' if k == 'text' else 'số nguyên'}) khi ghi.")
        elif k not in ("int", "float", "text"):
            self.dst_note.setText(f"⚠ Trường {name} không phải số hoặc chữ — chọn trường khác.")
        else:
            self.dst_note.setText({"int": "Ghi số nguyên.", "float": "Ghi số thực.",
                                   "text": "Ghi dạng chữ (đệm số 0, tiền tố, hậu tố dùng được)."}[k])
        self._fmt_ui()

    def _fmt_ui(self):
        k = self._kind(combo_value(self.c_dst))
        for w in (self.s_pad, self.e_pre, self.e_suf):
            w.setEnabled(k == "text" or self.layer is None or
                         self.layer.fields().indexOf(combo_value(self.c_dst)) < 0)
        f = Q.Fmt("text", self.s_pad.value(), self.e_pre.text(), self.e_suf.text())
        n = self.s_start.value()
        if k == "text" or (self.layer is not None and self.layer.fields().indexOf(combo_value(self.c_dst)) < 0):
            self.fmt_note.setText(f"Ví dụ: {Q.make_value(n, f)}, {Q.make_value(n + self.s_step.value(), f)}…")
        else:
            self.fmt_note.setText("Trường số: ghi số, không đệm / tiền tố / hậu tố.")

    def _method_ui(self):
        self.c_ties.setEnabled(self.c_method.currentData() == "all")

    def fill_fields(self, names, mem):
        self._names = list(names)
        dst = mem.get("dst") or C.suggest(names, "stt") or self.DST_DEFAULT
        fill_combo(self.c_dst, names, dst)
        crits = mem.get("crits") or [["@z" if self._spatial() else "@fid", False, "num"]]
        for i, (ck, cd, ch) in enumerate(self.crit):
            c = crits[i] if i < len(crits) else ["", False, "nat"]
            key = c[0] if c[0] in Q.SPECIAL or c[0] in names else ""
            if i == 0 and not key:
                key = "@z" if self._spatial() else "@fid"
            self._fill_crit(ck, key, allow_none=i > 0)
            self._set_combo(cd, bool(c[1]))
            self._set_combo(ch, c[2] if c[2] in Q.HOW else "nat")
            self._crit_ui(i)
        grp = list(mem.get("groups") or [])
        fill_combo(self.c_g1, names, grp[0] if grp and grp[0] in names else "", none=NONE)
        fill_combo(self.c_g2, names, grp[1] if len(grp) > 1 and grp[1] in names else "", none=NONE)
        self.c_preset.blockSignals(True)
        self.c_preset.clear()
        self.c_preset.addItem("(chọn mẫu để điền các dòng tiêu chí)", None)
        self._presets = Q.presets(names) if self._spatial() else [p for p in Q.presets(names)
                                                                   if not any(c.key in Q.SPATIAL for c in p.crits)]
        for p in self._presets:
            self.c_preset.addItem(p.name)                  # tên mẫu (chữ giao diện) — chọn theo thứ tự
        self.c_preset.setCurrentIndex(0)
        self.c_preset.blockSignals(False)
        self._dst_ui()

    def _apply_preset(self, i: int):
        if i <= 0 or i > len(getattr(self, "_presets", [])):
            return
        p = self._presets[i - 1]
        for k, (ck, cd, ch) in enumerate(self.crit):
            c = p.crits[k] if k < len(p.crits) else None
            j = ck.findData(c.key if c else "")
            ck.setCurrentIndex(j if j >= 0 else (0 if k else ck.currentIndex()))
            if c is not None:
                self._set_combo(cd, c.desc)
                self._set_combo(ch, c.how)
            self._crit_ui(k)
        self._stale("Cài đặt đã đổi")

    # ---------------------------------------------------------------- tùy chọn
    def _crits(self) -> list:
        out = []
        for ck, cd, ch in self.crit:
            key = ck.currentData() or ""
            if key:
                out.append(Q.Crit(key, bool(cd.currentData()), "num" if key in Q.SPECIAL else (ch.currentData() or "nat")))
        return out

    def options(self):
        dst = combo_value(self.c_dst)
        groups = [g for g in (combo_value(self.c_g1), combo_value(self.c_g2)) if g]
        kind = self._kind(dst)
        return {"dst": dst, "crits": self._crits(), "groups": groups, "method": self.c_method.currentData(),
                "ties": self.c_ties.currentData(), "start": self.s_start.value(), "step": self.s_step.value(),
                "nulls_last": bool(self.c_nulls.currentData()), "pad": self.s_pad.value(),
                "prefix": self.e_pre.text() if kind == "text" else "", "suffix": self.e_suf.text() if kind == "text"
                else "", "kind": kind, "sel": self.chk_sel.isChecked()}

    def check_options(self, o):
        if not o["crits"]:
            return "Chọn ít nhất một tiêu chí xếp (dòng “Xếp theo”)."
        if not o["dst"]:
            return "Nhập tên trường ghi số thứ tự."
        fields = [c.key for c in o["crits"] if not c.special]
        if o["dst"] in fields:
            return f"Trường ghi số ({o['dst']}) đang là tiêu chí xếp — chọn trường khác."
        if o["dst"] in o["groups"]:
            return f"Trường ghi số ({o['dst']}) đang là trường nhóm — chọn trường khác."
        if len(set(o["groups"])) < len(o["groups"]):
            return "Hai trường nhóm trùng nhau."
        if o["kind"] not in ("int", "float", "text"):
            return f"Trường {o['dst']} không phải số hoặc chữ."
        return ""

    def remember(self):
        o = self._opts
        S.json_put("seq470_opts", {"method": o["method"], "ties": o["ties"], "start": o["start"], "step": o["step"],
                                   "nulls_last": o["nulls_last"], "pad": o["pad"], "prefix": self.e_pre.text(),
                                   "suffix": self.e_suf.text()})
        return {"dst": o["dst"], "crits": [[c.key, c.desc, c.how] for c in o["crits"]], "groups": o["groups"]}

    # ---------------------------------------------------------------- tính
    def compute(self, o, progress):
        lyr = self.layer
        crits = o["crits"]
        dst_in = lyr.fields().indexOf(o["dst"]) >= 0
        fields = [c.key for c in crits if not c.special]
        names = fields + [o["dst"] if dst_in else ""] + list(o["groups"])
        need_geom = any(c.key in Q.SPATIAL for c in crits)
        rows = read_features(lyr, names, geom=need_geom, progress=progress)
        sel = self.selected_fids(o) if o["sel"] else None
        nf = len(fields)
        geo: dict = {}
        if need_geom:
            from ..core.fingerprint import layer_geom_kind

            # chỉ tính thứ cần — diện tích chỉ khi xếp theo diện tích; lớp điểm lấy thẳng tọa độ điểm (không qua
            # GEOS). Lớp 11.409 điểm: 5,8 giây → dưới nửa giây.
            gk = layer_geom_kind(lyr)
            want_area = any(c.key == "@area" for c in crits) and gk == "polygon"
            da = None
            if want_area:
                da = QgsDistanceArea()
                da.setSourceCrs(lyr.crs(), QgsProject.instance().transformContext())
                da.setEllipsoid(QgsProject.instance().ellipsoid() or "EPSG:7030")
            for fid, _v, g in rows:
                if g is None or g.isEmpty():
                    continue
                try:
                    if gk == "point" and not g.isMultipart():
                        pt = g.asPoint()
                    else:
                        pt = g.pointOnSurface().asPoint()
                    bb = g.boundingBox()
                    area = da.measureArea(g) if da is not None else 0.0     # đường, điểm: 0
                except Exception as e:  # noqa: BLE001 — hình hỏng: lô coi như không có vị trí
                    _log_note("ui.seqnum_dialog:compute/geom", e)
                    continue
                geo[fid] = (pt.x(), pt.y(), bb.width(), bb.height(), area)
        # thứ tự đọc bản đồ theo nhóm, chỉ trong phạm vi đánh số
        ranks: dict = {}
        reading = {c.key for c in crits if c.key in Q.READING}
        if reading:
            from ..core import lotnum as LN

            ng = len(o["groups"])
            buckets: dict = {}
            for fid, v, _g in rows:
                if (sel is None or fid in sel) and fid in geo:
                    gk = tuple(C.text_of(x) or "" for x in v[len(v) - ng:]) if ng else ()
                    buckets.setdefault(gk, []).append(_Pos(fid, geo[fid][0], geo[fid][1], geo[fid][2], geo[fid][3]))
            for key in reading:
                rk: dict = {}
                for pts in buckets.values():
                    for i, t in enumerate(LN.reading_order(pts, Q.READING[key])):
                        rk[t.fid] = i
                ranks[key] = rk
        recs = []
        fpr = []
        for fid, v, _g in rows:
            fv = v[:nf]
            cur = v[nf] if dst_in else None
            grp = tuple(v[nf + 1:]) if o["groups"] else ()
            keys = []
            j = 0
            for c in crits:
                if not c.special:
                    keys.append(fv[j])
                    j += 1
                elif c.key == "@fid":
                    keys.append(fid)
                elif c.key in Q.READING:
                    keys.append(ranks.get(c.key, {}).get(fid))
                elif fid not in geo:
                    keys.append(None)
                elif c.key == "@ns":
                    keys.append(-geo[fid][1])
                elif c.key == "@we":
                    keys.append(geo[fid][0])
                else:                                   # @area
                    keys.append(geo[fid][4])
            recs.append(Q.SeqRec(fid, tuple(keys), cur, grp))
            fpr.append((fid, *[round(k, 3) if isinstance(k, float) else k for k in keys], cur, *grp))
        self.cur_of = {r.fid: r.cur for r in recs}

        def shown(r):
            out = []
            for i, c in enumerate(crits):
                k = r.keys[i]
                if k is None:
                    out.append("")
                elif c.key in Q.READING:
                    out.append(f"thứ {k + 1}")
                elif c.key == "@area":
                    out.append(f"{_vn(k / 10000.0)} ha")
                elif c.key in ("@ns", "@we"):
                    out.append(_vn(abs(k), 1))
                else:
                    out.append(Q._txt(k))
            return out

        fmt = Q.Fmt(o["kind"], o["pad"], o["prefix"], o["suffix"])
        plan = Q.plan_seq(recs, crits, o["start"], o["step"], o["method"], o["ties"], o["nulls_last"], fmt,
                          bool(o["groups"]), sel, shown)
        fp = C.fingerprint(fpr + [("sel", *sorted(sel or ()))])
        headers = ["FID", f"{o['dst']} mới", f"{o['dst']} cũ"] + [Q.label_of(c.key).split(" (")[0][:40]
                                                                   for c in crits] + ["Nhóm", "Ghi chú"]
        return plan, fp, headers, {0, 1, 2}, True

    def target(self, o):
        return o["dst"]

    def new_field(self, name, plan):
        o = self._opts
        if o["kind"] == "text":
            longest = max([len(str(v)) for v in plan.writes.values()] + [10])
            return QgsField(name, T_STR, "String", min(254, max(10, longest + 2)))
        return QgsField(name, T_INT, "Integer", 10)

    def stats_text(self, plan, o):
        s = plan.stats
        scope = f"{_n(s['in_scope'])} lô đang chọn / " if o["sel"] else ""
        txt = f"{scope}{_n(s['total'])} đối tượng · "
        if o["method"] == "all":
            first, last = s["first"], s["last"]
            txt += f"đánh số {_n(s['numbered'])} lô ({K.esc(str(first))} → {K.esc(str(last))}"
        else:
            txt += f"giữ {_n(s['kept'])} lô đã có số · lô chưa có số nhận số mới: {_n(s['numbered'])} ("
            news = [r.new for r in plan.rows if r.write]
            txt += f"{K.esc(news[0])} → {K.esc(news[-1])}" if news else "không có"
        txt += (f", {_n(s['groups'])} nhóm" if o["groups"] else "") + f") · sẽ đổi <b>{_n(s['will_change'])}</b> ô"
        blanks = [f"{K.esc(Q.label_of(c.key).split(' (')[0])} trống: {_n(b)}" for c, b in zip(o["crits"], s["blank_by"]) if b]
        if blanks:
            txt += " · " + " · ".join(blanks)
        if s["flagged"]:
            what = "số đã có trùng / không phải số" if o["method"] != "all" else "lô bằng nhau ở mọi tiêu chí"
            txt += f" · <span style='color:#e65100'>{_n(s['flagged'])} dòng cần xem ({what})</span>"
        return txt


# ---------------------------------------------------------------- mở hộp
def open_dialog(kind: str, cls, iface, layer=None):
    """Mỗi chức năng một hộp: đang mở thì đưa lên trước (đổi sang lớp được chỉ định)."""
    d = _open.get(kind)
    if d is not None:
        try:
            if layer is not None:
                i = d.c_layer.findData(layer.id())
                if i >= 0:
                    d.c_layer.setCurrentIndex(i)
            d.showNormal()
            d.raise_()
            d.activateWindow()
            return d
        except RuntimeError:
            _open.pop(kind, None)
    if not vector_layers():
        from .layer_need import need

        need(iface, "lớp vector", lambda lyr: open_dialog(kind, cls, iface, lyr))
        return None
    d = cls(iface, layer)
    _open[kind] = d
    d.show_fitted()
    return d


def mo_danh_so_thu_tu(iface, layer=None):
    """Mở hộp “Đánh số thứ tự lô (nhiều tiêu chí)”."""
    return open_dialog("seq", SeqDialog, iface, layer)
