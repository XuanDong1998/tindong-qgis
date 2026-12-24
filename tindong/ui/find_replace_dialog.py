"""Tìm và thay trong trường: sửa hàng loạt một chuỗi trong một hoặc nhiều trường chữ, XEM TRƯỚC từng ô sẽ
đổi rồi mới ghi. Ghi trong phiên sửa của QGIS, một bước hoàn tác (Ctrl+Z); không tự lưu.

- Tìm: phân biệt hoa thường / bỏ dấu khi tìm / khớp cả ô hoặc một phần / biểu thức chính quy / chỉ các lô đang chọn.
- Dọn nhanh (không cần gõ): bỏ khoảng trắng thừa, CHỮ HOA, chữ thường, Hoa Đầu Từ, chuẩn hóa dấu.
- Cột chữ TCVN3 / VNI: giải mã về Unicode, thay, mã hóa lại đúng dạng của cột; ô mã hóa lại không khớp thì bỏ qua, liệt kê.
Lõi: core/find_replace.py. Quét từng đợt (ui/dlg490.Stepper) nên QGIS không đứng; có nút Dừng."""
from __future__ import annotations

import unicodedata

from qgis.core import QgsFeatureRequest
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QGridLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

from .. import settings as S
from ..core import find_replace as FR
from ..core import safe as K
from ..core import vnconv as VC
from ..core.log import note as _log_note
from . import attr_write as AW
from . import dlg490 as D
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QLabel as _td_QLabel, QPushButton as _td_QPushButton

TITLE = "Tìm và thay trong trường — Forest and Parcel Toolkit"
HEAD = ["Lô (fid)", "Trường", "Giá trị cũ", "Giá trị mới", "Ghi chú"]
_open: dict = {}


def text_fields(layer) -> list:
    return [f.name() for f in layer.fields() if AW.kind_of(f) == "text"]


def codecs_for(layer, names: list) -> dict:
    """tên trường → 'tcvn3' | 'vni' | '' (theo mẫu dữ liệu của cột)."""
    out = {n: "" for n in names}
    tcvn = AW.tcvn_fields(layer)
    rest = []
    for n in names:
        if n in tcvn:
            out[n] = "tcvn3"
        else:
            rest.append(n)
    if rest:
        idx = [layer.fields().indexOf(n) for n in rest]
        req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(idx).setLimit(300)
        vals = {n: [] for n in rest}
        for ft in layer.getFeatures(req):
            for n, i in zip(rest, idx):
                v = ft.attribute(i)
                if isinstance(v, str) and v:
                    vals[n].append(v)
        for n in rest:
            try:
                d = VC.detect(vals[n])
                if d.get("enc") == "vni" and d.get("conf", 0) >= 0.6 and d.get("n", 0) >= 3:
                    out[n] = "vni"
            except Exception as e:  # noqa: BLE001
                _log_note("ui.find_replace_dialog:codecs_for", e)
    return out


def coders(layer, names: list):
    """(decode, encode) cho core/find_replace.plan theo bảng mã từng cột; kiểm độ dài trường."""
    enc = codecs_for(layer, names)
    tcvn = {n for n, e in enc.items() if e == "tcvn3"}
    length = {f.name(): f.length() for f in layer.fields()}

    def decode(name, v):
        if enc.get(name) == "tcvn3":
            return AW.decode_text(v, name, tcvn)
        if enc.get(name) == "vni":
            return VC.to_unicode_from(v, "vni")
        return v

    def encode(name, u):
        value, note = u, ""
        if enc.get(name) == "tcvn3":
            value, note = AW.to_field_text(layer, name, u, tcvn)
        elif enc.get(name) == "vni":
            value = VC.from_unicode_to(u, "vni")
            if VC.to_unicode_from(value, "vni") != unicodedata.normalize("NFC", u):
                note = "không mã hóa lại sang VNI được"
        n = length.get(name) or 0
        if not note and 0 < n < 255 and isinstance(value, str) and len(value) > n:
            note = f"dài {len(value)} ký tự, trường chỉ chứa {n}"
        return value, note
    return decode, encode, enc


def scan(layer, names: list, fn, only_selected: bool = False, stepper=None, limit: int | None = None) -> list:
    """Duyệt lớp (không đọc hình), trả [core.find_replace.Change]."""
    names = [n for n in names if layer.fields().indexOf(n) >= 0]
    if not names:
        return []
    decode, encode, _enc = coders(layer, names)
    idx = [layer.fields().indexOf(n) for n in names]
    req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(idx)
    if only_selected:
        req.setFilterFids(list(layer.selectedFeatureIds()))

    def rows():
        for ft in layer.getFeatures(req):
            yield ft.id(), {n: ft.attribute(i) for n, i in zip(names, idx)}
    return FR.plan(rows(), names, fn, decode, encode, tick=stepper.tick if stepper is not None else None, limit=limit)


def apply(layer, changes: list, parent=None, command: str = "Tìm và thay trong trường") -> tuple:
    """Ghi các ô không có ghi chú lỗi. Trả (số ô đã ghi, lỗi)."""
    todo: dict = {}
    for c in changes:
        if not c.note:
            todo.setdefault(c.fid, {})[c.field] = c.value
    if not todo:
        return 0, []
    return D.write_cells(layer, todo, command, parent)


class FindReplaceDialog(_td_QDialog):
    def __init__(self, iface, layer=None, parent=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.iface = iface
        self.setObjectName("td_findrep490")
        self.setWindowTitle(TITLE)
        self.changes: list = []
        self.stepper = None
        v = QVBoxLayout(self)
        note = _td_QLabel("Sửa hàng loạt một chuỗi trong các trường chữ. Bấm <b>Xem trước</b> để thấy từng ô sẽ đổi; bấm "
                      "<b>Áp dụng</b> mới ghi vào lớp (một bước hoàn tác, chưa lưu — bạn xem lại rồi bấm Lưu của QGIS).")
        note.setWordWrap(True)
        v.addWidget(note)
        g = QGridLayout()
        self.cb_layer = D.LayerCombo(iface, self, spatial=False)
        if layer is not None:
            self.cb_layer.set_layer(layer)
        g.addWidget(_td_QLabel("Lớp"), 0, 0)
        g.addWidget(self.cb_layer, 0, 1, 1, 3)
        g.addWidget(_td_QLabel("Trường chữ"), 1, 0, Qt.AlignmentFlag.AlignTop)
        self.lst = QListWidget()
        self.lst.setMaximumHeight(110)
        g.addWidget(self.lst, 1, 1, 1, 3)
        self.ed_find = QLineEdit()
        self.ed_repl = QLineEdit()
        g.addWidget(_td_QLabel("Tìm"), 2, 0)
        g.addWidget(self.ed_find, 2, 1, 1, 3)
        g.addWidget(_td_QLabel("Thay bằng"), 3, 0)
        g.addWidget(self.ed_repl, 3, 1, 1, 3)
        self.ck_case = _td_QCheckBox("Phân biệt hoa thường")
        self.ck_marks = _td_QCheckBox("Bỏ dấu khi tìm")
        self.ck_whole = _td_QCheckBox("Khớp cả ô")
        self.ck_regex = _td_QCheckBox("Biểu thức chính quy")
        self.ck_sel = _td_QCheckBox("Chỉ các lô đang chọn")
        o = S.json_get("findrep490_opts", {})
        self.ck_case.setChecked(bool(o.get("case")))
        self.ck_marks.setChecked(bool(o.get("marks", True)))
        self.ck_whole.setChecked(bool(o.get("whole")))
        r = QHBoxLayout()
        for w in (self.ck_case, self.ck_marks, self.ck_whole, self.ck_regex, self.ck_sel):
            r.addWidget(w)
        r.addStretch(1)
        g.addLayout(r, 4, 0, 1, 4)
        v.addLayout(g)
        self.ck_regex.toggled.connect(lambda on: (self.ck_marks.setEnabled(not on), on and self.ck_marks.setChecked(False)))
        q = QHBoxLayout()
        q.addWidget(_td_QLabel("Dọn nhanh:"))
        self.tidy_btns = {}
        for mode, text in FR.TIDY.items():
            b = _td_QPushButton(text)
            b.setToolTip("Xem trước kết quả dọn trên các trường đã tích (chưa ghi)")
            b.clicked.connect(lambda _c=False, m=mode: self.preview(tidy=m))
            q.addWidget(b)
            self.tidy_btns[mode] = b
        q.addStretch(1)
        v.addLayout(q)
        self.tbl = D.make_table(HEAD, self)
        v.addWidget(self.tbl, 1)
        self.status = _td_QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        v.addWidget(self.status)
        b = QHBoxLayout()
        self.b_prev = _td_QPushButton("Xem trước")
        self.b_apply = _td_QPushButton("Áp dụng")
        self.b_stop = _td_QPushButton("Dừng")
        self.b_xlsx = _td_QPushButton("Xuất bảng ra Excel…")
        b_close = _td_QPushButton("Đóng")
        for w in (self.b_prev, self.b_apply, self.b_stop, self.b_xlsx):
            b.addWidget(w)
        b.addStretch(1)
        b.addWidget(b_close)
        v.addLayout(b)
        self.b_apply.setEnabled(False)
        self.b_stop.setEnabled(False)
        self.b_xlsx.setEnabled(False)
        self.b_prev.clicked.connect(lambda _c=False: self.preview())
        self.b_apply.clicked.connect(lambda _c=False: self.apply())
        self.b_stop.clicked.connect(lambda _c=False: self.stepper.cancel() if self.stepper else None)
        self.b_xlsx.clicked.connect(lambda _c=False: self.export())
        b_close.clicked.connect(self.close)
        self.cb_layer.currentIndexChanged.connect(lambda _i: self.load_fields())
        self.resize(820, 600)
        self.load_fields()

    # ---------------------------------------------------------------- lớp, trường
    def layer(self):
        return self.cb_layer.layer()

    def load_fields(self, checked: list | None = None):
        self.lst.clear()
        self.changes = []
        self.tbl.setRowCount(0)
        self.b_apply.setEnabled(False)
        lyr = self.layer()
        if lyr is None:
            self.status.setText("Chưa có lớp vector nào trong dự án.")
            return
        names = text_fields(lyr)
        keep = set(checked if checked is not None else S.json_get("findrep490_fields", {}).get(lyr.name(), []))
        for n in names:
            it = QListWidgetItem(n)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if n in keep else Qt.CheckState.Unchecked)
            self.lst.addItem(it)
        self.ck_sel.setText(f"Chỉ các lô đang chọn ({lyr.selectedFeatureCount()})")
        self.ck_sel.setEnabled(lyr.selectedFeatureCount() > 0)
        self.status.setText(f"{len(names)} trường chữ. Tích trường cần sửa, nhập chữ cần tìm rồi bấm Xem trước.")

    def fields(self) -> list:
        return [self.lst.item(i).text() for i in range(self.lst.count())
                if self.lst.item(i).checkState() == Qt.CheckState.Checked]

    def set_fields(self, names: list):
        for i in range(self.lst.count()):
            it = self.lst.item(i)
            it.setCheckState(Qt.CheckState.Checked if it.text() in names else Qt.CheckState.Unchecked)

    # ---------------------------------------------------------------- xem trước, ghi
    def _busy(self, on: bool):
        for w in (self.b_prev, self.b_xlsx, self.cb_layer, self.lst, *self.tidy_btns.values()):
            w.setEnabled(not on)
        self.b_stop.setEnabled(on)
        if on:
            self.b_apply.setEnabled(False)

    def preview(self, tidy: str | None = None) -> list:
        lyr = self.layer()
        names = self.fields()
        self.changes = []
        self.tbl.setRowCount(0)
        self.b_apply.setEnabled(False)
        if lyr is None or not names:
            self.status.setText("Tích ít nhất một trường chữ.")
            return []
        try:
            fn = FR.tidy(tidy) if tidy else FR.make(self.ed_find.text(), self.ed_repl.text(), self.ck_case.isChecked(),
                                                    self.ck_marks.isChecked() and not self.ck_regex.isChecked(),
                                                    self.ck_whole.isChecked(), self.ck_regex.isChecked())
        except ValueError as e:
            self.status.setText(str(e))
            return []
        self.stepper = D.Stepper()
        self._busy(True)
        self.status.setText("Đang quét…")
        try:
            self.changes = scan(lyr, names, fn, self.ck_sel.isChecked() and self.ck_sel.isEnabled(), self.stepper)
        finally:
            self._busy(False)
        stopped = self.stepper.cancelled
        self.command = "Dọn chữ: " + FR.TIDY[tidy] if tidy else "Tìm và thay trong trường"
        ok = [c for c in self.changes if not c.note]
        bad = len(self.changes) - len(ok)
        D.fill_table(self.tbl, [[c.fid, c.field, c.old, c.new, c.note] for c in self.changes])
        more = f" (bảng hiện 500 ô đầu trong {len(self.changes):,})".replace(",", ".") if len(self.changes) > 500 else ""
        self.status.setText((f"Sẽ đổi {len(ok):,} ô ở {len({c.fid for c in ok}):,} lô".replace(",", ".") + more
                             + (f"; {bad} ô bỏ qua (xem cột Ghi chú)" if bad else "")
                             + (" — ĐÃ DỪNG GIỮA CHỪNG, chưa quét hết lớp" if stopped else "")
                             + ". Chưa ghi gì vào lớp.") if self.changes else
                            ("Đã dừng." if stopped else "Không có ô nào khớp."))
        self.b_apply.setEnabled(bool(ok) and not stopped)
        self.b_xlsx.setEnabled(bool(self.changes))
        S.json_put("findrep490_opts", {"case": self.ck_case.isChecked(), "marks": self.ck_marks.isChecked(),
                                       "whole": self.ck_whole.isChecked()})
        return self.changes

    def apply(self) -> int:
        lyr = self.layer()
        if lyr is None or not self.changes:
            return 0
        n, errs = apply(lyr, self.changes, self, getattr(self, "command", "Tìm và thay trong trường"))
        if errs:
            self.status.setText("Chưa ghi được: " + "; ".join(errs[:3]))
            return 0
        d = S.json_get("findrep490_fields", {})
        d[lyr.name()] = self.fields()
        S.json_put("findrep490_fields", dict(list(d.items())[-40:]))
        msg = f"Đã đổi {n:,} ô của “{lyr.name()}” (một bước hoàn tác — Ctrl+Z để bỏ; chưa lưu).".replace(",", ".")
        self.status.setText(msg)
        D.push(self.iface, K.esc(msg), "ok")     # the message bar draws HTML
        self.changes = []
        self.b_apply.setEnabled(False)
        return n

    def export(self) -> str:
        if not self.changes:
            return ""
        try:
            return D.save_xlsx(self, "tim_va_thay_xem_truoc.xlsx", HEAD,
                               [[c.fid, c.field, c.old, c.new, c.note] for c in self.changes], "Tìm và thay — xem trước")
        except Exception as e:  # noqa: BLE001
            _log_note("ui.find_replace_dialog:export", e)
            self.status.setText(f"Chưa xuất được: {e}")
            return ""

    def closeEvent(self, ev):
        if self.stepper is not None:
            self.stepper.cancel()
        _open.pop("dlg", None)
        super().closeEvent(ev)


def open_dialog(iface, layer=None):
    from . import fit

    d = _open.get("dlg")
    if d is not None:
        try:
            if layer is not None:
                d.cb_layer.set_layer(layer)
            d.raise_()
            d.activateWindow()
            return d
        except RuntimeError:
            _open.pop("dlg", None)
    d = _open["dlg"] = FindReplaceDialog(iface, D.active_vector(iface, layer))
    fit.show(d)
    return d
