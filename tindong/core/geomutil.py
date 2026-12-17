"""Hình học và hệ tọa độ cho trích lục: sửa hình, nhận hệ VN-2000 không có mã EPSG, phép chuyển KD/VD tường minh."""
from __future__ import annotations

import math
import re

from qgis.core import (Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry, QgsPointXY,
                       QgsProject)
from ..core.log import note as _log_note

# Các hệ VN-2000 / TM-3 có trong EPSG (mã → kinh tuyến trục, độ)
VN2000_TM3 = {5896: 102.0, 5897: 105.0, 5898: 108.0, 5899: 107.75, 9205: 103.0, 9206: 104.0, 9207: 104.5,
              9208: 104.75, 9209: 105.5, 9210: 105.75, 9211: 106.0, 9212: 106.25, 9213: 106.5, 9214: 107.0,
              9215: 107.25, 9216: 107.5, 9217: 108.25, 9218: 108.5}
VN2000_TOWGS84 = (-191.90441429, -39.30318279, -111.45032835, -0.00928836, 0.01975479, -0.00427372, 0.252906278)
# ↑ 7 tham số QĐ 05/2007/QĐ-BTNMT đúng như công bố: quy ước coordinate frame (EPSG:6960).
# PROJ hiểu +towgs84 theo quy ước position vector (ba góc xoay ngược dấu); GDAL đọc tệp MapInfo (TAB, MIF) đã tự đổi
# dấu ba góc xoay khi chuyển sang +towgs84.
_TOL7 = (0.01, 0.01, 0.01, 1e-5, 1e-5, 1e-5, 0.005)  # m, m, m, giây, giây, giây, ppm – làm tròn khi nhập / lưu tệp


def proj_params(crs: QgsCoordinateReferenceSystem) -> dict:
    s = crs.toProj() if crs.isValid() else ""
    out = {}
    for tok in s.split():
        if tok.startswith("+") and "=" in tok:
            k, v = tok[1:].split("=", 1)
            out[k] = v
        elif tok.startswith("+"):
            out[tok[1:]] = True
    return out


def _f(d: dict, k: str, default=None):
    try:
        return float(d.get(k, default))
    except (TypeError, ValueError):
        return default


def is_vn2000_tm3(crs) -> bool:
    p = proj_params(crs)
    return (p.get("proj") == "tmerc" and abs((_f(p, "k", 0) or 0) - 0.9999) < 1e-9 and
            abs((_f(p, "x_0", 0) or 0) - 500000) < 1e-6 and (p.get("ellps") == "WGS84" or p.get("datum") == "WGS84" or
                                                                "towgs84" in p))


def towgs84_of(crs) -> tuple | None:
    p = proj_params(crs)
    if "towgs84" not in p:
        return None
    try:
        vals = tuple(float(x) for x in str(p["towgs84"]).split(","))
    except ValueError:
        return None
    return vals + (0.0,) * (7 - len(vals)) if len(vals) in (3, 7) else None


def _close7(a, b) -> bool:
    return a is not None and b is not None and all(abs(x - y) <= t for x, y, t in zip(a, b, _TOL7))


def datum_kind(crs) -> tuple[str, tuple | None]:
    """Tham số chuyển datum khai trong hệ tọa độ (đọc theo cách PROJ hiểu +towgs84: position vector).
    'none' – không khai; 'qd05' – đúng QĐ 05/2007 (dạng position vector, như GDAL đọc từ tệp MapInfo);
    'qd05_sign' – ghi y số công bố vào +towgs84 nên PROJ hiểu ngược chiều xoay (QGIS lệch khoảng 0,6 m);
    'other' – tham số khác."""
    tw = towgs84_of(crs)
    if tw is None:
        return "none", None
    cf = (tw[0], tw[1], tw[2], -tw[3], -tw[4], -tw[5], tw[6])
    if _close7(cf, VN2000_TOWGS84):
        return "qd05", tw
    if _close7(tw, VN2000_TOWGS84):
        return "qd05_sign", tw
    return "other", tw


def epsg_candidate(crs):
    """Hệ VN-2000 / TM-3 của EPSG cùng kinh tuyến trục với hệ này (chính nó nếu đã là mã EPSG đó); None nếu không có."""
    if not crs.isValid():
        return None
    aid = crs.authid().upper()
    if aid.startswith("EPSG:"):
        try:
            return crs if int(aid.split(":")[1]) in VN2000_TM3 else None
        except ValueError:
            return None
    if not is_vn2000_tm3(crs):
        return None
    p = proj_params(crs)
    if abs(_f(p, "y_0", 0) or 0) > 1e-6 or abs(_f(p, "lat_0", 0) or 0) > 1e-9:
        return None
    lon0 = _f(p, "lon_0")
    for code, lon in VN2000_TM3.items():
        if lon0 is not None and abs(lon0 - lon) < 1e-6:
            cand = QgsCoordinateReferenceSystem(f"EPSG:{code}")
            if cand.isValid():
                return cand
    return None


def match_epsg(crs: QgsCoordinateReferenceSystem) -> tuple[QgsCoordinateReferenceSystem, str]:
    """Hệ tùy biến (TAB không có mã EPSG) mà tham số khớp một hệ VN-2000 / TM-3 của EPSG → trả hệ EPSG đó.
    Trả (hệ dùng để làm việc, ghi chú). Hệ khai 7 tham số QĐ 05/2007 ngược chiều xoay (PROJ sẽ lệch khoảng 0,6 m)
    hoặc tham số khác thì giữ nguyên hệ của lớp để vùng, điểm trùng khít lô gốc trên bản đồ."""
    if not crs.isValid():
        return crs, "Lớp không có hệ tọa độ"
    if crs.authid():
        return crs, ""
    p = proj_params(crs)
    if p.get("proj") != "tmerc":
        return crs, "Hệ tọa độ tùy biến, không nhận ra (không phải Transverse Mercator)"
    lon0 = _f(p, "lon_0")
    lon_txt = f"{lon0:g}°" if lon0 is not None else "?"
    cand = epsg_candidate(crs)
    if cand is None:
        return crs, (f"Hệ tùy biến Transverse Mercator kinh tuyến trục {lon_txt} – không có mã EPSG VN-2000 / TM-3 "
                     "tương ứng")
    code = cand.authid()
    kind, _tw = datum_kind(crs)
    if kind == "none":
        return cand, f"Hệ tùy biến khớp {code} (VN-2000 / TM-3, kinh tuyến trục {lon_txt}) – dùng {code}"
    if kind == "qd05":
        return cand, (f"Hệ tùy biến khớp {code} (VN-2000 / TM-3, kinh tuyến trục {lon_txt}, 7 tham số QĐ 05/2007) – "
                      f"dùng {code}")
    if kind == "qd05_sign":
        return crs, (f"Hệ tùy biến kinh tuyến trục {lon_txt} ghi 7 tham số QĐ 05/2007 ngược chiều xoay so với cách "
                     "PROJ hiểu +towgs84, nên QGIS chuyển hệ này sang WGS 84 lệch khoảng 0,6 m. Kinh độ, vĩ độ "
                     "trong trích lục vẫn tính đúng QĐ 05/2007; giữ nguyên hệ của lớp để vùng trùng khít lô gốc")
    return crs, (f"Hệ tùy biến kinh tuyến trục {lon_txt} dùng tham số chuyển đổi khác QĐ 05/2007 – giữ nguyên hệ và "
                 "tham số của lớp")


def central_meridian(crs) -> float | None:
    return _f(proj_params(crs), "lon_0")


def _tm_part(crs) -> str:
    p = proj_params(crs)
    return (f"+lat_0={_f(p, 'lat_0', 0):g} +lon_0={_f(p, 'lon_0', 0):g} +k={_f(p, 'k', 1):g} "
            f"+x_0={_f(p, 'x_0', 0):g} +y_0={_f(p, 'y_0', 0):g}")


def vn2000_pipeline(crs) -> str | None:
    """Pipeline PROJ tường minh VN-2000 (TM) → WGS 84 kinh/vĩ độ. Hệ không khai tham số hoặc khai QĐ 05/2007 (đúng
    hay ngược chiều xoay): 7 tham số QĐ 05/2007, coordinate frame. Hệ khai tham số khác: đúng tham số của lớp, theo
    quy ước position vector như PROJ hiểu +towgs84 (trùng phép chuyển của QGIS)."""
    if not is_vn2000_tm3(crs):
        return None
    kind, tw = datum_kind(crs)
    if kind == "other":
        vals, convention = tw, "position_vector"
    else:
        vals, convention = VN2000_TOWGS84, "coordinate_frame"
    x, y, z, rx, ry, rz, s = vals
    return ("+proj=pipeline +step +inv +proj=tmerc " + _tm_part(crs) + " +ellps=WGS84 "
            "+step +proj=push +v_3 +step +proj=cart +ellps=WGS84 "
            f"+step +proj=helmert +x={x!r} +y={y!r} +z={z!r} +rx={rx!r} +ry={ry!r} +rz={rz!r} +s={s!r} "
            f"+convention={convention} "
            "+step +inv +proj=cart +ellps=WGS84 +step +proj=pop +v_3 +step +proj=unitconvert +xy_in=rad +xy_out=deg")


def _reference_crs(crs):
    """Hệ dùng làm chuẩn tự kiểm pipeline: mã EPSG VN-2000 / TM-3 tương ứng (PROJ chọn phép EPSG:6960), không có mã thì
    cùng phép chiếu + 7 tham số QĐ 05/2007 dạng position vector; hệ khai tham số khác: chính hệ của lớp."""
    kind, _tw = datum_kind(crs)
    if kind == "other":
        return crs
    cand = epsg_candidate(crs)
    if cand is not None:
        return cand
    x, y, z, rx, ry, rz, s = VN2000_TOWGS84
    pv = ",".join(repr(v) for v in (x, y, z, -rx, -ry, -rz, s))
    ref = QgsCoordinateReferenceSystem.fromProj("+proj=tmerc " + _tm_part(crs) + f" +ellps=WGS84 +towgs84={pv} "
                                                "+units=m +no_defs")
    return ref if ref.isValid() else crs


def _dist_m(a, b) -> float:
    dy = (a.y() - b.y()) * 111320.0
    dx = (a.x() - b.x()) * 111320.0 * math.cos(math.radians(a.y()))
    return math.hypot(dx, dy)


class LonLat:
    """Chuyển tọa độ phẳng → kinh độ, vĩ độ WGS 84. Hệ VN-2000 / TM-3: pipeline tường minh (7 tham số QĐ 05/2007,
    coordinate frame); hệ khác: phép mặc định của QGIS.
    check(): pipeline so với phép EPSG của PROJ trên hệ chuẩn (tự kiểm pipeline – lệch là lỗi của plugin);
    check_default(): pipeline so với phép QGIS đang dùng cho hệ của lớp (lệch = hệ của lớp / dự án khai khác QĐ 05)."""

    def __init__(self, crs: QgsCoordinateReferenceSystem, project=None):
        from qgis.core import QgsCoordinateTransformContext

        self.crs = crs
        self.wgs = QgsCoordinateReferenceSystem("EPSG:4326")
        ctx = (project or QgsProject.instance()).transformContext()
        self.default = QgsCoordinateTransform(crs, self.wgs, ctx)
        self.kind, _tw = datum_kind(crs)
        self.pipeline = vn2000_pipeline(crs)
        self.reference = None
        self.xf = self.default
        self.note = "phép chuyển mặc định của QGIS"
        if self.pipeline:
            t = QgsCoordinateTransform(crs, self.wgs, ctx)
            try:
                t.setCoordinateOperation(self.pipeline)
                t.setAllowFallbackTransforms(False)
                t.transform(QgsPointXY(500000.0, 1500000.0))
                self.xf = t
                self.note = ("pipeline VN-2000 → WGS 84, 7 tham số QĐ 05/2007 (coordinate frame)"
                             if self.kind != "other" else
                             "pipeline theo tham số towgs84 của hệ tọa độ lớp (position vector)")
                self.reference = QgsCoordinateTransform(_reference_crs(crs), self.wgs, QgsCoordinateTransformContext())
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.geomutil:LonLat.__init__", _td_e)
                self.pipeline = None

    def __call__(self, x: float, y: float) -> tuple[float, float]:
        p = self.xf.transform(QgsPointXY(x, y))
        return p.x(), p.y()

    def check(self, x: float, y: float) -> float | None:
        """Độ lệch (m) giữa pipeline và phép EPSG của PROJ trên hệ chuẩn; None nếu không có pipeline."""
        if not self.pipeline or self.reference is None:
            return None
        return _dist_m(self.xf.transform(QgsPointXY(x, y)), self.reference.transform(QgsPointXY(x, y)))

    def check_default(self, x: float, y: float) -> float | None:
        """Độ lệch (m) giữa pipeline và phép QGIS đang dùng cho hệ của lớp (trong dự án này)."""
        if not self.pipeline:
            return None
        try:
            return _dist_m(self.xf.transform(QgsPointXY(x, y)), self.default.transform(QgsPointXY(x, y)))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.geomutil:LonLat.check_default", _td_e)
            return None


def make_valid(g: QgsGeometry) -> QgsGeometry:
    if g is None or g.isNull():
        return g
    if g.isGeosValid():
        return g
    try:
        meth = getattr(Qgis, "MakeValidMethod", None)
        if meth is not None:
            v = g.makeValid(meth.Structure, False)
        else:
            v = g.makeValid()
    except TypeError:
        v = g.makeValid()
    if v is None or v.isNull():
        return g
    if v.type() != g.type():  # makeValid có thể ra GeometryCollection: chỉ giữ phần đa giác
        parts = [QgsGeometry(p.clone()) for p in v.constParts()] if hasattr(v, "constParts") else []
        polys = [p for p in parts if p.type() == g.type()]
        if polys:
            v = QgsGeometry.unaryUnion(polys)
    return v


def natural_key(s) -> tuple:
    s = "" if s is None else str(s)
    return tuple((0, int(t), "") if t.isdigit() else (1, 0, t.lower()) for t in re.findall(r"\d+|\D+", s))
