"""Xếp giá trị theo cách người Việt đọc (4.0.2 — bạn yêu cầu gợi ý dạng số xếp từ nhỏ đến lớn, chữ từ A đến Z).

- Số theo giá trị (2019 < 2024 < 2027; "8" < "10" kể cả khi trường lưu dạng chữ); ngày theo ngày.
- Chữ theo bảng chữ cái tiếng Việt: chữ có dấu mũ / trăng / móc là chữ riêng (a < ă < â < b … d < đ … e < ê … o < ô <
  ơ … u < ư); dấu thanh xếp sau (không dấu < huyền < hỏi < ngã < sắc < nặng); không phân biệt hoa thường; dãy chữ số
  trong chữ so như số ("Lô 2" < "Lô 10").
- Số trước ngày, ngày trước chữ, trống cuối.
Thuần Python, không phụ thuộc bảng xếp của hệ điều hành (cùng kết quả trên Windows, macOS, Linux)."""
from __future__ import annotations

import datetime as _dt
import re
import unicodedata

_MOD = {"̆": 1, "̂": 2, "̛": 3}                       # trăng (ă), mũ (â ê ô), móc (ơ ư)
_TONE = {"̀": 1, "̉": 2, "̃": 3, "́": 4, "̣": 5}  # huyền, hỏi, ngã, sắc, nặng
_NUM = re.compile(r"^\s*[+-]?(\d+(?:[.,]\d+)?|\d{1,3}(?:[ .]\d{3})+(?:,\d+)?)\s*$")


def text_key(text) -> tuple:
    """Khóa xếp một chuỗi chữ tiếng Việt (xem đầu tệp)."""
    s = unicodedata.normalize("NFD", "" if text is None else str(text))
    prim, tones, case = [], [], []
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c.isdigit():
            j = i
            while j < n and s[j].isdigit():
                j += 1
            try:
                prim.append((1, int(s[i:j]), 0))
            except ValueError:           # chữ số không phải 0-9 kiểu ASCII mà int() không đọc được
                prim.append((1, 0, 0))
            i = j
            continue
        if c.isspace():
            while i < n and s[i].isspace():
                i += 1
            prim.append((0, 0, 0))
            continue
        i += 1
        if unicodedata.category(c) == "Mn":      # dấu đứng một mình (không theo chữ nào): bỏ
            continue
        mod = tone = 0
        while i < n and unicodedata.category(s[i]) == "Mn":
            m = s[i]
            if m in _MOD:
                mod = _MOD[m]
            elif m in _TONE:
                tone = _TONE[m]
            i += 1
        low = c.lower()
        if low == "đ":                      # đ
            low, mod = "d", 4
        if low.isalpha():
            prim.append((2, low, mod))
            tones.append(tone)
            case.append(0 if c == low or c == "đ" else 1)
        else:                                    # dấu câu, ký hiệu: theo mã ký tự, trước chữ cái
            prim.append((1, -1, ord(c)))
    return tuple(prim), tuple(tones), tuple(case)


def as_number(v):
    """Số trong chuỗi chỉ có số ("2024", " 8 ", "1,5", "12.300") → float; không phải số → None."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return None if v != v else float(v)
    s = str(v)
    if not _NUM.match(s):
        return None
    t = s.strip().replace(" ", "")
    if "," in t and "." in t:                    # 12.300,5 (Việt Nam) hoặc 12,300.5 (Anh)
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(",", ".")
    elif t.count(".") > 1:                       # 1.234.567
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


def _date_ord(v):
    try:
        if hasattr(v, "toJulianDay"):            # QDate
            return float(v.toJulianDay()) if v.isValid() else None
        if hasattr(v, "toMSecsSinceEpoch"):      # QDateTime
            return v.toMSecsSinceEpoch() / 86400000.0 + 2440587.5 if v.isValid() else None
    except (AttributeError, RuntimeError, TypeError):
        return None
    if isinstance(v, _dt.datetime):
        return v.toordinal() + (v.hour * 3600 + v.minute * 60 + v.second) / 86400.0 + 1721424.5
    if isinstance(v, _dt.date):
        return v.toordinal() + 1721424.5
    return None


def value_key(value, label: str = "") -> tuple:
    """Khóa xếp một giá trị của trường: số (cả chuỗi chỉ có số) → ngày → chữ (theo `label` — chữ đang hiện, VD chữ
    TCVN3 đã đổi sang Unicode — không có thì theo giá trị) → trống."""
    if value is None or (isinstance(value, str) and not value.strip() and not label):
        return (3, 0.0, ((), (), ()), "")
    if isinstance(value, bool):
        return (0, float(value), ((), (), ()), "")
    num = as_number(value)
    if num is not None:
        return (0, num, ((), (), ()), str(value))
    d = _date_ord(value)
    if d is not None:
        return (1, d, ((), (), ()), "")
    shown = label if label else str(value)
    return (2, 0.0, text_key(shown), shown)
