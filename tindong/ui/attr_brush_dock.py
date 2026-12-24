"""Chổi thuộc tính và gán nhanh — khung bên: điền cùng một nhóm thuộc tính cho nhiều lô mà không gõ lại từng
ô, không mở Máy tính trường.

Chổi thuộc tính: chọn lô nguồn (lô đang chọn hoặc nhấp trên bản đồ) → tích các trường cần chép (nhớ theo lớp; mã lô, diện
tích, tọa độ, số thứ tự mặc định không tích) → “Dán vào các lô đang chọn” (xem trước rồi Áp dụng) hoặc bật “Nhấp lô đích
để dán” (mỗi lần nhấp là một bước hoàn tác). Gán nhanh: chọn trường, chọn giá trị đã có hoặc gõ mới, gán cho các lô đang
chọn; gán được nhiều cặp trường – giá trị một lần.

Ghi qua ui/dlg490.write_cells (một bước hoàn tác, không tự lưu). Giá trị chép từ lô nguồn là giá trị GỐC nên cột TCVN3 giữ
đúng mã; chữ gõ ở Gán nhanh được đổi sang TCVN3 khi cột đang lưu TCVN3. Trường khóa, trường ảo, trường chỉ đọc không ghi."""
from __future__ import annotations

from qgis.core import QgsFeatureRequest
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from .. import settings as S
from ..core import attr_brush as AB
from ..core import layer_ident as LI
from ..core.log import note as _log_note
from . import attr_write as AW
from . import dlg490 as D
from .attr_brush_tool import PickFeatureTool
from ..i18n.qtx import QDockWidget as _td_QDockWidget, QGroupBox as _td_QGroupBox, QLabel as _td_QLabel, QPushButton as _td_QPushButton

TITLE = "Chổi thuộc tính · Gán nhanh"
HEAD = ["Lô (fid)", "Trường", "Giá trị cũ", "Giá trị mới"]
PAIRS = 3
MAX_VALUES = 200


def locked_fields(layer) -> set:
    """Trường không ghi được: khóa chính, trường ảo / nối, trường chỉ đọc trong biểu mẫu."""
    out = set()
    flds = layer.fields()
    try:
        pk = set(layer.primaryKeyAttributes())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.attr_brush_dock:locked_fields", _td_e)
        pk = set()
    cfg = layer.editFormConfig()
    for i in range(flds.count()):
        try:
            origin = int(getattr(flds.fieldOrigin(i), "value", flds.fieldOrigin(i)))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.attr_brush_dock:locked_fields", _td_e)
            origin = 1
        if i in pk or origin in (2, 4) or cfg.readOnly(i):
            out.add(flds.at(i).name())
    return out


def roles_of(layer) -> dict:
    try:
        return dict(LI.identify(layer).roles)
    except Exception as e:  # noqa: BLE001
        _log_note("ui.attr_brush_dock:roles_of", e)
        return {}


def read_targets(layer, fids, names: list):
    idx = [layer.fields().indexOf(n) for n in names]
    req = QgsFeatureRequest().setFilterFids(list(fids)).setFlags(QgsFeatureRequest.Flag.NoGeometry) \
        .setSubsetOfAttributes(idx)
    for ft in layer.getFeatures(req):
        yield ft.id(), {n: ft.attribute(i) for n, i in zip(names, idx)}


def same_fn(layer):
    flds = layer.fields()
    return lambda name: (lambda a, b, f=flds.field(name): AW.same(a, b, f))


def typed_value(layer, name: str, text, tcvn: set | None = None):
    """Chữ gõ / chọn ở Gán nhanh → (được?, giá trị ghi, lý do): đổi theo kiểu trường, cột TCVN3 thì đổi sang TCVN3."""
    fld = layer.fields().field(name)
    ok, val, why = AW.convert(text, fld)
    if not ok:
        return False, None, why
    if isinstance(val, str):
        tc = AW.tcvn_fields(layer) if tcvn is None else tcvn
        val, note = AW.to_field_text(layer, name, val, tc)
        if note:
            return False, None, note
    return True, val, ""


class AttrBrushDock(_td_QDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__(TITLE, parent or (iface.mainWindow() if iface is not None else None))
        self.setObjectName("td_attrbrush490")
        self.iface = iface
        self.src_vals: dict = {}
        self.src_fid = None
        self.pending: dict = {}
        self.command = ""
        self.tool = None
        self._prev_tool = None
        self._mode = ""
        body = QWidget()
        v = QVBoxLayout(body)
        r = QHBoxLayout()
        r.addWidget(_td_QLabel("Lớp"))
        self.cb_layer = D.LayerCombo(iface, self, spatial=False)
        r.addWidget(self.cb_layer, 1)
        v.addLayout(r)
        # --- chổi
        g1 = _td_QGroupBox("Chổi thuộc tính")
        l1 = QVBoxLayout(g1)
        self.lb_src = _td_QLabel("Lô nguồn: chưa chọn")
        self.lb_src.setWordWrap(True)
        self.lb_src.setTextFormat(Qt.TextFormat.PlainText)     # field names and values of the lot
        l1.addWidget(self.lb_src)
        r = QHBoxLayout()
        self.b_src_sel = _td_QPushButton("Lấy lô đang chọn làm nguồn")
        self.b_src_map = _td_QPushButton("Nhấp lô nguồn trên bản đồ")
        self.b_src_map.setCheckable(True)
        r.addWidget(self.b_src_sel)
        r.addWidget(self.b_src_map)
        l1.addLayout(r)
        self.lst = QListWidget()
        self.lst.setToolTip("Tích các trường cần chép từ lô nguồn. Trường khóa, trường ảo, trường chỉ đọc không có ở đây.")
        l1.addWidget(self.lst, 1)
        r = QHBoxLayout()
        self.b_all = _td_QPushButton("Tích hết")
        self.b_none = _td_QPushButton("Bỏ tích")
        r.addWidget(self.b_all)
        r.addWidget(self.b_none)
        r.addStretch(1)
        l1.addLayout(r)
        r = QHBoxLayout()
        self.b_paste = _td_QPushButton("Dán vào các lô đang chọn")
        self.b_click = _td_QPushButton("Nhấp lô đích để dán")
        self.b_click.setCheckable(True)
        r.addWidget(self.b_paste)
        r.addWidget(self.b_click)
        l1.addLayout(r)
        v.addWidget(g1, 2)
        # --- gán nhanh
        g2 = _td_QGroupBox("Gán nhanh cho các lô đang chọn")
        l2 = QGridLayout(g2)
        self.pairs = []
        for k in range(PAIRS):
            cf = QComboBox()
            cv = QComboBox()
            cv.setEditable(True)
            cf.currentIndexChanged.connect(lambda _i, k=k: self._load_values(k))
            l2.addWidget(cf, k, 0)
            l2.addWidget(cv, k, 1)
            self.pairs.append((cf, cv))
        l2.setColumnStretch(1, 1)
        self.b_assign = _td_QPushButton("Gán cho các lô đang chọn")
        l2.addWidget(self.b_assign, PAIRS, 0, 1, 2)
        v.addWidget(g2)
        # --- xem trước
        self.status = _td_QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        v.addWidget(self.status)
        self.tbl = D.make_table(HEAD, self)
        self.tbl.setMaximumHeight(170)
        v.addWidget(self.tbl, 1)
        r = QHBoxLayout()
        self.b_apply = _td_QPushButton("Áp dụng")
        self.b_drop = _td_QPushButton("Bỏ")
        r.addWidget(self.b_apply)
        r.addWidget(self.b_drop)
        r.addStretch(1)
        v.addLayout(r)
        self.setWidget(body)
        self.b_src_sel.clicked.connect(lambda _c=False: self.source_from_selection())
        self.b_src_map.toggled.connect(lambda on: self._pick("src" if on else ""))
        self.b_click.toggled.connect(lambda on: self._pick("dst" if on else ""))
        self.b_all.clicked.connect(lambda _c=False: self.set_checked(self.all_names()))
        self.b_none.clicked.connect(lambda _c=False: self.set_checked([]))
        self.b_paste.clicked.connect(lambda _c=False: self.plan_paste())
        self.b_assign.clicked.connect(lambda _c=False: self.plan_assign())
        self.b_apply.clicked.connect(lambda _c=False: self.apply())
        self.b_drop.clicked.connect(lambda _c=False: self._set_pending({}, ""))
        self.cb_layer.currentIndexChanged.connect(lambda _i: self.load_layer())
        self.load_layer()

    # ---------------------------------------------------------------- lớp, trường
    def layer(self):
        return self.cb_layer.layer()

    def all_names(self) -> list:
        return [self.lst.item(i).text() for i in range(self.lst.count())]

    def checked(self) -> list:
        return [self.lst.item(i).text() for i in range(self.lst.count())
                if self.lst.item(i).checkState() == Qt.CheckState.Checked]

    def set_checked(self, names):
        for i in range(self.lst.count()):
            it = self.lst.item(i)
            it.setCheckState(Qt.CheckState.Checked if it.text() in names else Qt.CheckState.Unchecked)

    def load_layer(self):
        self.src_vals, self.src_fid = {}, None
        self.lb_src.setText("Lô nguồn: chưa chọn")
        self._set_pending({}, "")
        self.lst.clear()
        lyr = self.layer()
        for cf, cv in self.pairs:
            cf.blockSignals(True)
            cf.clear()
            cv.clear()
            cf.blockSignals(False)
        if lyr is None:
            return
        locked = locked_fields(lyr)
        names = [f.name() for f in lyr.fields() if f.name() not in locked]
        remembered = S.json_get("attrbrush490_fields", {}).get(lyr.name())
        tick = set(remembered if isinstance(remembered, list) else AB.default_names(names, roles_of(lyr), locked))
        for n in names:
            it = QListWidgetItem(n)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if n in tick else Qt.CheckState.Unchecked)
            self.lst.addItem(it)
        for cf, _cv in self.pairs:
            cf.blockSignals(True)
            cf.addItem("— trường —", "")
            for n in names:
                cf.addItem(n, n)
            cf.blockSignals(False)

    def _load_values(self, k: int):
        cf, cv = self.pairs[k]
        cv.clear()
        lyr = self.layer()
        name = cf.currentData()
        if lyr is None or not name:
            return
        i = lyr.fields().indexOf(name)
        tcvn = AW.tcvn_fields(lyr)
        try:
            vals = [v for v in lyr.uniqueValues(i, MAX_VALUES) if not AW.is_null(v)]
        except Exception as e:  # noqa: BLE001
            _log_note("ui.attr_brush_dock:_load_values", e)
            vals = []
        shown = sorted({str(AW.decode_text(v, name, tcvn)) for v in vals})
        cv.addItems(shown)
        cv.setCurrentText("")

    # ---------------------------------------------------------------- lô nguồn
    def set_source(self, feature) -> bool:
        lyr = self.layer()
        if lyr is None or feature is None:
            return False
        names = lyr.fields().names()
        self.src_vals = dict(zip(names, feature.attributes()))
        self.src_fid = feature.id()
        tcvn = AW.tcvn_fields(lyr)
        show = [f"{n} = {AW.decode_text(self.src_vals[n], n, tcvn)}" for n in self.checked()[:4]
                if not AW.is_null(self.src_vals.get(n))]
        self.lb_src.setText(f"Lô nguồn: fid {self.src_fid}" + (" · " + "; ".join(show) if show else ""))
        return True

    def source_from_selection(self) -> bool:
        lyr = self.layer()
        if lyr is None or lyr.selectedFeatureCount() != 1:
            self.status.setText("Chọn đúng MỘT lô làm nguồn rồi bấm lại.")
            return False
        return self.set_source(next(lyr.getSelectedFeatures()))

    # ---------------------------------------------------------------- kế hoạch
    def _set_pending(self, changes: dict, command: str, note: str = ""):
        self.pending, self.command = changes, command
        lyr = self.layer()
        rows = []
        if changes and lyr is not None:
            tcvn = AW.tcvn_fields(lyr)
            fids = list(changes)[:20]
            names = sorted({n for f in fids for n in changes[f]})
            old = dict(read_targets(lyr, fids, names))
            for f in fids:
                for n, v in changes[f].items():
                    rows.append([f, n, AW.decode_text(old.get(f, {}).get(n), n, tcvn), AW.decode_text(v, n, tcvn)])
        D.fill_table(self.tbl, rows, 200)
        nl, nc = AB.count(changes)
        self.b_apply.setEnabled(bool(changes))
        self.b_drop.setEnabled(bool(changes))
        self.status.setText(note or (f"Sẽ đổi {nl:,} lô, {nc:,} ô (bảng hiện 20 lô đầu). Chưa ghi — bấm Áp dụng."
                                     .replace(",", ".") if changes else ""))

    def plan_paste(self) -> dict:
        lyr = self.layer()
        names = self.checked()
        if lyr is None or not self.src_vals:
            self._set_pending({}, "", "Chưa chọn lô nguồn.")
            return {}
        if not names:
            self._set_pending({}, "", "Tích ít nhất một trường cần chép.")
            return {}
        fids = [f for f in lyr.selectedFeatureIds() if f != self.src_fid]
        if not fids:
            self._set_pending({}, "", "Chọn các lô đích trên bản đồ hoặc trong bảng (khác lô nguồn).")
            return {}
        ch = AB.plan_copy(self.src_vals, read_targets(lyr, fids, names), names, same_fn(lyr), self.src_fid)
        self._set_pending(ch, "Chổi thuộc tính", "" if ch else "Các lô đích đã có đúng các giá trị này — không có gì để đổi.")
        return ch

    def plan_assign(self) -> dict:
        lyr = self.layer()
        if lyr is None:
            return {}
        fids = list(lyr.selectedFeatureIds())
        if not fids:
            self._set_pending({}, "", "Chọn các lô cần gán trước.")
            return {}
        tcvn = AW.tcvn_fields(lyr)
        pairs = {}
        for cf, cv in self.pairs:
            name = cf.currentData()
            if not name:
                continue
            ok, val, why = typed_value(lyr, name, cv.currentText(), tcvn)
            if not ok:
                self._set_pending({}, "", f"Trường {name}: {why}")
                return {}
            pairs[name] = val
        if not pairs:
            self._set_pending({}, "", "Chọn ít nhất một trường để gán.")
            return {}
        ch = AB.plan_assign(read_targets(lyr, fids, list(pairs)), pairs, same_fn(lyr))
        self._set_pending(ch, "Gán nhanh thuộc tính", "" if ch else "Các lô đang chọn đã có đúng giá trị này.")
        return ch

    def apply(self) -> int:
        lyr = self.layer()
        if lyr is None or not self.pending:
            return 0
        n, errs = D.write_cells(lyr, self.pending, self.command or "Chổi thuộc tính", self)
        if errs:
            self.status.setText("Chưa ghi được: " + "; ".join(errs[:3]))
            return 0
        nl = len(self.pending)
        self._remember(lyr)
        self._set_pending({}, "", f"Đã đổi {n:,} ô ở {nl:,} lô (một bước hoàn tác — Ctrl+Z để bỏ; chưa lưu)."
                          .replace(",", "."))
        return n

    def _remember(self, lyr):
        d = S.json_get("attrbrush490_fields", {})
        d[lyr.name()] = self.checked()
        S.json_put("attrbrush490_fields", dict(list(d.items())[-40:]))

    def paste_at(self, feature) -> int:
        """Chế độ nhấp lô đích: chép ngay vào lô vừa nhấp (một bước hoàn tác cho mỗi lần nhấp)."""
        lyr = self.layer()
        names = self.checked()
        if lyr is None or not self.src_vals or not names or feature is None or feature.id() == self.src_fid:
            return 0
        vals = dict(zip(lyr.fields().names(), feature.attributes()))
        ch = AB.plan_copy(self.src_vals, [(feature.id(), vals)], names, same_fn(lyr))
        if not ch:
            self.status.setText(f"Lô fid {feature.id()} đã có đúng các giá trị này.")
            return 0
        n, errs = D.write_cells(lyr, ch, "Chổi thuộc tính (nhấp)", self)
        self.status.setText("Chưa ghi được: " + "; ".join(errs[:2]) if errs else
                            f"Đã chép {n} ô vào lô fid {feature.id()} (Ctrl+Z để bỏ; chưa lưu).")
        if not errs:
            self._remember(lyr)
            lyr.triggerRepaint()
        return n

    # ---------------------------------------------------------------- nhấp trên bản đồ
    def _pick(self, mode: str):
        canvas = self.iface.mapCanvas() if self.iface is not None else None
        if canvas is None:
            return
        if not mode:
            if self.tool is not None and canvas.mapTool() is self.tool and self._prev_tool is not None:
                canvas.setMapTool(self._prev_tool)
            self._mode = ""
            return
        other = self.b_click if mode == "src" else self.b_src_map
        other.blockSignals(True)
        other.setChecked(False)
        other.blockSignals(False)
        if mode == "dst" and not self.src_vals:
            self.status.setText("Chưa chọn lô nguồn.")
            self.b_click.blockSignals(True)
            self.b_click.setChecked(False)
            self.b_click.blockSignals(False)
            return
        if self.tool is None:
            self.tool = PickFeatureTool(canvas, self.layer)
            self.tool.picked.connect(self._picked)
            self.tool.cancelled.connect(self._pick_done)
        if canvas.mapTool() is not self.tool:
            self._prev_tool = canvas.mapTool()
        self._mode = mode
        canvas.setMapTool(self.tool)
        self.status.setText("Nhấp vào lô nguồn trên bản đồ (Esc / nhấp phải để thôi)." if mode == "src" else
                            "Nhấp lần lượt các lô đích để dán (Esc / nhấp phải để thôi).")

    def _picked(self, feature, _p):
        if self._mode == "src":
            self.set_source(feature)
            self._pick_done()
        elif self._mode == "dst":
            self.paste_at(feature)

    def _pick_done(self):
        for b in (self.b_src_map, self.b_click):
            b.blockSignals(True)
            b.setChecked(False)
            b.blockSignals(False)
        self._pick("")

    def closeEvent(self, ev):
        self._pick_done()
        super().closeEvent(ev)


_dock: dict = {}


def open_dock(iface, layer=None):
    d = _dock.get("d")
    try:
        if d is not None:
            d.objectName()
    except RuntimeError:
        d = None
    if d is None:
        d = _dock["d"] = AttrBrushDock(iface)
        if iface is not None:
            iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d)
    lyr = D.active_vector(iface, layer)
    if lyr is not None:
        d.cb_layer.set_layer(lyr)
    d.show()
    d.raise_()
    return d


def close_dock(iface=None):
    d = _dock.pop("d", None)
    if d is not None:
        try:
            d._pick_done()
            if iface is not None:
                iface.removeDockWidget(d)
            d.deleteLater()
        except RuntimeError:
            pass
