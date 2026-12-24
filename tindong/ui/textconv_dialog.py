"""Hộp “Chuyển mã chữ & Lưu thành…”: nhận bảng mã từng trường, đổi sang Unicode / TCVN3 / VNI / VIQR /
Windows-1258 / không dấu, đổi chữ hoa – thường, đổi tên trường; sửa tại chỗ (một lệnh hoàn tác) hoặc lưu bản sao ra 8
định dạng, nhiều lớp một lần, chạy nền."""
from __future__ import annotations

import os

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsProject, QgsTask, QgsVectorLayer,
                       QgsVectorLayerFeatureSource)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QFormLayout, QHBoxLayout, QHeaderView,
                                 QListWidget, QListWidgetItem, QProgressBar, QTableWidget, QTableWidgetItem,
                                 QVBoxLayout)

from .common import bind_progress
from .. import settings as S
from ..core import textconv as TC
from ..core import vnconv as VC
from . import fit
from ..core.log import note as _log_note
from .. import i18n as I18N
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QFileDialog as _td_QFileDialog, QGroupBox as _td_QGroupBox, QLabel as _td_QLabel, QPushButton as _td_QPushButton, QRadioButton as _td_QRadioButton, QgsTask as _td_QgsTask

TITLE = "Chuyển mã chữ & Lưu thành — Forest and Parcel Toolkit"
SRC_ITEMS = [("auto", "Tự nhận")] + [(k, v) for k, v in VC.ENCODINGS.items() if k != "khongdau"] + \
    [("utf8_loi", VC.READ_ONLY["utf8_loi"])]
DST_ITEMS = [(k, v) for k, v in VC.ENCODINGS.items()] + [("keep", "Không đổi trường này")]


SHORT_ENC = {"unicode": "Unicode", "nfd": "Unicode tổ hợp", "tcvn3": "TCVN3", "vni": "VNI", "viqr": "VIQR",
             "cp1258": "CP1258", "khongdau": "Không dấu", "utf8_loi": "UTF-8 đọc nhầm"}


def _narrow(cb, chars: int = 11):
    """Hộp chọn trong ô bảng: rộng theo ~chars ký tự thay vì theo mục dài nhất (bảng khỏi bị đẩy ra ngoài)."""
    cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    cb.setMinimumContentsLength(chars)
    cb.setToolTip(cb.currentText())
    cb.currentIndexChanged.connect(lambda _i, cb=cb: cb.setToolTip(cb.currentText()))


def _combo(items, cur):
    cb = QComboBox()
    for k, v in items:
        cb.addItem(v, k)
    cb.setCurrentIndex(max(0, cb.findData(cur)))
    return cb


class WriteTask(_td_QgsTask):
    """Ghi bản sao đã đổi cho nhiều lớp, lần lượt."""

    def __init__(self, jobs: list):
        super().__init__("Forest and Parcel Toolkit: chuyển mã chữ và lưu", QgsTask.Flag.CanCancel)
        self.jobs = jobs  # [dict(source, fields, crs, wkb, plans, path, fmt, dst_crs, ctx, rename, name, total)]
        self.results: list = []
        self.error = ""

    def run(self):
        try:
            n = len(self.jobs)
            for k, j in enumerate(self.jobs):
                if self.isCanceled():
                    return False

                def prog(p, k=k):
                    self.setProgress((k + p / 100.0) * 100.0 / n)

                st = TC.write_copy(j["source"], j["fields"], j["crs"], j["wkb"], j["plans"], j["path"], j["fmt"],
                                   j.get("dst_crs"), j.get("ctx"), j.get("rename", False), j.get("name", ""),
                                   prog, self.isCanceled, j.get("total", 0))
                st["layer"] = j.get("name", "")
                self.results.append(st)
            return True
        except InterruptedError:
            return False
        except Exception as e:  # noqa: BLE001
            import traceback

            self.error = f"{e}\n{traceback.format_exc()[-800:]}"
            return False


class TextConvDialog(_td_QDialog):
    def __init__(self, iface, layer=None, parent=None, plugin=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.iface = iface
        self.plugin = plugin
        self.task = None
        self.plans: dict = {}  # id lớp → [FieldPlan]
        self.setWindowTitle(TITLE)
        v = QVBoxLayout(self)
        intro = _td_QLabel("Nhận bảng mã từng trường chữ (TCVN3, VNI, VIQR, Windows-1258, Unicode tổ hợp, chữ UTF-8 bị đọc "
                       "nhầm) và đổi sang dạng bạn chọn. Sửa tại chỗ gói trong một lệnh hoàn tác; lưu thành tệp mới thì "
                       "lớp gốc giữ nguyên.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        top = QHBoxLayout()
        lb = QVBoxLayout()
        lb.addWidget(_td_QLabel("Lớp (tích để chạy nhiều lớp):"))
        self.layers = QListWidget()
        self.layers.setMaximumWidth(210)
        cur = layer or (iface.activeLayer() if iface is not None else None)
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and TC.text_fields(lyr):
                it = QListWidgetItem(lyr.name())
                it.setData(Qt.ItemDataRole.UserRole, lyr.id())
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Checked if (cur is not None and lyr.id() == cur.id())
                                 else Qt.CheckState.Unchecked)
                self.layers.addItem(it)
                if cur is not None and lyr.id() == cur.id():
                    self.layers.setCurrentItem(it)
        lb.addWidget(self.layers)
        top.addLayout(lb)
        rb = QVBoxLayout()
        f = QFormLayout()
        self.dst_all = _combo(DST_ITEMS[:-1], S.opt("tc_dst"))
        self.case_cb = _combo(list(VC.CASES.items()), "")
        self.trim_cb = _td_QCheckBox("Bỏ khoảng trắng thừa")
        self.rename_cb = _td_QCheckBox("Đổi cả tên trường TCVN3 / VNI sang Unicode")
        f.addRow("Đổi tất cả sang", self.dst_all)
        f.addRow("Chữ hoa / thường", self.case_cb)
        f.addRow("", self.trim_cb)
        f.addRow("", self.rename_cb)
        rb.addLayout(f)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Trường", "Nhận được", "Đọc theo", "Đổi sang", "Mẫu trước → sau"])
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        rb.addWidget(self.table, 1)
        top.addLayout(rb, 1)
        v.addLayout(top, 1)
        gb = _td_QGroupBox("Kết quả")
        g = QVBoxLayout(gb)
        self.r_inplace = _td_QRadioButton("Sửa tại chỗ (một lệnh hoàn tác; bạn tự Lưu lớp)")
        self.r_file = _td_QRadioButton("Lưu thành tệp mới (lớp gốc giữ nguyên)")
        grp = QButtonGroup(self)
        grp.addButton(self.r_inplace)
        grp.addButton(self.r_file)
        (self.r_file if S.opt("tc_mode") == "file" else self.r_inplace).setChecked(True)
        g.addWidget(self.r_inplace)
        g.addWidget(self.r_file)
        ff = QFormLayout()
        self.fmt = QComboBox()
        for k, (_d, _e, lab) in TC.FORMATS.items():
            self.fmt.addItem(lab, k)
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(S.opt("tc_fmt"))))
        self.crs_cb = QComboBox()
        self.crs_cb.addItem("Giữ hệ tọa độ của lớp", "")
        self.crs_cb.addItem("WGS 84 (EPSG:4326)", "EPSG:4326")
        pc = QgsProject.instance().crs()
        if pc.isValid():
            self.crs_cb.addItem(f"Hệ tọa độ project ({pc.authid()})", pc.authid())
        row = QHBoxLayout()
        self.out_dir = _td_QPushButton(S.opt("tc_dir") or os.path.expanduser("~"))
        self.out_dir.setToolTip("Thư mục ghi tệp mới (tên tệp = tên lớp + đuôi định dạng)")
        self.out_dir.clicked.connect(self._pick_dir)
        row.addWidget(self.out_dir, 1)
        ff.addRow("Định dạng", self.fmt)
        ff.addRow("Hệ tọa độ", self.crs_cb)
        ff.addRow("Thư mục", row)
        g.addLayout(ff)
        self.enc_note = _td_QLabel("")
        self.enc_note.setWordWrap(True)
        self.enc_note.setStyleSheet("color:#555;")
        g.addWidget(self.enc_note)
        v.addWidget(gb)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        v.addWidget(self.bar)
        self.msg = _td_QLabel("")
        self.msg.setTextFormat(Qt.TextFormat.PlainText)      # holds layer and field names from the data
        self.msg.setWordWrap(True)
        v.addWidget(self.msg)
        btn = QHBoxLayout()
        self.b_run = _td_QPushButton("Chạy")
        self.b_run.clicked.connect(lambda _c=False: self.run())
        self.b_stop = _td_QPushButton("Dừng")
        self.b_stop.clicked.connect(self.stop)
        b_close = _td_QPushButton("Đóng")
        b_close.clicked.connect(self.close)
        self.b_tcvn = _td_QPushButton("Chỉ hiển thị TCVN3 thành Unicode (không đổi dữ liệu)…")
        self.b_tcvn.setToolTip("Ô tích “TCVN3 → Unicode” ở bảng thuộc tính, biểu mẫu, nhãn — tùy chọn trong Cài đặt")
        self.b_tcvn.clicked.connect(lambda _c=False: self._tcvn_display())
        btn.addWidget(self.b_tcvn)
        btn.addStretch(1)
        for b in (self.b_run, self.b_stop, b_close):
            btn.addWidget(b)
        v.addLayout(btn)
        self.layers.currentItemChanged.connect(lambda *_a: self._show_layer())
        self.dst_all.currentIndexChanged.connect(lambda _i: self._apply_all())
        self.case_cb.currentIndexChanged.connect(lambda _i: self._apply_all())
        self.trim_cb.toggled.connect(lambda _c: self._apply_all())
        self.fmt.currentIndexChanged.connect(lambda _i: self._note())
        for r in (self.r_inplace, self.r_file):
            r.toggled.connect(lambda _c: self._note())
        self._show_layer()
        self.resize(1000, 680)

    # ---- dữ liệu
    def _layer_of(self, it):
        return QgsProject.instance().mapLayer(it.data(Qt.ItemDataRole.UserRole)) if it is not None else None

    def plans_for(self, lyr) -> list:
        if lyr.id() not in self.plans:
            ps = TC.plan(lyr, self.dst_all.currentData())
            for p in ps:
                p.case = self.case_cb.currentData() or ""
                p.trim = self.trim_cb.isChecked()
            self.plans[lyr.id()] = ps
        return self.plans[lyr.id()]

    def _apply_all(self):
        for ps in self.plans.values():
            for p in ps:
                if p.dst != "keep":
                    p.dst = self.dst_all.currentData()
                p.case = self.case_cb.currentData() or ""
                p.trim = self.trim_cb.isChecked()
        self._show_layer()

    def _show_layer(self):
        lyr = self._layer_of(self.layers.currentItem())
        self.table.setRowCount(0)
        if lyr is None:
            return
        personal = TC.personal_names(lyr)
        # trường có chữ có dấu / bảng mã cũ lên đầu, trường chỉ có chữ ASCII xuống cuối (chỉ đổi thứ tự hiển thị)
        ps = sorted(self.plans_for(lyr), key=lambda p_: (not p_.n, not p_.mixed))
        self.table.setRowCount(len(ps))
        for r, p in enumerate(ps):
            self.table.setItem(r, 0, QTableWidgetItem(p.name))
            det = VC.ENCODINGS.get(p.detected) or VC.READ_ONLY.get(p.detected, p.detected)
            full = f"{det} ({round(p.conf * 100)}%)" + (" — lẫn bảng mã" if p.mixed else "") if p.n else "chỉ chữ ASCII"
            txt = (f"{SHORT_ENC.get(p.detected, det)} {round(p.conf * 100)}%" + (" · lẫn mã" if p.mixed else "")
                   if p.n else "ASCII")
            it = I18N.uitem(QTableWidgetItem(txt))
            it.setToolTip(I18N.tr(full))
            if p.mixed:
                it.setBackground(Qt.GlobalColor.yellow)
            self.table.setItem(r, 1, it)
            cs = _combo(SRC_ITEMS, p.src)
            _narrow(cs)
            cs.currentIndexChanged.connect(lambda _i, p=p, cb=cs, lid=lyr.id(): self._set(p, "src", cb.currentData(), lid))
            self.table.setCellWidget(r, 2, cs)
            cd = _combo(DST_ITEMS, p.dst)
            _narrow(cd)
            cd.currentIndexChanged.connect(lambda _i, p=p, cb=cd, lid=lyr.id(): self._set(p, "dst", cb.currentData(), lid))
            self.table.setCellWidget(r, 3, cd)
            self.table.setItem(r, 4, QTableWidgetItem(self._sample(p, p.name in personal)))
        for c in range(4):
            self.table.resizeColumnToContents(c)
        self._note()

    def _sample(self, p, personal: bool) -> str:
        if personal:
            return "(trường dữ liệu cá nhân — không hiện mẫu)"
        if not p.samples:
            return ""
        s = p.samples[0]
        return f"{s[:30]} → {str(p.convert(s))[:30]}"

    def _set(self, p, key, val, lid):
        setattr(p, key, val)
        lyr = QgsProject.instance().mapLayer(lid)
        if lyr is not None:
            personal = TC.personal_names(lyr)
            for r in range(self.table.rowCount()):
                if self.table.item(r, 0) and self.table.item(r, 0).text() == p.name:
                    self.table.setItem(r, 4, QTableWidgetItem(self._sample(p, p.name in personal)))
        for c in range(4):
            self.table.resizeColumnToContents(c)
        self._note()

    def _note(self):
        fmt = self.fmt.currentData()
        dsts = {p.dst for ps in self.plans.values() for p in ps if p.active}
        enc = TC.file_encoding(fmt, dsts or {"unicode"})
        tc_note = (" TCVN3 không có chữ HOA mang dấu thanh (Á, Ộ…): các chữ này ghi như chữ thường, hiện thành chữ hoa khi "
                   "dùng phông .VnTimeH." if "tcvn3" in dsts else "")
        if self.r_inplace.isChecked():
            self.enc_note.setText("Sửa tại chỗ: giá trị đổi ngay trong lớp; Ctrl+Z hoặc Hoàn tác để quay lại; bấm Lưu "
                                  "lớp để ghi xuống tệp." + tc_note)
            return
        t = f"Bảng mã khi ghi: {enc}."
        if fmt in TC.WGS84_ONLY:
            t += " Định dạng này luôn ghi WGS 84."
        if fmt == "xlsx":
            t += " Excel chỉ giữ thuộc tính (không có hình)."
        if fmt == "dxf":
            t += " DXF chỉ giữ hình (không có thuộc tính)."
        if dsts & {"tcvn3", "vni"} and fmt not in TC.LEGACY_BYTES:
            t += " Chữ TCVN3 / VNI sẽ nằm trong tệp UTF-8: chỉ hợp khi phần mềm nhận đọc chữ “méo” như QGIS."
        if fmt == "shp":
            t += " Tên trường tự rút còn 10 ký tự không dấu, không trùng."
        self.enc_note.setText(t + tc_note)

    def _pick_dir(self):
        d = _td_QFileDialog.getExistingDirectory(self, TITLE, self.out_dir.text())
        if d:
            self.out_dir.setText(d)
            S.set_opt("tc_dir", d)

    def checked_layers(self) -> list:
        out = []
        for i in range(self.layers.count()):
            it = self.layers.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                lyr = self._layer_of(it)
                if lyr is not None:
                    out.append(lyr)
        if not out:
            lyr = self._layer_of(self.layers.currentItem())
            if lyr is not None:
                out.append(lyr)
        return out

    def _detect_again(self, lyr):
        """The text of the layer may have changed since the plan was made (converted, undone, edited): find the encodings
        again, or Unicode would be read as TCVN3 a second time. Your choices for each field stay."""
        old = self.plans.pop(lyr.id(), [])
        new = self.plans_for(lyr)
        by_name = {p.name: p for p in old}
        for k, p in enumerate(new):
            o = by_name.get(p.name) or (old[k] if len(old) == len(new) else None)       # by place: renamed field
            if o is not None:
                p.src, p.dst = o.src, o.dst

    def _tcvn_display(self) -> bool:
        """Turn on the “TCVN3 → Unicode” display of the ticked layers and open its options in Settings."""
        mgr = getattr(self.plugin, "attr_unicode", None)
        lyrs = self.checked_layers() if mgr is not None and mgr.running else []
        for lyr in lyrs:
            mgr.state(lyr).set_on(True)
        if lyrs:
            self.msg.setText(", ".join(x.name() for x in lyrs) + ": đã bật hiển thị TCVN3 → Unicode, dữ liệu không đổi.")
        a = _tcvn_display_action(self.plugin)
        if a is not None:
            a.trigger()
        return bool(lyrs)

    # ---- chạy
    def run(self, wait: bool = False):
        lyrs = self.checked_layers()
        if not lyrs:
            self.msg.setText("Chọn ít nhất một lớp.")
            return None
        for lyr in lyrs:
            self._detect_again(lyr)
        self._show_layer()
        S.set_opt("tc_dst", self.dst_all.currentData())
        S.set_opt("tc_fmt", self.fmt.currentData())
        S.set_opt("tc_mode", "inplace" if self.r_inplace.isChecked() else "file")
        rename = self.rename_cb.isChecked()
        if self.r_inplace.isChecked():
            out = []
            for lyr in lyrs:
                try:
                    counts = TC.convert_in_place(lyr, self.plans_for(lyr), rename)
                except ValueError as e:
                    out.append(f"{lyr.name()}: {e}")
                    continue
                self._refresh_tcvn(lyr)
                for p in self.plans_for(lyr):
                    if p.active:
                        p.src = "auto"          # the field no longer holds the encoding you chose to read it with
                self._detect_again(lyr)
                tot = sum(counts.values())
                out.append(f"{lyr.name()}: đổi {tot} ô" + (" (" + ", ".join(f"{k} {v}" for k, v in counts.items() if v)
                                                           + ")" if tot else "") + " — nhớ Lưu lớp")
            self._show_layer()
            self.msg.setText("; ".join(out))
            return out
        fmt = self.fmt.currentData()
        folder = self.out_dir.text()
        os.makedirs(folder, exist_ok=True)
        dst = self.crs_cb.currentData()
        jobs = []
        # files in the folder + paths of this run, ignoring case: Windows and the MapInfo driver do not tell “Lo” from “LO”
        taken = {os.path.join(folder, n).casefold() for n in os.listdir(folder)}
        for lyr in lyrs:
            base = os.path.join(folder, _safe(lyr.name()) + "_doi_ma")
            path = TC.out_path_for(base, fmt)
            k = 2
            while (path.casefold() in taken or os.path.exists(path)) and k < 100000:  # có chặn trên — không bao giờ lặp mãi
                path = TC.out_path_for(f"{base}_{k}", fmt)
                k += 1
            taken.add(path.casefold())
            jobs.append({"source": QgsVectorLayerFeatureSource(lyr), "fields": lyr.fields(), "crs": lyr.crs(),
                         "wkb": lyr.wkbType(), "plans": self.plans_for(lyr), "path": path, "fmt": fmt,
                         "dst_crs": QgsCoordinateReferenceSystem(dst) if dst else None,
                         "ctx": QgsProject.instance().transformContext(), "rename": rename, "name": lyr.name(),
                         "total": lyr.featureCount()})
        self.task = WriteTask(jobs)
        self.bar.setVisible(True)
        self.b_run.setEnabled(False)
        bind_progress(self.task, self.bar)
        if wait:
            ok = self.task.run()
            return self._done(ok)
        self.task.taskCompleted.connect(lambda: self._done(True))
        self.task.taskTerminated.connect(lambda: self._done(False))
        QgsApplication.taskManager().addTask(self.task)
        return None

    def _refresh_tcvn(self, lyr):
        try:
            mgr = getattr(self.plugin, "attr_unicode", None)
            if mgr is not None and mgr.running:
                # made here if needed: it also holds columns ticked in an earlier session. The ticks of converted columns
                # are set aside until the conversion is saved (undo brings them back)
                mgr.state(lyr).redetect()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.textconv_dialog:TextConvDialog._refresh_tcvn", _td_e)

    def stop(self):
        if self.task is not None:
            self.task.cancel()

    def _done(self, ok: bool):
        t = self.task
        self.task = None
        self.bar.setVisible(False)
        self.b_run.setEnabled(True)
        if t is None:
            return None
        if not ok:
            self.msg.setText("Không xong: " + ((t.error or "đã dừng").splitlines()[0]))
            return None
        lines = []
        for st in t.results:
            tot = sum(st["counts"].values())
            lines.append(f"{st['layer']} → {os.path.basename(st['path'])}: {st['features']} đối tượng, đổi {tot} ô, "
                         f"bảng mã {st['encoding']}" + (f", đổi tên {len(st['renamed'])} trường" if st["renamed"]
                                                        else "")
                         + (f", {st['refused']} đối tượng không ghi được" if st["refused"] else "")
                         + (f", {st['lost']} ô không giữ đủ chữ" if st["lost"] else ""))
        self.msg.setText("Đã ghi: " + "; ".join(lines))
        return t.results


def _tcvn_display_action(plugin):
    a = (getattr(plugin, "named", {}) or {}).get("tcvn3") if plugin is not None else None
    return a


def _safe(name: str) -> str:
    import re

    s = re.sub(r'[\\/:*?"<>|]+', "_", VC.strip_marks(name)).strip() or "lop"
    return s[:60]


def open_dialog(iface, layer, keep: list, plugin=None):
    d = TextConvDialog(iface, layer, plugin=plugin)
    keep.append(d)
    fit.show(d)
    return d
