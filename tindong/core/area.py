"""Một chính sách diện tích cho cả plugin.

 cùng một lô có thể ra hai con số: phẳng (geometry.area()), ellipsoid (QgsDistanceArea) hoặc `$area`
(tùy ellipsoid của project). Trên VN-2000 múi 3° hai cách lệch nhau tới ±0,02 % (10 ha ≈ 20 m²).

- "phang": lớp ở hệ tọa độ chiếu, đơn vị mét, phép chiếu Transverse Mercator (VN-2000 múi 3°/6°, UTM) → tính PHẲNG
  trên chính hệ đó, đúng cách hồ sơ địa chính trong nước tính.
- "ellipsoid": mọi trường hợp khác (hệ kinh vĩ độ, Web Mercator, phép chiếu khác) và mọi đầu ra WGS 84 (EUDR,
  GeoJSON) → tính trên ellipsoid.
Mọi báo cáo in kèm `Calc.text()` để người đọc biết con số được tính bằng cách nào.
"""
from __future__ import annotations

PHANG = "phang"
ELLIPSOID = "ellipsoid"
_TM = ("tmerc", "utm", "etmerc")


def _meters(crs) -> bool:
    """Đơn vị của hệ tọa độ là mét. So theo mã đơn vị ("meters"), không theo tên hiển thị: tên hiển thị đổi theo
    ngôn ngữ của QGIS ("mét", "mètres", "米"…)."""
    from qgis.core import QgsUnitTypes

    try:
        return QgsUnitTypes.encodeUnit(crs.mapUnits()) == "meters"
    except Exception:  # im lặng có chủ ý: hệ tọa độ lạ không hỏi được đơn vị thì coi như không phải mét
        return False


def policy(crs) -> str:
    """'phang' nếu hệ chiếu Transverse Mercator đơn vị mét; còn lại 'ellipsoid' (kể cả khi hệ tọa độ không hợp lệ)."""
    try:
        if crs is None or not crs.isValid() or crs.isGeographic():
            return ELLIPSOID
        acr = (crs.projectionAcronym() or "").lower()
        if not acr:
            proj = (crs.toProj() or "").lower()
            acr = next((a for a in _TM if f"+proj={a}" in proj), "")
        return PHANG if acr in _TM and _meters(crs) else ELLIPSOID
    except Exception:  # im lặng có chủ ý: không xác định được phép chiếu thì dùng cách an toàn (ellipsoid)
        return ELLIPSOID


class Calc:
    """Bộ tính diện tích của một lớp/hệ tọa độ. force: PHANG | ELLIPSOID để ép (đầu ra WGS 84 luôn ELLIPSOID)."""

    def __init__(self, crs, ctx=None, force: str | None = None):
        self.crs = crs
        self.policy = force or policy(crs)
        self._da = None
        if self.policy == ELLIPSOID:
            from qgis.core import QgsDistanceArea, QgsProject

            da = QgsDistanceArea()
            if crs is not None and crs.isValid():
                da.setSourceCrs(crs, ctx or QgsProject.instance().transformContext())
                da.setEllipsoid(crs.ellipsoidAcronym() or "EPSG:7030")
            else:
                da.setEllipsoid("EPSG:7030")
            self._da = da

    def m2(self, g) -> float:
        if g is None or g.isEmpty():
            return 0.0
        return float(g.area()) if self._da is None else float(self._da.measureArea(g))

    def ha(self, g) -> float:
        return self.m2(g) / 10000.0

    measureArea = m2  # thay thế tại chỗ cho QgsDistanceArea.measureArea ở các nơi gọi cũ

    def text(self, lang: str = "vi") -> str:
        return method_text(self.crs, lang, self.policy)


def for_layer(layer, force: str | None = None) -> Calc:
    from qgis.core import QgsProject

    return Calc(layer.crs(), QgsProject.instance().transformContext(), force)


def area_m2(g, crs) -> float:
    return Calc(crs).m2(g)


def area_ha(g, crs) -> float:
    return Calc(crs).m2(g) / 10000.0


def _crs_name(crs) -> str:
    try:
        name = crs.description() or ""
        auth = crs.authid() or ""
        return f"{name} ({auth})" if name and auth else (name or auth or "hệ tọa độ của lớp")
    except Exception:  # im lặng có chủ ý: chỉ là tên hiển thị
        return "hệ tọa độ của lớp"


def method_text(crs, lang: str = "vi", pol: str | None = None) -> str:
    """Một dòng nêu phương pháp tính diện tích, để in vào báo cáo. lang: 'vi' | 'en'."""
    pol = pol or policy(crs)
    name = _crs_name(crs)
    if pol == PHANG:
        if lang == "en":
            return f"Area: planar, computed on the layer's projected CRS {name}."
        return f"Diện tích: tính phẳng trên hệ tọa độ chiếu của lớp, {name}."
    try:
        ell = (crs.ellipsoidAcronym() or "EPSG:7030") if crs is not None and crs.isValid() else "EPSG:7030"
    except Exception:  # im lặng có chủ ý: chỉ là tên hiển thị
        ell = "EPSG:7030"
    ell = "WGS 84" if ell in ("EPSG:7030", "WGS84") else ell
    if lang == "en":
        return f"Area: ellipsoidal ({ell}), computed from the geometry in {name}."
    return f"Diện tích: tính trên ellipsoid {ell} từ hình học ở {name}."


def expr_m2(crs) -> str:
    """Biểu thức QGIS cho m² theo đúng chính sách: phẳng → area($geometry); ellipsoid → $area (theo ellipsoid project)."""
    return "area($geometry)" if policy(crs) == PHANG else "$area"
