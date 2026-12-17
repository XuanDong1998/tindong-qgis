"""Nhận hệ tọa độ VN-2000 của lớp vừa mở và thay bằng hệ có sẵn trong QGIS (mã EPSG) — 4.7.0.

Tệp MapInfo (TAB, MIF), Shapefile có .prj tự viết… thường khai VN-2000 bằng một hệ tùy biến (QGIS hiện “Unknown CRS” /
“USER:…”), nên bạn phải gán tay “VN-2000 / TM-3 zone …”. Bảng dưới là những trường hợp plugin thay tự động:

lý do        hệ của tệp                                                     hệ QGIS             vị trí trên bản đồ
tm3_qd05     TM, k 0,9999, Y +500 km, kinh tuyến trục có mã EPSG, 7 tham số  EPSG:5896–5899,     không đổi
             QĐ 05/2007 (như GDAL đọc từ MapInfo datum 9999)                9205–9218
tm3_sign     như trên nhưng ghi 7 tham số ngược chiều xoay so với cách PROJ  như trên            dời ≈ 0,6 m (đúng hơn)
             hiểu +towgs84
tm3_wgs      như trên nhưng khai datum WGS 84, không tham số (MapInfo datum  như trên            dời ≈ 225 m: hiểu tọa độ
             104 — tọa độ đo VN-2000 mà tệp ghi nhầm datum)                                      là VN-2000 như trích lục
geo_vn       kinh độ, vĩ độ trên ellipsoid WGS 84 + 7 tham số QĐ 05/2007     EPSG:4756           không đổi / ≈ 0,6 m
utm_vn       UTM múi 48 / 49 (k 0,9996) + 7 tham số QĐ 05/2007              EPSG:3405 / 3406    không đổi / ≈ 0,6 m
utm_wgs      UTM múi 48 / 49 trên WGS 84 không mã EPSG                      EPSG:32648 / 32649  không đổi

Không đụng: hệ đã có mã EPSG / ESRI (trừ “USER:” — hệ người dùng tự lưu), hệ TM-3 có kinh tuyến trục không có mã EPSG,
hệ khai tham số chuyển đổi khác QĐ 05/2007, hệ khác hẳn. tm3_wgs bật / tắt riêng trong Cài đặt (dữ liệu thật sự số hóa
theo WGS 84 trên phép chiếu TM-3 thì không được thay)."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .log import note as _log_note

REASONS = {
    "tm3_qd05": "khai VN-2000 (7 tham số QĐ 05/2007) bằng hệ tùy biến",
    "tm3_sign": "khai 7 tham số QĐ 05/2007 ngược chiều xoay (QGIS lệch ≈ 0,6 m)",
    "tm3_wgs": "khai phép chiếu TM-3 trên datum WGS 84 không có tham số chuyển đổi (MapInfo datum 104)",
    "geo_vn": "khai kinh độ, vĩ độ VN-2000 bằng hệ tùy biến",
    "utm_vn": "khai UTM VN-2000 bằng hệ tùy biến",
    "utm_wgs": "khai UTM WGS 84 bằng hệ tùy biến",
    "missing": "chưa có hệ tọa độ — xác định kinh tuyến trục theo vị trí",
}


@dataclass
class Fix:
    reason: str                    # khóa trong REASONS
    crs: object                    # QgsCoordinateReferenceSystem nên dùng
    note: str = ""                 # câu giải thích
    shift_m: float | None = None   # độ dời ước tính tại tâm lớp (m), None = chưa đo


def _p(crs) -> dict:
    from ..core.geomutil import proj_params

    return proj_params(crs)


def _f(p: dict, k: str, default=None):
    try:
        return float(p.get(k, default))
    except (TypeError, ValueError):
        return default


def _epsg(code: int):
    from qgis.core import QgsCoordinateReferenceSystem

    c = QgsCoordinateReferenceSystem(f"EPSG:{code}")
    return c if c.isValid() else None


def fix_for(crs, allow_wgs: bool = True) -> Fix | None:
    """Hệ có sẵn của QGIS tương đương (hoặc theo quy ước VN-2000) với hệ tùy biến này; None nếu không thay."""
    from ..core.geomutil import VN2000_TM3, datum_kind

    try:
        if crs is None or not crs.isValid():
            return None
        aid = (crs.authid() or "").upper()
        if aid and not aid.startswith("USER:"):
            return None
        p = _p(crs)
        if not p:
            return None
        proj = p.get("proj")
        units = p.get("units", "m")
        wgs_ellps = p.get("ellps") == "WGS84" or p.get("datum") == "WGS84"
        if not wgs_ellps:
            return None
        kind, _tw = datum_kind(crs)
        if kind == "other":
            return None
        sign = kind == "qd05_sign"
        if proj == "tmerc" and units == "m":
            k0, x0 = _f(p, "k", 1.0), _f(p, "x_0", 0.0)
            y0, lat0, lon0 = _f(p, "y_0", 0.0), _f(p, "lat_0", 0.0), _f(p, "lon_0")
            if lon0 is None or abs(y0 or 0) > 1e-6 or abs(lat0 or 0) > 1e-9 or abs((x0 or 0) - 500000) > 1e-6:
                return None
            if abs(k0 - 0.9999) < 1e-9:
                code = next((c for c, v in VN2000_TM3.items() if abs(v - lon0) < 1e-6), None)
                if code is None:
                    return None
                tgt = _epsg(code)
                if tgt is None:
                    return None
                if kind == "none":
                    if not allow_wgs:
                        return None
                    return Fix("tm3_wgs", tgt, REASONS["tm3_wgs"])
                return Fix("tm3_sign" if sign else "tm3_qd05", tgt, REASONS["tm3_sign" if sign else "tm3_qd05"])
            if abs(k0 - 0.9996) < 1e-9 and (abs(lon0 - 105.0) < 1e-6 or abs(lon0 - 111.0) < 1e-6):
                z49 = abs(lon0 - 111.0) < 1e-6
                if kind == "none":
                    tgt = _epsg(32649 if z49 else 32648)
                    return Fix("utm_wgs", tgt, REASONS["utm_wgs"]) if tgt is not None else None
                tgt = _epsg(3406 if z49 else 3405)
                return Fix("utm_vn", tgt, REASONS["utm_vn"]) if tgt is not None else None
            return None
        if proj == "utm" and units == "m" and "south" not in p:
            zone = _f(p, "zone")
            if zone not in (48.0, 49.0):
                return None
            if kind == "none":
                tgt = _epsg(32649 if zone == 49.0 else 32648)
                return Fix("utm_wgs", tgt, REASONS["utm_wgs"]) if tgt is not None else None
            tgt = _epsg(3406 if zone == 49.0 else 3405)
            return Fix("utm_vn", tgt, REASONS["utm_vn"]) if tgt is not None else None
        if proj in ("longlat", "latlong") and kind in ("qd05", "qd05_sign"):
            tgt = _epsg(4756)
            return Fix("geo_vn", tgt, REASONS["geo_vn"]) if tgt is not None else None
    except Exception as e:  # noqa: BLE001 — nhận hệ lỗi: không thay gì
        _log_note("core.crs_vn:fix_for", e)
    return None


def shift_at(old_crs, new_crs, x: float, y: float) -> float | None:
    """Độ dời (m) của một điểm (tọa độ của lớp) khi đổi cách hiểu từ old_crs sang new_crs, đo trên WGS 84."""
    try:
        from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCoordinateTransformContext,
                               QgsPointXY)

        wgs = QgsCoordinateReferenceSystem("EPSG:4326")
        ctx = QgsCoordinateTransformContext()
        a = QgsCoordinateTransform(old_crs, wgs, ctx).transform(QgsPointXY(x, y))
        b = QgsCoordinateTransform(new_crs, wgs, ctx).transform(QgsPointXY(x, y))
        dy = (a.y() - b.y()) * 111320.0
        dx = (a.x() - b.x()) * 111320.0 * math.cos(math.radians(a.y()))
        d = math.hypot(dx, dy)
        return d if math.isfinite(d) else None
    except Exception as e:  # noqa: BLE001
        _log_note("core.crs_vn:shift_at", e)
        return None


def missing_fix(layer, project=None) -> Fix | None:
    """Lớp chưa có hệ tọa độ (hoặc “Non-Earth”) mà tọa độ là mét kiểu VN-2000: gán hệ VN-2000 khi xác định chắc chắn
    được kinh tuyến trục (chỉ một tỉnh hợp, hoặc trùng vùng / cùng kinh tuyến với lớp đang mở, hệ của project)."""
    try:
        from . import coords as CO
        from .layer_ident import crs_check

        c = crs_check(layer)
        if c.get("status") != "missing" or c.get("ambiguous"):
            return None
        cands = c.get("candidates") or []
        if not cands or not cands[0][0]:
            return None
        k, prov = cands[0]
        crs = CO.tm3_crs(k)
        if not crs.isValid():
            return None
        why = c.get("why") or ""
        return Fix("missing", crs, f"chưa có hệ tọa độ; tọa độ nằm ở {prov} — kinh tuyến trục {CO.fmt_ktt(k)}"
                                   + (f" ({why})" if why else ""))
    except Exception as e:  # noqa: BLE001
        _log_note("core.crs_vn:missing_fix", e)
        return None


def describe(crs) -> str:
    if crs is None or not crs.isValid():
        return "chưa có hệ tọa độ"
    aid = crs.authid() or "hệ tùy biến"
    return f"{aid} {crs.description()}".strip()
