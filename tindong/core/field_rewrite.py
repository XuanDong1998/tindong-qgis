"""Sửa cấu trúc trường của bảng MapInfo (.TAB) AN TOÀN: làm trên BẢN CHÉP, kiểm từng lô, rồi mới thay tệp
gốc. Không bao giờ để GDAL sửa cấu trúc ngay trên tệp QGIS đang mở.

Nguyên nhân (mã GDAL 3.8, mitab_datfile.cpp — thêm / xóa / đổi / xếp trường): GDAL ghi tệp .DAT mới thành
“….dat.tmp”, XÓA tệp .DAT gốc rồi ĐỔI TÊN tệp tạm — không kiểm kết quả hai bước đó. Windows không cho xóa / đổi tên
tệp đang mở ở nơi khác (QGIS mở nhiều kết nối tới cùng tệp, MapInfo đang mở bảng, phần mềm đồng bộ…): khi đó .TAB đã
khai cấu trúc MỚI còn .DAT vẫn cấu trúc CŨ (hoặc còn lại ….dat.tmp) → không đọc được bảng nữa (số lô “-2”). Tái hiện
được bằng cách giả lập luật tệp của Windows (tests/winlock.c).

Cách làm (chỉ bảng MapInfo gốc — Shapefile / GeoPackage GDAL sửa ngay trong tệp, không xóa / đổi tên tệp):
1) lớp còn thay đổi chưa lưu → dừng (hộp hỏi lưu trước); chương trình khác (MapInfo…) đang mở bảng → dừng, báo tên;
2) chép các tệp của bảng vào _td_saoluu/<tên>_sua_truong_<giờ>/ — chỉ GDAL của plugin mở bản chép này;
3) sửa trên bản chép: xóa trường, đổi tên (hai bước qua tên tạm), đổi độ dài chữ (giữ nguyên byte), đổi kiểu qua
   trường tạm (giá trị chuyển như bản xem trước), thêm trường (chép / biểu thức), xếp thứ tự đúng như bảng trong hộp.
   Hình (.MAP / .ID) không đụng; mã lô (fid, kể cả hàng đã xóa chờ đóng gói) giữ nguyên; tệp .TAB giữ các dòng khác
   của bản gốc (siêu dữ liệu MapInfo), chỉ thay khối khai báo trường;
4) kiểm bản chép với tệp gốc: cùng dãy lô, hình trùng từng byte, kiểu vẽ trùng, trường giữ lại trùng khít (trường chữ
   so cả byte trong tệp .DAT — không phụ thuộc bảng mã), trường đổi / thêm đúng giá trị đã tính; sai một chỗ là bỏ,
   tệp gốc không bị đụng;
5) thay tệp gốc bằng bản chép (các lớp QGIS chuyển tạm sang bản sao tệp gốc để nhả tệp; đổi tên từng tệp, lỗi giữa
   chừng thì trả lại tệp gốc); tệp gốc trước khi sửa giữ ở _td_saoluu/<tên>_truoc_khi_sua_truong_<giờ>/ — nút Hoàn lại;
6) đọc lại bảng trên đĩa: đủ số lô, không đủ thì tự trả tệp gốc.
Khôi phục bảng hỏng (vd sau lần lưu lỗi bằng bản cũ): liệt kê các bản sao lưu đọc được trong _td_saoluu, thay vào như
bước 5; tệp hỏng (cả ….dat.tmp) dời vào _td_saoluu/<tên>_hong_<giờ>/, không xóa.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import struct
import time
from dataclasses import dataclass, field

from qgis.core import (QgsExpression, QgsExpressionContext, QgsExpressionContextUtils, QgsFeatureRequest, QgsProject,
                       QgsProviderRegistry, QgsVectorLayer)
from qgis.PyQt.QtCore import QDate, QDateTime, QTime

from . import edit_guard as EG
from . import fieldops as FO
from . import pack as PK
from .log import note as _log_note

WAIT_S = 8.0                # chờ QGIS nhả tệp gốc khi thay (lượt vẽ / chỉ mục đang đọc)
LONG_WAIT_S = 130.0         # không chương trình nào khác giữ tệp mà vẫn chưa thay được: kết nối đọc cũ của QGIS (lớp đã
#                             gỡ khỏi dự án / vừa đổi bộ lọc) — QGIS đóng kết nối nhàn rỗi theo nhịp 60 giây (tối đa ~2 phút)
TAG_WORK = "sua_truong"
TAG_OLD = "truoc_khi_sua_truong"
TAG_BROKEN = "hong"
TAG_UNDO = "truoc_khi_hoan_lai"
KIND_TEXT = {"truoc_luu": "trước khi lưu", TAG_OLD: "trước khi sửa trường", TAG_UNDO: "trước khi hoàn lại",
             "truoc_khi_don": "trước khi Dọn lớp", TAG_BROKEN: "tệp hỏng (giữ để đối chiếu)"}
_STAMP = re.compile(r"_(\d{8})_(\d{6})(?:_\d+)?$")
_FIELDS_LINE = re.compile(r"^\s*Fields\s+(\d+)\s*$", re.I)
_VERSION_LINE = re.compile(r"^\s*!version\s+(\d+)\s*$", re.I)


# ---------------------------------------------------------------- nguồn
def src_path(layer) -> str:
    """Đường dẫn tệp của lớp (đúng chữ hoa / thường như lớp lưu), cả khi lớp đang hỏng (không đọc được)."""
    p = ""
    try:
        parts = QgsProviderRegistry.instance().decodeUri(layer.providerType() or "ogr", layer.source()) or {}
        p = str(parts.get("path") or "")
    except Exception as e:  # noqa: BLE001
        _log_note("core.field_rewrite:src_path", e)
    if not p:
        p = (layer.source() or "").split("|")[0]
    return p if p and os.path.isfile(p) else ""


def _key(path: str) -> str:
    return os.path.normcase(os.path.realpath(path)) if path else ""


def twins(layer, project=None) -> list:
    """Các lớp KHÁC trong dự án đọc cùng tệp với lớp này — kể cả lớp đang hỏng (để nhả tệp khi thay)."""
    k = _key(src_path(layer))
    out = []
    if not k:
        return out
    for lyr in (project or QgsProject.instance()).mapLayers().values():
        try:
            if lyr is layer or lyr.id() == layer.id() or not isinstance(lyr, QgsVectorLayer):
                continue
            if (lyr.providerType() or "") == "ogr" and _key(src_path(lyr)) == k:
                out.append(lyr)
        except RuntimeError:
            continue
    return out


def support(layer) -> tuple[str, str]:
    """('tab', '') bảng MapInfo gốc → sửa trên bản chép; ('', lý do) bảng .tab không làm được an toàn; ('', '') định dạng
    khác → sửa trong bộ đệm của QGIS như trước (GeoPackage, Shapefile… GDAL sửa ngay trong tệp)."""
    try:
        if (layer.providerType() or "") != "ogr":
            return "", ""
    except Exception as e:  # noqa: BLE001
        _log_note("core.field_rewrite:support", e)
        return "", ""
    p = src_path(layer)
    if not p.lower().endswith(".tab"):
        return "", ""
    h = PK.tab_header(p)
    if not h["native"]:
        return "", "tệp .tab không phải bảng MapInfo gốc (seamless / raster / DBF) — dùng Xuất bản sao"
    return "tab", ""


def local_root(path: str) -> str:
    """_td_saoluu NGAY CẠNH bảng (cùng ổ: đổi tên tệp vào chỗ tệp gốc được) — '' nếu thư mục chứa bảng không ghi được."""
    d = os.path.join(os.path.dirname(path), "_td_saoluu")
    try:
        os.makedirs(d, exist_ok=True)
        probe = os.path.join(d, ".td_ghi_thu")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return d
    except OSError:
        return ""


def _retry_err(e: OSError) -> bool:
    """Lỗi do tệp đang bị giữ (thử lại có ích) — khác lỗi khác ổ đĩa / mất tệp (thử lại vô ích)."""
    import errno

    if isinstance(e, PermissionError):
        return True
    return getattr(e, "errno", None) in (errno.EACCES, errno.EBUSY, errno.EPERM, errno.EEXIST) or \
        getattr(e, "winerror", None) in (5, 32, 33)


def _stem(path: str) -> str:
    return os.path.splitext(os.path.basename(path))[0]


def _new_folder(root: str, stem: str, tag: str) -> str:
    base = os.path.join(root, f"{EG._safe_name(stem)}_{tag}_{time.strftime('%Y%m%d_%H%M%S')}")
    d, k = base, 2
    while os.path.exists(d):
        d, k = f"{base}_{k}", k + 1
    os.makedirs(d)
    return d


def _copy_table(src: str, folder: str) -> str:
    """Chép mọi tệp của bảng vào thư mục (giữ tên). Trả đường dẫn tệp .tab của bản chép."""
    main = ""
    for f in PK._files(src):
        tgt = os.path.join(folder, os.path.basename(f))
        shutil.copy2(f, tgt)
        if f.lower().endswith(".tab"):
            main = tgt
    if not main:
        raise OSError("không thấy tệp .tab của bảng")
    return main


def _drop(folder: str):
    """Bỏ thư mục làm việc / bản chép tạm (phẳng). Lớp vừa nhả tệp — chờ một chút nếu còn bị giữ."""
    if folder and os.path.isdir(folder):
        PK._drop_folder(folder, wait_s=2.0)


# ---------------------------------------------------------------- GDAL (mở xong là đóng)
def _gdal():
    from osgeo import gdal, ogr

    from .gdalnp import use_exceptions

    use_exceptions()
    return gdal, ogr


def _open(path: str, update: bool = False):
    gdal, _ogr = _gdal()
    return gdal.OpenEx(path, gdal.OF_VECTOR | (gdal.OF_UPDATE if update else gdal.OF_READONLY))


def readable(path: str) -> int:
    """Số lô GDAL đọc được, đọc cả bảng thuộc tính (-1: không mở / đọc được)."""
    ds = lyr = f = None
    try:
        ds = _open(path)
        if ds is None:
            return -1
        lyr = ds.GetLayer(0)
        lyr.SetIgnoredFields(["OGR_GEOMETRY", "OGR_STYLE"])
        n = 0
        lyr.ResetReading()
        f = lyr.GetNextFeature()
        while f is not None:
            n += 1
            f = lyr.GetNextFeature()
        return n
    except Exception as e:  # noqa: BLE001
        _log_note("core.field_rewrite:readable", e)
        return -1
    finally:
        f = lyr = ds = None


def _fields(path: str) -> list:
    ds = lyr = None
    try:
        ds = _open(path)
        lyr = ds.GetLayer(0)
        d = lyr.GetLayerDefn()
        return [d.GetFieldDefn(i).GetName() for i in range(d.GetFieldCount())]
    finally:
        lyr = ds = None


# ---------------------------------------------------------------- kế hoạch
@dataclass
class Job:
    plan: object = None
    order: list = field(default_factory=list)          # tên trường cuối, đúng thứ tự trong hộp
    widen: list = field(default_factory=list)          # [Spec] chữ → chữ, đổi độ dài: đổi tại chỗ, giữ nguyên byte
    retype: list = field(default_factory=list)         # [Spec] đổi kiểu / số lẻ: qua trường tạm
    renames: dict = field(default_factory=dict)        # tên gốc → tên mới (kể cả trùng tên cũ / khác hoa thường)
    adds: list = field(default_factory=list)           # [Spec]
    deletes: list = field(default_factory=list)        # [tên gốc]
    aliases: dict = field(default_factory=dict)
    reorder: bool = False
    values: dict = field(default_factory=dict)         # tên cuối → {fid: giá trị}
    lines: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    cut: dict = field(default_factory=dict)            # tên gốc → độ dài mới (đổi độ dài chữ)
    personal: set = field(default_factory=set)         # trường cá nhân: không hiện giá trị trong thông báo

    def empty_data(self) -> bool:
        return not (self.deletes or self.widen or self.retype or self.renames or self.adds or self.reorder)

    def all_renames(self) -> dict:
        out = dict(self.renames)
        out.update({s.orig: s.name for s in self.retype if s.name != s.orig})
        return out


def make_job(layer, specs: list, personal: set | None = None, src: str = "") -> Job:
    """Phương án sửa trên bản chép. src: tệp .tab — chỉ các trường có trong tệp được sửa / xếp (trường ảo, trường nối
    của lớp không nằm trong tệp: chỉ đổi bí danh được)."""
    p = FO.plan(layer, specs, personal)
    job = Job(plan=p, deletes=list(p.deletes), aliases=dict(p.aliases), errors=list(p.errors),
              personal=set(personal or ()))
    cur = {s.orig: s for s in FO.specs_of(layer)}
    in_file = None
    if src:
        try:
            in_file = {n.lower() for n in _fields(src)}
        except Exception as e:  # noqa: BLE001
            _log_note("core.field_rewrite:make_job", e)
            job.errors.append("GDAL không đọc được danh sách trường của tệp — dùng Khôi phục bản sao lưu")
            return job
        for s in specs:
            if s.new or s.orig.lower() in in_file:
                continue
            old = cur.get(s.orig)
            if s.delete or (old is not None and (s.name != old.name or s.kind != old.kind or s.length != old.length
                                                 or s.precision != old.precision)):
                job.errors.append(f"{s.orig} là trường ảo / trường nối của lớp (không nằm trong tệp) — sửa trong "
                                  "Thuộc tính lớp")
    for s in p.retypes:
        old = cur.get(s.orig)
        if old is not None and s.kind == old.kind == "text":
            job.widen.append(s)
            if s.name != s.orig:
                job.renames[s.orig] = s.name
        else:
            job.retype.append(s)
    job.renames.update(p.renames)
    retyped = {s.orig for s in job.retype}
    for sp in p.swaps:                          # bản chép: đổi tên hai bước, không cần trường tạm
        if sp.orig not in retyped:
            job.renames[sp.orig] = sp.name
    job.adds = list(p.adds)
    job.order = [s.name for s in specs if not s.delete and (s.new or in_file is None or s.orig.lower() in in_file)]
    ren = job.all_renames()
    kept_now = [n for n in layer.fields().names() if n not in job.deletes and (in_file is None or n.lower() in in_file)]
    now_final = [ren.get(n, n) for n in kept_now] + [s.name for s in job.adds]
    job.reorder = [n.lower() for n in now_final] != [n.lower() for n in job.order]
    # dòng việc / cảnh báo cho đường bản chép (không có “trường chuyển xuống cuối bảng”, không có Ctrl+Z)
    for n in job.deletes:
        job.lines.append(f"Xóa trường {n}")
    for s in job.widen:
        old = cur[s.orig]
        job.lines.append(f"Đổi độ dài {s.orig}: {old.length} → {s.length}" + (f", tên mới {s.name}" if s.name != s.orig
                                                                               else ""))
    for s in job.retype:
        c = p.conversions.get(s.orig)
        job.lines.append(f"Đổi kiểu {s.orig} → {FO.KINDS.get(s.kind, s.kind)}{FO._size(s)}"
                         + (f", tên mới {s.name}" if s.name != s.orig else "") + (f" ({c.text()})" if c else ""))
    for a, b in job.renames.items():
        if not any(s.orig == a for s in job.widen):
            job.lines.append(f"Đổi tên {a} → {b}")
    for s in job.adds:
        src = f", chép từ {s.copy_of}" if s.copy_of else (f", điền bằng {s.fill_expr}" if s.fill_expr else "")
        job.lines.append(f"Thêm trường {s.name} ({FO.KINDS.get(s.kind, s.kind)}{FO._size(s)}{src})")
    if job.reorder:
        job.lines.append("Xếp lại thứ tự trường đúng như bảng trong hộp")
    for n, a in job.aliases.items():
        job.lines.append(f"Bí danh {n}: “{a}”" if a else f"Bỏ bí danh {n}")
    for w in p.warnings:
        if "xuống cuối bảng" in w or "Xuất bản sao theo thứ tự" in w:
            continue
        job.warnings.append(w.replace("(Ctrl+Z trước khi Lưu lớp để lấy lại)", "(nút Hoàn lại trả về bản trước khi sửa)"))
    for s in job.widen:
        old = cur[s.orig]
        if s.length < old.length:
            c = p.conversions.get(s.orig)
            if c and c.truncated:
                job.warnings.append(f"{s.orig}: {c.truncated} ô dài hơn {s.length} ký tự sẽ bị cắt bớt")
    if not job.empty_data():
        job.warnings.append("MapInfo: sửa trên bản chép, kiểm từng lô rồi mới thay tệp; tệp trước khi sửa giữ trong "
                            "_td_saoluu (nút Hoàn lại)")
    return job


def _reader_layer(layer, src: str):
    """Lớp đọc giá trị gốc: chính lớp, hoặc (lớp có bộ lọc) một lớp tạm không lọc cùng tệp — để không lô nào bị bỏ."""
    try:
        if not (layer.subsetString() or "").strip():
            return layer, False
    except Exception as e:  # noqa: BLE001
        _log_note("core.field_rewrite:_reader_layer", e)
        return layer, False
    tmp = QgsVectorLayer(src, layer.name(), "ogr")
    if not tmp.isValid():
        raise RuntimeError("không mở được bảng để đọc giá trị (lớp đang lọc)")
    tmp.setCrs(layer.crs())
    return tmp, True


def compute_values(layer, job: Job, src: str) -> dict:
    """Giá trị cho trường đổi kiểu / trường mới, tính trên bảng GỐC (theo fid, mọi lô kể cả ngoài bộ lọc) như bản xem
    trước của hộp. Biểu thức viết bằng tên mới (đổi trong cùng lượt) được đổi về tên gốc để tính."""
    out: dict = {}
    if not (job.retype or job.adds):
        return out
    rd, own = _reader_layer(layer, src)
    try:
        flds = rd.fields()
        names_low = {n.lower() for n in flds.names()}
        back = {b: a for a, b in job.all_renames().items() if b.lower() not in names_low}
        exprs, errs = {}, {}
        ctx = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
        need_geom = False
        for s in job.adds:
            if s.fill_expr:
                e = QgsExpression(FO._rename_in_expr(s.fill_expr, back) if back else s.fill_expr)
                if e.hasParserError():
                    raise RuntimeError(f"biểu thức của {s.name} lỗi — {e.parserErrorString()}")
                e.prepare(ctx)
                exprs[s.name] = e
                errs[s.name] = 0
                need_geom = need_geom or e.needsGeometry()
        req = QgsFeatureRequest()
        if not need_geom:
            req.setFlags(QgsFeatureRequest.Flag.NoGeometry)
        for s in job.retype + job.adds:
            out[s.name] = {}
        idx = {s.name: flds.indexOf(s.orig) for s in job.retype}
        idx.update({s.name: flds.indexOf(s.copy_of) for s in job.adds if s.copy_of})
        as_is = {s.name for s in job.adds if s.copy_of and FO.like(layer, s) is not None}
        if any(i < 0 for i in idx.values()):
            raise RuntimeError("không thấy trường nguồn trong bảng")
        for f in rd.getFeatures(req):
            fid = int(f.id())
            for s in job.retype:
                out[s.name][fid] = FO.convert(f.attribute(idx[s.name]), s.kind, s.length, s.precision)[0]
            if exprs:
                ctx.setFeature(f)
            for s in job.adds:
                if s.copy_of:
                    v = f.attribute(idx[s.name])
                    v = v if s.name in as_is else FO.convert(v, s.kind, s.length, s.precision)[0]
                elif s.name in exprs:
                    e = exprs[s.name]
                    r = e.evaluate(ctx)
                    if e.hasEvalError():
                        errs[s.name] += 1
                        v = None
                    else:
                        v = FO.convert(r, s.kind, s.length, s.precision)[0]
                else:
                    v = None
                out[s.name][fid] = v
        for n, k in errs.items():
            if k:
                job.warnings.append(f"{n}: biểu thức lỗi ở {k} lô → để trống")
    finally:
        if own:
            release([rd])          # đóng kết nối của lớp tạm ngay (không thì QGIS giữ tệp thêm 1 phút)
            del rd
    return out


# ---------------------------------------------------------------- sửa bản chép bằng GDAL
_OGR_KIND = {"text": "OFTString", "int": "OFTInteger", "int64": "OFTInteger64", "real": "OFTReal", "date": "OFTDate",
             "bool": "OFTInteger", "datetime": "OFTDateTime", "time": "OFTTime"}


def _field_defn(s, layer, name: str = ""):
    _gdal_, ogr = _gdal()
    qf = FO.make_field(s, "tab", layer)
    fd = ogr.FieldDefn(name or s.name, getattr(ogr, _OGR_KIND[s.kind]))
    if s.kind == "bool":
        fd.SetSubType(ogr.OFSTBoolean)
    width, prec = int(qf.length()), int(qf.precision())
    if s.kind == "real" and prec > 0 and width > 0 and FO.like(layer, s) is not None:
        width += 1                       # QGIS leaves out the decimal point: 12.34 does not fit in 4.2
        if width > 20:                   # joined from another file type; MapInfo: 20 at most, else a floating point field
            width = prec = 0
    if s.kind in ("text", "real") and width > 0:
        fd.SetWidth(width)
    if s.kind == "real" and prec > 0:
        fd.SetPrecision(prec)
    return fd


def _ogr_value(v, kind: str):
    if v is None:
        return None
    try:
        if v.isNull():
            return None
    except (AttributeError, TypeError):
        pass
    if isinstance(v, QTime):
        return v.toString("HH:mm:ss.zzz")
    if isinstance(v, QDateTime):
        if kind == "datetime":
            return v.toString("yyyy/MM/dd HH:mm:ss.zzz")
        v = v.date()
    if isinstance(v, QDate):
        return v.toString("yyyy/MM/dd") if v.isValid() else None
    if isinstance(v, (dt.datetime, dt.date)):
        return v.strftime("%Y/%m/%d")
    if kind == "bool":
        return 1 if bool(v) else 0
    return v


def _idx(lyr, name: str) -> int:
    d = lyr.GetLayerDefn()
    for i in range(d.GetFieldCount()):
        if d.GetFieldDefn(i).GetName().lower() == name.lower():
            return i
    raise RuntimeError(f"bản chép không có trường {name}")


def _names(lyr) -> list:
    d = lyr.GetLayerDefn()
    return [d.GetFieldDefn(i).GetName() for i in range(d.GetFieldCount())]


def _free_name(lyr, prefix: str) -> str:
    have = {n.lower() for n in _names(lyr)}
    k = 1
    while f"{prefix}{k}".lower() in have:
        k += 1
    return f"{prefix}{k}"


def _rename(lyr, old: str, new: str):
    _gdal_, ogr = _gdal()
    i = _idx(lyr, old)
    fd = ogr.FieldDefn(new, lyr.GetLayerDefn().GetFieldDefn(i).GetType())
    if lyr.AlterFieldDefn(i, fd, ogr.ALTER_NAME_FLAG) != 0:
        raise RuntimeError(f"không đổi được tên {old} → {new}")


def _fill(lyr, name: str, values: dict, kind: str):
    i = _idx(lyr, name)
    f = None
    try:
        for fid, v in values.items():
            v = _ogr_value(v, kind)
            if v is None and kind != "time":             # a new time field starts as 00:00:00, the others start empty
                continue
            f = lyr.GetFeature(fid)
            if f is None:
                raise RuntimeError(f"bản chép không có lô fid {fid}")
            if v is None:
                f.UnsetField(i)
            else:
                f.SetField(i, v)
            if lyr.SetFeature(f) != 0:
                raise RuntimeError(f"không ghi được {name} cho lô fid {fid}")
    finally:
        f = None


def transform_copy(path: str, job: Job, layer) -> None:
    """Sửa cấu trúc trên bản chép (chỉ GDAL của plugin mở tệp này). Đóng tệp khi xong, cả khi lỗi."""
    _gdal_, ogr = _gdal()
    ds = lyr = None
    try:
        ds = _open(path, update=True)
        if ds is None:
            raise OSError("GDAL không mở được bản chép để sửa")
        lyr = ds.GetLayer(0)
        for n in job.deletes:
            if lyr.DeleteField(_idx(lyr, n)) != 0:
                raise RuntimeError(f"không xóa được trường {n}")
        tmp_names = {}
        for old in job.renames:                                # đổi tên bước 1: về tên tạm (không đụng tên trùng)
            t = _free_name(lyr, "td_r")
            _rename(lyr, old, t)
            tmp_names[old] = t
        for s in job.widen:                                    # chữ → chữ: đổi độ dài tại chỗ, giữ nguyên byte
            cur = tmp_names.get(s.orig, s.orig)
            fd = ogr.FieldDefn(cur, ogr.OFTString)
            job.cut[s.orig] = int(FO.make_field(s, "tab", layer).length())
            fd.SetWidth(job.cut[s.orig])
            if lyr.AlterFieldDefn(_idx(lyr, cur), fd, ogr.ALTER_WIDTH_PRECISION_FLAG) != 0:
                raise RuntimeError(f"không đổi được độ dài {s.orig}")
        for s in job.retype:                                   # đổi kiểu: trường tạm → ghi giá trị → xóa cũ → đặt tên
            t = _free_name(lyr, "td_t")
            if lyr.CreateField(_field_defn(s, layer, t)) != 0:
                raise RuntimeError(f"không thêm được trường tạm cho {s.orig}")
            _fill(lyr, t, job.values.get(s.name, {}), s.kind)
            if lyr.DeleteField(_idx(lyr, s.orig)) != 0:
                raise RuntimeError(f"không xóa được trường cũ {s.orig}")
            _rename(lyr, t, s.name)
        for old, t in tmp_names.items():                       # đổi tên bước 2
            _rename(lyr, t, job.renames[old])
        for s in job.adds:
            if lyr.CreateField(_field_defn(s, layer)) != 0:
                raise RuntimeError(f"không thêm được trường {s.name}")
            vals = job.values.get(s.name)
            if vals:
                _fill(lyr, s.name, vals, s.kind)
        now = [n.lower() for n in _names(lyr)]
        want = [n.lower() for n in job.order]
        if now != want:
            if sorted(now) != sorted(want):
                raise RuntimeError("bộ trường sau khi sửa (" + ", ".join(_names(lyr)) + ") khác bảng trong hộp")
            if lyr.ReorderFields([now.index(n) for n in want]) != 0:
                raise RuntimeError("không xếp lại được thứ tự trường")
        lyr.SyncToDisk()
    finally:
        lyr = ds = None


def keep_tab_text(orig_tab: str, new_tab: str) -> bool:
    """Giữ nguyên các dòng khác của tệp .tab gốc (khối begin_metadata của MapInfo, mô tả…): GDAL viết lại .tab chỉ còn
    phần đầu tối thiểu. Lấy tệp gốc, thay khối “Fields N” + N dòng trường bằng khối của bản chép, nâng “!version” nếu
    GDAL nâng. Đọc / ghi theo byte (không đổi bảng mã). Không chắc cấu trúc → để nguyên tệp GDAL viết, trả False."""
    try:
        with open(orig_tab, "rb") as fh:
            old = fh.read().decode("latin-1")
        with open(new_tab, "rb") as fh:
            new = fh.read().decode("latin-1")
    except OSError as e:
        _log_note("core.field_rewrite:keep_tab_text", e)
        return False

    def block(lines):
        for i, ln in enumerate(lines):
            m = _FIELDS_LINE.match(ln.rstrip("\r\n"))
            if m:
                j = i + 1 + int(m.group(1))
                body = lines[i + 1:j]
                if len(body) == int(m.group(1)) and all(x.rstrip().endswith(";") for x in body):
                    return i, j
                return None
        return None

    def version(lines):
        for i, ln in enumerate(lines):
            m = _VERSION_LINE.match(ln.rstrip("\r\n"))
            if m:
                return i, int(m.group(1))
        return None, 0

    ol, nl = old.splitlines(keepends=True), new.splitlines(keepends=True)
    ob, nb = block(ol), block(nl)
    if not ob or not nb:
        return False
    eol = "\r\n" if "\r\n" in old else "\n"
    out = ol[:ob[0]] + [x.rstrip("\r\n") + eol for x in nl[nb[0]:nb[1]]] + ol[ob[1]:]
    if ob[1] >= len(ol) and out and not out[-1].endswith(("\n", "\r")):
        out[-1] += eol
    vi, ov = version(out)
    _ni, nv = version(nl)
    if vi is not None and nv > ov:
        out[vi] = f"!version {nv}{eol}"
    try:
        tmp = new_tab + ".td_tmp"
        with open(tmp, "wb") as fh:
            fh.write("".join(out).encode("latin-1"))
        os.replace(tmp, new_tab)
        return True
    except OSError as e:
        _log_note("core.field_rewrite:keep_tab_text:write", e)
        return False


# ---------------------------------------------------------------- kiểm bản chép
def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def same(a, b, kind: str = "", precision: int = 0) -> bool:
    """So giá trị cũ / mới theo cách MapInfo lưu: không có ô số rỗng (rỗng đọc lại thành 0), chữ không giữ khoảng trắng
    cuối khi so, số thực Decimal làm tròn theo số lẻ."""
    if kind in ("datetime", "time"):                       # 13:14:15 = 13:14:15.000
        da, db = (re.sub(r"\D", "", str(x or "")).ljust(17 if kind == "datetime" else 9, "0") for x in (a, b))
        return da == db
    if isinstance(a, str) and isinstance(b, str):
        return a.rstrip() == b.rstrip()
    blank_a = a is None or (isinstance(a, str) and not a.strip())
    blank_b = b is None or (isinstance(b, str) and not b.strip())
    if blank_a and blank_b:
        return True
    if kind == "date":
        da, db = re.sub(r"\D", "", str(a or ""))[:8], re.sub(r"\D", "", str(b or ""))[:8]
        return da == db or (not da.strip("0") and not db.strip("0"))
    if isinstance(a, int) and isinstance(b, int):          # digit by digit: as floats, large integers look alike
        return a == b
    fa, fb = _num(a), _num(b)
    if kind in ("int", "int64", "real", "bool") and (blank_a or blank_b):
        other = fb if blank_a else fa
        return other is not None and other == 0.0
    if fa is not None and fb is not None and not isinstance(a, str) and not isinstance(b, str):
        tol = 0.5 * 10 ** -precision + 1e-9 if precision > 0 else 1e-9 * max(1.0, abs(fa))
        return abs(fa - fb) <= tol
    return a == b


def _dat_of(tab: str) -> str:
    return next((f for f in PK._files(tab) if f.lower().endswith(".dat")), "")


def dat_layout(path: str):
    """(số bản ghi, vị trí bản ghi đầu, độ dài bản ghi, [(tên, kiểu, độ dài, vị trí trong bản ghi)]) của tệp .DAT
    MapInfo gốc (dạng dBase); None nếu đầu tệp không khớp."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(32)
            n = struct.unpack("<I", head[4:8])[0]
            first = struct.unpack("<H", head[8:10])[0]
            size = struct.unpack("<H", head[10:12])[0]
            nf = first // 32 - 1
            desc = fh.read(nf * 32)
    except (OSError, struct.error) as e:
        _log_note("core.field_rewrite:dat_layout", e)
        return None
    if nf <= 0 or len(desc) < nf * 32 or size <= 0:
        return None
    flds, off = [], 1
    for i in range(nf):
        d = desc[i * 32:(i + 1) * 32]
        flds.append((d[:11].split(b"\0", 1)[0], chr(d[11]), d[16], off))
        off += d[16]
    if off != size:
        return None
    return n, first, size, flds


def raw_text_check(src_dat: str, new_dat: str, pairs: list) -> str:
    """So từng byte các trường CHỮ giữ lại trong tệp .DAT gốc / bản chép (không qua bảng mã — chữ TCVN3, VNI… giữ
    nguyên byte). pairs: [(vị trí trường cũ, vị trí trường mới, độ dài mới khi đổi độ dài | 0, tên)]. Cờ xóa từng bản
    ghi phải trùng (fid giữ nguyên). '' nếu khớp."""
    la, lb = dat_layout(src_dat), dat_layout(new_dat)
    if la is None or lb is None:
        return "không đọc được đầu tệp .DAT"
    if la[0] != lb[0]:
        return f"số bản ghi trong .DAT khác nhau ({la[0]} → {lb[0]})"
    cols = []
    for i0, i1, cut, name in pairs:
        if i0 >= len(la[3]) or i1 >= len(lb[3]):
            return "khai báo trường trong .DAT không khớp"
        fa, fb = la[3][i0], lb[3][i1]
        if fa[1] != "C" or fb[1] != "C":
            continue
        cols.append((fa[3], fa[2], fb[3], fb[2], cut, name))
    n, step = la[0], 2048
    with open(src_dat, "rb") as ha, open(new_dat, "rb") as hb:
        ha.seek(la[1])
        hb.seek(lb[1])
        r = 0
        while r < n:
            k = min(step, n - r)
            ba, bb = ha.read(k * la[2]), hb.read(k * lb[2])
            if len(ba) < k * la[2] or len(bb) < k * lb[2]:
                return "tệp .DAT ngắn hơn số bản ghi khai báo"
            for j in range(k):
                ra, rb = ba[j * la[2]:(j + 1) * la[2]], bb[j * lb[2]:(j + 1) * lb[2]]
                if (ra[0] == 0x20) != (rb[0] == 0x20):
                    return f"bản ghi {r + j + 1}: cờ xóa khác tệp gốc"
                if ra[0] != 0x20:
                    continue
                for oa, wa, ob, wb, cut, name in cols:
                    a = ra[oa:oa + wa].split(b"\0", 1)[0]
                    b = rb[ob:ob + wb].split(b"\0", 1)[0]
                    if cut:
                        a = a[:cut]
                    if a != b:
                        return f"bản ghi {r + j + 1}, trường {name}: chữ trong tệp khác byte so với tệp gốc"
            r += k
    return ""


def _shown(name: str, job: Job, a, b) -> str:
    if name and name in job.personal:
        return "giá trị khác (trường cá nhân — không hiện giá trị)"
    return f"“{a}” → “{b}”"


def verify_copy(src: str, copy: str, job: Job) -> str:
    """'' nếu bản chép đúng: cùng dãy lô (fid), hình trùng từng byte, kiểu vẽ trùng, trường giữ lại trùng khít (trường
    chữ so cả byte trong .DAT), trường đổi / thêm đúng giá trị đã tính, đủ trường đúng thứ tự. Đọc song song hai tệp."""
    ds_a = ds_b = la = lb = fa = fb = None
    try:
        ds_a, ds_b = _open(src), _open(copy)
        la, lb = ds_a.GetLayer(0), ds_b.GetLayer(0)
        na, nb = _names(la), _names(lb)
        if [n.lower() for n in nb] != [n.lower() for n in job.order]:
            return "trường của bản chép: " + ", ".join(nb) + " — khác bảng trong hộp"
        ren = job.all_renames()
        widen = {s.orig for s in job.widen}
        gone = set(job.deletes) | {s.orig for s in job.retype}
        bi = {n.lower(): i for i, n in enumerate(nb)}
        kept = [(i, bi[ren.get(n, n).lower()], n) for i, n in enumerate(na) if n not in gone]
        check = [(i0, i1) for i0, i1, n in kept if n not in widen]
        changed = [(bi[s.name.lower()], s) for s in job.retype + job.adds]
        la.ResetReading()
        lb.ResetReading()
        count = 0
        while True:
            fa, fb = la.GetNextFeature(), lb.GetNextFeature()
            if fa is None or fb is None:
                if fa is not None or fb is not None:
                    return "số lô của bản chép khác tệp gốc"
                break
            count += 1
            fid = fa.GetFID()
            if fb.GetFID() != fid:
                return f"lô fid {fid}: bản chép là fid {fb.GetFID()} — thứ tự lô đổi"
            ga, gb = fa.GetGeometryRef(), fb.GetGeometryRef()
            wa = bytes(ga.ExportToIsoWkb()) if ga is not None else b""
            wb = bytes(gb.ExportToIsoWkb()) if gb is not None else b""
            if wa != wb:
                return f"lô fid {fid}: hình khác tệp gốc"
            if (fa.GetStyleString() or "") != (fb.GetStyleString() or ""):
                return f"lô fid {fid}: kiểu vẽ (màu, nét) khác tệp gốc"
            for i0, i1 in check:
                a, b = fa.GetField(i0), fb.GetField(i1)
                if a != b and not (a is None and b is None):
                    return f"lô fid {fid}, trường {nb[i1]}: " + _shown(na[i0], job, a, b)
            for i1, s in changed:
                want = _ogr_value(job.values.get(s.name, {}).get(fid), s.kind)
                got = fb.GetField(i1)
                if not same(want, got, s.kind, s.precision if s.kind == "real" else 0):
                    return f"lô fid {fid}, trường {s.name}: " + _shown(s.copy_of or s.orig or "", job, want, got)
        pairs = [(i0, i1, job.cut.get(n, 0) if n in widen else 0, nb[i1]) for i0, i1, n in kept]
    finally:
        fa = fb = la = lb = ds_a = ds_b = None
    bad = raw_text_check(_dat_of(src), _dat_of(copy), pairs)
    return bad


# ---------------------------------------------------------------- thay tệp gốc
def _strays(src: str) -> list:
    """Tệp dở GDAL để lại cạnh bảng (….dat.tmp, ….tab.tmp…) — dời vào thư mục sao lưu khi thay / khôi phục."""
    folder, stem = os.path.split(os.path.splitext(src)[0])
    out = []
    try:
        for n in os.listdir(folder or "."):
            low = n.lower()
            if low.startswith(stem.lower() + ".") and low.endswith(".tmp"):
                out.append(os.path.join(folder, n))
    except OSError as e:
        _log_note("core.field_rewrite:_strays", e)
    return out


def release(layers: list) -> None:
    """Cho QGIS đóng các kết nối đọc tệp của từng lớp (kết nối nhàn rỗi của lượt vẽ / bảng thuộc tính / vòng đọc):
    nạp lại nguồn lớp. Kết nối của lớp ĐÃ GỠ khỏi dự án thì QGIS tự đóng sau khoảng 1 phút (xem swap_in)."""
    for lyr in layers:
        try:
            if lyr.isValid() and lyr.dataProvider() is not None:
                lyr.dataProvider().reloadData()
        except Exception as e:  # noqa: BLE001
            _log_note("core.field_rewrite:release", e)


def busy_twins(layers: list) -> list:
    """Tên các lớp (đọc cùng tệp) còn thay đổi chưa lưu — đổi nguồn lớp sẽ mất các thay đổi đó."""
    return [lyr.name() for lyr in layers if lyr.isEditable() and lyr.isModified()]


def unsaved(layer, project=None) -> list:
    """Names of the layers on this table, this one first, whose unsaved edits restore(force=True) throws away."""
    return busy_twins([layer] + twins(layer, project))


def swap_in(layers: list, src: str, new_main: str, tag: str, wait_s: float = WAIT_S, root: str = "",
            long_wait: float = LONG_WAIT_S, status=None) -> dict:
    """Thay các tệp của bảng `src` bằng các tệp của bảng `new_main` (tên tệp gốc giữ nguyên). Không đổi tên / xóa tệp
    một lớp đang mở (Windows không cho):
    1) chép tệp gốc vào _td_saoluu/<tên>_<tag>_<giờ>/ — giữ lại (để hoàn lại / đối chiếu);
    2) mọi lớp đọc bảng chuyển sang bản chép đó → QGIS nhả tệp gốc (lớp hỏng cũng chuyển);
    3) đổi tên từng tệp mới đè lên tên tệp gốc, mỗi tệp một lần; lỗi giữa chừng → trả lại tệp gốc, thử lại trong
       `wait_s` giây rồi bỏ;
    4) tệp gốc thừa (không có ở bảng mới) và tệp dở ….tmp dời vào thư mục sao lưu (không xóa);
    5) các lớp về đúng nguồn cũ.
    {'ok', 'why', 'locked', 'old': thư mục giữ tệp gốc}"""
    out = {"ok": False, "why": "", "locked": False, "old": ""}
    uris = [(lyr, lyr.source(), lyr.providerType() or "ogr") for lyr in layers]
    root = root or local_root(src)
    if not root:
        out["why"] = "thư mục chứa bảng không ghi được (chỉ đọc / ổ mạng?)"
        return out
    folder = _new_folder(root, _stem(src), tag)
    out["old"] = folder
    copies = {}
    try:
        for f in PK._files(src):
            tgt = os.path.join(folder, os.path.basename(f))
            shutil.copy2(f, tgt)
            copies[f] = tgt
    except OSError as e:
        out["why"] = f"không chép được tệp gốc: {e.strerror or e}"
        return out
    bak_tab = next((t for t in copies.values() if t.lower().endswith(".tab")), "")
    if not bak_tab:
        out["why"] = "không thấy tệp .tab gốc"
        return out
    for lyr in layers:
        if lyr.isEditable() and not lyr.isModified():
            lyr.rollBack()
    release(layers)
    PK._switch(layers, bak_tab)
    pairs, stale = PK._swap_plan(src, new_main)
    t_end = time.monotonic() + wait_s
    extended = False
    while True:
        done = []
        try:
            for a, b in pairs:
                existed = os.path.exists(b)
                os.replace(a, b)
                done.append((a, b, existed))
            break
        except OSError as e:
            errs = PK._restore(done, copies)
            if errs:
                PK._switch_back(uris)
                out["why"] = (f"không thay được tệp gốc ({e.strerror or e}) và chưa trả lại được "
                              f"({'; '.join(errs[:2])}). Bản nguyên vẹn của tệp gốc: {folder}")
                return out
            if not _retry_err(e):
                PK._switch_back(uris)
                out["why"] = f"không thay được tệp gốc: {e.strerror or e}"
                return out
            if time.monotonic() > t_end:
                if not extended and long_wait > 0 and not PK.lock_holders(PK._files(src)):
                    extended = True                     # chỉ QGIS giữ tệp: kết nối cũ của lớp đã gỡ — chờ QGIS tự đóng
                    t_end = time.monotonic() + long_wait
                    if status is not None:
                        status(f"QGIS còn giữ tệp (kết nối đọc cũ của lớp đã gỡ khỏi dự án / vừa đổi bộ lọc) — chờ QGIS "
                               f"tự nhả, tối đa {int(long_wait)} giây… (tệp gốc chưa bị đụng)")
                    continue
                PK._switch_back(uris)
                out.update(locked=True, why=f"tệp đang mở ở chương trình khác — {e.strerror or e}")
                return out
            PK._pump(0.3)
    for f in stale + _strays(src):
        try:
            os.replace(f, os.path.join(folder, os.path.basename(f)))
        except OSError as e:
            _log_note("core.field_rewrite:swap_in:stale", e)
    PK._switch_back(uris)
    out["ok"] = True
    return out


# ---------------------------------------------------------------- cấu hình trường theo tên (bí danh, kiểu nhập…)
def _field_config(layer) -> dict:
    out = {}
    flds = layer.fields()
    for i in range(flds.count()):
        try:
            out[flds.at(i).name()] = (layer.attributeAlias(i), layer.editorWidgetSetup(i),
                                      layer.defaultValueDefinition(i))
        except Exception as e:  # noqa: BLE001
            _log_note("core.field_rewrite:_field_config", e)
    return out


def _put_config(layer, cfg: dict, renames: dict):
    """Mang bí danh, kiểu nhập, giá trị mặc định của trường đổi tên sang tên mới (QGIS giữ cấu hình theo tên)."""
    flds = layer.fields()
    for old, (alias, widget, default) in cfg.items():
        new = renames.get(old, old)
        i = flds.indexOf(new)
        if i < 0 or new == old:
            continue
        try:
            if alias:
                layer.setFieldAlias(i, alias)
            if widget is not None and widget.type():
                layer.setEditorWidgetSetup(i, widget)
            if default is not None and default.isValid():
                layer.setDefaultValueDefinition(i, default)
        except Exception as e:  # noqa: BLE001
            _log_note("core.field_rewrite:_put_config", e)


def _set_aliases(layer, aliases: dict):
    for n, a in (aliases or {}).items():
        i = layer.fields().indexOf(n)
        if i < 0:
            continue
        if a:
            layer.setFieldAlias(i, a)
        else:
            layer.removeFieldAlias(i)


# ---------------------------------------------------------------- việc chính
def apply_safe(layer, specs: list, personal: set | None = None, project=None, wait_s: float = WAIT_S,
               retarget: bool = True, long_wait: float = LONG_WAIT_S, status=None) -> dict:
    """Sửa cấu trúc bảng MapInfo trên bản chép rồi thay tệp gốc. {'ok', 'lines', 'errors', 'warnings', 'n', 'old',
    'locked', 'holders', 'renames', 'pending'} — 'old': thư mục giữ tệp gốc trước khi sửa (nút Hoàn lại)."""
    out = {"ok": False, "lines": [], "errors": [], "warnings": [], "n": -1, "old": "", "locked": False, "holders": [],
           "renames": {}, "pending": False, "retarget": []}
    kind, why = support(layer)
    if kind != "tab":
        out["errors"].append(why or "lớp không phải bảng MapInfo")
        return out
    job = make_job(layer, specs, personal, src_path(layer))
    out["lines"], out["warnings"] = list(job.lines), list(job.warnings)
    if job.errors:
        out["errors"] += job.errors
        return out
    if layer.isEditable() and layer.isModified():
        out["pending"] = True
        out["errors"].append("Lớp còn thay đổi chưa lưu — lưu (hoặc bỏ) các thay đổi đó trước khi sửa cấu trúc trường")
        return out
    others = twins(layer, project)
    busy = busy_twins(others)
    if busy and not job.empty_data():
        out["pending"] = True
        out["errors"].append("Lớp " + ", ".join(busy) + " (cùng tệp) còn thay đổi chưa lưu — lưu hoặc bỏ trước")
        return out
    if job.empty_data():                       # chỉ bí danh: cấu hình lớp, không đụng tệp
        _set_aliases(layer, job.aliases)
        out["ok"] = True
        return out
    src = src_path(layer)
    files = PK._files(src)
    held = PK.lock_holders(files, wait_s=1.5)
    if held:
        out.update(locked=True, holders=held)
        out["errors"].append(f"{PK.holders_text(held)} đang mở bảng này — đóng bảng trong {PK.holders_text(held)} rồi "
                             "bấm Áp dụng lại (chưa sửa gì)")
        return out
    if layer.isEditable():
        layer.rollBack()
    t0 = time.monotonic()
    root = local_root(src)
    if not root:
        out["errors"].append("thư mục chứa bảng không ghi được (chỉ đọc / ổ mạng?) — chưa sửa gì; dùng Xuất bản sao")
        return out
    n0 = readable(src)
    if n0 < 0:
        out["errors"].append("GDAL không đọc được bảng gốc — dùng Khôi phục bản sao lưu")
        return out
    work, err = "", ""
    try:
        job.values = compute_values(layer, job, src)
        out["warnings"] = list(job.warnings)
        work = _new_folder(root, _stem(src), TAG_WORK)
        tab = _copy_table(src, work)
        transform_copy(tab, job, layer)
        keep_tab_text(src, tab)
        bad = verify_copy(src, tab, job)
        if bad:
            err = f"Bản chép không khớp tệp gốc ({bad}) — bỏ, tệp gốc chưa bị đụng"
    except Exception as e:  # noqa: BLE001
        _log_note("core.field_rewrite:apply_safe", e)
        err = f"Không sửa được trên bản chép: {e} — tệp gốc chưa bị đụng"
    if err:
        _drop(work)
        out["errors"].append(err)
        return out
    cfg = _field_config(layer)
    sw = swap_in([layer] + others, src, tab, TAG_OLD, wait_s, root, long_wait, status)
    _drop(work)
    if not sw["ok"]:
        if sw["locked"]:
            _drop(sw["old"])
            out["locked"] = True
            out["holders"] = PK.lock_holders(files)
        else:
            out["old"] = sw["old"]
        out["errors"].append(f"Chưa thay được tệp gốc: {sw['why']} — bảng giữ nguyên như trước khi Áp dụng")
        return out
    out["old"] = sw["old"]
    n1 = readable(src)
    out["n"] = n1
    if n1 != n0:
        res = restore(layer, out["old"], project=project, tag=TAG_BROKEN, wait_s=wait_s, long_wait=long_wait,
                      status=status)
        out["errors"].append(f"Đọc lại bảng sau khi thay: {n1} lô, cần {n0} — đã trả lại tệp gốc"
                             + ("" if res["ok"] else f" (trả lại lỗi: {res['why']})"))
        return out
    renames = job.all_renames()
    out["renames"] = renames
    _put_config(layer, cfg, renames)
    _set_aliases(layer, job.aliases)
    if retarget and renames:
        try:
            out["retarget"] = FO.retarget_refs(layer, renames)
        except Exception as e:  # noqa: BLE001
            _log_note("core.field_rewrite:apply_safe:retarget", e)
    layer.triggerRepaint()
    out["seconds"] = round(time.monotonic() - t0, 2)
    out["ok"] = True
    return out


# ---------------------------------------------------------------- bản sao lưu: tìm, khôi phục
def _when(folder: str):
    m = _STAMP.search(os.path.basename(folder))
    if not m:
        return None
    try:
        return dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def backups(layer, check: bool = True) -> list:
    """Các bản sao lưu của bảng (mới nhất trước): [{'folder', 'tab', 'when', 'kind', 'n'}] — trong _td_saoluu cạnh bảng
    và thư mục sao lưu của plugin. n: số lô GDAL đọc được (-1 hỏng; None khi check=False). kind: khóa của KIND_TEXT."""
    src = src_path(layer)
    if not src:
        try:
            src = (layer.source() or "").split("|")[0]
        except Exception as e:  # noqa: BLE001
            _log_note("core.field_rewrite:backups", e)
            return []
    if not src:
        return []
    stem = _stem(src).lower()
    roots = [os.path.join(os.path.dirname(src), "_td_saoluu")]
    try:
        from .. import settings as S

        roots.append(S.data_root("SaoLuu"))
    except Exception as e:  # noqa: BLE001
        _log_note("core.field_rewrite:backups:root", e)
    out, seen = [], set()
    for root in roots:
        if not os.path.isdir(root) or _key(root) in seen:
            continue
        seen.add(_key(root))
        for n in os.listdir(root):
            d = os.path.join(root, n)
            if not os.path.isdir(d) or _when(d) is None:
                continue
            try:
                tab = next((os.path.join(d, x) for x in os.listdir(d) if x.lower() == stem + ".tab"), "")
            except OSError:
                continue
            if not tab:
                continue
            low = n.lower()
            if f"_{TAG_WORK}_" in low:
                continue
            kind = next((t for t in (TAG_OLD, TAG_UNDO, "truoc_khi_don", TAG_BROKEN) if f"_{t}_" in low), "truoc_luu")
            out.append({"folder": d, "tab": tab, "when": _when(d), "kind": kind, "n": readable(tab) if check else None})
    out.sort(key=lambda b: b["when"], reverse=True)
    return out


def broken(layer) -> bool:
    """Bảng MapInfo của lớp không đọc được (lớp hỏng, QGIS đếm âm, hoặc GDAL không đọc hết bảng)."""
    src = src_path(layer)
    if not src.lower().endswith(".tab"):
        return False
    try:
        if not layer.isValid() or layer.featureCount() < 0:
            return True
    except Exception as e:  # noqa: BLE001
        _log_note("core.field_rewrite:broken", e)
        return True
    return readable(src) < 0


def restore(layer, folder: str, project=None, tag: str = TAG_UNDO, wait_s: float = WAIT_S, renames: dict | None = None,
            retarget: bool = True, long_wait: float = LONG_WAIT_S, status=None, force: bool = False) -> dict:
    """Thay bảng của lớp bằng bản sao lưu trong `folder` (bản sao lưu giữ nguyên — dùng bản chép của nó). Tệp hiện tại
    dời vào _td_saoluu/<tên>_<tag>_<giờ>/ (không xóa). renames: các đổi tên đã làm (cũ → mới) để trả lại tên trong
    kiểu, nhãn, biểu thức. force: bảng hỏng — bỏ các thay đổi chưa lưu được của lớp (lưu vào bảng hỏng không được);
    người gọi hỏi trước (unsaved).
    {'ok', 'why', 'n', 'old'}"""
    out = {"ok": False, "why": "", "n": -1, "old": ""}
    src = src_path(layer)
    if not src:
        out["why"] = "không thấy tệp của lớp"
        return out
    try:
        bak = next((os.path.join(folder, n) for n in os.listdir(folder) if n.lower() == _stem(src).lower() + ".tab"),
                   "")
    except OSError as e:
        out["why"] = f"không mở được thư mục sao lưu: {e.strerror or e}"
        return out
    if not bak:
        out["why"] = "thư mục sao lưu không có tệp .tab của bảng"
        return out
    n_bak = readable(bak)
    if n_bak < 0:
        out["why"] = "bản sao lưu này cũng không đọc được"
        return out
    held = PK.lock_holders(PK._files(src), wait_s=1.5)
    if held:
        out["why"] = f"{PK.holders_text(held)} đang mở bảng — đóng bảng rồi thử lại"
        return out
    others = twins(layer, project)
    if force:
        for lyr in [layer] + others:
            if lyr.isEditable():
                lyr.rollBack()
    if layer.isEditable():
        if layer.isModified():
            out["why"] = "lớp còn thay đổi chưa lưu — lưu hoặc bỏ trước khi khôi phục"
            return out
        layer.rollBack()
    busy = busy_twins(others)
    if busy:
        out["why"] = "lớp " + ", ".join(busy) + " (cùng tệp) còn thay đổi chưa lưu — lưu hoặc bỏ trước khi khôi phục"
        return out
    root = local_root(src)
    if not root:
        out["why"] = "thư mục chứa bảng không ghi được (chỉ đọc / ổ mạng?)"
        return out
    work = _new_folder(root, _stem(src), TAG_WORK)
    try:
        tab = _copy_table(bak, work)
        if readable(tab) != n_bak:
            raise OSError("bản chép của bản sao lưu không đọc được")
    except OSError as e:
        _drop(work)
        out["why"] = f"không chép được bản sao lưu: {e}"
        return out
    cfg = _field_config(layer) if layer.isValid() else {}
    sw = swap_in([layer] + others, src, tab, tag, wait_s, root, long_wait, status)
    _drop(work)
    out["old"] = sw.get("old", "")
    if not sw["ok"]:
        if sw["locked"]:
            _drop(out["old"])
            out["old"] = ""
        out["why"] = sw["why"]
        return out
    out["n"] = readable(src)
    if out["n"] != n_bak:
        out["why"] = f"đọc lại bảng sau khi khôi phục: {out['n']} lô, bản sao lưu có {n_bak}"
        return out
    try:
        layer.reload()
    except Exception as e:  # noqa: BLE001
        _log_note("core.field_rewrite:restore:reload", e)
    if renames:
        back = {b: a for a, b in renames.items()}
        _put_config(layer, cfg, back)
        if retarget:
            try:
                FO.retarget_refs(layer, back)
            except Exception as e:  # noqa: BLE001
                _log_note("core.field_rewrite:restore:retarget", e)
    layer.triggerRepaint()
    out["ok"] = True
    return out


def describe(b: dict) -> str:
    """Một dòng mô tả bản sao lưu cho hộp chọn."""
    when = b["when"].strftime("%d/%m/%Y %H:%M:%S") if b.get("when") else "?"
    n = b.get("n")
    cnt = "không đọc được" if n is not None and n < 0 else (f"{n} lô" if n is not None else "")
    return f"{when} — {KIND_TEXT.get(b.get('kind'), b.get('kind'))}" + (f" — {cnt}" if cnt else "")


__all__ = ["apply_safe", "backups", "broken", "describe", "make_job", "readable", "restore", "support", "swap_in",
           "twins", "verify_copy"]
