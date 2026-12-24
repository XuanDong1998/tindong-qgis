"""Bản sao lưu bảng MapInfo: xem các bản sao lưu của một bảng (.TAB) trong _td_saoluu và thay bảng bằng bản đã
chọn — dùng để khôi phục bảng HỎNG (không đọc được, QGIS đếm “-2” lô sau một lần lưu lỗi) hoặc trả về một bản cũ.

Bảng hiện tại không bị xóa: dời vào _td_saoluu/<tên>_hong_<giờ>/ (bảng hỏng) hoặc <tên>_truoc_khi_hoan_lai_<giờ>/.
Lõi: core/field_rewrite.py (restore — chép bản sao lưu, các lớp QGIS nhả tệp, đổi tên từng tệp, đọc lại đủ số lô).
"""
from __future__ import annotations

import os

from qgis.core import Qgis
from qgis.PyQt.QtCore import QCoreApplication, Qt, QUrl
from qgis.PyQt.QtGui import QColor, QDesktopServices
from qgis.PyQt.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QMessageBox, QTableWidget,
                                 QTableWidgetItem, QVBoxLayout)

from ..core import field_rewrite as FR
from ..core import safe as K
from ..core.log import note as _log_note
from ..i18n.qtx import QDialog as _td_QDialog, QLabel as _td_QLabel, QMessageBox as _td_QMessageBox, QPushButton as _td_QPushButton
from ..i18n.qtx import tbar as _tdbar

TITLE = "Bản sao lưu bảng MapInfo — Forest and Parcel Toolkit"
HEAD = ["Thời điểm", "Loại bản sao lưu", "Số lô đọc được", "Thư mục"]


def lose_text(names: list) -> str:
    return "Khôi phục sẽ bỏ các thay đổi chưa lưu của lớp: " + ", ".join(f"“{n}”" for n in names) + "."


class BackupDialog(_td_QDialog):
    def __init__(self, iface, layer, parent=None, broken: bool = False, project=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.iface, self.layer, self.project = iface, layer, project
        self.is_broken = bool(broken)
        self.items: list = []
        self.result: dict = {}
        self.setWindowTitle(f"{TITLE} · {layer.name()}")
        v = QVBoxLayout(self)
        self.head = _td_QLabel()
        self.head.setWordWrap(True)
        self.head.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.head)
        self.tbl = QTableWidget(0, len(HEAD))
        self.tbl.setHorizontalHeaderLabels(HEAD)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.tbl.horizontalHeader().setStretchLastSection(True)
        self.tbl.itemSelectionChanged.connect(self._sel)
        v.addWidget(self.tbl, 1)
        self.status = _td_QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        r = QHBoxLayout()
        self.b_restore = _td_QPushButton("Khôi phục bản đã chọn")
        self.b_open = _td_QPushButton("Mở thư mục")
        self.b_reload = _td_QPushButton("Tải lại danh sách")
        b_close = _td_QPushButton("Đóng")
        r.addWidget(self.b_restore)
        r.addWidget(self.b_open)
        r.addWidget(self.b_reload)
        r.addStretch(1)
        r.addWidget(b_close)
        v.addLayout(r)
        self.b_restore.clicked.connect(lambda _c=False: self.restore())
        self.b_open.clicked.connect(lambda _c=False: self.open_folder())
        self.b_reload.clicked.connect(lambda _c=False: self.load())
        b_close.clicked.connect(self.accept)
        self.resize(860, 420)
        self.load()

    def _say(self, text: str):
        self.status.setText(text)
        QCoreApplication.processEvents()

    def load(self):
        name = K.esc(self.layer.name())
        if self.is_broken:
            self.head.setText(
                f"<b style='color:#b71c1c'>Bảng “{name}” hiện không đọc được</b> (thường do một lần lưu thay đổi cấu "
                "trúc trường bị lỗi: tệp .TAB đã khai cấu trúc mới mà tệp .DAT vẫn cấu trúc cũ). Chọn một bản sao lưu "
                "<b>đọc được</b> rồi bấm <i>Khôi phục bản đã chọn</i>. Tệp hỏng không bị xóa — dời vào "
                "_td_saoluu/&lt;tên&gt;_hong_&lt;giờ&gt; để đối chiếu.")
        else:
            self.head.setText(
                f"Các bản sao lưu của bảng “{name}” (mới nhất trước). Khôi phục = thay bảng bằng bản đã chọn; bảng "
                "hiện tại giữ lại trong _td_saoluu/&lt;tên&gt;_truoc_khi_hoan_lai_&lt;giờ&gt;.")
        self._say("Đang đọc các bản sao lưu…")
        try:
            self.items = FR.backups(self.layer, check=True)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.field_backups:load", e)
            self.items = []
        self.tbl.setRowCount(len(self.items))
        first_ok = -1
        for r, b in enumerate(self.items):
            when = b["when"].strftime("%d/%m/%Y %H:%M:%S") if b.get("when") else "?"
            n = b.get("n")
            cells = [when, FR.KIND_TEXT.get(b["kind"], b["kind"]),
                     ("không đọc được" if n is not None and n < 0 else str(n)), os.path.basename(b["folder"])]
            for c, t in enumerate(cells):
                it = QTableWidgetItem(t)
                it.setToolTip(K.tip(b["folder"]))
                if n is not None and n < 0:
                    it.setForeground(QColor("#9e9e9e"))
                self.tbl.setItem(r, c, it)
            if first_ok < 0 and n is not None and n >= 0:
                first_ok = r
        self.tbl.resizeColumnsToContents()
        if first_ok >= 0:
            self.tbl.selectRow(first_ok)
        self._say(f"{len(self.items)} bản sao lưu" + ("" if self.items else
                                                      " — không thấy bản nào trong _td_saoluu cạnh bảng"))
        self._sel()

    def current(self) -> int:
        rows = self.tbl.selectionModel().selectedRows() if self.tbl.selectionModel() else []
        return rows[0].row() if rows else -1

    def _sel(self):
        r = self.current()
        ok = 0 <= r < len(self.items) and (self.items[r].get("n") or 0) >= 0 and self.items[r].get("n") is not None
        self.b_restore.setEnabled(bool(ok))
        self.b_open.setEnabled(0 <= r < len(self.items))

    def open_folder(self):
        r = self.current()
        if 0 <= r < len(self.items):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.items[r]["folder"]))

    def restore(self, row: int | None = None, confirm: bool = True) -> dict:
        r = self.current() if row is None else row
        if not (0 <= r < len(self.items)):
            return {"ok": False, "why": "chưa chọn bản sao lưu"}
        b = self.items[r]
        if b.get("n") is None or b["n"] < 0:
            self._say("Bản sao lưu này không đọc được — chọn bản khác.")
            return {"ok": False, "why": "bản sao lưu không đọc được"}
        if confirm and self.iface is not None:
            q = (f"Thay bảng “{self.layer.name()}” bằng bản sao lưu {FR.describe(b)}?\n\n"
                 + ("Bảng hỏng hiện tại được dời vào _td_saoluu/…_hong_<giờ> (không xóa)."
                    if self.is_broken else
                    "Bảng hiện tại được giữ lại trong _td_saoluu/…_truoc_khi_hoan_lai_<giờ>."))
            busy = FR.unsaved(self.layer, self.project) if self.is_broken else []
            btn = QMessageBox.StandardButton
            if busy:
                q += "\n\n" + lose_text(busy)
            if "<" in self.layer.name():
                q = K.tip(q)                            # a tag in the name's line would turn the whole text into HTML
            if _td_QMessageBox.question(self, TITLE, q, btn.Yes | btn.No, btn.No if busy else btn.NoButton) != btn.Yes:
                return {"ok": False, "why": "bạn đã hủy"}
        self._say("Đang khôi phục — chép bản sao lưu, QGIS nhả tệp, thay từng tệp…")
        for btn in (self.b_restore, self.b_reload):
            btn.setEnabled(False)
        try:
            res = FR.restore(self.layer, b["folder"], project=self.project,
                             tag=FR.TAG_BROKEN if self.is_broken else FR.TAG_UNDO, force=self.is_broken,
                             status=self._say)
        finally:
            self.b_reload.setEnabled(True)
        self.result = res
        if res["ok"]:
            msg = f"Đã khôi phục “{self.layer.name()}”: {res['n']} lô ({FR.describe(b)})."
            if res.get("old"):
                msg += f" Bảng trước khi khôi phục: {res['old']}"
            self.is_broken = False
            self._push(Qgis.MessageLevel.Success, msg)
            self.load()
            self._say(msg)
        else:
            self._say(f"Chưa khôi phục được: {res['why']}")
            self._sel()
        return res

    def _push(self, level, text: str):
        if self.iface is None:
            return
        try:
            _tdbar(self.iface.messageBar()).pushMessage("Forest and Parcel Toolkit", K.esc(text), level, 12)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.field_backups:_push", e)


def open_for(iface, layer, broken: bool | None = None, project=None):
    from . import fit

    if broken is None:
        broken = FR.broken(layer)
    d = BackupDialog(iface, layer, broken=broken, project=project)
    fit.show(d)
    return d
