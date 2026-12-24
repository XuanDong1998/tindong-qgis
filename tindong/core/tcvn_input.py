"""Chữ Unicode gõ vào cột TCVN3 → chuỗi TCVN3 để ghi — phần tính toán, không cần QGIS.

Rà mã thấy các chỗ lọt (xem WORKLOG_4.0.md, mục 4.0.2):
  - chỉ chuyển khi ô tích “TCVN3 → Unicode” của lớp đang bật; tắt thì chữ gõ vào bảng / biểu mẫu ghi thẳng Unicode;
  - chữ chỉ gồm các chữ Việt nằm trong Latin-1 (Lê, Hà, Tô, Bê…) không được nhận là Unicode (gợi ý điền, ghi hàng loạt);
  - ô vốn là Unicode thì giữ Unicode dù cả cột là TCVN3;
  - máy tính trường, thanh cập nhật nhanh, ô chọn có gõ (Unique Values), ô nhiều dòng, dán đối tượng không qua bộ chuyển;
  - gõ ngay khi hộp vừa mở, trước khi ô đại diện kịp gắn: chữ gõ giữ Unicode (và tiêu điểm nhảy khỏi ô).
Lớp bảo vệ cuối (ui/tcvn_input.py): ngay trước khi QGIS lưu lớp, mọi ô chữ mới / đã sửa ở cột TCVN3 được xét bằng `plan`.

Quy tắc của `plan(cũ, mới)`:
  1. Chuỗi plugin vừa tự ghi bằng TCVN3 (ô đại diện, bộ vẽ bảng, gợi ý, ghi hàng loạt, hàm unicode_tcvn3) → để nguyên.
  2. Ô cũ là chữ TCVN3 (không phải Unicode): chỉ KHÚC bạn sửa (giữa phần đầu, phần đuôi trùng giá trị cũ) được xét —
     khúc đó là chữ Unicode thì đổi riêng khúc đó; phần còn lại vẫn là byte TCVN3 cũ.
  3. Cả giá trị: có chữ Việt Unicode ngoài Latin-1 (ă, đ, ơ, ư, ạ, ễ…) → đổi; đồng thời có ký tự méo TCVN3 mạnh → lẫn
     hai bảng mã: chỉ đổi các chữ ngoài Latin-1 (chắc chắn Unicode), phần méo giữ nguyên, báo để bạn xem lại; chỉ có ký
     tự méo → đã là TCVN3; chỉ có chữ Việt Latin-1 (Lê, Hà…) → đổi, trừ khi đúng một giá trị đang có trong cột (chọn từ
     danh sách, dán từ dòng khác — đã là TCVN3).
  4. Ký tự bảng mã của lớp không ghi được (chữ Hán, ₫…): đổi phần chữ Việt, ký tự đó giữ nguyên (tệp cp1252 sẽ nhận dấu
     ?) và báo. “ñ” vừa là chữ ngoại vừa là mã TCVN3 của “ủ”: chuỗi có “ñ” và chữ Việt Unicode xếp vào loại lẫn mã.
  Không có lớp bảo vệ, chữ Việt Unicode ngoài Latin-1 (ă, đ, ơ, ư, ạ…) lưu vào tệp cp1252 (shapefile, TAB
  WindowsLatin1) thành dấu “?” ngay khi lưu.
"""
from __future__ import annotations

import unicodedata
from collections import OrderedDict

from . import vnenc as V
from .log import note as _log_note

DOI, LAN, KHONG = "doi", "lan", "khong"      # đổi sang TCVN3 · lẫn hai bảng mã · có ký tự TCVN3 không có
REG_MAX = 4000
CONVERT_TEXT = "Forest and Parcel Toolkit: chuyển mã chữ"    # name of the undo command of “Chuyển mã chữ”, in place
_REG: dict = {}      # khóa (id lớp; "" = chung) → các chuỗi TCVN3 plugin vừa ghi


def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def note(key, raw) -> None:
    """Ghi nhận chuỗi TCVN3 do plugin vừa đổi và ghi (để lớp bảo vệ không đổi lần nữa)."""
    if not isinstance(raw, str) or not raw or raw.isascii():
        return
    d = _REG.setdefault(str(key or ""), OrderedDict())
    d.pop(raw, None)
    d[raw] = True
    while len(d) > REG_MAX:
        d.popitem(last=False)


def known(key, raw) -> bool:
    if not isinstance(raw, str):
        return False
    for k in {str(key or ""), ""}:
        d = _REG.get(k)
        if d is not None and raw in d:
            return True
    return False


def forget(key=None) -> None:
    if key is None:
        _REG.clear()
    else:
        _REG.pop(str(key), None)


# layer id → [(undo position, columns the guard leaves alone, columns now TCVN3, {(fid, text written)}, columns moved off TCVN3)]
_CONV: dict = {}


def note_converted(key, pos: int, off: set, to_tcvn: set, texts: set, moved: set) -> None:
    """“Chuyển mã chữ” changed whole columns in place, not saved yet: until the save the stored data still looks as it did
    before. pos: index of the undo stack just after the command."""
    rows = [r for r in _CONV.get(str(key), []) if r[0] < pos]       # commands from pos on were undone and replaced
    _CONV[str(key)] = rows + [(pos, frozenset(off), frozenset(to_tcvn), frozenset(texts), frozenset(moved))]


def converted(key, in_effect) -> tuple[set, set]:
    """(columns the before-save guard leaves alone, {(fid, text the conversion wrote)}); in_effect(pos) → False when the
    command at that undo position has been undone."""
    off, texts = set(), set()
    for pos, gone, to_tcvn, wrote, _moved in _CONV.get(str(key), []):
        if in_effect(pos):
            off = (off | gone) - to_tcvn
            texts |= wrote
    return off, texts


def moved_columns(key, in_effect) -> tuple[set, set]:
    """(columns that no longer hold TCVN3, columns that hold it now), for the display: also in a file that cannot store
    Unicode."""
    off, to = set(), set()
    for pos, _gone, to_tcvn, _wrote, moved in _CONV.get(str(key), []):
        if in_effect(pos):
            off, to = (off | moved) - to_tcvn, (to | to_tcvn) - moved
    return off, to


def forget_converted(key) -> None:
    _CONV.pop(str(key), None)


def latin1_vn(s: str) -> bool:
    """Có chữ Việt nằm trong Latin-1 (à á â ã è é ê ì í ò ó ô õ ù ú ý)."""
    return any(ch in V._VN_LATIN1 for ch in s)


def typed_unicode(s: str) -> bool:
    """Chuỗi là chữ Việt Unicode (bạn gõ bằng bộ gõ Unicode), không phải chữ TCVN3 méo."""
    if not isinstance(s, str) or not s or s.isascii():
        return False
    if V.has_unicode_vn(s):
        return True
    return not V.has_tcvn3_mark(s) and latin1_vn(s)


def uni_only_to_tcvn3(s: str) -> str:
    """Chỉ đổi các chữ Việt nằm NGOÀI Latin-1 (chắc chắn là Unicode: ă đ ơ ư ạ ễ…); ký tự khác giữ nguyên — dùng cho
    chuỗi lẫn hai bảng mã: phần méo TCVN3 giữ đúng byte, chữ Unicode chắc chắn không bị QGIS ghi thành dấu ?."""
    return "".join(V.ENCODE.get(ch, ch) if ch in V._UNI_ONLY else ch for ch in _nfc(s))


def common_ends(a: str, b: str) -> tuple[int, int]:
    """(độ dài phần đầu trùng, độ dài phần đuôi trùng) của hai chuỗi, hai phần không chồng nhau."""
    n = min(len(a), len(b))
    p = 0
    while p < n and a[p] == b[p]:
        p += 1
    s = 0
    while s < n - p and a[len(a) - 1 - s] == b[len(b) - 1 - s]:
        s += 1
    return p, s


def plan(old, new, codec: str | None = None, existing=None, key="") -> tuple[str | None, str]:
    """Giá trị bạn vừa nhập vào cột TCVN3 → (chuỗi ghi thay, loại). Chuỗi None: để nguyên.
    loại: "" (không cần đổi), DOI (đã đổi sang TCVN3), LAN (lẫn hai bảng mã — để nguyên, báo), KHONG (ký tự TCVN3
    không có — để nguyên, báo). existing(v) → True nếu v đang có nguyên văn trong cột (đã lưu)."""
    if not isinstance(new, str) or not new or new.isascii():
        return None, ""
    if known(key, new):
        return None, ""
    n = _nfc(new)
    if n != new and known(key, n):
        return None, ""
    if existing is not None and not V.has_unicode_vn(n):
        try:
            if existing(new) or (n != new and existing(n)):
                return None, ""        # đúng một giá trị đang có trong cột (chọn từ danh sách, dán từ dòng khác)
        except Exception as _td_e:  # noqa: BLE001 — không tra được thì xét tiếp như chữ gõ mới
            _log_note("core.tcvn_input:plan/existing", _td_e)
    o = _nfc(old) if isinstance(old, str) else ""
    if o and o != n and not o.isascii() and not V.has_unicode_vn(o):
        # ô cũ là chữ TCVN3: chỉ khúc bạn sửa là chữ mới
        p, s = common_ends(o, n)
        mid = n[p:len(n) - s]
        if not mid or mid.isascii() or not typed_unicode(mid):
            return None, ""            # xóa bớt, gõ chữ không dấu, dán chữ TCVN3: phần còn lại vẫn là TCVN3 cũ
        kind = DOI
        if V.has_unicode_vn(mid) and V.has_tcvn3_mark(mid):
            raw, kind = uni_only_to_tcvn3(mid), LAN
        else:
            raw, _why = V.encode_checked(mid, codec)
            if raw is None:
                raw, kind = V.to_tcvn3(mid), KHONG
        out = n[:p] + raw + n[len(n) - s:]
        return (out if out != new else None), (kind if (out != new or kind != DOI) else "")
    if V.has_unicode_vn(n):
        if V.has_tcvn3_mark(n):
            out = uni_only_to_tcvn3(n)
            return (out if out != new else None), LAN
    elif V.has_tcvn3_mark(n) or not latin1_vn(n):
        return None, ""                # đã là TCVN3, hoặc chỉ có ký hiệu (°, ², –…) chứ không có chữ Việt
    raw, _why = V.encode_checked(n, codec)
    if raw is None:
        out = V.to_tcvn3(n)            # đổi phần chữ Việt; ký tự bảng mã không có giữ nguyên (QGIS sẽ ghi dấu ?)
        return (out if out != new else None), KHONG
    return (raw, DOI) if raw != new else (None, "")


def encode_for_column(text, codec: str | None = None, key="") -> tuple[str | None, str]:
    """Chữ Unicode bạn gõ (ô đại diện, ô sửa trên bảng) → chuỗi TCVN3 để ghi, ghi nhận để lớp bảo vệ không đổi lại."""
    raw, why = V.encode_checked(_nfc(text), codec)
    if raw is not None:
        note(key, raw)
    return raw, why
