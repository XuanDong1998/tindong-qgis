"""Đánh số lô (mã lô) — 2.1.0.

Quy tắc chính thức làm nền (đối chiếu 12/2026):
- Kiểm kê rừng (Cục Kiểm lâm, Sổ tay hướng dẫn kỹ thuật kiểm kê rừng): số hiệu lô là số Ả Rập 1…n trong mỗi khoảnh,
  từ trên xuống dưới, từ trái sang phải, liên tục trong khoảnh; được ghép số với chữ A, B, C… (ví dụ lô 1A cạnh lô gốc);
  trường lo (chữ, 5 ký tự) không trùng trong khoảnh; trường locu ghi tên lô cũ / trên phiếu.
- Thửa đất (TT 26/2024/TT-BTNMT): bắt đầu từ thửa phía Bắc, từ trái sang phải, từ trên xuống dưới; thửa mới sau chỉnh
  lý lấy số tiếp theo số lớn nhất trên tờ, số cũ bỏ; số tạm khi tách thửa dạng 10-1, 10-2.

Lõi thuần Python (không cần QGIS) cho phần lập phương án; phần đọc lớp ở lots_from_layer() / apply_plan().

Chế độ:
- keep_next  (mặc định): giữ mã đã có; lô chưa có số lấy số tiếp theo số lớn nhất của khoảnh, theo thứ tự đọc.
- fill_gaps : giữ mã đã có; lô chưa có số lấy số còn trống (lô đã xóa / gộp) trước, hết thì lấy số tiếp theo.
- renumber  : đánh lại toàn bộ 1…n theo thứ tự đọc; mã cũ ghi sang trường lô cũ (nếu chọn).
- check     : chỉ kiểm tra, không ghi.
Lô tách (cùng mã, liền nhau) — split:
- largest_letter (mặc định): mảnh lớn nhất giữ số, mảnh khác thêm chữ A, B, C… theo thứ tự đọc (bỏ chữ đã dùng);
- all_letters: mọi mảnh thêm chữ (5A, 5B…); new_numbers: mảnh lớn nhất giữ số, mảnh khác lấy số mới tiếp theo;
- dash: số tạm kiểu thửa đất 5-1, 5-2…
Cùng mã nhưng KHÔNG liền nhau (far duplicates) — far: 'flag' (chỉ báo, mặc định) hoặc 'renumber' (nhóm đầu theo thứ
tự đọc giữ mã, nhóm sau lấy số mới).
Trường mã kiểu số: không ghi được chữ → lô tách luôn lấy số mới (có cảnh báo).
"""
from __future__ import annotations

import re
import string
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import islice

from .log import note as _log_note


MODES = {"keep_next": "Giữ mã đã có, lô chưa có số lấy số tiếp theo",
         "fill_gaps": "Giữ mã đã có, lô chưa có số lấy số còn trống trước",
         "renumber": "Đánh lại toàn bộ theo thứ tự trên → dưới, trái → phải",
         "check": "Chỉ kiểm tra, không ghi"}
SPLITS = {"largest_letter": "Mảnh lớn nhất giữ số, mảnh khác thêm A, B, C…",
          "all_letters": "Mọi mảnh thêm chữ: 5A, 5B, 5C…",
          "new_numbers": "Mảnh lớn nhất giữ số, mảnh khác lấy số mới tiếp theo",
          "dash": "Số tạm kiểu thửa đất: 5-1, 5-2…"}
ORDERS = {"z": "Hàng trên xuống, mỗi hàng trái → phải (như đọc chữ)",
          "snake": "Hàng trên xuống, đổi chiều mỗi hàng (rắn bò)",
          "columns": "Cột trái → phải, mỗi cột trên → xuống"}
FARS = {"flag": "Chỉ báo để xem lại", "renumber": "Nhóm đầu (theo thứ tự đọc) giữ mã, nhóm sau lấy số mới"}
MAX_GAPS = 1_000_000    # free numbers listed in one plan: a code such as 1234567890 leaves more than a billion of them
LETTERS = "".join(c for c in string.ascii_uppercase if c not in "IO")  # bỏ I, O (dễ nhầm với 1, 0)

_NUM_LET = re.compile(r"^\s*(\d+)\s*([A-Za-z]{0,2})\s*$")
_NUM_DASH = re.compile(r"^\s*(\d+)\s*[-_./]\s*(\d+)\s*$")
_NUM_FLOAT = re.compile(r"^\s*(\d+)\.0+\s*$")


@dataclass(frozen=True)
class Code:
    raw: str
    num: int | None = None
    suffix: str = ""
    sep: str = ""          # '' (chữ) | '-' (kiểu 5-1)

    @property
    def blank(self) -> bool:
        return not self.raw

    @property
    def key(self) -> str:
        return self.raw.strip().upper()


def parse(v) -> Code:
    """'5' → (5); '5A' / '5a' → (5, A); '12-1' → (12, 1, '-'); 5.0 → (5); ''/NULL/0 → trống; chữ khác → không số."""
    if v is None:
        return Code("")
    try:
        if v.isNull():
            return Code("")
    except (AttributeError, TypeError):
        pass
    if isinstance(v, bool):
        return Code(str(v))
    if isinstance(v, float):
        if v != v:
            return Code("")
        if v.is_integer():
            v = int(v)
    s = str(v).strip()
    if not s or s.upper() == "NULL" or re.fullmatch(r"0+(\.0+)?", s):
        return Code("")
    m = _NUM_FLOAT.match(s)
    if m:
        return Code(str(int(m.group(1))), int(m.group(1)))
    m = _NUM_LET.match(s)
    if m:
        return Code(s, int(m.group(1)), m.group(2), "")
    m = _NUM_DASH.match(s)
    if m:
        return Code(s, int(m.group(1)), m.group(2), "-")
    return Code(s)


@dataclass
class Lot:
    fid: int
    group: tuple
    code: Code
    x: float = 0.0
    y: float = 0.0
    h: float = 0.0          # chiều cao khung bao (để tính dải hàng)
    w: float = 0.0
    area: float = 0.0
    selected: bool = True   # trong phạm vi đánh số (lô ngoài phạm vi vẫn tính vào số đã dùng)


@dataclass
class Row:
    fid: int
    group: tuple
    old: str
    new: str
    why: str
    order: int = 0
    flag: bool = False      # cần xem lại


@dataclass
class GroupInfo:
    group: tuple
    n: int = 0
    max_num: int = 0
    gaps: list = field(default_factory=list)       # số còn trống (cả phương án liệt kê tối đa MAX_GAPS số)
    n_gaps: int = 0                                # đủ số lượng, kể cả phần không liệt kê
    blanks: int = 0
    split_sets: int = 0
    far_sets: int = 0
    non_numeric: int = 0
    inversions: int = 0
    examples: list = field(default_factory=list)   # [(mã trước, mã sau)] chỗ số không theo thứ tự đọc


@dataclass
class Plan:
    rows: list
    groups: dict
    warnings: list
    mode: str = "keep_next"

    def changes(self) -> list:
        return [r for r in self.rows if r.new != r.old and r.new != ""]

    def flagged(self) -> list:
        return [r for r in self.rows if r.flag]

    def counts(self) -> dict:
        c = Counter(r.why for r in self.rows)
        return dict(c)


# ---------------------------------------------------------------- thứ tự đọc
def auto_tol(lots: list) -> float:
    """Dải hàng mặc định: nửa chiều cao trung vị của khung bao các lô (lô cỡ thường)."""
    hs = sorted(t.h for t in lots if t.h > 0)
    return 0.5 * hs[len(hs) // 2] if hs else 0.0


def reading_order(lots: list, order: str = "z", tol: float | None = None) -> list:
    """Sắp lô theo thứ tự đọc bằng tâm lô (điểm trong lô): lấy lô cao nhất còn lại làm mốc hàng; lô có tâm thấp hơn mốc
    không quá tol cùng hàng; trong hàng xếp trái → phải. order 'snake' đổi chiều hàng chẵn; 'columns' xét theo cột."""
    if not lots:
        return []
    if order == "columns":
        if tol is None:
            ws = sorted(t.w for t in lots if t.w > 0)
            tol = 0.5 * ws[len(ws) // 2] if ws else 0.0
        rem = sorted(lots, key=lambda t: (t.x, -t.y, t.fid))
        out = []
        i, n = 0, len(rem)
        while i < n:          # rem xếp theo x tăng → cột là một đoạn liền đầu danh sách (O(n log n), trước O(n²))
            left = rem[i]
            j = i + 1
            while j < n and rem[j].x - left.x <= tol:
                j += 1
            out.extend(sorted(rem[i:j], key=lambda t: (-t.y, t.x, t.fid)))
            i = j
        return out
    if tol is None:
        tol = auto_tol(lots)
    rem = sorted(lots, key=lambda t: (-t.y, t.x, t.fid))
    rows = []
    i, n = 0, len(rem)
    while i < n:              # rem xếp theo y giảm → hàng là một đoạn liền đầu danh sách (11.409 điểm: 5 giây → 0,05)
        top = rem[i]
        j = i + 1
        while j < n and top.y - rem[j].y <= tol:
            j += 1
        rows.append(sorted(rem[i:j], key=lambda t: (t.x, -t.y, t.fid)))
        i = j
    out = []
    for i, r in enumerate(rows):
        out.extend(reversed(r) if order == "snake" and i % 2 == 1 else r)
    return out


# ---------------------------------------------------------------- kiểu mã của dữ liệu
def style_of(codes: list) -> dict:
    """{'pad': độ rộng đệm 0 (0 = không đệm), 'lower': chữ thường cho hậu tố} theo mã đã có."""
    nums = [c for c in codes if c.num is not None]
    pad = 0
    digits = [re.match(r"\s*(\d+)", c.raw).group(1) for c in nums if re.match(r"\s*(\d+)", c.raw)]
    padded = [d for d in digits if len(d) > 1 and d.startswith("0")]
    if digits and len(padded) >= max(2, 0.5 * len(digits)):
        pad = Counter(len(d) for d in padded).most_common(1)[0][0]
    lets = [c.suffix for c in nums if c.sep == "" and c.suffix]
    lower = bool(lets) and sum(1 for s in lets if s.islower()) > len(lets) / 2
    return {"pad": pad, "lower": lower}


def fmt(num: int, style: dict, suffix: str = "", sep: str = "") -> str:
    s = str(num).zfill(style.get("pad", 0)) if style.get("pad") else str(num)
    if suffix:
        suffix = suffix.lower() if style.get("lower") and not sep else suffix
        return f"{s}{sep}{suffix}"
    return s


def _free(top: int, used: set, n: int) -> list:
    """n số còn trống đầu tiên trong 1…top."""
    return list(islice((k for k in range(1, top + 1) if k not in used), n))


def next_numbers(codes: list, n: int = 1, fill_gaps: bool = False, reserved: set | None = None) -> list:
    """n số tiếp theo cho lô mới trong một nhóm: số còn trống trước (fill_gaps) rồi số sau số lớn nhất."""
    used = {c.num for c in codes if c.num is not None} | set(reserved or ())
    top = max(used) if used else 0
    out = []
    if fill_gaps:
        out = _free(top, used, n)
    k = top
    while len(out) < n:
        k += 1
        if k not in used:
            out.append(k)
    return out


def next_letters(num: int, used_keys: set, n: int, style: dict | None = None) -> list:
    """n mã num + chữ chưa dùng (bỏ I, O; hết chữ thì AA, AB…), theo kiểu đệm số / chữ thường của dữ liệu."""
    st = style or {}
    out = []
    pool = list(LETTERS) + [a + b for a in LETTERS for b in LETTERS]
    for s in pool:
        code = fmt(num, st, s)
        if code.upper() in used_keys or f"{num}{s}".upper() in used_keys:
            continue
        out.append(code)
        if len(out) >= n:
            break
    return out


# ---------------------------------------------------------------- lập phương án
def _components(fids: list, adj: dict) -> list:
    """Nhóm liền nhau (đồ thị kề) trong danh sách fid."""
    left = set(fids)
    comps = []
    for f in fids:
        if f not in left:
            continue
        stack, comp = [f], []
        left.discard(f)
        while stack:
            a = stack.pop()
            comp.append(a)
            for b in adj.get(a, ()):
                if b in left:
                    left.discard(b)
                    stack.append(b)
        comps.append(comp)
    return comps


def plan(lots: list, mode: str = "keep_next", split: str = "largest_letter", far: str = "flag", order: str = "z",
         tol: float | None = None, adj: dict | None = None, numeric_field: bool = False,
         style: dict | None = None) -> Plan:
    """Phương án đánh số cho mọi nhóm. adj: {fid: {fid liền nhau}} (chỉ cần cho lô trùng mã)."""
    adj = adj or {}
    warnings = []
    if numeric_field and split in ("largest_letter", "all_letters", "dash"):
        warnings.append("Trường mã lô là kiểu số: không ghi được 5A / 5-1 — lô tách sẽ lấy số mới tiếp theo "
                        "(muốn dùng chữ: đổi kiểu trường sang chữ trong Quản lý trường).")
        split = "new_numbers"
    by_group = defaultdict(list)
    for t in lots:
        by_group[t.group].append(t)
    rows, infos, room = [], {}, MAX_GAPS
    for g in sorted(by_group, key=lambda k: tuple(_sort_key(x) for x in k)):
        r, info = _plan_group(by_group[g], g, mode, split, far, order, tol, adj, style, room)
        room -= len(info.gaps)
        rows.extend(r)
        infos[g] = info
    return Plan(rows, infos, warnings, mode)


def _sort_key(v):
    c = parse(v)
    return (0, c.num, c.raw) if c.num is not None else (1, 0, str(v or ""))


def _plan_group(lots, g, mode, split, far, order, tol, adj, style, room=MAX_GAPS) -> tuple[list, GroupInfo]:
    seq = reading_order(lots, order, tol)
    pos = {t.fid: i for i, t in enumerate(seq)}
    st = dict(style or style_of([t.code for t in lots]))
    info = GroupInfo(g, len(lots))
    codes = [t.code for t in lots if not t.code.blank]
    info.max_num = max((c.num for c in codes if c.num is not None), default=0)
    used_nums = {c.num for c in codes if c.num is not None}
    info.gaps = _free(info.max_num, used_nums, room)
    info.n_gaps = info.max_num - sum(1 for k in used_nums if k > 0)
    info.blanks = sum(1 for t in lots if t.code.blank)
    info.non_numeric = sum(1 for c in codes if c.num is None)
    # thứ tự số so với thứ tự đọc (chỉ để báo)
    prev = None
    for t in seq:
        if t.code.num is None:
            continue
        if prev is not None and t.code.num < prev.code.num:
            info.inversions += 1
            if len(info.examples) < 5:
                info.examples.append((prev.code.raw, t.code.raw))
        prev = t
    out = {}

    def put(t, new, why, flag=False):
        out[t.fid] = Row(t.fid, g, t.code.raw, new, why, pos[t.fid] + 1, flag)

    if mode == "renumber":
        k = 0
        fixed = {t.code.num for t in lots if not t.selected and t.code.num is not None}
        for t in seq:
            if not t.selected:
                put(t, t.code.raw, "ngoài phạm vi — giữ nguyên")
                continue
            k += 1
            while k in fixed:
                k += 1
            put(t, fmt(k, st), "đánh lại theo thứ tự đọc")
        # lô ngoài phạm vi mà trùng số mới → báo
        new_keys = Counter(r.new.upper() for r in out.values() if r.new)
        for r in out.values():
            if r.new and new_keys[r.new.upper()] > 1:
                r.flag = True
                r.why += " — TRÙNG với lô khác, xem lại"
        return [out[t.fid] for t in seq], info

    # ---- giữ mã đã có
    dup = defaultdict(list)
    for t in seq:
        if not t.code.blank:
            dup[t.code.key].append(t)
    reserved = set(used_nums)
    used_keys = {c.key for c in codes}
    need_new = [t for t in seq if t.code.blank]
    for key, ts in dup.items():
        if len(ts) == 1:
            continue
        comps = _components([t.fid for t in ts], adj)
        comps.sort(key=lambda c: min(pos[f] for f in c))
        tmap = {t.fid: t for t in ts}
        if len(comps) > 1:
            info.far_sets += 1
            if far == "flag" or mode == "check":
                for c in comps:
                    for f in c:
                        put(tmap[f], tmap[f].code.raw, f"mã {tmap[f].code.raw} trùng ở {len(comps)} nơi không liền nhau "
                                                       "— xem lại", flag=True)
                continue
            for c in comps[1:]:          # nhóm sau lấy số mới
                for f in sorted(c, key=lambda x: pos[x]):
                    need_new.append(tmap[f])
                    out.pop(f, None)
            comps = comps[:1]
        comp = [tmap[f] for f in comps[0]]
        if len(comp) < 2:
            continue
        info.split_sets += 1
        comp.sort(key=lambda t: pos[t.fid])
        biggest = max(comp, key=lambda t: (t.area, -pos[t.fid]))
        base = comp[0].code
        if mode == "check":
            for t in comp:
                put(t, t.code.raw, f"lô tách chưa đổi mã ({len(comp)} mảnh cùng mã {base.raw})", flag=True)
            continue
        if base.num is None:
            for t in comp:
                put(t, t.code.raw, f"lô tách cùng mã chữ “{base.raw}” — đặt tay", flag=True)
            continue
        # lô ngoài phạm vi giữ nguyên mã; nếu không có thì mảnh lớn nhất giữ (trừ kiểu thêm chữ / số tạm cho mọi mảnh)
        fixed = [t for t in comp if not t.selected]
        keep = fixed or ([biggest] if split in ("largest_letter", "new_numbers") else [])
        for t in keep:
            put(t, t.code.raw, "lô tách: mảnh lớn nhất giữ mã" if t is biggest and not fixed else "ngoài phạm vi — giữ "
                "nguyên")
        others = [t for t in comp if t not in keep]
        if split == "new_numbers":
            nums = next_numbers([], len(others), mode == "fill_gaps", reserved)
            for t, k in zip(others, nums):
                reserved.add(k)
                put(t, fmt(k, st), f"lô tách từ {base.raw}: số mới")
            continue
        if split == "dash":
            i = 0
            for t in others:
                i += 1
                while fmt(base.num, st, str(i), "-").upper() in used_keys:
                    i += 1
                new = fmt(base.num, st, str(i), "-")
                used_keys.add(new.upper())
                put(t, new, f"lô tách từ {base.raw}: số tạm")
            continue
        lets = next_letters(base.num, used_keys, len(others), st)
        for t, new in zip(others, lets):
            used_keys.add(new.upper())
            put(t, new, f"lô tách từ {base.raw}: thêm chữ {new[len(fmt(base.num, st)):]}")
    # ---- lô chưa có số
    pending = [t for t in need_new if t.selected]
    pending.sort(key=lambda t: pos[t.fid])
    nums = next_numbers([], len(pending), mode == "fill_gaps", reserved) if mode != "check" else []
    for t, k in zip(pending, nums):
        reserved.add(k)
        gap = k <= info.max_num
        put(t, fmt(k, st), "số còn trống" if gap else ("số mới tiếp theo" if t.code.blank else
                                                       f"trùng mã {t.code.raw} ở nơi khác: số mới"))
    for t in seq:
        if t.fid in out:
            continue
        if t.code.blank:
            put(t, "", "chưa có số" if mode == "check" else "ngoài phạm vi — chưa đánh số", flag=mode == "check")
        elif t.code.num is None:
            put(t, t.code.raw, "mã không phải số — giữ nguyên")
        else:
            put(t, t.code.raw, "giữ mã")
    return [out[t.fid] for t in seq], info


# ---------------------------------------------------------------- QGIS: đọc lớp, ghi
def _val(f, name):
    if not name:
        return None
    try:
        return f[name]
    except KeyError:
        return None


def group_value(v) -> str:
    """Giá trị nhóm đã chuẩn hóa ('312', '3'): bỏ khoảng trắng, 5.0 → 5, NULL → ''."""
    c = parse(v)
    if c.blank:
        return ""
    return str(c.num) if (c.num is not None and not c.suffix) else c.raw.strip()


def lots_from_layer(layer, code_field: str, group_fields: list, fids=None, selected_only: bool = False,
                    adj_tol: float = 0.5) -> tuple[list, dict]:
    """(lots, adj) từ lớp: tâm lô = điểm trong lô; adj chỉ cho lô trùng mã trong cùng nhóm (chạm hoặc cách < adj_tol
    đơn vị bản đồ; lớp độ thì quy đổi ~1e-5 độ/m)."""
    from qgis.core import QgsFeatureRequest, QgsGeometry

    sel = set(layer.selectedFeatureIds()) if selected_only else None
    req = QgsFeatureRequest()
    if fids is not None:
        req.setFilterFids(list(fids))
    lots, geoms = [], {}
    geographic = layer.crs().isGeographic()
    tol = adj_tol * (1e-5 if geographic else 1.0)
    for f in layer.getFeatures(req):
        if not f.hasGeometry() or f.geometry().isEmpty():
            continue
        g = QgsGeometry(f.geometry())
        p = g.pointOnSurface()
        if p is None or p.isEmpty():
            continue
        pt = p.asPoint()
        bb = g.boundingBox()
        grp = tuple(group_value(_val(f, n)) for n in group_fields)
        try:
            area = g.area()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.lotnum:lots_from_layer", _td_e)
            area = 0.0
        lots.append(Lot(f.id(), grp, parse(_val(f, code_field)), pt.x(), pt.y(), bb.height(), bb.width(), area,
                        sel is None or f.id() in sel))
        geoms[f.id()] = g
    # kề nhau: chỉ lô trùng mã
    by = defaultdict(list)
    for t in lots:
        if not t.code.blank:
            by[(t.group, t.code.key)].append(t.fid)
    adj = defaultdict(set)
    for fl in by.values():
        if len(fl) < 2:
            continue
        for i, a in enumerate(fl):
            for b in fl[i + 1:]:
                ga, gb = geoms[a], geoms[b]
                try:
                    near = ga.intersects(gb) or ga.distance(gb) <= tol
                except Exception as _td_e:  # noqa: BLE001
                    _log_note("core.lotnum:lots_from_layer", _td_e)
                    near = False
                if near:
                    adj[a].add(b)
                    adj[b].add(a)
    return lots, dict(adj)


def apply_plan(layer, plan_: Plan, code_field: str, old_field: str | None = None, composite: tuple | None = None,
               only_changed: bool = True) -> dict:
    """Ghi phương án trong MỘT lệnh hoàn tác (tự bật sửa lớp). composite = (trường, mẫu, {tên trong mẫu: trường}) —
    ví dụ ('MaLo', '{tk}-{k}-{lo}', {'tk': 'TK', 'k': 'KHOANH'}). Trả {'written': n, 'old_written': n}."""
    flds = layer.fields()
    ci = flds.indexOf(code_field)
    if ci < 0:
        raise ValueError(f"Lớp không có trường {code_field}")
    oi = flds.indexOf(old_field) if old_field else -1
    numeric = flds.at(ci).isNumeric()
    comp_i = flds.indexOf(composite[0]) if composite else -1
    started = False
    if not layer.isEditable():
        if not layer.startEditing():
            raise RuntimeError("Lớp không cho sửa (chỉ đọc hoặc định dạng không hỗ trợ ghi)")
        started = True
    out = {"written": 0, "old_written": 0, "composite": 0, "started_editing": started, "gone": 0}
    from .edit_guard import existing_fids

    alive = set(existing_fids(layer, [r.fid for r in plan_.rows]))   # bỏ lô đã xóa sau khi xem trước
    out["gone"] = sum(1 for r in plan_.rows if r.fid not in alive)
    layer.beginEditCommand("Forest and Parcel Toolkit: đánh số lô")
    try:
        for r in plan_.rows:
            if r.fid not in alive:
                continue
            if r.flag or not r.new or (only_changed and r.new == r.old):
                continue
            val = r.new
            if numeric:
                c = parse(r.new)
                if c.num is None or c.suffix:
                    continue
                val = c.num
            layer.changeAttributeValue(r.fid, ci, val)
            out["written"] += 1
            if oi >= 0 and r.old:
                layer.changeAttributeValue(r.fid, oi, r.old)
                out["old_written"] += 1
        if comp_i >= 0:
            fname, tpl, names = composite
            for r in plan_.rows:
                if r.flag or not r.new or r.fid not in alive:
                    continue
                f = layer.getFeature(r.fid)
                vals = {k: group_value(f[v]) if v and flds.indexOf(v) >= 0 else "" for k, v in names.items()}
                vals["lo"] = r.new
                try:
                    s = tpl.format(**vals)
                except (KeyError, IndexError, ValueError):
                    continue
                if str(f[fname] if f[fname] is not None else "") != s:
                    layer.changeAttributeValue(r.fid, comp_i, s)
                    out["composite"] += 1
        layer.endEditCommand()
    except Exception:
        layer.destroyEditCommand()
        if started:
            layer.rollBack()
        raise
    return out


def detect_fields(layer) -> dict:
    """{'code': trường lô, 'groups': [tiểu khu, khoảnh], 'old': trường lô cũ, 'composite': trường mã ghép} theo tên."""
    from . import fingerprint as FP

    names = layer.fields().names()
    r, _how = FP.roles_full(names)
    groups = [r[k] for k in ("tk", "k") if r.get(k)]
    comp = ""
    for n in names:
        k = FP.norm(n)
        if k in ("malo", "maloql", "maloquanly", "malorung", "maghep", "maduy", "mahieu") and n != r.get("lo"):
            comp = n
            break
    return {"code": r.get("lo", ""), "groups": groups, "old": r.get("old_lot", ""), "composite": comp}
