"""Kiểm tra toàn diện lớp — hằng mức lỗi, báo cáo, hàm hình học, đọc dữ liệu lớp, hàng trống, chấm điểm, sửa an toàn
(tách từ core/qa.py ở 4.0.0, không đổi hành vi)."""
from __future__ import annotations

import datetime as dt
import hashlib
import math
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from qgis.core import (QgsCoordinateReferenceSystem, QgsFeatureRequest, QgsGeometry, QgsWkbTypes)

from . import area as AR
from . import fingerprint as FP
from . import layer_src as LS
from ..compat import ival
from .log import note as _log_note


LOI, CB, TT = "loi", "canh_bao", "thong_tin"
DELETE_KINDS = ("delete_empty", "delete_nogeom")
DEFAULTS = {"min_ha": 0.3, "tiny_ha": 0.01, "spike_deg": 1.0, "gap_ha": 1.0, "near_m": 0.5, "area_pct": 5.0,
            "area_err_pct": 20.0, "overlap_m2": 1.0, "overlap_err_m2": 100.0, "parts_m": 50.0, "thin": 0.05,
            "dup_mm": 1.0, "decimals": 3, "hlvs_m": 0.0, "cross_pct": 1.0}


@dataclass
class Report:
    layer: str
    n: int
    issues: list
    score: float
    seconds: float
    profile: list = field(default_factory=list)   # [(trường, kiểu, số trống, số giá trị khác nhau, bảng mã, cá nhân)]
    ltype: str = "khac"
    roles: dict = field(default_factory=dict)
    personal: dict = field(default_factory=dict)
    ignored: int = 0
    skipped: list = field(default_factory=list)   # [(mã, lý do)] phép không chạy được
    params: dict = field(default_factory=dict)
    crs: str = ""
    lot_area_ha: dict = field(default_factory=dict)

    def counts(self) -> dict:
        c = Counter(i.severity for i in self.issues)
        return {LOI: c.get(LOI, 0), CB: c.get(CB, 0), TT: c.get(TT, 0)}

    def by_code(self) -> dict:
        d = defaultdict(list)
        for i in self.issues:
            d[i.code].append(i)
        return d

    def lots_with(self, sev: str) -> set:
        return {i.fid for i in self.issues if i.severity == sev and i.fid is not None}


def vn(x: float, d: int = 0) -> str:
    """Số kiểu Việt Nam: 1.234,5."""
    s = f"{x:,.{d}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def gkey_of(g) -> str:
    """Dấu vân tay hình (làm tròn 0,01 m) — để nhớ “Bỏ qua” khi hình chưa đổi."""
    if g is None or g.isEmpty():
        return "empty"
    try:
        w = g.asWkt(2)
    except TypeError:
        w = g.asWkt()
    return hashlib.sha1(w.encode("ascii", "ignore"), usedforsecurity=False).hexdigest()[:16]


# ---------------------------------------------------------------- tiện ích hình học
def _rings(g):
    """[(list điểm, là vòng trong?)] của mọi vòng trong polygon / multipolygon."""
    out = []
    if g is None or g.isEmpty():
        return out
    polys = g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]
    for p in polys:
        for k, ring in enumerate(p):
            out.append((ring, k > 0))
    return out


def spikes(g, max_deg: float) -> list:
    """[(x, y, góc°)] các đỉnh có góc trong < max_deg (gai nhọn)."""
    out = []
    for ring, _hole in _rings(g):
        n = len(ring) - 1  # vòng khép kín: điểm cuối = điểm đầu
        if n < 3:
            continue
        for i in range(n):
            p0, p1, p2 = ring[i - 1], ring[i], ring[(i + 1) % n]
            ax, ay = p0.x() - p1.x(), p0.y() - p1.y()
            bx, by = p2.x() - p1.x(), p2.y() - p1.y()
            la, lb = math.hypot(ax, ay), math.hypot(bx, by)
            if la == 0 or lb == 0:
                continue
            c = max(-1.0, min(1.0, (ax * bx + ay * by) / (la * lb)))
            ang = math.degrees(math.acos(c))
            if ang < max_deg:
                out.append((p1.x(), p1.y(), ang))
    return out


def dup_vertices(g, tol: float) -> list:
    out = []
    for ring, _hole in _rings(g):
        for i in range(1, len(ring) - 1):
            if math.hypot(ring[i].x() - ring[i - 1].x(), ring[i].y() - ring[i - 1].y()) < tol:
                out.append((ring[i].x(), ring[i].y()))
    return out


def despike(g, max_deg: float):
    """Bỏ các đỉnh gai (lặp tới khi hết); trả hình mới hoặc None nếu hình hỏng sau khi bỏ."""
    polys = g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]
    newp = []
    for p in polys:
        rings = []
        for ring in p:
            pts = ring[:-1]
            changed = True
            while changed and len(pts) > 3:
                changed = False
                for i in range(len(pts)):
                    p0, p1, p2 = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
                    ax, ay = p0.x() - p1.x(), p0.y() - p1.y()
                    bx, by = p2.x() - p1.x(), p2.y() - p1.y()
                    la, lb = math.hypot(ax, ay), math.hypot(bx, by)
                    if la == 0 or lb == 0:
                        pts.pop(i)
                        changed = True
                        break
                    c = max(-1.0, min(1.0, (ax * bx + ay * by) / (la * lb)))
                    if math.degrees(math.acos(c)) < max_deg:
                        pts.pop(i)
                        changed = True
                        break
            if len(pts) >= 3:
                rings.append(pts + [pts[0]])
        if rings:
            newp.append(rings)
    if not newp:
        return None
    ng = QgsGeometry.fromMultiPolygonXY(newp) if g.isMultipart() else QgsGeometry.fromPolygonXY(newp[0])
    return ng if ng.isGeosValid() else None


def _polygonal(g, kind: str):
    """Giữ phần cùng loại hình (makeValid có thể trả GeometryCollection lẫn đường, điểm)."""
    if g is None or g.isEmpty():
        return None
    want = {"polygon": QgsWkbTypes.GeometryType.PolygonGeometry, "line": QgsWkbTypes.GeometryType.LineGeometry,
            "point": QgsWkbTypes.GeometryType.PointGeometry}.get(kind)
    if want is None or g.type() == want:
        return g
    try:
        h = g.convertToType(want, True)
        return h if h is not None and not h.isEmpty() else None
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.qa:_polygonal", _td_e)
        return None


def _buffer(g, dist: float):
    """Đệm góc vuông (giữ góc lô), tương thích QGIS 3.28 → 3.44."""
    try:
        from qgis.core import Qgis

        return g.buffer(dist, 1, Qgis.EndCapStyle.Square, Qgis.JoinStyle.Miter, 2.0)
    except (AttributeError, TypeError):
        return g.buffer(dist, 1, QgsGeometry.EndCapStyle.CapSquare, QgsGeometry.JoinStyle.JoinStyleMiter, 2.0)


def _near_len(g, h, near: float) -> float:
    """Chiều dài ranh của g nằm trong khoảng near quanh h (bỏ cặp lô chỉ gần nhau ở một góc)."""
    try:
        b = QgsGeometry(g.constGet().boundary())
        z = b.intersection(h.buffer(near, 4))
        return z.length() if z is not None else 0.0
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.qa:_near_len", _td_e)
        return near * 10


def _decimals_over(g, d: int) -> bool:
    """Có tọa độ nhiều hơn d chữ số thập phân?"""
    m = 10 ** d
    for v in g.vertices():
        x, y = v.x(), v.y()
        if abs(x * m - round(x * m)) > 1e-6 or abs(y * m - round(y * m)) > 1e-6:
            return True
    return False


def _parts_apart(g, min_m: float) -> float:
    """Khoảng cách lớn nhất từ một phần tới phần gần nó nhất (0 nếu một phần)."""
    if not g.isMultipart():
        return 0.0
    parts = [QgsGeometry.fromPolygonXY(p) for p in g.asMultiPolygon()]
    if len(parts) < 2:
        return 0.0
    worst = 0.0
    for i, a in enumerate(parts):
        d = min(a.distance(b) for j, b in enumerate(parts) if j != i)
        worst = max(worst, d)
    return worst


# ---------------------------------------------------------------- đọc lớp
@dataclass
class LayerData:
    name: str
    fields: list
    ftypes: dict
    crs: object
    feats: list           # [(fid, QgsGeometry | None, [giá trị])]
    source: object
    geom_kind: str
    label_expr: str = ""
    key: str = ""
    pk: list = field(default_factory=list)        # trường khóa của tệp (fid GeoPackage…)
    derived: list = field(default_factory=list)   # trường biểu thức / trường nối (không phải dữ liệu gốc)


def _ftype(f) -> str:
    t = f.typeName().lower()
    if f.isNumeric():
        return "int" if any(x in t for x in ("int", "long")) else "real"
    if "date" in t or "time" in t:
        return "date"
    if "bool" in t:
        return "bool"
    return "text"


def collect(layer, fids=None, source=None) -> LayerData:
    """Chép dữ liệu cần kiểm (luồng chính hoặc luồng nền với source = QgsVectorLayerFeatureSource)."""
    flds = layer.fields()
    names = flds.names()
    req = QgsFeatureRequest()
    if fids is not None:
        req.setFilterFids(list(fids))
    src = source if source is not None else layer
    feats = []
    for f in src.getFeatures(req):
        g = f.geometry() if f.hasGeometry() else None
        feats.append((f.id(), QgsGeometry(g) if g is not None else None, list(f.attributes())))
    lbl = ""
    try:
        if layer.labelsEnabled() and layer.labeling() is not None:
            from qgis.core import QgsRuleBasedLabeling

            lab = layer.labeling()
            if isinstance(lab, QgsRuleBasedLabeling):
                lbl = " ".join(r.settings().fieldName for r in lab.rootRule().descendants() if r.settings())
            else:
                lbl = lab.settings().fieldName
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.qa:collect", _td_e)
        lbl = ""
    info = LS.layer_source(layer)
    key = (os.path.normcase(info.path) + "|" + info.sublayer) if info.path else layer.id()
    pk, derived = key_fields(layer)
    return LayerData(layer.name(), names, {f.name(): _ftype(f) for f in flds}, QgsCoordinateReferenceSystem(layer.crs()),
                     feats, info, FP.layer_geom_kind(layer), lbl, key, pk, derived)


# ---------------------------------------------------------------- hàng trống
# Trường chỉ là số thứ tự / khóa: hàng chỉ có các trường này vẫn là hàng trống
_ROWID = {"fid", "id", "objectid", "ogcfid", "gid", "oid", "featureid", "rowid", "pk", "stt", "sothutu"}


def key_fields(layer) -> tuple[list, list]:
    """(trường khóa của tệp, trường biểu thức / nối) của lớp."""
    flds = layer.fields()
    try:
        pk = [flds.at(i).name() for i in layer.primaryKeyAttributes() if 0 <= i < flds.count()]
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.qa:key_fields", _td_e)
        pk = []
    derived = []
    for i in range(flds.count()):
        try:
            if ival(flds.fieldOrigin(i)) in (2, 4):      # nối (join), biểu thức (virtual field)
                derived.append(flds.at(i).name())
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.qa:key_fields", _td_e)
    return pk, derived


def blank_value(v) -> bool:
    """Ô coi là trống khi tìm hàng trống: NULL, chuỗi rỗng / chỉ khoảng trắng / “NULL”, số 0 (DBF hay ghi 0 thay NULL).
    Đúng / Sai là giá trị (không trống)."""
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


def row_fields(names: list, ftypes: dict, pk=(), derived=()) -> list:
    """Chỉ số các trường dùng để xét hàng trống: bỏ khóa của tệp, trường biểu thức / nối, trường số thứ tự dạng số."""
    skip = set(pk) | set(derived)
    return [i for i, n in enumerate(names)
            if n not in skip and not (FP.norm(n) in _ROWID and ftypes.get(n) in ("int", "real"))]


def row_blank(attrs, idx: list) -> bool:
    return all(blank_value(attrs[i]) for i in idx if i < len(attrs))


def layer_row_fields(layer) -> list:
    flds = layer.fields()
    pk, derived = key_fields(layer)
    return row_fields(flds.names(), {f.name(): _ftype(f) for f in flds}, pk, derived)


def find_empty_rows(layer, fids=None) -> tuple[list, list]:
    """(hàng trống: không hình + mọi ô trống, hàng không hình nhưng còn dữ liệu) — đọc nhanh, không đổi lớp.
    Bảng không có hình (CSV, bảng Excel): hàng trống là hàng mọi ô trống; danh sách thứ hai luôn rỗng."""
    idx = layer_row_fields(layer)
    nogeo_layer = FP.layer_geom_kind(layer) == "none"
    req = QgsFeatureRequest()
    if fids is not None:
        req.setFilterFids(list(fids))
    empty, nogeom = [], []
    for f in layer.getFeatures(req):
        has_g = (not nogeo_layer) and f.hasGeometry() and not f.geometry().isEmpty()
        if has_g:
            continue
        if row_blank(f.attributes(), idx):
            empty.append(f.id())
        elif not nogeo_layer:
            nogeom.append(f.id())
    return empty, nogeom


def delete_rows(layer, fids: list, kind: str = "delete_empty", command: bool = True) -> dict:
    """Xóa hàng theo danh sách, KIỂM LẠI ngay lúc xóa (dữ liệu có thể đã đổi sau lần kiểm tra):
    kind 'delete_empty' chỉ xóa hàng vẫn không hình và mọi ô vẫn trống; 'delete_nogeom' chỉ xóa hàng vẫn không hình.
    command=True: tự bật sửa lớp và gói trong một lệnh hoàn tác. Trả {'deleted': [fid], 'skipped': [(fid, lý do)]}."""
    out = {"deleted": [], "skipped": [], "started_editing": False}
    if not fids:
        return out
    idx = layer_row_fields(layer)
    nogeo_layer = FP.layer_geom_kind(layer) == "none"
    ok = []
    for fid in fids:
        f = layer.getFeature(fid)
        if not f.isValid():
            out["skipped"].append((fid, "không còn trong lớp"))
            continue
        if (not nogeo_layer) and f.hasGeometry() and not f.geometry().isEmpty():
            out["skipped"].append((fid, "đã có hình sau lần kiểm tra — giữ lại"))
            continue
        if kind == "delete_empty" and not row_blank(f.attributes(), idx):
            out["skipped"].append((fid, "đã có dữ liệu sau lần kiểm tra — giữ lại"))
            continue
        ok.append(fid)
    if not ok:
        return out
    if command:
        if not layer.isEditable():
            if not layer.startEditing():
                raise RuntimeError("Lớp không cho sửa (chỉ đọc hoặc định dạng không hỗ trợ ghi)")
            out["started_editing"] = True
        layer.beginEditCommand("Forest and Parcel Toolkit: xóa hàng trống" if kind == "delete_empty" else "Forest and Parcel Toolkit: xóa hàng không có hình")
    try:
        if not layer.deleteFeatures(ok):
            raise RuntimeError("Lớp không cho xóa đối tượng")
        if command:
            layer.endEditCommand()
    except Exception:
        if command:
            layer.destroyEditCommand()
        raise
    out["deleted"] = ok
    return out


_CODE = re.compile(r"^(?:[A-Za-zĐđ]{1,5}\d{0,3}[A-Za-z]?\d?|(?:I{1,3}|IV|V)[A-Ca-c]?\d?)$")


def _codeish(v: str) -> bool:
    """Giá trị giống một mã ngắn (DT1, TXB, RTG, IIa, IIIa1, SXGL…) — các mã khác nhau một ký tự là mã khác nhau."""
    t = str(v or "").strip()
    return 0 < len(t) <= 6 and " " not in t and bool(_CODE.match(t)) and (any(c.isdigit() for c in t) or t.upper() == t
                                                                          or t[:1] in "IV")


def _closest(v: str, cands: list) -> str:
    """Giá trị gần nhất (khoảng cách sửa ≤ 2 sau khi bỏ dấu, hoặc chỉ khác dấu)."""
    fv = FP.norm(v)
    best, bd = "", 99
    for c in cands:
        fc = FP.norm(c)
        if fc == fv and c != v:
            return c
        dd = _lev(fv, fc, 3)
        if dd < bd:
            best, bd = c, dd
    return best if bd <= (1 if len(fv) <= 4 else 2) else ""


def _lev(a: str, b: str, cap: int) -> int:
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > cap:
            return cap + 1
        prev = cur
    return prev[-1]


def _parse_date(v) -> dt.date | None:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    try:
        from qgis.PyQt.QtCore import QDate, QDateTime

        if isinstance(v, QDate):
            return dt.date(v.year(), v.month(), v.day()) if v.isValid() else None
        if isinstance(v, QDateTime):
            q = v.date()
            return dt.date(q.year(), q.month(), q.day()) if q.isValid() else None
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.qa:_parse_date", _td_e)
    s = str(v).strip()
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", s)
    if m:
        try:
            return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[ T].*)?", s)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def number(v) -> float | None:
    """Number in a cell (also a text like “1,35”); None when blank or not a number."""
    if v is None or (isinstance(v, str) and not v.strip()) or str(v) == "NULL":
        return None
    try:
        return float(str(v).replace(",", ".")) if not isinstance(v, (int, float)) else float(v)
    except ValueError:
        return None


def extra_space(v) -> bool:
    """Rule of E08: white space at either end, or two spaces in a row."""
    return isinstance(v, str) and (v != v.strip() or "  " in v)


def cut_space(v: str) -> str:
    """Remove just what extra_space() finds; line breaks and tabs inside the text stay."""
    return re.sub(" {2,}", " ", v).strip()


def score(rep: Report) -> float:
    """Điểm sức khỏe 0–100."""
    if rep.n == 0:
        return 0.0
    err = rep.lots_with(LOI)
    warn = rep.lots_with(CB) - err
    lot_score = (rep.n - len(err) - len(warn)) * 1.0 + len(warn) * 0.7
    layer_err = sum(1 for i in rep.issues if i.fid is None and i.severity == LOI)
    return max(0.0, min(100.0, round(100.0 * lot_score / rep.n - 10 * layer_err, 1)))


# ---------------------------------------------------------------- sửa an toàn
def area_unit(name: str, pairs: list) -> str:
    """Unit of an area column: "ha" | "m2" | "" (cannot be told). pairs: [(recorded number, area of the geometry in ha)].

    The data decide: recorded / measured is about 1 for ha, about 10,000 for m². When they are not clear (both units
    mixed) the name of the field decides, unless the data speak against it. A column without numbers: ha, as E05 says."""
    low = str(name).lower()
    k = FP.norm(name)
    named = "m2" if "m²" in low or re.search(r"m2|sqm|metvuong|shapearea", k) else (
        "ha" if re.search(r"ha\d*$|hect", k) else "")
    ratios = [rec / ha for rec, ha in pairs if rec and rec > 0 and ha > 0]
    if not ratios:
        return named or "ha"
    n = {"ha": sum(1 for r in ratios if 0.5 <= r <= 2), "m2": sum(1 for r in ratios if 5000 <= r <= 20000)}
    for unit, other in (("ha", "m2"), ("m2", "ha")):
        if n[unit] >= 0.5 * len(ratios) and n[other] <= 0.1 * n[unit]:
            return unit
    if not named or n[named] < n["ha" if named == "m2" else "m2"]:
        return ""
    base = 1 if named == "ha" else 10000             # e.g. Shape_Area in square degrees is no m² column
    return named if 2 * sum(1 for r in ratios if base / 100 < r < base * 100) > len(ratios) else ""


def _area_pairs(layer, i: int) -> list:
    calc = AR.for_layer(layer)
    req = QgsFeatureRequest().setSubsetOfAttributes([i])
    return [(number(f.attribute(i)), calc.ha(f.geometry())) for f in layer.getFeatures(req) if f.hasGeometry()]


def _same_shape(g, h) -> bool:
    """The two lots still have the same geometry: same rule as D01 (qa.Checker.check_d)."""
    if g.isEmpty() or h.isEmpty():
        return False
    if g.equals(h):
        return True
    g, h = (x if x.isGeosValid() else _polygonal(x.makeValid(), "polygon") for x in (g, h))
    if g is None or h is None:
        return False
    lo, hi = sorted((g.area(), h.area()))
    inter = g.intersection(h)
    return lo > 0 and inter is not None and inter.area() >= 0.999 * hi and hi - lo < 1e-3 * lo


def _delete_twins(layer, issues: list, out: dict) -> None:
    """Delete duplicate lots (D01) after looking at the layer again: only when a lot with the same geometry is still there
    and stays. Goes from the lowest fid up: the lot to keep (lower fid) is settled first, so never both are deleted."""
    twins = defaultdict(set)
    for i in issues:
        if i.fix == "delete_dup" and i.fid is not None and i.fid2 is not None:
            twins[i.fid].add(i.fid2)
    for fid in sorted(twins):
        f = layer.getFeature(fid)
        if not f.isValid():
            continue
        kept = [layer.getFeature(o) for o in sorted(twins[fid])]        # a deleted lot: feature that is not valid
        if not any(o.isValid() and _same_shape(f.geometry(), o.geometry()) for o in kept):
            out["skipped"].append((fid, "không còn trùng hình với lô nào giữ lại"))
        elif layer.deleteFeature(fid):
            out["fixed"]["delete_dup"] += 1
            out["deleted"].append(fid)


def _cut_spaces(layer, issues: list, out: dict) -> None:
    """Cut spaces only in the cells E08 reported (field and lots). Never in personal data: looked at again on the whole
    layer, because a check of a few lots may not recognise an ID number column with an unusual name."""
    flds = layer.fields()
    todo = {}
    for i in issues:
        if i.fix == "trim" and flds.indexOf(i.field) >= 0:
            todo.setdefault(i.field, set()).update(i.fids)
    if not todo:
        return
    names = list(todo)
    req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)
    req.setSubsetOfAttributes([flds.indexOf(n) for n in names]).setLimit(400)
    rows = [[f[n] for n in names] for f in layer.getFeatures(req)]
    for n in FP.personal_fields(names, {n: [r[k] for r in rows] for k, n in enumerate(names)}):
        todo.pop(n)
    for n, fids in todo.items():
        i = flds.indexOf(n)
        req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes([i])
        for f in list(layer.getFeatures(req.setFilterFids(list(fids)))) if fids else ():
            v = f.attribute(i)
            if extra_space(v) and layer.changeAttributeValue(f.id(), i, cut_space(v)):
                out["fixed"]["trim"] += 1


def apply_fixes(layer, issues: list, kinds: set, decimals: int | None = None) -> dict:
    """Sửa các lỗi chọn (kinds ⊆ {'makevalid','dedup','despike','trim','area','delete_dup','delete_empty',
    'delete_nogeom'}) trong MỘT lệnh hoàn tác.

    Trả {'fixed': {kind: số}, 'skipped': [(fid, lý do)], 'deleted': [fid], 'area_unit': {trường: 'ha' | 'm2'},
    'area_unknown': [trường diện tích không rõ đơn vị nên không ghi]}. Lớp phải sửa được (provider cho phép).
    xóa hàng trống / hàng không hình / lô trùng làm TRƯỚC, kiểm lại từng hàng ngay lúc xóa."""
    out = {"fixed": Counter(), "skipped": [], "deleted": [], "area_unit": {}, "area_unknown": []}
    if not issues:
        return out
    started = False
    if not layer.isEditable():
        if not layer.startEditing():
            raise RuntimeError("Lớp không cho sửa (chỉ đọc hoặc định dạng không hỗ trợ ghi)")
        started = True
    layer.beginEditCommand("Forest and Parcel Toolkit: sửa lỗi an toàn")
    try:
        by_fid = defaultdict(set)
        for i in issues:
            if i.fix in kinds and i.fid is not None:
                by_fid[i.fid].add(i.fix)
        for dk in DELETE_KINDS:
            if dk not in kinds:
                continue
            fl = sorted(fid for fid, ks in by_fid.items() if dk in ks)
            r = delete_rows(layer, fl, dk, command=False)
            out["fixed"][dk] += len(r["deleted"])
            out["skipped"].extend(r["skipped"])
            out["deleted"].extend(r["deleted"])
            for fid in fl:
                by_fid.pop(fid, None)
        if "delete_dup" in kinds:
            _delete_twins(layer, issues, out)
        fields = layer.fields()
        if "trim" in kinds:
            _cut_spaces(layer, issues, out)
        moved = {}        # lot → fingerprint of the geometry we have just repaired
        area_of = {i.fid: i for i in issues if i.fix == "area" and i.fid is not None} if "area" in kinds else {}
        for n in {i.field or _area_field(layer) for i in area_of.values()}:
            if n and fields.indexOf(n) >= 0:
                unit = area_unit(n, _area_pairs(layer, fields.indexOf(n)))
                if unit:
                    out["area_unit"][n] = unit
                else:
                    out["area_unknown"].append(n)
        one_part = None
        for f in _in_blocks(layer, list(by_fid)):
            fid = f.id()
            ks = by_fid[fid]
            g = QgsGeometry(f.geometry())
            if g.isEmpty():
                continue
            ng = g
            if "makevalid" in ks and one_part is None:
                one_part = _one_part_only(layer)
            if "makevalid" in ks:
                mv = g.makeValid()
                if mv.type() != g.type():
                    mv = mv.convertToType(g.type(), g.isMultipart()) if mv is not None else None
                a0 = g.area() if g.area() > 0 else None
                if mv is None or mv.isEmpty() or not mv.isGeosValid():
                    out["skipped"].append((fid, "không sửa được hình"))
                elif one_part and mv.isMultipart() and mv.constGet().numGeometries() > 1:
                    # the layer has room for one part per lot: more would be lost without a word when it is saved
                    out["skipped"].append((fid, "sửa hình thì lô tách thành nhiều mảnh mà lớp chỉ giữ được một — sửa tay"))
                elif a0 and abs(mv.area() - a0) / a0 > 0.0001:
                    out["skipped"].append((fid, f"sửa làm diện tích đổi {abs(mv.area() - a0) / a0 * 100:.3f}% — sửa tay"))
                else:
                    if one_part and mv.isMultipart():
                        mv.convertToSingleType()
                    ng = mv
                    out["fixed"]["makevalid"] += 1
            if "dedup" in ks:
                h = QgsGeometry(ng)
                h.removeDuplicateNodes(0.001 if not layer.crs().isGeographic() else 1e-8)
                if h.isGeosValid() or not ng.isGeosValid():
                    ng = h
                    out["fixed"]["dedup"] += 1
            if "despike" in ks:
                h = despike(ng, DEFAULTS["spike_deg"])
                if h is not None:
                    ng = h
                    out["fixed"]["despike"] += 1
                else:
                    out["skipped"].append((fid, "bỏ gai làm hỏng hình — sửa tay"))
            if ng is not g:
                if g.isMultipart() and not ng.isMultipart():
                    ng.convertToMultiType()
                layer.changeGeometry(fid, ng)
                moved[fid] = gkey_of(ng)
            if "area" in ks:
                n = area_of[fid].field or _area_field(layer)
                unit = out["area_unit"].get(n)
                if unit and area_of[fid].gkey not in ("", gkey_of(g)):
                    out["skipped"].append((fid, "hình đã đổi sau lần kiểm tra — giữ lại"))
                elif unit and not _measurable(ng):
                    out["skipped"].append((fid, "hình tự cắt, diện tích đo không đúng — sửa hình trước rồi mới ghi diện tích"))
                elif unit:
                    a = _layer_area_ha(layer, ng)
                    if unit == "m2":
                        a = round(a * 10000, decimals if decimals is not None else 1)
                        a = int(round(a)) if _ftype(fields.at(fields.indexOf(n))) == "int" else a
                    else:
                        a = round(a, decimals if decimals is not None else 4)
                    if layer.changeAttributeValue(fid, fields.indexOf(n), a):
                        out["fixed"]["area"] += 1
        layer.endEditCommand()
    except Exception:
        layer.destroyEditCommand()
        if started:
            layer.rollBack()
        raise
    for i in issues:
        i.gkey = moved.get(i.fid, i.gkey)
    out["started_editing"] = started
    return out


def _in_blocks(layer, fids: list, n: int = 1000):
    """The lots fids, each block read before anything in it is written: one getFeature() per lot takes longer and longer as
    the unsaved changes grow (minutes from about 50,000 lots)."""
    for k in range(0, len(fids), n):
        got = {f.id(): f for f in layer.getFeatures(QgsFeatureRequest().setFilterFids(fids[k:k + n]))}
        yield from (got[i] for i in fids[k:k + n] if i in got)


def _one_part_only(layer) -> bool:
    """The layer has room for one part per lot. Not when a lot of several parts is there already: files that take both kinds
    (GeoJSON, a GEOMETRY column) are reported as single."""
    if QgsWkbTypes.isMultiType(layer.wkbType()):
        return False
    req = QgsFeatureRequest().setSubsetOfAttributes([])
    return not any(f.geometry().isMultipart() for f in layer.getFeatures(req))


def _measurable(g) -> bool:
    """False: the lot crosses itself, so that the parts measured with opposite signs cancel out (down to 0 ha)."""
    if g.isGeosValid():
        return True
    mv = _polygonal(g.makeValid(), "polygon")
    return mv is not None and abs(mv.area() - g.area()) <= 1e-4 * mv.area()


def _area_field(layer) -> str | None:
    return FP.roles(layer.fields().names()).get("area")


def _layer_area_ha(layer, g) -> float:
    return AR.for_layer(layer).ha(g)


def hide_fields(layer, names: list) -> int:
    """Ẩn các trường trong bảng thuộc tính (không xóa dữ liệu)."""
    cfg = layer.attributeTableConfig()
    cols = cfg.columns()
    n = 0
    for c in cols:
        if c.name in names and not c.hidden:
            c.hidden = True
            n += 1
    cfg.setColumns(cols)
    layer.setAttributeTableConfig(cfg)
    return n


def wkb_type_name(layer) -> str:
    return QgsWkbTypes.displayString(layer.wkbType())
