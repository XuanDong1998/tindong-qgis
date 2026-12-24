"""Ảnh thực địa: nhập thư mục ảnh thành lớp điểm có mũi tên hướng chụp, gắn lô / xã, khung xem ảnh, tìm lại
thư mục ảnh, xuất KMZ và album HTML."""
from __future__ import annotations

import datetime as dt
import os
import sys

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature,
                       QgsFeatureRequest, QgsField, QgsGeometry, QgsMarkerSymbol, QgsPointXY, QgsProject, QgsProperty,
                       QgsSingleSymbolRenderer, QgsSpatialIndex, QgsSymbolLayer, QgsTask, QgsVectorFileWriter,
                       QgsVectorLayer, QgsVectorLayerFeatureSource, QgsWkbTypes)
from qgis.PyQt.QtCore import QProcess, QUrl, Qt
from qgis.PyQt.QtGui import QDesktopServices, QPixmap
from qgis.PyQt.QtWidgets import (QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLineEdit, QMessageBox, QPlainTextEdit,
                                 QProgressBar, QSpinBox, QVBoxLayout, QWidget)

from .common import bind_progress
from .. import settings as S
from ..core import coords as C
from ..core import layer_src as LS
from ..core import photos as P
from ..core import safe as K
from . import fit
from ..core.log import note as _log_note
from ..compat import T_DBL, T_STR  # kiểu trường hợp QGIS 3 / 4
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QDockWidget as _td_QDockWidget, QFileDialog as _td_QFileDialog, QLabel as _td_QLabel, QMessageBox as _td_QMessageBox, QPushButton as _td_QPushButton, QgsTask as _td_QgsTask
from ..i18n.qtx import tbar as _tdbar

TITLE = "Ảnh thực địa — Forest and Parcel Toolkit"
OUT_FORMATS = {"gpkg": ("GPKG", ".gpkg", "GeoPackage"), "shp": ("ESRI Shapefile", ".shp", "Shapefile"),
               "geojson": ("GeoJSON", ".geojson", "GeoJSON"), "csv": ("CSV", ".csv", "CSV"),
               "kml": ("KML", ".kml", "KML"), "tab": ("MapInfo File", ".tab", "MapInfo TAB")}
SIDES = {"shp": (".dbf", ".shx", ".prj", ".cpg"), "tab": (".dat", ".map", ".id")}      # files written along with it
NO_PHOTO = "Không mở được ảnh (đã dời thư mục? dùng “Tìm lại thư mục ảnh”)."
WGS = QgsCoordinateReferenceSystem("EPSG:4326")


def is_photo_layer(lyr) -> bool:
    return isinstance(lyr, QgsVectorLayer) and (bool(lyr.customProperty(P.PROP)) or
                                                {"ten_anh", "duong_dan"} <= set(lyr.fields().names()))


def known_files(lyr):
    """Files the user has opened: photos on the computer of one of them are read without a question."""
    yield QgsProject.instance().fileName()
    if lyr is not None:
        try:
            yield LS.layer_source(lyr).path
        except RuntimeError as e:       # the layer was removed from the project, the photo is still in the panel
            _log_note("ui.photos_ui:known_files", e)


def ask_host(parent, host: str) -> bool:
    """A photo path from the layer points to another computer; connecting signs the user in there, so the user decides."""
    yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
    return _td_QMessageBox.question(parent, TITLE, K.tip(
        f"Ảnh nằm trên máy khác trong mạng: {host}\n\nKết nối tới máy đó để mở ảnh? Chỉ đồng ý khi biết rõ máy này."),
        yes | no, no) == yes


def style_layer(lyr):
    """Chấm tròn + mũi tên theo hướng chụp (trường huong), xem ảnh khi rê chuột (Map Tips)."""
    sym = QgsMarkerSymbol.createSimple({"name": "circle", "color": "#ff9800", "outline_color": "#ffffff",
                                        "outline_width": "0.4", "size": "2.6"})
    try:
        from qgis.core import QgsSimpleMarkerSymbolLayer

        arrow = QgsSimpleMarkerSymbolLayer.create({"name": "arrowhead", "color": "#ff9800", "outline_color": "#e65100",
                                                   "outline_width": "0.6", "size": "3.6", "offset": "0,-2.2",
                                                   "offset_unit": "MM"})
        arrow.setDataDefinedProperty(QgsSymbolLayer.Property.PropertyAngle, QgsProperty.fromExpression('coalesce("huong", 0)'))
        arrow.setDataDefinedProperty(QgsSymbolLayer.Property.PropertyLayerEnabled,
                                     QgsProperty.fromExpression('"huong" IS NOT NULL'))
        sym.appendSymbolLayer(arrow)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.photos_ui:style_layer", _td_e)
    lyr.setRenderer(QgsSingleSymbolRenderer(sym))
    lyr.setMapTipTemplate('<img src="file:///[% replace("duong_dan", \'\\\\\', \'/\') %]" width="360"/><br/>'
                          '<b>[% replace("ten_anh", \'<\', \'&lt;\') %]</b><br/>[% "thoi_gian" %] · '
                          '[% replace(coalesce(\'lô \' || "lo", \'\'), \'<\', \'&lt;\') %]')
    lyr.setCustomProperty(P.PROP, "1")
    lyr.triggerRepaint()


class ImportTask(_td_QgsTask):
    def __init__(self, folder, recursive, lot_layer, gpx, tz, offset, max_gap):
        super().__init__("Forest and Parcel Toolkit: nhập ảnh thực địa", QgsTask.Flag.CanCancel)
        self.folder, self.recursive, self.gpx = folder, recursive, gpx
        self.tz, self.offset, self.max_gap = tz, offset, max_gap
        self.lot_src = QgsVectorLayerFeatureSource(lot_layer) if lot_layer is not None else None
        self.lot_crs = lot_layer.crs() if lot_layer is not None else None
        self.lot_name = lot_layer.name() if lot_layer is not None else ""
        self.lot_chain = []
        if lot_layer is not None:
            from ..core import labels as L

            r, _i = L.smart_roles(lot_layer.fields().names(), L.layer_fill(lot_layer, limit=500))
            self.lot_chain = r.get("_code") or []
        self.photos: list = []
        self.n_gpx = 0
        self.error = ""

    def run(self):
        try:
            self.photos = P.scan(self.folder, self.recursive, self.isCanceled, lambda f: self.setProgress(70 * f))
            if self.gpx:
                track = P.read_gpx(self.gpx)
                self.n_gpx = P.match_track(self.photos, track, self.tz, self.offset, self.max_gap)
            if self.lot_src is not None:
                self._lots()
            self.setProgress(100)
            return True
        except InterruptedError:
            return False
        except Exception as e:  # noqa: BLE001
            import traceback

            self.error = f"{e}\n{traceback.format_exc()[-600:]}"
            return False

    def _lots(self):
        from ..core import labels as L

        idx = QgsSpatialIndex()
        geoms = {}
        codes = {}
        for f in self.lot_src.getFeatures(QgsFeatureRequest()):
            if self.isCanceled():
                raise InterruptedError()
            g = f.geometry()
            if g is None or g.isEmpty():
                continue
            idx.addFeature(f)
            geoms[f.id()] = g
            codes[f.id()] = next((str(f[n]) for n in self.lot_chain if L.is_filled(f[n])), f"#{f.id()}")
        ct = QgsCoordinateTransform(WGS, self.lot_crs, QgsProject.instance().transformContext())
        for p in self.photos:
            if not p.has_pos:
                continue
            q = ct.transform(QgsPointXY(p.lon, p.lat))
            pg = QgsGeometry.fromPointXY(q)
            for fid in idx.intersects(pg.boundingBox()):
                if geoms[fid].contains(pg):
                    p.extra["lo"] = codes[fid]
                    p.extra["lop_lo"] = self.lot_name
                    break


def build_layer(photos: list, project_dir: str = "") -> QgsVectorLayer:
    """Lớp tạm (WGS 84) từ danh sách ảnh có tọa độ, đủ trường FIELDS."""
    lyr = QgsVectorLayer("Point?crs=EPSG:4326", "Ảnh thực địa", "memory")
    tmap = {"s": T_STR, "f": T_DBL}
    lyr.dataProvider().addAttributes([QgsField(n, tmap[t]) for n, t in P.FIELDS])
    lyr.updateFields()
    feats = []
    for p in photos:
        if not p.has_pos:
            continue
        commune, province = C.province_at(p.lon, p.lat)
        ktt, _l = C.ktt_choice(province, p.lon)
        X, Y = C.wgs_to_vn2000(p.lat, p.lon, ktt)
        rel = ""
        if project_dir:
            try:
                rel = os.path.relpath(p.path, project_dir)
            except ValueError:  # khác ổ đĩa
                rel = ""
        f = QgsFeature(lyr.fields())
        f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(p.lon, p.lat)))
        vals = {"ten_anh": p.name, "duong_dan": p.path, "duong_dan_tg": rel, "thu_muc": p.folder,
                "thoi_gian": p.taken.strftime("%Y-%m-%d %H:%M:%S") if p.taken else None, "do_cao": p.alt,
                "huong": p.direction, "huong_ref": p.dir_ref or None, "may_anh": " ".join(x for x in (p.make, p.model)
                                                                                         if x) or None,
                "sai_so_gps": p.gps_err, "x_vn2000": round(X, 3), "y_vn2000": round(Y, 3), "ktt": ktt,
                "lo": p.extra.get("lo"), "lop_lo": p.extra.get("lop_lo"), "xa": commune, "tinh": province,
                "nguon_toa_do": p.source, "ghi_chu": None}
        f.setAttributes([vals[n] for n, _t in P.FIELDS])
        feats.append(f)
    lyr.dataProvider().addFeatures(feats)
    lyr.updateExtents()
    return lyr


def save_layer(mem: QgsVectorLayer, path: str, fmt: str) -> QgsVectorLayer | None:
    drv, _ext, _lab = OUT_FORMATS[fmt]
    o = QgsVectorFileWriter.SaveVectorOptions()
    o.driverName = drv
    o.fileEncoding = "UTF-8"
    o.layerName = "anh_thuc_dia"
    if fmt == "gpkg" and os.path.exists(path):      # it may hold other tables: write this layer, keep the rest
        o.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    res = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsProject.instance().transformContext(), o)
    if res[0] != QgsVectorFileWriter.WriterError.NoError:
        raise IOError(res[1])
    uri = path + ("|layername=anh_thuc_dia" if fmt == "gpkg" else "")
    lyr = QgsVectorLayer(uri, f"Ảnh thực địa — {os.path.basename(os.path.dirname(path)) or 'ảnh'}", "ogr")
    return lyr if lyr.isValid() else None


class ImportDialog(_td_QDialog):
    def __init__(self, iface, parent=None, keep=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.iface = iface
        self.keep = keep if keep is not None else []
        self.task = None
        self.result_layer = None
        self._auto = self._auto_shown = ""      # default result file; the same with a free number added
        self._picked = ""                       # file chosen in the save dialog, which has asked about replacing it
        self._target = ("", "gpkg", False)      # file, format, may be replaced — settled when the import starts
        self.setWindowTitle("Nhập ảnh thực địa — Forest and Parcel Toolkit")
        v = QVBoxLayout(self)
        intro = _td_QLabel("Ảnh có GPS thành lớp điểm có mũi tên hướng chụp, tự gắn lô và xã. Ảnh gốc giữ nguyên chỗ cũ, "
                       "plugin chỉ đọc thông tin EXIF. Ảnh không có GPS có thể lấy tọa độ từ vết GPX của máy định vị "
                       "theo giờ chụp.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        f = QFormLayout()
        self.folder = QLineEdit(S.opt("ph_dir"))
        bf = _td_QPushButton("Chọn…")
        bf.clicked.connect(self._pick_folder)
        r1 = QHBoxLayout()
        r1.addWidget(self.folder, 1)
        r1.addWidget(bf)
        self.recursive = _td_QCheckBox("Cả thư mục con")
        self.recursive.setChecked(True)
        self.lot = QComboBox()
        self.lot.addItem("(không gắn lô)", "")
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and lyr.geometryType() == QgsWkbTypes.GeometryType.PolygonGeometry:
                self.lot.addItem(lyr.name(), lyr.id())
        al = iface.activeLayer() if iface is not None else None
        if al is not None:
            self.lot.setCurrentIndex(max(0, self.lot.findData(al.id())))
        self.gpx = QLineEdit()
        bg = _td_QPushButton("Chọn…")
        bg.clicked.connect(self._pick_gpx)
        r2 = QHBoxLayout()
        r2.addWidget(self.gpx, 1)
        r2.addWidget(bg)
        self.tz = QDoubleSpinBox()
        self.tz.setRange(-12, 14)
        self.tz.setDecimals(1)
        self.tz.setValue(float(S.opt("ph_tz")))
        self.tz.setPrefix("UTC ")
        self.tz.setToolTip("Múi giờ của đồng hồ máy ảnh (Việt Nam UTC +7). Sai múi giờ → ghép vết GPX lệch.")
        self.offset = QSpinBox()
        self.offset.setRange(-86400, 86400)
        self.offset.setSuffix(" giây")
        self.offset.setToolTip("Đồng hồ máy ảnh nhanh (+) hoặc chậm (−) bao nhiêu giây so với giờ GPS.")
        self.gap = QSpinBox()
        self.gap.setToolTip("Ảnh chụp cách điểm vết GPX gần nhất quá mức này thì không gán tọa độ (mặc định 300 giây). Tăng →"
                            " gán được nhiều ảnh hơn nhưng có thể sai vị trí.")
        self.gap.setRange(10, 7200)
        self.gap.setValue(300)
        self.gap.setSuffix(" giây")
        self.fmt = QComboBox()
        for k, (_d, _e, lab) in OUT_FORMATS.items():
            self.fmt.addItem(lab, k)
        self.out = QLineEdit()
        bo = _td_QPushButton("Chọn…")
        bo.clicked.connect(self._pick_out)
        r3 = QHBoxLayout()
        r3.addWidget(self.out, 1)
        r3.addWidget(bo)
        f.addRow("Thư mục ảnh", r1)
        f.addRow("", self.recursive)
        f.addRow("Gắn vào lớp lô", self.lot)
        f.addRow("Vết GPX (tùy chọn)", r2)
        f.addRow("Giờ máy ảnh", self.tz)
        f.addRow("Đồng hồ máy ảnh lệch", self.offset)
        f.addRow("Cách vết GPX tối đa", self.gap)
        f.addRow("Lưu thành", self.fmt)
        f.addRow("Tệp kết quả", r3)
        keeps = _td_QLabel("Tệp kết quả ghi cả đường dẫn đầy đủ của ảnh trên máy này, tên máy ảnh và giờ chụp.")
        keeps.setWordWrap(True)
        f.addRow("", keeps)
        v.addLayout(f)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        v.addWidget(self.bar)
        self.msg = _td_QLabel("")
        self.msg.setTextFormat(Qt.TextFormat.PlainText)     # shows file names of the photos
        self.msg.setWordWrap(True)
        v.addWidget(self.msg)
        row = QHBoxLayout()
        self.b_go = _td_QPushButton("Nhập")
        self.b_go.clicked.connect(lambda _c=False: self.start())
        b_stop = _td_QPushButton("Dừng")
        b_stop.clicked.connect(lambda _c=False: self.task.cancel() if self.task is not None else None)
        b_close = _td_QPushButton("Đóng")
        b_close.clicked.connect(self.close)
        row.addStretch(1)
        for b in (self.b_go, b_stop, b_close):
            row.addWidget(b)
        v.addLayout(row)
        self.folder.textChanged.connect(lambda _t: self._default_out())
        self.fmt.currentIndexChanged.connect(lambda _i: self._default_out())
        self._default_out()
        self.resize(720, 520)

    def _pick_folder(self):
        d = _td_QFileDialog.getExistingDirectory(self, self.windowTitle(), self.folder.text())
        if d:
            self.folder.setText(d)

    def _pick_gpx(self):
        p, _f = _td_QFileDialog.getOpenFileName(self, self.windowTitle(), self.folder.text(), "GPX (*.gpx)")
        if p:
            self.gpx.setText(p)

    def _pick_out(self):
        ext = OUT_FORMATS[self.fmt.currentData()][1]
        p, _f = _td_QFileDialog.getSaveFileName(self, self.windowTitle(), self.out.text(), f"*{ext}")
        if p:
            self._picked = p if p.lower().endswith(ext) else ""
            self.out.setText(self._picked or p + ext)

    def _default_out(self):
        d = self.folder.text().strip()
        if d:
            ext = OUT_FORMATS[self.fmt.currentData()][1]
            self._auto = self._auto_shown = os.path.join(d, f"anh_thuc_dia_{dt.date.today():%Y%m%d}{ext}")
            self.out.setText(self._auto)

    def _settle_out(self) -> bool:
        """Fix the result file before reading the photos; False: the user keeps the file that is already there."""
        out, fmt = self.out.text().strip(), self.fmt.currentData()
        ext, sides = OUT_FORMATS[fmt][1], SIDES.get(fmt, ())
        picked, self._picked = self._picked, ""
        if out and out == self._auto_shown and out != picked:
            out = self._auto_shown = P.free_path(self._auto, sides)     # the name holds only the date
            self.out.setText(out)
        elif out and not out.lower().endswith(ext):
            out += ext                                                  # as the writer does
        replace = bool(out) and P.taken(out, sides)
        if replace and out != picked:
            yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
            q = (f"Tệp đã có: {out}\n\nGhi lớp ảnh vào tệp này? Lớp ảnh cũ trong tệp bị thay, các lớp khác giữ nguyên."
                 if fmt == "gpkg" else f"Tệp đã có: {out}\n\nThay tệp này? Dữ liệu cũ trong tệp sẽ mất.")
            if _td_QMessageBox.question(self, TITLE, K.tip(q), yes | no, no) != yes:
                return False
        self._target = (out, fmt, replace)
        return True

    def start(self, wait: bool = False):
        folder = self.folder.text().strip()
        if not folder or not os.path.isdir(folder):
            self.msg.setText("Chọn thư mục ảnh.")
            return None
        if not self._settle_out():
            return None
        P.agree(folder)
        S.set_opt("ph_dir", folder)
        S.set_opt("ph_tz", self.tz.value())
        lot = QgsProject.instance().mapLayer(self.lot.currentData()) if self.lot.currentData() else None
        self.task = ImportTask(folder, self.recursive.isChecked(), lot, self.gpx.text().strip() or None,
                               self.tz.value(), self.offset.value(), self.gap.value())
        bind_progress(self.task, self.bar)
        self.bar.setVisible(True)
        self.b_go.setEnabled(False)
        if wait:
            ok = self.task.run()
            return self._done(ok)
        self.task.taskCompleted.connect(lambda: self._done(True))
        self.task.taskTerminated.connect(lambda: self._done(False))
        QgsApplication.taskManager().addTask(self.task)
        return None

    def _done(self, ok: bool):
        t, self.task = self.task, None
        self.bar.setVisible(False)
        self.b_go.setEnabled(True)
        if t is None:
            return None
        if not ok:
            self.msg.setText("Không xong: " + ((t.error or "đã dừng").splitlines()[0]))
            return None
        photos = t.photos
        with_pos = [p for p in photos if p.has_pos]
        no_pos = [p for p in photos if not p.has_pos]
        if not with_pos:
            self.msg.setText(f"Đọc {len(photos)} ảnh nhưng không ảnh nào có tọa độ. " +
                             ("Thử chọn vết GPX." if not t.gpx else "Kiểm tra giờ máy ảnh / độ lệch đồng hồ."))
            return None
        pdir = os.path.dirname(QgsProject.instance().fileName() or "")
        mem = build_layer(with_pos, pdir)
        out, fmt, replace = self._target
        if not replace:         # nothing was there when the import started
            out = P.free_path(out, SIDES.get(fmt, ()))
        lyr = None
        try:
            os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
            lyr = save_layer(mem, out, fmt)
        except Exception as e:  # noqa: BLE001
            self.msg.setText(f"Không ghi được tệp ({e}); dùng lớp tạm.")
        lyr = lyr or mem
        style_layer(lyr)
        QgsProject.instance().addMapLayer(lyr)
        self.result_layer = lyr
        n_lot = sum(1 for p in with_pos if p.extra.get("lo"))
        msg = (f"Đã nhập {len(with_pos)} ảnh có tọa độ ({t.n_gpx} ảnh lấy từ vết GPX), {n_lot} ảnh nằm trong lô."
               + (f" {len(no_pos)} ảnh không có tọa độ: " + "; ".join(f"{p.name} — {p.reason}" for p in no_pos[:5])
                  + ("…" if len(no_pos) > 5 else "") if no_pos else ""))
        self.msg.setText(msg + " Bật View ▸ Show Map Tips để rê chuột xem ảnh.")
        return lyr


class PhotoDock(_td_QDockWidget):
    """Khung xem ảnh: theo đối tượng đang chọn của lớp ảnh; ◀ ▶ theo giờ chụp; lọc theo lô đang chọn."""

    def __init__(self, iface):
        super().__init__("Ảnh thực địa — Forest and Parcel Toolkit", iface.mainWindow() if iface is not None else None)
        self.setObjectName("TinDongPhotoDock")
        from .dlg450 import later_dock_help  # (G3)

        later_dock_help(self, "thuc-dia")
        self.iface = iface
        self.layer = None
        self.order: list = []
        self.cur_i = -1
        w = QWidget()
        v = QVBoxLayout(w)
        top = QHBoxLayout()
        self.layer_cb = QComboBox()
        top.addWidget(self.layer_cb, 1)
        b_ref = _td_QPushButton("↻")
        b_ref.setToolTip("Tải lại danh sách lớp ảnh")
        b_ref.clicked.connect(lambda _c=False: self.refresh_layers())
        top.addWidget(b_ref)
        v.addLayout(top)
        self.img = _td_QLabel("Chọn một ảnh trên bản đồ (công cụ Chọn) hoặc bấm ◀ ▶.")
        self.img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img.setMinimumHeight(240)
        v.addWidget(self.img, 1)
        self.b_net = _td_QPushButton("Mở ảnh từ máy đó…")      # only for a photo on another computer
        self.b_net.clicked.connect(lambda _c=False: self.show_net())
        self.b_net.setVisible(False)
        v.addWidget(self.b_net)
        self.info = _td_QLabel("")
        self.info.setWordWrap(True)
        v.addWidget(self.info)
        nav = QHBoxLayout()
        for text, fn in (("◀", lambda: self.step(-1)), ("▶", lambda: self.step(1)), ("Phóng tới", self.zoom),
                         ("Mở tệp", self.open_file), ("Mở thư mục", self.open_folder), ("In ảnh…", self.print_photo)):
            b = _td_QPushButton(text)
            b.clicked.connect(lambda _c=False, fn=fn: fn())
            nav.addWidget(b)
            if text == "In ảnh…":
                b.setToolTip("In ảnh đang xem: xem trước, chọn máy in / khổ giấy / hướng giấy, vừa trang hoặc lấp đầy, "
                             "chú thích dưới ảnh (in ra PDF: chọn máy in Microsoft Print to PDF)")
                self.b_print = b
        v.addLayout(nav)
        self.only_lot = _td_QCheckBox("Chỉ ảnh của lô đang chọn ở lớp lô")
        self.only_lot.toggled.connect(lambda _c: self.rebuild())
        v.addWidget(self.only_lot)
        self.note = QPlainTextEdit()
        self.note.setPlaceholderText("Ghi chú cho ảnh này (lưu vào trường ghi_chu)")
        self.note.setMaximumHeight(60)
        v.addWidget(self.note)
        b_save = _td_QPushButton("Lưu ghi chú")
        b_save.clicked.connect(lambda _c=False: self.save_note())
        v.addWidget(b_save)
        self.setWidget(w)
        self.layer_cb.currentIndexChanged.connect(lambda _i: self.set_layer(
            QgsProject.instance().mapLayer(self.layer_cb.currentData())))
        self.refresh_layers()

    def refresh_layers(self):
        cur = self.layer_cb.currentData()
        self.layer_cb.blockSignals(True)
        self.layer_cb.clear()
        for lyr in QgsProject.instance().mapLayers().values():
            if is_photo_layer(lyr):
                self.layer_cb.addItem(lyr.name(), lyr.id())
        self.layer_cb.blockSignals(False)
        i = self.layer_cb.findData(cur)
        self.layer_cb.setCurrentIndex(max(0, i))
        self.set_layer(QgsProject.instance().mapLayer(self.layer_cb.currentData()) if self.layer_cb.count() else None)

    def set_layer(self, lyr):
        if self.layer is not None:
            try:
                self.layer.selectionChanged.disconnect(self._sel)
            except (TypeError, RuntimeError):
                pass
        self.layer = lyr
        if lyr is not None:
            lyr.selectionChanged.connect(self._sel)
        self.rebuild()

    def rebuild(self):
        self.order = []
        if self.layer is None:
            return
        allowed = None
        if self.only_lot.isChecked():
            allowed = self._selected_lot_codes()
        feats = []
        for f in self.layer.getFeatures(QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)):
            if allowed is not None and str(_get(f, "lo")) not in allowed:
                continue
            feats.append((str(_get(f, "thoi_gian") or ""), f.id()))
        self.order = [fid for _t, fid in sorted(feats)]
        self.cur_i = -1

    def _selected_lot_codes(self):
        al = self.iface.activeLayer() if self.iface is not None else None
        if al is None or al is self.layer or not isinstance(al, QgsVectorLayer):
            return None
        from ..core import labels as L

        r, _i = L.smart_roles(al.fields().names(), None)
        chain = r.get("_code") or []
        codes = set()
        for f in al.selectedFeatures():
            codes.add(next((str(f[n]) for n in chain if L.is_filled(f[n])), f"#{f.id()}"))
        return codes or None

    def _sel(self, selected, _deselected, _clear):
        if selected:
            self.show_fid(selected[0])

    def step(self, d: int):
        if not self.order:
            self.rebuild()
        if not self.order:
            return
        self.cur_i = (self.cur_i + d) % len(self.order)
        self.show_fid(self.order[self.cur_i])

    def show_fid(self, fid):
        if self.layer is None:
            return
        f = self.layer.getFeature(fid)
        if not f.isValid():
            return
        self.cur = f
        if fid in self.order:
            self.cur_i = self.order.index(fid)
        self._show_image(str(_get(f, "duong_dan") or ""))
        lo, xa, huong = _get(f, "lo"), _get(f, "xa"), _num(_get(f, "huong"))
        self.info.setText(f"<b>{K.esc(_get(f, 'ten_anh'))}</b> · {K.esc(_get(f, 'thoi_gian') or 'không rõ giờ')}"
                          + (f" · lô {K.esc(lo)}" if lo else "") + (f" · {K.esc(xa)}" if xa else "")
                          + (f" · hướng {huong:.0f}°" if huong is not None else ""))
        self.note.setPlainText(str(_get(f, "ghi_chu") or ""))

    def _show_image(self, path: str):
        ok = P.may_open(path, known_files(self.layer))
        self.b_net.setVisible(not ok)
        if not ok:              # do not even look whether it exists
            self.img.setText(K.tip(f"Ảnh nằm trên máy khác trong mạng: {K.remote_host(path)[:60]}"))
            return
        img = P.load_image(path)
        if img.isNull():
            self.img.setText(NO_PHOTO)
        else:
            self.img.setPixmap(QPixmap.fromImage(img).scaled(max(200, self.img.width()), max(200, self.img.height()),
                                                             Qt.AspectRatioMode.KeepAspectRatio,
                                                             Qt.TransformationMode.SmoothTransformation))

    def _allow(self, path: str) -> bool:
        return P.may_open(path, known_files(self.layer), lambda host: ask_host(self, host))

    def show_net(self):
        f = getattr(self, "cur", None)
        if f is not None and self._allow(str(_get(f, "duong_dan") or "")):
            self._show_image(str(_get(f, "duong_dan") or ""))

    def zoom(self):
        f = getattr(self, "cur", None)
        if f is None or self.layer is None:
            return
        c = self.iface.mapCanvas()
        p = QgsCoordinateTransform(self.layer.crs(), c.mapSettings().destinationCrs(),
                                   QgsProject.instance()).transform(f.geometry().asPoint())
        c.setCenter(p)
        if c.scale() > 5000:
            c.zoomScale(2000)
        c.refresh()

    def open_file(self):
        f = getattr(self, "cur", None)
        path = str(_get(f, "duong_dan") or "") if f is not None else ""
        if f is None or not self._allow(path):
            return
        # the path comes from the layer's data, and the system starts whatever it is given: photos only
        if not os.path.isfile(path):
            self.info.setText(NO_PHOTO)
        elif K.ext_of(path) not in P.EXTS:
            self.info.setText("Không mở được ảnh.")
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def open_folder(self):
        f = getattr(self, "cur", None)
        path = str(_get(f, "duong_dan") or "") if f is not None else ""
        if f is None or not self._allow(path):
            return
        folder = os.path.dirname(path)
        if not os.path.isdir(folder):
            self.info.setText(NO_PHOTO)
        elif sys.platform == "darwin" and K.ext_of(folder):      # X.app is a folder too, and opening it starts it
            QProcess.startDetached(*LS.open_folder_command(folder, select=False))
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def print_photo(self):
        """in ảnh đang xem (xem trước rồi in) — ui/photo_print.py."""
        f = getattr(self, "cur", None)
        if f is None:
            self.info.setText("Chọn một ảnh trước (công cụ Chọn trên bản đồ, hoặc ◀ ▶) rồi bấm In ảnh.")
            return False
        from .photo_print import print_feature

        if not self._allow(str(_get(f, "duong_dan") or "")):
            return False
        ok = print_feature(self, f, self._allow)
        if not ok:
            self.info.setText("Không mở được tệp ảnh để in (đã dời thư mục? dùng “Tìm lại thư mục ảnh”).")
        return ok

    def save_note(self):
        f = getattr(self, "cur", None)
        if f is None or self.layer is None:
            return False
        lyr = self.layer
        idx = lyr.fields().indexOf("ghi_chu")
        if idx < 0:
            return False
        if not lyr.isEditable():
            lyr.startEditing()
        ok = lyr.changeAttributeValue(f.id(), idx, self.note.toPlainText())
        if self.iface is not None:
            _tdbar(self.iface.messageBar()).pushInfo("Forest and Parcel Toolkit", "Đã ghi chú — nhớ Lưu lớp ảnh.")
        return ok


# ---------------------------------------------------------------- việc trên lớp ảnh
def _v(x):
    """NULL của QGIS (QVariant) → None."""
    try:
        if x is None or (hasattr(x, "isNull") and x.isNull()):
            return None
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.photos_ui:_v", _td_e)
    return x


def _get(f, name: str):
    """Value of a field; None when the cell is empty or the layer has no such field: any layer with ten_anh and duong_dan
    counts as a photo layer."""
    i = f.fieldNameIndex(name)
    return _v(f.attribute(i)) if i >= 0 else None


def _num(x):
    """Number of a cell or None; a CSV file has only text, an empty one when the photo has no direction."""
    try:
        return float(_v(x))
    except (TypeError, ValueError):
        return None


def items_of(lyr) -> list:
    out = []
    ct = QgsCoordinateTransform(lyr.crs(), WGS, QgsProject.instance())
    for f in lyr.getFeatures():
        g = f.geometry()
        if g is None or g.isEmpty():
            continue
        p = ct.transform(g.asPoint())
        out.append({"ten": _get(f, "ten_anh"), "lat": p.y(), "lon": p.x(), "duong_dan": _get(f, "duong_dan"),
                    "thoi_gian": _get(f, "thoi_gian"), "lo": _get(f, "lo"), "xa": _get(f, "xa"), "ghi_chu": _get(f, "ghi_chu"),
                    "huong": _num(_get(f, "huong"))})
    return out


def export_items(parent, lyr) -> list:
    """items_of(lyr) with one question for each other computer that holds photos; the photos of a computer the user does
    not want to connect to are left out (their points and texts stay)."""
    answers: dict = {}

    def ask(host):
        if host.lower() not in answers:
            answers[host.lower()] = ask_host(parent, host)
        return answers[host.lower()]

    items, known = items_of(lyr), list(known_files(lyr))
    for it in items:
        if not P.may_open(it["duong_dan"], known, ask):
            it["duong_dan"] = None
    return items


def relink_layer(lyr, new_root: str) -> int:
    idx = lyr.fields().indexOf("duong_dan")
    if idx < 0:
        return 0
    paths = {f.id(): str(f["duong_dan"] or "") for f in lyr.getFeatures()}
    P.agree(new_root)
    mp = P.relink(list(paths.values()), new_root)
    if not mp:
        return 0
    if not lyr.isEditable():
        lyr.startEditing()
    lyr.beginEditCommand("Forest and Parcel Toolkit: tìm lại thư mục ảnh")
    n = 0
    for fid, old in paths.items():
        if old in mp and mp[old] != old:
            lyr.changeAttributeValue(fid, idx, mp[old])
            n += 1
    lyr.endEditCommand()
    return n


def export_kmz(iface, lyr, path: str | None = None) -> str | None:
    if path is None:
        path, _f = _td_QFileDialog.getSaveFileName(iface.mainWindow() if iface else None, TITLE,
                                               os.path.join(os.path.expanduser("~"), "anh_thuc_dia.kmz"), "KMZ (*.kmz)")
        if not path:
            return None
    n = P.write_kmz(path, export_items(iface.mainWindow() if iface else None, lyr), lyr.name())
    if iface is not None:
        _tdbar(iface.messageBar()).pushSuccess("Forest and Parcel Toolkit", f"Đã xuất KMZ {n} ảnh: {K.esc(path)}")
    return path


def export_album(iface, lyr, folder: str | None = None) -> str | None:
    if folder is None:
        folder = _td_QFileDialog.getExistingDirectory(iface.mainWindow() if iface else None, "Thư mục album — Forest and Parcel Toolkit")
        if not folder:
            return None
        folder = P.free_path(os.path.join(folder, f"album_anh_{dt.date.today():%Y%m%d}"))
    out = P.write_album(folder, export_items(iface.mainWindow() if iface else None, lyr), lyr.name())
    if iface is not None:
        _tdbar(iface.messageBar()).pushSuccess("Forest and Parcel Toolkit", f"Đã lập album: {K.esc(out)}")
    return out


def open_import(iface, keep):
    d = ImportDialog(iface, keep=keep)
    keep.append(d)
    fit.show(d)
    return d
