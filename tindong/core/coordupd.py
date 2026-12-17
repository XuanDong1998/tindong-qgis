"""Cập nhật tọa độ vào bảng thuộc tính: VN-2000 (X Bắc, Y Đông theo kinh tuyến trục của tỉnh) và WGS 84 (kinh
độ, vĩ độ) — ghi cả hai trong một lần.

Quy ước trục của hồ sơ địa chính: X là tọa độ Bắc, Y là tọa độ Đông (khác $x / $y của QGIS và CentroidX / CentroidY
của MapInfo, nơi x là Đông) — hộp cho đổi quy ước khi trường của bạn đang ghi theo kiểu MapInfo.

Cách tính (theo hệ tọa độ của lớp):
- lớp VN-2000 / TM-3 (mã EPSG 5896–5899, 9205–9218 hoặc hệ tùy biến tương đương, kể cả tệp MapInfo khai datum WGS 84):
  X, Y lấy thẳng tọa độ của lớp; kinh độ, vĩ độ = pipeline 7 tham số QĐ 05/2007 (như trích lục);
- lớp VN-2000 khác (EPSG:4756 địa lý, 3405 / 3406 UTM): đổi phép chiếu trong cùng datum rồi như trên;
- lớp khác (WGS 84, UTM WGS 84, Web Mercator…): QGIS đổi sang WGS 84; X, Y VN-2000 = pipeline QĐ 05/2007 ngược.
Kinh tuyến trục của X, Y: theo hệ của lớp, theo tỉnh của từng lô (ranh tỉnh đã nạp) hoặc một kinh tuyến bạn chọn.
Điểm lấy tọa độ: tâm lô (trọng tâm, rơi ra ngoài lô lõm thì lấy điểm trong lô), trọng tâm hình học, hoặc điểm trong lô."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .cnbd_stt import Plan, Row, is_blank, norm_name, number_of, text_of
from .log import note as _log_note

ROLES = ("xn", "ye", "lon", "lat", "ktt", "lon_dms", "lat_dms")
ROLE_TITLE = {"xn": "X (Bắc)", "ye": "Y (Đông)", "lon": "Kinh độ", "lat": "Vĩ độ", "ktt": "Kinh tuyến trục",
              "lon_dms": "Kinh độ (độ phút giây)", "lat_dms": "Vĩ độ (độ phút giây)"}
DEFAULT_NAMES = {"xn": "X_VN2000", "ye": "Y_VN2000", "lon": "Kinh_do", "lat": "Vi_do", "ktt": "KTT",
                 "lon_dms": "KD_DMS", "lat_dms": "VD_DMS"}
# tên trường thường gặp (chuẩn hóa: chữ thường không dấu, chỉ chữ và số) — ưu tiên trước
FIELD_NAMES = {
    "xn": ["xvn2000", "xvn", "x2000", "toadox", "xtoado", "xtam", "xlo", "xvn2k", "toadoxvn2000"],
    "ye": ["yvn2000", "yvn", "y2000", "toadoy", "ytoado", "ytam", "ylo", "yvn2k", "toadoyvn2000"],
    "lon": ["kinhdo", "kinhdo84", "kdwgs84", "kd", "lon", "long", "longitude", "kinhdowgs84", "lng"],
    "lat": ["vido", "vido84", "vdwgs84", "vd", "lat", "latitude", "vidowgs84"],
    "ktt": ["ktt", "kinhtuyentruc", "kttruc", "cm"],
    "lon_dms": ["kddms", "kinhdodms", "londms"],
    "lat_dms": ["vddms", "vidodms", "latdms"],
}
POINTS = {"inside": "Tâm lô (trọng tâm; rơi ra ngoài lô lõm thì lấy điểm trong lô)",
          "centroid": "Trọng tâm hình học (có thể nằm ngoài lô lõm)",
          "surface": "Điểm chắc chắn nằm trong lô (pointOnSurface của QGIS)"}
AXES = {"north_x": "X = Bắc, Y = Đông (hồ sơ địa chính, TT 26/2024)",
        "east_x": "X = Đông, Y = Bắc (như MapInfo CentroidX / CentroidY, QGIS $x / $y)"}
KTT_MODES = {"layer": "Theo hệ tọa độ của lớp", "province": "Theo tỉnh của từng lô (bảng TT 26/2024, sửa TT 23/2025)",
             "fixed": "Một kinh tuyến trục cho cả lớp"}
NORTH = (800_000.0, 2_700_000.0)      # tọa độ Bắc VN-2000 trên lãnh thổ (m)
EAST = (100_000.0, 900_000.0)         # tọa độ Đông VN-2000 / TM-3 (m)


def suggest_field(names: list, role: str, avoid=()) -> str:
    """Tên trường của lớp hợp vai trò; không có → ''. Không nhận trường chỉ tên “X” / “Y” (dễ nhầm Bắc / Đông)."""
    pool = [(n, norm_name(n)) for n in names if n not in set(avoid or ())]
    for cand in FIELD_NAMES.get(role, []):
        for n, nn in pool:
            if nn == cand:
                return n
    return ""


def detect_axis(xs: list, ys: list) -> tuple[str | None, int, int]:
    """Quy ước trục của số đang có trong cặp trường X / Y: ('north_x' | 'east_x' | None, số lô hợp kiểu Bắc-trước,
    số lô hợp kiểu Đông-trước)."""
    nx = ex = 0
    for a, b in zip(xs, ys):
        x, y = number_of(a), number_of(b)
        if x is None or y is None:
            continue
        if NORTH[0] <= x <= NORTH[1] and EAST[0] <= y <= EAST[1] and not (NORTH[0] <= y <= NORTH[1]):
            nx += 1
        elif EAST[0] <= x <= EAST[1] and NORTH[0] <= y <= NORTH[1] and not (NORTH[0] <= x <= NORTH[1]):
            ex += 1
    if nx == 0 and ex == 0:
        return None, 0, 0
    if ex > nx * 3:
        return "east_x", nx, ex
    if nx > ex * 3:
        return "north_x", nx, ex
    return None, nx, ex


@dataclass
class Target:
    role: str
    name: str
    kind: str = "float"           # float | int | text (kiểu trường đang có; trường mới: float, chữ cho _dms)
    decimals: int = 2
    exists: bool = False
    precision: int = 0            # trường số thực đang có: số chữ số thập phân lưu được (0 = không giới hạn / không rõ)
    length: int = 0


@dataclass
class CoordRec:
    fid: int
    vals: dict = field(default_factory=dict)     # vai trò → giá trị tính được (None: không tính được)
    cur: dict = field(default_factory=dict)      # vai trò → giá trị đang có
    note: str = ""
    province: str = ""


def fmt_ktt_value(k: float, kind: str):
    if kind == "text":
        d = int(k)
        m = round((k - d) * 60)
        return f"{d}°{m:02d}′"
    return float(k)


def value_for(t: Target, v):
    """Giá trị tính được → giá trị ghi theo kiểu trường đích."""
    if v is None:
        return None
    if t.role in ("lon_dms", "lat_dms"):
        return str(v)
    if t.role == "ktt":
        return fmt_ktt_value(float(v), t.kind) if t.kind != "int" else int(round(float(v)))
    if t.kind == "int":
        return int(round(float(v)))
    if t.kind == "text":
        return f"{float(v):.{t.decimals}f}"
    return round(float(v), t.decimals)


def same_value(t: Target, new, cur) -> bool:
    if is_blank(new) and is_blank(cur):
        return True
    if is_blank(new) or is_blank(cur):
        return False
    if t.kind == "text" or t.role in ("lon_dms", "lat_dms"):
        return text_of(new) == text_of(cur)
    a, b = number_of(new), number_of(cur)
    if a is None or b is None:
        return text_of(new) == text_of(cur)
    d = 0 if t.kind == "int" else t.decimals
    return abs(a - b) <= 0.5 * 10 ** (-d) + 1e-9


def _show(t: Target | None, v) -> str:
    if t is None or is_blank(v):
        return ""
    if isinstance(v, float):
        return f"{v:.{t.decimals}f}" if t.role != "ktt" else f"{v:g}"
    return text_of(v) or ""


def plan_coords(recs: list, targets: list, only_blank: bool = False, write_fids=None) -> Plan:
    """Phương án ghi tọa độ. writes: {fid: {tên trường: giá trị}} (chỉ ô đổi, trong phạm vi)."""
    p = Plan("coord")
    by_role = {t.role: t for t in targets}
    wset = None if write_fids is None else set(write_fids)
    items = [r for r in recs if wset is None or r.fid in wset]
    cells = lots = same = bad = kept = 0
    for r in items:
        changes = {}
        note = r.note
        tone = ""
        if not r.vals:
            bad += 1
            tone = "flag"
            note = note or "không có hình — bỏ qua"
        for t in targets:
            v = r.vals.get(t.role)
            if v is None:
                continue
            new = value_for(t, v)
            cur = r.cur.get(t.role)
            if only_blank and not is_blank(cur):
                kept += 1
                continue
            if not same_value(t, new, cur):
                changes[t.name] = new
        if changes:
            p.writes[r.fid] = changes
            cells += len(changes)
            lots += 1
            tone = tone or "change"
        else:
            same += 1
        if r.note and not tone:
            tone = "flag"

        def pair(role):
            t = by_role.get(role)
            if t is None:
                return "", ""
            return _show(t, value_for(t, r.vals.get(role))), _show(t, r.cur.get(role))

        xn, xo = pair("xn")
        yn, yo = pair("ye")
        on, oo = pair("lon")
        an, ao = pair("lat")
        k = r.vals.get("ktt")
        cols = (r.fid, xn, xo, yn, yo, on, oo, an, ao, "" if k is None else _ktt_txt(k), r.province)
        p.rows.append(Row(r.fid, None, None, cols, tone, note, True, bool(changes)))
    p.stats = {"total": len(recs), "in_scope": len(items), "lots": lots, "cells": cells, "unchanged": same,
               "no_geom": bad, "kept": kept, "flagged": sum(1 for r in p.rows if r.tone == "flag")}
    for t in targets:
        if t.exists and t.kind == "float" and 0 < t.precision < t.decimals:
            p.warnings.append(f"Trường {t.name} chỉ lưu {t.precision} chữ số thập phân (ít hơn {t.decimals} đã chọn) — "
                              "nguồn dữ liệu sẽ làm tròn khi lưu; chọn trường khác hoặc tạo trường mới.")
        if t.exists and t.kind == "int" and t.role not in ("ktt",):
            p.warnings.append(f"Trường {t.name} là số nguyên: tọa độ bị làm tròn tới đơn vị "
                              f"({'1 m' if t.role in ('xn', 'ye') else '1 độ'}).")
    return p


def _ktt_txt(k: float) -> str:
    d = int(k)
    m = round((k - d) * 60)
    return f"{d}°{m:02d}′"


# ---------------------------------------------------------------- phần cần QGIS
def _vn_codes() -> dict:
    from ..core.geomutil import VN2000_TM3

    return VN2000_TM3


def source_info(crs) -> dict:
    """Mô tả hệ tọa độ của lớp cho hộp: {'kind': vn_tm3 | vn_other | other | none, 'ktt': kinh tuyến trục | None,
    'text': câu giải thích}."""
    from . import coords as CO
    from .layer_ident import crs_ktt

    if crs is None or not crs.isValid() or not crs.toProj():
        return {"kind": "none", "ktt": None, "text": "Lớp chưa có hệ tọa độ — gán hệ tọa độ trước (chuột phải lớp ▸ "
                                                       "Forest and Parcel Toolkit ▸ Dùng hệ VN-2000 có sẵn của QGIS, hoặc thanh gợi ý)."}
    k = crs_ktt(crs)
    aid = crs.authid() or "hệ tùy biến (không có mã EPSG)"
    desc = crs.description() or ""
    if desc.strip().lower() in ("", "unnamed", "unknown"):
        desc = ""
    aid = f"{aid} — {desc}" if desc else aid
    if k is not None:
        from ..core.geomutil import datum_kind

        dk, _tw = datum_kind(crs)
        how = ("kinh độ, vĩ độ tính theo tham số chuyển đổi khai trong hệ của lớp (khác QĐ 05/2007)" if dk == "other"
               else "kinh độ, vĩ độ tính bằng 7 tham số QĐ 05/2007")
        extra = ""
        if not crs.authid() and dk == "none":
            extra = (" Tệp khai phép chiếu TM-3 trên datum WGS 84 (thường gặp ở tệp MapInfo datum 104): plugin hiểu tọa "
                     "độ là VN-2000 như trích lục — nếu lớp thật sự số hóa theo WGS 84 thì kinh độ, vĩ độ sẽ lệch khoảng "
                     "225 m.")
        return {"kind": "vn_tm3", "ktt": k, "text": f"Lớp ở {aid}: VN-2000 / TM-3 kinh tuyến trục "
                                                    f"{CO.fmt_ktt(k)}. X, Y lấy thẳng tọa độ của lớp; {how}.{extra}"}
    if (crs.authid() or "").upper() in ("EPSG:4756", "EPSG:3405", "EPSG:3406"):
        return {"kind": "vn_other", "ktt": None, "text": f"Lớp ở {aid} (datum VN-2000): đổi phép chiếu sang "
                                                         "TM-3 trong cùng datum; kinh độ, vĩ độ theo 7 tham số QĐ "
                                                         "05/2007."}
    return {"kind": "other", "ktt": None, "text": f"Lớp ở {aid}: QGIS đổi sang WGS 84 (kinh độ, vĩ độ); X, Y "
                                                  "VN-2000 tính ngược bằng 7 tham số QĐ 05/2007."}


def provinces_at(points: list) -> list | None:
    """[tên tỉnh | None] tại từng điểm (kinh độ, vĩ độ) theo ranh đã nạp; None khi chưa có ranh."""
    try:
        from ..ui import admin_service as AS

        svc = AS.instance()
        idx = svc.index if svc is not None else None
        if idx is None or not idx.ready():
            return None
        from .admin_index import XA

        return [u.province if u is not None else None for u in idx.units_at(points, XA)]
    except Exception as e:  # noqa: BLE001 — chưa có ranh: hộp báo, không đánh theo tỉnh
        _log_note("core.coordupd:provinces_at", e)
        return None


class Converter:
    """Điểm trong hệ của lớp → (kinh độ, vĩ độ WGS 84) và → (X Bắc, Y Đông) VN-2000 theo kinh tuyến trục."""

    def __init__(self, crs, project=None):
        from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject

        from . import coords as CO
        from ..core.geomutil import LonLat, datum_kind

        self.crs = crs
        self.info = source_info(crs)
        self.kind = self.info["kind"]
        self.src_ktt = self.info["ktt"]
        self.wgs = QgsCoordinateReferenceSystem("EPSG:4326")
        ctx = (project or QgsProject.instance()).transformContext()
        self._ll = None
        self._to_tm = None
        self._to_wgs = None
        if self.kind == "vn_tm3":
            dk, _tw = datum_kind(crs)
            ll = LonLat(crs) if dk == "other" else CO._xf(self.src_ktt)
            self._ll = lambda x, y, ll=ll: ll(x, y)
        elif self.kind == "vn_other":
            self._mid_ktt = 105.5          # TM-3 trung gian trong cùng datum VN-2000 (EPSG:9209)
            self._to_tm = QgsCoordinateTransform(crs, CO.tm3_crs(self._mid_ktt), ctx)
            mid = CO._xf(self._mid_ktt)
            self._ll = lambda x, y, mid=mid: mid(*self._xy(self._to_tm, x, y))
        elif self.kind == "other":
            self._to_wgs = QgsCoordinateTransform(crs, self.wgs, ctx)
            self._ll = lambda x, y: self._xy(self._to_wgs, x, y)

    @staticmethod
    def _xy(t, x, y):
        from qgis.core import QgsPointXY

        p = t.transform(QgsPointXY(x, y))
        return p.x(), p.y()

    def lonlat(self, x: float, y: float) -> tuple[float, float]:
        if self._ll is None:
            raise ValueError("Lớp chưa có hệ tọa độ")
        lon, lat = self._ll(x, y)
        if not (math.isfinite(lon) and math.isfinite(lat)):
            raise ValueError("không đổi được tọa độ")
        return lon, lat

    def vn2000(self, x: float, y: float, lon: float, lat: float, ktt: float) -> tuple[float, float]:
        """(X Bắc, Y Đông) theo kinh tuyến trục ktt."""
        from . import coords as CO

        if self.kind == "vn_tm3" and abs(ktt - self.src_ktt) < 1e-9:
            return y, x
        return CO.wgs_to_vn2000(lat, lon, ktt)


def rep_point(g, geom_kind: str, how: str = "inside"):
    """Điểm lấy tọa độ của một hình (QgsPointXY) hoặc None."""
    if g is None or g.isNull() or g.isEmpty():
        return None
    try:
        if geom_kind == "point":
            if g.isMultipart():
                return g.centroid().asPoint()
            return g.asPoint()
        if how == "surface":
            return g.pointOnSurface().asPoint()
        if how == "centroid":
            return g.centroid().asPoint()
        if geom_kind == "line":
            m = g.interpolate(g.length() / 2.0)
            return (m if m is not None and not m.isEmpty() else g.centroid()).asPoint()
        c = g.centroid()
        return (c if g.intersects(c) else g.pointOnSurface()).asPoint()
    except Exception as e:  # noqa: BLE001 — hình hỏng: lô báo “không tính được”
        _log_note("core.coordupd:rep_point", e)
        return None


def dms(v: float, pos: str, neg: str, sec_dec: int = 2) -> str:
    from .coords import to_dms

    return to_dms(v, pos, neg, sec_dec)
