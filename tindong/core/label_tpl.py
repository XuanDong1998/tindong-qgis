"""Mẫu nhãn của bạn: lưu cách gắn nhãn hay dùng (loại bản đồ, mẫu dòng, trường cho từng dòng, biểu thức tự
sửa, cỡ chữ, màu chữ, viền chữ, chữ đậm, tỷ lệ hiện) thành mẫu có tên; lần sau chọn mẫu là lớp đang chọn có nhãn đó.

Khớp trường khi áp cho lớp khác (không phụ thuộc QGIS, kiểm thử được):
1. Đúng tên trường;
2. Tên giống khi bỏ hoa / thường, dấu tiếng Việt, khoảng trắng, gạch dưới, gạch ngang (MA_LO ≡ MaLo ≡ "Mã lô");
3. Không có: để plugin tự nhận trường theo NGHĨA của dòng (mã lô, loài cây, năm trồng… — như Nhãn nhanh) và báo rõ.
Biểu thức tự sửa chỉ dùng khi mọi trường trong đó khớp được theo (1) hoặc (2); không thì dựng lại theo mẫu dòng và báo.
"""
from __future__ import annotations

import re
import time
import unicodedata
import uuid

KEY = "lbl_tpl"
LIMIT = 60
FIELDS_KEEP = ("name", "id", "type", "preset", "area_from", "owner", "size", "auto_scale", "scales", "overrides",
               "expr", "color", "buffer", "bold", "made")


def norm(name: str) -> str:
    """Khóa so tên trường: bỏ dấu, hoa / thường, ký tự không phải chữ số."""
    s = unicodedata.normalize("NFD", str(name or "")).replace("đ", "d").replace("Đ", "D")
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^0-9a-z]", "", s.lower())


def match_field(want: str, names: list) -> tuple[str | None, str]:
    """(trường của lớp, cách khớp 'tên' | 'tên gần' | '') cho trường `want` của mẫu."""
    if not want:
        return None, ""
    if want in names:
        return want, "tên"
    k = norm(want)
    if k:
        hits = [n for n in names if norm(n) == k]
        if len(hits) == 1:
            return hits[0], "tên gần"
    return None, ""


def map_overrides(overrides: dict, names: list, role_names: dict | None = None) -> tuple[dict, list]:
    """Trường bạn chọn cho từng dòng (vai trò → trường) đổi sang trường của lớp mới. Trả (vai trò → trường | None để
    tự nhận, các dòng báo). '' (không dùng) giữ nguyên."""
    role_names = role_names or {}
    out, notes = {}, []
    for role, want in (overrides or {}).items():
        if want is None:
            continue
        if want == "":
            out[role] = ""
            continue
        got, how = match_field(want, names)
        label = role_names.get(role, role)
        if got is None:
            notes.append(f"{label}: lớp không có trường “{want}” → plugin tự nhận theo nghĩa dòng")
            continue
        if how == "tên gần":
            notes.append(f"{label}: “{want}” → “{got}”")
        out[role] = got
    return out, notes


_FIELD_REF = re.compile(r'"((?:[^"]|"")+)"')


def expr_fields(expr: str) -> list:
    """Tên trường viết trong ngoặc kép của biểu thức QGIS ("MA_LO")."""
    out = []
    for m in _FIELD_REF.finditer(expr or ""):
        n = m.group(1).replace('""', '"')
        if n not in out:
            out.append(n)
    return out


def map_expr(expr: str, names: list) -> tuple[str | None, list]:
    """Đổi tên trường trong biểu thức tự sửa sang trường của lớp mới. (biểu thức mới | None khi còn trường không khớp,
    các trường không khớp)."""
    missing, mapping = [], {}
    for n in expr_fields(expr):
        got, _how = match_field(n, names)
        if got is None:
            missing.append(n)
        elif got != n:
            mapping[n] = got
    if missing:
        return None, missing

    def sub(m):
        n = m.group(1).replace('""', '"')
        return '"' + mapping.get(n, n).replace('"', '""') + '"'

    return _FIELD_REF.sub(sub, expr), []


def clean(tpl: dict) -> dict:
    """Mẫu hợp lệ (bỏ khóa lạ, ép kiểu)."""
    t = {k: tpl[k] for k in FIELDS_KEEP if k in tpl}
    t["name"] = str(t.get("name") or "Mẫu nhãn").strip()[:80] or "Mẫu nhãn"
    t["id"] = str(t.get("id") or new_id())
    t["type"] = str(t.get("type") or "khac")
    t["preset"] = str(t.get("preset") or "")
    t["size"] = max(4.0, min(30.0, float(t.get("size") or 8.0)))
    t["owner"] = bool(t.get("owner"))
    t["auto_scale"] = bool(t.get("auto_scale", True))
    sc = list(t.get("scales") or [0, 0, 0])[:3]
    t["scales"] = [int(x or 0) for x in sc + [0] * (3 - len(sc))]
    t["overrides"] = {str(k): (None if v is None else str(v)) for k, v in dict(t.get("overrides") or {}).items()}
    t["expr"] = str(t.get("expr") or "")
    t["color"] = str(t.get("color") or "")
    t["buffer"] = bool(t.get("buffer", True))
    t["bold"] = bool(t.get("bold"))
    t["made"] = str(t.get("made") or time.strftime("%Y-%m-%d"))
    return t


def new_id() -> str:
    """Mã mẫu duy nhất (ngẫu nhiên — hai mẫu lưu cùng một mili giây không trùng mã)."""
    return "t" + uuid.uuid4().hex[:12]


def from_cfg(cfg: dict, name: str, built_full: str = "") -> dict:
    """Mẫu từ cấu hình nhãn (hộp Nhãn thông minh / nhãn đang gắn). Biểu thức chỉ giữ khi bạn đã sửa tay (khác bản dựng
    sẵn `built_full`)."""
    full = str(cfg.get("full") or "")
    return clean({"name": name, "type": cfg.get("type"), "preset": cfg.get("preset"),
                  "area_from": cfg.get("area_from") or "auto", "owner": cfg.get("owner"), "size": cfg.get("size"),
                  "auto_scale": cfg.get("auto_scale", True),
                  "scales": [cfg.get("full_until", 0), cfg.get("code_until", 0), cfg.get("far_until", 0)],
                  "overrides": cfg.get("overrides") or {},
                  "expr": full if (built_full and full and full.strip() != built_full.strip()) else "",
                  "color": cfg.get("color") or "", "buffer": cfg.get("buffer", True), "bold": cfg.get("bold")})


def default_name(tpl: dict, type_names: dict, preset_names: dict) -> str:
    t = type_names.get(tpl.get("type"), tpl.get("type") or "")
    p = preset_names.get(tpl.get("preset"), "")
    size = f"{float(tpl.get('size') or 8):g}".replace(".", ",") + " pt"
    return " · ".join(x for x in (t, p, size) if x)


def describe(tpl: dict, type_names: dict | None = None, preset_names: dict | None = None,
             role_names: dict | None = None) -> str:
    """Một dòng mô tả mẫu (chú thích menu, danh sách quản lý)."""
    type_names, preset_names, role_names = type_names or {}, preset_names or {}, role_names or {}
    bits = [type_names.get(tpl.get("type"), tpl.get("type") or ""),
            preset_names.get(tpl.get("preset"), tpl.get("preset") or "")]
    ov = [f"{role_names.get(r, r)} = {v or 'không dùng'}" for r, v in (tpl.get("overrides") or {}).items()
          if v is not None]
    if ov:
        bits.append("trường: " + ", ".join(ov))
    if tpl.get("expr"):
        bits.append("biểu thức tự sửa")
    look = [f"{float(tpl.get('size') or 8):g} pt".replace(".", ",")]
    look.append(f"màu {tpl['color']}" if tpl.get("color") else "màu theo nền")
    if not tpl.get("buffer", True):
        look.append("không viền chữ")
    if tpl.get("bold"):
        look.append("chữ đậm")
    bits.append(", ".join(look))
    return " · ".join(b for b in bits if b)


# ---------------------------------------------------------------- danh sách mẫu (lưu trong Cài đặt QGIS)
def load(get) -> list:
    """get(KEY, mặc định) → danh sách mẫu hợp lệ."""
    raw = get(KEY, [])
    out = []
    for t in raw if isinstance(raw, list) else []:
        if isinstance(t, dict):
            try:
                out.append(clean(t))
            except (TypeError, ValueError):
                continue
    return out[:LIMIT]


def save(put, items: list) -> None:
    put(KEY, [clean(t) for t in items][:LIMIT])


def upsert(items: list, tpl: dict) -> list:
    """Thêm mẫu; trùng tên (không phân biệt hoa / thường) thì thay mẫu cũ, giữ vị trí."""
    tpl = clean(tpl)
    out, done = [], False
    for t in items:
        if not done and t.get("name", "").strip().lower() == tpl["name"].strip().lower():
            tpl["id"] = t.get("id") or tpl["id"]
            out.append(tpl)
            done = True
        else:
            out.append(t)
    if not done:
        out.append(tpl)
    return out[:LIMIT]


def find(items: list, tid: str) -> dict | None:
    return next((t for t in items if t.get("id") == tid), None)


def rename(items: list, tid: str, name: str) -> list:
    name = str(name or "").strip()[:80]
    if not name:
        return items
    return [dict(t, name=name) if t.get("id") == tid else t for t in items]


def remove(items: list, tid: str) -> list:
    return [t for t in items if t.get("id") != tid]


def move(items: list, tid: str, step: int) -> list:
    idx = next((i for i, t in enumerate(items) if t.get("id") == tid), None)
    if idx is None:
        return items
    j = max(0, min(len(items) - 1, idx + step))
    out = list(items)
    out.insert(j, out.pop(idx))
    return out
