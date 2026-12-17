"""Chuyển chữ Việt TCVN3 (ABC, TCVN 5712:1993 VN3) ↔ Unicode trên CHUỖI, không đụng dữ liệu.

Dữ liệu TCVN3 khi mở trong QGIS: các byte TCVN3 được đọc theo bảng mã Windows-1252 / ISO-8859-1 nên hiện
thành chuỗi "méo", ví dụ 'NguyÔn V¨n' (Nguyễn Văn), 'Lª ThÞ' (Lê Thị). Mô-đun này đổi qua lại giữa chuỗi
méo đó và chữ Unicode.

  - bảng TCVN3 của bộ gõ Unikey (mã nguồn ibus-unikey, tệp ukengine/data.cpp);
  - bảng "Unicode & Vietnamese Legacy Character Encodings", vietunicode.sourceforge.net/charset;
  - bộ chuyển mã TCVN5712-1 của glibc (iconv).
TCVN3 KHÔNG có mã riêng cho chữ hoa có dấu (Ấ, Ễ, Ố…): Unikey ghi các chữ này bằng mã của chữ thường
(Ấ → 0xCA như ấ), phông .VnTimeH hiển thị thành chữ hoa. Vì vậy khi đổi sang Unicode, chữ hoa có dấu chỉ
khôi phục được bằng suy đoán theo ngữ cảnh (xem `to_unicode(smart_case=True)`).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Iterable

# Mã TCVN3 (byte) → chữ Unicode. Viết theo cột của bảng Unikey: a, â, ă, đ, e, ê, i, o, ô, ơ, u, ư, y.
_TABLE = (
    (0xA1, "Ă"), (0xA2, "Â"), (0xA3, "Ê"), (0xA4, "Ô"), (0xA5, "Ơ"), (0xA6, "Ư"), (0xA7, "Đ"),
    (0xA8, "ă"), (0xA9, "â"), (0xAA, "ê"), (0xAB, "ô"), (0xAC, "ơ"), (0xAD, "ư"), (0xAE, "đ"),
    (0xB5, "à"), (0xB6, "ả"), (0xB7, "ã"), (0xB8, "á"), (0xB9, "ạ"),
    (0xBB, "ằ"), (0xBC, "ẳ"), (0xBD, "ẵ"), (0xBE, "ắ"), (0xC6, "ặ"),
    (0xC7, "ầ"), (0xC8, "ẩ"), (0xC9, "ẫ"), (0xCA, "ấ"), (0xCB, "ậ"),
    (0xCC, "è"), (0xCE, "ẻ"), (0xCF, "ẽ"), (0xD0, "é"), (0xD1, "ẹ"),
    (0xD2, "ề"), (0xD3, "ể"), (0xD4, "ễ"), (0xD5, "ế"), (0xD6, "ệ"),
    (0xD7, "ì"), (0xD8, "ỉ"), (0xDC, "ĩ"), (0xDD, "í"), (0xDE, "ị"),
    (0xDF, "ò"), (0xE1, "ỏ"), (0xE2, "õ"), (0xE3, "ó"), (0xE4, "ọ"),
    (0xE5, "ồ"), (0xE6, "ổ"), (0xE7, "ỗ"), (0xE8, "ố"), (0xE9, "ộ"),
    (0xEA, "ờ"), (0xEB, "ở"), (0xEC, "ỡ"), (0xED, "ớ"), (0xEE, "ợ"),
    (0xEF, "ù"), (0xF1, "ủ"), (0xF2, "ũ"), (0xF3, "ú"), (0xF4, "ụ"),
    (0xF5, "ừ"), (0xF6, "ử"), (0xF7, "ữ"), (0xF8, "ứ"), (0xF9, "ự"),
    (0xFA, "ỳ"), (0xFB, "ỷ"), (0xFC, "ỹ"), (0xFD, "ý"), (0xFE, "ỵ"),
)
if not (len(_TABLE) == 74 and len({b for b, _ in _TABLE}) == 74 and len({u for _, u in _TABLE}) == 74):
    raise RuntimeError("TCVN3 table is inconsistent")

# Ký tự "méo" (byte đọc theo Windows-1252 = ISO-8859-1 ở dải 0xA0–0xFF) → chữ Việt.
DECODE: dict[str, str] = {chr(b): u for b, u in _TABLE}
# Byte 0x80–0x9F: TCVN3 (theo Unikey) giữ ký hiệu Windows-1252 (€ … – — ‘ ’ “ ”). Lớp đọc theo ISO-8859-1
# sẽ cho ký tự điều khiển U+0080–U+009F: hiển thị lại đúng ký hiệu.
C1_FIX: dict[str, str] = {}
for _b in range(0x80, 0xA0):
    try:
        C1_FIX[chr(_b)] = bytes([_b]).decode("cp1252")
    except UnicodeDecodeError:
        pass

# Chữ Unicode → ký tự méo (cách Unikey ghi TCVN3). Chữ hoa có dấu dùng mã của chữ thường.
UPPER_BASE = set("ĂÂÊÔƠƯĐ")  # 7 chữ hoa có mã riêng
ENCODE: dict[str, str] = {u: chr(b) for b, u in _TABLE}
for _b, _u in _TABLE:
    _up = _u.upper()
    if _up != _u and _up not in ENCODE:
        ENCODE[_up] = chr(_b)
UPPER_TONED = {u for u in ENCODE if u.isupper() and u not in UPPER_BASE}  # 60 chữ hoa có dấu
if len(UPPER_TONED) != 60:
    raise RuntimeError("TCVN3 upper-case table is inconsistent")

# Chữ Việt Unicode nằm NGOÀI dải Latin-1: có chữ này thì chuỗi chắc chắn đã là Unicode.
_UNI_ONLY = set("ĂăĐđĨĩŨũƠơƯư") | {chr(c) for c in range(0x1EA0, 0x1EFA)}
_COMBINING = {chr(c) for c in (0x0300, 0x0301, 0x0303, 0x0309, 0x0323)}  # dấu thanh dạng tổ hợp (NFD)
# Chữ Latin-1 dùng được trong tiếng Việt Unicode: thấy chúng chưa đủ kết luận là TCVN3.
_VN_LATIN1 = set("àáâãèéêìíòóôõùúýÀÁÂÃÈÉÊÌÍÒÓÔÕÙÚÝ")
# Dấu hiệu TCVN3 "mạnh": ký tự méo hiếm gặp trong văn bản Unicode. Bỏ '·' (TCVN3 'ã') vì hay dùng làm dấu ngăn.
STRONG = (set(DECODE) - _VN_LATIN1) - {"·"}
# Chữ đổi ra có thể là chữ hoa trong bản gốc (TCVN3 ghi chữ hoa có dấu bằng mã chữ thường)
_AMBIG = {u for b, u in _TABLE if b >= 0xA8}


def has_unicode_vn(s: str) -> bool:
    """Chuỗi có chữ Việt Unicode (ngoài Latin-1, hoặc dấu tổ hợp) → đã là Unicode, không đổi."""
    return any(ch in _UNI_ONLY or ch in _COMBINING for ch in s)


def has_tcvn3_mark(s: str) -> bool:
    return any(ch in STRONG for ch in s)


def looks_tcvn3(s: str) -> bool:
    """Giá trị có ký tự méo TCVN3 mạnh và không có chữ Unicode tiếng Việt."""
    return isinstance(s, str) and has_tcvn3_mark(s) and not has_unicode_vn(s)


def _decode(s: str) -> tuple[list[str], list[bool]]:
    out, amb = [], []
    for ch in s:
        u = DECODE.get(ch)
        if u is None:
            out.append(C1_FIX.get(ch, ch))
            amb.append(False)
        else:
            out.append(u)
            amb.append(u in _AMBIG)
    return out, amb


_WORD = re.compile(r"[^\W\d_]+")


def _is_ascii_letter(c: str) -> bool:
    return ("A" <= c <= "Z") or ("a" <= c <= "z")


def _smart_case(chars: list[str], amb: list[bool]) -> str:
    """Khôi phục chữ hoa có dấu theo ngữ cảnh (chỉ đổi các chữ lấy từ mã chữ thường TCVN3).

    1) Cả giá trị viết hoa (≥ 3 chữ hoa, không chữ thường ASCII): viết hoa hết, VD 'HÅ THÞ MAI' → 'HỒ THỊ MAI'.
    2) Từng từ viết hoa (≥ 2 chữ hoa, không chữ thường ASCII): 'NGUYÔN' → 'NGUYỄN'.
    3) Tên riêng: mọi từ khác đều viết hoa chữ đầu → viết hoa chữ đầu từ bắt đầu bằng chữ có dấu,
       VD 'NguyÔn ThÞ ¸nh' → 'Nguyễn Thị Ánh'. Một từ đứng riêng ('¸nh') không đoán được → giữ chữ thường.
       không áp cho 7 chữ ă â đ ê ô ơ ư KHÔNG dấu thanh ở đầu từ — TCVN3 có mã chữ hoa riêng cho chúng (§ = Đ…),
       nên mã chữ thường nghĩa là chữ thường: 'B¹ch ®µn' → 'Bạch đàn' (trước: 'Bạch Đàn')."""
    if not any(amb):
        return "".join(chars)
    up = [c.isupper() and (_is_ascii_letter(c) or c in UPPER_BASE) for c in chars]
    low_ascii = [c.islower() and _is_ascii_letter(c) for c in chars]
    if sum(up) >= 3 and not any(low_ascii):
        return "".join(c.upper() if a else c for c, a in zip(chars, amb))
    text = "".join(chars)
    words = [(m.start(), m.end()) for m in _WORD.finditer(text)]
    res = list(chars)
    for s, e in words:
        if sum(up[s:e]) >= 2 and not any(low_ascii[s:e]):
            for i in range(s, e):
                if amb[i]:
                    res[i] = chars[i].upper()
    if len(words) >= 2:
        starts = [s for s, _ in words]
        lower_start = [s for s in starts if low_ascii[s]]
        title = [s for s in starts if up[s]]
        amb_start = [s for s in starts if amb[s] and chars[s].islower() and chars[s] not in "ăâđêôơư"]
        if amb_start and title and not lower_start:
            for s in amb_start:
                res[s] = chars[s].upper()
    return "".join(res)


@lru_cache(maxsize=50000)
def to_unicode(s: str, smart_case: bool = True) -> str:
    """Chuỗi méo TCVN3 → Unicode (dựng sẵn, NFC). Ký tự ngoài bảng (ASCII, số…) giữ nguyên."""
    if not s:
        return s
    chars, amb = _decode(s)
    return _smart_case(chars, amb) if smart_case else "".join(chars)


def convert_value(v, smart_case: bool = True):
    """Đổi một giá trị để HIỂN THỊ: chỉ đổi chuỗi chưa có chữ Unicode tiếng Việt; giá trị khác giữ nguyên."""
    if not isinstance(v, str) or not v or has_unicode_vn(v):
        return v
    return to_unicode(v, smart_case)


def to_tcvn3(u: str) -> str:
    """Unicode → chuỗi méo TCVN3 (như Unikey): chữ hoa có dấu ghi bằng mã chữ thường; ký tự khác giữ nguyên."""
    n = unicodedata.normalize("NFC", u)
    return "".join(ENCODE.get(ch, ch) for ch in n)


def fold_case(u: str) -> str:
    """Kết quả mong đợi sau khi ghi TCVN3 rồi đọc lại: chữ hoa có dấu thành chữ thường (giới hạn của TCVN3)."""
    return "".join(ch.lower() if ch in UPPER_TONED else ch for ch in u)


def encode_checked(u: str, codec: str | None = None) -> tuple[str | None, str]:
    """Đổi chữ Unicode người dùng gõ thành chuỗi TCVN3 để GHI, có kiểm tra đọc lại.

    Trả (chuỗi_ghi, "") nếu ghi được; (None, lý_do) nếu có ký tự TCVN3 không biểu diễn được (VD '©' sẽ đọc
    lại thành 'â') hoặc bảng mã của lớp không ghi được."""
    n = unicodedata.normalize("NFC", u)
    raw = to_tcvn3(n)
    back = "".join(_decode(raw)[0])
    want = fold_case(n)
    if back != want:
        for a, b in zip(n, back):
            if fold_case(a) != b:
                return None, f"ký tự «{a}» không có trong bảng mã TCVN3"
        return None, "chuỗi không ghi được bằng TCVN3"
    if codec:
        try:
            raw.encode(codec)
        except (UnicodeEncodeError, LookupError):
            bad = next((c for c in raw if not _can_encode(c, codec)), "?")
            return None, f"ký tự «{bad}» không ghi được bằng bảng mã {codec} của lớp"
    return raw, ""


def _can_encode(c: str, codec: str) -> bool:
    try:
        c.encode(codec)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


@dataclass
class Detection:
    n: int = 0          # số giá trị chữ (khác rỗng) đã xem
    n_text: int = 0     # số giá trị có ký tự ngoài ASCII
    n_tcvn: int = 0     # số giá trị có dấu hiệu TCVN3 mạnh và không có chữ Unicode tiếng Việt
    n_uni: int = 0      # số giá trị đã là Unicode tiếng Việt

    @property
    def is_tcvn3(self) -> bool:
        """Cột TCVN3: có giá trị TCVN3, nhiều hơn giá trị Unicode, và chiếm ≥ 1/2 số giá trị có dấu."""
        return self.n_tcvn >= 1 and self.n_tcvn >= self.n_uni and self.n_tcvn * 2 >= self.n_text

    @property
    def mixed(self) -> bool:
        return self.n_tcvn >= 1 and self.n_uni >= 1


def detect(values: Iterable) -> Detection:
    d = Detection()
    for v in values:
        if not isinstance(v, str) or not v.strip():
            continue
        d.n += 1
        if v.isascii():
            continue
        d.n_text += 1
        if has_unicode_vn(v):
            d.n_uni += 1
        elif has_tcvn3_mark(v):
            d.n_tcvn += 1
    return d


PY_CODECS = {"system": None, "": None, "utf-8": "utf-8", "utf8": "utf-8", "windows-1252": "cp1252",
             "cp1252": "cp1252", "iso-8859-1": "latin-1", "latin1": "latin-1", "latin-1": "latin-1",
             "iso8859-1": "latin-1", "windows-1258": "cp1258", "cp1258": "cp1258"}


def py_codec(name: str | None, system: str | None = None) -> str | None:
    """Tên bảng mã của QGIS (VD 'System', 'windows-1252') → tên codec Python; không rõ thì None (bỏ kiểm tra)."""
    key = (name or "").strip().lower()
    if key == "system":
        return py_codec(system) if system else None
    if key in PY_CODECS:
        return PY_CODECS[key]
    try:
        import codecs

        return codecs.lookup(key).name
    except LookupError:
        return None


# ---------------- tìm kiếm trên cột TCVN3 ----------------
_TWO_CASE = "ăâđêôơư"  # 7 chữ TCVN3 có mã riêng cho cả chữ thường lẫn chữ hoa


def tcvn3_variants(u: str, limit: int = 64) -> list[str]:
    """Các cách ghi TCVN3 của chuỗi Unicode `u`, khác nhau ở chữ hoa/thường của 7 chữ ă â đ ê ô ơ ư.

    Dùng khi TÌM: phép so không phân biệt hoa/thường của QGIS (ILIKE, lower()) không gộp mã chữ hoa và mã chữ thường
    của 7 chữ này (VD '§' = Đ và '®' = đ là hai ký hiệu khác nhau), nên phải đoán đúng cách dữ liệu đang ghi. Phần tử đầu
    giữ đúng hoa/thường như người dùng gõ. Quá `limit` cách thì chỉ trả cách ghi thẳng."""
    n = unicodedata.normalize("NFC", u or "")
    opts = []
    total = 1
    for ch in n:
        lo = ch.lower()
        if lo in _TWO_CASE:
            pair = [ENCODE[ch], ENCODE[lo.upper() if ch.islower() else lo]]
            opts.append(pair)
            total *= 2
        else:
            opts.append([ENCODE.get(ch, ch)])
    if total > limit:
        return [to_tcvn3(n)]
    out = [""]
    for o in opts:
        out = [p + c for p in out for c in o]
    return out


def best_search_raw(u: str, raws: Iterable, case_sensitive: bool = False) -> str:
    """Chữ Unicode người dùng gõ vào ô tìm → chuỗi TCVN3 để QGIS so (LIKE / ILIKE / =) với dữ liệu TCVN3.

    Phân biệt hoa/thường: ghi thẳng (đúng như gõ). Không phân biệt: chọn cách ghi (xem `tcvn3_variants`) có trong nhiều
    giá trị dữ liệu nhất, so không phân biệt hoa/thường như QGIS; không cách nào có thì ghi thẳng."""
    n = unicodedata.normalize("NFC", u or "")
    if not n:
        return n
    if case_sensitive:
        return to_tcvn3(n)
    vs = tcvn3_variants(n)
    if len(vs) == 1:
        return vs[0]
    low = [r.lower() for r in raws if isinstance(r, str) and r]
    best, best_n = vs[0], 0
    for v in vs:
        k = v.lower()
        c = sum(1 for r in low if k in r)
        if c > best_n:
            best, best_n = v, c
    return best
