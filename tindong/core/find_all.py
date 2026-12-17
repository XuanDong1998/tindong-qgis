"""Tìm lô, đối tượng trên mọi lớp — lõi thuần Python: chuẩn hóa chữ để so (bỏ dấu, chữ thường, gộp khoảng
trắng), ba kiểu khớp (chứa / bằng / bắt đầu bằng), đổi giá trị thuộc tính thành chữ để tìm (số nguyên không kèm “.0”)."""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass

MODES = {"contains": "Chứa", "equals": "Bằng", "starts": "Bắt đầu bằng"}
LIMIT = 500                # số kết quả tối đa mỗi lớp


@dataclass
class Hit:
    layer_id: str
    layer_name: str
    fid: int
    field: str
    value: str


def norm(s, marks: bool = True) -> str:
    """Chữ để so: dựng sẵn → (bỏ dấu, đ → d) → chữ thường → gộp khoảng trắng."""
    t = unicodedata.normalize("NFC", str(s))
    if marks:
        t = "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")
        t = t.replace("đ", "d").replace("Đ", "D")
    return " ".join(t.lower().split())


def text_of(v) -> str:
    """Giá trị thuộc tính → chữ để tìm và để hiện. NULL / rỗng → ''."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float):
        if v != v:
            return ""
        return str(int(v)) if v.is_integer() and abs(v) < 1e15 else repr(v)
    if isinstance(v, (int, str)):
        return str(v)
    try:
        if v.isNull():
            return ""
    except (AttributeError, TypeError):
        pass
    for fmt in ("dd/MM/yyyy HH:mm:ss", "dd/MM/yyyy"):
        try:
            if hasattr(v, "time") or fmt == "dd/MM/yyyy":
                t = v.toString(fmt)
                if t:
                    return t
        except (AttributeError, TypeError):
            continue
    return str(v)


def matcher(query: str, mode: str = "contains", marks: bool = True):
    """Hàm(text đã là Unicode) → bool. Chuỗi tìm rỗng → ValueError."""
    q = norm(query, marks)
    if not q:
        raise ValueError("Chưa nhập chữ cần tìm")
    if mode == "equals":
        return lambda t: norm(t, marks) == q
    if mode == "starts":
        return lambda t: norm(t, marks).startswith(q)
    return lambda t: q in norm(t, marks)


def search_rows(rows, names: list, match, decode=None, limit: int = LIMIT, tick=None) -> tuple:
    """rows: [(fid, [giá trị theo thứ tự names])]. Trả ([(fid, tên trường, chữ hiện)], còn_nữa). Mỗi đối tượng một kết
    quả (trường khớp đầu tiên). decode(tên, giá trị) cho cột TCVN3 / VNI."""
    out = []
    more = False
    for fid, vals in rows:
        if tick is not None and not tick():
            break
        for name, v in zip(names, vals):
            t = text_of(v)
            if not t:
                continue
            if decode is not None and isinstance(v, str):
                t = decode(name, v)
            if match(t):
                if len(out) >= limit:
                    more = True
                    break
                out.append((fid, name, t))
                break
        if more:
            break
    return out, more
