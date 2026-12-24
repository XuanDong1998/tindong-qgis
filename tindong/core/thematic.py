"""Tô màu theo trường — phần tính, không phụ thuộc QGIS.

Phần này:
- đọc giá trị một trường (chữ TCVN3 đổi sang Unicode để làm nhãn; giá trị gốc giữ nguyên để so khớp khi tô), gộp các
  cách viết của cùng một giá trị (hoa / thường, thừa dấu cách, TCVN3 lẫn Unicode); nhận kiểu: năm, số, chữ / mã;
- chọn cách tô: theo từng giá trị (tối đa max_cats nhóm, còn lại gộp “Khác”) hoặc theo khoảng (số liên tục; năm trồng
  khi có quá nhiều năm). Chia khoảng: “số tròn” (Heckbert 1990), “đều số lô” (phân vị), “khoảng đều”; chế độ tự động
  đổi sang phân vị khi số tròn dồn trên 70 % số lô vào một khoảng;
- chọn màu: bảng 16 màu riêng của plugin, chọn tham lam cho khoảng cách màu ΔE2000 nhỏ nhất lớn nhất (≥ 16,9); nhớ màu
  theo giá trị (cùng loài cùng màu ở mọi lớp); mã trạng thái / mục đích sử dụng theo NHÓM NGHĨA (rừng tự nhiên xanh lá
  đậm, rừng trồng xanh nõn, đất chưa có rừng vàng – cam, nông nghiệp be – nâu, mặt nước xanh dương, đất ở hồng, đất
  khác xám) — đây là quy ước hiển thị của plugin, KHÔNG phải bảng màu chính thức của văn bản nào; năm trồng: lô càng
  cũ màu càng đậm; số: nhạt → đậm;
- chọn trường thông minh cho lớp: điểm = trọng số vai trò × độ “có thông tin” (2–12 nhóm tốt nhất; một giá trị chiếm
  trên 92 % hoặc trên 50 % lô trống thì giảm); không bao giờ tự tô theo trường cá nhân, mã định danh, số thứ tự, tọa độ.
"""
from __future__ import annotations

import contextlib

import math
import re
import unicodedata
from dataclasses import dataclass, field

from . import colors as C
from . import num as NUM
from . import safe as SAFE
from .fingerprint import ROLE_NAMES, norm, personal_fields

MAX_CATS = 12
AUTO_MIN = 0.3            # điểm tối thiểu để tự tô theo trường (thấp hơn: chỉ tô viền)
YEAR_LO, YEAR_HI = 1950, 2035
YEAR_VALUE_MAX = 15       # tới 15 năm khác nhau: mỗi năm một màu; nhiều hơn: gộp theo khoảng 5 / 10 năm

# bảng 16 màu của plugin (chọn tham lam trên lưới HSV cho ΔE2000 nhỏ nhất giữa hai màu lớn nhất, xem tests)
QUAL = ("#2e9e44", "#e6a019", "#2f74c0", "#9e1818", "#88189e", "#eb5eeb", "#d3eb5e", "#5eebd3",
        "#eb755e", "#33b2cc", "#9e5b18", "#b2627d", "#9e9e18", "#182e9e", "#8d5eeb", "#5eeb75")
OTHER = "#b3b3b3"         # Khác / không có giá trị
# đầu nhạt không quá trắng: tô mờ trên ảnh vệ tinh vẫn thấy màu
RAMPS = {"green": ("#d6efa0", "#14532d"), "blue": ("#cfe1f5", "#0c3b78"), "orange": ("#fed9a6", "#9a3412"),
         "purple": ("#e2d8ee", "#5b1d77")}
RAMP_ORDER = ("green", "blue", "orange", "purple")
PALETTES = {"auto": "Tự chọn theo trường", "qual": "Nhiều màu dễ phân biệt", "status": "Theo nhóm nghĩa của mã",
            "green": "Xanh lá nhạt → đậm", "blue": "Xanh dương nhạt → đậm", "orange": "Vàng → cam → nâu",
            "purple": "Tím nhạt → đậm"}
METHODS = {"auto": "Tự chọn", "pretty": "Số tròn", "quantile": "Đều số lô (phân vị)", "equal": "Khoảng đều"}
MODES = {"auto": "Tự chọn", "value": "Theo từng giá trị", "range": "Theo khoảng (số)"}
# kiểu tô — nền mờ + viền (như trước) / chỉ viền, mỗi nhóm một màu / chỉ viền một màu; hai kiểu sau nền trong
# suốt (thấy ảnh bên dưới), vẫn giữ nhóm theo trường (chú giải, số lô mỗi nhóm, bật / tắt từng nhóm trong bảng Lớp)
STYLES = {"fill": "Tô nền mờ + viền", "line": "Chỉ viền, mỗi nhóm một màu (nền trong suốt)",
          "line1": "Chỉ viền một màu (nền trong suốt)"}
STYLE_SHORT = {"fill": "tô nền", "line": "chỉ viền nhiều màu", "line1": "chỉ viền một màu"}


def style_key(v) -> str:
    """Kiểu tô hợp lệ (giá trị lạ / cũ → 'fill')."""
    return v if v in STYLES else "fill"


# nhóm nghĩa của mã trạng thái / loại đất / mục đích sử dụng (quy ước hiển thị của plugin)
FAMILY_RAMP = {"rung": ("#9fd47c", "#1f6b2b"), "rung_trong": ("#d9ef8f", "#6aa832"),
               "chua_rung": ("#ffe8a3", "#e08a1e"), "nong_nghiep": ("#f1ddb5", "#b07c3c"),
               "nuoc": ("#a9d6f5", "#2369b0"), "o": ("#f6b9c9", "#c23b67"), "khac": ("#e0e0e0", "#8f8f8f")}
FAMILY_ORDER = ("rung", "rung_trong", "chua_rung", "nong_nghiep", "nuoc", "o", "khac")
FAMILY_NAMES = {"rung": "rừng (tự nhiên / chung)", "rung_trong": "rừng trồng", "chua_rung": "đất chưa có rừng",
                "nong_nghiep": "nông nghiệp", "nuoc": "mặt nước", "o": "đất ở", "khac": "đất khác"}

# trọng số vai trò khi tự chọn trường tô màu
ROLE_W = {"landuse": 1.0, "species": 0.95, "road_class": 0.95, "water_class": 0.95, "year": 0.9, "status": 0.85,
          "age_class": 0.85, "purpose": 0.8, "origin": 0.7, "plant_origin": 0.65, "commune": 0.6, "age": 0.6,
          "owner_type": 0.55, "canopy": 0.55, "volume": 0.5, "district": 0.5, "village": 0.5, "dispute": 0.5,
          "fsc_year": 0.5, "contract": 0.45, "tenure": 0.45, "province": 0.4, "tk": 0.4, "k": 0.35, "month": 0.3,
          "d13": 0.35, "hvn": 0.35, "elev": 0.35, "area": 0.15, "area_doc": 0.1}
# không bao giờ tự tô theo các vai trò này (cá nhân, định danh, số thứ tự, tọa độ, ngày)
NEVER_ROLES = {"owner", "idno", "birth", "owner_code", "member", "lo", "lot_name", "seq", "parcel", "sheet", "old_lot",
               "x", "y", "lon", "lat", "date", "name", "place", "plot"}
# the values say who somebody is or lead to them (owner and member codes, map sheet + parcel): colours are not remembered
PERSONAL_ROLES = {"owner", "idno", "birth", "owner_code", "member", "sheet", "parcel", "name"}
CONT_ROLES = {"area", "area_doc", "volume", "d13", "hvn", "elev"}
ORDINAL_ROLES = {"year", "fsc_year", "age_class", "age", "canopy", "month"}
FAMILY_ROLES = {"landuse", "status", "purpose"}
_ID_NAMES = {"fid", "id", "gid", "oid", "objectid", "ogcfid", "featid", "shapeleng", "shapelength", "shapearea",
             "shapelen", "perimeter", "chuvi", "uuid", "guid", "globalid"}


def plain(s) -> str:
    """Chữ thường không dấu (đ → d), khoảng trắng đơn — để so mẫu."""
    t = unicodedata.normalize("NFD", str(s))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn").replace("đ", "d").replace("Đ", "D").lower()
    return re.sub(r"\s+", " ", t).strip()


def fmt_vn(x: float, dec: int = 2, trim: bool = True, group: bool = True) -> str:
    """1234.5 → “1.234,5” (dấu phẩy thập phân, dấu chấm hàng nghìn kiểu Việt Nam)."""
    if x is None or not math.isfinite(x):
        return ""
    s = f"{x:,.{dec}f}" if group else f"{x:.{dec}f}"
    if trim and "." in s:
        s = s.rstrip("0").rstrip(".")
    s = s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    return "0" if s in ("-0", "") else s


def fmt_loc(x: float, dec: int = 2, trim: bool = True, group: bool = True) -> str:
    """Như fmt_vn nhưng theo cách viết số của ngôn ngữ giao diện (chú giải trên bản đồ)."""
    from .. import i18n as I18N

    return I18N.loc_nums(fmt_vn(x, dec, trim, group))


def quote_field(name: str) -> str:
    """Tên trường trong biểu thức QGIS: "TÊN" (dấu nháy kép trong tên nhân đôi)."""
    return '"' + str(name).replace('"', '""') + '"'


def _num_lit(x: float) -> str:
    if x == int(x) and abs(x) < 1e15:
        return str(int(x))
    return repr(float(x))


# ================================================================== nhóm nghĩa của mã
_FOREST_TN = re.compile(r"^(TX|TN|TL|HG|NU|RL|RN|LO|RTX)")
_W = {
    "rung_trong": re.compile(r"\brung trong\b"),
    "rung": re.compile(r"\brung\b"),
    "chua_rung": re.compile(r"\bdat trong\b|\bchua co rung\b|\bchua thanh rung\b|\bdat co cay tai sinh\b"),
    "nong_nghiep": re.compile(r"\bnong nghiep\b|\blua\b|\bcay hang nam\b|\bcay lau nam\b|\bnuong\b|\bray\b"),
    "nuoc": re.compile(r"\bmat nuoc\b|\bsong\b|\bsuoi\b|\bkenh\b|\bthuy san\b|\bho chua\b"),
    "o": re.compile(r"\bdat o\b|\bkhu dan cu\b"),
}
_CODE_FAMILY = {"RSX": "rung", "RPH": "rung", "RDD": "rung", "DT1": "chua_rung", "DT2": "chua_rung",
                "DTR": "chua_rung", "DT": "chua_rung", "DNN": "nong_nghiep", "NN": "nong_nghiep",
                "LUC": "nong_nghiep", "LUK": "nong_nghiep", "LUN": "nong_nghiep", "HNK": "nong_nghiep",
                "BHK": "nong_nghiep", "NHK": "nong_nghiep", "CLN": "nong_nghiep", "MN": "nuoc", "SON": "nuoc",
                "MNC": "nuoc", "NTS": "nuoc", "ONT": "o", "ODT": "o", "DK": "khac", "DKH": "khac", "DGT": "khac",
                "BCS": "khac", "DCS": "khac", "NCS": "khac"}


def family_of(label: str) -> str | None:
    """Nhóm nghĩa của một giá trị trạng thái / loại đất / mục đích (None = không nhận ra)."""
    p = plain(label)
    if not p:
        return None
    for fam in ("rung_trong", "chua_rung", "nong_nghiep", "nuoc", "o", "rung"):
        if _W[fam].search(p):
            return fam
    u = re.sub(r"[^A-Z0-9]", "", p.upper())
    if not u or len(u) > 6 or " " in p:
        return None
    if u in _CODE_FAMILY:
        return _CODE_FAMILY[u]
    if u.startswith("RT"):
        return "rung_trong"
    if _FOREST_TN.match(u):
        return "rung"
    return None


# ================================================================== thống kê một trường
@dataclass
class Group:
    key: str
    label: str
    count: int = 0
    size: float = 0.0
    num: float | None = None
    raws: dict = field(default_factory=dict)   # giá trị gốc → số lô (để renderer khớp đủ các cách viết)


class Stats:
    """Thống kê giá trị một trường. numeric: kiểu trường là số; decode: hàm đổi TCVN3 → Unicode (hoặc None);
    size: diện tích (m²) với vùng, chiều dài (m) với đường — không bắt buộc."""

    def __init__(self, field_name: str, role: str = "", numeric: bool = False, decode=None, geom: str = "polygon"):
        self.field = field_name
        self.role = role or ""
        self.numeric = bool(numeric)
        self.decode = decode
        self.geom = geom
        self.personal = False        # trường cá nhân nhận theo giá trị mẫu (layer_ident)
        self.n = 0
        self.nulls = 0
        self.null_size = 0.0
        self.groups: dict = {}
        self.nums: list = []          # [(số, cỡ)]
        self.has_size = False
        self.truncated = False

    # ---- nạp
    def add(self, v, size: float | None = None):
        self.n += 1
        if size is not None:
            self.has_size = True
        sz = float(size or 0.0)
        if v is None or (isinstance(v, str) and not v.strip()):
            self.nulls += 1
            self.null_size += sz
            return
        num = None
        if isinstance(v, bool):
            label = "Có" if v else "Không"
            key = "b:" + label
        elif isinstance(v, (int, float)):
            x = float(v)
            if not math.isfinite(x):
                self.nulls += 1
                self.null_size += sz
                return
            num = x
            if x == int(x) and abs(x) < 1e15:
                label = key = str(int(x))
            else:
                label = fmt_loc(x, 6, trim=True)
                key = repr(x)
        else:
            s = str(v)
            if self.decode is not None:
                with contextlib.suppress(Exception):  # im lặng có chủ ý: chữ không đổi được thì giữ nguyên như đang lưu
                    s = self.decode(s)
            label = re.sub(r"\s+", " ", unicodedata.normalize("NFC", s)).strip()
            if not label:
                self.nulls += 1
                self.null_size += sz
                return
            key = label.casefold()
            num = NUM.parse_vn(label)
        g = self.groups.get(key)
        if g is None:
            g = self.groups[key] = Group(key, label, num=num)
        g.count += 1
        g.size += sz
        try:
            g.raws[v] = g.raws.get(v, 0) + 1
        except TypeError:  # giá trị không băm được (danh sách…): khớp theo chữ
            g.raws[str(v)] = g.raws.get(str(v), 0) + 1
        if num is not None:
            self.nums.append((num, sz))

    # ---- số liệu
    @property
    def nonnull(self) -> int:
        return self.n - self.nulls

    @property
    def distinct(self) -> int:
        return len(self.groups)

    @property
    def top_share(self) -> float:
        if not self.groups or not self.nonnull:
            return 0.0
        return max(g.count for g in self.groups.values()) / self.nonnull

    @property
    def null_share(self) -> float:
        return self.nulls / self.n if self.n else 0.0

    @property
    def vkind(self) -> str:
        """'year' | 'num' (trường số) | 'numtext' (chữ chứa số) | 'text'."""
        nn = self.nonnull
        if not nn:
            return "text"
        numeric = self.numeric or len(self.nums) >= 0.95 * nn
        if not numeric:
            return "text"
        vals = [x for x, _s in self.nums]
        if vals and all(x == int(x) and YEAR_LO <= x <= YEAR_HI for x in vals) and (
                self.role in ("year", "fsc_year") or re.search(r"nam|year|ntr", norm(self.field))):
            return "year"
        return "num" if self.numeric else "numtext"

    @property
    def total_size(self) -> float:
        return sum(g.size for g in self.groups.values()) + self.null_size


# ================================================================== kế hoạch tô
@dataclass
class Cls:
    key: str
    label: str
    color: str = ""
    values: list = field(default_factory=list)   # giá trị gốc (tô theo giá trị)
    count: int = 0
    size: float = 0.0
    lo: float | None = None
    hi: float | None = None
    last: bool = False                            # khoảng cuối: lấy cả cận trên
    kind: str = "value"                           # value | range | other

    def expr(self, field_name: str) -> str:
        """Điều kiện của khoảng (luật QGIS)."""
        f = quote_field(field_name)
        if self.lo is None or self.hi is None:
            return "ELSE"
        op = "<=" if self.last else "<"
        return f"{f} >= {_num_lit(self.lo)} AND {f} {op} {_num_lit(self.hi)}"


@dataclass
class Plan:
    field: str
    role: str = ""
    mode: str = "value"         # value | range
    vkind: str = "text"
    method: str = ""
    palette: str = "qual"
    classes: list = field(default_factory=list)
    other: Cls | None = None    # tô theo giá trị: “mọi giá trị khác” (gồm trống); theo khoảng: trống / ngoài khoảng
    n: int = 0
    nulls: int = 0
    distinct: int = 0
    has_size: bool = False
    geom: str = "polygon"
    truncated: bool = False
    rot: int = 0
    memory_updates: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    @property
    def title(self) -> str:
        r = ROLE_NAMES.get(self.role, "")
        return f"{r} ({self.field})" if r and norm(r) != norm(self.field) else self.field

    def summary(self) -> str:
        how = "theo từng giá trị" if self.mode == "value" else f"theo khoảng ({METHODS.get(self.method, self.method)})"
        return f"{self.title} — {len(self.classes)} nhóm, {how}, {PALETTES.get(self.palette, self.palette).lower()}"


DEFAULTS = {"mode": "auto", "max_cats": MAX_CATS, "n_classes": 5, "method": "auto", "palette": "auto", "rot": 0,
            "semantic": True, "remember": True}


def _ordinal(st: Stats) -> bool:
    return st.vkind == "year" or (st.role in ORDINAL_ROLES and st.vkind in ("num", "numtext"))


def ramp(c1: str, c2: str, n: int) -> list:
    """n màu nội suy đều trong không gian CIELAB từ c1 tới c2."""
    if n <= 0:
        return []
    if n == 1:
        a, b = C.rgb_lab(C.hex_rgb(c1)), C.rgb_lab(C.hex_rgb(c2))
        return [C.rgb_hex(*C.lab_rgb(tuple((x + y) / 2 for x, y in zip(a, b))))]
    a, b = C.rgb_lab(C.hex_rgb(c1)), C.rgb_lab(C.hex_rgb(c2))
    out = []
    for i in range(n):
        t = i / (n - 1)
        out.append(C.rgb_hex(*C.lab_rgb(tuple(x + (y - x) * t for x, y in zip(a, b)))))
    return out


def mem_key(st: Stats, key: str) -> str:
    """Khóa nhớ màu: theo vai trò (cùng loài ở mọi lớp) hoặc theo tên trường đã chuẩn hóa."""
    return f"{st.role or 'f:' + norm(st.field)}|{plain(key)}"


def is_personal(st: Stats) -> bool:
    return st.personal or st.role in PERSONAL_ROLES or bool(personal_fields([st.field]))


def clean_memory(mem: dict) -> dict:
    """Màu đã nhớ, bỏ giá trị của trường cá nhân (1.0.3 trở về trước có lưu): theo vai trò, tên trường, dạng giá trị."""
    vals: dict = {}
    for k in mem:
        head, _bar, v = k.partition("|")
        vals.setdefault(head, []).append(int(v) if re.fullmatch(r"[1-9]\d{0,14}", v) else v)
    bad = {h for h, vs in vals.items() if h in PERSONAL_ROLES or (
        h.startswith("f:") and personal_fields([h[2:]], {h[2:]: vs if len(vs) > 2 else vs * 3}))}    # mẫu cần ≥ 3 giá trị
    return {k: c for k, c in mem.items() if k.partition("|")[0] not in bad}


def assign_qual(keys: list, mem: dict | None = None, mem_of=None, rot: int = 0, avoid: tuple = (OTHER,),
                soft: set | None = None) -> dict:
    """{khóa: màu} theo thứ tự keys (nhóm đông lô trước). Giữ màu đã nhớ khi nó không gần (ΔE < 12) màu đã gán; còn
    lại lấy màu kế tiếp trong bảng không gần màu đã gán — ưu tiên màu chưa nhớ cho giá trị khác cùng loại (soft: cùng
    vai trò), để loài mới ở lớp này không trùng màu loài khác đã quen ở lớp khác; hết thì lấy màu xa nhất (bảng 16 màu,
    quá 16 nhóm thì lặp). rot ≠ 0: “Màu khác” — bỏ màu nhớ, xoay điểm bắt đầu của bảng."""
    pal = list(QUAL[rot % len(QUAL):] + QUAL[:rot % len(QUAL)]) if rot else list(QUAL)
    out, taken = {}, list(avoid)
    if mem and not rot:
        for k in keys:
            c = mem.get(mem_of(k) if mem_of else k)
            if c and re.fullmatch(r"#[0-9a-fA-F]{6}", str(c)) and all(C.delta(c, t) >= 12 for t in taken):
                out[k] = c.lower()
                taken.append(c.lower())
    soft = set() if rot else {c.lower() for c in (soft or set())}
    for k in keys:
        if k in out:
            continue
        pick = next((p for p in pal if p not in taken and p not in soft and all(C.delta(p, t) >= 12 for t in taken)),
                    None)
        if pick is None:
            pick = next((p for p in pal if p not in taken and all(C.delta(p, t) >= 12 for t in taken)), None)
        if pick is None:
            free = [p for p in pal if p not in taken] or pal
            pick = max(free, key=lambda p: (round(min(C.delta(p, t) for t in taken), 1), -pal.index(p)))
        out[k] = pick
        taken.append(pick)
    return out


def _soft(mem: dict | None, st: Stats, p: Plan) -> set:
    """Màu đã nhớ cho các giá trị KHÁC (cùng vai trò / cùng tên trường) — tránh khi gán màu cho giá trị mới."""
    if not mem:
        return set()
    pre = mem_key(st, "").rstrip("|") + "|"
    mine = {mem_key(st, c.key) for c in p.classes}
    return {str(c).lower() for k, c in mem.items() if k.startswith(pre) and k not in mine}


def _sorted_groups(st: Stats, ordinal: bool) -> list:
    gs = list(st.groups.values())
    if ordinal:
        return sorted(gs, key=lambda g: (g.num if g.num is not None else float("inf"), plain(g.label)))
    return sorted(gs, key=lambda g: (-g.count, plain(g.label)))


def _other_label(n_other_vals: int, nulls: int) -> str:
    if n_other_vals and nulls:
        return f"Khác ({n_other_vals} giá trị) / không có giá trị"
    if n_other_vals:
        return f"Khác ({n_other_vals} giá trị)"
    if nulls:
        return "(không có giá trị)"
    return "Giá trị khác"


def build(st: Stats, opts: dict | None = None, memory: dict | None = None) -> Plan:
    """Kế hoạch tô (nhóm, màu, nhãn) cho một trường đã thống kê."""
    o = {**DEFAULTS, **(opts or {})}
    if is_personal(st):     # tên người, số giấy tờ… không được thành khóa nhớ màu
        o["remember"] = False
    vk = st.vkind
    mode = o["mode"]
    if mode == "auto":
        if vk == "year":
            mode = "value" if st.distinct <= YEAR_VALUE_MAX else "range"
        elif vk == "num":
            if st.role in CONT_ROLES:
                mode = "range" if st.distinct > 6 else "value"
            else:
                mode = "value" if st.distinct <= int(o["max_cats"]) else "range"
        else:
            mode = "value"
    if mode == "range" and vk not in ("year", "num"):
        mode = "value"  # chữ (kể cả chữ chứa số): luật so sánh số không áp được trên trường chữ
    p = Plan(field=st.field, role=st.role, mode=mode, vkind=vk, n=st.n, nulls=st.nulls, distinct=st.distinct,
             has_size=st.has_size, geom=st.geom, truncated=st.truncated, rot=int(o.get("rot") or 0))
    if mode == "range":
        _build_range(st, p, o)
    else:
        _build_value(st, p, o, memory)
    return p


def _build_value(st: Stats, p: Plan, o: dict, memory: dict | None):
    ordinal = _ordinal(st)
    gs = _sorted_groups(st, ordinal)
    maxc = max(1, int(o["max_cats"]))
    if len(gs) > maxc:
        top = sorted(gs, key=lambda g: (-g.count, plain(g.label)))[:maxc]
        keep = {g.key for g in top}
        rest = [g for g in gs if g.key not in keep]
        gs = [g for g in gs if g.key in keep]
    else:
        rest = []
    p.classes = [Cls(g.key, g.label, values=list(g.raws), count=g.count, size=g.size) for g in gs]
    p.other = Cls("__other__", _other_label(len(rest), st.nulls), OTHER, count=sum(g.count for g in rest) + st.nulls,
                  size=sum(g.size for g in rest) + st.null_size, kind="other")
    if rest:
        p.notes.append(f"{len(rest)} giá trị ít gặp gộp vào “Khác” (tối đa {maxc} nhóm; đổi ở hộp Tô màu theo trường)")
    pal = o["palette"]
    rot = int(o.get("rot") or 0)
    if pal == "auto":
        fams = {c.key: family_of(c.label) for c in p.classes} if (o.get("semantic", True) and
                                                                    st.role in FAMILY_ROLES) else {}
        known = sum(c.count for c in p.classes if fams.get(c.key))
        if ordinal:
            pal = RAMP_ORDER[rot % len(RAMP_ORDER)]
        elif fams and known >= 0.6 * max(1, sum(c.count for c in p.classes)) and not rot:
            pal = "status"
        else:
            pal = "qual"
    p.palette = pal
    if pal == "qual":
        order = sorted(p.classes, key=lambda c: (-c.count, plain(c.label)))
        mem = memory if (memory is not None and o.get("remember", True)) else None
        cols = assign_qual([c.key for c in order], mem, lambda k: mem_key(st, k), rot, soft=_soft(mem, st, p))
        for c in p.classes:
            c.color = cols[c.key]
        if o.get("remember", True):
            p.memory_updates = {mem_key(st, c.key): c.color for c in p.classes}
    elif pal == "status":
        _status_colors(p, st, memory if o.get("remember", True) else None)
    else:
        a, b = RAMPS.get(pal, RAMPS["green"])
        cols = ramp(a, b, len(p.classes))
        if st.vkind == "year":
            cols = cols[::-1]  # năm cũ (trồng trước) đậm, năm mới nhạt
        for c, col in zip(p.classes, cols):
            c.color = col


def _status_colors(p: Plan, st: Stats, memory):
    fams: dict = {}
    for c in p.classes:
        fams.setdefault(family_of(c.label) or "", []).append(c)
    rest = fams.pop("", [])
    for fam in FAMILY_ORDER:
        cs = sorted(fams.get(fam, []), key=lambda c: plain(c.label))
        if not cs:
            continue
        a, b = FAMILY_RAMP[fam]
        cols = ramp(a, b, len(cs) + 1)[1:] if len(cs) > 1 else [ramp(a, b, 3)[1]]
        for c, col in zip(cs, cols):
            c.color = col
    if rest:
        used = tuple(c.color for c in p.classes if c.color) + (OTHER,)
        cols = assign_qual([c.key for c in rest], memory, lambda k: mem_key(st, k), 0, avoid=used,
                           soft=_soft(memory, st, p))
        for c in rest:
            c.color = cols[c.key]
    order = {fam: i for i, fam in enumerate(FAMILY_ORDER)}
    p.classes.sort(key=lambda c: (order.get(family_of(c.label) or "", 99), plain(c.label)))


# ---------------------------------------------------------------- chia khoảng
def _nice(x: float, rnd: bool) -> float:
    if x <= 0:
        return 1.0
    e = math.floor(math.log10(x))
    f = x / 10 ** e
    if rnd:
        nf = 1 if f < 1.5 else 2 if f < 3 else 5 if f < 7 else 10
    else:
        nf = 1 if f <= 1 else 2 if f <= 2 else 5 if f <= 5 else 10
    return nf * 10 ** e


def pretty_breaks(lo: float, hi: float, n: int = 5) -> list:
    """Mốc “số tròn” (Heckbert 1990) bao trọn [lo, hi], khoảng n lớp."""
    if hi < lo:
        lo, hi = hi, lo
    if hi == lo:
        d = _nice(abs(lo) or 1.0, True) / 10
        return [lo - d, hi + d]
    d = _nice((hi - lo) / max(1, n), True)   # bước tròn gần (hi − lo) / n → được n – n+1 lớp
    g0 = math.floor(lo / d) * d
    g1 = math.ceil(hi / d) * d
    k = int(round((g1 - g0) / d))
    out = [round(g0 + i * d, 10) for i in range(k + 1)]
    return out if len(out) >= 2 else [lo, hi]


def _round_sig(x: float, sig: int = 3) -> float:
    if x == 0 or not math.isfinite(x):
        return x
    return round(x, sig - 1 - int(math.floor(math.log10(abs(x)))))


def quantile_breaks(vals: list, n: int = 5) -> list:
    v = sorted(vals)
    if not v:
        return []
    out = [v[0]]
    for i in range(1, n):
        q = v[min(len(v) - 1, int(round(i * (len(v) - 1) / n)))]
        q = _round_sig(q, 3)
        if q > out[-1]:
            out.append(q)
    if v[-1] > out[-1]:
        out.append(v[-1])
    return out if len(out) >= 2 else [v[0], v[-1]]


def equal_breaks(lo: float, hi: float, n: int = 5) -> list:
    if hi <= lo:
        return [lo, hi]
    return [round(lo + i * (hi - lo) / n, 10) for i in range(n + 1)]


def _bin(vals_sizes: list, br: list) -> list:
    """[(số lô, cỡ)] mỗi khoảng [br[i], br[i+1]) (khoảng cuối lấy cả cận trên)."""
    out = [[0, 0.0] for _ in range(len(br) - 1)]
    import bisect

    for x, s in vals_sizes:
        i = bisect.bisect_right(br, x) - 1
        if i == len(br) - 1 and x == br[-1]:
            i -= 1
        if 0 <= i < len(out):
            out[i][0] += 1
            out[i][1] += s
    return out


def _dec_for(br: list) -> int:
    if all(float(b) == int(b) for b in br):
        return 0
    steps = [abs(b - a) for a, b in zip(br, br[1:]) if b != a]
    s = min(steps) if steps else 1.0
    return min(4, max(1, -int(math.floor(math.log10(s))) + 1))


def _build_range(st: Stats, p: Plan, o: dict):
    vs = [(x, s) for x, s in st.nums]
    vals = [x for x, _s in vs]
    lo, hi = (min(vals), max(vals)) if vals else (0.0, 0.0)
    n = max(2, min(9, int(o["n_classes"])))
    method = o["method"]
    if st.vkind == "year":
        span = hi - lo + 1
        step = 5 if span <= 60 else 10
        a0 = int(math.floor(lo / step) * step)
        br = list(range(a0, int(hi) + step + 1, step))
        p.method = "pretty"
        cls = []
        cnt = _bin(vs, [float(b) for b in br])
        for i, (a, b) in enumerate(zip(br, br[1:])):
            c = Cls(f"r{i}", f"{a} – {b - 1}", lo=float(a), hi=float(b - 1), count=cnt[i][0], size=cnt[i][1],
                    last=True, kind="range")
            cls.append(c)
        cls = [c for c in cls if c.count] or cls
    else:
        if method in ("auto", "pretty"):
            br = pretty_breaks(lo, hi, n)
            p.method = "pretty"
            if method == "auto" and len(vals) >= 2 * n:
                cnt = _bin(vs, br)
                if max(c for c, _s in cnt) > 0.7 * len(vals) and len(set(vals)) >= n:
                    br = quantile_breaks(vals, n)
                    p.method = "quantile"
                    p.notes.append("Số tròn dồn trên 70 % số lô vào một khoảng → chia đều số lô (phân vị).")
        elif method == "quantile":
            br = quantile_breaks(vals, n)
            p.method = "quantile"
        else:
            br = equal_breaks(lo, hi, n)
            p.method = "equal"
        dec = _dec_for(br)
        cnt = _bin(vs, br)
        cls = []
        for i, (a, b) in enumerate(zip(br, br[1:])):
            cls.append(Cls(f"r{i}", f"{fmt_loc(a, dec, trim=False)} – {fmt_loc(b, dec, trim=False)}", lo=a, hi=b,
                           count=cnt[i][0], size=cnt[i][1], last=(i == len(br) - 2), kind="range"))
    p.classes = cls
    pal = o["palette"]
    rot = int(o.get("rot") or 0)
    if pal in ("auto", "qual", "status"):
        if st.role in ("area", "area_doc"):
            base = "orange"
        elif st.role in ("volume", "d13", "hvn", "canopy", "age", "age_class", "year") or st.vkind == "year":
            base = "green"
        else:
            base = "blue"
        pal = RAMP_ORDER[(RAMP_ORDER.index(base) + rot) % len(RAMP_ORDER)]
    p.palette = pal
    a, b = RAMPS.get(pal, RAMPS["green"])
    cols = ramp(a, b, len(cls))
    if st.vkind == "year":
        cols = cols[::-1]
    for c, col in zip(cls, cols):
        c.color = col
    p.other = Cls("__empty__", "(không có giá trị)" if st.nulls else "Ngoài các khoảng", OTHER, count=st.nulls,
                  size=st.null_size, kind="other")


# ================================================================== chọn trường
@dataclass
class Cand:
    field: str
    role: str
    score: float
    distinct: int
    mode: str
    label: str
    reason: str


def info_score(st: Stats) -> float:
    """Độ “có thông tin” 0–1 của trường để tô màu."""
    nn = st.nonnull
    k = st.distinct
    if nn == 0 or k <= 1:
        return 0.0
    if nn >= 10 and k >= 0.9 * nn and st.vkind == "text":
        return 0.0  # gần như mỗi lô một giá trị (mã, tên…): tô không có ý nghĩa
    vk = st.vkind
    if vk in ("num", "year") and k > MAX_CATS:
        base = 0.75     # chia khoảng
    elif k <= MAX_CATS:
        base = 1.0
    elif k <= 25:
        base = 0.7
    elif k <= 60:
        base = 0.35
    else:
        return 0.0
    ts = st.top_share
    if ts > 0.92:
        base *= 0.35
    elif ts > 0.8:
        base *= 0.75
    if st.null_share > 0.5:
        base *= 0.5
    return base


def score(st: Stats, personal: bool = False) -> tuple:
    """(điểm, lý do) của một trường cho việc tự tô."""
    nm = norm(st.field)
    if personal or st.role in NEVER_ROLES:
        return 0.0, "trường cá nhân / định danh / tọa độ — không tô theo"
    if nm in _ID_NAMES or nm.startswith("shape"):
        return 0.0, "trường mã hệ thống / hình học"
    w = ROLE_W.get(st.role, 0.3 if st.vkind == "text" else 0.25)
    inf = info_score(st)
    parts = [ROLE_NAMES.get(st.role, "trường không rõ vai trò").lower() if st.role else "trường không rõ vai trò",
             f"{st.distinct} giá trị khác nhau"]
    if st.nonnull:
        parts.append(f"nhiều nhất chiếm {round(100 * st.top_share)} %")
    if st.nulls:
        parts.append(f"{round(100 * st.null_share)} % trống")
    return round(w * inf, 4), "; ".join(parts)


def rank(stats: list, personal: set | None = None) -> list:
    """[Cand] xếp điểm giảm dần (điểm 0 bỏ)."""
    personal = personal or set()
    out = []
    for st in stats:
        sc, why = score(st, st.field in personal)
        if sc <= 0:
            continue
        mode = "range" if (st.vkind in ("num", "year") and (st.distinct > (YEAR_VALUE_MAX if st.vkind == "year"
                                                                            else MAX_CATS)
                                                             or (st.role in CONT_ROLES and st.distinct > 6))) else "value"
        n_cls = min(st.distinct, MAX_CATS) if mode == "value" else 5
        role = ROLE_NAMES.get(st.role, "")
        label = f"{role} ({st.field})" if role and norm(role) != norm(st.field) else st.field
        label += f" · {n_cls} nhóm" if mode == "value" else " · theo khoảng"
        out.append(Cand(st.field, st.role, sc, st.distinct, mode, label, why))
    out.sort(key=lambda c: (-c.score, abs(min(c.distinct, 30) - 6), c.field))
    return out


def best(cands: list, min_score: float = AUTO_MIN):
    return cands[0] if cands and cands[0].score >= min_score else None


# ================================================================== bảng số liệu (xem trước, sao chép)
def pct_basis(p: Plan) -> str:
    """Cột % của bảng nhóm tính theo gì: 'area' (lớp vùng có diện tích), 'length' (lớp đường), 'count' (còn lại).
    theo diện tích / chiều dài như bảng tổng hợp lô đang chọn (người làm rừng đọc % là % diện tích)."""
    allc = p.classes + ([p.other] if p.other is not None else [])
    if p.has_size and p.geom in ("polygon", "line") and sum(c.size for c in allc) > 0:
        return "area" if p.geom == "polygon" else "length"
    return "count"


def pct_title(p: Plan) -> str:
    return {"area": "% diện tích", "length": "% chiều dài"}.get(pct_basis(p), "% số lô")


def pct_word(p: Plan) -> str:
    return {"area": "diện tích", "length": "chiều dài"}.get(pct_basis(p), "số lô")


def table_rows(p: Plan) -> list:
    """[(màu, nhóm, số lô, cỡ, %)] — cỡ: ha (vùng) / km (đường) / None; % theo pct_basis (diện tích khi có)."""
    allc = p.classes + ([p.other] if p.other is not None else [])
    basis = pct_basis(p)
    tot = sum(c.size for c in allc) if basis != "count" else sum(c.count for c in allc)
    rows = []
    for c in p.classes + ([p.other] if p.other is not None and p.other.count else []):
        size = None
        if p.has_size:
            size = c.size / 1e4 if p.geom == "polygon" else c.size / 1e3
        part = c.size if basis != "count" else c.count
        rows.append((c.color, c.label, c.count, size, (100.0 * part / tot) if tot else 0.0))
    return rows


def _tsv_row(vals) -> str:
    """One line for pasting into a spreadsheet: values must not start a new cell, a new line or a formula."""
    return "\t".join(SAFE.cell(" ".join(re.split(r"[\t\r\n]+", str(v)))) for v in vals)


def table_tsv(p: Plan, layer_name: str = "") -> str:
    unit = "Diện tích (ha)" if p.geom == "polygon" else "Chiều dài (km)"
    head = [_tsv_row([f"Tô màu theo {p.title}" + (f" — lớp “{layer_name}”" if layer_name else "")]),
            _tsv_row(["Nhóm", "Số lô" if p.geom == "polygon" else "Số đối tượng"] + ([unit] if p.has_size else []) +
                     [f"Tỷ lệ {pct_word(p)} (%)"])]
    for _col, lab, cnt, size, pct in table_rows(p):
        row = [lab, str(cnt)] + ([fmt_vn(size or 0.0, 4, trim=False)] if p.has_size else []) + [fmt_vn(pct, 1, trim=False)]
        head.append(_tsv_row(row))
    return "\n".join(head)
