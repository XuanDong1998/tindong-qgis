"""Tọa độ: khung Tọa độ (bắt tọa độ trên bản đồ, mọi định dạng, lịch sử), Nhảy tới tọa độ, Bảng tọa độ → điểm
và vùng (dán từ Excel, mở CSV / XLSX, đọc từ ảnh chụp), xuất Excel mọi hệ."""
from __future__ import annotations

import datetime as dt
import os
import re
import tempfile

from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCsException, QgsFeature, QgsField, QgsFillSymbol,
                       QgsGeometry, QgsMarkerSymbol, QgsPalLayerSettings, QgsPointXY, QgsProject, QgsRectangle,
                       QgsSingleSymbolRenderer, QgsVectorLayer, QgsVectorLayerSimpleLabeling, QgsWkbTypes)
from qgis.gui import QgsMapTool, QgsVertexMarker
from qgis.PyQt.QtCore import QUrl, Qt
from qgis.PyQt.QtGui import QColor, QDesktopServices, QGuiApplication, QImage, QKeySequence, QPixmap
from qgis.PyQt.QtWidgets import (QAbstractItemView, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QHeaderView,
                                 QLineEdit, QListWidget, QListWidgetItem, QSplitter, QTableWidget, QTableWidgetItem,
                                 QVBoxLayout, QWidget)
from .. import i18n as I18N
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QDockWidget as _td_QDockWidget, QFileDialog as _td_QFileDialog, QLabel as _td_QLabel, QMessageBox as _td_QMessageBox, QPushButton as _td_QPushButton, QToolButton as _td_QToolButton, QgsTask as _td_QgsTask
from ..i18n.qtx import tbar as _tdbar

try:
    from qgis.PyQt.QtWidgets import QShortcut
except ImportError:  # Qt 6
    from qgis.PyQt.QtGui import QShortcut

from .. import settings as S
from ..core import area as AR
from ..core import coords as C
from ..core import coordtable as CT
from ..core import safe as K
from . import fit
from ..core.log import note as _log_note
from ..compat import T_BOOL, T_DBL, T_INT, T_STR  # kiểu trường hợp QGIS 3 / 4

WGS = QgsCoordinateReferenceSystem("EPSG:4326")
TITLE = "Tọa độ — Forest and Parcel Toolkit"
FMT_ORDER = ("vn2000", "dd", "dms", "dm", "utm", "mgrs")


def two_lines(t: str, width: int = 24) -> str:
    """Chuỗi tọa độ dài → hai dòng (X | Y, vĩ độ | kinh độ) để đọc được trong khung hẹp; chép vẫn là một dòng."""
    t = str(t or "")
    if len(t) <= width:
        return t
    if "  " in t:
        return t.replace("  ", "\n", 1)
    m = re.search(r"[NS]\s+(?=\d)", t) if "°" in t else None
    if m:
        return t[:m.start() + 1] + "\n" + t[m.end():]
    i = t.rfind(" ")
    return t[:i] + "\n" + t[i + 1:] if i > 0 else t


SHORT = {"vn2000": "VN-2000", "dd": "Độ (WGS 84)", "dms": "Độ-phút-giây", "dm": "Độ-phút", "utm": "UTM",
         "mgrs": "MGRS"}


def _project_ktt():
    """Kinh tuyến trục của hệ tọa độ project nếu là VN-2000 TM-3."""
    try:
        from ..core.geomutil import central_meridian, is_vn2000_tm3

        crs = QgsProject.instance().crs()
        if crs.isValid() and is_vn2000_tm3(crs):
            return central_meridian(crs)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.coord_tools:_project_ktt", _td_e)
    return None


def to_wgs(pt: QgsPointXY, crs) -> tuple[float, float]:
    t = QgsCoordinateTransform(crs, WGS, QgsProject.instance())
    p = t.transform(pt)
    return p.y(), p.x()


def from_wgs(lat: float, lon: float, crs) -> QgsPointXY:
    t = QgsCoordinateTransform(WGS, crs, QgsProject.instance())
    return t.transform(QgsPointXY(lon, lat))


def lot_at(lat: float, lon: float) -> str:
    """'lô 17 (BAP_1_12_2026)' — lô của lớp vùng đang hiện chứa điểm (lớp đang chọn trước)."""
    try:
        from ..core import fingerprint as FP
        from ..core import labels as L

        root = QgsProject.instance().layerTreeRoot()
        cands = []
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and lyr.geometryType() == QgsWkbTypes.GeometryType.PolygonGeometry:
                node = root.findLayer(lyr.id())
                if node is not None and node.isVisible():
                    cands.append(lyr)
        for lyr in cands[:8]:
            p = from_wgs(lat, lon, lyr.crs())
            from qgis.core import QgsFeatureRequest

            req = QgsFeatureRequest().setFilterRect(QgsRectangle(p.x() - 1e-9, p.y() - 1e-9, p.x() + 1e-9,
                                                                 p.y() + 1e-9)).setLimit(20)
            g = QgsGeometry.fromPointXY(p)
            for f in lyr.getFeatures(req):
                if f.geometry().contains(g):
                    roles, _i = L.smart_roles(lyr.fields().names(), None)
                    chain = roles.get("_code") or [roles.get(k) for k in ("lo", "lot_name", "seq") if roles.get(k)]
                    code = next((str(f[n]) for n in chain if n and L.is_filled(f[n])), f"#{f.id()}")
                    t = FP.detect_type(lyr.fields().names(), "polygon")[0]
                    word = "lô" if t == "lo_rung" else ("thửa" if t == "thua_dat" else "vùng")
                    return f"{word} {code} ({lyr.name()})"
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.coord_tools:lot_at", _td_e)
    return ""


class CaptureTool(QgsMapTool):
    """Bấm vào bản đồ → tọa độ (bắt điểm theo cấu hình bắt điểm của project nếu đang bật)."""

    td_snap = True      # gợi ý bắt điểm cạnh con trỏ (ui/snap_ui.SnapTip) hiện cả với công cụ này

    def __init__(self, canvas, on_point):
        super().__init__(canvas)
        self.on_point = on_point
        try:
            from qgis.PyQt.QtGui import QCursor

            self.setCursor(QCursor(Qt.CursorShape.CrossCursor))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.coord_tools:CaptureTool.__init__", _td_e)

    def canvasReleaseEvent(self, e):  # noqa: N802
        if e.button() != Qt.MouseButton.LeftButton:
            return
        pt = e.mapPoint()
        snapped = False
        try:
            m = self.canvas().snappingUtils().snapToMap(e.pos())
            if m.isValid():
                pt, snapped = m.point(), True
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.coord_tools:CaptureTool.canvasReleaseEvent", _td_e)
        self.on_point(QgsPointXY(pt), snapped)


class CoordDock(_td_QDockWidget):
    def __init__(self, iface, hub=None):
        super().__init__("Tọa độ — Forest and Parcel Toolkit", iface.mainWindow() if iface is not None else None)
        self.setObjectName("TinDongCoordDock")
        from .dlg450 import later_dock_help  # (G3)

        later_dock_help(self, "thuc-dia")
        self.iface = iface
        self.hub = hub
        self.tool = None
        self.prev_tool = None
        self.marker = None
        self.last = None
        self.history: list = S.json_get("coord_hist", [])
        w = QWidget()
        v = QVBoxLayout(w)
        top = QHBoxLayout()
        self.b_capture = _td_QToolButton()
        self.b_capture.setText("Bắt tọa độ")
        self.b_capture.setCheckable(True)
        self.b_capture.setToolTip("Bấm vào bản đồ để lấy tọa độ (bắt điểm vào đỉnh nếu đang bật bắt điểm)")
        self.b_capture.toggled.connect(self.set_capture)
        top.addWidget(self.b_capture)
        top.addWidget(_td_QLabel("Chép:"))
        self.copy_fmt = QComboBox()
        for k in FMT_ORDER:
            self.copy_fmt.addItem(C.FORMATS[k], k)
        self.copy_fmt.setCurrentIndex(max(0, self.copy_fmt.findData(S.opt("coord_copy"))))
        self.copy_fmt.currentIndexChanged.connect(lambda _i: S.set_opt("coord_copy", self.copy_fmt.currentData()))
        top.addWidget(self.copy_fmt, 1)
        v.addLayout(top)
        self.vn_cb = _td_QCheckBox("Dấu thập phân là dấu phẩy (1.234,56)")
        self.vn_cb.setChecked(bool(S.opt("coord_vn_num")))
        self.vn_cb.toggled.connect(lambda c: (S.set_opt("coord_vn_num", c), self._refresh()))
        v.addWidget(self.vn_cb)
        self.info = _td_QLabel("Bấm “Bắt tọa độ” rồi bấm vào bản đồ.")
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.TextFormat.PlainText)     # shows the lot code and layer name
        v.addWidget(self.info)
        self.table = QTableWidget(len(FMT_ORDER), 3)
        self.table.setHorizontalHeaderLabels(["Hệ", "Giá trị", ""])
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(True)  # khung hẹp: giá trị xuống dòng thay vì bị cắt “…”
        self.table.setTextElideMode(Qt.TextElideMode.ElideNone)
        hh.sectionResized.connect(lambda *_a: self.table.resizeRowsToContents())
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for r, k in enumerate(FMT_ORDER):
            it = I18N.uitem(QTableWidgetItem(SHORT.get(k, C.FORMATS[k])))
            it.setToolTip(I18N.tr(C.FORMATS[k]))
            self.table.setItem(r, 0, it)
            b = _td_QPushButton("Chép")
            b.setToolTip("Chép " + C.FORMATS[k])
            b.clicked.connect(lambda _c=False, k=k: self.copy(k))
            self.table.setCellWidget(r, 2, b)
        self.table.setMaximumHeight(320)
        v.addWidget(self.table)
        links = QHBoxLayout()
        for name in ("Google Maps", "Google Earth", "OpenStreetMap"):
            b = _td_QPushButton(name)
            b.setToolTip("Mở điểm này trên trang web (chỉ mở trang, không tải ảnh)")
            b.clicked.connect(lambda _c=False, n=name: self.open_link(n))
            links.addWidget(b)
        v.addLayout(links)
        acts = QHBoxLayout()
        b_jump = _td_QPushButton("Nhảy tới tọa độ…")
        b_jump.clicked.connect(lambda _c=False: open_jump(self.iface, self))
        b_tab = _td_QPushButton("Bảng tọa độ → vùng…")
        b_tab.clicked.connect(lambda _c=False: open_table(self.iface, keep=self._keep()))
        acts.addWidget(b_jump)
        acts.addWidget(b_tab)
        v.addLayout(acts)
        v.addWidget(_td_QLabel("Lịch sử (50 điểm gần nhất):"))
        self.hist = QTableWidget(0, 5)
        self.hist.setHorizontalHeaderLabels(["Lúc", "X (Bắc)", "Y (Đông)", "Vĩ độ", "Kinh độ"])
        self.hist.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.hist.horizontalHeader().setStretchLastSection(True)
        self.hist.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.hist.cellDoubleClicked.connect(self._hist_go)
        v.addWidget(self.hist, 1)
        hb = QHBoxLayout()
        for text, fn in (("Xuất Excel", self.export_history), ("Thành lớp điểm", self.history_layer),
                         ("Xóa lịch sử", self.clear_history), ("Xóa dấu", self.clear_marker)):
            b = _td_QPushButton(text)
            b.clicked.connect(lambda _c=False, fn=fn: fn())
            hb.addWidget(b)
        v.addLayout(hb)
        self.setWidget(w)
        self._fill_history()

    def _keep(self):
        return self.hub.dialogs if self.hub is not None else []

    # ---- bắt điểm
    def set_capture(self, on: bool):
        c = self.iface.mapCanvas()
        if on:
            if self.tool is None:
                self.tool = CaptureTool(c, self.on_point)
                self.tool.deactivated.connect(lambda: self.b_capture.setChecked(False))
            self.prev_tool = c.mapTool()
            c.setMapTool(self.tool)
        elif self.tool is not None and c.mapTool() is self.tool:
            c.unsetMapTool(self.tool)
            if self.prev_tool is not None:
                try:
                    c.setMapTool(self.prev_tool)
                except RuntimeError:
                    pass

    def on_point(self, pt: QgsPointXY, snapped: bool = False):
        c = self.iface.mapCanvas()
        lat, lon = to_wgs(pt, c.mapSettings().destinationCrs())
        self.show_point(lat, lon, snapped, mark_at=pt)
        self.copy(self.copy_fmt.currentData(), quiet=True)

    def show_point(self, lat: float, lon: float, snapped: bool = False, mark_at=None, record: bool = True):
        commune, province = C.province_at(lon, lat)
        ktt, lst = C.ktt_choice(province, lon, _project_ktt())
        self.last = {"lat": lat, "lon": lon, "ktt": ktt, "province": province, "commune": commune, "list": lst}
        self._refresh()
        lot = lot_at(lat, lon)
        where = commune or province or "ngoài ranh có sẵn (chưa có ranh hoặc ngoài Việt Nam)"
        kt = f"KTT {C.fmt_ktt(ktt)}" + (f" (tỉnh có {len(lst)} KTT: " + ", ".join(C.fmt_ktt(x) for x in lst) + ")"
                                         if len(lst) > 1 else (" (gần nhất, không rõ tỉnh)" if not lst else ""))
        self.info.setText(f"{where} · {kt}" + (f" · {lot}" if lot else "") + (" · đã bắt vào điểm" if snapped else ""))
        canvas = self.iface.mapCanvas()
        if mark_at is None:
            mark_at = from_wgs(lat, lon, canvas.mapSettings().destinationCrs())
        if self.marker is None:
            self.marker = QgsVertexMarker(canvas)
            self.marker.setColor(QColor("#e53935"))
            self.marker.setIconSize(14)
            self.marker.setIconType(QgsVertexMarker.IconType.ICON_CROSS)
            self.marker.setPenWidth(3)
        self.marker.setCenter(mark_at)
        if record:
            f = C.all_formats(lat, lon, ktt, False)
            self.history.insert(0, {"t": dt.datetime.now().strftime("%d/%m %H:%M:%S"), "lat": lat, "lon": lon,
                                    "X": f.get("_X"), "Y": f.get("_Y"), "ktt": ktt, "noi": where})
            self.history = self.history[:50]
            S.json_put("coord_hist", self.history)
            self._fill_history()

    def _refresh(self):
        if not self.last:
            return
        f = C.all_formats(self.last["lat"], self.last["lon"], self.last["ktt"], self.vn_cb.isChecked())
        for r, k in enumerate(FMT_ORDER):
            it = QTableWidgetItem(two_lines(f.get(k, "")))   # khung hẹp: Bắc / Đông hai dòng, không bị cắt
            it.setToolTip(f.get(k, ""))
            self.table.setItem(r, 1, it)
        self.table.resizeRowsToContents()

    def copy(self, key: str, quiet: bool = False):
        if not self.last:
            return ""
        t = C.copy_text(key, self.last["lat"], self.last["lon"], self.last["ktt"], self.vn_cb.isChecked())
        QGuiApplication.clipboard().setText(t)
        if not quiet and self.iface is not None:
            _tdbar(self.iface.messageBar()).pushInfo("Forest and Parcel Toolkit", f"Đã chép: {t}")
        return t

    def open_link(self, name: str):
        if self.last:
            QDesktopServices.openUrl(QUrl(C.external_links(self.last["lat"], self.last["lon"])[name]))

    # ---- lịch sử
    def _fill_history(self):
        self.hist.setRowCount(len(self.history))
        for r, h in enumerate(self.history):
            vals = [h.get("t", ""), C.fmt_num(h["X"], 3) if h.get("X") else "", C.fmt_num(h["Y"], 3) if h.get("Y")
                    else "", f"{h['lat']:.6f}", f"{h['lon']:.6f}"]
            for c, v in enumerate(vals):
                self.hist.setItem(r, c, QTableWidgetItem(v))

    def _hist_go(self, r, _c):
        h = self.history[r]
        self.show_point(h["lat"], h["lon"], record=False)
        canvas = self.iface.mapCanvas()
        canvas.setCenter(from_wgs(h["lat"], h["lon"], canvas.mapSettings().destinationCrs()))
        canvas.refresh()

    def clear_history(self):
        self.history = []
        S.json_put("coord_hist", [])
        self._fill_history()

    def clear_marker(self):
        if self.marker is not None:
            self.iface.mapCanvas().scene().removeItem(self.marker)
            self.marker = None

    def export_history(self, path: str | None = None):
        if not self.history:
            return None
        if path is None:
            path, _f = _td_QFileDialog.getSaveFileName(self, TITLE, os.path.join(os.path.expanduser("~"),
                                                   f"toa_do_{dt.datetime.now():%Y%m%d_%H%M}.xlsx"), "Excel (*.xlsx)")
            if not path:
                return None
        pts = [CT.Pt(i, "", str(i + 1), h["lat"], h["lon"], h["lat"], h["lon"]) for i, h in enumerate(self.history)]
        return export_excel(path, pts, {h_i: h.get("ktt") for h_i, h in enumerate(self.history)},
                            extra={i: h.get("noi", "") for i, h in enumerate(self.history)})

    def history_layer(self):
        if not self.history:
            return None
        lyr = QgsVectorLayer("Point?crs=EPSG:4326", "Điểm tọa độ đã bắt", "memory")
        pr = lyr.dataProvider()
        pr.addAttributes([QgsField("stt", T_INT), QgsField("luc", T_STR),
                          QgsField("x_bac", T_DBL), QgsField("y_dong", T_DBL),
                          QgsField("ktt", T_DBL), QgsField("vi_do", T_DBL),
                          QgsField("kinh_do", T_DBL), QgsField("noi", T_STR)])
        lyr.updateFields()
        for i, h in enumerate(reversed(self.history)):
            f = QgsFeature(lyr.fields())
            f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(h["lon"], h["lat"])))
            f.setAttributes([i + 1, h.get("t"), h.get("X"), h.get("Y"), h.get("ktt"), h["lat"], h["lon"], h.get("noi")])
            pr.addFeature(f)
        lyr.setCustomProperty("tindong/coord", "history")
        QgsProject.instance().addMapLayer(lyr)
        return lyr

    def closeEvent(self, e):  # noqa: N802
        self.b_capture.setChecked(False)
        super().closeEvent(e)


# ---------------------------------------------------------------- Excel mọi hệ
def export_excel(path: str, points: list, ktt_of: dict | None = None, ktt: float | None = None,
                 extra: dict | None = None) -> str:
    """Bảng điểm → Excel: VN-2000 (X, Y, KTT), WGS 84 (độ, độ-phút-giây), UTM, MGRS."""
    from ..core import xlsxw as X

    cols = [X.Col("Vùng"), X.Col("Điểm"), X.Col("X VN-2000 (Bắc, m)", "f", 3), X.Col("Y VN-2000 (Đông, m)", "f", 3),
            X.Col("Kinh tuyến trục", "f", 2), X.Col("Vĩ độ", "f", 7), X.Col("Kinh độ", "f", 7),
            X.Col("Vĩ độ (độ-phút-giây)"), X.Col("Kinh độ (độ-phút-giây)"), X.Col("UTM múi", "i"),
            X.Col("UTM Đông (m)", "f", 2), X.Col("UTM Bắc (m)", "f", 2), X.Col("MGRS"), X.Col("Ghi chú")]
    rows = []
    for i, p in enumerate(points):
        if p.lat is None or p.lon is None:
            continue
        k = (ktt_of or {}).get(i, ktt)
        if k is None:
            _c, prov = C.province_at(p.lon, p.lat)
            k, _l = C.ktt_choice(prov, p.lon, _project_ktt())
        Xn, Ye = C.wgs_to_vn2000(p.lat, p.lon, k)
        z, _h, E, N = C.latlon_to_utm(p.lat, p.lon)
        rows.append([p.group, p.name, Xn, Ye, k, p.lat, p.lon, C.to_dms(p.lat, "N", "S"), C.to_dms(p.lon, "E", "W"),
                     z, E, N, C.to_mgrs(p.lat, p.lon), (extra or {}).get(i, p.note)])
    X.write(path, [X.Sheet("Tọa độ", cols, rows)], title="Tọa độ — Forest and Parcel Toolkit", app="Forest and Parcel Toolkit")
    return path


# ---------------------------------------------------------------- Nhảy tới tọa độ
JUMP_FIELDS = ("chuoi", "vi_do", "kinh_do")


def _jump_cols(lyr) -> list:
    """Column numbers of the plugin's own fields in the data of the layer; [] when one is missing."""
    flds = lyr.dataProvider().fields()       # not lyr.fields(): virtual and joined fields are not in the data
    cols = [flds.lookupField(n) for n in JUMP_FIELDS]
    return cols if min(cols) >= 0 else []


def jump_layer(name: str) -> QgsVectorLayer:
    """The layer the jump points go to: the one in the project (the user may have saved it to a file) as long as it
    still has the plugin's own fields, otherwise a new memory layer."""
    for ly in QgsProject.instance().mapLayers().values():
        if ly.customProperty("tindong/coord") == "jump" and isinstance(ly, QgsVectorLayer) and ly.isValid() \
                and ly.geometryType() == QgsWkbTypes.GeometryType.PointGeometry and _jump_cols(ly):
            return ly
    lyr = QgsVectorLayer("Point?crs=EPSG:4326", name, "memory")
    lyr.dataProvider().addAttributes([QgsField("chuoi", T_STR), QgsField("vi_do", T_DBL), QgsField("kinh_do", T_DBL)])
    lyr.updateFields()
    lyr.setCustomProperty("tindong/coord", "jump")
    QgsProject.instance().addMapLayer(lyr)
    return lyr


def add_jump_point(lyr, lat: float, lon: float, text: str) -> bool:
    """Writes by field name: a saved copy has other columns first (fid), it may also have another coordinate system."""
    try:
        f = QgsFeature(lyr.dataProvider().fields())
        for i, v in zip(_jump_cols(lyr), (text, lat, lon)):
            f.setAttribute(i, v)
        f.setGeometry(QgsGeometry.fromPointXY(from_wgs(lat, lon, lyr.crs())))
        ok, _out = lyr.dataProvider().addFeatures([f])
    except QgsCsException as e:
        _log_note("ui.coord_tools:add_jump_point", e)
        return False
    if ok:
        lyr.triggerRepaint()
    return bool(ok)


def jump_failed_text(lyr) -> str:
    return f"Chưa thêm được điểm vào lớp “{K.esc(lyr.name())}” (tệp chỉ đọc hoặc đang bị khóa?)."


class JumpDialog(_td_QDialog):
    def __init__(self, iface, dock=None, parent=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.iface = iface
        self.dock = dock
        self.setWindowTitle("Nhảy tới tọa độ — Forest and Parcel Toolkit")
        v = QVBoxLayout(self)
        v.addWidget(_td_QLabel("Dán hoặc gõ tọa độ: “21,0345 105,8512”, “21°02'04\"N 105°51'04\"E”, "
                           "“X=1.234.567,89 Y=567.890,12”, “48Q 588123 2325456”, “48QWJ 88123 25456”…"))
        self.ed = QLineEdit()
        v.addWidget(self.ed)
        f = QFormLayout()
        self.ktt = QComboBox()
        self.ktt.addItem("Tự chọn theo tỉnh ở giữa bản đồ", None)
        for k, provs in C.all_ktt():
            self.ktt.addItem(f"{C.fmt_ktt(k)} — {provs}", k)
        f.addRow("Kinh tuyến trục (với VN-2000)", self.ktt)
        v.addLayout(f)
        self.cands = QListWidget()
        v.addWidget(self.cands)
        row = QHBoxLayout()
        b_go = _td_QPushButton("Đi tới")
        b_go.clicked.connect(lambda _c=False: self.go(False))
        b_add = _td_QPushButton("Đi tới và thêm điểm")
        b_add.clicked.connect(lambda _c=False: self.go(True))
        b_close = _td_QPushButton("Đóng")
        b_close.clicked.connect(self.close)
        for b in (b_go, b_add, b_close):
            row.addWidget(b)
        v.addLayout(row)
        self.ed.textChanged.connect(lambda _t: self.update_cands())
        self.ktt.currentIndexChanged.connect(lambda _i: self.update_cands())
        self.guesses: list = []
        self.resize(640, 360)

    def _ktt_for(self, g) -> float:
        k = self.ktt.currentData()
        if k is not None:
            return float(k)
        pk = _project_ktt()
        if pk is not None:
            return pk
        c = self.iface.mapCanvas() if self.iface is not None else None
        if c is not None:
            lat, lon = to_wgs(c.center(), c.mapSettings().destinationCrs())
            _cm, prov = C.province_at(lon, lat)
            return C.ktt_choice(prov, lon)[0]
        return 105.0

    def update_cands(self):
        self.cands.clear()
        self.guesses = []
        for g in C.parse(self.ed.text()):
            if g.kind == "vn2000":
                k = self._ktt_for(g)
                g.lat, g.lon = C.vn2000_to_wgs(g.x, g.y, k)
                g.extra["ktt"] = k
                txt = f"{g.desc}: X {C.fmt_num(g.x, 3)}, Y {C.fmt_num(g.y, 3)} (KTT {C.fmt_ktt(k)}) → " \
                      f"{g.lat:.6f}, {g.lon:.6f}"
            elif g.lat is None:
                continue
            else:
                txt = f"{g.desc}: {g.lat:.6f}, {g.lon:.6f}"
            self.guesses.append(g)
            self.cands.addItem(txt)
        if self.cands.count():
            self.cands.setCurrentRow(0)

    def go(self, add: bool = False):
        i = self.cands.currentRow()
        if i < 0 or i >= len(self.guesses):
            return None
        g = self.guesses[i]
        canvas = self.iface.mapCanvas()
        p = from_wgs(g.lat, g.lon, canvas.mapSettings().destinationCrs())
        canvas.setCenter(p)
        if canvas.scale() > 10000:
            canvas.zoomScale(5000)
        canvas.refresh()
        if self.dock is not None:
            self.dock.show_point(g.lat, g.lon, mark_at=p)
        if add:
            lyr = jump_layer("Điểm nhảy tới")
            if not add_jump_point(lyr, g.lat, g.lon, self.ed.text()):
                _tdbar(self.iface.messageBar()).pushWarning("Forest and Parcel Toolkit", jump_failed_text(lyr))
        return g


# ---------------------------------------------------------------- Bảng tọa độ → điểm và vùng
class CoordTableDialog(_td_QDialog):
    HEAD = {"vn2000": ["Vùng", "Điểm", "X (Bắc)", "Y (Đông)"], "wgs": ["Vùng", "Điểm", "Vĩ độ", "Kinh độ"],
            "utm48": ["Vùng", "Điểm", "Bắc (m)", "Đông (m)"], "utm49": ["Vùng", "Điểm", "Bắc (m)", "Đông (m)"]}

    def __init__(self, iface, parent=None, keep=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.iface = iface
        self.keep = keep if keep is not None else []
        self.doubt: set = set()
        self.setWindowTitle("Bảng tọa độ → điểm và vùng — Forest and Parcel Toolkit")
        v = QVBoxLayout(self)
        intro = _td_QLabel("Dán bảng từ Excel (Ctrl+V), mở CSV / Excel, hoặc đọc từ ảnh chụp. Cột Vùng để trống nếu chỉ "
                       "một vùng. Ô tô vàng là ô máy đọc chưa chắc — soát trước khi tạo vùng.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        bar = QHBoxLayout()
        for text, fn in (("Dán", self.paste), ("Mở CSV / Excel…", self.open_file), ("Đọc từ ảnh…", self.from_image),
                         ("Thêm dòng", self.add_row), ("Xóa dòng chọn", self.del_rows), ("Xóa bảng", self.clear)):
            b = _td_QPushButton(text)
            b.clicked.connect(lambda _c=False, fn=fn: fn())
            bar.addWidget(b)
        v.addLayout(bar)
        f = QFormLayout()
        self.system = QComboBox()
        for k, name in CT.SYSTEMS.items():
            self.system.addItem(name, k)
        self.ktt = QComboBox()
        for k, provs in C.all_ktt():
            self.ktt.addItem(f"{C.fmt_ktt(k)} — {provs}", k)
        pk = _project_ktt()
        if pk is not None:
            self.ktt.setCurrentIndex(max(0, self.ktt.findData(pk)))
        self.area = QDoubleSpinBox()
        self.area.setToolTip("Diện tích ghi trên hồ sơ để so với diện tích tính từ bảng tọa độ (“không so” = bỏ qua).")
        self.area.setRange(0, 1e7)
        self.area.setDecimals(4)
        self.area.setSuffix(" ha")
        self.area.setSpecialValueText("không so")
        f.addRow("Hệ tọa độ của bảng", self.system)
        f.addRow("Kinh tuyến trục (VN-2000)", self.ktt)
        f.addRow("Diện tích ghi trên hồ sơ", self.area)
        v.addLayout(f)
        sp = QSplitter(Qt.Orientation.Vertical)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(self.HEAD["vn2000"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        sp.addWidget(self.table)
        self.issues = QListWidget()
        sp.addWidget(self.issues)
        v.addWidget(sp, 1)
        row = QHBoxLayout()
        for text, fn in (("Kiểm tra", self.check), ("Tạo điểm và vùng", self.create), ("Xuất Excel mọi hệ…",
                                                                                      self.export)):
            b = _td_QPushButton(text)
            b.clicked.connect(lambda _c=False, fn=fn: fn())
            row.addWidget(b)
        row.addStretch(1)
        bc = _td_QPushButton("Đóng")
        bc.clicked.connect(self.close)
        row.addWidget(bc)
        v.addLayout(row)
        self.system.currentIndexChanged.connect(lambda _i: self.table.setHorizontalHeaderLabels(
            self.HEAD.get(self.system.currentData(), self.HEAD["vn2000"])))
        QShortcut(QKeySequence.StandardKey.Paste, self.table, activated=self.paste)
        self.issues.itemDoubleClicked.connect(self._goto_issue)
        self.resize(820, 680)

    # ---- dữ liệu vào
    def set_rows(self, rows: list, cols: dict | None = None, doubt: set | None = None):
        """Đổ bảng [[ô]] (tự nhận cột) vào lưới 4 cột Vùng / Điểm / X / Y."""
        cols = cols or CT.detect_columns(rows)
        if not cols.get("x") and cols.get("x") != 0:
            _td_QMessageBox.warning(self, self.windowTitle(), "Không nhận ra cột tọa độ trong dữ liệu.")
            return 0
        sysk = cols.get("system", "vn2000")
        self.system.setCurrentIndex(max(0, self.system.findData(sysk)))
        body = rows[cols.get("header", 0):]
        self.table.setRowCount(0)
        self.doubt = set()
        for i, r in enumerate(body):
            def cell(j):
                return r[j] if j is not None and j < len(r) else ""

            if not cell(cols["x"]) and not cell(cols["y"]):
                continue
            k = self.table.rowCount()
            self.table.insertRow(k)
            vals = [cell(cols.get("group")), cell(cols.get("name")), cell(cols["x"]), cell(cols["y"])]
            src = [cols.get("group"), cols.get("name"), cols["x"], cols["y"]]
            for j, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if doubt and (i + cols.get("header", 0), src[j]) in doubt:
                    it.setBackground(QColor("#fff3a0"))
                    self.doubt.add((k, j))
                self.table.setItem(k, j, it)
        self.check()
        return self.table.rowCount()

    def paste(self):
        text = QGuiApplication.clipboard().text()
        if text.strip():
            self.set_rows(CT.split_rows(text))

    def open_file(self, path: str | None = None):
        if path is None:
            path, _f = _td_QFileDialog.getOpenFileName(self, self.windowTitle(), "", "Bảng (*.csv *.txt *.xlsx *.xls)")
            if not path:
                return
        rows = []
        if path.lower().endswith((".xlsx", ".xls")):
            lyr = QgsVectorLayer(path + "|option:HEADERS=DISABLE", "t", "ogr")
            for f in lyr.getFeatures():
                rows.append(["" if v is None else str(v) for v in f.attributes()])
        else:
            for enc in ("utf-8-sig", "cp1258", "latin-1"):
                try:
                    with open(path, encoding=enc) as fh:
                        rows = CT.split_rows(fh.read())
                    break
                except UnicodeDecodeError:
                    continue
        self.set_rows(rows)

    def from_image(self):
        d = OcrDialog(self.iface, self, on_rows=lambda rows, cols, doubt: self.set_rows(rows, cols, doubt))
        self.keep.append(d)
        fit.show(d)
        return d

    def add_row(self):
        self.table.insertRow(self.table.rowCount())

    def del_rows(self):
        for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(r)

    def clear(self):
        self.table.setRowCount(0)
        self.issues.clear()

    def grid(self) -> list:
        out = []
        for r in range(self.table.rowCount()):
            out.append([(self.table.item(r, j).text() if self.table.item(r, j) else "") for j in range(4)])
        return out

    def points(self) -> list:
        rows = self.grid()
        cols = {"header": 0, "group": 0, "name": 1, "x": 2, "y": 3}
        return CT.to_points(rows, cols, self.system.currentData(), self.ktt.currentData())

    # ---- kiểm tra, tạo
    def check(self):
        self.issues.clear()
        pts = self.points()
        if not pts:
            return []
        decl = {}
        if self.area.value() > 0:
            for g in CT.groups_of(pts):
                decl[g] = self.area.value()
        iss = CT.check(pts, self.system.currentData(), decl)
        icon = {"loi": "✖", "canh_bao": "⚠", "thong_tin": "•"}
        for i in iss:
            it = I18N.uitem(QListWidgetItem(f"{icon.get(i.level, '•')} {i.text}"))
            it.setData(Qt.ItemDataRole.UserRole, i.rows)
            if i.level == "loi":
                it.setForeground(QColor("#b71c1c"))
            self.issues.addItem(it)
        if self.doubt:
            self.issues.insertItem(0, I18N.uitem(QListWidgetItem(
                f"⚠ {len(self.doubt)} ô máy đọc chưa chắc (tô vàng) — soát lại theo ảnh gốc.")))
        return iss

    def _goto_issue(self, it):
        rows = it.data(Qt.ItemDataRole.UserRole) or []
        if rows:
            self.table.selectRow(int(rows[0]))

    def create(self):
        pts = self.points()
        if not pts:
            return None
        system = self.system.currentData()
        crs, polys, pp = CT.make_geometries(pts, system, self.ktt.currentData())
        authid = crs.authid() or crs.toWkt()
        lp = QgsVectorLayer(f"Point?crs={authid}" if crs.authid() else "Point", "Điểm từ bảng tọa độ", "memory")
        if not crs.authid():
            lp.setCrs(crs)
        lp.dataProvider().addAttributes([QgsField("vung", T_STR), QgsField("diem", T_STR),
                                         QgsField("toa_do_1", T_DBL), QgsField("toa_do_2", T_DBL)])
        lp.updateFields()
        for p, q in pp:
            f = QgsFeature(lp.fields())
            f.setGeometry(QgsGeometry.fromPointXY(q))
            f.setAttributes([p.group or "Vùng 1", p.name, p.a, p.b])
            lp.dataProvider().addFeature(f)
        lv = QgsVectorLayer(f"Polygon?crs={authid}" if crs.authid() else "Polygon", "Vùng từ bảng tọa độ", "memory")
        if not crs.authid():
            lv.setCrs(crs)
        lv.dataProvider().addAttributes([QgsField("vung", T_STR), QgsField("so_diem", T_INT),
                                         QgsField("dien_tich_m2", T_DBL),
                                         QgsField("dien_tich_ha", T_DBL), QgsField("hop_le", T_BOOL)])
        lv.updateFields()
        calc = AR.Calc(crs, QgsProject.instance().transformContext())
        cnt = CT.groups_of(pts)
        for g, geom in polys:
            f = QgsFeature(lv.fields())
            f.setGeometry(geom)
            a = calc.m2(geom)
            f.setAttributes([g, len(cnt.get(g, [])), round(a, 2), round(a / 10000, 4), geom.isGeosValid()])
            lv.dataProvider().addFeature(f)
        for ly in (lv, lp):
            ly.setCustomProperty("tindong/coord", "table")
        lv.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
            {"color": "255,0,0,0", "outline_color": "#e53935", "outline_width": "0.6"})))
        lp.setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple(
            {"name": "circle", "color": "#e53935", "size": "1.8"})))
        pal = QgsPalLayerSettings()
        pal.fieldName = "diem"
        lp.setLabeling(QgsVectorLayerSimpleLabeling(pal))
        lp.setLabelsEnabled(True)
        QgsProject.instance().addMapLayers([lv, lp])
        if self.iface is not None and lv.featureCount():
            c = self.iface.mapCanvas()
            ext = QgsCoordinateTransform(lv.crs(), c.mapSettings().destinationCrs(),
                                         QgsProject.instance()).transformBoundingBox(lv.extent())
            ext.scale(1.3)
            c.setExtent(ext)
            c.refresh()
        return lv, lp

    def export(self, path: str | None = None):
        pts = self.points()
        if not pts:
            return None
        if path is None:
            path, _f = _td_QFileDialog.getSaveFileName(self, self.windowTitle(), os.path.join(
                os.path.expanduser("~"), f"bang_toa_do_{dt.datetime.now():%Y%m%d_%H%M}.xlsx"), "Excel (*.xlsx)")
            if not path:
                return None
        k = self.ktt.currentData() if self.system.currentData() == "vn2000" else None
        return export_excel(path, pts, ktt=k)


# ---------------------------------------------------------------- Đọc bảng tọa độ từ ảnh
class OcrDialog(_td_QDialog):
    def __init__(self, iface, parent=None, on_rows=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        from ..core import ocr_engines as E

        self.E = E
        self.iface = iface
        self.on_rows = on_rows
        self.image = None
        self.result = None
        self.task = None
        self.setWindowTitle("Đọc bảng tọa độ từ ảnh — Forest and Parcel Toolkit")
        v = QVBoxLayout(self)
        av = E.available()
        note = _td_QLabel("Nhận chữ ngay trong máy, không gửi ảnh đi đâu. Có sẵn: "
                      + ", ".join(n for k, n in E.ENGINES.items() if k != "auto" and av.get(k)) + ".")
        note.setWordWrap(True)
        v.addWidget(note)
        bar = QHBoxLayout()
        for text, fn in (("Dán ảnh (Ctrl+V)", self.paste), ("Mở ảnh…", self.open_image)):
            b = _td_QPushButton(text)
            b.clicked.connect(lambda _c=False, fn=fn: fn())
            bar.addWidget(b)
        self.engine = QComboBox()
        for k, n in E.ENGINES.items():
            if k == "auto" or av.get(k):
                self.engine.addItem(n, k)
        bar.addWidget(_td_QLabel("Bộ đọc:"))
        bar.addWidget(self.engine, 1)
        self.b_read = _td_QPushButton("Đọc")
        self.b_read.clicked.connect(lambda _c=False: self.read())
        bar.addWidget(self.b_read)
        v.addLayout(bar)
        self.view = _td_QLabel("Dán ảnh chụp bảng tọa độ (chụp màn hình bằng Windows + Shift + S rồi Ctrl+V vào đây).")
        self.view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.view.setMinimumHeight(260)
        self.view.setStyleSheet("background:#fafafa;border:1px dashed #bbb;")
        v.addWidget(self.view, 1)
        self.status = _td_QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        v.addWidget(self.status)
        self.preview = QTableWidget(0, 0)
        self.preview.setMaximumHeight(200)
        v.addWidget(self.preview)
        row = QHBoxLayout()
        self.b_use = _td_QPushButton("Dùng bảng này")
        self.b_use.setEnabled(False)
        self.b_use.clicked.connect(lambda _c=False: self.use())
        bc = _td_QPushButton("Đóng")
        bc.clicked.connect(self.close)
        row.addStretch(1)
        row.addWidget(self.b_use)
        row.addWidget(bc)
        v.addLayout(row)
        QShortcut(QKeySequence.StandardKey.Paste, self, activated=self.paste)
        self.setAcceptDrops(True)
        self.resize(820, 720)

    def dragEnterEvent(self, e):  # noqa: N802
        if e.mimeData().hasUrls() or e.mimeData().hasImage():
            e.acceptProposedAction()

    def dropEvent(self, e):  # noqa: N802
        md = e.mimeData()
        if md.hasImage():
            self.set_image(QImage(md.imageData()))
        elif md.hasUrls():
            self.set_image(QImage(md.urls()[0].toLocalFile()))

    def paste(self):
        img = QGuiApplication.clipboard().image()
        if img is not None and not img.isNull():
            self.set_image(img)
        else:
            self.status.setText("Clipboard chưa có ảnh.")

    def open_image(self, path: str | None = None):
        if path is None:
            path, _f = _td_QFileDialog.getOpenFileName(self, self.windowTitle(), "", "Ảnh (*.png *.jpg *.jpeg *.bmp *.tif "
                                                                                    "*.tiff *.webp)")
            if not path:
                return
        from qgis.PyQt.QtGui import QImageReader

        r = QImageReader(path)
        r.setAutoTransform(True)
        self.set_image(r.read())

    def set_image(self, img: QImage):
        if img is None or img.isNull():
            self.status.setText("Không mở được ảnh.")
            return
        self.image = img
        self._show(img)
        self.status.setText(f"Ảnh {img.width()} × {img.height()} điểm ảnh. Bấm Đọc.")

    def _show(self, img: QImage):
        pm = QPixmap.fromImage(img)
        self.view.setPixmap(pm.scaled(self.view.width() - 4, max(200, self.view.height() - 4),
                                      Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def _prepared_path(self) -> tuple:
        """Ảnh gửi bộ đọc, lưu PNG tạm: (ảnh gốc, ảnh phóng 2 lần nếu nhỏ, hệ số phóng). Windows OCR / Tesseract
        thích chữ cao ~30 điểm ảnh nên dùng ảnh phóng; bộ đọc tích hợp tự thử nhiều mức phóng nên dùng ảnh gốc
        (phóng hai lần liên tiếp làm nhòe nét mảnh)."""
        img = self.image
        self._tmpdir = tempfile.mkdtemp(prefix="td_ocr_")
        raw = os.path.join(self._tmpdir, "anh_goc.png")
        img.save(raw)
        scale = 2.0 if img.width() < 1600 else 1.0
        if scale == 1.0:
            return raw, raw, 1.0
        img = img.scaled(int(img.width() * scale), int(img.height() * scale), Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
        p = os.path.join(self._tmpdir, "anh.png")
        img.save(p)
        return raw, p, scale

    def read(self, wait: bool = False):
        if self.image is None:
            self.status.setText("Chưa có ảnh.")
            return None
        from qgis.core import QgsApplication, QgsTask

        from ..core import ocr_digits as D

        D.templates()  # dựng mẫu chữ ở luồng chính (phông chữ)
        eng = self.engine.currentData()
        raw, path, sc = self._prepared_path()
        E = self.E

        class T(_td_QgsTask):
            def __init__(self):
                super().__init__("Forest and Parcel Toolkit: đọc bảng tọa độ từ ảnh", QgsTask.Flag.CanCancel)
                self.res = None

            def run(self):
                if eng == "builtin":
                    self.res = E.run_builtin(raw)
                else:
                    self.res = E.recognize(path, eng, builtin_path=raw)
                    if self.res.engine != "builtin":
                        self.res.scale = sc  # khung chữ đang theo ảnh phóng
                return True

        self.task = T()
        self.status.setText("Đang đọc…")
        self.b_read.setEnabled(False)
        if wait:
            self.task.run()
            return self._done()
        self.task.taskCompleted.connect(self._done)
        self.task.taskTerminated.connect(self._done)
        QgsApplication.taskManager().addTask(self.task)
        return None

    def _done(self):
        from ..core import coordocr as CO

        t, self.task = self.task, None
        self.b_read.setEnabled(True)
        res = t.res if t is not None else None
        import shutil

        shutil.rmtree(getattr(self, "_tmpdir", "") or "/nonexistent_td", ignore_errors=True)
        if res is None or res.error or not res.words:
            self.status.setText("Không đọc được: " + (res.error if res is not None else "lỗi") +
                                " — thử bộ đọc khác hoặc ảnh rõ hơn.")
            return None
        sc = res.scale or 1.0
        if sc != 1.0:  # khung chữ về tọa độ ảnh gốc
            for w in res.words:
                w.x, w.y, w.w, w.h = (w.x / sc, w.y / sc, w.w / sc, w.h / sc)
        out = CO.build(res.words)
        self.result = out
        rows = out["rows"]
        ncol = max((len(r) for r in rows), default=0)
        self.preview.setColumnCount(ncol)
        self.preview.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for j, val in enumerate(r):
                it = QTableWidgetItem(val)
                if (i, j) in out["doubt"]:
                    it.setBackground(QColor("#fff3a0"))
                self.preview.setItem(i, j, it)
        self.preview.resizeColumnsToContents()
        self.preview.horizontalHeader().setStretchLastSection(True)
        cols = out["cols"]
        found = "x" in cols
        self.status.setText(f"{self.E.ENGINES.get(res.engine, res.engine)}: {len(res.words)} chữ, {len(rows)} hàng; "
                            + ("nhận cột tọa độ " + CT.SYSTEMS.get(cols.get('system'), '') if found else
                               "chưa nhận ra cột tọa độ") + f"; {len(out['doubt'])} ô nghi ngờ (tô vàng)."
                            + (f" Ghi chú: {res.note}" if res.note else ""))
        self.b_use.setEnabled(found)
        self._draw_boxes(res.words)
        return out

    def _draw_boxes(self, words):
        from qgis.PyQt.QtGui import QPainter, QPen

        img = self.image.convertToFormat(QImage.Format.Format_RGB32)
        p = QPainter(img)
        p.setPen(QPen(QColor(0, 160, 0), 1))
        for w in words:
            p.drawRect(int(w.x), int(w.y), int(w.w), int(w.h))
        p.end()
        self._show(img)

    def use(self):
        if self.result and self.on_rows is not None:
            self.on_rows(self.result["rows"], self.result["cols"], self.result["doubt"])
            self.close()


# ---------------------------------------------------------------- mở nhanh
JUMP_HOOK: dict = {}          # "fn": hàm mở ô Tới tọa độ trên thanh nhanh (hub đặt khi chạy)


def open_jump(iface, dock=None, keep=None):
    fn = JUMP_HOOK.get("fn")
    if fn is not None:
        try:
            r = fn()
            if r is not None:
                return r
        except Exception as _td_e:  # noqa: BLE001 — thanh nhanh lỗi: dùng hộp cũ
            _log_note("ui.coord_tools:open_jump", _td_e)
    d = JumpDialog(iface, dock)
    if keep is not None:
        keep.append(d)
    fit.show(d)
    return d


def open_table(iface, keep=None):
    d = CoordTableDialog(iface, keep=keep)
    if keep is not None:
        keep.append(d)
    fit.show(d)
    return d


def open_ocr(iface, keep=None):
    """Đọc ảnh → mở luôn Bảng tọa độ với kết quả."""
    t = open_table(iface, keep)
    return t.from_image()
