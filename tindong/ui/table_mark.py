"""Tô trên bản đồ các lô còn lại sau khi lọc trong bảng thuộc tính.

Mỗi bảng thuộc tính có nút “Tô lô lọc” trên thanh công cụ (cạnh “Tự zoom”). Khi bảng đang lọc — Lọc kiểu Excel, ô lọc
trường, biểu thức lọc của QGIS — các lô còn lại trong bảng được vẽ nổi bật trên bản đồ (viền đậm màu riêng, tô nhạt
hoặc gạch chéo, viền trắng bao ngoài cho dễ thấy trên ảnh vệ tinh). Bấm ▾ để đổi màu, kiểu, độ dày, làm mờ các lô
không thuộc bộ lọc, tự phóng tới các lô khi đổi bộ lọc.

Phần tô là lớp phủ tạm của khung bản đồ (rubber band), KHÔNG phải lớp bản đồ: không thêm lớp vào bảng Lớp, không đổi kiểu
hiển thị, vùng chọn, bộ lọc hay dữ liệu của lớp gốc, không lưu vào project. Bỏ lọc, tắt nút hay đóng bảng là hết tô.
Lớp phủ chỉ hiện trên màn hình (không vào bản in, không vào ảnh xuất từ bản đồ).
"""
from __future__ import annotations

from functools import partial

from qgis.core import Qgis, QgsApplication, QgsFeatureRequest
from qgis.gui import QgsAttributeTableFilterModel, QgsRubberBand
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QObject, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor, QIcon, QPixmap
from qgis.PyQt.QtWidgets import QActionGroup, QApplication, QColorDialog, QToolButton

from .. import settings as S
from ..geom import LINE_GEOMETRY, POLYGON_GEOMETRY
from .attr_unicode import _guard, dialog_message_bar, is_table_dialog, log, table_dialogs, table_parts
from .col_filter import SHOW_FILTERED
from .table_excel import ExcelButton
from ..core.log import note as _log_note
from ..i18n.qtx import QAction as _td_QAction, QMenu as _td_QMenu, QToolButton as _td_QToolButton

MARK = "tindong_mark"
BTN_NAME = "tdpub_mark_toolbutton"
BUTTON_TEXT = "Tô lô lọc"
SCAN_MS = 1500
DEBOUNCE_MS = 200
MAX_FEATURES = 10000  # tô tối đa ngần này lô (lọc ra nhiều hơn thì chỉ tô phần đầu, báo trên nút)
FLASH_MAX = 50
FILL_ALPHA = 70  # tô nhạt ≈ 27%
HATCH_ALPHA = 220
DIM_ALPHA = 150  # làm mờ lô ngoài bộ lọc: phủ trắng ≈ 60%
Z_DIM, Z_MARK = 5, 6

STYLE_TEXT = {"outline": "Viền đậm", "fill": "Viền đậm + tô nhạt", "hatch": "Gạch chéo"}

try:  # QGIS ≥ 3.30
    POINT_GEOMETRY = Qgis.GeometryType.Point
except AttributeError:  # QGIS 3.28
    from qgis.core import QgsWkbTypes

    POINT_GEOMETRY = QgsWkbTypes.GeometryType.PointGeometry


def _dead(o) -> bool:
    try:
        return o is None or sip.isdeleted(o)
    except RuntimeError:
        return True


def _same(a, b) -> bool:
    try:
        return a is not None and b is not None and sip.unwrapinstance(a) == sip.unwrapinstance(b)
    except (TypeError, RuntimeError):
        return False


def _num(n: int) -> str:
    return f"{int(n):,}".replace(",", ".")


def swatch(color: str, size: int = 14) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(QColor(color))
    return QIcon(pm)


def filter_model(dv):
    try:
        fm = dv.tableView().model()
    except (RuntimeError, AttributeError):
        return None
    if fm is None:
        return None
    if isinstance(fm, QgsAttributeTableFilterModel):
        return fm
    try:
        return sip.cast(fm, QgsAttributeTableFilterModel)
    except (TypeError, RuntimeError):
        return None


def px(canvas, mm: float) -> int:
    try:
        dpi = float(canvas.logicalDpiX()) or 96.0
    except (RuntimeError, AttributeError):
        dpi = 96.0
    return max(1, int(round(mm * dpi / 25.4)))


def style_band(rb, canvas, o: dict, gtype) -> None:
    """Màu, kiểu, độ dày của lớp phủ đánh dấu theo tùy chọn."""
    c = QColor(o["color"])
    w = px(canvas, o["width"])
    rb.setStrokeColor(c)
    rb.setWidth(w)
    if gtype == POINT_GEOMETRY:
        icon = getattr(QgsRubberBand, "ICON_CIRCLE", None)
        if icon is None:
            icon = QgsRubberBand.IconType.ICON_CIRCLE
        rb.setIcon(icon)
        rb.setIconSize(max(8, w * 4))
    fill = QColor(c)
    if o["style"] == "outline" or gtype != POLYGON_GEOMETRY:
        fill.setAlpha(0)
    elif o["style"] == "hatch":
        fill.setAlpha(HATCH_ALPHA)
        rb.setBrushStyle(Qt.BrushStyle.BDiagPattern)
    else:
        fill.setAlpha(FILL_ALPHA)
    rb.setFillColor(fill)
    if o["halo"]:
        rb.setSecondaryStrokeColor(QColor(255, 255, 255, 235))
    rb.setZValue(Z_MARK)


class TableMark(QObject):
    """Tô lô lọc cho MỘT bảng thuộc tính: nút trên thanh công cụ + lớp phủ trên khung bản đồ."""

    def __init__(self, mgr, dlg, dv, toolbar):
        super().__init__(dlg)
        self.mgr, self.dlg, self.dv, self.toolbar = mgr, dlg, dv, toolbar
        self.layer = dv.masterModel().layer()
        self._removed = False
        self.rb = None
        self.rb_dim = None
        self.ids: list = []  # các lô đang tô
        self.truncated = False
        self._sig = None  # (chế độ lọc, số lô lọc) của lần tô gần nhất — để quét định kỳ bắt thay đổi bị lỡ
        self._zoom_next = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(DEBOUNCE_MS)
        self._timer.timeout.connect(self.refresh)
        self._build()
        self._wire()
        dlg.setProperty(MARK, True)
        QTimer.singleShot(0, self.schedule)  # bảng mở sẵn đã lọc

    # ---------- nút và menu ----------
    def _build(self):
        b = _td_QToolButton(self.toolbar)
        b.setObjectName(BTN_NAME)
        b.setCheckable(True)
        b.setText(BUTTON_TEXT)
        b.setIcon(QgsApplication.getThemeIcon("/mActionHighlightFeature.svg"))
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        m = _td_QMenu(b)
        m.setToolTipsVisible(True)
        head = _td_QAction("Lô còn lại sau khi lọc được tô trên bản đồ:", m)
        head.setEnabled(False)
        m.addAction(head)

        self.m_color = m.addMenu("Màu")
        self.g_color = QActionGroup(self.m_color)
        self.a_color = {}
        for hexc, name in S.MARK_COLORS:
            a = _td_QAction(swatch(hexc), name, self.m_color)
            a.setCheckable(True)
            a.setData(hexc)
            self.g_color.addAction(a)
            self.m_color.addAction(a)
            self.a_color[hexc] = a
        self.m_color.addSeparator()
        self.a_color_other = self.m_color.addAction("Màu khác…")
        self.g_color.triggered.connect(lambda a: self._set(color=a.data()))
        self.a_color_other.triggered.connect(self._pick_color)

        self.m_style = m.addMenu("Kiểu tô")
        self.g_style = QActionGroup(self.m_style)
        self.a_style = {}
        for k in S.MARK_STYLES:
            a = _td_QAction(STYLE_TEXT[k], self.m_style)
            a.setCheckable(True)
            a.setData(k)
            self.g_style.addAction(a)
            self.m_style.addAction(a)
            self.a_style[k] = a
        self.g_style.triggered.connect(lambda a: self._set(style=a.data()))

        self.m_width = m.addMenu("Độ dày viền")
        self.g_width = QActionGroup(self.m_width)
        self.a_width = {}
        for mm, name in S.MARK_WIDTHS:
            a = _td_QAction(f"{name} ({mm:g} mm)", self.m_width)
            a.setCheckable(True)
            a.setData(float(mm))
            self.g_width.addAction(a)
            self.m_width.addAction(a)
            self.a_width[float(mm)] = a
        self.g_width.triggered.connect(lambda a: self._set(width=a.data()))

        self.a_halo = _td_QAction("Viền trắng bao ngoài (dễ thấy trên ảnh vệ tinh)", m)
        self.a_halo.setCheckable(True)
        self.a_halo.toggled.connect(lambda on: self._set(halo=bool(on)))
        m.addAction(self.a_halo)
        self.a_dim = _td_QAction("Làm mờ các lô không thuộc bộ lọc", m)
        self.a_dim.setCheckable(True)
        self.a_dim.setToolTip("Phủ trắng mờ lên các lô còn lại của lớp để lô đang lọc nổi lên (chỉ trên màn hình)")
        self.a_dim.toggled.connect(lambda on: self._set(dim=bool(on)))
        m.addAction(self.a_dim)
        self.a_zoom = _td_QAction("Tự phóng tới các lô mỗi khi đổi bộ lọc", m)
        self.a_zoom.setCheckable(True)
        self.a_zoom.toggled.connect(lambda on: self._set(zoom=bool(on), apply=False))
        m.addAction(self.a_zoom)
        m.addSeparator()
        self.a_go = m.addAction(QgsApplication.getThemeIcon("/mActionZoomToSelected.svg"), "Phóng tới các lô đang lọc")
        self.a_go.triggered.connect(self.zoom_now)
        self.a_flash = m.addAction("Nháy các lô đang lọc")
        self.a_flash.triggered.connect(self.flash_now)
        m.addSeparator()
        note = _td_QAction("Lớp phủ tạm trên bản đồ: không thêm lớp, không đổi lớp gốc", m)
        note.setEnabled(False)
        m.addAction(note)
        m.aboutToShow.connect(self.sync)
        b.setMenu(m)
        b.toggled.connect(lambda on: self._set(on=bool(on)))
        self.btn, self.menu = b, m
        self.sep = self.toolbar.addSeparator()
        self.act = self.toolbar.addWidget(b)
        # “Xuất lô đang lọc” – mở Xuất Atlas với phạm vi là các lô còn lại sau khi lọc
        self.btn_exp = None
        self.act_exp = None
        if getattr(self.mgr, "export_cb", None) is not None:
            e = _td_QToolButton(self.toolbar)
            e.setObjectName(BTN_NAME + "_xuat")
            e.setText("Xuất lô đang lọc")
            e.setIcon(QgsApplication.getThemeIcon("/mActionSaveAsPDF.svg"))
            e.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            e.setToolTip("Xuất Atlas / PDF các lô còn lại sau khi lọc (bảng không lọc: các lô đang chọn) – chạy nền, "
                         "không treo QGIS")
            e.clicked.connect(self._export)
            self.btn_exp = e
            self.act_exp = self.toolbar.addWidget(e)
        # “Xuất Excel” – toàn bộ / như bảng đang hiện / đang chọn / Tùy chọn…
        self.excel = None
        if getattr(self.mgr, "excel_on", True):
            try:
                self.excel = ExcelButton(self, self.toolbar, self.layer, self.dv, self.dlg,
                                         unicode_mgr=getattr(self.mgr, "unicode_mgr", None),
                                         bar_fn=lambda: dialog_message_bar(self.dlg))
            except Exception as ex:  # noqa: BLE001
                log(f"xuất Excel: không gắn được nút: {ex}", Qgis.MessageLevel.Warning)
        self.sync()

    def _export(self, *_a):
        cb = getattr(self.mgr, "export_cb", None)
        if cb is None or self._removed:
            return
        try:
            cb(self.layer, self.filtered_ids())
        except RuntimeError:
            pass

    def sync(self):
        """Đưa nút và menu về đúng cài đặt hiện tại (dùng chung mọi bảng)."""
        if self._removed or _dead(self.btn):
            return
        o = self.mgr.opts
        groups = (self.btn, self.g_color, self.g_style, self.g_width, self.a_halo, self.a_dim, self.a_zoom)
        for w in groups:
            w.blockSignals(True)
        try:
            self.btn.setChecked(o["on"])
            for k, a in self.a_color.items():
                a.setChecked(k.lower() == o["color"].lower())
            self.m_color.setIcon(swatch(o["color"]))
            self.a_style[o["style"]].setChecked(True)
            self.m_style.setTitle(f"Kiểu tô: {STYLE_TEXT[o['style']].lower()}")
            a = self.a_width.get(float(o["width"]))
            for x in self.a_width.values():
                x.setChecked(x is a)
            self.m_width.setTitle(f"Độ dày viền: {o['width']:g} mm")
            name = next((n for h, n in S.MARK_COLORS if h.lower() == o["color"].lower()), o["color"])
            self.m_color.setTitle(f"Màu: {name}")
            self.a_halo.setChecked(o["halo"])
            self.a_dim.setChecked(o["dim"])
            self.a_zoom.setChecked(o["zoom"])
        finally:
            for w in groups:
                w.blockSignals(False)
        has = bool(self.ids)
        self.a_go.setEnabled(has)
        self.a_flash.setEnabled(has)
        self._label()

    def _label(self):
        if self._removed or _dead(self.btn):
            return
        o, n = self.mgr.opts, len(self.ids)
        self.btn.setText(BUTTON_TEXT + (f" · {_num(n)}" if (o["on"] and n) else ""))
        tip = ("BẬT" if o["on"] else "TẮT") + " tô trên bản đồ các lô còn lại khi bảng đang lọc."
        if o["on"] and n:
            tip += f"\nĐang tô {_num(min(n, MAX_FEATURES))} lô"
            if self.truncated:
                tip += f" (lọc ra {_num(n)} lô, chỉ tô {_num(MAX_FEATURES)} lô đầu cho nhẹ máy)"
            tip += "."
        tip += ("\nLớp phủ tạm trên khung bản đồ: không thêm lớp, không đổi kiểu hiển thị, vùng chọn hay dữ liệu của "
                "lớp gốc; bỏ lọc hoặc đóng bảng là hết.\nBấm ▾ để đổi màu, kiểu tô, độ dày, làm mờ lô ngoài bộ lọc.")
        self.btn.setToolTip(tip)

    def _set(self, apply: bool = True, **kw):
        S.save_mark_options(**kw)
        self.mgr.options_changed(self, apply=apply)

    def _pick_color(self):
        from .. import i18n as I18N

        c = QColorDialog.getColor(QColor(self.mgr.opts["color"]), self.dlg, I18N.tr("Màu tô lô đang lọc"))
        if c.isValid():
            self._set(color=c.name())
        else:
            self.sync()

    # ---------- theo dõi bộ lọc của bảng ----------
    def _wire(self):
        """Nối tín hiệu bảng / bộ lọc / lớp."""
        self._pairs = []
        self._gone = set()
        self._dtrack = []       # (đối tượng, khóa, hàm) nối vào destroyed — ngắt khi gỡ (không để hàm Python treo)
        watched = set()

        def link(obj, name, slot):
            try:
                getattr(obj, name).connect(slot)
            except (TypeError, RuntimeError, AttributeError):
                return
            self._pairs.append((obj, name, slot))
            k = id(obj)
            if k not in watched:
                watched.add(k)
                ds = partial(self._obj_gone, k)
                try:
                    obj.destroyed.connect(ds)
                    self._dtrack.append((obj, k, ds))
                except (TypeError, RuntimeError, AttributeError):
                    pass

        link(self.dv, "filterChanged", self._filter_changed)
        fm = filter_model(self.dv)
        if fm is not None:
            if hasattr(fm, "featuresFiltered"):
                link(fm, "featuresFiltered", self._filter_changed)
            for name in ("modelReset", "rowsInserted", "rowsRemoved", "layoutChanged"):
                link(fm, name, self.schedule)
        for name in ("geometryChanged", "featureAdded", "featuresDeleted"):
            link(self.layer, name, self.schedule)

    def _obj_gone(self, key, *_a):
        self._gone.add(key)

    def _unwire(self, safe_only: bool = False):
        """Ngắt mọi tín hiệu đã nối. Đối tượng đã hủy (biết qua destroyed) thì bỏ qua. QGIS đang đóng hoặc bảng vừa đóng
        (safe_only): chỉ ngắt đối tượng có theo dõi destroyed mà chưa hủy — chắc chắn còn sống. Hàm Python nối vào
        destroyed cũng được ngắt, không để đối tượng bị hủy muộn (VD sau khi Python dừng) gọi vào Python."""
        gone = getattr(self, "_gone", set())
        dtrack, self._dtrack = getattr(self, "_dtrack", []), []
        tracked = {k for _o, k, _s in dtrack}
        strict = safe_only or S.QUITTING
        for obj, name, slot in getattr(self, "_pairs", []):
            k = id(obj)
            if k in gone or (strict and k not in tracked) or _dead(obj):
                continue
            try:
                getattr(obj, name).disconnect(slot)
            except (TypeError, RuntimeError, AttributeError):
                pass
        self._pairs = []
        for obj, k, ds in dtrack:
            if k in gone or _dead(obj):
                continue
            try:
                obj.destroyed.disconnect(ds)
            except (TypeError, RuntimeError, AttributeError):
                pass

    def _filter_changed(self, *_a):
        self._zoom_next = True
        self.schedule()

    def schedule(self, *_a):
        if not self._removed:
            self._timer.start()

    def signature(self):
        try:
            mode = self.dv.filterMode()
            fm = filter_model(self.dv)
            n = len(fm.filteredFeatures()) if (fm is not None and mode == SHOW_FILTERED) else -1
            return (int(mode) if not hasattr(mode, "value") else int(mode.value), n)
        except (RuntimeError, AttributeError, TypeError):
            return None

    def filtered_ids(self):
        """Các lô còn lại khi bảng đang lọc theo biểu thức / Lọc kiểu Excel; None khi bảng không lọc (hoặc lọc mà vẫn
        còn đủ mọi lô — không có gì để phân biệt). Bảng ở chế độ “dòng đang chọn / trong khung bản đồ”: không tô."""
        try:
            if self.dv.filterMode() != SHOW_FILTERED:
                return None
            fm = filter_model(self.dv)
            if fm is None:
                return None
            ids = list(fm.filteredFeatures())
            total = self.layer.featureCount()
        except RuntimeError:
            return None
        if total >= 0 and len(ids) >= total:
            return None
        return ids

    # ---------- vẽ ----------
    def _clear(self):
        """Gỡ lớp phủ khỏi khung bản đồ."""
        for name in ("rb", "rb_dim"):
            rb = getattr(self, name)
            setattr(self, name, None)
            if rb is None or _dead(rb):
                continue
            try:
                sc = rb.scene()
                if sc is not None:
                    sc.removeItem(rb)
            except RuntimeError:
                pass

    @_guard
    def refresh(self, *_a):
        """Vẽ lại lớp phủ theo bộ lọc hiện tại của bảng và tùy chọn."""
        if self.dead():
            self._clear()
            return
        o = self.mgr.opts
        zoom, self._zoom_next = self._zoom_next, False
        self._sig = self.signature()
        ids = self.filtered_ids() if o["on"] else None
        self._clear()
        self.ids = ids or []
        self.truncated = bool(ids) and len(ids) > MAX_FEATURES
        canvas = self.mgr.canvas()
        if not ids or canvas is None:
            self.sync()
            return
        gtype = self.layer.geometryType()
        if gtype not in (POLYGON_GEOMETRY, LINE_GEOMETRY, POINT_GEOMETRY):
            self.sync()
            return
        shown = ids[:MAX_FEATURES]
        if o["dim"] and gtype == POLYGON_GEOMETRY:
            keep = set(shown)
            rb = QgsRubberBand(canvas, POLYGON_GEOMETRY)
            rb.setStrokeColor(QColor(0, 0, 0, 0))
            rb.setWidth(0)
            rb.setFillColor(QColor(255, 255, 255, DIM_ALPHA))
            rb.setZValue(Z_DIM)
            n = 0
            for f in self.layer.getFeatures(QgsFeatureRequest().setNoAttributes()):
                if f.id() in keep:
                    continue
                g = f.geometry()
                if g is not None and not g.isEmpty():
                    rb.addGeometry(g, self.layer, False)
                    n += 1
                    if n >= MAX_FEATURES:
                        break
            rb.updatePosition()
            rb.update()
            self.rb_dim = rb
        rb = QgsRubberBand(canvas, gtype)
        style_band(rb, canvas, o, gtype)
        for f in self.layer.getFeatures(QgsFeatureRequest().setFilterFids(shown).setNoAttributes()):
            g = f.geometry()
            if g is not None and not g.isEmpty():
                rb.addGeometry(g, self.layer, False)
        rb.updatePosition()
        rb.update()
        self.rb = rb
        self.sync()
        if zoom and o["zoom"]:
            self.zoom_now()

    @_guard
    def zoom_now(self, *_a):
        canvas = self.mgr.canvas()
        if canvas is None or not self.ids or self.dead():
            return
        try:
            canvas.zoomToFeatureIds(self.layer, self.ids[:MAX_FEATURES])
            canvas.refresh()
        except Exception as e:  # noqa: BLE001
            log(f"tô lô lọc: không phóng được: {e}")

    @_guard
    def flash_now(self, *_a):
        canvas = self.mgr.canvas()
        if canvas is None or not self.ids or self.dead():
            return
        try:
            canvas.flashFeatureIds(self.layer, self.ids[:FLASH_MAX])
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.table_mark:TableMark.flash_now", _td_e)

    # ---------- gỡ ----------
    def dead(self) -> bool:
        return self._removed or _dead(self.dlg) or _dead(self.layer) or _dead(self.dv)

    def remove(self):
        if self._removed:
            return
        self._removed = True
        self._timer.stop()
        self._unwire()
        self._clear()
        for a in (getattr(self, "act", None), getattr(self, "sep", None), getattr(self, "act_exp", None)):
            try:
                if a is not None and not _dead(self.toolbar):
                    self.toolbar.removeAction(a)
            except RuntimeError:
                pass
        if getattr(self, "excel", None) is not None:
            self.excel.remove(None if _dead(self.toolbar) else self.toolbar)
        try:
            if not _dead(self.btn):
                self.btn.deleteLater()
            if getattr(self, "btn_exp", None) is not None and not _dead(self.btn_exp):
                self.btn_exp.deleteLater()
            if not _dead(self.dlg):
                self.dlg.setProperty(MARK, False)
        except RuntimeError:
            pass

    def on_dialog_destroyed(self, *_a):
        """Bảng đóng: bỏ lớp phủ (khung bản đồ còn sống), quên bảng. 2.1.2: ngắt tín hiệu vào lớp (còn sống sau khi bảng
        đóng) — trước đây mỗi lần mở / đóng bảng để lại một hàm treo trên lớp."""
        self._removed = True
        self._timer.stop()
        self._clear()
        self._unwire(safe_only=True)
        self.mgr.forget(self)


class ExcelOnly(QObject):
    """Bảng thuộc tính của lớp KHÔNG có hình học (bảng Excel, CSV…): chỉ gắn nút “Xuất Excel”."""

    def __init__(self, mgr, dlg, dv, toolbar):
        super().__init__(dlg)
        self.mgr, self.dlg, self.dv, self.toolbar = mgr, dlg, dv, toolbar
        self.layer = dv.masterModel().layer()
        self._removed = False
        self.sep = toolbar.addSeparator()
        self.excel = ExcelButton(self, toolbar, self.layer, dv, dlg, unicode_mgr=getattr(mgr, "unicode_mgr", None),
                                 bar_fn=lambda: dialog_message_bar(dlg))
        dlg.setProperty(MARK, True)

    def dead(self) -> bool:
        return self._removed or _dead(self.dlg) or _dead(self.layer) or _dead(self.dv)

    def remove(self):
        if self._removed:
            return
        self._removed = True
        tb = None if _dead(self.toolbar) else self.toolbar
        try:
            if tb is not None and self.sep is not None:
                tb.removeAction(self.sep)
        except RuntimeError:
            pass
        self.excel.remove(tb)
        try:
            if not _dead(self.dlg):
                self.dlg.setProperty(MARK, False)
        except RuntimeError:
            pass

    def on_dialog_destroyed(self, *_a):
        self._removed = True
        self.mgr.forget_extra(self)


class TableMarkManager(QObject):
    """Theo dõi các bảng thuộc tính đang mở và gắn nút “Tô lô lọc” (một lần mỗi bảng)."""

    changed = pyqtSignal()

    def __init__(self, iface=None, canvas=None):
        super().__init__()
        self.iface = iface
        self._canvas = canvas
        self.opts = S.mark_options()
        self.tables: list[TableMark] = []
        self.running = False
        self.export_cb = None  # hàm (lớp, [fid] | None) mở Xuất Atlas – plugin gán trước khi start()
        self.unicode_mgr = None  # quản lý “TCVN3 → Unicode” (xuất Excel đổi chữ theo bảng) – plugin gán
        self.excel_on = True  # nút “Xuất Excel”
        self.extra: list = []  # bảng của lớp không hình học (chỉ có nút Xuất Excel)
        self._timer = QTimer(self)
        self._timer.setInterval(SCAN_MS)
        self._timer.timeout.connect(self.scan)
        self._crs_canvas = None

    def canvas(self):
        if self._canvas is not None and not _dead(self._canvas):
            return self._canvas
        try:
            return self.iface.mapCanvas() if self.iface is not None else None
        except (AttributeError, RuntimeError):
            return None

    def start(self):
        if self.running:
            return
        self.running = True
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._focus)
        c = self.canvas()
        if c is not None:
            try:
                c.destinationCrsChanged.connect(self._crs_changed)
                self._crs_canvas = c
            except (TypeError, RuntimeError):
                pass
        self._timer.start()
        QTimer.singleShot(0, self.scan)

    def stop(self):
        if self.running:
            self._timer.stop()
            try:
                QApplication.instance().focusChanged.disconnect(self._focus)
            except (TypeError, RuntimeError, AttributeError):
                pass
            if self._crs_canvas is not None:
                try:
                    self._crs_canvas.destinationCrsChanged.disconnect(self._crs_changed)
                except (TypeError, RuntimeError):
                    pass
                self._crs_canvas = None
            self.running = False
        for t in list(self.tables):
            t.remove()
        self.tables = []
        for t in list(self.extra):
            t.remove()
        self.extra = []

    def forget_all(self):
        """QGIS đang đóng: bảng thuộc tính đã bị hủy — không chạm vào bảng hay nút; chỉ ngắt tín hiệu vào đối
        tượng chắc chắn còn sống (có theo dõi destroyed) và của ứng dụng, rồi quên."""
        self.running = False
        for t in list(self.tables):
            try:
                t._removed = True
                t._unwire(safe_only=True)
            except Exception as e:  # noqa: BLE001
                _log_note("ui.table_mark:forget_all", e)
        self.tables, self.extra = [], []
        self._timer.stop()                      # đồng hồ của chính bộ quản lý (đối tượng của plugin, còn sống)
        try:
            QApplication.instance().focusChanged.disconnect(self._focus)
        except (TypeError, RuntimeError, AttributeError):
            pass
        if self._crs_canvas is not None:        # khung bản đồ chính còn sống tới lúc gỡ plugin
            try:
                self._crs_canvas.destinationCrsChanged.disconnect(self._crs_changed)
            except (TypeError, RuntimeError):
                pass
            self._crs_canvas = None

    def forget_extra(self, t):
        if t in self.extra:
            self.extra.remove(t)

    def refresh_options(self):
        """Sau khi đổi trong hộp Cài đặt: cập nhật nút và lớp phủ trên mọi bảng đang mở."""
        self.options_changed(None)

    def options_changed(self, _src, apply: bool = True):
        self.opts = S.mark_options()
        for t in list(self.tables):
            if t.dead():
                continue
            t.sync()
            if apply:
                t.refresh()
        self.changed.emit()

    def forget(self, t):
        if t in self.tables:
            self.tables.remove(t)

    def _crs_changed(self, *_a):
        for t in list(self.tables):
            if not t.dead():
                t.schedule()

    @_guard
    def _focus(self, _old, now):
        w, n = now, 0
        while w is not None and n < 50:
            if is_table_dialog(w):
                if not w.property(MARK):
                    self.attach(w)
                return
            try:
                w = w.parentWidget()
            except RuntimeError:
                return
            n += 1

    @_guard
    def scan(self):
        alive = []
        for t in self.tables:
            if t.dead():
                t._clear()
                continue
            alive.append(t)
            if t.signature() != t._sig:  # thay đổi bộ lọc mà tín hiệu bị lỡ
                t.schedule()
        self.tables = alive
        self.extra = [t for t in self.extra if not t.dead()]
        for dlg in table_dialogs():
            if not dlg.property(MARK):
                self.attach(dlg)

    def table_for(self, dlg):
        for t in self.tables:
            if not t.dead() and _same(t.dlg, dlg):
                return t
        return None

    def attach(self, dlg):
        if not self.running or dlg.property(MARK):
            return None
        dv, tb = table_parts(dlg)
        if dv is None or tb is None:
            return None
        mm = dv.masterModel()
        layer = mm.layer() if mm is not None else None
        if layer is None:
            return None
        if not layer.isSpatial():  # bảng không hình học: chỉ nút Xuất Excel
            if not self.excel_on:
                return None
            try:
                x = ExcelOnly(self, dlg, dv, tb)
            except Exception as e:  # noqa: BLE001
                log(f"xuất Excel: không gắn được vào bảng thuộc tính: {e}", Qgis.MessageLevel.Warning)
                return None
            self.extra.append(x)
            dlg.destroyed.connect(x.on_dialog_destroyed)
            return x
        try:
            t = TableMark(self, dlg, dv, tb)
        except Exception as e:  # noqa: BLE001
            log(f"tô lô lọc: không gắn được vào bảng thuộc tính: {e}", Qgis.MessageLevel.Warning)
            return None
        self.tables.append(t)
        dlg.destroyed.connect(t.on_dialog_destroyed)
        return t
