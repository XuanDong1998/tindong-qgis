"""Tìm và thay trong trường — lõi thuần Python, không cần QGIS.

make(...) trả hàm đổi một chuỗi Unicode: chuỗi mới, hoặc None khi ô không khớp / không đổi. Tìm bỏ dấu: so trên bản gập
(bỏ dấu, đ → d, chữ thường) CÙNG ĐỘ DÀI với chuỗi gốc nên thay đúng vị trí trong chuỗi gốc, phần không khớp giữ nguyên
dấu. tidy(mode) trả hàm dọn nhanh (khoảng trắng thừa, HOA / thường / Hoa Đầu Từ, chuẩn Unicode dựng sẵn).
plan(rows, names, fn, decode, encode) duyệt các ô và trả danh sách thay đổi — chữ TCVN3 / VNI được giải mã về Unicode
trước khi thay và mã hóa lại sau khi thay (decode / encode do nơi gọi đưa vào); ô mã hóa lại không được thì bỏ qua, ghi
lý do."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from . import vnconv as VC

MAX_REGEX_LEN = 10000      # giá trị dài hơn: bỏ qua khi dùng biểu thức chính quy


@dataclass
class Change:
    fid: int
    field: str
    old: str            # chữ đang hiện (Unicode)
    new: str            # chữ sau khi thay (Unicode)
    value: object       # giá trị ghi vào trường (đã mã hóa lại nếu cột dùng TCVN3 / VNI)
    note: str = ""      # khác rỗng: KHÔNG ghi ô này (lý do)


def fold(s: str, case: bool = False) -> str:
    """Bản gập cùng độ dài với chuỗi dựng sẵn (NFC): bỏ dấu từng ký tự, đ → d; case=False thì thêm chữ thường."""
    out = []
    for c in s:
        d = unicodedata.normalize("NFD", c)
        b = d[0] if d else c
        if b in "đĐ":
            b = "d" if b == "đ" else "D"
        if not case:
            lb = b.lower()
            b = lb if len(lb) == 1 else b
        out.append(b if len(b) == 1 else c)
    return "".join(out)


def make(find: str, repl: str = "", case: bool = False, marks: bool = False, whole: bool = False, regex: bool = False):
    """marks=True: bỏ dấu khi tìm (không dùng cùng regex). whole=True: khớp cả ô. Trả hàm(text) → text mới | None."""
    if find is None or find == "":
        raise ValueError("Chưa nhập chữ cần tìm")
    if regex:
        try:
            rx = re.compile(find, 0 if case else re.IGNORECASE)
        except re.error as e:
            raise ValueError(f"Biểu thức chính quy sai: {e}") from e

        def f_rx(text):
            if len(text) > MAX_REGEX_LEN:
                return None
            if whole:
                m = rx.fullmatch(text)
                new = m.expand(repl) if m else None
            else:
                new, n = rx.subn(repl, text)
                new = new if n else None
            return new if new is not None and new != text else None
        return f_rx
    nfc = unicodedata.normalize("NFC", find)
    key = fold(nfc, case) if marks else (nfc if case else nfc.lower())
    klen = len(key)

    def f(text):
        t = unicodedata.normalize("NFC", text)
        hay = fold(t, case) if marks else (t if case else t.lower())
        if len(hay) != len(t):          # chữ thường đổi độ dài (hiếm): so nguyên văn
            hay = t
        if whole:
            return repl if hay.strip() == key.strip() and t != repl else None
        i = hay.find(key)
        if i < 0:
            return None
        out, pos = [], 0
        while i >= 0:
            out.append(t[pos:i])
            out.append(repl)
            pos = i + klen
            i = hay.find(key, pos)
        out.append(t[pos:])
        new = "".join(out)
        return new if new != text else None
    return f


TIDY = {"trim": "Bỏ khoảng trắng thừa", "upper": "CHỮ HOA", "lower": "chữ thường", "title": "Hoa Đầu Từ",
        "nfc": "Chuẩn hóa dấu (Unicode dựng sẵn)"}


def tidy(mode: str):
    if mode not in TIDY:
        raise ValueError(mode)

    def f(text):
        if mode == "trim":
            new = VC.squeeze(text)
        elif mode == "nfc":
            new = unicodedata.normalize("NFC", text)
        else:
            new = VC.change_case(unicodedata.normalize("NFC", text), mode)
        return new if new != text else None
    return f


def plan(rows, names: list, fn, decode=None, encode=None, tick=None, limit: int | None = None) -> list:
    """rows: [(fid, {tên: giá trị})]. decode(tên, giá trị) → Unicode; encode(tên, Unicode) → (giá trị ghi, ghi chú).
    tick(): False thì dừng (người dùng bấm Dừng). Trả [Change] theo thứ tự đọc."""
    out = []
    for fid, vals in rows:
        if tick is not None and not tick():
            break
        for name in names:
            v = vals.get(name)
            if not isinstance(v, str) or v == "":
                continue
            u = decode(name, v) if decode is not None else v
            if not isinstance(u, str):
                continue
            new = fn(u)
            if new is None or new == u:
                continue
            value, note = (new, "")
            if encode is not None:
                value, note = encode(name, new)
            out.append(Change(fid, name, u, new, value, note))
        if limit is not None and len(out) >= limit:
            break
    return out
