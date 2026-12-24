"""Tìm lô, đối tượng trên mọi lớp — khung bên: gõ một mã lô, tên hay số bất kỳ, thấy mọi đối tượng chứa nó
trên các lớp đang mở rồi nhảy tới đối tượng đó.

- Phạm vi: lớp đang chọn / các lớp đang bật / mọi lớp vector. Trường: mọi trường hoặc một trường của lớp đang chọn.
- Kiểu khớp: chứa / bằng / bắt đầu bằng. Mặc định bỏ dấu, không phân biệt hoa thường (“nguyen” ra “Nguyễn”); cột lưu
  chữ TCVN3 / VNI được giải mã trước khi so nên gõ chữ Unicode vẫn tìm ra.
- Kết quả: bảng Lớp, Trường, Giá trị (mỗi lớp tối đa 500, có báo “còn nữa”). Nhấp: nháy sáng và phóng tới; nhấp đúp:
  chọn đối tượng. Nút chọn mọi kết quả của lớp, xuất danh sách ra Excel.
Chờ 0,3 giây sau phím cuối mới tìm; gõ tiếp thì hủy lượt cũ. Quét từng đợt (ui/dlg490.Stepper), chỉ đọc thuộc tính,
không đọc hình → QGIS không đứng. Từ khóa và giá trị tìm thấy không ghi vào nhật ký hay thống kê dùng lệnh."""
from __future__ import annotations

from qgis.core import QgsFeatureRequest, QgsProject
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from ..core import find_all as FA
from ..core.log import note as _log_note
from . import attr_write as AW
from . import dlg490 as D
from .find_replace_dialog import coders
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDockWidget as _td_QDockWidget, QLabel as _td_QLabel, QPushButton as _td_QPushButton

TITLE = "Tìm lô, đối tượng trên mọi lớp"
HEAD = ["Lớp", "Trường", "Giá trị"]
SCOPES = (("active", "Lớp đang chọn"), ("visible", "Các lớp đang bật"), ("all", "Mọi lớp vector"))
DELAY_MS = 300


def layers_for(scope: str, iface=None) -> list:
    if scope == "active":
        lyr = D.active_vector(iface)
        return [lyr] if lyr is not None else []
    lays = D.vector_layers(spatial=False)
    if scope == "visible":
        root = QgsProject.instance().layerTreeRoot()
        out = []
        for lyr in lays:
            node = root.findLayer(lyr.id())
            if node is not None and node.isVisible():
                out.append(lyr)
        return out
    return lays


def search_layer(layer, query: str, mode: str = "contains", marks: bool = True, field: str | None = None,
                 limit: int = FA.LIMIT, stepper=None) -> tuple:
    """([core.find_all.Hit], còn_nữa) của một lớp. field=None: mọi trường."""
    match = FA.matcher(query, mode, marks)
    flds = layer.fields()
    names = [field] if field else flds.names()
    names = [n for n in names if flds.indexOf(n) >= 0]
    if not names:
        return [], False
    idx = [flds.indexOf(n) for n in names]
    texts = [n for n in names if AW.kind_of(flds.field(n)) == "text"]
    decode, _enc, enc = coders(layer, texts) if texts else (None, None, {})
    dec = decode if any(enc.values()) else None
    req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(idx)

    def rows():
        for ft in layer.getFeatures(req):
            a = ft.attributes()
            yield ft.id(), [a[i] for i in idx]
    found, more = FA.search_rows(rows(), names, match, dec, limit, stepper.tick if stepper is not None else None)
    return [FA.Hit(layer.id(), layer.name(), fid, name, text) for fid, name, text in found], more


class FindAllDock(_td_QDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__(TITLE, parent or (iface.mainWindow() if iface is not None else None))
        self.setObjectName("td_find490")
        self.iface = iface
        self.hits: list = []
        self.more: list = []
        self.stepper = None
        self._running = False
        self._again = False
        body = QWidget()
        v = QVBoxLayout(body)
        self.ed = QLineEdit()
        self.ed.setPlaceholderText("Gõ mã lô, tên, số… (không cần dấu)")
        self.ed.setClearButtonEnabled(True)
        v.addWidget(self.ed)
        r = QHBoxLayout()
        self.cb_scope = QComboBox()
        for k, t in SCOPES:
            self.cb_scope.addItem(t, k)
        self.cb_scope.setCurrentIndex(1)
        self.cb_field = QComboBox()
        self.cb_mode = QComboBox()
        for k, t in FA.MODES.items():
            self.cb_mode.addItem(t, k)
        r.addWidget(self.cb_scope)
        r.addWidget(self.cb_field, 1)
        r.addWidget(self.cb_mode)
        v.addLayout(r)
        self.ck_marks = _td_QCheckBox("Bỏ dấu khi tìm")
        self.ck_marks.setChecked(True)
        v.addWidget(self.ck_marks)
        self.tbl = D.make_table(HEAD, self)
        v.addWidget(self.tbl, 1)
        self.status = _td_QLabel("Gõ để tìm. Nhấp một dòng: phóng tới; nhấp đúp: chọn đối tượng.")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)     # names the layers
        v.addWidget(self.status)
        r = QHBoxLayout()
        self.b_sel = _td_QPushButton("Chọn mọi kết quả của lớp")
        self.b_xlsx = _td_QPushButton("Xuất danh sách ra Excel…")
        r.addWidget(self.b_sel)
        r.addWidget(self.b_xlsx)
        r.addStretch(1)
        v.addLayout(r)
        self.setWidget(body)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(DELAY_MS)
        self.timer.timeout.connect(self.search)
        self.ed.textChanged.connect(lambda _t: self._changed())
        self.ed.returnPressed.connect(self.search)
        for w in (self.cb_scope, self.cb_field, self.cb_mode):
            w.currentIndexChanged.connect(lambda _i: self._changed())
        self.ck_marks.toggled.connect(lambda _on: self._changed())
        self.cb_scope.currentIndexChanged.connect(lambda _i: self.load_fields())
        self.tbl.cellClicked.connect(lambda r_, _c: self.goto(r_))
        self.tbl.cellDoubleClicked.connect(lambda r_, _c: self.goto(r_, select=True))
        self.b_sel.clicked.connect(lambda _c=False: self.select_all())
        self.b_xlsx.clicked.connect(lambda _c=False: self.export())
        self.load_fields()

    def load_fields(self):
        self.cb_field.blockSignals(True)
        self.cb_field.clear()
        self.cb_field.addItem("Mọi trường", "")
        lyr = D.active_vector(self.iface)
        if self.cb_scope.currentData() == "active" and lyr is not None:
            for n in lyr.fields().names():
                self.cb_field.addItem(n, n)
        self.cb_field.setEnabled(self.cb_field.count() > 1)
        self.cb_field.blockSignals(False)

    def _changed(self):
        if self.stepper is not None and self._running:
            self.stepper.cancel()
        self.timer.start()

    # ---------------------------------------------------------------- tìm
    def search(self) -> list:
        if self._running:               # lượt cũ còn đang quét (đang trong vòng xử lý sự kiện): hủy nó, tìm lại sau
            self._again = True
            self.stepper.cancel()
            return self.hits
        self.timer.stop()               # bấm Enter khi hẹn 0,3 giây còn chờ: không tìm hai lần
        q = self.ed.text().strip()
        self.hits, self.more = [], []
        if not q:
            self.tbl.setRowCount(0)
            self.status.setText("Gõ để tìm. Nhấp một dòng: phóng tới; nhấp đúp: chọn đối tượng.")
            return []
        self._running, self._again = True, False
        self.stepper = st = D.Stepper()
        mode, marks = self.cb_mode.currentData(), self.ck_marks.isChecked()
        field = self.cb_field.currentData() or None
        n_layers = 0
        try:
            for lyr in layers_for(self.cb_scope.currentData(), self.iface):
                if st.cancelled:
                    break
                n_layers += 1
                self.status.setText(f"Đang tìm trong “{lyr.name()}”…")
                try:
                    hs, more = search_layer(lyr, q, mode, marks, field, FA.LIMIT, st)
                except RuntimeError:        # lớp bị gỡ giữa chừng
                    continue
                except Exception as e:  # noqa: BLE001
                    _log_note("ui.find_all_dock:search", e)
                    continue
                self.hits.extend(hs)
                if more:
                    self.more.append(lyr.name())
        finally:
            self._running = False
        if st.cancelled:
            if self._again:
                self.timer.start(0)
            return self.hits
        D.fill_table(self.tbl, [[h.layer_name, h.field, h.value] for h in self.hits], 3000)
        n_l = len({h.layer_id for h in self.hits})
        self.status.setText((f"{len(self.hits):,} kết quả ở {n_l} lớp (đã tìm {n_layers} lớp)".replace(",", ".")
                             + (f"; còn nữa ở: {', '.join(self.more)} (mỗi lớp hiện {FA.LIMIT})" if self.more else "")
                             + ".") if self.hits else f"Không thấy ở {n_layers} lớp đã tìm.")
        return self.hits

    # ---------------------------------------------------------------- nhảy tới, chọn
    def _hit(self, row: int):
        return self.hits[row] if 0 <= row < len(self.hits) else None

    def goto(self, row: int, select: bool = False) -> bool:
        h = self._hit(row)
        lyr = QgsProject.instance().mapLayer(h.layer_id) if h is not None else None
        if lyr is None:
            return False
        try:
            if select:
                lyr.selectByIds([h.fid])
            canvas = self.iface.mapCanvas() if self.iface is not None else None
            if canvas is not None and lyr.isSpatial():
                canvas.zoomToFeatureIds(lyr, [h.fid])
                canvas.flashFeatureIds(lyr, [h.fid])
        except Exception as e:  # noqa: BLE001
            _log_note("ui.find_all_dock:goto", e)
            return False
        return True

    def select_all(self) -> int:
        h = self._hit(self.tbl.currentRow() if self.tbl.currentRow() >= 0 else 0)
        lyr = QgsProject.instance().mapLayer(h.layer_id) if h is not None else None
        if lyr is None:
            return 0
        fids = [x.fid for x in self.hits if x.layer_id == h.layer_id]
        lyr.selectByIds(fids)
        self.status.setText(f"Đã chọn {len(fids):,} đối tượng của “{lyr.name()}”.".replace(",", "."))
        return len(fids)

    def export(self) -> str:
        if not self.hits:
            return ""
        try:
            return D.save_xlsx(self, "ket_qua_tim.xlsx", ["Lớp", "Trường", "Giá trị", "fid"],
                               [[h.layer_name, h.field, h.value, h.fid] for h in self.hits], "Kết quả tìm")
        except Exception as e:  # noqa: BLE001
            _log_note("ui.find_all_dock:export", e)
            self.status.setText(f"Chưa xuất được: {e}")
            return ""

    def closeEvent(self, ev):
        if self.stepper is not None:
            self.stepper.cancel()
        self.timer.stop()
        super().closeEvent(ev)


_dock: dict = {}


def open_dock(iface, text: str = ""):
    d = _dock.get("d")
    try:
        if d is not None:
            d.objectName()
    except RuntimeError:
        d = None
    if d is None:
        d = _dock["d"] = FindAllDock(iface)
        if iface is not None:
            iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d)
    d.load_fields()
    d.show()
    d.raise_()
    if text:
        d.ed.setText(text)
    d.ed.setFocus()
    d.ed.selectAll()
    return d


def close_dock(iface=None):
    d = _dock.pop("d", None)
    if d is not None:
        try:
            d.timer.stop()
            if iface is not None:
                iface.removeDockWidget(d)
            d.deleteLater()
        except RuntimeError:
            pass
