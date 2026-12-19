"""Ghi tệp Excel (.xlsx) dạng luồng, không cần thư viện ngoài.

- Số là số thật (cộng, lọc được), ngày là ngày Excel (dd/mm/yyyy), đúng/sai là ô logic; ô trống khi NULL.
- Dòng tiêu đề đậm, nền nhạt, cố định khi cuộn, có nút lọc; độ rộng cột ước theo 2.000 dòng đầu.
- Ghi từng dòng thẳng vào tệp nén (không giữ cả bảng trong RAM); quá 1.048.575 dòng thì sang trang mới.
- Bỏ ký tự điều khiển XML không hợp lệ; chữ dài quá 32.767 ký tự (giới hạn của Excel) thì cắt, đếm số ô bị cắt.
Không phụ thuộc QGIS.
"""
from __future__ import annotations

import datetime as dt
import itertools
import math
import re
import zipfile
from dataclasses import dataclass, field

MAX_ROWS = 1_048_576  # giới hạn số dòng một trang tính của Excel (kể cả dòng tiêu đề)
MAX_TEXT = 32_767
WIDTH_SAMPLE = 2000
EPOCH = dt.date(1899, 12, 30)
_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_SHEET_BAD = re.compile(r"[\[\]:*?/\\]")
BIG_INT = 10 ** 15  # số nguyên lớn hơn: Excel mất chữ số (15 chữ số có nghĩa) → ghi dạng chữ

KINDS = ("s", "i", "f", "d", "dt", "t", "b")  # chữ, số nguyên, số thực, ngày, ngày giờ, giờ, đúng/sai


@dataclass
class Col:
    header: str
    kind: str = "s"
    decimals: int | None = None  # số chữ số thập phân hiển thị (kind 'f'); None = General
    width: float | None = None


@dataclass
class Image:
    """Ảnh PNG đặt trên trang tính (4.0.0: mã QR kiểm chứng). row/col tính từ 0 (dòng 0 = dòng tiêu đề)."""
    path: str
    row: int = 0
    col: int = 0
    width_px: int = 150
    height_px: int = 150


@dataclass
class Sheet:
    name: str
    cols: list
    rows: object  # iterable[list]
    filter: bool = True
    images: list = field(default_factory=list)  # [Image] — chỉ đặt trên phần đầu của trang


class Bold(list):
    """Dòng in đậm (dòng cộng nhóm, tổng cộng) — dùng như một list bình thường."""


# Hàm dịch chữ giao diện (bản công khai đặt theo ngôn ngữ đang dùng; None = tiếng Việt): tên trang, tiêu đề cột, dòng
# đậm (Tổng cộng…) và cột nhãn của trang thông tin (trang hai cột không lọc). Dữ liệu (giá trị thuộc tính) giữ nguyên.
TR = None


def _tr(s):
    if TR is None or not isinstance(s, str) or not s.strip():
        return s
    try:
        return TR(s)
    except Exception:  # noqa: BLE001 — dịch hỏng thì giữ chữ gốc
        return s


def _tr_sheet(sh):
    """Bản dịch của một trang (tên, tiêu đề cột, dòng đậm, nhãn trang thông tin); TR = None → trả nguyên trang."""
    if TR is None:
        return sh
    cols = [Col(_tr(c.header), c.kind, c.decimals, c.width) for c in sh.cols]
    info = not sh.filter and len(cols) == 2

    def rows():
        for r in sh.rows:
            if isinstance(r, Bold):
                yield Bold([_tr(v) if isinstance(v, str) else v for v in r])
            elif info and r and isinstance(r[0], str):
                yield [_tr(r[0])] + list(r[1:])
            else:
                yield r
    return Sheet(_tr(sh.name), cols, rows(), sh.filter, sh.images)


def _x(s) -> str:
    s = _BAD.sub("", str(s))
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


_COLS: list = []


def col_name(i: int) -> str:
    """0 → A, 25 → Z, 26 → AA…"""
    while len(_COLS) <= i:
        n, s = len(_COLS) + 1, ""
        while n:
            n, r = divmod(n - 1, 26)
            s = chr(65 + r) + s
        _COLS.append(s)
    return _COLS[i]


def sheet_name(name: str, used: set) -> str:
    """Tên trang hợp lệ (≤ 31 ký tự, không []:*?/\\), không trùng."""
    base = _SHEET_BAD.sub(" ", _BAD.sub("", str(name or "Trang"))).strip().strip("'") or "Trang"
    base = base[:31]
    out, k = base, 2
    while out.lower() in used:
        suf = f" ({k})"
        out = base[:31 - len(suf)] + suf
        k += 1
    used.add(out.lower())
    return out


class _Styles:
    """Bảng kiểu ô: 0 thường, 1 tiêu đề, còn lại theo mã định dạng số."""

    BUILTIN = {"0": 1, "0.00": 2, "General": 0}

    def __init__(self):
        self.fmts: list = []  # [(numFmtId, mã)] tự định nghĩa
        self.xfs: list = []  # numFmtId của từng kiểu (sau 2 kiểu cố định)
        self._idx: dict = {}

    def style(self, code: str, bold: bool = False) -> int:
        key = (code, bool(bold))
        if key in self._idx:
            return self._idx[key]
        fid = self.BUILTIN.get(code)
        if fid is None:
            fid = next((i for i, c in self.fmts if c == code), None)
        if fid is None:
            fid = 164 + len(self.fmts)
            self.fmts.append((fid, code))
        self.xfs.append((fid, 1 if bold else 0))
        self._idx[key] = 1 + len(self.xfs)
        return self._idx[key]

    def xml(self) -> str:
        nf = "".join(f'<numFmt numFmtId="{i}" formatCode="{_x(c)}"/>' for i, c in self.fmts)
        xfs = "".join(f'<xf numFmtId="{i}" fontId="{f}" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"'
                      + (' applyFont="1"' if f else "") + "/>" for i, f in self.xfs)
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                + (f'<numFmts count="{len(self.fmts)}">{nf}</numFmts>' if self.fmts else "")
                + '<fonts count="2"><font><sz val="11"/><name val="Arial"/><family val="2"/></font>'
                  '<font><b/><sz val="11"/><name val="Arial"/><family val="2"/></font></fonts>'
                  '<fills count="3"><fill><patternFill patternType="none"/></fill>'
                  '<fill><patternFill patternType="gray125"/></fill>'
                  '<fill><patternFill patternType="solid"><fgColor rgb="FFE8F1EA"/><bgColor indexed="64"/></patternFill>'
                  '</fill></fills><borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border>'
                  '<border><left/><right/><top/><bottom style="thin"><color rgb="FF9E9E9E"/></bottom><diagonal/>'
                  '</border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
                  f'</cellStyleXfs><cellXfs count="{2 + len(self.xfs)}">'
                  '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
                  '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" '
                  'applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>'
                + xfs + '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/>'
                  '</cellStyles></styleSheet>')


def number_format(c: Col) -> str | None:
    if c.kind == "i":
        return "0"
    if c.kind == "f":
        if c.decimals is None:
            return None
        d = max(0, min(10, int(c.decimals)))
        return "0" if d == 0 else "0." + "0" * d
    if c.kind == "d":
        return "dd/mm/yyyy"
    if c.kind == "dt":
        return "dd/mm/yyyy hh:mm:ss"
    if c.kind == "t":
        return "hh:mm:ss"
    return None


def _serial(v) -> float | None:
    if isinstance(v, dt.datetime):
        d = v.replace(tzinfo=None) if v.tzinfo is not None else v
        return (d.date() - EPOCH).days + (d.hour * 3600 + d.minute * 60 + d.second + d.microsecond / 1e6) / 86400.0
    if isinstance(v, dt.date):
        return float((v - EPOCH).days)
    if isinstance(v, dt.time):
        return (v.hour * 3600 + v.minute * 60 + v.second + v.microsecond / 1e6) / 86400.0
    return None


def _num(v) -> str | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return str(v) if -BIG_INT < v < BIG_INT else None
    if isinstance(v, float):
        return repr(v) if math.isfinite(v) else ""
    return None


class _Text:
    def __init__(self):
        self.cut = 0

    def __call__(self, v) -> str:
        s = str(v)
        if len(s) > MAX_TEXT:
            self.cut += 1
            s = s[:MAX_TEXT - 1] + "…"
        return s


def _width(c: Col, sample: list, j: int) -> float:
    if c.width:
        return c.width
    longest = len(str(c.header))
    for r in sample:
        if j < len(r) and r[j] is not None:
            v = r[j]
            n = 10 if isinstance(v, (dt.date, dt.datetime)) else len(str(v))
            if n > longest:
                longest = n
    return float(max(6, min(60, longest + 2)))


def _sheet_parts(cols: list, styles: _Styles):
    cs = []
    for c in cols:
        code = number_format(c)
        cs.append(styles.style(code) if code else 0)
    return cs


def _bold_parts(cols: list, styles: _Styles):
    return [styles.style(number_format(c) or "General", True) for c in cols]


_EMU = 9525  # EMU trên một điểm ảnh (96 dpi)
_NS_X = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
_NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _png_ok(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(8) == b"\x89PNG\r\n\x1a\n"
    except OSError:
        return False


def _write_drawings(z, drawings: list) -> None:
    """Phần hình vẽ (xl/drawings, xl/media) cho các trang có ảnh; mỗi trang một tệp hình vẽ."""
    m = 0
    for d, (idx, imgs) in enumerate(drawings, start=1):
        z.writestr(f"xl/worksheets/_rels/sheet{idx}.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   f'<Relationship Id="rId1" Type="{_NS_R}/drawing" Target="../drawings/drawing{d}.xml"/>'
                   "</Relationships>")
        anchors, rels = [], []
        for k, im in enumerate(imgs, start=1):
            m += 1
            with open(im.path, "rb") as f:
                z.writestr(f"xl/media/image{m}.png", f.read())
            rels.append(f'<Relationship Id="rId{k}" Type="{_NS_R}/image" Target="../media/image{m}.png"/>')
            cx, cy = int(im.width_px) * _EMU, int(im.height_px) * _EMU
            anchors.append(
                f"<xdr:oneCellAnchor><xdr:from><xdr:col>{int(im.col)}</xdr:col><xdr:colOff>0</xdr:colOff>"
                f"<xdr:row>{int(im.row)}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>"
                f'<xdr:ext cx="{cx}" cy="{cy}"/><xdr:pic><xdr:nvPicPr><xdr:cNvPr id="{k + 1}" name="Ảnh {k}"/>'
                '<xdr:cNvPicPr><a:picLocks noChangeAspect="1"/></xdr:cNvPicPr></xdr:nvPicPr>'
                f'<xdr:blipFill><a:blip r:embed="rId{k}"/><a:stretch><a:fillRect/></a:stretch></xdr:blipFill>'
                f'<xdr:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
                '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></xdr:spPr></xdr:pic><xdr:clientData/>'
                "</xdr:oneCellAnchor>")
        z.writestr(f"xl/drawings/drawing{d}.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   f'<xdr:wsDr xmlns:xdr="{_NS_X}" xmlns:a="{_NS_A}" xmlns:r="{_NS_R}">' + "".join(anchors)
                   + "</xdr:wsDr>")
        z.writestr(f"xl/drawings/_rels/drawing{d}.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(rels) + "</Relationships>")


def write(path: str, sheets: list, title: str = "", creator: str = "", app: str = "", progress=None, cancel=None,
          big: bool = False) -> dict:
    """Ghi các trang. Trả {'rows': số dòng dữ liệu đã ghi (trang đầu và các trang nối tiếp), 'sheets': [tên],
    'cut': số ô chữ bị cắt, 'split': số trang nối tiếp do quá giới hạn dòng}.

    progress(n_dòng) được gọi mỗi 500 dòng; cancel() → True thì dừng, ném InterruptedError (tệp dở bị xóa bởi người gọi).
    big: bảng rất lớn (> 4 GB XML khi chưa nén) — bật ZIP64 cho trang dữ liệu.
    """
    styles = _Styles()
    used: set = set()
    names, filters = [], []  # (tên, số cột, số dòng) cho bộ lọc tự động
    text = _Text()
    total = split = 0
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    drawings = []  # (số thứ tự trang, [Image])
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        idx = 0
        for sh in sheets:
            sh = _tr_sheet(sh)
            cols = list(sh.cols)
            cstyle = _sheet_parts(cols, styles)
            bstyle = None  # kiểu đậm, tạo khi gặp dòng Bold đầu tiên
            it = iter(sh.rows)
            sample, exhausted = [], False
            for r in it:
                sample.append(r)
                if len(sample) >= WIDTH_SAMPLE:
                    break
            else:
                exhausted = True
            widths = [_width(c, sample, j) for j, c in enumerate(cols)]
            part = 0
            pending = iter(sample)
            while True:
                part += 1
                idx += 1
                nm = sheet_name(sh.name if part == 1 else f"{sh.name} ({part})", used)
                n = 0
                with z.open(f"xl/worksheets/sheet{idx}.xml", "w", force_zip64=big) as f:
                    w = f.write
                    w(('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                       '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                       'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                       '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
                       'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
                       '<sheetFormatPr defaultRowHeight="15"/>').encode("utf-8"))
                    if cols:
                        w(("<cols>" + "".join(f'<col min="{j + 1}" max="{j + 1}" width="{wd:g}" customWidth="1"/>'
                                               for j, wd in enumerate(widths)) + "</cols>").encode("utf-8"))
                    w(b"<sheetData>")
                    w(('<row r="1">' + "".join(f'<c r="{col_name(j)}1" t="inlineStr" s="1"><is><t>{_x(c.header)}</t>'
                                               "</is></c>" for j, c in enumerate(cols)) + "</row>").encode("utf-8"))
                    buf = []
                    more = False
                    while True:
                        r = next(pending, None)
                        if r is None:
                            if exhausted:
                                break
                            r = next(it, None)
                            if r is None:
                                exhausted = True
                                break
                        if n >= MAX_ROWS - 1:
                            pending = itertools.chain([r], pending)  # dòng này (và phần mẫu còn lại) sang trang sau
                            more = True
                            break
                        n += 1
                        rn = n + 1
                        cells = []
                        st = cstyle
                        tx = ""
                        if isinstance(r, Bold):
                            if bstyle is None:
                                bstyle = _bold_parts(cols, styles)
                            st = bstyle
                            tx = f' s="{styles.style("General", True)}"'
                        for j, c in enumerate(cols):
                            v = r[j] if j < len(r) else None
                            if v is None or v == "":
                                continue
                            ref = col_name(j) + str(rn)
                            k = c.kind
                            if k == "b" and isinstance(v, bool):
                                cells.append(f'<c r="{ref}" t="b"><v>{1 if v else 0}</v></c>')
                                continue
                            if k in ("d", "dt", "t"):
                                sv = _serial(v)
                                if sv is not None:
                                    cells.append(f'<c r="{ref}" s="{st[j]}"><v>{sv!r}</v></c>')
                                    continue
                            elif k in ("i", "f"):
                                nv = _num(v)
                                if nv == "":
                                    continue  # NaN / vô cực: để trống
                                if nv is not None:
                                    cells.append(f'<c r="{ref}" s="{st[j]}"><v>{nv}</v></c>')
                                    continue
                            cells.append(f'<c r="{ref}" t="inlineStr"{tx}><is><t xml:space="preserve">{_x(text(v))}</t>'
                                         "</is></c>")
                        buf.append(f'<row r="{rn}">' + "".join(cells) + "</row>")
                        if len(buf) >= 500:
                            w("".join(buf).encode("utf-8"))
                            buf = []
                            total_now = total + n
                            if progress is not None:
                                progress(total_now)
                            if cancel is not None and cancel():
                                raise InterruptedError("đã dừng")
                    if buf:
                        w("".join(buf).encode("utf-8"))
                    w(b"</sheetData>")
                    if sh.filter and cols and n:
                        w(f'<autoFilter ref="A1:{col_name(len(cols) - 1)}{n + 1}"/>'.encode("utf-8"))
                    w(b'<pageMargins left="0.4" right="0.4" top="0.6" bottom="0.6" header="0.3" footer="0.3"/>'
                      b'<pageSetup paperSize="9" orientation="landscape"/>')
                    imgs = [im for im in (getattr(sh, "images", None) or []) if part == 1 and _png_ok(im.path)]
                    if imgs:
                        drawings.append((idx, imgs))
                        w(b'<drawing r:id="rId1"/>')
                    w(b"</worksheet>")
                names.append(nm)
                filters.append((nm, len(cols), n) if (sh.filter and cols and n) else None)
                total += n if (sh is sheets[0]) else 0
                if part > 1:
                    split += 1
                if not more:
                    break
            if sh is sheets[0] and progress is not None:
                progress(total)
        count = len(names)
        _write_drawings(z, drawings)
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   + ('<Default Extension="png" ContentType="image/png"/>' if drawings else "")
                   + "".join(f'<Override PartName="/xl/drawings/drawing{d + 1}.xml" '
                             'ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/>'
                             for d in range(len(drawings)))
                   + '<Override PartName="/xl/workbook.xml" '
                   'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/styles.xml" '
                   'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" '
                             'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                             for i in range(count))
                   + '<Override PartName="/docProps/core.xml" '
                     'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
                     '<Override PartName="/docProps/app.xml" '
                     'ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/></Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                   'officeDocument" Target="xl/workbook.xml"/>'
                   '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/'
                   'core-properties" Target="docProps/core.xml"/>'
                   '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                   'extended-properties" Target="docProps/app.xml"/></Relationships>')
        z.writestr("docProps/core.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
                   'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
                   'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                   f'<dc:title>{_x(title)}</dc:title><dc:creator>{_x(creator)}</dc:creator>'
                   f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created>'
                   f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified></cp:coreProperties>')
        z.writestr("docProps/app.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
                   f'<Application>{_x(app)}</Application></Properties>')
        z.writestr("xl/workbook.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   + "".join(f'<sheet name="{_x(n)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, n in enumerate(names))
                   + "</sheets>"
                   + ("<definedNames>" + "".join(
                       f'<definedName name="_xlnm._FilterDatabase" localSheetId="{i}" hidden="1">'
                       f"'{_x(f[0]).replace(chr(39), chr(39) * 2)}'!$A$1:${col_name(f[1] - 1)}${f[2] + 1}</definedName>"
                       for i, f in enumerate(filters) if f) + "</definedNames>" if any(filters) else "")
                   + "</workbook>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/'
                             f'2006/relationships/worksheet" Target="worksheets/sheet{i + 1}.xml"/>' for i in range(count))
                   + f'<Relationship Id="rId{count + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                     'relationships/styles" Target="styles.xml"/></Relationships>')
        z.writestr("xl/styles.xml", styles.xml())
    return {"rows": total, "sheets": names, "cut": text.cut, "split": split}
