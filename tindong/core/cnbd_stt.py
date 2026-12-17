"""Ba việc trên thuộc tính lô — lõi thuần Python, không cần QGIS; phần đọc / ghi lớp ở ui/cnbd_stt_dialog.py.

1. Cập nhật CNBD (thêm a/b/c cho mã trùng): mã xuất hiện một lần chép sang trường đích; mã trùng thêm hậu tố a, b, c…
   (quá 26: aa, ab… như tên cột Excel) theo thứ tự bạn chọn. Hậu tố tạo ra một mã ĐÃ CÓ trong phạm vi thì bỏ qua, lấy
   chữ kế tiếp (15a có sẵn → hai lô 15 nhận 15b, 15c). Chạy lại cho cùng kết quả (trường nguồn không đổi).
2. Đánh STT_moi theo STT và CNBD: xếp theo trường chính rồi trường phụ — xếp tự nhiên (2 < 2a < 2b < 10, chữ theo bảng
   chữ cái tiếng Việt), ô trống xếp cuối, hòa thì theo FID — rồi ghi bắt_đầu, bắt_đầu + bước…; đánh lại trong từng nhóm
   nếu chọn trường nhóm.
3. Kiểm tra vượt diện tích bìa đỏ: cặp (khóa 1, khóa 2) = một sổ; tổng diện tích các lô − diện tích sổ (giá trị hợp lệ
   đầu tiên theo FID). Mọi phép cộng trừ bằng số thập phân đúng (Decimal) sau khi quy về ha, làm tròn nửa lên rồi mới so
   ngưỡng — 0,1 + 0,2 so với 0,3 không bị báo vượt vì sai số số thực.

“Chỉ đối tượng đang chọn”: CNBD và bìa đỏ vẫn tính trên cả lớp (đếm trùng, cộng đủ lô của sổ), chỉ GHI phần chọn — hậu tố
và chênh lệch khớp với lần chạy cả lớp; STT chỉ xếp và đánh số các lô đang chọn.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from . import num as NUM
from . import vnsort as VS

BLANK = "(trống)"
INT32_MAX = 2_147_483_647
M2_PER_HA = Decimal(10000)
ORDERS_CNBD = {"fid": "FID tăng dần", "fid_desc": "FID giảm dần",
               "pos": "Vị trí lô: Bắc → Nam, Tây → Đông", "field": "Trường khác…"}
SEPS = {"": "(không nối)", "-": "gạch ngang  15-a", "_": "gạch dưới  15_a", ".": "dấu chấm  15.a"}
UNITS = {"ha": "ha", "m2": "m²"}


# ---------------------------------------------------------------- giá trị ô
def is_blank(v) -> bool:
    """None, NULL của QGIS, NaN, chuỗi rỗng / chỉ khoảng trắng, chữ 'NULL'."""
    if v is None:
        return True
    if isinstance(v, str):
        return not v.strip() or v.strip().upper() == "NULL"
    return NUM.is_null(v)


def text_of(v):
    """Giá trị ô → chữ đã bỏ khoảng trắng đầu / cuối; trống → None. Số thực nguyên (12.0) → '12'."""
    if is_blank(v):
        return None
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else repr(v)
    if isinstance(v, int):
        return str(v)
    s = str(v).strip()
    return s or None


def norm_code(s: str, fold: bool = True) -> str:
    """Khóa so trùng: Unicode NFC; fold → không phân biệt hoa thường."""
    t = unicodedata.normalize("NFC", s)
    return t.casefold() if fold else t


def number_of(v):
    """Số từ ô (số, chữ '1,25' / '1.234,5' kiểu Việt Nam) → float; không đọc được → None."""
    if is_blank(v) or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        x = float(v)
        return None if math.isnan(x) or math.isinf(x) else x
    try:
        return NUM.parse_vn(v)
    except (ValueError, TypeError, ArithmeticError):  # chữ không phải số → None (ô được coi là thiếu số liệu)
        return None


def dec_of(v):
    """Số → Decimal đúng như số hiện ra (0.1 → Decimal('0.1')); không đọc được → None."""
    if isinstance(v, Decimal):
        return v if v.is_finite() else None
    x = number_of(v)
    if x is None:
        return None
    try:
        return Decimal(repr(x))
    except (InvalidOperation, ValueError):
        return None


def round_half_up(d: Decimal, digits: int) -> Decimal:
    return d.quantize(Decimal(1).scaleb(-int(digits)), rounding=ROUND_HALF_UP)


def fmt_dec(d, digits: int = 4) -> str:
    """Decimal / số → chữ kiểu Việt Nam (dấu phẩy thập phân), đủ `digits` số lẻ; trống → ''."""
    if d is None:
        return ""
    if not isinstance(d, Decimal):
        d = dec_of(d)
        if d is None:
            return ""
    s = f"{round_half_up(d, digits):f}"
    return s.replace(".", ",")


# ---------------------------------------------------------------- xếp tự nhiên
_TOK = re.compile(r"\d+|\D+")


def nat_key(v, natural: bool = True) -> tuple:
    """Khóa xếp tự nhiên: dãy chữ số so như số, phần chữ theo bảng chữ cái tiếng Việt, không phân biệt hoa thường.
    2 < 2a < 2b < 10 < 10a; số thực (1,5) so theo giá trị. natural=False → so chữ thường (casefold)."""
    if not natural:
        return ((1, 0.0, str(text_of(v) or "").casefold()),)
    n = VS.as_number(v) if not isinstance(v, str) or v.strip() else None
    if n is not None:
        return ((0, n, ()),)
    s = text_of(v) or ""
    out = []
    for tok in _TOK.findall(s):
        if tok.isdigit():
            out.append((0, float(int(tok)), ()))
        else:
            out.append((1, 0.0, VS.text_key(tok)))
    return tuple(out)


def _sorted(items: list, key, desc: bool = False, nulls_last: bool = True, is_null=None) -> list:
    """Xếp ổn định theo key (chiều tăng / giảm), ô trống luôn ở cuối (hoặc đầu) bất kể chiều."""
    is_null = is_null or (lambda it: False)
    vals = [it for it in items if not is_null(it)]
    nulls = [it for it in items if is_null(it)]
    vals = sorted(vals, key=key, reverse=desc)
    return vals + nulls if nulls_last else nulls + vals


# ---------------------------------------------------------------- hậu tố
def suffix(i: int, upper: bool = False) -> str:
    """0 → a, 25 → z, 26 → aa, 27 → ab … 701 → zz, 702 → aaa (như tên cột Excel)."""
    if i < 0:
        raise ValueError("i phải ≥ 0")
    n, s = i + 1, ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(97 + r) + s
    return s.upper() if upper else s


# ---------------------------------------------------------------- kết quả chung
@dataclass
class Row:
    """Một dòng của bảng xem trước (một lô; với bìa đỏ: một sổ)."""
    fid: int
    new: object = None            # giá trị sẽ ghi vào trường đích (None = ô trống)
    cur: object = None            # giá trị đích hiện tại
    cols: tuple = ()              # các cột hiện trong bảng
    tone: str = ""                # "" | "change" | "flag" | "over" (bìa đỏ vượt)
    note: str = ""
    write: bool = True            # ô nằm trong phạm vi ghi
    changed: bool = False         # giá trị mới khác giá trị hiện tại
    fids: tuple = ()              # bìa đỏ: các lô của sổ


@dataclass
class Plan:
    kind: str
    rows: list = field(default_factory=list)
    writes: dict = field(default_factory=dict)      # fid → giá trị (chỉ ô thay đổi, trong phạm vi ghi)
    stats: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    lot_rows: list = field(default_factory=list)    # bìa đỏ: một dòng mỗi lô (để ghi / nhật ký)

    def changed_rows(self) -> list:
        return [r for r in self.rows if r.changed or r.tone in ("flag", "over")]


def _same_text(a, b) -> bool:
    return text_of(a) == text_of(b)


def _same_num(a, b, tol: float = 1e-9) -> bool:
    x, y = number_of(a), number_of(b)
    if x is None or y is None:
        return x is None and y is None
    return abs(x - y) <= tol


# ---------------------------------------------------------------- 1. CNBD
@dataclass
class CnbdRec:
    fid: int
    src: object                  # mã ở trường nguồn (CNBD_cu)
    cur: object = None           # giá trị hiện tại của trường đích (CNBD)
    key: object = None           # khóa xếp hậu tố: giá trị trường khác / số thứ tự theo vị trí
    scope: object = None         # phạm vi xét trùng (xã, tờ…); None = toàn lớp


def plan_cnbd(recs: list, order: str = "fid", desc: bool = False, skip_blank: bool = True, upper: bool = False,
              sep: str = "", fold: bool = True, write_fids=None, natural: bool = True) -> Plan:
    """Phương án cập nhật CNBD. order: 'fid' | 'fid_desc' | 'pos' (key = số thứ tự vị trí) | 'field' (key = giá trị,
    desc = giảm dần). write_fids: tập FID được ghi (None = mọi lô) — đếm trùng, tránh trùng vẫn tính trên mọi lô."""
    p = Plan("cnbd")
    wset = None if write_fids is None else set(write_fids)
    groups: dict = {}
    taken: dict = {}                                     # phạm vi → {khóa mã đã có}
    blanks = 0
    for r in recs:
        t = text_of(r.src)
        sc = text_of(r.scope)
        sk = norm_code(sc, fold) if sc is not None else None
        if t is None:
            blanks += 1
            continue
        k = norm_code(t, fold)
        groups.setdefault((sk, k), []).append(r)
        taken.setdefault(sk, set()).add(k)
    new_of: dict = {}
    note_of: dict = {}
    flag_of: set = set()
    dup_groups = suffixed = avoided = 0
    for (sk, _k), items in groups.items():
        if len(items) == 1:
            r = items[0]
            new_of[r.fid] = text_of(r.src)
            continue
        dup_groups += 1
        if order == "fid_desc":
            ordered = sorted(items, key=lambda x: -x.fid)
        elif order in ("pos", "field"):
            base = sorted(items, key=lambda x: x.fid)
            ordered = _sorted(base, key=lambda x: nat_key(x.key, natural), desc=desc and order == "field",
                              is_null=lambda x: is_blank(x.key))
        else:
            ordered = sorted(items, key=lambda x: x.fid)
        i = 0
        cases = {text_of(x.src) for x in items}
        for pos, r in enumerate(ordered, 1):
            base_txt = text_of(r.src)
            skipped = []
            while True:
                cand = f"{base_txt}{sep}{suffix(i, upper)}"
                i += 1
                ck = norm_code(cand, fold)
                if ck in taken[sk]:
                    skipped.append(cand)
                    continue
                taken[sk].add(ck)
                break
            new_of[r.fid] = cand
            suffixed += 1
            notes = [f"trùng {len(items)} lần, thứ {pos}"]
            if skipped:
                avoided += len(skipped)
                notes.append("tránh " + ", ".join(skipped) + " đã có")
            if not sep and base_txt and base_txt[-1].isalpha():
                notes.append("mã gốc đã có chữ cuối — nên chọn ký tự nối")
                flag_of.add(r.fid)
            if len(cases) > 1:
                notes.append("cùng mã khác hoa thường: " + ", ".join(sorted(cases)))
                flag_of.add(r.fid)
            note_of[r.fid] = "; ".join(notes)
    will = 0
    for r in recs:
        in_w = wset is None or r.fid in wset
        if r.fid in new_of:
            new = new_of[r.fid]
            note = note_of.get(r.fid, "")
            write = in_w
        elif skip_blank:
            new, note, write = r.cur, "bỏ qua: nguồn trống", False
        else:
            new, note, write = None, "nguồn trống → đích trống", in_w
        changed = write and not _same_text(new, r.cur)
        if not in_w:
            continue
        tone = "flag" if r.fid in flag_of else ("change" if r.fid in note_of else "")
        row = Row(r.fid, new, r.cur, (r.fid, text_of(r.src) or "", text_of(new) or "", text_of(r.cur) or "", note),
                  tone, note, write, changed)
        p.rows.append(row)
        if changed:
            p.writes[r.fid] = new
            will += 1
    n_in = len(recs) if wset is None else sum(1 for r in recs if r.fid in wset)
    p.stats = {"total": len(recs), "in_scope": n_in, "codes": len(groups), "dup_groups": dup_groups,
               "suffixed": sum(1 for f in note_of if wset is None or f in wset), "suffixed_all": suffixed,
               "blank": blanks, "will_change": will, "avoided": avoided, "flagged": len(flag_of)}
    if flag_of:
        p.warnings.append(f"{len(flag_of)} lô cần xem: mã gốc đã tận cùng bằng chữ hoặc cùng mã khác hoa thường.")
    return p


def max_len(plan: Plan) -> int:
    """Độ dài lớn nhất của giá trị sẽ ghi (để tạo / kiểm trường chữ)."""
    return max((len(str(v)) for v in plan.writes.values() if v is not None), default=0)


# ---------------------------------------------------------------- 2. STT_moi
@dataclass
class SttRec:
    fid: int
    k1: object                   # trường xếp chính (STT)
    k2: object = None            # trường xếp phụ (CNBD)
    cur: object = None           # giá trị hiện tại của trường kết quả (STT_moi)
    grp: object = None           # nhóm đánh lại từ đầu (None = không nhóm)


def stt_value(n: int, kind: str = "int", pad: int = 0):
    if kind == "float":
        return float(n)
    if kind == "text":
        s = str(abs(n)).zfill(pad) if pad else str(abs(n))
        return ("-" + s) if n < 0 else s
    return int(n)


def plan_stt(recs: list, desc1: bool = False, desc2: bool = False, start: int = 1, step: int = 1, natural: bool = True,
             nulls_last: bool = True, use_k2: bool = True, use_grp: bool = False, kind: str = "int", pad: int = 0,
             write_fids=None) -> Plan:
    """Phương án đánh STT mới. Lô xếp theo (k1, k2, FID); write_fids: chỉ các lô này được xếp và đánh số."""
    p = Plan("stt")
    if step == 0:
        raise ValueError("Bước nhảy phải khác 0")
    wset = None if write_fids is None else set(write_fids)
    items = [r for r in recs if wset is None or r.fid in wset]
    ordered = sorted(items, key=lambda x: x.fid)
    if use_k2:
        ordered = _sorted(ordered, key=lambda x: nat_key(x.k2, natural), desc=desc2, nulls_last=nulls_last,
                          is_null=lambda x: is_blank(x.k2))
    ordered = _sorted(ordered, key=lambda x: nat_key(x.k1, natural), desc=desc1, nulls_last=nulls_last,
                      is_null=lambda x: is_blank(x.k1))
    if use_grp:
        ordered = sorted(ordered, key=lambda x: (is_blank(x.grp), nat_key(x.grp) if not is_blank(x.grp) else ()))
    counter: dict = {}
    prev = None
    will = same = 0
    biggest = None
    for r in ordered:
        g = (text_of(r.grp) or "") if use_grp else ""
        i = counter.get(g, 0)
        counter[g] = i + 1
        n = start + i * step
        biggest = n if biggest is None else max(biggest, abs(n))
        new = stt_value(n, kind, pad)
        changed = not (_same_num(new, r.cur) if kind != "text" else _same_text(new, r.cur))
        note = ""
        tone = "change" if changed else ""
        pair = (g, nat_key(r.k1, natural), nat_key(r.k2, natural) if use_k2 else ())
        if prev is not None and pair == prev[0] and not is_blank(r.k1):
            note = f"trùng STT{' và trường phụ' if use_k2 else ''} với FID {prev[1]}"
            tone = "flag"
        prev = (pair, r.fid)
        p.rows.append(Row(r.fid, new, r.cur, (r.fid, new, text_of(r.cur) or "", text_of(r.k1) or "",
                                              text_of(r.k2) or "" if use_k2 else ""), tone, note, True, changed))
        if changed:
            p.writes[r.fid] = new
            will += 1
        else:
            same += 1
    p.stats = {"total": len(recs), "in_scope": len(items), "numbered": len(ordered), "will_change": will,
               "unchanged": same, "blank_k1": sum(1 for r in items if is_blank(r.k1)),
               "blank_k2": sum(1 for r in items if use_k2 and is_blank(r.k2)),
               "dup_pairs": sum(1 for r in p.rows if r.tone == "flag"), "groups": len(counter),
               "max_abs": biggest or 0}
    if biggest is not None and kind == "int" and biggest > INT32_MAX:
        p.warnings.append(f"Số lớn nhất {biggest:,} vượt giới hạn số nguyên 32 bit — chọn trường số thực hoặc chữ.")
    return p


# ---------------------------------------------------------------- 3. bìa đỏ
@dataclass
class BdRec:
    fid: int
    k1: object                   # khóa nhóm 1 (CNBD_cu)
    k2: object                   # khóa nhóm 2 (Ma_BiaDo)
    dt: object = None            # diện tích lô (trường hoặc tính từ hình)
    so: object = None            # diện tích sổ đỏ ghi ở lô
    cur: object = None           # giá trị hiện tại của trường chênh lệch


ST_OVER, ST_OK, ST_NOSO, ST_NOKEY = "vuot", "khong_vuot", "thieu_dt_so", "thieu_khoa"
ST_TEXT = {ST_OVER: "Vượt", ST_OK: "Không vượt", ST_NOSO: "Bỏ qua: sổ thiếu diện tích",
           ST_NOKEY: "Bỏ qua: thiếu khóa"}


def to_ha(d: Decimal | None, unit: str) -> Decimal | None:
    if d is None:
        return None
    return d / M2_PER_HA if unit == "m2" else d


def plan_biado(recs: list, digits: int = 4, threshold: float = 0.0, clear_ok: bool = True,
               clear_skipped: bool = False, unit_lot: str = "ha", unit_so: str = "ha", fold: bool = True,
               sel_fids=None) -> Plan:
    """Phương án kiểm tra vượt diện tích bìa đỏ. Kết quả chênh lệch (ha) ghi cho MỌI lô của sổ vượt; sel_fids: chỉ báo
    / ghi các sổ có ít nhất một lô đang chọn (cộng diện tích vẫn đủ mọi lô của sổ)."""
    p = Plan("biado")
    digits = max(0, min(10, int(digits)))
    thr = dec_of(threshold) or Decimal(0)
    sel = None if sel_fids is None else set(sel_fids)
    groups: dict = {}
    nokey = []
    for r in sorted(recs, key=lambda x: x.fid):
        a, b = text_of(r.k1), text_of(r.k2)
        if a is None or b is None:
            nokey.append(r)
            continue
        groups.setdefault((norm_code(a, fold), norm_code(b, fold)), []).append(r)
    half = Decimal(1).scaleb(-digits) / 2
    ratios = []
    n_over = n_ok = n_noso = n_incons = lots_over = 0
    for _key, items in groups.items():
        if sel is not None and not any(r.fid in sel for r in items):
            continue
        so_vals = [(r.fid, to_ha(dec_of(r.so), unit_so)) for r in items]
        valid = [(f, v) for f, v in so_vals if v is not None and v > 0]
        lot_dt = [to_ha(dec_of(r.dt), unit_lot) for r in items]
        missing_dt = sum(1 for v in lot_dt if v is None)
        tong = sum((v for v in lot_dt if v is not None), Decimal(0))
        disp1, disp2 = text_of(items[0].k1) or "", text_of(items[0].k2) or ""
        notes = []
        flag = False
        if missing_dt:
            notes.append(f"{missing_dt} lô thiếu diện tích (tính 0)")
            flag = True
        if not valid:
            status, so, diff = ST_NOSO, None, None
            n_noso += 1
        else:
            so = valid[0][1]
            uniq = sorted({v for _f, v in valid})
            if len(uniq) > 1 and (uniq[-1] - uniq[0]) > half:
                notes.append(f"⚠ diện tích sổ không thống nhất: {fmt_dec(uniq[0], digits)}–{fmt_dec(uniq[-1], digits)}"
                             f" ha (dùng {fmt_dec(so, digits)} của FID {valid[0][0]})")
                flag = True
                n_incons += 1
            if so > 0 and tong > 0:
                ratios.append(float(tong / so))
            diff = round_half_up(tong - so, digits)
            if diff > thr:
                status = ST_OVER
                n_over += 1
                lots_over += len(items)
            else:
                status = ST_OK
                n_ok += 1
        tone = "over" if status == ST_OVER else ("flag" if flag else "")
        fids = tuple(r.fid for r in items)
        any_change = False
        for r in items:
            if status == ST_OVER:
                new, write = float(diff), True
            elif status == ST_OK:
                new, write = None, clear_ok
            else:
                new, write = None, clear_skipped
            if not write:
                new = r.cur
            ch = write and not _same_num(new, r.cur, 0.5 * 10 ** -digits)
            any_change = any_change or ch
            p.lot_rows.append(Row(r.fid, new, r.cur, (), tone, ST_TEXT[status], write, ch))
            if ch:
                p.writes[r.fid] = new
        p.rows.append(Row(items[0].fid, float(diff) if status == ST_OVER else None, None,
                          (disp1, disp2, len(items), fmt_dec(tong, digits), fmt_dec(so, digits),
                           fmt_dec(diff, digits) if diff is not None else "", ST_TEXT[status]),
                          tone, "; ".join(notes), True, any_change, fids))
    stale_skipped = 0
    for r in nokey:
        if sel is not None and r.fid not in sel:
            continue
        write = clear_skipped
        new = None if write else r.cur
        ch = write and not is_blank(r.cur)
        if not write and not is_blank(r.cur):
            stale_skipped += 1
        p.lot_rows.append(Row(r.fid, new, r.cur, (), "", ST_TEXT[ST_NOKEY], write, ch))
        if ch:
            p.writes[r.fid] = None
    for row in p.lot_rows:
        if not row.write and row.note == ST_TEXT[ST_NOSO] and not is_blank(row.cur):
            stale_skipped += 1
    p.rows.sort(key=lambda r: ({"over": 0, "flag": 1}.get(r.tone, 2), nat_key(r.cols[0]), nat_key(r.cols[1])))
    nolots = sum(len(v) for v in groups.values() if sel is None or any(r.fid in sel for r in v))
    p.stats = {"total": len(recs), "groups": n_over + n_ok + n_noso, "over": n_over, "ok": n_ok, "noso": n_noso,
               "inconsistent": n_incons, "lots_over": lots_over, "lots_in_groups": nolots,
               "nokey": len(nokey) if sel is None else sum(1 for r in nokey if r.fid in sel),
               "will_change": len(p.writes), "stale_skipped": stale_skipped}
    hint = unit_hint(ratios, unit_lot, unit_so)
    if hint:
        p.warnings.append(hint)
    return p


def unit_hint(ratios: list, unit_lot: str, unit_so: str) -> str:
    """Tỷ số tổng diện tích lô / diện tích sổ phổ biến gần 10.000 hoặc 1/10.000 → có thể nhầm ha và m²."""
    if len(ratios) < 3 and not (ratios and (max(ratios) > 3000 or min(ratios) < 1 / 3000)):
        return ""
    rs = sorted(ratios)
    med = rs[len(rs) // 2]
    if med > 1000:
        return (f"⚠ Tổng diện tích lô thường lớn gấp ~{med:,.0f} lần diện tích sổ: có thể trường diện tích lô ghi m² "
                f"(đang chọn {UNITS[unit_lot]}) hoặc diện tích sổ ghi ha (đang chọn {UNITS[unit_so]}). Kiểm lại đơn vị.")
    if med < 1 / 1000:
        return (f"⚠ Diện tích sổ thường lớn gấp ~{1 / med:,.0f} lần tổng diện tích lô: có thể diện tích sổ ghi m² "
                f"(đang chọn {UNITS[unit_so]}). Kiểm lại đơn vị.")
    return ""


# ---------------------------------------------------------------- gợi ý tên trường
def norm_name(s: str) -> str:
    """Tên trường → chữ thường không dấu, chỉ chữ và số (DIEN_TICH_SO_DO → dientichsodo)."""
    t = unicodedata.normalize("NFD", str(s or "")).replace("đ", "d").replace("Đ", "D")
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^0-9a-z]", "", t.lower())


# vai trò → tên chuẩn hóa (ưu tiên trước); "~x" = tên chứa x (chỉ dùng khi không có tên trùng khớp)
ROLES = {
    "cnbd_src": ["cnbdcu", "cnbdgoc", "cnbdold", "cnbd1", "~cnbdcu"],
    "cnbd_dst": ["cnbd", "cnbdmoi", "cnbdnew", "cnbd2"],
    "stt": ["stt", "sothutu", "sttcu", "tt", "~stt"],
    "stt_new": ["sttmoi", "sttnew", "stt2", "sttm", "~sttmoi"],
    "k1": ["cnbdcu", "cnbd", "~cnbd"],
    "k2": ["mabiado", "mabd", "sobiado", "biado", "magcn", "sogcn", "maso", "sogiaycn", "~biado", "~gcn"],
    "dt_lot": ["dientich", "dtich", "dtha", "dientichha", "dtlo", "dt", "area", "shapearea"],
    "dt_so": ["dientichsodo", "dtsodo", "dientichso", "dtso", "dientichsd", "dtsd", "dtgcn", "dientichgcn",
              "dtbiado", "dientichbd", "dtbd", "dtsdd", "~sodo", "~gcn"],
    "chenh": ["chenhlech", "chenhlch", "chenh", "cl", "dtvuot", "~chenh"],
    "scope": ["maxa", "xa", "mahuyen", "toban", "tobando", "soto", "to", "tk", "tieukhu", "khoanh"],
}


def suggest(names: list, role: str, avoid=()) -> str:
    """Tên trường của lớp hợp vai trò nhất (khớp không dấu, không phân biệt hoa thường); không có → ''."""
    pool = [n for n in names if n not in set(avoid or ())]
    normed = [(n, norm_name(n)) for n in pool]
    for cand in ROLES.get(role, []):
        if cand.startswith("~"):
            tok = cand[1:]
            for n, nn in normed:
                if tok in nn:
                    return n
        else:
            for n, nn in normed:
                if nn == cand:
                    return n
    return ""


# ---------------------------------------------------------------- dấu vân tay dữ liệu (xem trước còn mới?)
def fingerprint(rows: list) -> int:
    """Băm các bộ (fid, giá trị…) đã đọc: khác lúc xem trước → dữ liệu đã đổi."""
    h = 0
    for t in rows:
        h = hash((h, tuple(text_of(x) for x in t)))
    return h
