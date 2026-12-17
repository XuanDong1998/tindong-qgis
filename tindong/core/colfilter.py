"""Lọc kiểu Excel cho bảng thuộc tính: phần logic thuần (không giao diện), kiểm thử được không cần QGIS chạy.

Một cột có MỘT điều kiện (`ColFilter`), các cột ghép với nhau bằng VÀ (như Excel). Điều kiện đổi thành biểu thức QGIS
để đặt vào bộ lọc của bảng thuộc tính:
- Chọn giá trị trong danh sách: `"cột" IN (…)` hoặc `NOT ("cột" IN (…))` (chọn vế ngắn hơn), ô trống (NULL) thêm
  `OR "cột" IS NULL`. Giá trị là giá trị GỐC đang lưu (chữ TCVN3 giữ nguyên byte) nên lọc đúng dù bảng hiện Unicode.
- Điều kiện chữ (bằng, chứa, bắt đầu bằng…; * và ? như Excel): xét trên CHỮ HIỂN THỊ (Unicode nếu lớp bật TCVN3),
  không phân biệt hoa/thường, rồi đổi thành danh sách giá trị gốc khớp. Quá nhiều giá trị thì dùng biểu thức
  regexp_match trên chữ hiển thị.
- Điều kiện số, ngày, 10 giá trị đầu, trên/dưới trung bình: biểu thức so sánh trực tiếp.
Ô trống (NULL, chuỗi rỗng) gom chung một mục “(Trống)” như Excel."""
from __future__ import annotations

import datetime as _dt
import math
import re
import unicodedata
from dataclasses import dataclass, field as dfield

from qgis.core import NULL, QgsExpression

from . import num as NUM
from .log import note as _log_note

LIST_MAX = 3000  # quá số giá trị này ở cả hai vế thì điều kiện chữ dùng regexp_match thay danh sách

TEXT_OPS = (("eq", "bằng"), ("ne", "không bằng"), ("bw", "bắt đầu bằng"), ("nbw", "không bắt đầu bằng"),
            ("ew", "kết thúc bằng"), ("new", "không kết thúc bằng"), ("ct", "chứa"), ("nct", "không chứa"))
NUM_OPS = (("eq", "bằng"), ("ne", "không bằng"), ("gt", "lớn hơn"), ("ge", "lớn hơn hoặc bằng"), ("lt", "nhỏ hơn"),
           ("le", "nhỏ hơn hoặc bằng"))
DATE_OPS = (("eq", "bằng"), ("ne", "khác"), ("lt", "trước"), ("le", "trước hoặc bằng"), ("gt", "sau"),
            ("ge", "sau hoặc bằng"))
SQL_OP = {"eq": "=", "ne": "<>", "gt": ">", "ge": ">=", "lt": "<", "le": "<="}
OP_TEXT = {k: v for k, v in TEXT_OPS + NUM_OPS + DATE_OPS}
# tên phép so theo kiểu cột (1.5.0 dùng chung một bảng nên “≥ 3” của cột số bị đọc thành “sau hoặc bằng «3»”)
OPS_BY_KIND = {"text": dict(TEXT_OPS), "number": dict(NUM_OPS), "date": dict(DATE_OPS)}
NEGATIVE = {"ne", "nbw", "new", "nct"}


# ---------------- giá trị ----------------
def is_null(v) -> bool:
    if v is None:
        return True
    if isinstance(v, (str, int, float, bool)):
        return False
    try:
        if v == NULL:
            return True
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.colfilter:is_null", _td_e)
    try:
        return bool(callable(getattr(v, "isNull", None)) and v.isNull())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.colfilter:is_null", _td_e)
        return False


def is_blank(v) -> bool:
    """Ô trống theo kiểu Excel: NULL hoặc chuỗi rỗng."""
    return is_null(v) or (isinstance(v, str) and v == "")


def fold(s) -> str:
    """Khóa so khớp không dấu, không phân biệt hoa/thường: 'Đức' → 'duc', 'Nguyễn' → 'nguyen'."""
    if not isinstance(s, str):
        s = "" if s is None else str(s)
    s = s.replace("đ", "d").replace("Đ", "D")
    n = unicodedata.normalize("NFD", s)
    return "".join(ch for ch in n if not unicodedata.combining(ch)).casefold()


def parse_number(text):
    """Số người dùng gõ: '3,2', '1.234,5', '1,234.5', '1 234', '-5'. Không đọc được: None. (Dùng chung core/num.py.)"""
    return NUM.parse_vn(text)


def literal(v) -> str:
    """Hằng số trong biểu thức QGIS (chuỗi có nháy, số giữ đủ chữ số để so bằng đúng)."""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    return QgsExpression.quotedValue(v)


def col(name: str) -> str:
    return QgsExpression.quotedColumnRef(name)


def _date_key(v) -> str | None:
    """QDate / QDateTime / datetime → 'yyyy-MM-dd'."""
    try:
        if hasattr(v, "toString") and hasattr(v, "isValid"):
            if not v.isValid():
                return None
            if hasattr(v, "date") and callable(v.date):  # QDateTime
                return v.date().toString("yyyy-MM-dd")
            return v.toString("yyyy-MM-dd")
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.colfilter:_date_key", _td_e)
        return None
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d")
    return None


def _datetime_key(v) -> str | None:
    """QDateTime / datetime → 'yyyy-MM-dd HH:mm:ss' (bỏ phần nghìn giây ở cả hai vế khi so)."""
    try:
        if hasattr(v, "toString") and hasattr(v, "isValid") and hasattr(v, "time") and callable(v.time):
            return v.toString("yyyy-MM-dd HH:mm:ss") if v.isValid() else None
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.colfilter:_datetime_key", _td_e)
        return None
    if isinstance(v, _dt.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    return None


def value_kind(v) -> str:
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "text"
    if _date_key(v) is not None:
        return "date"
    return "other"


MONTH_VI = ("Tháng Giêng", "Tháng Hai", "Tháng Ba", "Tháng Tư", "Tháng Năm", "Tháng Sáu", "Tháng Bảy", "Tháng Tám",
            "Tháng Chín", "Tháng Mười", "Tháng Mười Một", "Tháng Mười Hai")  # như danh sách lọc ngày của Excel tiếng Việt
_TIME = r"(?:[ T]+(\d{1,2}):(\d{2})(?::(\d{2})(?:[.,]\d+)?)?)?"
_RX_DMY = re.compile(r"^\s*(\d{1,2})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{4})" + _TIME + r"\s*$")
_RX_YMD = re.compile(r"^\s*(\d{4})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{1,2})" + _TIME + r"\s*(?:Z|[+-]\d{2}:?\d{2})?\s*$")
_RX_MY = re.compile(r"^\s*(\d{1,2})\s*[/.\-]\s*(\d{4})\s*$")   # 05/2024 (tháng/năm, như cột Tháng khai thác)
_RX_YM = re.compile(r"^\s*(\d{4})\s*[/.\-]\s*(\d{1,2})\s*$")   # 2024-05
MIDNIGHT = _dt.time(0, 0)


def _mk_date(y, m, d, hh=None, mi=None, ss=None):
    try:
        day = _dt.date(int(y), int(m), int(d))
    except (TypeError, ValueError):
        return None
    t = None
    if hh is not None:
        try:
            t = _dt.time(int(hh), int(mi), int(ss or 0))
        except (TypeError, ValueError):
            return None
    return day, t


def parse_month_text(s):
    """Chữ tháng/năm '05/2024', '5-2024', '2024-05' → ngày 1 của tháng; không phải → None."""
    if not isinstance(s, str):
        return None
    m = _RX_MY.match(s)
    if m:
        mo, y = m.group(1), m.group(2)
    else:
        m = _RX_YM.match(s)
        if not m:
            return None
        y, mo = m.group(1), m.group(2)
    try:
        return _dt.date(int(y), int(mo), 1)
    except ValueError:
        return None


def parse_date_text(s, order: str = "dmy"):
    """Chữ ngày → (date, time | None); không phải ngày → None.

    Dạng ngày/tháng/năm đọc theo `order`: 'dmy' (Việt Nam, mặc định) hoặc 'mdy' (kiểu Mỹ)."""
    if not isinstance(s, str) or not s.strip():
        return None
    m = _RX_YMD.match(s)
    if m:
        return _mk_date(m.group(1), m.group(2), m.group(3), m.group(4), m.group(5), m.group(6))
    m = _RX_DMY.match(s)
    if m:
        a, b, y = m.group(1), m.group(2), m.group(3)
        d, mo = (b, a) if order == "mdy" else (a, b)
        return _mk_date(y, mo, d, m.group(4), m.group(5), m.group(6))
    mo = parse_month_text(s)  # chỉ có tháng/năm: coi là ngày 1 của tháng (lọc theo tháng / quý / năm vẫn đúng)
    return (mo, None) if mo is not None else None


def detect_date_text(strings, min_frac: float = 0.6):
    """Cột chữ có phải cột ngày không → (thứ tự 'dmy' | 'mdy', tỉ lệ giá trị đọc được) hoặc None.

    Mặc định ngày trước tháng (cách viết Việt Nam)."""
    xs = [s for s in strings if isinstance(s, str) and s.strip()]
    if not xs:
        return None
    n_dmy = n_mdy = only_dmy = only_mdy = 0
    for s in xs:
        a = parse_date_text(s, "dmy") is not None
        b = parse_date_text(s, "mdy") is not None
        n_dmy += a
        n_mdy += b
        only_dmy += a and not b
        only_mdy += b and not a
    order = "mdy" if (only_mdy and not only_dmy) else "dmy"
    frac = (n_mdy if order == "mdy" else n_dmy) / len(xs)
    return (order, frac) if frac >= min_frac else None


def as_date(v, order: str = "dmy"):
    """Giá trị gốc (QDate, QDateTime, date, datetime, chữ ngày) → (date, time | None); không phải ngày → None."""
    if is_null(v):
        return None
    if isinstance(v, _dt.datetime):
        return v.date(), v.time().replace(microsecond=0)
    if isinstance(v, _dt.date):
        return v, None
    if isinstance(v, str):
        return parse_date_text(v, order)
    try:
        if hasattr(v, "isValid") and not v.isValid():
            return None
        if callable(getattr(v, "date", None)) and callable(getattr(v, "time", None)):  # QDateTime
            d, t = v.date(), v.time()
            return _dt.date(d.year(), d.month(), d.day()), _dt.time(t.hour(), t.minute(), t.second())
        if callable(getattr(v, "year", None)) and callable(getattr(v, "day", None)):  # QDate
            return _dt.date(v.year(), v.month(), v.day()), None
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.colfilter:as_date", _td_e)
        return None
    return None


def to_iso(d) -> str:
    return d.strftime("%Y-%m-%d") if d is not None else ""


def from_iso(s):
    if isinstance(s, _dt.date):
        return s
    try:
        return _dt.date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        k = _date_key(s)
        return _dt.date.fromisoformat(k) if k else None


def fmt_date(d) -> str:
    d = from_iso(d)
    return d.strftime("%d/%m/%Y") if d is not None else ""


def today() -> _dt.date:
    """Hôm nay (tách hàm để kiểm thử đặt được ngày cố định)."""
    return _dt.date.today()


def _add_months(d: _dt.date, n: int) -> _dt.date:
    y, m = divmod(d.month - 1 + n, 12)
    return _dt.date(d.year + y, m + 1, 1)


def period_range(code: str, now: _dt.date):
    """Khoảng ngày [đầu, cuối] (gồm cả hai đầu) của bộ lọc ngày động như Excel; tuần tính từ thứ Hai."""
    one = _dt.timedelta(days=1)
    if code in ("yesterday", "today", "tomorrow"):
        d = now + one * {"yesterday": -1, "today": 0, "tomorrow": 1}[code]
        return d, d
    k = {"last": -1, "this": 0, "next": 1}.get(code.split("_")[0])
    unit = code.split("_")[-1]
    if k is not None and unit == "week":
        s = now - _dt.timedelta(days=now.weekday()) + _dt.timedelta(days=7 * k)
        return s, s + _dt.timedelta(days=6)
    if k is not None and unit == "month":
        s = _add_months(now.replace(day=1), k)
        return s, _add_months(s, 1) - one
    if k is not None and unit == "quarter":
        s = _add_months(_dt.date(now.year, (now.month - 1) // 3 * 3 + 1, 1), 3 * k)
        return s, _add_months(s, 3) - one
    if k is not None and unit == "year":
        return _dt.date(now.year + k, 1, 1), _dt.date(now.year + k, 12, 31)
    if code == "ytd":
        return _dt.date(now.year, 1, 1), now
    return None


DATE_DYNAMIC = (("tomorrow", "Ngày mai"), ("today", "Hôm nay"), ("yesterday", "Hôm qua"), None,
                ("next_week", "Tuần tới"), ("this_week", "Tuần này"), ("last_week", "Tuần trước"), None,
                ("next_month", "Tháng tới"), ("this_month", "Tháng này"), ("last_month", "Tháng trước"), None,
                ("next_quarter", "Quý tới"), ("this_quarter", "Quý này"), ("last_quarter", "Quý trước"), None,
                ("next_year", "Năm tới"), ("this_year", "Năm nay"), ("last_year", "Năm trước"), None,
                ("ytd", "Từ đầu năm đến nay"))
DYN_TEXT = {c[0]: c[1] for c in DATE_DYNAMIC if c}
DYN_TEXT.update({f"q{i}": f"Quý {i}" for i in range(1, 5)})
DYN_TEXT.update({f"m{i}": MONTH_VI[i - 1] for i in range(1, 13)})


def dynamic_match(d, code: str, now: _dt.date) -> bool:
    """Ngày `d` có thuộc khoảng động `code` không. q1..q4, m1..m12: mọi năm (Excel: 'Tất cả ngày trong khoảng')."""
    if d is None:
        return False
    if len(code) >= 2 and code[0] in "qm" and code[1:].isdigit():
        n = int(code[1:])
        return ((d.month - 1) // 3 + 1 == n) if code[0] == "q" else d.month == n
    r = period_range(code, now)
    return r is not None and r[0] <= d <= r[1]


def dynamic_text(code: str, now: _dt.date) -> str:
    name = DYN_TEXT.get(code, code)
    if len(code) >= 2 and code[0] in "qm" and code[1:].isdigit():
        return f"{name} (mọi năm)"
    r = period_range(code, now)
    if r is None:
        return name
    a, b = r
    return f"{name} ({fmt_date(a)})" if a == b else f"{name} ({fmt_date(a)} – {fmt_date(b)})"


def date_rule_match(d, op: str, operand) -> bool:
    """So phần ngày: bằng, khác, trước, trước hoặc bằng, sau, sau hoặc bằng. Ô trống chỉ thỏa 'khác' (như Excel)."""
    x = from_iso(operand)
    if d is None or x is None:
        return op == "ne"
    return {"eq": d == x, "ne": d != x, "lt": d < x, "le": d <= x, "gt": d > x, "ge": d >= x}.get(op, False)


def date_rules_match(d, rules, join: str = "and") -> bool:
    res = [date_rule_match(d, op, v) for op, v in rules]
    if not res:
        return True
    return all(res) if join == "and" else any(res)


def split_by_date(raws, pred, order: str = "dmy", blank_ok: bool = False):
    """Chia giá trị gốc theo điều kiện trên ngày `pred((date, time) | None)` → (khớp, không khớp, giữ ô trống).

    Chuỗi rỗng là ô trống: vào vế khớp khi `blank_ok`. Chữ không phải ngày gọi `pred(None)`."""
    match, miss = [], []
    for r in raws:
        if is_null(r):
            continue
        if isinstance(r, str) and r == "":
            (match if blank_ok else miss).append(r)
            continue
        (match if pred(as_date(r, order)) else miss).append(r)
    return match, miss, blank_ok


# ---------------- số lưu dạng chữ ('1.234,5', '3,2', '12') ----------------
detect_number_text = NUM.detect_style  # chuyển sang core/num.py, giữ tên cũ
parse_number_text = NUM.parse_styled


def number_rule_match(x, op: str, operand) -> bool:
    """So số; ô trống (hoặc chữ không phải số) chỉ thỏa 'không bằng' (như Excel)."""
    if x is None:
        return op == "ne"
    v = float(operand)
    return {"eq": x == v, "ne": x != v, "gt": x > v, "ge": x >= v, "lt": x < v, "le": x <= v}.get(op, False)


def number_rules_match(x, rules, join: str = "and") -> bool:
    res = [number_rule_match(x, op, v) for op, v in rules]
    if not res:
        return True
    return all(res) if join == "and" else any(res)


def split_by_number(raws, pred, style: str = "comma", blank_ok: bool = False):
    """Như split_by_date nhưng trên giá trị số của chữ (cột chữ chứa số)."""
    match, miss = [], []
    for r in raws:
        if is_null(r):
            continue
        if isinstance(r, str) and r == "":
            (match if blank_ok else miss).append(r)
            continue
        (match if pred(parse_number_text(r, style)) else miss).append(r)
    return match, miss, blank_ok


def text_number_sort_expr(fname: str, style: str = "comma") -> str:
    """Biểu thức sắp xếp cột chữ chứa số theo GIÁ TRỊ (2 trước 10; 1,25 trước 1,3)."""
    t = f"replace({col(fname)}, ' ', '')"
    inner = f"replace({t}, ',', '')" if style == "dot" else f"replace(replace({t}, '.', ''), ',', '.')"
    return f"try(to_real({inner}))"


def text_date_sort_expr(fname: str, order: str = "dmy") -> str:
    """Forest and Parcel Toolkit."""
    c = col(fname)
    q = QgsExpression.quotedString
    fmt = "M/d/yyyy" if order == "mdy" else "d/M/yyyy"
    sep = q(r'[.\-]')

    def part(rx, f):
        return f"try(to_date(regexp_replace(regexp_substr({c}, {q(rx)}), {sep}, '/'), {q(f)}))"

    # Python < 3.12 không cho dấu \ trong phần biểu thức của f-string: tính trước từng phần
    p_ymd = part(r"\d{4}[/.\-]\d{1,2}[/.\-]\d{1,2}", "yyyy/M/d")
    p_dmy = part(r"\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4}", fmt)
    p_my = part(r"^\s*\d{1,2}[/.\-]\d{4}\s*$", "M/yyyy")
    p_ym = part(r"^\s*\d{4}[/.\-]\d{1,2}\s*$", "yyyy/M")
    return f"coalesce({p_ymd}, {p_dmy}, {p_my}, {p_ym})"


# ---------------- ký tự đại diện * ? của Excel ----------------
def wildcard_regex(pattern: str) -> str:
    """Mẫu Excel → biểu thức chính quy: * = chuỗi bất kỳ, ? = một ký tự, ~* ~? ~~ = chính ký tự đó."""
    out, i = [], 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "~" and i + 1 < len(pattern) and pattern[i + 1] in "*?~":
            out.append(re.escape(pattern[i + 1]))
            i += 2
            continue
        if ch == "*":
            out.append(".*")
        elif ch == "?":
            out.append(".")
        else:
            out.append(re.escape(ch))
        i += 1
    return "".join(out)


_BASE = {"eq": "eq", "ne": "eq", "bw": "bw", "nbw": "bw", "ew": "ew", "new": "ew", "ct": "ct", "nct": "ct"}


def _rx(op: str, operand: str) -> str:
    core = wildcard_regex(unicodedata.normalize("NFC", operand or ""))
    base = _BASE.get(op, "ct")
    if base == "eq":
        return "^" + core + "$"
    if base == "bw":
        return "^" + core
    if base == "ew":
        return core + "$"
    return core


def text_match(value, op: str, operand: str) -> bool:
    """Một điều kiện chữ trên chữ HIỂN THỊ, không phân biệt hoa/thường (như Excel). Ô trống coi là chuỗi rỗng."""
    s = "" if is_null(value) else unicodedata.normalize("NFC", str(value))
    hit = re.search(_rx(op, operand), s, re.IGNORECASE | re.DOTALL) is not None
    return (not hit) if op in NEGATIVE else hit


def rules_match(value, rules, join: str = "and") -> bool:
    res = [text_match(value, op, v) for op, v in rules]
    if not res:
        return True
    return all(res) if join == "and" else any(res)


# ---------------- điều kiện của một cột ----------------
@dataclass
class ColFilter:
    """Điều kiện lọc của MỘT cột.

    mode: 'values' (chọn trong danh sách), 'text' / 'number' / 'date' (bộ lọc tự chọn 1–2 điều kiện),
    'top' (10 giá trị đầu), 'avg' (trên / dưới trung bình), 'dyn' (bộ lọc ngày động: hôm nay, tháng này, quý 1…).
"""
    field: str
    mode: str = "values"
    kind: str = "text"            # text | number | date | bool | time | other: cách trình bày cột
    selected: list = dfield(default_factory=list)   # giá trị gốc được giữ ('values'), không gồm ô trống
    blanks: bool = False          # giữ ô trống ('values')
    others: list = dfield(default_factory=list)     # giá trị gốc bị bỏ ('values') — để chọn vế ngắn hơn
    rules: list = dfield(default_factory=list)      # [(op, toán hạng)]
    join: str = "and"
    top: tuple = ()               # (n, 'items' | 'percent', 'top' | 'bottom')
    avg: str = ""                 # 'above' | 'below'
    is_datetime: bool = False
    vtype: str = ""               # kiểu lưu của trường; rỗng: suy từ kind
    dorder: str = ""              # cột chữ chứa ngày: 'dmy' | 'mdy'
    nstyle: str = ""              # cột chữ chứa số: 'comma' (1.234,5) | 'dot' (1,234.5)
    dyn: str = ""                 # mã bộ lọc ngày động ('dyn')
    expr: str = ""                # biểu thức đã dựng (sau `build`)
    summary: str = ""

    def storage(self) -> str:
        if self.vtype:
            return self.vtype
        if self.kind == "date":
            return "datetime" if self.is_datetime else "date"
        return self.kind


def values_expr(fname: str, selected, others, blanks: bool, kind: str = "text") -> str:
    """Giữ các giá trị `selected` (+ ô trống nếu `blanks`); `others` là giá trị bị bỏ: chọn vế IN / NOT IN ngắn hơn.

    Ô trống: NULL qua `IS NULL`, chuỗi rỗng '' là một giá trị như mọi giá trị khác (nằm trong selected / others)."""
    c = col(fname)
    if kind == "date":
        c = f"format_date({c}, 'yyyy-MM-dd')"

        def lit(v):
            return QgsExpression.quotedString(_date_key(v) or str(v))
    elif kind == "datetime":
        c = f"format_date({c}, 'yyyy-MM-dd HH:mm:ss')"

        def lit(v):
            return QgsExpression.quotedString(_datetime_key(v) or _date_key(v) or str(v))
    else:
        lit = literal
    sel = _uniq(selected)
    oth = _uniq(others)
    if len(sel) <= len(oth) or not oth:
        parts = []
        if sel:
            parts.append(f"{c} IN ({', '.join(lit(v) for v in sel)})")
        if blanks:
            parts.append(f"{col(fname)} IS NULL")
        return " OR ".join(parts) if parts else "FALSE"
    neg = f"NOT ({c} IN ({', '.join(lit(v) for v in oth)}))"
    return f"{neg} OR {col(fname)} IS NULL" if blanks else neg


def _time_text(v) -> str:
    if isinstance(v, _dt.time):
        return v.strftime("%H:%M:%S")
    if hasattr(v, "toString") and callable(getattr(v, "hour", None)) and not callable(getattr(v, "date", None)):
        return v.toString("HH:mm:ss")  # QTime
    return str(v)


def typed_values_expr(fname: str, storage: str, selected, others, blanks: bool) -> str:
    """Forest and Parcel Toolkit."""
    if storage in ("time", "other"):
        q = col(fname)
        conv = f"format_date({q}, 'HH:mm:ss')" if storage == "time" else f"to_string({q})"
        e = values_expr(fname, [_time_text(v) for v in selected], [_time_text(v) for v in others], blanks, "text")
        return e.replace(f"{q} IN (", f"{conv} IN (")
    if storage in ("date", "datetime"):
        return values_expr(fname, selected, others, blanks, storage)
    return values_expr(fname, selected, others, blanks, "text")


def _uniq(vals) -> list:
    seen, out = set(), []
    for v in vals:
        k = (type(v).__name__, _datetime_key(v) or _date_key(v) or repr(v))
        if k not in seen:
            seen.add(k)
            out.append(v)
    return out


def text_rules_expr(fname: str, rules, join: str, raws, display, display_expr: str | None = None,
                    list_max: int = LIST_MAX) -> str:
    """Điều kiện chữ → biểu thức. `raws`: mọi giá trị gốc khác nhau của cột; `display(raw)` → chữ hiển thị.

    Xét từng giá trị trên chữ hiển thị rồi dựng danh sách giá trị gốc khớp (đúng cả khi cột TCVN3). Quá `list_max` giá
    trị ở cả hai vế: `regexp_match` trên `display_expr` (VD tcvn3_unicode("cột")) hoặc trên chính cột."""
    match, miss = [], []
    for r in raws:
        if is_null(r):
            continue
        (match if rules_match(display(r), rules, join) else miss).append(r)
    blank_ok = rules_match("", rules, join)
    if min(len(match), len(miss)) <= list_max:
        return values_expr(fname, match, miss, blank_ok, "text")
    target = display_expr or col(fname)
    parts = []
    for op, v in rules:
        rx = "(?i)" + _rx(op, v)
        e = f"regexp_match({target}, {QgsExpression.quotedString(rx)}) > 0"
        parts.append(f"NOT ({e})" if op in NEGATIVE else e)
    expr = parts[0] if len(parts) == 1 else (" AND " if join == "and" else " OR ").join(f"({p})" for p in parts)
    return f"({expr}) OR {col(fname)} IS NULL" if blank_ok else expr


def number_rules_expr(fname: str, rules, join: str) -> str:
    """Điều kiện số (đã đổi toán hạng sang số). 'không bằng' giữ cả ô trống như Excel."""
    c = col(fname)
    parts = []
    for op, v in rules:
        e = f"{c} {SQL_OP[op]} {literal(float(v))}"
        if op == "ne":
            e = f"({e} OR {c} IS NULL)"
        parts.append(e)
    return (" AND " if join == "and" else " OR ").join(f"({p})" if len(parts) > 1 else p for p in parts)


def date_rules_expr(fname: str, rules, join: str, is_datetime: bool = False) -> str:
    """Điều kiện ngày: toán hạng 'yyyy-MM-dd' (hoặc QDate). Cột ngày giờ so theo phần ngày."""
    c = col(fname)
    lhs = f"to_date({c})" if is_datetime else c
    parts = []
    for op, v in rules:
        d = _date_key(v) or str(v)
        e = f"{lhs} {SQL_OP[op]} to_date({QgsExpression.quotedString(d)})"
        if op == "ne":
            e = f"({e} OR {c} IS NULL)"
        parts.append(e)
    return (" AND " if join == "and" else " OR ").join(f"({p})" if len(parts) > 1 else p for p in parts)


def top_threshold(values, n: float, unit: str = "items", which: str = "top"):
    """Ngưỡng của '10 giá trị đầu': giá trị thứ k trong dãy đã xếp (k = n mục hoặc n% số giá trị). Không có số: None."""
    nums = sorted((float(v) for v in values if not is_null(v) and isinstance(v, (int, float))
                   and not isinstance(v, bool)), reverse=(which == "top"))
    if not nums:
        return None
    if unit == "percent":
        k = max(1, int(math.ceil(len(nums) * float(n) / 100.0)))
    else:
        k = max(1, int(n))
    return nums[min(k, len(nums)) - 1]


def top_expr(fname: str, thr, which: str = "top") -> str:
    return f"{col(fname)} {'>=' if which == 'top' else '<='} {literal(float(thr))}"


def average(values):
    nums = [float(v) for v in values if not is_null(v) and isinstance(v, (int, float)) and not isinstance(v, bool)]
    return sum(nums) / len(nums) if nums else None


def avg_expr(fname: str, avg: float, which: str = "above") -> str:
    return f"{col(fname)} {'>' if which == 'above' else '<'} {literal(float(avg))}"


def combine(exprs) -> str:
    """Ghép điều kiện các cột bằng VÀ."""
    xs = [e for e in exprs if e]
    if not xs:
        return ""
    if len(xs) == 1:
        return xs[0]
    return " AND ".join(f"({e})" for e in xs)


# ---------------- mô tả cho người dùng ----------------
def rules_text(rules, join: str, fmt=str, kind: str = "") -> str:
    names = OPS_BY_KIND.get(kind) or OP_TEXT
    parts = [f"{names.get(op, OP_TEXT.get(op, op))} «{fmt(v)}»" for op, v in rules]
    return (" VÀ " if join == "and" else " HOẶC ").join(parts)


def values_text(n_sel: int, blanks: bool, sample=()) -> str:
    s = ", ".join(f"«{x}»" for x in list(sample)[:3])
    more = f" (+{n_sel - len(list(sample)[:3])})" if n_sel > 3 else ""
    head = f"{n_sel} giá trị" + (f": {s}{more}" if s else "")
    if blanks:
        head += (" + " if n_sel else "") + "(Trống)"
    return head


def fmt_number(v) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f.is_integer() and abs(f) < 1e15:
        return f"{int(f):,}".replace(",", ".")
    s = f"{f:,.6f}".rstrip("0").rstrip(".")
    return s.replace(",", " ").replace(".", ",").replace(" ", ".")
