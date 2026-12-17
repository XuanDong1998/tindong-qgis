"""Bảng tọa độ từ ảnh: từ chữ nhận được (ocr_engines) → hàng, ô → bảng STT – X – Y có đánh dấu ô nghi ngờ.

Không phụ thuộc QGIS. Sửa các nhầm lẫn hay gặp của máy đọc chữ trong ô số: O/o → 0, l/I/| → 1, S → 5, B → 8, Z → 2.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import coordtable as CT

_FIX = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "l": "1", "I": "1", "|": "1", "i": "1", "!": "1",
                      "S": "5", "s": "5", "B": "8", "Z": "2", "z": "2", "G": "6", "b": "6", "q": "9", "g": "9",
                      "—": "-", "–": "-", "‚": ","})


@dataclass
class Cell:
    text: str
    x: float
    y: float
    w: float
    h: float
    conf: float = 1.0
    fixed: bool = False


@dataclass
class OcrTable:
    rows: list = field(default_factory=list)     # [[Cell]]
    doubtful: set = field(default_factory=set)   # {(hàng, cột)}

    def texts(self) -> list:
        return [[c.text for c in r] for r in self.rows]


def fix_number_text(t: str) -> tuple[str, bool]:
    """Ô gần như toàn số: sửa chữ đọc nhầm thành số; trả (chữ, đã sửa?)."""
    s = t.strip()
    if not s:
        return s, False
    digits = sum(ch.isdigit() for ch in s)
    if digits / max(1, len(s)) < 0.55:
        return s, False
    fixed = s.translate(_FIX)
    fixed = re.sub(r"(?<=\d)\s*([.,])\s*(?=\d)", r"\1", fixed)
    return fixed, fixed != s


def words_to_rows(words: list, gap_factor: float = 1.15) -> OcrTable:
    """Gom từ thành hàng (theo trục đứng) rồi thành ô (khoảng trống ngang > gap_factor × cao chữ)."""
    ws = [w for w in words if str(w.text).strip()]
    if not ws:
        return OcrTable()
    ws.sort(key=lambda w: w.y + w.h / 2)
    lines: list = []
    for w in ws:
        cy = w.y + w.h / 2
        for ln in lines:
            if abs(cy - ln["cy"]) <= 0.6 * max(ln["h"], w.h):
                ln["w"].append(w)
                ln["cy"] = sum(x.y + x.h / 2 for x in ln["w"]) / len(ln["w"])
                ln["h"] = max(ln["h"], w.h)
                break
        else:
            lines.append({"cy": cy, "h": w.h, "w": [w]})
    tab = OcrTable()
    for ln in sorted(lines, key=lambda d: d["cy"]):
        items = sorted(ln["w"], key=lambda w: w.x)
        hmed = sorted(w.h for w in items)[len(items) // 2]
        cells: list = []
        for w in items:
            if cells and w.x - (cells[-1].x + cells[-1].w) <= gap_factor * hmed:
                c = cells[-1]
                sep = "" if w.x - (c.x + c.w) < 0.25 * hmed else " "
                c.text = c.text + sep + w.text
                x1 = max(c.x + c.w, w.x + w.w)
                c.y = min(c.y, w.y)
                c.h = max(c.h, w.h)
                c.w = x1 - c.x
                c.conf = min(c.conf, w.conf)
            else:
                cells.append(Cell(str(w.text), w.x, w.y, w.w, w.h, w.conf))
        tab.rows.append(cells)
    return tab


def align_columns(tab: OcrTable) -> list:
    """Xếp ô vào cột theo vị trí ngang (dòng thiếu ô vẫn đúng cột): [[chữ]] cùng số cột."""
    centers = []
    for r in tab.rows:
        for c in r:
            centers.append(c.x + c.w / 2)
    if not centers:
        return []
    centers.sort()
    widths = sorted(c.w for r in tab.rows for c in r)
    wmed = widths[len(widths) // 2] if widths else 50
    cols: list = []
    for x in centers:
        if cols and x - cols[-1][-1] <= 0.6 * wmed:
            cols[-1].append(x)
        else:
            cols.append([x])
    anchors = [sum(c) / len(c) for c in cols]
    out = []
    for r in tab.rows:
        row = [""] * len(anchors)
        for c in r:
            cx = c.x + c.w / 2
            j = min(range(len(anchors)), key=lambda k: abs(anchors[k] - cx))
            row[j] = (row[j] + " " + c.text).strip() if row[j] else c.text
        out.append(row)
    return out


def build(words: list, low_conf: float = 0.6) -> dict:
    """Từ chữ nhận được → {'rows': [[chữ]], 'doubt': {(i, j)}, 'cols': cột nhận được, 'points': [Pt]}."""
    tab = words_to_rows(words)
    doubt = set()
    for i, r in enumerate(tab.rows):
        for c in r:
            t, fx = fix_number_text(c.text)
            c.text = t
            c.fixed = fx
    rows = align_columns(tab)
    # đánh dấu ô nghi ngờ: đã sửa chữ, độ tin cậy thấp, còn dấu '?'
    for i, r in enumerate(tab.rows):
        for c in r:
            if c.fixed or c.conf < low_conf or "?" in c.text:
                cx = c.x + c.w / 2
                row = rows[i]
                j = _col_of(rows, tab, i, cx)
                if j is not None and j < len(row):
                    doubt.add((i, j))
    consensus_separators(rows, doubt)
    cols = CT.detect_columns(rows)
    return {"rows": rows, "doubt": doubt, "cols": cols}


def _shape(t: str) -> str:
    return re.sub(r"\d", "d", t.replace(" ", ""))


def consensus_separators(rows: list, doubt: set) -> None:
    """Trong một cột số, ô có cùng số chữ số với mẫu chung nhưng khác dấu ngăn (đọc nhầm . thành , hay ngược lại) →
    sửa theo mẫu chung của cột và đánh dấu nghi ngờ. VD cột '2.326.313,868' mà một ô đọc '2,326,313,868'."""
    if not rows:
        return
    ncol = max(len(r) for r in rows)
    for j in range(ncol):
        shapes = {}
        for r in rows:
            if j < len(r) and re.fullmatch(r"[\d.,]+", r[j].replace(" ", "") or "x"):
                sh = _shape(r[j])
                shapes[sh] = shapes.get(sh, 0) + 1
        if not shapes:
            continue
        major, cnt = max(shapes.items(), key=lambda kv: kv[1])
        if cnt < 3 or not re.search(r"[.,]", major):
            continue
        for i, r in enumerate(rows):
            if j >= len(r):
                continue
            t = r[j].replace(" ", "")
            if not re.fullmatch(r"[\d.,]+", t or "x"):
                continue
            sh = _shape(t)
            if sh != major and sh.replace(",", ".") == major.replace(",", "."):
                digits = iter(c for c in t if c.isdigit())
                r[j] = "".join(next(digits) if ch == "d" else ch for ch in major)
                doubt.add((i, j))


def _col_of(rows, tab, i, cx):
    best, bd = None, None
    for c in tab.rows[i]:
        d = abs(c.x + c.w / 2 - cx)
        if bd is None or d < bd:
            best, bd = c, d
    if best is None:
        return None
    for j, txt in enumerate(rows[i]):
        if best.text and best.text in txt:
            return j
    return None
