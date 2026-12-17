"""Chuyển mã chữ và lưu thành định dạng khác — phần chạy trên lớp QGIS.

- plan(): nhận bảng mã từng trường chữ (300 giá trị mẫu), số giá trị lẫn bảng mã.
- convert_in_place(): đổi tại chỗ trong MỘT lệnh hoàn tác (lớp vào chế độ sửa, bạn tự Lưu).
- WriteTask: ghi bản sao đã đổi ra GeoPackage, Shapefile (UTF-8 / Windows-1258 / byte TCVN3, VNI cho phần mềm cũ),
  GeoJSON (WGS 84), KML, CSV (UTF-8 có BOM), XLSX, MapInfo TAB, DXF; chạy nền, hủy được; lớp gốc không đổi.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from . import vnconv as VC
from ..compat import ival
from .log import note as _log_note

FORMATS = {
    "gpkg": ("GPKG", ".gpkg", "GeoPackage"),
    "shp": ("ESRI Shapefile", ".shp", "Shapefile"),
    "geojson": ("GeoJSON", ".geojson", "GeoJSON (WGS 84)"),
    "kml": ("KML", ".kml", "KML (Google Earth)"),
    "csv": ("CSV", ".csv", "CSV (mở bằng Excel)"),
    "xlsx": ("XLSX", ".xlsx", "Excel XLSX (chỉ thuộc tính)"),
    "tab": ("MapInfo File", ".tab", "MapInfo TAB"),
    "dxf": ("DXF", ".dxf", "DXF (chỉ hình)"),
}
LEGACY_BYTES = ("shp", "tab", "csv", "dxf")   # định dạng ghi được bảng mã khác UTF-8
WGS84_ONLY = ("geojson", "kml")


@dataclass
class FieldPlan:
    name: str
    src: str = "auto"          # bảng mã nguồn ('auto' = tự nhận theo từng giá trị)
    dst: str = "unicode"
    case: str = ""
    trim: bool = False
    detected: str = "unicode"
    conf: float = 0.0
    mixed: bool = False
    n: int = 0
    new_name: str = ""
    samples: list = field(default_factory=list)

    @property
    def source(self) -> str:
        """Bảng mã dùng để đọc: chọn tay; tự nhận → bảng mã của trường, trường lẫn bảng mã → đoán từng giá trị."""
        if self.src != "auto":
            return self.src
        return "auto" if self.mixed else self.detected

    @property
    def active(self) -> bool:
        if self.dst == "keep":
            return False
        return bool(self.case or self.trim or self.mixed or self.source != self.dst)

    def convert(self, v):
        if self.dst == "keep":
            return v
        return VC.convert(v, self.source, self.dst, self.case, self.trim)


def text_fields(layer) -> list:
    return text_fields_of(layer.fields())


def text_fields_of(fields) -> list:
    out = []
    for f in fields:
        tn = f.typeName().lower()
        try:
            is_str = ival(f.type()) == 10  # QVariant.String = QMetaType.QString = 10
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.textconv:text_fields_of", _td_e)
            is_str = False
        if is_str or tn.startswith(("str", "text", "char", "varchar", "nvarchar")):
            out.append(f.name())
    return out


def plan(layer, dst: str = "unicode", sample: int = 300) -> list:
    """[FieldPlan] cho các trường chữ: bảng mã nhận được, độ tin cậy, có lẫn bảng mã không, vài giá trị mẫu."""
    from qgis.core import QgsFeatureRequest

    names = text_fields(layer)
    flds = layer.fields()
    idx = [flds.indexOf(n) for n in names]
    req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(idx).setLimit(2000)
    vals = {n: [] for n in names}
    for f in layer.getFeatures(req):
        for n, i in zip(names, idx):
            v = f.attribute(i)
            if isinstance(v, str) and v.strip() and len(vals[n]) < sample:
                vals[n].append(v)
    out = []
    for n in names:
        d = VC.detect(vals[n], sample)
        fp = FieldPlan(n, "auto", dst, detected=d["enc"], conf=d["conf"], mixed=d["mixed"], n=d["n"])
        # mẫu: giá trị có chữ ngoài ASCII trước
        fp.samples = sorted(vals[n], key=lambda s: s.isascii())[:5]
        out.append(fp)
    return out


def personal_names(layer) -> set:
    """Trường dữ liệu cá nhân (không hiện mẫu giá trị trong hộp thoại)."""
    try:
        from . import fingerprint as FP

        return set(FP.personal_fields(layer.fields().names()))
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.textconv:personal_names", _td_e)
        return set()


def new_field_names(names: list, rename_src: dict | None = None, shp: bool = False) -> dict:
    """{tên cũ: tên mới}: đổi tên trường TCVN3 / VNI… sang Unicode (rename_src {tên: bảng mã}); Shapefile → ≤ 10 ký tự
    không dấu, không trùng."""
    out = {}
    used: set = set()
    for n in names:
        src = (rename_src or {}).get(n, "")
        u = VC.to_unicode_from(n, src) if src else n
        if shp:
            out[n] = VC.field_name_shp(u, used)
        else:
            cand = u
            k = 1
            while cand.lower() in {x.lower() for x in used}:
                cand = f"{u}_{k}"
                k += 1
            used.add(cand)
            out[n] = cand
    return out


def convert_in_place(layer, plans: list, rename: bool = False) -> dict:
    """Đổi giá trị (và tên trường nếu rename) ngay trên lớp trong MỘT lệnh hoàn tác. Trả {tên trường: số ô đã đổi}."""
    from qgis.core import QgsFeatureRequest, QgsVectorDataProvider

    caps = layer.dataProvider().capabilities()
    if not (caps & QgsVectorDataProvider.Capability.ChangeAttributeValues):
        raise ValueError("Lớp này không cho sửa giá trị (chỉ đọc): dùng “Lưu thành tệp mới”.")
    act = [p for p in plans if p.active]
    if not act and not rename:
        return {}
    if not layer.isEditable() and not layer.startEditing():
        raise ValueError("Không bật được chế độ sửa của lớp.")
    flds = layer.fields()
    idx = {p.name: flds.indexOf(p.name) for p in act}
    counts = {p.name: 0 for p in act}
    layer.beginEditCommand("Forest and Parcel Toolkit: chuyển mã chữ")
    try:
        req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(
            [i for i in idx.values() if i >= 0])
        for f in layer.getFeatures(req):
            changes = {}
            for p in act:
                i = idx[p.name]
                if i < 0:
                    continue
                v = f.attribute(i)
                nv = p.convert(v)
                if isinstance(v, str) and nv != v:
                    changes[i] = nv
                    counts[p.name] += 1
            if changes:
                layer.changeAttributeValues(f.id(), changes)
        if rename:
            names = flds.names()
            want = new_field_names(names, {n: VC.guess_value(n) for n in names if not n.isascii()})
            if caps & QgsVectorDataProvider.Capability.RenameAttributes:
                for old, new in want.items():
                    if new != old:
                        layer.renameAttribute(flds.indexOf(old), new)
        layer.endEditCommand()
    except Exception:
        layer.destroyEditCommand()
        raise
    return counts


def file_encoding(fmt: str, dsts: set) -> str:
    """Bảng mã ghi tệp: dạng cũ (TCVN3, VNI) → ISO-8859-1 giữ đúng byte; Windows-1258 → windows-1258; còn lại UTF-8."""
    if fmt in LEGACY_BYTES:
        if dsts & {"tcvn3", "vni"}:
            return "ISO-8859-1"
        if "cp1258" in dsts:
            return "windows-1258"
    return "UTF-8"


def value_for_file(v, p: FieldPlan, fenc: str):
    """Giá trị ghi tệp: Windows-1258 ghi chữ Unicode tổ hợp (GDAL tự đổi sang byte 1258)."""
    nv = p.convert(v)
    if isinstance(nv, str) and p.dst == "cp1258":
        return VC.to_composite(VC.from_cp1258(nv))
    return nv


def out_path_for(base: str, fmt: str) -> str:
    """Tệp ra = base + phần mở rộng của định dạng. 4.8.1: KHÔNG coi phần sau dấu chấm của tên là đuôi tệp — lớp tên
    “1. BD …” trước đây ra tệp “1.geojson”, và khi tệp đó đã có thì vòng tìm tên mới chạy mãi (QGIS “Not Responding”)."""
    ext = FORMATS[fmt][1]
    return base if base.lower().endswith(ext) else base + ext


def write_copy(source, fields, crs, wkb_type, plans: list, out_path: str, fmt: str, dst_crs=None,
               transform_context=None, rename: bool = False, layer_name: str = "", progress=None, cancel=None,
               total: int = 0) -> dict:
    """Ghi bản sao đã đổi chữ. source: QgsAbstractFeatureSource (an toàn trong luồng nền). Trả thống kê."""
    from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCoordinateTransformContext,
                           QgsFeature, QgsFeatureRequest, QgsField, QgsFields, QgsVectorFileWriter)

    driver, _ext, _lab = FORMATS[fmt]
    by_name = {p.name: p for p in plans}
    dsts = {p.dst for p in plans if p.active} or {"unicode"}
    fenc = file_encoding(fmt, dsts)
    names = [f.name() for f in fields]
    if rename or fmt == "shp":
        ren = new_field_names(names, {n: VC.guess_value(n) for n in names if rename and not n.isascii()},
                              shp=(fmt == "shp"))
    else:
        ren = {n: n for n in names}
    out_fields = QgsFields()
    keep_attrs = fmt != "dxf"  # DXF không có bảng thuộc tính: chỉ ghi hình
    text_names = set(text_fields_of(fields))
    if keep_attrs:
        for f in fields:
            nf = QgsField(f)
            nf.setName(ren.get(f.name(), f.name()))
            if fmt == "shp" and f.name() in text_names and (nf.length() <= 0 or nf.length() > 254):
                nf.setLength(254)
            out_fields.append(nf)
    if fmt in WGS84_ONLY:
        dst_crs = QgsCoordinateReferenceSystem("EPSG:4326")
    dst = dst_crs if (dst_crs is not None and dst_crs.isValid()) else crs
    opts = QgsVectorFileWriter.SaveVectorOptions()
    opts.driverName = driver
    opts.fileEncoding = fenc
    opts.layerName = layer_name or os.path.splitext(os.path.basename(out_path))[0]
    lo = []
    if fmt == "csv":
        lo += ["GEOMETRY=AS_WKT", "SEPARATOR=COMMA"] + (["WRITE_BOM=YES"] if fenc == "UTF-8" else [])
    if fmt == "geojson":
        lo += ["RFC7946=YES", "COORDINATE_PRECISION=7"]
    if fmt == "shp":
        lo += [f"ENCODING={'UTF-8' if fenc == 'UTF-8' else ('CP1258' if fenc == 'windows-1258' else 'ISO-8859-1')}"]
    opts.layerOptions = lo
    ctx = transform_context or QgsCoordinateTransformContext()
    w = QgsVectorFileWriter.create(out_path, out_fields, wkb_type, dst, ctx, opts)
    if w.hasError() != QgsVectorFileWriter.WriterError.NoError:
        raise IOError(w.errorMessage())
    ct = None
    if dst.isValid() and crs.isValid() and dst != crs:
        ct = QgsCoordinateTransform(crs, dst, ctx)
    counts = {p.name: 0 for p in plans}
    n = 0
    try:
        for f in source.getFeatures(QgsFeatureRequest()):
            if cancel is not None and cancel():
                raise InterruptedError()
            attrs = list(f.attributes())
            for i, nm in enumerate(names):
                p = by_name.get(nm)
                if p is not None and p.active and isinstance(attrs[i], str):
                    nv = value_for_file(attrs[i], p, fenc)
                    if nv != attrs[i]:
                        counts[nm] += 1
                    attrs[i] = nv
            nf = QgsFeature(out_fields)
            g = f.geometry()
            if ct is not None and g is not None and not g.isEmpty():
                g.transform(ct)
            nf.setGeometry(g)
            if keep_attrs:
                nf.setAttributes(attrs)
            w.addFeature(nf)
            n += 1
            if progress is not None and total and n % 200 == 0:
                progress(100.0 * n / total)
    finally:
        del w
    return {"features": n, "counts": counts, "encoding": fenc, "renamed": {k: v for k, v in ren.items() if k != v},
            "path": out_path}
