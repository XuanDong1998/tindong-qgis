"""Tọa độ: định dạng, đọc chuỗi tọa độ, VN-2000 theo kinh tuyến trục của tỉnh, UTM, MGRS.

- VN-2000: X = hướng Bắc, Y = hướng Đông (thứ tự hồ sơ địa chính); TM-3, k = 0,9999, Y cộng 500 km; chuyển sang
  WGS 84 bằng 7 tham số QĐ 05/2007/QĐ-BTNMT (pipeline PROJ tường minh như mục Trích lục, đã kiểm lệch < 0,1 m).
- Kinh tuyến trục theo tỉnh: bảng Phụ lục 01 TT 26/2024/TT-BTNMT sửa bởi TT 23/2025/TT-BNNMT (core/qa_ref.py).
- MGRS viết theo thuật toán chuẩn (lưới 100 km của UTM, WGS 84), kiểm thử đối chiếu bộ chuyển độc lập.
Phần định dạng và đọc chuỗi không phụ thuộc QGIS; phép chuyển hệ dùng QGIS (PROJ).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from . import num as NUM
from .log import note as _log_note

# Miền giá trị hợp lý trên lãnh thổ Việt Nam (đất liền + đảo gần bờ, có chừa biên)
LAT_RANGE = (7.5, 24.0)
LON_RANGE = (101.5, 118.5)
VN_X_RANGE = (830000.0, 2660000.0)    # X (Bắc) VN-2000 TM-3
VN_Y_RANGE = (300000.0, 700000.0)     # Y (Đông) VN-2000 TM-3 (500 km ± ~1,8°)
FORMATS = {"vn2000": "VN-2000 X (Bắc), Y (Đông)", "dd": "WGS 84 độ thập phân", "dms": "WGS 84 độ-phút-giây",
           "dm": "WGS 84 độ-phút", "utm": "UTM (WGS 84)", "mgrs": "MGRS"}


# ---------------------------------------------------------------- số kiểu Việt Nam / kiểu Anh
def fmt_num(v: float, decimals: int = 3, vn: bool = True, group: bool = True) -> str:
    s = f"{v:,.{decimals}f}" if group else f"{v:.{decimals}f}"
    if vn:
        s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    return s


_NUM_TOKEN = re.compile(r"[-+\u2212]?\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?(?![\d.,])|[-+\u2212]?\d[\d.,']*\d|"
                        r"[-+\u2212]?\d")


def parse_number(s: str, hint: str = "") -> list:
    """Các cách hiểu một chuỗi số; trả [giá trị] theo thứ tự khả dĩ, rỗng nếu không phải số (core/num.candidates)."""
    return NUM.candidates(s, hint)


# ---------------------------------------------------------------- độ-phút-giây
def to_dms(v: float, pos: str, neg: str, sec_dec: int = 2) -> str:
    h = pos if v >= 0 else neg
    a = abs(v)
    d = int(a)
    m_full = (a - d) * 60
    m = int(m_full)
    s = round((m_full - m) * 60, sec_dec)
    if s >= 60:
        s -= 60
        m += 1
    if m >= 60:
        m -= 60
        d += 1
    return f"{d}°{m:02d}'{s:0{3 + sec_dec if sec_dec else 2}.{sec_dec}f}\"{h}"


def to_dm(v: float, pos: str, neg: str, min_dec: int = 4) -> str:
    h = pos if v >= 0 else neg
    a = abs(v)
    d = int(a)
    m = round((a - d) * 60, min_dec)
    if m >= 60:
        m -= 60
        d += 1
    return f"{d}°{m:0{3 + min_dec}.{min_dec}f}'{h}"


def fmt_dd(lat: float, lon: float, d: int = 6) -> str:
    return f"{lat:.{d}f}, {lon:.{d}f}"


def fmt_dms(lat: float, lon: float) -> str:
    return f"{to_dms(lat, 'N', 'S')} {to_dms(lon, 'E', 'W')}"


def fmt_dm(lat: float, lon: float) -> str:
    return f"{to_dm(lat, 'N', 'S')} {to_dm(lon, 'E', 'W')}"


_DMS = re.compile(
    r"([NSEWBĐTnsewbđt])?\s*(-?\d+(?:[.,]\d+)?)\s*(?:°|º|d|độ|\s)\s*(?:(\d+(?:[.,]\d+)?)\s*(?:'|′|’|m|phút|\s)\s*)?"
    r"(?:(\d+(?:[.,]\d+)?)\s*(?:\"|″|''|”|s|giây)?\s*)?([NSEWBĐTnsewbđt])?")


def _hemi(c: str) -> str:
    c = (c or "").upper()
    return {"B": "N", "Đ": "E", "T": "W"}.get(c, c)


_DMS_PLAIN = re.compile(r"([NSEWBĐTnsewbđt])?\s*(\d{1,3})\s+(\d{1,2})\s+(\d{1,2}(?:[.,]\d+)?)"
                        r"(?:\s*([NSEWBĐTnsewbđt])(?![\w]))?")


def _dms_plain(text: str):
    """'N21 02 03.5 E105 51 20' / '21 02 03 N 105 51 20 E' (không ký hiệu độ, có chữ N/E) → (vĩ độ, kinh độ)."""
    ms = list(_DMS_PLAIN.finditer(text))
    if len(ms) != 2 or not all((m.group(1) or m.group(5)) for m in ms):
        return None
    vals = []
    for m in ms:
        v = int(m.group(2)) + int(m.group(3)) / 60 + float(m.group(4).replace(",", ".")) / 3600
        h = _hemi(m.group(1) or m.group(5))
        vals.append((-v if h in ("S", "W") else v, h))
    (a, ha), (b, hb) = vals
    if ha in ("E", "W") or hb in ("N", "S"):
        a, b = b, a
    return a, b


def parse_dms_pair(text: str):
    """'21°02'03"N 105°51'20"E', 'N21 02 03 E105 51 20', '21°02.05'N, 105°51.33'E' → (vĩ độ, kinh độ) hoặc None."""
    t = text.replace("’’", '"').replace("''", '"').replace(",", " ") if re.search(r"[°º'′\"″]|độ", text) else None
    if t is None:
        return _dms_plain(text)
    vals = []
    for m in _DMS.finditer(t):
        if m.group(2) is None:
            continue
        d = float(m.group(2).replace(",", "."))
        mi = float(m.group(3).replace(",", ".")) if m.group(3) else 0.0
        se = float(m.group(4).replace(",", ".")) if m.group(4) else 0.0
        v = abs(d) + mi / 60.0 + se / 3600.0
        h = _hemi(m.group(1) or m.group(5) or "")
        if d < 0 or h in ("S", "W"):
            v = -v
        vals.append((v, h))
        if len(vals) == 2:
            break
    if len(vals) != 2:
        return None
    (a, ha), (b, hb) = vals
    if ha in ("E", "W") or hb in ("N", "S"):
        a, b = b, a
    elif not ha and not hb and abs(a) > abs(b):  # không ghi N/E: số lớn là kinh độ
        a, b = b, a
    return a, b


# ---------------------------------------------------------------- UTM / MGRS (WGS 84) — công thức chuẩn
_A = 6378137.0
_F = 1 / 298.257223563
_K0 = 0.9996
_E2 = _F * (2 - _F)
_EP2 = _E2 / (1 - _E2)


def utm_zone(lon: float, lat: float = 0.0) -> int:
    z = int((lon + 180) // 6) + 1
    if 56 <= lat < 64 and 3 <= lon < 12:
        z = 32
    return max(1, min(60, z))


def latlon_to_utm(lat: float, lon: float, zone: int | None = None) -> tuple[int, str, float, float]:
    """(múi, 'N'|'S', Đông, Bắc) — công thức Krüger bậc 6 rút gọn (sai số < 1 mm trong múi)."""
    zone = zone or utm_zone(lon, lat)
    lon0 = math.radians((zone - 1) * 6 - 180 + 3)
    phi, lam = math.radians(lat), math.radians(lon)
    n = _F / (2 - _F)
    A = _A / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    alpha = (n / 2 - 2 * n ** 2 / 3 + 5 * n ** 3 / 16 + 41 * n ** 4 / 180,
             13 * n ** 2 / 48 - 3 * n ** 3 / 5 + 557 * n ** 4 / 1440,
             61 * n ** 3 / 240 - 103 * n ** 4 / 140,
             49561 * n ** 4 / 161280)
    e = math.sqrt(_E2)
    t = math.sinh(math.atanh(math.sin(phi)) - e * math.atanh(e * math.sin(phi)))
    xi_p = math.atan2(t, math.cos(lam - lon0))
    eta_p = math.atanh(math.sin(lam - lon0) / math.sqrt(1 + t * t))
    xi, eta = xi_p, eta_p
    for j, a in enumerate(alpha, 1):
        xi += a * math.sin(2 * j * xi_p) * math.cosh(2 * j * eta_p)
        eta += a * math.cos(2 * j * xi_p) * math.sinh(2 * j * eta_p)
    E = 500000 + _K0 * A * eta
    N = _K0 * A * xi
    hemi = "N" if lat >= 0 else "S"
    if lat < 0:
        N += 10000000
    return zone, hemi, E, N


def utm_to_latlon(zone: int, hemi: str, E: float, N: float) -> tuple[float, float]:
    n = _F / (2 - _F)
    A = _A / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    beta = (n / 2 - 2 * n ** 2 / 3 + 37 * n ** 3 / 96 - n ** 4 / 360,
            n ** 2 / 48 + n ** 3 / 15 - 437 * n ** 4 / 1440,
            17 * n ** 3 / 480 - 37 * n ** 4 / 840,
            4397 * n ** 4 / 161280)
    delta = (2 * n - 2 * n ** 2 / 3 - 2 * n ** 3 + 116 * n ** 4 / 45,
             7 * n ** 2 / 3 - 8 * n ** 3 / 5 - 227 * n ** 4 / 45,
             56 * n ** 3 / 15 - 136 * n ** 4 / 35,
             4279 * n ** 4 / 630)
    x = E - 500000
    y = N - (10000000 if hemi.upper() == "S" else 0)
    xi = y / (_K0 * A)
    eta = x / (_K0 * A)
    xi_p, eta_p = xi, eta
    for j, b in enumerate(beta, 1):
        xi_p -= b * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
        eta_p -= b * math.cos(2 * j * xi) * math.sinh(2 * j * eta)
    chi = math.asin(math.sin(xi_p) / math.cosh(eta_p))
    phi = chi
    for j, d in enumerate(delta, 1):
        phi += d * math.sin(2 * j * chi)
    lon0 = math.radians((zone - 1) * 6 - 180 + 3)
    lam = lon0 + math.atan2(math.sinh(eta_p), math.cos(xi_p))
    return math.degrees(phi), math.degrees(lam)


_BANDS = "CDEFGHJKLMNPQRSTUVWX"
_COLS = ("ABCDEFGH", "JKLMNPQR", "STUVWXYZ")
_ROWS = "ABCDEFGHJKLMNPQRSTUV"


def lat_band(lat: float) -> str:
    if lat >= 72:
        return "X"
    i = int((lat + 80) // 8)
    return _BANDS[max(0, min(len(_BANDS) - 1, i))]


def to_mgrs(lat: float, lon: float, precision: int = 5, spaced: bool = True) -> str:
    zone, _h, E, N = latlon_to_utm(lat, lon)
    band = lat_band(lat)
    col = _COLS[(zone - 1) % 3][int(E // 100000) - 1]
    row = _ROWS[(int(N // 100000) + (5 if zone % 2 == 0 else 0)) % 20]
    div = 10 ** (5 - precision)
    e = int(E % 100000) // div
    n = int(N % 100000) // div
    if spaced:
        return f"{zone}{band} {col}{row} {e:0{precision}d} {n:0{precision}d}"
    return f"{zone}{band}{col}{row}{e:0{precision}d}{n:0{precision}d}"


_MGRS = re.compile(r"^\s*(\d{1,2})\s*([C-HJ-NP-X])\s*([A-HJ-NP-Z])([A-HJ-NP-V])\s*(\d+)\s*(\d*)\s*$", re.I)


def parse_mgrs(s: str):
    """'48QWJ 85123 25456' / '48QWJ8512325456' → (vĩ độ, kinh độ) của tâm ô (theo độ chính xác ghi)."""
    m = _MGRS.match(s.replace(" ", " "))
    if not m:
        return None
    zone, band, col, row = int(m.group(1)), m.group(2).upper(), m.group(3).upper(), m.group(4).upper()
    digits = m.group(5) + m.group(6)
    if len(digits) % 2 or len(digits) > 10:
        return None
    p = len(digits) // 2
    e_d, n_d = (int(digits[:p]) if p else 0), (int(digits[p:]) if p else 0)
    scale = 10 ** (5 - p)
    cols = _COLS[(zone - 1) % 3]
    if col not in cols:
        return None
    E = (cols.index(col) + 1) * 100000 + e_d * scale + scale / 2
    r = _ROWS.index(row) - (5 if zone % 2 == 0 else 0)
    n100 = r % 20
    band_lat = -80 + _BANDS.index(band) * 8
    _z, _h, _e, n_min = latlon_to_utm(band_lat, (zone - 1) * 6 - 180 + 3, zone)
    N = n100 * 100000 + n_d * scale + scale / 2
    while N < n_min - 100000:
        N += 2000000
    return utm_to_latlon(zone, "N" if band >= "N" else "S", E, N)


_UTM = re.compile(r"(?:utm\s*)?(\d{1,2})\s*([C-HJ-NP-XNSns])?\s*[ ,;:]+\s*(?:E\s*[:=]?\s*)?([\d.,' ]{5,})\s*[ ,;:]+\s*"
                  r"(?:N\s*[:=]?\s*)?([\d.,' ]{6,})", re.I)


# ---------------------------------------------------------------- chuỗi bất kỳ → các cách hiểu
@dataclass
class Guess:
    kind: str                  # 'wgs' | 'vn2000' | 'utm' | 'mgrs'
    lat: float | None = None
    lon: float | None = None
    x: float | None = None     # VN-2000: X (Bắc)
    y: float | None = None     # VN-2000: Y (Đông)
    zone: int = 0
    desc: str = ""
    score: float = 0.0
    extra: dict = field(default_factory=dict)


def _in(v, rng) -> bool:
    return rng[0] <= v <= rng[1]


def numbers_in(text: str) -> list:
    """[(chuỗi số, [cách hiểu])] theo thứ tự xuất hiện."""
    out = []
    for m in _NUM_TOKEN.finditer(text):
        tok = m.group(0).strip()
        vals = parse_number(tok)
        if vals:
            out.append((tok, vals))
    return out


def _pairs_from_numbers(nums: list) -> list:
    """Cặp số khả dĩ: 2 số đầu; cũng thử tách ‘21,0345, 105,8512’ thành 2 số có dấu phẩy thập phân."""
    if len(nums) >= 2:
        return [(nums[0][1], nums[1][1])]
    return []


def parse(text: str) -> list:
    """Đọc một chuỗi tọa độ bạn dán vào → [Guess] xếp theo độ khả dĩ (cao trước)."""
    t = (text or "").strip()
    if not t:
        return []
    out: list = []
    # MGRS
    mg = parse_mgrs(t)
    if mg:
        out.append(Guess("mgrs", lat=mg[0], lon=mg[1], desc="MGRS", score=0.95))
    # độ-phút-giây
    dms = parse_dms_pair(t)
    if dms and _in(dms[0], (-90, 90)) and _in(dms[1], (-180, 180)):
        sc = 0.95 if (_in(dms[0], LAT_RANGE) and _in(dms[1], LON_RANGE)) else 0.6
        out.append(Guess("wgs", lat=dms[0], lon=dms[1], desc="WGS 84 độ-phút-giây", score=sc))
    # UTM có ghi múi
    mu = _UTM.search(t) if re.search(r"utm|\b4[89]\s*[NnPQpq]?\b", t, re.I) else None
    if mu:
        e_vals = parse_number(mu.group(3))
        n_vals = parse_number(mu.group(4))
        zone = int(mu.group(1))
        if e_vals and n_vals and 1 <= zone <= 60:
            E, N = e_vals[0], n_vals[0]
            g2 = (mu.group(2) or "N").upper()
            hemi = "S" if (g2 == "S" or (g2 in _BANDS and g2 < "N")) else "N"
            if 100000 <= E <= 900000 and 0 <= N <= 10000000:
                la, lo = utm_to_latlon(zone, hemi, E, N)
                out.append(Guess("utm", lat=la, lon=lo, zone=zone, desc=f"UTM {zone}{hemi}", score=0.9))
    # X=…, Y=… (VN-2000 có nhãn)
    mx = re.search(r"\bX\s*[:=]?\s*([-\d.,'  ]+?)\s*(?:m\b)?\s*[;,]?\s*\bY\s*[:=]?\s*([-\d.,'  ]+)", t, re.I)
    if mx:
        xs, ys = parse_number(mx.group(1).strip(" ,;")), parse_number(mx.group(2).strip(" ,;"))
        for X in xs:
            for Y in ys:
                if _in(X, VN_X_RANGE) and _in(Y, VN_Y_RANGE):
                    out.append(Guess("vn2000", x=X, y=Y, desc="VN-2000 (X Bắc, Y Đông)", score=0.97))
                elif _in(Y, VN_X_RANGE) and _in(X, VN_Y_RANGE):
                    out.append(Guess("vn2000", x=Y, y=X, desc="VN-2000 — X/Y ghi đảo, đã đổi lại", score=0.7,
                                     extra={"swapped": True}))
    # hai số trần
    if not out or all(g.kind not in ("vn2000",) for g in out):
        nums = numbers_in(re.sub(r"(?<=\d),\s+(?=\d)", " ; ", t))
        for a_vals, b_vals in _pairs_from_numbers(nums):
            for a in a_vals:
                for b in b_vals:
                    if _in(a, LAT_RANGE) and _in(b, LON_RANGE):
                        out.append(Guess("wgs", lat=a, lon=b, desc="WGS 84 vĩ độ, kinh độ", score=0.9))
                    elif _in(b, LAT_RANGE) and _in(a, LON_RANGE):
                        out.append(Guess("wgs", lat=b, lon=a, desc="WGS 84 kinh độ, vĩ độ", score=0.85))
                    elif _in(a, VN_X_RANGE) and _in(b, VN_Y_RANGE):
                        out.append(Guess("vn2000", x=a, y=b, desc="VN-2000 (X Bắc, Y Đông)", score=0.88))
                    elif _in(b, VN_X_RANGE) and _in(a, VN_Y_RANGE):
                        out.append(Guess("vn2000", x=b, y=a, desc="VN-2000 — ghi Đông trước, Bắc sau", score=0.8,
                                         extra={"swapped": True}))
                    elif 100000 <= a <= 900000 and 900000 <= b <= 2700000:
                        out.append(Guess("utm", desc="UTM (chưa rõ múi 48 hay 49)", x=b, y=a, score=0.5))
    # bỏ trùng, xếp
    seen, uniq = set(), []
    for g in sorted(out, key=lambda g: -g.score):
        key = (g.kind, round(g.lat or 0, 7), round(g.lon or 0, 7), round(g.x or 0, 3), round(g.y or 0, 3))
        if key not in seen:
            seen.add(key)
            uniq.append(g)
    return uniq


# ---------------------------------------------------------------- VN-2000 ↔ WGS 84 (QGIS / PROJ)
_XF: dict = {}


def tm3_crs(ktt: float):
    from qgis.core import QgsCoordinateReferenceSystem

    from ..core.geomutil import VN2000_TM3, VN2000_TOWGS84

    code = next((c for c, k in VN2000_TM3.items() if abs(k - ktt) < 1e-9), None)
    if code is not None:
        crs = QgsCoordinateReferenceSystem(f"EPSG:{code}")
        if crs.isValid():
            return crs
    x, y, z, rx, ry, rz, s = VN2000_TOWGS84
    pv = ",".join(repr(v) for v in (x, y, z, -rx, -ry, -rz, s))
    return QgsCoordinateReferenceSystem.fromProj(f"+proj=tmerc +lat_0=0 +lon_0={ktt:g} +k=0.9999 +x_0=500000 +y_0=0 "
                                                 f"+ellps=WGS84 +towgs84={pv} +units=m +no_defs")


def _xf(ktt: float):
    key = round(float(ktt), 6)
    if key not in _XF:
        from ..core.geomutil import LonLat

        _XF[key] = LonLat(tm3_crs(ktt))
    return _XF[key]


def vn2000_to_wgs(x_north: float, y_east: float, ktt: float) -> tuple[float, float]:
    """VN-2000 (X Bắc, Y Đông) → (vĩ độ, kinh độ) WGS 84."""
    lon, lat = _xf(ktt)(y_east, x_north)
    return lat, lon


def wgs_to_vn2000(lat: float, lon: float, ktt: float) -> tuple[float, float]:
    """(vĩ độ, kinh độ) WGS 84 → VN-2000 (X Bắc, Y Đông) theo kinh tuyến trục ktt."""
    from qgis.core import Qgis, QgsPointXY

    t = _xf(ktt).xf
    try:
        p = t.transform(QgsPointXY(lon, lat), Qgis.TransformDirection.Reverse)
    except AttributeError:
        from qgis.core import QgsCoordinateTransform

        p = t.transform(QgsPointXY(lon, lat), QgsCoordinateTransform.TransformDirection.ReverseTransform)
    return p.y(), p.x()


def all_ktt() -> list:
    """[(kinh tuyến trục, 'tỉnh A, tỉnh B')] theo bảng TT 23/2025."""
    from .qa_ref import KTT

    names = province_names()
    by = {}
    for k, vals in KTT.items():
        for v in vals:
            by.setdefault(v, []).append(names.get(k, k))
    return sorted((v, ", ".join(sorted(p))) for v, p in by.items())


def province_names() -> dict:
    return {"laichau": "Lai Châu", "dienbien": "Điện Biên", "sonla": "Sơn La", "angiang": "An Giang",
            "camau": "Cà Mau", "laocai": "Lào Cai", "nghean": "Nghệ An", "phutho": "Phú Thọ",
            "thanhhoa": "Thanh Hóa", "dongthap": "Đồng Tháp", "cantho": "Cần Thơ", "hanoi": "Hà Nội",
            "ninhbinh": "Ninh Bình", "tuyenquang": "Tuyên Quang", "haiphong": "Hải Phòng", "hatinh": "Hà Tĩnh",
            "bacninh": "Bắc Ninh", "hungyen": "Hưng Yên", "tayninh": "Tây Ninh", "vinhlong": "Vĩnh Long",
            "caobang": "Cao Bằng", "hochiminh": "TP. Hồ Chí Minh", "dongnai": "Đồng Nai", "quangtri": "Quảng Trị",
            "thainguyen": "Thái Nguyên", "hue": "Huế", "langson": "Lạng Sơn", "quangngai": "Quảng Ngãi",
            "quangninh": "Quảng Ninh", "danang": "Đà Nẵng", "lamdong": "Lâm Đồng", "khanhhoa": "Khánh Hòa",
            "gialai": "Gia Lai", "daklak": "Đắk Lắk"}


def fmt_ktt(v: float) -> str:
    d = int(v)
    m = round((v - d) * 60)
    return f"{d}°{m:02d}′"


def ktt_choice(province: str | None, lon: float, preferred: float | None = None) -> tuple[float, list]:
    """(kinh tuyến trục dùng, [các kinh tuyến trục của tỉnh]). Tỉnh có nhiều kinh tuyến trục: ưu tiên `preferred`
    (kinh tuyến của hệ tọa độ project / lớp), không thì cái gần kinh độ điểm nhất. Không rõ tỉnh (chưa nạp ranh):
    kinh tuyến trục của project nếu điểm nằm trong múi 3° của nó, không thì kinh tuyến trục gần nhất trong bảng."""
    from .qa_ref import ktt_for

    lst = ktt_for(province) if province else []
    if not lst:
        if preferred is not None and abs(float(preferred) - lon) <= 1.5:
            return float(preferred), []      # chưa có ranh tỉnh: theo hệ VN-2000 của project (điểm trong múi của nó)
        allv = sorted({v for v, _p in all_ktt()})
        best = min(allv, key=lambda v: abs(v - lon)) if allv else round(lon * 4) / 4
        return best, []
    if preferred is not None and any(abs(preferred - v) < 1e-6 for v in lst):
        return preferred, lst
    return min(lst, key=lambda v: abs(v - lon)), lst


def province_at(lon: float, lat: float, index=None) -> tuple[str | None, str | None]:
    """(tên xã có tiền tố, tên tỉnh) tại điểm theo ranh xã / tỉnh đã nạp; None nếu chưa có ranh."""
    try:
        if index is None:
            from ..ui import admin_service as AS

            svc = AS.instance()
            index = svc.index if svc is not None else None
        if index is None or not index.ready:
            return None, None
        from .admin_index import XA

        u = index.units_at([(lon, lat)], XA)[0]
        if u is None:
            return None, None
        return u.label(), u.province
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.coords:province_at", _td_e)
        return None, None


def all_formats(lat: float, lon: float, ktt: float | None = None, vn: bool = True) -> dict:
    """{khóa định dạng: chuỗi} cho một điểm WGS 84."""
    out = {"dd": fmt_dd(lat, lon), "dms": fmt_dms(lat, lon), "dm": fmt_dm(lat, lon)}
    z, h, E, N = latlon_to_utm(lat, lon)
    out["utm"] = f"{z}{h} {fmt_num(E, 2, vn)} {fmt_num(N, 2, vn)}"
    out["mgrs"] = to_mgrs(lat, lon)
    if ktt is not None:
        X, Y = wgs_to_vn2000(lat, lon, ktt)
        out["vn2000"] = f"X = {fmt_num(X, 3, vn)}  Y = {fmt_num(Y, 3, vn)}"
        out["_X"], out["_Y"] = X, Y
    return out


def copy_text(key: str, lat: float, lon: float, ktt: float | None = None, vn: bool = True) -> str:
    """Chuỗi chép ra clipboard theo định dạng (dạng gọn, dán được vào Excel / ô tìm)."""
    if key == "vn2000" and ktt is not None:
        X, Y = wgs_to_vn2000(lat, lon, ktt)
        return f"{fmt_num(X, 3, vn, False)}\t{fmt_num(Y, 3, vn, False)}"
    if key == "dd":
        return fmt_dd(lat, lon)
    if key == "dms":
        return fmt_dms(lat, lon)
    if key == "dm":
        return fmt_dm(lat, lon)
    if key == "utm":
        z, h, E, N = latlon_to_utm(lat, lon)
        return f"{z}{h} {E:.2f} {N:.2f}"
    if key == "mgrs":
        return to_mgrs(lat, lon)
    return fmt_dd(lat, lon)


def external_links(lat: float, lon: float) -> dict:
    """Liên kết mở đúng điểm (chỉ mở trang, không tải ảnh)."""
    return {"Google Maps": f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lon:.6f}",
            "Google Earth": f"https://earth.google.com/web/@{lat:.6f},{lon:.6f},300a,800d,35y,0h,0t,0r",
            "OpenStreetMap": f"https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lon:.6f}#map=17/{lat:.6f}/{lon:.6f}"}
