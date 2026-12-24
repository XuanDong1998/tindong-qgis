"""Cập nhật tọa độ vào lớp (VN-2000 + WGS 84) — 4.7.0. Lõi: core/coordupd.py.

Dùng khung hộp của 4.6.0 (ui/cnbd_stt_dialog._Base) cho chọn lớp, xem trước, phạm vi, Lưu ngay, nhật ký; phần ghi viết
riêng vì một lần ghi nhiều trường (X, Y, kinh độ, vĩ độ, kinh tuyến trục, độ phút giây) — vẫn MỘT lệnh hoàn tác, tạo
trường còn thiếu trong cùng lệnh, Hủy giữa chừng thì trả nguyên dữ liệu. Mở hộp là tự xem trước (lớp ≤ 50.000 đối tượng):
bạn chỉ việc soát rồi bấm OK."""
from __future__ import annotations

import csv
import datetime as dt
import os

from qgis.core import Qgis, QgsField, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtWidgets import QApplication, QComboBox, QDialog, QFormLayout, QHBoxLayout, QSpinBox, QWidget

from .. import settings as S
from ..compat import T_DBL, T_STR
from ..core import cnbd_stt as C
from ..core import coordupd as CU
from ..core import safe as SAFE
from ..core.log import note as _log_note
from . import attr_write as AW
from .cnbd_stt_dialog import (APP, CHUNK, LOG_SUB, _Base, _combo, _n, _safe, combo_value, fill_combo,
                              read_features, shapefile)
from .seqnum_dialog import open_dialog
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QGroupBox as _td_QGroupBox, QLabel as _td_QLabel, QMessageBox as _td_QMessageBox, QPushButton as _td_QPushButton
from ..i18n.qtx import tbar as _tdbar

AUTO_PREVIEW_MAX = 50_000


def _field_info(layer, name: str):
    """(có?, kiểu 'float'|'int'|'text'|…, số chữ số thập phân lưu được, độ dài)."""
    if layer is None or not name:
        return False, "float", 0, 0
    i = layer.fields().indexOf(name)
    if i < 0:
        return False, "float", 0, 0
    f = layer.fields().at(i)
    return True, AW.kind_of(f), max(0, f.precision()), max(0, f.length())


def sample_values(layer, names: list, limit: int = 2000) -> tuple:
    """Giá trị của tối đa `limit` đối tượng đầu ở các trường names (không đọc hình) → (cột 1, cột 2, …)."""
    from qgis.core import QgsFeatureRequest

    from .cnbd_stt_dialog import NO_GEOM

    idx = [layer.fields().indexOf(n) for n in names]
    req = QgsFeatureRequest().setFlags(NO_GEOM).setSubsetOfAttributes([i for i in idx if i >= 0]).setLimit(limit)
    cols = [[] for _ in names]
    for f in layer.getFeatures(req):
        for k, i in enumerate(idx):
            cols[k].append(f.attribute(i) if i >= 0 else None)
    return tuple(cols)


# ---------------------------------------------------------------- ghi nhiều trường
def write_cells(layer, writes: dict, olds: dict, new_fields: list, title: str, commit: bool, progress=None,
                cancelled=None) -> dict:
    """writes: {fid: {tên trường: giá trị mới}}, olds: {fid: {tên: giá trị cũ}} → MỘT lệnh hoàn tác; trường mới tạo
    trong cùng lệnh. Lỗi / Hủy giữa chừng → bỏ cả lệnh (dữ liệu về như cũ)."""
    res = {"written": 0, "cells": 0, "errors": [], "committed": False, "cancelled": False, "started": False}
    was_editable = layer.isEditable()
    if not was_editable:
        if not layer.startEditing():
            res["errors"].append("Lớp không cho sửa (chỉ đọc hoặc nguồn dữ liệu không hỗ trợ ghi).")
            return res
        res["started"] = True
    layer.beginEditCommand(f"{APP}: {title}")
    ok = False
    try:
        for nf in new_fields:
            if layer.fields().indexOf(nf.name()) < 0 and not layer.addAttribute(QgsField(nf)):
                raise RuntimeError(f"Không thêm được trường {nf.name()} (nguồn dữ liệu không cho thêm trường?)")
        idx = {}
        n = len(writes)
        for k, (fid, vals) in enumerate(writes.items()):
            new_map, old_map = {}, {}
            for name, v in vals.items():
                if name not in idx:
                    idx[name] = layer.fields().indexOf(name)
                    if idx[name] < 0:
                        raise RuntimeError(f"Lớp không có trường {name}")
                new_map[idx[name]] = v
                old_map[idx[name]] = olds.get(fid, {}).get(name)
            if layer.changeAttributeValues(fid, new_map, old_map):
                res["written"] += 1
                res["cells"] += len(new_map)
            elif len(res["errors"]) < 20:
                res["errors"].append(f"FID {fid}: QGIS không nhận giá trị")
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
        _log_note("ui.coordupd_dialog:write_cells", e)
    if not ok:
        layer.destroyEditCommand()
        if res["started"]:
            layer.rollBack()
        res["written"] = res["cells"] = 0
        return res
    layer.endEditCommand()
    if commit:
        if layer.commitChanges(not was_editable):
            res["committed"] = True
        else:
            res["errors"] += [str(e) for e in layer.commitErrors()][:20]
    layer.triggerRepaint()
    return res


def write_log_cells(layer, kind: str, writes: dict, olds: dict, committed: bool) -> str:
    folder = S.data_root(LOG_SUB)
    os.makedirs(folder, exist_ok=True)
    now = dt.datetime.now()
    path = os.path.join(folder, f"{_safe(layer.name())}_{kind}_{now:%Y%m%d_%H%M%S}.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["fid", "truong", "gia_tri_cu", "gia_tri_moi", "thoi_diem", "chuc_nang", "lop", "da_luu_tep"])
        for fid, vals in writes.items():
            for name, new in vals.items():
                old = olds.get(fid, {}).get(name)
                w.writerow([SAFE.cell(x) for x in (fid, name, "" if C.is_blank(old) else old, "" if C.is_blank(new) else new,
                                                   now.isoformat(timespec="seconds"), kind, layer.name(),
                                                   "co" if committed else "chua")])
    return path


def restore_cells(iface, layer_id: str, writes: dict, olds: dict, commit: bool, title: str) -> dict:
    """Trả giá trị cũ cho các ô còn đúng giá trị plugin đã ghi (ô bạn sửa tiếp sau đó giữ nguyên)."""
    lyr = QgsProject.instance().mapLayer(layer_id)
    if not isinstance(lyr, QgsVectorLayer):
        return {"written": 0, "kept": 0, "errors": ["Lớp không còn trong dự án."]}
    names = sorted({n for v in writes.values() for n in v})
    names = [n for n in names if lyr.fields().indexOf(n) >= 0]
    cur = {fid: dict(zip(names, vals)) for fid, vals, _g in read_features(lyr, names, fids=list(writes))}
    back, olds2, kept = {}, {}, 0
    for fid, vals in writes.items():
        for name, new in vals.items():
            c = cur.get(fid, {}).get(name)
            if name in names and fid in cur and _same(c, new):
                back.setdefault(fid, {})[name] = olds.get(fid, {}).get(name)
                olds2.setdefault(fid, {})[name] = c
            else:
                kept += 1
    res = write_cells(lyr, back, olds2, [], f"Khôi phục — {title}", commit and not lyr.isModified())
    res["kept"] = kept
    if iface is not None:
        msg = f"Đã trả giá trị cũ cho {res['cells']} ô"
        if kept:
            msg += f"; giữ {kept} ô đã bị sửa tiếp sau đó"
        if res["errors"]:
            _tdbar(iface.messageBar()).pushWarning(APP, msg + ". Lỗi: " + SAFE.esc("; ".join(res["errors"][:3])))
        else:
            _tdbar(iface.messageBar()).pushSuccess(APP, msg + ("." if res.get("committed") else " (chưa Lưu lớp)."))
    return res


def _same(a, b) -> bool:
    if C.is_blank(a) and C.is_blank(b):
        return True
    x, y = C.number_of(a), C.number_of(b)
    if x is not None and y is not None and not isinstance(a, str) and not isinstance(b, str):
        return abs(x - y) <= 1e-9 * max(1.0, abs(x))
    return C.text_of(a) == C.text_of(b)


# ---------------------------------------------------------------- hộp
class CoordDialog(_Base):
    KIND = "coord"
    SEL_DEFAULT = True       # có đối tượng đang chọn → mặc định chỉ cập nhật đối tượng chọn
    TITLE = "Cập nhật tọa độ vào lớp (VN-2000 + WGS 84)"
    INTRO = ("Ghi tọa độ tâm từng lô (hoặc điểm) vào bảng thuộc tính — VN-2000 X (Bắc), Y (Đông) theo kinh tuyến trục "
             "của tỉnh và WGS 84 kinh độ, vĩ độ, cùng một lần. Hệ tọa độ của lớp được tự nhận: lớp VN-2000 lấy thẳng X, "
             "Y; kinh độ, vĩ độ đổi bằng 7 tham số QĐ 05/2007. Trường chưa có thì tạo. Xem trước rồi mới ghi — một lần "
             "Ctrl+Z hoàn tác.")
    TONES = {"change": "#c8e6c9", "flag": "#fff3cd"}
    FILTER = "Chỉ hiện lô có tọa độ thay đổi"
    SEL_TIP = "Chỉ ghi tọa độ cho các lô đang chọn"

    def __init__(self, iface, layer=None, parent=None):
        super().__init__(iface, layer, parent)
        self.setObjectName("td_coord470")
        self.olds: dict = {}

    def build(self):
        f = self.form
        self.src_lbl = _td_QLabel("")
        self.src_lbl.setTextFormat(Qt.TextFormat.PlainText)      # the CRS description comes from the data file
        self.src_lbl.setWordWrap(True)
        self.src_lbl.setStyleSheet("color:#0d47a1;")
        f.addRow(self.src_lbl)
        # VN-2000
        g1 = _td_QGroupBox("VN-2000 (mét)")
        f1 = QFormLayout(g1)
        self.cb_vn = _td_QCheckBox("Ghi tọa độ VN-2000")
        self.cb_vn.setChecked(True)
        self.c_x = _combo([], editable=True)
        self.c_y = _combo([], editable=True)
        self.c_ktt = QComboBox()
        self.c_ktt.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.c_ktt.setMinimumContentsLength(30)
        self.c_axis = QComboBox()
        for k, t in CU.AXES.items():
            self.c_axis.addItem(t, k)
        self.c_axis.setToolTip("Hồ sơ địa chính (TT 26/2024): X là tọa độ Bắc, Y là tọa độ Đông. Chọn kiểu MapInfo khi các "
                               "trường X, Y của bạn đang ghi Đông trước (X ≈ 500.000)")
        self.s_dvn = QSpinBox()
        self.s_dvn.setRange(0, 4)
        self.s_dvn.setSuffix(" chữ số thập phân")
        self.axis_note = _td_QLabel("")
        self.axis_note.setTextFormat(Qt.TextFormat.PlainText)    # names of fields
        self.axis_note.setWordWrap(True)
        self.axis_note.setStyleSheet("color:#e65100;")
        f1.addRow("", self.cb_vn)
        f1.addRow("Trường X", self.c_x)
        f1.addRow("Trường Y", self.c_y)
        f1.addRow("Quy ước trục", self.c_axis)
        f1.addRow("", self.axis_note)
        f1.addRow("Kinh tuyến trục", self.c_ktt)
        f1.addRow("Làm tròn", self.s_dvn)
        f.addRow(g1)
        # WGS 84
        g2 = _td_QGroupBox("WGS 84 (độ thập phân)")
        f2 = QFormLayout(g2)
        self.cb_ll = _td_QCheckBox("Ghi kinh độ, vĩ độ WGS 84")
        self.cb_ll.setChecked(True)
        self.c_lon = _combo([], editable=True)
        self.c_lat = _combo([], editable=True)
        self.s_dll = QSpinBox()
        self.s_dll.setRange(4, 9)
        self.s_dll.setSuffix(" chữ số thập phân")
        self.s_dll.setToolTip("6 chữ số ≈ 0,1 m; 7 ≈ 1 cm")
        self.cb_dms = _td_QCheckBox("Ghi thêm dạng độ phút giây (chữ), vd 105°30'12.34\"E")
        self.c_lon_dms = _combo([], editable=True)
        self.c_lat_dms = _combo([], editable=True)
        f2.addRow("", self.cb_ll)
        f2.addRow("Trường kinh độ", self.c_lon)
        f2.addRow("Trường vĩ độ", self.c_lat)
        f2.addRow("Làm tròn", self.s_dll)
        f2.addRow("", self.cb_dms)
        dw = QWidget()
        dh = QHBoxLayout(dw)
        dh.setContentsMargins(0, 0, 0, 0)
        dh.addWidget(self.c_lon_dms, 1)
        dh.addWidget(self.c_lat_dms, 1)
        f2.addRow("Trường kinh độ / vĩ độ (chữ)", dw)
        f.addRow(g2)
        # chung
        self.c_point = QComboBox()
        for k, t in CU.POINTS.items():
            self.c_point.addItem(t, k)
        self.cb_kttf = _td_QCheckBox("Ghi kinh tuyến trục đã dùng vào trường")
        self.c_kttf = _combo([], editable=True)
        kw = QWidget()
        kh = QHBoxLayout(kw)
        kh.setContentsMargins(0, 0, 0, 0)
        kh.addWidget(self.cb_kttf)
        kh.addWidget(self.c_kttf, 1)
        self.cb_blank = _td_QCheckBox("Chỉ ghi ô còn trống (giữ tọa độ đã có)")
        f.addRow("Điểm lấy tọa độ", self.c_point)
        f.addRow("", kw)
        f.addRow("", self.cb_blank)
        o = S.json_get("coord470_opts", {})
        self.cb_vn.setChecked(bool(o.get("vn", True)))
        self.cb_ll.setChecked(bool(o.get("ll", True)))
        self.s_dvn.setValue(int(o.get("dec_vn", 2)))
        self.s_dll.setValue(int(o.get("dec_ll", 6)))
        self.cb_dms.setChecked(bool(o.get("dms", False)))
        self.cb_kttf.setChecked(bool(o.get("kttf", False)))
        self.cb_blank.setChecked(bool(o.get("only_blank", False)))
        i = self.c_point.findData(o.get("point", "inside"))
        self.c_point.setCurrentIndex(max(0, i))
        for cb in (self.cb_vn, self.cb_ll, self.cb_dms, self.cb_kttf):
            cb.toggled.connect(lambda _b: self._enable())
        self.c_x.editTextChanged.connect(lambda _t: self._axis_check())
        self.c_y.editTextChanged.connect(lambda _t: self._axis_check())
        self.c_axis.currentIndexChanged.connect(lambda _i: self._axis_check(user=True))
        self.watch(self.cb_vn, self.c_x, self.c_y, self.c_ktt, self.c_axis, self.s_dvn, self.cb_ll, self.c_lon,
                   self.c_lat, self.s_dll, self.cb_dms, self.c_lon_dms, self.c_lat_dms, self.c_point, self.cb_kttf,
                   self.c_kttf, self.cb_blank)

    def _enable(self):
        vn, ll = self.cb_vn.isChecked(), self.cb_ll.isChecked()
        for w in (self.c_x, self.c_y, self.c_axis, self.c_ktt, self.s_dvn):
            w.setEnabled(vn)
        for w in (self.c_lon, self.c_lat, self.s_dll, self.cb_dms):
            w.setEnabled(ll)
        for w in (self.c_lon_dms, self.c_lat_dms):
            w.setEnabled(ll and self.cb_dms.isChecked())
        self.c_kttf.setEnabled(vn and self.cb_kttf.isChecked())

    # ---------------------------------------------------------------- trường, kinh tuyến trục
    def fill_fields(self, names, mem):
        from ..core import coords as CO

        lyr = self.layer
        info = CU.source_info(lyr.crs() if lyr is not None else None)
        self._src = info
        self.src_lbl.setText("Hệ tọa độ: " + info["text"])
        for c, role in ((self.c_x, "xn"), (self.c_y, "ye"), (self.c_lon, "lon"), (self.c_lat, "lat"),
                        (self.c_kttf, "ktt"), (self.c_lon_dms, "lon_dms"), (self.c_lat_dms, "lat_dms")):
            fill_combo(c, names, mem.get("f_" + role) or CU.suggest_field(names, role) or CU.DEFAULT_NAMES[role])
        self._plain_xy(names, mem)
        self.c_ktt.blockSignals(True)
        self.c_ktt.clear()
        if info["kind"] == "vn_tm3":
            self.c_ktt.addItem(f"{CU.KTT_MODES['layer']} — {CO.fmt_ktt(info['ktt'])}", "layer")
        self.c_ktt.addItem(CU.KTT_MODES["province"] + " — cần ranh tỉnh đã nạp", "province")
        self.c_ktt.insertSeparator(self.c_ktt.count())
        for k, provs in CO.all_ktt():
            self.c_ktt.addItem(f"{CO.fmt_ktt(k)} — {provs}", float(k))
        want = mem.get("ktt_mode")
        i = self.c_ktt.findData(want) if want is not None else -1
        if i < 0:
            if info["kind"] == "vn_tm3":
                i = self.c_ktt.findData("layer")
            else:
                from ..core.layer_ident import crs_ktt

                pk = crs_ktt(QgsProject.instance().crs())
                i = self.c_ktt.findData(float(pk)) if pk is not None else -1
                if i < 0:
                    i = self.c_ktt.findData("province")
        self.c_ktt.setCurrentIndex(max(0, i))
        self.c_ktt.blockSignals(False)
        ax = mem.get("axis") or "north_x"
        self.c_axis.blockSignals(True)
        self.c_axis.setCurrentIndex(max(0, self.c_axis.findData(ax)))
        self.c_axis.blockSignals(False)
        self._axis_check()
        self._enable()

    def _plain_xy(self, names: list, mem: dict):
        """Lớp có sẵn cặp trường tên đúng “X”, “Y” chứa tọa độ VN-2000 (kiểu nào cũng được) mà chưa có trường X_VN2000:
        dùng luôn cặp đó (quy ước trục tự nhận theo số đang có)."""
        lyr = self.layer
        if lyr is None or mem.get("f_xn") or lyr.fields().indexOf(combo_value(self.c_x)) >= 0:
            return
        px = [n for n in names if C.norm_name(n) == "x"]
        py = [n for n in names if C.norm_name(n) == "y"]
        if len(px) != 1 or len(py) != 1:
            return
        xs, ys = sample_values(lyr, [px[0], py[0]], 500)
        kind, _nx, _ex = CU.detect_axis(xs, ys)
        if kind is not None:
            fill_combo(self.c_x, names, px[0])
            fill_combo(self.c_y, names, py[0])

    def _axis_check(self, user: bool = False):
        """Đọc số đang có ở cặp trường X / Y: đang ghi kiểu MapInfo (X = Đông) thì tự chọn quy ước đó (và báo)."""
        try:
            self._axis_check_inner(user)
        finally:
            self.axis_note.setVisible(bool(self.axis_note.text()))

    def _axis_check_inner(self, user: bool):
        lyr = self.layer
        self.axis_note.setText("")
        if lyr is None:
            return
        x, y = combo_value(self.c_x), combo_value(self.c_y)
        if lyr.fields().indexOf(x) < 0 or lyr.fields().indexOf(y) < 0 or x == y:
            return
        xs, ys = sample_values(lyr, [x, y], 2000)
        kind, nx, ex = CU.detect_axis(xs, ys)
        if kind is None:
            return
        cur = self.c_axis.currentData()
        if kind != cur:
            if not user:
                self.c_axis.blockSignals(True)
                self.c_axis.setCurrentIndex(self.c_axis.findData(kind))
                self.c_axis.blockSignals(False)
                self.axis_note.setText(f"Số đang có ở {x} / {y} ghi kiểu “{CU.AXES[kind]}” ({_n(max(nx, ex))} lô) — "
                                       "đã chọn quy ước này để không đảo trục dữ liệu cũ.")
            else:
                self.axis_note.setText(f"⚠ Số đang có ở {x} / {y} ghi kiểu “{CU.AXES[kind]}” — quy ước bạn chọn sẽ "
                                       "đảo trục so với dữ liệu cũ.")

    # ---------------------------------------------------------------- tùy chọn
    def options(self):
        d = self.c_ktt.currentData()
        mode = d if d in ("layer", "province") else "fixed"
        return {"vn": self.cb_vn.isChecked(), "x": combo_value(self.c_x), "y": combo_value(self.c_y),
                "axis": self.c_axis.currentData(), "ktt_mode": mode, "ktt": None if mode != "fixed" else float(d),
                "dec_vn": self.s_dvn.value(), "ll": self.cb_ll.isChecked(), "lon": combo_value(self.c_lon),
                "lat": combo_value(self.c_lat), "dec_ll": self.s_dll.value(), "dms": self.cb_dms.isChecked(),
                "lon_dms": combo_value(self.c_lon_dms), "lat_dms": combo_value(self.c_lat_dms),
                "point": self.c_point.currentData(), "kttf": self.cb_kttf.isChecked(), "ktt_name":
                combo_value(self.c_kttf), "only_blank": self.cb_blank.isChecked(), "sel": self.chk_sel.isChecked()}

    def targets(self, o) -> list:
        lyr = self.layer
        out = []
        roles = []
        if o["vn"]:
            xn, ye = (o["x"], o["y"]) if o["axis"] == "north_x" else (o["y"], o["x"])
            roles += [("xn", xn, o["dec_vn"]), ("ye", ye, o["dec_vn"])]
            if o["kttf"]:
                roles.append(("ktt", o["ktt_name"], 4))
        if o["ll"]:
            roles += [("lon", o["lon"], o["dec_ll"]), ("lat", o["lat"], o["dec_ll"])]
            if o["dms"]:
                roles += [("lon_dms", o["lon_dms"], 2), ("lat_dms", o["lat_dms"], 2)]
        for role, name, dec in roles:
            ex, kind, prec, length = _field_info(lyr, name)
            if not ex and role in ("lon_dms", "lat_dms"):
                kind = "text"
            out.append(CU.Target(role, name, kind, dec, ex, prec if kind == "float" else 0, length))
        return out

    def check_options(self, o):
        if not o["vn"] and not o["ll"]:
            return "Chọn ít nhất một loại tọa độ (VN-2000 hoặc WGS 84)."
        if getattr(self, "_src", {}).get("kind") == "none":
            return self._src["text"]
        ts = self.targets(o)
        names = [t.name for t in ts]
        if any(not n for n in names):
            return "Nhập đủ tên các trường ghi tọa độ."
        if len(set(names)) < len(names):
            return "Mỗi loại tọa độ cần một trường riêng (đang trùng tên trường)."
        shp = shapefile(self.layer)
        for t in ts:
            if not t.exists and shp and len(t.name.encode("utf-8")) > 10:
                return f"Shapefile chỉ cho tên trường tối đa 10 ký tự: «{t.name}» quá dài."
            if t.exists and t.kind not in ("float", "int", "text"):
                return f"Trường {t.name} không phải số hoặc chữ — chọn trường khác."
            if t.exists and t.role in ("lon_dms", "lat_dms") and t.kind != "text":
                return f"Trường {t.name} phải là trường chữ (độ phút giây)."
        if o["vn"] and o["ktt_mode"] == "layer" and self._src.get("kind") != "vn_tm3":
            return "Lớp không ở hệ VN-2000 / TM-3: chọn kinh tuyến trục theo tỉnh hoặc một kinh tuyến trục."
        if o["vn"] and o["ktt_mode"] == "province" and CU.provinces_at([(105.8, 21.0)]) is None:
            return ("Chưa nạp ranh tỉnh nên không chọn được kinh tuyến trục theo tỉnh — chọn một kinh tuyến trục trong "
                    "danh sách (hoặc nạp ranh ở Công cụ ▸ Xã / tỉnh mới).")
        return ""

    def remember(self):
        o = self._opts
        S.json_put("coord470_opts", {"vn": o["vn"], "ll": o["ll"], "dec_vn": o["dec_vn"], "dec_ll": o["dec_ll"],
                                     "dms": o["dms"], "kttf": o["kttf"], "only_blank": o["only_blank"],
                                     "point": o["point"]})
        return {"f_xn": o["x"], "f_ye": o["y"], "f_lon": o["lon"], "f_lat": o["lat"], "f_ktt": o["ktt_name"],
                "f_lon_dms": o["lon_dms"], "f_lat_dms": o["lat_dms"], "ktt_mode": self.c_ktt.currentData(),
                "axis": o["axis"]}

    # ---------------------------------------------------------------- tính
    def compute(self, o, progress):
        from ..core.fingerprint import layer_geom_kind

        lyr = self.layer
        conv = CU.Converter(lyr.crs())
        if conv.kind == "none":
            raise ValueError(conv.info["text"])
        gk = layer_geom_kind(lyr)
        ts = self.targets(o)
        names = [t.name if t.exists else "" for t in ts]
        rows = read_features(lyr, names, geom=True, progress=progress)
        sel = self.selected_fids(o) if o["sel"] else None
        pts = {}
        notes = {}
        for fid, _v, g in rows:
            if sel is not None and fid not in sel:
                continue
            p = CU.rep_point(g, gk, o["point"])
            if p is None:
                continue
            try:
                lon, lat = conv.lonlat(p.x(), p.y())
            except Exception as e:  # noqa: BLE001 — điểm không đổi được: báo ở dòng của lô
                notes[fid] = f"không đổi được tọa độ: {e}"
                continue
            pts[fid] = (p.x(), p.y(), lon, lat)
        provs = {}
        if o["vn"] and o["ktt_mode"] == "province" and pts:
            fids = list(pts)
            got = CU.provinces_at([(pts[f][2], pts[f][3]) for f in fids]) or []
            provs = dict(zip(fids, got))
        from ..core import coords as CO

        preferred = conv.src_ktt
        recs = []
        fpr = []
        self.olds = {}
        roles = {t.role for t in ts}
        for fid, v, _g in rows:
            cur = {t.role: v[i] for i, t in enumerate(ts)}
            self.olds[fid] = {t.name: v[i] for i, t in enumerate(ts) if t.exists}
            r = CU.CoordRec(fid, {}, cur, notes.get(fid, ""))
            if fid in pts:
                x, y, lon, lat = pts[fid]
                vals = {}
                if o["ll"]:
                    vals["lon"], vals["lat"] = lon, lat
                    if "lon_dms" in roles:
                        vals["lon_dms"] = CU.dms(lon, "E", "W")
                        vals["lat_dms"] = CU.dms(lat, "N", "S")
                if o["vn"]:
                    k = None
                    if o["ktt_mode"] == "layer":
                        k = conv.src_ktt
                    elif o["ktt_mode"] == "fixed":
                        k = o["ktt"]
                    else:
                        pv = provs.get(fid)
                        r.province = pv or ""
                        if pv:
                            k = CO.ktt_choice(pv, lon, preferred)[0]
                        elif preferred is not None:
                            k = preferred
                            r.note = "ngoài ranh tỉnh đã nạp — dùng kinh tuyến trục của lớp"
                        else:
                            r.note = "ngoài ranh tỉnh đã nạp — không xác định được kinh tuyến trục, bỏ qua X, Y"
                    if k is not None:
                        xn, ye = conv.vn2000(x, y, lon, lat, k)
                        vals["xn"], vals["ye"] = xn, ye
                        if "ktt" in roles:
                            vals["ktt"] = k
                r.vals = vals
                fpr.append((fid, round(x, 4), round(y, 4), *[C.text_of(c) for c in cur.values()]))
            else:
                fpr.append((fid, None, *[C.text_of(c) for c in cur.values()]))
            recs.append(r)
        plan = CU.plan_coords(recs, ts, o["only_blank"], sel)
        for t in ts:
            if t.exists and t.kind == "text" and t.length:
                long_ = [val for w in plan.writes.values() for n, val in w.items() if n == t.name
                         and len(str(val)) > t.length]
                if long_:
                    plan.warnings.append(f"Trường {t.name} chỉ chứa {t.length} ký tự: {_n(len(long_))} giá trị dài hơn "
                                         "sẽ bị nguồn dữ liệu cắt — chọn trường khác hoặc tạo trường mới.")
        self._targets = ts
        fp = C.fingerprint(fpr + [("sel", *sorted(sel or ())), ("crs", lyr.crs().toWkt()[:200])])
        by = {t.role: t.name for t in ts}
        headers = ["FID", f"{by.get('xn', 'X')} (Bắc) mới", "cũ", f"{by.get('ye', 'Y')} (Đông) mới", "cũ",
                   f"{by.get('lon', 'Kinh độ')} mới", "cũ", f"{by.get('lat', 'Vĩ độ')} mới", "cũ", "Kinh tuyến trục",
                   "Tỉnh", "Ghi chú"]
        return plan, fp, headers, set(range(9)), True

    def stats_text(self, plan, o):
        s = plan.stats
        scope = f"{_n(s['in_scope'])} lô đang chọn / " if o["sel"] else ""
        txt = (f"{scope}{_n(s['total'])} đối tượng · sẽ ghi <b>{_n(s['cells'])}</b> ô ở {_n(s['lots'])} lô · giữ nguyên "
               f"{_n(s['unchanged'])} lô")
        if s["kept"]:
            txt += f" · {_n(s['kept'])} ô đã có tọa độ giữ nguyên"
        if s["no_geom"]:
            txt += f" · <span style='color:#e65100'>{_n(s['no_geom'])} lô không tính được (không có hình)</span>"
        new = [t.name for t in getattr(self, "_targets", []) if not t.exists]
        if new:
            txt += f" · tạo trường mới: {SAFE.esc(', '.join(new))}"
        return txt

    # ---------------------------------------------------------------- ghi
    def _new_fields(self) -> list:
        out = []
        for t in self._targets:
            if t.exists:
                continue
            if t.role in ("lon_dms", "lat_dms"):
                out.append(QgsField(t.name, T_STR, "String", 24))
            elif t.role == "ktt":
                out.append(QgsField(t.name, T_DBL, "Real", 9, 4))
            else:
                out.append(QgsField(t.name, T_DBL, "Real", 14, t.decimals))
        return out

    def accept(self):
        if self._writing:
            return
        if self.plan is None or not self._fresh:
            self.stats.setText("Bấm <b>Tải xem trước</b> trước khi ghi.")
            return
        lyr, plan = self.layer, self.plan
        if not plan.writes:
            self._save_common()
            if self.iface is not None:
                _tdbar(self.iface.messageBar()).pushInfo(APP, f"{self.TITLE}: không có ô nào cần đổi — tọa độ đã đúng.")
            self.result_info = {"written": 0, "cells": 0}
            QDialog.accept(self)
            return
        try:   # dữ liệu còn như lúc xem trước?
            _p, fp, *_r = self.compute(self._opts, None)
        except Exception as e:  # noqa: BLE001
            fp = None
            _log_note("ui.coordupd_dialog:accept/fp", e)
        if fp != self._fp:
            self._stale("Dữ liệu của lớp đã đổi")
            _td_QMessageBox.warning(self, self.TITLE, "Dữ liệu của lớp đã đổi từ lúc xem trước. Bấm Tải xem trước rồi ghi lại.")
            return
        commit = self.chk_commit.isChecked() and self.chk_commit.isEnabled()
        try:
            from ..core import edit_guard as EG

            if commit and any(o.isEditable() and o.isModified() for o in EG.same_source_layers(lyr)):
                commit = False
                if self.iface is not None:
                    _tdbar(self.iface.messageBar()).pushWarning(
                        APP, "Một lớp khác đọc cùng tệp đang có thay đổi chưa lưu: plugin không tự Lưu để tránh lỗi lưu "
                             "“feature not found”. Kết quả nằm trong phiên sửa — bạn xem rồi Lưu.")
        except Exception as e:  # noqa: BLE001
            _log_note("ui.coordupd_dialog:accept/guard", e)
        self._writing = True
        self._cancel = False
        for w in (self.b_prev, self.b_ok, self.c_layer, self.tabs):
            w.setEnabled(False)
        self.stats.setText(f"Đang ghi tọa độ cho {_n(len(plan.writes))} lô… (Hủy để dừng và trả giá trị cũ)")
        try:
            res = write_cells(lyr, plan.writes, self.olds, self._new_fields(), self.TITLE, commit, self._progress,
                              lambda: self._cancel)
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
                log = write_log_cells(lyr, self.KIND, plan.writes, self.olds, res["committed"])
            except OSError as e:
                _log_note("ui.coordupd_dialog:accept/log", e)
        self.result_info["log"] = log
        self._save_common()
        self._report_cells(res, plan.writes, dict(self.olds), log, commit)
        QDialog.accept(self)

    def _report_cells(self, res, writes, olds, log, commit):
        msg = f"{self.TITLE}: đã ghi {_n(res['cells'])} ô ở {_n(res['written'])} lô"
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
            restore_cells(self.iface, lid, writes, olds, committed, title)

        b.clicked.connect(back)
        w.layout().addWidget(b)
        level = Qgis.MessageLevel.Warning if res["errors"] else Qgis.MessageLevel.Success
        bar.pushWidget(w, level, 20)


def mo_cap_nhat_toa_do(iface, layer=None, auto_preview: bool = True):
    """Mở hộp “Cập nhật tọa độ vào lớp (VN-2000 + WGS 84)”; tự xem trước khi lớp không quá lớn."""
    d = open_dialog("coord", CoordDialog, iface, layer)
    if d is not None and auto_preview and d.layer is not None and d.plan is None:
        try:
            if d.layer.featureCount() <= AUTO_PREVIEW_MAX and not d.check_options(d.options()):
                QTimer.singleShot(120, d.preview)
        except RuntimeError as e:
            _log_note("ui.coordupd_dialog:auto_preview", e)
    return d
