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
def apply_fixes(layer, issues: list, kinds: set, decimals: int | None = None) -> dict:
    """Sửa các lỗi chọn (kinds ⊆ {'makevalid','dedup','despike','trim','area','delete_dup','delete_empty',
    'delete_nogeom'}) trong MỘT lệnh hoàn tác.

    Trả {'fixed': {kind: số}, 'skipped': [(fid, lý do)], 'deleted': [fid]}. Lớp phải sửa được (provider cho phép).
    xóa hàng trống / hàng không hình làm TRƯỚC, kiểm lại từng hàng ngay lúc xóa."""
    out = {"fixed": Counter(), "skipped": [], "deleted": []}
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
        fields = layer.fields()
        trim_fields = [f.name() for f in fields if ival(f.type()) == 10] if "trim" in kinds else []
        if trim_fields:
            for f in layer.getFeatures():
                for n in trim_fields:
                    v = f[n]
                    if isinstance(v, str):
                        nv = " ".join(v.split())
                        if nv != v:
                            layer.changeAttributeValue(f.id(), fields.indexOf(n), nv)
                            out["fixed"]["trim"] += 1
        area_issue_field = None
        for fid, ks in by_fid.items():
            f = layer.getFeature(fid)
            if not f.isValid():
                continue
            g = QgsGeometry(f.geometry())
            if g.isEmpty():
                continue
            ng = g
            if "makevalid" in ks:
                mv = g.makeValid()
                if mv.type() != g.type():
                    mv = mv.convertToType(g.type(), g.isMultipart()) if mv is not None else None
                a0 = g.area() if g.area() > 0 else None
                if mv is None or mv.isEmpty() or not mv.isGeosValid():
                    out["skipped"].append((fid, "không sửa được hình"))
                elif a0 and abs(mv.area() - a0) / a0 > 0.0001:
                    out["skipped"].append((fid, f"sửa làm diện tích đổi {abs(mv.area() - a0) / a0 * 100:.3f}% — sửa tay"))
                else:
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
            if "area" in ks:
                area_issue_field = area_issue_field or _area_field(layer)
                if area_issue_field:
                    a = _layer_area_ha(layer, ng)
                    dec = decimals if decimals is not None else 4
                    layer.changeAttributeValue(fid, fields.indexOf(area_issue_field), round(a, dec))
                    out["fixed"]["area"] += 1
            if "delete_dup" in ks:
                layer.deleteFeature(fid)
                out["fixed"]["delete_dup"] += 1
        layer.endEditCommand()
    except Exception:
        layer.destroyEditCommand()
        if started:
            layer.rollBack()
        raise
    out["started_editing"] = started
    return out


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
