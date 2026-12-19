"""Màu viền tự động cho lớp: bảng màu dễ phân biệt, chọn màu xa nhất với các lớp đang hiện (ΔE2000).

- Hai bảng 12 màu: SÁNG (đặt trên nền ảnh vệ tinh / nền tối — vàng, xanh lơ, hồng tím… nổi trên rừng xanh, đất nâu)
  và ĐẬM (đặt trên nền sáng — OSM, giấy trắng). Kèm 3 kiểu nét (liền, gạch, chấm) → 36 tổ hợp: hết màu mới dùng nét.
- Chọn màu: lấy màu trong bảng có khoảng cách nhỏ nhất tới các màu đang dùng là LỚN NHẤT (ΔE2000, CIE 2000) — hai lớp
  cạnh nhau không ra hai màu na ná.
Không phụ thuộc QGIS.
"""
from __future__ import annotations

import math

# (mã màu, tên) — thứ tự là thứ tự ưu tiên khi các màu cách đều nhau
BRIGHT = (("#ffff00", "Vàng"), ("#00e5ff", "Xanh lơ"), ("#ff40ff", "Hồng tím"), ("#ff3d00", "Đỏ cam"),
          ("#ffffff", "Trắng"), ("#76ff03", "Xanh nõn"), ("#ffab00", "Hổ phách"), ("#448aff", "Xanh dương sáng"),
          ("#ff80ab", "Hồng"), ("#b388ff", "Tím nhạt"), ("#1de9b6", "Ngọc"), ("#ffd180", "Cam nhạt"))
DARK = (("#d50000", "Đỏ"), ("#2962ff", "Xanh dương"), ("#00a152", "Xanh lá"), ("#aa00ff", "Tím"),
        ("#ff6d00", "Cam đậm"), ("#00838f", "Xanh cổ vịt"), ("#c51162", "Hồng đậm"), ("#3e2723", "Nâu đen"),
        ("#827717", "Ô liu"), ("#0d47a1", "Xanh tím than"), ("#6a1b9a", "Tím than"), ("#795548", "Nâu"))
DASHES = ("solid", "dash", "dot")
DASH_NAMES = {"solid": "nét liền", "dash": "nét gạch", "dot": "nét chấm"}
PALETTES = {"bright": BRIGHT, "dark": DARK}


def hex_rgb(h: str) -> tuple[int, int, int]:
    h = (h or "#000000").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) >= 8:  # #aarrggbb của Qt → bỏ kênh alpha
        h = h[-6:]
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgb_hex(r: int, g: int, b: int) -> str:
    return f"#{int(r):02x}{int(g):02x}{int(b):02x}"


def _lin(c: float) -> float:
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def rgb_lab(rgb) -> tuple[float, float, float]:
    """sRGB (0–255) → CIELAB, chuẩn trắng D65."""
    r, g, b = (_lin(x) for x in rgb)
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = (0.2126729 * r + 0.7151522 * g + 0.0721750 * b) / 1.00000
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116

    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def lab_rgb(lab) -> tuple[int, int, int]:
    """CIELAB (D65) → sRGB 0–255 (ngược của rgb_lab; màu ngoài gam sRGB bị kẹp về biên). 2.0.1: nội suy dải màu."""
    L, a, b = lab
    fy = (L + 16) / 116
    fx = fy + a / 500
    fz = fy - b / 200

    def finv(t):
        t3 = t ** 3
        return t3 if t3 > 216 / 24389 else (116 * t - 16) / (24389 / 27)

    x, y, z = finv(fx) * 0.95047, finv(fy) * 1.0, finv(fz) * 1.08883
    rl = 3.2404542 * x - 1.5371385 * y - 0.4985314 * z
    gl = -0.9692660 * x + 1.8760108 * y + 0.0415560 * z
    bl = 0.0556434 * x - 0.2040259 * y + 1.0572252 * z

    def gam(c):
        c = max(0.0, min(1.0, c))
        return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055

    return tuple(int(round(gam(c) * 255)) for c in (rl, gl, bl))


def delta_e2000(lab1, lab2) -> float:
    """CIEDE2000 (Sharma, Wu, Dalal 2005)."""
    L1, a1, b1 = lab1
    L2, a2, b2 = lab2
    C1, C2 = math.hypot(a1, b1), math.hypot(a2, b2)
    Cb = (C1 + C2) / 2
    G = 0.5 * (1 - math.sqrt(Cb ** 7 / (Cb ** 7 + 25 ** 7))) if Cb > 0 else 0.0
    a1p, a2p = (1 + G) * a1, (1 + G) * a2
    C1p, C2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360 if C1p else 0.0
    h2p = math.degrees(math.atan2(b2, a2p)) % 360 if C2p else 0.0
    dLp = L2 - L1
    dCp = C2p - C1p
    if C1p * C2p == 0:
        dhp = 0.0
    else:
        dhp = h2p - h1p
        if dhp > 180:
            dhp -= 360
        elif dhp < -180:
            dhp += 360
    dHp = 2 * math.sqrt(C1p * C2p) * math.sin(math.radians(dhp) / 2)
    Lbp = (L1 + L2) / 2
    Cbp = (C1p + C2p) / 2
    if C1p * C2p == 0:
        hbp = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        hbp = (h1p + h2p) / 2
    elif h1p + h2p < 360:
        hbp = (h1p + h2p + 360) / 2
    else:
        hbp = (h1p + h2p - 360) / 2
    T = (1 - 0.17 * math.cos(math.radians(hbp - 30)) + 0.24 * math.cos(math.radians(2 * hbp))
         + 0.32 * math.cos(math.radians(3 * hbp + 6)) - 0.20 * math.cos(math.radians(4 * hbp - 63)))
    dtheta = 30 * math.exp(-(((hbp - 275) / 25) ** 2))
    Rc = 2 * math.sqrt(Cbp ** 7 / (Cbp ** 7 + 25 ** 7)) if Cbp > 0 else 0.0
    Sl = 1 + (0.015 * (Lbp - 50) ** 2) / math.sqrt(20 + (Lbp - 50) ** 2)
    Sc = 1 + 0.045 * Cbp
    Sh = 1 + 0.015 * Cbp * T
    Rt = -math.sin(math.radians(2 * dtheta)) * Rc
    return math.sqrt((dLp / Sl) ** 2 + (dCp / Sc) ** 2 + (dHp / Sh) ** 2 + Rt * (dCp / Sc) * (dHp / Sh))


def delta(h1: str, h2: str) -> float:
    return delta_e2000(rgb_lab(hex_rgb(h1)), rgb_lab(hex_rgb(h2)))


def pick(used: list, palette: str = "bright", used_dashes: list | None = None) -> tuple[str, str]:
    """(màu, kiểu nét) cho lớp mới.

    used: màu viền các lớp đang hiện (#rrggbb); used_dashes: kiểu nét tương ứng (cùng độ dài, có thể None).
    Còn màu “xa” (ΔE ≥ 12 với mọi màu đang dùng) → nét liền, màu xa nhất. Hết màu → tổ hợp (màu, nét) chưa dùng có màu
    xa nhất; dùng hết 36 tổ hợp → quay vòng theo số lớp."""
    pal = [h for h, _n in PALETTES.get(palette, BRIGHT)]
    used = [u.lower() for u in used if u]
    dashes = list(used_dashes or [])
    dashes += ["solid"] * (len(used) - len(dashes))
    if not used:
        return pal[0], "solid"
    labs_used = [rgb_lab(hex_rgb(u)) for u in used]

    def score(h):
        lh = rgb_lab(hex_rgb(h))
        return min(delta_e2000(lh, lu) for lu in labs_used)

    best = max(pal, key=lambda h: (score(h), -pal.index(h)))
    if score(best) >= 12:
        return best, "solid"
    taken = {(u, d) for u, d in zip(used, dashes)}
    for d in DASHES:
        free = [h for h in pal if (h, d) not in taken]
        if free:
            # màu xa nhất với các lớp cùng kiểu nét
            same = [rgb_lab(hex_rgb(u)) for u, dd in zip(used, dashes) if dd == d]
            if not same:
                return free[0], d

            def sc(h, same=same):
                lh = rgb_lab(hex_rgb(h))
                return min(delta_e2000(lh, lu) for lu in same)

            return max(free, key=lambda h: (sc(h), -pal.index(h))), d
    n = len(used)
    return pal[n % len(pal)], DASHES[(n // len(pal)) % len(DASHES)]


def name_of(hex_color: str) -> str:
    h = (hex_color or "").lower()
    for pal in (BRIGHT, DARK):
        for c, n in pal:
            if c == h:
                return n
    return h


def contrast_halo(palette: str) -> str:
    """Màu nét lót dưới viền: bảng SÁNG (trên nền ảnh) → lót đen; bảng ĐẬM (trên nền sáng) → lót trắng."""
    return "#000000" if palette == "bright" else "#ffffff"
