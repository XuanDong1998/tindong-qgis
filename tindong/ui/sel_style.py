"""Kiểu tô đối tượng đang chọn: một nút đổi nhanh giữa TÔ MÀU (nền tô một màu nổi, độ đục chỉnh được) và TRONG SUỐT
(chỉ viền nổi, nhìn xuyên xuống ảnh nền); màu tự động khác màu của lớp và nền bản đồ quanh chỗ chọn; thanh trượt độ
đục và độ dày viền ngay trong menu của nút. Áp cho mọi lớp vector (cả lớp mở sau) bằng ký hiệu chọn riêng của từng
lớp (QGIS ≥ 3.34: Thuộc tính lớp ▸ Hiển thị ▸ Đối tượng đang chọn); “Kiểu mặc định của QGIS” trả lại như cũ.

Lớp mà người dùng đã tự đặt kiểu chọn riêng (không phải plugin đặt) thì không đụng tới."""
from __future__ import annotations

from qgis.core import QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QObject, QRectF, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from qgis.PyQt.QtWidgets import QHBoxLayout, QSlider, QWidget, QWidgetAction

from .. import settings as S
from ..compat import ival
from ..core import contrast as CT
from ..core.log import note as _log_note
from ..i18n.qtx import QAction as _td_QAction, QLabel as _td_QLabel, QMenu as _td_QMenu
from ..i18n.qtx import tbar as _tdbar

MARK = "tindong/sel_style"          # thuộc tính riêng của lớp: kiểu chọn do plugin đặt
TITLE = "Kiểu tô đối tượng đang chọn"


def _api():
    """(lớp Qgis.SelectionRenderingMode) hoặc None khi QGIS chưa có kiểu chọn riêng từng lớp."""
    try:
        from qgis.core import Qgis

        return Qgis.SelectionRenderingMode
    except AttributeError:
        return None


class SelStyle(QObject):
    def __init__(self, iface):
        super().__init__()
        self.iface = iface
        self.canvas = iface.mapCanvas() if iface is not None else None
        self.colors: dict = {}           # mã lớp → màu tự động đã chọn
        self.applied: dict = {}          # mã lớp → khóa (màu, độ đục, viền) đã đặt — tránh đặt lại vô ích
        self.watched: set = set()
        self.menu = None
        self.button_action = None
        self.listeners: list = []        # gọi lại khi kiểu đổi (thanh nhanh trên bản đồ)
        self._pending: set = set()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(350)
        self.timer.timeout.connect(self._run_pending)
        self.live = QTimer(self)
        self.live.setSingleShot(True)
        self.live.setInterval(60)
        self.live.timeout.connect(self.apply_all)
        self.on = False

    # ------------------------------------------------------------------------------------------ cài đặt
    @staticmethod
    def mode() -> str:
        return "on" if S.opt("sel_mode") == "on" else "qgis"

    @staticmethod
    def opacity() -> int:
        return max(0, min(100, int(S.opt("sel_opacity"))))

    @staticmethod
    def width() -> float:
        return max(0.2, min(3.0, float(S.opt("sel_width"))))

    def color_for(self, layer) -> QColor:
        if not S.opt("sel_auto"):
            c = QColor(str(S.opt("sel_color") or "#FF00FF"))
            return c if c.isValid() else QColor("#FF00FF")
        lid = layer.id()
        if lid not in self.colors:
            self.colors[lid] = self._auto_color(layer)
        return QColor(self.colors[lid])

    def _auto_color(self, layer, prefer: str = "") -> str:
        rect = None
        try:
            if layer.selectedFeatureCount() and self.canvas is not None:
                from qgis.core import QgsCoordinateTransform

                box = layer.boundingBoxOfSelected()
                tr = QgsCoordinateTransform(layer.crs(), self.canvas.mapSettings().destinationCrs(),
                                            QgsProject.instance())
                box = tr.transformBoundingBox(box)
                m2p = self.canvas.mapSettings().mapToPixel()
                a = m2p.transform(box.xMinimum(), box.yMaximum())
                b = m2p.transform(box.xMaximum(), box.yMinimum())
                rect = QRectF(a.x(), a.y(), b.x() - a.x(), b.y() - a.y()).normalized()
        except Exception as e:  # noqa: BLE001 — không tính được vùng chọn trên màn hình: lấy mẫu cả khung
            _log_note("ui.sel_style:_auto_color/rect", e)
            rect = None
        bg = CT.canvas_colors(self.canvas, rect) if self.canvas is not None else []
        return CT.pick(CT.layer_colors(layer), bg, prefer=prefer or self.colors.get(layer.id(), ""))

    # ------------------------------------------------------------------------------------------ vòng đời
    def start(self):
        if self.on:
            return
        p = QgsProject.instance()
        p.layersAdded.connect(self._added)
        if self.canvas is not None:
            self.canvas.extentsChanged.connect(self._extent_changed)
        self.on = True
        self._added(list(p.mapLayers().values()))

    def stop(self):
        if not self.on:
            return
        try:
            QgsProject.instance().layersAdded.disconnect(self._added)
        except (TypeError, RuntimeError):
            pass
        if self.canvas is not None:
            try:
                self.canvas.extentsChanged.disconnect(self._extent_changed)
            except (TypeError, RuntimeError):
                pass
        for lid in list(self.watched):
            lyr = QgsProject.instance().mapLayer(lid)
            if lyr is None:
                continue
            for sig, fn in ((lyr.selectionChanged, self._sel_changed), (lyr.rendererChanged, self._style_changed)):
                try:
                    sig.disconnect(fn)
                except (TypeError, RuntimeError):
                    pass
        self.watched.clear()
        if not S.app_quitting():
            self.restore_all(quiet=True)
        self.on = False

    def _added(self, layers):
        for lyr in layers:
            if not isinstance(lyr, QgsVectorLayer) or not lyr.isSpatial() or lyr.id() in self.watched:
                continue
            lid = lyr.id()
            lyr.selectionChanged.connect(self._sel_changed)
            lyr.rendererChanged.connect(self._style_changed)
            self.watched.add(lid)
            if self.mode() == "on":
                self.apply(lyr)
            elif lyr.customProperty(MARK):
                self.restore(lyr)            # dự án lưu lúc đang bật, nay đã tắt

    def _layer_of_sender(self):
        s = self.sender()
        return s if isinstance(s, QgsVectorLayer) else None

    def _sel_changed(self, *_a):
        lyr = self._layer_of_sender()
        if lyr is not None and self.mode() == "on" and S.opt("sel_auto") and lyr.selectedFeatureCount():
            self._pending.add(lyr.id())
            self.timer.start()

    def _style_changed(self):
        lyr = self._layer_of_sender()
        if lyr is not None and self.mode() == "on" and S.opt("sel_auto"):
            self._pending.add(lyr.id())
            self.timer.start()

    def _extent_changed(self):
        if self.mode() != "on" or not S.opt("sel_auto"):
            return
        for lid in self.watched:
            lyr = QgsProject.instance().mapLayer(lid)
            if isinstance(lyr, QgsVectorLayer) and lyr.selectedFeatureCount():
                self._pending.add(lid)
        if self._pending:
            self.timer.setInterval(800)
            self.timer.start()

    def _run_pending(self):
        self.timer.setInterval(350)
        ids, self._pending = self._pending, set()
        for lid in ids:
            lyr = QgsProject.instance().mapLayer(lid)
            if isinstance(lyr, QgsVectorLayer):
                try:
                    self.colors[lid] = self._auto_color(lyr, prefer=self.colors.get(lid, ""))
                    self.apply(lyr)
                except RuntimeError:
                    continue

    # ------------------------------------------------------------------------------------------ ký hiệu
    def symbol(self, layer, color: QColor):
        """Ký hiệu chọn: vùng = nền (độ đục; 0 = trong suốt) + quầng tương phản + viền màu; đường = quầng + lõi;
        điểm = vòng tròn (đặc theo độ đục) + quầng."""
        from qgis.core import (QgsFillSymbol, QgsLineSymbol, QgsMarkerSymbol, QgsSimpleFillSymbolLayer,
                               QgsSimpleLineSymbolLayer, QgsSimpleMarkerSymbolLayer)

        op = self.opacity() / 100.0
        w = self.width()
        rgb = (color.red(), color.green(), color.blue())
        halo = QColor(CT.halo_for(rgb))
        halo.setAlpha(150)
        core = QColor(color)
        core.setAlpha(255)
        gt = ival(layer.geometryType())
        if gt == 2:
            fill = QgsSimpleFillSymbolLayer()
            fc = QColor(color)
            fc.setAlphaF(op)
            fill.setColor(fc)
            if op <= 0:
                fill.setBrushStyle(Qt.BrushStyle.NoBrush)
            fill.setStrokeStyle(Qt.PenStyle.NoPen)
            hl = QgsSimpleLineSymbolLayer(halo, w + 0.6)
            ln = QgsSimpleLineSymbolLayer(core, w)
            return QgsFillSymbol([fill, hl, ln])
        if gt == 1:
            glow = QColor(color)
            glow.setAlphaF(max(0.15, op))
            return QgsLineSymbol([QgsSimpleLineSymbolLayer(halo, w * 2 + 1.2),
                                  QgsSimpleLineSymbolLayer(glow, w * 2 + 0.6),
                                  QgsSimpleLineSymbolLayer(core, max(0.3, w * 0.8))])
        if gt == 0:
            ring = QgsSimpleMarkerSymbolLayer()
            ring.setSize(3.4 + w * 2)
            fc = QColor(color)
            fc.setAlphaF(op)
            ring.setColor(fc)
            ring.setStrokeColor(core)
            ring.setStrokeWidth(w)
            outer = QgsSimpleMarkerSymbolLayer()
            outer.setSize(3.4 + w * 2 + 1.0)
            outer.setColor(QColor(0, 0, 0, 0))
            outer.setStrokeColor(halo)
            outer.setStrokeWidth(0.5)
            return QgsMarkerSymbol([outer, ring])
        return None

    def apply(self, layer) -> bool:
        """Đặt kiểu chọn của plugin cho một lớp. False: QGIS chưa hỗ trợ / lớp đã có kiểu chọn riêng của người dùng."""
        mode_enum = _api()
        if mode_enum is None or not isinstance(layer, QgsVectorLayer):
            return False
        try:
            props = layer.selectionProperties()
            if props is None:
                return False
            if ival(props.selectionRenderingMode()) != ival(mode_enum.Default) and not layer.customProperty(MARK):
                return False                               # người dùng tự đặt kiểu chọn riêng cho lớp này
            col = self.color_for(layer)
            key = (col.name(), self.opacity(), round(self.width(), 2))
            if self.applied.get(layer.id()) == key and layer.customProperty(MARK):
                return True
            sym = self.symbol(layer, col)
            if sym is None:
                return False
            props.setSelectionSymbol(sym)
            props.setSelectionRenderingMode(mode_enum.CustomSymbol)
            layer.setCustomProperty(MARK, "1")
            self.applied[layer.id()] = key
            if layer.selectedFeatureCount():
                layer.triggerRepaint()
            return True
        except Exception as e:  # noqa: BLE001 — một lớp lỗi không chặn các lớp khác
            _log_note("ui.sel_style:apply", e)
            return False

    def restore(self, layer) -> None:
        mode_enum = _api()
        if mode_enum is None or not isinstance(layer, QgsVectorLayer) or not layer.customProperty(MARK):
            return
        try:
            layer.selectionProperties().setSelectionRenderingMode(mode_enum.Default)
            layer.removeCustomProperty(MARK)
            self.applied.pop(layer.id(), None)
            if layer.selectedFeatureCount():
                layer.triggerRepaint()
        except Exception as e:  # noqa: BLE001
            _log_note("ui.sel_style:restore", e)

    def apply_all(self) -> int:
        n = 0
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and lyr.isSpatial() and self.apply(lyr):
                n += 1
        self._refresh_ui()
        return n

    def restore_all(self, quiet: bool = False) -> None:
        for lyr in QgsProject.instance().mapLayers().values():
            self.restore(lyr)
        if not quiet:
            self._refresh_ui()

    # ------------------------------------------------------------------------------------------ lệnh
    def set_mode(self, mode: str, opacity: int | None = None) -> None:
        if _api() is None:
            self._say("QGIS này chưa có kiểu tô riêng cho đối tượng đang chọn (cần QGIS 3.34 trở lên).")
            return
        if mode == "qgis":
            S.set_opt("sel_mode", "qgis")
            self.restore_all()
            self._say("Đối tượng đang chọn: kiểu mặc định của QGIS (màu chọn của dự án).")
            return
        if opacity is not None:
            S.set_opt("sel_opacity", int(opacity))
            if opacity > 0:
                S.set_opt("sel_last_opacity", int(opacity))
        S.set_opt("sel_mode", "on")
        n = self.apply_all()
        op = self.opacity()
        self._say(("Đối tượng đang chọn: trong suốt, chỉ viền nổi" if op == 0 else
                   f"Đối tượng đang chọn: tô màu, độ đục {op} %") + f" — {n} lớp.")

    def toggle(self) -> None:
        """Nút: trong suốt ↔ tô màu (lần đầu, từ kiểu QGIS: sang trong suốt)."""
        if self.mode() != "on":
            self.set_mode("on", 0)
        elif self.opacity() == 0:
            self.set_mode("on", int(S.opt("sel_last_opacity")) or 35)
        else:
            self.set_mode("on", 0)

    def set_opacity_live(self, v: int) -> None:
        S.set_opt("sel_opacity", int(v))
        if v > 0:
            S.set_opt("sel_last_opacity", int(v))
        if self.mode() != "on":
            S.set_opt("sel_mode", "on")
        self.live.start()

    def set_width_live(self, v: float) -> None:
        S.set_opt("sel_width", float(v))
        if self.mode() == "on":
            self.live.start()

    def set_auto(self, on: bool) -> None:
        S.set_opt("sel_auto", bool(on))
        self.colors.clear()
        if self.mode() == "on":
            self.apply_all()

    def recolor(self) -> None:
        """Tìm lại màu tương phản ngay (sau khi đổi ảnh nền, đổi vùng làm việc)."""
        self.colors.clear()
        S.set_opt("sel_auto", True)
        if self.mode() != "on":
            S.set_opt("sel_mode", "on")
        self.apply_all()

    def pick_color(self) -> None:
        from qgis.PyQt.QtWidgets import QColorDialog

        cur = QColor(str(S.opt("sel_color") or "#FF00FF"))
        mw = self.iface.mainWindow() if self.iface is not None else None
        from .. import i18n as I18N

        c = QColorDialog.getColor(cur, mw, I18N.tr("Màu tô đối tượng đang chọn"))
        if not c.isValid():
            return
        S.set_opt("sel_color", c.name())
        S.set_opt("sel_auto", False)
        if self.mode() != "on":
            S.set_opt("sel_mode", "on")
        self.apply_all()

    def _say(self, text: str) -> None:
        try:
            if self.iface is not None:
                _tdbar(self.iface.messageBar()).pushInfo("Forest and Parcel Toolkit", text)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.sel_style:_say", e)

    # ------------------------------------------------------------------------------------------ giao diện
    def icon(self) -> QIcon:
        """Hình của nút theo kiểu đang dùng: vùng có viền màu, nền theo độ đục (ô kẻ = trong suốt)."""
        pm = QPixmap(32, 32)
        pm.fill(QColor(0, 0, 0, 0))
        p = QPainter(pm)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            for i in range(4):
                for j in range(4):
                    p.fillRect(4 + i * 6, 4 + j * 6, 6, 6, QColor("#d9d9d9") if (i + j) % 2 else QColor("#ffffff"))
            if self.mode() == "on":
                col = QColor(str(S.opt("sel_color") or "#FF00FF")) if not S.opt("sel_auto") else \
                    QColor(next(iter(self.colors.values()), "#FF00FF"))
                fill = QColor(col)
                fill.setAlphaF(self.opacity() / 100.0)
            else:
                col = QColor("#FFD400")
                fill = QColor(col)
                fill.setAlpha(150)
            p.setBrush(fill)
            p.setPen(QPen(QColor("#202020"), 4))
            p.drawRoundedRect(5, 5, 22, 22, 3, 3)
            p.setPen(QPen(col, 2.4))
            p.drawRoundedRect(5, 5, 22, 22, 3, 3)
        finally:
            p.end()
        return QIcon(pm)

    def make_action(self, parent):
        a = _td_QAction(self.icon(), "Kiểu tô đối tượng đang chọn: bấm để đổi trong suốt ↔ tô màu", parent)
        a.setToolTip("Đối tượng đang chọn — bấm: đổi nhanh TRONG SUỐT (chỉ viền nổi) ↔ TÔ MÀU; mũi tên: độ đục, độ "
                     "dày viền, màu tự động tương phản, kiểu mặc định của QGIS")
        a.triggered.connect(lambda _c=False: self.toggle())
        self.button_action = a
        return a

    def _row(self, text: str, lo: int, hi: int, val: int, fmt, on_change, tip: str):
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(10, 3, 10, 3)
        lab = _td_QLabel(text)
        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setRange(lo, hi)
        sl.setValue(val)
        sl.setMinimumWidth(140)
        sl.setToolTip(tip)
        out = _td_QLabel(fmt(val))
        I18N_keep(out)
        out.setMinimumWidth(52)
        sl.valueChanged.connect(lambda v: (out.setText(fmt(v)), on_change(v)))
        lay.addWidget(lab)
        lay.addWidget(sl, 1)
        lay.addWidget(out)
        wa = QWidgetAction(self.menu)
        wa.setDefaultWidget(w)
        return wa, sl

    def make_menu(self, parent=None, menu=None):
        m = menu if menu is not None else _td_QMenu(TITLE, parent)
        m.clear()
        self.menu = m
        m.setToolTipsVisible(True)
        mode, op = self.mode(), self.opacity()
        items = (("fill", "Tô màu đối tượng đang chọn", mode == "on" and op > 0,
                  lambda: self.set_mode("on", int(S.opt("sel_last_opacity")) or 35)),
                 ("clear", "Trong suốt — chỉ viền nổi (nhìn xuyên xuống ảnh nền)", mode == "on" and op == 0,
                  lambda: self.set_mode("on", 0)),
                 ("qgis", "Kiểu mặc định của QGIS (màu chọn của dự án)", mode != "on", lambda: self.set_mode("qgis")))
        from qgis.PyQt.QtWidgets import QActionGroup

        grp = QActionGroup(m)
        for _k, text, checked, fn in items:
            a = _td_QAction(text, m)
            a.setCheckable(True)
            a.setChecked(checked)
            a.triggered.connect(lambda _c=False, f=fn: f())
            grp.addAction(a)
            m.addAction(a)
        m.addSeparator()
        wa, _sl = self._row("Độ đục", 0, 100, op, lambda v: f"{v} %", self.set_opacity_live,
                            "0 % = trong suốt (chỉ viền); kéo lên để tô màu đậm dần")
        m.addAction(wa)
        wb, _sl2 = self._row("Viền", 2, 30, int(round(self.width() * 10)), lambda v: _mm(v / 10.0),
                             lambda v: self.set_width_live(v / 10.0), "Độ dày viền của đối tượng đang chọn")
        m.addAction(wb)
        m.addSeparator()
        a = _td_QAction("Màu tự động (khác màu của lớp và nền bản đồ)", m)
        a.setCheckable(True)
        a.setChecked(bool(S.opt("sel_auto")))
        a.toggled.connect(self.set_auto)
        m.addAction(a)
        a = _td_QAction("Tìm lại màu tương phản ngay", m)
        a.setToolTip("Sau khi đổi ảnh nền hoặc tới vùng khác: chọn lại màu khác hẳn màu của lớp và nền quanh chỗ chọn")
        a.triggered.connect(lambda _c=False: self.recolor())
        m.addAction(a)
        a = _td_QAction("Chọn màu…", m)
        a.triggered.connect(lambda _c=False: self.pick_color())
        m.addAction(a)
        if _api() is None:
            for act in m.actions():
                act.setEnabled(False)
        return m

    def _refresh_ui(self):
        if self.button_action is not None:
            try:
                self.button_action.setIcon(self.icon())
            except RuntimeError:
                self.button_action = None
        for fn in list(self.listeners):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                _log_note("ui.sel_style:listener", e)


def _mm(v: float) -> str:
    from .. import i18n as I18N

    return f"{I18N.num(v, 1)} mm"


def I18N_keep(w) -> None:  # noqa: N802 — nhãn số (“35 %”, “0,8 mm”) không cần dịch
    try:
        from .. import i18n as I18N

        I18N.keep(w)
    except Exception as e:  # noqa: BLE001
        _log_note("ui.sel_style:keep", e)
