"""Hộp “Dọn lớp (như Pack Table)” — xóa hàng trống / hàng không hình / chấm vụn sau khi cắt, gỡ phần vụn,
sửa cột fid trùng / trống, đánh số thứ tự, ghi lại tệp cho fid liên tục 1..N (như Pack Both Types of Data của MapInfo).
Lõi: core/pack.py. Mọi hàng sắp xóa được sao lưu ra GeoPackage trước; ghi lại tệp có kiểm từng hàng.
"""
from __future__ import annotations

import os

from qgis.core import QgsVectorLayer
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QApplication, QComboBox, QDoubleSpinBox, QGridLayout, QHBoxLayout, QMessageBox,
                                 QSpinBox, QVBoxLayout)

from ..core import pack as PK
from ..core import safe as K
from ..core.log import note as _log_note
from . import fit
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QGroupBox as _td_QGroupBox, QLabel as _td_QLabel, QMessageBox as _td_QMessageBox, QPushButton as _td_QPushButton
from ..i18n.qtx import tbar as _tdbar

TITLE = "Dọn lớp (như Pack Table) — Forest and Parcel Toolkit"
ASK = True          # kiểm thử đặt False: không hỏi xác nhận
RETRY_HOOK = None   # kiểm thử (ASK = False): hàm(chữ trong hộp) → True = bấm Thử lại khi bảng đang mở ở chương trình khác


def _n(x) -> str:
    return f"{x:,}".replace(",", ".")


class PackDialog(_td_QDialog):
    def __init__(self, iface, layer, parent=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.iface, self.layer = iface, layer
        self.sc: dict = {}
        self.result: dict = {}
        self.setWindowTitle(f"{TITLE.replace(' — Forest and Parcel Toolkit', '')} · {layer.name()}")
        v = QVBoxLayout(self)
        intro = _td_QLabel("Như <b>Pack Table</b> của MapInfo: bỏ hàng trống, hàng không hình, chấm vụn sau khi cắt, rồi "
                       "đóng gói tệp — <b>bỏ hẳn hàng đã xóa</b> (MapInfo hiện thành vạch xám) và <b>fid chạy liền "
                       "1..N</b>. Hàng sắp xóa luôn được <b>sao lưu</b> ra GeoPackage trong thư mục _td_saoluu cạnh tệp "
                       "trước khi xóa; tệp gốc cũ cũng được giữ.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        # ---- hàng cần dọn
        g1 = _td_QGroupBox("Hàng cần dọn")
        gl = QGridLayout(g1)
        self.cb_empty = _td_QCheckBox("Hàng trống: không có hình, mọi ô trống")
        self.cb_nogeom = _td_QCheckBox("Hàng không có hình nhưng còn dữ liệu")
        self.cb_tiny = _td_QCheckBox("Lô chấm vụn sau khi cắt (cả lô nhỏ hơn ngưỡng)")
        self.cb_parts = _td_QCheckBox("Gỡ phần vụn trong lô nhiều phần (giữ phần lớn)")
        self.sp_tiny = QDoubleSpinBox()
        self.sp_tiny.setDecimals(2)
        self.sp_tiny.setRange(0.01, 1000.0)
        self.sp_tiny.setValue(PK.TINY_M2)
        self.sp_tiny.setSuffix(" m²")
        self.sp_tiny.setToolTip("Hình / phần hình nhỏ hơn số này là chấm vụn (cắt lô bằng Split Features thường để lại "
                                "mảnh dưới 1 m²). Lô thật nhỏ nhất của bạn lớn hơn nhiều.")
        self.sp_tiny.valueChanged.connect(self._rescan)
        self.lb = {}
        self.sel_btn = {}
        rows = (("empty", self.cb_empty), ("nogeom", self.cb_nogeom), ("tiny", self.cb_tiny), ("parts", self.cb_parts))
        for r, (key, cb) in enumerate(rows):
            gl.addWidget(cb, r, 0)
            lb = _td_QLabel("…")
            lb.setMinimumWidth(70)
            gl.addWidget(lb, r, 1)
            b = _td_QPushButton("Chọn để xem")
            b.setToolTip("Chọn các hàng này trên lớp (mở bảng thuộc tính ▸ Show Selected Features để xem; lô có hình thì "
                         "phóng tới)")
            b.clicked.connect(lambda _c=False, k=key: self._select(k))
            gl.addWidget(b, r, 2)
            self.lb[key], self.sel_btn[key] = lb, b
        th = QHBoxLayout()
        th.addWidget(_td_QLabel("Ngưỡng chấm vụn:"))
        th.addWidget(self.sp_tiny)
        th.addStretch(1)
        gl.addLayout(th, len(rows), 0, 1, 3)
        v.addWidget(g1)
        # ---- số thứ tự
        g2 = _td_QGroupBox("Số thứ tự (auto fid)")
        g2l = QGridLayout(g2)
        self.cb_fid = _td_QCheckBox("Sửa cột “fid” trùng / trống: đánh lại 1..N theo thứ tự hàng")
        self.lb_fid = _td_QLabel("")
        self.lb_fid.setTextFormat(Qt.TextFormat.PlainText)
        g2l.addWidget(self.cb_fid, 0, 0, 1, 3)
        g2l.addWidget(self.lb_fid, 1, 0, 1, 3)
        self.cb_seq = _td_QCheckBox("Điền số thứ tự vào trường")
        self.c_seq = QComboBox()
        self.c_order = QComboBox()
        self.c_order.addItem("theo thứ tự hàng (fid)", "row")
        self.c_order.addItem("theo vị trí: bắc → nam, tây → đông", "pos")
        self.sp_start = QSpinBox()
        self.sp_start.setToolTip("Số bắt đầu khi đánh lại số thứ tự liên tục.")
        self.sp_start.setRange(0, 10 ** 8)
        self.sp_start.setValue(1)
        self.sp_start.setPrefix("bắt đầu từ ")
        g2l.addWidget(self.cb_seq, 2, 0)
        g2l.addWidget(self.c_seq, 2, 1)
        g2l.addWidget(self.c_order, 2, 2)
        g2l.addWidget(self.sp_start, 3, 1)
        self.cb_next = _td_QCheckBox("Lô mới vẽ tự lấy số kế tiếp (lớn nhất + 1) cho trường trên và cột fid — lưu trong "
                                 "project")
        g2l.addWidget(self.cb_next, 4, 0, 1, 3)
        v.addWidget(g2)
        # ---- ghi lại tệp
        g3 = _td_QGroupBox("Đóng gói tệp")
        g3l = QVBoxLayout(g3)
        self.cb_pack = _td_QCheckBox("Đóng gói tệp: bỏ hẳn hàng đã xóa, fid liền 1..N (như Pack Table của MapInfo)")
        self.lb_pack = _td_QLabel("")
        self.lb_pack.setWordWrap(True)
        g3l.addWidget(self.cb_pack)
        g3l.addWidget(self.lb_pack)
        v.addWidget(g3)
        self.status = _td_QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)     # names the layer
        v.addWidget(self.status)
        bb = QHBoxLayout()
        bb.addStretch(1)
        self.b_run = _td_QPushButton("Dọn")
        self.b_run.setDefault(True)
        self.b_run.clicked.connect(self.run)
        b_close = _td_QPushButton("Đóng")
        b_close.clicked.connect(self.close)
        bb.addWidget(self.b_run)
        bb.addWidget(b_close)
        v.addLayout(bb)
        self._fill_fields()
        self._rescan()

    # ---- quét
    def _fill_fields(self):
        self.c_seq.clear()
        flds = self.layer.fields()
        try:
            pk = set(self.layer.primaryKeyAttributes())
        except Exception as e:  # noqa: BLE001
            _log_note("ui.pack_dialog:_fill_fields", e)
            pk = set()
        prefer = ("stt_tong", "stt", "stt_moi", "sothutu", "id")
        names = [f.name() for i, f in enumerate(flds) if i not in pk and f.name().lower() != "fid" and
                 (f.isNumeric() or f.typeName().lower().startswith(("char", "str", "text")))]
        pos = {n: k for k, n in enumerate(names)}
        names.sort(key=lambda n: (prefer.index(n.lower()) if n.lower() in prefer else len(prefer), pos[n]))
        for n in names:
            self.c_seq.addItem(n, n)

    def _rescan(self, *_a):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.sc = PK.scan(self.layer, self.sp_tiny.value())
        except Exception as e:  # noqa: BLE001
            _log_note("ui.pack_dialog:_rescan", e)
            self.sc = {}
            self.status.setText(f"Không quét được lớp: {e}")
        finally:
            QApplication.restoreOverrideCursor()
        sc = self.sc or {}
        cnt = {"empty": len(sc.get("empty", [])), "nogeom": len(sc.get("nogeom", [])), "tiny": len(sc.get("tiny", [])),
               "parts": len(sc.get("tiny_parts", []))}
        for k, n in cnt.items():
            self.lb[k].setText(f"{_n(n)} hàng" if k != "parts" else f"{_n(n)} lô")
            self.sel_btn[k].setEnabled(n > 0)
        poly = bool(sc.get("poly"))
        for cb in (self.cb_tiny, self.cb_parts):
            cb.setEnabled(poly)
        self.sp_tiny.setEnabled(poly)
        self.cb_empty.setChecked(cnt["empty"] > 0)
        self.cb_nogeom.setChecked(False)          # còn dữ liệu: bạn xem rồi tự tích
        self.cb_tiny.setChecked(poly and cnt["tiny"] > 0)
        self.cb_parts.setChecked(poly and cnt["parts"] > 0)
        ff = sc.get("fid_field") or ""
        self.cb_fid.setEnabled(bool(ff))
        if ff:
            self.lb_fid.setText(f"Cột “{ff}”: {_n(sc.get('fid_dup', 0))} giá trị trùng, {_n(sc.get('fid_null', 0))} ô "
                                "trống. Lưu sang GeoPackage, QGIS dùng cột này làm fid — trùng / trống là lỗi.")
            self.cb_fid.setChecked(bool(sc.get("fid_dup") or sc.get("fid_null")))
        else:
            self.lb_fid.setText("Lớp không có cột thuộc tính tên “fid”.")
            self.cb_fid.setChecked(False)
        kind, why = sc.get("pack", ""), sc.get("pack_why", "")
        gaps = int(sc.get("gaps", 0) or 0)
        dd = sc.get("disk_deleted")
        disk = (f"<b>Tệp còn {_n(dd)} hàng đã xóa nhưng chưa đóng gói</b> — MapInfo hiện các hàng này thành vạch xám "
                "cho tới khi đóng gói. " if dd else "Tệp không còn hàng đã xóa. " if dd == 0 else "")
        if kind == "tab":
            self.cb_pack.setEnabled(True)
            self.cb_pack.setChecked(True)
            self.lb_pack.setText(disk + (f"fid hiện có {_n(gaps)} chỗ hở (hàng đã xóa vẫn giữ số). " if gaps else
                                         "fid đang liền; dọn xong sẽ ghi lại để liền tiếp. ") +
                                 "Ghi tệp TAB mới cùng bảng mã, kiểm từng hàng (chữ, số, hình lệch ≤ 1 mm) rồi thay tệp "
                                 "gốc tại chỗ (tên tệp giữ nguyên); bản tệp gốc cũ vào _td_saoluu. Bảng đang mở ở "
                                 "MapInfo thì plugin báo trước và chưa xóa gì — đóng bảng ở MapInfo rồi bấm Thử "
                                 "lại. Chỉ mục trường (.ind) của MapInfo không giữ: cần thì đặt lại trong MapInfo "
                                 "(Table Structure ▸ Indexed) cho cột số; cột chữ có chỉ mục thì GDAL lọc bỏ sót chữ "
                                 "có dấu.")
        elif kind == "gpkg":
            self.cb_pack.setEnabled(True)
            self.cb_pack.setChecked(gaps > 0)
            self.lb_pack.setText((f"fid có {_n(gaps)} chỗ hở. " if gaps else "fid đang liền. ") +
                                 "GeoPackage: ghi lớp này ra tệp mới …_pack.gpkg (fid 1..N) rồi chuyển lớp sang tệp mới; "
                                 "tệp gốc (có thể chứa lớp khác) giữ nguyên.")
        elif kind == "shp" and dd:
            self.cb_pack.setEnabled(True)
            self.cb_pack.setChecked(True)
            self.lb_pack.setText(disk + "QGIS thường tự đóng gói Shapefile khi lưu; còn hàng đã xóa là lần đó không đóng gói "
                                        "được (thường do chương trình khác đang mở tệp). Ghi tệp mới cùng bảng mã, kiểm "
                                        "từng hàng rồi thay tệp gốc tại chỗ; bản tệp gốc cũ vào _td_saoluu.")
        elif kind == "shp":
            self.cb_pack.setEnabled(False)
            self.cb_pack.setChecked(False)
            self.lb_pack.setText("Shapefile: QGIS tự đóng gói khi lưu — tệp không còn hàng đã xóa, fid luôn liền.")
        else:
            self.cb_pack.setEnabled(False)
            self.cb_pack.setChecked(False)
            self.lb_pack.setText(K.tip(f"Không ghi lại tệp: {why}."))
        self.status.setText(f"Lớp có {_n(sc.get('n', 0))} hàng. Lô chấm vụn và phần vụn chỉ xét lớp vùng."
                            if sc else self.status.text())

    def _select(self, key: str):
        sc = self.sc or {}
        ids = {"empty": sc.get("empty", []), "nogeom": sc.get("nogeom", []),
               "tiny": [i for i, _a in sc.get("tiny", [])], "parts": [i for i, _n, _a in sc.get("tiny_parts", [])]}[key]
        self.layer.selectByIds(list(ids))
        if key in ("tiny", "parts") and ids and self.iface is not None:
            try:
                self.iface.mapCanvas().zoomToSelected(self.layer)
                self.iface.mapCanvas().refresh()
            except Exception as e:  # noqa: BLE001
                _log_note("ui.pack_dialog:_select", e)
        self.status.setText(f"Đã chọn {_n(len(ids))} hàng trên lớp “{self.layer.name()}”.")

    # ---- dọn
    def options(self) -> dict:
        return {"del_empty": self.cb_empty.isChecked(), "del_nogeom": self.cb_nogeom.isChecked(),
                "del_tiny": self.cb_tiny.isChecked() and self.cb_tiny.isEnabled(),
                "fix_parts": self.cb_parts.isChecked() and self.cb_parts.isEnabled(),
                "fix_fid": self.cb_fid.isChecked() and self.cb_fid.isEnabled(),
                "seq_field": (self.c_seq.currentData() or "") if self.cb_seq.isChecked() else "",
                "seq_order": self.c_order.currentData(), "seq_start": self.sp_start.value(),
                "auto_next": self.cb_next.isChecked(), "pack": self.cb_pack.isChecked() and self.cb_pack.isEnabled()}

    def _plan_text(self, o: dict) -> list:
        sc = self.sc or {}
        out = []
        if o["del_empty"] and sc.get("empty"):
            out.append(f"xóa {_n(len(sc['empty']))} hàng trống")
        if o["del_nogeom"] and sc.get("nogeom"):
            out.append(f"xóa {_n(len(sc['nogeom']))} hàng không hình (còn dữ liệu)")
        if o["del_tiny"] and sc.get("tiny"):
            out.append(f"xóa {_n(len(sc['tiny']))} lô chấm vụn < {self.sp_tiny.value():g} m²")
        if o["fix_parts"] and sc.get("tiny_parts"):
            out.append(f"gỡ phần vụn ở {_n(len(sc['tiny_parts']))} lô")
        if o["fix_fid"]:
            out.append(f"đánh lại cột “{sc.get('fid_field')}” 1..N")
        if o["seq_field"]:
            out.append(f"điền số thứ tự vào “{o['seq_field']}” ({self.c_order.currentText()})")
        if o["auto_next"]:
            out.append("lô mới vẽ tự lấy số kế tiếp")
        if o["pack"]:
            dd = sc.get("disk_deleted")
            out.append("đóng gói tệp: bỏ hẳn hàng đã xóa, fid liền 1..N" + (f" (tệp đang còn {_n(dd)} hàng đã xóa)" if dd
                                                                            else ""))
        return out

    def _held_box(self, held: list, what: str) -> bool:
        """báo bảng đang mở ở chương trình khác (MapInfo…). True = bạn đã đóng bảng và bấm Thử lại."""
        names = PK.holders_text(held)
        text = (f"Bảng “{self.layer.name()}” đang mở trong {names}.\n\n{what}\n\nĐóng bảng này trong {names} (MapInfo: "
                "File ▸ Close Table, hoặc đóng cửa sổ Browser / Map của bảng), rồi bấm Thử lại.")
        if not ASK:
            return bool(RETRY_HOOK is not None and RETRY_HOOK(text))
        box = _td_QMessageBox(QMessageBox.Icon.Warning, TITLE, K.tip(text), QMessageBox.StandardButton.NoButton, self)
        retry = box.addButton("Thử lại", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Để sau", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is retry

    def _pack_with_retry(self, lyr) -> dict:
        pk = PK.pack_file(lyr)
        while pk.get("kept") and (pk.get("holders") or pk.get("locked")):
            QApplication.restoreOverrideCursor()
            held = pk.get("holders") or [(0, "một chương trình khác (thường là MapInfo)")]
            again = self._held_box(held, "Các hàng đã xóa vẫn nằm trong tệp (MapInfo thấy thành vạch xám) cho tới khi tệp "
                                         "được đóng gói. Lớp vẫn dùng tệp gốc, dữ liệu không mất.")
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            if not again:
                break
            pk = PK.pack_file(lyr)
        return pk

    def run(self):
        o = self.options()
        plan = self._plan_text(o)
        if not plan:
            self.status.setText("Chưa chọn việc gì để làm.")
            return
        lyr = self.layer
        if lyr.isEditable() and lyr.isModified():
            _td_QMessageBox.warning(self, TITLE, K.tip(f"Lớp “{lyr.name()}” đang có thay đổi chưa lưu. Lưu (Save Layer Edits) "
                                                   "hoặc bỏ thay đổi trước, rồi bấm Dọn lại."))
            return
        if o["pack"] and (self.sc or {}).get("pack") in ("tab", "shp"):
            # bảng đang mở ở MapInfo / chương trình khác thì chưa xóa gì — xóa xong mà không đóng gói được thì
            while True:
                held = PK.lock_holders(PK.table_files(PK.source_path(lyr)), wait_s=1.0)
                if not held:
                    break
                if not self._held_box(held, "Plugin CHƯA xóa gì. Nếu xóa bây giờ, tệp không đóng gói được và MapInfo sẽ "
                                            "thấy các hàng vừa xóa thành vạch xám."):
                    self.status.setText(f"Chưa dọn: {PK.holders_text(held)} đang mở bảng này. Đóng bảng ở đó rồi bấm Dọn.")
                    return
        if ASK:
            text = f"Dọn lớp “{lyr.name()}”:\n• " + "\n• ".join(plan) + "\n\nHàng sắp xóa được sao lưu trước. Thực hiện?"
            if "<" in lyr.name() or "&lt;" in lyr.name():     # Qt looks for a tag in the first line; the plan has a plain “<”
                text = K.tip(text)
            r = _td_QMessageBox.question(self, TITLE, text,
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                return
        msgs, warn = [], False
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            res = PK.apply(lyr, self.sc, o)
            self.result = {"apply": res}
            if res["errors"]:
                raise RuntimeError("lưu lớp lỗi: " + "; ".join(res["errors"][:3]))
            if res["deleted"]:
                msgs.append(f"đã xóa {_n(res['deleted'])} hàng")
            if res["parts"]:
                msgs.append(f"gỡ phần vụn ở {_n(res['parts'])} lô")
            if res["fid"]:
                msgs.append(f"đánh lại fid {_n(res['fid'])} hàng")
            if res["seq"]:
                msgs.append(f"điền số thứ tự {_n(res['seq'])} hàng")
            if res["skipped"]:
                msgs.append(f"giữ lại {_n(len(res['skipped']))} hàng đã đổi sau lần quét")
            if o["auto_next"]:
                names = [n for n in (o["seq_field"], self.sc.get("fid_field")) if n]
                done = PK.set_auto_next(lyr, names)
                if done:
                    msgs.append("lô mới tự lấy số kế tiếp: " + ", ".join(done) + " (lưu project để giữ)")
            if o["pack"]:
                pk = self._pack_with_retry(lyr)
                self.result["pack"] = pk
                left = (pk.get("disk") or (None, None))[1]
                if pk.get("replaced") and left:
                    warn = True
                    msgs.append(f"ghi lại tệp nhưng {pk['why']}")
                elif pk.get("replaced"):
                    msgs.append(f"đã đóng gói tệp: {_n(pk['n'])} hàng, fid liền 1..{_n(pk['n'])}, không còn hàng đã xóa "
                                f"(MapInfo không còn vạch xám — bảng đang mở sẵn ở MapInfo thì đóng rồi mở lại); tệp gốc "
                                f"cũ ở {pk['old']}")
                elif pk.get("kept"):
                    warn = True
                    msgs.append(f"CHƯA ghi lại tệp — {pk['why']}" + (f" — tệp còn {_n(left)} hàng đã xóa, MapInfo sẽ "
                                                                      "thấy thành vạch xám" if left else ""))
                elif pk.get("path") and pk.get("old") and os.path.isdir(pk["old"]):
                    warn = True
                    msgs.append(pk["why"])
                elif pk.get("path"):
                    msgs.append(f"ghi lại tệp: fid liền 1..{_n(pk['n'])}; lớp dùng tệp mới {pk['path']}"
                                + (f" ({pk['why']})" if pk.get("why") else "; tệp gốc giữ nguyên") + " — lưu project")
                elif pk.get("why"):
                    msgs.append(pk["why"])
            if res["backup"]:
                msgs.append("sao lưu: " + "; ".join(res["backup"]))
        except Exception as e:  # noqa: BLE001
            _log_note("ui.pack_dialog:run", e)
            QApplication.restoreOverrideCursor()
            _td_QMessageBox.warning(self, TITLE, K.tip(f"Không dọn xong: {e}"))
            self._rescan()
            return
        QApplication.restoreOverrideCursor()
        head = f"Dọn “{lyr.name()}” chưa xong hết: " if warn else f"Đã dọn “{lyr.name()}”: "
        text = head + "; ".join(msgs) + "."
        self._fill_fields()
        self._rescan()
        self.status.setText(text)       # sau lượt quét lại: giữ kết quả trên hộp
        if self.iface is not None:
            try:
                if warn:
                    _tdbar(self.iface.messageBar()).pushWarning("Forest and Parcel Toolkit", K.esc(text[:400]))
                else:
                    _tdbar(self.iface.messageBar()).pushSuccess("Forest and Parcel Toolkit", K.esc(text[:400]))
                lyr.triggerRepaint()
            except Exception as e:  # noqa: BLE001
                _log_note("ui.pack_dialog:run", e)


def open_for(iface, layer=None):
    layer = layer or (iface.activeLayer() if iface is not None else None)
    if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
        from .layer_need import need  # (G5)

        need(iface, "lớp vector", lambda lyr: open_for(iface, lyr))
        return None
    d = PackDialog(iface, layer)
    fit.show(d)
    return d
