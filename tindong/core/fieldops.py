"""Quản lý trường: đổi tên, bí danh, đổi kiểu / độ dài / số lẻ, thêm, nhân bản, xóa trường; chuẩn hóa tên;
kiểu nhập (danh sách chọn, danh mục mã, khoảng năm, mặc định diện tích, bắt buộc); xuất bản sao theo thứ tự mới.

Cách làm an toàn:
- Mọi thay đổi cấu trúc nằm trong MỘT lệnh hoàn tác của QGIS (Ctrl+Z bỏ cả đợt), lớp ở chế độ sửa; chỉ ghi vào tệp khi
  bạn bấm Lưu lớp. Bí danh và kiểu nhập là cấu hình của lớp trong project (không đổi dữ liệu).
- Đổi kiểu = thêm trường tạm đúng kiểu mới → chép giá trị đã chuyển → xóa trường cũ → đặt lại tên (QGIS không cho đổi
  kiểu tại chỗ). Trường đổi kiểu chuyển xuống cuối bảng; muốn đúng thứ tự thì dùng Xuất bản sao theo thứ tự mới.
- Chuyển giá trị có báo cáo trước: bao nhiêu ô chuyển được, làm tròn, cắt bớt, không chuyển được (thành trống).
- Đổi tên thì sửa luôn tên trường trong kiểu (phân loại, luật), nhãn và biểu thức hiển thị của lớp.
- Shapefile: tên trường tối đa 10 byte, nên dùng chữ không dấu; plugin kiểm trước khi ghi.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import time
import unicodedata
from dataclasses import dataclass, field, replace

from qgis.core import (QgsDefaultValue, QgsEditorWidgetSetup, QgsExpression, QgsExpressionContext,
                       QgsExpressionContextUtils, QgsFeature, QgsFeatureRequest, QgsField, QgsFieldConstraints,
                       QgsFields, QgsProject, QgsVectorDataProvider, QgsVectorFileWriter)
from qgis.PyQt.QtCore import QDate, QDateTime

from . import area as AR
from . import codes as CD
from . import fingerprint as FP
from . import vnenc as V
from .log import note as _log_note
from ..compat import T_BOOL, T_DATE, T_DBL, T_INT, T_LL, T_STR  # kiểu trường hợp QGIS 3 / 4

KINDS = {"text": "Chữ", "int": "Số nguyên", "int64": "Số nguyên lớn", "real": "Số thực", "date": "Ngày",
         "bool": "Đúng / Sai"}
_QT = {"text": T_STR, "int": T_INT, "int64": T_LL, "real": T_DBL,
       "date": T_DATE, "bool": T_BOOL}
_TN = {"text": "String", "int": "Integer", "int64": "Integer64", "real": "Real", "date": "Date", "bool": "Boolean"}
# tên chuẩn theo bảng trường dữ liệu lô của Sổ tay hướng dẫn kỹ thuật kiểm kê rừng (Cục Kiểm lâm)
STANDARD = {"tk": "tk", "k": "khoanh", "lo": "lo", "area": "dtich", "year": "namtr", "species": "sldlr",
            "owner": "churung", "owner_code": "machur", "owner_type": "dtuong", "commune": "xa", "village": "ddanh",
            "sheet": "tobando", "parcel": "thuad", "purpose": "malr3", "origin": "nggocr", "plant_origin": "nggocrt",
            "dispute": "trchap", "tenure": "quyensd", "contract": "khoan", "old_lot": "locu", "canopy": "ktan",
            "age_class": "captuoi", "volume": "mgolo", "place": "ddanh"}


@dataclass
class Spec:
    """Trạng thái muốn có của một trường. orig = tên hiện tại (None: trường mới)."""
    orig: str | None
    name: str
    kind: str
    length: int = 0
    precision: int = 0
    alias: str = ""
    delete: bool = False
    copy_of: str = ""        # trường mới: chép giá trị từ trường này
    fill_expr: str = ""      # trường mới: điền bằng biểu thức QGIS

    @property
    def new(self) -> bool:
        return self.orig is None


@dataclass
class Plan:
    deletes: list = field(default_factory=list)      # [tên gốc]
    retypes: list = field(default_factory=list)      # [Spec]
    renames: dict = field(default_factory=dict)      # tên gốc → tên mới
    adds: list = field(default_factory=list)         # [Spec]
    aliases: dict = field(default_factory=dict)      # tên cuối → bí danh ('' = bỏ)
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    conversions: dict = field(default_factory=dict)  # tên gốc → Conversion
    swaps: list = field(default_factory=list)        # [Spec] đổi tên qua trường tạm (chỉ khác hoa thường / trùng tên cũ)

    def empty(self) -> bool:
        return not (self.deletes or self.retypes or self.renames or self.adds or self.aliases or self.swaps)

    def lines(self) -> list:
        out = []
        for n in self.deletes:
            out.append(f"Xóa trường {n}")
        for s in self.retypes:
            c = self.conversions.get(s.orig)
            out.append(f"Đổi kiểu {s.orig} → {KINDS.get(s.kind, s.kind)}{_size(s)}" + (f" ({c.text()})" if c else ""))
        for a, b in self.renames.items():
            out.append(f"Đổi tên {a} → {b}")
        for sp in self.swaps:
            out.append(f"Đổi tên {sp.orig} → {sp.name} (qua trường tạm; trường chuyển xuống cuối bảng)")
        for s in self.adds:
            src = f", chép từ {s.copy_of}" if s.copy_of else (f", điền bằng {s.fill_expr}" if s.fill_expr else "")
            out.append(f"Thêm trường {s.name} ({KINDS.get(s.kind, s.kind)}{_size(s)}{src})")
        for n, a in self.aliases.items():
            out.append(f"Bí danh {n}: “{a}”" if a else f"Bỏ bí danh {n}")
        return out


@dataclass
class Conversion:
    total: int = 0
    ok: int = 0
    rounded: int = 0
    truncated: int = 0
    failed: int = 0
    examples: list = field(default_factory=list)     # [(giá trị cũ, lý do)] — không ghi giá trị trường cá nhân

    def text(self) -> str:
        parts = [f"{self.ok}/{self.total} ô chuyển được"]
        if self.rounded:
            parts.append(f"{self.rounded} làm tròn")
        if self.truncated:
            parts.append(f"{self.truncated} cắt bớt")
        if self.failed:
            parts.append(f"{self.failed} không chuyển được → trống")
        return ", ".join(parts)


def _size(s: Spec) -> str:
    if s.kind == "text" and s.length:
        return f", dài {s.length}"
    if s.kind == "real" and (s.length or s.precision):
        return (f", {s.length} chữ số" if s.length else "") + f", {s.precision} số lẻ"
    return ""


# ---------------------------------------------------------------- đọc trường
def kind_of(f) -> str:
    t = f.typeName().lower()
    try:
        vt = int(f.type())
    except TypeError:
        vt = int(getattr(f.type(), "value", 0))
    if vt in (2, 3) or t in ("integer", "int", "int4", "smallint", "int2", "mediumint", "integer32"):
        return "int"
    if vt in (4, 5) or t in ("integer64", "int8", "bigint", "long"):
        return "int64"
    if vt == 6 or t in ("real", "double", "float", "numeric", "decimal", "float8", "float4"):
        return "real" if not (t in ("numeric", "decimal") and f.precision() == 0 and f.length() and
                              f.length() <= 9) else "int"
    if vt == 14 or t == "date":
        return "date"
    if vt == 1 or t in ("boolean", "bool"):
        return "bool"
    if vt == 16 or "datetime" in t or "timestamp" in t:
        return "text" if False else "date"
    return "text"


def specs_of(layer) -> list:
    out = []
    flds = layer.fields()
    for i in range(flds.count()):
        f = flds.at(i)
        out.append(Spec(f.name(), f.name(), kind_of(f), max(0, f.length()), max(0, f.precision()),
                        layer.attributeAlias(i) or ""))
    return out


def fmt_of(layer) -> str:
    """'shp' | 'gpkg' | 'memory' | 'geojson' | 'tab' | 'other'."""
    try:
        prov = layer.dataProvider().name()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.fieldops:fmt_of", _td_e)
        return "other"
    if prov == "memory":
        return "memory"
    src = (layer.source() or "").split("|")[0].lower()
    for ext, k in ((".shp", "shp"), (".gpkg", "gpkg"), (".geojson", "geojson"), (".json", "geojson"), (".tab", "tab"),
                   (".sqlite", "gpkg")):
        if src.endswith(ext):
            return k
    return "other"


def caps(layer) -> dict:
    """Việc provider cho làm: thêm / xóa / đổi tên trường, sửa giá trị."""
    try:
        c = layer.dataProvider().capabilities()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.fieldops:caps", _td_e)
        return {"add": False, "delete": False, "rename": False, "values": False}
    C = QgsVectorDataProvider

    def has(flag):
        try:
            return bool(c & flag)
        except TypeError:
            return bool(int(c) & int(flag))

    return {"add": has(C.AddAttributes), "delete": has(C.DeleteAttributes), "rename": has(C.RenameAttributes),
            "values": has(C.ChangeAttributeValues)}


# ---------------------------------------------------------------- tên trường
def plain(name: str) -> str:
    s = unicodedata.normalize("NFD", str(name or ""))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").replace("đ", "d").replace("Đ", "D")
    return s


def safe_name(name: str, limit: int = 10, taken: set | None = None) -> str:
    """Tên an toàn cho Shapefile: không dấu, chỉ chữ / số / _, bắt đầu bằng chữ, tối đa 10 byte, không trùng."""
    s = re.sub(r"[^A-Za-z0-9_]+", "_", plain(name)).strip("_") or "truong"
    if s[0].isdigit():
        s = "f_" + s
    s = s[:limit]
    taken = {t.lower() for t in (taken or set())}
    base, k = s, 1
    while s.lower() in taken:
        suf = str(k)
        s = base[:limit - len(suf)] + suf
        k += 1
    return s


def check_names(specs: list, fmt: str) -> tuple[list, list]:
    """(lỗi, cảnh báo) về tên trường."""
    errs, warns = [], []
    seen = {}
    for s in specs:
        if s.delete:
            continue
        n = s.name.strip()
        if not n:
            errs.append(f"Trường {s.orig or '(mới)'}: tên trống")
            continue
        if n != s.name:
            errs.append(f"Tên “{s.name}” có khoảng trắng ở đầu / cuối")
        k = n.lower()
        if k in seen:
            errs.append(f"Tên trùng: “{n}” và “{seen[k]}” (không phân biệt hoa thường)")
        seen[k] = n
        if fmt == "shp":
            if len(n.encode("utf-8")) > 10:
                errs.append(f"“{n}” dài {len(n.encode('utf-8'))} byte — Shapefile tối đa 10 byte (gợi ý: "
                            f"{safe_name(n, taken=set(seen) - {k})})")
            elif plain(n) != n or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n):
                warns.append(f"“{n}” có dấu / ký tự đặc biệt — phần mềm khác có thể đọc sai tên trường Shapefile")
        elif not re.fullmatch(r"[^\"'\n\r\t]+", n):
            errs.append(f"“{n}” có dấu nháy hoặc xuống dòng")
        if fmt == "gpkg" and k == "fid" and (s.orig or "").lower() != "fid":
            errs.append("“fid” là khóa của GeoPackage — chọn tên khác")
    return errs, warns


def standard_names(layer, idn=None) -> list:
    """[(tên hiện tại, tên đề nghị, lý do)] — theo bảng trường lô của Sổ tay kiểm kê rừng (chỉ trường nhận chắc bằng
    tên) và tên an toàn cho Shapefile."""
    from . import layer_ident as LI

    idn = idn or LI.identify(layer)
    names = layer.fields().names()
    lower = {n.lower() for n in names}
    out = []
    for role, n in idn.roles.items():
        std = STANDARD.get(role)
        if not std or n == std or (idn.how.get(role) not in ("tên", "tên gần đúng")):
            continue
        if std.lower() in lower and std.lower() != n.lower():
            continue
        out.append((n, std, f"tên chuẩn Sổ tay kiểm kê rừng cho {FP.ROLE_NAMES.get(role, role).lower()}"))
    return out


def safe_names(layer) -> list:
    names = layer.fields().names()
    taken = set(names)
    out = []
    for n in names:
        if len(n.encode("utf-8")) <= 10 and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n):
            continue
        new = safe_name(n, taken=taken - {n})
        taken.add(new)
        out.append((n, new, "tên an toàn cho Shapefile (không dấu, ≤ 10 byte)"))
    return out


# ---------------------------------------------------------------- chuyển giá trị
_NUM = re.compile(r"^[+-]?\d+([.,]\d+)?$")


def parse_number(v):
    """'1,23' → 1.23; '1.234,5' → 1234.5; '1,234.5' → 1234.5; '12' → 12.0; None nếu không phải số."""
    if v is None:
        return None
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(" ", "").replace(" ", "")
    if not s or s.upper() == "NULL":
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):       # 1.234,5
            s = s.replace(".", "").replace(",", ".")
        else:                                 # 1,234.5
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) <= 3 and parts[0] not in ("0", "-0"):
            s = s.replace(",", "")            # 1,234 (nghìn) — trường hợp hiếm, coi là phần nghìn
        else:
            s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def parse_date(v):
    if v is None:
        return None
    if isinstance(v, QDate):
        return v if v.isValid() else None
    if isinstance(v, QDateTime):
        return v.date() if v.isValid() else None
    if isinstance(v, (dt.date, dt.datetime)):
        return QDate(v.year, v.month, v.day)
    s = str(v).strip()
    if not s or s.upper() == "NULL":
        return None
    for rx, order in ((r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$", "dmy"), (r"^(\d{4})[/.\-](\d{1,2})[/.\-](\d{1,2})",
                                                                          "ymd")):
        m = re.match(rx, s)
        if m:
            a, b, c = (int(x) for x in m.groups())
            d, mth, y = (a, b, c) if order == "dmy" else (c, b, a)
            q = QDate(y, mth, d)
            return q if q.isValid() else None
    return None


def convert(v, kind: str, length: int = 0, precision: int = 0) -> tuple:
    """(giá trị mới, trạng thái) — trạng thái '' | 'rounded' | 'truncated' | 'failed' | 'blank'."""
    if v is None:
        return None, "blank"
    try:
        if v.isNull():
            return None, "blank"
    except (AttributeError, TypeError):
        pass
    if isinstance(v, str) and not v.strip():
        return None, "blank"
    if kind in ("int", "int64"):
        x = parse_number(v)
        if x is None:
            return None, "failed"
        r = int(round(x))
        return r, ("rounded" if abs(x - r) > 1e-9 else "")
    if kind == "real":
        x = parse_number(v)
        if x is None:
            return None, "failed"
        if precision and precision > 0:
            y = round(x, precision)
            return y, ("rounded" if abs(y - x) > 1e-12 else "")
        return x, ""
    if kind == "date":
        q = parse_date(v)
        return (q, "") if q is not None else (None, "failed")
    if kind == "bool":
        s = str(v).strip().lower()
        if s in ("1", "true", "t", "yes", "y", "có", "co", "đúng", "dung", "x"):
            return True, ""
        if s in ("0", "false", "f", "no", "n", "không", "khong", "sai"):
            return False, ""
        return None, "failed"
    # chữ
    if isinstance(v, bool):
        s = "1" if v else "0"
    elif isinstance(v, float):
        s = str(int(v)) if v.is_integer() else repr(v)
    elif isinstance(v, (QDate, QDateTime)):
        s = v.toString("dd/MM/yyyy")
    else:
        s = str(v)
    if length and length > 0 and len(s) > length:
        return s[:length], "truncated"
    return s, ""


def preview_conversion(layer, name: str, kind: str, length: int = 0, precision: int = 0,
                       personal: bool = False, limit: int = 200000) -> Conversion:
    c = Conversion()
    i = layer.fields().indexOf(name)
    if i < 0:
        return c
    req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes([i]).setLimit(limit)
    for f in layer.getFeatures(req):
        v = f.attribute(i)
        nv, st = convert(v, kind, length, precision)
        if st == "blank":
            continue
        c.total += 1
        if st == "failed":
            c.failed += 1
        elif st == "rounded":
            c.rounded += 1
            c.ok += 1
        elif st == "truncated":
            c.truncated += 1
            c.ok += 1
        else:
            c.ok += 1
        if st in ("failed", "rounded", "truncated") and len(c.examples) < 5:
            shown = "…" if personal else (V.to_unicode(str(v)) if isinstance(v, str) and V.looks_tcvn3(v) else str(v))
            c.examples.append((shown[:30], {"failed": "không chuyển được", "rounded": "làm tròn",
                                            "truncated": "cắt bớt"}[st]))
    return c


# ---------------------------------------------------------------- lập phương án
def plan(layer, specs: list, personal: set | None = None) -> Plan:
    p = Plan()
    cur = {s.orig: s for s in specs_of(layer)}
    fmt = fmt_of(layer)
    errs, warns = check_names(specs, fmt)
    p.errors += errs
    p.warnings += warns
    cp = caps(layer)
    try:
        pk = {layer.fields().at(i).name() for i in layer.primaryKeyAttributes()}
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.fieldops:plan", _td_e)
        pk = set()
    personal = personal or set()
    for s in specs:
        if s.new:
            if s.delete:
                continue
            p.adds.append(s)
            if s.copy_of and layer.fields().indexOf(s.copy_of) < 0:
                p.errors.append(f"Trường mới {s.name}: không có trường {s.copy_of} để chép")
            if s.fill_expr:
                e = QgsExpression(s.fill_expr)
                if e.hasParserError():
                    p.errors.append(f"Trường mới {s.name}: biểu thức lỗi — {e.parserErrorString()}")
            continue
        old = cur.get(s.orig)
        if old is None:
            p.errors.append(f"Không còn trường {s.orig} trong lớp")
            continue
        if s.orig in pk and (s.delete or s.name != s.orig or s.kind != old.kind):
            p.errors.append(f"{s.orig} là khóa của tệp — không xóa / đổi tên / đổi kiểu")
            continue
        if s.delete:
            p.deletes.append(s.orig)
            continue
        size_changed = (s.kind == "text" and s.length != old.length and s.length > 0) or \
                       (s.kind == "real" and (s.precision != old.precision) and fmt in ("shp", "tab"))
        if s.kind != old.kind or size_changed:
            p.retypes.append(s)
            p.conversions[s.orig] = preview_conversion(layer, s.orig, s.kind, s.length, s.precision,
                                                       personal=s.orig in personal)
        if s.name != s.orig:
            p.renames[s.orig] = s.name
        if (s.alias or "") != (old.alias or ""):
            p.aliases[s.name] = s.alias or ""
    # Đổi tên mà tên mới trùng (không phân biệt hoa thường) tên gốc của một trường còn giữ, hoặc chỉ khác hoa thường:
    # khi Lưu, QGIS xóa → đổi tên → thêm trường, và GeoPackage / Shapefile coi tên không phân biệt hoa thường, nên đổi
    # tên trực tiếp sẽ hỏng giữa chừng (đã xóa trường mà chưa thêm). Các trường này đi đường “thêm tạm → chép → xóa”.
    gone = {n.lower() for n in p.deletes} | {sp.orig.lower() for sp in p.retypes}
    try:
        nocase = layer.dataProvider().name() in ("ogr", "spatialite", "delimitedtext")
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.fieldops:plan", _td_e)
        nocase = True
    while True:
        keep = {n.lower() for n in cur if n is not None} - gone
        moved = [a for a, b in p.renames.items() if (nocase and b.lower() == a.lower() and b != a)
                 or b.lower() in (keep - {a.lower()})]
        if not moved:
            break
        for a in moved:
            b = p.renames.pop(a)
            old = cur[a]
            p.swaps.append(replace(old, name=b, alias=next((x.alias for x in specs if x.orig == a), old.alias)))
            gone.add(a.lower())
    for sp in p.retypes:              # đổi kiểu kèm đổi tên: đặt thẳng tên mới cho trường tạm
        if sp.name != sp.orig:
            p.renames.pop(sp.orig, None)
    if p.swaps:
        p.warnings.append("Đổi tên trùng tên cũ / chỉ khác hoa thường: làm qua trường tạm, trường chuyển xuống cuối bảng")
    if p.deletes and not cp["delete"]:
        p.errors.append("Định dạng / nguồn của lớp không cho xóa trường")
    if p.adds and not cp["add"]:
        p.errors.append("Định dạng / nguồn của lớp không cho thêm trường")
    if (p.renames or p.swaps) and not cp["rename"]:
        p.errors.append("Định dạng / nguồn của lớp không cho đổi tên trường (lưu thành GeoPackage trước)")
    if p.retypes and not (cp["add"] and cp["delete"] and cp["rename"] and cp["values"]):
        p.errors.append("Định dạng / nguồn của lớp không cho đổi kiểu trường (cần thêm, xóa, đổi tên trường)")
    if p.retypes:
        p.warnings.append("Trường đổi kiểu sẽ chuyển xuống cuối bảng (muốn giữ thứ tự: Xuất bản sao theo thứ tự mới)")
    for s in p.retypes:
        c = p.conversions.get(s.orig)
        if c and c.failed:
            p.warnings.append(f"{s.orig}: {c.failed} ô không chuyển được sang {KINDS[s.kind].lower()} sẽ thành trống")
    for n in p.deletes:
        i = layer.fields().indexOf(n)
        if i >= 0:
            filled = sum(1 for f in layer.getFeatures(QgsFeatureRequest().setFlags(
                QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes([i]).setLimit(100000))
                         if not _blank(f.attribute(i)))
            if filled:
                p.warnings.append(f"Xóa {n}: mất dữ liệu của {filled} ô (Ctrl+Z trước khi Lưu lớp để lấy lại)")
    return p


def _blank(v) -> bool:
    if v is None:
        return True
    try:
        if v.isNull():
            return True
    except (AttributeError, TypeError):
        pass
    return isinstance(v, str) and not v.strip()


_DEF_LEN = {"text": 254, "int": 10, "int64": 18, "real": 20, "date": 10, "bool": 1}


def make_field(s: Spec, fmt: str = "", layer=None) -> QgsField:
    """Trường QGIS. Shapefile / MapInfo cần độ dài > 0 (QGIS từ chối trường độ dài 0): dùng mặc định theo kiểu.
    Có lớp: kẹp độ dài / số lẻ trong giới hạn kiểu của nguồn (ví dụ số nguyên Shapefile tối đa 11 chữ số)."""
    n, pr = int(s.length or 0), int(s.precision or 0)
    if s.kind in ("int", "int64", "date", "bool") and fmt not in ("shp", "tab"):
        n, pr = 0, 0
    if fmt in ("shp", "tab") and n <= 0:
        n = _DEF_LEN.get(s.kind, 0)
        if s.kind == "real" and pr <= 0:
            pr = 6
    if layer is not None:
        try:
            for nt in layer.dataProvider().nativeTypes():
                if nt.mType == _QT[s.kind]:
                    if nt.mMaxLen > 0:
                        n = min(max(n, nt.mMinLen), nt.mMaxLen) if n > 0 else n
                    if nt.mMaxPrec >= 0 and s.kind == "real":
                        pr = min(max(pr, nt.mMinPrec), nt.mMaxPrec)
                    break
        except Exception as e:  # noqa: BLE001
            _log_note("core.fieldops:make_field", e)
    if s.kind == "real" and n and pr >= n:
        pr = max(0, n - 2)
    return QgsField(s.name, _QT[s.kind], _TN[s.kind], n, pr)


def _tmp_name(layer, k=1) -> str:
    names = {n.lower() for n in layer.fields().names()}
    while f"td_t{k}" in names:
        k += 1
    return f"td_t{k}"


# ---------------------------------------------------------------- áp dụng
def apply(layer, specs: list, retarget: bool = True, personal: set | None = None) -> dict:
    """Áp các thay đổi trong MỘT lệnh hoàn tác (tự bật sửa lớp). Trả báo cáo {'ok', 'lines', 'errors', 'started'}."""
    p = plan(layer, specs, personal)
    out = {"ok": False, "lines": p.lines(), "errors": list(p.errors), "warnings": list(p.warnings), "started": False,
           "plan": p}
    if p.errors:
        return out
    if p.empty():
        out["ok"] = True
        return out
    data_ops = p.deletes or p.retypes or p.renames or p.adds or p.swaps
    if data_ops and not layer.isEditable():
        if not layer.startEditing():
            out["errors"].append("Lớp không cho sửa (chỉ đọc hoặc định dạng không hỗ trợ ghi)")
            return out
        out["started"] = True
    if data_ops:
        layer.beginEditCommand("Forest and Parcel Toolkit: sửa cấu trúc trường")
    try:
        if data_ops:
            _apply_data(layer, p)
            layer.endEditCommand()
    except Exception as e:  # noqa: BLE001
        layer.destroyEditCommand()
        if out["started"]:
            layer.rollBack()
        out["errors"].append(f"Không áp được: {e}")
        return out
    # bí danh (cấu hình lớp)
    for n, a in p.aliases.items():
        i = layer.fields().indexOf(n)
        if i < 0:
            continue
        if a:
            layer.setFieldAlias(i, a)
        else:
            layer.removeFieldAlias(i)
    ren = dict(p.renames)
    ren.update({sp.orig: sp.name for sp in p.swaps + p.retypes if sp.name != sp.orig})
    if retarget and ren:
        out["retarget"] = retarget_refs(layer, ren)
    layer.triggerRepaint()
    out["ok"] = True
    return out


def _apply_data(layer, p: Plan):
    flds = layer.fields
    fmt = fmt_of(layer)
    for n in p.deletes:
        i = flds().indexOf(n)
        if i < 0 or not layer.deleteAttribute(i):
            raise RuntimeError(f"không xóa được trường {n}")
    moves = []                          # 1) trường tạm + chép giá trị  2) xóa trường cũ  3) đặt tên cuối cho trường tạm
    for s, same_kind in [(x, False) for x in p.retypes] + [(x, True) for x in p.swaps]:
        tmp = _tmp_name(layer)
        if not layer.addAttribute(make_field(replace(s, name=tmp), fmt, layer)):
            raise RuntimeError(f"không thêm được trường tạm cho {s.orig}")
        ti, oi = flds().indexOf(tmp), flds().indexOf(s.orig)
        req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes([oi])
        for f in layer.getFeatures(req):
            v = f.attribute(oi)
            nv = v if same_kind else convert(v, s.kind, s.length, s.precision)[0]
            if nv is not None and not _blank(nv):
                layer.changeAttributeValue(f.id(), ti, nv)
        moves.append((s, tmp))
    for s, _tmp in moves:
        if not layer.deleteAttribute(flds().indexOf(s.orig)):
            raise RuntimeError(f"không xóa được trường cũ {s.orig}")
    for s, tmp in moves:
        if not layer.renameAttribute(flds().indexOf(tmp), s.name):
            raise RuntimeError(f"không đặt tên {s.name}")
    for a, b in p.renames.items():     # không còn trùng tên gốc: đổi thẳng (QGIS gộp đổi tên khi Lưu)
        if not layer.renameAttribute(flds().indexOf(a), b):
            raise RuntimeError(f"không đổi được tên {a} → {b}")
    ren = dict(p.renames)
    ren.update({x.orig: x.name for x in p.swaps + p.retypes})
    for s in p.adds:
        if not layer.addAttribute(make_field(s, fmt, layer)):
            raise RuntimeError(f"không thêm được trường {s.name}")
        if s.copy_of or s.fill_expr:
            _fill(layer, replace(s, copy_of=ren.get(s.copy_of, s.copy_of),
                                 fill_expr=_rename_in_expr(s.fill_expr, ren) if s.fill_expr else ""))


def _fill(layer, s: Spec):
    ni = layer.fields().indexOf(s.name)
    if s.copy_of:
        ci = layer.fields().indexOf(s.copy_of)
        if ci < 0:
            raise RuntimeError(f"không có trường {s.copy_of} để chép")
        req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes([ci])
        for f in layer.getFeatures(req):
            nv, _st = convert(f.attribute(ci), s.kind, s.length, s.precision)
            if nv is not None:
                layer.changeAttributeValue(f.id(), ni, nv)
        return
    e = QgsExpression(s.fill_expr)
    ctx = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
    e.prepare(ctx)
    for f in layer.getFeatures():
        ctx.setFeature(f)
        v = e.evaluate(ctx)
        if e.hasEvalError():
            continue
        nv, _st = convert(v, s.kind, s.length, s.precision)
        if nv is not None:
            layer.changeAttributeValue(f.id(), ni, nv)


# ---------------------------------------------------------------- sửa tên trường trong kiểu, nhãn, biểu thức
def _rename_in_expr(expr: str, renames: dict) -> str:
    if not expr:
        return expr
    out = expr
    for a, b in renames.items():
        out = re.sub(r'"%s"' % re.escape(a), f'"{b}"', out, flags=re.IGNORECASE)
        out = re.sub(r'(?<![\w"\'.])%s(?![\w"\'(])' % re.escape(a), f'"{b}"', out)
    return out


def retarget_refs(layer, renames: dict) -> list:
    """Sửa tên trường cũ → mới trong kiểu (phân loại / phân cấp / luật), nhãn (trường, biểu thức, luật) và biểu thức
    hiển thị. Trả danh sách việc đã làm."""
    done = []
    low = {a.lower(): b for a, b in renames.items()}
    r = layer.renderer()
    try:
        inner = r.embeddedRenderer() if r is not None and r.type() in ("mergedFeatureRenderer",
                                                                         "invertedPolygonRenderer") else None
    except AttributeError:
        inner = None
    for rr in (r, inner):
        if rr is None:
            continue
        t = rr.type()
        if t in ("categorizedSymbol", "graduatedSymbol"):
            a = rr.classAttribute()
            if a.lower() in low:
                rr.setClassAttribute(low[a.lower()])
                done.append(f"kiểu: {a} → {low[a.lower()]}")
            elif any(x.lower() in a.lower() for x in renames):
                rr.setClassAttribute(_rename_in_expr(a, renames))
                done.append("kiểu: biểu thức phân loại")
        elif t == "RuleRenderer":
            for rule in rr.rootRule().descendants():
                fe = rule.filterExpression()
                ne = _rename_in_expr(fe, renames)
                if ne != fe:
                    rule.setFilterExpression(ne)
                    done.append(f"kiểu theo luật: {rule.label() or fe}")
    try:
        lab = layer.labeling()
        if lab is not None:
            if lab.type() == "simple":
                st = lab.settings()
                fn = st.fieldName
                if st.isExpression:
                    nf = _rename_in_expr(fn, renames)
                elif fn.lower() in low:
                    nf = low[fn.lower()]
                else:
                    nf = fn
                if nf != fn:
                    st.fieldName = nf
                    lab.setSettings(st)
                    done.append("nhãn")
            elif lab.type() == "rule-based":
                for rule in lab.rootRule().descendants():
                    changed = False
                    fe = rule.filterExpression()
                    ne = _rename_in_expr(fe, renames)
                    if ne != fe:
                        rule.setFilterExpression(ne)
                        changed = True
                    st = rule.settings()
                    if st is not None:
                        fn = st.fieldName
                        nf = _rename_in_expr(fn, renames) if st.isExpression else low.get(fn.lower(), fn)
                        if nf != fn:
                            st.fieldName = nf
                            rule.setSettings(st)
                            changed = True
                    if changed:
                        done.append(f"nhãn theo luật: {rule.description() or ''}".strip())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.fieldops:retarget_refs", _td_e)
    de = layer.displayExpression()
    nde = _rename_in_expr(de, renames)
    if nde != de:
        layer.setDisplayExpression(nde)
        done.append("biểu thức hiển thị")
    return done


# ---------------------------------------------------------------- kiểu nhập (cấu hình biểu mẫu của lớp)
WIDGETS = {"values": "Danh sách chọn từ giá trị đã có", "codes": "Danh mục mã (chọn theo tên)",
           "year": "Năm (1950 – năm nay)", "area": "Mặc định: diện tích tính từ hình", "this_year": "Mặc định: năm nay",
           "required": "Bắt buộc nhập (nhắc khi để trống)", "plain": "Ô nhập thường (bỏ kiểu nhập đặc biệt)"}


def set_widget(layer, name: str, what: str, assist=None, decimals: int | None = None) -> str:
    """Đặt kiểu nhập cho trường; trả lời báo ngắn. assist: form_suggest.Assist (để lấy giá trị / nhãn)."""
    i = layer.fields().indexOf(name)
    if i < 0:
        return "không có trường"
    if what in ("values", "codes"):
        items = []
        if what == "codes":
            hit = CD.for_field(name)
            fi = assist.fields.get(name) if assist is not None else None
            if fi is not None and fi.legend:
                items = [(f"{_shown(v)} · {lab}" if lab else _shown(v), v) for v, lab in fi.legend]
            elif hit is not None and not (fi is not None and fi.conflict):
                items = [(f"{c} · {lab}", c) for c, lab in hit[2]]
            elif assist is not None:
                items = [(assist._label(fi, raw), raw) for _k, raw, _n in assist.stats.get(name, [])[:300]]
        elif assist is not None:
            assist.ensure()
            fi = assist.fields.get(name)
            items = [(assist._label(fi, raw) if fi is not None else _shown(raw), raw)
                     for _k, raw, _n in assist.stats.get(name, [])[:300]]
        if not items:              # không có bộ gợi ý: lấy thẳng giá trị khác nhau của trường (nhiều nhất 300)
            seen = {}
            req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes([i])
            for f in layer.getFeatures(req):
                v = f.attribute(i)
                if _blank(v) or v in seen:
                    continue
                seen[v] = _shown(v)
                if len(seen) >= 300:
                    break
            items = sorted(((lab, v) for v, lab in seen.items()), key=lambda t: t[0])
        if not items:
            return "chưa có giá trị để làm danh sách"
        cfg = {"map": [{str(lab): val} for lab, val in items]}
        layer.setEditorWidgetSetup(i, QgsEditorWidgetSetup("ValueMap", cfg))
        return f"danh sách {len(items)} mục"
    if what == "year":
        y = dt.date.today().year
        layer.setEditorWidgetSetup(i, QgsEditorWidgetSetup("Range", {"Min": 1950, "Max": y, "Step": 1,
                                                                     "Style": "SpinBox", "AllowNull": True}))
        return f"năm 1950–{y}"
    if what == "area":
        dec = 2 if decimals is None else decimals
        expr = f"round(({AR.expr_m2(layer.crs())}) / 10000, {dec})"
        layer.setDefaultValueDefinition(i, QgsDefaultValue(expr, True))
        return f"mặc định {expr} (tính lại khi sửa hình)"
    if what == "this_year":
        layer.setDefaultValueDefinition(i, QgsDefaultValue("year(now())", False))
        return "mặc định năm nay"
    if what == "required":
        layer.setFieldConstraint(i, QgsFieldConstraints.Constraint.ConstraintNotNull,
                                 QgsFieldConstraints.ConstraintStrength.ConstraintStrengthSoft)
        return "nhắc khi để trống"
    if what == "plain":
        layer.setEditorWidgetSetup(i, QgsEditorWidgetSetup("TextEdit", {}))
        try:
            layer.removeFieldConstraint(i, QgsFieldConstraints.Constraint.ConstraintNotNull)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.fieldops:set_widget", _td_e)
        return "ô nhập thường"
    return ""


def _shown(v) -> str:
    s = "" if v is None else str(v)
    return V.to_unicode(s) if V.looks_tcvn3(s) else s


def widget_text(layer, i: int) -> str:
    try:
        st = layer.editorWidgetSetup(i).type()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.fieldops:widget_text", _td_e)
        return ""
    d = layer.defaultValueDefinition(i)
    names = {"ValueMap": "danh sách", "Range": "khoảng số", "TextEdit": "", "UniqueValues": "giá trị có sẵn",
             "ValueRelation": "tra lớp khác", "DateTime": "ngày", "CheckBox": "ô tích", "Hidden": "ẩn"}
    t = names.get(st, st)
    if d is not None and d.isValid() and d.expression():
        t = (t + " · " if t else "") + "có mặc định"
    return t


# ---------------------------------------------------------------- xuất bản sao theo thứ tự mới
def export_copy(layer, specs: list, path: str, driver: str = "GPKG", layer_name: str = "") -> dict:
    """Ghi bản sao theo đúng thứ tự / tên / kiểu trong specs (bỏ trường xóa). Trả {'path', 'n', 'conv'}."""
    try:
        pk = {layer.fields().at(i).name() for i in layer.primaryKeyAttributes()}
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.fieldops:export_copy", _td_e)
        pk = set()
    keep = [s for s in specs if not s.delete and not (s.orig in pk and s.orig.lower() == "fid")]
    flds = QgsFields()
    for s in keep:
        flds.append(make_field(s))
    o = QgsVectorFileWriter.SaveVectorOptions()
    o.driverName = driver
    o.fileEncoding = "UTF-8"
    if layer_name:
        o.layerName = layer_name
    w = QgsVectorFileWriter.create(path, flds, layer.wkbType(), layer.crs(), QgsProject.instance().transformContext(),
                                   o)
    if w.hasError() != QgsVectorFileWriter.WriterError.NoError:
        raise RuntimeError(w.errorMessage())
    src_idx = [layer.fields().indexOf(s.orig) if s.orig else layer.fields().indexOf(s.copy_of) if s.copy_of else -1
               for s in keep]
    exprs = {k: QgsExpression(s.fill_expr) for k, s in enumerate(keep) if s.new and s.fill_expr}
    ctx = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
    for e in exprs.values():
        e.prepare(ctx)
    n = 0
    conv = {"failed": 0, "rounded": 0, "truncated": 0}
    for f in layer.getFeatures():
        nf = QgsFeature(flds)
        nf.setGeometry(f.geometry())
        ctx.setFeature(f)
        vals = []
        for k, s in enumerate(keep):
            if k in exprs:
                v = exprs[k].evaluate(ctx)
            elif src_idx[k] >= 0:
                v = f.attribute(src_idx[k])
            else:
                v = None
            nv, st = convert(v, s.kind, s.length, s.precision)
            if st in conv:
                conv[st] += 1
            vals.append(nv)
        nf.setAttributes(vals)
        w.addFeature(nf)
        n += 1
    del w
    return {"path": path, "n": n, "conv": conv}


# ---------------------------------------------------------------- sao lưu tệp và lưu lớp
_SIDECARS = {".shp": (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qix", ".qpj", ".sbn", ".sbx", ".qmd"),
             ".gpkg": (".gpkg", ".gpkg-wal", ".gpkg-shm"), ".sqlite": (".sqlite",), ".geojson": (".geojson",),
             ".json": (".json",), ".tab": (".tab", ".dat", ".map", ".id", ".ind")}


def data_files(layer) -> list:
    """Các tệp trên đĩa của lớp OGR (rỗng nếu không phải tệp)."""
    try:
        if layer.dataProvider().name() != "ogr":
            return []
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.fieldops:data_files", _td_e)
        return []
    path = (layer.source() or "").split("|")[0]
    if not os.path.isfile(path):
        return []
    base, ext = os.path.splitext(path)
    exts = _SIDECARS.get(ext.lower(), (ext,))
    out = []
    for e in exts:
        for cand in (base + e, base + e.upper()):
            if os.path.isfile(cand) and cand not in out:
                out.append(cand)
                break
        if e.endswith(("-wal", "-shm")) and os.path.isfile(path + e[len(ext):]):
            out.append(path + e[len(ext):])
    return out


def backup_files(layer, limit_mb: int = 2048) -> str:
    """Chép tệp của lớp vào thư mục _td_saoluu cạnh dữ liệu trước khi Lưu. Trả thư mục sao lưu ('' nếu không chép)."""
    files = data_files(layer)
    if not files:
        return ""
    size = sum(os.path.getsize(f) for f in files)
    if size > limit_mb * 1024 * 1024:
        return ""
    base = os.path.splitext(os.path.basename(files[0]))[0]
    root = os.path.join(os.path.dirname(files[0]), "_td_saoluu", f"{base}_{time.strftime('%Y%m%d_%H%M%S')}")
    d, k = root, 2
    while os.path.exists(d):
        d, k = f"{root}_{k}", k + 1
    os.makedirs(d)
    for f in files:
        shutil.copy2(f, os.path.join(d, os.path.basename(f)))
    return d


def commit(layer, backup: bool = True) -> dict:
    """Lưu lớp (commitChanges) sau khi sao lưu tệp. {'ok', 'errors', 'backup'} — lỗi giữ nguyên bộ đệm sửa."""
    out = {"ok": False, "errors": [], "backup": ""}
    if not layer.isEditable():
        out["ok"] = True
        return out
    if backup:
        try:
            out["backup"] = backup_files(layer)
        except OSError as e:
            out["errors"].append(f"Không sao lưu được tệp: {e} — chưa lưu")
            return out
    ok = layer.commitChanges()
    out["ok"] = bool(ok)
    if not ok:
        out["errors"] = [e for e in layer.commitErrors() if e.strip()][:12]
    return out
