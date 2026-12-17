"""Sổ ghi lỗi bị bắt: hết "lỗi im lặng".

 plugin có vài trăm chỗ `except Exception: pass`. Phần lớn là im lặng có chủ ý (tính năng phụ, dọn dẹp),
nhưng khi một chỗ trong số đó che một lỗi thật thì không ai biết.  mọi chỗ bắt rộng mà không tự báo lỗi đều
gọi `note()`: lỗi được ĐẾM theo nơi xảy ra và loại lỗi, giữ trong bộ nhớ, và đi vào “Gói chẩn đoán”.

Thiết kế cho rẻ: một lần gọi là một lần tra từ điển; chữ của lỗi chỉ lấy ở lần đầu và mỗi 50 lần; không ghi đĩa, không
gọi QGIS trừ khi bật chế độ chẩn đoán (cài đặt `diag_log`). Mô-đun này không nhập gì của plugin ở mức mô-đun để mọi tệp
đều nhập được nó mà không tạo vòng lặp nhập.
"""
from __future__ import annotations

import contextlib

import threading
import time

MAX_KEYS = 400          # số (nơi, loại lỗi) tối đa được nhớ
ECHO_FIRST = 3          # chế độ chẩn đoán: chỉ đưa 3 lần đầu của mỗi nơi ra bảng nhật ký của QGIS
TAG = "Forest and Parcel Toolkit · chẩn đoán"
_LOCK = threading.Lock()
_NOTES: dict = {}       # (nơi, loại) → [số lần, lần đầu, lần cuối, chữ]
_DIAG = [None]          # None = chưa đọc cài đặt; True / False


def _diag_on() -> bool:
    if _DIAG[0] is None:
        try:
            from .. import settings

            _DIAG[0] = bool(settings.get_bool("diag_log", False))
        except Exception:  # im lặng có chủ ý: chạy ngoài QGIS (kiểm thử thuần) thì không có cài đặt
            _DIAG[0] = False
    return bool(_DIAG[0])


def set_diag(on: bool) -> None:
    """Bật / tắt việc đưa lỗi bị bắt ra bảng nhật ký của QGIS (thẻ “Forest and Parcel Toolkit · chẩn đoán”)."""
    _DIAG[0] = bool(on)
    with contextlib.suppress(Exception):  # im lặng có chủ ý: chạy ngoài QGIS thì chỉ đổi trong bộ nhớ
        from .. import settings

        settings.put("diag_log", bool(on))


def note(where: str, exc: BaseException | None = None, msg: str = "") -> None:
    """Ghi nhận một lỗi đã bị bắt. where: 'gói.mô_đun:hàm'. Không bao giờ ném lỗi."""
    with contextlib.suppress(Exception):  # im lặng có chủ ý: sổ ghi lỗi không được phép tự gây lỗi
        kind = type(exc).__name__ if exc is not None else "ghi chú"
        key = (where, kind)
        now = time.time()
        with _LOCK:
            row = _NOTES.get(key)
            if row is None:
                if len(_NOTES) >= MAX_KEYS:  # bỏ mục cũ nhất theo lần cuối
                    old = min(_NOTES, key=lambda k: _NOTES[k][2])
                    _NOTES.pop(old, None)
                row = _NOTES[key] = [0, now, now, ""]
            row[0] += 1
            row[2] = now
            n = row[0]
            if n == 1 or n % 50 == 0:
                row[3] = (msg or (str(exc) if exc is not None else ""))[:300]
            text = row[3]
        if n <= ECHO_FIRST and _diag_on():
            from qgis.core import Qgis, QgsMessageLog

            QgsMessageLog.logMessage(f"{where}: {kind}: {text}", TAG, Qgis.MessageLevel.Info)


def recent(limit: int = 200) -> list:
    """[{'noi', 'loai', 'so_lan', 'lan_dau', 'lan_cuoi', 'chu'}] xếp theo lần cuối, mới nhất trước."""
    with _LOCK:
        rows = [(k[0], k[1], v[0], v[1], v[2], v[3]) for k, v in _NOTES.items()]
    rows.sort(key=lambda r: -r[4])
    return [{"noi": r[0], "loai": r[1], "so_lan": r[2], "lan_dau": _ts(r[3]), "lan_cuoi": _ts(r[4]), "chu": r[5]}
            for r in rows[:max(0, int(limit))]]


def count() -> int:
    with _LOCK:
        return sum(v[0] for v in _NOTES.values())


def clear() -> None:
    with _LOCK:
        _NOTES.clear()


def _ts(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


def text(limit: int = 200) -> str:
    rows = recent(limit)
    if not rows:
        return "Chưa ghi nhận lỗi bị bắt nào trong phiên QGIS này."
    out = [f"{len(rows)} nơi có lỗi bị bắt trong phiên QGIS này (mới nhất trước):"]
    for r in rows:
        out.append(f"  {r['lan_cuoi']}  ×{r['so_lan']:<4d} {r['noi']}  [{r['loai']}]  {r['chu']}")
    return "\n".join(out)
