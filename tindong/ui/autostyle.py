"""Tô màu lớp tự động: viền màu dễ phân biệt, nền trong suốt, nét lót để nổi trên mọi nền.

- Tự động khi thêm lớp (Cài đặt ▸ Lớp bản đồ), không áp khi đang mở project (QgsProject.loadingLayer → readProject).
  1.14–1.16: chỉ lớp mang kiểu mặc định của QGIS. 1.17.0 (bạn yêu cầu “mở lớp lên là tự động đổi màu luôn, quay lại
  gốc hoặc tùy chỉnh”): phạm vi chọn được — kiểu mặc định / thêm lớp một ký hiệu và kiểu nhúng trong tệp (MapInfo TAB,
  KML, DWG — mặc định) / mọi lớp kể cả kiểu phân loại. Kiểu cũ luôn cất để quay lại.
- Màu: bảng SÁNG khi dưới có ảnh vệ tinh / nền tối, bảng ĐẬM khi nền sáng (OSM, nền trắng); chọn màu xa nhất với các
  lớp đang hiện (ΔE2000); hết màu thì đổi kiểu nét. Nhớ màu theo tệp: mở lại cùng tệp được cùng màu.
- Viền 0,6 mm + nét lót 1,0 mm mờ 50% (đen trên nền ảnh, trắng trên nền sáng); nền trong suốt (tùy chọn tô nhạt).
- Kiểu cũ được cất vào Kiểu (Styles) “Trước khi tô (Forest and Parcel Toolkit)” — chuột phải lớp ▸ Styles để quay lại.
- 2.0.1 (bạn yêu cầu “tô màu tự động thêm … theo các thông tin trong trường và tùy biến tự động thông minh”): cách tô
  khi thêm lớp mặc định là THÔNG MINH — lớp có trường đáng tô (trạng thái, loài cây, năm trồng, cấp tuổi, xã…) được
  tô màu theo trường (ui/thematic.py); lớp không có trường nào đủ điểm vẫn tô viền như cũ. Cài đặt ▸ Lớp bản đồ ▸
  “Cách tô khi thêm lớp” đổi về “Chỉ tô viền một màu” như 1.17.
"""
from __future__ import annotations

import hashlib
import json
import os
import re

from qgis.core import (QgsFillSymbol, QgsLineSymbol, QgsMarkerSymbol, QgsProject, QgsRasterLayer,
                       QgsSimpleFillSymbolLayer, QgsSimpleLineSymbolLayer, QgsSimpleMarkerSymbolLayer,
                       QgsSingleSymbolRenderer, QgsVectorLayer, QgsVectorTileLayer)
from qgis.PyQt.QtCore import QObject, Qt, QTimer
from qgis.PyQt.QtGui import QColor

from .. import settings as S
from ..core import colors as C
from ..core import layer_src as LS
from ..core.fingerprint import layer_geom_kind
from ..core.log import note as _log_note
from ..core.safe import esc
from ..i18n.qtx import tbar as _tdbar

PROP = "tindong/autostyle"
PREV_STYLE = "Trước khi tô (Forest and Parcel Toolkit)"
MEM = "as_mem"
DEFAULT_STROKE = (35, 35, 35)
DASH_QT = {"solid": Qt.PenStyle.SolidLine, "dash": Qt.PenStyle.DashLine, "dot": Qt.PenStyle.DotLine}
LIGHT_HINTS = ("openstreetmap", "tile.osm", "positron", "bright", "liberty", "osm standard", "carto", "versatiles",
               "openfreemap", "light")


def source_key(layer) -> str:
    info = LS.layer_source(layer)
    if info.kind in ("file", "folder") and info.path:
        return os.path.normcase(os.path.normpath(info.path)) + ("|" + info.sublayer if info.sublayer else "")
    return ""


def _mem_key(source: str) -> str:
    """Khóa nhớ màu: băm của đường dẫn — tệp cài đặt không thành danh sách các tệp đã mở trên máy."""
    return hashlib.sha256(source.encode("utf-8", "surrogatepass")).hexdigest()[:32]


def tidy_memory() -> None:
    """Mục nhớ màu của 1.0.3 trở về trước (khóa là đường dẫn) → khóa băm, giữ nguyên màu."""
    mem = S.json_get(MEM, {})
    if all(re.fullmatch(r"[0-9a-f]{32}", k) for k in mem):
        return
    new: dict = {}
    for k, v in mem.items():       # mới nhất đứng đầu
        new.setdefault(k if re.fullmatch(r"[0-9a-f]{32}", k) else _mem_key(k), v)
    S.json_put(MEM, new)


def _close(c: QColor, rgb, tol: int = 2) -> bool:
    return all(abs(a - b) <= tol for a, b in zip((c.red(), c.green(), c.blue()), rgb))


def is_default_style(layer) -> bool:
    """Lớp vector đang mang đúng kiểu mặc định QGIS tạo khi thêm lớp (chưa ai chỉnh)."""
    if not isinstance(layer, QgsVectorLayer) or layer.customProperty(PROP):
        return False
    r = layer.renderer()
    if not isinstance(r, QgsSingleSymbolRenderer) or r.symbol() is None:
        return False
    sym = r.symbol()
    if sym.symbolLayerCount() != 1:
        return False
    sl = sym.symbolLayer(0)
    if isinstance(sl, QgsSimpleFillSymbolLayer):
        return (_close(sl.strokeColor(), DEFAULT_STROKE) and abs(sl.strokeWidth() - 0.26) < 1e-6 and
                sl.brushStyle() == Qt.BrushStyle.SolidPattern and sl.strokeStyle() == Qt.PenStyle.SolidLine)
    if isinstance(sl, QgsSimpleLineSymbolLayer):
        return abs(sl.width() - 0.26) < 1e-6 and sl.penStyle() == Qt.PenStyle.SolidLine and not sl.useCustomDashPattern()
    if isinstance(sl, QgsSimpleMarkerSymbolLayer):
        return _close(sl.strokeColor(), DEFAULT_STROKE) and abs(sl.size() - 2.0) < 1e-6
    return False


def style_kind(layer) -> str:
    """'default' (kiểu QGIS tự đặt), 'simple' (một ký hiệu), 'embedded' (kiểu nhúng trong tệp: MapInfo TAB, KML, DWG…),
    'thematic' (phân loại / phân cấp / theo luật…), 'plugin' (plugin đã tô), 'none' (không phải lớp vector có hình)."""
    if not isinstance(layer, QgsVectorLayer) or not layer.isSpatial():
        return "none"
    if layer.customProperty(PROP):
        return "plugin"
    if is_default_style(layer):
        return "default"
    r = layer.renderer()
    if r is None:
        return "none"
    t = r.type()
    if t == "embeddedSymbol":
        return "embedded"
    if t == "singleSymbol":
        return "simple"
    return "thematic"


SCOPES = {"default": ("default",), "simple": ("default", "simple", "embedded"),
          "all": ("default", "simple", "embedded", "thematic")}


def should_autostyle(layer, scope: str | None = None) -> bool:
    """Lớp mới thêm có được tự tô theo phạm vi Cài đặt không (1.17.0: mặc định cả lớp một ký hiệu / kiểu nhúng)."""
    return style_kind(layer) in SCOPES.get(scope or S.opt("as_scope"), SCOPES["simple"])


def current_style(layer) -> dict:
    """Kiểu plugin đã tô cho lớp ({'color', 'dash', 'palette', 'width', 'halo', 'fill'}) hoặc {}."""
    st = layer.customProperty(PROP) if isinstance(layer, QgsVectorLayer) else None
    if not st:
        return {}
    try:
        d = json.loads(st)
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _visible_layers(project=None):
    p = project or QgsProject.instance()
    root = p.layerTreeRoot()
    out = []
    for node in root.findLayers():
        try:
            if node.isVisible() and node.layer() is not None:
                out.append(node.layer())
        except RuntimeError:
            continue
    return out


def palette_for(project=None, exclude=None) -> str:
    """'bright' khi có lớp ảnh (raster, XYZ/WMS ảnh vệ tinh) đang hiện; 'dark' khi chỉ nền sáng / không có nền."""
    mode = S.opt("as_palette")
    if mode in ("bright", "dark"):
        return mode
    for lyr in _visible_layers(project):
        if lyr is exclude:
            continue
        if isinstance(lyr, QgsRasterLayer):
            txt = (lyr.name() + " " + lyr.source()).lower()
            if lyr.providerType() in ("wms", "xyz") and any(h in txt for h in LIGHT_HINTS):
                continue
            return "bright"
    return "dark"


def used_styles(project=None, exclude=None) -> tuple[list, list]:
    """(màu viền, kiểu nét) của các lớp vector đang hiện (để chọn màu khác hẳn)."""
    cols, dashes = [], []
    for lyr in _visible_layers(project):
        if lyr is exclude or not isinstance(lyr, QgsVectorLayer):
            continue
        st = lyr.customProperty(PROP)
        if st:
            try:
                d = json.loads(st)
                cols.append(d.get("color", ""))
                dashes.append(d.get("dash", "solid"))
                continue
            except ValueError:
                pass
        r = lyr.renderer()
        if isinstance(r, QgsSingleSymbolRenderer) and r.symbol() is not None and r.symbol().symbolLayerCount():
            sl = r.symbol().symbolLayer(r.symbol().symbolLayerCount() - 1)
            c = sl.strokeColor() if isinstance(sl, (QgsSimpleFillSymbolLayer, QgsSimpleMarkerSymbolLayer)) else \
                sl.color()
            if isinstance(sl, QgsSimpleFillSymbolLayer) and _close(c, DEFAULT_STROKE):
                c = sl.fillColor()
            cols.append(c.name())
            dashes.append("solid")
    return cols, dashes


def make_symbol(geom: str, color: str, dash: str = "solid", width: float = 0.6, halo: bool = True,
                fill_pct: int = 0, palette: str = "bright"):
    """Ký hiệu một lớp: nét lót (tùy chọn) + viền màu; vùng nền trong suốt hoặc tô nhạt fill_pct %."""
    col = QColor(color)
    hc = QColor(C.contrast_halo(palette))
    hc.setAlpha(128)
    pen = DASH_QT.get(dash, Qt.PenStyle.SolidLine)
    if geom == "polygon":
        sym = QgsFillSymbol()
        sym.deleteSymbolLayer(0)
        if halo:
            h = QgsSimpleFillSymbolLayer(QColor(0, 0, 0, 0), Qt.BrushStyle.NoBrush, hc, Qt.PenStyle.SolidLine,
                                         width + 0.4)
            sym.appendSymbolLayer(h)
        fc = QColor(col)
        fc.setAlpha(int(255 * max(0, min(60, fill_pct)) / 100))
        main = QgsSimpleFillSymbolLayer(fc, Qt.BrushStyle.SolidPattern if fill_pct > 0 else Qt.BrushStyle.NoBrush,
                                        col, pen, width)
        main.setPenJoinStyle(Qt.PenJoinStyle.RoundJoin)
        sym.appendSymbolLayer(main)
        return sym
    if geom == "line":
        sym = QgsLineSymbol()
        sym.deleteSymbolLayer(0)
        if halo:
            h = QgsSimpleLineSymbolLayer(hc, width + 0.4)
            h.setPenCapStyle(Qt.PenCapStyle.RoundCap)
            sym.appendSymbolLayer(h)
        m = QgsSimpleLineSymbolLayer(col, width, pen)
        m.setPenCapStyle(Qt.PenCapStyle.RoundCap)
        sym.appendSymbolLayer(m)
        return sym
    sym = QgsMarkerSymbol()
    sym.deleteSymbolLayer(0)
    mk = QgsSimpleMarkerSymbolLayer()
    mk.setSize(2.4)
    mk.setColor(col)
    mk.setStrokeColor(QColor(C.contrast_halo(palette)))
    mk.setStrokeWidth(0.4)
    sym.appendSymbolLayer(mk)
    return sym


def apply(layer, color: str | None = None, dash: str | None = None, palette: str | None = None,
          remember: bool = True, project=None, width: float | None = None, halo: bool | None = None,
          fill_pct: int | None = None) -> dict | None:
    """Tô một lớp vector. Trả {'color', 'dash', 'palette', …} hoặc None (không phải lớp vector có hình).
    width / halo / fill_pct: riêng cho lớp này (hộp Tùy chỉnh viền, 1.17.0); None = theo Cài đặt."""
    if not isinstance(layer, QgsVectorLayer) or not layer.isSpatial():
        return None
    geom = layer_geom_kind(layer)
    if geom not in ("polygon", "line", "point"):
        return None
    pal = palette or palette_for(project, exclude=layer)
    key = source_key(layer) if S.opt("as_remember") else ""
    if key:
        key = _mem_key(key)
        tidy_memory()
    used, ud = (None, None)
    if color is None and key:
        mem = S.recall(MEM, key)
        if isinstance(mem, dict) and mem.get("palette") == pal and mem.get("color"):
            if width is None and halo is None and fill_pct is None and "width" in mem:  # tùy chỉnh đã nhớ cho tệp
                width, halo, fill_pct = mem.get("width"), mem.get("halo"), mem.get("fill")
            used, ud = used_styles(project, exclude=layer)
            # màu đã nhớ chỉ dùng lại khi không trùng / gần màu lớp khác đang hiện (vd cùng tệp thêm hai lần)
            clash = [u for u, d in zip(used, ud) if d == mem.get("dash", "solid") and C.delta(u, mem["color"]) < 12]
            if not clash:
                color, dash = mem["color"], mem.get("dash", "solid")
    if color is None:
        if used is None:
            used, ud = used_styles(project, exclude=layer)
        color, dash = C.pick(used, pal, ud)
    dash = dash or "solid"
    sm = layer.styleManager()
    try:
        if PREV_STYLE not in sm.styles() and not layer.customProperty(PROP):
            sm.addStyleFromLayer(PREV_STYLE)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.autostyle:apply", _td_e)
    w = max(0.1, float(width if width is not None else S.opt("as_width")))
    h = bool(halo if halo is not None else S.opt("as_halo"))
    fp_ = int(fill_pct if fill_pct is not None else S.opt("as_fill"))
    sym = make_symbol(geom, color, dash, w, h, fp_, pal)
    layer.setRenderer(QgsSingleSymbolRenderer(sym))
    st = {"color": color, "dash": dash, "palette": pal}
    if width is not None or halo is not None or fill_pct is not None:
        st.update({"width": w, "halo": h, "fill": fp_})
    layer.setCustomProperty(PROP, json.dumps(st))
    if remember and key:
        S.remember(MEM, key, st)
    layer.triggerRepaint()
    try:
        layer.emitStyleChanged()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.autostyle:apply", _td_e)
    return st


def _symbology_cat():
    from qgis.core import QgsMapLayer

    sc = getattr(QgsMapLayer, "StyleCategory", QgsMapLayer)
    return getattr(sc, "Symbology")


def restore(layer) -> bool:
    """Quay về kiểu trước khi tô (nếu còn). 1.17.0: chỉ trả phần KÝ HIỆU (màu, nét) — nhãn, bộ lọc, trường… gắn sau khi
    tô giữ nguyên (trước đây đổi cả bộ kiểu nên nhãn gắn sau bị mất)."""
    sm = layer.styleManager()
    if PREV_STYLE not in sm.styles():
        return False
    if sm.currentStyle() != PREV_STYLE:
        try:
            from qgis.PyQt.QtXml import QDomDocument

            doc = QDomDocument()
            doc.setContent(sm.style(PREV_STYLE).xmlData())
            ok = layer.importNamedStyle(doc, _symbology_cat())
            ok = ok[0] if isinstance(ok, tuple) else bool(ok)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.autostyle:restore", _td_e)
            ok = False
        if ok:
            sm.removeStyle(PREV_STYLE)
            layer.removeCustomProperty(PROP)
            layer.triggerRepaint()
            try:
                layer.emitStyleChanged()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.autostyle:restore", _td_e)
            return True
    cur = sm.currentStyle()
    sm.setCurrentStyle(PREV_STYLE)
    layer.removeCustomProperty(PROP)
    try:
        if cur != PREV_STYLE:
            sm.removeStyle(cur)
            sm.renameStyle(PREV_STYLE, cur)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.autostyle:restore", _td_e)
    layer.triggerRepaint()
    return True


def apply_many(layers: list, project=None) -> list:
    """Tô nhiều lớp một lượt, màu khác nhau theo thứ tự; trả [(lớp, kiểu)]."""
    out = []
    for lyr in layers:
        st = apply(lyr, project=project, remember=True)
        if st:
            out.append((lyr, st))
    return out


def recolor(layer, project=None) -> dict | None:
    """Đổi sang màu khác hẳn màu đang có và màu các lớp đang hiện (giữ độ dày / nét lót / tô nền đang dùng).
    lớp đang tô theo trường → xoay bảng màu, giữ trường và cách chia nhóm."""
    cur = current_style(layer)
    if cur.get("mode") == "field":
        from . import thematic as TM

        return TM.recolor(layer, project)
    pal = cur.get("palette") or palette_for(project, exclude=layer)
    used, ud = used_styles(project, exclude=layer)
    if cur.get("color"):
        used = used + [cur["color"]]
        ud = ud + [cur.get("dash", "solid")]
    color, dash = C.pick(used, pal, ud)
    return apply(layer, color, dash, pal, project=project, width=cur.get("width"), halo=cur.get("halo"),
                 fill_pct=cur.get("fill"))


def plugin_made(layer) -> bool:
    try:
        from .labels_dialog import made_by_plugin

        return made_by_plugin(layer)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.autostyle:plugin_made", _td_e)
        return False


def open_vector_layers(project=None) -> list:
    """Lớp vector có hình trong bảng Lớp (theo thứ tự trên → dưới), trừ lớp do plugin tạo."""
    p = project or QgsProject.instance()
    out = []
    for node in p.layerTreeRoot().findLayers():
        try:
            lyr = node.layer()
        except RuntimeError:
            continue
        if isinstance(lyr, QgsVectorLayer) and lyr.isSpatial() and not plugin_made(lyr):
            out.append(lyr)
    return out


def apply_all(project=None) -> list:
    """Tô mọi lớp vector đang mở, mỗi lớp một màu khác hẳn (kiểu cũ của từng lớp vẫn cất để quay lại)."""
    return apply_many(open_vector_layers(project), project)


def restore_all(project=None) -> int:
    n = 0
    for lyr in open_vector_layers(project):
        if layer_has_prev(lyr) and restore(lyr):
            n += 1
    return n


def layer_has_prev(layer) -> bool:
    try:
        return PREV_STYLE in layer.styleManager().styles()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.autostyle:layer_has_prev", _td_e)
        return False


class AutoStyler(QObject):
    """Theo dõi lớp mới thêm vào project và tô lớp còn kiểu mặc định (khi Cài đặt bật)."""

    def __init__(self, iface=None, project=None):
        super().__init__()
        self.iface = iface
        self.project = project or QgsProject.instance()
        self._loading = False
        self.running = False
        self.quiet = False      # thanh gợi ý khi thêm lớp báo thay (có Kiểu gốc / Màu khác / Tùy chỉnh)
        self.styled: list = []  # id lớp đã tô tự động (kiểm thử, thông báo)

    def start(self):
        p = self.project
        p.layersAdded.connect(self._added)
        p.loadingLayer.connect(self._loading_on)
        p.readProject.connect(self._loading_off)
        p.cleared.connect(self._loading_off)
        self.running = True

    def stop(self):
        p = self.project
        for sig, slot in ((p.layersAdded, self._added), (p.loadingLayer, self._loading_on),
                          (p.readProject, self._loading_off), (p.cleared, self._loading_off)):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self.running = False

    def _loading_on(self, *_a):
        self._loading = True

    def _loading_off(self, *_a):
        self._loading = False

    def _added(self, layers):
        if self._loading or not S.opt("as_auto"):
            return
        ids = [lyr.id() for lyr in layers if isinstance(lyr, QgsVectorLayer) and lyr.isSpatial()]
        if ids:
            QTimer.singleShot(0, lambda ids=ids: self._style_later(ids))

    def _style_later(self, ids):
        n, themed = 0, []
        smart = S.opt("as_mode") == "smart"
        for lid in ids:
            lyr = self.project.mapLayer(lid)
            if lyr is None or not should_autostyle(lyr):
                continue
            st = None
            if smart:  # lớp có trường đáng tô → tô màu theo trường; không có → tô viền như cũ
                try:
                    from . import thematic as TM

                    st = TM.apply_auto(lyr, self.project)
                except Exception as _td_e:  # noqa: BLE001
                    _log_note("ui.autostyle:AutoStyler._style_later", _td_e)
                    st = None
                if st:
                    themed.append(esc(f"“{lyr.name()}” {TM.describe(st)}"))     # for the message bar: HTML
            if not st:
                st = apply(lyr, project=self.project)
            if st:
                self.styled.append(lid)
                n += 1
        if n and self.iface is not None and not (self.quiet and S.opt("sg_on")):
            try:
                what = (f"Đã tô màu {'; '.join(themed[:3])}" + (f"; {n - len(themed)} lớp khác tô viền" if
                                                                  n > len(themed) else "")) if themed else \
                    f"Đã tô màu viền {n} lớp mới (nền trong suốt)"
                _tdbar(self.iface.messageBar()).pushInfo(
                    "Forest and Parcel Toolkit", f"{what}. Kiểu cũ: chuột phải lớp ▸ Styles ▸ “{PREV_STYLE}”. Đổi cách tô: Cài đặt ▸ "
                                f"Lớp bản đồ.")
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.autostyle:AutoStyler._style_later", _td_e)


def is_vector_tile(layer) -> bool:
    return isinstance(layer, QgsVectorTileLayer)
