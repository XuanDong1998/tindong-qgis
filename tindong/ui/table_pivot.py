"""Hộp "Bảng tổng hợp diện tích → Excel": theo xã / loài cây / năm trồng / chủ rừng…, cộng diện tích (từ hình hay
từ trường), đếm lô, % diện tích, cộng thêm 1–2 cột số; dòng cộng theo cột đầu và tổng cộng in đậm."""
from __future__ import annotations

import datetime as dt
import os

from qgis.core import QgsExpression, QgsProject, QgsVectorLayer, QgsWkbTypes
from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (QAbstractItemView, QComboBox, QFormLayout, QHBoxLayout, QHeaderView, QLineEdit,
                                 QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import settings
from ..core import localfilter as LF
from ..core import pivot as PV
from ..core import vnenc as V
from ..core import xlsxw as X
from . import attr_write as AW
from .common import distance_area
from .dlg490 import xlsx_path
from ..core.log import note as _log_note
from ..core.safe import tip
from .. import i18n as I18N
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QFileDialog as _td_QFileDialog, QLabel as _td_QLabel, QMessageBox as _td_QMessageBox, QPushButton as _td_QPushButton, QRadioButton as _td_QRadioButton

TITLE = "Bảng tổng hợp diện tích — Forest and Parcel Toolkit"
NONE = "__none__"


def _value(v, name: str, tcvn: set):
    if AW.is_null(v):
        return None
    if hasattr(v, "toPyDate"):
        try:
            return v.toPyDate().strftime("%d/%m/%Y")
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.table_pivot:_value", _td_e)
            return str(v)
    if isinstance(v, str):
        return V.to_unicode(v) if name in tcvn else v
    return v


def collect(layer, keys: list, area_field: str | None, val_fields: list, fids=None, expr: str = "") -> tuple[list, str]:
    """[(khóa, diện tích ha, [giá trị])] và mô tả cách tính diện tích."""
    tcvn = AW.tcvn_fields(layer)
    da = distance_area(layer) if not area_field else None
    out = []
    # “Lọc thêm” do QGIS đánh giá trên từng lô như bảng thuộc tính (bảng MapInfo có chỉ mục: GDAL bỏ sót chữ có dấu)
    for f in LF.iter_matching(layer, expr, geometry=not area_field, fids=fids):
        k = tuple(_value(f[n], n, tcvn) for n in keys)
        if area_field:
            a = AW.parse_number(f[area_field]) if not AW.is_null(f[area_field]) else None
        else:
            g = f.geometry()
            a = da.measureArea(g) / 10000.0 if (g is not None and not g.isEmpty()) else None
        vals = [AW.parse_number(f[n]) if not AW.is_null(f[n]) else None for n in val_fields]
        out.append((k, a, vals))
    how = f"theo trường «{area_field}»" if area_field else "tính từ hình (ha, trên elipxoit WGS 84)"
    return out, how


class PivotDialog(_td_QDialog):
    def __init__(self, iface, layer=None, parent=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.iface = iface
        self.result: list = []
        self.how = ""
        self.setWindowTitle(TITLE)
        self.resize(940, 760)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.layer_cb = QComboBox()
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and lyr.geometryType() == QgsWkbTypes.GeometryType.PolygonGeometry:
                self.layer_cb.addItem(lyr.name(), lyr.id())
        if layer is not None:
            self.layer_cb.setCurrentIndex(max(0, self.layer_cb.findData(layer.id())))
        self.sel_only = _td_QCheckBox("Chỉ các lô đang chọn")
        self.expr = QLineEdit()
        self.expr.setPlaceholderText("Lọc thêm (biểu thức QGIS, tùy chọn) — VD: \"loai_cay\" = 'Keo'")
        self.k = [QComboBox() for _ in range(3)]
        self.area_geom = _td_QRadioButton("Tính từ hình (ha)")
        self.area_fld = _td_QRadioButton("Theo trường:")
        self.area_geom.setChecked(True)
        self.area_cb = QComboBox()
        self.v = [QComboBox() for _ in range(2)]
        self.dec = QSpinBox()
        self.dec.setToolTip("Số chữ số lẻ của diện tích trong bảng tổng hợp.")
        self.dec.setRange(0, 4)
        self.dec.setValue(2)
        form.addRow("Lớp lô", self.layer_cb)
        form.addRow("", self.sel_only)
        form.addRow("Lọc", self.expr)
        for i, cb in enumerate(self.k):
            form.addRow(f"Gom theo cột {i + 1}", cb)
        ar = QHBoxLayout()
        ar.addWidget(self.area_geom)
        ar.addWidget(self.area_fld)
        ar.addWidget(self.area_cb, 1)
        form.addRow("Diện tích", ar)
        for i, cb in enumerate(self.v):
            form.addRow(f"Cộng thêm cột số {i + 1}", cb)
        form.addRow("Số lẻ diện tích", self.dec)
        lay.addLayout(form)
        self.tbl = QTableWidget(0, 0)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl.setMinimumHeight(260)
        lay.addWidget(self.tbl, 1)
        self.summary = _td_QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)      # names of layers and fields, paths
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        bb = QHBoxLayout()
        self.open_after = _td_QCheckBox("Mở tệp sau khi xuất")
        self.open_after.setChecked(True)
        bb.addWidget(self.open_after)
        bb.addStretch(1)
        self.b_run = _td_QPushButton("Tổng hợp")
        self.b_xls = _td_QPushButton("Xuất Excel…")
        self.b_xls.setEnabled(False)
        bc = _td_QPushButton("Đóng")
        for b in (self.b_run, self.b_xls, bc):
            bb.addWidget(b)
        lay.addLayout(bb)
        self.b_run.clicked.connect(self.run)
        self.b_xls.clicked.connect(self.export)
        bc.clicked.connect(self.reject)
        self.layer_cb.currentIndexChanged.connect(self._fill)
        self._fill()

    def layer(self):
        return QgsProject.instance().mapLayer(self.layer_cb.currentData() or "")

    def _fill(self, *_a) -> None:
        lyr = self.layer()
        fields = list(lyr.fields()) if lyr is not None else []
        nums = [f.name() for f in fields if AW.kind_of(f) in ("int", "float")]
        allf = [f.name() for f in fields]
        guesses = [("xa", "ten_xa", "xa_2025", "xa_moi"), ("loai_cay", "loaicay", "ldlr", "loai_rung", "sldlr"),
                   ("nam_trong", "namtrong", "nam")]
        for i, cb in enumerate(self.k):
            cb.clear()
            cb.addItem("(không)", NONE)
            for n in allf:
                cb.addItem(n, n)
            low = {n.lower(): n for n in allf}
            g = next((low[x] for x in guesses[i] if x in low), None)
            if g is not None:
                cb.setCurrentIndex(cb.findData(g))
        self.area_cb.clear()
        for n in nums:
            self.area_cb.addItem(n, n)
        for cb in self.v:
            cb.clear()
            cb.addItem("(không)", NONE)
            for n in nums:
                cb.addItem(n, n)
        if lyr is not None:
            self.sel_only.setEnabled(lyr.selectedFeatureCount() > 0)
            self.sel_only.setChecked(lyr.selectedFeatureCount() > 0)
        self.result = []
        self.b_xls.setEnabled(False)

    def keys(self) -> list:
        return [cb.currentData() for cb in self.k if cb.currentData() not in (NONE, None)]

    def vals(self) -> list:
        return [cb.currentData() for cb in self.v if cb.currentData() not in (NONE, None)]

    def run(self) -> None:
        lyr = self.layer()
        if lyr is None:
            return
        keys = self.keys()
        if not keys:
            _td_QMessageBox.information(self, TITLE, "Chọn ít nhất một cột để gom (VD: xã, loài cây, năm trồng).")
            return
        expr = self.expr.text().strip()
        if expr and QgsExpression(expr).hasParserError():
            _td_QMessageBox.warning(self, TITLE, tip("Biểu thức lọc sai: " + QgsExpression(expr).parserErrorString()))
            return
        af = self.area_cb.currentData() if self.area_fld.isChecked() else None
        fids = lyr.selectedFeatureIds() if self.sel_only.isChecked() else None
        recs, self.how = collect(lyr, keys, af, self.vals(), fids, expr)
        self.result = PV.pivot(recs, len(keys), len(self.vals()))
        self._show(keys)
        self.b_xls.setEnabled(bool(recs))
        tot = self.result[-1]
        self.summary.setText(f"{tot['n']} lô · {len(self.result) - 1} dòng tổng hợp · tổng {self._fmt(tot['area'])} ha "
                             f"(diện tích {self.how}).")

    def _fmt(self, a) -> str:
        """Số trong câu (kiểu Việt Nam — bộ dịch đổi theo ngôn ngữ giao diện)."""
        if a is None:
            return ""
        s = f"{a:,.{self.dec.value()}f}"
        return s.replace(",", "\u2009").replace(".", ",").replace("\u2009", ".")

    def _cell(self, a) -> str:
        """Số trong ô bảng: theo cách viết số của ngôn ngữ giao diện."""
        return "" if a is None else I18N.num(a, self.dec.value())

    def headers(self, keys) -> list:
        return keys + ["Số lô", "Diện tích (ha)", "% diện tích"] + [f"Tổng {n}" for n in self.vals()]

    def _show(self, keys) -> None:
        hs = self.headers(keys)
        self.tbl.setColumnCount(len(hs))
        self.tbl.setHorizontalHeaderLabels(hs)
        self.tbl.setRowCount(len(self.result))
        from qgis.PyQt.QtGui import QFont

        for i, r in enumerate(self.result):
            cells = self._cells(r, len(keys))
            bold = r["kind"] != "row"
            for j, v in enumerate(cells):
                it = QTableWidgetItem("" if v is None else (self._cell(v) if isinstance(v, float) and j >= len(keys)
                                                             else str(v)))
                if bold:
                    f = QFont()
                    f.setBold(True)
                    it.setFont(f)
                self.tbl.setItem(i, j, it)
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)

    @staticmethod
    def _cells(r: dict, nk: int) -> list:
        if r["kind"] == "total":
            keys = ["Tổng cộng"] + [""] * (nk - 1)
        elif r["kind"] == "sub":
            keys = [f"Cộng {r['keys'][0]}"] + [""] * (nk - 1)
        else:
            keys = list(r["keys"])
        pct = r["pct"] * 100 if r["pct"] is not None else None
        return keys + [r["n"], r["area"], pct] + list(r["vals"])

    def export(self) -> None:
        lyr = self.layer()
        if lyr is None or not self.result:
            return
        d = settings.get("pivot_dir", "") or os.path.expanduser("~")
        name = f"tong_hop_{lyr.name()}_{dt.date.today():%Y%m%d}.xlsx".replace(" ", "_")
        path, _f = _td_QFileDialog.getSaveFileName(self, "Xuất bảng tổng hợp", os.path.join(d, name), "Excel (*.xlsx)")
        path = xlsx_path(self, path)
        if not path:
            return
        settings.put("pivot_dir", os.path.dirname(path))
        keys = self.keys()
        cols = [X.Col(k, "s") for k in keys] + [X.Col("Số lô", "i"), X.Col("Diện tích (ha)", "f", self.dec.value()),
                                                X.Col("% diện tích", "f", 2)] + \
            [X.Col(f"Tổng {n}", "f", 2) for n in self.vals()]
        rows = []
        for r in self.result:
            c = self._cells(r, len(keys))
            rows.append(X.Bold(c) if r["kind"] != "row" else c)
        from ..core.layer_src import share_label

        info = [["Lớp", lyr.name()], ["Nguồn", share_label(lyr)[:250]], ["Gom nhóm theo", ", ".join(keys)],
                ["Diện tích", self.how], ["Lọc", self.expr.text().strip() or "(không)"],
                ["Chỉ lô đang chọn", "có" if self.sel_only.isChecked() else "không"],
                ["Lập lúc", dt.datetime.now().strftime("%d/%m/%Y %H:%M")],
                ["Ghi chú", "Chữ TCVN3 trong các cột gom đã đổi sang Unicode. Dòng in đậm: cộng theo cột đầu, tổng cộng."]]
        try:
            from .table_excel import write_atomic

            path, note = write_atomic(lambda p: X.write(p, [X.Sheet("Tổng hợp", cols, rows, filter=False),
                                                      X.Sheet("Thông tin", [X.Col("Mục", "s"), X.Col("Nội dung", "s")],
                                                              info, filter=False)],
                                                  title="Bảng tổng hợp diện tích", creator="Forest and Parcel Toolkit",
                                                  app="QGIS · Forest and Parcel Toolkit"), path)
        except Exception as e:  # noqa: BLE001
            _td_QMessageBox.warning(self, TITLE, f"Không ghi được tệp:\n{e}")
            return
        self.exported = path
        self.summary.setText(self.summary.text() + f" Đã xuất: {path}" + (f" {note}" if note else ""))
        if self.open_after.isChecked():
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
