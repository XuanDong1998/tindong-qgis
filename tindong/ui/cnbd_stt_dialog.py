"""Ba hộp thuộc tính lô: Cập nhật CNBD (thêm a/b/c mã trùng), Đánh STT_moi theo STT và CNBD, Kiểm tra vượt
diện tích bìa đỏ. Lõi tính toán: core/cnbd_stt.py.

Một khung chung cho cả ba hộp:
- tab Cài đặt (chọn lớp, trường — tự khớp tên gợi ý, nhớ lựa chọn theo cấu trúc lớp) / tab Xem trước (bảng ảo chịu
  được hàng trăm nghìn dòng, chỉ hiện dòng thay đổi, bấm dòng → phóng tới lô, không đổi vùng chọn);
- “Chỉ xử lý đối tượng đang chọn”; thanh tiến trình; thống kê (tổng / sẽ đổi / bỏ qua);
- OK chỉ bật sau khi Tải xem trước và tự tắt khi cài đặt, dữ liệu hoặc vùng chọn đổi (xem trước đã cũ); Hủy không đổi dữ
  liệu (đang ghi thì dừng và trả giá trị cũ); hộp có nút thu nhỏ / phóng to, nhớ kích thước và vị trí.
Ghi trong phiên sửa của QGIS (startEditing, MỘT lệnh hoàn tác, không ghi thẳng qua nguồn dữ liệu). Tự Lưu chỉ khi lớp
chưa có thay đổi nào khác chưa lưu (commitChanges lưu cả phần đó). Sau khi ghi: nhật ký .csv và nút Khôi phục giá trị cũ
trên thanh thông báo (chỉ trả các ô chưa bị sửa tiếp)."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import os
import re

from qgis.core import Qgis, QgsFeatureRequest, QgsField, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QAbstractTableModel, QModelIndex, Qt
from qgis.PyQt.QtGui import QBrush, QColor
from qgis.PyQt.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QComboBox, QDialogButtonBox,
                                 QFormLayout, QHBoxLayout, QHeaderView, QProgressBar, QScrollArea, QSpinBox, QTableView,
                                 QTabWidget, QVBoxLayout, QWidget)

from .. import settings as S
from ..compat import T_INT, T_STR, ival
from ..core import cnbd_stt as C
from ..core import safe as SAFE
from ..core.log import note as _log_note
from . import attr_write as AW
from . import fit
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QLabel as _td_QLabel, QMessageBox as _td_QMessageBox, QPushButton as _td_QPushButton, QRadioButton as _td_QRadioButton
from ..i18n.qtx import tbar as _tdbar

try:
    NO_GEOM = Qgis.FeatureRequestFlag.NoGeometry
except AttributeError:  # QGIS < 3.36
    NO_GEOM = QgsFeatureRequest.Flag.NoGeometry

APP = "Forest and Parcel Toolkit"
NONE = "(không)"
WHOLE = "(toàn lớp)"
CHUNK = 500
LOG_SUB = "NhatKy"
_open: dict = {}          # kind → hộp đang mở (mỗi chức năng một hộp)


# ---------------------------------------------------------------- tiện ích lớp
def vector_layers() -> list:
    out = [lyr for lyr in QgsProject.instance().mapLayers().values()
           if isinstance(lyr, QgsVectorLayer) and lyr.isValid()]
    return sorted(out, key=lambda lyr: lyr.name().lower())


def _null(v):
    return None if AW.is_null(v) else v


def read_features(layer, names: list, geom: bool = False, fids=None, progress=None) -> list:
    """[(fid, [giá trị theo names], hình|None)]; tên rỗng → None. Không đọc hình trừ khi geom."""
    flds = layer.fields()
    idx = [flds.indexOf(n) if n else -1 for n in names]
    req = QgsFeatureRequest()
    if not geom:
        req.setFlags(NO_GEOM)
    req.setSubsetOfAttributes(sorted({i for i in idx if i >= 0}))
    if fids is not None:
        req.setFilterFids(list(fids))
    out = []
    total = max(1, layer.featureCount())
    for k, f in enumerate(layer.getFeatures(req)):
        out.append((f.id(), [(_null(f.attribute(i)) if i >= 0 else None) for i in idx],
                    f.geometry() if geom else None))
        if progress is not None and k % 2000 == 0:
            progress(k, total)
    return out


def same_value(a, b) -> bool:
    if C.is_blank(a) and C.is_blank(b):
        return True
    x, y = C.number_of(a), C.number_of(b)
    if x is not None and y is not None and not isinstance(a, str) and not isinstance(b, str):
        return abs(x - y) <= 1e-9 * max(1.0, abs(x))
    return C.text_of(a) == C.text_of(b)


def write_values(layer, fname: str, items: list, title: str, commit: bool, new_field=None, progress=None,
                 cancelled=None) -> dict:
    """items: [(fid, giá trị mới, giá trị cũ)] → ghi vào trường fname trong MỘT lệnh hoàn tác của phiên sửa.

    Lớp chưa ở chế độ sửa thì mở; commit → Lưu (lớp đang sửa sẵn thì Lưu mà vẫn giữ chế độ sửa). Lỗi / Hủy giữa chừng →
    bỏ cả lệnh (dữ liệu về như cũ). Trả {'written', 'errors', 'committed', 'cancelled', 'started'}."""
    res = {"written": 0, "errors": [], "committed": False, "cancelled": False, "started": False}
    was_editable = layer.isEditable()
    if not was_editable:
        if not layer.startEditing():
            res["errors"].append("Lớp không cho sửa (chỉ đọc hoặc nguồn dữ liệu không hỗ trợ ghi).")
            return res
        res["started"] = True
    layer.beginEditCommand(f"{APP}: {title}")
    ok = False
    try:
        idx = layer.fields().indexOf(fname)
        if idx < 0 and new_field is not None:
            if not layer.addAttribute(QgsField(new_field)):
                raise RuntimeError(f"Không thêm được trường {fname} (nguồn dữ liệu không cho thêm trường?)")
            idx = layer.fields().indexOf(fname)
        if idx < 0:
            raise RuntimeError(f"Lớp không có trường {fname}")
        n = len(items)
        for k, (fid, new, old) in enumerate(items):
            if layer.changeAttributeValues(fid, {idx: new}, {idx: old}):
                res["written"] += 1
            elif len(res["errors"]) < 20:
                res["errors"].append(f"FID {fid}: QGIS không nhận giá trị «{new}»")
            if (k + 1) % CHUNK == 0:
                if progress is not None:
                    progress(k + 1, n)
                QApplication.processEvents()
                if cancelled is not None and cancelled():
                    res["cancelled"] = True
                    break
        ok = not res["cancelled"]
    except Exception as e:  # noqa: BLE001 — mọi lỗi giữa chừng: bỏ cả lệnh hoàn tác, báo lỗi
        res["errors"].append(str(e))
        _log_note("ui.cnbd_stt_dialog:write_values", e)
    if not ok:
        layer.destroyEditCommand()
        if res["started"]:
            layer.rollBack()
        res["written"] = 0
        return res
    layer.endEditCommand()
    if commit:
        if layer.commitChanges(not was_editable):
            res["committed"] = True
        else:
            res["errors"] += [str(e) for e in layer.commitErrors()][:20]
    layer.triggerRepaint()
    return res


def _safe(text: str) -> str:
    return re.sub(r"[^0-9A-Za-zÀ-ỹ._-]+", "_", str(text or "lop")).strip("_")[:60] or "lop"


def write_log(layer, kind: str, fname: str, items: list, committed: bool) -> str:
    """Nhật ký .csv (UTF-8 có BOM, mở đúng tiếng Việt trong Excel): fid, trường, cũ, mới, thời điểm."""
    folder = S.data_root(LOG_SUB)
    os.makedirs(folder, exist_ok=True)
    now = dt.datetime.now()
    path = os.path.join(folder, f"{_safe(layer.name())}_{kind}_{now:%Y%m%d_%H%M%S}.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["fid", "truong", "gia_tri_cu", "gia_tri_moi", "thoi_diem", "chuc_nang", "lop", "da_luu_tep"])
        for fid, new, old in items:
            w.writerow([SAFE.cell(x) for x in (fid, fname, "" if C.is_blank(old) else old, "" if C.is_blank(new) else new,
                                               now.isoformat(timespec="seconds"), kind, layer.name(),
                                               "co" if committed else "chua")])
    return path


def restore(iface, layer_id: str, fname: str, items: list, commit: bool, title: str) -> dict:
    """Trả giá trị cũ cho các ô vẫn còn đúng giá trị plugin đã ghi (ô bạn sửa tiếp sau đó giữ nguyên)."""
    lyr = QgsProject.instance().mapLayer(layer_id)
    if not isinstance(lyr, QgsVectorLayer) or lyr.fields().indexOf(fname) < 0:
        return {"written": 0, "kept": len(items), "errors": ["Lớp hoặc trường không còn trong dự án."]}
    cur = {fid: vals[0] for fid, vals, _g in read_features(lyr, [fname], fids=[i[0] for i in items])}
    todo = [(fid, old, cur[fid]) for fid, new, old in items if fid in cur and same_value(cur[fid], new)]
    res = write_values(lyr, fname, todo, f"Khôi phục — {title}", commit and not lyr.isModified())
    res["kept"] = len(items) - len(todo)
    if iface is not None:
        msg = f"Đã trả giá trị cũ cho {res['written']} ô ở {SAFE.esc(fname)}"
        if res["kept"]:
            msg += f"; giữ {res['kept']} ô đã bị sửa tiếp sau đó"
        if res["errors"]:
            _tdbar(iface.messageBar()).pushWarning(APP, msg + ". Lỗi: " + SAFE.esc("; ".join(res["errors"][:3])))
        else:
            _tdbar(iface.messageBar()).pushSuccess(APP, msg + ("." if res.get("committed") else " (chưa Lưu lớp)."))
    return res


def shapefile(layer) -> bool:
    try:
        return (layer.dataProvider().storageType() or "").lower().startswith("esri shapefile")
    except (AttributeError, RuntimeError):  # lớp đã xóa / không có nguồn: coi như không phải Shapefile
        return False


def _int(v) -> int:
    return ival(v)


# ---------------------------------------------------------------- bảng xem trước
class PreviewModel(QAbstractTableModel):
    """Bảng ảo: chỉ dữ liệu của các dòng đang hiện được hỏi tới (không tạo ô cho từng giá trị)."""

    def __init__(self, tones: dict, keep=None, parent=None):
        super().__init__(parent)
        self.tones = {k: QBrush(QColor(c)) for k, c in tones.items()}
        self.keep = keep or (lambda r: r.changed or r.tone in ("flag", "over"))
        self.headers: list = []
        self.all: list = []
        self.rows: list = []
        self.only = True
        self.note_col = False
        self.right: set = set()

    def set_rows(self, headers: list, rows: list, note_col: bool = False, right=()):
        self.beginResetModel()
        self.headers, self.all, self.note_col, self.right = list(headers), list(rows), note_col, set(right)
        self._filter()
        self.endResetModel()

    def set_only(self, flag: bool):
        self.beginResetModel()
        self.only = bool(flag)
        self._filter()
        self.endResetModel()

    def _filter(self):
        self.rows = [r for r in self.all if self.keep(r)] if self.only else list(self.all)

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.headers)

    def row_at(self, i: int):
        return self.rows[i] if 0 <= i < len(self.rows) else None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        r = self.rows[index.row()]
        c = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if self.note_col and c == len(self.headers) - 1:
                return r.note
            v = r.cols[c] if c < len(r.cols) else ""
            return "" if v is None else str(v)
        if role == Qt.ItemDataRole.BackgroundRole:
            return self.tones.get(r.tone)
        if role == Qt.ItemDataRole.ForegroundRole and r.tone in self.tones:
            return QBrush(QColor("#1a1a1a"))      # nền màu nhạt: chữ tối kể cả giao diện tối
        if role == Qt.ItemDataRole.ToolTipRole:
            return SAFE.tip(r.note) or None       # notes hold codes of the layer
        if role == Qt.ItemDataRole.TextAlignmentRole and c in self.right:
            return _int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return self.headers[section] if section < len(self.headers) else None
        return str(section + 1)


# ---------------------------------------------------------------- khung chung
def _combo(names: list, cur: str = "", none: str | None = None, editable: bool = False) -> QComboBox:
    c = QComboBox()
    c.setEditable(editable)
    c.setMinimumContentsLength(14)
    fill_combo(c, names, cur, none)
    return c


def fill_combo(c: QComboBox, names: list, cur: str = "", none: str | None = None):
    c.blockSignals(True)
    c.clear()
    if none is not None:
        c.addItem(none, "")
    for n in names:
        c.addItem(n, n)
    i = c.findData(cur) if cur else (0 if none is not None else -1)
    if i >= 0:
        c.setCurrentIndex(i)
    elif c.isEditable():
        c.setEditText(cur)
    c.blockSignals(False)


def combo_value(c: QComboBox) -> str:
    if c.isEditable():
        return c.currentText().strip()
    return str(c.currentData() or "")


def _dir_row(label_asc="Tăng dần", label_desc="Giảm dần"):
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    a, d = _td_QRadioButton(label_asc), _td_QRadioButton(label_desc)
    g = QButtonGroup(w)
    g.addButton(a)
    g.addButton(d)
    a.setChecked(True)
    h.addWidget(a)
    h.addWidget(d)
    h.addStretch(1)
    return w, a, d


def _n(x) -> str:
    """Số nguyên kiểu Việt Nam: 12.345."""
    return f"{int(x):,}".replace(",", ".")


class _Base(_td_QDialog):
    KIND = ""
    SEL_DEFAULT = False      # True → có đối tượng chọn thì tích sẵn “Chỉ xử lý đối tượng đang chọn”
    TITLE = ""
    INTRO = ""
    TONES: dict = {}
    FILTER = "Chỉ hiện dòng thay đổi"
    SEL_TIP = ""
    DST_DEFAULT = ""

    def __init__(self, iface, layer=None, parent=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.setObjectName(f"td_{self.KIND}460")
        self.iface = iface
        self.layer = None
        self.plan = None
        self.cur_of: dict = {}           # fid → giá trị đích lúc xem trước
        self._fp = None
        self._fresh = False
        self._writing = False
        self._cancel = False
        self.result_info: dict = {}      # kết quả lần ghi (kiểm thử, thông báo)
        self.setWindowTitle(f"{self.TITLE} — {APP}")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.Window | Qt.WindowType.WindowMinMaxButtonsHint)
        v = QVBoxLayout(self)
        intro = _td_QLabel(self.INTRO)
        intro.setWordWrap(True)
        v.addWidget(intro)
        hl = QHBoxLayout()
        hl.addWidget(_td_QLabel("Lớp"))
        self.c_layer = QComboBox()
        self.c_layer.setMinimumContentsLength(20)
        hl.addWidget(self.c_layer, 1)
        v.addLayout(hl)
        self.tabs = QTabWidget()
        self.page = QWidget()
        self.form = QFormLayout(self.page)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setWidget(self.page)
        self.tabs.addTab(sa, "Cài đặt")
        pv = QWidget()
        pl = QVBoxLayout(pv)
        pl.setContentsMargins(2, 2, 2, 2)
        self.stale_lbl = _td_QLabel("")
        self.stale_lbl.setStyleSheet("color:#b26a00;font-weight:600;")
        self.stale_lbl.setWordWrap(True)
        self.warn_lbl = _td_QLabel("")
        self.warn_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.warn_lbl.setStyleSheet("color:#b71c1c;")
        self.warn_lbl.setWordWrap(True)
        self.view = QTableView()
        self.model = PreviewModel(self.TONES, self.keep_row)
        self.view.setModel(self.model)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.setAlternatingRowColors(False)
        self.view.verticalHeader().setDefaultSectionSize(20)
        self.view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.view.horizontalHeader().setStretchLastSection(True)
        self.view.clicked.connect(self._row_clicked)
        self.only = _td_QCheckBox(self.FILTER)
        self.only.setChecked(True)
        self.only.toggled.connect(self.model.set_only)
        for w in (self.stale_lbl, self.warn_lbl):
            w.setVisible(False)
            pl.addWidget(w)
        pl.addWidget(self.view, 1)
        pl.addWidget(self.only)
        self.tabs.addTab(pv, "Xem trước")
        v.addWidget(self.tabs, 1)
        self.chk_sel = _td_QCheckBox("Chỉ xử lý đối tượng đang chọn")
        self.chk_sel.setToolTip(self.SEL_TIP)
        self.chk_commit = _td_QCheckBox("Lưu vào tệp ngay sau khi ghi")
        self.chk_log = _td_QCheckBox("Ghi nhật ký thay đổi (.csv)")
        self.chk_log.setToolTip("Mỗi lần ghi một tệp .csv: FID, trường, giá trị cũ, giá trị mới, thời điểm — trong thư mục "
                                "TinDong_NhatKy cạnh kho ảnh")
        o = S.json_get("cnbd460_common", {})
        self.chk_log.setChecked(bool(o.get("log", True)))
        self._commit_pref = bool(o.get("commit", True))
        opts = QHBoxLayout()
        for w in (self.chk_sel, self.chk_commit, self.chk_log):
            opts.addWidget(w)
        opts.addStretch(1)
        v.addLayout(opts)
        self.bar = QProgressBar()
        self.bar.setMaximumHeight(12)
        self.bar.setTextVisible(False)
        self.bar.setVisible(False)
        v.addWidget(self.bar)
        self.stats = _td_QLabel("Chưa xem trước — bấm <b>Tải xem trước</b>.")
        self.stats.setWordWrap(True)
        self.stats.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(self.stats)
        row = QHBoxLayout()
        self.b_prev = _td_QPushButton("Tải xem trước")
        self.b_prev.setToolTip("Tính kết quả trên lớp, hiện bảng các ô sẽ đổi (chưa ghi gì)")
        self.b_prev.clicked.connect(lambda _c=False: self.preview())
        row.addWidget(self.b_prev)
        for b in self.extra_buttons():
            row.addWidget(b)
        row.addStretch(1)
        self.bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.b_ok = self.bb.button(QDialogButtonBox.StandardButton.Ok)
        self.b_ok.setText("OK")
        self.b_ok.setToolTip("Ghi kết quả của bảng xem trước vào lớp (một lệnh hoàn tác) rồi đóng hộp")
        self.b_ok.setEnabled(False)
        self.bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)
        row.addWidget(self.bb)
        v.addLayout(row)
        self.build()
        for lyr in vector_layers():
            self.c_layer.addItem(lyr.name(), lyr.id())
        start = layer or (iface.activeLayer() if iface is not None else None)
        if isinstance(start, QgsVectorLayer):
            i = self.c_layer.findData(start.id())
            if i >= 0:
                self.c_layer.setCurrentIndex(i)
        self.c_layer.currentIndexChanged.connect(lambda _i: self._layer_changed())
        self.chk_sel.toggled.connect(lambda _b: self._stale("Phạm vi đã đổi"))
        self.chk_commit.toggled.connect(lambda b: setattr(self, "_commit_pref", bool(b)))
        QgsProject.instance().layersAdded.connect(self._layers_changed)
        QgsProject.instance().layersRemoved.connect(self._layers_changed)
        self._layer_changed()
        self.resize(980, 640)
        self._geo = S.get(f"dlg460/{self.KIND}/geom", None) or None

    # ---- móc cho từng hộp
    def build(self):
        raise NotImplementedError

    def extra_buttons(self) -> list:
        return []

    def keep_row(self, r) -> bool:
        return r.changed or r.tone in ("flag", "over")

    def fill_fields(self, names: list, mem: dict):
        raise NotImplementedError

    def options(self) -> dict:
        raise NotImplementedError

    def compute(self, o: dict, progress) -> tuple:
        """(phương án, dấu vân tay, tiêu đề cột, cột căn phải, có cột ghi chú)."""
        raise NotImplementedError

    def target(self, o: dict) -> str:
        return o.get("dst", "")

    def new_field(self, name: str, plan) -> QgsField:
        raise NotImplementedError

    def stats_text(self, plan, o) -> str:
        raise NotImplementedError

    def remember(self) -> dict:
        return {}

    # ---- lớp, trường
    def current_layer(self):
        lid = self.c_layer.currentData()
        lyr = QgsProject.instance().mapLayer(lid) if lid else None
        return lyr if isinstance(lyr, QgsVectorLayer) else None

    def _sig(self, layer) -> str:
        names = sorted(C.norm_name(n) for n in layer.fields().names())
        return hashlib.md5("|".join(names).encode("utf-8")).hexdigest()[:16]  # nosec B324 — chỉ là khóa nhớ

    def _layers_changed(self, *_a):
        cur = self.c_layer.currentData()
        self.c_layer.blockSignals(True)
        self.c_layer.clear()
        for lyr in vector_layers():
            self.c_layer.addItem(lyr.name(), lyr.id())
        i = self.c_layer.findData(cur)
        self.c_layer.setCurrentIndex(i if i >= 0 else 0)
        self.c_layer.blockSignals(False)
        if self.current_layer() is not self.layer:
            self._layer_changed()

    def _layer_changed(self):
        self._disconnect()
        self.layer = self.current_layer()
        names = self.layer.fields().names() if self.layer is not None else []
        mem = S.recall(f"{self.KIND}460_fields", self._sig(self.layer), {}) if self.layer is not None else {}
        self.fill_fields(names, mem or {})
        for name, slot in self._signals():
            try:
                getattr(self.layer, name).connect(slot)
            except (AttributeError, TypeError, RuntimeError) as e:
                _log_note("ui.cnbd_stt_dialog:_layer_changed", e)
        if self.SEL_DEFAULT and self.layer is not None:
            # (như Field Calculator của QGIS): lớp đang có đối tượng chọn → mặc định chỉ xử lý đối tượng chọn
            self.chk_sel.setChecked(self.layer.selectedFeatureCount() > 0)
        self._sel_changed()
        self._edit_state()
        self._stale("Lớp đã đổi", silent=True)
        self.plan = None
        self.model.set_rows([], [])
        self.stats.setText("Chưa xem trước — bấm <b>Tải xem trước</b>.")
        self.b_prev.setEnabled(self.layer is not None)

    def _signals(self) -> list:
        """Tín hiệu của lớp: dữ liệu đổi (kể cả trong phiên sửa, hoàn tác, bỏ sửa) → xem trước đã cũ; vùng chọn; chế độ
        sửa (ô Lưu)."""
        if self.layer is None:
            return []
        out = [(n, self._data_changed) for n in ("dataChanged", "attributeValueChanged", "featureAdded", "featureDeleted",
                                                  "afterRollBack", "layerModified")]
        out += [("selectionChanged", self._sel_changed)]
        out += [(n, self._edit_state) for n in ("editingStarted", "editingStopped", "layerModified", "afterCommitChanges")]
        return out

    def _disconnect(self):
        for name, slot in self._signals():
            try:
                getattr(self.layer, name).disconnect(slot)
            except (AttributeError, TypeError, RuntimeError):
                pass

    def _data_changed(self, *_a):
        if not self._writing:
            self._stale("Dữ liệu của lớp đã đổi")

    def _sel_changed(self, *_a):
        n = self.layer.selectedFeatureCount() if self.layer is not None else 0
        self.chk_sel.setText(f"Chỉ xử lý đối tượng đang chọn ({_n(n)})")
        if n == 0 and self.chk_sel.isChecked():
            self.chk_sel.setChecked(False)
        self.chk_sel.setEnabled(n > 0)
        if self.chk_sel.isChecked() and not self._writing:
            self._stale("Vùng chọn đã đổi")

    def _edit_state(self, *_a):
        lyr = self.layer
        pending = lyr is not None and lyr.isEditable() and lyr.isModified()
        self.chk_commit.blockSignals(True)
        if pending:
            self.chk_commit.setChecked(False)
            self.chk_commit.setEnabled(False)
            self.chk_commit.setToolTip("Lớp đang có thay đổi chưa lưu: plugin chỉ ghi vào phiên sửa (một lệnh hoàn tác), "
                                       "không Lưu hộ — Lưu cùng lúc sẽ lưu cả các thay đổi kia. Bạn xem rồi bấm Lưu lớp.")
        else:
            self.chk_commit.setEnabled(lyr is not None)
            self.chk_commit.setChecked(self._commit_pref)
            self.chk_commit.setToolTip("Ghi xong thì Lưu lớp vào tệp. Bỏ tích: lớp để ở chế độ sửa cho bạn xem, Ctrl+Z hoàn "
                                       "tác, rồi tự bấm Lưu lớp.")
        self.chk_commit.blockSignals(False)

    def watch(self, *widgets):
        """Đổi cài đặt → xem trước đã cũ."""
        for w in widgets:
            for name in ("currentIndexChanged", "editTextChanged", "toggled", "valueChanged"):
                sig = getattr(w, name, None)
                if sig is not None:
                    try:
                        sig.connect(lambda *_a: self._stale("Cài đặt đã đổi"))
                    except TypeError:
                        continue

    def _stale(self, why: str, silent: bool = False):
        if self._writing:
            return
        self._fresh = False
        self.b_ok.setEnabled(False)
        if self.plan is not None and not silent:
            self.stale_lbl.setText(f"⚠ Xem trước đã cũ ({why}) — bấm Tải xem trước để tính lại.")
            self.stale_lbl.setVisible(True)

    # ---- xem trước
    def _progress(self, k, total):
        self.bar.setVisible(True)
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(min(k, total))
        QApplication.processEvents()

    def selected_fids(self, o=None):
        if self.layer is None or not self.chk_sel.isChecked():
            return None
        return set(self.layer.selectedFeatureIds())

    def preview(self):
        lyr = self.layer
        if lyr is None:
            self.stats.setText("Chưa có lớp vector trong dự án.")
            return None
        o = self.options()
        err = self.check_options(o)
        if err:
            self.stats.setText(f"<span style='color:#b71c1c'>{SAFE.esc(err)}</span>")
            self.tabs.setCurrentIndex(0)
            return None
        self.b_prev.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            plan, fp, headers, right, note_col = self.compute(o, self._progress)
        except Exception as e:  # noqa: BLE001 — báo lỗi trong hộp thay vì làm vỡ hộp
            _log_note("ui.cnbd_stt_dialog:preview", e)
            self.stats.setText(f"<span style='color:#b71c1c'>Không tính được: {SAFE.esc(e)}</span>")
            return None
        finally:
            QApplication.restoreOverrideCursor()
            self.bar.setVisible(False)
            self.b_prev.setEnabled(True)
        self.plan, self._fp, self._opts = plan, fp, o
        self.model.set_rows(headers, plan.rows, note_col, right)
        self.view.resizeColumnsToContents()
        for c in range(self.model.columnCount()):
            if self.view.columnWidth(c) > 320:
                self.view.setColumnWidth(c, 320)
        self.warn_lbl.setText("<br>".join(SAFE.esc(w) for w in plan.warnings))
        self.warn_lbl.setVisible(bool(plan.warnings))
        self.stale_lbl.setVisible(False)
        self.stats.setText(self.stats_text(plan, o))
        self._fresh = True
        self.b_ok.setEnabled(True)
        self.tabs.setCurrentIndex(1)
        self.after_preview(plan)
        S.remember(f"{self.KIND}460_fields", self._sig(lyr), self.remember())
        return plan

    def after_preview(self, plan):
        pass

    def check_options(self, o: dict) -> str:
        return ""

    def _row_clicked(self, index):
        r = self.model.row_at(index.row())
        if r is None or self.iface is None or self.layer is None:
            return
        fids = list(r.fids or (r.fid,))
        try:
            canvas = self.iface.mapCanvas()
            canvas.zoomToFeatureIds(self.layer, fids)
            canvas.flashFeatureIds(self.layer, fids)
        except Exception as e:  # noqa: BLE001 — chỉ là phóng tới
            _log_note("ui.cnbd_stt_dialog:_row_clicked", e)

    # ---- ghi
    def _convert(self, fname: str, plan):
        """(các ô [(fid, giá trị theo kiểu trường, giá trị cũ)], trường mới hoặc None, lỗi)."""
        lyr = self.layer
        i = lyr.fields().indexOf(fname)
        nf = None
        if i < 0:
            if not fname:
                return [], None, "Chưa có tên trường ghi kết quả."
            if shapefile(lyr) and len(fname.encode("utf-8")) > 10:
                return [], None, f"Shapefile chỉ cho tên trường tối đa 10 ký tự (byte): «{fname}» quá dài."
            nf = self.new_field(fname, plan)
            fld = nf
        else:
            fld = lyr.fields().at(i)
        items, bad = [], []
        for fid, v in plan.writes.items():
            ok, val, why = AW.convert(v, fld)
            if ok:
                items.append((fid, val, self.cur_of.get(fid)))
            else:
                bad.append(f"FID {fid}: {why}")
        if bad:
            more = f" (và {_n(len(bad) - 5)} ô khác)" if len(bad) > 5 else ""
            return [], nf, (f"{_n(len(bad))} ô không ghi được vào trường {fname} "
                            f"({AW.kind_of(fld)}, dài {fld.length() or '—'}): " + "; ".join(bad[:5]) + more
                            + ". Chọn / tạo trường khác rồi xem trước lại.")
        return items, nf, ""

    def accept(self):
        if self._writing:
            return
        if self.plan is None or not self._fresh:
            self.stats.setText("Bấm <b>Tải xem trước</b> trước khi ghi.")
            return
        lyr = self.layer
        plan = self.plan
        if not plan.writes:
            self._save_common()
            if self.iface is not None:
                _tdbar(self.iface.messageBar()).pushInfo(APP, f"{self.TITLE}: không có ô nào cần đổi — dữ liệu đã đúng.")
            self.result_info = {"written": 0}
            super().accept()
            return
        try:   # dữ liệu còn như lúc xem trước? (phòng đổi từ nơi khác mà tín hiệu không báo)
            _p, fp, *_r = self.compute(self._opts, None)
        except Exception as e:  # noqa: BLE001
            fp = None
            _log_note("ui.cnbd_stt_dialog:accept/fp", e)
        if fp != self._fp:
            self._stale("Dữ liệu của lớp đã đổi")
            _td_QMessageBox.warning(self, self.TITLE, "Dữ liệu của lớp đã đổi từ lúc xem trước. Bấm Tải xem trước rồi ghi lại.")
            return
        fname = self.target(self._opts)
        items, nf, err = self._convert(fname, plan)
        if err:
            _td_QMessageBox.warning(self, self.TITLE, SAFE.tip(err))
            return
        commit = self.chk_commit.isChecked() and self.chk_commit.isEnabled()
        others = []
        try:
            from ..core import edit_guard as EG

            others = [o for o in EG.same_source_layers(lyr) if o.isEditable() and o.isModified()]
        except Exception as e:  # noqa: BLE001
            _log_note("ui.cnbd_stt_dialog:accept/guard", e)
        if others and commit:
            commit = False
            if self.iface is not None:
                _tdbar(self.iface.messageBar()).pushWarning(
                    APP, f"Lớp {SAFE.esc(others[0].name())} đọc cùng tệp đang có thay đổi chưa lưu: plugin không tự Lưu để tránh "
                         "lỗi lưu “feature not found”. Kết quả nằm trong phiên sửa — bạn xem rồi Lưu.")
        self._writing = True
        self._cancel = False
        for w in (self.b_prev, self.b_ok, self.c_layer, self.tabs):
            w.setEnabled(False)
        self.stats.setText(SAFE.tip(f"Đang ghi {_n(len(items))} ô vào {fname}… (Hủy để dừng và trả giá trị cũ)"))
        try:
            res = write_values(lyr, fname, items, self.TITLE, commit, nf, self._progress, lambda: self._cancel)
        finally:
            self._writing = False
            self.bar.setVisible(False)
            for w in (self.b_prev, self.c_layer, self.tabs):
                w.setEnabled(True)
        self.result_info = dict(res)
        if res["cancelled"]:
            self.stats.setText("Đã dừng: không ghi ô nào (dữ liệu giữ như cũ).")
            self._stale("Đã dừng ghi", silent=True)
            return
        if res["errors"] and not res["written"]:
            _td_QMessageBox.warning(self, self.TITLE, SAFE.tip("Không ghi được: " + "; ".join(res["errors"][:5])))
            self._stale("Ghi lỗi", silent=True)
            return
        log = ""
        if self.chk_log.isChecked():
            try:
                log = write_log(lyr, self.KIND, fname, items, res["committed"])
            except OSError as e:
                _log_note("ui.cnbd_stt_dialog:accept/log", e)
        self.result_info["log"] = log
        self._save_common()
        self._report(res, fname, items, log, commit)
        super().accept()

    def _report(self, res, fname, items, log, commit):
        msg = f"{self.TITLE}: đã ghi {_n(res['written'])} ô vào {SAFE.esc(fname)}"
        if res["committed"]:
            msg += " và Lưu lớp"
        elif commit and res["errors"]:
            msg += " — LƯU LỚP LỖI: " + SAFE.esc("; ".join(res["errors"][:2])) + " (dùng “Sửa lỗi lưu lớp…” nếu cần)"
        else:
            msg += " (chưa Lưu lớp — xem rồi bấm Lưu; Ctrl+Z hoàn tác)"
        if log:
            msg += f". Nhật ký: {SAFE.esc(log)}"
        if self.iface is None:
            return
        bar = _tdbar(self.iface.messageBar())
        w = bar.createMessage(APP, msg)
        b = _td_QPushButton("Khôi phục giá trị cũ")
        b.setToolTip("Trả lại giá trị trước khi ghi cho các ô vẫn còn giá trị plugin vừa ghi")
        lid, title, committed = self.layer.id(), self.TITLE, res["committed"]

        def back(_c=False, b=b):
            b.setEnabled(False)
            restore(self.iface, lid, fname, items, committed, title)

        b.clicked.connect(back)
        w.layout().addWidget(b)
        level = Qgis.MessageLevel.Warning if res["errors"] else Qgis.MessageLevel.Success
        bar.pushWidget(w, level, 20)

    def _save_common(self):
        S.json_put("cnbd460_common", {"log": self.chk_log.isChecked(), "commit": bool(self._commit_pref)})

    def reject(self):
        if self._writing:
            self._cancel = True
            return
        super().reject()

    def done(self, r):
        try:
            S.put(f"dlg460/{self.KIND}/geom", self.saveGeometry())
        except Exception as e:  # noqa: BLE001
            _log_note("ui.cnbd_stt_dialog:done/geom", e)
        self._disconnect()
        for sig in (QgsProject.instance().layersAdded, QgsProject.instance().layersRemoved):
            try:
                sig.disconnect(self._layers_changed)
            except (TypeError, RuntimeError):
                pass
        if _open.get(self.KIND) is self:
            _open.pop(self.KIND, None)
        super().done(r)

    def show_fitted(self):
        fit.show(self)
        geo = getattr(self, "_geo", None)
        if geo:
            try:
                self.restoreGeometry(geo)
                fit.clamp_window(self)
            except (TypeError, ValueError, AttributeError) as e:
                _log_note("ui.cnbd_stt_dialog:geom", e)


# ---------------------------------------------------------------- 1. CNBD
class CnbdDialog(_Base):
    KIND = "cnbd"
    TITLE = "Cập nhật CNBD (thêm a/b/c mã trùng)"
    INTRO = ("Mã xuất hiện một lần ở trường nguồn được chép sang trường đích; mã trùng được thêm hậu tố a, b, c… (quá 26: "
             "aa, ab…) theo thứ tự bạn chọn. Hậu tố tạo ra một mã đã có sẵn thì bỏ qua, lấy chữ kế tiếp. Trường nguồn "
             "không đổi, nên chạy lại cho cùng kết quả. Xem trước rồi mới ghi — một lần Ctrl+Z hoàn tác.")
    TONES = {"change": "#fff59d", "flag": "#ffcc80"}
    FILTER = "Chỉ hiện dòng được thêm hậu tố hoặc cần xem"
    SEL_TIP = ("Mã trùng vẫn đếm trên cả lớp (hậu tố khớp với lần chạy cả lớp); chỉ ghi vào các lô đang chọn.")
    DST_DEFAULT = "CNBD"

    def keep_row(self, r) -> bool:
        return r.tone in ("change", "flag")

    def build(self):
        self.c_src = _combo([])
        self.c_dst = _combo([], editable=True)
        self.dst_note = _td_QLabel("")
        self.dst_note.setTextFormat(Qt.TextFormat.PlainText)     # name of a field
        self.dst_note.setStyleSheet("color:#555;")
        self.c_order = QComboBox()
        for k, t in C.ORDERS_CNBD.items():
            self.c_order.addItem(t, k)
        self.c_sortf = _combo([])
        w, self.r_asc, self.r_desc = _dir_row()
        self.sort_row = QWidget()
        sh = QHBoxLayout(self.sort_row)
        sh.setContentsMargins(0, 0, 0, 0)
        sh.addWidget(self.c_sortf, 1)
        sh.addWidget(w)
        self.c_scope = _combo([], none=WHOLE)
        self.c_scope.setToolTip("Mã chỉ tính là trùng khi cùng giá trị ở trường này (ví dụ cùng xã, cùng tờ bản đồ)")
        self.c_case = QComboBox()
        self.c_case.addItem("a, b, c…", False)
        self.c_case.addItem("A, B, C…", True)
        self.c_sep = QComboBox()
        for k, t in C.SEPS.items():
            self.c_sep.addItem(t, k)
        self.cb_skip = _td_QCheckBox("Bỏ qua ô trống")
        self.cb_skip.setToolTip("Bỏ tích: lô có trường nguồn trống thì trường đích cũng được ghi trống")
        self.cb_fold = _td_QCheckBox("So trùng không phân biệt hoa thường, bỏ khoảng trắng thừa")
        o = S.json_get("cnbd460_opts", {})
        self.c_order.setCurrentIndex(max(0, self.c_order.findData(o.get("order", "fid"))))
        (self.r_desc if o.get("desc") else self.r_asc).setChecked(True)
        self.c_case.setCurrentIndex(1 if o.get("upper") else 0)
        self.c_sep.setCurrentIndex(max(0, self.c_sep.findData(o.get("sep", ""))))
        self.cb_skip.setChecked(bool(o.get("skip", True)))
        self.cb_fold.setChecked(bool(o.get("fold", True)))
        f = self.form
        f.addRow("Trường nguồn", self.c_src)
        f.addRow("Trường đích", self.c_dst)
        f.addRow("", self.dst_note)
        f.addRow("Sắp xếp hậu tố theo", self.c_order)
        f.addRow("Trường sắp xếp", self.sort_row)
        f.addRow("Phạm vi xét trùng", self.c_scope)
        f.addRow("Kiểu hậu tố", self.c_case)
        f.addRow("Ký tự nối", self.c_sep)
        f.addRow("", self.cb_skip)
        f.addRow("", self.cb_fold)
        self.c_order.currentIndexChanged.connect(lambda _i: self._order_ui())
        self.c_dst.editTextChanged.connect(lambda _t: self._dst_ui())
        self.watch(self.c_src, self.c_dst, self.c_order, self.c_sortf, self.r_asc, self.c_scope, self.c_case, self.c_sep,
                   self.cb_skip, self.cb_fold)
        self._order_ui()

    def _order_ui(self):
        k = self.c_order.currentData()
        self.sort_row.setEnabled(k == "field")
        self.sort_row.setVisible(k == "field")
        lbl = self.form.labelForField(self.sort_row)
        if lbl is not None:
            lbl.setVisible(k == "field")

    def _dst_ui(self):
        name = combo_value(self.c_dst)
        lyr = self.layer
        if lyr is None or not name:
            self.dst_note.setText("")
        elif lyr.fields().indexOf(name) < 0:
            self.dst_note.setText(f"Trường {name} chưa có — sẽ tạo (chữ) khi ghi.")
        else:
            k = AW.kind_of(lyr.fields().field(name))
            self.dst_note.setText("" if k == "text" else f"⚠ Trường {name} kiểu số: không ghi được mã có chữ a, b, c.")

    def fill_fields(self, names, mem):
        fill_combo(self.c_src, names, mem.get("src") or C.suggest(names, "cnbd_src") or "")
        dst = mem.get("dst") or C.suggest(names, "cnbd_dst", avoid=[combo_value(self.c_src)]) or self.DST_DEFAULT
        fill_combo(self.c_dst, names, dst)
        fill_combo(self.c_sortf, names, mem.get("sortf") or "")
        fill_combo(self.c_scope, names, mem.get("scope") or "", none=WHOLE)
        geom = self.layer is not None and self.layer.isSpatial()
        i = self.c_order.findData("pos")
        item = self.c_order.model().item(i) if hasattr(self.c_order.model(), "item") else None
        if item is not None:
            item.setEnabled(geom)
        if not geom and self.c_order.currentData() == "pos":
            self.c_order.setCurrentIndex(0)
        self._dst_ui()

    def remember(self):
        o = self._opts
        S.json_put("cnbd460_opts", {"order": o["order"], "desc": o["desc"], "upper": o["upper"], "sep": o["sep"],
                                    "skip": o["skip"], "fold": o["fold"]})
        return {"src": o["src"], "dst": o["dst"], "sortf": o["sortf"], "scope": o["scope"]}

    def options(self):
        return {"src": combo_value(self.c_src), "dst": combo_value(self.c_dst), "order": self.c_order.currentData(),
                "sortf": combo_value(self.c_sortf), "desc": self.r_desc.isChecked(), "scope": combo_value(self.c_scope),
                "upper": bool(self.c_case.currentData()), "sep": self.c_sep.currentData() or "",
                "skip": self.cb_skip.isChecked(), "fold": self.cb_fold.isChecked(), "sel": self.chk_sel.isChecked()}

    def check_options(self, o):
        if not o["src"]:
            return "Chọn trường nguồn."
        if not o["dst"]:
            return "Nhập tên trường đích."
        if o["src"] == o["dst"]:
            return "Trường đích phải khác trường nguồn (trường nguồn giữ nguyên để chạy lại được)."
        if o["order"] == "field" and not o["sortf"]:
            return "Chọn trường sắp xếp."
        return ""

    def compute(self, o, progress):
        lyr = self.layer
        dst_in = lyr.fields().indexOf(o["dst"]) >= 0
        rows = read_features(lyr, [o["src"], o["dst"] if dst_in else "", o["sortf"] if o["order"] == "field" else "",
                                   o["scope"]], progress=progress)
        recs = [C.CnbdRec(fid, v[0], v[1], v[2], v[3]) for fid, v, _g in rows]
        warn = ""
        if o["order"] == "pos":
            warn = self._positions(recs, o)
        self.cur_of = {r.fid: r.cur for r in recs}
        sel = self.selected_fids(o) if o["sel"] else None
        plan = C.plan_cnbd(recs, o["order"], o["desc"], o["skip"], o["upper"], o["sep"], o["fold"], sel)
        if warn:
            plan.warnings.insert(0, warn)
        fp = C.fingerprint([(fid, *v) for fid, v, _g in rows] + [("sel", *sorted(sel or ()))])
        headers = ["FID", f"Giá trị cũ ({o['src']})", f"Giá trị mới ({o['dst']})", f"{o['dst']} hiện tại", "Ghi chú"]
        return plan, fp, headers, {0}, False

    def _positions(self, recs, o) -> str:
        return reading_keys(self.layer, recs, o["fold"])

    def target(self, o):
        return o["dst"]

    def new_field(self, name, plan):
        return QgsField(name, T_STR, "String", min(254, max(20, C.max_len(plan) + 5)))

    def stats_text(self, plan, o):
        s = plan.stats
        scope = f"{_n(s['in_scope'])} lô đang chọn / " if o["sel"] else ""
        return (f"{scope}{_n(s['total'])} đối tượng · {_n(s['codes'])} mã · <b>{_n(s['dup_groups'])}</b> mã trùng · "
                f"<b>{_n(s['suffixed'])}</b> lô thêm hậu tố · sẽ đổi <b>{_n(s['will_change'])}</b> ô ở "
                f"{SAFE.esc(o['dst'])} · bỏ qua (nguồn trống): {_n(s['blank'])}"
                + (f" · tránh {_n(s['avoided'])} mã đã có" if s["avoided"] else "")
                + (f" · <span style='color:#e65100'>cần xem: {_n(s['flagged'])}</span>" if s["flagged"] else ""))


def reading_keys(layer, recs: list, fold: bool = True) -> str:
    """Gán rec.key = số thứ tự đọc (Bắc → Nam, Tây → Đông, như đánh số lô — core/lotnum.reading_order) cho các lô có mã
    trùng; trả lời nhắc (lớp không có hình) hoặc ''."""
    from ..core import lotnum as LN

    if not layer.isSpatial():
        return "Lớp không có hình: xếp hậu tố theo FID."
    count: dict = {}
    for r in recs:
        t = C.text_of(r.src)
        if t is not None:
            count.setdefault((C.text_of(r.scope), C.norm_code(t, fold)), []).append(r)
    dup = [r for v in count.values() if len(v) > 1 for r in v]
    if not dup:
        return ""
    pts = []
    for fid, _v, g in read_features(layer, [], geom=True, fids=[r.fid for r in dup]):
        if g is None or g.isEmpty():
            continue
        p = g.pointOnSurface().asPoint()
        bb = g.boundingBox()
        pts.append(_Pos(fid, p.x(), p.y(), bb.width(), bb.height()))
    order = {t.fid: i for i, t in enumerate(LN.reading_order(pts, "z"))}
    for r in dup:
        r.key = order.get(r.fid)
    return ""


class _Pos:
    __slots__ = ("fid", "x", "y", "w", "h")

    def __init__(self, fid, x, y, w, h):
        self.fid, self.x, self.y, self.w, self.h = fid, x, y, w, h


# ---------------------------------------------------------------- 2. STT_moi
class SttDialog(_Base):
    KIND = "stt"
    TITLE = "Đánh STT_moi theo STT và CNBD"
    INTRO = ("Xếp lô theo trường chính rồi trường phụ — xếp tự nhiên: 2 đứng trước 10, 2a trước 2b, chữ theo bảng chữ cái "
             "tiếng Việt; ô trống xếp cuối; hai lô bằng nhau thì theo FID — rồi ghi số bắt đầu, bắt đầu + bước… vào trường "
             "kết quả. Xem trước rồi mới ghi — một lần Ctrl+Z hoàn tác.")
    TONES = {"change": "#c8e6c9", "flag": "#fff3cd"}
    FILTER = "Chỉ hiện dòng có số mới khác số cũ"
    SEL_TIP = "Chỉ các lô đang chọn được xếp và đánh số (từ số bắt đầu); lô khác giữ nguyên."
    DST_DEFAULT = "STT_moi"

    def build(self):
        self.c_k1 = _combo([])
        w1, self.r1_asc, self.r1_desc = _dir_row()
        self.c_k2 = _combo([], none=NONE)
        w2, self.r2_asc, self.r2_desc = _dir_row()
        self.c_dst = _combo([], editable=True)
        self.dst_note = _td_QLabel("")
        self.dst_note.setTextFormat(Qt.TextFormat.PlainText)     # name of a field
        self.dst_note.setStyleSheet("color:#555;")
        self.s_start = QSpinBox()
        self.s_start.setRange(-999_999_999, 999_999_999)
        self.s_step = QSpinBox()
        self.s_step.setRange(1, 1000)
        self.cb_nat = _td_QCheckBox("Sắp xếp tự nhiên (2 < 10, 2a < 2b, chữ theo bảng chữ tiếng Việt)")
        self.c_nulls = QComboBox()
        self.c_nulls.addItem("Ô trống xếp cuối", True)
        self.c_nulls.addItem("Ô trống xếp đầu", False)
        self.c_grp = _combo([], none=NONE)
        self.c_grp.setToolTip("Mỗi nhóm (ví dụ mỗi khoảnh, mỗi xã) đánh lại từ số bắt đầu")
        self.s_pad = QSpinBox()
        self.s_pad.setRange(0, 12)
        self.s_pad.setSpecialValueText("không")
        self.s_pad.setToolTip("Chỉ khi trường kết quả là chữ: 3 → 001, 002…")
        o = S.json_get("stt460_opts", {})
        (self.r1_desc if o.get("desc1") else self.r1_asc).setChecked(True)
        (self.r2_desc if o.get("desc2") else self.r2_asc).setChecked(True)
        self.s_start.setValue(int(o.get("start", 1)))
        self.s_step.setValue(max(1, int(o.get("step", 1))))
        self.cb_nat.setChecked(bool(o.get("natural", True)))
        self.c_nulls.setCurrentIndex(0 if o.get("nulls_last", True) else 1)
        self.s_pad.setValue(int(o.get("pad", 0)))
        r1, r2 = QWidget(), QWidget()
        for row, c, w in ((r1, self.c_k1, w1), (r2, self.c_k2, w2)):
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(c, 1)
            h.addWidget(w)
        f = self.form
        f.addRow("Trường sắp xếp chính", r1)
        f.addRow("Trường sắp xếp phụ", r2)
        f.addRow("Trường kết quả", self.c_dst)
        f.addRow("", self.dst_note)
        f.addRow("Bắt đầu từ số", self.s_start)
        f.addRow("Bước nhảy", self.s_step)
        f.addRow("", self.cb_nat)
        f.addRow("Ô trống", self.c_nulls)
        f.addRow("Đánh lại từ đầu theo nhóm", self.c_grp)
        f.addRow("Đệm số 0 (trường chữ)", self.s_pad)
        self.c_dst.editTextChanged.connect(lambda _t: self._dst_ui())
        self.watch(self.c_k1, self.r1_asc, self.c_k2, self.r2_asc, self.c_dst, self.s_start, self.s_step, self.cb_nat,
                   self.c_nulls, self.c_grp, self.s_pad)

    def _kind(self, name):
        lyr = self.layer
        if lyr is None or lyr.fields().indexOf(name) < 0:
            return "int"
        return AW.kind_of(lyr.fields().field(name))

    def _dst_ui(self):
        name = combo_value(self.c_dst)
        lyr = self.layer
        k = self._kind(name)
        self.s_pad.setEnabled(k == "text")
        if lyr is None or not name:
            self.dst_note.setText("")
        elif lyr.fields().indexOf(name) < 0:
            self.dst_note.setText(f"Trường {name} chưa có — sẽ tạo (số nguyên) khi ghi.")
        elif k not in ("int", "float", "text"):
            self.dst_note.setText(f"⚠ Trường {name} không phải số hoặc chữ — chọn trường khác.")
        else:
            self.dst_note.setText({"int": "Ghi số nguyên.", "float": "Ghi số thực.",
                                   "text": "Ghi dạng chữ (có thể đệm số 0)."}[k])

    def fill_fields(self, names, mem):
        fill_combo(self.c_k1, names, mem.get("k1") or C.suggest(names, "stt") or "")
        fill_combo(self.c_k2, names, mem.get("k2") if "k2" in mem else (C.suggest(names, "cnbd_dst") or ""), none=NONE)
        dst = mem.get("dst") or C.suggest(names, "stt_new") or self.DST_DEFAULT
        fill_combo(self.c_dst, names, dst)
        fill_combo(self.c_grp, names, mem.get("grp") or "", none=NONE)
        self._dst_ui()

    def remember(self):
        o = self._opts
        S.json_put("stt460_opts", {"desc1": o["desc1"], "desc2": o["desc2"], "start": o["start"], "step": o["step"],
                                   "natural": o["natural"], "nulls_last": o["nulls_last"], "pad": o["pad"]})
        return {"k1": o["k1"], "k2": o["k2"], "dst": o["dst"], "grp": o["grp"]}

    def options(self):
        dst = combo_value(self.c_dst)
        return {"k1": combo_value(self.c_k1), "k2": combo_value(self.c_k2), "dst": dst,
                "desc1": self.r1_desc.isChecked(), "desc2": self.r2_desc.isChecked(), "start": self.s_start.value(),
                "step": self.s_step.value(), "natural": self.cb_nat.isChecked(),
                "nulls_last": bool(self.c_nulls.currentData()), "grp": combo_value(self.c_grp),
                "pad": self.s_pad.value(), "kind": self._kind(dst), "sel": self.chk_sel.isChecked()}

    def check_options(self, o):
        if not o["k1"]:
            return "Chọn trường sắp xếp chính."
        if not o["dst"]:
            return "Nhập tên trường kết quả."
        if o["dst"] in (o["k1"], o["k2"]):
            return "Trường kết quả phải khác các trường sắp xếp."
        if o["kind"] not in ("int", "float", "text"):
            return f"Trường {o['dst']} không phải số hoặc chữ."
        return ""

    def compute(self, o, progress):
        lyr = self.layer
        dst_in = lyr.fields().indexOf(o["dst"]) >= 0
        rows = read_features(lyr, [o["k1"], o["k2"], o["dst"] if dst_in else "", o["grp"]], progress=progress)
        recs = [C.SttRec(fid, v[0], v[1], v[2], v[3]) for fid, v, _g in rows]
        self.cur_of = {r.fid: r.cur for r in recs}
        sel = self.selected_fids(o) if o["sel"] else None
        plan = C.plan_stt(recs, o["desc1"], o["desc2"], o["start"], o["step"], o["natural"], o["nulls_last"],
                          bool(o["k2"]), bool(o["grp"]), o["kind"], o["pad"], sel)
        fp = C.fingerprint([(fid, *v) for fid, v, _g in rows] + [("sel", *sorted(sel or ()))])
        headers = ["FID", f"{o['dst']} mới", f"{o['dst']} cũ", f"Giá trị {o['k1']}",
                   f"Giá trị {o['k2']}" if o["k2"] else "—"]
        return plan, fp, headers, {0, 1, 2}, False

    def target(self, o):
        return o["dst"]

    def new_field(self, name, plan):
        return QgsField(name, T_INT, "Integer", 10)

    def stats_text(self, plan, o):
        s = plan.stats
        scope = f"{_n(s['in_scope'])} lô đang chọn / " if o["sel"] else ""
        first = plan.rows[0].new if plan.rows else "—"
        last = plan.rows[-1].new if plan.rows else "—"
        txt = (f"{scope}{_n(s['total'])} đối tượng · đánh số {_n(s['numbered'])} lô ({first} → {last}"
               + (f", {_n(s['groups'])} nhóm" if o["grp"] else "") + f") · sẽ đổi <b>{_n(s['will_change'])}</b> ô · giữ "
               f"nguyên {_n(s['unchanged'])} · {SAFE.esc(o['k1'])} trống: {_n(s['blank_k1'])}")
        if o["k2"]:
            txt += f" · {SAFE.esc(o['k2'])} trống: {_n(s['blank_k2'])}"
        if s["dup_pairs"]:
            txt += f" · <span style='color:#e65100'>trùng cả hai trường: {_n(s['dup_pairs'])} (xếp theo FID)</span>"
        return txt


# ---------------------------------------------------------------- 3. bìa đỏ
# ---------------------------------------------------------------- mở hộp
KINDS = {"cnbd": CnbdDialog, "stt": SttDialog}


def _open_kind(kind: str, iface, layer=None):
    d = _open.get(kind)
    if d is not None:
        try:
            if layer is not None:
                i = d.c_layer.findData(layer.id())
                if i >= 0:
                    d.c_layer.setCurrentIndex(i)
            d.showNormal()
            d.raise_()
            d.activateWindow()
            return d
        except RuntimeError:
            _open.pop(kind, None)
    if not vector_layers():
        from .layer_need import need

        need(iface, "lớp vector", lambda lyr: _open_kind(kind, iface, lyr))
        return None
    d = KINDS[kind](iface, layer)
    _open[kind] = d
    d.show_fitted()
    return d


def mo_cap_nhat_cnbd(iface, layer=None):
    """Mở hộp “Cập nhật CNBD (thêm a/b/c mã trùng)”."""
    return _open_kind("cnbd", iface, layer)


def mo_danh_stt_moi(iface, layer=None):
    """Mở hộp “Đánh STT_moi theo STT và CNBD”."""
    return _open_kind("stt", iface, layer)


def write_plan(layer, fname: str, plan, cur_of: dict, title: str, new_field, commit: bool = False) -> dict:
    """Ghi phương án (dùng cho công cụ Trợ lý AI): đổi giá trị theo kiểu trường, tạo trường nếu chưa có, một lệnh hoàn
    tác; commit=False → lớp để ở chế độ sửa cho người dùng xem rồi Lưu. Ô không đổi được kiểu → báo, không ghi gì."""
    i = layer.fields().indexOf(fname)
    if i < 0 and shapefile(layer) and len(fname.encode("utf-8")) > 10:
        raise ValueError(f"Shapefile chỉ cho tên trường tối đa 10 ký tự: «{fname}»")
    fld = layer.fields().at(i) if i >= 0 else new_field
    items, bad = [], []
    for fid, v in plan.writes.items():
        ok, val, why = AW.convert(v, fld)
        (items.append((fid, val, cur_of.get(fid))) if ok else bad.append(f"FID {fid}: {why}"))
    if bad:
        raise ValueError(f"{len(bad)} ô không ghi được vào {fname}: " + "; ".join(bad[:5]))
    return write_values(layer, fname, items, title, commit, None if i >= 0 else new_field)
