"""Chuyển mã chữ và lưu thành định dạng khác — phần chạy trên lớp QGIS.

- plan(): nhận bảng mã từng trường chữ (300 giá trị mẫu), số giá trị lẫn bảng mã.
- convert_in_place(): đổi tại chỗ trong MỘT lệnh hoàn tác (lớp vào chế độ sửa, bạn tự Lưu).
- WriteTask: ghi bản sao đã đổi ra GeoPackage, Shapefile (UTF-8 / Windows-1258 / byte TCVN3, VNI cho phần mềm cũ),
  GeoJSON (WGS 84), KML, CSV (UTF-8 có BOM), XLSX, MapInfo TAB, DXF; chạy nền, hủy được; lớp gốc không đổi.
"""
from __future__ import annotations

import locale
import os
import sys
from dataclasses import dataclass, field

from . import tcvn_input as TI
from . import vnconv as VC
from . import vnenc as V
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
DBF_MAX = 254                       # bytes a text field of a Shapefile or MapInfo table can hold at most
GROWS = {"nfd": 2, "cp1258": 2, "vni": 2, "viqr": 3}     # most characters one letter takes in these forms (others: 1)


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


def _codec(name: str | None, platform: str = sys.platform) -> str:
    """Python codec for an encoding name of QGIS / GDAL; "" when it holds every letter (UTF-8) or no encoding is given.
    A name Python does not know → "ascii": only unaccented letters are sure to survive."""
    key = (name or "").strip().lower()
    if key == "system" and platform == "win32":     # the ANSI code page, also when Python itself runs in UTF-8 mode
        key = "mbcs"
        try:
            "a".encode(key)
        except OSError:             # code page 65001 (UTF-8): Windows refuses the flags of this codec; it holds every letter
            return ""
    elif key == "system":
        key = locale.getpreferredencoding(False).lower()
    if key in ("", "utf-8", "utf8"):
        return ""
    return V.py_codec(key) or "ascii"


def save_encodings(layer) -> list:
    """[(name, Python codec)] the text goes through when QGIS saves the layer; [] when every letter can be stored.
    Measured with files in QGIS 3.34 and 4.4: a Shapefile / .dbf is written in the encoding of the provider (from the
    .cpg, else the language byte of the .dbf), other letters become “?”. A MapInfo table calls itself UTF-8 there, but
    GDAL recodes to the !charset of the .tab and drops the letters it lacks (Neutral or a charset GDAL does not know: bytes
    kept as they are). GeoPackage, GeoJSON… say UTF-8; memory layers and databases have no file encoding."""
    prov = layer.dataProvider()
    if layer.providerType() != "ogr":
        return []
    names = [prov.encoding()]
    if prov.storageType() == "MapInfo File":
        from . import pack as PK

        names.append(PK.CHARSET_ENC.get((PK.tab_header(PK.source_path(layer))["charset"] or "").lower(), ""))
    return [(n, _codec(n)) for n in names if _codec(n)]


def _loss(s: str, encs: list, width: int = 0) -> tuple | None:
    """What a file loses of a text: (letter, encoding name) for the first letter one of its encodings does not have,
    ("", "") when only the start fits in width bytes (0 = no limit), None when the whole text is stored."""
    for name, codec in encs:
        try:
            s.encode(codec)
        except UnicodeEncodeError:
            return next((c for c in s if not V._can_encode(c, codec)), s[:1]), name
    if 0 < width < 4 * len(s) and len(s.encode(encs[-1][1] if encs else "utf-8")) > width:
        return "", ""
    return None


def _tab_utf8(layer) -> bool:
    """This GDAL knows the charset UTF-8 of a MapInfo table (3.8 does not, 3.13 does): accented field names are kept."""
    from osgeo import gdal

    from . import pack as PK
    from .gdalnp import use_exceptions

    path = PK.source_path(layer)
    if (PK.tab_header(path)["charset"] or "").lower() != "utf-8":
        return False
    use_exceptions()
    try:
        ds = gdal.OpenEx(path, gdal.OF_VECTOR)          # the layer is only valid while ds is held
        return bool(ds.GetLayer(0).TestCapability("StringsAsUTF8"))
    except RuntimeError as e:
        _log_note("core.textconv:_tab_utf8", e)
        return False


def _check_storable(layer, todo: list, own: dict, new_names: list) -> None:
    """ValueError when saving the layer would lose letters of the converted values, todo = [(fid, {field index: text})], or
    of the new field names; called before anything is changed. own: {index: name} of the fields the file itself holds."""
    encs = save_encodings(layer)
    kind = layer.dataProvider().storageType() if layer.providerType() == "ogr" else ""
    tab = kind == "MapInfo File"
    shp = kind == "ESRI Shapefile"
    # MapInfo: GDAL garbles accented field names when it does not know the charset of the table
    name_encs = encs or ([("", "ascii")] if tab and new_names and not _tab_utf8(layer) else [])
    for n in new_names:
        if _loss(n, name_encs, 10 if shp else 31 if tab else 0):        # bytes a field name can have
            raise ValueError(f"Tệp không ghi được tên trường “{n}” nên chưa đổi gì, hãy dùng “Lưu thành tệp mới”.")
    flds = layer.fields()
    width = {i: flds.at(i).length() if tab else DBF_MAX for i in own} if tab or shp else {}
    if not encs and not width:
        return
    lost, cut = [], []
    for _fid, changes in todo:
        for i, v in changes.items():
            r = _loss(v, encs, width.get(i, 0)) if i in own else None
            if r is not None:
                (lost if r[0] else cut).append((i, r))
    if lost:
        i, (ch, enc) = lost[0]
        raise ValueError(f"Bảng mã {enc} của tệp không có chữ “{ch}” (trường {own[i]}), {len(lost)} ô sẽ mất chữ khi lưu "
                         "nên chưa đổi gì, hãy dùng “Lưu thành tệp mới”.")
    if cut:
        i = cut[0][0]
        raise ValueError(f"Trường {own[i]} chỉ chứa được {width[i]} byte, {len(cut)} ô sẽ bị cắt bớt chữ khi lưu nên chưa "
                         "đổi gì, hãy dùng “Lưu thành tệp mới”.")


def convert_in_place(layer, plans: list, rename: bool = False) -> dict:
    """Đổi giá trị (và tên trường nếu rename) ngay trên lớp trong MỘT lệnh hoàn tác. Trả {tên trường: số ô đã đổi}.
    Tệp của lớp không chứa được chữ sau khi đổi → ValueError, chưa đổi gì."""
    from qgis.core import QgsFeatureRequest, QgsVectorDataProvider

    caps = layer.dataProvider().capabilities()
    if not (caps & QgsVectorDataProvider.Capability.ChangeAttributeValues):
        raise ValueError("Lớp này không cho sửa giá trị (chỉ đọc): dùng “Lưu thành tệp mới”.")
    act = [p for p in plans if p.active]
    if not act and not rename:
        return {}
    flds = layer.fields()
    idx = {p.name: flds.indexOf(p.name) for p in act}
    counts = {p.name: 0 for p in act}
    origin = {i: ival(flds.fieldOrigin(i)) for i in idx.values() if i >= 0}     # 1, 3: the layer's own; 4: expression
    want = {}
    if rename and caps & QgsVectorDataProvider.Capability.RenameAttributes:
        names = flds.names()
        want = {k: v for k, v in new_field_names(names, {n: VC.guess_value(n) for n in names if not n.isascii()}).items()
                if k != v}
    todo = []
    req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(
        [i for i in idx.values() if i >= 0])
    for f in layer.getFeatures(req):
        changes = {}
        for p in act:
            i = idx[p.name]
            if i < 0 or origin[i] == 4:
                continue
            v = f.attribute(i)
            nv = p.convert(v)
            if isinstance(v, str) and nv != v:
                changes[i] = nv
        if changes:
            todo.append((f.id(), changes))
    _check_storable(layer, todo, {i: n for n, i in idx.items() if origin.get(i) in (1, 3)},
                    [new for old, new in want.items() if ival(flds.fieldOrigin(flds.indexOf(old))) in (1, 3)])
    if not layer.isEditable() and not layer.startEditing():
        raise ValueError("Không bật được chế độ sửa của lớp.")
    col = {i: n for n, i in idx.items()}
    layer.beginEditCommand(TI.CONVERT_TEXT)
    try:
        for fid, changes in todo:
            done = changes if layer.changeAttributeValues(fid, changes) else [
                i for i, nv in changes.items() if layer.changeAttributeValue(fid, i, nv)]
            for i in done:
                counts[col[i]] += 1
        for old, new in want.items():
            layer.renameAttribute(flds.indexOf(old), new)
        layer.endEditCommand()
    except Exception:
        layer.destroyEditCommand()
        raise
    # the guard that writes typed Unicode as TCVN3 before saving must leave this conversion alone
    to_tcvn = {n for p in act if p.dst == "tcvn3" for n in (p.name, want.get(p.name, p.name))}
    # a file that cannot store Unicode: only the cells written here are left alone, text typed later still needs the guard
    whole = not save_encodings(layer)
    moved = {n for p in act if p.dst != "tcvn3" for n in (p.name, want.get(p.name, p.name))}
    keep = {(fid, nv) for fid, changes in todo for i, nv in changes.items()
            if (col[i] in to_tcvn or not whole) and not nv.isascii()}
    TI.note_converted(layer.id(), layer.undoStack().index(), moved if whole else set(), to_tcvn, keep, moved)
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


def _text_length(length: int, p: FieldPlan | None, fmt: str) -> int:
    """Length of a text field in the copy. QGIS refuses the whole row when a text is longer than its field: make room for
    the forms that take more characters per letter."""
    grow = GROWS.get(p.dst, 1) if p is not None and p.active else 1
    if length <= 0 or grow == 1:
        return length
    return min(length * grow, DBF_MAX) if fmt == "shp" else length * grow


def _longest(source, names: list, by_name: dict, fenc: str, cancel) -> dict:
    """{field index: bytes its longest text takes in the copy}, for MapInfo: its fields count bytes, up to 3 a letter in
    UTF-8. Measured, not guessed: GDAL cannot read back a table whose rows are longer than 32 767 bytes."""
    from qgis.core import QgsFeatureRequest

    out: dict = {}
    for f in source.getFeatures(QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)):
        if cancel is not None and cancel():
            raise InterruptedError()
        for i, (nm, v) in enumerate(zip(names, f.attributes())):
            if isinstance(v, str):
                p = by_name.get(nm)
                nv = value_for_file(v, p, fenc) if p is not None and p.active else v
                out[i] = max(out.get(i, 0), len(nv.encode("utf-8", "replace")) if fenc == "UTF-8" else len(nv))
    return out


def write_copy(source, fields, crs, wkb_type, plans: list, out_path: str, fmt: str, dst_crs=None,
               transform_context=None, rename: bool = False, layer_name: str = "", progress=None, cancel=None,
               total: int = 0) -> dict:
    """Ghi bản sao đã đổi chữ. source: QgsAbstractFeatureSource (an toàn trong luồng nền). Trả thống kê: features = số
    đối tượng ghi được, refused = số đối tượng QGIS / GDAL từ chối, lost = số ô tệp mới không giữ đủ chữ."""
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
    code = _codec(fenc)
    encs = [(fenc, code)] if code else []
    width = {}                 # {index: bytes} of the text fields, for the formats that have a limit
    need = _longest(source, names, by_name, fenc, cancel) if fmt == "tab" else {}
    if keep_attrs:
        for i, f in enumerate(fields):
            nf = QgsField(f)
            nf.setName(ren.get(f.name(), f.name()))
            if f.name() in text_names:
                if fmt == "shp" and (nf.length() <= 0 or nf.length() > DBF_MAX):
                    nf.setLength(DBF_MAX)
                if fmt != "tab":
                    nf.setLength(_text_length(nf.length(), by_name.get(f.name()), fmt))
                elif nf.length() > 0:              # may be over DBF_MAX: GDAL then cuts the text, QGIS keeps the row
                    nf.setLength(max(nf.length(), need.get(i, 0)))
                if fmt in ("shp", "tab"):          # GDAL widens a Shapefile field by itself up to the limit
                    width[i] = min(nf.length(), DBF_MAX) if fmt == "tab" and nf.length() > 0 else DBF_MAX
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
    n = refused = lost = 0
    try:
        for f in source.getFeatures(QgsFeatureRequest()):
            if cancel is not None and cancel():
                raise InterruptedError()
            attrs = list(f.attributes())
            hit = []
            for i, nm in enumerate(names):
                p = by_name.get(nm)
                if p is not None and p.active and isinstance(attrs[i], str):
                    nv = value_for_file(attrs[i], p, fenc)
                    if nv != attrs[i]:
                        hit.append(nm)
                    attrs[i] = nv
            nf = QgsFeature(out_fields)
            g = f.geometry()
            if ct is not None and g is not None and not g.isEmpty():
                g.transform(ct)
            nf.setGeometry(g)
            if keep_attrs:
                nf.setAttributes(attrs)
            if w.addFeature(nf):
                n += 1
                for nm in hit:
                    counts[nm] += 1
                if encs or width:
                    lost += sum(1 for i, nm in enumerate(names) if keep_attrs and nm in text_names
                                and isinstance(attrs[i], str) and _loss(attrs[i], encs, width.get(i, 0)))
            else:
                refused += 1
                # errorMessage() quotes the refused value, maybe an ID number: only the code goes to the diagnostics
                _log_note("core.textconv:write_copy", msg=f"addFeature: {ival(w.hasError())}")
            if progress is not None and total and (n + refused) % 200 == 0:
                progress(100.0 * (n + refused) / total)
    finally:
        del w
    return {"features": n, "refused": refused, "lost": lost, "counts": counts, "encoding": fenc,
            "renamed": {k: v for k, v in ren.items() if k != v}, "path": out_path}
