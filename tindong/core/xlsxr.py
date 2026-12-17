"""Đọc bảng tính .xlsx / .csv cho "Nhập ngược từ Excel": thuần Python (zipfile + xml), đọc luồng từng dòng.

Giữ kiểu ô: số → float/int, ngày (theo định dạng ô) → datetime, đúng/sai → bool, chữ → str (chuỗi dùng chung, chữ gõ
trực tiếp, chữ có định dạng từng đoạn). Ô lỗi (#N/A…) → None. Hỗ trợ hệ ngày 1904.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import posixpath
import re
import zipfile

from . import safexml as ET

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PNS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
DATE_IDS = set(range(14, 23)) | {45, 46, 47}
_CELL = re.compile(r"([A-Z]+)(\d+)")


def col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _is_date_code(code: str) -> bool:
    c = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code or "").lower()
    return bool(re.search(r"[dmyhs]", c)) and not re.fullmatch(r"[#0.,% ]*", c)


class Workbook:
    def __init__(self, path: str):
        self.path = path
        self.z = zipfile.ZipFile(path)
        self.sheets = []  # [(tên, đường dẫn trong gói)]
        self.date1904 = False
        self.shared: list = []
        self.date_styles: set = set()
        self._load()

    def close(self) -> None:
        self.z.close()

    def _xml(self, name: str):
        with self.z.open(name) as fh:
            return ET.parse(fh).getroot()

    def _load(self) -> None:
        names = set(self.z.namelist())
        wb = self._xml("xl/workbook.xml")
        pr = wb.find(NS + "workbookPr")
        if pr is not None and pr.get("date1904") in ("1", "true"):
            self.date1904 = True
        rels = {}
        if "xl/_rels/workbook.xml.rels" in names:
            for r in self._xml("xl/_rels/workbook.xml.rels").iter(PNS + "Relationship"):
                t = r.get("Target") or ""
                rels[r.get("Id")] = t.lstrip("/") if t.startswith("/") else posixpath.normpath(posixpath.join("xl", t))
        sh = wb.find(NS + "sheets")
        for s in (sh if sh is not None else []):
            rid = s.get(RNS + "id")
            p = rels.get(rid)
            if p and p in names:
                self.sheets.append((s.get("name") or p, p))
        if "xl/sharedStrings.xml" in names:
            with self.z.open("xl/sharedStrings.xml") as fh:
                for _ev, el in ET.iterparse(fh):
                    if el.tag == NS + "si":
                        self.shared.append("".join(t.text or "" for t in el.iter(NS + "t")
                                                   if not _in_phonetic(el, t)))
                        el.clear()
        if "xl/styles.xml" in names:
            st = self._xml("xl/styles.xml")
            custom = {}
            nf = st.find(NS + "numFmts")
            for f in (nf if nf is not None else []):
                try:
                    custom[int(f.get("numFmtId"))] = f.get("formatCode") or ""
                except (TypeError, ValueError):
                    pass
            xfs = st.find(NS + "cellXfs")
            for i, xf in enumerate(xfs if xfs is not None else []):
                try:
                    fid = int(xf.get("numFmtId") or 0)
                except ValueError:
                    fid = 0
                if fid in DATE_IDS or (fid in custom and _is_date_code(custom[fid])):
                    self.date_styles.add(i)

    def _date(self, x: float):
        base = dt.datetime(1904, 1, 1) if self.date1904 else dt.datetime(1899, 12, 30)
        try:
            v = base + dt.timedelta(seconds=round(float(x) * 86400.0))  # Excel lưu ngày dạng số thực: làm tròn giây
        except (OverflowError, ValueError):
            return x
        return v.date() if v.time() == dt.time(0, 0) else v

    def rows(self, sheet: int | str = 0):
        """Từng dòng [giá trị…] (ô trống = None), theo đúng số dòng của trang (dòng trống bị bỏ qua)."""
        if isinstance(sheet, str):
            idx = next((i for i, (n, _p) in enumerate(self.sheets) if n == sheet), 0)
        else:
            idx = int(sheet)
        if not self.sheets:
            return
        path = self.sheets[idx][1]
        with self.z.open(path) as fh:
            row: dict = {}
            for ev, el in ET.iterparse(fh, events=("end",)):
                tag = el.tag
                if tag == NS + "c":
                    ref = el.get("r") or ""
                    m = _CELL.match(ref)
                    ci = col_index(m.group(1)) if m else len(row)
                    row[ci] = self._value(el)
                    el.clear()
                elif tag == NS + "row":
                    if row:
                        n = max(row) + 1
                        yield [row.get(i) for i in range(n)]
                    row = {}
                    el.clear()

    def _value(self, c):
        t = c.get("t") or "n"
        if t == "inlineStr":
            return "".join(x.text or "" for x in c.iter(NS + "t"))
        v = c.find(NS + "v")
        if v is None or v.text is None:
            return None
        s = v.text
        if t == "s":
            try:
                return self.shared[int(s)]
            except (ValueError, IndexError):
                return None
        if t == "b":
            return s.strip() in ("1", "true")
        if t in ("str", "d"):
            return s
        if t == "e":
            return None
        try:
            x = float(s)
        except ValueError:
            return s
        try:
            st = int(c.get("s") or -1)
        except ValueError:
            st = -1
        if st in self.date_styles:
            return self._date(x)
        return int(x) if x.is_integer() and abs(x) < 1e15 else x


def _in_phonetic(si, t) -> bool:
    return False  # chữ phiên âm (rPh) hiếm gặp trong tệp Việt; giữ hàm để mở rộng


def read_csv(path: str):
    with open(path, "rb") as fh:
        raw = fh.read()
    text = None
    for enc in ("utf-8-sig", "cp1258", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:20000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = ";" if sample.count(";") > sample.count(",") else ","
    for r in csv.reader(io.StringIO(text), delimiter=delim):
        yield [x if x != "" else None for x in r]


def sheet_names(path: str) -> list:
    if path.lower().endswith((".csv", ".txt")):
        return ["(tệp CSV)"]
    wb = Workbook(path)
    try:
        return [n for n, _p in wb.sheets]
    finally:
        wb.close()


def read_table(path: str, sheet: int | str = 0, max_rows: int | None = None) -> list:
    """Mọi dòng của trang (danh sách danh sách)."""
    if path.lower().endswith((".csv", ".txt")):
        it = read_csv(path)
        out = []
        for r in it:
            out.append(r)
            if max_rows and len(out) >= max_rows:
                break
        return out
    wb = Workbook(path)
    try:
        out = []
        for r in wb.rows(sheet):
            out.append(r)
            if max_rows and len(out) >= max_rows:
                break
        return out
    finally:
        wb.close()


def header_row(rows: list) -> int:
    """Chỉ số dòng tiêu đề: dòng đầu có ≥ 2 ô chữ không trống trong 20 dòng đầu (không thì 0)."""
    for i, r in enumerate(rows[:20]):
        texts = [x for x in r if isinstance(x, str) and x.strip()]
        if len(texts) >= 2 and len(texts) >= 0.5 * len([x for x in r if x is not None]):
            return i
    return 0
