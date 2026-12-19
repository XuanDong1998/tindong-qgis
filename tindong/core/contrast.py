"""Màu tương phản tự động: chọn trong một bảng màu rực (hồng sen, xanh lơ, vàng chanh…) màu khác xa nhất với màu
của lớp (màu tô, màu viền các ký hiệu) và màu nền bản đồ quanh đó (mẫu điểm ảnh của khung bản đồ).

Khoảng cách màu: ΔE (CIE76) trong không gian CIELAB — gần với cách mắt người phân biệt màu hơn so với RGB.
Mô-đun chỉ tính toán; đọc màu lớp / khung bản đồ ở các hàm có tên rõ (layer_colors, canvas_colors)."""
from __future__ import annotations

import math

from .log import note as _log_note

# màu ứng viên: rực, dễ thấy trên ảnh vệ tinh (xanh lá, nâu) và trên nền bản đồ sáng
CANDIDATES = ("#FF00FF", "#00E5FF", "#FFEA00", "#FF1744", "#76FF03", "#FF9100", "#2979FF", "#FFFFFF")
CAP = 60.0          # ΔE trên mức này coi như “đã khác hẳn” (không thưởng thêm)


def _lin(c: float) -> float:
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def lab(rgb) -> tuple:
    """(r, g, b) 0–255 → (L, a, b) CIELAB (D65)."""
    r, g, b = (_lin(float(v)) for v in rgb[:3])
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t):
        return t ** (1.0 / 3.0) if t > 0.008856 else 7.787 * t + 16.0 / 116.0

    fx, fy, fz = f(x), f(y), f(z)
    return 116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz)


def delta_e(c1, c2) -> float:
    a, b = lab(c1), lab(c2)
    return math.sqrt(sum((p - q) ** 2 for p, q in zip(a, b)))


def hex_rgb(h: str) -> tuple:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def pick(layer_cols: list, background: list | None = None, candidates=CANDIDATES, prefer: str = "") -> str:
    """Màu ứng viên khác xa nhất: layer_cols, background = [((r, g, b), trọng số)].
    Điểm = 0,55 × ΔE nhỏ nhất tới màu của lớp + 0,45 × ΔE trung bình (chặn ở CAP) tới nền. prefer: màu được ưu tiên
    nhẹ khi điểm gần bằng (giữ màu quen, đỡ nhảy màu)."""
    background = background or []
    best, best_s = candidates[0], -1.0
    for cand in candidates:
        c = hex_rgb(cand)
        d_layer = min((delta_e(c, col) for col, _w in layer_cols), default=CAP)
        tw = sum(w for _c, w in background)
        d_bg = (sum(min(delta_e(c, col), CAP) * w for col, w in background) / tw) if tw > 0 else CAP
        s = 0.55 * min(d_layer, CAP) + 0.45 * d_bg
        if prefer and cand.lower() == prefer.lower():
            s += 3.0
        if s > best_s:
            best, best_s = cand, s
    return best


def halo_for(rgb) -> str:
    """Viền phụ (quầng) đen hay trắng cho màu chính: màu sáng → quầng tối, màu tối → quầng sáng."""
    return "#101010" if lab(rgb)[0] > 60 else "#FFFFFF"


# ------------------------------------------------------------------------------------------- đọc màu từ QGIS
def layer_colors(layer) -> list:
    """[((r, g, b), trọng số)] các màu tô / viền trong ký hiệu của lớp (đơn, phân loại, khoảng, quy tắc)."""
    out = []
    try:
        from qgis.core import QgsRenderContext

        rend = layer.renderer()
        syms = rend.symbols(QgsRenderContext()) if rend is not None else []
    except Exception as e:  # noqa: BLE001 — lớp không có bộ vẽ ký hiệu (lớp lạ) → không có màu lớp
        _log_note("core.contrast:layer_colors", e)
        return out
    for sym in syms[:60]:
        try:
            for i in range(sym.symbolLayerCount()):
                sl = sym.symbolLayer(i)
                for getter in ("fillColor", "color", "strokeColor"):
                    fn = getattr(sl, getter, None)
                    if fn is None:
                        continue
                    col = fn()
                    if col is not None and col.isValid() and col.alpha() > 25:
                        out.append(((col.red(), col.green(), col.blue()), col.alphaF()))
        except Exception as e:  # noqa: BLE001 — một ký hiệu lạ không làm hỏng việc chọn màu
            _log_note("core.contrast:layer_colors/symbol", e)
            continue
    return out


def canvas_colors(canvas, rect=None, n: int = 240) -> list:
    """Mẫu màu của khung bản đồ đang hiện (trong rect theo điểm ảnh nếu có): [((r, g, b), 1.0)]."""
    out = []
    try:
        img = canvas.grab().toImage()
    except Exception as e:  # noqa: BLE001 — khung bản đồ chưa hiện (chạy ngầm) → không có mẫu nền
        _log_note("core.contrast:canvas_colors", e)
        return out
    w, h = img.width(), img.height()
    if w <= 0 or h <= 0:
        return out
    x0, y0, x1, y1 = 0, 0, w, h
    if rect is not None:
        x0, y0 = max(0, int(rect.left())), max(0, int(rect.top()))
        x1, y1 = min(w, int(rect.right()) + 1), min(h, int(rect.bottom()) + 1)
        if x1 - x0 < 4 or y1 - y0 < 4:
            x0, y0, x1, y1 = 0, 0, w, h
    k = max(2, int(math.sqrt(n)))
    for i in range(k):
        for j in range(k):
            x = x0 + (x1 - x0) * (i + 0.5) / k
            y = y0 + (y1 - y0) * (j + 0.5) / k
            c = img.pixelColor(int(x), int(y))
            out.append(((c.red(), c.green(), c.blue()), 1.0))
    try:
        bg = canvas.canvasColor()
        out.append(((bg.red(), bg.green(), bg.blue()), 0.5 * len(out) / max(1, k * k)))
    except Exception as e:  # noqa: BLE001 — không đọc được màu nền khung bản đồ
        _log_note("core.contrast:canvas_colors/bg", e)
    return out
