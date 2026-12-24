"""Nhập ngược từ Excel / CSV để cập nhật thuộc tính lô.

Quy trình: xuất bảng ra Excel (nút Xuất Excel) → sửa trong Excel → nhập lại. Khớp dòng với lô theo fid hoặc một trường
khóa (mã lô…); khớp cột với trường theo tên / bí danh (không phân biệt hoa thường, dấu). Xem trước từng thay đổi rồi mới
ghi; ghi trong phiên sửa, một lệnh hoàn tác; ô trống mặc định bỏ qua (giữ giá trị cũ); khóa trùng trong tệp hay trong
lớp thì bỏ dòng đó và báo; trường TCVN3 ghi TCVN3; nhật ký thay đổi ghi ra Excel cạnh tệp nguồn.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import unicodedata
from dataclasses import dataclass, field

from qgis.core import Qgis, QgsFeatureRequest, QgsFields, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QAbstractItemView, QComboBox, QFormLayout, QHBoxLayout, QHeaderView, QLineEdit,
                                 QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import settings
from ..core import edit_guard as EG
from ..core import num as NUM
from ..core import safe as SAFE
from ..core import vnenc as V
from ..core import xlsxr as XR
from ..core import xlsxw as X
from ..core.log import note as _log_note
from . import attr_write as AW
from .attr_unicode import NO_GEOMETRY
from .. import i18n as I18N
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QFileDialog as _td_QFileDialog, QLabel as _td_QLabel, QMessageBox as _td_QMessageBox, QPushButton as _td_QPushButton
from ..i18n.qtx import tbar as _tdbar

TITLE = "Nhập từ Excel để cập nhật thuộc tính — Forest and Parcel Toolkit"
FID = "__fid__"
SKIP = "__skip__"
MAX_SHOW = 300
_EXPR_ORIGIN = getattr(QgsFields, "OriginExpression", None)
if _EXPR_ORIGIN is None:
    _EXPR_ORIGIN = Qgis.FieldOrigin.Expression


def norm_name(s) -> str:
    s = unicodedata.normalize("NFD", str(s or "").replace("đ", "d").replace("Đ", "D"))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").lower()
    return re.sub(r"[^0-9a-z]+", "_", s).strip("_")


def norm_key(v) -> str | None:
    if v is None or AW.is_null(v):
        return None
    if isinstance(v, bool):
        v = int(v)
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(v)).strip()).casefold()
    return s or None


def writable(layer) -> list:
    """Tên các trường ghi được (bỏ khóa chính của nguồn và trường biểu thức)."""
    pk = set(layer.primaryKeyAttributes())
    out = []
    fs = layer.fields()
    for i in range(fs.count()):
        if i in pk or fs.fieldOrigin(i) == _EXPR_ORIGIN:
            continue
        out.append(fs.at(i).name())
    return out


def auto_map(layer, headers: list) -> dict:
    """{chỉ số cột: tên trường} theo tên / bí danh trường."""
    fs = layer.fields()
    names = {}
    for f in fs:
        names.setdefault(norm_name(f.name()), f.name())
        if f.alias():
            names.setdefault(norm_name(f.alias()), f.name())
    w = set(writable(layer))
    out = {}
    for j, h in enumerate(headers):
        n = names.get(norm_name(h))
        if n and n in w:
            out[j] = n
    return out


def _decoded(v, name, tcvn):
    return V.to_unicode(v) if (isinstance(v, str) and name in tcvn) else v


def layer_index(layer, key_field: str, tcvn: set) -> dict:
    """{khóa chuẩn hóa: [fid]}; key_field = FID → theo mã đối tượng."""
    idx: dict = {}
    req = QgsFeatureRequest().setFlags(NO_GEOMETRY)
    if key_field == FID:
        req.setNoAttributes()
        for f in layer.getFeatures(req):
            idx.setdefault(str(f.id()), []).append(f.id())
        return idx
    req.setSubsetOfAttributes([key_field], layer.fields())
    for f in layer.getFeatures(req):
        k = norm_key(_decoded(f[key_field], key_field, tcvn))
        if k is not None:
            idx.setdefault(k, []).append(f.id())
    return idx


def guess_key(layer, headers: list, rows: list, tcvn: set) -> tuple[int | None, str | None]:
    """(cột khóa trong tệp, trường khóa trong lớp): cột 'fid' nếu có; không thì cặp cột ↔ trường có nhiều khóa khớp
    nhất mà khóa duy nhất trong lớp (≥ 50% dòng khớp)."""
    for j, h in enumerate(headers):
        if norm_name(h) in ("fid", "ma_doi_tuong", "feature_id"):
            return j, FID
    best = (0.0, None, None)
    for j, fname in auto_map(layer, headers).items():
        idx = layer_index(layer, fname, tcvn)
        if not idx or any(len(v) > 1 for v in idx.values()):
            continue
        keys = [norm_key(r[j]) for r in rows if j < len(r) and r[j] is not None]
        if not keys:
            continue
        rate = sum(1 for k in keys if k in idx) / len(keys)
        if rate > best[0]:
            best = (rate, j, fname)
    if best[0] >= 0.5:
        return best[1], best[2]
    return None, None


@dataclass
class Plan:
    changes: dict = field(default_factory=dict)  # {fid: {trường: giá trị ghi}}
    olds: dict = field(default_factory=dict)  # {fid: {trường: giá trị của lớp lúc xem trước}} — các ô sẽ ghi và ô khóa
    diffs: list = field(default_factory=list)  # (dòng tệp, khóa, fid, trường, cũ, mới)
    unmatched: list = field(default_factory=list)  # (dòng tệp, khóa)
    dup_file: list = field(default_factory=list)
    dup_layer: list = field(default_factory=list)
    errors: list = field(default_factory=list)  # (dòng tệp, cột, lý do)
    notes: list = field(default_factory=list)
    per_field: dict = field(default_factory=dict)
    n_rows: int = 0
    n_matched: int = 0
    n_empty_key: int = 0

    def summary(self) -> str:
        pf = ", ".join(f"{k} {v}" for k, v in sorted(self.per_field.items(), key=lambda kv: -kv[1])[:6])
        s = (f"{self.n_rows} dòng · {self.n_matched} dòng khớp lô · {len(self.changes)} lô sẽ đổi, "
             f"{len(self.diffs)} ô ({pf or 'không có ô nào khác'})")
        if self.unmatched:
            s += f" · {len(self.unmatched)} dòng không tìm thấy lô"
        if self.dup_file:
            s += f" · {len(self.dup_file)} khóa lặp trong tệp (bỏ qua)"
        if self.dup_layer:
            s += f" · {len(self.dup_layer)} khóa trùng nhiều lô (bỏ qua)"
        if self.errors:
            s += f" · {len(self.errors)} ô sai kiểu (bỏ qua)"
        if self.n_empty_key:
            s += f" · {self.n_empty_key} dòng trống khóa"
        return s


def build_plan(layer, headers: list, rows: list, key_col: int, key_field: str, mapping: dict,
               clear_empty: bool = False, first_row_no: int = 2) -> Plan:
    p = Plan(n_rows=len(rows))
    tcvn = AW.tcvn_fields(layer)
    idx = layer_index(layer, key_field, tcvn)
    fs = layer.fields()
    targets = {j: n for j, n in mapping.items() if fs.indexOf(n) >= 0}
    styles: dict = {}  # cách viết số của từng cột chữ ('comma' | 'dot' | None), xem core/num.py
    for j, name in targets.items():
        if AW.kind_of(fs.field(name)) not in ("int", "float"):
            continue
        texts = [r[j] for r in rows if j < len(r) and isinstance(r[j], str) and r[j].strip()]
        if not texts:
            continue
        styles[j] = NUM.detect_style(texts)
        amb = [t for t in texts if NUM.is_ambiguous(t)]
        if amb:
            got = AW.parse_number(amb[0], styles[j])
            how = "theo cách viết của cả cột" if styles[j] else "là số thập phân"
            p.notes.append(f"cột «{headers[j] if j < len(headers) else j}»: {len(amb)} ô viết kiểu «{amb[0].strip()}» được hiểu "
                           f"{how} (= {got:g}); nếu không đúng ý, đổi ô sang kiểu Số trong Excel")
    seen: dict = {}
    for i, r in enumerate(rows):
        k = norm_key(r[key_col] if key_col < len(r) else None)
        if k is None:
            p.n_empty_key += 1
            continue
        seen[k] = seen.get(k, 0) + 1
    dup = {k for k, n in seen.items() if n > 1}
    p.dup_file = sorted(dup)
    olds: dict = {}
    if targets:
        names = set(targets.values()) | ({key_field} if key_field != FID else set())
        req = QgsFeatureRequest().setFlags(NO_GEOMETRY)
        req.setSubsetOfAttributes(sorted(names), fs)
        for f in layer.getFeatures(req):
            olds[f.id()] = {n: f[n] for n in names}
    for i, r in enumerate(rows):
        rn = first_row_no + i
        k = norm_key(r[key_col] if key_col < len(r) else None)
        if k is None or k in dup:
            continue
        fids = idx.get(k)
        if not fids:
            p.unmatched.append((rn, r[key_col]))
            continue
        if len(fids) > 1:
            p.dup_layer.append(r[key_col])
            continue
        fid = fids[0]
        p.n_matched += 1
        for j, name in targets.items():
            v = r[j] if j < len(r) else None
            fld = fs.field(name)
            if v is None or (isinstance(v, str) and not v.strip()):
                if not clear_empty:
                    continue
                ok, nv, why = True, None, ""
            else:
                ok, nv, why = AW.convert(v, fld, styles.get(j))
            if not ok:
                if len(p.errors) < 500:
                    p.errors.append((rn, headers[j] if j < len(headers) else str(j), why))
                continue
            old = olds.get(fid, {}).get(name)
            write = nv
            cmp_new, cmp_old = nv, old
            if isinstance(nv, str) and name in tcvn:
                cmp_old = V.to_unicode(old) if isinstance(old, str) else old
                if V.looks_tcvn3(nv):  # ô đã là TCVN3 (xuất không đổi mã): ghi nguyên văn
                    cmp_new = V.to_unicode(nv)
                else:
                    write, why = AW.to_field_text(layer, name, nv, tcvn)
                    if why and len(p.notes) < 20:
                        p.notes.append(f"dòng {rn}, {name}: {why}")
            if AW.same(cmp_old, cmp_new, fld):
                continue
            p.changes.setdefault(fid, {})[name] = write
            p.olds.setdefault(fid, {} if key_field == FID else {key_field: olds[fid][key_field]})[name] = old
            p.per_field[name] = p.per_field.get(name, 0) + 1
            p.diffs.append((rn, r[key_col], fid, name, cmp_old, cmp_new))
    return p


def is_stale(layer, plan: Plan) -> bool:
    """A cell the plan would write, or the key of its lot, no longer has the value it had at the preview."""
    fs = layer.fields()
    names = sorted({n for v in plan.olds.values() for n in v})
    if any(fs.indexOf(n) < 0 for n in names):
        return True
    req = QgsFeatureRequest().setFlags(NO_GEOMETRY)
    req.setSubsetOfAttributes(names, fs)
    req.setFilterFids(list(plan.olds))
    seen = 0
    for f in layer.getFeatures(req):
        seen += 1
        if any(not AW.same(f[n], old, fs.field(n)) for n, old in plan.olds[f.id()].items()):
            return True
    return seen != len(plan.olds)


def _disp(v) -> str:
    if v is None or AW.is_null(v):
        return "(trống)"
    if hasattr(v, "toString") and not isinstance(v, str):
        try:
            return v.toString("dd/MM/yyyy")
        except TypeError:
            return v.toString()
    return str(v)


def write_log(path: str, layer, plan: Plan, source: str) -> str:
    cols = [X.Col("Dòng tệp", "i"), X.Col("Khóa", "s"), X.Col("fid", "i"), X.Col("Trường", "s"), X.Col("Giá trị cũ", "s"),
            X.Col("Giá trị mới", "s")]
    rows = [[rn, str(k), fid, n, _disp(o), _disp(nw)] for rn, k, fid, n, o, nw in plan.diffs]
    prob = [[rn, str(k), "không tìm thấy lô"] for rn, k in plan.unmatched] + \
        [["", str(k), "khóa lặp trong tệp"] for k in plan.dup_file] + \
        [["", str(k), "khóa trùng nhiều lô trong lớp"] for k in plan.dup_layer] + \
        [[rn, c, why] for rn, c, why in plan.errors]
    import os

    info = [["Lớp", layer.name()], ["Tệp nguồn", os.path.basename(str(source or "").replace("\\", "/"))],
            ["Lúc ghi", dt.datetime.now().strftime("%d/%m/%Y %H:%M:%S")],
            ["Tóm tắt", plan.summary()]]
    X.write(path, [X.Sheet("Thay đổi", cols, rows), X.Sheet("Không ghi", [X.Col("Dòng tệp", "s"), X.Col("Khóa / cột", "s"),
                                                                            X.Col("Lý do", "s")], prob),
                   X.Sheet("Thông tin", [X.Col("Mục", "s"), X.Col("Nội dung", "s")], info, filter=False)],
            title="Nhật ký nhập từ Excel", creator="Forest and Parcel Toolkit", app="QGIS · Forest and Parcel Toolkit")
    return path


CHANGED = ("Tệp Excel đã đổi trang hoặc cột từ lúc đọc. Xem lại trang, cột khóa và cột ghi vào trường rồi bấm Xem trước "
           "lần nữa.")
NOT_READ = ()              # ImportDialog._stamp after a file could not be read: differs from every _stamp()


def _names(header: list) -> list:
    """Column names of a header row; empty cells after the last name (formatted ones count in Excel) say nothing."""
    out = ["" if x is None else str(x) for x in header]
    while out and not out[-1].strip():
        out.pop()
    return out


def _stamp(path: str):
    """Tells a file that was saved again from the one that was read; None: cannot be looked at."""
    try:
        st = os.stat(path)
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


class ImportDialog(_td_QDialog):
    def __init__(self, iface, layer=None, parent=None, path: str = ""):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.iface = iface
        self.rows_all: list = []
        self.headers: list = []
        self.plan: Plan | None = None
        self._followed = None
        self._loaded, self._stamp, self._guessed = "", None, False
        self._want_commit = False
        self.setWindowTitle(TITLE)
        self.resize(1000, 700)
        lay = QVBoxLayout(self)
        intro = _td_QLabel("Sửa thuộc tính trong Excel rồi nhập lại: dòng khớp lô theo fid hoặc mã lô, cột khớp trường theo "
                       "tên. Xem trước từng ô sẽ đổi; ghi trong phiên sửa (Ctrl+Z bỏ cả đợt); ô trống mặc định giữ giá "
                       "trị cũ; nhật ký thay đổi ghi ra Excel cạnh tệp nguồn.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.layer_cb = QComboBox()
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer):
                self.layer_cb.addItem(lyr.name(), lyr.id())
        if layer is not None:
            self.layer_cb.setCurrentIndex(max(0, self.layer_cb.findData(layer.id())))
        fr = QHBoxLayout()
        self.path = QLineEdit(path)
        b = _td_QPushButton("Chọn tệp…")
        b.clicked.connect(self._pick)
        fr.addWidget(self.path, 1)
        fr.addWidget(b)
        self.sheet = QComboBox()
        self.hdr = QSpinBox()
        self.hdr.setToolTip("Dòng chứa tiêu đề cột trong trang Excel (thường là 1).")
        self.hdr.setRange(1, 50)
        self.key_col = QComboBox()
        self.key_fld = QComboBox()
        self.clear_empty = _td_QCheckBox("Ô trống trong tệp thì XÓA giá trị của lô (mặc định: giữ giá trị cũ)")
        self.commit = _td_QCheckBox("Lưu lớp ngay sau khi ghi")
        self.log = _td_QCheckBox("Ghi nhật ký thay đổi (Excel) cạnh tệp nguồn")
        self.log.setChecked(True)
        form.addRow("Lớp", self.layer_cb)
        form.addRow("Tệp Excel / CSV", fr)
        form.addRow("Trang tính", self.sheet)
        form.addRow("Dòng tiêu đề", self.hdr)
        kr = QHBoxLayout()
        kr.addWidget(_td_QLabel("cột trong tệp"))
        kr.addWidget(self.key_col, 1)
        kr.addWidget(_td_QLabel("↔ trường của lớp"))
        kr.addWidget(self.key_fld, 1)
        form.addRow("Khớp lô theo", kr)
        form.addRow("", self.clear_empty)
        lay.addLayout(form)
        self.map_tbl = QTableWidget(0, 3)
        self.map_tbl.setHorizontalHeaderLabels(["Cột trong tệp", "Ghi vào trường", "Ví dụ"])
        self.map_tbl.verticalHeader().setVisible(False)
        self.map_tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.map_tbl.setMaximumHeight(200)
        self.map_tbl.setColumnWidth(0, 180)
        self.map_tbl.setColumnWidth(1, 200)
        lay.addWidget(self.map_tbl)
        self.diff_tbl = QTableWidget(0, 5)
        self.diff_tbl.setHorizontalHeaderLabels(["Dòng", "Khóa", "Trường", "Giá trị cũ", "Giá trị mới"])
        self.diff_tbl.verticalHeader().setVisible(False)
        self.diff_tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.diff_tbl.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.diff_tbl, 1)
        self.summary = _td_QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)      # names of fields, cells of the file
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        bb = QHBoxLayout()
        bb.addWidget(self.commit)
        bb.addWidget(self.log)
        bb.addStretch(1)
        self.b_prev = _td_QPushButton("Xem trước")
        self.b_apply = _td_QPushButton("Ghi vào lớp")
        self.b_apply.setEnabled(False)
        bc = _td_QPushButton("Đóng")
        for x in (self.b_prev, self.b_apply, bc):
            bb.addWidget(x)
        lay.addLayout(bb)
        self.b_prev.clicked.connect(self.preview)
        self.b_apply.clicked.connect(self.apply)
        bc.clicked.connect(self.reject)
        self.sheet.currentIndexChanged.connect(self._load)
        self.hdr.valueChanged.connect(self._apply_header)
        self.layer_cb.currentIndexChanged.connect(self._apply_header)
        self.layer_cb.currentIndexChanged.connect(self._follow)
        self.commit.toggled.connect(lambda b: setattr(self, "_want_commit", bool(b)))
        self.key_col.currentIndexChanged.connect(self._stale)
        self.key_fld.currentIndexChanged.connect(self._stale)
        self.clear_empty.toggled.connect(self._stale)
        self.path.textChanged.connect(self._stale)
        self._follow()
        if path:
            self._open(path)

    def layer(self):
        return QgsProject.instance().mapLayer(self.layer_cb.currentData() or "")

    def _stale(self, *_a) -> None:
        self.b_apply.setEnabled(False)

    def _follow(self, *_a) -> None:
        """Follow the edit state of the chosen layer (box “Lưu lớp ngay sau khi ghi”)."""
        old, self._followed = self._followed, self.layer()
        for lyr, on in ((old, False), (self._followed, True)):
            if lyr is None:
                continue
            for name in ("editingStarted", "editingStopped", "layerModified", "afterCommitChanges"):
                try:
                    sig = getattr(lyr, name)
                    (sig.connect if on else sig.disconnect)(self._edit_state)
                except (TypeError, RuntimeError) as e:       # the layer was removed
                    _log_note("ui.table_import:_follow", e)
        self._edit_state()

    def _edit_state(self, *_a) -> None:
        """Saving also saves every other edit of the layer: not offered while there are unsaved ones."""
        lyr = self.layer()
        pending = lyr is not None and lyr.isEditable() and lyr.isModified()
        self.commit.blockSignals(True)
        self.commit.setEnabled(not pending)
        self.commit.setChecked(self._want_commit and not pending)
        self.commit.setToolTip("Lớp đang có thay đổi chưa lưu: plugin chỉ ghi vào phiên sửa (một lệnh hoàn tác), không Lưu "
                               "hộ — Lưu cùng lúc sẽ lưu cả các thay đổi kia. Bạn xem rồi bấm Lưu lớp." if pending else "")
        self.commit.blockSignals(False)

    def _pick(self) -> None:
        d = os.path.dirname(self.path.text()) or settings.get("import_dir", "") or os.path.expanduser("~")
        p, _f = _td_QFileDialog.getOpenFileName(self, "Chọn tệp Excel / CSV", d, "Bảng tính (*.xlsx *.csv *.txt)")
        if p:
            settings.put("import_dir", os.path.dirname(p))
            self._open(p)

    def _forget(self) -> None:
        """Another file or sheet: if it cannot be read, the rows of the one before must not be written under its name."""
        self.plan = None
        self._stale()
        self.rows_all, self.headers = [], []
        self.map_tbl.setRowCount(0)
        self.diff_tbl.setRowCount(0)
        self.summary.setText("")

    def _open(self, p: str) -> None:
        self._forget()
        self._loaded = p
        self.path.setText(p)
        try:
            names = XR.sheet_names(p)
        except Exception as e:  # noqa: BLE001
            self._stamp = NOT_READ
            _td_QMessageBox.warning(self, TITLE, f"Không đọc được tệp:\n{e}\n(Tệp .xls cũ: mở bằng Excel rồi lưu thành .xlsx.)")
            return
        self._fill_sheets(names, 0)
        self._load()

    def _fill_sheets(self, names: list, i: int) -> None:
        self.sheet.blockSignals(True)
        self.sheet.clear()
        for n in names:
            self.sheet.addItem(n)
        self.sheet.setCurrentIndex(i)
        self.sheet.blockSignals(False)

    def _sheet_index(self, p: str) -> int:
        """Place of the chosen sheet in the file as it is now, -1: no longer there. Sheets can be added, moved or renamed in
        Excel while this dialog is open; the box then shows the new list."""
        names, now, i = XR.sheet_names(p), self.sheet.currentText(), self.sheet.currentIndex()
        if names[i:i + 1] != [now]:
            i = names.index(now) if now in names else -1
        if names != [self.sheet.itemText(k) for k in range(self.sheet.count())]:
            self._fill_sheets(names, max(0, i))
        return i

    def _load(self, *_a) -> None:
        p = self.path.text().strip()
        self._forget()
        self._loaded, self._stamp = p, _stamp(p)
        if not p:
            return
        try:
            i = self._sheet_index(p)
            self.rows_all = XR.read_table(p, max(0, i))
        except Exception as e:  # noqa: BLE001
            self._stamp = NOT_READ
            _td_QMessageBox.warning(self, TITLE, f"Không đọc được trang:\n{e}")
            return
        self.hdr.blockSignals(True)
        self.hdr.setValue(XR.header_row(self.rows_all) + 1)
        self.hdr.blockSignals(False)
        self._apply_header()
        if i < 0:                                 # the sheet picked in the box is gone: the first one is shown instead
            _td_QMessageBox.information(self, TITLE, CHANGED)

    def _reread(self, p: str) -> bool:
        """The same file, saved again. True: new rows of the same sheet under the same header — the key and the columns the
        user has matched stay. False: nothing may be previewed yet, the user has to look at the sheet or the matching."""
        try:
            stamp = _stamp(p)
            i = self._sheet_index(p)
            rows = XR.read_table(p, i) if i >= 0 else []
        except Exception as e:  # noqa: BLE001
            self._stamp, self.plan = NOT_READ, None
            self._stale()
            _td_QMessageBox.warning(self, TITLE, f"Không đọc được tệp:\n{e}\n(Tệp .xls cũ: mở bằng Excel rồi lưu thành .xlsx.)")
            return False
        h = self.hdr.value() - 1
        if self.headers and h < len(rows) and _names(rows[h]) == _names(self.headers):
            self.rows_all, self._stamp = rows, stamp
            return True
        self._load()
        if self._stamp != NOT_READ:
            _td_QMessageBox.information(self, TITLE, CHANGED)
        return False

    def _apply_header(self, *_a) -> None:
        self.plan = None
        self._stale()
        lyr = self.layer()
        h = self.hdr.value() - 1
        if lyr is None or not self.rows_all or h >= len(self.rows_all):
            return
        self.headers = [("" if x is None else str(x)) for x in self.rows_all[h]]
        data = self.rows_all[h + 1:]
        tcvn = AW.tcvn_fields(lyr)
        kc, kf = guess_key(lyr, self.headers, data, tcvn)
        self._guessed = kc is not None
        self.key_col.clear()
        for j, x in enumerate(self.headers):
            self.key_col.addItem(x or f"(cột {j + 1})", j)
        self.key_fld.clear()
        self.key_fld.addItem("fid (mã đối tượng)", FID)
        for f in lyr.fields():
            self.key_fld.addItem(f.name(), f.name())
        if kc is not None:
            self.key_col.setCurrentIndex(self.key_col.findData(kc))
            self.key_fld.setCurrentIndex(self.key_fld.findData(kf))
        mp = auto_map(lyr, self.headers)
        w = writable(lyr)
        self.map_tbl.setRowCount(len(self.headers))
        for j, x in enumerate(self.headers):
            self.map_tbl.setItem(j, 0, QTableWidgetItem(x) if x else I18N.uitem(QTableWidgetItem(f"(cột {j + 1})")))
            cb = QComboBox()
            cb.addItem("(bỏ qua)", SKIP)
            for n in w:
                cb.addItem(n, n)
            if j in mp and j != kc:
                cb.setCurrentIndex(cb.findData(mp[j]))
            cb.currentIndexChanged.connect(self._stale)
            self.map_tbl.setCellWidget(j, 1, cb)
            ex = next((r[j] for r in data[:50] if j < len(r) and r[j] is not None), "")
            self.map_tbl.setItem(j, 2, QTableWidgetItem(str(ex)))
        self.summary.setText(f"{len(data)} dòng dữ liệu · {len(mp)} cột khớp tên trường" +
                             ("" if kc is not None else " · chưa đoán được cột khóa: chọn ở ô “Khớp lô theo”."))

    def mapping(self) -> dict:
        out = {}
        for j in range(self.map_tbl.rowCount()):
            cb = self.map_tbl.cellWidget(j, 1)
            if cb is not None and cb.currentData() not in (SKIP, None) and j != self.key_col.currentData():
                out[j] = cb.currentData()
        return out

    def preview(self) -> None:
        p = self.path.text().strip()
        if not p:                                 # the box was emptied: nothing of the file before may be written
            self._forget()
            self._loaded = p
        elif p != self._loaded:                   # typed by hand: not the rows of the file loaded before
            self._open(p)
            if not self._guessed:                 # the summary says so: the user has to choose the key first
                return
        elif self._stamp != _stamp(p) and not self._reread(p):            # corrected in Excel and saved since it was read
            return
        lyr = self.layer()
        if lyr is None or not self.headers:
            return
        if self.hdr.value() > len(self.rows_all):       # the matching shown is of another header row, perhaps of another layer
            self.diff_tbl.setRowCount(0)
            self.summary.setText("0 dòng dữ liệu · 0 cột khớp tên trường")
            return
        if self.key_col.currentData() is None:
            _td_QMessageBox.information(self, TITLE, "Chọn cột khóa để khớp dòng với lô.")
            return
        mp = self.mapping()
        if not mp:
            _td_QMessageBox.information(self, TITLE, "Chưa có cột nào được ghi vào trường (cột “Ghi vào trường”).")
            return
        h = self.hdr.value() - 1
        data = self.rows_all[h + 1:]
        self.plan = build_plan(lyr, self.headers, data, int(self.key_col.currentData()), self.key_fld.currentData(), mp,
                               self.clear_empty.isChecked(), first_row_no=h + 2)
        d = self.plan.diffs[:MAX_SHOW]
        self.diff_tbl.setRowCount(len(d))
        for i, (rn, k, _fid, n, o, nw) in enumerate(d):
            for c, v in enumerate((str(rn), str(k), n, _disp(o), _disp(nw))):
                it = QTableWidgetItem(v)
                if c == 4:
                    it.setForeground(Qt.GlobalColor.darkGreen)
                self.diff_tbl.setItem(i, c, it)
        s = self.plan.summary()
        if len(self.plan.diffs) > MAX_SHOW:
            s += f" Bảng hiện {MAX_SHOW} ô đầu; nhật ký Excel ghi đủ."
        self.summary.setText(s)
        self.b_apply.setEnabled(bool(self.plan.changes))

    def apply(self) -> None:
        lyr = self.layer()
        if lyr is None or self.plan is None or not self.plan.changes:
            return
        if is_stale(lyr, self.plan):
            self._stale()
            _td_QMessageBox.warning(self, TITLE, "Dữ liệu của lớp đã đổi từ lúc xem trước. Bấm Xem trước rồi ghi lại.")
            return
        self._edit_state()
        commit = self.commit.isChecked()
        others = commit and any(o.isEditable() and o.isModified() for o in EG.same_source_layers(lyr))
        n, errors = AW.apply_changes(lyr, self.plan.changes, [], "Nhập từ Excel", commit and not others)
        msg = f"Đã ghi {n} ô cho {len(self.plan.changes)} lô."
        if others:
            msg += (" Một lớp khác đọc cùng tệp đang có thay đổi chưa lưu: plugin không tự Lưu để tránh lỗi lưu “feature "
                    "not found”. Kết quả nằm trong phiên sửa — bạn xem rồi Lưu.")
        elif not commit:
            msg += " Lớp đang ở chế độ sửa: kiểm tra rồi bấm Lưu (hoặc Ctrl+Z để bỏ cả đợt)."
        if self.log.isChecked() and n:
            stem = os.path.splitext(self.path.text())[0]
            lp = f"{stem}_nhat_ky_nhap_{dt.datetime.now():%Y%m%d_%H%M%S}.xlsx"
            try:
                write_log(lp, lyr, self.plan, self.path.text())
                msg += f" Nhật ký: {os.path.basename(lp)}"
                self.log_path = lp
            except OSError as e:
                msg += f" (không ghi được nhật ký: {e})"
        if self.plan.notes:
            msg += "\n" + "\n".join(self.plan.notes)
        if errors:
            msg += "\nLỗi: " + "; ".join(errors[:5])
        self.summary.setText(msg)
        if self.iface is not None:
            _tdbar(self.iface.messageBar()).pushMessage("Forest and Parcel Toolkit", SAFE.esc(msg.split("\n")[0]), duration=8)
        self.b_apply.setEnabled(False)
