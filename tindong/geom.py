"""Hình học lô: đưa về EPSG:3857, lấy các vòng ranh."""
from __future__ import annotations

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsGeometry,
    QgsProject,
    QgsWkbTypes,
)

EPSG3857 = QgsCoordinateReferenceSystem("EPSG:3857")

try:  # QGIS ≥ 3.30 (QgsWkbTypes.*Geometry là tên cũ, có thể bị bỏ ở QGIS 4)
    from qgis.core import Qgis

    POLYGON_GEOMETRY = Qgis.GeometryType.Polygon
    LINE_GEOMETRY = Qgis.GeometryType.Line
except AttributeError:  # QGIS 3.28
    POLYGON_GEOMETRY = QgsWkbTypes.GeometryType.PolygonGeometry
    LINE_GEOMETRY = QgsWkbTypes.GeometryType.LineGeometry


def to_3857(layer, geometry: QgsGeometry) -> QgsGeometry:
    g = QgsGeometry(geometry)
    if layer.crs() != EPSG3857:
        g.transform(QgsCoordinateTransform(layer.crs(), EPSG3857, QgsProject.instance()))
    return g


def rings(g: QgsGeometry) -> list[list[tuple[float, float]]]:
    """Mọi vòng (ngoài + lỗ) của vùng; đường thì một dãy; điểm thì rỗng."""
    out = []
    geo = g
    if geo.constGet() is not None and geo.constGet().hasCurvedSegments():
        geo = QgsGeometry(geo.constGet().segmentize())
    if geo.type() == POLYGON_GEOMETRY:
        mp = geo.asMultiPolygon() if geo.isMultipart() else [geo.asPolygon()]
        for poly in mp:
            for ring in poly:
                out.append([(p.x(), p.y()) for p in ring])
    elif geo.type() == LINE_GEOMETRY:
        ml = geo.asMultiPolyline() if geo.isMultipart() else [geo.asPolyline()]
        for line in ml:
            out.append([(p.x(), p.y()) for p in line])
    return out


def feature_label(feature, field: str | None) -> str:
    if field:
        try:
            v = feature[field]
            if v not in (None, "") and str(v) != "NULL":
                return f"{v} (fid {feature.id()})"
        except KeyError:
            pass
    return f"fid {feature.id()}"
