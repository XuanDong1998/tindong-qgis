"""Bảng tọa độ → điểm và vùng: đọc bảng dán từ Excel / CSV / ảnh, nhận cột, kiểm tra, dựng vùng.

Không phụ thuộc QGIS trừ make_geometries() và chuyển hệ (qua coords).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from . import coords as C
from .log import note as _log_note


@dataclass
class Pt:
    row: int                    # dòng trong bảng (0 = dòng đầu)
    group: str
    name: str
    a: float                    # VN-2000: X Bắc · WGS: vĩ độ · UTM: Đông
    b: float                    # VN-2000: Y Đông · WGS: kinh độ · UTM: Bắc
    lat: float | None = None
    lon: float | None = None
    note: str = ""


@dataclass
class Issue:
    code: str
    level: str                  # 'loi' | 'canh_bao' | 'thong_tin'
    text: str
    rows: list = field(default_factory=list)
    group: str = ""


SYSTEMS = {"vn2000": "VN-2000 (X Bắc, Y Đông, mét)", "wgs": "WGS 84 vĩ độ, kinh độ (độ)",
           "utm48": "UTM 48N (Đông, Bắc)", "utm49": "UTM 49N (Đông, Bắc)"}


# ---------------------------------------------------------------- đọc chữ dán vào
def split_rows(text: str) -> list:
    """Chữ dán (Excel → tab; CSV → ; hoặc ,; ảnh → nhiều dấu cách) → [[ô]]."""
    rows = []
    for line in (text or "").replace("\r", "").split("\n"):
        if not line.strip():
            continue
        if "\t" in line:
            cells = line.split("\t")
        elif ";" in line:
            cells = line.split(";")
        elif re.search(r"\s{2,}", line.strip()):
            cells = re.split(r"\s{2,}", line.strip())
        elif line.count(",") >= 2 and not re.search(r"\d,\d{1,2}\b", line):
            cells = line.split(",")
        else:
            cells = re.split(r"\s+", line.strip())
        rows.append([c.strip() for c in cells])
    return rows


def _num(cell: str):
    vals = C.parse_number(cell)
    return vals


def detect_columns(rows: list) -> dict:
    """Nhận cột: {'x': i, 'y': j, 'name': k|None, 'group': g|None, 'system': khóa, 'header': số dòng tiêu đề,
    'swapped': bool}. Cột số được chấm theo miền giá trị (VN-2000, WGS 84, UTM); cột STT điểm là số nguyên tăng dần;
    cột vùng là chữ lặp lại."""
    if not rows:
        return {}
    ncol = max(len(r) for r in rows)
    header = 0
    for r in rows[:3]:
        if sum(1 for c in r if _num(c)) == 0 and any(c for c in r):
            header += 1
        else:
            break
    body = rows[header:]
    stats = []
    for j in range(ncol):
        vals = [_num(r[j]) if j < len(r) else [] for r in body]
        n = sum(1 for v in vals if v) or 1

        def frac(rng, vals=vals, n=n):
            return sum(1 for v in vals if v and any(rng[0] <= x <= rng[1] for x in v)) / n

        ints = [v[0] for v in vals if v and float(v[0]).is_integer() and 0 < v[0] < 100000]
        texts = [r[j] for r in body if j < len(r) and r[j] and not _num(r[j])]
        stats.append({"j": j, "num": sum(1 for v in vals if v) / max(1, len(body)),
                      "vx": frac(C.VN_X_RANGE), "vy": frac(C.VN_Y_RANGE), "lat": frac(C.LAT_RANGE),
                      "lon": frac(C.LON_RANGE), "ue": frac((100000, 900000)), "un": frac((800000, 2700000)),
                      "ints": len(ints) / max(1, len(body)), "texts": len(texts) / max(1, len(body)),
                      "seq": _seq_score(ints)})
    out = {"header": header, "name": None, "group": None, "swapped": False}
    best = None
    for sx in stats:
        for sy in stats:
            if sx["j"] == sy["j"]:
                continue
            for system, kx, ky in (("vn2000", "vx", "vy"), ("wgs", "lat", "lon")):
                sc = sx[kx] + sy[ky]
                if sc > 1.6 and (best is None or sc > best[0] + 1e-9 or
                                 (abs(sc - best[0]) < 1e-9 and sx["j"] < best[1])):
                    best = (sc, sx["j"], sy["j"], system)
    if best is None:
        # UTM: cột Đông 100–900 km, cột Bắc 0,8–2,7 nghìn km (Việt Nam)
        for sx in stats:
            for sy in stats:
                if sx["j"] != sy["j"] and sx["ue"] > 0.8 and sy["un"] > 0.8:
                    best = (sx["ue"] + sy["un"], sy["j"], sx["j"], "utm48")
                    break
            if best:
                break
    if best is None:
        return out
    _sc, xi, yi, system = best
    out.update({"x": xi, "y": yi, "system": system, "swapped": xi > yi and system == "vn2000"})
    used = {xi, yi}
    cand = [s for s in stats if s["j"] not in used and s["ints"] > 0.6]
    if cand:
        out["name"] = max(cand, key=lambda s: (s["seq"], -s["j"]))["j"]
        used.add(out["name"])
    gcand = [s for s in stats if s["j"] not in used and s["texts"] > 0.5]
    if gcand:
        out["group"] = gcand[0]["j"]
    return out


def _seq_score(ints: list) -> float:
    if len(ints) < 2:
        return 0.0
    inc = sum(1 for a, b in zip(ints, ints[1:]) if b == a + 1 or b == 1)
    return inc / (len(ints) - 1)


def to_points(rows: list, cols: dict, system: str | None = None, ktt: float | None = None) -> list:
    """[Pt] theo cột đã nhận. Số có hai cách hiểu (567,890) lấy cách nằm trong miền giá trị của hệ."""
    system = system or cols.get("system", "vn2000")
    xi, yi = cols.get("x"), cols.get("y")
    if xi is None or yi is None:
        return []
    rx, ry = {"vn2000": (C.VN_X_RANGE, C.VN_Y_RANGE), "wgs": (C.LAT_RANGE, C.LON_RANGE)}.get(
        system, ((100000, 900000), (0, 10000000)))
    if system.startswith("utm"):
        rx, ry = (0, 10000000), (100000, 900000)
    out = []
    group = ""
    for k, r in enumerate(rows[cols.get("header", 0):]):
        row_i = k + cols.get("header", 0)
        if cols.get("group") is not None and cols["group"] < len(r) and r[cols["group"]].strip():
            group = r[cols["group"]].strip()
        av = _num(r[xi]) if xi < len(r) else []
        bv = _num(r[yi]) if yi < len(r) else []
        a = next((v for v in av if rx[0] <= v <= rx[1]), av[0] if av else None)
        b = next((v for v in bv if ry[0] <= v <= ry[1]), bv[0] if bv else None)
        if a is None or b is None:
            continue
        name = r[cols["name"]].strip() if cols.get("name") is not None and cols["name"] < len(r) else str(len(out) + 1)
        p = Pt(row_i, group, name, a, b)
        try:
            if system == "vn2000" and ktt is not None:
                p.lat, p.lon = C.vn2000_to_wgs(a, b, ktt)
            elif system == "wgs":
                p.lat, p.lon = a, b
            elif system.startswith("utm"):
                p.lat, p.lon = C.utm_to_latlon(int(system[3:]), "N", b, a)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.coordtable:to_points", _td_e)
        out.append(p)
    return out


def groups_of(points: list) -> dict:
    out: dict = {}
    for p in points:
        out.setdefault(p.group or "Vùng 1", []).append(p)
    return out


# ---------------------------------------------------------------- kiểm tra
def _planar(points: list, system: str) -> list:
    """Tọa độ phẳng (m) để đo: VN-2000 dùng thẳng (Đông, Bắc); WGS / UTM qua xấp xỉ cục bộ."""
    if system == "vn2000":
        return [(p.b, p.a) for p in points]
    if system.startswith("utm"):
        return [(p.b, p.a) for p in points]
    if not points:
        return []
    lat0 = sum(p.a for p in points) / len(points)
    k = math.cos(math.radians(lat0))
    return [(p.b * 111320.0 * k, p.a * 110574.0) for p in points]


def ring_area(xy: list) -> float:
    s = 0.0
    for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1]):
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def _segments_cross(p1, p2, p3, p4) -> bool:
    def orient(a, b, c):
        v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return 0 if abs(v) < 1e-9 else (1 if v > 0 else -1)

    o1, o2, o3, o4 = orient(p1, p2, p3), orient(p1, p2, p4), orient(p3, p4, p1), orient(p3, p4, p2)
    return o1 * o2 < 0 and o3 * o4 < 0


def check(points: list, system: str, declared_ha: dict | None = None, swapped: bool = False) -> list:
    """Kiểm tra bảng: điểm trùng, STT nhảy cóc, cạnh dài bất thường, vùng tự cắt, ít hơn 3 điểm, đảo X/Y, lệch diện
    tích so với diện tích khai (declared_ha {vùng: ha})."""
    issues: list = []
    if swapped:
        issues.append(Issue("XY", "canh_bao", "Cột ghi Đông trước, Bắc sau: plugin đã đổi lại thành X (Bắc), Y (Đông)."))
    for g, pts in groups_of(points).items():
        if len(pts) < 3:
            issues.append(Issue("N3", "loi", f"{g}: chỉ có {len(pts)} điểm, chưa thành vùng.", [p.row for p in pts], g))
            continue
        xy = _planar(pts, system)
        if len(xy) > 3 and math.dist(xy[0], xy[-1]) < 0.001:
            pts, xy = pts[:-1], xy[:-1]
            issues.append(Issue("DONG", "thong_tin", f"{g}: điểm cuối trùng điểm đầu (khép vùng) — đã bỏ điểm lặp.",
                                [], g))
        dup = [pts[i].row for i in range(1, len(xy)) if math.dist(xy[i], xy[i - 1]) < 0.001]
        if dup:
            issues.append(Issue("TRUNG", "loi", f"{g}: {len(dup)} điểm trùng điểm liền trước.", dup, g))
        names = [p.name for p in pts]
        try:
            nums = [int(float(str(n).replace(",", "."))) for n in names]
            gaps = [pts[i].row for i in range(1, len(nums)) if nums[i] != nums[i - 1] + 1]
            if gaps:
                issues.append(Issue("STT", "canh_bao", f"{g}: số hiệu điểm không liên tiếp ở {len(gaps)} chỗ "
                                                       "(thiếu dòng hoặc đọc sai số).", gaps, g))
        except ValueError:
            pass
        edges = [math.dist(xy[i], xy[(i + 1) % len(xy)]) for i in range(len(xy))]
        med = sorted(edges)[len(edges) // 2] if edges else 0
        far = [pts[i].row for i, e in enumerate(edges) if med > 0 and e > 6 * med and e > 50]
        if far:
            issues.append(Issue("CANH", "canh_bao", f"{g}: {len(far)} cạnh dài gấp hơn 6 lần cạnh trung vị — có thể đọc "
                                                    "sai một chữ số.", far, g))
        cross = []
        n = len(xy)
        for i in range(n):
            for j in range(i + 2, n):
                if i == 0 and j == n - 1:
                    continue
                if _segments_cross(xy[i], xy[(i + 1) % n], xy[j], xy[(j + 1) % n]):
                    cross.append(pts[i].row)
        if cross:
            issues.append(Issue("TUCAT", "loi", f"{g}: vùng tự cắt ({len(cross)} chỗ) — kiểm tra thứ tự điểm.",
                                sorted(set(cross)), g))
        area_ha = ring_area(xy) / 10000.0
        if declared_ha and declared_ha.get(g):
            d = declared_ha[g]
            pct = abs(area_ha - d) / d * 100 if d else 0
            lvl = "canh_bao" if pct > 5 else "thong_tin"
            issues.append(Issue("DT", lvl, f"{g}: diện tích tính {area_ha:.4f} ha, ghi {d:.4f} ha (lệch {pct:.1f}%)."
                                .replace(".", ","), [], g))
        else:
            issues.append(Issue("DT", "thong_tin", f"{g}: {len(xy)} điểm, diện tích {area_ha:.4f} ha, chu vi "
                                                   f"{sum(edges):.1f} m.".replace(".", ","), [], g))
    return issues


def make_geometries(points: list, system: str, ktt: float | None = None):
    """(hệ tọa độ, [(vùng, QgsGeometry vùng)], [(Pt, QgsPointXY)]) theo hệ của bảng."""
    from qgis.core import QgsCoordinateReferenceSystem, QgsGeometry, QgsPointXY

    if system == "vn2000":
        crs = C.tm3_crs(ktt if ktt is not None else 105.0)
        pt = [(p, QgsPointXY(p.b, p.a)) for p in points]
    elif system == "wgs":
        crs = QgsCoordinateReferenceSystem("EPSG:4326")
        pt = [(p, QgsPointXY(p.b, p.a)) for p in points]
    else:
        crs = QgsCoordinateReferenceSystem(f"EPSG:{32600 + int(system[3:])}")
        pt = [(p, QgsPointXY(p.b, p.a)) for p in points]
    polys = []
    by = {}
    for p, q in pt:
        by.setdefault(p.group or "Vùng 1", []).append(q)
    for g, ring in by.items():
        if len(ring) >= 3:
            if ring[0] != ring[-1]:
                ring = ring + [ring[0]]
            polys.append((g, QgsGeometry.fromPolygonXY([ring])))
    return crs, polys, pt
