"""Đối tượng này của lớp nào? — tìm đối tượng dưới con trỏ ở MỌI lớp vector đang hiện, lớp vẽ trên cùng trước
(như MapInfo), mô tả ngắn đối tượng, tóm tắt các lớp đang có đối tượng được chọn.

- Chỉ lớp vector có hình, đang hiện trên bản đồ, trong khoảng tỷ lệ hiện; lớp trên cùng (vẽ sau cùng) trước. Đối tượng
  mà kiểu hiển thị của lớp không vẽ (nhóm đã bỏ tích trong chú giải, luật lọc, luật theo tỷ lệ) không tính — như công cụ
  Identify của QGIS.
- Rê chuột chỉ hỏi lớp đọc từ máy (tệp, bộ nhớ…) — không gửi yêu cầu mạng (WFS, PostGIS…) mỗi lần di chuột; lớp lớn
  không có chỉ mục không gian, lớp hỏi chậm (> HOVER_SLOW_MS) bỏ qua khi rê chuột. Nhấp chọn thì hỏi mọi lớp. Có giới
  hạn thời gian mỗi lần hỏi, QGIS không khựng.
- Trong một lớp: vùng chứa điểm nhấp, nhiều vùng chồng thì vùng nhỏ nhất; điểm / đường gần con trỏ nhất trong bán kính
  tìm của QGIS (Cài đặt ▸ Công cụ bản đồ ▸ bán kính tìm khi nhận dạng).
- Mô tả: mã lô theo nhãn thông minh (TK – khoảnh – lô…), không thì biểu thức hiển thị của lớp (bỏ qua nếu dùng trường cá
  nhân: họ tên, CCCD, SĐT…), không thì số thứ tự đối tượng. Rê chuột chỉ dùng phần đã nhận diện sẵn (không đọc thêm).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from qgis.core import (QgsCoordinateTransform, QgsExpression, QgsExpressionContext, QgsExpressionContextUtils,
                       QgsFeatureRequest, QgsFeatureRenderer, QgsGeometry, QgsPointXY, QgsProject, QgsRectangle,
                       QgsRenderContext, QgsVectorLayer)

from .log import note as _log_note

LOCAL_PROVIDERS = frozenset({"ogr", "memory", "spatialite", "delimitedtext", "gpx"})
REMOTE_PREFIX = ("http://", "https://", "/vsicurl", "/vsis3", "/vsigs", "/vsiaz", "/vsiadls", "/vsioss", "/vsiswift",
                 "/vsihdfs", "/vsiwebhdfs")
MAX_CANDIDATES = 25        # số đối tượng xét tối đa trong một lớp quanh điểm nhấp
HOVER_SLOW_MS = 40.0       # một lớp hỏi lâu hơn ngần này khi rê chuột → bỏ qua lớp đó khi rê (nhấp vẫn tìm)
BIG_NO_INDEX = 5000        # lớp tệp không có chỉ mục không gian và nhiều hơn ngần này đối tượng → không hỏi khi rê chuột
NAME_MAX = 40


@dataclass
class Hit:
    layer: QgsVectorLayer
    fid: int


@dataclass
class Probe:
    hits: list = field(default_factory=list)   # [Hit] lớp trên cùng trước, mỗi lớp một đối tượng
    cut: bool = False                          # hết giờ, còn lớp chưa hỏi
    skipped: int = 0                           # lớp không hỏi khi rê chuột (lớp mạng, lớp lớn / chậm)


def _lang(lang) -> str:
    if lang:
        return lang
    try:
        from .. import i18n as I18N

        return I18N.ui_lang()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_pick:_lang", _td_e)
        return "vi"


def _geom_kind(lyr) -> str:
    """'point' | 'line' | 'polygon' | '' — qua core.fingerprint (chạy cả QGIS 3 lẫn QGIS 4)."""
    from . import fingerprint as FP

    k = FP.layer_geom_kind(lyr)
    return k if k in ("point", "line", "polygon") else ""


def is_local(lyr) -> bool:
    """Lớp đọc từ máy (tệp, bộ nhớ, SpatiaLite…), không phải dịch vụ mạng."""
    try:
        if lyr.providerType() not in LOCAL_PROVIDERS:
            return False
        src = (lyr.source() or "").strip().lower()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_pick:is_local", _td_e)
        return False
    return not src.startswith(REMOTE_PREFIX) and "url=" not in src


def _no_index_big(lyr) -> bool:
    """Lớp tệp lớn không có chỉ mục không gian: mỗi lần hỏi phải đọc cả tệp — không hỏi khi rê chuột."""
    try:
        if lyr.providerType() == "memory" or lyr.featureCount() <= BIG_NO_INDEX:
            return False
        p = lyr.hasSpatialIndex()
        name = getattr(p, "name", None) or str(p)
        return "NotPresent" in str(name) or (isinstance(p, int) and int(p) == 1)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_pick:_no_index_big", _td_e)
        return False


def visible_vector_layers(canvas, hover: bool = False, slow=None) -> tuple:
    """([lớp vector có hình đang hiện, đúng thứ tự vẽ — lớp trên cùng trước], số lớp bỏ qua khi rê chuột)."""
    out, skipped = [], 0
    try:
        layers = canvas.layers()
        scale = canvas.scale()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_pick:visible_vector_layers", _td_e)
        return out, skipped
    for lyr in layers:
        if not isinstance(lyr, QgsVectorLayer) or not lyr.isValid() or not lyr.isSpatial() or not _geom_kind(lyr):
            continue
        try:
            if lyr.hasScaleBasedVisibility() and not lyr.isInScaleRange(scale):
                continue
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.layer_pick:scale", _td_e)
        if hover and (not is_local(lyr) or (slow is not None and lyr.id() in slow) or _no_index_big(lyr)):
            skipped += 1
            continue
        out.append(lyr)
    return out, skipped


def search_radius(canvas, tol_px: float = 4.0) -> float:
    """Bán kính tìm (đơn vị bản đồ): lớn hơn trong hai — bán kính nhận dạng của QGIS và tol_px điểm ảnh."""
    mupp = 1.0
    try:
        mupp = float(canvas.mapUnitsPerPixel()) or 1.0
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_pick:search_radius", _td_e)
    r = float(tol_px) * mupp
    try:
        from qgis.gui import QgsMapTool

        r = max(r, float(QgsMapTool.searchRadiusMU(canvas)))
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_pick:search_radius/qgis", _td_e)
    return max(r, 1e-12)


def _filter_flag():
    for holder in (QgsFeatureRenderer, getattr(QgsFeatureRenderer, "Capability", None)):
        v = getattr(holder, "Filter", None) if holder is not None else None
        if v is not None:
            return v
    return None


_FILTER = _filter_flag()


def _render_check(lyr, msettings):
    """(bộ vẽ, ngữ cảnh) khi kiểu hiển thị của lớp có thể không vẽ một số đối tượng (theo nhóm, theo luật…); không thì
    None — đối tượng nào cũng được vẽ."""
    try:
        r0 = lyr.renderer()
        if r0 is None:
            return None
        if _FILTER is not None and not (r0.capabilities() & _FILTER):
            return None
        r = r0.clone()
        ctx = QgsRenderContext.fromMapSettings(msettings)
        ctx.expressionContext().appendScope(QgsExpressionContextUtils.layerScope(lyr))
        r.startRender(ctx, lyr.fields())
        return r, ctx
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_pick:_render_check", _td_e)
        return None


def _best_fid(lyr, pt_l: QgsPointXY, rect_l: QgsRectangle, rc=None) -> int | None:
    """Đối tượng của lớp tại điểm (tọa độ của lớp): vùng chứa điểm (nhỏ nhất), không thì gần nhất trong ô tìm."""
    req = QgsFeatureRequest().setFilterRect(rect_l).setLimit(MAX_CANDIDATES)
    if rc is not None:
        try:
            req.setSubsetOfAttributes(rc[0].usedAttributes(rc[1]), lyr.fields())
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.layer_pick:_best_fid/attrs", _td_e)
    else:
        req.setNoAttributes()
    req.setFlags(QgsFeatureRequest.Flag.ExactIntersect)
    kind = _geom_kind(lyr)
    gp = QgsGeometry.fromPointXY(pt_l)
    best, best_key = None, None
    for f in lyr.getFeatures(req):
        g = f.geometry()
        if g is None or g.isEmpty():
            continue
        if rc is not None:
            try:
                rc[1].expressionContext().setFeature(f)
                if not rc[0].willRenderFeature(f, rc[1]):
                    continue
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.layer_pick:_best_fid/render", _td_e)
        if kind == "polygon":
            key = (0, g.area()) if g.contains(gp) else (1, g.distance(gp))
        else:
            key = (0, g.distance(gp))
        if best_key is None or key < best_key:
            best, best_key = f.id(), key
    return best


def hits_at(canvas, map_pt, tol_px: float = 4.0, hover: bool = False, budget_ms: float = 60.0, slow=None) -> Probe:
    """Đối tượng tại điểm map_pt (tọa độ bản đồ) ở mọi lớp đang hiện. slow: tập id lớp hỏi chậm khi rê chuột (được thêm
    vào khi gặp lớp chậm)."""
    t0 = time.perf_counter()
    pr = Probe()
    try:
        tol = search_radius(canvas, tol_px)
        ms = canvas.mapSettings()
        dest = ms.destinationCrs()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_pick:hits_at", _td_e)
        return pr
    ctx = QgsProject.instance().transformContext()
    pt = QgsPointXY(map_pt)
    layers, pr.skipped = visible_vector_layers(canvas, hover, slow)
    for lyr in layers:
        if (time.perf_counter() - t0) * 1000.0 > budget_ms:
            pr.cut = True
            break
        t1 = time.perf_counter()
        rc = None
        try:
            r = tol * (1.5 if _geom_kind(lyr) == "point" else 1.0)
            rect = QgsRectangle(pt.x() - r, pt.y() - r, pt.x() + r, pt.y() + r)
            if lyr.crs().isValid() and dest.isValid() and lyr.crs() != dest:
                ct = QgsCoordinateTransform(dest, lyr.crs(), ctx)
                rect_l, pt_l = ct.transformBoundingBox(rect), ct.transform(pt)
            else:
                rect_l, pt_l = rect, pt
            rc = _render_check(lyr, ms)
            fid = _best_fid(lyr, pt_l, rect_l, rc)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.layer_pick:hits_at/layer", _td_e)
            fid = None
        finally:
            if rc is not None:
                try:
                    rc[0].stopRender(rc[1])
                except Exception as _td_e:  # noqa: BLE001
                    _log_note("core.layer_pick:hits_at/stop", _td_e)
        if hover and slow is not None and (time.perf_counter() - t1) * 1000.0 > HOVER_SLOW_MS:
            slow.add(lyr.id())
        if fid is not None:
            pr.hits.append(Hit(lyr, fid))
    return pr


_CODE_CACHE: dict = {}


def _ident(lyr, cheap: bool = False):
    """Nhận diện lớp (core.layer_ident). cheap: chỉ lấy kết quả đã có sẵn, không đọc thêm dữ liệu."""
    try:
        from . import layer_ident as LI

        if cheap:
            hit = LI._CACHE.get(lyr.id())
            return hit[1] if hit else None
        return LI.identify(lyr)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_pick:_ident", _td_e)
        return None


def _code_chain(lyr, idn=None, cheap: bool = False) -> list:
    """Lớp lô rừng: trường làm mã lô theo nhãn thông minh (LO, Ten_Lo, STT… — trường có dữ liệu), nhớ theo lớp."""
    key = (lyr.id(), tuple(lyr.fields().names()))
    if key in _CODE_CACHE:
        return _CODE_CACHE[key]
    if cheap:
        return []
    chain = []
    try:
        idn = idn if idn is not None else _ident(lyr)
        if idn is not None and idn.type == "lo_rung":
            from . import labels as L

            fill = L.layer_fill(lyr, limit=500)
            r, _i = L.smart_roles(lyr.fields().names(), fill)
            chain = list(r.get("_code") or [])
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_pick:_code_chain", _td_e)
    _CODE_CACHE[key] = chain
    return chain


def warm(lyr) -> None:
    """Nhận diện lớp và tìm trường mã lô sẵn (một lần mỗi lớp) — để rê chuột hiện được “lô 12a”."""
    idn = _ident(lyr)
    _code_chain(lyr, idn)


def is_warm(lyr) -> bool:
    return (lyr.id(), tuple(lyr.fields().names())) in _CODE_CACHE


def describe(lyr, fid: int, max_len: int = 40, cheap: bool = False, lang=None) -> str:
    """Mô tả ngắn một đối tượng: “lô 12a” (lớp lô rừng), giá trị biểu thức hiển thị của lớp (không dùng trường cá nhân)
    hoặc “#fid”. cheap: chỉ dùng phần nhận diện đã có (khi rê chuột)."""
    try:
        f = lyr.getFeature(fid)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_pick:describe", _td_e)
        return f"#{fid}"
    if not f.isValid():
        return f"#{fid}"
    from . import fingerprint as FP

    names = lyr.fields().names()
    idn = _ident(lyr, cheap)
    personal = set(getattr(idn, "personal", {}) or {})
    try:
        personal |= set(FP.personal_fields(names))
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_pick:personal", _td_e)
    word = "lot" if _lang(lang) == "en" else "lô"
    for n in [n for n in _code_chain(lyr, idn, cheap) if n not in personal]:
        v = f[n] if n in names else None
        if v is not None and str(v).strip() and str(v).strip().upper() != "NULL":
            return _cut(f"{word} {v}", max_len)
    expr = ""
    try:
        expr = lyr.displayExpression() or ""
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_pick:displayExpression", _td_e)
    if expr:
        e = QgsExpression(expr)
        if not e.hasParserError() and not (set(e.referencedColumns()) & personal):
            ctx = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(lyr))
            ctx.setFeature(f)
            v = e.evaluate(ctx)
            if v is not None and not e.hasEvalError() and str(v).strip() and str(v) != "NULL":
                return _cut(str(v), max_len)
    return f"#{fid}"


def _cut(s: str, n: int) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def selection_summary(project=None) -> list:
    """[(lớp, số đối tượng đang chọn)] theo thứ tự trong bảng Lớp (trên trước)."""
    proj = project or QgsProject.instance()
    out = []
    try:
        for node in proj.layerTreeRoot().findLayers():
            lyr = node.layer()
            if isinstance(lyr, QgsVectorLayer) and lyr.selectedFeatureCount() > 0:
                out.append((lyr, lyr.selectedFeatureCount()))
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_pick:selection_summary", _td_e)
    return out


def selection_text(summary: list, lang=None) -> str:
    """Chữ trên thanh trạng thái cho các lớp đang có đối tượng được chọn."""
    if not summary:
        return ""
    en = _lang(lang) == "en"
    if len(summary) == 1:
        lyr, n = summary[0]
        return (f"Selected {n} — layer {_cut(lyr.name(), NAME_MAX)}" if en
                else f"Đang chọn {n} — lớp {_cut(lyr.name(), NAME_MAX)}")
    tot = sum(n for _l, n in summary)
    head = f"Selected {tot} in {len(summary)} layers: " if en else f"Đang chọn {tot} ở {len(summary)} lớp: "
    return head + ", ".join(f"{_cut(lyr.name(), 24)} ({n})" for lyr, n in summary[:3]) + \
        (" …" if len(summary) > 3 else "")


def pointer_text(probe: Probe, lang=None, prefix: str | None = None) -> str:
    """Chữ “đang chỉ vào” trên thanh trạng thái: lớp trên cùng + mô tả + số lớp khác tại điểm đó."""
    if not probe.hits:
        return ""
    en = _lang(lang) == "en"
    h = probe.hits[0]
    more = len(probe.hits) - 1
    if more > 0:
        tail = (f" (+{more} layer{'s' if more > 1 else ''} below{'…' if probe.cut else ''})" if en
                else f" (+{more} lớp dưới{'…' if probe.cut else ''})")
    else:
        tail = " (+…)" if probe.cut else ""
    pre = prefix if prefix is not None else ("Pointing at" if en else "Chỉ vào")
    word = "layer" if en else "lớp"
    return f"{pre}: {describe(h.layer, h.fid, cheap=True, lang=lang)} — {word} {_cut(h.layer.name(), NAME_MAX)}{tail}"


def pointer_tip(probe: Probe, lang=None) -> str:
    """Chú thích khi rê chuột lên ô: mọi lớp có đối tượng tại điểm đó (lớp vẽ trên cùng trước)."""
    en = _lang(lang) == "en"
    if not probe.hits:
        return ""
    head = "Under the pointer (top-drawn layer first):" if en else "Dưới con trỏ (lớp vẽ trên cùng trước):"
    lines = [head]
    for i, h in enumerate(probe.hits[:12], start=1):
        lines.append(f"{i}. {describe(h.layer, h.fid, cheap=True, lang=lang)} — "
                     f"{'layer' if en else 'lớp'} {_cut(h.layer.name(), 60)}")
    if len(probe.hits) > 12:
        lines.append("…")
    if probe.skipped:
        lines.append(f"({probe.skipped} network / large layers not checked while hovering — click with “Select in all "
                     "layers” to include them)" if en else
                     f"({probe.skipped} lớp mạng / lớp lớn không hỏi khi rê chuột — nhấp bằng công cụ Chọn ở mọi lớp "
                     "để tìm cả các lớp đó)")
    lines.append("Click: highlight the top layer in the Layers panel." if en
                 else "Nhấp vào đây: sáng lớp trên cùng trong bảng Lớp.")
    return "\n".join(lines)
