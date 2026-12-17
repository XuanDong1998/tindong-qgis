"""Bảng tổng hợp: gom lô theo tối đa 3 cột, cộng diện tích và các cột số, đếm lô, % diện tích; dòng cộng theo
cột đầu và tổng cộng. Thuần Python."""
from __future__ import annotations

import math
import unicodedata

EMPTY = "(trống)"


def sort_key(v):
    """Số theo số, chữ theo chữ (bỏ dấu để xếp gần cách người Việt đọc, giữ thứ tự ổn định), trống cuối."""
    if v is None or v == EMPTY:
        return (2, 0, "")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return (0, float(v), "")
    s = str(v)
    base = unicodedata.normalize("NFD", s.replace("đ", "d").replace("Đ", "D"))
    base = "".join(c for c in base if unicodedata.category(c) != "Mn").casefold()
    return (1, 0, base + "\x00" + s)


def pivot(records, n_keys: int, n_vals: int) -> list:
    """records: [(khóa: tuple, diện tích, [giá trị số…])]. Trả các dòng {'kind': 'row'|'sub'|'total', 'keys', 'n',
    'area', 'vals', 'pct'} theo thứ tự in."""
    groups: dict = {}
    total_area, total_n = 0.0, 0
    total_vals = [0.0] * n_vals
    for keys, area, vals in records:
        keys = tuple(EMPTY if (k is None or k == "") else k for k in keys)[:n_keys]
        g = groups.get(keys)
        if g is None:
            g = groups[keys] = [0, 0.0, [0.0] * n_vals]
        g[0] += 1
        a = float(area) if (area is not None and not (isinstance(area, float) and math.isnan(area))) else 0.0
        g[1] += a
        total_area += a
        total_n += 1
        for i in range(n_vals):
            v = vals[i] if i < len(vals) else None
            if v is not None and not (isinstance(v, float) and math.isnan(v)):
                g[2][i] += float(v)
                total_vals[i] += float(v)

    def pct(a):
        return a / total_area if total_area > 0 else None

    out = []
    keys_sorted = sorted(groups, key=lambda k: tuple(sort_key(x) for x in k))
    if n_keys >= 2:
        cur, sub = None, None
        for k in keys_sorted:
            if cur is not None and k[0] != cur:
                out.append({"kind": "sub", "keys": (cur,), "n": sub[0], "area": sub[1], "vals": sub[2],
                            "pct": pct(sub[1])})
            if k[0] != cur:
                cur, sub = k[0], [0, 0.0, [0.0] * n_vals]
            g = groups[k]
            sub[0] += g[0]
            sub[1] += g[1]
            sub[2] = [a + b for a, b in zip(sub[2], g[2])]
            out.append({"kind": "row", "keys": k, "n": g[0], "area": g[1], "vals": list(g[2]), "pct": pct(g[1])})
        if cur is not None:
            out.append({"kind": "sub", "keys": (cur,), "n": sub[0], "area": sub[1], "vals": sub[2], "pct": pct(sub[1])})
    else:
        for k in keys_sorted:
            g = groups[k]
            out.append({"kind": "row", "keys": k, "n": g[0], "area": g[1], "vals": list(g[2]), "pct": pct(g[1])})
    out.append({"kind": "total", "keys": (), "n": total_n, "area": total_area, "vals": total_vals,
                "pct": 1.0 if total_area > 0 else None})
    return out
