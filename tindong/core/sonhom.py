"""Sổ nhóm: danh sách thành viên nhóm chứng chỉ + lô + thống kê chi tiết, luôn khớp với lớp lô.

- Gốc dữ liệu: lớp lô là gốc của HÌNH, DIỆN TÍCH, VỊ TRÍ; danh sách thành viên (Excel/CSV riêng, nếu bạn gắn) là gốc
  của THÔNG TIN CÁ NHÂN. Chưa gắn danh sách thì thành viên được gom từ thuộc tính lớp (họ tên + năm sinh + CCCD).
  Mâu thuẫn chỉ được BÁO (trang Sai lệch), không tự ghi đè bên nào.
- Khóa ghép: mã thành viên (MA_TV, plugin cấp và nhớ) → CCCD → họ tên + năm sinh (+ thôn).
- Sổ Excel 9 trang: Tổng quan, Thành viên (đủ mục FSC-STD-30-005 V2-1 khoản 10.1 a), Lô, Theo xã – thôn, Theo năm trồng –
  loài, Biến động, Sai lệch (S01–S09), Nhật ký, _meta (dấu vân tay dữ liệu nguồn để biết sổ còn khớp không).
- Không ghi giá trị cá nhân vào nhật ký, trang Sai lệch, tên tệp. CCCD trong sổ mặc định che, chỉ còn 4 số cuối.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import fingerprint as FP
from . import vnenc as V
from . import xlsxw as X
from .log import note as _log_note

MEMBER_COLS = {
    "ma_tv": ("Mã thành viên", ["matv", "mathanhvien", "mahv", "mahoivien", "mafsc", "mafmu", "ma"]),
    "ten": ("Họ tên", ["hoten", "ten", "tenchuho", "churung", "chuho", "hotenchuho", "tenthanhvien", "hovaten"]),
    "nam_sinh": ("Năm sinh", ["namsinh", "ns", "ngaysinh"]),
    "cccd": ("Số CCCD", ["cccd", "socccd", "cmnd", "socmnd", "cancuoc", "socancuoc", "sodinhdanh"]),
    "sdt": ("Điện thoại", ["sdt", "dienthoai", "sodienthoai", "phone", "didong"]),
    "dia_chi": ("Địa chỉ", ["diachi", "noio", "diachithuongtru"]),
    "thon": ("Thôn", ["thon", "ban", "xom", "lang", "ap", "thongn", "tenthon"]),
    "xa": ("Xã", ["xa", "phuong", "tenxa", "xagn"]),
    "ngay_vao": ("Ngày vào nhóm", ["ngayvao", "ngaythamgia", "ngayvaonhom", "namthamgia", "namfsc", "namvaonhom"]),
    "ngay_ra": ("Ngày ra nhóm", ["ngayra", "ngayranhom", "ngayrut", "ngaythoat"]),
    "ly_do_ra": ("Lý do ra nhóm", ["lydora", "lydoranhom", "lydorut"]),
    "loai_so_huu": ("Loại sở hữu / sử dụng", ["loaisohuu", "hinhthucsohuu", "sohuu", "loaichu", "doituong"]),
    "san_pham": ("Sản phẩm chính", ["sanpham", "sanphamchinh", "loaisanpham"]),
    "ma_cc_phu": ("Mã chứng chỉ phụ", ["machungchiphu", "macc", "subcode", "machungchi", "macertphu"]),
    "dong_y": ("Đã có đồng ý xử lý dữ liệu cá nhân", ["dongy", "dadongy", "dongyxuly", "consent", "dongydlcn"]),
    "dien_tich": ("Diện tích khai (ha)", ["dientich", "dientichha", "dt", "tongdientich"]),
    "trang_thai": ("Trạng thái", ["trangthai", "tinhtrang"]),
    "eudr_ref": ("Số tham chiếu EUDR", ["eudr", "sothamchieu", "ddsref", "sothamchieueudr"]),
    "ghi_chu": ("Ghi chú", ["ghichu", "note"]),
}
FSC_REQUIRED = ("ten", "lien_he", "ngay_vao", "loai_so_huu", "san_pham")  # FSC-STD-30-005 V2-1 10.1 a (gói gọn)
SEVERE = {"S02", "S04", "S05", "S07"}
DISC = {
    "S01": ("Thành viên không có lô trên lớp", "canh_bao", "Kiểm danh sách hoặc bổ sung lô"),
    "S02": ("Lô không ghép được với thành viên", "loi", "Bổ sung thành viên hoặc sửa họ tên / CCCD trên lớp"),
    "S03": ("Diện tích khai lệch diện tích lô", "canh_bao", "Đối chiếu diện tích khai với diện tích đo"),
    "S04": ("CCCD và họ tên mâu thuẫn giữa danh sách và lớp", "loi", "Xác minh giấy tờ, sửa bên sai"),
    "S05": ("Đã ra nhóm nhưng lớp còn lô", "loi", "Đưa lô ra khỏi lớp nhóm hoặc sửa ngày ra"),
    "S06": ("Thiếu mục FSC 10.1 a (liên hệ, ngày vào, loại sở hữu, sản phẩm chính)", "canh_bao", "Bổ sung danh sách"),
    "S07": ("Thiếu khóa nhận diện (mã, CCCD, họ tên)", "loi", "Bổ sung ít nhất họ tên + năm sinh hoặc CCCD"),
    "S08": ("Diện tích giấy chứng nhận nhỏ hơn diện tích lô", "canh_bao", "Đối chiếu GCN với ranh đo"),
    "S09": ("Chưa ghi nhận đồng ý xử lý dữ liệu cá nhân", "thong_tin",
            "Lấy và lưu đồng ý theo Luật 91/2025/QH15, NĐ 356/2025/NĐ-CP"),
}
SEV_NAME = {"loi": "Lỗi", "canh_bao": "Cảnh báo", "thong_tin": "Thông tin"}
AGE_GROUPS = ((1, 2, "1–2 năm"), (3, 4, "3–4 năm"), (5, 6, "5–6 năm"), (7, 8, "7–8 năm"), (9, 999, "≥ 9 năm"))
AREA_CLASSES = ((0, 0.3, "< 0,3 ha"), (0.3, 0.5, "0,3–0,5 ha"), (0.5, 1, "0,5–1 ha"), (1, 2, "1–2 ha"), (2, 5, "2–5 ha"),
                (5, 1e9, "≥ 5 ha"))


def uni(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = " ".join(str(v).split())
    if s == "NULL":
        return ""
    return V.to_unicode(s) if V.looks_tcvn3(s) else s


def norm_id(v) -> str:
    s = uni(v)
    return re.sub(r"\D", "", s)


def year_of(v) -> str:
    m = re.search(r"(19|20)\d{2}", uni(v))
    return m.group(0) if m else ""


def mask_id(s: str, keep: int = 4) -> str:
    d = norm_id(s)
    return ("*" * max(0, len(d) - keep) + d[-keep:]) if d else ""


def owner_key(name, birth="", cccd="") -> str:
    i = norm_id(cccd)
    if len(i) in (9, 12):
        return "id:" + i
    n = FP.norm(uni(name))
    return f"nm:{n}|{year_of(birth)}" if n else ""


@dataclass
class Member:
    ma_tv: str = ""
    data: dict = field(default_factory=dict)  # vai trò → giá trị (Unicode)
    row: int | None = None                     # dòng trong danh sách (None = gom từ lớp)
    lots: list = field(default_factory=list)  # [fid]
    area_ha: float = 0.0
    area_doc_ha: float = 0.0
    issues: list = field(default_factory=list)
    anon: bool = False

    @property
    def ten(self) -> str:
        return self.data.get("ten", "")

    @property
    def key(self) -> str:
        return owner_key(self.data.get("ten", ""), self.data.get("nam_sinh", ""), self.data.get("cccd", ""))

    @property
    def left(self) -> bool:
        tt = FP.norm(self.data.get("trang_thai", ""))
        return bool(self.data.get("ngay_ra")) or tt in ("dara", "ranhom", "rut", "darut", "nghi")


@dataclass
class LotRow:
    fid: int
    area_ha: float
    attrs: dict
    lon: float | None = None
    lat: float | None = None
    x: float | None = None
    y: float | None = None
    ma_tv: str = ""


@dataclass
class Book:
    members: list
    lots: list
    unmatched: list        # [fid]
    disc: list             # [(mã, mức, đối tượng, nội dung)]
    roles: dict
    mapping: dict          # vai trò → cột danh sách
    source_list: str = ""
    layer_name: str = ""
    layer_key: str = ""
    fp_layer: str = ""
    fp_list: str = ""
    built: str = ""

    def light(self) -> str:
        if any(c in SEVERE for c, *_ in self.disc):
            return "red"
        if any(c not in ("S09",) for c, *_ in self.disc):
            return "yellow"
        return "green"

    def counts(self) -> Counter:
        return Counter(c for c, *_ in self.disc)


# ---------------------------------------------------------------- danh sách thành viên
def map_columns(header: list) -> dict:
    by = {}
    for i, h in enumerate(header):
        by.setdefault(FP.norm(str(h or "")), i)
    out, used = {}, set()
    for role, (_lab, pats) in MEMBER_COLS.items():
        for p in pats:
            i = by.get(p)
            if i is not None and i not in used:
                out[role] = i
                used.add(i)
                break
    return out


def read_members(path: str, sheet=0) -> tuple[list, dict, list]:
    """(thành viên, {vai trò: chỉ số cột}, tiêu đề)."""
    from . import xlsxr

    rows = xlsxr.read_table(path, sheet)
    if not rows:
        return [], {}, []
    h = xlsxr.header_row(rows)
    header = [str(x or "").strip() for x in rows[h]]
    mp = map_columns(header)
    out = []
    for k, r in enumerate(rows[h + 1:], start=h + 2):
        if not any(x not in (None, "") for x in r):
            continue
        d = {}
        for role, i in mp.items():
            v = r[i] if i < len(r) else None
            if isinstance(v, (dt.date, dt.datetime)):
                v = v.strftime("%d/%m/%Y")
            d[role] = uni(v)
        out.append(Member(d.get("ma_tv", ""), d, k))
    return out, mp, header


def file_hash(path: str) -> str:
    if not path or not os.path.isfile(path):
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()[:16]


# ---------------------------------------------------------------- sổ mã thành viên (nhớ lâu dài)
# The file holds no ID number, name or birth year: an owner key is kept as HMAC-SHA-256 under a random key that is made
# once per computer account and stored in another folder. A plain hash would not do — a 12-digit number is found by trying all.
OLD_NAME = re.compile(r"[a-z0-9]{1,40}_[0-9a-f]{6}\.json")   # files of 1.0.0–1.0.3, the owner keys still readable
CUT_OFF_S = 60                                                # a .tmp file older than this: its save was cut off


def _free_name(path: str) -> str:
    """Name beside path for a damaged file, never one that is taken."""
    p, n = path + ".hong", 1
    while os.path.lexists(p):
        n += 1
        p = f"{path}.hong{n}"
    return p


def _kept(path: str, data: bytes) -> bool:
    """A copy with this content is already beside path (an old file that this account may not delete comes back each time)."""
    n, p = 1, path + ".hong"
    while os.path.isfile(p):
        with open(p, "rb") as f:
            if f.read() == data:
                return True
        n += 1
        p = f"{path}.hong{n}"
    return False


def _drop(path: str) -> None:
    try:
        os.remove(path)
    except OSError as e:
        _log_note("core.sonhom:_drop", e)


def _write_private(path: str, data: bytes) -> None:
    """Write a file only its owner may read, read it back, then put it in place (OSError: the old one is still there)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            os.chmod(tmp, 0o600)                 # a .tmp left behind may have had other rights
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        with open(tmp, "rb") as f:
            if f.read() != data:
                raise OSError("read back differs")
        os.replace(tmp, path)
    except OSError:
        if os.path.exists(tmp):
            _drop(tmp)
        raise


def _read_codes(path: str) -> dict:
    """Content of a code file. ValueError: damaged; FileNotFoundError; other OSError: cannot be opened now."""
    try:
        with open(path, encoding="utf-8") as f:
            v = json.load(f)
    except NotADirectoryError as e:
        raise FileNotFoundError(path) from e
    if not (isinstance(v, dict) and isinstance(v.get("codes"), dict) and isinstance(v.get("next", 1), int) and
            all(isinstance(c, str) for c in v["codes"].values()) and isinstance(v.get("anon", []), list) and
            isinstance(v.get("log", []), list)):
        raise ValueError("not a member-code file")
    return v


@contextlib.contextmanager
def code_lock(path: str, wait_ms: int = 0):
    """One QGIS window at a time reads and writes the codes. Gives False when another one is still busy after wait_ms (or
    the folder cannot be written): then nothing may be saved."""
    from qgis.PyQt.QtCore import QLockFile

    held, lk = False, QLockFile(path)
    lk.setStaleLockTime(600000)                  # a crashed QGIS is noticed by its process number, without waiting
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        held = bool(lk.tryLock(int(wait_ms)))
    except OSError as e:
        _log_note("core.sonhom:code_lock", e)
    try:
        yield held
    finally:
        if held:
            lk.unlock()


def profile_key(path: str, create: bool = True) -> bytes:
    """The random key of this computer account, made at the first use (create: only while holding code_lock). b"": it cannot
    be read or kept now — nothing may be saved."""
    try:
        with open(path, "rb") as f:
            t = f.read(200).strip()
    except FileNotFoundError:
        t = None
    except OSError as e:
        _log_note("core.sonhom:profile_key", e)
        return b""
    if t and re.fullmatch(rb"[0-9a-f]{64}", t):
        return bytes.fromhex(t.decode("ascii"))
    if not create:
        return b""
    try:
        if t is not None:
            os.replace(path, _free_name(path))   # damaged: kept beside it
        _write_private(path, secrets.token_hex(32).encode("ascii"))
    except OSError as e:
        _log_note("core.sonhom:profile_key", e)
        return b""
    return profile_key(path, False)


class Registry:
    """Mã thành viên plugin cấp (TV0001…) theo khóa chủ (chỉ giữ dạng băm có khóa), danh sách ẩn danh, nhật ký — tệp JSON
    trong thư mục riêng của tài khoản máy (settings.user_dir).

    khoa: profile_key(); old: files of 1.0.0–1.0.3 with the same name, newest first — their codes are taken over and the
    files deleted by save(); keep: write nothing. A file that cannot be opened is left alone (nothing is saved), a damaged
    one, or one made with another key, is put aside under another name; may_differ then says so to the user."""

    def __init__(self, path: str, khoa: bytes = b"", old=(), keep: bool = False):
        self.path = path
        self.khoa = khoa or secrets.token_bytes(32)
        self.d = {"codes": {}, "next": 1, "anon": [], "log": []}
        self.keep = keep or not khoa
        self.aside = False       # the file at path is not usable: move it away before writing
        self.lost = False        # codes given earlier are not at hand
        self.unsaved = False     # a code was given and is not in the file
        self.taken: list = []    # old files whose codes are in self.d
        self.damaged: list = []  # old files that are not readable JSON
        self._known = False      # codes of a file were read
        self._load(bool(khoa))
        for p in old:
            self._load_old(p)

    def _load(self, has_key: bool) -> None:
        try:
            v = _read_codes(self.path)
        except FileNotFoundError:
            self.lost = os.path.exists(self.path + ".hong")   # put aside, and nothing could be written since
            return
        except OSError as e:
            _log_note("core.sonhom:Registry", e)
            self.keep = self.lost = True
            return
        except ValueError as e:
            _log_note("core.sonhom:Registry", e)
            self.aside = self.lost = True
            return
        if v.pop("khoa", None) != self._hide("khoa")[:16]:
            self.aside, self.lost = has_key, True
            return
        self.lost = bool(v.pop("bao", False))                 # lost at start-up, the user has not been told yet
        self.d.update(v)
        self._known = True

    def _load_old(self, path: str) -> None:
        try:
            v = _read_codes(path)
            if not all(k.startswith(("id:", "nm:")) for k in v["codes"]):
                raise ValueError("not a member-code file of 1.0.0–1.0.3")
        except FileNotFoundError:
            return
        except OSError as e:
            _log_note("core.sonhom:Registry/old", e)
            if not self._known:                               # its codes count: wait until it can be read
                self.keep = self.lost = True
            return
        except ValueError as e:
            _log_note("core.sonhom:Registry/old", e)
            self.damaged.append(path)
            self.lost = self.lost or not self._known
            return
        codes, same = self.d["codes"], set()
        used = set(codes.values())
        for k, c in v["codes"].items():
            h = self._hide(k)
            if h not in codes and c not in used:              # a code is never given to two people
                codes[h] = c
                used.add(c)
            if codes.get(h) == c:
                same.add(c)
        self.d["next"] = max(self.d["next"], v.get("next", 1))
        self.d["anon"] = sorted(set(self.d["anon"]) | (same & {x for x in v.get("anon", []) if isinstance(x, str)}))
        self.d["log"] += [x for x in v.get("log", []) if isinstance(x, list) and x not in self.d["log"]]
        self.d["log"] = sorted(self.d["log"], key=lambda x: str(x[:1]), reverse=True)[:500]
        self._known = True
        self.taken.append(path)

    def _hide(self, key: str) -> str:
        return hmac.new(self.khoa, key.encode("utf-8"), hashlib.sha256).hexdigest()

    @property
    def may_differ(self) -> bool:
        """The codes of this run may differ from those of earlier workbooks, or from the next ones."""
        return bool(self.d["codes"]) and (self.lost or self.unsaved)

    def code_for(self, key: str) -> str:
        if not key:
            return ""
        h = self._hide(key)
        c = self.d["codes"].get(h)
        if not c:
            used = set(self.d["codes"].values())
            n = int(self.d.get("next", 1))
            while f"TV{n:04d}" in used:
                n += 1
            c = f"TV{n:04d}"
            self.d["codes"][h] = c
            self.d["next"] = n + 1
            self.unsaved = True
        return c

    def log(self, what: str, detail: str = "") -> None:
        self.d["log"].insert(0, [dt.datetime.now().isoformat(timespec="seconds"), what, detail])
        del self.d["log"][500:]

    def anon(self, ma_tv: str, on: bool = True) -> None:
        a = set(self.d.get("anon", []))
        (a.add if on else a.discard)(ma_tv)
        self.d["anon"] = sorted(a)

    def save(self, told: bool = True) -> bool:
        """Write the file, read it back, only then delete the old ones. False: not written, everything is as it was.
        told=False: no workbook says yet that codes were lost (start-up, an export that may still fail) — the next one has to."""
        if self.keep:
            return False
        try:
            if self.aside:
                os.replace(self.path, _free_name(self.path))
                self.aside = False
            for p in list(self.damaged):
                with open(p, "rb") as f:
                    data = f.read()
                if not _kept(self.path, data):
                    _write_private(_free_name(self.path), data)
                self.damaged.remove(p)
                _drop(p)
            v = {"khoa": self._hide("khoa")[:16], **self.d}
            if self.lost and not told:
                v["bao"] = True
            _write_private(self.path, json.dumps(v, ensure_ascii=False, indent=1).encode("utf-8"))
            if _read_codes(self.path)["codes"] != self.d["codes"]:
                raise ValueError("read back differs")
        except (OSError, ValueError) as e:
            _log_note("core.sonhom:Registry.save", e)
            return False
        self.unsaved = False
        for p in self.taken:
            _drop(p)
        self.taken = []
        return True


def old_code_files(dirs: list) -> tuple:
    """({file name: [paths, newest first]}, [.tmp files of saves that were cut off]) of 1.0.0–1.0.3 in these folders."""
    found, cut = {}, []
    for d in dirs:
        if not os.path.isdir(d):
            continue
        try:
            for e in os.scandir(d):
                if not e.is_file():
                    continue
                t = e.stat().st_mtime
                if OLD_NAME.fullmatch(e.name):
                    found.setdefault(e.name, []).append((t, e.path))
                elif e.name.endswith(".tmp") and OLD_NAME.fullmatch(e.name[:-4]) and time.time() - t > CUT_OFF_S:
                    cut.append(e.path)
        except OSError as e:
            _log_note("core.sonhom:old_code_files", e)
    return {n: [p for _t, p in sorted(v, reverse=True)] for n, v in found.items()}, cut


def move_old_codes(dirs: list, new_dir: str, khoa: bytes) -> bool:
    """Files of 1.0.0–1.0.3 → new_dir, without readable owner keys (while holding code_lock). Only these files are deleted,
    and their folder when it is empty. True: none is left."""
    found, cut = old_code_files(dirs)
    for name, paths in found.items():
        r = Registry(os.path.join(new_dir, name), khoa, paths)
        if r.taken or r.damaged:
            r.save(told=False)
    for p in cut:                                # an export whose save was cut off gave no workbook: nothing to keep
        if not os.path.exists(p[:-4]):
            _drop(p)
    for d in dirs:
        try:
            if os.path.isdir(d) and not os.listdir(d):
                os.rmdir(d)
        except OSError as e:
            _log_note("core.sonhom:move_old_codes", e)
    found, cut = old_code_files(dirs)
    return not found and not cut


# ---------------------------------------------------------------- dựng sổ
def lots_from_layer(layer) -> list:
    """LotRow cho mọi lô (diện tích tính, tâm lô VN-2000 / WGS 84)."""
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject

    from ._archive_bits import area_ha_of, _jsonable

    crs = layer.crs()
    xf = QgsCoordinateTransform(crs, QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
    names = layer.fields().names()
    out = []
    for f in layer.getFeatures():
        attrs = {n: _jsonable(v) for n, v in zip(names, f.attributes())}
        g = f.geometry() if f.hasGeometry() else None
        if g is not None and not g.isEmpty():
            gv = g if g.isGeosValid() else g.makeValid()
            p = gv.pointOnSurface().asPoint()
            try:
                ll = xf.transform(p)
                lon, lat = ll.x(), ll.y()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.sonhom:lots_from_layer", _td_e)
                lon = lat = None
            out.append(LotRow(f.id(), area_ha_of(gv, crs), attrs, lon, lat, p.x(), p.y()))
        else:
            out.append(LotRow(f.id(), 0.0, attrs))
    return out


def lots_from_features(features, names: list, crs, tctx=None) -> list:
    """Như lots_from_layer nhưng đọc từ một nguồn đối tượng bất kỳ (QgsVectorLayerFeatureSource ở luồng nền)."""
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCoordinateTransformContext

    from ._archive_bits import _jsonable, area_ha_of

    xf = QgsCoordinateTransform(crs, QgsCoordinateReferenceSystem("EPSG:4326"),
                                tctx if tctx is not None else QgsCoordinateTransformContext())
    out = []
    for f in features:
        attrs = {n: _jsonable(v) for n, v in zip(names, f.attributes())}
        g = f.geometry() if f.hasGeometry() else None
        if g is not None and not g.isEmpty():
            gv = g if g.isGeosValid() else g.makeValid()
            p = gv.pointOnSurface().asPoint()
            try:
                ll = xf.transform(p)
                lon, lat = ll.x(), ll.y()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.sonhom:lots_from_features", _td_e)
                lon = lat = None
            out.append(LotRow(f.id(), area_ha_of(gv, crs, tctx), attrs, lon, lat, p.x(), p.y()))
        else:
            out.append(LotRow(f.id(), 0.0, attrs))
    return out


def layer_fingerprint(lots: list) -> str:
    h = hashlib.sha256()
    for lot in sorted(lots, key=lambda x: x.fid):
        h.update(f"{lot.fid}|{lot.area_ha:.6f}|".encode())
        h.update(json.dumps(lot.attrs, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    return h.hexdigest()[:16]


def build(lots: list, field_names: list, registry: Registry, members: list | None = None, mapping: dict | None = None,
          source_list: str = "", layer_name: str = "", layer_key: str = "", area_ha_tol: float = 0.1,
          area_pct_tol: float = 5.0) -> Book:
    """Ghép lô với thành viên, tính diện tích, tìm sai lệch S01–S09."""
    r = FP.roles(field_names)
    name_f, birth_f, id_f = r.get("owner"), r.get("birth"), r.get("idno")
    mtv_f = r.get("member")
    vil_f, com_f = r.get("village"), r.get("commune")
    doc_f = r.get("area_doc")
    from_layer = members is None
    if from_layer:
        # gom thành viên từ thuộc tính lớp
        by = {}
        for lot in lots:
            a = lot.attrs
            k = owner_key(a.get(name_f) if name_f else "", a.get(birth_f) if birth_f else "",
                          a.get(id_f) if id_f else "")
            if not k:
                continue
            m = by.get(k)
            if m is None:
                d = {"ten": uni(a.get(name_f)) if name_f else "", "nam_sinh": year_of(a.get(birth_f)) if birth_f else "",
                     "cccd": norm_id(a.get(id_f)) if id_f else "", "thon": uni(a.get(vil_f)) if vil_f else "",
                     "xa": uni(a.get(com_f)) if com_f else ""}
                for role, pats in (("sdt", MEMBER_COLS["sdt"][1]), ("ngay_vao", MEMBER_COLS["ngay_vao"][1]),
                                   ("dia_chi", MEMBER_COLS["dia_chi"][1])):
                    f = next((n for n in field_names if FP.norm(n) in pats), None)
                    if f:
                        d[role] = uni(a.get(f))
                m = by[k] = Member("", d, None)
            elif not m.data.get("cccd") and id_f and norm_id(a.get(id_f)):
                m.data["cccd"] = norm_id(a.get(id_f))
        members = list(by.values())
    members = list(members)
    anon = set(registry.d.get("anon", []))
    for m in members:
        if not m.ma_tv:
            m.ma_tv = registry.code_for(m.key) if m.key else ""
        m.anon = m.ma_tv in anon
        m.lots, m.area_ha, m.area_doc_ha, m.issues = [], 0.0, 0.0, []
    by_code = {m.ma_tv: m for m in members if m.ma_tv}
    by_id = {}
    by_name = defaultdict(list)
    for m in members:
        i = norm_id(m.data.get("cccd"))
        if len(i) in (9, 12):
            by_id.setdefault(i, m)
        n = FP.norm(m.data.get("ten", ""))
        if n:
            by_name[(n, year_of(m.data.get("nam_sinh")))].append(m)
            by_name[(n, "")].append(m)
    disc = []
    unmatched = []
    conflicts = set()
    by_key = {m.key: m for m in members if m.key} if from_layer else {}
    for lot in lots:
        a = lot.attrs
        m = None
        if from_layer:
            m = by_key.get(owner_key(a.get(name_f) if name_f else "", a.get(birth_f) if birth_f else "",
                                     a.get(id_f) if id_f else ""))
        if m is None and mtv_f and uni(a.get(mtv_f)):
            m = by_code.get(uni(a.get(mtv_f)))
        lid = norm_id(a.get(id_f)) if id_f else ""
        lname = FP.norm(uni(a.get(name_f))) if name_f else ""
        if m is None and len(lid) in (9, 12):
            m = by_id.get(lid)
            if m is not None and lname and FP.norm(m.data.get("ten", "")) and \
                    FP.norm(m.data.get("ten", "")) != lname and not from_layer:
                conflicts.add((m.ma_tv, lot.fid))
        if m is None and lname:
            cands = by_name.get((lname, year_of(a.get(birth_f)) if birth_f else "")) or by_name.get((lname, ""), [])
            if len(cands) == 1:
                m = cands[0]
                mi = norm_id(m.data.get("cccd"))
                if not from_layer and len(lid) in (9, 12) and len(mi) in (9, 12) and lid != mi:
                    conflicts.add((m.ma_tv, lot.fid))
            elif len(cands) > 1 and vil_f:
                v = FP.norm(uni(a.get(vil_f)))
                cc = [c for c in cands if FP.norm(c.data.get("thon", "")) == v]
                m = cc[0] if len(cc) == 1 else None
        if m is None:
            unmatched.append(lot.fid)
            continue
        lot.ma_tv = m.ma_tv
        m.lots.append(lot.fid)
        m.area_ha += lot.area_ha
        if doc_f:
            try:
                x = float(str(a.get(doc_f) or 0).replace(",", "."))
            except ValueError:
                x = 0.0
            m.area_doc_ha += x
    # m² hay ha cho diện tích GCN
    if doc_f:
        tot_doc = sum(m.area_doc_ha for m in members)
        tot = sum(m.area_ha for m in members)
        if tot > 0 and tot_doc > 100 * tot:
            for m in members:
                m.area_doc_ha /= 10000.0
    for ma, fid in sorted(conflicts):
        disc.append(("S04", "loi", f"{ma} / lô fid {fid}", "Số CCCD hoặc họ tên trên lớp khác danh sách thành viên"))
    for fid in unmatched:
        disc.append(("S02", "loi", f"lô fid {fid}", "Không tìm được thành viên theo mã / CCCD / họ tên + năm sinh"))
    for m in members:
        who = m.ma_tv or (f"dòng {m.row}" if m.row else "?")
        if not m.key and not m.ma_tv:
            disc.append(("S07", "loi", who, "Thiếu cả mã thành viên, CCCD và họ tên"))
            m.issues.append("S07")
        if not m.lots and not m.left:
            disc.append(("S01", "canh_bao", who, "Có trong danh sách nhưng không có lô nào trên lớp"))
            m.issues.append("S01")
        if m.left and m.lots:
            disc.append(("S05", "loi", who, f"Đã ra nhóm nhưng lớp còn {len(m.lots)} lô"))
            m.issues.append("S05")
        decl = m.data.get("dien_tich", "")
        if decl and m.lots:
            try:
                dv = float(str(decl).replace(",", "."))
                if abs(dv - m.area_ha) > area_ha_tol and abs(dv - m.area_ha) > m.area_ha * area_pct_tol / 100:
                    disc.append(("S03", "canh_bao", who, f"Khai {dv:.2f} ha, lô đo {m.area_ha:.2f} ha".replace(".", ",")))
                    m.issues.append("S03")
            except ValueError:
                pass
        if not from_layer and not m.left:
            miss = []
            if not (m.data.get("sdt") or m.data.get("dia_chi")):
                miss.append("liên hệ")
            for role, lab in (("ngay_vao", "ngày vào"), ("loai_so_huu", "loại sở hữu"), ("san_pham", "sản phẩm chính")):
                if not m.data.get(role):
                    miss.append(lab)
            if miss:
                disc.append(("S06", "canh_bao", who, "Thiếu: " + ", ".join(miss)))
                m.issues.append("S06")
        if doc_f and m.lots and 0 < m.area_doc_ha < m.area_ha * 0.99:
            disc.append(("S08", "canh_bao", who, f"GCN {m.area_doc_ha:.4f} ha < lô {m.area_ha:.4f} ha".replace(".", ",")))
            m.issues.append("S08")
        if not FP.norm(m.data.get("dong_y", "")) in ("co", "x", "dadongy", "1", "true", "yes", "roi") and \
                not re.search(r"\d{1,2}/\d{1,2}/\d{4}", m.data.get("dong_y", "")):
            m.issues.append("S09")
    n9 = sum(1 for m in members if "S09" in m.issues)
    if n9:
        disc.append(("S09", "thong_tin", f"{n9} thành viên", "Chưa có cột / giá trị “Đã có đồng ý” trong danh sách"))
    return Book(members, lots, unmatched, disc, r, mapping or {}, source_list, layer_name, layer_key,
                layer_fingerprint(lots), file_hash(source_list), dt.datetime.now().isoformat(timespec="seconds"))


# ---------------------------------------------------------------- thống kê
def age_group(age) -> str:
    if age is None:
        return "(chưa rõ)"
    for lo, hi, lab in AGE_GROUPS:
        if lo <= age <= hi:
            return lab
    return "< 1 năm"


def area_class(ha: float) -> str:
    for lo, hi, lab in AREA_CLASSES:
        if lo <= ha < hi:
            return lab
    return AREA_CLASSES[-1][2]


def stats(book: Book, today: dt.date | None = None) -> dict:
    """Bảng thống kê: theo xã–thôn, năm trồng–loài, cấp diện tích lô, tổng quan."""
    t = today or dt.date.today()
    r = book.roles
    lots = book.lots
    tot = sum(x.area_ha for x in lots)
    xt = defaultdict(lambda: [set(), 0, 0.0])
    for lot in lots:
        a = lot.attrs
        k = (uni(a.get(r["commune"])) if r.get("commune") else "(chưa rõ)",
             uni(a.get(r["village"])) if r.get("village") else "(chưa rõ)")
        xt[k][0].add(lot.ma_tv or f"?{lot.fid}")
        xt[k][1] += 1
        xt[k][2] += lot.area_ha
    ny = defaultdict(lambda: [0, 0.0])
    for lot in lots:
        a = lot.attrs
        sp = uni(a.get(r["species"])) if r.get("species") else ""
        y = year_of(a.get(r["year"])) if r.get("year") else ""
        age = (t.year - int(y)) if y else None
        ny[(sp or "(chưa rõ)", y or "(chưa rõ)", age, age_group(age))][0] += 1
        ny[(sp or "(chưa rõ)", y or "(chưa rõ)", age, age_group(age))][1] += lot.area_ha
    ac = defaultdict(lambda: [0, 0.0])
    for lot in lots:
        k = area_class(lot.area_ha)
        ac[k][0] += 1
        ac[k][1] += lot.area_ha
    active = [m for m in book.members if not m.left]
    per = sorted(m.area_ha for m in active if m.lots)
    return {
        "total_ha": tot, "n_lots": len(lots), "n_members": len(book.members), "n_active": len(active),
        "n_left": len(book.members) - len(active),
        "per_member": (per[0], per[len(per) // 2], per[-1], sum(per) / len(per)) if per else (0, 0, 0, 0),
        "xa_thon": sorted(((k[0], k[1], len(v[0]), v[1], v[2]) for k, v in xt.items()), key=lambda x: (x[0], x[1])),
        "nam_loai": sorted(((k[0], k[1], k[2], k[3], v[0], v[1]) for k, v in ny.items()),
                           key=lambda x: (x[0], str(x[1]))),
        "cap_dt": [(lab, ac[lab][0], ac[lab][1]) for _lo, _hi, lab in AREA_CLASSES if lab in ac],
    }


# ---------------------------------------------------------------- ghi sổ Excel
def _source_label(key: str) -> str:
    """File name (and table) of the source — a workbook is sent to others, the path on this computer is not for them."""
    p, bar, sub = key.partition("|")
    return re.split(r"[\\/]", p)[-1] + bar + sub


def write_book(path: str, book: Book, st: dict, changes: list | None = None, registry: Registry | None = None,
               full_ids: bool = False, version: str = "") -> dict:
    """Ghi sổ 9 trang. Ghi vào tệp tạm rồi thay tệp cũ (tệp đang mở trong Excel → PermissionError, tệp cũ còn nguyên)."""
    r = book.roles
    disc_count = book.counts()
    ov = [("Lớp lô", book.layer_name), ("Danh sách thành viên", os.path.basename(book.source_list) or
                                         "(gom từ thuộc tính lớp lô)"),
          ("Cập nhật lúc", book.built.replace("T", " ")), ("Số thành viên", st["n_members"]),
          ("  đang tham gia", st["n_active"]), ("  đã ra nhóm", st["n_left"]), ("Số lô", st["n_lots"]),
          ("Tổng diện tích lô (ha, đo trên lớp)", round(st["total_ha"], 4)),
          ("Diện tích bình quân / thành viên (ha)", round(st["per_member"][3], 4)),
          ("Diện tích nhỏ nhất / trung vị / lớn nhất của thành viên (ha)",
           " / ".join(f"{x:.2f}".replace(".", ",") for x in st["per_member"][:3])),
          ("Lô chưa ghép được thành viên", len(book.unmatched))]
    for lab, n, ha in st.get("cap_dt", []):
        ov.append((f"Lô {lab}", f"{n} lô, {ha:.4f} ha".replace(".", ",")))
    for code, (lab, sev, _fix) in DISC.items():
        ov.append((f"{code} {lab}", disc_count.get(code, 0)))
    ov += [("Trạng thái sổ", {"green": "Khớp, không sai lệch", "yellow": "Có sai lệch cần xem",
                              "red": "Có sai lệch nghiêm trọng"}[book.light()]),
           ("Lưu giữ hồ sơ", "FSC-STD-30-005 V2-1 khoản 10.2: lưu hồ sơ thành viên tối thiểu 5 năm"),
           ("Dữ liệu cá nhân", "Sổ chứa dữ liệu cá nhân (Luật 91/2025/QH15): chỉ dùng nội bộ nhóm; gửi ra ngoài dùng "
                               "“Xuất bản chia sẻ”. CCCD " + ("in đủ" if full_ids else "đã che, chỉ còn 4 số cuối")),
           ("Nguồn đối chiếu FSC", "FSC-STD-30-005 V2-1 khoản 10.1 a: tên, liên hệ, ngày vào / ra và lý do, số lượng và "
                                   "diện tích đơn vị quản lý, vị trí, loại sở hữu, sản phẩm chính, mã chứng chỉ phụ")]
    s_ov = X.Sheet("Tổng quan", [X.Col("Mục", "s", width=58), X.Col("Giá trị", "s", width=60)],
                   [[k, v if isinstance(v, str) else str(v).replace(".", ",") if isinstance(v, float) else str(v)]
                    for k, v in ov], filter=False)
    lot_by = {x.fid: x for x in book.lots}

    def mrow(m):
        d = m.data
        lons = [lot_by[f].lon for f in m.lots if lot_by[f].lon is not None]
        lats = [lot_by[f].lat for f in m.lots if lot_by[f].lat is not None]
        name = f"(ẩn danh {m.ma_tv})" if m.anon else d.get("ten", "")
        cccd = "" if m.anon else (norm_id(d.get("cccd")) if full_ids else mask_id(d.get("cccd", "")))
        return [m.ma_tv, name, d.get("nam_sinh", "") if not m.anon else "", cccd,
                "" if m.anon else d.get("sdt", ""), "" if m.anon else d.get("dia_chi", ""), d.get("thon", ""),
                d.get("xa", ""), d.get("ngay_vao", ""), d.get("ngay_ra", ""), d.get("ly_do_ra", ""), len(m.lots),
                round(m.area_ha, 4), round(sum(lons) / len(lons), 6) if lons else None,
                round(sum(lats) / len(lats), 6) if lats else None, d.get("loai_so_huu", ""), d.get("san_pham", ""),
                d.get("ma_cc_phu", ""), d.get("eudr_ref", ""), d.get("dong_y", ""),
                "Đã ra" if m.left else "Đang tham gia", ", ".join(m.issues)]

    s_tv = X.Sheet("Thành viên", [X.Col("Mã TV"), X.Col("Họ tên", width=26), X.Col("Năm sinh"),
                                  X.Col("CCCD" + ("" if full_ids else " (che)")), X.Col("Điện thoại"), X.Col("Địa chỉ"),
                                  X.Col("Thôn"), X.Col("Xã"), X.Col("Ngày vào nhóm"), X.Col("Ngày ra"),
                                  X.Col("Lý do ra"), X.Col("Số lô", "i"), X.Col("Diện tích (ha)", "f", 4),
                                  X.Col("Kinh độ tâm", "f", 6), X.Col("Vĩ độ tâm", "f", 6), X.Col("Loại sở hữu"),
                                  X.Col("Sản phẩm chính"), X.Col("Mã chứng chỉ phụ"), X.Col("Số tham chiếu EUDR"),
                                  X.Col("Đồng ý xử lý DLCN"), X.Col("Trạng thái"), X.Col("Sai lệch")],
                   [mrow(m) for m in sorted(book.members, key=lambda m: m.ma_tv)])
    lot_cols = [X.Col("fid", "i"), X.Col("Mã TV"), X.Col("Tiểu khu"), X.Col("Khoảnh"), X.Col("Lô"),
                X.Col("Diện tích đo (ha)", "f", 4), X.Col("Diện tích ghi (ha)", "f", 4), X.Col("Loài cây"),
                X.Col("Năm trồng"), X.Col("Tuổi", "i"), X.Col("Xã"), X.Col("Thôn"), X.Col("X (hệ lớp)", "f", 3),
                X.Col("Y (hệ lớp)", "f", 3), X.Col("Kinh độ", "f", 6), X.Col("Vĩ độ", "f", 6)]
    today = dt.date.today()

    def lrow(lot):
        a = lot.attrs

        def g(role):
            return uni(a.get(r[role])) if r.get(role) else ""

        y = year_of(a.get(r["year"])) if r.get("year") else ""
        try:
            rec = float(str(a.get(r["area"]) or "").replace(",", ".")) if r.get("area") else None
        except ValueError:
            rec = None
        return [lot.fid, lot.ma_tv, g("tk"), g("k"), g("lo"), round(lot.area_ha, 4), rec, g("species"), y,
                (today.year - int(y)) if y else None, g("commune"), g("village"), lot.x, lot.y, lot.lon, lot.lat]

    s_lo = X.Sheet("Lô", lot_cols, [lrow(x) for x in sorted(book.lots, key=lambda x: x.fid)])
    s_xt = X.Sheet("Theo xã - thôn", [X.Col("Xã"), X.Col("Thôn"), X.Col("Số thành viên", "i"), X.Col("Số lô", "i"),
                                      X.Col("Diện tích (ha)", "f", 4)],
                   [list(x) for x in st["xa_thon"]] + [X.Bold(["Tổng cộng", "", st["n_active"], st["n_lots"],
                                                               round(st["total_ha"], 4)])])
    s_ny = X.Sheet("Theo năm trồng - loài", [X.Col("Loài cây"), X.Col("Năm trồng"), X.Col("Tuổi", "i"),
                                             X.Col("Nhóm tuổi"), X.Col("Số lô", "i"), X.Col("Diện tích (ha)", "f", 4)],
                   [list(x) for x in st["nam_loai"]] + [X.Bold(["Tổng cộng", "", None, "", st["n_lots"],
                                                                round(st["total_ha"], 4)])])
    ch_rows = []
    for c in changes or []:
        ch_rows.append([c.get("loai_ten", ""), c.get("fid_cu", ""), c.get("fid_moi", ""), c.get("dt_cu_ha"),
                        c.get("dt_moi_ha"), c.get("truong_doi", ""), c.get("ly_do", ""), c.get("ly_do_ten", ""),
                        c.get("duyet_luc", "")])
    s_bd = X.Sheet("Biến động", [X.Col("Loại biến động"), X.Col("fid cũ"), X.Col("fid mới"), X.Col("DT cũ (ha)", "f", 4),
                                 X.Col("DT mới (ha)", "f", 4), X.Col("Trường đổi"), X.Col("Mã nguyên nhân"),
                                 X.Col("Nguyên nhân"), X.Col("Duyệt lúc")],
                   ch_rows or [["(chưa có biến động đã chốt)", "", "", None, None, "", "", "", ""]])
    s_sl = X.Sheet("Sai lệch", [X.Col("Mã"), X.Col("Mức"), X.Col("Đối tượng"), X.Col("Nội dung", width=60),
                                X.Col("Cách xử lý", width=50)],
                   [[c, SEV_NAME[s], who, msg, DISC[c][2]] for c, s, who, msg in book.disc])
    logs = (registry.d.get("log", []) if registry is not None else [])
    s_nk = X.Sheet("Nhật ký", [X.Col("Lúc"), X.Col("Việc"), X.Col("Chi tiết", width=70)], [list(x) for x in logs])
    meta = [("phien_ban_plugin", version), ("lop", book.layer_name), ("khoa_lop", _source_label(book.layer_key)),
            ("dau_van_tay_lop", book.fp_layer), ("danh_sach", os.path.basename(book.source_list or "")),
            ("dau_van_tay_danh_sach", book.fp_list), ("dung_luc", book.built), ("den", book.light()),
            ("anh_xa_cot", json.dumps({k: v for k, v in book.mapping.items()}, ensure_ascii=False))]
    s_meta = X.Sheet("_meta", [X.Col("khoa"), X.Col("gia_tri", width=60)], [list(x) for x in meta], filter=False)
    tmp = path + ".tmp.xlsx"
    res = X.write(tmp, [s_ov, s_tv, s_lo, s_xt, s_ny, s_bd, s_sl, s_nk, s_meta], title="Sổ nhóm",
                  creator="Forest and Parcel Toolkit", app="QGIS")
    os.replace(tmp, path)
    return res


def read_meta(path: str) -> dict:
    """Đọc trang _meta của sổ đã ghi (để biết sổ còn khớp dữ liệu nguồn không)."""
    from . import xlsxr

    try:
        names = xlsxr.sheet_names(path)
        if "_meta" not in names:
            return {}
        rows = xlsxr.read_table(path, "_meta")
        out = {}
        for r in rows[1:]:
            if r and r[0]:
                v = r[1] if len(r) > 1 else None
                out[str(r[0])] = "" if v is None else str(v)
        return out
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.sonhom:read_meta", _td_e)
        return {}
