"""Ranh hành chính NỘI BỘ của người dùng (một thư mục GeoJSON / GeoPackage / Shapefile / FlatGeobuf).

Plugin tự:
- chọn tệp tốt nhất cho mỗi cấp (tỉnh, xã): ưu tiên chữ Unicode hơn bản chữ TCVN3 cùng nội dung, GeoPackage hơn
  GeoJSON khi cùng bảng mã (đọc nhanh hơn), rồi tệp mới hơn;
- dựng MỘT bộ đệm GeoPackage gọn trong hồ sơ QGIS: tên Unicode chuẩn (NFC), tên không dấu, tên trước sáp nhập,
  hình đã sửa lỗi, chỉ mục không gian, lớp tỉnh rút gọn để hiện nhanh;
- tìm tức thì (không dấu, tên + tỉnh, mã, tên cũ trước sáp nhập), lấy hình, tìm xã của một vùng.

Tệp gốc chỉ được đọc, không bao giờ bị sửa. Bộ đệm đặt tên theo dấu vân tay của tệp nguồn (kích thước + thời điểm
sửa): tệp gốc đổi thì dựng tệp mới bên cạnh rồi chuyển sang, không ghi đè tệp đang mở (Windows khóa tệp đang mở).
Thư mục gốc tạm không có (ổ ngoài chưa cắm) thì vẫn dùng bộ đệm đã có.

Không phụ thuộc QGIS (chỉ dùng OGR).
"""
from __future__ import annotations

import dataclasses
import glob
import hashlib
import json
import os
import re
import time
import unicodedata
from dataclasses import dataclass, field

from osgeo import gdal, ogr, osr

from . import vnenc
from .vn_admin import fold
from .log import note as _log_note

INDEX_VERSION = 1
TINH, XA = 1, 2
LEVEL_WORD = {TINH: "tỉnh", XA: "xã"}
TABLE = {TINH: "tinh", XA: "xa"}
DISPLAY_TABLE = "tinh_hien_thi"
POINTER = "hien_hanh.json"
EXTS = (".gpkg", ".fgb", ".shp", ".geojson", ".json")
FORMAT_RANK = {".gpkg": 0, ".fgb": 1, ".shp": 2, ".geojson": 3, ".json": 4}
DISPLAY_TOLERANCE = 0.0005  # độ ≈ 55 m: lớp tỉnh để hiện cả nước cho nhẹ
SIMPLIFY_TOL = 1e-5  # độ ≈ 1,1 m: bỏ điểm thừa gần thẳng hàng. Đo trên ranh VN 2025 (300 xã ngẫu nhiên): lệch tối đa
#                      1,5 m, diện tích ±0,02 %, số điểm còn 51 %, bộ đệm 136 → 71 MB, vẫn hợp lệ
ORIGIN_PLUGIN, ORIGIN_FOLDER = "plugin", "thu_muc"  # ranh có sẵn trong plugin | ranh bạn nạp từ một thư mục
BUNDLE_NAME, BUNDLE_META = "ranh_vn.gpkg.xz", "ranh_vn.json"  # gói ranh đóng kèm plugin (thư mục data/)

# Tên trường hay gặp (so khớp sau khi bỏ dấu, bỏ ký tự không phải chữ / số)
F_NAME = {XA: ("ten_xa", "tenxa", "ten_px", "ten_phuong_xa", "ten_xa_phuong", "tenphuongxa", "tendvhc", "name_3",
               "ten", "name"),
          TINH: ("ten_tinh", "tentinh", "ten_tinh_thanh", "name_1", "ten", "name")}
F_CODE = {XA: ("ma_xa", "maxa", "ma_px", "ma_dvhc", "madvhc", "ma", "code"),
          TINH: ("ma_tinh", "matinh", "ma", "code")}
F_KIND = ("loai", "loai_dv", "loaidv", "phan_loai", "kieu", "type")
F_PROV_NAME = ("ten_tinh", "tentinh", "tinh", "name_1", "province")
F_PROV_CODE = ("ma_tinh", "matinh")
F_OLD = ("sap_nhap", "sapnhap", "truoc_sap_nhap", "gom", "thanh_lap_tu")
F_AREA = ("dtich_km2", "dien_tich_km2", "dientich_km2", "area_km2", "dtich")
F_LEVEL = ("cap", "level")

_NAME_XA = re.compile(r"\b(phuong|xa|xa phuong|phuong xa|commune|communes|ward|wards|cap ?2|xp)\b")
_NAME_TINH = re.compile(r"\b(tinh|tinh thanh|province|provinces|cap ?1)\b")
_NAME_TCVN3 = re.compile(r"(vntime|vn3|tcvn ?3|tcvn3|abc)")
_PAREN = re.compile(r"\([^)]*\)")
_PUNCT = re.compile(r"[^a-z0-9]+")
_PREFIX = re.compile(r"^(xa|phuong|dac khu|thi tran|tt|tinh|thanh pho|tp)\b\s*")
_KIND_PREFIX = re.compile(r"^(tp|thanh pho|tinh)\b\s*")
ALIASES = {"tphcm": "ho chi minh", "hcm": "ho chi minh", "sai gon": "ho chi minh", "saigon": "ho chi minh",
           "hn": "ha noi"}


class Cancelled(Exception):
    pass


def _key(s) -> str:
    return _PUNCT.sub("", fold(s or ""))


def norm(s) -> str:
    """Chuỗi so khớp: không dấu, chữ thường, dấu câu thành khoảng trắng, gộp khoảng trắng."""
    return " ".join(_PUNCT.sub(" ", fold(s or "")).split())


def _nfc(s) -> str:
    return unicodedata.normalize("NFC", "" if s is None else str(s)).strip()


def _pick(fields: list, cands: tuple) -> str | None:
    keys = {_key(f): f for f in fields}
    for c in cands:
        f = keys.get(_key(c))
        if f is not None:
            return f
    return None


# ------------------------------------------------------------------ chọn tệp nguồn
@dataclass
class SourceInfo:
    path: str
    level: int
    tcvn3: bool
    size: int
    mtime_ns: int
    fields: list = field(default_factory=list)
    reason: str = ""

    @property
    def ext(self) -> str:
        return os.path.splitext(self.path)[1].lower()

    def to_json(self) -> dict:
        return {"path": self.path, "level": self.level, "tcvn3": self.tcvn3, "size": self.size,
                "mtime_ns": self.mtime_ns}


def _peek_geojson(path: str, nbytes: int = 1 << 18) -> dict | None:
    """Thuộc tính của đối tượng đầu tiên trong tệp GeoJSON mà KHÔNG đọc cả tệp (tệp xã có thể vài trăm MB)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(nbytes).decode("utf-8", "ignore")
    except OSError:
        return None
    m = re.search(r'"properties"\s*:\s*\{', head)
    if not m:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(head[m.end() - 1:])
        return obj if isinstance(obj, dict) else None
    except ValueError:
        return None


def _peek_ogr(path: str, n: int = 20) -> tuple[list, list]:
    ds = ogr.Open(path)
    if ds is None or ds.GetLayerCount() == 0:
        return [], []
    lyr = ds.GetLayer(0)
    defn = lyr.GetLayerDefn()
    fields = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
    rows = []
    lyr.ResetReading()
    for _ in range(n):
        f = lyr.GetNextFeature()
        if f is None:
            break
        rows.append({k: f.GetField(k) for k in fields})
    return fields, rows


def _level_from_fields(fields: list, rows: list) -> int | None:
    lv = _pick(fields, F_LEVEL)
    if lv and rows:
        vals = {r.get(lv) for r in rows}
        if vals <= {1, "1"}:
            return TINH
        if vals <= {2, "2"}:
            return XA
    if _pick(fields, ("ten_xa", "tenxa", "ma_xa", "maxa", "ten_px", "ma_px", "name_3")):
        return XA
    if _pick(fields, ("ten_tinh", "tentinh", "ma_tinh", "matinh", "name_1")):
        return TINH
    return None


def _real_unicode_vn(s: str) -> bool:
    """Có chữ Việt Unicode mà chữ TCVN3 (mỗi ký tự 1 byte, đọc ra Latin-1) không thể sinh ra: ơ ư đ ă ạ ố…"""
    return any(0x100 <= ord(c) <= 0x24F or 0x1E00 <= ord(c) <= 0x1EFF for c in s)


def inspect_file(path: str) -> SourceInfo | None:
    """Nhận cấp (tỉnh / xã) và bảng mã của một tệp ranh. None nếu không phải tệp ranh dùng được."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in EXTS:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    base = norm(os.path.splitext(os.path.basename(path))[0].replace(".geojson", ""))
    if ext in (".geojson", ".json"):
        props = _peek_geojson(path)
        if props is None:
            return None
        fields, rows = list(props.keys()), [props]
    else:
        try:
            fields, rows = _peek_ogr(path)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.admin_index:inspect_file", _td_e)
            return None
        if not fields:
            return None
    by_name_xa, by_name_tinh = bool(_NAME_XA.search(base)), bool(_NAME_TINH.search(base))
    level = _level_from_fields(fields, rows)
    reason = "theo trường"
    if level is None:
        if by_name_xa and not by_name_tinh:
            level, reason = XA, "theo tên tệp"
        elif by_name_tinh and not by_name_xa:
            level, reason = TINH, "theo tên tệp"
    if level is None:
        return None
    name_f = _pick(fields, F_NAME[level])
    if name_f is None:
        return None
    sample = " ".join(str(r.get(name_f) or "") for r in rows) + " " + " ".join(
        str(r.get(f) or "") for r in rows for f in fields if isinstance(r.get(f), str))
    tcvn3 = bool(_NAME_TCVN3.search(base)) or vnenc.looks_tcvn3(sample)
    if tcvn3 and _real_unicode_vn(sample):
        tcvn3 = False  # có chữ Việt Unicode thật (ngoài vùng 1 byte) thì không phải TCVN3
    return SourceInfo(os.path.abspath(path), level, tcvn3, int(st.st_size), int(st.st_mtime_ns), fields, reason)


def scan_folder(folder: str) -> tuple[dict, list]:
    """(tệp được chọn theo cấp {TINH: SourceInfo, XA: SourceInfo}, mọi tệp ranh tìm thấy). Quét thư mục và một cấp
    thư mục con. Thứ tự ưu tiên mỗi cấp: Unicode trước TCVN3 → GeoPackage / FlatGeobuf / Shapefile trước GeoJSON →
    tệp mới hơn."""
    if not folder or not os.path.isdir(folder):
        return {}, []
    paths = []
    for pat in ("*", os.path.join("*", "*")):
        paths += [p for p in glob.glob(os.path.join(folder, pat)) if os.path.isfile(p)]
    found = [s for s in (inspect_file(p) for p in sorted(set(paths))) if s is not None]
    chosen = {}
    for lv in (TINH, XA):
        cands = [s for s in found if s.level == lv]
        if cands:
            cands.sort(key=lambda s: (s.tcvn3, FORMAT_RANK.get(s.ext, 9), -s.mtime_ns, s.path))
            chosen[lv] = cands[0]
    return chosen, found


def signature(chosen: dict) -> str:
    raw = json.dumps({"v": INDEX_VERSION, "src": {str(k): v.to_json() for k, v in sorted(chosen.items())}},
                     sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()


# ------------------------------------------------------------------ đơn vị hành chính
@dataclass(frozen=True)
class Unit:
    level: int
    fid: int
    code: str
    name: str
    kind: str
    prov_code: str
    province: str
    old: str
    area_km2: float | None
    name_n: str
    prov_n: str
    old_n: tuple
    prov_alt: tuple = ()  # tên tỉnh cũ trước sáp nhập (không dấu), để gõ 'tân an long an' vẫn ra

    @property
    def key(self) -> str:
        return f"{self.level}:{self.code or self.fid}"

    def _named(self, lower: bool) -> str:
        if _KIND_PREFIX.match(norm(self.name)):  # tên đã có 'TP.' / 'Tỉnh' ở đầu
            return self.name
        k = self.kind or LEVEL_WORD[self.level]
        if lower:
            k = k[:1].lower() + k[1:]
        return f"{k} {self.name}".strip()

    def title(self) -> str:
        """Dòng trong danh sách: 'Xã An Khánh — Hà Nội'."""
        t = self._named(False)
        return f"{t} — {self.province}" if self.level == XA and self.province else t

    def label(self) -> str:
        """Tên vùng: 'xã An Khánh, Hà Nội' / 'tỉnh Gia Lai'."""
        t = self._named(True)
        return f"{t}, {self.province}" if self.level == XA and self.province else t

    def old_names(self) -> list:
        return [n for n in (_nfc(_PAREN.sub("", x)) for x in (self.old or "").split(",")) if n]


@dataclass
class Hit:
    unit: Unit
    rank: float
    note: str = ""


def _kind_default(level: int) -> str:
    return "Xã" if level == XA else "Tỉnh"


def _clean_province(name: str) -> str:
    return _KIND_PREFIX.sub("", norm(name)).strip()


def _make_unit(level, fid, code, name, kind, prov_code, province, old, area) -> Unit:
    name, province, kind, old = _nfc(name), _nfc(province), _nfc(kind) or _kind_default(level), _nfc(old)
    old_n = tuple(n for n in (norm(_PAREN.sub("", x)) for x in old.split(",")) if n)
    name_n = norm(name)
    if level == TINH:
        name_n = _clean_province(name) or name_n
    try:
        area = float(area) if area not in (None, "") else None
    except (TypeError, ValueError):
        area = None
    return Unit(level, int(fid), _nfc(code), name, kind, _nfc(prov_code), province, old, area, name_n,
                _clean_province(province), old_n)


# ------------------------------------------------------------------ dựng bộ đệm
def _wgs84() -> osr.SpatialReference:
    s = osr.SpatialReference()
    s.ImportFromEPSG(4326)
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s


def _polygonal(g):
    """Chỉ giữ phần vùng (MultiPolygon) của hình; None nếu không còn gì."""
    if g is None or g.IsEmpty():
        return None
    t = ogr.GT_Flatten(g.GetGeometryType())
    if t == ogr.wkbPolygon:
        return ogr.ForceToMultiPolygon(g)
    if t == ogr.wkbMultiPolygon:
        return g
    if t == ogr.wkbGeometryCollection:
        out = ogr.Geometry(ogr.wkbMultiPolygon)
        for i in range(g.GetGeometryCount()):
            p = _polygonal(g.GetGeometryRef(i))
            if p is not None:
                for j in range(p.GetGeometryCount()):
                    out.AddGeometry(p.GetGeometryRef(j))
        return out if out.GetGeometryCount() else None
    return None


def fix_geometry(g):
    """Hình hợp lệ (sửa tự cắt), dạng MultiPolygon 2D."""
    if g is None:
        return None
    g = g.Clone()
    g.FlattenTo2D()
    if not g.IsValid():
        try:
            g2 = g.MakeValid()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.admin_index:fix_geometry", _td_e)
            g2 = None
        if g2 is None or g2.IsEmpty():
            g2 = g.Buffer(0)
        g = g2
    return _polygonal(g)


@dataclass
class BuildResult:
    path: str
    signature: str
    counts: dict
    seconds: float
    sources: dict
    fixed: int = 0
    skipped: int = 0


FIELDS = (("ma", ogr.OFTString), ("ten", ogr.OFTString), ("loai", ogr.OFTString), ("ma_tinh", ogr.OFTString),
          ("ten_tinh", ogr.OFTString), ("ten_kd", ogr.OFTString), ("ten_cu", ogr.OFTString),
          ("ten_cu_kd", ogr.OFTString), ("dtich_km2", ogr.OFTReal), ("cap", ogr.OFTInteger))


def _create_layer(ds, name: str, srs):
    lyr = ds.CreateLayer(name, srs, ogr.wkbMultiPolygon, options=["GEOMETRY_NAME=geom", "FID=fid",
                                                                    "SPATIAL_INDEX=YES"])
    for n, t in FIELDS:
        lyr.CreateField(ogr.FieldDefn(n, t))
    return lyr


def _text(src_feat, fname: str | None, tcvn3: bool) -> str:
    if not fname:
        return ""
    v = src_feat.GetField(fname)
    if v is None:
        return ""
    s = str(v)
    if tcvn3 and vnenc.looks_tcvn3(s):
        s = vnenc.to_unicode(s)
    return _nfc(s)


def build(folder: str, cache_dir: str, progress=None, cancel=None, origin: str = ORIGIN_FOLDER) -> BuildResult:
    """Dựng bộ đệm từ thư mục. progress(phần trăm 0–100, chữ), cancel() → True để dừng (ném Cancelled).
    Ghi ra tệp mới đặt tên theo dấu vân tay rồi mới chuyển con trỏ hien_hanh.json (an toàn khi tệp cũ đang mở).
    Cảnh báo hình tự cắt của GDAL được tắt (hình lỗi được sửa và đếm trong BuildResult.fixed)."""
    gdal.PushErrorHandler("CPLQuietErrorHandler")  # theo luồng: chỉ tắt cho việc dựng này
    try:
        return _build(folder, cache_dir, progress, cancel, origin)
    finally:
        gdal.PopErrorHandler()


def _build(folder: str, cache_dir: str, progress=None, cancel=None, origin: str = ORIGIN_FOLDER) -> BuildResult:
    t0 = time.time()
    chosen, _found = scan_folder(folder)
    if not chosen:
        raise ValueError("Không thấy tệp ranh tỉnh / xã nào (GeoJSON, GeoPackage, Shapefile, FlatGeobuf) trong "
                         f"thư mục {folder}")
    sig = signature(chosen)
    os.makedirs(cache_dir, exist_ok=True)
    out = os.path.join(cache_dir, f"ranh_{sig[:12]}.gpkg")
    for p in glob.glob(os.path.join(cache_dir, "tam_*.gpkg*")):  # sót lại từ lần dựng bị ngắt (tắt QGIS giữa chừng)
        try:
            os.remove(p)
        except OSError:
            pass
    tmp = os.path.join(cache_dir, f"tam_{sig[:12]}.gpkg")
    drv = ogr.GetDriverByName("GPKG")
    ds = drv.CreateDataSource(tmp)
    if ds is None:
        raise OSError(f"Không tạo được tệp bộ đệm {tmp}")
    srs = _wgs84()
    counts, fixed, skipped = {}, 0, 0
    weights = {lv: max(1, s.size) for lv, s in chosen.items()}
    done_w, total_w = 0, sum(weights.values())

    def report(frac_in_level, lv, msg):
        if progress is not None:
            progress(min(99.0, 100.0 * (done_w + frac_in_level * weights[lv]) / total_w), msg)

    try:
        for lv in (TINH, XA):
            src = chosen.get(lv)
            if src is None:
                continue
            word = LEVEL_WORD[lv]
            report(0.0, lv, f"Đọc ranh {word}: {os.path.basename(src.path)}")
            sds = ogr.Open(src.path)
            if sds is None:
                raise OSError(f"Không mở được {src.path}")
            sl = sds.GetLayer(0)
            defn = sl.GetLayerDefn()
            fields = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
            m = {"name": _pick(fields, F_NAME[lv]), "code": _pick(fields, F_CODE[lv]), "kind": _pick(fields, F_KIND),
                 "pcode": _pick(fields, F_PROV_CODE), "pname": _pick(fields, F_PROV_NAME) if lv == XA else None,
                 "old": _pick(fields, F_OLD), "area": _pick(fields, F_AREA)}
            ssrs = sl.GetSpatialRef()
            tr = None
            if ssrs is not None:
                ssrs = ssrs.Clone()
                ssrs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                if not ssrs.IsSame(srs):
                    tr = osr.CoordinateTransformation(ssrs, srs)
            n_total = max(1, sl.GetFeatureCount())
            ol = _create_layer(ds, TABLE[lv], srs)
            odefn = ol.GetLayerDefn()
            ds.StartTransaction()
            n = 0
            sl.ResetReading()
            while True:
                f = sl.GetNextFeature()
                if f is None:
                    break
                if cancel is not None and n % 50 == 0 and cancel():
                    raise Cancelled()
                g = f.GetGeometryRef()
                if g is None:
                    skipped += 1
                    continue
                g = g.Clone()
                if tr is not None:
                    g.Transform(tr)
                valid = g.IsValid()
                g = fix_geometry(g)
                if g is None:
                    skipped += 1
                    continue
                if not valid:
                    fixed += 1
                if SIMPLIFY_TOL:
                    gs = g.SimplifyPreserveTopology(SIMPLIFY_TOL)
                    gs = fix_geometry(gs) if gs is not None else None
                    if gs is not None and not gs.IsEmpty():
                        g = gs
                name = _text(f, m["name"], src.tcvn3)
                if not name:
                    skipped += 1
                    continue
                o = ogr.Feature(odefn)
                o.SetField("ma", _text(f, m["code"], False))
                o.SetField("ten", name)
                o.SetField("loai", _text(f, m["kind"], src.tcvn3) or _kind_default(lv))
                o.SetField("ma_tinh", _text(f, m["pcode"], False))
                o.SetField("ten_tinh", _text(f, m["pname"], src.tcvn3) if lv == XA else name)
                o.SetField("ten_kd", norm(name))
                old = _text(f, m["old"], src.tcvn3)
                o.SetField("ten_cu", old)
                o.SetField("ten_cu_kd", " | ".join(norm(_PAREN.sub("", x)) for x in old.split(",") if x.strip()))
                if m["area"] and f.GetField(m["area"]) not in (None, ""):
                    try:
                        o.SetField("dtich_km2", float(f.GetField(m["area"])))
                    except (TypeError, ValueError):
                        pass
                o.SetField("cap", lv)
                o.SetGeometryDirectly(g)
                ol.CreateFeature(o)
                n += 1
                if n % 100 == 0:
                    report(n / n_total, lv, f"Ranh {word}: {n}/{n_total}")
            ds.CommitTransaction()
            counts[lv] = n
            sds = None
            if lv == TINH:  # lớp tỉnh rút gọn để hiện cả nước cho nhẹ
                dl = _create_layer(ds, DISPLAY_TABLE, srs)
                ddefn = dl.GetLayerDefn()
                ds.StartTransaction()
                ol.ResetReading()
                for f in ol:
                    g = f.GetGeometryRef().SimplifyPreserveTopology(DISPLAY_TOLERANCE)
                    g = _polygonal(g) if g is not None else None
                    if g is None:
                        continue
                    o = ogr.Feature(ddefn)
                    for fname, _t in FIELDS:
                        o.SetField(fname, f.GetField(fname))
                    o.SetGeometryDirectly(g)
                    dl.CreateFeature(o)
                ds.CommitTransaction()
            done_w += weights[lv]
        meta = ds.CreateLayer("chi_muc", None, ogr.wkbNone)
        meta.CreateField(ogr.FieldDefn("khoa", ogr.OFTString))
        meta.CreateField(ogr.FieldDefn("gia_tri", ogr.OFTString))
        # names only: make_bundle() gives this file to other computers (the full paths are in the local pointer file)
        srcs = {str(k): {**s.to_json(), "path": os.path.basename(s.path)} for k, s in chosen.items()}
        for k, v in (("phien_ban", str(INDEX_VERSION)), ("dau_van_tay", sig),
                     ("thu_muc", os.path.basename(os.path.abspath(folder))),
                     ("nguon", json.dumps(srcs, ensure_ascii=False))):
            o = ogr.Feature(meta.GetLayerDefn())
            o.SetField("khoa", k)
            o.SetField("gia_tri", v)
            meta.CreateFeature(o)
        ds.FlushCache()
        ds = None
    except BaseException:
        ds = None
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    if os.path.exists(out):
        try:
            os.remove(out)
        except OSError:  # tệp cùng tên đang mở (cùng dấu vân tay): giữ tệp cũ, nội dung như nhau
            os.remove(tmp)
            tmp = None
    if tmp is not None:
        os.replace(tmp, out)
    secs = time.time() - t0
    info = {"file": os.path.basename(out), "signature": sig, "folder": os.path.abspath(folder),
            "built_at": time.strftime("%Y-%m-%d %H:%M:%S"), "seconds": round(secs, 1),
            "counts": {str(k): v for k, v in counts.items()}, "fixed": fixed, "skipped": skipped,
            "sources": {str(k): s.to_json() for k, s in chosen.items()}, "version": INDEX_VERSION,
            "origin": origin}
    _write_pointer(cache_dir, info)
    cleanup(cache_dir, keep=os.path.basename(out))
    return BuildResult(out, sig, counts, secs, {k: s for k, s in chosen.items()}, fixed, skipped)


def _write_pointer(cache_dir: str, info: dict) -> None:
    ptr = os.path.join(cache_dir, POINTER)
    with open(ptr + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(info, fh, ensure_ascii=False, indent=1)
    os.replace(ptr + ".tmp", ptr)


# ------------------------------------------------------------------ gói ranh đóng kèm plugin
def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def make_bundle(folder: str, data_dir: str, progress=None) -> dict:
    """Đóng ranh của một thư mục thành gói kèm plugin (data/ranh_vn.gpkg.xz + ranh_vn.json): dựng bộ đệm như lúc nạp
    thư mục (tên chuẩn, hình rút gọn ~1 m, chỉ mục không gian) rồi nén xz. Dùng khi phát hành plugin."""
    import lzma
    import shutil
    import tempfile

    tmpc = tempfile.mkdtemp(prefix="ranh_goi_")
    try:
        r = build(folder, tmpc, progress, origin=ORIGIN_PLUGIN)
        os.makedirs(data_dir, exist_ok=True)
        out = os.path.join(data_dir, BUNDLE_NAME)
        with open(r.path, "rb") as fi, lzma.open(out + ".tmp", "wb", preset=6) as fo:
            shutil.copyfileobj(fi, fo, 1 << 20)
        os.replace(out + ".tmp", out)

        def src(s: SourceInfo) -> dict:
            return {"path": os.path.basename(s.path), "size": s.size,
                    "ngay_sua": time.strftime("%Y-%m-%d", time.localtime(s.mtime_ns / 1e9))}

        meta = {"version": INDEX_VERSION, "file": BUNDLE_NAME, "sha256": _sha256(out), "bytes": os.path.getsize(out),
                "gpkg_bytes": os.path.getsize(r.path), "counts": {str(k): v for k, v in r.counts.items()},
                "fixed": r.fixed, "tolerance_deg": SIMPLIFY_TOL, "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "sources": {str(k): src(s) for k, s in r.sources.items()}}
        with open(os.path.join(data_dir, BUNDLE_META), "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=1)
        return meta
    finally:
        shutil.rmtree(tmpc, ignore_errors=True)


def bundle_info(data_dir: str) -> dict | None:
    """Thông tin gói ranh kèm plugin, hoặc None (plugin không kèm gói / gói khác phiên bản lược đồ)."""
    try:
        with open(os.path.join(data_dir, BUNDLE_META), encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, ValueError, TypeError):
        return None
    path = os.path.join(data_dir, str(meta.get("file") or BUNDLE_NAME))
    if meta.get("version") != INDEX_VERSION or not os.path.isfile(path):
        return None
    meta["path"] = path
    return meta


def install_bundle(data_dir: str, cache_dir: str, cancel=None) -> dict:
    """Giải nén gói ranh kèm plugin vào bộ đệm (kiểm mã SHA-256 và số đơn vị trước khi dùng). Trả con trỏ mới."""
    import lzma

    t0 = time.time()
    meta = bundle_info(data_dir)
    if meta is None:
        raise ValueError("Chưa có gói ranh xã / tỉnh (thiếu ranh_vn.json hoặc ranh_vn.gpkg.xz): nạp gói dữ liệu riêng "
                         "hoặc nạp ranh từ thư mục của bạn.")
    os.makedirs(cache_dir, exist_ok=True)
    for p in glob.glob(os.path.join(cache_dir, "tam_*.gpkg*")):
        try:
            os.remove(p)
        except OSError:
            pass
    sha = str(meta["sha256"])
    tmp = os.path.join(cache_dir, f"tam_{sha[:12]}.gpkg")
    h = hashlib.sha256()
    dec = lzma.LZMADecompressor()
    try:
        with open(meta["path"], "rb") as fi, open(tmp, "wb") as fo:
            while True:
                if cancel is not None and cancel():
                    raise Cancelled()
                chunk = fi.read(1 << 20)
                if not chunk:
                    break
                h.update(chunk)
                fo.write(dec.decompress(chunk))
        if h.hexdigest() != sha or not dec.eof:
            raise ValueError("Gói ranh bị hỏng (sai mã kiểm tra). Nạp lại gói dữ liệu riêng.")
        ds = ogr.Open(tmp)
        got = {str(lv): (ds.GetLayerByName(TABLE[lv]).GetFeatureCount() if ds and ds.GetLayerByName(TABLE[lv]) else 0)
               for lv in (TINH, XA)}
        ds = None
        want = {str(lv): int(meta.get("counts", {}).get(str(lv), 0)) for lv in (TINH, XA)}
        if got != want:
            raise ValueError(f"Gói ranh trong plugin không đủ đơn vị ({got} ≠ {want}). Cài lại plugin.")
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    out = os.path.join(cache_dir, f"ranh_{sha[:12]}.gpkg")
    if os.path.exists(out):
        try:
            os.remove(out)
        except OSError:  # cùng gói, tệp đang mở: giữ tệp cũ (nội dung như nhau)
            os.remove(tmp)
            tmp = None
    if tmp is not None:
        os.replace(tmp, out)
    info = {"file": os.path.basename(out), "signature": "plugin:" + sha, "origin": ORIGIN_PLUGIN, "bundle_sha": sha,
            "folder": "", "built_at": meta.get("built_at", ""), "seconds": round(time.time() - t0, 1),
            "counts": meta.get("counts", {}), "fixed": meta.get("fixed", 0), "skipped": 0,
            "sources": meta.get("sources", {}), "version": INDEX_VERSION}
    _write_pointer(cache_dir, info)
    cleanup(cache_dir, keep=os.path.basename(out))
    return info


def plan(cache_dir: str, data_dir: str) -> tuple:
    """Việc cần làm lúc khởi động: ('install', lý do) = giải nén gói ranh kèm plugin; ('none', lý do) = giữ nguyên.
    Ranh bạn đã nạp từ thư mục thì giữ, không tự thay."""
    info = read_pointer(cache_dir)
    b = bundle_info(data_dir)
    if info is not None and info.get("origin") == ORIGIN_FOLDER:
        return "none", "đang dùng ranh nạp từ thư mục"
    if b is None:
        return "none", "plugin không kèm gói ranh" + ("" if info else "; chưa có ranh")
    if info is None:
        return "install", "chưa có ranh trên máy này"
    if info.get("origin") != ORIGIN_PLUGIN:  # bộ đệm của 1.7.1 (dựng từ thư mục, chưa ghi nguồn gốc)
        return "install", "chuyển sang ranh có sẵn trong plugin"
    if info.get("bundle_sha") != b.get("sha256"):
        return "install", "plugin có bản ranh mới"
    return "none", "ranh có sẵn trong plugin đã sẵn sàng"


def cleanup(cache_dir: str, keep: str) -> None:
    """Xóa các bộ đệm cũ (bỏ qua tệp đang mở — lần sau xóa)."""
    for p in glob.glob(os.path.join(cache_dir, "ranh_*.gpkg*")):
        base = os.path.basename(p)
        if base.split(".gpkg")[0] + ".gpkg" != keep:  # giữ cả -wal / -shm của tệp đang dùng
            try:
                os.remove(p)
            except OSError:
                pass


def read_pointer(cache_dir: str) -> dict | None:
    try:
        with open(os.path.join(cache_dir, POINTER), encoding="utf-8") as fh:
            info = json.load(fh)
    except (OSError, ValueError):
        return None
    if info.get("version") != INDEX_VERSION:
        return None
    if not os.path.isfile(os.path.join(cache_dir, str(info.get("file", "")))):
        return None
    return info


def needs_build(folder: str, cache_dir: str) -> tuple[bool, str]:
    """(cần dựng lại?, lý do). Thư mục không truy cập được mà đã có bộ đệm → không dựng (dùng bộ đệm cũ)."""
    info = read_pointer(cache_dir)
    if not folder:
        return False, "chưa chọn thư mục ranh"
    if not os.path.isdir(folder):
        return False, ("không thấy thư mục ranh, dùng bộ đệm đã có" if info else "không thấy thư mục ranh")
    chosen, _ = scan_folder(folder)
    if not chosen:
        return False, "thư mục không có tệp ranh tỉnh / xã"
    if info is None:
        return True, "chưa có bộ đệm"
    if info.get("signature") != signature(chosen):
        return True, "tệp ranh đã đổi"
    if os.path.normcase(os.path.abspath(info.get("folder", ""))) != os.path.normcase(os.path.abspath(folder)):
        return True, "đổi thư mục ranh"
    return False, "bộ đệm còn mới"


# ------------------------------------------------------------------ đọc bộ đệm
def read_units(ds) -> list:
    """Mọi đơn vị (không đọc hình) của một bộ đệm đã mở; gắn tên tỉnh cũ trước sáp nhập cho từng xã."""
    out = []
    for lv in (TINH, XA):
        lyr = ds.GetLayerByName(TABLE[lv])
        if lyr is None:
            continue
        lyr.SetIgnoredFields(["OGR_GEOMETRY"])
        lyr.ResetReading()
        for f in lyr:
            out.append(_make_unit(lv, f.GetFID(), f.GetField("ma"), f.GetField("ten"), f.GetField("loai"),
                                  f.GetField("ma_tinh"), f.GetField("ten_tinh"), f.GetField("ten_cu"),
                                  f.GetField("dtich_km2")))
        lyr.SetIgnoredFields([])
    alt = {}
    for u in out:
        if u.level == TINH:
            alt[u.code] = tuple(o for o in u.old_n if o != u.name_n)
            alt[u.name_n] = alt[u.code]
    if alt:
        out = [dataclasses.replace(u, prov_alt=alt.get(u.prov_code) or alt.get(u.prov_n) or ())
               if u.level == XA else u for u in out]
    return out


def read_units_file(path: str) -> list:
    """Như read_units nhưng tự mở / đóng tệp (dùng ở luồng nền)."""
    ds = ogr.Open(path) if path else None
    try:
        return read_units(ds) if ds is not None else []
    finally:
        ds = None


class AdminIndex:
    """Đọc bộ đệm ranh (dùng ở luồng chính). Tên nạp một lần (vài nghìn dòng, không có hình); hình đọc theo fid."""

    def __init__(self, cache_dir: str):
        self.cache_dir = cache_dir
        self.info = None
        self._ds = None
        self._units = None
        self._by_fid = {}
        self._by_key = {}
        self.reload()

    # ---- vòng đời
    def reload(self):
        self.close()
        self.info = read_pointer(self.cache_dir)
        self._units = None

    def close(self):
        self._ds = None
        self._units = None
        self._by_fid, self._by_key = {}, {}

    @property
    def path(self) -> str | None:
        return os.path.join(self.cache_dir, self.info["file"]) if self.info else None

    def ready(self) -> bool:
        return self.info is not None

    def origin(self) -> str:
        """'plugin' (ranh có sẵn trong plugin) · 'thu_muc' (bạn nạp từ thư mục) · '' (bộ đệm cũ chưa ghi)."""
        return str((self.info or {}).get("origin") or "")

    def counts(self) -> dict:
        c = (self.info or {}).get("counts", {})
        return {TINH: int(c.get(str(TINH), 0)), XA: int(c.get(str(XA), 0))}

    def describe(self) -> str:
        if not self.info:
            return "Chưa có chỉ mục ranh."
        c = self.counts()
        parts = []
        if c[TINH]:
            parts.append(f"{c[TINH]} tỉnh")
        if c[XA]:
            parts.append(f"{c[XA]:,} xã / phường / đặc khu".replace(",", "."))
        try:
            mb = os.path.getsize(self.path) / 1048576
        except OSError:
            mb = 0
        return f"{' · '.join(parts)} · lập {self.info.get('built_at', '?')} · {mb:.0f} MB"

    def _open(self):
        if self._ds is None and self.path:
            self._ds = ogr.Open(self.path)
        return self._ds

    def layer(self, level: int):
        ds = self._open()
        return ds.GetLayerByName(TABLE[level]) if ds is not None else None

    # ---- tên
    def units(self) -> list:
        if self._units is None:
            ds = self._open()
            self.adopt(read_units(ds) if ds is not None else [])
        return self._units

    def adopt(self, units: list) -> None:
        """Nhận danh sách tên đã nạp sẵn (ở luồng nền) cho đúng tệp bộ đệm hiện hành."""
        self._units = list(units)
        self._by_fid = {(u.level, u.fid): u for u in self._units}
        self._by_key = {u.key: u for u in self._units}

    def by_key(self, key: str) -> Unit | None:
        self.units()
        return self._by_key.get(key)

    def provinces(self) -> list:
        return sorted((u for u in self.units() if u.level == TINH), key=lambda u: u.name_n)

    def communes_of(self, prov: Unit | str) -> list:
        code = prov.code if isinstance(prov, Unit) else str(prov)
        name = prov.name_n if isinstance(prov, Unit) else ""
        return sorted((u for u in self.units() if u.level == XA and ((code and u.prov_code == code) or
                                                                       (name and u.prov_n == name))),
                      key=lambda u: (u.kind != "Xã", u.name_n))

    # ---- tìm
    def search(self, query: str, limit: int = 30, level: int | None = None, recent=()) -> list:
        return search(self.units(), query, limit=limit, level=level, recent=recent)

    # ---- hình
    def geometry(self, unit: Unit):
        lyr = self.layer(unit.level)
        if lyr is None:
            return None
        f = lyr.GetFeature(unit.fid)
        if f is None or f.GetGeometryRef() is None:
            return None
        return f.GetGeometryRef().Clone()

    def union(self, units: list):
        geoms = [g for g in (self.geometry(u) for u in units) if g is not None]
        if not geoms:
            return None
        if len(geoms) == 1:
            return geoms[0]
        u = geoms[0]
        for g in geoms[1:]:
            u = u.Union(g)
        return fix_geometry(u)

    def overlap(self, geom_wgs84, level: int = XA, max_units: int = 300) -> list:
        """[(Unit, phần của vùng nằm trong đơn vị 0..1)] giảm dần. Dùng chỉ mục không gian của bộ đệm."""
        lyr = self.layer(level)
        if lyr is None or geom_wgs84 is None or geom_wgs84.IsEmpty():
            return []
        self.units()
        gdal.PushErrorHandler("CPLQuietErrorHandler")
        try:
            g = fix_geometry(geom_wgs84) or geom_wgs84
        finally:
            gdal.PopErrorHandler()
        area = g.GetArea()
        if area <= 0:
            return []
        minx, maxx, miny, maxy = g.GetEnvelope()
        lyr.SetSpatialFilterRect(minx, miny, maxx, maxy)
        out = []
        try:
            lyr.ResetReading()
            for f in lyr:
                gg = f.GetGeometryRef()
                if gg is None or not gg.Intersects(g):
                    continue
                inter = gg.Intersection(g)
                share = inter.GetArea() / area if inter is not None else 0.0
                u = self._by_fid.get((level, f.GetFID()))
                if u is not None and share > 0:
                    out.append((u, share))
                if len(out) >= max_units:
                    break
        finally:
            lyr.SetSpatialFilter(None)
        out.sort(key=lambda x: -x[1])
        return out

    def units_at(self, points, level: int = XA) -> list:
        """[Unit | None] chứa từng điểm (lon, lat) — tra theo chỉ mục không gian."""
        lyr = self.layer(level)
        if lyr is None:
            return [None] * len(points)
        self.units()
        out = []
        pt = ogr.Geometry(ogr.wkbPoint)
        try:
            for lon, lat in points:
                pt.SetPoint_2D(0, float(lon), float(lat))
                lyr.SetSpatialFilterRect(float(lon), float(lat), float(lon), float(lat))
                lyr.ResetReading()
                hit = None
                for f in lyr:
                    g = f.GetGeometryRef()
                    if g is not None and g.Contains(pt):
                        hit = self._by_fid.get((level, f.GetFID()))
                        break
                out.append(hit)
        finally:
            lyr.SetSpatialFilter(None)
        return out

    def place_label(self, geom_wgs84) -> str | None:
        """Tên nơi chốn ngắn cho một vùng: 'xã Ba Chẽ, Quảng Ninh' · '3 xã: A, B, C (Quảng Ninh)'."""
        ov = [(u, s) for u, s in self.overlap(geom_wgs84) if s >= 0.005]
        if not ov:
            return None
        if ov[0][1] >= 0.8 or len(ov) == 1:
            return ov[0][0].label()
        provs = []
        for u, _s in ov:
            if u.province not in provs:
                provs.append(u.province)
        names = ", ".join(u.name for u, _s in ov[:3]) + ("…" if len(ov) > 3 else "")
        where = provs[0] if len(provs) == 1 else ", ".join(provs[:2]) + ("…" if len(provs) > 2 else "")
        return f"{len(ov)} xã: {names} ({where})"


def search(units: list, query: str, limit: int = 30, level: int | None = None, recent=()) -> list:
    """[Hit] xếp hạng: trùng tên → tên + tỉnh → đầu tên → đủ từ của tên (+ từ của tỉnh, mọi thứ tự) → chứa trong tên
    → mã → tên cũ trước sáp nhập. Gõ 'xã / phường / đặc khu…' hoặc 'tỉnh / tp…' ở đầu để ưu tiên loại đó."""
    q = norm(query)
    if not q:
        return []
    hint, hint_kind = None, None
    m = _PREFIX.match(q)
    if m and q[m.end():].strip():
        word = m.group(1)
        hint = TINH if word in ("tinh", "thanh pho", "tp") else XA
        hint_kind = {"xa": "xa", "phuong": "phuong", "dac khu": "dac khu", "tinh": "tinh",
                     "thanh pho": "thanh pho", "tp": "thanh pho"}.get(word)
        q = q[m.end():].strip()
    for a_, b_ in ALIASES.items():
        q = re.sub(rf"\b{re.escape(a_)}\b", b_, q)
    tokens = q.split()
    recent = list(recent or ())
    hits = []
    for u in units:
        if level is not None and u.level != level:
            continue
        r, note = _rank(u, q, tokens)
        if r is None:
            continue
        if hint is not None and u.level != hint:
            r += 10
        elif hint_kind is not None and norm(u.kind) != hint_kind:
            r += 0.05
        if u.key in recent:
            r -= 0.5 + 0.01 * (len(recent) - recent.index(u.key))
        hits.append(Hit(u, r, note))
    hits.sort(key=lambda h: (h.rank, h.unit.level != XA, len(h.unit.name), h.unit.prov_n, h.unit.name_n))
    return hits[:limit]


def _all_prefix(tokens: list, words: list) -> bool:
    return all(any(w.startswith(t) for w in words) for t in tokens)


def _covers(tokens: list, nt: list, pt: list) -> bool:
    """Mỗi từ gõ là đầu một từ của tên hoặc của tỉnh, và MỌI từ của tên đều được gõ tới (khỏi khớp vu vơ kiểu
    'dong la' → 'B’Lao, Lâm Đồng')."""
    used = set()
    for t in tokens:
        hit = next((i for i, w in enumerate(nt) if i not in used and w.startswith(t)), None)
        if hit is not None:
            used.add(hit)
        elif not any(w.startswith(t) for w in pt):
            return False
    return len(used) == len(nt)


def _rank(u: Unit, q: str, tokens: list) -> tuple:
    name = u.name_n
    if not name:
        return None, ""
    if q == name:
        return 0.0, ""
    if q.isdigit() and u.code:
        if u.code == q or u.code.lstrip("0") == q.lstrip("0"):
            return 0.1, f"mã {u.code}"
    nt, pt = name.split(), u.prov_n.split()
    pts = [pt] + [p.split() for p in u.prov_alt]
    if len(tokens) > len(nt) and tokens[:len(nt)] == nt and any(_all_prefix(tokens[len(nt):], p) for p in pts):
        return 0.2, ""
    if name.startswith(q):
        return 1.0, ""
    for i, o in enumerate(u.old_n):
        if o == q:
            olds = u.old_names()
            return 1.5, f"gồm {olds[i] if i < len(olds) else o}"
    if any(_covers(tokens, nt, p) for p in pts):
        return 2.0, ""
    if len(q) >= 3 and q in name:
        return 3.0, ""
    if q.isdigit() and u.code and u.code.startswith(q):
        return 3.5, f"mã {u.code}"
    olds = None
    for i, o in enumerate(u.old_n):
        ot = o.split()
        if len(tokens) > len(ot) and tokens[:len(ot)] == ot and any(_all_prefix(tokens[len(ot):], p) for p in pts):
            olds = olds or u.old_names()
            return 4.0, f"gồm {olds[i] if i < len(olds) else o}"
    for i, o in enumerate(u.old_n):
        if o.startswith(q):
            olds = olds or u.old_names()
            return 4.5, f"gồm {olds[i] if i < len(olds) else o}"
    if len(q) >= 4:
        for i, o in enumerate(u.old_n):
            if q in o:
                olds = olds or u.old_names()
                return 5.0, f"gồm {olds[i] if i < len(olds) else o}"
    return None, ""
