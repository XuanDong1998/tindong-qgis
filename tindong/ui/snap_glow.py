"""Tô sáng chỗ bắt điểm: khi đang vẽ / sửa và con trỏ bắt vào một CẠNH, đoạn cạnh đó sáng lên (quầng rộng mờ + lõi
đậm) và cả đường viền của đối tượng đó hiện mảnh cùng màu — biết ngay đang bắt theo đường nào, của lô nào; khi bắt
vào ĐỈNH (đỉnh, điểm giữa cạnh, đầu mút, tâm) đỉnh nổi một vòng sáng lớn. Màu tự động khác màu của lớp được bắt
(hoặc màu chọn tay). Chỉ dùng phần tử vẽ tạm trên khung bản đồ (QgsRubberBand) — không đụng dữ liệu, không lưu gì.

Dùng chung kết quả bắt điểm với gợi ý cạnh con trỏ (ui/snap_ui.SnapTip): không tính bắt điểm thêm lần nào."""
from __future__ import annotations

from qgis.PyQt.QtGui import QColor

from .. import settings as S
from ..compat import ival
from ..core import contrast as CT
from ..core.log import note as _log_note

# QgsPointLocator.Type: Vertex 1, Edge 2, Area 4, Centroid 8, MiddleOfSegment 16, LineEndpoint 32
T_VERTEX, T_EDGE, T_AREA, T_CENTROID, T_MIDDLE, T_END = 1, 2, 4, 8, 16, 32
POINTLIKE = T_VERTEX | T_CENTROID | T_MIDDLE | T_END


def _geom_type(name: str):
    from qgis.core import Qgis, QgsWkbTypes

    try:
        return getattr(Qgis.GeometryType, name)
    except AttributeError:
        return getattr(QgsWkbTypes, name + "Geometry")


class SnapGlow:
    def __init__(self, canvas):
        self.canvas = canvas
        self.bands: dict = {}
        self._feat_key = None
        self._colors: dict = {}          # mã lớp → màu tô sáng tự động
        self.visible = False

    # ------------------------------------------------------------------------------------------ màu
    def color_for(self, layer) -> QColor:
        v = str(S.opt("snap_glow_color") or "auto")
        if v != "auto":
            c = QColor(v)
            if c.isValid():
                return c
        lid = layer.id() if layer is not None else ""
        if lid not in self._colors:
            try:
                cols = CT.layer_colors(layer) if layer is not None else []
                bg = []
                try:
                    b = self.canvas.canvasColor()
                    bg = [((b.red(), b.green(), b.blue()), 1.0)]
                except Exception as e:  # noqa: BLE001
                    _log_note("ui.snap_glow:bg", e)
                self._colors[lid] = CT.pick(cols, bg, candidates=("#FF00FF", "#00E5FF", "#FFEA00", "#FF1744",
                                                                    "#76FF03", "#FF9100"))
            except Exception as e:  # noqa: BLE001
                _log_note("ui.snap_glow:color_for", e)
                self._colors[lid] = "#FF00FF"
        return QColor(self._colors[lid])

    def forget_colors(self) -> None:
        self._colors.clear()

    # ------------------------------------------------------------------------------------------ phần tử vẽ
    def _band(self, key: str, kind: str):
        from qgis.gui import QgsRubberBand

        rb = self.bands.get(key)
        if rb is None:
            rb = QgsRubberBand(self.canvas, _geom_type(kind))
            rb.setZValue({"feat": 40, "seg_halo": 41, "seg_glow": 42, "seg": 43, "vtx_halo": 44, "vtx_glow": 45,
                          "vtx": 46}.get(key, 40))
            self.bands[key] = rb
        return rb

    def hide(self) -> None:
        for key in list(self.bands):
            self._band_off(key)
        self._feat_key = None
        self.visible = False

    def clear(self) -> None:
        """Gỡ hẳn các phần tử vẽ khỏi khung bản đồ (tắt tính năng / gỡ plugin)."""
        for rb in self.bands.values():
            try:
                self.canvas.scene().removeItem(rb)
            except (RuntimeError, AttributeError):
                continue
        self.bands = {}
        self._feat_key = None
        self.visible = False

    def show_match(self, m) -> None:
        """Vẽ theo kết quả bắt điểm (QgsPointLocator.Match); m None / không hợp lệ → ẩn."""
        try:
            if m is None or not m.isValid():
                self.hide()
                return
            lyr = m.layer()
            typ = ival(m.type())
            col = self.color_for(lyr)
            self._draw_feature(lyr, m.featureId(), col)
            if typ & T_EDGE:
                self._draw_edge(m, col)
            else:
                for k in ("seg_halo", "seg_glow", "seg"):
                    self._band_off(k)
            if typ & POINTLIKE:
                self._draw_vertex(m.point(), col)
            else:
                for k in ("vtx_halo", "vtx_glow", "vtx"):
                    self._band_off(k)
            self.visible = True
        except Exception as e:  # noqa: BLE001 — tô sáng không bao giờ được làm hỏng việc vẽ / sửa
            _log_note("ui.snap_glow:show_match", e)
            self.hide()

    def _band_off(self, key: str) -> None:
        rb = self.bands.get(key)
        if rb is not None:
            try:
                rb.hide()
            except RuntimeError:
                self.bands.pop(key, None)

    def _draw_feature(self, lyr, fid, col: QColor) -> None:
        """Viền mảnh của cả đối tượng đang được bắt (đường / ranh lô)."""
        if lyr is None or fid is None or int(fid) < 0:
            self._band_off("feat")
            return
        key = (lyr.id(), int(fid), col.name())
        rb = self._band("feat", "Line")
        if key == self._feat_key:
            rb.show()
            return
        from qgis.core import QgsFeatureRequest, QgsGeometry

        f = next(lyr.getFeatures(QgsFeatureRequest().setFilterFid(int(fid)).setNoAttributes()), None)
        g = f.geometry() if f is not None else None
        if g is None or g.isEmpty():
            self._band_off("feat")
            return
        if ival(g.type()) == 2:                                   # vùng → đường ranh
            try:
                g = QgsGeometry(g.constGet().boundary())
            except Exception as e:  # noqa: BLE001
                _log_note("ui.snap_glow:boundary", e)
        c = QColor(col)
        c.setAlpha(210)
        rb.setColor(c)
        rb.setWidth(3)
        rb.setToGeometry(g, lyr)
        rb.show()
        self._feat_key = key

    def _draw_edge(self, m, col: QColor) -> None:
        from qgis.core import QgsGeometry, QgsPointXY

        try:
            p1, p2 = m.edgePoints()
        except Exception as e:  # noqa: BLE001
            _log_note("ui.snap_glow:edgePoints", e)
            return
        seg = QgsGeometry.fromPolylineXY([QgsPointXY(p1), QgsPointXY(p2)])
        # ánh sáng: ba lớp đậm dần vào lõi; lõi có viền sáng mảnh để nổi trên mọi nền
        for key, width, alpha in (("seg_halo", 22, 50), ("seg_glow", 12, 115), ("seg", 4, 255)):
            c = QColor(col)
            c.setAlpha(alpha)
            rb = self._band(key, "Line")
            rb.setColor(c)
            rb.setWidth(width)
            if key == "seg":
                rb.setSecondaryStrokeColor(QColor(255, 255, 255, 230))
            rb.setToGeometry(seg)
            rb.show()

    def _draw_vertex(self, pt, col: QColor) -> None:
        from qgis.core import QgsGeometry, QgsPointXY
        from qgis.gui import QgsRubberBand

        g = QgsGeometry.fromPointXY(QgsPointXY(pt))
        for key, size, width, alpha in (("vtx_halo", 34, 9, 60), ("vtx_glow", 22, 6, 130), ("vtx", 11, 4, 255)):
            c = QColor(col)
            c.setAlpha(alpha)
            rb = self._band(key, "Point")
            rb.setIcon(QgsRubberBand.IconType.ICON_CIRCLE)
            rb.setIconSize(size)
            rb.setWidth(width)
            rb.setColor(c)
            if key == "vtx":
                rb.setSecondaryStrokeColor(QColor(255, 255, 255, 230))
            rb.setToGeometry(g)
            rb.show()
