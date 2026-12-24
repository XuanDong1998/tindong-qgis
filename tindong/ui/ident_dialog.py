"""Hộp “Nhận diện lớp”: xem plugin đã nhận lớp là loại bản đồ gì, trường nào là gì (và nhận bằng cách nào),
sửa khi sai; phần sửa nhớ cho mọi lớp cùng cấu trúc và dùng cho nhãn, thông tin lô đang chọn, thanh gợi ý."""
from __future__ import annotations

import html

from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtWidgets import (QComboBox, QDialogButtonBox, QHBoxLayout, QHeaderView, QTableWidget, QTableWidgetItem,
                                 QVBoxLayout)

from ..core import fingerprint as FP
from ..core import layer_ident as LI
from ..core import safe as K
from . import fit
from ..core.log import note as _log_note
from .. import i18n as I18N
from ..i18n.qtx import QDialog as _td_QDialog, QLabel as _td_QLabel, QPushButton as _td_QPushButton

TITLE = "Nhận diện lớp — Forest and Parcel Toolkit"
NONE = "(không có)"


class IdentDialog(_td_QDialog):
    def __init__(self, iface, layer, parent=None, on_saved=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.setWindowTitle(TITLE)
        self.iface = iface
        self.layer = layer
        self.on_saved = on_saved
        self.idn = LI.identify(layer, force=True)
        self.auto = self.idn if not self.idn.overridden else self._auto_only()
        names = layer.fields().names()
        self.fields = names
        v = QVBoxLayout(self)
        head = _td_QLabel(f"<b>“{html.escape(layer.name())}”</b> — " + f"{self.idn.n:,}".replace(",", ".") + " đối tượng" +
                      {"polygon": ", lớp vùng", "line": ", lớp đường", "point": ", lớp điểm",
                       "none": ", bảng không hình"}.get(self.idn.geom, ""))
        head.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(head)
        r = QHBoxLayout()
        r.addWidget(_td_QLabel("Loại bản đồ"))
        self.type_cb = QComboBox()
        for k, t in FP.TYPES.items():
            self.type_cb.addItem(t, k)
        self.type_cb.setCurrentIndex(max(0, self.type_cb.findData(self.idn.type)))
        r.addWidget(self.type_cb, 1)
        self.conf = _td_QLabel(f"độ tin cậy {round(100 * self.idn.confidence)}%")
        r.addWidget(self.conf)
        v.addLayout(r)
        why = "; ".join(self.idn.why) if self.idn.why else ""
        self.why = _td_QLabel(("Lý do: " + why) if why else "")
        self.why.setWordWrap(True)
        self.why.setTextFormat(Qt.TextFormat.PlainText)     # names fields, like the notes below
        self.why.setStyleSheet("color:#555;")
        v.addWidget(self.why)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Vai trò", "Trường", "Nhận bằng", "Giá trị mẫu"])
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        hh.setStretchLastSection(True)
        hh.resizeSection(0, 165)
        hh.resizeSection(2, 300)
        self.table.setWordWrap(True)
        self.table.setAlternatingRowColors(True)
        self._rows_timer = QTimer(self)  # cao hàng tính lại sau khi cột đổi rộng (cột cuối giãn theo cửa sổ)
        self._rows_timer.setSingleShot(True)
        self._rows_timer.setInterval(0)
        self._rows_timer.timeout.connect(self.table.resizeRowsToContents)
        hh.sectionResized.connect(lambda *_a: self._rows_timer.start())
        self.table.verticalHeader().setVisible(False)
        v.addWidget(self.table, 1)
        notes = []
        if self.idn.tcvn:
            notes.append("Chữ TCVN3: " + ", ".join(sorted(self.idn.tcvn)) + " (plugin đọc tự đổi sang Unicode).")
        if self.idn.personal:
            notes.append("Dữ liệu cá nhân: " + ", ".join(f"{k} ({FP.PERSONAL_KINDS.get(x, (x,))[0].lower()})"
                                                       for k, x in sorted(self.idn.personal.items())) +
                         " — không hiện trong nhãn, thông tin lô nếu bạn không bật.")
        crs = self.idn.crs or {}
        if crs.get("status") not in (None, "ok", "unknown"):
            notes.append("Hệ tọa độ: " + crs.get("note", ""))
        self.notes = _td_QLabel("\n".join(notes))
        self.notes.setWordWrap(True)
        self.notes.setTextFormat(Qt.TextFormat.PlainText)
        v.addWidget(self.notes)
        bb = QDialogButtonBox()
        self.b_save = _td_QPushButton("Lưu cho lớp cùng cấu trúc")
        self.b_save.setToolTip("Nhớ theo bộ tên trường: mở lớp khác cùng cấu trúc cũng nhận như thế này")
        self.b_reset = _td_QPushButton("Về tự nhận")
        self.b_reset.setEnabled(self.idn.overridden)
        bb.addButton(self.b_save, QDialogButtonBox.ButtonRole.AcceptRole)
        bb.addButton(self.b_reset, QDialogButtonBox.ButtonRole.ResetRole)
        bb.addButton(QDialogButtonBox.StandardButton.Close)
        self.b_save.clicked.connect(self.save)
        self.b_reset.clicked.connect(self.reset)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.choice: dict = {}
        self.type_cb.currentIndexChanged.connect(lambda _i: self._fill())
        self._fill()
        self.resize(900, 600)

    def _auto_only(self):
        """Kết quả tự nhận (bỏ phần bạn đã sửa) để cột “Nhận bằng” nói đúng."""
        ov = LI.override(self.idn.fingerprint)
        LI.S.forget(LI.MEM, self.idn.fingerprint)
        LI.invalidate(self.layer.id())
        try:
            return LI.identify(self.layer, force=True)
        finally:
            if ov:
                LI.S.remember(LI.MEM, self.idn.fingerprint, ov, limit=300)
            LI.invalidate(self.layer.id())

    def roles_shown(self) -> list:
        t = self.type_cb.currentData()
        keys = list(LI.KEY_ROLES.get(t, []))
        for k in self.idn.roles:
            if k not in keys:
                keys.append(k)
        for k in self.choice:
            if k not in keys:
                keys.append(k)
        if not keys:
            keys = ["name"]
        order = list(FP.ROLE_NAMES)
        head = LI.KEY_ROLES.get(t, [])
        return head + sorted([k for k in keys if k not in head], key=lambda k: order.index(k) if k in order else 999)

    def _fill(self):
        self._read()
        keys = self.roles_shown()
        self.table.setRowCount(len(keys))
        for i, role in enumerate(keys):
            it = I18N.uitem(QTableWidgetItem(FP.ROLE_NAMES.get(role, role)))
            it.setData(Qt.ItemDataRole.UserRole, role)
            it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(i, 0, it)
            cb = QComboBox()
            cb.addItem(NONE, "")
            for n in self.fields:
                cb.addItem(n, n)
            cur = self.choice.get(role, self.idn.roles.get(role, ""))
            cb.setCurrentIndex(max(0, cb.findData(cur)))
            cb.currentIndexChanged.connect(lambda _x, r=i: self._changed(r))
            self.table.setCellWidget(i, 1, cb)
            self._row_info(i)
        self.table.resizeRowsToContents()

    def _row_info(self, i: int):
        role = self.table.item(i, 0).data(Qt.ItemDataRole.UserRole)
        cb = self.table.cellWidget(i, 1)
        f = cb.currentData() or ""
        auto_f = self.auto.roles.get(role, "")
        if f and f == auto_f:
            how = self.auto.how.get(role, "tên")
        elif f:
            how = "bạn chọn" if f == self.idn.roles.get(role) and self.idn.overridden else "bạn chọn (chưa lưu)"
        else:
            how = ""
        it = I18N.uitem(QTableWidgetItem(how))
        it.setToolTip(K.tip(I18N.tr(how)))
        self.table.setItem(i, 2, it)
        vals = LI.field_values(self.layer, f, f in self.idn.tcvn, 3) if f else []
        cell = QTableWidgetItem(" · ".join(vals))
        if f and f in self.idn.personal:
            cell = I18N.uitem(QTableWidgetItem("(dữ liệu cá nhân — không hiện)"))
        self.table.setItem(i, 3, cell)

    def _changed(self, i: int):
        self._row_info(i)
        self._read()

    def _read(self):
        for i in range(self.table.rowCount()):
            it = self.table.item(i, 0)
            cb = self.table.cellWidget(i, 1)
            if it is not None and cb is not None:
                self.choice[it.data(Qt.ItemDataRole.UserRole)] = cb.currentData() or ""

    def result_roles(self) -> dict:
        self._read()
        return dict(self.choice)

    def save(self):
        roles = self.result_roles()
        t = self.type_cb.currentData()
        # chỉ ghi phần khác tự nhận (đổi cấu trúc nhận sau này vẫn theo bản mới của plugin)
        diff = {k: v for k, v in roles.items() if v != self.auto.roles.get(k, "")}
        if diff or t != self.auto.type:
            LI.save_override(self.idn.fingerprint, t if t != self.auto.type else "", diff)
        else:
            LI.clear_override(self.idn.fingerprint)
        if self.on_saved is not None:
            try:
                self.on_saved(self.layer)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.ident_dialog:IdentDialog.save", _td_e)
        self.accept()

    def reset(self):
        LI.clear_override(self.idn.fingerprint)
        if self.on_saved is not None:
            try:
                self.on_saved(self.layer)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.ident_dialog:IdentDialog.reset", _td_e)
        self.accept()


def open_dialog(iface, layer, keep: list, on_saved=None):
    from qgis.core import QgsVectorLayer

    if not isinstance(layer, QgsVectorLayer):
        from .layer_need import need  # (G5)

        need(iface, "lớp vector", lambda lyr: open_dialog(iface, lyr, keep, on_saved))
        return None
    d = IdentDialog(iface, layer, on_saved=on_saved)
    keep.append(d)
    d.finished.connect(lambda _r: keep.remove(d) if d in keep else None)
    fit.show(d)
    return d
