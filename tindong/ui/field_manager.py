"""Hộp “Quản lý trường”: đổi tên, bí danh, kiểu, độ dài, số lẻ, thêm / nhân đôi / xóa trường, chuẩn hóa tên,
kiểu nhập (danh sách chọn, danh mục mã, năm, diện tích tự tính…), xem trước rồi áp trong MỘT lệnh hoàn tác; lưu vào
tệp có sao lưu trước; xuất bản sao theo thứ tự trường mới.

Lõi: core/fieldops.py. Đổi kiểu làm qua trường tạm (giá trị được chuyển, ô không chuyển được thành trống và được báo
trước); đổi tên chỉ khác hoa thường / trùng tên cũ cũng đi đường trường tạm để GeoPackage / Shapefile không hỏng khi
Lưu. Mẫu giá trị của trường cá nhân được che.

bảng MapInfo (.TAB): KHÔNG sửa qua bộ đệm của QGIS nữa (GDAL sửa cấu trúc bằng cách xóa / đổi tên tệp .DAT —
Windows chặn khi tệp đang mở → bảng hỏng, mất hết lô). Đi đường core/field_rewrite.py: sửa trên bản chép, kiểm từng lô,
rồi mới thay tệp; nút Hoàn lại trả về tệp trước khi sửa; nút Bản sao lưu… khôi phục bảng hỏng. Lớp còn thay đổi chưa
lưu: hỏi lưu / bỏ trước (mọi định dạng).
"""
from __future__ import annotations

import os

from qgis.core import QgsFeatureRequest, QgsProject
from qgis.PyQt.QtCore import QCoreApplication, Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView,
                                 QLineEdit, QMessageBox, QPlainTextEdit, QSpinBox, QTableWidget, QTableWidgetItem,
                                 QToolButton, QVBoxLayout)

from .. import settings as S
from ..core import field_rewrite as FR
from ..core import fieldops as FO
from ..core import layer_ident as LI
from ..core import safe as K
from ..core.log import note as _log_note
from . import fit
from .. import i18n as I18N
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QFileDialog as _td_QFileDialog, QLabel as _td_QLabel, QMenu as _td_QMenu, QMessageBox as _td_QMessageBox, QPushButton as _td_QPushButton, QToolButton as _td_QToolButton
from ..i18n.qtx import tbar as _tdbar

TITLE = "Quản lý trường — Forest and Parcel Toolkit"
C_NAME, C_ALIAS, C_KIND, C_LEN, C_PREC, C_WIDGET, C_DEL, C_SAMPLE = range(8)
HEAD = ["Tên trường", "Bí danh (tên hiện)", "Kiểu", "Độ dài", "Số lẻ", "Kiểu nhập", "Xóa", "Ví dụ giá trị"]
KIND_ORDER = ["text", "int", "int64", "real", "date", "bool"]
ASK_PENDING = None     # kiểm thử: hàm (tên lớp, có đổi cấu trúc) → "save" | "drop" | "cancel" thay hộp hỏi


def _mask(v: str) -> str:
    v = str(v)
    return (v[:1] + "•" * min(6, max(2, len(v) - 2)) + v[-1:]) if len(v) > 2 else "••"


class FieldManagerDialog(_td_QDialog):
    def __init__(self, iface, layer, parent=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.iface, self.layer = iface, layer
        self.setWindowTitle(f"{TITLE} · {layer.name()}")
        self.fmt = FO.fmt_of(layer)
        try:
            self.idn = LI.identify(layer)
            self.personal = set(self.idn.personal)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.field_manager:identify", e)
            self.idn, self.personal = None, set()
        try:
            self.pk = {layer.fields().at(i).name() for i in layer.primaryKeyAttributes()}
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.field_manager:FieldManagerDialog.__init__", _td_e)
            self.pk = set()
        self.rows: list = []                 # [{'spec': Spec, 'base': Spec | None}]
        self._busy = False
        v = QVBoxLayout(self)
        cp = FO.caps(layer)
        fmtname = {"shp": "Shapefile", "gpkg": "GeoPackage", "memory": "lớp tạm", "geojson": "GeoJSON",
                   "tab": "MapInfo"}.get(self.fmt, "nguồn khác")
        can = [k for k, t in (("add", "thêm"), ("delete", "xóa"), ("rename", "đổi tên")) if cp.get(k)]
        can_t = ", ".join(t for k, t in (("add", "thêm"), ("delete", "xóa"), ("rename", "đổi tên")) if k in can)
        self.fr_kind, self.fr_why = FR.support(layer)
        self.tab = self.fr_kind == "tab"
        self.last_safe: dict | None = None          # {'old': thư mục tệp trước khi sửa, 'renames'} — nút Hoàn lại
        how = (" Sửa trong bảng → <i>Xem trước</i> → <i>Áp dụng</i>. <b>MapInfo:</b> sửa trên bản chép, kiểm từng lô "
               "rồi mới thay tệp (thứ tự ▲▼ cũng áp); tệp trước khi sửa giữ lại — nút <i>Hoàn lại</i>."
               if self.tab else
               " Sửa trong bảng → <i>Xem trước</i> → <i>Áp dụng</i> (một lần Ctrl+Z hoàn tác cả loạt).")
        if self.fr_why:
            how += f" <b style='color:#b71c1c'>Chưa sửa cấu trúc được: {self.fr_why}.</b>"
        info = _td_QLabel(f"<b>{K.esc(layer.name())}</b> — {fmtname}, {layer.featureCount()} hàng. Nguồn cho phép: "
                      f"{can_t or 'không sửa cấu trúc'}." + how)
        info.setWordWrap(True)
        v.addWidget(info)
        self.tbl = QTableWidget(0, len(HEAD))
        self.tbl.setHorizontalHeaderLabels(HEAD)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hh.setStretchLastSection(True)
        self.tbl.itemChanged.connect(self._item_changed)
        v.addWidget(self.tbl, 1)
        # hàng nút 1: thêm / nhân đôi / chuẩn hóa / thứ tự
        r1 = QHBoxLayout()
        self.b_add = _td_QPushButton("Thêm trường…")
        self.b_dup = _td_QPushButton("Nhân đôi")
        self.b_dup.setToolTip("Thêm trường mới chép giá trị từ trường đang chọn")
        self.b_norm = _td_QToolButton()
        self.b_norm.setText("Chuẩn hóa tên ▾")
        self.b_norm.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        nm = _td_QMenu(self.b_norm)
        nm.addAction("Theo Sổ tay kiểm kê rừng (tk, khoanh, lo, dtich, ldlr…)", lambda: self.normalize("standard"))
        nm.addAction("An toàn cho Shapefile (không dấu, ≤ 10 byte)", lambda: self.normalize("safe"))
        nm.addAction("Chữ thường", lambda: self.normalize("lower"))
        nm.addAction("Chữ HOA", lambda: self.normalize("upper"))
        self.b_norm.setMenu(nm)
        self.b_up = _td_QPushButton("▲")
        self.b_dn = _td_QPushButton("▼")
        for b in (self.b_up, self.b_dn):
            b.setMaximumWidth(34)
            b.setToolTip("Đổi thứ tự — bảng MapInfo: áp luôn khi Áp dụng" if self.tab else
                         "Đổi thứ tự — chỉ áp khi Xuất bản sao (QGIS không đổi thứ tự cột tại chỗ)")
        for w in (self.b_add, self.b_dup, self.b_norm, self.b_up, self.b_dn):
            r1.addWidget(w)
        r1.addStretch(1)
        self.b_reset = _td_QPushButton("Bỏ thay đổi trong bảng")
        r1.addWidget(self.b_reset)
        self.b_backups = _td_QPushButton("Bản sao lưu…")
        self.b_backups.setToolTip("Các bản sao lưu của bảng trong _td_saoluu — khôi phục bảng hỏng / trả về bản cũ")
        self.b_backups.setVisible(self.tab)
        r1.addWidget(self.b_backups)
        v.addLayout(r1)
        self.prev = QPlainTextEdit()
        self.prev.setReadOnly(True)
        self.prev.setMaximumHeight(150)
        self.prev.setPlaceholderText("Bấm “Xem trước” để xem các việc sẽ làm, cảnh báo và lỗi.")
        v.addWidget(self.prev)
        r2 = QHBoxLayout()
        self.cb_save = _td_QCheckBox("Lưu vào tệp ngay sau khi áp (sao lưu tệp trước)")
        self.cb_save.setChecked(bool(S.json_get("fm_save_now", True)))
        self.cb_save.setEnabled(bool(FO.data_files(layer)))
        if self.tab:
            self.cb_save.setText("MapInfo: ghi thẳng vào tệp — sửa trên bản chép, kiểm đủ lô rồi mới thay")
            self.cb_save.setChecked(True)
            self.cb_save.setEnabled(False)
        r2.addWidget(self.cb_save)
        r2.addStretch(1)
        self.b_prev = _td_QPushButton("Xem trước")
        self.b_apply = _td_QPushButton("Áp dụng")
        self.b_apply.setDefault(True)
        self.b_undo = _td_QPushButton("Hoàn lại")
        self.b_undo.setToolTip("Trả bảng về tệp trước lần Áp dụng vừa rồi (bảng MapInfo)")
        self.b_undo.setEnabled(False)
        self.b_undo.setVisible(self.tab)
        self.b_export = _td_QPushButton("Xuất bản sao theo thứ tự mới…")
        b_close = _td_QPushButton("Đóng")
        for b in (self.b_prev, self.b_apply, self.b_undo, self.b_export, b_close):
            r2.addWidget(b)
        v.addLayout(r2)
        self.b_add.clicked.connect(lambda _c=False: self.add_field())
        self.b_dup.clicked.connect(lambda _c=False: self.dup_field())
        self.b_up.clicked.connect(lambda _c=False: self.move_row(-1))
        self.b_dn.clicked.connect(lambda _c=False: self.move_row(1))
        self.b_reset.clicked.connect(lambda _c=False: self.load())
        self.b_prev.clicked.connect(lambda _c=False: self.preview())
        self.b_apply.clicked.connect(lambda _c=False: self.apply())
        self.b_undo.clicked.connect(lambda _c=False: self.undo())
        self.b_backups.clicked.connect(lambda _c=False: self.show_backups())
        self.b_export.clicked.connect(lambda _c=False: self.export())
        b_close.clicked.connect(self.accept)
        self.resize(1080, 640)
        self.load()

    # ---------------------------------------------------------------- dữ liệu bảng
    def load(self):
        self.rows = [{"spec": s, "base": FO.Spec(**vars(s))} for s in FO.specs_of(self.layer)]
        self.samples = self._samples()
        self.fill()
        self.prev.clear()

    def _samples(self) -> dict:
        out: dict = {}
        flds = self.layer.fields()
        seen = {i: [] for i in range(flds.count())}
        req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setLimit(400)
        for f in self.layer.getFeatures(req):
            for i, lst in seen.items():
                if len(lst) >= 3:
                    continue
                val = f.attribute(i)
                if FO._blank(val):
                    continue
                t = str(val)
                if t not in lst:
                    lst.append(t)
        for i, lst in seen.items():
            n = flds.at(i).name()
            out[n] = ", ".join(_mask(t) if n in self.personal else t[:30] for t in lst)
        return out

    def fill(self):
        self._busy = True
        self.tbl.setRowCount(len(self.rows))
        for r, row in enumerate(self.rows):
            s, base = row["spec"], row["base"]
            locked = s.orig in self.pk
            it = QTableWidgetItem(s.name)
            if locked:
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                it.setToolTip(I18N.tr("Khóa của tệp — không đổi"))
            if base is None:
                it.setForeground(QColor("#1b5e20"))
                it.setToolTip(K.tip("Trường mới" + (f" — chép từ {s.copy_of}" if s.copy_of else
                                                    f" — điền bằng {s.fill_expr}" if s.fill_expr else "")))
            elif s.name != base.name:
                it.setForeground(QColor("#0d47a1"))
                it.setToolTip(K.tip(f"Tên cũ: {base.name}"))
            self.tbl.setItem(r, C_NAME, it)
            self.tbl.setItem(r, C_ALIAS, QTableWidgetItem(s.alias))
            cb = QComboBox()
            idx = self.layer.fields().indexOf(s.orig or s.copy_of)
            own = FO.kind_of(self.layer.fields().at(idx)) if idx >= 0 else s.kind
            for k in KIND_ORDER + ([] if own in KIND_ORDER else [own]):     # date-time, time…: only the field's own
                cb.addItem(FO.KINDS.get(k, k), k)
            cb.setCurrentIndex(max(0, cb.findData(s.kind)))
            cb.setEnabled(not locked)
            cb.currentIndexChanged.connect(lambda _i, rr=r, w=cb: self._kind(rr, w.currentData()))
            self.tbl.setCellWidget(r, C_KIND, cb)
            for c, val, mx in ((C_LEN, s.length, 65535), (C_PREC, s.precision, 15)):
                sp = QSpinBox()
                sp.setRange(0, mx)
                sp.setValue(int(val or 0))
                sp.setSpecialValueText("—")
                sp.setEnabled(not locked and (c == C_LEN and s.kind in ("text", "real") or
                                              c == C_PREC and s.kind == "real"))
                sp.valueChanged.connect(lambda val_, rr=r, cc=c: self._size(rr, cc, val_))
                self.tbl.setCellWidget(r, c, sp)
            wb = _td_QToolButton()
            wb.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            idx = self.layer.fields().indexOf(s.orig) if s.orig else -1
            wb.setText(((FO.widget_text(self.layer, idx) or "thường") if idx >= 0 else "—") + " ▾")
            wb.setEnabled(idx >= 0)
            m = _td_QMenu(wb)
            for key, lab in FO.WIDGETS.items():
                m.addAction(lab, lambda k=key, nm=s.orig: self.set_widget(nm, k))
            wb.setMenu(m)
            self.tbl.setCellWidget(r, C_WIDGET, wb)
            d = QTableWidgetItem()
            if locked:
                d.setFlags(Qt.ItemFlag.NoItemFlags)
            else:
                d.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                d.setCheckState(Qt.CheckState.Checked if s.delete else Qt.CheckState.Unchecked)
            self.tbl.setItem(r, C_DEL, d)
            smp = QTableWidgetItem(self.samples.get(s.orig or "", "")) if s.orig else \
                I18N.uitem(QTableWidgetItem("(trường mới)"))
            smp.setFlags(Qt.ItemFlag.ItemIsEnabled)
            if s.orig in self.personal:
                smp.setToolTip(I18N.tr("Trường cá nhân — giá trị được che"))
            self.tbl.setItem(r, C_SAMPLE, smp)
            if s.delete:
                for c in (C_NAME, C_ALIAS, C_SAMPLE):
                    self.tbl.item(r, c).setBackground(QColor("#fdecea"))
        self.tbl.resizeColumnsToContents()
        self.tbl.setColumnWidth(C_NAME, max(150, self.tbl.columnWidth(C_NAME)))
        self.tbl.setColumnWidth(C_ALIAS, max(170, self.tbl.columnWidth(C_ALIAS)))
        self.tbl.doItemsLayout()          # đặt lại chỗ các ô điều khiển vừa tạo (không thì có lúc dồn về góc trái)
        self._busy = False

    def _item_changed(self, it):
        if self._busy:
            return
        r, c = it.row(), it.column()
        if not (0 <= r < len(self.rows)):
            return
        s = self.rows[r]["spec"]
        if c == C_NAME:
            s.name = it.text().strip()
        elif c == C_ALIAS:
            s.alias = it.text().strip()
        elif c == C_DEL:
            s.delete = it.checkState() == Qt.CheckState.Checked
            if self.rows[r]["base"] is None and s.delete:
                self.rows.pop(r)
                self.fill()

    def _kind(self, r: int, kind: str):
        s = self.rows[r]["spec"]
        if kind == s.kind:
            return
        s.kind = kind
        base = self.rows[r]["base"]
        if base is not None and kind == base.kind:             # back to the field's own type: nothing to convert
            s.length, s.precision = base.length, base.precision
            self.fill()
            return
        if kind == "text" and s.length <= 0:
            s.length = 254 if self.fmt in ("shp", "tab") else 0
        if kind != "text" and kind != "real":
            s.length, s.precision = 0, 0
        if kind == "real":
            s.length, s.precision = (20 if self.fmt in ("shp", "tab") else 0), (s.precision or 2)
        self.fill()

    def _size(self, r: int, c: int, val: int):
        s = self.rows[r]["spec"]
        if c == C_LEN:
            s.length = int(val)
        else:
            s.precision = int(val)

    def current(self) -> int:
        rows = self.tbl.selectionModel().selectedRows() if self.tbl.selectionModel() else []
        return rows[0].row() if rows else -1

    # ---------------------------------------------------------------- việc trên bảng
    def add_field(self, name: str = "", kind: str = "text", copy_of: str = "", expr: str = "", ask: bool = True):
        if ask:
            d = _td_QDialog(self)
            d.setWindowTitle("Thêm trường")
            fl = QFormLayout(d)
            e_name = QLineEdit(name)
            c_kind = QComboBox()
            for k in KIND_ORDER:
                c_kind.addItem(FO.KINDS[k], k)
            c_src = QComboBox()
            c_src.addItem("(để trống)", "")
            for row in self.rows:
                if row["spec"].orig:
                    c_src.addItem("Chép từ " + row["spec"].orig, row["spec"].orig)
            e_expr = QLineEdit(expr)
            e_expr.setPlaceholderText("hoặc biểu thức QGIS, ví dụ round($area/10000, 2)")
            fl.addRow("Tên", e_name)
            fl.addRow("Kiểu", c_kind)
            fl.addRow("Giá trị", c_src)
            fl.addRow("", e_expr)
            bb = QHBoxLayout()
            ok, no = _td_QPushButton("Thêm"), _td_QPushButton("Bỏ")
            bb.addStretch(1)
            bb.addWidget(ok)
            bb.addWidget(no)
            fl.addRow(bb)
            ok.clicked.connect(d.accept)
            no.clicked.connect(d.reject)
            if d.exec() != QDialog.DialogCode.Accepted:
                return None
            name, kind, copy_of, expr = e_name.text().strip(), c_kind.currentData(), c_src.currentData(), \
                e_expr.text().strip()
        if not name:
            return None
        ln = {"text": 254 if self.fmt in ("shp", "tab") else 0, "real": 20 if self.fmt in ("shp", "tab") else 0}
        s = FO.Spec(None, name, kind, ln.get(kind, 0), 2 if kind == "real" else 0, copy_of=copy_of or "",
                    fill_expr="" if copy_of else (expr or ""))
        self.rows.append({"spec": s, "base": None})
        self.fill()
        self.tbl.selectRow(len(self.rows) - 1)
        return s

    def dup_field(self):
        r = self.current()
        if r < 0 or not self.rows[r]["spec"].orig:
            return None
        s0 = self.rows[r]["spec"]
        taken = {row["spec"].name for row in self.rows}
        nm = FO.safe_name(s0.name + "_2", limit=10 if self.fmt == "shp" else 60, taken=taken)
        s = self.add_field(nm, s0.kind, s0.orig, ask=False)
        s.length, s.precision = s0.length, s0.precision        # a duplicate is not rounded or cut
        self.fill()
        self.tbl.selectRow(len(self.rows) - 1)
        return s

    def move_row(self, d: int):
        r = self.current()
        j = r + d
        if r < 0 or not (0 <= j < len(self.rows)):
            return
        self.rows[r], self.rows[j] = self.rows[j], self.rows[r]
        self.fill()
        self.tbl.selectRow(j)

    def normalize(self, how: str) -> int:
        if how == "standard":
            pairs = FO.standard_names(self.layer, self.idn)
        elif how == "safe":
            pairs = FO.safe_names(self.layer)
        else:
            pairs = [(row["spec"].orig, (row["spec"].name.lower() if how == "lower" else row["spec"].name.upper()), "")
                     for row in self.rows if row["spec"].orig and row["spec"].orig not in self.pk]
        n = 0
        by = {row["spec"].orig: row["spec"] for row in self.rows}
        for old, new, _why in pairs:
            s = by.get(old)
            if s is not None and s.name != new:
                s.name = new
                n += 1
        self.fill()
        self.prev.setPlainText(f"Đã đề nghị {n} tên mới trong bảng (chưa áp). Bấm Xem trước để kiểm tra.")
        return n

    def set_widget(self, name: str, what: str) -> str:
        from ..core import form_suggest as FS

        try:
            assist = FS.assist_for(self.layer)
            assist.ensure()
        except Exception as e:  # noqa: BLE001
            _log_note("ui.field_manager:assist", e)
            assist = None
        msg = FO.set_widget(self.layer, name, what, assist)
        self.prev.setPlainText(f"{name}: {msg}")
        self.fill()
        return msg

    def specs(self) -> list:
        return [row["spec"] for row in self.rows]

    # ---------------------------------------------------------------- xem trước / áp / xuất
    def _show_plan(self, lines: list, warnings: list, errors: list):
        out = [("• " + x) for x in lines] or ["(Không có thay đổi.)"]
        if warnings:
            out += ["", "Cảnh báo:"] + ["⚠ " + w for w in warnings]
        if errors:
            out += ["", "Lỗi — chưa áp được:"] + ["✖ " + e for e in errors]
        self.prev.setPlainText("\n".join(out))

    def preview(self):
        if self.tab:
            job = FR.make_job(self.layer, self.specs(), self.personal, FR.src_path(self.layer))
            self._show_plan(job.lines, job.warnings, job.errors)
            return job
        p = FO.plan(self.layer, self.specs(), self.personal)
        errors = list(p.errors)
        if self.fr_why and not p.empty() and (p.deletes or p.retypes or p.renames or p.adds or p.swaps):
            errors.append(self.fr_why)
        why = FO.filter_why(self.layer, p)
        if why:
            errors.append(why)
        self._show_plan(p.lines(), p.warnings, errors)
        p.errors = errors
        return p

    def _save_unsaved_ok(self, why: str) -> bool:
        """The backup promised before saving cannot be made: save anyway? Default No."""
        btn = QMessageBox.StandardButton
        q = f"Không sao lưu được tệp trước khi lưu: {why}.\n\nVẫn lưu mà không có bản sao lưu?"
        return _td_QMessageBox.question(self, TITLE, K.tip(q), btn.Yes | btn.No, btn.No) == btn.Yes

    def _commit(self, lyr, confirm: bool) -> dict:
        return FO.commit(lyr, backup=True, ask=self._save_unsaved_ok if confirm and self.iface is not None else None)

    def _status(self, text: str):
        self.prev.setPlainText(text)
        QCoreApplication.processEvents()

    @staticmethod
    def _schema_pending(lyr) -> bool:
        try:
            eb = lyr.editBuffer()
            return bool(eb is not None and (eb.addedAttributes() or eb.deletedAttributeIds() or
                                            eb.renamedAttributes()))
        except Exception as e:  # noqa: BLE001
            _log_note("ui.field_manager:_schema_pending", e)
            return False

    def _pending_ok(self, confirm: bool) -> bool:
        """Lớp (và lớp cùng tệp) còn thay đổi chưa lưu: hỏi lưu / bỏ trước. Bảng MapInfo có thay đổi CẤU TRÚC làm bằng
        QGIS (thêm / xóa / đổi tên trường) chưa lưu: không cho Lưu kiểu đó (chính là đường làm hỏng bảng) — chỉ Bỏ."""
        lyrs = [self.layer] + (FR.twins(self.layer) if self.tab else [])
        busy = [lyr for lyr in lyrs if lyr.isEditable() and lyr.isModified()]
        if not busy:
            return True
        schema = self.tab and any(self._schema_pending(lyr) for lyr in busy)
        names = ", ".join(f"“{lyr.name()}”" for lyr in busy)
        if ASK_PENDING is not None:
            how = ASK_PENDING(names, schema)
        elif not confirm or self.iface is None:
            how = "cancel"
        else:
            box = _td_QMessageBox(self)
            box.setWindowTitle(TITLE)
            box.setIcon(QMessageBox.Icon.Question)
            txt = (f"Lớp {names} còn thay đổi chưa lưu. Sửa cấu trúc trường cần lưu hoặc bỏ các thay đổi đó trước.")
            if schema:
                txt += ("\n\nTrong đó có thay đổi CẤU TRÚC làm bằng QGIS (thêm / xóa / đổi tên trường). Với bảng MapInfo, "
                        "lưu kiểu đó có thể làm hỏng bảng trên Windows — chỉ nên Bỏ rồi làm lại bằng hộp này.")
            box.setTextFormat(Qt.TextFormat.PlainText)
            box.setText(txt)
            b_save = None if schema else box.addButton("Lưu các thay đổi đó rồi tiếp tục",
                                                        QMessageBox.ButtonRole.AcceptRole)
            b_drop = box.addButton("Bỏ các thay đổi đó rồi tiếp tục", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton("Hủy", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            c = box.clickedButton()
            how = "save" if (b_save is not None and c is b_save) else ("drop" if c is b_drop else "cancel")
        if how == "save" and not schema:
            for lyr in busy:
                c = self._commit(lyr, confirm)
                if not c["ok"]:
                    self.prev.setPlainText(f"Chưa lưu được “{lyr.name()}” — chưa sửa cấu trúc. Lỗi: "
                                           + "; ".join(c["errors"][:4]))
                    return False
            return True
        if how == "drop":
            for lyr in busy:
                lyr.rollBack()
            return True
        self.prev.setPlainText(f"Lớp {names} còn thay đổi chưa lưu — lưu hoặc bỏ trước rồi bấm Áp dụng lại.")
        return False

    def apply(self, confirm: bool = True) -> dict:
        if self.tab:
            return self._apply_tab(confirm)
        p = self.preview()
        if p.errors:
            return {"ok": False, "errors": p.errors}
        if p.empty():
            return {"ok": True, "lines": []}
        data_ops = p.deletes or p.retypes or p.renames or p.adds or p.swaps
        if data_ops and not self._pending_ok(confirm):
            return {"ok": False, "errors": ["lớp còn thay đổi chưa lưu"], "pending": True}
        cut = any(c.truncated for c in p.conversions.values())
        risky = p.deletes or cut or any(c.failed for c in p.conversions.values())
        if confirm and risky and self.iface is not None:
            if _td_QMessageBox.question(self, TITLE, "Có xóa trường / " + ("ô bị cắt bớt / " if cut else "")
                                    + "ô không chuyển được kiểu (sẽ thành trống).\n\n"
                                    + "\n".join(p.lines()[:12]) + "\n\nÁp dụng?") != QMessageBox.StandardButton.Yes:
                return {"ok": False, "errors": ["bạn đã hủy"]}
        res = FO.apply(self.layer, self.specs(), True, self.personal)
        if not res["ok"]:
            self.prev.setPlainText("Không áp được:\n" + "\n".join(res["errors"]))
            return res
        S.json_put("fm_save_now", bool(self.cb_save.isChecked()))
        msg = [f"Đã áp {len(res['lines'])} thay đổi (Ctrl+Z để hoàn tác trước khi lưu)."]
        if res.get("retarget"):
            msg.append("Đã sửa tên trường trong: " + ", ".join(res["retarget"]))
        if self.cb_save.isChecked() and self.cb_save.isEnabled():
            try:
                n_before = int(self.layer.dataProvider().featureCount())
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.field_manager:apply:count", _td_e)
                n_before = -1
            c = self._commit(self.layer, confirm)
            res["commit"] = c
            if c["ok"]:
                msg.append("Đã lưu vào tệp." + (f" Bản sao lưu: {c['backup']}" if c["backup"] else
                                                " (không có bản sao lưu)" if c["no_backup"] else ""))
                try:
                    n_after = int(self.layer.dataProvider().featureCount())
                except Exception as _td_e:  # noqa: BLE001
                    _log_note("ui.field_manager:apply:count2", _td_e)
                    n_after = -1
                if n_before >= 0 and n_after != n_before:
                    msg.append(f"CẢNH BÁO: sau khi lưu đọc được {n_after} lô (trước {n_before}). Đừng lưu thêm; tệp "
                               f"trước khi lưu: {c['backup'] or '(không có bản sao lưu)'}")
                    res["count_changed"] = (n_before, n_after)
            else:
                msg.append("LƯU KHÔNG THÀNH CÔNG — lớp vẫn đang sửa, chưa mất gì trong bộ nhớ. "
                           + (f"Bản sao lưu tệp trước khi lưu: {c['backup']}. " if c["backup"] else "")
                           + "Lỗi: " + "; ".join(c["errors"][:4]))
        self.prev.setPlainText("\n".join(msg))
        if self.iface is not None:
            _tdbar(self.iface.messageBar()).pushInfo("Forest and Parcel Toolkit", msg[0])
        self.load_keep_text()
        return res

    def _apply_tab(self, confirm: bool) -> dict:
        job = self.preview()
        if job.errors:
            return {"ok": False, "errors": job.errors}
        if job.empty_data() and not job.aliases:
            return {"ok": True, "lines": []}
        if not job.empty_data() and not self._pending_ok(confirm):
            return {"ok": False, "errors": ["lớp còn thay đổi chưa lưu"], "pending": True}
        risky = job.deletes or any(c.failed or c.truncated for c in job.plan.conversions.values())
        if confirm and risky and self.iface is not None:
            if _td_QMessageBox.question(self, TITLE, "Có xóa trường / ô bị cắt bớt / ô không chuyển được kiểu (thành "
                                    "trống). Tệp trước khi sửa vẫn giữ lại (nút Hoàn lại).\n\n"
                                    + "\n".join(job.lines[:12]) + "\n\nÁp dụng?") != QMessageBox.StandardButton.Yes:
                return {"ok": False, "errors": ["bạn đã hủy"]}
        self._status("Đang sửa trên bản chép của bảng — kiểm từng lô rồi mới thay tệp…")
        for b in (self.b_apply, self.b_prev, self.b_undo, self.b_export):
            b.setEnabled(False)
        try:
            res = FR.apply_safe(self.layer, self.specs(), self.personal, status=self._status)
        finally:
            for b in (self.b_apply, self.b_prev, self.b_export):
                b.setEnabled(True)
        if not res["ok"]:
            self.b_undo.setEnabled(self.last_safe is not None)
            self.prev.setPlainText("Chưa sửa được — bảng giữ nguyên:\n" + "\n".join("✖ " + e for e in res["errors"]))
            return res
        msg = []
        if res["n"] >= 0:
            msg.append(f"Đã sửa {len(res['lines'])} việc thẳng vào tệp và đọc lại đủ {res['n']} lô (mã lô, hình, giá "
                       "trị các trường giữ nguyên).")
        else:
            msg.append("Đã đổi bí danh (cấu hình lớp, không đụng tệp).")
        if res.get("old"):
            self.last_safe = {"old": res["old"], "renames": res.get("renames", {})}
            msg.append(f"Tệp trước khi sửa: {res['old']} — bấm Hoàn lại để trả về.")
        if res.get("retarget"):
            msg.append("Đã sửa tên trường trong: " + ", ".join(res["retarget"]))
        for w in res.get("warnings", []):
            if w.startswith("MapInfo:"):
                continue
            msg.append("⚠ " + w)
        self.b_undo.setEnabled(self.last_safe is not None)
        self.prev.setPlainText("\n".join(msg))
        if self.iface is not None:
            _tdbar(self.iface.messageBar()).pushSuccess("Forest and Parcel Toolkit", msg[0])
        self.load_keep_text()
        return res

    def undo(self, confirm: bool = True) -> dict:
        if not self.last_safe:
            return {"ok": False, "why": "chưa có lần Áp dụng nào để hoàn lại"}
        if confirm and self.iface is not None:
            if _td_QMessageBox.question(self, TITLE, "Trả bảng về tệp trước lần Áp dụng vừa rồi?\n\nBảng hiện tại giữ lại "
                                    "trong _td_saoluu/…_truoc_khi_hoan_lai_<giờ>.") != QMessageBox.StandardButton.Yes:
                return {"ok": False, "why": "bạn đã hủy"}
        if not self._pending_ok(confirm):
            return {"ok": False, "why": "lớp còn thay đổi chưa lưu"}
        self._status("Đang trả bảng về tệp trước khi sửa…")
        res = FR.restore(self.layer, self.last_safe["old"], renames=self.last_safe.get("renames"),
                         status=self._status)
        if res["ok"]:
            self.last_safe = None
            self.b_undo.setEnabled(False)
            self.prev.setPlainText(f"Đã hoàn lại: bảng về tệp trước khi sửa ({res['n']} lô)."
                                   + (f" Bảng vừa thay giữ trong {res['old']}." if res.get("old") else ""))
            self.load_keep_text()
        else:
            self.prev.setPlainText(f"Chưa hoàn lại được: {res['why']}")
        return res

    def show_backups(self):
        from .field_backups import BackupDialog
        from .fit import exec_modal as run_modal

        d = BackupDialog(self.iface, self.layer, self, broken=FR.broken(self.layer))
        run_modal(d)
        if d.result.get("ok"):
            self.last_safe = None
            self.b_undo.setEnabled(False)
            self.load()
        return d

    def load_keep_text(self):
        t = self.prev.toPlainText()
        self.load()
        self.prev.setPlainText(t)

    def export(self, path: str = "") -> dict:
        p = FO.plan(self.layer, self.specs(), self.personal)
        bad = [e for e in p.errors if "không cho" not in e]       # nguồn chỉ đọc vẫn xuất bản sao được
        if bad:
            self.prev.setPlainText("Chưa xuất được:\n" + "\n".join(bad))
            return {"ok": False}
        if not path:
            base = os.path.splitext((self.layer.source() or "").split("|")[0])[0] or os.path.expanduser("~/ban_sao")
            path, _f = _td_QFileDialog.getSaveFileName(self, TITLE, base + "_moi.gpkg",
                                                   "GeoPackage (*.gpkg);;Shapefile (*.shp)")
        if not path:
            return {"ok": False}
        drv = "ESRI Shapefile" if path.lower().endswith(".shp") else "GPKG"
        try:
            out = FO.export_copy(self.layer, self.specs(), path, drv, os.path.splitext(os.path.basename(path))[0])
        except Exception as e:  # noqa: BLE001
            self.prev.setPlainText(f"Không xuất được: {e}")
            return {"ok": False}
        msg = [f"Đã xuất {out['n']} hàng vào {out['path']}."]
        if out["added"]:
            msg.append(f"Tệp này đã có sẵn bảng khác: giữ nguyên các bảng đó, bản sao là bảng mới “{out['table']}”.")
        if out["refused"]:
            msg.append(f"⚠ {out['refused']} hàng không ghi được vào bản sao (lớp gốc vẫn còn đủ).")
        cv = out["conv"]
        lost = [t for k, t in (("rounded", f"{cv['rounded']} làm tròn"), ("truncated", f"{cv['truncated']} cắt bớt"),
                               ("failed", f"{cv['failed']} không chuyển được → trống")) if cv[k]]
        if lost:
            msg.append("⚠ Ô không giữ nguyên giá trị: " + ", ".join(lost))
        if out["as_text"]:
            msg.append("Định dạng này không có kiểu tương ứng, đã ghi thành chữ: " + ", ".join(out["as_text"]))
        self.prev.setPlainText("\n".join(msg))
        if self.iface is not None:
            from qgis.core import QgsVectorLayer

            lyr = QgsVectorLayer(out["uri"], out["table"], "ogr")
            if lyr.isValid():
                QgsProject.instance().addMapLayer(lyr)
        out["ok"] = True
        return out


def open_for(iface, layer=None):
    layer = layer or (iface.activeLayer() if iface is not None else None)
    from qgis.core import QgsVectorLayer

    if not isinstance(layer, QgsVectorLayer):
        from .layer_need import need  # (G5)

        need(iface, "lớp vector", lambda lyr: open_for(iface, lyr))
        return None
    if FR.support(layer)[0] == "tab" and FR.broken(layer):       # bảng MapInfo hỏng → khôi phục trước
        from .field_backups import open_for as open_backups

        return open_backups(iface, layer, broken=True)
    d = FieldManagerDialog(iface, layer)
    fit.show(d)
    return d
