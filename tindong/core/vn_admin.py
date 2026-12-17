"""Tìm xã / tỉnh (sau sắp xếp 2025) trong LỚP RANH GIỚI bạn nạp vào QGIS: nhận trường tên, so khớp không dấu,
đọc được cả chữ TCVN3. Plugin không kèm dữ liệu ranh giới. Không phụ thuộc QGIS."""
from __future__ import annotations

import re
import unicodedata

from . import vnenc
from .log import note as _log_note


def fold(s) -> str:
    """Khóa so khớp không dấu, không phân biệt hoa/thường: 'Đức' → 'duc'."""
    s = "" if s is None else str(s)
    s = s.replace("đ", "d").replace("Đ", "D")
    n = unicodedata.normalize("NFD", s)
    return "".join(ch for ch in n if not unicodedata.combining(ch)).casefold()


COMMUNE_KEYS = ("tenxa", "tenphuongxa", "tenxaphuong", "xaphuong", "phuongxa", "tendvhc", "tenxa_moi", "xa", "commune",
                "ward", "name3", "name_3", "tenxp")
PROVINCE_KEYS = ("tentinh", "tinhthanh", "tentinhthanh", "tinh", "province", "name1", "name_1", "thanhpho")
GENERIC_KEYS = ("ten", "name", "tendonvi", "donvi")


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", fold(name or ""))


def name_fields(fields: list[str], level: str = "xa") -> list[str]:
    """Trường có thể chứa tên xã (level='xa') hoặc tỉnh ('tinh'), khả năng cao trước."""
    keys = COMMUNE_KEYS if level == "xa" else PROVINCE_KEYS
    scored = []
    for i, f in enumerate(fields):
        k = _key(f)
        score = None
        for rank, want in enumerate(keys):
            w = re.sub(r"[^a-z0-9]", "", want)
            if k == w:
                score = (0, rank)
                break
            if w in k and score is None:
                score = (1, rank)
        if score is None:
            for rank, want in enumerate(GENERIC_KEYS):
                if k == want or k.startswith(want):
                    score = (2, rank)
                    break
        if score is not None:
            scored.append((score, i, f))
    return [f for _, _, f in sorted(scored)]


def display(value) -> str:
    """Chữ hiển thị: đổi TCVN3 sang Unicode khi nhận ra."""
    s = "" if value is None else str(value)
    try:
        if vnenc.looks_tcvn3(s):
            return vnenc.to_unicode(s)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.vn_admin:display", _td_e)
    return s


_PREFIX = re.compile(r"^(xa|phuong|dac khu|thi tran|tinh|thanh pho|tp\.?)\s+")


def _bare(s: str) -> str:
    return _PREFIX.sub("", fold(s).strip())


def match(query: str, rows: list, limit: int = 50) -> list:
    """rows: [(khóa, giá trị)]. Trả [(khóa, chữ hiển thị)] khớp `query` (không dấu, bỏ tiền tố Xã/Phường/Tỉnh…)."""
    q = _bare(query or "")
    if not q:
        return []
    hits = []
    for key, value in rows:
        d = display(value)
        b = _bare(d)
        f = fold(d)
        if not b:
            continue
        if b == q:
            rank = 0
        elif b.startswith(q):
            rank = 1
        elif q in b or q in f:
            rank = 2
        else:
            continue
        hits.append((rank, len(d), d, key))
    hits.sort(key=lambda h: (h[0], h[1], h[2]))
    return [(key, d) for _, _, d, key in hits[:limit]]
