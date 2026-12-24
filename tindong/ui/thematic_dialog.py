"""Hộp “Tô màu theo trường”: chọn trường (xếp theo gợi ý thông minh), cách chia nhóm, số nhóm / số khoảng,
bảng màu, kiểu tô (4.6.1: nền mờ + viền / chỉ viền mỗi nhóm một màu / chỉ viền một màu, nền trong suốt), độ đục — đổi gì
áp ngay lên bản đồ; bảng nhóm (màu, số lô, diện tích, %) sao chép được; Màu khác, Chỉ tô viền, Kiểu gốc. Giá trị
trường đọc một lần cho mỗi trường (kèm diện tích mỗi nhóm khi lớp ≤ 60.000 đối tượng)."""
from __future__ import annotations

import html

from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QApplication, QComboBox, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView,
                                 QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import settings as S
from ..compat import ival
from ..core import thematic as TH
from ..core.log import note as _log_note
from . import autostyle as AS
from . import fit
from . import thematic as TM
from .. import i18n as I18N
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QLabel as _td_QLabel, QPushButton as _td_QPushButton
from ..i18n.qtx import tbar as _tdbar


class ThematicDialog(_td_QDialog):
    def __init__(self, iface, layer, parent=None, field_name: str | None = None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        from ..core import layer_ident as LI

        self.setWindowTitle("Tô màu theo trường — Forest and Parcel Toolkit")
        self.iface = iface
        self.layer = layer
        self.idn = LI.identify(layer)
        self._stats: dict = {}
        self._busy = False
        self.plan = None
        self.rot = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self.apply_now)
        cur = TM.current(layer)
        o = TM.options()
        v = QVBoxLayout(self)
        v.addWidget(_td_QLabel(f"<b>“{html.escape(layer.name())}”</b> — đổi gì áp ngay lên bản đồ; kiểu cũ cất để quay "
                           f"lại (Kiểu gốc)"))
        f = QFormLayout()
        self.field = QComboBox()
        self.cands = TM.candidates(layer, self.idn)
        ranked = [c.field for c in self.cands]
        for c in self.cands:
            self.field.addItem(f"★ {c.label}", c.field)
            self.field.setItemData(self.field.count() - 1, f"Gợi ý (điểm {c.score:.2f}): {c.reason}",
                                   Qt.ItemDataRole.ToolTipRole)
        personal = set(self.idn.personal or {})
        for fl in layer.fields():
            n = fl.name()
            if n in ranked or not TM._field_ok(fl):
                continue
            self.field.addItem(n + (" (dữ liệu cá nhân)" if n in personal else ""), n)
        self.mode = QComboBox()
        for k, t in TH.MODES.items():
            self.mode.addItem(t, k)
        self.max_cats = QSpinBox()
        self.max_cats.setToolTip("Số nhóm tối đa khi tô theo giá trị; còn lại gộp “Khác”.")
        self.max_cats.setRange(3, 30)
        self.max_cats.setSuffix(" nhóm (còn lại gộp “Khác”)")
        self.n_classes = QSpinBox()
        self.n_classes.setToolTip("Số khoảng khi tô theo số (năm trồng, diện tích…).")
        self.n_classes.setRange(2, 9)
        self.n_classes.setSuffix(" khoảng")
        self.method = QComboBox()
        for k, t in TH.METHODS.items():
            self.method.addItem(t, k)
        self.palette = QComboBox()
        for k, t in TH.PALETTES.items():
            self.palette.addItem(t, k)
        self.fill = QSpinBox()
        self.fill.setToolTip("Độ đậm phần tô nền (%) khi Kiểu tô là tô nền mờ + viền.")
        self.fill.setRange(10, 95)
        self.fill.setSingleStep(5)
        self.fill.setSuffix(" % độ đục (ảnh bên dưới vẫn thấy)")
        # kiểu tô — nền mờ + viền / chỉ viền mỗi nhóm một màu / chỉ viền một màu (nền trong suốt)
        self.style = QComboBox()
        for k, t in TH.STYLES.items():
            self.style.addItem(t, k)
        self.style.setToolTip("Tô nền mờ + viền: thấy rõ từng nhóm.\nChỉ viền: nền trong suốt, thấy ảnh vệ tinh bên "
                              "dưới; vẫn giữ nhóm theo trường (chú giải, số lô mỗi nhóm, bật / tắt từng nhóm trong bảng "
                              "Lớp).\nĐộ dày viền, lót viền: Cài đặt ▸ Lớp bản đồ.")
        from qgis.gui import QgsColorButton

        self.line_col = QgsColorButton()
        self.line_col.setToolTip("Màu viền khi chỉ viền một màu (Màu khác: plugin chọn màu khác hẳn các lớp đang hiện)")
        self.line_col.setMinimumWidth(56)
        self._line_color = ""   # "" = plugin tự chọn màu viền; bạn chọn trong nút màu thì giữ màu đó
        self.count = _td_QCheckBox("Hiện số lô mỗi nhóm trong bảng Lớp (QGIS tự đếm, đúng cả khi sửa dữ liệu)")
        f.addRow("Tô theo trường", self.field)
        f.addRow("Cách chia", self.mode)
        f.addRow("Số nhóm tối đa", self.max_cats)
        f.addRow("Số khoảng (số)", self.n_classes)
        f.addRow("Chia khoảng", self.method)
        f.addRow("Bảng màu", self.palette)
        srow = QHBoxLayout()
        srow.addWidget(self.style, 1)
        srow.addWidget(self.line_col)
        f.addRow("Kiểu tô", srow)
        f.addRow("Tô", self.fill)
        f.addRow("", self.count)
        v.addLayout(f)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Màu", "Nhóm", "Số lô", "Diện tích (ha)", "%"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        v.addWidget(self.table, 1)
        self.note = _td_QLabel("")
        self.note.setTextFormat(Qt.TextFormat.PlainText)     # holds the field name
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color:#555;")
        v.addWidget(self.note)
        r = QHBoxLayout()
        self.b_other = _td_QPushButton("Màu khác")
        self.b_other.setToolTip("Xoay bảng màu (giữ trường và cách chia)")
        self.b_outline = _td_QPushButton("Chỉ tô viền")
        self.b_outline.setToolTip("Bỏ chia nhóm theo trường: cả lớp viền một màu (như Tô màu viền lớp đang chọn), hộp "
                                  "đóng.\nMuốn GIỮ nhóm mà chỉ tô viền: chọn Kiểu tô ở trên.")
        self.b_prev = _td_QPushButton("Kiểu gốc")
        self.b_prev.setToolTip("Trả ký hiệu của lớp về như trước khi plugin tô (nhãn giữ nguyên)")
        self.b_copy = _td_QPushButton("Sao chép bảng")
        self.b_copy.setToolTip("Nhóm, số lô, diện tích, tỷ lệ — dán vào Excel")
        for b in (self.b_other, self.b_outline, self.b_prev, self.b_copy):
            r.addWidget(b)
        r.addStretch(1)
        v.addLayout(r)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        # giá trị đầu: theo kiểu đang tô; chưa tô → trường gợi ý tốt nhất, tùy chọn trong Cài đặt
        self._busy = True
        try:
            want = field_name or cur.get("field") or (ranked[0] if ranked else None)
            i = self.field.findData(want) if want else -1
            self.field.setCurrentIndex(max(0, i))
            self.mode.setCurrentIndex(max(0, self.mode.findData(cur.get("u_mode", "auto"))))
            self.max_cats.setValue(int(cur.get("u_max", o["max_cats"])))
            self.n_classes.setValue(int(cur.get("u_n", 5)))
            self.method.setCurrentIndex(max(0, self.method.findData(cur.get("u_method", "auto"))))
            self.palette.setCurrentIndex(max(0, self.palette.findData(cur.get("u_palette", "auto"))))
            # lớp chưa tô theo trường → độ đục tự chọn (trên ảnh vệ tinh cao hơn), như khi tự tô
            self.fill.setValue(int(cur["fill"]) if cur.get("fill") is not None else TM.auto_fill(layer))
            self.style.setCurrentIndex(max(0, self.style.findData(TH.style_key(cur.get("style") or o["style"]))))
            self._line_color = str(cur.get("line_color") or "") if cur.get("field") == want else ""
            if self._line_color:
                self.line_col.setColor(QColor(self._line_color))
            self.count.setChecked(bool(o["count"]))
            self.rot = int(cur.get("rot", 0)) if cur.get("field") == want else 0
        finally:
            self._busy = False
        for w in (self.field, self.mode, self.method, self.palette):
            w.currentIndexChanged.connect(lambda _i: self.changed())
        self.style.currentIndexChanged.connect(lambda _i: self._style_changed())
        self.line_col.colorChanged.connect(self._line_picked)
        self._style_changed(apply=False)
        for w in (self.max_cats, self.n_classes, self.fill):
            w.valueChanged.connect(lambda _v: self.changed())
        self.count.toggled.connect(lambda _b: self.changed())
        self.field.currentIndexChanged.connect(lambda _i: setattr(self, "rot", 0))
        self.b_other.clicked.connect(self.other)
        self.b_outline.clicked.connect(self.outline)
        self.b_prev.clicked.connect(self.original)
        self.b_copy.clicked.connect(self.copy)
        self.resize(720, 640)
        # hộp đóng hoặc lớp bị gỡ khi còn lệnh áp đang chờ: dừng hẳn, không chạm vào lớp đã xóa
        self.finished.connect(lambda _r: self._timer.stop())
        try:
            layer.willBeDeleted.connect(self._gone)
        except (AttributeError, TypeError, RuntimeError) as _td_e:
            _log_note("ui.thematic_dialog:ThematicDialog.__init__", _td_e)
        if self.field.count():
            self.apply_now()

    def _style_changed(self, apply: bool = True):
        sty = self.style.currentData()
        self.fill.setEnabled(sty == "fill")
        self.line_col.setVisible(sty == "line1")
        if apply:
            self.changed()

    def _line_picked(self, col):
        if self._busy:
            return
        name = QColor(col).name()
        if name != self._line_color:
            self._line_color = name
            self.changed()

    def _alive(self) -> bool:
        try:
            return self.layer is not None and self.layer.isValid()
        except RuntimeError:
            return False

    def _gone(self):
        self._timer.stop()
        self.layer = None
        self.close()

    # ---- tùy chọn
    def opts(self) -> dict:
        return {"mode": self.mode.currentData(), "max_cats": int(self.max_cats.value()),
                "n_classes": int(self.n_classes.value()), "method": self.method.currentData(),
                "palette": self.palette.currentData(), "fill": int(self.fill.value()), "rot": int(self.rot),
                "count": self.count.isChecked(), "semantic": bool(S.opt("tm_sem")),
                "remember": bool(S.opt("tm_remember")), "style": self.style.currentData(),
                "line_color": self._line_color}

    def stats(self, fname: str):
        st = self._stats.get(fname)
        if st is None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                st = TM.stats_for(self.layer, fname, self.idn, with_size=True)
            finally:
                QApplication.restoreOverrideCursor()
            self._stats[fname] = st
        return st

    def changed(self):
        if not self._busy:
            self._timer.start()

    def apply_now(self):
        fname = self.field.currentData()
        if not fname or not self._alive():
            return None
        o = self.opts()
        st = self.stats(fname)
        mem = TM.memory() if o["remember"] else None
        bo = {k: o[k] for k in ("mode", "max_cats", "n_classes", "method", "palette", "rot", "semantic", "remember")}
        self.plan = TH.build(st, bo, mem)
        if not self.plan.classes:
            self.note.setText("Trường này không có giá trị nào để tô.")
            return None
        res = TM.apply(self.layer, self.plan, o)
        if res.get("line_color") and res["line_color"] != self._line_color:   # màu plugin tự chọn: hiện lên nút
            self._line_color = res["line_color"]
            self._busy = True
            try:
                self.line_col.setColor(QColor(self._line_color))
            finally:
                self._busy = False
        self.fill_table()
        return res

    def fill_table(self):
        p = self.plan
        rows = TH.table_rows(p)
        self.table.setRowCount(len(rows))
        self.table.setHorizontalHeaderItem(3, QTableWidgetItem("Diện tích (ha)" if p.geom == "polygon" else
                                                               "Chiều dài (km)"))
        self.table.setHorizontalHeaderItem(4, QTableWidgetItem(TH.pct_title(p)))
        sty = self.style.currentData()
        one = self._line_color if sty == "line1" else ""
        img = TM.on_imagery(self.layer) if sty == "line" else False
        for i, (col, lab, cnt, size, pct) in enumerate(rows):
            sw = QTableWidgetItem("")
            sw.setBackground(QColor(one or (TM.line_tone(col, img) if sty == "line" else col)))
            self.table.setItem(i, 0, sw)
            self.table.setItem(i, 1, QTableWidgetItem(lab))
            for j, txt in ((2, I18N.num(cnt)),
                           (3, I18N.loc_nums(TH.fmt_vn(size, 4, trim=False)) if size is not None else "—"),
                           (4, I18N.loc_nums(TH.fmt_vn(pct, 1, trim=False)))):
                it = QTableWidgetItem(txt)
                it.setTextAlignment(ival(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                self.table.setItem(i, j, it)
        notes = [p.summary()] + list(p.notes)
        if p.truncated:
            notes.append(f"Lớp lớn: thống kê {TM.FULL_LIMIT:,} đối tượng đầu.".replace(",", "."))
        if not p.has_size:
            notes.append(f"Lớp trên {TM.SIZE_LIMIT:,} đối tượng: không tính diện tích mỗi nhóm.".replace(",", "."))
        if p.palette == "status":
            notes.append("Màu theo nhóm nghĩa của mã (rừng xanh lá, đất chưa có rừng vàng – cam, mặt nước xanh dương…)"
                         " là quy ước hiển thị của plugin, không phải bảng màu chính thức.")
        self.note.setText(" ".join(notes))

    # ---- nút
    def other(self):
        self.rot += 1
        if self.style.currentData() == "line1":   # một màu viền: Màu khác đổi luôn màu viền
            self._line_color = ""
        return self.apply_now()

    def outline(self):
        self._timer.stop()
        if not self._alive():
            return self.done(3)
        try:
            AS.apply(self.layer)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.thematic_dialog:ThematicDialog.outline", _td_e)
            raise
        self.done(3)

    def original(self):
        self._timer.stop()
        if self._alive():
            AS.restore(self.layer)
        self.done(2)

    def copy(self) -> str:
        if self.plan is None or not self._alive():
            return ""
        t = TH.table_tsv(self.plan, self.layer.name())
        QApplication.clipboard().setText(t)
        return t


def open_dialog(iface, layer, keep: list, field_name: str | None = None):
    from qgis.core import QgsVectorLayer

    if not isinstance(layer, QgsVectorLayer) or not layer.isSpatial():
        from .layer_need import need  # (G5)

        need(iface, "lớp vector có hình", lambda lyr: open_dialog(iface, lyr, keep, field_name))
        return None
    if layer.fields().count() == 0:
        if iface is not None:
            _tdbar(iface.messageBar()).pushWarning(
                "Forest and Parcel Toolkit", f"Lớp “{html.escape(layer.name())}” không có trường nào để tô theo.")
        return None
    d = ThematicDialog(iface, layer, field_name=field_name)
    keep.append(d)
    d.finished.connect(lambda _r: keep.remove(d) if d in keep else None)
    fit.show(d)
    return d
