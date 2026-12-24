"""phần dùng chung của các hộp và khung mới (tìm lô, tìm và thay, chổi thuộc tính, chia lô, nối lớp…):
chọn lớp, bảng xem trước, vòng lặp không làm QGIS đứng, ghi nhiều ô trong MỘT bước hoàn tác, xuất bảng ra Excel."""
from __future__ import annotations

import os
import time

from qgis.core import Qgis, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QCoreApplication, Qt
from qgis.PyQt.QtWidgets import QAbstractItemView, QComboBox, QHeaderView, QMessageBox, QTableWidget, QTableWidgetItem

from ..core import safe as SAFE
from ..core.log import note as _log_note
from ..i18n.qtx import QFileDialog as _td_QFileDialog, QMessageBox as _td_QMessageBox, QProgressDialog as _td_QProgressDialog
from ..i18n.qtx import tbar as _tdbar

APP = "Forest and Parcel Toolkit"
BIG_WRITE = 3000           # nhiều ô hơn mức này: ghi từng đợt, có hộp tiến độ (giao diện vẫn vẽ lại)


def vector_layers(project=None, spatial: bool = True, geom=None) -> list:
    """Lớp vector của dự án theo thứ tự bảng Lớp. geom: 'polygon' | 'line' | 'point' | None."""
    p = project or QgsProject.instance()
    out = []
    try:
        order = [n.layer() for n in p.layerTreeRoot().findLayers()]
    except Exception as e:  # noqa: BLE001
        _log_note("ui.dlg490:vector_layers", e)
        order = list(p.mapLayers().values())
    for lyr in order:
        if not isinstance(lyr, QgsVectorLayer) or not lyr.isValid():
            continue
        if spatial and not lyr.isSpatial():
            continue
        if geom is not None and geom_kind(lyr) != geom:
            continue
        out.append(lyr)
    return out


def geom_kind(layer) -> str:
    try:
        g = int(getattr(layer.geometryType(), "value", layer.geometryType()))
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.dlg490:geom_kind", _td_e)
        return ""
    return {0: "point", 1: "line", 2: "polygon"}.get(g, "")


def active_vector(iface, layer=None):
    if isinstance(layer, QgsVectorLayer):
        return layer
    try:
        lyr = iface.activeLayer() if iface is not None else None
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.dlg490:active_vector", _td_e)
        lyr = None
    return lyr if isinstance(lyr, QgsVectorLayer) else None


def push(iface, text: str, level: str = "info", secs: int = 8):
    if iface is None:
        return
    lv = {"info": Qgis.MessageLevel.Info, "ok": Qgis.MessageLevel.Success, "warn": Qgis.MessageLevel.Warning,
          "err": Qgis.MessageLevel.Critical}.get(level, Qgis.MessageLevel.Info)
    try:
        _tdbar(iface.messageBar()).pushMessage(APP, text, lv, secs)
    except Exception as e:  # noqa: BLE001
        _log_note("ui.dlg490:push", e)


class Stepper:
    """Vòng lặp dài ở luồng chính mà QGIS không đứng: gọi tick() mỗi vòng — quá budget_ms thì cho Qt xử lý sự kiện (vẽ
    lại, nút Dừng). tick() trả False khi đã bấm Dừng (cancel())."""

    def __init__(self, budget_ms: int = 25):
        self.budget = budget_ms / 1000.0
        self.t = time.perf_counter()
        self.cancelled = False
        self.pumps = 0

    def cancel(self):
        self.cancelled = True

    def tick(self) -> bool:
        if time.perf_counter() - self.t > self.budget:
            QCoreApplication.processEvents()
            self.pumps += 1
            self.t = time.perf_counter()
        return not self.cancelled


class LayerCombo(QComboBox):
    """Ô chọn lớp vector của dự án (mã lớp trong userData); lớp đang chọn ở bảng Lớp đứng sẵn."""

    def __init__(self, iface=None, parent=None, geom=None, spatial: bool = True, skip=None):
        super().__init__(parent)
        self.iface, self.geom, self.spatial, self.skip = iface, geom, spatial, skip
        self.reload()

    def reload(self, prefer=None):
        cur = prefer or self.layer() or active_vector(self.iface)
        self.blockSignals(True)
        self.clear()
        for lyr in vector_layers(spatial=self.spatial, geom=self.geom):
            if self.skip is not None and lyr.id() == self.skip:
                continue
            self.addItem(lyr.name(), lyr.id())
        if cur is not None:
            i = self.findData(cur.id())
            if i >= 0:
                self.setCurrentIndex(i)
        self.blockSignals(False)

    def layer(self):
        lid = self.currentData()
        lyr = QgsProject.instance().mapLayer(lid) if lid else None
        return lyr if isinstance(lyr, QgsVectorLayer) else None

    def set_layer(self, layer):
        i = self.findData(layer.id()) if layer is not None else -1
        if i < 0 and layer is not None:
            self.reload(layer)
            i = self.findData(layer.id())
        if i >= 0:
            self.setCurrentIndex(i)


def make_table(headers: list, parent=None) -> QTableWidget:
    t = QTableWidget(0, len(headers), parent)
    t.setHorizontalHeaderLabels(headers)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    t.horizontalHeader().setStretchLastSection(True)
    t.verticalHeader().setVisible(False)
    return t


def fill_table(tbl: QTableWidget, rows: list, limit: int = 500, data: list | None = None):
    """Hiện tối đa `limit` dòng đầu (bảng xem trước); data[i] gắn vào ô đầu của dòng i (Qt.UserRole)."""
    show = rows[:limit]
    tbl.setUpdatesEnabled(False)
    tbl.setRowCount(len(show))
    for r, row in enumerate(show):
        for c, v in enumerate(row):
            it = QTableWidgetItem("" if v is None else str(v))
            if c == 0 and data is not None and r < len(data):
                it.setData(Qt.ItemDataRole.UserRole, data[r])
            tbl.setItem(r, c, it)
    tbl.setUpdatesEnabled(True)
    if show:
        tbl.resizeColumnsToContents()


def may_replace(parent, path: str) -> bool:
    """True when path is free or the user agrees to replace the file there."""
    if not os.path.exists(path):
        return True
    yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
    text = SAFE.tip(f"Đã có tệp “{os.path.basename(path)}” trong thư mục này. Thay tệp đó?")
    return _td_QMessageBox.question(parent, APP, text, yes | no, no) == yes


def xlsx_path(parent, path: str) -> str:
    """Path from a save dialog with .xlsx added when it is missing — the dialog then asked about another name, so ask
    here; "" when the user keeps the existing file."""
    if not path or path.lower().endswith(".xlsx"):
        return path
    path += ".xlsx"
    return path if may_replace(parent, path) else ""


def save_xlsx(parent, default_name: str, headers: list, rows: list, title: str = "") -> str:
    """Hỏi nơi lưu rồi ghi bảng ra Excel (core/xlsxw). Trả đường dẫn, '' khi hủy."""
    path, _f = _td_QFileDialog.getSaveFileName(parent, "Lưu bảng ra Excel", default_name, "Excel (*.xlsx)")
    path = xlsx_path(parent, path)
    if not path:
        return ""
    from ..core import xlsxw as X

    X.write(path, [X.Sheet(title[:28] or "Bảng", [X.Col(h) for h in headers], rows)], title=title, app=APP)
    return path


def write_cells(layer, changes: dict, command: str, parent=None) -> tuple:
    """Ghi {fid: {tên trường: giá trị}} trong phiên sửa, gói thành MỘT lệnh hoàn tác; không tự lưu. Trả (số ô, lỗi).
    Nhiều hơn BIG_WRITE ô: ghi từng đợt 30 ms có hộp tiến độ chặn thao tác khác (QGIS vẫn vẽ lại, không đứng)."""
    from . import attr_write as AW

    total = sum(len(v) for v in changes.values())
    if total <= BIG_WRITE:
        return AW.apply_changes(layer, changes, [], command)
    started = False
    if not layer.isEditable():
        if not layer.startEditing():
            return 0, ["Lớp không cho sửa (chỉ đọc hoặc nguồn không hỗ trợ)."]
        started = True
    dlg = _td_QProgressDialog(f"Đang ghi {total:,} ô…".replace(",", "."), "", 0, len(changes), parent)
    dlg.setCancelButton(None)
    dlg.setWindowTitle(APP)
    dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
    dlg.setMinimumDuration(0)
    fields = layer.fields()
    idx = {}
    n = 0
    layer.beginEditCommand(command)
    try:
        t = time.perf_counter()
        for k, (fid, vals) in enumerate(changes.items()):
            m = {}
            for name, v in vals.items():
                i = idx.get(name)
                if i is None:
                    i = idx[name] = fields.indexOf(name)
                if i >= 0:
                    m[i] = v
            if m and layer.changeAttributeValues(fid, m):
                n += len(m)
            if time.perf_counter() - t > 0.03:
                dlg.setValue(k)
                QCoreApplication.processEvents()
                t = time.perf_counter()
        layer.endEditCommand()
    except Exception as e:  # noqa: BLE001
        layer.destroyEditCommand()
        if started:
            layer.rollBack()
        return 0, [str(e)]
    finally:
        dlg.close()
        dlg.deleteLater()
    return n, []
