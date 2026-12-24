"""Tô màu theo trường trong QGIS.

Phần tính (nhóm, khoảng, màu, chọn trường) ở core/thematic.py; ở đây: đọc giá trị trường của lớp, dựng renderer QGIS,
áp / tô lại / màu khác / trả kiểu gốc, tự chọn trường cho lớp mới thêm (Cài đặt ▸ Lớp bản đồ ▸ Cách tô khi thêm lớp).
- Theo từng giá trị: renderer “phân loại” của QGIS (chỉnh tiếp được trong Thuộc tính lớp ▸ Ký hiệu); mỗi nhóm gồm mọi
  cách viết của cùng giá trị (hoa / thường, TCVN3 lẫn Unicode); nhóm “mọi giá trị khác” gom giá trị ít gặp và ô trống.
- Theo khoảng (số, năm trồng nhiều năm): renderer “theo luật” — mỗi khoảng một luật, luật ELSE cho ô trống (renderer
  “phân cấp” của QGIS bỏ không vẽ lô trống, lô biến mất trên bản đồ).
- Ký hiệu: tô màu mờ (mặc định 45 %, ảnh vệ tinh bên dưới vẫn thấy) + viền cùng màu đậm hơn. Tô trên ảnh vệ tinh / nền
  tối (lớp ảnh đang hiện): tự tăng độ đục thêm 20 điểm (tối đa 85 %) và viền trắng mảnh — trên ảnh xanh, màu nhạt
  45 % bị ảnh nuốt, các nhóm gần như không phân biệt được (đo trên ảnh mẫu); độ đục bạn tự đặt trong hộp thì giữ đúng.
- Số lô mỗi nhóm: QGIS tự đếm trong bảng Lớp (luôn đúng khi sửa dữ liệu), không ghi cứng vào chú giải.
- Kiểu cũ cất vào Kiểu (Styles) “Trước khi tô (Forest and Parcel Toolkit)” như tô viền — Kiểu gốc trả lại đúng ký hiệu cũ.
"""
from __future__ import annotations

import json
import time

from qgis.core import (QgsCategorizedSymbolRenderer, QgsFeatureRequest, QgsFillSymbol, QgsLineSymbol, QgsMarkerSymbol,
                       QgsProject, QgsRendererCategory, QgsRuleBasedRenderer, QgsSimpleFillSymbolLayer,
                       QgsSimpleLineSymbolLayer, QgsSimpleMarkerSymbolLayer, QgsVectorLayer)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor

from .. import settings as S
from ..core import thematic as TH
from ..core import vnenc as V
from ..core.fingerprint import layer_geom_kind
from ..core.log import note as _log_note
from . import autostyle as AS

MEM = "tm_colors"
MEM_LIMIT = 1500
SAMPLE = 3000            # số đối tượng đầu đọc để xếp hạng trường (không đọc hình)
SAMPLE_CELLS = 45000     # tổng số ô (đối tượng × trường) đọc để xếp hạng — lớp nhiều trường đọc ít đối tượng hơn
FULL_LIMIT = 300000      # đọc đủ giá trị trường được chọn tới chừng này đối tượng
SIZE_LIMIT = 60000       # tính diện tích mỗi nhóm (hộp Tô màu theo trường) tới chừng này đối tượng
_SKIP_TYPES = ("blob", "binary", "bytea", "geometry", "json", "jsonb", "map", "stringlist", "list", "variantmap")
_CANDS: dict = {}        # id lớp → (dấu, [Cand])
IMG_BOOST = 20           # tô trên ảnh: độ đục cộng thêm (điểm %), tối đa IMG_MAX
IMG_MAX = 85


def options() -> dict:
    """Tùy chọn tô theo trường từ Cài đặt ▸ Lớp bản đồ."""
    return {"fill": int(S.opt("tm_fill")), "max_cats": int(S.opt("tm_max")), "count": bool(S.opt("tm_count")),
            "semantic": bool(S.opt("tm_sem")), "remember": bool(S.opt("tm_remember")),
            "style": TH.style_key(S.opt("tm_style"))}


def memory() -> dict:
    """Màu đã nhớ theo giá trị; giá trị cá nhân bản cũ đã lưu thì xóa khỏi cài đặt luôn."""
    mem = S.json_get(MEM, {})
    ok = TH.clean_memory(mem)
    if len(ok) < len(mem):
        S.json_put(MEM, ok)
    return ok


def _is_null(v) -> bool:
    if v is None:
        return True
    try:
        return bool(v.isNull()) if hasattr(v, "isNull") and not isinstance(v, str) else False
    except Exception:  # im lặng có chủ ý: kiểu lạ không hỏi được thì coi là có giá trị
        return False


def _val(v):
    """Giá trị QGIS → giá trị Python dùng để nhóm (ngày → dd/mm/yyyy; NULL → None)."""
    if _is_null(v):
        return None
    tn = type(v).__name__
    if tn == "QDate":
        return v.toString("dd/MM/yyyy")
    if tn == "QDateTime":
        return v.toString("dd/MM/yyyy HH:mm")
    if tn == "QTime":
        return v.toString("HH:mm")
    return v


def _field_ok(fld) -> bool:
    return (fld.typeName() or "").lower() not in _SKIP_TYPES


def decoder(layer, fname: str, idn=None, sample: list | None = None):
    """Hàm đổi chữ TCVN3 → Unicode cho trường (None nếu trường không phải TCVN3). Trường TCVN3 thuần: đổi mọi giá trị
    chưa có chữ Unicode; trường lẫn (đã có giá trị Unicode): chỉ đổi giá trị có ký tự TCVN3 rõ."""
    if idn is None or fname not in getattr(idn, "tcvn", set()):
        return None
    vals = sample
    if vals is None:
        i = layer.fields().indexOf(fname)
        req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes([i]).setLimit(400)
        vals = [f.attribute(i) for f in layer.getFeatures(req)]
    det = V.detect([v for v in vals if isinstance(v, str)])
    if det.n_uni == 0:
        return lambda s: s if V.has_unicode_vn(s) else V.to_unicode(s)
    return lambda s: V.to_unicode(s) if V.looks_tcvn3(s) else s


def _ident(layer, idn=None):
    if idn is not None:
        return idn
    try:
        from ..core import layer_ident as LI

        return LI.identify(layer)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.thematic:_ident", _td_e)
        return None


def _role_of(idn) -> dict:
    return {f: r for r, f in (idn.roles.items() if idn is not None else [])}


# ================================================================== đọc giá trị
def sample_stats(layer, idn=None, limit: int = SAMPLE) -> list:
    """Thống kê mẫu (≤ limit đối tượng đầu, không đọc hình) cho mọi trường dùng được — để xếp hạng trường."""
    idn = _ident(layer, idn)
    flds = layer.fields()
    roles = _role_of(idn)
    geom = layer_geom_kind(layer)
    idx = [i for i in range(flds.count()) if _field_ok(flds.at(i))][:120]
    if not idx:
        return []
    # giới hạn tổng số ô đọc (lớp nhiều trường — vd 55 trường × 3.000 đối tượng làm thêm lớp mất 2–3 giây):
    # ≥ 500 đối tượng, ≤ SAMPLE, tổng ≤ SAMPLE_CELLS ô
    limit = max(500, min(int(limit), SAMPLE_CELLS // len(idx)))
    req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(idx).setLimit(limit)
    raw = {i: [] for i in idx}
    for f in layer.getFeatures(req):
        for i in idx:
            raw[i].append(f.attribute(i))
    out = []
    for i in idx:
        fld = flds.at(i)
        name = fld.name()
        st = TH.Stats(name, roles.get(name, ""), fld.isNumeric(), decoder(layer, name, idn, raw[i]), geom)
        for v in raw[i]:
            st.add(_val(v))
        out.append(st)
    return out


def candidates(layer, idn=None, use_cache: bool = True) -> list:
    """Trường nên tô theo, xếp điểm giảm dần ([core.thematic.Cand])."""
    idn = _ident(layer, idn)
    try:
        stamp = (idn.fingerprint if idn is not None else "", int(layer.featureCount()))
    except RuntimeError:
        return []
    hit = _CANDS.get(layer.id())
    if use_cache and hit and hit[0] == stamp:
        return hit[1]
    personal = set(getattr(idn, "personal", {}) or {})
    cands = TH.rank(sample_stats(layer, idn), personal)
    _CANDS[layer.id()] = (stamp, cands)
    return cands


class _Sizer:
    """Diện tích (vùng, m²) / chiều dài (đường, m) theo chính sách đo của plugin (phẳng trên VN-2000 / UTM)."""

    def __init__(self, layer):
        from .sel_info import Measurer

        self.m = Measurer(layer, "auto")
        self.geom = layer_geom_kind(layer)

    def __call__(self, g):
        if g is None or g.isEmpty():
            return 0.0
        if self.geom == "polygon":
            return float(self.m.area(g))
        if self.geom == "line":
            return float(self.m.length(g))
        return 0.0


def stats_for(layer, fname: str, idn=None, with_size: bool = False, limit: int = FULL_LIMIT,
              ids: list | None = None) -> TH.Stats:
    """Thống kê đủ một trường (≤ limit đối tượng; ids: chỉ các đối tượng này). with_size: kèm diện tích / chiều dài
    mỗi nhóm (chỉ khi lớp ≤ SIZE_LIMIT đối tượng hoặc đọc theo ids)."""
    idn = _ident(layer, idn)
    flds = layer.fields()
    i = flds.indexOf(fname)
    if i < 0:
        raise KeyError(f"Lớp không có trường “{fname}”")
    fld = flds.at(i)
    geom = layer_geom_kind(layer)
    st = TH.Stats(fname, _role_of(idn).get(fname, ""), fld.isNumeric(), decoder(layer, fname, idn), geom)
    st.personal = fname in (getattr(idn, "personal", None) or {})
    n_all = int(layer.featureCount()) if ids is None else len(ids)
    size = with_size and geom in ("polygon", "line") and (n_all <= SIZE_LIMIT or ids is not None)
    req = QgsFeatureRequest().setSubsetOfAttributes([i])
    if not size:
        req.setFlags(QgsFeatureRequest.Flag.NoGeometry)
    if ids is not None:
        req.setFilterFids(list(ids)[:limit])
    else:
        req.setLimit(limit)
    sizer = _Sizer(layer) if size else None
    for f in layer.getFeatures(req):
        st.add(_val(f.attribute(i)), sizer(f.geometry()) if sizer is not None else None)
    st.truncated = n_all > limit
    return st


def plan_for(layer, fname: str | None = None, opts: dict | None = None, idn=None, with_size: bool = False,
             min_score: float = TH.AUTO_MIN):
    """Kế hoạch tô cho lớp: fname=None → tự chọn trường (None nếu không có trường đủ điểm)."""
    idn = _ident(layer, idn)
    o = {**options(), **(opts or {})}
    if fname is None:
        c = TH.best(candidates(layer, idn), min_score)
        if c is None:
            return None
        fname = c.field
    st = stats_for(layer, fname, idn, with_size)
    mem = memory() if o.get("remember", True) else None
    bo = {k: o[k] for k in ("mode", "max_cats", "n_classes", "method", "palette", "rot", "semantic", "remember")
          if k in o}
    return TH.build(st, bo, mem)


# ================================================================== ký hiệu, renderer
def on_imagery(layer=None, project=None) -> bool:
    """Có lớp ảnh (ảnh vệ tinh, raster, nền ảnh) đang hiện dưới / cạnh lớp — cùng cách nhận của Tô viền (1.14)."""
    try:
        return AS.palette_for(project, exclude=layer) == "bright"
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.thematic:on_imagery", _td_e)
        return False


def auto_fill(layer=None, project=None, base: int | None = None) -> int:
    """Độ đục tự chọn: theo Cài đặt; trên ảnh cộng IMG_BOOST (tối đa IMG_MAX)."""
    b = int(S.opt("tm_fill") if base is None else base)
    return min(IMG_MAX, max(b, b + IMG_BOOST)) if on_imagery(layer, project) else b


def make_symbol(geom: str, color: str, fill_pct: int = 45, width: float = 0.45, hatch: bool = False,
                on_img: bool = False, style: str = "fill"):
    """Ký hiệu một nhóm: vùng tô mờ fill_pct % + viền cùng màu đậm hơn (trên ảnh: viền trắng mảnh); đường dày 0,9 mm;
    điểm tròn viền trắng. 4.6.1: style 'line' / 'line1' — chỉ viền màu `color`, nền trong suốt (line_symbol)."""
    if style in ("line", "line1"):   # một màu (line1): màu bạn chọn / màu viền tương phản — giữ nguyên, không chỉnh
        return line_symbol(geom, color, hatch, on_img, tone=style == "line")
    col = QColor(color)
    if geom == "polygon":
        sym = QgsFillSymbol()
        sym.deleteSymbolLayer(0)
        fc = QColor(col)
        fc.setAlpha(int(255 * max(0, min(95, fill_pct)) / 100))
        if hatch:  # nhóm “khác / trống”: gạch chéo xám đủ đậm để thấy trên nền trắng lẫn ảnh
            fc = QColor(col.darker(130))
            fc.setAlpha(170)
        pen = QColor(255, 255, 255, 215) if on_img else col.darker(185)
        sl = QgsSimpleFillSymbolLayer(fc, Qt.BrushStyle.BDiagPattern if hatch else Qt.BrushStyle.SolidPattern,
                                      pen, Qt.PenStyle.SolidLine, 0.35 if on_img else width)
        sl.setPenJoinStyle(Qt.PenJoinStyle.RoundJoin)
        sym.appendSymbolLayer(sl)
        return sym
    if geom == "line":
        sym = QgsLineSymbol()
        sym.deleteSymbolLayer(0)
        halo = QgsSimpleLineSymbolLayer(QColor(0, 0, 0, 110), 1.3)
        halo.setPenCapStyle(Qt.PenCapStyle.RoundCap)
        main = QgsSimpleLineSymbolLayer(col, 0.9, Qt.PenStyle.DashLine if hatch else Qt.PenStyle.SolidLine)
        main.setPenCapStyle(Qt.PenCapStyle.RoundCap)
        sym.appendSymbolLayer(halo)
        sym.appendSymbolLayer(main)
        return sym
    sym = QgsMarkerSymbol()
    sym.deleteSymbolLayer(0)
    mk = QgsSimpleMarkerSymbolLayer()
    mk.setSize(2.8)
    mk.setColor(col)
    mk.setStrokeColor(QColor("#ffffff"))
    mk.setStrokeWidth(0.4)
    sym.appendSymbolLayer(mk)
    return sym


def line_symbol(geom: str, color: str, hatch: bool = False, on_img: bool = False, tone: bool = True):
    """kiểu chỉ viền: nền trong suốt, viền màu `color` dày theo Cài đặt (Độ dày viền); nét lót tương phản
    với chính màu viền (viền sáng lót đen, viền tối lót trắng) khi bật Lót viền và LUÔN có khi đang hiện ảnh vệ tinh —
    màu nhóm “rừng” xanh đậm nằm trên ảnh xanh vẫn thấy rõ; nhóm “khác / trống”: nét gạch. Điểm: như Tô màu viền."""
    if geom not in ("polygon", "line"):
        return AS.make_symbol(geom, color, "solid", 0.6, True, 0, "bright" if on_img else "dark")
    w = max(0.2, float(S.opt("as_width")))
    col = QColor(line_tone(color, on_img) if tone else color)
    lum = (0.2126 * col.red() + 0.7152 * col.green() + 0.0722 * col.blue()) / 255.0
    hc = QColor("#000000" if lum > 0.5 else "#ffffff")
    hc.setAlpha(150)
    pen = Qt.PenStyle.DashLine if hatch else Qt.PenStyle.SolidLine
    halo = on_img or bool(S.opt("as_halo"))
    if geom == "polygon":
        sym = QgsFillSymbol()
        sym.deleteSymbolLayer(0)
        if halo:
            sym.appendSymbolLayer(QgsSimpleFillSymbolLayer(QColor(0, 0, 0, 0), Qt.BrushStyle.NoBrush, hc,
                                                           Qt.PenStyle.SolidLine, w + 0.5))
        main = QgsSimpleFillSymbolLayer(QColor(0, 0, 0, 0), Qt.BrushStyle.NoBrush, col, pen, w)
        main.setPenJoinStyle(Qt.PenJoinStyle.RoundJoin)
        sym.appendSymbolLayer(main)
        return sym
    sym = QgsLineSymbol()
    sym.deleteSymbolLayer(0)
    if halo:
        h = QgsSimpleLineSymbolLayer(hc, w + 0.5)
        h.setPenCapStyle(Qt.PenCapStyle.RoundCap)
        sym.appendSymbolLayer(h)
    m = QgsSimpleLineSymbolLayer(col, w, pen)
    m.setPenCapStyle(Qt.PenCapStyle.RoundCap)
    sym.appendSymbolLayer(m)
    return sym


def line_tone(color: str, on_img: bool = False) -> str:
    """Màu viền ở kiểu chỉ viền: màu nhóm dùng để TÔ NỀN (xanh rừng đậm, vàng nhạt…) chỉnh độ sáng cho nét mảnh
    vẫn thấy — trên ảnh vệ tinh (tối) sáng lên, trên nền sáng tối đi; giữ sắc màu (rừng vẫn xanh, đất trống vẫn vàng)."""
    c = QColor(color)
    h, sat, lig, a = c.getHsl()
    if h < 0:   # xám: chỉ chỉnh độ sáng
        sat = 0
    else:
        sat = max(sat, 150)
    lig = max(lig, 150) if on_img else min(lig, 115)
    return QColor.fromHsl(max(h, 0), sat, lig, a).name()


def line_color(layer, project=None, rot: int = 0) -> str:
    """Màu viền cho kiểu chỉ viền một màu: khác hẳn viền các lớp đang hiện (như Tô màu viền); Màu khác (rot) xoay
    trong bảng màu viền (sáng trên ảnh, đậm trên nền sáng)."""
    from ..core import colors as C

    pal = AS.palette_for(project, exclude=layer)
    used, ud = AS.used_styles(project, exclude=layer)
    first, _dash = C.pick(used, pal, ud)
    cols = [h for h, _n in C.PALETTES.get(pal, C.BRIGHT)]
    i = cols.index(first) if first in cols else 0
    return cols[(i + int(rot)) % len(cols)] if rot else first


def renderer_for(layer, plan: TH.Plan, fill_pct: int = 45, on_img: bool = False, style: str = "fill",
                 one_color: str | None = None):
    geom = layer_geom_kind(layer)
    style = TH.style_key(style)

    def sym(color, hatch=False):
        if style == "line1" and one_color:
            color = one_color
        return make_symbol(geom, color, max(15, fill_pct // 2) if hatch else fill_pct, hatch=hatch, on_img=on_img,
                           style=style)

    if plan.mode == "range":
        root = QgsRuleBasedRenderer.Rule(None)
        for c in plan.classes:
            r = QgsRuleBasedRenderer.Rule(sym(c.color), 0, 0, c.expr(plan.field), c.label)
            root.appendChild(r)
        if plan.other is not None:
            r = QgsRuleBasedRenderer.Rule(sym(plan.other.color, True), 0, 0, "ELSE", plan.other.label)
            r.setIsElse(True)
            root.appendChild(r)
        return QgsRuleBasedRenderer(root)
    cats = []
    for c in plan.classes:
        vals = list(c.values)
        cats.append(QgsRendererCategory(vals[0] if len(vals) == 1 else vals, sym(c.color), c.label))
    if plan.other is not None:
        fld = layer.fields().field(plan.field)
        empty = None if fld.isNumeric() else ""
        cats.append(QgsRendererCategory(empty, sym(plan.other.color, True), plan.other.label))
    return QgsCategorizedSymbolRenderer(plan.field, cats)


def set_feature_count(layer, on: bool = True, project=None) -> bool:
    """Bảng Lớp hiện số đối tượng mỗi nhóm (QGIS tự đếm, đúng cả khi sửa dữ liệu)."""
    p = project or QgsProject.instance()
    try:
        node = p.layerTreeRoot().findLayer(layer.id())
    except RuntimeError:
        return False
    if node is None:
        return False
    node.setCustomProperty("showFeatureCount", bool(on))
    return True


def _save_prev(layer):
    sm = layer.styleManager()
    try:
        if AS.PREV_STYLE not in sm.styles() and not layer.customProperty(AS.PROP):
            sm.addStyleFromLayer(AS.PREV_STYLE)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.thematic:_save_prev", _td_e)


def apply(layer, plan: TH.Plan, opts: dict | None = None, project=None) -> dict:
    """Áp kế hoạch tô lên lớp; trả kiểu đã lưu ({'mode': 'field', 'field', …})."""
    o = {**options(), **(opts or {})}
    if "style" not in (opts or {}):   # tô lại / đổi trường: giữ kiểu tô lớp đang dùng (không lấy mặc định Cài đặt)
        cur = current(layer)
        if cur.get("style"):
            o["style"] = cur["style"]
            o.setdefault("line_color", cur.get("line_color", ""))
    _save_prev(layer)
    img = on_imagery(layer, project)
    fill = int(o.get("fill", 45))
    if img and "fill" not in (opts or {}):  # độ đục lấy từ Cài đặt (không phải bạn đặt trong hộp): tăng trên ảnh
        fill = min(IMG_MAX, max(fill, fill + IMG_BOOST))
    style = TH.style_key(o.get("style"))
    one = None
    if style == "line1":  # một màu viền: bạn chọn (giữ khi tô lại) hoặc tự chọn khác các lớp đang hiện
        one = str(o.get("line_color") or "") or line_color(layer, project, int(o.get("rot", 0) or 0))
    layer.setRenderer(renderer_for(layer, plan, fill, img, style, one))
    st = {"mode": "field", "field": plan.field, "kind": plan.mode, "n": len(plan.classes), "palette": plan.palette,
          "method": plan.method, "rot": plan.rot, "fill": fill, "img": img, "title": plan.title,
          "u_mode": o.get("mode", "auto"), "u_palette": o.get("palette", "auto"),
          "u_max": int(o.get("max_cats", TH.MAX_CATS)), "u_n": int(o.get("n_classes", 5)),
          "u_method": o.get("method", "auto"), "style": style}
    if one:
        st["line_color"] = one
    layer.setCustomProperty(AS.PROP, json.dumps(st, ensure_ascii=False))
    if o.get("remember", True) and plan.memory_updates:
        mem = memory()
        for k in plan.memory_updates:
            mem.pop(k, None)
        mem = {**plan.memory_updates, **mem}
        S.json_put(MEM, dict(list(mem.items())[:MEM_LIMIT]))
    if o.get("count", True):
        set_feature_count(layer, True, project)
    layer.triggerRepaint()
    try:
        layer.emitStyleChanged()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.thematic:apply", _td_e)
    return st


def current(layer) -> dict:
    st = AS.current_style(layer)
    return st if st.get("mode") == "field" else {}


def is_thematic(layer) -> bool:
    return bool(current(layer)) if isinstance(layer, QgsVectorLayer) else False


def apply_field(layer, fname: str | None = None, opts: dict | None = None, project=None, idn=None,
                min_score: float = TH.AUTO_MIN):
    """Tô lớp theo trường fname (None = tự chọn). Trả (kiểu, kế hoạch) hoặc (None, None) khi không có trường hợp."""
    if not isinstance(layer, QgsVectorLayer) or not layer.isSpatial() or layer_geom_kind(layer) not in (
            "polygon", "line", "point"):
        return None, None
    t0 = time.monotonic()
    plan = plan_for(layer, fname, opts, idn, min_score=min_score)
    if plan is None or not plan.classes:
        return None, None
    st = apply(layer, plan, opts, project)
    st["ms"] = int((time.monotonic() - t0) * 1000)
    return st, plan


def apply_auto(layer, project=None, idn=None) -> dict | None:
    """Tự chọn trường tốt nhất và tô (lớp mới thêm, nút Tô màu). None: không có trường đủ điểm → để tô viền."""
    st, _plan = apply_field(layer, None, None, project, idn)
    return st


def reapply(layer, project=None, **changes) -> dict | None:
    """Tô lại theo trường đang tô (cập nhật nhóm sau khi sửa dữ liệu); changes ghi đè tùy chọn (rot, palette…)."""
    cur = current(layer)
    if not cur:
        return None
    o = {"mode": cur.get("u_mode", "auto"), "palette": cur.get("u_palette", "auto"),
         "max_cats": cur.get("u_max", TH.MAX_CATS), "n_classes": cur.get("u_n", 5),
         "method": cur.get("u_method", "auto"), "rot": cur.get("rot", 0), "fill": cur.get("fill", options()["fill"]),
         "style": TH.style_key(cur.get("style")), "line_color": cur.get("line_color", "")}
    o.update(changes)
    if "rot" in changes and "line_color" not in changes:   # Màu khác ở kiểu một màu: đổi cả màu viền
        o["line_color"] = ""
    if cur.get("field") not in layer.fields().names():
        return None
    st, _p = apply_field(layer, cur["field"], o, project, min_score=0.0)
    return st


def recolor(layer, project=None) -> dict | None:
    """Màu khác: xoay bảng màu (bỏ màu đã nhớ cho lần này) giữ trường và cách chia."""
    cur = current(layer)
    if not cur:
        return None
    return reapply(layer, project, rot=int(cur.get("rot", 0)) + 1)


def describe(st: dict) -> str:
    if not st:
        return ""
    sty = TH.style_key(st.get("style"))
    tail = f", {TH.STYLE_SHORT[sty]}" if sty != "fill" else ""
    return f"theo {st.get('title') or st.get('field')}, {st.get('n', 0)} nhóm{tail}"


def set_style(layer, style: str, project=None, line_color: str | None = None) -> dict | None:
    """đổi kiểu tô của lớp đang tô theo trường (giữ trường, cách chia, màu nhóm). None: lớp chưa tô theo trường."""
    ch = {"style": TH.style_key(style)}
    if line_color is not None:
        ch["line_color"] = line_color
    return reapply(layer, project, **ch)
