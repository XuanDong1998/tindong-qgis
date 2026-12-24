"""Một cách đọc số cho cả plugin.

 có 6 hàm đọc số với 6 hành vi khác nhau (lọc cột, lô hàng, ghi thuộc tính từ Excel, nhận diện lớp,
trích lục, bảng tọa độ).  mọi nơi gọi `parse_vn`. Quy tắc (bảng `CASES` bên dưới là chuẩn để kiểm thử):

- Có cả dấu chấm và dấu phẩy: dấu đứng SAU CÙNG là dấu thập phân, dấu kia là dấu nhóm nghìn (nhóm phải đủ 3 chữ số).
- Chỉ có dấu phẩy: một dấu → thập phân kiểu Việt Nam ('12,5'); nhiều dấu → nhóm nghìn ('1,234,567').
- Chỉ có dấu chấm: một dấu → thập phân ('3.2'); nhiều dấu → nhóm nghìn ('1.234.567').
- '1.234' và '1,234' (một dấu, đúng 3 chữ số phía sau) là MƠ HỒ: quy ước chung hiểu là thập phân (1,234).
  `is_ambiguous` cho biết để nơi gọi cảnh báo người dùng thay vì lặng lẽ chọn.
- Dấu cách (kể cả dấu cách không ngắt), dấu nháy đơn nhóm nghìn và dấu trừ Unicode được chấp nhận.
- Nhóm nghìn sai (ví dụ '1.2,3', '12,34,56') → None, không đoán.

Thuần Python, không cần QGIS. `candidates` (trước ở core/coords.py) giữ nguyên cho bài toán tọa độ: trả mọi cách hiểu
khả dĩ để bước sau chọn theo khoảng giá trị hợp lý.
"""
from __future__ import annotations

import math
import re

_SPACES = "     "
_NULLS = {"", "NULL", "NONE", "NAN", "N/A", "#N/A"}
_EXP = re.compile(r"[-+]?(\d+\.?\d*|\.\d+)[eE][-+]?\d+")
_BODY = re.compile(r"[\d.,]*\d[\d.,]*")
_AMBIG = re.compile(r"[-+]?[1-9]\d{0,2}[.,]\d{3}")


def _clean(v) -> str:
    s = str(v).strip().replace("−", "-").replace("'", "")
    for ch in _SPACES:
        s = s.replace(ch, "")
    return s


def is_null(v) -> bool:
    """None, NULL của QGIS, chuỗi rỗng hoặc chữ 'NULL' (không phân biệt hoa thường)."""
    if v is None:
        return True
    if isinstance(v, (bool, int)):
        return False
    if isinstance(v, float):
        return v != v
    try:
        return _clean(v).upper() in _NULLS
    except Exception:  # im lặng có chủ ý: đối tượng lạ không chuyển được thành chữ thì không coi là rỗng
        return False


def _groups_ok(int_part: str, sep: str) -> bool:
    parts = int_part.split(sep)
    return bool(parts[0]) and len(parts[0]) <= 3 and all(len(p) == 3 for p in parts[1:])


def parse_vn(v) -> float | None:
    """Số từ giá trị bất kỳ (số, chữ người dùng gõ, ô Excel dạng chữ). Không đọc được → None. bool → None."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        x = float(v)
        return x if math.isfinite(x) else None
    try:
        s = _clean(v)
    except Exception:  # im lặng có chủ ý: giá trị không chuyển được thành chữ thì không phải số
        return None
    if s.upper() in _NULLS:
        return None
    if _EXP.fullmatch(s):
        x = float(s)
        return x if math.isfinite(x) else None
    sign = -1.0 if s.startswith("-") else 1.0
    t = s.lstrip("+-")
    if not t or len(s) - len(t) > 1 or not _BODY.fullmatch(t):
        return None
    nd, nc = t.count("."), t.count(",")
    if nd and nc:
        dec, th = (",", ".") if t.rfind(",") > t.rfind(".") else (".", ",")
        if t.count(dec) != 1:
            return None
        ip, fp = t.split(dec)
        if not _groups_ok(ip, th):
            return None
        t = ip.replace(th, "") + "." + fp
    elif nc:
        if nc == 1:
            t = t.replace(",", ".")
        elif _groups_ok(t, ","):
            t = t.replace(",", "")
        else:
            return None
    elif nd > 1:
        if not _groups_ok(t, "."):
            return None
        t = t.replace(".", "")
    try:
        x = sign * float(t)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def is_ambiguous(v) -> bool:
    """'1.234' / '1,234': một dấu, đúng 3 chữ số sau, 1–3 chữ số trước (không bắt đầu bằng 0) — có thể là 1,234 hoặc 1234."""
    if not isinstance(v, str):
        return False
    return bool(_AMBIG.fullmatch(_clean(v)))


def candidates(s: str, hint: str = "") -> list:
    """Các cách hiểu một chuỗi số ('1.234.567,89', '1,234,567.89', '1 234 567,89', '1234567.89', '21,0345').
    Trả [giá trị] theo thứ tự khả dĩ; rỗng nếu không phải số. Dùng cho tọa độ (chọn theo khoảng giá trị hợp lý)."""
    t = str(s).strip().replace("−", "-").replace(" ", " ").replace(" ", " ").replace("'", "")
    t = re.sub(r"(?<=\d) (?=\d)", "", t)  # bỏ dấu cách nhóm nghìn
    if not re.fullmatch(r"[-+]?\d[\d.,]*", t):
        return []
    sign = -1.0 if t.startswith("-") else 1.0
    t = t.lstrip("+-")
    out = []

    def add(x):
        try:
            val = sign * float(x)
        except ValueError:
            return
        if val not in out:
            out.append(val)

    has_dot, has_com = "." in t, "," in t
    if has_dot and has_com:
        dec = "," if t.rfind(",") > t.rfind(".") else "."
        th = "." if dec == "," else ","
        add(t.replace(th, "").replace(dec, "."))
    elif has_com:
        parts = t.split(",")
        if len(parts) > 2:  # 1,234,567 — hoặc máy đọc chữ nhầm dấu: 2,326,313,868 = 2326313,868
            add(t.replace(",", ""))
            if len(parts[-1]) <= 3:
                add("".join(parts[:-1]) + "." + parts[-1])
        else:
            # '21,0345' thập phân; '567,890' có thể là nghìn
            add(t.replace(",", "."))
            if len(parts[1]) == 3:
                add(t.replace(",", ""))
    elif has_dot:
        parts = t.split(".")
        if len(parts) > 2:  # 1.234.567 — hoặc đọc nhầm dấu: 2.326.313.868 = 2326313.868
            add(t.replace(".", ""))
            if len(parts[-1]) <= 3:
                add("".join(parts[:-1]) + "." + parts[-1])
        else:
            add(t)
            if len(parts[1]) == 3 and hint != "decimal":
                add(t.replace(".", ""))
    else:
        add(t)
    return out


# ---------------- số lưu dạng chữ trong MỘT CỘT ('1.234,5', '3,2', '12') ----------------
# Khi có cả cột thì đoán được cách viết của cột; khi đó '1.234' không còn mơ hồ. Hòa → kiểu Việt Nam.
_NUM_COMMA = re.compile(r"^[-+]?(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?$")  # Việt Nam: 1.234,5 · 3,2 · 12
_NUM_DOT = re.compile(r"^[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")    # 1,234.5 · 3.2 · 12


def _num_clean(s: str) -> str:
    return s.strip().replace(" ", "").replace("\u00a0", "")


def detect_style(strings, min_frac: float = 0.9):
    """Cột chữ chứa số → cách viết 'comma' (1.234,5 — Việt Nam) | 'dot' (1,234.5); không phải → None.

    Chuỗi số có số 0 đứng đầu (CCCD 001234567890, mã '0123') hoặc dài hơn 15 chữ số là MÃ, không phải số."""
    xs = [_num_clean(s) for s in strings if isinstance(s, str) and s.strip()]
    if not xs:
        return None
    for s in xs:
        if len(re.sub(r"\D", "", s)) > 15 or re.fullmatch(r"[-+]?0\d+", s):
            return None
    nc = sum(1 for s in xs if _NUM_COMMA.match(s))
    nd = sum(1 for s in xs if _NUM_DOT.match(s))
    style = "comma" if nc >= nd else "dot"
    return style if max(nc, nd) / len(xs) >= min_frac else None


def parse_styled(s, style: str = "comma"):
    """Số viết dạng chữ theo cách viết của cột → float; không đọc được → None. Số thật giữ nguyên."""
    if isinstance(s, (int, float)) and not isinstance(s, bool):
        return float(s)
    if not isinstance(s, str) or not s.strip():
        return None
    t = _num_clean(s)
    if not (_NUM_DOT if style == "dot" else _NUM_COMMA).match(t):
        return None
    t = t.replace(",", "") if style == "dot" else t.replace(".", "").replace(",", ".")
    try:
        v = float(t)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


# Bảng chuẩn: (chuỗi, kết quả mong đợi, mơ hồ?). Kiểm thử chạy bảng này qua MỌI chức năng có đọc số.
CASES = [
    ("12", 12.0, False), ("-5", -5.0, False), ("+3,2", 3.2, False), ("3.2", 3.2, False),
    ("1.234,5", 1234.5, False), ("1,234.5", 1234.5, False),
    ("1.234.567", 1234567.0, False), ("1,234,567", 1234567.0, False),
    ("1.234.567,89", 1234567.89, False), ("1,234,567.89", 1234567.89, False),
    ("1 234,5", 1234.5, False), ("1 234", 1234.0, False), ("−7,5", -7.5, False),
    ("1.234", 1.234, True), ("1,234", 1.234, True), ("0,500", 0.5, False), (",5", 0.5, False),
    ("1e3", 1000.0, False), ("", None, False), ("NULL", None, False), ("abc", None, False),
    ("1.2.3", None, False), ("12,34,56", None, False), ("1.2,3", None, False),
]
