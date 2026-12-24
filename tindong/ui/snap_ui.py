"""Bắt điểm: nút Bắt điểm ▾ (mẫu theo việc, chỉ bắt lớp này, dung sai), gợi ý cạnh con trỏ (bắt vào gì, lớp nào,
lô nào, trùng đỉnh lớp khác), tự kiểm khi bắt đầu sửa lớp, hộp “Vì sao không bắt được điểm?”."""
from __future__ import annotations

from qgis.core import Qgis, QgsProject, QgsVectorLayer
from qgis.gui import QgsMapTool
from qgis.PyQt.QtCore import QEvent, QObject, Qt, QTimer
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QActionGroup, QApplication, QHBoxLayout, QMenu, QVBoxLayout, QWidget

from .. import settings as S
from ..core import safe as K
from ..core import snapping as SN
from . import fit
from ..compat import ival
from ..core.log import note as _log_note
from ..i18n.qtx import QAction as _td_QAction, QDialog as _td_QDialog, QLabel as _td_QLabel, QMenu as _td_QMenu, QPushButton as _td_QPushButton
from ..i18n.qtx import tbar as _tdbar

TITLE = "Bắt điểm — Forest and Parcel Toolkit"


def _dpi() -> float:
    try:
        sc = QApplication.primaryScreen()
        return float(sc.logicalDotsPerInch()) if sc is not None else 96.0
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.snap_ui:_dpi", _td_e)
        return 96.0


def _is_edit_tool(tool) -> bool:
    flag = getattr(QgsMapTool, "EditTool", None)
    if flag is None:
        flag = QgsMapTool.Flag.EditTool
    try:
        return bool(tool.flags() & flag)
    except TypeError:
        return False


class SnapTip(QObject):
    """Chữ nhỏ cạnh con trỏ khi đang vẽ / sửa: bắt vào gì, lớp nào, lô nào; báo khi hai lớp trùng đỉnh."""

    def __init__(self, canvas):
        super().__init__()
        self.canvas = canvas
        self.label = None
        self.timer = QTimer()
        self.timer.setSingleShot(True)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self._update)
        self._pt = None
        self.on = False
        self._codes: dict = {}
        self.last_text = ""
        self.want_tip = True
        self.want_glow = False
        self.glow = None                 # ui/snap_glow.SnapGlow: tô sáng cạnh / đỉnh đang bắt

    def configure(self, tip: bool, glow: bool) -> None:
        """Bật / tắt riêng gợi ý chữ cạnh con trỏ và tô sáng chỗ bắt điểm (cùng một lần tính bắt điểm)."""
        self.want_tip, self.want_glow = bool(tip), bool(glow)
        if self.want_tip or self.want_glow:
            self.start()
        else:
            self.stop()
        if not self.want_tip and self.label is not None:
            self.label.hide()
        if not self.want_glow and self.glow is not None:
            self.glow.clear()
            self.glow = None

    def start(self):
        if self.on or self.canvas is None:
            return
        self.label = _td_QLabel(self.canvas.viewport())
        self.label.setTextFormat(Qt.TextFormat.PlainText)     # shows layer names and lot codes
        self.label.setStyleSheet("background:rgba(255,255,255,230);border:1px solid #2e7d32;border-radius:3px;"
                                 "padding:1px 4px;color:#1b5e20;font-size:11px;")
        self.label.hide()
        try:
            self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.snap_ui:SnapTip.start", _td_e)
        self.canvas.xyCoordinates.connect(self._moved)
        self.canvas.viewport().installEventFilter(self)
        self.on = True

    def stop(self):
        if not self.on:
            return
        try:
            self.canvas.xyCoordinates.disconnect(self._moved)
            self.canvas.viewport().removeEventFilter(self)
        except (TypeError, RuntimeError):
            pass
        if self.label is not None:
            self.label.deleteLater()
            self.label = None
        if self.glow is not None:
            self.glow.clear()
            self.glow = None
        self.on = False

    def eventFilter(self, obj, e):  # noqa: N802
        if e.type() == QEvent.Type.Leave:
            if self.label is not None:
                self.label.hide()
            if self.glow is not None:
                self.glow.hide()
        return False

    def _moved(self, pt):
        self._pt = pt
        self.timer.start()

    def _code_of(self, lyr, fid):
        from ..core import labels as L

        chain = self._codes.get(lyr.id())
        if chain is None:
            # đo tỷ lệ có dữ liệu như nhãn thông minh: LO trống thì lấy Ten_Lo / STT… (lấy mẫu, làm một lần mỗi lớp)
            try:
                fill = L.layer_fill(lyr, limit=1000)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.snap_ui:SnapTip._code_of", _td_e)
                fill = None
            r, _i = L.smart_roles(lyr.fields().names(), fill)
            chain = r.get("_code") or []
            self._codes[lyr.id()] = chain
        if not chain:
            return ""
        f = lyr.getFeature(fid)
        v = next((f[n] for n in chain if L.is_filled(f[n])), None)
        return f"lô {v}" if v is not None else ""

    def _match(self, pt):
        """Kết quả bắt điểm tại pt khi đang vẽ / sửa và bắt điểm đang bật; None nếu không bắt được gì."""
        tool = self.canvas.mapTool()
        if tool is None or not (_is_edit_tool(tool) or getattr(tool, "td_snap", False)):
            return None
        cfg = QgsProject.instance().snappingConfig()
        if not cfg.enabled():
            return None
        utils = self.canvas.snappingUtils()
        if utils is None:
            return None
        m = utils.snapToMap(pt)
        return m if m.isValid() else None

    def text_at(self, pt) -> str:
        m = self._match(pt)
        return self._text_of(m) if m is not None else ""

    def _text_of(self, m) -> str:
        cfg = QgsProject.instance().snappingConfig()
        utils = self.canvas.snappingUtils()
        txt = SN.match_text(m, self._code_of)
        # đỉnh trùng ở lớp khác đang được bắt
        others = []
        try:
            if int(m.type()) & 1:
                for lyr in QgsProject.instance().mapLayers().values():
                    if not isinstance(lyr, QgsVectorLayer) or lyr is m.layer():
                        continue
                    s = cfg.individualLayerSettings(lyr)
                    if not (s.valid() and s.enabled()):
                        continue
                    loc = utils.locatorForLayer(lyr)
                    m2 = loc.nearestVertex(m.point(), 1e-6) if loc is not None else None
                    if m2 is not None and m2.isValid() and m2.distance() < 1e-6:
                        others.append(lyr.name())
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.snap_ui:SnapTip.text_at", _td_e)
        if others:
            txt += " · trùng đỉnh lớp " + ", ".join(others[:2])
        return txt

    def _update(self):
        if self._pt is None:
            return
        try:
            m = self._match(self._pt)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.snap_ui:SnapTip._update/match", _td_e)
            m = None
        if self.want_glow:
            if self.glow is None:
                from .snap_glow import SnapGlow

                self.glow = SnapGlow(self.canvas)
            self.glow.show_match(m)
        if self.label is None or not self.want_tip:
            return
        try:
            txt = self._text_of(m) if m is not None else ""
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.snap_ui:SnapTip._update", _td_e)
            txt = ""
        self.last_text = txt
        if not txt:
            self.label.hide()
            return
        p = self.canvas.mapSettings().mapToPixel().transform(self._pt)
        self.label.setText(txt)
        self.label.adjustSize()
        self.label.move(int(p.x()) + 16, int(p.y()) + 14)
        self.label.show()
        self.label.raise_()


class DiagnoseDialog(_td_QDialog):
    def __init__(self, iface, layer=None, parent=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.iface = iface
        self.layer = layer
        self.setWindowTitle("Vì sao không bắt được điểm? — Forest and Parcel Toolkit")
        self.v = QVBoxLayout(self)
        self.body = QWidget()
        self.bv = QVBoxLayout(self.body)
        self.v.addWidget(self.body)
        row = QHBoxLayout()
        b_re = _td_QPushButton("Kiểm tra lại")
        b_re.clicked.connect(lambda _c=False: self.run())
        b_qgis = _td_QPushButton("Mở bảng bắt điểm của QGIS")
        b_qgis.clicked.connect(lambda _c=False: open_qgis_snapping(self.iface))
        b_close = _td_QPushButton("Đóng")
        b_close.clicked.connect(self.close)
        row.addWidget(b_re)
        row.addWidget(b_qgis)
        row.addStretch(1)
        row.addWidget(b_close)
        self.v.addLayout(row)
        tip = _td_QLabel("Mẹo: phím S bật / tắt bắt điểm ngay khi đang vẽ; giữ phím cách (Space) để kéo bản đồ.")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#555;")
        self.v.addWidget(tip)
        self.findings: list = []
        self.run()
        self.resize(640, 420)

    def _layer(self):
        if self.layer is not None:
            return self.layer
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and lyr.isEditable():
                return lyr
        al = self.iface.activeLayer() if self.iface is not None else None
        return al if isinstance(al, QgsVectorLayer) else None

    def run(self):
        while self.bv.count():
            it = self.bv.takeAt(0)
            if it.widget() is not None:
                it.widget().deleteLater()
        lyr = self._layer()
        canvas = self.iface.mapCanvas() if self.iface is not None else None
        self.findings = SN.diagnose(lyr, canvas, dpi=_dpi())
        icon = {"loi": "✖", "canh_bao": "⚠", "thong_tin": "•"}
        for f in self.findings:
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            lab = _td_QLabel(f"{icon.get(f.level, '•')} {f.text}")
            lab.setWordWrap(True)
            lab.setTextFormat(Qt.TextFormat.PlainText)
            if f.level == "loi":
                lab.setStyleSheet("color:#b71c1c;")
            h.addWidget(lab, 1)
            if f.fix:
                b = _td_QPushButton(f.fix_label or "Sửa")
                b.clicked.connect(lambda _c=False, k=f.fix: self._fix(k))
                h.addWidget(b)
            self.bv.addWidget(w)
        return self.findings

    def _fix(self, key):
        msg = SN.apply_fix(key, self._layer(), dpi=_dpi())
        if self.iface is not None and msg:
            _tdbar(self.iface.messageBar()).pushSuccess("Forest and Parcel Toolkit", K.esc(msg))
        self.run()


def open_qgis_snapping(iface):
    """Mở hộp Snapping Options của QGIS (Project ▸ Snapping Options…)."""
    try:
        mw = iface.mainWindow()
        for a in mw.findChildren(QAction):
            if a.objectName() in ("mActionSnappingOptions", "mSnappingOptionsAction"):
                a.trigger()
                return True
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.snap_ui:open_qgis_snapping", _td_e)
    return False


class SnapManager(QObject):
    def __init__(self, iface, hub=None):
        super().__init__()
        self.iface = iface
        self.hub = hub
        self.tip = SnapTip(iface.mapCanvas() if iface is not None else None)
        self.watched: set = set()
        self.notified: list = []
        self.menu = None

    # ---- vòng đời
    def start(self):
        self.tip.configure(S.opt("snap_tip"), S.opt("snap_glow"))
        p = QgsProject.instance()
        p.layersAdded.connect(self._added)
        self._added(list(p.mapLayers().values()))

    def stop(self):
        self.tip.stop()
        try:
            QgsProject.instance().layersAdded.disconnect(self._added)
        except (TypeError, RuntimeError):
            pass
        for lid in list(self.watched):
            lyr = QgsProject.instance().mapLayer(lid)
            if lyr is not None:
                try:
                    lyr.editingStarted.disconnect(self._edit_started)
                except (TypeError, RuntimeError):
                    pass
        self.watched.clear()

    def _added(self, layers):
        for lyr in layers:
            if isinstance(lyr, QgsVectorLayer) and lyr.isSpatial() and lyr.id() not in self.watched:
                lyr.editingStarted.connect(self._edit_started)
                self.watched.add(lyr.id())

    def _edit_started(self):
        if not S.opt("snap_check_edit"):
            return
        lyr = self.sender()
        if not isinstance(lyr, QgsVectorLayer):
            return
        lid = lyr.id()
        QTimer.singleShot(0, lambda lid=lid: self._check_id(lid))

    def _check_id(self, lid: str):
        """Lớp có thể đã bị gỡ khỏi dự án (hoặc bị xóa) trước khi hẹn giờ chạy: lấy lại theo mã, không giữ tham chiếu."""
        from qgis.core import QgsProject

        lyr = QgsProject.instance().mapLayer(lid)
        if lyr is None:
            return []
        try:
            return self.check_layer(lyr)
        except RuntimeError:          # đối tượng C++ đã bị hủy giữa chừng
            return []

    def check_layer(self, lyr):
        fs = [f for f in SN.diagnose(lyr, self.iface.mapCanvas(), dpi=_dpi()) if f.code in ("D01", "D02", "D10", "D04")]
        if not fs:
            return []
        self.notified.append(lyr.id())
        try:
            from qgis.gui import QgsMessageBarItem

            mb = _tdbar(self.iface.messageBar())
            w = QgsMessageBarItem("Forest and Parcel Toolkit — Bắt điểm", K.esc(fs[0].text))
            key = "lo_sat_lo" if ival(lyr.geometryType()) == 2 else "bat_dinh"
            b1 = _td_QPushButton(f"Đặt mẫu “{SN.PRESETS[key][0]}”")
            b1.clicked.connect(lambda _c=False, k=key, ly=lyr: (self.preset(k, ly), mb.popWidget(w)))
            b2 = _td_QPushButton("Vì sao…")
            b2.clicked.connect(lambda _c=False, ly=lyr: self.open_diagnose(ly))
            w.layout().addWidget(b1)
            w.layout().addWidget(b2)
            mb.pushWidget(w, Qgis.MessageLevel.Warning, 20)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.snap_ui:SnapManager.check_layer", _td_e)
        return fs

    # ---- việc
    def _target(self, layer=None):
        if layer is not None:
            return layer
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and lyr.isEditable():
                return lyr
        al = self.iface.activeLayer() if self.iface is not None else None
        return al if isinstance(al, QgsVectorLayer) else None

    def preset(self, key: str, layer=None):
        lyr = self._target(layer)
        r = SN.apply_preset(key, lyr, dpi=_dpi())
        S.set_opt("snap_last", key)
        if self.iface is not None:
            if not r["enabled"]:
                _tdbar(self.iface.messageBar()).pushInfo("Forest and Parcel Toolkit", "Đã tắt bắt điểm (vẽ tự do theo ảnh). Phím S để bật lại.")
            else:
                _tdbar(self.iface.messageBar()).pushSuccess(
                    "Forest and Parcel Toolkit", f"Bắt điểm “{SN.PRESETS[key][0]}”: "
                                f"lớp {K.esc(', '.join(r['layers'])) or '(chưa chọn lớp)'}; "
                                f"dung sai {r['tolerance']} điểm ảnh; " + ("đỉnh + cạnh" if r["segment"] else "chỉ đỉnh")
                    + ("; sửa topo bật" if r["topo"] else "; sửa topo tắt"))
        return r

    def only_this(self, layer=None):
        lyr = self._target(layer)
        if lyr is None:
            return None
        SN.only_layer(lyr, dpi=_dpi())
        if self.iface is not None:
            _tdbar(self.iface.messageBar()).pushSuccess("Forest and Parcel Toolkit", f"Chỉ bắt điểm vào “{K.esc(lyr.name())}”.")
        return lyr

    def tolerance(self, px: int):
        SN.set_tolerance(int(round(px * _dpi() / 96.0)))

    def toggle_tip(self, on: bool):
        S.set_opt("snap_tip", bool(on))
        self.tip.configure(bool(on), S.opt("snap_glow"))

    def toggle_glow(self, on: bool):
        S.set_opt("snap_glow", bool(on))
        self.tip.configure(S.opt("snap_tip"), bool(on))

    def glow_color(self, value: str | None = None):
        """value "auto" = màu tự động khác màu của lớp; None = hỏi màu."""
        if value is None:
            from qgis.PyQt.QtGui import QColor
            from qgis.PyQt.QtWidgets import QColorDialog

            cur = str(S.opt("snap_glow_color") or "auto")
            from .. import i18n as I18N

            c = QColorDialog.getColor(QColor("#FF00FF" if cur == "auto" else cur),
                                      self.iface.mainWindow() if self.iface is not None else None,
                                      I18N.tr("Màu tô sáng chỗ bắt điểm"))
            if not c.isValid():
                return
            value = c.name()
        S.set_opt("snap_glow_color", value)
        if self.tip.glow is not None:
            self.tip.glow.forget_colors()

    def open_diagnose(self, layer=None):
        d = DiagnoseDialog(self.iface, layer)
        if self.hub is not None:
            self.hub.dialogs.append(d)
        fit.show(d)
        return d

    def make_menu(self, parent, menu: QMenu | None = None) -> QMenu:
        """Dựng (hoặc dựng lại vào `menu` có sẵn — gọi mỗi lần menu sắp mở để dấu tích đúng trạng thái)."""
        m = menu if menu is not None else _td_QMenu("Bắt điểm", parent)
        m.clear()
        m.setToolTipsVisible(True)
        old = getattr(self, "_grp", None)
        if old is not None:
            try:
                old.deleteLater()
            except RuntimeError:
                pass
        grp = self._grp = QActionGroup(m)
        named = getattr(self.hub, "a", None) or {}     # lệnh có tên của plugin (đã nối sẵn, có lớp bảo vệ lỗi)
        for key, (name, tip) in SN.PRESETS.items():
            a = named.get(f"snap_{key}")
            if a is None:
                a = _td_QAction(name, m)
                a.triggered.connect(lambda _c=False, k=key: self.preset(k))
            a.setToolTip(tip)
            a.setCheckable(True)
            a.setChecked(S.opt("snap_last") == key)
            grp.addAction(a)
            m.addAction(a)
        m.addSeparator()
        a = named.get("snap_only")
        if a is None:
            a = _td_QAction("Chỉ bắt vào lớp đang chọn", m)
            a.triggered.connect(lambda _c=False: self.only_this())
        m.addAction(a)
        tm = m.addMenu("Dung sai bắt điểm")
        for px in (6, 12, 20):
            ta = tm.addAction(f"{px} điểm ảnh")
            ta.triggered.connect(lambda _c=False, px=px: self.tolerance(px))
        a = m.addAction("Gợi ý cạnh con trỏ (bắt vào gì, lớp nào)")
        a.setCheckable(True)
        a.setChecked(bool(S.opt("snap_tip")))
        a.toggled.connect(self.toggle_tip)
        a = m.addAction("Tô sáng chỗ bắt điểm (cạnh / đỉnh đang bắt)")
        a.setCheckable(True)
        a.setChecked(bool(S.opt("snap_glow")))
        a.setToolTip("Bắt vào cạnh: đoạn cạnh sáng lên và viền cả đối tượng hiện cùng màu — biết đang bắt theo đường "
                     "nào; bắt vào đỉnh: đỉnh nổi một vòng sáng")
        a.toggled.connect(self.toggle_glow)
        gm = m.addMenu("Màu tô sáng")
        cur = str(S.opt("snap_glow_color") or "auto")
        ga = gm.addAction("Tự động (khác màu của lớp đang bắt)")
        ga.setCheckable(True)
        ga.setChecked(cur == "auto")
        ga.triggered.connect(lambda _c=False: self.glow_color("auto"))
        ga = gm.addAction("Chọn màu…")
        ga.setCheckable(True)
        ga.setChecked(cur != "auto")
        ga.triggered.connect(lambda _c=False: self.glow_color(None))
        a = m.addAction("Tự kiểm khi bắt đầu sửa lớp")
        a.setCheckable(True)
        a.setChecked(bool(S.opt("snap_check_edit")))
        a.toggled.connect(lambda c: S.set_opt("snap_check_edit", bool(c)))
        m.addSeparator()
        a = m.addAction("Vì sao không bắt được điểm?…")
        a.triggered.connect(lambda _c=False: self.open_diagnose())
        a = m.addAction("Mở bảng bắt điểm của QGIS")
        a.triggered.connect(lambda _c=False: open_qgis_snapping(self.iface))
        self.menu = m
        return m


def icon():
    from qgis.core import QgsApplication

    return QgsApplication.getThemeIcon("/mIconSnapping.svg") or QIcon()
