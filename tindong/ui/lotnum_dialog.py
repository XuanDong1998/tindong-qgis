"""Hộp “Đánh số lô (mã lô)” — giữ mã đã có, lô chưa có số lấy số tiếp theo trong khoảnh; lô tách thêm A, B,
C… hoặc số mới; thứ tự trên → dưới, trái → phải theo tâm lô; xem trước bảng + nhãn trên bản đồ rồi mới ghi (một lệnh
hoàn tác). Lõi: core/lotnum.py.
"""
from __future__ import annotations

import csv
import os

from qgis.core import (QgsFeature, QgsGeometry, QgsPalLayerSettings, QgsPointXY, QgsProject, QgsTextFormat,
                       QgsVectorLayer, QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtWidgets import (QAbstractItemView, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QHeaderView,
                                 QLineEdit, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import settings as S
from ..core import lotnum as LN
from ..core import safe as SAFE
from ..core.log import note as _log_note
from . import fit
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QFileDialog as _td_QFileDialog, QGroupBox as _td_QGroupBox, QLabel as _td_QLabel, QPushButton as _td_QPushButton, QRadioButton as _td_QRadioButton
from ..i18n.qtx import tbar as _tdbar

TITLE = "Đánh số lô — Forest and Parcel Toolkit"
NONE = "(không)"
WHY_VI: dict = {}


def _combo(names: list, cur: str, none: bool = True) -> QComboBox:
    c = QComboBox()
    if none:
        c.addItem(NONE, "")
    for n in names:
        c.addItem(n, n)
    i = c.findData(cur or "")
    c.setCurrentIndex(max(0, i))
    return c


class LotNumDialog(_td_QDialog):
    def __init__(self, iface, layer, parent=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.iface, self.layer = iface, layer
        self.plan: LN.Plan | None = None
        self.lots: list = []
        self.preview_layer = None
        self.setWindowTitle(f"{TITLE} · {layer.name()}")
        det = LN.detect_fields(layer)
        names = layer.fields().names()
        v = QVBoxLayout(self)
        intro = _td_QLabel("Số lô 1…n trong mỗi khoảnh, từ trên xuống dưới, từ trái sang phải theo tâm lô (Sổ tay kiểm kê "
                       "rừng). Mặc định giữ mã đã có; lô chưa có số lấy số tiếp theo số lớn nhất của khoảnh. "
                       "<b>Xem trước</b> (bảng + nhãn đỏ trên bản đồ) rồi mới <b>Ghi</b> — một lần Ctrl+Z hoàn tác.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        top = QHBoxLayout()
        g1 = _td_QGroupBox("Trường")
        f1 = QFormLayout(g1)
        self.c_code = _combo(names, det["code"], none=False)
        self.c_g = [_combo(names, det["groups"][i] if i < len(det["groups"]) else "") for i in range(3)]
        self.c_old = _combo(names, det["old"])
        self.c_comp = _combo(names, det["composite"])
        self.e_tpl = QLineEdit(S.json_get("ln_tpl", "{tk}-{k}-{lo}") or "{tk}-{k}-{lo}")
        self.e_tpl.setToolTip("Mẫu mã ghép: {tk} tiểu khu, {k} khoảnh, {lo} số lô mới, {g3} nhóm thứ ba")
        f1.addRow("Số lô (ghi vào)", self.c_code)
        f1.addRow("Nhóm 1 (tiểu khu)", self.c_g[0])
        f1.addRow("Nhóm 2 (khoảnh)", self.c_g[1])
        f1.addRow("Nhóm 3 (tùy chọn)", self.c_g[2])
        f1.addRow("Ghi mã cũ vào", self.c_old)
        f1.addRow("Mã ghép (tùy chọn)", self.c_comp)
        f1.addRow("Mẫu mã ghép", self.e_tpl)
        top.addWidget(g1, 1)
        g2 = _td_QGroupBox("Cách đánh")
        f2 = QFormLayout(g2)
        self.c_mode = QComboBox()
        for k, t in LN.MODES.items():
            self.c_mode.addItem(t, k)
        self.c_split = QComboBox()
        for k, t in LN.SPLITS.items():
            self.c_split.addItem(t, k)
        self.c_order = QComboBox()
        for k, t in LN.ORDERS.items():
            self.c_order.addItem(t, k)
        self.c_far = QComboBox()
        for k, t in LN.FARS.items():
            self.c_far.addItem(t, k)
        for c, key in ((self.c_mode, "ln_mode"), (self.c_split, "ln_split"), (self.c_order, "ln_order"),
                       (self.c_far, "ln_far")):
            c.setCurrentIndex(max(0, c.findData(S.opt(key))))
        self.s_tol = QDoubleSpinBox()
        self.s_tol.setRange(0, 100000)
        self.s_tol.setDecimals(1)
        self.s_tol.setSpecialValueText("tự động")
        self.s_tol.setSuffix(" m")
        self.s_tol.setValue(float(S.opt("ln_tol") or 0))
        self.s_tol.setToolTip("Hai lô có tâm lệch nhau theo chiều dọc ít hơn khoảng này được coi là cùng một hàng. "
                              "Tự động = nửa chiều cao trung vị của các lô.")
        self.r_all = _td_QRadioButton("Mọi lô của lớp")
        self.r_sel = _td_QRadioButton("Chỉ lô đang chọn (lô khác vẫn giữ số đã dùng)")
        (self.r_sel if S.opt("ln_scope") == "selected" and layer.selectedFeatureCount() else self.r_all).setChecked(True)
        self.r_sel.setEnabled(layer.selectedFeatureCount() > 0)
        f2.addRow("Chế độ", self.c_mode)
        f2.addRow("Lô đã tách (trùng mã, liền nhau)", self.c_split)
        f2.addRow("Thứ tự đọc", self.c_order)
        f2.addRow("Trùng mã, không liền nhau", self.c_far)
        f2.addRow("Dải hàng", self.s_tol)
        f2.addRow(self.r_all)
        f2.addRow(self.r_sel)
        top.addWidget(g2, 1)
        v.addLayout(top)
        self.tbl = QTableWidget(0, 6)
        self.tbl.setHorizontalHeaderLabels(["Nhóm", "Mã cũ", "Mã mới", "Lý do", "Thứ tự", "Cần xem"])
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.tbl.horizontalHeader().setStretchLastSection(True)
        self.tbl.itemSelectionChanged.connect(self._zoom_row)
        v.addWidget(self.tbl, 1)
        self.only_changes = _td_QCheckBox("Chỉ hiện lô đổi mã / cần xem")
        self.only_changes.setChecked(True)
        self.only_changes.toggled.connect(lambda *_a: self.fill())
        self.sum = _td_QLabel("")
        self.sum.setWordWrap(True)
        hb = QHBoxLayout()
        hb.addWidget(self.only_changes)
        hb.addWidget(self.sum, 1)
        v.addLayout(hb)
        row = QHBoxLayout()
        self.cb_map = _td_QCheckBox("Hiện mã mới trên bản đồ")
        self.cb_map.setChecked(True)
        self.b_prev = _td_QPushButton("Xem trước")
        self.b_apply = _td_QPushButton("Ghi vào lớp")
        self.b_apply.setEnabled(False)
        self.b_csv = _td_QPushButton("Lưu bảng (.csv)…")
        self.b_csv.setEnabled(False)
        b_close = _td_QPushButton("Đóng")
        row.addWidget(self.cb_map)
        row.addStretch(1)
        for b in (self.b_prev, self.b_apply, self.b_csv, b_close):
            row.addWidget(b)
        v.addLayout(row)
        self.b_prev.clicked.connect(lambda _c=False: self.preview())
        self.b_apply.clicked.connect(lambda _c=False: self.apply())
        self.b_csv.clicked.connect(lambda _c=False: self.save_csv())
        self.cb_map.toggled.connect(lambda *_a: self._map_preview())
        b_close.clicked.connect(self.accept)
        self.finished.connect(lambda *_a: (self.drop_preview(), self._follow(False)))
        for w in [self.c_code, self.c_mode, self.c_split, self.c_order, self.c_far] + self.c_g:
            w.currentIndexChanged.connect(lambda *_a: self._stale())
        self.s_tol.valueChanged.connect(lambda *_a: self._stale())
        self.r_sel.toggled.connect(lambda *_a: self._stale())
        self._follow(True)
        self.resize(1000, 700)

    # ---------------------------------------------------------------- tùy chọn
    def opts(self) -> dict:
        return {"code": self.c_code.currentData() or "", "groups": [c.currentData() for c in self.c_g if c.currentData()],
                "old": self.c_old.currentData() or "", "composite": self.c_comp.currentData() or "",
                "tpl": self.e_tpl.text().strip(), "mode": self.c_mode.currentData(), "split": self.c_split.currentData(),
                "order": self.c_order.currentData(), "far": self.c_far.currentData(),
                "tol": float(self.s_tol.value()), "selected": self.r_sel.isChecked()}

    def _remember(self, o: dict):
        for k in ("mode", "split", "order", "far"):
            S.set_opt("ln_" + k, o[k])
        S.set_opt("ln_tol", o["tol"])
        S.set_opt("ln_scope", "selected" if o["selected"] else "all")
        S.json_put("ln_tpl", o["tpl"])

    def _stale(self):
        self.b_apply.setEnabled(False)

    def _follow(self, on: bool):
        """The plan covers the lots, codes and selection of the moment of the preview: a change makes it stale."""
        for name, slot in (("selectionChanged", self._sel_changed), ("attributeValueChanged", self._value_changed),
                           ("featureAdded", self._lots_changed), ("featureDeleted", self._lots_changed),
                           ("geometryChanged", self._lots_changed), ("committedFeaturesAdded", self._lots_changed),
                           ("afterRollBack", self._lots_changed)):
            try:
                sig = getattr(self.layer, name)
                (sig.connect if on else sig.disconnect)(slot)
            except (TypeError, RuntimeError) as e:       # the layer was removed
                _log_note("ui.lotnum_dialog:_follow", e)

    def _sel_changed(self, *_a):
        if self.r_sel.isChecked():
            self._stale()

    def _value_changed(self, _fid, idx, _value):
        if not self.b_apply.isEnabled():
            return
        o = self.opts()
        if self.layer.fields().at(idx).name() in [o["code"]] + o["groups"]:
            self._stale()

    def _lots_changed(self, *_a):
        self._stale()

    # ---------------------------------------------------------------- xem trước
    def preview(self) -> LN.Plan | None:
        o = self.opts()
        if not o["code"]:
            self.sum.setText("Chọn trường số lô.")
            return None
        self._remember(o)
        self.lots, adj = LN.lots_from_layer(self.layer, o["code"], o["groups"], selected_only=o["selected"])
        numeric = self.layer.fields().field(o["code"]).isNumeric()
        style = LN.style_of([t.code for t in self.lots])
        self.plan = LN.plan(self.lots, o["mode"], o["split"], o["far"], o["order"], o["tol"] or None, adj, numeric,
                            style)
        self.fill()
        self.b_apply.setEnabled(o["mode"] != "check" and bool(self.plan.changes()))
        self.b_csv.setEnabled(True)
        self._map_preview()
        return self.plan

    def fill(self):
        p = self.plan
        if p is None:
            return
        rows = [r for r in p.rows if not self.only_changes.isChecked() or r.flag or r.new != r.old]
        self.tbl.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = ["/".join(str(x) for x in r.group), r.old, r.new, WHY_VI.get(r.why, r.why), str(r.order),
                    "⚠" if r.flag else ""]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                it.setData(Qt.ItemDataRole.UserRole, r.fid)
                if r.flag:
                    it.setBackground(QColor("#fff3cd"))
                elif r.new != r.old:
                    it.setBackground(QColor("#e3f2fd"))
                self.tbl.setItem(i, c, it)
        self.tbl.resizeColumnsToContents()
        ng = len(p.groups)
        inv = sum(gi.inversions for gi in p.groups.values())
        blanks = sum(gi.blanks for gi in p.groups.values())
        splits = sum(gi.split_sets for gi in p.groups.values())
        far = sum(gi.far_sets for gi in p.groups.values())
        gaps = sum(gi.n_gaps for gi in p.groups.values())
        txt = (f"{len(p.rows)} lô, {ng} khoảnh · đổi mã: <b>{len(p.changes())}</b> · cần xem: <b>{len(p.flagged())}</b>"
               f" · lô chưa có số: {blanks} · bộ lô tách: {splits} · trùng mã không liền nhau: {far}"
               f" · số trống giữa dãy: {gaps} · chỗ số không theo thứ tự đọc: {inv}")
        if p.warnings:
            txt += "<br>⚠ " + "<br>⚠ ".join(p.warnings)
        self.sum.setText(txt)

    def _zoom_row(self):
        items = self.tbl.selectedItems()
        if not items or self.iface is None:
            return
        fid = items[0].data(Qt.ItemDataRole.UserRole)
        try:
            if self.r_sel.isChecked():           # the selection is the scope of the plan: show the lot, keep it
                self.iface.mapCanvas().zoomToFeatureIds(self.layer, [int(fid)])
                self.iface.mapCanvas().flashFeatureIds(self.layer, [int(fid)])
                return
            self.layer.selectByIds([int(fid)])
            self.iface.mapCanvas().zoomToSelected(self.layer)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.lotnum_dialog:zoom", e)

    def _map_preview(self):
        self.drop_preview()
        if not self.cb_map.isChecked() or self.plan is None or self.iface is None:
            return
        pos = {t.fid: (t.x, t.y) for t in self.lots}
        vl = QgsVectorLayer(f"Point?crs={self.layer.crs().authid() or 'EPSG:4326'}&field=ma:string(20)"
                            "&field=doi:integer", "Xem trước mã lô (tạm)", "memory")
        feats = []
        for r in self.plan.rows:
            if r.fid not in pos or not r.new:
                continue
            f = QgsFeature(vl.fields())
            f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(*pos[r.fid])))
            f.setAttributes([r.new + (" ⚠" if r.flag else ""), int(r.new != r.old)])
            feats.append(f)
        vl.dataProvider().addFeatures(feats)
        st = QgsPalLayerSettings()
        st.fieldName = "ma"
        fmt = QgsTextFormat()
        fnt = QFont()
        fnt.setBold(True)
        fmt.setFont(fnt)
        fmt.setSize(10)
        fmt.setColor(QColor("#c62828"))
        buf = fmt.buffer()
        buf.setEnabled(True)
        buf.setSize(1.0)
        buf.setColor(QColor("white"))
        fmt.setBuffer(buf)
        st.setFormat(fmt)
        vl.setLabeling(QgsVectorLayerSimpleLabeling(st))
        vl.setLabelsEnabled(True)
        try:
            vl.renderer().symbol().setSize(1.2)
            vl.renderer().symbol().setColor(QColor("#c62828"))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.lotnum_dialog:LotNumDialog._map_preview", _td_e)
        QgsProject.instance().addMapLayer(vl)
        self.preview_layer = vl.id()

    def drop_preview(self):
        if self.preview_layer:
            try:
                QgsProject.instance().removeMapLayer(self.preview_layer)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.lotnum_dialog:LotNumDialog.drop_preview", _td_e)
            self.preview_layer = None

    # ---------------------------------------------------------------- ghi
    def apply(self) -> dict:
        p = self.plan
        o = self.opts()
        if p is None or o["mode"] == "check":
            return {}
        comp = None
        if o["composite"] and o["tpl"]:
            names = {"tk": o["groups"][0] if o["groups"] else "", "k": o["groups"][1] if len(o["groups"]) > 1 else "",
                     "g3": o["groups"][2] if len(o["groups"]) > 2 else ""}
            comp = (o["composite"], o["tpl"], names)
        try:
            out = LN.apply_plan(self.layer, p, o["code"], o["old"] or None, comp)
        except Exception as e:  # noqa: BLE001
            self.sum.setText(SAFE.tip(f"Không ghi được: {e}"))
            return {"error": str(e)}
        msg = (f"Đã ghi {out['written']} mã lô" + (f", {out['old_written']} mã cũ" if out["old_written"] else "")
               + (f", {out['composite']} mã ghép" if out["composite"] else "")
               + ". Ctrl+Z để hoàn tác; nhớ Lưu lớp.")
        self.sum.setText(msg)
        if self.iface is not None:
            _tdbar(self.iface.messageBar()).pushSuccess("Forest and Parcel Toolkit", msg)
        self.b_apply.setEnabled(False)
        self.drop_preview()
        self.layer.triggerRepaint()
        return out

    def save_csv(self, path: str = "") -> str:
        if self.plan is None:
            return ""
        if not path:
            base = os.path.splitext((self.layer.source() or "").split("|")[0])[0] or os.path.expanduser("~/lo")
            path, _f = _td_QFileDialog.getSaveFileName(self, TITLE, base + "_danh_so_lo.csv", "CSV (*.csv)")
        if not path:
            return ""
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["fid", "nhom", "ma_cu", "ma_moi", "ly_do", "thu_tu", "can_xem"])
            for r in self.plan.rows:
                w.writerow([SAFE.cell(x) for x in (r.fid, "/".join(str(x) for x in r.group), r.old, r.new,
                                                   WHY_VI.get(r.why, r.why), r.order, "x" if r.flag else "")])
        return path


def open_for(iface, layer=None):
    layer = layer or (iface.activeLayer() if iface is not None else None)
    from ..geom import POLYGON_GEOMETRY

    if not isinstance(layer, QgsVectorLayer) or layer.geometryType() != POLYGON_GEOMETRY:
        from .layer_need import need  # (G5)

        need(iface, "lớp lô (vùng)", lambda lyr: open_for(iface, lyr))
        return None
    d = LotNumDialog(iface, layer)
    fit.show(d)
    return d
