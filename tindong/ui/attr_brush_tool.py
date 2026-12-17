"""Công cụ nhấp chọn một đối tượng của lớp trên bản đồ — dùng cho Chổi thuộc tính (lô nguồn, lô đích), Thay hình
lô, Chia lô. Nhấp trái: phát picked(fid, điểm trong hệ của lớp); nhấp phải / Esc: phát cancelled()."""
from __future__ import annotations

from qgis.core import QgsCoordinateTransform, QgsFeatureRequest, QgsGeometry, QgsPointXY, QgsProject, QgsRectangle
from qgis.gui import QgsMapTool
from qgis.PyQt.QtCore import Qt, pyqtSignal

from ..core.log import note as _log_note


def feature_at(layer, canvas, map_point: QgsPointXY, tol_px: int = 5):
    """Đối tượng của lớp tại điểm (hệ tọa độ bản đồ): vùng chứa điểm trước, không có thì đối tượng gần nhất trong tol_px."""
    try:
        to_layer = QgsCoordinateTransform(canvas.mapSettings().destinationCrs(), layer.crs(), QgsProject.instance())
        p = to_layer.transform(map_point)
        tol = canvas.mapUnitsPerPixel() * tol_px
        q = to_layer.transform(QgsPointXY(map_point.x() + tol, map_point.y()))
        r = max(abs(q.x() - p.x()), abs(q.y() - p.y()), 1e-9)
    except Exception as e:  # noqa: BLE001
        _log_note("ui.attr_brush_tool:feature_at", e)
        return None, None
    rect = QgsRectangle(p.x() - r, p.y() - r, p.x() + r, p.y() + r)
    pg = QgsGeometry.fromPointXY(p)
    best, best_d = None, None
    for ft in layer.getFeatures(QgsFeatureRequest().setFilterRect(rect)):
        g = ft.geometry()
        if g is None or g.isEmpty():
            continue
        d = 0.0 if g.contains(pg) else g.distance(pg)
        if d <= r and (best_d is None or d < best_d):
            best, best_d = ft, d
            if d == 0.0:
                break
    return best, p


class PickFeatureTool(QgsMapTool):
    picked = pyqtSignal(object, object)       # QgsFeature, QgsPointXY (hệ của lớp)
    cancelled = pyqtSignal()

    def __init__(self, canvas, layer_getter, cursor=Qt.CursorShape.CrossCursor):
        super().__init__(canvas)
        self._layer = layer_getter
        self.setCursor(cursor)

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()
            return
        lyr = self._layer()
        if lyr is None:
            return
        ft, p = feature_at(lyr, self.canvas(), self.toMapCoordinates(e.pos()))
        if ft is not None:
            self.picked.emit(ft, p)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
