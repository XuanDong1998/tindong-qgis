"""Góc – cạnh — lõi thuần Python: góc phương vị, đổi độ ↔ độ-phút-giây, dựng đường chuyền từ góc và
cạnh, sai số khép, bình sai theo chiều dài cạnh, bảng cạnh của một vòng đỉnh.

Quy ước: tọa độ phẳng (E = Đông, N = Bắc), mét. Góc phương vị tính từ hướng Bắc của lưới tọa độ, theo chiều kim đồng hồ,
0° ≤ α < 360°. Đây là phương vị LƯỚI (trên mặt phẳng chiếu VN-2000), không phải phương vị thực hay phương vị từ."""
from __future__ import annotations

import math
import re


class CogoError(ValueError):
    pass


def azimuth_deg(e1: float, n1: float, e2: float, n2: float) -> float:
    if e1 == e2 and n1 == n2:
        return 0.0
    return math.degrees(math.atan2(e2 - e1, n2 - n1)) % 360.0


def dms(deg: float, nd: int = 0) -> str:
    """123.4567 → 123°27′24″ (làm tròn giây, có nhớ sang phút / độ; 360° quay về 0°)."""
    total = round((float(deg) % 360.0) * 3600.0, nd)
    if total >= 360 * 3600:
        total -= 360 * 3600
    d = int(total // 3600)
    m = int((total - d * 3600) // 60)
    s = total - d * 3600 - m * 60
    sec = f"{s:0{3 + nd if nd else 2}.{nd}f}".replace(".", ",")
    return f"{d}°{m:02d}′{sec}″"


_NUM = r"[-+]?\d+(?:[.,]\d+)?"
_DMS = re.compile(rf"^\s*({_NUM})\s*(?:°|º|d|độ|\s|-|:)\s*({_NUM})?\s*(?:'|′|m|phút|\s|-|:)?\s*({_NUM})?\s*(?:\"|″|''|s|giây)?\s*$", re.I)


def parse_angle(text) -> float:
    """'123,5' · '123.5' · '123°30′15″' · '123 30 15' · '123-30-15' · '123d30m15s' → độ thập phân."""
    if isinstance(text, (int, float)):
        return float(text)
    t = str(text or "").strip()
    if not t:
        raise CogoError("góc để trống")
    try:
        return float(t.replace(",", "."))
    except ValueError:
        pass
    m = _DMS.match(t)
    if not m:
        raise CogoError(f"không đọc được góc “{t}”")
    d = float(m.group(1).replace(",", "."))
    mi = float((m.group(2) or "0").replace(",", "."))
    s = float((m.group(3) or "0").replace(",", "."))
    if mi < 0 or s < 0 or mi >= 60 or s >= 60:
        raise CogoError(f"phút / giây của góc “{t}” phải từ 0 đến dưới 60")
    sign = -1.0 if t.lstrip().startswith("-") else 1.0
    return sign * (abs(d) + mi / 60.0 + s / 3600.0)


def parse_number(text) -> float:
    t = str(text if text is not None else "").strip().replace(" ", "")
    if not t:
        raise CogoError("ô số để trống")
    if "," in t and "." in t:                      # 1.234,56 hoặc 1,234.56 → bỏ dấu nhóm
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    else:
        t = t.replace(",", ".")
    try:
        return float(t)
    except ValueError as e:
        raise CogoError(f"không đọc được số “{text}”") from e


def parse_legs(text: str) -> list:
    """Chữ dán từ Excel / gõ tay: mỗi dòng “góc <tab hoặc ;> cạnh”. Trả [(góc độ, cạnh m)]; lỗi ghi số dòng."""
    out = []
    for i, line in enumerate(str(text or "").splitlines(), 1):
        if not line.strip():
            continue
        parts = [p for p in re.split(r"[\t;|]", line) if p.strip()]
        if len(parts) < 2:
            parts = line.rsplit(None, 1)
        if len(parts) < 2:
            raise CogoError(f"dòng {i}: cần hai ô góc và cạnh")
        try:
            a, d = parse_angle(parts[0]), parse_number(parts[-1])
        except CogoError as e:
            if i == 1 and not out:
                continue                           # dòng tiêu đề
            raise CogoError(f"dòng {i}: {e}") from e
        if d <= 0:
            raise CogoError(f"dòng {i}: chiều dài cạnh phải lớn hơn 0")
        out.append((a, d))
    return out


def to_azimuths(legs: list, mode: str = "phuong_vi") -> list:
    """mode 'phuong_vi': góc đã là phương vị. mode 'goc_kep': dòng đầu là phương vị của cạnh đầu, các dòng sau là góc
    kẹp tại đỉnh, đo theo chiều kim đồng hồ từ cạnh vừa đi (nhìn ngược về điểm trước) sang cạnh kế tiếp."""
    if mode != "goc_kep":
        return [(a % 360.0, d) for a, d in legs]
    out = []
    for k, (a, d) in enumerate(legs):
        az = a % 360.0 if k == 0 else (out[-1][0] + 180.0 + a) % 360.0
        out.append((az, d))
    return out


def traverse(e0: float, n0: float, legs: list) -> list:
    """Điểm đầu + [(phương vị độ, cạnh m)] → [(E, N)] gồm điểm đầu và điểm cuối mỗi cạnh."""
    pts = [(float(e0), float(n0))]
    for az, d in legs:
        r = math.radians(az)
        e, n = pts[-1]
        pts.append((e + d * math.sin(r), n + d * math.cos(r)))
    return pts


def closure(pts: list) -> dict:
    """Sai số khép của đường chuyền khép kín (điểm cuối lẽ ra trùng điểm đầu)."""
    de, dn = pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]
    per = sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1))
    err = math.hypot(de, dn)
    return {"de": de, "dn": dn, "sai_so": err, "chu_vi": per, "ty_le": (per / err) if err > 1e-9 else None}


def adjust(pts: list) -> list:
    """Bình sai khép theo chiều dài cạnh (quy tắc la bàn / Bowditch): chia sai số khép cho từng điểm theo quãng đường đã
    đi. Điểm cuối trùng điểm đầu sau bình sai."""
    c = closure(pts)
    if c["chu_vi"] <= 0:
        return list(pts)
    out, run = [pts[0]], 0.0
    for i in range(1, len(pts)):
        run += math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
        k = run / c["chu_vi"]
        out.append((pts[i][0] - c["de"] * k, pts[i][1] - c["dn"] * k))
    return out


def ring_area(pts: list) -> float:
    s = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def edges(ring: list, closed: bool = True) -> list:
    """Vòng đỉnh [(E, N)] (không lặp điểm đầu ở cuối) → [(đỉnh đầu, đỉnh cuối, chiều dài m, phương vị độ)], đánh số từ 1."""
    n = len(ring)
    out = []
    for i in range(n if closed else n - 1):
        j = (i + 1) % n
        (e1, n1), (e2, n2) = ring[i], ring[j]
        out.append((i + 1, j + 1, math.hypot(e2 - e1, n2 - n1), azimuth_deg(e1, n1, e2, n2)))
    return out
