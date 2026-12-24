"""Lớp bảo vệ lệnh menu / nút: lỗi trong một lệnh hiện MỘT dòng trên thanh thông báo kèm nút “Chi tiết”, ghi
đầy đủ vào thẻ nhật ký “Forest and Parcel Toolkit” — không bật hộp lỗi Python, không làm hỏng các lệnh khác."""
from __future__ import annotations

import traceback

from qgis.core import Qgis, QgsMessageLog
from ..core import safe as K
from ..core.log import note as _log_note
from ..i18n.qtx import QMessageBox as _td_QMessageBox, QPushButton as _td_QPushButton
from ..i18n.qtx import tbar as _tdbar

LOG_TAG = "Forest and Parcel Toolkit"
last_error: dict = {}


def report(iface, label: str, exc: BaseException) -> str:
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    QgsMessageLog.logMessage(f"{label}: {tb}", LOG_TAG, Qgis.MessageLevel.Critical)
    last_error.update(label=label, text=tb)
    if iface is None:
        return tb
    try:
        from qgis.gui import QgsMessageBarItem

        mb = _tdbar(iface.messageBar())
        w = QgsMessageBarItem("Forest and Parcel Toolkit", f"“{K.esc(label)}” gặp lỗi: {K.esc(exc)}")     # drawn as HTML
        b = _td_QPushButton("Chi tiết")

        def show():
            box = _td_QMessageBox(iface.mainWindow())
            box.setWindowTitle(f"Lỗi — {label}")
            box.setText(K.tip(f"“{label}” gặp lỗi. Đã ghi đầy đủ vào Nhật ký ▸ thẻ “Forest and Parcel Toolkit”."))
            box.setDetailedText(tb)
            box.exec()

        b.clicked.connect(lambda _c=False: show())
        w.layout().addWidget(b)
        mb.pushWidget(w, Qgis.MessageLevel.Warning, 15)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.guard:report", _td_e)
    return tb


def guard(iface, label: str, fn):
    """Bọc hàm không tham số: chạy fn(); lỗi → report()."""
    def run(*_a):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            report(iface, label, e)
            return None
    run.__wrapped__ = fn
    return run
