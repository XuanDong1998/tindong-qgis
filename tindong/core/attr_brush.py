"""Chổi thuộc tính và gán nhanh — lõi thuần Python: lập danh sách ô sẽ đổi, không đụng lớp.

plan_copy: chép giá trị các trường đã tích từ một lô nguồn sang các lô đích (giá trị gốc của nguồn được chép nguyên —
cột TCVN3 giữ đúng mã). plan_assign: gán cùng một giá trị cho một hoặc nhiều trường của các lô đích. Cả hai chỉ trả các ô
THẬT SỰ đổi (ô đã bằng giá trị mới thì bỏ qua) nên con số “sẽ đổi N lô, M ô” là con số thật."""
from __future__ import annotations

SKIP_ROLES = ("lo", "area", "x", "y", "lon", "lat")
SKIP_NAMES = ("cnbd", "stt", "sttmoi", "chuvi", "kd", "vd", "fid", "id", "objectid", "ogcfid")


def norm_name(n: str) -> str:
    return "".join(c for c in str(n).lower() if c.isalnum())


def default_names(names: list, roles: dict | None = None, locked: set | None = None) -> list:
    """Trường tích sẵn khi chép: mọi trường trừ mã lô, diện tích, tọa độ, số thứ tự và trường khóa / ảo / chỉ đọc."""
    role_of = {v: k for k, v in (roles or {}).items()}
    out = []
    for n in names:
        if locked and n in locked:
            continue
        if role_of.get(n) in SKIP_ROLES or norm_name(n) in SKIP_NAMES:
            continue
        out.append(n)
    return out


def _same(a, b, same=None) -> bool:
    if same is not None:
        return bool(same(a, b))
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return a == b


def plan_copy(source: dict, targets, names: list, same=None, skip_fid=None) -> dict:
    """source {tên: giá trị}; targets [(fid, {tên: giá trị})]; same(tên)(cũ, mới) tùy chọn. → {fid: {tên: giá trị mới}}"""
    out = {}
    for fid, vals in targets:
        if skip_fid is not None and fid == skip_fid:
            continue
        m = {}
        for n in names:
            if n not in source:
                continue
            if not _same(vals.get(n), source[n], same(n) if same is not None else None):
                m[n] = source[n]
        if m:
            out[fid] = m
    return out


def plan_assign(targets, pairs: dict, same=None) -> dict:
    """pairs {tên: giá trị đã đổi đúng kiểu trường}. → {fid: {tên: giá trị}} cho các ô khác giá trị mới."""
    out = {}
    for fid, vals in targets:
        m = {n: v for n, v in pairs.items() if not _same(vals.get(n), v, same(n) if same is not None else None)}
        if m:
            out[fid] = m
    return out


def count(changes: dict) -> tuple:
    return len(changes), sum(len(v) for v in changes.values())
