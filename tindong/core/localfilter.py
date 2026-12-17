"""Lọc đối tượng theo biểu thức BẰNG QGIS, như bảng thuộc tính tự lọc.

Vì sao cần: `QgsFeatureRequest.setFilterExpression` để NGUỒN DỮ LIỆU lọc trước (GDAL/OGR, SQLite…). Bảng MapInfo TAB có
chỉ mục (.IND) trên cột chữ và bảng mã khác UTF-8 (WindowsLatin1…): GDAL đọc chữ ra UTF-8 nhưng khi lọc “=” / “IN” lại
tra chỉ mục bằng chính chữ UTF-8 của biểu thức, trong khi khóa chỉ mục lưu theo bảng mã của bảng → mọi giá trị có ký tự
ngoài ASCII (mọi chữ TCVN3 có dấu) đều trượt, kết quả 0 dòng (đo trên GDAL 3.8.4 và 3.13.3; mã GDAL: OGRMIAttrIndex::
BuildKey → TABINDFile::BuildKey không đổi bảng mã). Bảng thuộc tính của QGIS đánh giá biểu thức trên từng dòng nên vẫn
hiện đúng; chỗ nào của plugin cần khớp với bảng thì lọc bằng các hàm ở đây.

Giữ nguyên: bộ lọc lớp (subset), kiểu tô, atlas… của QGIS vẫn đi qua nguồn dữ liệu — plugin không đổi được."""
from __future__ import annotations

from qgis.core import (Qgis, QgsDistanceArea, QgsExpression, QgsExpressionContext, QgsExpressionContextUtils,
                       QgsFeatureRequest, QgsProject)

from . import file_state as FS
from .log import note as _log_note

NO_GEOMETRY = getattr(QgsFeatureRequest, "NoGeometry", None) or Qgis.FeatureRequestFlag.NoGeometry
ALL_ATTRIBUTES = getattr(QgsFeatureRequest, "ALL_ATTRIBUTES", "#!allattributes!#")


def truthy(v) -> bool:
    """Kết quả biểu thức → giữ / bỏ dòng, như QgsFeatureRequest (QVariant.toBool): NULL → bỏ; số 0 → bỏ; chuỗi rỗng,
    '0', 'false' → bỏ."""
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, str):
        return v.lower() not in ("", "0", "false")
    try:
        if v.isNull():  # QVariant NULL (QGIS 3)
            return False
    except (AttributeError, TypeError):
        pass
    try:
        return bool(v)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.localfilter:truthy", _td_e)
        return False


def parse(expr: str | None):
    """QgsExpression đã kiểm cú pháp; None khi biểu thức rỗng. Sai cú pháp: ValueError (chuỗi lỗi của QGIS)."""
    if not expr or not str(expr).strip():
        return None
    e = QgsExpression(str(expr))
    if e.hasParserError():
        raise ValueError(e.parserErrorString())
    return e


def context_for(layer):
    return QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))


def _geom_calc(e, layer):
    """Phép đo $area, $length… theo cài đặt dự án (elipxoit, đơn vị), như bảng thuộc tính."""
    prj = QgsProject.instance()
    da = QgsDistanceArea()
    try:
        da.setSourceCrs(layer.crs(), prj.transformContext())
        da.setEllipsoid(prj.ellipsoid())
        e.setGeomCalculator(da)
        e.setDistanceUnits(prj.distanceUnits())
        e.setAreaUnits(prj.areaUnits())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.localfilter:_geom_calc", _td_e)
    return da


def iter_matching(layer, expr: str | None, attrs=None, geometry: bool = False, fids=None, context=None, stats=None):
    """Các đối tượng của `layer` thỏa `expr` — QGIS đánh giá trên từng dòng (không đẩy biểu thức xuống nguồn dữ liệu).

    attrs: chỉ số trường cần đọc (None = mọi trường); trường biểu thức dùng được thêm tự động. geometry: cần hình (biểu
    thức cần hình thì tự đọc). fids: chỉ xét các đối tượng này. stats: dict nhận 'xet' (số dòng đã xét), 'loi' (số dòng
    biểu thức lỗi khi tính — bỏ qua như không khớp), 'loi_dau' (chuỗi lỗi đầu tiên). Sai cú pháp: ValueError."""
    e = parse(expr)
    ctx = context if context is not None else context_for(layer)
    req = QgsFeatureRequest()
    if fids is not None:
        req.setFilterFids(list(fids))
    need_geom = bool(geometry) or (e is not None and e.needsGeometry())
    if not need_geom:
        req.setFlags(NO_GEOMETRY)
    if attrs is not None:
        want = {int(a) for a in attrs}
        every = False
        if e is not None:
            try:
                if ALL_ATTRIBUTES in set(e.referencedColumns()):
                    every = True
                else:
                    want |= {int(i) for i in e.referencedAttributeIndexes(layer.fields())}
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.localfilter:iter_matching/attrs", _td_e)
                every = True
        if not every:
            req.setSubsetOfAttributes(sorted(want))
    _keep = None
    if e is not None:
        if e.needsGeometry():
            _keep = _geom_calc(e, layer)  # noqa: F841 — giữ bộ đo sống suốt vòng lặp
        e.prepare(ctx)
    seen = bad = 0
    first = ""
    try:
        for f in layer.getFeatures(req):
            seen += 1
            if e is None:
                yield f
                continue
            ctx.setFeature(f)
            v = e.evaluate(ctx)
            if e.hasEvalError():
                bad += 1
                if not first:
                    first = e.evalErrorString()
                continue
            if truthy(v):
                yield f
    finally:
        if stats is not None:
            stats.update({"xet": seen, "loi": bad, "loi_dau": first})


def matching_ids(layer, expr: str | None, fids=None, context=None, stats=None) -> list:
    """FID các đối tượng thỏa `expr` (đánh giá như bảng thuộc tính), theo thứ tự đọc."""
    return [f.id() for f in iter_matching(layer, expr, attrs=[], fids=fids, context=context, stats=stats)]


# ---------------- bảng MapInfo có chỉ mục: nhận ra để báo cho người dùng ----------------
def tab_index_risk(layer) -> list:
    """Cột chữ có chỉ mục mà GDAL lọc bỏ sót chữ có dấu, của một lớp QGIS đọc từ tệp .TAB (lớp khác: rỗng)."""
    try:
        if layer is None or layer.providerType() != "ogr":
            return []
        return FS.tab_index_risk(layer.source().split("|")[0])
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.localfilter:tab_index_risk", _td_e)
        return []
