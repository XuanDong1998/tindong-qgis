"""Đọc XML an toàn cho tệp người dùng đưa vào (QML, XML ký hiệu, GPX, danh sách nền, XLSX).

Python không tự tải DTD hay thực thể bên ngoài, và libexpat  đã chặn kiểu tấn công nở thực thể ("billion
laughs"). Mô-đun này chặn thêm một lớp, giống tùy chọn forbid_entities của defusedxml: tệp có khai báo thực thể
(<!ENTITY …>) bị từ chối trước khi tới trình phân tích. Khai báo <!DOCTYPE …> không kèm thực thể vẫn đọc bình thường
(tệp QML, QGS, XML ký hiệu do QGIS ghi đều có dòng này).

Dùng thay cho xml.etree.ElementTree: fromstring, parse, iterparse; các tên khác (Element, SubElement, tostring,
ParseError, ElementTree) giữ nguyên của thư viện chuẩn.
"""
from __future__ import annotations

import io
import xml.etree.ElementTree as _ET  # nosec B405  # mọi lần phân tích đi qua bước kiểm tra bên dưới

Element = _ET.Element
SubElement = _ET.SubElement
ElementTree = _ET.ElementTree
ParseError = _ET.ParseError
tostring = _ET.tostring

_MARK = "<!ENTITY"
_BMARK = _MARK.encode("ascii")
_CHUNK = 64 * 1024


class UnsafeXML(ValueError):
    """Tệp XML có khai báo thực thể (<!ENTITY …>): không đọc."""

    def __init__(self, where: str = ""):
        super().__init__("Tệp XML có khai báo thực thể (<!ENTITY) — plugin không đọc loại tệp này"
                         + (f": {where}" if where else ""))


def _wide(head: bytes) -> str | None:
    """Mã hóa không tương thích ASCII (UTF-16/32) thì trả tên mã để giải mã trước khi kiểm; còn lại None."""
    if head.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return "utf-32"
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    if b"\x00" in head[:64]:
        if head[:4] in (b"<\x00\x00\x00",):
            return "utf-32-le"
        if head[:4] in (b"\x00\x00\x00<",):
            return "utf-32-be"
        return "utf-16-le" if head[1:2] == b"\x00" else "utf-16-be"
    return None


def check(data, where: str = "") -> None:
    """Báo UnsafeXML nếu dữ liệu (str hoặc bytes) có khai báo thực thể."""
    if isinstance(data, str):
        if _MARK in data:
            raise UnsafeXML(where)
        return
    raw = bytes(data)
    enc = _wide(raw[:64])
    if enc:
        if _MARK in raw.decode(enc, "replace"):
            raise UnsafeXML(where)
    elif _BMARK in raw:
        raise UnsafeXML(where)


class _Guard:
    """Bọc tệp nhị phân: kiểm từng đoạn đọc ra (có phần gối đầu để không lọt dấu hiệu nằm vắt qua hai đoạn)."""

    def __init__(self, fh, where: str = ""):
        self.fh = fh
        self.where = where
        self.tail = b""
        self.wide = None
        self.first = True

    def read(self, n: int = -1) -> bytes:
        b = self.fh.read(n)
        if self.first:
            self.first = False
            self.wide = _wide(bytes(b[:64]))
        if self.wide:
            return b  # tệp UTF-16/32 đã được kiểm toàn bộ ở _open_checked
        if b:
            if _BMARK in self.tail + b:
                raise UnsafeXML(self.where)
            self.tail = bytes(b[-(len(_BMARK) - 1):])
        return b


def _open_checked(source):
    """Trả (đối tượng đọc được đã bọc kiểm tra, tệp cần đóng hoặc None)."""
    close = None
    if not hasattr(source, "read"):
        fh = open(source, "rb")
        close = fh
        where = str(source)
    else:
        fh = source
        where = getattr(source, "name", "") or ""
    head = fh.peek(64)[:64] if hasattr(fh, "peek") else b""
    if head and _wide(bytes(head)):
        data = fh.read()
        check(data, where)
        return io.BytesIO(data), close
    if not head:
        # không xem trước được (VD tệp trong zip): đọc đoạn đầu, kiểm mã hóa, ghép lại
        first = fh.read(_CHUNK)
        if _wide(bytes(first[:64])):
            data = first + fh.read()
            check(data, where)
            return io.BytesIO(data), close
        g = _Guard(_Prefixed(first, fh), where)
        return g, close
    return _Guard(fh, where), close


class _Prefixed:
    """Đọc phần đã lấy trước rồi tới phần còn lại của tệp."""

    def __init__(self, first: bytes, fh):
        self.buf = first
        self.fh = fh

    def read(self, n: int = -1) -> bytes:
        if self.buf:
            if n is None or n < 0:
                out, self.buf = self.buf + self.fh.read(), b""
                return out
            out, self.buf = self.buf[:n], self.buf[n:]
            return out
        return self.fh.read(n)


def fromstring(data):
    """Như ElementTree.fromstring, có kiểm khai báo thực thể."""
    check(data)
    return _ET.fromstring(data)  # nosec B314  # đã kiểm ở dòng trên


def parse(source):
    """Như ElementTree.parse (đường dẫn hoặc tệp nhị phân), có kiểm khai báo thực thể."""
    fh, close = _open_checked(source)
    try:
        return _ET.parse(fh)  # nosec B314  # đọc qua lớp kiểm tra _Guard
    finally:
        if close is not None:
            close.close()


def iterparse(source, events=None):
    """Như ElementTree.iterparse, có kiểm khai báo thực thể theo từng đoạn đọc."""
    fh, close = _open_checked(source)
    try:
        yield from _ET.iterparse(fh, events=events)  # nosec B314  # đọc qua lớp kiểm tra _Guard
    finally:
        if close is not None:
            close.close()
