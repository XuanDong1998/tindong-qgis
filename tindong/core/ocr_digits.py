"""Bộ đọc chữ số tích hợp — không cần cài gì, không dùng AI: dành cho ảnh chụp màn hình bảng tọa độ in.

Cách làm (cổ điển, đo được): ảnh xám → ngưỡng Otsu → xóa đường kẻ bảng (vệt dài) → tách thành phần liên thông (gom
theo dòng điểm ảnh) → gom dòng chữ → so từng chữ với mẫu 0–9 vẽ từ phông có trên máy (Times New Roman, Arial, Calibri…)
bằng hệ số tương quan → dấu . , - ° ' " nhận theo cỡ và vị trí so với dòng chữ. Chữ cái (tiêu đề bảng) có điểm thấp và
được bỏ qua. Trả danh sách từ kèm khung và độ tin cậy 0–1.
"""
from __future__ import annotations

import math

import numpy as np
from ..compat import font_families, ival
from .log import note as _log_note

NW, NH = 16, 24
GLYPHS = "0123456789"
FONT_CANDIDATES = ("Times New Roman", "Arial", "Calibri", "Cambria", "Tahoma", "Verdana", "Segoe UI", "Courier New",
                   "Liberation Serif", "Liberation Sans", "DejaVu Sans", "DejaVu Serif", "Noto Sans", "Noto Serif",
                   "Liberation Mono", "DejaVu Sans Mono")
_TEMPLATES = None
MIN_SCORE = 0.45
HOLE_MISS, HOLE_EXTRA = 0.05, 0.15  # phạt thiếu lỗ / thừa lỗ so với mẫu
# các lượt đọc (mức phóng, độ đậm ngưỡng): chữ nhỏ (< 16 điểm ảnh) / chữ vừa trở lên
TRIES_SMALL = ((3.0, 0.0), (4.0, 0.0), (2.0, 0.0), (3.0, 0.35))
TRIES_LARGE = ((1.0, 0.0), (2.0, 0.0), (1.0, 0.35))
SURE = 0.8  # lượt đầu đạt độ tin này thì không cần đọc thêm


# ---------------------------------------------------------------- ảnh
def qimage_gray(img) -> np.ndarray:
    from qgis.PyQt.QtGui import QImage

    g = img.convertToFormat(QImage.Format.Format_Grayscale8)
    w, h, bpl = g.width(), g.height(), g.bytesPerLine()
    ptr = g.constBits()
    ptr.setsize(bpl * h)
    return np.frombuffer(ptr, np.uint8).reshape(h, bpl)[:, :w].copy()


def otsu(a: np.ndarray) -> int:
    hist = np.bincount(a.ravel(), minlength=256).astype(np.float64)
    p = hist / max(1.0, hist.sum())
    omega = np.cumsum(p)
    mu = np.cumsum(p * np.arange(256))
    mu_t = mu[-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        sb = (mu_t * omega - mu) ** 2 / (omega * (1 - omega))
    sb = np.nan_to_num(sb)
    return int(np.argmax(sb))


def binarize(gray: np.ndarray, bold: float = 0.0) -> np.ndarray:
    """Ngưỡng Otsu. bold > 0 dời ngưỡng về phía nền (một phần khoảng cách tới mức nền) → nét mảnh của phông có chân
    cỡ nhỏ không bị đứt (đổi lại chữ dễ dính nhau hơn — đã có bước cắt chữ dính theo điểm nhận dạng)."""
    t = otsu(gray)
    dark = gray <= t
    if dark.mean() <= 0.5:  # chữ tối trên nền sáng
        if bold > 0 and (~dark).any():
            bg = float(np.median(gray[~dark]))
            return gray <= t + bold * max(0.0, bg - t)
        return dark
    # chữ sáng trên nền tối
    if bold > 0 and dark.any():
        bg = float(np.median(gray[dark]))
        return gray > t - bold * max(0.0, t - bg)
    return ~dark


def _runs(row_padded_diff):
    st = np.flatnonzero(row_padded_diff == 1)
    en = np.flatnonzero(row_padded_diff == -1)
    return st, en


def long_runs(b: np.ndarray, length: int) -> np.ndarray:
    """Điểm ảnh thuộc vệt ngang dài ≥ length (đường kẻ bảng)."""
    h, w = b.shape
    pad = np.zeros((h, w + 2), np.int8)
    pad[:, 1:-1] = b
    d = np.diff(pad, axis=1)
    m = np.zeros_like(b)
    for y in range(h):
        st, en = _runs(d[y])
        for s, e in zip(st, en):
            if e - s >= length:
                m[y, s:e] = True
    return m


def components(b: np.ndarray) -> list:
    """Thành phần liên thông 8 hướng: [(x0, y0, x1, y1, số điểm ảnh, [(y, s, e)])] (x1, y1 không tính)."""
    h, w = b.shape
    pad = np.zeros((h, w + 2), np.int8)
    pad[:, 1:-1] = b
    d = np.diff(pad, axis=1)
    runs: list = []
    parent: list = []

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    prev: list = []
    for y in range(h):
        st, en = _runs(d[y])
        cur = []
        j = 0
        for s, e in zip(st.tolist(), en.tolist()):
            idx = len(runs)
            runs.append((y, s, e))
            parent.append(idx)
            while j < len(prev) and runs[prev[j]][2] < s:
                j += 1
            k = j
            while k < len(prev) and runs[prev[k]][1] <= e:
                a, c = find(idx), find(prev[k])
                if a != c:
                    parent[a] = c
                k += 1
            cur.append(idx)
        prev = cur
    groups: dict = {}
    for i in range(len(runs)):
        groups.setdefault(find(i), []).append(runs[i])
    out = []
    for rs in groups.values():
        ys = [r[0] for r in rs]
        x0 = min(r[1] for r in rs)
        x1 = max(r[2] for r in rs)
        out.append((x0, min(ys), x1, max(ys) + 1, sum(r[2] - r[1] for r in rs), rs))
    return out


def comp_mask(c) -> np.ndarray:
    x0, y0, x1, y1, _n, rs = c
    m = np.zeros((y1 - y0, x1 - x0), bool)
    for y, s, e in rs:
        m[y - y0, s - x0:e - x0] = True
    return m


def resize_area(m: np.ndarray, ow: int, oh: int) -> np.ndarray:
    """Thu / phóng ảnh nhị phân về ow × oh bằng trung bình theo diện tích (ảnh tích phân)."""
    h, w = m.shape
    ii = np.zeros((h + 1, w + 1), np.float64)
    ii[1:, 1:] = np.cumsum(np.cumsum(m.astype(np.float64), 0), 1)
    ys = np.linspace(0, h, oh + 1)
    xs = np.linspace(0, w, ow + 1)

    def interp(yv, xv):
        # giá trị ảnh tích phân tại tọa độ thực (nội suy song tuyến)
        y0 = np.clip(np.floor(yv).astype(int), 0, h)
        x0 = np.clip(np.floor(xv).astype(int), 0, w)
        y1 = np.clip(y0 + 1, 0, h)
        x1 = np.clip(x0 + 1, 0, w)
        fy = yv - y0
        fx = xv - x0
        a = ii[y0][:, x0] * (1 - fx) + ii[y0][:, x1] * fx
        c = ii[y1][:, x0] * (1 - fx) + ii[y1][:, x1] * fx
        return a * (1 - fy)[:, None] + c * fy[:, None]

    s = interp(ys, xs)
    area = np.outer(np.diff(ys), np.diff(xs))
    out = (s[1:, 1:] - s[:-1, 1:] - s[1:, :-1] + s[:-1, :-1]) / np.maximum(area, 1e-9)
    return out


def normalize(m: np.ndarray) -> np.ndarray:
    """Chữ (mặt nạ cắt sát) → ô NW × NH giữ tỷ lệ, căn giữa; trả vector chuẩn hóa (trung bình 0, độ lệch 1)."""
    h, w = m.shape
    sc = min(NW / max(1, w), NH / max(1, h))
    tw, th = max(1, int(round(w * sc))), max(1, int(round(h * sc)))
    g = resize_area(m, tw, th)
    box = np.zeros((NH, NW), np.float64)
    ox, oy = (NW - tw) // 2, (NH - th) // 2
    box[oy:oy + th, ox:ox + tw] = g
    v = box.ravel()
    v = v - v.mean()
    sd = v.std()
    return v / sd if sd > 1e-9 else v


def holes(m: np.ndarray) -> int:
    """Số lỗ kín trong chữ (8 có 2; 0, 6, 9 có 1; 1, 2, 3, 5, 7 không có) — đặc trưng phân biệt 6 / 8 / 9 / 0."""
    h, w = m.shape
    bg = np.ones((h + 2, w + 2), bool)
    bg[1:-1, 1:-1] = ~m
    n = 0
    for c in components(bg):
        x0, y0, x1, y1, cnt, _rs = c
        if x0 == 0 or y0 == 0 or x1 == w + 2 or y1 == h + 2:
            continue
        if cnt >= max(2, int(0.01 * h * w)):
            n += 1
    return n


# ---------------------------------------------------------------- mẫu chữ số
def templates() -> list:
    """[(ký tự, vector, tỷ lệ rộng/cao)] vẽ từ các phông có trên máy, thường và đậm."""
    global _TEMPLATES
    if _TEMPLATES is not None:
        return _TEMPLATES
    from qgis.PyQt.QtCore import QRect, Qt
    from qgis.PyQt.QtGui import QColor, QFont, QImage, QPainter

    try:
        fams = set(font_families())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.ocr_digits:templates", _td_e)
        fams = set()
    use = [f for f in FONT_CANDIDATES if f in fams] or ["Sans Serif"]
    out = []
    for fam in use:
        for bold in (False, True):
            for ch in GLYPHS:
                img = QImage(96, 112, QImage.Format.Format_Grayscale8)
                img.fill(QColor(255, 255, 255))
                p = QPainter(img)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                f = QFont(fam)
                f.setPixelSize(64)
                f.setBold(bold)
                p.setFont(f)
                p.setPen(QColor(0, 0, 0))
                p.drawText(QRect(0, 0, 96, 112), ival(Qt.AlignmentFlag.AlignCenter), ch)
                p.end()
                b = qimage_gray(img) < 128
                ys, xs = np.nonzero(b)
                if not len(ys):
                    continue
                crop = b[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
                out.append((ch, normalize(crop), crop.shape[1] / crop.shape[0], holes(crop)))
    _TEMPLATES = out
    return out


_TPACK = None


def _pack():
    """Mẫu xếp thành ma trận để so một lần: (ký tự, ma trận vector, log tỷ lệ rộng/cao, số lỗ)."""
    global _TPACK
    t = templates()
    if _TPACK is None or _TPACK[0] is not t:
        if not t:
            return t, None, None, None, None
        _TPACK = (t, np.array([c[0] for c in t]), np.stack([c[1] for c in t]),
                  np.log(np.maximum(np.array([c[2] for c in t], np.float64), 0.05)), np.array([c[3] for c in t]))
    return _TPACK


def _scores(mask: np.ndarray, use_holes: bool = True):
    """Điểm khớp của mặt nạ với mọi mẫu (tương quan − lệch tỷ lệ − lệch số lỗ)."""
    _t, chars, tm, tlar, th = _pack()
    if tm is None:
        return None, None
    v = normalize(mask)
    ar = mask.shape[1] / max(1, mask.shape[0])
    s = tm @ v / float(len(v)) - 0.35 * np.abs(math.log(max(ar, 0.05)) - tlar)
    if use_holes and mask.shape[0] >= 7:
        d = holes(mask) - th
        # thiếu lỗ (nét mảnh đứt làm hở vòng) phạt nhẹ; thừa lỗ (nét không thể tự sinh vòng kín) phạt nặng
        s = s - np.where(d < 0, -HOLE_MISS * d, HOLE_EXTRA * d)
    return chars, s


def classify(mask: np.ndarray) -> tuple[str, float]:
    chars, s = _scores(mask)
    if s is None:
        return "?", 0.0
    i = int(np.argmax(s))
    return str(chars[i]), max(0.0, min(1.0, float(s[i])))


def _rows_crop(sub: np.ndarray):
    ys = np.flatnonzero(sub.any(1))
    if not len(ys):
        return None, 0
    return sub[ys[0]:ys[-1] + 1], int(ys[0])


def split_touching(m: np.ndarray, k: int, wm: float) -> list:
    """Cắt mặt nạ k chữ số dính nhau. Không cắt mù theo cột ít mực (dễ cắt lẹm vào chữ bên cạnh, ví dụ bụng số 5
    chạm số 8) mà thử các vị trí cắt quanh chỗ dự kiến, chọn tổ hợp cho tổng điểm khớp mẫu lớn nhất (quy hoạch động).
    Trả danh sách cột cắt [0, c1, …, w]."""
    h, w = m.shape
    step = max(1, int(round(wm / 12.0)))
    half = max(2, int(0.4 * wm))
    min_w = max(2, int(0.3 * wm))
    wins = []
    for i in range(1, k):
        g = int(round(i * w / k))
        lo, hi = max(1, g - half), min(w - 1, g + half)
        wins.append(sorted(set(range(lo, hi + 1, step)) | {g}) if hi > lo else [g])
    cache: dict = {}

    def seg(a, b):
        if (a, b) not in cache:
            sub, _y = _rows_crop(m[:, a:b])
            if sub is None:
                cache[(a, b)] = -1.0
            else:
                _c, s = _scores(sub, use_holes=False)
                cache[(a, b)] = float(s.max()) if s is not None else -1.0
        return cache[(a, b)]

    layers = []
    prev = {0: (0.0, None)}
    for cand in wins + [[w]]:
        cur = {}
        for c in cand:
            best = None
            for p, (ps, _pp) in prev.items():
                if c - p < min_w:
                    continue
                sc = ps + seg(p, c)
                if best is None or sc > best[0]:
                    best = (sc, p)
            if best is not None:
                cur[c] = best
        if not cur:
            return [int(round(i * w / k)) for i in range(k + 1)]
        layers.append(cur)
        prev = cur
    cuts = [w]
    c = w
    for j in range(len(layers) - 1, -1, -1):
        c = layers[j][c][1]
        cuts.append(c)
    return cuts[::-1]


# ---------------------------------------------------------------- đọc ảnh
def _median(vals, default=0.0):
    vals = sorted(vals)
    return vals[len(vals) // 2] if vals else default


def read_gray(gray: np.ndarray, scale_back: float = 1.0, bold: float = 0.0) -> list:
    """Đọc mảng xám → [Word]."""
    from .ocr_engines import Word

    ink = binarize(gray, bold)
    comps = [c for c in components(ink) if c[4] >= 2]
    if not comps:
        return []
    hs = [c[3] - c[1] for c in comps if 5 <= (c[3] - c[1]) <= gray.shape[0] * 0.3]
    hm = _median(hs, 12.0)
    # xóa đường kẻ bảng rồi tách lại
    line_len = int(max(25, 3.2 * hm))
    lines = long_runs(ink, line_len) | long_runs(ink.T, line_len).T
    if lines.any():
        ink = ink & ~lines
        comps = [c for c in components(ink) if c[4] >= 2]
        hs = [c[3] - c[1] for c in comps if 5 <= (c[3] - c[1]) <= gray.shape[0] * 0.3]
        hm = _median(hs, hm)
    tall = [c for c in comps if (c[3] - c[1]) >= 0.55 * hm and (c[3] - c[1]) <= 2.2 * hm]
    small = [c for c in comps if (c[3] - c[1]) < 0.55 * hm and c[4] >= 2]
    # gom dòng
    tall.sort(key=lambda c: (c[1] + c[3]) / 2)
    rows: list = []
    for c in tall:
        cy0, cy1 = c[1], c[3]
        for r in rows:
            ov = min(cy1, r["y1"]) - max(cy0, r["y0"])
            if ov >= 0.5 * min(cy1 - cy0, r["y1"] - r["y0"]):
                r["c"].append(c)
                r["y0"], r["y1"] = min(r["y0"], cy0), max(r["y1"], cy1)
                break
        else:
            rows.append({"y0": cy0, "y1": cy1, "c": [c]})
    # mảnh nhỏ nằm ngay trên / dưới một chữ số (nét mảnh bị đứt: thanh ngang của số 5 phông có chân…) → ghép vào
    used: set = set()
    for r in rows:
        r_top = _median([c[1] for c in r["c"]])
        r_base = _median([c[3] for c in r["c"]])
        r_lh = max(1.0, r_base - r_top)
        for si, sc in enumerate(small):
            if si in used:
                continue
            sw = max(1, sc[2] - sc[0])
            # chỉ mảnh ở nửa trên dòng (dấu phẩy, chấm ở chân dòng là dấu thật, không ghép)
            if not (r_top - 0.25 * r_lh <= (sc[1] + sc[3]) / 2 <= r_top + 0.5 * r_lh):
                continue
            for ti, tc in enumerate(r["c"]):
                ov = min(sc[2], tc[2]) - max(sc[0], tc[0])
                gap = max(sc[1] - tc[3], tc[1] - sc[3])
                union_h = max(sc[3], tc[3]) - min(sc[1], tc[1])
                if ov >= 0.35 * sw and sc[0] < tc[2] - 0.25 * sw and gap <= 0.22 * r_lh and union_h <= 1.3 * r_lh:
                    r["c"][ti] = (min(sc[0], tc[0]), min(sc[1], tc[1]), max(sc[2], tc[2]), max(sc[3], tc[3]),
                                  sc[4] + tc[4], list(tc[5]) + list(sc[5]))
                    used.add(si)
                    break
    small = [c for i, c in enumerate(small) if i not in used]
    words = []
    for r in rows:
        cs = r["c"]
        base = _median([c[3] for c in cs])
        top = _median([c[1] for c in cs])
        lh = max(1.0, base - top)
        wm = _median([c[2] - c[0] for c in cs], lh * 0.55)
        chars = []
        for c in sorted(cs, key=lambda c: c[0]):
            w = c[2] - c[0]
            k = int(round(w / max(1.0, wm))) if w > 1.35 * wm else 1
            m = comp_mask(c)
            if k > 1:  # dính chữ: chọn chỗ cắt theo điểm nhận dạng
                cuts = split_touching(m, k, wm)
                for a, b_ in zip(cuts, cuts[1:]):
                    sub, y_off = _rows_crop(m[:, a:b_])
                    if sub is None or b_ - a < 2:
                        continue
                    ch, sc = classify(sub)
                    chars.append([c[0] + a, c[1] + y_off, c[0] + b_, c[1] + y_off + sub.shape[0], ch, sc * 0.9])
                continue
            ch, sc = classify(m)
            chars.append([c[0], c[1], c[2], c[3], ch, sc])
        for c in small:
            cx, cy = (c[0] + c[2]) / 2, (c[1] + c[3]) / 2
            if not (r["y0"] - 0.4 * lh <= cy <= base + 0.6 * lh):
                continue
            if not (min(ch[0] for ch in chars) - 2 * wm <= cx <= max(ch[2] for ch in chars) + 2 * wm):
                continue
            w, h = c[2] - c[0], c[3] - c[1]
            if w >= 1.5 * h and w <= 1.2 * lh and top + 0.25 * lh <= cy <= base - 0.2 * lh:
                sym = "-"
            elif c[1] <= top + 0.2 * lh and cy < top + 0.45 * lh:
                sym = "°" if abs(w - h) <= 0.35 * max(w, h) and w > 0.18 * lh else "'"
            elif c[3] > base + 0.14 * lh or (h >= 1.6 * w and c[3] > base + 0.03 * lh):
                sym = ","
            elif cy >= base - 0.35 * lh:
                sym = "."
            else:
                continue
            chars.append([c[0], c[1], c[2], c[3], sym, 0.85])
        chars.sort(key=lambda t: t[0])
        # hai dấu ' liền nhau → "
        merged = []
        for ch in chars:
            if merged and ch[4] == "'" and merged[-1][4] == "'" and ch[0] - merged[-1][2] < 0.4 * lh:
                merged[-1] = [merged[-1][0], min(merged[-1][1], ch[1]), ch[2], max(merged[-1][3], ch[3]), '"', 0.85]
            else:
                merged.append(ch)
        # tách từ theo khoảng trống
        cur = []
        for ch in merged:
            if cur and ch[0] - cur[-1][2] > 0.42 * lh:
                words.append(_word(cur, scale_back, Word))
                cur = []
            cur.append(ch)
        if cur:
            words.append(_word(cur, scale_back, Word))
    return words


def _word(chars, sb, Word):
    txt = "".join(c[4] if c[5] >= MIN_SCORE or c[4] in ".,-°'\"" else "?" for c in chars)
    digit_scores = [c[5] for c in chars if c[4] in GLYPHS]
    conf = min(digit_scores) if digit_scores else 0.5
    x0 = min(c[0] for c in chars)
    y0 = min(c[1] for c in chars)
    x1 = max(c[2] for c in chars)
    y1 = max(c[3] for c in chars)
    return Word(txt, x0 / sb, y0 / sb, (x1 - x0) / sb, (y1 - y0) / sb, conf)


def read_image(path_or_image) -> list:
    """Đọc tệp ảnh (hoặc QImage) → [Word].

    Đọc nhiều lượt (phóng mịn 2–4 lần với chữ nhỏ; ngưỡng thường và ngưỡng đậm) rồi bỏ phiếu từng ký tự: phông có chân
    cỡ nhỏ (Times New Roman…) hay đứt nét ở mức phóng này nhưng dính chữ ở mức khác, lỗi các lượt ít trùng nhau.
    Lượt đầu đã đủ chắc (ảnh rõ) thì dừng ngay."""
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtGui import QImage

    img = path_or_image if isinstance(path_or_image, QImage) else QImage(str(path_or_image))
    if img.isNull():
        raise ValueError("không mở được ảnh")
    gray = qimage_gray(img)
    ink = binarize(gray)
    comps = [c for c in components(ink) if c[4] >= 2] if gray.size <= 12_000_000 else []
    hs = [c[3] - c[1] for c in comps if 5 <= (c[3] - c[1]) <= gray.shape[0] * 0.3]
    hm = _median(hs, 20.0)
    reads = []
    for sc, bold in (TRIES_SMALL if hm < 16 else TRIES_LARGE):
        if sc == 1.0:
            g = gray
        elif img.width() * sc * img.height() * sc > 40_000_000:
            continue
        else:
            g = qimage_gray(img.scaled(int(img.width() * sc), int(img.height() * sc),
                                       Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation))
        words = read_gray(g, sc, bold)
        q = _quality(words)
        if not reads and q >= SURE:
            return words
        reads.append((q, words))
    if not reads:
        return read_gray(gray, 1.0)
    return vote(reads)


def _iou(a, b) -> float:
    x0, y0 = max(a.x, b.x), max(a.y, b.y)
    x1, y1 = min(a.x + a.w, b.x + b.w), min(a.y + a.h, b.y + b.h)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    i = (x1 - x0) * (y1 - y0)
    return i / max(1e-9, a.w * a.h + b.w * b.h - i)


def vote(reads: list) -> list:
    """Gộp nhiều lượt đọc [(độ tin, [Word])] của cùng một ảnh. Tách từ theo lượt tin cậy nhất; mỗi từ: chọn độ dài
    được nhiều lượt nhất, rồi bỏ phiếu từng ký tự có trọng số (độ tin lượt đó). Độ tin của từ phản ánh mức đồng
    thuận — các lượt bất đồng thì ô bị tô vàng để người dùng soát."""
    from .ocr_engines import Word

    reads = sorted(reads, key=lambda r: -r[0])
    anchor = reads[0][1]
    lists = [sorted(r[1], key=lambda v: v.y) for r in reads]
    out = []
    for w in anchor:
        cands = []
        for ws in lists:
            best, bo = None, 0.5
            for v in ws:
                if v.y > w.y + w.h:
                    break
                if v.y + v.h < w.y:
                    continue
                o = _iou(w, v)
                if o >= bo:
                    best, bo = v, o
            if best is not None:
                cands.append((best.text, best.conf + 0.05))
        if not cands:
            out.append(w)
            continue
        by_len: dict = {}
        for t, c in cands:
            by_len.setdefault(len(t), []).append((t, c))
        n = max(by_len, key=lambda k: sum(c for _t, c in by_len[k]))
        grp = by_len[n]
        txt, agree = [], 1.0
        for i in range(n):
            v: dict = {}
            for t, c in grp:
                v[t[i]] = v.get(t[i], 0.0) + c * (0.3 if t[i] == "?" else 1.0)
            ch = max(v, key=v.get)
            txt.append(ch)
            agree = min(agree, v[ch] / max(1e-9, sum(v.values())))
        share = sum(c for _t, c in grp) / sum(c for _t, c in cands)
        conf = max(0.0, min(1.0, agree * share * (max(c for _t, c in grp) + 0.2)))
        out.append(Word("".join(txt), w.x, w.y, w.w, w.h, conf))
    return out


def _quality(words) -> float:
    """Độ tin trung bình của các cụm số (≥ 4 chữ số) — để chọn cách phóng ảnh đọc chắc hơn."""
    data = [w.conf for w in words if sum(ch.isdigit() for ch in w.text) >= 4]
    return sum(data) / len(data) if data else 0.0
