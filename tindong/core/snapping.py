"""Bắt điểm: mẫu cấu hình theo việc, chẩn đoán “vì sao không bắt được điểm”, tìm lớp trùng.

QGIS không cho plugin thay thuật toán chọn điểm bên trong; mô-đun này chỉ đặt cấu hình bắt điểm của PROJECT
(QgsSnappingConfig, sửa topo, tránh chồng lấn) cho đúng việc bạn đang làm, và kiểm tra cấu hình đang có.
Kiến thức tham khảo: QGIS User Manual §12.3 (dung sai 10–12 px tùy màn hình, phím S, chỉ bắt đối tượng đang hiện,
giới hạn tỷ lệ, tự bắt chính nó, sửa topo thêm đỉnh khi bắt vào cạnh); ArcGIS Pro “Use snapping” (gợi ý cạnh con trỏ,
bật / tắt theo từng lớp).
"""
from __future__ import annotations

from dataclasses import dataclass
from ..compat import ival
from .log import note as _log_note

PRESETS = {
    "lo_sat_lo": ("Vẽ lô sát lô bên", "Bắt đỉnh + cạnh của lớp đang sửa và lớp lô cùng cấu trúc; tự bắt chính nó; sửa "
                                      "topo; tránh chồng lấn trên lớp đang sửa"),
    "sua_ranh_chung": ("Sửa ranh chung (kéo cả lô bên)", "Bắt đỉnh; sửa topo bật — kéo một đỉnh chung thì lô bên đi "
                                                       "theo"),
    "sua_mot_lo": ("Sửa một lô (không kéo lô bên)", "Bắt đỉnh + cạnh; sửa topo tắt"),
    "bat_dinh": ("Bắt đỉnh thửa, trích lục", "Chỉ bắt đỉnh, dung sai nhỏ 8 px, chỉ lớp đang chọn"),
    "ve_theo_anh": ("Vẽ theo ảnh (tắt bắt điểm)", "Tắt bắt điểm để đặt điểm tự do theo ảnh nền"),
}
BASE_PX = 12


@dataclass
class Finding:
    code: str
    level: str          # 'loi' | 'canh_bao' | 'thong_tin'
    text: str
    fix: str = ""       # khóa việc sửa (apply_fix)
    fix_label: str = ""


def tol_px(dpi: float | None = None, base: int = BASE_PX) -> int:
    """Dung sai theo độ phân giải màn hình: 12 px ở 96 dpi."""
    d = float(dpi or 96.0)
    return max(4, int(round(base * d / 96.0)))


def _qgis():
    from qgis.core import Qgis, QgsProject, QgsSnappingConfig, QgsTolerance

    return Qgis, QgsProject, QgsSnappingConfig, QgsTolerance


def _flags(vertex=True, segment=False, middle=False, endpoint=False):
    Qgis, _P, _S, _T = _qgis()
    f = Qgis.SnappingTypes()      # cờ (flags) — NoSnap | Vertex trả về int, hàm dựng IndividualLayerSettings không nhận
    if vertex:
        f |= Qgis.SnappingType.Vertex
    if segment:
        f |= Qgis.SnappingType.Segment
    if middle:
        f |= Qgis.SnappingType.MiddleOfSegment
    if endpoint:
        f |= Qgis.SnappingType.LineEndpoint
    return f


def same_structure(a, b) -> bool:
    from .fingerprint import fingerprint

    try:
        return fingerprint(a.fields().names()) == fingerprint(b.fields().names())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.snapping:same_structure", _td_e)
        return False


def visible_vector_layers(project=None) -> list:
    _Q, QgsProject, _S, _T = _qgis()
    from qgis.core import QgsVectorLayer

    p = project or QgsProject.instance()
    root = p.layerTreeRoot()
    out = []
    for lyr in p.mapLayers().values():
        if isinstance(lyr, QgsVectorLayer) and lyr.isSpatial():
            node = root.findLayer(lyr.id())
            if node is not None and node.isVisible():
                out.append(lyr)
    return out


def duplicates(layers: list) -> list:
    """[(lớp, lớp trùng)]: cùng nguồn tệp, hoặc cùng số đối tượng + khung + cấu trúc (bản sao như BAP và BAP(Chieu))."""
    out = []
    for i, a in enumerate(layers):
        for b in layers[i + 1:]:
            try:
                if a.source() == b.source():
                    out.append((a, b))
                    continue
                if a.crs() == b.crs() and a.extent().toString(3) == b.extent().toString(3) and same_structure(a, b) \
                        and a.featureCount() == b.featureCount() and a.featureCount() > 0:
                    out.append((a, b))
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.snapping:duplicates", _td_e)
                continue
    return out


def apply_preset(key: str, layer=None, project=None, dpi: float | None = None) -> dict:
    """Đặt cấu hình bắt điểm của project theo mẫu. layer: lớp đang sửa / đang chọn. Trả tóm tắt đã đặt."""
    Qgis, QgsProject, QgsSnappingConfig, QgsTolerance = _qgis()
    p = project or QgsProject.instance()
    cfg = p.snappingConfig()
    if key == "ve_theo_anh":
        cfg.setEnabled(False)
        p.setSnappingConfig(cfg)
        return {"enabled": False, "layers": []}
    tol = tol_px(dpi, 8 if key == "bat_dinh" else BASE_PX)
    vertex_seg = key in ("lo_sat_lo", "sua_mot_lo")
    flags = _flags(True, vertex_seg)
    targets = []
    if layer is not None:
        targets.append(layer)
    if key in ("lo_sat_lo", "sua_ranh_chung", "sua_mot_lo") and layer is not None:
        for other in visible_vector_layers(p):
            if other.id() != layer.id() and same_structure(other, layer) and \
                    other.geometryType() == layer.geometryType():
                targets.append(other)
        # bỏ bản sao trùng của lớp đang sửa (bắt nhầm sang lớp kia)
        dup_ids = {b.id() for a, b in duplicates(targets) if a.id() == layer.id()} | \
                  {a.id() for a, b in duplicates(targets) if b.id() == layer.id()}
        targets = [t for t in targets if t.id() not in dup_ids or t.id() == layer.id()]
    cfg.setEnabled(True)
    cfg.setMode(Qgis.SnappingMode.AdvancedConfiguration)
    tgt_ids = {t.id() for t in targets}
    from qgis.core import QgsVectorLayer

    for lyr in p.mapLayers().values():
        if not isinstance(lyr, QgsVectorLayer) or not lyr.isSpatial():
            continue
        s = QgsSnappingConfig.IndividualLayerSettings(lyr.id() in tgt_ids, flags, float(tol), QgsTolerance.UnitType.Pixels,
                                                      0.0, 0.0)
        cfg.setIndividualLayerSettings(lyr, s)
    cfg.setTypeFlag(flags)
    cfg.setTolerance(float(tol))
    cfg.setUnits(QgsTolerance.UnitType.Pixels)
    cfg.setIntersectionSnapping(key == "lo_sat_lo")
    cfg.setSelfSnapping(key in ("lo_sat_lo", "sua_mot_lo"))
    cfg.setScaleDependencyMode(QgsSnappingConfig.ScaleDependencyMode.Disabled)
    p.setSnappingConfig(cfg)
    p.setTopologicalEditing(key in ("lo_sat_lo", "sua_ranh_chung"))
    try:
        if key == "lo_sat_lo":
            p.setAvoidIntersectionsMode(Qgis.AvoidIntersectionsMode.AvoidIntersectionsCurrentLayer)
        elif key in ("sua_mot_lo", "bat_dinh"):
            p.setAvoidIntersectionsMode(Qgis.AvoidIntersectionsMode.AllowIntersections)
    except AttributeError:
        pass
    return {"enabled": True, "layers": [t.name() for t in targets], "tolerance": tol,
            "segment": vertex_seg, "topo": key in ("lo_sat_lo", "sua_ranh_chung")}


def only_layer(layer, project=None, dpi: float | None = None, segment: bool = True) -> None:
    """Chỉ bắt vào một lớp (chuột phải lớp ▸ Forest and Parcel Toolkit ▸ Chỉ bắt vào lớp này)."""
    Qgis, QgsProject, QgsSnappingConfig, QgsTolerance = _qgis()
    p = project or QgsProject.instance()
    cfg = p.snappingConfig()
    cfg.setEnabled(True)
    cfg.setMode(Qgis.SnappingMode.AdvancedConfiguration)
    flags = _flags(True, segment)
    tol = tol_px(dpi)
    from qgis.core import QgsVectorLayer

    for lyr in p.mapLayers().values():
        if isinstance(lyr, QgsVectorLayer) and lyr.isSpatial():
            cfg.setIndividualLayerSettings(lyr, QgsSnappingConfig.IndividualLayerSettings(
                lyr.id() == layer.id(), flags, float(tol), QgsTolerance.UnitType.Pixels, 0.0, 0.0))
    p.setSnappingConfig(cfg)


def set_tolerance(px: int, project=None) -> None:
    Qgis, QgsProject, QgsSnappingConfig, QgsTolerance = _qgis()
    p = project or QgsProject.instance()
    cfg = p.snappingConfig()
    cfg.setTolerance(float(px))
    cfg.setUnits(QgsTolerance.UnitType.Pixels)
    from qgis.core import QgsVectorLayer

    for lyr in p.mapLayers().values():
        if isinstance(lyr, QgsVectorLayer) and lyr.isSpatial():
            s = cfg.individualLayerSettings(lyr)
            if s.valid():
                s.setTolerance(float(px))
                s.setUnits(QgsTolerance.UnitType.Pixels)
                cfg.setIndividualLayerSettings(lyr, s)
    p.setSnappingConfig(cfg)


def _px_of(tol: float, units, scale: float, layer_crs_units_per_m: float = 1.0, dpi: float = 96.0) -> float | None:
    """Dung sai quy ra điểm ảnh ở tỷ lệ đang xem (đơn vị bản đồ / mét → px)."""
    _Q, _P, _S, QgsTolerance = _qgis()
    if int(units) == int(QgsTolerance.UnitType.Pixels):
        return float(tol)
    if scale <= 0:
        return None
    m_per_px = scale * 0.0254 / dpi
    meters = tol / max(layer_crs_units_per_m, 1e-12)
    return meters / m_per_px


def diagnose(layer=None, canvas=None, project=None, dpi: float | None = None) -> list:
    """Kiểm 10+ nguyên nhân hay làm bắt điểm không được / sai. layer: lớp đang sửa (hoặc đang chọn)."""
    Qgis, QgsProject, QgsSnappingConfig, QgsTolerance = _qgis()
    from qgis.core import QgsVectorLayer

    p = project or QgsProject.instance()
    cfg = p.snappingConfig()
    out: list = []
    dpi = float(dpi or 96.0)
    scale = canvas.scale() if canvas is not None else 0.0
    editing = [lyr for lyr in p.mapLayers().values() if isinstance(lyr, QgsVectorLayer) and lyr.isEditable()]
    if layer is None and editing:
        layer = editing[0]
    if not editing:
        out.append(Finding("D13", "thong_tin", "Chưa có lớp nào ở chế độ sửa: bắt điểm chỉ dùng khi vẽ / sửa hoặc khi đo."))
    if not cfg.enabled():
        out.append(Finding("D01", "loi", "Bắt điểm đang TẮT (nút nam châm trên thanh Snapping; phím tắt S).", "enable",
                           "Bật theo mẫu “Vẽ lô sát lô bên”"))
    mode = cfg.mode()
    if cfg.enabled() and ival(mode) == ival(Qgis.SnappingMode.AdvancedConfiguration):
        enabled_layers = []
        for lyr in p.mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and lyr.isSpatial():
                s = cfg.individualLayerSettings(lyr)
                if s.valid() and s.enabled():
                    enabled_layers.append(lyr)
        if not enabled_layers:
            out.append(Finding("D02", "loi", "Đang ở Cấu hình nâng cao (Advanced Configuration) nhưng CHƯA TÍCH lớp nào "
                                             "trong bảng bắt điểm — nên không bắt được gì.", "enable",
                               "Tích lớp đang sửa và lớp lô cùng loại"))
        elif layer is not None and layer not in enabled_layers:
            out.append(Finding("D02", "loi", f"Lớp “{layer.name()}” chưa được tích trong bảng bắt điểm (Cấu hình nâng "
                                             "cao).", "enable_layer", "Tích lớp này"))
        dups = duplicates(enabled_layers)
        for a, b in dups[:3]:
            out.append(Finding("D10", "canh_bao", f"Hai lớp trùng nhau cùng được bắt: “{a.name()}” và “{b.name()}” — "
                                                  "điểm có thể bắt sang lớp kia, sửa topo đụng cả hai.", "dedupe",
                               "Chỉ bắt lớp đang sửa"))
        if layer is not None:
            s = cfg.individualLayerSettings(layer)
            if s.valid():
                tflag = s.typeFlag()
                if not (tflag & Qgis.SnappingType.Segment):
                    out.append(Finding("D07", "thong_tin", "Chỉ bắt vào ĐỈNH: muốn đặt điểm lên cạnh lô bên (chèn đỉnh "
                                                           "chung) thì bật thêm Cạnh (Segment).", "segment",
                                       "Bật bắt cạnh"))
                px = _px_of(s.tolerance(), s.units(), scale, _units_per_m(layer), dpi)
                if px is not None and px < 4:
                    out.append(Finding("D06", "canh_bao", f"Dung sai quá nhỏ ở tỷ lệ đang xem (≈ {px:.1f} điểm ảnh): "
                                                          "phải rê rất sát mới bắt.", "tol12", "Đặt 12 điểm ảnh"))
                elif px is not None and px > 30:
                    out.append(Finding("D06", "canh_bao", f"Dung sai quá lớn (≈ {px:.0f} điểm ảnh): hay bắt nhầm vào "
                                                          "điểm ở xa.", "tol12", "Đặt 12 điểm ảnh"))
                if s.minimumScale() > 0 or s.maximumScale() > 0:
                    if scale and ((s.minimumScale() > 0 and scale > s.minimumScale()) or
                                  (s.maximumScale() > 0 and scale < s.maximumScale())):
                        out.append(Finding("D05", "loi", "Lớp chỉ bắt điểm trong một khoảng tỷ lệ — tỷ lệ đang xem nằm "
                                                         "ngoài khoảng đó.", "noscale", "Bỏ giới hạn tỷ lệ"))
    elif cfg.enabled() and ival(mode) == ival(Qgis.SnappingMode.ActiveLayer) and layer is not None:
        out.append(Finding("D03", "thong_tin", "Chế độ Lớp hiện hành: chỉ bắt vào lớp đang chọn trong bảng Lớp — chọn "
                                               "lớp khác là đổi chỗ bắt.", "", ""))
    elif cfg.enabled() and ival(mode) == ival(Qgis.SnappingMode.AllLayers):
        n = len(visible_vector_layers(p))
        if n > 3:
            out.append(Finding("D03", "canh_bao", f"Chế độ Mọi lớp: bắt vào cả {n} lớp đang hiện — dễ bắt nhầm, chậm.",
                               "enable", "Chỉ bắt lớp lô cùng loại"))
    if cfg.enabled() and int(cfg.scaleDependencyMode()) == int(QgsSnappingConfig.ScaleDependencyMode.Global):
        if scale and ((cfg.minimumScale() > 0 and scale > cfg.minimumScale()) or
                      (cfg.maximumScale() > 0 and scale < cfg.maximumScale())):
            out.append(Finding("D05", "loi", "Bắt điểm bị giới hạn tỷ lệ toàn cục — tỷ lệ đang xem nằm ngoài.",
                               "noscale", "Bỏ giới hạn tỷ lệ"))
    if layer is not None:
        root = p.layerTreeRoot()
        node = root.findLayer(layer.id())
        if node is not None and not node.isVisible():
            out.append(Finding("D04", "loi", f"Lớp “{layer.name()}” đang ẩn: QGIS chỉ bắt vào đối tượng đang hiện.",
                               "show", "Hiện lớp"))
        if scale and layer.hasScaleBasedVisibility() and not layer.isInScaleRange(scale):
            out.append(Finding("D04", "loi", f"Lớp “{layer.name()}” không hiện ở tỷ lệ này (giới hạn hiển thị theo tỷ "
                                             "lệ) nên không bắt được.", "", ""))
        try:
            if layer.crs() != p.crs():
                out.append(Finding("D09", "thong_tin", f"Lớp khác hệ tọa độ với project ({layer.crs().authid()} / "
                                                       f"{p.crs().authid()}): vẫn bắt được, nhưng chậm hơn và điểm "
                                                       "mới ghi theo hệ của lớp.", "", ""))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.snapping:diagnose", _td_e)
        try:
            if layer.featureCount() > 50000:
                out.append(Finding("D08", "thong_tin", f"Lớp lớn ({layer.featureCount():,} đối tượng): lần đầu QGIS dựng "
                                                       "chỉ mục bắt điểm mất vài giây — đợi thanh tiến độ ở góc dưới."
                                   .replace(",", "."), "", ""))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.snapping:diagnose", _td_e)
    if cfg.enabled() and not cfg.selfSnapping():
        out.append(Finding("D11", "thong_tin", "Tự bắt chính nó đang tắt: khi vẽ không bắt được vào đỉnh vừa đặt của "
                                               "chính lô đó.", "self", "Bật tự bắt chính nó"))
    if p.topologicalEditing():
        out.append(Finding("D12", "thong_tin", "Sửa topo đang BẬT: kéo đỉnh chung thì lô bên đi theo; bắt vào cạnh thì lô "
                                               "bên được chèn thêm đỉnh.", "notopo", "Tắt sửa topo"))
    if not out:
        out.append(Finding("OK", "thong_tin", "Cấu hình bắt điểm hợp lý cho lớp này.", "", ""))
    return out


def _units_per_m(layer) -> float:
    try:
        from qgis.core import QgsUnitTypes

        return 1.0 / QgsUnitTypes.fromUnitToUnitFactor(layer.crs().mapUnits(), QgsUnitTypes.DistanceUnit.DistanceMeters)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.snapping:_units_per_m", _td_e)
        return 1.0


def apply_fix(key: str, layer=None, project=None, dpi: float | None = None) -> str:
    """Sửa một vấn đề của chẩn đoán. Trả câu báo."""
    Qgis, QgsProject, QgsSnappingConfig, QgsTolerance = _qgis()
    p = project or QgsProject.instance()
    cfg = p.snappingConfig()
    if key == "enable":
        r = apply_preset("lo_sat_lo", layer, p, dpi)
        return "Đã bật bắt điểm cho: " + ", ".join(r["layers"] or ["(chưa có lớp đang sửa)"])
    if key in ("enable_layer", "dedupe") and layer is not None:
        only_layer(layer, p, dpi, True)
        return f"Chỉ bắt vào “{layer.name()}”."
    if key == "segment" and layer is not None:
        s = cfg.individualLayerSettings(layer)
        s.setTypeFlag(s.typeFlag() | Qgis.SnappingType.Segment)
        cfg.setIndividualLayerSettings(layer, s)
        p.setSnappingConfig(cfg)
        return "Đã bật bắt cạnh."
    if key == "tol12":
        set_tolerance(tol_px(dpi), p)
        return "Dung sai 12 điểm ảnh (theo màn hình)."
    if key == "noscale":
        cfg.setScaleDependencyMode(QgsSnappingConfig.ScaleDependencyMode.Disabled)
        from qgis.core import QgsVectorLayer

        for lyr in p.mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and lyr.isSpatial():
                s = cfg.individualLayerSettings(lyr)
                if s.valid():
                    s.setMinimumScale(0.0)
                    s.setMaximumScale(0.0)
                    cfg.setIndividualLayerSettings(lyr, s)
        p.setSnappingConfig(cfg)
        return "Đã bỏ giới hạn tỷ lệ bắt điểm."
    if key == "show" and layer is not None:
        node = p.layerTreeRoot().findLayer(layer.id())
        if node is not None:
            node.setItemVisibilityCheckedParentRecursive(True)
        return "Đã hiện lớp."
    if key == "self":
        cfg.setSelfSnapping(True)
        p.setSnappingConfig(cfg)
        return "Đã bật tự bắt chính nó."
    if key == "notopo":
        p.setTopologicalEditing(False)
        return "Đã tắt sửa topo."
    return ""


TYPE_NAMES = {1: "Đỉnh", 2: "Cạnh", 4: "Vùng", 8: "Tâm", 16: "Giữa cạnh", 32: "Đầu mút", 64: "Giao điểm"}


def match_text(m, code_of=None) -> str:
    """Chữ gợi ý cạnh con trỏ cho một QgsPointLocator.Match: 'Đỉnh · BAP_1_12_2026 · lô 17'."""
    try:
        t = int(m.type())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.snapping:match_text", _td_e)
        t = 0
    name = next((v for k, v in sorted(TYPE_NAMES.items(), reverse=True) if t & k), "Điểm")
    lyr = m.layer()
    parts = [name]
    if lyr is not None:
        parts.append(lyr.name())
        if code_of is not None:
            try:
                c = code_of(lyr, m.featureId())
                if c:
                    parts.append(c)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.snapping:match_text", _td_e)
    return " · ".join(parts)
