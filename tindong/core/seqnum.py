"""Đánh số thứ tự lô theo nhiều tiêu chí — lõi thuần Python, không cần QGIS.

Tiêu chí xếp (tối đa 4, như hộp Sort của Excel): một trường bất kỳ hoặc một khóa vị trí — đọc bản đồ từ trên xuống, trái
sang phải (như đánh số lô); rắn bò; theo cột; Bắc → Nam; Tây → Đông; diện tích; FID. Mỗi tiêu chí chọn chiều (tăng dần:
nhỏ → lớn, A → Z; giảm dần: lớn → nhỏ, Z → A) và cách so:
- nat  : tự nhiên — số so theo giá trị (2 < 10), chữ theo bảng chữ cái tiếng Việt, 2a < 2b < 10;
- num  : theo số — ô không đọc được thành số coi như ô trống;
- text : theo chữ từng ký tự, như Excel xếp cột chữ ("10" đứng trước "2").
Ô trống xếp cuối (hoặc đầu) bất kể chiều. Hai lô bằng nhau ở mọi tiêu chí xếp theo FID (kết quả ổn định).

Nhóm (tối đa 2 trường, ví dụ tiểu khu + khoảnh): mỗi nhóm đánh lại từ số bắt đầu.

Cách đánh (method):
- all       : đánh lại mọi lô trong phạm vi: bắt đầu, bắt đầu + bước…
- fill_next : giữ số đã có; lô chưa có số lấy số tiếp theo số lớn nhất của nhóm (xét cả lô ngoài phạm vi chọn)
- fill_gaps : giữ số đã có; lô chưa có số lấy số còn trống trước (lô đã xóa / gộp), hết thì lấy số tiếp theo
Lô bằng nhau ở mọi tiêu chí (ties, chỉ với method all):
- row   : mỗi lô một số: 1, 2, 3…
- dense : cùng giá trị cùng số, số sau liền tiếp: 1, 1, 2… (ví dụ STT hộ theo tên chủ hộ)
- comp  : cùng giá trị cùng số, số sau nhảy như xếp hạng: 1, 1, 3…
Trường chữ: đệm số 0 (3 → 001), tiền tố, hậu tố (L001, 01-TK). Trường số: chỉ ghi số."""
from __future__ import annotations

from dataclasses import dataclass, field

from .cnbd_stt import (INT32_MAX, Plan, Row, _same_num, _same_text, _sorted, is_blank, nat_key, number_of,
                       text_of)

# khóa đặc biệt (không phải tên trường) → nhãn hiện trong hộp
SPECIAL = {
    "@z": "Vị trí: hàng trên xuống, mỗi hàng trái → phải (như đánh số lô)",
    "@snake": "Vị trí: rắn bò (hàng lẻ trái → phải, hàng chẵn phải → trái)",
    "@cols": "Vị trí: theo cột trái → phải, mỗi cột trên → dưới",
    "@ns": "Vị trí: từ Bắc xuống Nam (trên → dưới)",
    "@we": "Vị trí: từ Tây sang Đông (trái → phải)",
    "@area": "Diện tích lô",
    "@fid": "FID (thứ tự trong tệp)",
}
SPATIAL = ("@z", "@snake", "@cols", "@ns", "@we", "@area")
READING = {"@z": "z", "@snake": "snake", "@cols": "columns"}
HOW = {"nat": "Tự nhiên (2 < 10, 2a < 2b, chữ A → Z tiếng Việt)", "num": "Theo số",
       "text": "Theo chữ từng ký tự (như Excel: 10 < 2)"}
METHODS = {"all": "Đánh lại toàn bộ lô trong phạm vi",
           "fill_next": "Giữ số đã có — lô chưa có số lấy số tiếp theo số lớn nhất",
           "fill_gaps": "Giữ số đã có — lô chưa có số lấy số còn trống trước"}
TIES = {"row": "Mỗi lô một số (1, 2, 3…)", "dense": "Cùng giá trị cùng số (1, 1, 2…)",
        "comp": "Cùng giá trị cùng số, số sau nhảy như xếp hạng (1, 1, 3…)"}
MAX_CRIT = 4


@dataclass
class Crit:
    key: str                     # tên trường hoặc khóa đặc biệt (@z, @area…)
    desc: bool = False           # giảm dần (lớn → nhỏ, Z → A)
    how: str = "nat"             # nat | num | text

    @property
    def special(self) -> bool:
        return self.key in SPECIAL


@dataclass
class SeqRec:
    fid: int
    keys: tuple = ()             # giá trị theo từng tiêu chí (khóa vị trí: số do hộp tính sẵn)
    cur: object = None           # giá trị hiện tại của trường đích
    grp: tuple = ()              # giá trị các trường nhóm


@dataclass
class Fmt:
    kind: str = "int"            # int | float | text (kiểu trường đích)
    pad: int = 0
    prefix: str = ""
    suffix: str = ""


def label_of(key: str) -> str:
    return SPECIAL.get(key, key)


def make_value(n: int, f: Fmt):
    """Số thứ tự n → giá trị ghi vào trường đích."""
    if f.kind == "float":
        return float(n)
    if f.kind == "text":
        s = str(abs(n)).zfill(f.pad) if f.pad else str(abs(n))
        return f"{f.prefix}{'-' if n < 0 else ''}{s}{f.suffix}"
    return int(n)


def parse_value(v, f: Fmt):
    """Giá trị đang có ở trường đích → số thứ tự (bỏ tiền tố / hậu tố, bỏ số 0 đệm); không đọc được → None."""
    if is_blank(v):
        return None
    if not isinstance(v, str):
        n = number_of(v)
        return int(n) if n is not None and abs(n - round(n)) < 1e-9 else None
    s = v.strip()
    if f.prefix and s.startswith(f.prefix):
        s = s[len(f.prefix):]
    if f.suffix and s.endswith(f.suffix):
        s = s[:-len(f.suffix)]
    s = s.strip()
    body = s[1:] if s[:1] in "+-" else s
    if body.isdigit():
        return int(s)
    n = number_of(s)
    return int(n) if n is not None and abs(n - round(n)) < 1e-9 else None


def _blank(v, how: str) -> bool:
    if how == "num":
        return number_of(v) is None
    return is_blank(v)


def _ckey(v, how: str):
    if how == "num":
        return number_of(v)
    return nat_key(v, how == "nat")


def tie_key(r: SeqRec, crits: list) -> tuple:
    """Khóa so “bằng nhau” của một lô theo mọi tiêu chí (ô trống là một giá trị riêng)."""
    return tuple(("~",) if _blank(r.keys[i], c.how) else ("=", _ckey(r.keys[i], c.how)) for i, c in enumerate(crits))


def order(recs: list, crits: list, nulls_last: bool = True, use_grp: bool = False) -> list:
    """Xếp lô: nhóm (tự nhiên, nhóm trống cuối) → các tiêu chí theo thứ tự ưu tiên → FID."""
    out = sorted(recs, key=lambda r: r.fid)
    for i in range(len(crits) - 1, -1, -1):
        c = crits[i]
        out = _sorted(out, key=lambda r, i=i, c=c: _ckey(r.keys[i], c.how), desc=c.desc, nulls_last=nulls_last,
                      is_null=lambda r, i=i, c=c: _blank(r.keys[i], c.how))
    if use_grp:
        out = sorted(out, key=grp_key)
    return out


def grp_key(r: SeqRec) -> tuple:
    return tuple((1, ()) if is_blank(g) else (0, nat_key(g)) for g in r.grp)


def grp_label(r: SeqRec) -> str:
    return " · ".join(text_of(g) or "(trống)" for g in r.grp)


def _txt(v) -> str:
    if isinstance(v, float):
        return f"{v:.6g}"
    return text_of(v) or ""


def plan_seq(recs: list, crits: list, start: int = 1, step: int = 1, method: str = "all", ties: str = "row",
             nulls_last: bool = True, fmt: Fmt | None = None, use_grp: bool = False, write_fids=None,
             show_keys=None) -> Plan:
    """Phương án đánh số thứ tự. recs: mọi lô của lớp (để biết số đã dùng ở lô ngoài phạm vi); write_fids: chỉ các lô
    này được đánh số (None = mọi lô). show_keys: [chữ hiện cho cột tiêu chí của mỗi lô] (khóa vị trí hiện thứ hạng)."""
    fmt = fmt or Fmt()
    p = Plan("seq")
    if step == 0:
        raise ValueError("Bước nhảy phải khác 0")
    if not crits:
        raise ValueError("Chọn ít nhất một tiêu chí xếp")
    if method not in METHODS:
        raise ValueError(f"Cách đánh không hợp lệ: {method}")
    wset = None if write_fids is None else set(write_fids)
    items = [r for r in recs if wset is None or r.fid in wset]
    ordered = order(items, crits, nulls_last, use_grp)
    gname = (lambda r: tuple(text_of(g) or "" for g in r.grp)) if use_grp else (lambda r: ())
    # số đã có theo nhóm (mọi lô, kể cả ngoài phạm vi) — cho fill_next / fill_gaps
    used: dict = {}
    existing: dict = {}
    if method != "all":
        for r in recs:
            n = parse_value(r.cur, fmt)
            if n is not None:
                used.setdefault(gname(r), {}).setdefault(n, []).append(r.fid)
                existing[r.fid] = n
    nexts: dict = {}
    gaps: dict = {}

    def next_number(g) -> int:
        if method == "fill_gaps":
            pool = gaps.get(g)
            if pool is None:
                have = used.get(g, {})
                pool = []
                if have:
                    hi = max(have)
                    k = 0
                    while True:
                        n = start + k * step
                        if (step > 0 and n > hi) or (step < 0 and n < hi) or k > 1_000_000:
                            break
                        if n not in have:
                            pool.append(n)
                        k += 1
                pool.reverse()          # lấy từ cuối danh sách đảo = số nhỏ nhất trước
                gaps[g] = pool
            if pool:
                return pool.pop()
        if g not in nexts:
            have = used.get(g, {})
            if have:
                nexts[g] = (max(have) if step > 0 else min(have)) + step
            else:
                nexts[g] = start
        n = nexts[g]
        nexts[g] = n + step
        return n

    state: dict = {}            # nhóm → [chỉ số lô, chỉ số hạng dày, khóa trước, số trước, fid trước]
    will = same = kept = assigned = flagged = 0
    biggest = None
    dup_existing = 0
    blank_by = [0] * len(crits)
    for r in items:
        for i, c in enumerate(crits):
            if _blank(r.keys[i], c.how):
                blank_by[i] += 1
    for r in ordered:
        g = gname(r)
        st = state.setdefault(g, [0, -1, None, None, None])
        tk = tie_key(r, crits)
        note = ""
        tone = ""
        new = r.cur
        do_write = True
        if method == "all":
            same_as_prev = st[2] is not None and tk == st[2]
            if ties == "row":
                n = start + st[0] * step
            elif ties == "dense":
                if not same_as_prev:
                    st[1] += 1
                n = start + st[1] * step
            else:                                   # comp
                n = st[3] if same_as_prev else start + st[0] * step
            if same_as_prev and any(t[0] == "=" for t in tk):
                if ties == "row":
                    note = f"bằng FID {st[4]} ở mọi tiêu chí — xếp sau theo FID"
                    tone = "flag"
                    flagged += 1
                else:
                    note = f"cùng giá trị với FID {st[4]} → cùng số"
            st[0] += 1
            st[2], st[3], st[4] = tk, n, r.fid
            new = make_value(n, fmt)
            assigned += 1
            biggest = abs(n) if biggest is None else max(biggest, abs(n))
        else:
            cur_n = existing.get(r.fid)
            if not is_blank(r.cur):
                do_write = False
                kept += 1
                if cur_n is None:
                    note = "giá trị đang có không phải số thứ tự — giữ nguyên"
                    tone = "flag"
                    flagged += 1
                else:
                    others = [f for f in used.get(g, {}).get(cur_n, []) if f != r.fid]
                    if others:
                        note = f"số {cur_n} trùng với FID {others[0]}" + (f" và {len(others) - 1} lô khác"
                                                                           if len(others) > 1 else "")
                        tone = "flag"
                        flagged += 1
                        dup_existing += 1
            else:
                n = next_number(g)
                new = make_value(n, fmt)
                assigned += 1
                biggest = abs(n) if biggest is None else max(biggest, abs(n))
        changed = do_write and not (_same_text(new, r.cur) if fmt.kind == "text" else _same_num(new, r.cur))
        if changed and not tone:
            tone = "change"
        shown = show_keys(r) if show_keys is not None else [_txt(v) for v in r.keys]
        cols = (r.fid, new if do_write else _txt(r.cur), _txt(r.cur), *shown, grp_label(r) if use_grp else "")
        p.rows.append(Row(r.fid, new, r.cur, cols, tone, note, do_write, changed))
        if changed:
            p.writes[r.fid] = new
            will += 1
        else:
            same += 1
    p.stats = {"total": len(recs), "in_scope": len(items), "numbered": assigned, "will_change": will,
               "unchanged": same, "kept": kept, "flagged": flagged, "dup_existing": dup_existing,
               "groups": len(state), "blank_by": blank_by, "max_abs": biggest or 0,
               "first": p.rows[0].new if p.rows else None, "last": p.rows[-1].new if p.rows else None}
    if biggest is not None and fmt.kind == "int" and biggest > INT32_MAX:
        p.warnings.append(f"Số lớn nhất {biggest:,} vượt giới hạn số nguyên 32 bit — chọn trường số thực hoặc chữ.")
    if fmt.kind != "text" and (fmt.prefix or fmt.suffix):
        p.warnings.append("Trường đích là số: tiền tố / hậu tố bị bỏ qua (chỉ dùng cho trường chữ).")
    return p


def describe(crits: list, method: str, ties: str, use_grp_names=()) -> str:
    """Một dòng mô tả cách đánh (thanh thông báo, nhật ký)."""
    parts = []
    for c in crits:
        arrow = "giảm dần" if c.desc else "tăng dần"
        parts.append(f"{label_of(c.key)} ({arrow})")
    s = "xếp theo " + ", rồi ".join(parts)
    if use_grp_names:
        s = f"mỗi {' + '.join(use_grp_names)} đánh lại từ đầu; " + s
    if method != "all":
        s += "; " + METHODS[method].lower()
    elif ties != "row":
        s += "; " + TIES[ties].lower()
    return s


@dataclass
class Preset:
    name: str
    crits: list = field(default_factory=list)
    tip: str = ""


def presets(names: list) -> list:
    """Mẫu nhanh theo trường của lớp (chỉ mẫu dùng được với các trường đang có)."""
    from .cnbd_stt import norm_name

    def find(*cands):
        normed = {norm_name(n): n for n in names}
        for c in cands:
            if c in normed:
                return normed[c]
        return ""

    out = [Preset("Theo vị trí trên bản đồ (trên → dưới, trái → phải)", [Crit("@z")],
                  "Như đánh số lô kiểm kê rừng: từ trên xuống dưới, từ trái sang phải")]
    tk, kh, lo = find("tk", "tieukhu", "matk"), find("khoanh", "makhoanh", "kh"), find("lo", "malo", "solo")
    if kh and lo:
        out.append(Preset(f"Theo {tk + ', ' if tk else ''}{kh}, {lo} (tự nhiên)",
                          ([Crit(tk)] if tk else []) + [Crit(kh), Crit(lo)],
                          "Tiểu khu → khoảnh → lô, xếp tự nhiên (2 < 10, 2a < 2b)"))
    chu = find("churung", "chuho", "tenchu", "hoten", "chusudung", "tenchuho", "chu")
    if chu:
        out.append(Preset(f"Theo {chu} A → Z", [Crit(chu)], "Tên xếp theo bảng chữ cái tiếng Việt"))
    out.append(Preset("Theo diện tích lớn → nhỏ", [Crit("@area", True, "num")], ""))
    return out
