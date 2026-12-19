"""Nhãn thông minh: dựng biểu thức nhãn theo loại lớp, vai trò trường và DỮ LIỆU THẬT.

sửa lỗi “nhãn không hiện” trên lớp có trường lô / loài cây trống:
- Chọn trường theo tên VÀ tỷ lệ ô có giá trị (fill_rates): trường trống quá nửa bị bỏ, tự thay bằng trường kế tiếp
  (LO trống → Ten_Lo → STT / STT_cu…; Loai_Cay trống → tháng/năm trồng “T6/2025”).
- Lô thiếu mã thì dòng đó trống, không in chữ rác; cả lớp không có trường mã thì dùng số thứ tự đối tượng.
- Ngưỡng tỷ lệ tự tính theo cỡ lô trung vị (auto_scales): gần → đủ dòng; giữa → chỉ mã; xa tới 1:50.000 → chỉ mã ở
  lô đủ chỗ (QGIS “chỉ vẽ khi lọt trong lô”).
- Số kiểu Việt Nam: format_number(x, 2, 'vi') → 1.234,57. Chữ TCVN3 bọc tcvn3_unicode(). Không bao giờ đưa CCCD /
  SĐT vào nhãn; in chủ rừng chỉ khi bạn chọn.
Phần dựng biểu thức không phụ thuộc QGIS; apply(), layer_fill(), median_area_ha(), placed_count() dùng QGIS.
"""
from __future__ import annotations

import math
from .log import note as _log_note

PRESETS = {
    "lo_rung": [("ma", "Mã lô"), ("ma_dt", "Mã lô + diện tích (ha)"),
                ("day_du", "Đầy đủ: TK–K–lô / loài, năm trồng / diện tích"),
                ("phan_so", "Kiểu phân số: lô / loài – năm trồng / diện tích")],
    "thua_dat": [("to_thua", "Tờ / thửa"), ("to_thua_dt", "Tờ / thửa + diện tích"),
                 ("thua_md", "Thửa + mục đích sử dụng / loại đất")],
    "hanh_chinh": [("ten", "Tên đơn vị hành chính")],
    "otc": [("ma", "Số hiệu ô"), ("ma_dh", "Số hiệu + D1.3, Hvn")],
    "td_ketqua": [("tt", "Tên lô + trạng thái"), ("kt", "Tên lô + tháng khai thác, % tiến độ")],
    "trich_luc": [("stt", "STT vùng / số hiệu điểm")],
    "giao_thong": [("ten", "Tên đường")],
    "thuy_he": [("ten", "Tên sông suối")],
    "diem": [("ten", "Tên / mã điểm")],
    "khac": [("ten", "Trường tên / mã đầu tiên")],
}
DEFAULT_PRESET = {"lo_rung": "phan_so", "thua_dat": "to_thua", "hanh_chinh": "ten", "otc": "ma", "td_ketqua": "tt",
                  "trich_luc": "stt", "giao_thong": "ten", "thuy_he": "ten", "diem": "ten", "khac": "ten"}
FULL_UNTIL, CODE_UNTIL, FAR_UNTIL = 10000, 25000, 50000
FAR_MIN_MM = 1.5   # tầm xa: chỉ ghi mã ở lô to từ 1,5 × 1,5 mm trên màn hình trở lên
MIN_FILL = 0.5
CODE_ROLES = ("lo", "lot_name")          # mã lô theo tên trường
SEQ_ROLE = "seq"                         # STT, STT_cu, STT_moi, Số hiệu…
NICE = (1000, 1500, 2000, 2500, 3000, 4000, 5000, 7500, 10000, 15000, 20000, 25000, 30000, 40000, 50000)
ROLE_NAMES = {"code": "Mã lô / số hiệu", "species": "Loài cây", "year": "Năm trồng", "month": "Tháng trồng",
              "area": "Diện tích", "tk": "Tiểu khu", "k": "Khoảnh", "sheet": "Tờ bản đồ", "parcel": "Số thửa",
              "landuse": "Mục đích / loại đất", "plot": "Số hiệu ô", "d13": "D1.3", "hvn": "Hvn", "name": "Tên"}
ROLES_FOR = {"lo_rung": ("code", "species", "year", "month", "area", "tk", "k"),
             "thua_dat": ("sheet", "parcel", "area", "landuse"),
             "otc": ("plot", "d13", "hvn"),
             "hanh_chinh": ("name",), "giao_thong": ("name",), "thuy_he": ("name",), "diem": ("name",),
             "khac": ("name",)}


# ---------------------------------------------------------------- tỷ lệ ô có dữ liệu
def is_filled(v) -> bool:
    """Ô có giá trị dùng được cho nhãn (không NULL, không rỗng, không 0)."""
    if v is None:
        return False
    try:  # QVariant NULL của QGIS
        if hasattr(v, "isNull") and v.isNull():
            return False
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.labels:is_filled", _td_e)
    if isinstance(v, bool):
        return True
    if isinstance(v, (int, float)):
        return v == v and v != 0
    s = str(v).strip()
    return s not in ("", "0", "0.0", "NULL", "None", "nan")


def fill_from_rows(names: list, rows) -> dict:
    """{tên trường: tỷ lệ 0–1 ô có giá trị} từ các dòng (dict hoặc list cùng thứ tự names)."""
    cnt = {n: 0 for n in names}
    total = 0
    for row in rows:
        total += 1
        if isinstance(row, dict):
            for n in names:
                if is_filled(row.get(n)):
                    cnt[n] += 1
        else:
            for n, v in zip(names, row):
                if is_filled(v):
                    cnt[n] += 1
    return {n: (cnt[n] / total if total else 0.0) for n in names}


def smart_roles(field_names: list, fill: dict | None = None, min_fill: float = MIN_FILL) -> tuple[dict, dict]:
    """(vai trò → trường, ghi chú) chọn theo tên + tỷ lệ có dữ liệu.

    Vai trò '_code' = chuỗi trường mã theo thứ tự thay thế cho từng lô. Ghi chú:
    {'skipped': [(vai trò, trường, tỷ lệ)], 'code_from': 'lo' | 'lot_name' | 'seq' | ''}.
    fill = None (chưa đo) → như 1.14: chỉ theo tên."""
    from .fingerprint import role_candidates, roles

    cands = role_candidates(field_names)
    base = roles(field_names)
    out: dict = {}
    skipped: list = []

    def rate(n):
        return 1.0 if fill is None else float(fill.get(n, 0.0))

    for role, names in cands.items():
        if role in CODE_ROLES or role == SEQ_ROLE:
            continue
        # giữ ưu tiên của 1.14 (mỗi trường một vai trò) nếu trường đó đủ dữ liệu
        pref = base.get(role)
        order = ([pref] if pref else []) + [n for n in names if n != pref]
        good = [n for n in order if rate(n) >= min_fill]
        if good:
            out[role] = good[0]
        for n in order:
            if rate(n) < min_fill and fill is not None:
                skipped.append((role, n, rate(n)))
    # mã lô: LO → Ten_Lo → STT…; chuỗi thay thế từng lô
    chain: list = []
    code_from = ""
    for role in CODE_ROLES:
        for n in cands.get(role, []):
            if rate(n) >= min_fill and not chain:
                chain.append(n)
                code_from = role
            elif fill is not None and rate(n) < min_fill:
                skipped.append((role, n, rate(n)))
    if not chain:
        seqs = [n for n in cands.get(SEQ_ROLE, []) if rate(n) >= min_fill]
        if seqs:
            # nhiều trường STT đủ dữ liệu: lấy trường đầy nhất (hòa thì theo thứ tự ưu tiên tên)
            best = max(seqs, key=lambda n: (rate(n), -seqs.index(n)))
            chain.append(best)
            code_from = SEQ_ROLE
        for n in cands.get(SEQ_ROLE, []):
            if fill is not None and rate(n) < min_fill:
                skipped.append((SEQ_ROLE, n, rate(n)))
    if chain:
        # lô nào trống trường chính thì lấy trường mã khác còn dữ liệu (1.14: LO trống → Ten_Lo)
        for role in CODE_ROLES:
            for n in cands.get(role, []):
                if n not in chain and rate(n) > 0:
                    chain.append(n)
        out["_code"] = chain
        if code_from in CODE_ROLES:
            out[code_from] = chain[0]
    # năm / tháng trồng không phải vai trò mã
    if "year" not in out and fill is None and base.get("year"):
        out["year"] = base["year"]
    return out, {"skipped": skipped, "code_from": code_from}


# ---------------------------------------------------------------- biểu thức
def q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def text(name: str, tcvn: set) -> str:
    """Biểu thức chữ của một trường: TCVN3 → tcvn3_unicode(), bỏ khoảng trắng thừa."""
    e = f"tcvn3_unicode({q(name)})" if name in tcvn else q(name)
    return f"trim(to_string({e}))"


def nz(expr: str) -> str:
    """'' khi NULL / chuỗi rỗng / 0."""
    return f"coalesce(nullif(nullif({expr}, ''), '0'), '')"


def int_text(name: str, tcvn: set) -> str:
    """Số nguyên dạng chữ (2025.0 → '2025'); chữ không phải số giữ nguyên ('2019-2020')."""
    return nz(f"to_string(try(to_int(to_real({q(name)})), {text(name, tcvn)}))")


def month_text(name: str) -> str:
    """'T6' khi tháng 1–12, không thì ''."""
    m = f"try(to_int(to_real({q(name)})), 0)"
    return f"if({m} >= 1 and {m} <= 12, 'T' || to_string({m}), '')"


def year_part(r: dict, tcvn: set) -> str:
    """'T6/2025' (có tháng hợp lệ) / '2025' / ''."""
    y = r.get("year")
    if not y:
        return ""
    ye = int_text(y, tcvn)
    m = r.get("month")
    if not m:
        return ye
    me = month_text(m)
    return f"if({ye} <> '', if({me} <> '', {me} || '/' || {ye}, {ye}), '')"


def area_expr(roles: dict, area_from: str = "auto", geom_m2: str = "$area") -> str:
    """Biểu thức số ha. area_from: 'field' (trường diện tích), 'geom' (tính từ hình), 'auto' (trường nếu > 0).
    geom_m2: biểu thức m² theo chính sách diện tích (core/area.expr_m2): area($geometry) hoặc $area."""
    geom = f"({geom_m2} / 10000)"
    f = roles.get("area")
    if area_from == "geom" or not f:
        return geom
    if area_from == "field":
        return f"to_real({q(f)})"
    return f"if(coalesce(try(to_real({q(f)}), 0), 0) > 0, to_real({q(f)}), {geom})"


def num(expr: str, places: int = 2) -> str:
    """Số trên nhãn theo cách viết số của ngôn ngữ giao diện (tiếng Việt: 1.234,57; tiếng Anh: 1,234.57)."""
    from .. import i18n as I18N

    return f"format_number({expr}, {places}, '{I18N.num_locale()}')"


def join(parts: list, sep: str) -> str:
    """Nối các phần khác rỗng bằng sep (bỏ phần rỗng, không để dấu nối thừa)."""
    parts = [p for p in parts if p]
    if not parts:
        return "''"
    if len(parts) == 1:
        return parts[0]
    return "array_to_string(array_filter(array(" + ", ".join(parts) + "), @element <> ''), " + repr_str(sep) + ")"


def repr_str(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "''").replace("\n", "\\n") + "'"


def _code_expr(r: dict, tcvn: set, used: list) -> str:
    chain = list(r.get("_code") or [n for n in (r.get("lo"), r.get("lot_name")) if n])
    if not chain and r.get(SEQ_ROLE):
        chain = [r[SEQ_ROLE]]
    if not chain:
        return ""
    used.extend(chain)
    parts = [int_text(n, tcvn) for n in chain]
    if len(parts) == 1:
        return parts[0]
    return "coalesce(" + ", ".join(f"nullif({p}, '')" for p in parts) + ", '')"


def build(ltype: str, preset: str, roles: dict, tcvn: set | None = None, area_from: str = "auto",
          owner: bool = False, personal: dict | None = None, names: list | None = None,
          geom_m2: str = "$area") -> dict:
    """{'full': biểu thức đủ dòng, 'short': biểu thức chỉ mã, 'fields': [trường dùng], 'note': ghi chú,
    'lines': [(mô tả dòng, [trường])]}."""
    tcvn = set(tcvn or ())
    personal = dict(personal or {})
    r = dict(roles or {})
    used: list = []
    lines: list = []

    def t(role):
        n = r.get(role)
        if not n:
            return ""
        used.append(n)
        return nz(text(n, tcvn))

    note = ""
    lid = ""
    if ltype == "lo_rung":
        code = _code_expr(r, tcvn, used)
        code_fields = list(r.get("_code") or [n for n in (r.get("lo"), r.get("lot_name")) if n])
        if not code:
            if owner and r.get("owner"):
                code = t("owner")
                code_fields = [r["owner"]]
                note = "Không có trường mã lô có dữ liệu: dòng đầu là tên chủ rừng (chỉ dùng nội bộ)"
            else:
                code = "to_string($id)"
                note = "Không có trường mã lô có dữ liệu: nhãn dùng số thứ tự đối tượng"
        tkk = join([(f"'TK' || {t('tk')}" if r.get("tk") else ""), (f"'K' || {t('k')}" if r.get("k") else "")], " ")
        area = num(area_expr(r, area_from, geom_m2)) if (r.get("area") or area_from != "field") else ""
        if r.get("area") and area_from != "geom":
            used.append(r["area"])
        yp = year_part(r, tcvn)
        if r.get("year"):
            used.append(r["year"])
        if r.get("month") and r.get("year"):
            used.append(r["month"])
        spy = join([t("species"), yp], " – ")
        ydesc = ("tháng/năm trồng" if (r.get("month") and r.get("year")) else "năm trồng") if r.get("year") else ""
        sp_desc = " – ".join(x for x in ("loài cây" if r.get("species") else "", ydesc) if x)
        sp_fields = [x for x in (r.get("species"), r.get("month") if r.get("year") else None, r.get("year")) if x]
        area_desc = ("diện tích (ha)", [r["area"]] if r.get("area") and area_from != "geom" else [])
        if preset == "ma":
            full = code
            lines = [("mã lô", code_fields)]
        elif preset == "ma_dt":
            full = join([code, f"{area} || ' ha'"], "\n")
            lines = [("mã lô", code_fields), area_desc]
        elif preset == "day_du":
            full = join([join([tkk, f"'lô ' || {code}"], " "), spy, f"{area} || ' ha'"], "\n")
            lines = [("tiểu khu – khoảnh – lô", [x for x in (r.get("tk"), r.get("k")) if x] + code_fields),
                     (sp_desc, sp_fields), area_desc]
        else:  # phan_so
            full = join([code, spy, area], "\n")
            lines = [("mã lô", code_fields), (sp_desc, sp_fields), area_desc]
        short = code
        lid = code
    elif ltype == "thua_dat":
        to, th = t("sheet"), t("parcel")
        code = join([f"'T' || {to}" if to else "", f"'Th' || {th}" if th else ""], " / ") if (to or th) else \
            "to_string($id)"
        area_f = r.get("area")
        area = num(f"to_real({q(area_f)})" if area_f else f"({geom_m2})", 1 if area_f else 0) + (" || ' m²'" if not area_f
                                                                                              else "")
        if area_f:
            used.append(area_f)
        if preset == "to_thua":
            full = code
        elif preset == "to_thua_dt":
            full = join([code, area], "\n")
        else:
            full = join([th or code, t("landuse")], " – ")
        short = th or code
        lines = [("tờ / thửa", [x for x in (r.get("sheet"), r.get("parcel")) if x])]
    elif ltype == "hanh_chinh":
        name = t("commune") or t("district") or t("province") or t("name") or "to_string($id)"
        full = short = name
        lines = [("tên", used[-1:])]
    elif ltype == "otc":
        code = t("plot") or "to_string($id)"
        if preset == "ma_dh" and (r.get("d13") or r.get("hvn")):
            extra = join([(f"'D ' || {num(q(r['d13']), 1)}" if r.get("d13") else ""),
                          (f"'H ' || {num(q(r['hvn']), 1)}" if r.get("hvn") else "")], " · ")
            used += [r[k] for k in ("d13", "hvn") if r.get(k)]
            full = join([code, extra], "\n")
        else:
            full = code
        short = code
        lines = [("số hiệu ô", [r["plot"]] if r.get("plot") else [])]
    elif ltype == "td_ketqua":
        name = q("ten_lo")
        used.append("ten_lo")
        if preset == "kt":
            full = join([nz(f"to_string({name})"),
                         nz("to_string(\"thang_ket_thuc\")"),
                         f"{num(chr(34) + 'tien_do_pct' + chr(34), 0)} || '%'"], "\n")
        else:
            full = join([nz(f"to_string({name})"), nz("to_string(\"trang_thai\")")], "\n")
        short = nz(f"to_string({name})")
        lines = [("tên lô", ["ten_lo"])]
    elif ltype == "trich_luc":
        have = {str(x).upper(): x for x in (names or [])}
        n = next((have[k] for k in ("SO_HIEU", "STT", "VUNG_KEY") if k in have), None)
        full = short = (f"to_string({q(n)})" if n else "to_string($id)")
        lines = [("số hiệu", [n] if n else [])]
    else:
        name = t("name") or _code_expr(r, tcvn, used) or t("commune") or t("plot")
        if not name:
            note = note or "Không thấy trường tên / mã có dữ liệu: nhãn dùng số thứ tự đối tượng"
            name = "to_string($id)"
        full = short = name
        lines = [("tên / mã", used[-1:])]
    if owner and r.get("owner") and ltype in ("lo_rung", "thua_dat") and r["owner"] not in used:
        own = t("owner")
        full = join([full, own], "\n")
        note = (note + "; " if note else "") + "Có in chủ rừng: chỉ dùng nội bộ"
        lines.append(("chủ rừng", [r["owner"]]))
    for n in used:
        if n in personal and personal[n] in ("cccd", "sdt"):
            raise ValueError(f"Trường {n} là dữ liệu cá nhân ({personal[n]}): không đưa vào nhãn")
    return {"full": full, "short": short, "fields": sorted(set(used)), "note": note, "id": lid,
            "lines": [(d, f) for d, f in lines if d]}


def presets_for(ltype: str) -> list:
    return PRESETS.get(ltype, PRESETS["khac"])


# ---------------------------------------------------------------- tỷ lệ hiện nhãn theo cỡ lô
def nice_floor(v: float) -> int:
    best = NICE[0]
    for n in NICE:
        if n <= v:
            best = n
    return best


def auto_scales(median_ha: float | None, size_pt: float = 8.0, lines: int = 3) -> tuple[int, int, int]:
    """(đủ dòng tới, chỉ mã tới, mã-trong-lô tới) theo cạnh lô trung vị.

    Đủ dòng khi cạnh lô ≥ khung nhãn (~9 ký tự × 0,55 em, `lines` dòng × 1,25 em); chỉ mã khi cạnh ≥ ~4 ký tự;
    xa hơn tới 1:50.000 chỉ vẽ mã ở lô đủ chỗ. median_ha không có (lớp điểm / đường) → (10.000, 25.000, 0)."""
    if not median_ha or median_ha <= 0:
        return FULL_UNTIL, CODE_UNTIL, 0
    side_mm_at_1 = math.sqrt(median_ha * 10000.0) * 1000.0  # cạnh lô (mm) ở tỷ lệ 1:1
    pt_mm = 0.3528
    need_full = max(lines * size_pt * 1.25, 9 * 0.55 * size_pt) * pt_mm
    need_code = 4 * 0.55 * size_pt * 0.9 * pt_mm + 1.0
    full = min(max(nice_floor(side_mm_at_1 / need_full), NICE[0]), 25000)
    code = nice_floor(side_mm_at_1 / need_code)
    nxt = [n for n in NICE if n > full]
    code = min(max(code, nxt[0] if nxt else full), FAR_UNTIL)
    far = FAR_UNTIL if code < FAR_UNTIL else 0
    return int(full), int(code), int(far)


def fmt_scale(v: int) -> str:
    return f"1:{int(v):,}".replace(",", ".")


def describe(cfg: dict, fill: dict | None = None) -> str:
    """Câu báo sau khi gắn nhãn: dòng nào lấy trường nào (bao nhiêu % lô có giá trị), tỷ lệ nào hiện."""
    fill = fill or {}
    parts = []
    for i, (d, fields) in enumerate(cfg.get("lines") or [], 1):
        if fields:
            fs = ", ".join(f"{f} {round(fill[f] * 100)}%" if f in fill else f for f in fields)
            parts.append(f"dòng {i}: {d} ({fs})")
        else:
            parts.append(f"dòng {i}: {d} (tính từ hình)" if "diện tích" in d else f"dòng {i}: {d}")
    out = "; ".join(parts)
    fu, cu, fa = int(cfg.get("full_until") or 0), int(cfg.get("code_until") or 0), int(cfg.get("far_until") or 0)
    if fu:
        bits = [f"đủ dòng khi gần hơn {fmt_scale(fu)}"]
        if cu > fu:
            bits.append(f"chỉ mã tới {fmt_scale(cu)}")
        if fa > cu:
            bits.append(f"mã ở lô đủ lớn tới {fmt_scale(fa)}")
        sc = "; ".join(bits)
    else:
        sc = "hiện ở mọi tỷ lệ"
    out = (out + ". " if out else "") + sc[0].upper() + sc[1:] + "."
    sk = cfg.get("skipped") or []
    if sk:
        seen = []
        for _r, n, rt in sk:
            if n not in [x for x, _ in seen]:
                seen.append((n, rt))
        out += " Bỏ qua vì ít dữ liệu: " + ", ".join(f"{n} ({round(rt * 100)}%)" for n, rt in seen[:6]) + "."
    if cfg.get("note"):
        out += " " + cfg["note"] + "."
    return out


# ---------------------------------------------------------------- QGIS
def layer_fill(layer, names: list | None = None, limit: int = 3000) -> dict:
    """Tỷ lệ ô có giá trị theo trường, đo trên tối đa `limit` đối tượng đầu (không đọc hình)."""
    from qgis.core import QgsFeatureRequest

    flds = layer.fields()
    names = [n for n in (names or flds.names()) if flds.indexOf(n) >= 0]
    idx = [flds.indexOf(n) for n in names]
    req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(idx).setLimit(limit)
    rows = ([f.attribute(i) for i in idx] for f in layer.getFeatures(req))
    return fill_from_rows(names, rows)


def median_area_ha(layer, limit: int = 3000) -> float | None:
    """Diện tích trung vị (ha) của tối đa `limit` vùng đầu; None nếu không phải lớp vùng."""
    from qgis.core import QgsFeatureRequest

    from . import area as AR
    from .fingerprint import layer_geom_kind

    if layer_geom_kind(layer) != "polygon":
        return None
    calc = AR.for_layer(layer)  # chính sách diện tích chung
    req = QgsFeatureRequest().setNoAttributes().setLimit(limit)
    vals = []
    for f in layer.getFeatures(req):
        g = f.geometry()
        if g is None or g.isEmpty():
            continue
        a = calc.m2(g)
        if a > 0:
            vals.append(a / 10000.0)
    if not vals:
        return None
    vals.sort()
    m = len(vals) // 2
    return vals[m] if len(vals) % 2 else (vals[m - 1] + vals[m]) / 2


def is_light(hex_color: str) -> bool:
    """Màu sáng (độ chói tương đối > 0,5) — chọn màu viền chữ tương phản."""
    h = str(hex_color or "").lstrip("#")
    if len(h) != 6:
        return True
    try:
        r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return True
    return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.5


def _format(size_pt: float, on_imagery: bool, bold: bool = False, color: str = "", buffer: bool = True):
    """Chữ nhãn. color '' = theo nền (trắng trên ảnh, gần đen trên nền sáng); 4.6.1: màu bạn chọn, có / không viền chữ
    (viền tương phản với màu chữ)."""
    from qgis.core import QgsTextBufferSettings, QgsTextFormat, QgsUnitTypes
    from qgis.PyQt.QtGui import QColor, QFont

    tf = QgsTextFormat()
    f = QFont("Arial")
    f.setBold(bold)
    tf.setFont(f)
    tf.setSize(size_pt)
    try:
        tf.setSizeUnit(QgsUnitTypes.RenderUnit.RenderPoints)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.labels:_format", _td_e)
    txt = color or ("#ffffff" if on_imagery else "#1a1a1a")
    tf.setColor(QColor(txt))
    b = QgsTextBufferSettings()
    b.setEnabled(bool(buffer))
    b.setSize(0.8)
    b.setColor(QColor("#000000" if is_light(txt) else "#ffffff"))
    b.setOpacity(0.85)
    tf.setBuffer(b)
    return tf


def _settings(layer, expr: str, size_pt: float, on_imagery: bool, geom: str, bold: bool = False,
              fit_inside: bool = False, min_mm: float = 0.0, color: str = "", buffer: bool = True):
    from qgis.core import QgsPalLayerSettings

    s = QgsPalLayerSettings()
    s.fieldName = expr
    s.isExpression = True
    s.setFormat(_format(size_pt, on_imagery, bold, color, buffer))
    try:
        from qgis.core import Qgis

        LP = Qgis.LabelPlacement
        if geom == "polygon":
            s.placement = LP.Horizontal if fit_inside else LP.OverPoint
        else:
            s.placement = LP.Line if geom == "line" else LP.OrderedPositionsAroundPoint
        s.multilineAlign = Qgis.LabelMultiLineAlignment.Center
    except AttributeError:
        s.placement = QgsPalLayerSettings.Placement.OverPoint if geom == "polygon" else (
            QgsPalLayerSettings.Placement.Line if geom == "line" else QgsPalLayerSettings.Placement.OrderedPositionsAroundPoint)
        s.multilineAlign = QgsPalLayerSettings.MultiLineAlign.MultiCenter
    s.centroidInside = True
    s.centroidWhole = False
    if fit_inside and geom == "polygon":
        s.fitInPolygonOnly = True
    if min_mm > 0 and geom in ("polygon", "line"):
        s.minFeatureSize = float(min_mm)  # bỏ lô quá nhỏ trên màn hình (diện tích < min_mm² ở tỷ lệ đang xem)
    return s


def apply(layer, cfg: dict, on_imagery: bool = True, size_pt: float = 8.0, full_until: int = FULL_UNTIL,
          code_until: int = CODE_UNTIL, far_until: int = 0) -> None:
    """Gắn nhãn dạng luật theo tỷ lệ: gần hơn 1:full_until đủ dòng; tới 1:code_until chỉ mã; tới 1:far_until chỉ mã ở
    lô đủ chỗ (lớp vùng); xa hơn ẩn. full_until = 0 → luôn đủ dòng, không ẩn."""
    from qgis.core import QgsRuleBasedLabeling

    from .fingerprint import layer_geom_kind

    geom = layer_geom_kind(layer)
    root = QgsRuleBasedLabeling.Rule(None)
    look = {"bold": bool(cfg.get("bold")), "color": str(cfg.get("color") or ""),
            "buffer": bool(cfg.get("buffer", True))}   # màu chữ, viền chữ, chữ đậm (mẫu nhãn của bạn)
    # ngưỡng nới 1 phần triệu: tỷ lệ QGIS tính từ khung xem có sai số dấu phẩy động (chọn đúng 1:25.000 có khi ra
    # 25000,0000000017 — đo 38/96 lần) → luật “tới 1:25.000” tắt đúng ở tỷ lệ tròn hay dùng nhất
    e = 1.0 + 1e-6
    if not full_until:
        r = QgsRuleBasedLabeling.Rule(_settings(layer, cfg["full"], size_pt, on_imagery, geom, **look))
        r.setDescription("Forest and Parcel Toolkit: đủ dòng")
        root.appendChild(r)
    else:
        # Rule(settings, maximumScale (gần nhất), minimumScale (xa nhất)): hiện từ 1:0 tới 1:full_until
        r1 = QgsRuleBasedLabeling.Rule(_settings(layer, cfg["full"], size_pt, on_imagery, geom, **look), 0,
                                       full_until * e)
        r1.setDescription(f"Forest and Parcel Toolkit: đủ dòng (gần hơn {fmt_scale(full_until)})")
        root.appendChild(r1)
        if code_until and code_until > full_until and cfg.get("short"):
            r2 = QgsRuleBasedLabeling.Rule(_settings(layer, cfg["short"], size_pt * 0.9, on_imagery, geom, **look),
                                           full_until * e, code_until * e)
            r2.setDescription(f"Forest and Parcel Toolkit: chỉ mã ({fmt_scale(full_until)}–{fmt_scale(code_until)})")
            root.appendChild(r2)
            if far_until and far_until > code_until and geom == "polygon":
                r3 = QgsRuleBasedLabeling.Rule(_settings(layer, cfg["short"], size_pt * 0.85, on_imagery, geom,
                                                         min_mm=FAR_MIN_MM, **look), code_until * e, far_until * e)
                r3.setDescription(f"Forest and Parcel Toolkit: mã ở lô đủ lớn ({fmt_scale(code_until)}–{fmt_scale(far_until)})")
                root.appendChild(r3)
    layer.setLabeling(QgsRuleBasedLabeling(root))
    layer.setLabelsEnabled(True)
    layer.setCustomProperty("tindong/labels", cfg.get("preset", ""))
    layer.triggerRepaint()


def check_expression(layer, expr: str) -> str:
    """'' nếu biểu thức hợp lệ và chạy được trên đối tượng đầu; không thì lỗi."""
    from qgis.core import QgsExpression, QgsExpressionContext, QgsExpressionContextUtils, QgsFeatureRequest

    e = QgsExpression(expr)
    if e.hasParserError():
        return e.parserErrorString()
    ctx = QgsExpressionContext()
    ctx.appendScopes(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
    for f in layer.getFeatures(QgsFeatureRequest().setLimit(1)):
        ctx.setFeature(f)
        e.prepare(ctx)
        e.evaluate(ctx)
        if e.hasEvalError():
            return e.evalErrorString()
    return ""


def preview(layer, expr: str, n: int = 5, fields: list | None = None, scan: int = 500) -> list:
    """Giá trị nhãn của n đối tượng. fields cho trước → chọn n đối tượng có nhiều trường đó có dữ liệu nhất (trong
    `scan` đối tượng đầu) để xem trước cho đúng; không thì n đối tượng đầu."""
    from qgis.core import QgsExpression, QgsExpressionContext, QgsExpressionContextUtils, QgsFeatureRequest

    e = QgsExpression(expr)
    ctx = QgsExpressionContext()
    ctx.appendScopes(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
    feats = list(layer.getFeatures(QgsFeatureRequest().setLimit(scan if fields else n)))
    if fields:
        names = [f for f in fields if layer.fields().indexOf(f) >= 0]
        feats.sort(key=lambda ft: -sum(1 for nm in names if is_filled(ft[nm])))
        feats = feats[:n]
    out = []
    for f in feats:
        ctx.setFeature(f)
        v = e.evaluate(ctx)
        out.append("" if v is None else str(v))
    return out


def placed_count(layer, scale: float, center=None, size=(800, 600), dpi: float = 96.0, save: str = "") -> int:
    """Số nhãn QGIS thực sự đặt được khi vẽ lớp ở tỷ lệ 1:scale (vẽ thật, không hiển thị) — để kiểm chứng nhãn."""
    from qgis.core import QgsMapRendererSequentialJob, QgsMapSettings, QgsRectangle
    from qgis.PyQt.QtCore import QSize
    from qgis.PyQt.QtGui import QColor

    ms = QgsMapSettings()
    ms.setLayers([layer])
    ms.setDestinationCrs(layer.crs())
    ms.setOutputSize(QSize(int(size[0]), int(size[1])))
    ms.setOutputDpi(dpi)
    ms.setBackgroundColor(QColor("#808080"))
    if center is None:
        center = layer.extent().center()
    upm = 1.0
    if layer.crs().isGeographic():
        upm = 1.0 / 111320.0
    w = size[0] * 0.0254 / dpi * scale * upm
    h = w * size[1] / size[0]
    ms.setExtent(QgsRectangle(center.x() - w / 2, center.y() - h / 2, center.x() + w / 2, center.y() + h / 2))
    job = QgsMapRendererSequentialJob(ms)
    job.start()
    job.waitForFinished()
    if save:
        job.renderedImage().save(save)
    res = job.takeLabelingResults()
    return len(res.allLabels()) if res else 0
