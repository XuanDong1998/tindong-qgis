"""công cụ bản đồ dùng chung: nhấp MỘT điểm trên bản đồ (Esc để thôi). Trả điểm ở hệ tọa độ của bản đồ."""
from __future__ import annotations

from qgis.core import QgsCoordinateTransform, QgsPointXY, QgsProject
from qgis.gui import QgsMapTool
from qgis.PyQt.QtCore import Qt, pyqtSignal
from ..core.log import note as _log_note


class PickPointTool(QgsMapTool):
    picked = pyqtSignal(object)        # QgsPointXY, hệ tọa độ của bản đồ
    cancelled = pyqtSignal()

    def __init__(self, canvas, cursor=Qt.CursorShape.CrossCursor):
        super().__init__(canvas)
        self.setCursor(cursor)

    def canvasReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            self.cancelled.emit()
            return
        self.picked.emit(QgsPointXY(self.toMapCoordinates(e.pos())))

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()


def to_layer(canvas, layer, pt: QgsPointXY) -> QgsPointXY:
    """Điểm ở hệ của bản đồ → hệ của lớp."""
    try:
        src = canvas.mapSettings().destinationCrs()
        if layer is not None and src.isValid() and layer.crs().isValid() and src != layer.crs():
            return QgsCoordinateTransform(src, layer.crs(), QgsProject.instance()).transform(pt)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.pick_point_tool:to_layer", _td_e)
        pass
    return QgsPointXY(pt)
