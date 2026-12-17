"""Chuyển mã chữ tiếng Việt giữa 7 dạng — trên CHUỖI, không đụng dữ liệu; không phụ thuộc QGIS.

Dạng (khóa):
  unicode   Unicode dựng sẵn (NFC) — chuẩn hiện nay.
  nfd       Unicode tổ hợp: chữ gốc có mũ / móc / trăng dựng sẵn + dấu thanh tổ hợp (kiểu Windows, Unikey).
  tcvn3     TCVN3 (ABC, phông .VnTime) — xem vnenc.py (bảng đã đối chiếu 3 nguồn ở bản 1.3).
  vni       VNI-Windows (phông VNI-Times): chữ gốc + 1–2 ký tự dấu Windows-1252.
  viqr      VIQR (RFC 1456): Vie^.t Nam, dd = đ; ký tự dấu đứng sau nguyên âm mà là chữ thường thì ghi \\.
  cp1258    Windows-1258 (Vietnamese ANSI): chữ gốc + dấu thanh tổ hợp theo bảng mã 1258.
  khongdau  Không dấu (ASCII): bỏ dấu, đ → d.
Thêm dạng đọc: utf8_loi — chữ UTF-8 bị đọc nhầm Windows-1252 / Latin-1 (Shapefile thiếu .cpg): “Viá»‡t” → “Việt”.

Dạng cũ (tcvn3, vni, cp1258) được biểu diễn như QGIS hiện khi mở tệp theo bảng mã Latin-1 / Windows-1252: mỗi byte là
một ký tự (VD VNI “Vieät” = Việt). Ghi ra tệp thì ghi chuỗi đó với bảng mã Latin-1 để giữ đúng byte.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Iterable

from . import vnenc

ENCODINGS = {
    "unicode": "Unicode dựng sẵn (NFC)",
    "nfd": "Unicode tổ hợp",
    "tcvn3": "TCVN3 (ABC, .VnTime)",
    "vni": "VNI-Windows (VNI-Times)",
    "viqr": "VIQR (Vie^.t)",
    "cp1258": "Windows-1258",
    "khongdau": "Không dấu",
}
READ_ONLY = {"utf8_loi": "UTF-8 bị đọc nhầm (lỗi bảng mã)"}
CASES = {"": "Giữ nguyên", "upper": "CHỮ HOA", "lower": "chữ thường", "title": "Viết Hoa Đầu Từ",
         "sentence": "Viết hoa đầu câu"}

# ---------------------------------------------------------------- phân tích chữ Việt: (chữ gốc, mũ/móc/trăng, thanh)
_TONE_MARK = {"́": "s", "̀": "f", "̉": "r", "̃": "x", "̣": "j"}  # sắc huyền hỏi ngã nặng
_TONE_CHAR = {v: k for k, v in _TONE_MARK.items()}
_MOD_MARK = {"̂": "^", "̆": "(", "̛": "+"}  # mũ, trăng, móc
_MOD_CHAR = {v: k for k, v in _MOD_MARK.items()}
VOWELS = "aăâeêioôơuưy"


@lru_cache(maxsize=4096)
def split_char(ch: str) -> tuple[str, str, str]:
    """'ệ' → ('e', '^', 'j'); 'đ' → ('đ', '', ''); chữ khác → (ch, '', '')."""
    if ch in "đĐ":
        return ch, "", ""
    d = unicodedata.normalize("NFD", ch)
    base, mod, tone = d[0], "", ""
    for m in d[1:]:
        if m in _TONE_MARK:
            tone = _TONE_MARK[m]
        elif m in _MOD_MARK:
            mod = _MOD_MARK[m]
        else:
            return ch, "", ""
    return base, mod, tone


@lru_cache(maxsize=4096)
def join_char(base: str, mod: str = "", tone: str = "") -> str:
    s = base + (_MOD_CHAR.get(mod, "")) + (_TONE_CHAR.get(tone, ""))
    return unicodedata.normalize("NFC", s)


def all_letters() -> list[str]:
    """134 chữ có dấu tiếng Việt (67 thường + 67 hoa) — để kiểm thử đi–về."""
    out = []
    for v in VOWELS:
        b, m, _t = split_char(v)
        for t in ("", "s", "f", "r", "x", "j"):
            c = join_char(b, m, t)
            if c != v or t or m:
                if c not in ("a", "e", "i", "o", "u", "y"):
                    out.append(c)
    out.append("đ")
    out = list(dict.fromkeys(out))
    return out + [c.upper() for c in out]


# ---------------------------------------------------------------- VNI-Windows
# Ký tự dấu VNI (Windows-1252), chữ thường / chữ hoa: thanh sắc huyền hỏi ngã nặng; mũ (â ê ô); trăng (ă) kèm thanh
_VNI_TONE = {"s": "ùÙ", "f": "øØ", "r": "ûÛ", "x": "õÕ", "j": "ïÏ"}
_VNI_HAT = {"": "âÂ", "s": "áÁ", "f": "àÀ", "r": "åÅ", "x": "ãÃ", "j": "äÄ"}      # â ê ô (+ thanh)
_VNI_BREVE = {"": "êÊ", "s": "éÉ", "f": "èÈ", "r": "úÚ", "x": "üÜ", "j": "ëË"}   # ă (+ thanh)
_VNI_I = {"s": "íÍ", "f": "ìÌ", "r": "æÆ", "x": "óÓ", "j": "òÒ"}                  # i có thanh: một ký tự
_VNI_SINGLE = {("o", "+"): "ôÔ", ("u", "+"): "öÖ", ("y", "j"): "îÎ", ("đ", ""): "ñÑ"}


@lru_cache(maxsize=None)
def _vni_table() -> dict:
    """Chữ Unicode → chuỗi VNI."""
    enc = {}
    for ch in all_letters():
        lo = ch.lower()
        up = ch != lo
        k = 1 if up else 0
        b, m, t = split_char(lo)
        if lo == "đ":
            enc[ch] = _VNI_SINGLE[("đ", "")][k]
            continue
        bb = b.upper() if up else b
        if b == "i":
            enc[ch] = _VNI_I[t][k]
            continue
        if (b, t) == ("y", "j"):
            enc[ch] = _VNI_SINGLE[("y", "j")][k]
            continue
        if m == "+":  # ơ ư: một ký tự + thanh
            s = _VNI_SINGLE[(b, "+")][k]
            enc[ch] = s + (_VNI_TONE[t][k] if t else "")
            continue
        if m == "^":
            enc[ch] = bb + _VNI_HAT[t][k]
        elif m == "(":
            enc[ch] = bb + _VNI_BREVE[t][k]
        else:
            enc[ch] = bb + _VNI_TONE[t][k]
    return enc


@lru_cache(maxsize=None)
def _vni_decode_table() -> tuple:
    """(dict chuỗi VNI → chữ, độ dài khóa dài nhất) — so khớp dài nhất trước."""
    dec = {v: k for k, v in _vni_table().items()}
    return dec, max(len(k) for k in dec)


def to_vni(u: str) -> str:
    t = _vni_table()
    return "".join(t.get(c, c) for c in unicodedata.normalize("NFC", u))


def from_vni(s: str) -> str:
    dec, mx = _vni_decode_table()
    out, i, n = [], 0, len(s)
    while i < n:
        for ln in range(mx, 0, -1):
            piece = s[i:i + ln]
            if len(piece) == ln and piece in dec:
                # chữ một ký tự (ô ö ñ í ì æ ó ò î) chỉ là chữ VNI khi đứng trong từ (cạnh chữ cái) hoặc là ñ/Ñ
                out.append(dec[piece])
                i += ln
                break
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


# ---------------------------------------------------------------- VIQR
_VIQR_MOD = {"^": "^", "(": "(", "+": "+"}
_VIQR_TONE = {"'": "s", "`": "f", "?": "r", "~": "x", ".": "j"}
_VIQR_TONE_OUT = {v: k for k, v in _VIQR_TONE.items()}
_VIQR_SPECIAL = set("^(+'`?~.\\")


def to_viqr(u: str) -> str:
    out = []
    prev_vowel = False
    for c in unicodedata.normalize("NFC", u):
        lo = c.lower()
        if lo == "đ":
            out.append("DD" if c == "Đ" else "dd")
            prev_vowel = False
            continue
        b, m, t = split_char(c)
        if b.lower() in "aeiouy" and (m or t or b.lower() in "aeiouy"):
            out.append(b + (m if m else "") + (_VIQR_TONE_OUT[t] if t else ""))
            prev_vowel = True
            continue
        if prev_vowel and c in _VIQR_SPECIAL:
            out.append("\\" + c)
        else:
            out.append(c)
        prev_vowel = False
    return "".join(out)


_VIQR_SYL = re.compile(r"([A-Za-z\^\(\+'`\?~\.\\]+)")


def from_viqr(s: str) -> str:
    def word(m):
        w = m.group(1)
        out, i, n = [], 0, len(w)
        toned = False
        while i < n:
            ch = w[i]
            if ch == "\\" and i + 1 < n:
                out.append(w[i + 1])
                i += 2
                continue
            if ch in "dD" and i + 1 < n and w[i + 1] in "dD":
                out.append("Đ" if ch == "D" else "đ")
                i += 2
                continue
            if ch.lower() in "aeiouy":
                mod, tone = "", ""
                j = i + 1
                if j < n and w[j] in "^(+":
                    ok = (ch.lower() in "aeo" and w[j] == "^") or (ch.lower() == "a" and w[j] == "(") or \
                         (ch.lower() in "ou" and w[j] == "+")
                    if ok:
                        mod = w[j]
                        j += 1
                if j < n and w[j] in _VIQR_TONE and not toned:
                    # RFC 1456: dấu câu thật đứng sau nguyên âm phải viết \. ; không có \ thì là dấu thanh
                    tone = _VIQR_TONE[w[j]]
                    j += 1
                    toned = True
                out.append(join_char(ch, mod, tone))
                i = j
                continue
            out.append(ch)
            i += 1
        return "".join(out)

    return _VIQR_SYL.sub(word, s)


# ---------------------------------------------------------------- Windows-1258 và Unicode tổ hợp
def to_composite(u: str) -> str:
    """Unicode tổ hợp kiểu Windows: chữ có mũ / móc / trăng dựng sẵn + dấu thanh tổ hợp."""
    out = []
    for c in unicodedata.normalize("NFC", u):
        b, m, t = split_char(c)
        if t:
            out.append(join_char(b, m, "") + _TONE_CHAR[t])
        else:
            out.append(c)
    return "".join(out)


def _latin_bytes(s: str) -> bytes | None:
    """Chuỗi “mỗi byte một ký tự” (Latin-1 hoặc Windows-1252) → byte; None nếu có ký tự ngoài hai bảng này."""
    out = bytearray()
    for ch in s:
        o = ord(ch)
        if o < 256:
            out.append(o)
        else:
            try:
                out += ch.encode("cp1252")
            except UnicodeEncodeError:
                return None
    return bytes(out)


def to_cp1258(u: str) -> str:
    """Unicode → chuỗi Windows-1258 (mỗi byte một ký tự Latin-1) — ghi tệp với bảng mã Latin-1."""
    comp = to_composite(u)
    b = comp.encode("cp1258", errors="replace")
    return b.decode("latin-1")


def from_cp1258(s: str) -> str:
    b = _latin_bytes(s)
    if b is None:
        return s
    try:
        return unicodedata.normalize("NFC", b.decode("cp1258"))
    except UnicodeDecodeError:
        return s


def fix_utf8(s: str) -> str:
    """“Viá»‡t” → “Việt” (UTF-8 đọc nhầm Latin-1 / Windows-1252); có thể lặp 2 lần (mã hóa chồng)."""
    cur = s
    for _ in range(2):
        b = _latin_bytes(cur)
        if b is None:
            break
        try:
            nxt = b.decode("utf-8")
        except UnicodeDecodeError:
            break
        if nxt == cur:
            break
        cur = nxt
    return unicodedata.normalize("NFC", cur)


def strip_marks(u: str) -> str:
    d = unicodedata.normalize("NFD", u)
    d = "".join(c for c in d if unicodedata.category(c) != "Mn")
    return d.replace("đ", "d").replace("Đ", "D")


# ---------------------------------------------------------------- đổi qua lại
def to_unicode_from(s: str, src: str, smart_case: bool = True) -> str:
    if not isinstance(s, str) or not s:
        return s
    if src in ("unicode", "nfd", "khongdau", ""):
        return unicodedata.normalize("NFC", s)
    if src == "tcvn3":
        return vnenc.to_unicode(s, smart_case)
    if src == "vni":
        return from_vni(s)
    if src == "viqr":
        return from_viqr(s)
    if src == "cp1258":
        return from_cp1258(s)
    if src == "utf8_loi":
        return fix_utf8(s)
    return s


def from_unicode_to(u: str, dst: str) -> str:
    if not isinstance(u, str) or not u:
        return u
    if dst == "unicode":
        return unicodedata.normalize("NFC", u)
    if dst == "nfd":
        return to_composite(u)
    if dst == "tcvn3":
        return vnenc.to_tcvn3(u)
    if dst == "vni":
        return to_vni(u)
    if dst == "viqr":
        return to_viqr(u)
    if dst == "cp1258":
        return to_cp1258(u)
    if dst == "khongdau":
        return strip_marks(u)
    return u


def change_case(u: str, mode: str) -> str:
    if not isinstance(u, str) or not mode:
        return u
    if mode == "upper":
        return u.upper()
    if mode == "lower":
        return u.lower()
    if mode == "title":
        return re.sub(r"[^\W\d_]+", lambda m: m.group(0)[:1].upper() + m.group(0)[1:].lower(), u)
    if mode == "sentence":
        low = u.lower()
        return re.sub(r"(^\s*|[.!?]\s+)([^\W\d_])", lambda m: m.group(1) + m.group(2).upper(), low)
    return u


def squeeze(u: str) -> str:
    return re.sub(r"\s+", " ", u).strip() if isinstance(u, str) else u


def convert(v, src: str, dst: str, case: str = "", trim: bool = False, smart_case: bool = True):
    """Đổi một giá trị: src → Unicode → (hoa/thường, bỏ khoảng trắng thừa) → dst. Giá trị không phải chuỗi giữ nguyên.
    src = 'auto' → tự nhận trên chính giá trị."""
    if not isinstance(v, str) or not v:
        return v
    if src == "auto":
        src = guess_value(v)
    u = to_unicode_from(v, src, smart_case)
    if trim:
        u = squeeze(u)
    if case:
        u = change_case(u, case)
    return from_unicode_to(u, dst)


# ---------------------------------------------------------------- nhận bảng mã
_VN_LETTERS = set("".join(all_letters()))
_ONSETS = ("ngh", "ng", "gh", "gi", "kh", "nh", "ph", "qu", "th", "tr", "ch", "b", "c", "d", "đ", "g", "h", "k", "l",
           "m", "n", "p", "q", "r", "s", "t", "v", "x")
# vần chính (bỏ dấu thanh): đơn, đôi, ba nguyên âm hợp lệ của tiếng Việt
_NUCLEI = ("iêu", "oai", "oay", "oeo", "uây", "uôi", "ươi", "ươu", "uyê", "uya", "yêu", "uyu",
           "ai", "ao", "au", "ay", "âu", "ây", "eo", "êu", "ia", "iê", "iu", "oa", "oă", "oe", "oi", "ôi", "ơi", "oo",
           "ua", "uâ", "uê", "ui", "uô", "uơ", "uy", "ưa", "ưi", "ươ", "ưu", "yê",
           "a", "ă", "â", "e", "ê", "i", "o", "ô", "ơ", "u", "ư", "y")
_CODAS = ("ch", "ng", "nh", "c", "m", "n", "p", "t")
_SYL = re.compile("^(?:" + "|".join(_ONSETS) + ")?(?:" + "|".join(_NUCLEI) + ")(?:" + "|".join(_CODAS) + ")?$")


def syllable_ok(w: str) -> bool:
    """Âm tiết tiếng Việt hợp lệ: phụ âm đầu + vần chính hợp lệ + phụ âm cuối, nhiều nhất một dấu thanh."""
    tones = 0
    base = []
    for c in w.lower():
        b, m, t = split_char(c)
        if t:
            tones += 1
        base.append(join_char(b, m, "") if (m or t) else b)
    return tones <= 1 and bool(_SYL.match("".join(base)))


def vn_score(u: str) -> tuple[int, int]:
    """(số từ có dấu hợp lệ, số từ có ký tự ngoài ASCII) trong chuỗi Unicode."""
    good = bad = 0
    for w in re.findall(r"[^\W\d_]+", u):
        if w.isascii():
            continue
        if all(c in _VN_LETTERS or c.isascii() for c in w) and syllable_ok(w):
            good += 1
        else:
            bad += 1
    return good, good + bad


_MOJI = re.compile(r"(Ã.|á»|áº|Ä‘|Ä|Æ°|Æ¡|Ä©|Å©)")
_VIQR_HINT = re.compile(r"[aeiouyAEIOUY](\^|\(|\+)|[aeiouyAEIOUY][\^\(\+]?[`~]|[aeiouyAEIOUY][\^\(\+][\.\?']|"
                        r"\bdd[aeiouy]|\bDD[AEIOUYaeiouy]")
_VNI_HINT = re.compile(r"[aeoAEO][âáàåãäÂÁÀÅÃÄ]|[aA][êéèúüëÊÉÈÚÜË]|[aeiouyôöAEIOUYÔÖ][ùøûõïÙØÛÕÏ]|[ñÑîÎæÆ]|"
                       r"\w[ôöóòÔÖÓÒ]|[ôöÔÖ]\w")
_CP1258_HINT = re.compile(r"[ÌìÒÞòðÐ]|\w[õýÕÝ]")


def candidates_for(v: str) -> list:
    """Các cách đọc có thể của một giá trị (đã loại cách chắc chắn sai); 'unicode' luôn ở cuối."""
    if v.isascii():
        return (["viqr"] if _VIQR_HINT.search(v) else []) + ["unicode"]
    if vnenc.has_unicode_vn(v):
        if any(unicodedata.category(c) == "Mn" for c in v):
            return ["nfd"]
        return ["unicode"]
    out = []
    if _MOJI.search(v):
        out.append("utf8_loi")
    if vnenc.has_tcvn3_mark(v):
        out.append("tcvn3")
    if _VNI_HINT.search(v):
        out.append("vni")
    if _CP1258_HINT.search(v):
        out.append("cp1258")
    return out + ["unicode"]


def _reading_score(u: str, is_unicode: bool) -> tuple:
    good, tot = vn_score(u)
    latin_left = sum(1 for ch in u if (0x80 <= ord(ch) <= 0xFF and ch not in _VN_LETTERS))
    frac = (good / tot) if tot else 0.5
    return frac, -latin_left, 1 if is_unicode else 0


def guess_value(v: str) -> str:
    """Bảng mã khả dĩ nhất của MỘT giá trị: chấm theo tỷ lệ âm tiết tiếng Việt hợp lệ sau khi đổi; hòa thì giữ
    nguyên (Unicode) — không đổi khi chưa chắc."""
    cands = candidates_for(v)
    if len(cands) == 1:
        return cands[0]
    best = max(cands, key=lambda c: _reading_score(to_unicode_from(v, c, smart_case=False), c == "unicode"))
    return best


def detect(values: Iterable, limit: int = 300) -> dict:
    """Nhận bảng mã của một trường: {'enc': khóa, 'conf': 0–1, 'counts': {khóa: số giá trị}, 'n': số giá trị có
    chữ ngoài ASCII, 'mixed': bool}. Trường chỉ có chữ ASCII → 'unicode' (hoặc 'viqr' nếu thấy dấu VIQR)."""
    counts: dict = {}
    n = n_ascii = 0
    for v in values:
        if not isinstance(v, str) or not v.strip():
            continue
        if n + n_ascii >= limit:
            break
        g = guess_value(v)
        if v.isascii() and g == "unicode":
            n_ascii += 1
            continue
        n += 1
        counts[g] = counts.get(g, 0) + 1
    if not counts:
        return {"enc": "unicode", "conf": 1.0 if n_ascii else 0.0, "counts": {}, "n": 0, "mixed": False}
    enc = max(counts, key=lambda k: counts[k])
    conf = counts[enc] / max(1, n)
    mixed = len([k for k, c in counts.items() if c >= max(2, 0.1 * n)]) > 1
    return {"enc": enc, "conf": conf, "counts": counts, "n": n, "mixed": mixed}


# ---------------------------------------------------------------- tên trường
def field_name_shp(name: str, used: set, src: str = "unicode") -> str:
    """Tên trường cho Shapefile: ≤ 10 ký tự ASCII không dấu, không trùng."""
    u = to_unicode_from(name, src) if src not in ("unicode", "") else name
    s = re.sub(r"[^A-Za-z0-9_]", "_", strip_marks(u)).strip("_") or "TRUONG"
    if s[0].isdigit():
        s = "F" + s
    base = s[:10]
    cand, k = base, 1
    while cand.upper() in {x.upper() for x in used}:
        suf = str(k)
        cand = base[:10 - len(suf)] + suf
        k += 1
    used.add(cand)
    return cand
