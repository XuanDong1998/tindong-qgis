"""Gợi ý điền thuộc tính trên biểu mẫu — kiểu dữ liệu gợi ý, hằng vai trò, hàm hiển thị / che, và phần lập danh sách
gợi ý (hành chính, chồng lớp, số tiếp theo, chủ rừng, điền chắc chắn) (tách từ core/form_suggest.py ở 4.0.0, không
đổi hành vi)."""
from __future__ import annotations

import datetime as dt
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace

from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeatureRequest, QgsGeometry, QgsProject,
                       QgsSpatialIndex)

from . import codes as CD
from . import fingerprint as FP
from . import lotnum as LN
from . import vnenc as V
from .log import note as _log_note


CERTAIN = 0.85
# không bao giờ chép từ lô khác / lần trước (mỗi lô một giá trị)
NO_COPY_ROLES = {"lo", "lot_name", "seq", "area", "x", "y", "lon", "lat", "old_lot", "plot", "elev"}
# vai trò lấy được từ lớp khác chồng lên
OVERLAY_ROLES = {"tk", "k", "commune", "district", "province", "village", "place", "sheet", "parcel", "species",
                 "year", "landuse", "status", "purpose", "origin", "owner_type"}
OVERLAY_CERTAIN = {"tk", "k", "commune", "district", "province", "village", "place", "sheet", "parcel", "purpose"}
# lô bên cạnh chỉ “chắc chắn” cho đơn vị lớn (ít khi ranh cắt giữa hai lô liền nhau)
NB_CERTAIN = {"tk", "commune", "district", "province"}
# trường như nhau ở mọi lô của lớp mới coi là chắc chắn khi là đơn vị hành chính / tiểu khu
CONST_CERTAIN_ROLES = {"commune", "district", "province", "tk"}
CONST_CERTAIN_NAMES = {"matinh", "mahuyen", "maxa", "tentinh", "tenhuyen", "tenxa"}
# vai trò đo đếm: không “chắc chắn” theo quan hệ học được
MEASURE_ROLES = {"age", "age_class", "volume", "d13", "hvn", "year", "month", "area", "area_doc", "elev"}
# loài cây trồng hay gặp — chỉ gợi ý khi lớp chưa có giá trị loài (không phải danh mục chính thức)
COMMON_SPECIES = ["Keo lai", "Keo tai tượng", "Keo lá tràm", "Bạch đàn", "Thông mã vĩ", "Thông ba lá", "Quế", "Hồi",
                  "Cao su", "Mỡ", "Lát hoa", "Sa mộc", "Trẩu", "Luồng", "Tre"]
PERSON_KINDS = {"ten", "vochong", "namsinh", "cccd", "ngaycap", "sdt", "email", "diachi"}
MASK_KINDS = {"cccd", "sdt", "email", "gcn"}


@dataclass
class Sug:
    value: object
    label: str
    source: str
    score: float
    note: str = ""
    per: dict | None = None        # sửa nhiều lô: {fid: giá trị} — mỗi lô một giá trị
    lots: list | None = None       # many lots, one common value: found for these lots only (None: for all)

    @property
    def certain(self) -> bool:
        return self.score >= CERTAIN


@dataclass
class FieldInfo:
    name: str
    idx: int
    kind: str              # text | int | real | date | bool
    role: str = ""
    personal: str = ""
    tcvn: bool = False
    codes: tuple | None = None
    group: str = "khac"
    copy: bool = True
    unique: bool = False   # gần như mỗi lô một giá trị (mã, CCCD…): không gợi ý theo tần suất
    decimals: int = -1
    length: int = 0
    derived: bool = False
    legend: list = field(default_factory=list)   # [(giá trị, nhãn)] theo chú giải kiểu của lớp (phân loại / luật)
    categorical: bool = False   # trường mã / phân loại (chữ ít giá trị, số nguyên ít giá trị, có danh mục)
    twin: str = ""              # trường đi đôi 1–1 (maldlr ↔ ldlr, mamdsd ↔ mdsd) để ghi nhãn theo dữ liệu
    conflict: bool = False      # mã trong dữ liệu khác bảng mã Sổ tay (không dùng nhãn Sổ tay)


@dataclass
class Ctx:
    """Bối cảnh một biểu mẫu: hình của lô (hệ của lớp), fid, giá trị đang có trên biểu mẫu, danh sách lô khi sửa nhiều."""
    geom: QgsGeometry | None = None
    fid: int | None = None
    values: dict = field(default_factory=dict)
    fids: list | None = None
    geoms: dict | None = None      # sửa nhiều lô: {fid: hình}
    rows: dict | None = None       # many lots: {fid: [values the layer holds now]}
    many: bool = False             # suggest as for many lots even when one lot is left


# ---------------------------------------------------------------- tiện ích giá trị
def blank(v) -> bool:
    if v is None:
        return True
    try:
        if v.isNull():
            return True
    except (AttributeError, TypeError):
        pass
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return v == 0 or v != v
    s = str(v).strip()
    return not s or s.upper() == "NULL"


def _plain(v) -> str:
    """Chữ để so khớp: TCVN3 → Unicode, gộp khoảng trắng, chữ thường."""
    if v is None:
        return ""
    s = " ".join(str(v).split())
    if V.looks_tcvn3(s):
        s = V.to_unicode(s)
    return s.casefold()


def display(v, kind: str = "text", decimals: int = -1) -> str:
    if v is None:
        return ""
    try:
        if v.isNull():
            return ""
    except (AttributeError, TypeError):
        pass
    if hasattr(v, "toString") and hasattr(v, "year"):      # QDate / QDateTime
        try:
            return v.toString("dd/MM/yyyy")
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.form_suggest:display", _td_e)
            return str(v)
    if isinstance(v, bool):
        return "Có" if v else "Không"
    if isinstance(v, float):
        if decimals >= 0:
            return f"{v:.{decimals}f}".replace(".", ",")
        t = f"{v:.6f}".rstrip("0").rstrip(".")
        return t.replace(".", ",")
    s = " ".join(str(v).split())
    return V.to_unicode(s) if V.looks_tcvn3(s) else s


def mask(s: str, kind: str) -> str:
    s = str(s or "")
    if kind in ("cccd", "sdt", "gcn") and len(s) > 4:
        return "…" + s[-4:]
    if kind == "email" and "@" in s:
        return s[0] + "…@" + s.split("@", 1)[1]
    return s


def union_of(geoms: dict) -> QgsGeometry | None:
    """Union of the selected lots (first 300), used to find their neighbours."""
    if not geoms:
        return None
    try:
        return QgsGeometry.unaryUnion(list(geoms.values())[:300])
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.form_suggest:union_of", _td_e)
        return None


class SuggestMixin:
    """Các hàm của Assist tách sang tệp này ở 4.0.0 (không đổi hành vi); Assist kế thừa lớp này."""

    # ---- gợi ý của một trường
    def suggestions(self, name: str, ctx: Ctx, limit: int = 14) -> list:
        self.ensure()
        fi = self.fields.get(name)
        if fi is None or fi.derived:
            return []
        out: dict = {}

        def add(value, label, source, score, note="", per=None, lots=None):
            if per is None:
                value = self.coerce(fi, value)
                if value is None:
                    return
                key = ("v", _plain(value) if isinstance(value, str) else value)
            else:
                key = ("per", source, label)
            old = out.get(key)
            agree = source in ("neighbor", "overlay", "admin", "owner", "last")   # nguồn xác nhận thêm
            if old is None or score > old.score:
                keep = [old.note] if old is not None and old.note and old.source in ("neighbor", "overlay", "admin",
                                                                                     "owner", "last") else []
                notes = [x for x in [note] + keep if x]
                out[key] = Sug(value, label, source, score, " · ".join(dict.fromkeys(notes)), per, lots)
            elif note and agree and note not in old.note:
                old.note = (old.note + " · " + note) if old.note else note

        multi = ctx.many or (bool(ctx.fids) and len(ctx.fids) > 1)
        # 1) tính từ hình
        if multi and ctx.geoms:
            per = {}
            for fid, g in ctx.geoms.items():
                c = self.calc(fi, g)
                if c is not None:
                    per[fid] = self.coerce(fi, c[0])
            if per:
                add(None, f"Tính riêng cho từng lô ({len(per)} lô)", "calc", 0.97, "tính từ hình của mỗi lô", per)
        else:
            c = self.calc(fi, ctx.geom)
            if c is not None:
                add(c[0], c[1], "calc", 0.97, c[2])
        # 2) ranh xã 2025
        if fi.role in ("commune", "province") and self.admin is not None:
            self._admin_sugs(fi, ctx, add, multi)
        # 3) lớp khác
        if fi.role in OVERLAY_ROLES:
            self._overlay_sugs(fi, ctx, add, multi)
        # 4) số lô tiếp theo
        if fi.role == "lo":
            self._next_sugs(fi, ctx, add, multi)
        # 5) theo chủ (trường cá nhân)
        if (fi.personal in PERSON_KINDS and fi.role != "owner" and fi.personal != "ten") or fi.role in ("idno", "birth"):
            self._owner_sugs(fi, ctx, add)
        # 6) lô bên cạnh (trường cá nhân: chỉ tên chủ — không gợi CCCD, SĐT… của người khác)
        person = fi.personal in PERSON_KINDS or fi.role in ("idno", "birth")
        if fi.copy and (not person or fi.role == "owner" or fi.personal == "ten"):
            nbs = self.neighbours(ctx)
            vals = Counter()
            first = {}
            same_n = Counter()
            for nb in nbs:
                v = nb.attrs.get(name)
                if self.is_blank(name, v):
                    continue
                key = _plain(v) if isinstance(v, str) else v
                vals[key] += 2 if nb.touch else 1
                same_n[key] += 1
                first.setdefault(key, (v, nb))
            tot = sum(vals.values())
            touching = [nb for nb in nbs if nb.touch and not self.is_blank(name, nb.attrs.get(name))]
            for key, w in vals.most_common(5):
                v, nb = first[key]
                agree = w / tot if tot else 0
                base = 0.6 if nb.touch else 0.46
                if fi.unique and fi.role != "owner":
                    base -= 0.25
                sc = min(0.84, base + 0.24 * agree)     # lô bên cạnh không “chắc chắn”…
                if fi.role in NB_CERTAIN and len(touching) >= 2 and agree == 1.0 and nb.touch:
                    sc = 0.86                            # …trừ đơn vị lớn khi mọi lô chạm cùng giá trị
                add(v, self._label(fi, v), "neighbor", sc,
                    f"{same_n[key]}/{len(nbs)} lô {'bên cạnh' if nb.touch else 'gần'}")
        # 6b) quan hệ học từ dữ liệu: ô khác trên biểu mẫu quyết định ô này (ldlr → maldlr, mdsd → mamdsd…)
        if not multi:
            rows_ = self.stats.get(name, [])
            tot_ = sum(r[2] for r in rows_) or 1
            gshare = {r[0]: r[2] / tot_ for r in rows_}
            person_ = fi.personal in PERSON_KINDS or fi.role in ("idno", "birth")
            for raw, share, n, a, av, strength in self.related(name, ctx.values):
                note = f"theo {a} = {display(av)} ({round(share * n)}/{n} lô)"
                key = _plain(raw) if isinstance(raw, str) else raw
                informative = gshare.get(key, 0) <= 0.75         # ô kia làm thay đổi hẳn khả năng (không phải giá trị
                #                                                  lô nào cũng có sẵn)
                if strength >= 0.98 and share >= 0.98 and n >= 3 and (
                        person_ or (fi.categorical and fi.role not in MEASURE_ROLES and informative)):
                    sc = 0.9
                elif share >= 0.5:
                    sc = min(0.8, 0.45 + 0.35 * share * max(0.5, strength))
                else:
                    sc = 0.3 + 0.2 * share
                add(raw, self._label(fi, raw), "rel", sc, note)
        # 6c) như mọi lô trong lớp (trường một giá trị): chắc chắn với đơn vị hành chính / tiểu khu
        rows_c = self.stats.get(name, [])
        if len(rows_c) == 1 and rows_c[0][2] >= 10 and rows_c[0][2] >= 0.9 * max(1, self.nrows) and \
                fi.role not in NO_COPY_ROLES:
            raw = rows_c[0][1]
            sure = fi.role in CONST_CERTAIN_ROLES or FP.norm(name) in CONST_CERTAIN_NAMES
            add(raw, self._label(fi, raw), "const", 0.86 if sure else 0.62, f"mọi lô trong lớp ({rows_c[0][2]} lô)")
        # 7) danh mục mã (bỏ khi mã trong dữ liệu khác bảng mã Sổ tay)
        if fi.codes is not None and not fi.conflict:
            _k, title, items, ckind = fi.codes
            used = {r[0]: r[2] for r in self.stats.get(name, [])}
            tot = sum(used.values()) or 1
            for code, lab in items:
                n = used.get(code if ckind == "int" else _plain(code), 0)
                add(code, f"{code} · {lab}", "code", 0.4 + 0.3 * n / tot, f"{n} lô" if n else "")
        # 7b) chú giải của kiểu đang áp cho lớp (phân loại / luật): mã và tên đầy đủ
        if fi.legend:
            used = {r[0]: r[2] for r in self.stats.get(name, [])}
            tot = sum(used.values()) or 1
            for v, lab in fi.legend[:120]:
                key = _plain(v) if isinstance(v, str) else v
                n = used.get(key, 0)
                shown = display(v)
                add(v, f"{shown} · {lab}" if lab and _plain(lab) != _plain(shown) else shown, "legend",
                    0.36 + 0.3 * n / tot, f"chú giải · {n} lô" if n else "chú giải của lớp")
        # 8) hay dùng (không cho mã lô, diện tích, tọa độ: mỗi lô một giá trị)
        if not fi.unique and fi.personal not in MASK_KINDS and fi.personal not in ("cccd", "namsinh", "ngaycap") and \
                fi.role not in NO_COPY_ROLES:
            rows = self.stats.get(name, [])
            tot = sum(r[2] for r in rows) or 1
            for _key, raw, n in rows[:limit]:
                add(raw, self._label(fi, raw), "freq", 0.3 + 0.3 * n / tot, f"{n} lô")
        # 9) lần trước (trường cá nhân: chỉ khi cùng chủ với lần trước)
        if name in self.last and not blank(self.last[name]) and fi.copy:
            own_f = (self.idn.roles if self.idn else {}).get("owner")
            same_owner = own_f and _plain(self.last.get(own_f)) == _plain(ctx.values.get(own_f)) and \
                not blank(ctx.values.get(own_f))
            if not person or fi.personal == "ten" or same_owner:
                v = self.last[name]
                add(v, self._label(fi, v), "last", 0.58, "lần nhập trước")
        # 10) năm nay / hôm nay; loài hay gặp
        if fi.role == "year" and fi.kind in ("int", "real", "text"):
            y = dt.date.today().year
            add(y, str(y), "now", 0.45, "năm nay")
            add(y - 1, str(y - 1), "now", 0.35, "năm trước")
        if fi.role == "month" and fi.kind in ("int", "real", "text"):
            for m in range(1, 13):
                add(m, str(m), "now", 0.2 + (0.1 if m == dt.date.today().month else 0), "")
        if fi.kind == "date":
            try:
                from qgis.PyQt.QtCore import QDate

                add(QDate.currentDate(), QDate.currentDate().toString("dd/MM/yyyy"), "now", 0.4, "hôm nay")
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.form_suggest:Assist.suggestions", _td_e)
        if fi.role == "species" and len(self.stats.get(name, [])) < 3:
            for i, sp in enumerate(COMMON_SPECIES):
                add(sp, sp, "common", 0.2 - i * 0.005, "loài hay gặp (gợi ý chung)")
        if fi.kind == "bool":
            add(True, "Có", "code", 0.3)
            add(False, "Không", "code", 0.3)
        res = sorted(out.values(), key=lambda s: -s.score)
        return res[:limit]

    def _label(self, fi: FieldInfo, v) -> str:
        t = display(v, fi.kind, fi.decimals)
        if fi.kind == "real" and fi.categorical and isinstance(v, float) and v.is_integer():
            t = str(int(v))
        lab = ""
        if fi.codes is not None and not fi.conflict:
            lab = CD.label_of(fi.name, v)
        if not lab and fi.legend:
            key = _plain(v) if isinstance(v, str) else v
            lab = next((x for val, x in fi.legend if (_plain(val) if isinstance(val, str) else val) == key and
                        _plain(x) != _plain(t)), "")
        if not lab and fi.twin:
            key = _plain(v) if isinstance(v, str) else v
            lab = self.twin_value(fi.name, key)
        if lab:
            t = f"{t} · {lab}"
        if fi.personal in MASK_KINDS:
            t = mask(t, fi.personal)
        return t

    def _admin_sugs(self, fi, ctx, add, multi):
        from .admin_index import XA

        def unit_of(g):
            if g is None or g.isEmpty():
                return None
            try:
                p = g.pointOnSurface()
                xf = QgsCoordinateTransform(self.layer.crs(), QgsCoordinateReferenceSystem("EPSG:4326"),
                                            QgsProject.instance())
                q = xf.transform(p.asPoint())
                return self.admin.units_at([(q.x(), q.y())], XA)[0]
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.form_suggest:_admin_sugs", _td_e)
                return None

        style = self._admin_style(fi)

        def text(u):
            if u is None:
                return ""
            if fi.role == "province":
                return u.province if not style.get("prefix") else f"Tỉnh {u.province}"
            return u.name if not style.get("prefix") else f"{u.kind} {u.name}"

        if multi and ctx.geoms:
            per = {}
            for fid, g in list(ctx.geoms.items())[:2000]:
                u = unit_of(g)
                if u is not None:
                    per[fid] = self.coerce(fi, text(u))
            names = Counter(display(v) for v in per.values() if v)
            if len(names) == 1:
                v = next(iter(per.values()))
                add(v, display(v), "admin", 0.93, f"ranh xã 2025 · {len(per)} lô",
                    lots=[k for k, x in per.items() if x])
            elif per:
                add(None, f"Theo vị trí từng lô ({len(names)} {'xã' if fi.role == 'commune' else 'tỉnh'})", "admin",
                    0.93, ", ".join(f"{k} {n}" for k, n in names.most_common(3)), per)
            return
        u = unit_of(ctx.geom)
        if u is None:
            return
        add(text(u), text(u), "admin", 0.93, "ranh xã 2025")
        if fi.role == "commune":
            have = {r[0] for r in self.stats.get(fi.name, [])}
            for old in u.old_names():
                if _plain(old) in have or _plain(f"Xã {old}") in have:
                    raw = next(r[1] for r in self.stats[fi.name] if r[0] in (_plain(old), _plain(f"Xã {old}")))
                    add(raw, display(raw), "admin", 0.8, "tên xã cũ trước sáp nhập (dữ liệu đang dùng)")

    def _admin_style(self, fi) -> dict:
        """Dữ liệu ghi “Xã An Khánh” hay “An Khánh”."""
        rows = self.stats.get(fi.name, [])[:30]
        pref = sum(1 for r in rows if isinstance(r[0], str) and
                   re.match(r"^(xã|phường|thị trấn|đặc khu|tỉnh|thành phố|tp\.?)\s", r[0]) is not None)
        return {"prefix": bool(rows) and pref > len(rows) / 2}

    def _overlay_sugs(self, fi, ctx, add, multi):
        role = fi.role
        if multi and ctx.geoms:
            per = {}
            for fid, g in list(ctx.geoms.items())[:500]:
                hits = self.overlay(g).get(role) or []
                if hits and hits[0][3] >= 0.5:
                    per[fid] = self.coerce(fi, hits[0][1])
            if per:
                names = Counter(display(v) for v in per.values() if v is not None)
                if len(names) == 1:
                    v = next(iter(per.values()))
                    add(v, display(v), "overlay", 0.9 if role in OVERLAY_CERTAIN else 0.6, f"lớp khác · {len(per)} lô",
                        lots=[k for k, x in per.items() if x])
                else:
                    add(None, f"Theo lớp khác cho từng lô ({len(names)} giá trị)", "overlay",
                        0.9 if role in OVERLAY_CERTAIN else 0.6, ", ".join(k for k, _n in names.most_common(3)), per)
            return
        for txt, raw, lname, share in (self.overlay(ctx.geom).get(role) or [])[:3]:
            certain = role in OVERLAY_CERTAIN and share >= 0.9
            score = (0.9 if certain else 0.55 + 0.25 * share) if role in OVERLAY_CERTAIN else 0.45 + 0.2 * share
            add(raw, self._label(fi, raw), "overlay", score, f"{lname} ({share * 100:.0f}% diện tích lô)")

    def _next_sugs(self, fi, ctx, add, multi):
        r = self.idn.roles if self.idn else {}
        tk_f, k_f = r.get("tk"), r.get("k")

        def grp_of(values, geom):
            out = []
            for x in (tk_f, k_f):
                if not x:
                    continue
                v = values.get(x)
                if blank(v):          # chưa ghi: lấy theo lô bên cạnh chạm nhiều nhất
                    c = Counter(LN.group_value(nb.attrs.get(x)) for nb in self.neighbours(Ctx(geom, ctx.fid, {},
                                                                                              ctx.fids))
                                if nb.touch and not blank(nb.attrs.get(x)))
                    v = c.most_common(1)[0][0] if c else ""
                out.append(LN.group_value(v))
            return tuple(out)

        if ctx.many and not ctx.geoms:
            return      # only lots without geometry are left: no order to number them, never one number for all
        if multi and ctx.geoms:
            # đánh số tiếp theo cho các lô đang chọn theo thứ tự đọc, theo khoảnh của từng lô
            lots = []
            feats = {f.id(): f for f in self.layer.getFeatures(QgsFeatureRequest().setFilterFids(list(ctx.geoms)))}
            for fid, g in ctx.geoms.items():
                f = feats.get(fid)
                if f is not None and not blank(f.attribute(fi.idx)):
                    continue        # lô đã có mã: giữ (đánh lại dùng công cụ Đánh số lô)
                vals = {n: f.attribute(self.fields[n].idx) for n in (tk_f, k_f) if n} if f is not None else {}
                # a blank compartment takes the value “Điền chắc chắn” is about to write there
                vals = {n: ctx.values.get(n) if blank(v) else v for n, v in vals.items()}
                p = g.pointOnSurface().asPoint() if g is not None and not g.isEmpty() else None
                if p is None:
                    continue
                bb = g.boundingBox()
                lots.append(LN.Lot(fid, grp_of(vals, g), LN.Code(""), p.x(), p.y(), bb.height(), bb.width(),
                                   g.area(), True))
            per = {}
            by = defaultdict(list)
            for t in lots:
                by[t.group].append(t)
            for g_, ts in by.items():
                codes = [LN.parse(c) for c in self.lots.get(g_, [])]
                st = LN.style_of(codes)
                nums = LN.next_numbers(codes, len(ts))
                for t, k in zip(LN.reading_order(ts), nums):
                    per[t.fid] = self.coerce(fi, LN.fmt(k, st))
            if per:
                add(None, f"Đánh số tiếp theo cho {len(per)} lô chưa có số (trên → dưới, trái → phải)", "next",
                    0.9, "theo khoảnh của từng lô; lô đã có mã giữ nguyên", per)
            return
        grp = grp_of(ctx.values, ctx.geom)
        codes = [LN.parse(c) for c in self.lots.get(grp, [])]
        st = LN.style_of(codes)
        cur = LN.parse(ctx.values.get(fi.name))
        if not cur.blank and sum(1 for c in codes if c.key == cur.key) <= (1 if ctx.fid is not None and ctx.fid >= 0
                                                                           else 0):
            return      # lô đã có mã riêng: không gợi số khác lên đầu
        nxt = LN.next_numbers(codes, 1)[0]
        where = "/".join(x or "?" for x in grp) if grp else "lớp"
        add(LN.fmt(nxt, st), LN.fmt(nxt, st), "next", 0.88, f"số tiếp theo ({where})")
        gaps = LN.next_numbers(codes, 2, fill_gaps=True)
        for k in gaps:
            if k < nxt:
                add(LN.fmt(k, st), LN.fmt(k, st), "next", 0.5, "số còn trống")

    def _owner_sugs(self, fi, ctx, add):
        r = self.idn.roles if self.idn else {}
        own_f = r.get("owner")
        if not own_f:
            return
        ov = ctx.values.get(own_f)
        if blank(ov):
            return
        lots = self.owners.get(_plain(ov), [])
        vals = Counter()
        raw = {}
        for fid, d in lots:
            if fid == ctx.fid:
                continue
            v = d.get(fi.name)
            if blank(v):
                continue
            key = _plain(v) if isinstance(v, str) else v
            vals[key] += 1
            raw.setdefault(key, v)
        if not vals:
            return
        uniq = len(vals) == 1
        for key, n in vals.most_common(4):
            v = raw[key]
            add(v, self._label(fi, v), "owner", 0.92 if uniq else 0.6,
                f"như {n} lô khác của chủ này" + ("" if uniq else " — chủ trùng tên, xem kỹ"))

    # ---- điền chắc chắn
    def certain(self, ctx: Ctx, only_blank: bool = True) -> dict:
        """{tên trường: Sug} cho các ô (đang trống) có gợi ý chắc chắn. Many lots (ctx.rows): Sug.per = {fid: value} of
        the lots whose cell is blank, no others."""
        self.ensure()
        out = {}
        found = {}                       # also fields without a blank cell: the lot number depends on them
        subs: dict = {}
        place = [x for x in ((self.idn.roles.get("tk"), self.idn.roles.get("k")) if self.idn else ()) if x]
        lo_f = (self.idn.roles if self.idn else {}).get("lo")
        names = [n for n in self.fields if n != lo_f] + ([lo_f] if lo_f in self.fields else [])
        vals = dict(ctx.values)
        for n in names:
            fi = self.fields[n]
            if n == lo_f and found:      # số lô theo tiểu khu / khoảnh vừa điền
                ctx = replace(ctx, values=dict(vals, **{k: s.value for k, s in found.items()}))
            if fi.derived:
                continue
            c = ctx
            if ctx.rows is not None:
                c = self._blank_lots(n, ctx, subs, [(x, out[x].per if x in out else {}) for x in place] if n == lo_f else ())
                if c is None and n not in place:
                    continue             # every lot has a value
            elif only_blank and not self.is_blank(n, ctx.values.get(n)):
                continue
            if fi.role not in ("area", "commune", "province", "lo", "x", "y", "lon", "lat") and \
                    fi.role not in OVERLAY_CERTAIN and fi.personal not in PERSON_KINDS and fi.role not in ("idno",
                                                                                                          "birth") \
                    and FP.norm(n) not in ("kd", "vd", "chuvi") and FP.norm(n) not in CONST_CERTAIN_NAMES \
                    and not self._has_rel(n, ctx.values):
                continue
            try:
                sugs = self.suggestions(n, c or ctx, limit=3)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.form_suggest:certain", _td_e)
                continue
            if sugs and sugs[0].certain:
                if n == lo_f and any(self.is_blank(x, ctx.values.get(x)) for x in place):
                    continue     # chưa rõ tiểu khu / khoảnh thì chưa đánh số
                s = found[n] = sugs[0]
                if ctx.rows is not None:
                    fids = c.fids if c is not None else ()
                    if fids and s.source == "neighbor":
                        s = replace(s, lots=self._beside(n, c, s.value))
                    per = s.per if s.per is not None else dict.fromkeys(fids if s.lots is None else s.lots, s.value)
                    per = {fid: per[fid] for fid in fids if per.get(fid) is not None}
                    if not per:
                        continue
                    s = replace(s, per=per)
                out[n] = s
        return out

    def _blank_lots(self, name: str, ctx: Ctx, subs: dict, needs=()) -> Ctx | None:
        """Many lots: the context of the lots whose cell is blank (None: no such lot). subs is a cache: several fields are
        often blank in the same lots. needs: [(field, {fid: value about to be written})] a lot must have a value in."""
        i = self.fields[name].idx
        fids = tuple(f for f in ctx.fids if i < len(ctx.rows[f]) and self.is_blank(name, ctx.rows[f][i]) and all(
            f in new or not self.is_blank(x, ctx.rows[f][self.fields[x].idx]) for x, new in needs))
        if not fids:
            return None
        if len(fids) == len(ctx.fids):
            return ctx
        if fids not in subs:
            geoms = {f: ctx.geoms[f] for f in fids if f in ctx.geoms}
            subs[fids] = Ctx(union_of(geoms), None, {}, list(fids), geoms, ctx.rows, True)
        return replace(subs[fids], values=ctx.values)

    def _beside(self, name: str, ctx: Ctx, value) -> list | None:
        """Many lots: the lots a value of the neighbours is certain for (None: all). A selection may have pieces in several
        communes: each connected piece must pass the rule for one lot, two lots or more touch it and all have the value."""
        rows = self.stats.get(name, [])
        if len(rows) == 1 and rows[0][2] >= max(10, 0.9 * self.nrows):
            return None                          # every lot of the layer has it
        geoms = ctx.geoms or {}
        u = ctx.geom if len(geoms) <= 300 else QgsGeometry.unaryUnion(list(geoms.values()))
        inside = {fid: g.pointOnSurface() for fid, g in geoms.items()}      # tells which piece a lot is part of
        idx = QgsSpatialIndex()
        for fid, q in inside.items():
            if not q.isEmpty():                  # empty: a broken geometry
                idx.addFeature(fid, q.boundingBox())
        i, tol, skip = self.fields[name].idx, 0.5 * self._metric_tol(), set(ctx.fids)
        lots = []
        for p in u.asGeometryCollection():
            eng = QgsGeometry.createGeometryEngine(p.constGet())
            eng.prepareGeometry()
            r = p.boundingBox()
            r.grow(tol)
            near = [f for f, h in self.spatial.candidates(r).items() if f not in skip and eng.distance(h.constGet()) <= tol]
            req = QgsFeatureRequest().setFilterFids(near).setFlags(QgsFeatureRequest.Flag.NoGeometry)
            vals = [f.attribute(i) for f in self.layer.getFeatures(req.setSubsetOfAttributes([i]))] if near else []
            vals = [_plain(v) for v in vals if not self.is_blank(name, v)]
            if len(vals) >= 2 and set(vals) == {_plain(value)}:
                lots += [f for f in idx.intersects(r) if eng.distance(inside[f].constGet()) <= tol]
        return lots

    def _has_rel(self, name, values) -> bool:
        """Có ô đã điền quyết định chặt ô này (để Điền chắc chắn xét thêm ô đó)."""
        if name not in self.cols:
            return False
        for a, av in values.items():
            if a != name and a in self.inv and not self.is_blank(a, av) and self.dep(a, name) >= 0.98:
                return True
        return False

    # ---- chép từ lô khác / lần trước
    def groups_of(self) -> dict:
        self.ensure()
        g = defaultdict(list)
        for n, fi in self.fields.items():
            if fi.copy:
                g[fi.group].append(n)
        return dict(g)
