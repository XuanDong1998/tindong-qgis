"""Góc – cạnh và đỉnh bằng số.

Thẻ 1 — Dựng thửa từ góc – cạnh: điểm đầu (gõ tọa độ hoặc nhấp trên bản đồ) + bảng góc và chiều dài cạnh (gõ hoặc dán từ
Excel) → dựng hình, báo sai số khép (mét và tỷ lệ 1 : N), diện tích; có thể bình sai khép theo chiều dài cạnh; thêm vào
lớp vùng / đường đang chọn trong vùng đệm chỉnh sửa (một bước hoàn tác, không tự lưu).
Thẻ 2 — Đỉnh và cạnh của lô đang chọn: bảng số hiệu đỉnh, tọa độ, chiều dài cạnh, góc phương vị; sửa tọa độ bằng số rồi
áp dụng (giữ nguyên cấu trúc phần / vòng của hình); xuất Excel.

Góc phương vị là phương vị LƯỚI (từ hướng Bắc của lưới tọa độ, theo chiều kim đồng hồ). Lớp phải ở hệ tọa độ phẳng tính
bằng mét (VN-2000, UTM). Lõi: core/cogo.py."""
from __future__ import annotations

from qgis.core import QgsFeatureRequest, QgsGeometry, QgsPointXY, QgsVectorLayerUtils, QgsWkbTypes
from qgis.gui import QgsRubberBand
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QApplication, QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QTableWidget,
                                 QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from .. import settings as S
from ..core import cogo as CG
from ..core import safe as K
from ..core.log import note as _log_note
from . import dlg490 as D
from .pick_point_tool import PickPointTool, to_layer
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QLabel as _td_QLabel, QPushButton as _td_QPushButton

TITLE = "Góc – cạnh và đỉnh bằng số — Forest and Parcel Toolkit"
_open: dict = {}


def num(v: float, nd: int = 3) -> str:
    return f"{v:,.{nd}f}".replace(",", " ").replace(".", ",")


def metric(layer) -> bool:
    try:
        return layer.crs().isValid() and not layer.crs().isGeographic()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.cogo_dialog:metric", _td_e)
        return False


def build_geometry(layer, pts: list, closed: bool):
    """Hình cho lớp (vùng / đường) từ [(E, N)]; closed: điểm cuối là điểm đầu (bỏ điểm lặp)."""
    kind = D.geom_kind(layer)
    use = list(pts[:-1]) if closed and len(pts) > 1 else list(pts)
    qp = [QgsPointXY(e, n) for e, n in use]
    if kind == "polygon":
        if len(qp) < 3:
            raise CG.CogoError("cần ít nhất 3 đỉnh để thành vùng")
        g = QgsGeometry.fromPolygonXY([qp + [qp[0]]])
    elif kind == "line":
        if len(qp) < 2:
            raise CG.CogoError("cần ít nhất 2 điểm để thành đường")
        g = QgsGeometry.fromPolylineXY(qp + ([qp[0]] if closed else []))
    else:
        raise CG.CogoError("lớp đích phải là lớp vùng hoặc lớp đường")
    if QgsWkbTypes.isMultiType(layer.wkbType()):
        g.convertToMultiType()
    return g


def vertex_table(geom: QgsGeometry) -> list:
    """[{nr, part, ring, stt, e, n, canh, pv}] — đỉnh của hình, bỏ đỉnh khép lặp lại ở cuối mỗi vòng của vùng."""
    is_poly = QgsWkbTypes.geometryType(geom.wkbType()) == QgsWkbTypes.GeometryType.PolygonGeometry
    groups, nr = {}, 0
    while True:
        p = geom.vertexAt(nr)
        if p.isEmpty():
            break
        ok, vid = geom.vertexIdFromVertexNr(nr)
        if not ok:
            break
        groups.setdefault((vid.part, vid.ring), []).append((nr, p.x(), p.y()))
        nr += 1
    rows = []
    for (part, ring), vs in groups.items():
        closed = is_poly
        if closed and len(vs) > 1:
            vs = vs[:-1]
        ed = CG.edges([(e, n) for _nr, e, n in vs], closed) if len(vs) > 1 else []
        for k, (vnr, e, n) in enumerate(vs):
            ln, az = (ed[k][2], ed[k][3]) if k < len(ed) else (None, None)
            rows.append({"nr": vnr, "part": part + 1, "ring": ring + 1, "stt": k + 1, "e": e, "n": n, "canh": ln, "pv": az})
    return rows


class CogoDialog(_td_QDialog):
    def __init__(self, iface, layer=None, parent=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.setObjectName("td_cogo490")
        self.setWindowTitle(TITLE)
        self.iface = iface
        self.result = None
        self.bands: list = []
        self.tool = None
        self._prev_tool = None
        self.v_fid = None
        self.v_rows: list = []
        v = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(_td_QLabel("Lớp"))
        self.cb_layer = D.LayerCombo(iface, self)
        if layer is not None:
            self.cb_layer.set_layer(layer)
        top.addWidget(self.cb_layer, 1)
        self.ck_xnorth = _td_QCheckBox("X = Bắc, Y = Đông (cách ghi của hồ sơ địa chính)")
        self.ck_xnorth.setChecked(S.get("cogo490_xnorth", "1") != "0")
        top.addWidget(self.ck_xnorth)
        v.addLayout(top)
        self.tabs = QTabWidget()
        v.addWidget(self.tabs, 1)
        # ------------------------------------------------ thẻ 1
        w1 = QWidget()
        a = QVBoxLayout(w1)
        g = QGridLayout()
        self.lb_x, self.lb_y = _td_QLabel(), _td_QLabel()
        self.ed_x, self.ed_y = QLineEdit(), QLineEdit()
        self.b_pick = _td_QPushButton("Nhấp điểm đầu trên bản đồ")
        self.b_pick.setCheckable(True)
        g.addWidget(self.lb_x, 0, 0)
        g.addWidget(self.ed_x, 0, 1)
        g.addWidget(self.lb_y, 0, 2)
        g.addWidget(self.ed_y, 0, 3)
        g.addWidget(self.b_pick, 0, 4)
        self.cb_mode = QComboBox()
        self.cb_mode.addItem("Góc phương vị của từng cạnh", "phuong_vi")
        self.cb_mode.addItem("Phương vị cạnh đầu + góc kẹp tại các đỉnh sau (theo chiều kim đồng hồ)", "goc_kep")
        g.addWidget(_td_QLabel("Cách ghi góc"), 1, 0)
        g.addWidget(self.cb_mode, 1, 1, 1, 4)
        a.addLayout(g)
        self.legs = QTableWidget(0, 2)
        self.legs.setHorizontalHeaderLabels(["Góc (độ, hoặc độ°phút′giây″)", "Chiều dài cạnh (m)"])
        self.legs.horizontalHeader().setStretchLastSection(True)
        self.legs.setColumnWidth(0, 260)
        a.addWidget(self.legs, 1)
        r = QHBoxLayout()
        self.b_paste = _td_QPushButton("Dán từ bảng tạm")
        self.b_row = _td_QPushButton("Thêm dòng")
        self.b_del = _td_QPushButton("Xóa dòng")
        self.ck_closed = _td_QCheckBox("Cạnh cuối quay về điểm đầu (khép kín)")
        self.ck_closed.setChecked(True)
        self.ck_adjust = _td_QCheckBox("Bình sai khép theo chiều dài cạnh")
        for w in (self.b_paste, self.b_row, self.b_del, self.ck_closed, self.ck_adjust):
            r.addWidget(w)
        r.addStretch(1)
        a.addLayout(r)
        self.lb_res = _td_QLabel("")
        self.lb_res.setWordWrap(True)
        a.addWidget(self.lb_res)
        r = QHBoxLayout()
        self.b_calc = _td_QPushButton("Tính và xem trước")
        self.b_add = _td_QPushButton("Thêm vào lớp")
        self.b_add.setEnabled(False)
        r.addWidget(self.b_calc)
        r.addWidget(self.b_add)
        r.addStretch(1)
        a.addLayout(r)
        self.tabs.addTab(w1, "Dựng thửa từ góc – cạnh")
        # ------------------------------------------------ thẻ 2
        w2 = QWidget()
        b = QVBoxLayout(w2)
        r = QHBoxLayout()
        self.b_take = _td_QPushButton("Lấy lô đang chọn")
        self.lb_lot = _td_QLabel("Chưa lấy lô.")
        self.lb_lot.setTextFormat(Qt.TextFormat.PlainText)      # holds the layer name
        r.addWidget(self.b_take)
        r.addWidget(self.lb_lot, 1)
        b.addLayout(r)
        self.vt = QTableWidget(0, 7)
        self.vt.horizontalHeader().setStretchLastSection(True)
        b.addWidget(self.vt, 1)
        self.lb_v = _td_QLabel("Sửa trực tiếp hai cột tọa độ rồi bấm Áp dụng. Cột Cạnh và Phương vị là của cạnh từ đỉnh ở dòng đó "
                           "tới đỉnh kế tiếp.")
        self.lb_v.setWordWrap(True)
        b.addWidget(self.lb_v)
        r = QHBoxLayout()
        self.b_vapply = _td_QPushButton("Áp dụng tọa độ đã sửa")
        self.b_xlsx = _td_QPushButton("Xuất bảng ra Excel…")
        r.addWidget(self.b_vapply)
        r.addWidget(self.b_xlsx)
        r.addStretch(1)
        b_close = _td_QPushButton("Đóng")
        r.addWidget(b_close)
        b.addLayout(r)
        self.tabs.addTab(w2, "Đỉnh và cạnh của lô đang chọn")
        self.b_pick.toggled.connect(self._pick)
        self.b_paste.clicked.connect(lambda _c=False: self.set_legs_text(QApplication.clipboard().text()))
        self.b_row.clicked.connect(lambda _c=False: self.legs.insertRow(self.legs.rowCount()))
        self.b_del.clicked.connect(lambda _c=False: self.legs.removeRow(max(0, self.legs.currentRow())))
        self.b_calc.clicked.connect(lambda _c=False: self.compute())
        self.b_add.clicked.connect(lambda _c=False: self.add_feature())
        self.b_take.clicked.connect(lambda _c=False: self.take_feature())
        self.b_vapply.clicked.connect(lambda _c=False: self.apply_vertices())
        self.b_xlsx.clicked.connect(lambda _c=False: self.export())
        self.ck_xnorth.toggled.connect(lambda _b: self._labels())
        b_close.clicked.connect(self.close)
        self.resize(760, 560)
        for _ in range(4):
            self.legs.insertRow(self.legs.rowCount())
        self._labels()

    # ------------------------------------------------------------------ chung
    def layer(self):
        return self.cb_layer.layer()

    def xnorth(self) -> bool:
        return self.ck_xnorth.isChecked()

    def _labels(self):
        S.put("cogo490_xnorth", "1" if self.xnorth() else "0")
        self.lb_x.setText("X (Bắc)" if self.xnorth() else "X (Đông)")
        self.lb_y.setText("Y (Đông)" if self.xnorth() else "Y (Bắc)")
        self.vt.setHorizontalHeaderLabels(["Phần", "Vòng", "Số hiệu đỉnh", "X (Bắc)" if self.xnorth() else "X (Đông)",
                                           "Y (Đông)" if self.xnorth() else "Y (Bắc)", "Cạnh (m)", "Phương vị"])
        if self.v_rows:
            self._fill_vertices()

    def _en(self, x: float, y: float) -> tuple:
        """(X, Y) như người dùng gõ → (E, N)."""
        return (y, x) if self.xnorth() else (x, y)

    def _xy(self, e: float, n: float) -> tuple:
        return (n, e) if self.xnorth() else (e, n)

    def _clear(self):
        canvas = self.iface.mapCanvas() if self.iface is not None else None
        for rb in self.bands:
            try:
                if canvas is not None:
                    canvas.scene().removeItem(rb)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.cogo_dialog:_clear", _td_e)
                pass
        self.bands = []

    def _draw(self, geom):
        self._clear()
        canvas = self.iface.mapCanvas() if self.iface is not None else None
        lyr = self.layer()
        if canvas is None or lyr is None or geom is None:
            return
        try:
            rb = QgsRubberBand(canvas, QgsWkbTypes.geometryType(lyr.wkbType()))
            rb.setStrokeColor(QColor("#2e7d32"))
            rb.setWidth(2)
            rb.setFillColor(QColor(46, 125, 50, 40))
            rb.setToGeometry(geom, lyr)
            self.bands.append(rb)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.cogo_dialog:_draw", e)

    # ------------------------------------------------------------------ thẻ 1
    def set_start(self, e: float, n: float):
        x, y = self._xy(e, n)
        self.ed_x.setText(f"{x:.3f}".replace(".", ","))
        self.ed_y.setText(f"{y:.3f}".replace(".", ","))

    def _pick(self, on: bool):
        canvas = self.iface.mapCanvas() if self.iface is not None else None
        if canvas is None:
            return
        if not on:
            if self.tool is not None and canvas.mapTool() is self.tool and self._prev_tool is not None:
                canvas.setMapTool(self._prev_tool)
            return
        if self.tool is None:
            self.tool = PickPointTool(canvas)

            def got(pt):
                p = to_layer(canvas, self.layer(), pt)
                self.set_start(p.x(), p.y())
                self.b_pick.setChecked(False)

            self.tool.picked.connect(got)
            self.tool.cancelled.connect(lambda: self.b_pick.setChecked(False))
        self._prev_tool = canvas.mapTool()
        canvas.setMapTool(self.tool)

    def set_legs(self, legs: list):
        self.legs.setRowCount(0)
        for a, d in legs:
            r = self.legs.rowCount()
            self.legs.insertRow(r)
            self.legs.setItem(r, 0, QTableWidgetItem(a if isinstance(a, str) else f"{a:.6f}".rstrip("0").rstrip(".").replace(".", ",")))
            self.legs.setItem(r, 1, QTableWidgetItem(d if isinstance(d, str) else f"{d:.3f}".replace(".", ",")))

    def set_legs_text(self, text: str) -> bool:
        try:
            legs = CG.parse_legs(text)
        except CG.CogoError as e:
            self.lb_res.setText(K.tip(f"Chưa dán được: {e}."))
            return False
        if not legs:
            self.lb_res.setText("Bảng tạm không có dòng “góc – cạnh” nào (mỗi dòng hai ô: góc, chiều dài).")
            return False
        self.set_legs(legs)
        self.lb_res.setText(f"Đã nhận {len(legs)} cạnh. Bấm Tính và xem trước.")
        return True

    def read_legs(self) -> list:
        out = []
        for r in range(self.legs.rowCount()):
            a = self.legs.item(r, 0).text().strip() if self.legs.item(r, 0) else ""
            d = self.legs.item(r, 1).text().strip() if self.legs.item(r, 1) else ""
            if not a and not d:
                continue
            try:
                ang, dist = CG.parse_angle(a), CG.parse_number(d)
            except CG.CogoError as e:
                raise CG.CogoError(f"dòng {r + 1}: {e}") from e
            if dist <= 0:
                raise CG.CogoError(f"dòng {r + 1}: chiều dài cạnh phải lớn hơn 0")
            out.append((ang, dist))
        return out

    def compute(self):
        self.result = None
        self.b_add.setEnabled(False)
        self._clear()
        lyr = self.layer()
        try:
            if lyr is None:
                raise CG.CogoError("chưa chọn lớp đích")
            if not metric(lyr):
                raise CG.CogoError("lớp đích phải ở hệ tọa độ phẳng tính bằng mét (VN-2000, UTM); lớp này đang ở hệ kinh – vĩ độ")
            e0, n0 = self._en(CG.parse_number(self.ed_x.text()), CG.parse_number(self.ed_y.text()))
            legs = CG.to_azimuths(self.read_legs(), self.cb_mode.currentData())
            if len(legs) < 2:
                raise CG.CogoError("cần ít nhất 2 cạnh")
            pts = CG.traverse(e0, n0, legs)
            closed = self.ck_closed.isChecked()
            c = CG.closure(pts) if closed else None
            if closed and self.ck_adjust.isChecked():
                pts = CG.adjust(pts)
            geom = build_geometry(lyr, pts, closed)
        except CG.CogoError as e:
            self.lb_res.setText(K.tip(f"Chưa tính được: {e}."))
            return None
        txt = f"{len(legs)} cạnh, tổng chiều dài {num(sum(d for _a, d in legs), 2)} m."
        if c is not None:
            ratio = f"1 : {c['ty_le']:,.0f}".replace(",", " ") if c["ty_le"] else "khép tuyệt đối"
            txt += (f" Sai số khép {num(c['sai_so'], 3)} m (ΔĐông {num(c['de'], 3)}, ΔBắc {num(c['dn'], 3)}); tỷ lệ {ratio}."
                    + (" Đã bình sai: điểm cuối trùng điểm đầu." if self.ck_adjust.isChecked() else
                       " Chưa bình sai: hình khép bằng cách nối đỉnh cuối cùng về điểm đầu."))
        if D.geom_kind(lyr) == "polygon":
            txt += f" Diện tích {num(geom.area(), 1)} m² ({num(geom.area() / 10000, 4)} ha)."
            if not geom.isGeosValid():
                txt += " <b style='color:#b71c1c'>Hình tự cắt — kiểm lại góc / cạnh.</b>"
        self.result = {"pts": pts, "closure": c, "geom": geom, "legs": legs}
        self.lb_res.setText(txt + " Chưa ghi — bấm Thêm vào lớp.")
        self.b_add.setEnabled(True)
        self._draw(geom)
        return self.result

    def add_feature(self) -> bool:
        lyr = self.layer()
        if lyr is None or not self.result:
            return False
        if not lyr.isEditable() and not lyr.startEditing():
            self.lb_res.setText("Lớp không cho sửa (chỉ đọc hoặc nguồn không hỗ trợ).")
            return False
        lyr.beginEditCommand("Dựng thửa từ góc – cạnh")
        try:
            ft = QgsVectorLayerUtils.createFeature(lyr, self.result["geom"], {})
            if not lyr.addFeature(ft):
                raise RuntimeError("QGIS không nhận đối tượng mới")
            lyr.endEditCommand()
        except Exception as e:  # noqa: BLE001
            lyr.destroyEditCommand()
            self.lb_res.setText(K.tip(f"Chưa thêm được: {e}"))
            return False
        self._clear()
        msg = f"Đã thêm một đối tượng vào “{lyr.name()}” (Ctrl+Z để bỏ; chưa lưu). Thuộc tính điền sau trong bảng."
        self.lb_res.setText(K.tip(msg))
        D.push(self.iface, K.esc(msg), "ok")
        lyr.triggerRepaint()
        self.result = None
        self.b_add.setEnabled(False)
        return True

    # ------------------------------------------------------------------ thẻ 2
    def take_feature(self) -> bool:
        lyr = self.layer()
        self.v_fid, self.v_rows = None, []
        self.vt.setRowCount(0)
        if lyr is None or lyr.selectedFeatureCount() != 1:
            self.lb_lot.setText("Chọn đúng MỘT đối tượng của lớp rồi bấm “Lấy lô đang chọn”.")
            return False
        ft = next(lyr.getSelectedFeatures())
        if not ft.hasGeometry() or D.geom_kind(lyr) not in ("polygon", "line"):
            self.lb_lot.setText("Chỉ dùng cho lớp vùng hoặc lớp đường.")
            return False
        self.v_fid = ft.id()
        self.v_rows = vertex_table(ft.geometry())
        self.lb_lot.setText(f"“{lyr.name()}” · fid {self.v_fid} · {len(self.v_rows)} đỉnh"
                            + ("" if metric(lyr) else " · lớp ở hệ kinh – vĩ độ: cột Cạnh và Phương vị không có nghĩa mét"))
        self._fill_vertices()
        return True

    def _fill_vertices(self):
        self.vt.blockSignals(True)
        self.vt.setRowCount(len(self.v_rows))
        for r, row in enumerate(self.v_rows):
            x, y = self._xy(row["e"], row["n"])
            cells = [str(row["part"]), str(row["ring"]), str(row["stt"]), f"{x:.3f}".replace(".", ","), f"{y:.3f}".replace(".", ","),
                     "" if row["canh"] is None else num(row["canh"], 2), "" if row["pv"] is None else CG.dms(row["pv"])]
            for c, t in enumerate(cells):
                it = QTableWidgetItem(t)
                if c not in (3, 4):
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.vt.setItem(r, c, it)
        self.vt.blockSignals(False)

    def edited(self) -> dict:
        """{số thứ tự đỉnh trong hình: (E, N)} cho các dòng có tọa độ khác hình hiện tại (quá 0,5 mm)."""
        out = {}
        for r, row in enumerate(self.v_rows):
            try:
                e, n = self._en(CG.parse_number(self.vt.item(r, 3).text()), CG.parse_number(self.vt.item(r, 4).text()))
            except CG.CogoError as ex:
                raise CG.CogoError(f"dòng {r + 1}: {ex}") from ex
            if abs(e - row["e"]) > 0.0005 or abs(n - row["n"]) > 0.0005:
                out[row["nr"]] = (e, n)
        return out

    def apply_vertices(self) -> int:
        lyr = self.layer()
        if lyr is None or self.v_fid is None:
            return 0
        ft = next(lyr.getFeatures(QgsFeatureRequest(self.v_fid)), None)
        if ft is None:
            self.lb_v.setText("Lô không còn trong lớp.")
            return 0
        try:
            ch = self.edited()
        except CG.CogoError as e:
            self.lb_v.setText(K.tip(f"Chưa áp dụng: {e}."))
            return 0
        if not ch:
            self.lb_v.setText("Không có tọa độ nào khác hình hiện tại.")
            return 0
        g = QgsGeometry(ft.geometry())
        for nr, (e, n) in ch.items():
            if not g.moveVertex(e, n, nr):
                self.lb_v.setText("QGIS không dời được đỉnh — lấy lại lô rồi thử lại.")
                return 0
        if D.geom_kind(lyr) == "polygon" and not g.isGeosValid():
            self.lb_v.setText("<b style='color:#b71c1c'>Không áp dụng: hình sau khi sửa bị tự cắt.</b> Kiểm lại tọa độ vừa gõ.")
            return 0
        if not lyr.isEditable() and not lyr.startEditing():
            self.lb_v.setText("Lớp không cho sửa (chỉ đọc hoặc nguồn không hỗ trợ).")
            return 0
        lyr.beginEditCommand("Sửa đỉnh bằng số")
        if not lyr.changeGeometry(self.v_fid, g):
            lyr.destroyEditCommand()
            self.lb_v.setText("QGIS không nhận hình mới.")
            return 0
        lyr.endEditCommand()
        lyr.triggerRepaint()
        self.v_rows = vertex_table(g)
        self._fill_vertices()
        self.lb_v.setText(f"Đã dời {len(ch)} đỉnh (một bước hoàn tác — Ctrl+Z để bỏ; chưa lưu).")
        return len(ch)

    def export(self) -> str:
        if not self.v_rows:
            return ""
        heads = [self.vt.horizontalHeaderItem(c).text() for c in range(7)]
        rows = []
        for row in self.v_rows:
            x, y = self._xy(row["e"], row["n"])
            rows.append([row["part"], row["ring"], row["stt"], round(x, 3), round(y, 3),
                         "" if row["canh"] is None else round(row["canh"], 3), "" if row["pv"] is None else CG.dms(row["pv"])])
        try:
            return D.save_xlsx(self, "bang_dinh_canh.xlsx", heads, rows, "Đỉnh và cạnh")
        except Exception as e:  # noqa: BLE001
            _log_note("ui.cogo_dialog:export", e)
            return ""

    def closeEvent(self, ev):
        self._clear()
        if self.b_pick.isChecked():
            self.b_pick.setChecked(False)
        _open.pop("dlg", None)
        super().closeEvent(ev)


def open_dialog(iface, layer=None):
    from . import fit

    d = _open.get("dlg")
    if d is not None:
        try:
            d.raise_()
            d.activateWindow()
            return d
        except RuntimeError:
            _open.pop("dlg", None)
    d = _open["dlg"] = CogoDialog(iface, D.active_vector(iface, layer))
    fit.show(d)
    return d
