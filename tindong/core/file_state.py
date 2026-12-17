"""Trạng thái tệp bảng trên đĩa — thuần Python, không cần QGIS.

- dbase_counts: số bản ghi và số bản ghi ĐÁNH DẤU XÓA trong tệp dBase (.DAT của MapInfo TAB, .DBF của Shapefile).
  Hàng xóa trong QGIS / MapInfo chỉ được đánh dấu (“*”) cho tới khi bảng được đóng gói (Pack); MapInfo hiện chúng
  thành vạch xám trong cửa sổ Browser.
- holders: chương trình nào khác đang mở tệp (Windows Restart Manager) — để báo “MapInfo Pro đang mở bảng” thay vì
  thử thay tệp rồi thất bại.
- tab_index_risk: cột chữ có chỉ mục (.IND) của bảng MapInfo có bảng mã khác UTF-8 — GDAL lọc “=” / “IN” theo
  chỉ mục bỏ sót giá trị có dấu (xem core/localfilter.py). Chỉ đọc phần đầu tệp .TAB (tên, kiểu cột), không đọc dữ liệu.
"""
from __future__ import annotations

import os
import re
import struct

from .log import note as _log_note


def dbase_counts(path: str) -> tuple:
    """(số bản ghi, số bản ghi đánh dấu xóa) của một tệp dBase (.dat của MapInfo, .dbf của Shapefile) — chỉ đọc đầu tệp
    và byte cờ xóa đầu mỗi bản ghi, không đọc giá trị các ô. Không đọc được: (None, None)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(32)
            if len(head) < 12:
                return None, None
            n = struct.unpack("<I", head[4:8])[0]
            hl = struct.unpack("<H", head[8:10])[0]
            rl = struct.unpack("<H", head[10:12])[0]
            if rl <= 0 or hl < 32:
                return None, None
            fh.seek(hl)
            deleted, left = 0, n
            step = max(1, (1 << 20) // rl)
            while left > 0:
                k = min(step, left)
                data = fh.read(k * rl)
                got = len(data) // rl
                deleted += data[0:got * rl:rl].count(0x2A)            # “*” = bản ghi đã xóa, chờ đóng gói
                left -= k
                if got < k:
                    break
            return n, deleted
    except (OSError, struct.error) as e:
        _log_note("core.file_state:dbase_counts", e)
        return None, None


def holders(files: list) -> list:
    """Windows: [(mã tiến trình, tên chương trình)] các chương trình KHÁC (không tính tiến trình này) đang mở một trong
    các tệp — hỏi Windows qua Restart Manager (rstrtmgr.dll), không mở / khóa tệp. Máy khác Windows, hoặc không hỏi
    được: [] (không bao giờ ném lỗi)."""
    if os.name != "nt" or not files:
        return []
    try:
        import ctypes
        from ctypes import wintypes

        rm = ctypes.WinDLL("rstrtmgr")

        class RmUniqueProcess(ctypes.Structure):
            _fields_ = [("dwProcessId", wintypes.DWORD), ("ProcessStartTime", wintypes.FILETIME)]

        class RmProcessInfo(ctypes.Structure):
            _fields_ = [("Process", RmUniqueProcess), ("strAppName", wintypes.WCHAR * 256),
                        ("strServiceShortName", wintypes.WCHAR * 64), ("ApplicationType", ctypes.c_int),
                        ("AppStatus", wintypes.ULONG), ("TSSessionId", wintypes.DWORD), ("bRestartable", wintypes.BOOL)]

        rm.RmStartSession.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.c_wchar_p]
        rm.RmStartSession.restype = wintypes.DWORD
        rm.RmRegisterResources.argtypes = [wintypes.DWORD, wintypes.UINT, ctypes.POINTER(ctypes.c_wchar_p),
                                           wintypes.UINT, ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p]
        rm.RmRegisterResources.restype = wintypes.DWORD
        rm.RmGetList.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT),
                                 ctypes.POINTER(RmProcessInfo), ctypes.POINTER(wintypes.DWORD)]
        rm.RmGetList.restype = wintypes.DWORD
        rm.RmEndSession.argtypes = [wintypes.DWORD]
        rm.RmEndSession.restype = wintypes.DWORD
        handle = wintypes.DWORD(0)
        key = ctypes.create_unicode_buffer(33)                    # CCH_RM_SESSION_KEY + 1
        if rm.RmStartSession(ctypes.byref(handle), 0, key) != 0:
            return []
        try:
            names = (ctypes.c_wchar_p * len(files))(*files)
            if rm.RmRegisterResources(handle, len(files), names, 0, None, 0, None) != 0:
                return []
            need, have, why = wintypes.UINT(0), wintypes.UINT(0), wintypes.DWORD(0)
            buf = None
            for _k in range(4):
                size = max(int(need.value), 8)
                buf = (RmProcessInfo * size)()
                have.value = size
                r = rm.RmGetList(handle, ctypes.byref(need), ctypes.byref(have), buf, ctypes.byref(why))
                if r == 0:
                    break
                if r != 234:                                      # ERROR_MORE_DATA: thêm chỗ rồi hỏi lại
                    return []
            else:
                return []
            me, out = os.getpid(), []
            for i in range(min(int(have.value), len(buf))):
                pid = int(buf[i].Process.dwProcessId)
                if pid and pid != me and pid not in [p for p, _n in out]:
                    out.append((pid, (buf[i].strAppName or "").strip() or f"chương trình mã {pid}"))
            return out
        finally:
            rm.RmEndSession(handle)
    except Exception as e:  # noqa: BLE001 — chỉ để báo rõ hơn: hỏi không được thì coi như không biết
        _log_note("core.file_state:holders", e)
        return []


def holders_text(holders: list) -> str:
    """“MapInfo Pro”, “MapInfo Pro và Excel”… (tên chương trình, không trùng)."""
    names = []
    for _pid, name in holders or []:
        if name not in names:
            names.append(name)
    if not names:
        return ""
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " và " + names[-1]


# ---------------- bảng MapInfo: cột chữ có chỉ mục + bảng mã khác UTF-8 ----------------
_RX_CHARSET = re.compile(r'\bCharset\s+"([^"]*)"', re.IGNORECASE)
_RX_FIELDS = re.compile(r"^\s*Fields\s+(\d+)\s*$", re.IGNORECASE)
_RX_CHAR = re.compile(r'^\s*("[^"]+"|\S+)\s+Char\s*\(\s*\d+\s*\)(.*)$', re.IGNORECASE)
_RX_INDEX = re.compile(r"\bIndex\s+\d+", re.IGNORECASE)
SAFE_CHARSETS = ("utf-8", "utf8", "neutral", "")


def tab_charset(text: str) -> str:
    """Bảng mã khai báo trong phần đầu tệp .TAB (`Charset "WindowsLatin1"`); không có: ''."""
    m = _RX_CHARSET.search(text or "")
    return m.group(1).strip() if m else ""


def tab_indexed_char_fields(text: str) -> list:
    """Tên các cột Char có chỉ mục (`… Char (40) Index 1 ;`) trong khối Fields của phần đầu tệp .TAB."""
    out, left = [], None
    for line in (text or "").splitlines():
        if left is None:
            m = _RX_FIELDS.match(line)
            if m:
                left = int(m.group(1))
            continue
        if left <= 0:
            break
        left -= 1
        m = _RX_CHAR.match(line)
        if m and _RX_INDEX.search(m.group(2) or ""):
            out.append(m.group(1).strip('"'))
    return out


def tab_header_index_risk(text: str) -> list:
    """Cột chữ có chỉ mục mà GDAL lọc theo chỉ mục sẽ bỏ sót chữ có dấu: chỉ khi bảng mã khác UTF-8 / Neutral (GDAL đổi
    chữ sang UTF-8 khi đọc nhưng tra chỉ mục bằng chữ UTF-8). Rỗng: không có rủi ro này."""
    if tab_charset(text).lower() in SAFE_CHARSETS:
        return []
    return tab_indexed_char_fields(text)


def tab_index_risk(path: str) -> list:
    """Như tab_header_index_risk cho một tệp .TAB bảng thường (Type NATIVE); đọc tối đa 64 KB đầu tệp."""
    try:
        if not path or not path.lower().endswith(".tab") or not os.path.isfile(path):
            return []
        with open(path, "rb") as fh:
            head = fh.read(65536).decode("latin-1", "replace")
        if not re.search(r"\bType\s+NATIVE\b", head, re.IGNORECASE):
            return []
        return tab_header_index_risk(head)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.file_state:tab_index_risk", _td_e)
        return []
