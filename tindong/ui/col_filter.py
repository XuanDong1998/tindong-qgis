"""Lọc kiểu Excel trên bảng thuộc tính QGIS.

Mỗi cột trường có một nút ▾ ở mép phải tiêu đề cột. Bấm nút mở hộp lọc như Excel: Sắp xếp A → Z / Z → A · Xóa bộ lọc
khỏi cột · Bộ lọc văn bản / số / ngày ▸ · ô Tìm (không cần gõ dấu, * ? như Excel) · danh sách giá trị có ô tích và
số dòng, “(Chọn tất cả)”, “(Trống)” · OK (hoặc Enter) / Hủy. Khi tìm: chỉ các mục khớp còn hiện và được tích; OK chỉ
giữ các mục đang hiện được tích, mục bị ẩn coi như không chọn; “Thêm vùng chọn hiện tại vào bộ lọc” giữ thêm các mục
đã tích trước khi tìm. Các cột ghép bằng VÀ. Danh sách giá trị của một cột chỉ gồm các dòng còn hiện theo bộ lọc của
CÁC CỘT KHÁC (như Excel).

Lớp bật “TCVN3 → Unicode”: danh sách giá trị, ô tìm, bộ lọc văn bản và sắp xếp đều theo chữ Unicode; bộ lọc vẫn so
với giá trị gốc đang lưu (TCVN3) nên lọc đúng. Dữ liệu, lớp, project không bị sửa.

Bộ lọc đặt vào bộ lọc biểu thức của chính bảng thuộc tính (như nút “Filter features” của biểu mẫu tìm): tiêu đề bảng
hiện “Filtered: n”, ô biểu thức ở đáy bảng hiện biểu thức. Chọn “Show All Features” hoặc sửa biểu thức ở đáy bảng thì
bộ lọc kiểu Excel tự bỏ. Tắt mũi tên (nút “Lọc kiểu Excel” trên thanh công cụ bảng) cũng bỏ mọi bộ lọc cột, như Excel."""
from __future__ import annotations

import collections

from qgis.core import (Qgis, QgsApplication, QgsAttributeTableConfig, QgsExpression, QgsExpressionContext,
                       QgsExpressionContextUtils)
from qgis.gui import QgsAttributeForm, QgsAttributeTableFilterModel
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEvent, QObject, QPointF, QRect, QSize, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from qgis.PyQt.QtWidgets import QApplication, QToolButton, QWidget

from .. import settings as S
from ..core import colfilter as C
from ..core import localfilter as LF
from ..core import safe as K
from .attr_unicode import (FIELD_COLUMN, FIELD_ROLE, TITLE, TYPE_ROLE, _guard, _ival, expr_ok, log, table_dialogs,
                           table_parts)
from ..core.log import note as _log_note
from .col_filter_popup import (  # noqa: F401 — 4.0.0: tách tệp, giữ tên cũ
    _COLLATOR,
    _date_sample,
    _dead,
    _key,
    _numbers,
    ADD_TEXT,
    ALL_FOUND_TEXT,
    ALL_TEXT,
    all_values,
    BLANK_TEXT,
    build_rule_filter,
    CHECKED,
    collator,
    CustomFilterDialog,
    detect_text_dates,
    detect_text_numbers,
    field_kind,
    FilterPopup,
    finish_values,
    gather,
    MAX_ITEMS,
    PARTIAL,
    ROLE_KEY,
    ROLE_SPECIAL,
    TopDialog,
    UNCHECKED,
    value_type,
)
from ..i18n.qtx import QAction as _td_QAction, QMenu as _td_QMenu, QToolButton as _td_QToolButton
from ..i18n.qtx import tbar as _tdbar

MARK = "tindong_colfilter"
_TAB_NOTED: set = set()  # nguồn bảng MapInfo đã báo chỉ mục cột chữ trong phiên QGIS này
BTN_NAME = "tdpub_colfilter_btn"
SCAN_MS = 1500
BLUE, GREY = QColor("#1f6fb2"), QColor("#505050")


def _enum(cls, group: str, name: str):
    g = getattr(cls, group, None)
    v = getattr(g, name, None) if g is not None else None
    return v if v is not None else getattr(cls, name)


REPLACE = _enum(QgsAttributeForm, "FilterType", "ReplaceFilter")
SHOW_ALL = _enum(QgsAttributeTableFilterModel, "FilterMode", "ShowAll")
SHOW_FILTERED = _enum(QgsAttributeTableFilterModel, "FilterMode", "ShowFilteredList")


# ---------------- biểu tượng nhỏ trên tiêu đề cột ----------------
_ICONS = {}


def header_icon(filtered: bool, size: int = 16, dpr: float = 1.0) -> QIcon:
    k = (filtered, size, round(dpr, 2))
    if k in _ICONS:
        return _ICONS[k]
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = float(size)
    if filtered:  # phễu lọc như Excel
        path = QPainterPath()
        path.moveTo(s * 0.08, s * 0.14)
        path.lineTo(s * 0.72, s * 0.14)
        path.lineTo(s * 0.47, s * 0.48)
        path.lineTo(s * 0.47, s * 0.82)
        path.lineTo(s * 0.33, s * 0.72)
        path.lineTo(s * 0.33, s * 0.48)
        path.closeSubpath()
        p.setPen(QPen(BLUE.darker(130), max(1.0, s / 16.0)))
        p.setBrush(BLUE)
        p.drawPath(path)
        tri = QPolygonF([QPointF(s * 0.62, s * 0.62), QPointF(s * 0.96, s * 0.62), QPointF(s * 0.79, s * 0.86)])
    else:
        tri = QPolygonF([QPointF(s * 0.22, s * 0.38), QPointF(s * 0.78, s * 0.38), QPointF(s * 0.5, s * 0.70)])
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(GREY)
    p.drawPolygon(tri)
    p.end()
    ic = QIcon(pm)
    _ICONS[k] = ic
    return ic


# ---------------- mũi tên trên tiêu đề cột ----------------
class HeaderButtons(QObject):
    """Nút ▾ đặt chồng lên mép phải từng tiêu đề cột trường (con của viewport tiêu đề, đi theo cuộn và đổi cỡ cột)."""

    def __init__(self, tf):
        super().__init__(tf)
        self.tf = tf
        self.header = tf.view.horizontalHeader()
        self.vp = self.header.viewport()
        self.btns = {}  # cột trên bảng → nút
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self.place)
        self.vp.installEventFilter(self)
        h = self.header
        self._sigs = [h.sectionResized, h.sectionMoved, h.geometriesChanged, h.sectionCountChanged,
                      tf.view.horizontalScrollBar().valueChanged]
        for sig in self._sigs:
            sig.connect(self.schedule)

    def schedule(self, *_a):
        if not _dead(self.vp):
            self._timer.start()

    def eventFilter(self, obj, ev):  # noqa: N802
        try:
            if ev.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.LayoutRequest):
                self.schedule()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.col_filter:HeaderButtons.eventFilter", _td_e)
        return False

    def rebuild(self, cols: dict):
        """cols: cột trên bảng → chỉ số trường."""
        for c in list(self.btns):
            if c not in cols:
                b = self.btns.pop(c)
                b.hide()
                b.deleteLater()
        for c in cols:
            if c not in self.btns:
                b = _td_QToolButton(self.vp)
                b.setObjectName(BTN_NAME)
                b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                b.setAutoRaise(False)
                b.setCursor(Qt.CursorShape.ArrowCursor)
                b.clicked.connect(lambda _c=False, col=c: self.tf.open_popup(col))
                self.btns[c] = b
        self.refresh_icons()
        self.place()

    def refresh_icons(self):
        size = self.button_size()
        isz = max(10, size - 6)
        try:
            dpr = float(self.vp.devicePixelRatioF())
        except (AttributeError, RuntimeError):
            dpr = 1.0
        for c, b in self.btns.items():
            fi = self.tf.cols.get(c)
            name = self.tf.field_name(fi)
            cf = self.tf.filters.get(name) if name else None
            b.setIcon(header_icon(cf is not None, isz, dpr))
            b.setIconSize(QSize(isz, isz))
            alias = self.tf.alias(fi)
            tip = f"Lọc / sắp xếp cột «{alias}» (kiểu Excel)"
            if cf is not None:
                tip += f"\nĐang lọc: {cf.summary}"
            b.setToolTip(K.tip(tip))

    def button_size(self) -> int:
        try:
            hh = self.header.height()
        except RuntimeError:
            hh = 22
        return max(14, min(20, hh - 6))

    @_guard
    def place(self):
        if _dead(self.vp) or _dead(self.header):
            return
        s = self.button_size()
        vw, vh = self.vp.width(), self.vp.height()
        others = [w.geometry() for w in self.vp.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
                  if w.objectName() != BTN_NAME and w.isVisible()]
        for c, b in self.btns.items():
            if c >= self.header.count() or self.header.isSectionHidden(c) or not self.tf.arrows:
                b.hide()
                continue
            x, w = self.header.sectionViewportPosition(c), self.header.sectionSize(c)
            if w < s + 12 or x + w < 0 or x > vw:
                b.hide()
                continue
            r = QRect(x + w - s - 3, max(0, (vh - s) // 2), s, s)
            for o in others:  # nút của plugin khác cùng chỗ: đặt sang trái
                if o.intersects(r):
                    r.moveRight(o.left() - 2)
            b.setGeometry(r)
            b.show()
            b.raise_()

    def remove(self):
        for sig in self._sigs:
            try:
                sig.disconnect(self.schedule)
            except (TypeError, RuntimeError):
                pass
        try:
            if not _dead(self.vp):
                self.vp.removeEventFilter(self)
        except RuntimeError:
            pass
        for b in self.btns.values():
            try:
                if not _dead(b):
                    b.hide()
                    b.deleteLater()
            except RuntimeError:
                pass
        self.btns = {}


# ---------------- trình bày giá trị ----------------
class ValueText:
    """Giá trị gốc → chữ hiển thị như ô của bảng (định dạng theo kiểu ô nhập), đổi TCVN3 → Unicode nếu cột đang bật."""

    def __init__(self, layer, fi: int, st=None):
        self.layer, self.fi, self.st = layer, fi, st
        try:
            setup = layer.editorWidgetSetup(fi)
            self.fmt = QgsApplication.fieldFormatterRegistry().fieldFormatter(setup.type())
            self.cfg = setup.config()
            self.cache = self.fmt.createCache(layer, fi, self.cfg)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.col_filter:ValueText.__init__", _td_e)
            self.fmt = None

    def __call__(self, raw) -> str:
        if C.is_null(raw):
            return ""
        s = None
        if self.fmt is not None:
            try:
                s = self.fmt.representValue(self.layer, self.fi, self.cfg, self.cache, raw)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.col_filter:ValueText.__call__", _td_e)
                s = None
        if not isinstance(s, str):
            s = str(raw)
        if self.st is not None:
            try:
                s = self.st.show_text(s)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.col_filter:ValueText.__call__", _td_e)
        return s


# ---------------- bảng thuộc tính ----------------
class TableFilter(QObject):
    """Lọc kiểu Excel cho MỘT bảng thuộc tính: nút trên thanh công cụ, mũi tên tiêu đề cột, điều kiện các cột."""

    def __init__(self, mgr, dlg, dv, toolbar):
        super().__init__(dlg)
        self.mgr, self.dlg, self.dv, self.toolbar = mgr, dlg, dv, toolbar
        self.view = dv.tableView()
        self.layer = dv.masterModel().layer()
        self.filters = collections.OrderedDict()  # tên trường → C.ColFilter
        self.applied = ""
        self.cols = {}       # cột trên bảng → chỉ số trường
        self.arrows = bool(mgr.opts["arrows"])
        self.popup = None
        self.last_message = ""
        self._applying = False
        self._removed = False
        self._st = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self.refresh_columns)
        self._build_toolbar()
        self.hb = HeaderButtons(self)
        self._connect()
        dlg.setProperty(MARK, True)
        self.refresh_columns()
        QTimer.singleShot(0, self._note_tab_index)

    # ---------- giao diện trên thanh công cụ của bảng ----------
    def _build_toolbar(self):

        b = _td_QToolButton(self.toolbar)
        b.setObjectName("tdpub_colfilter_toolbutton")
        b.setCheckable(True)
        b.setChecked(self.arrows)
        b.setText("Lọc kiểu Excel")
        b.setIcon(header_icon(True, 16))
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        m = _td_QMenu(b)
        self.a_arrows = _td_QAction("Hiện mũi tên lọc trên tiêu đề cột", m)
        self.a_arrows.setCheckable(True)
        self.a_arrows.setChecked(self.arrows)
        self.a_clear = _td_QAction("Xóa mọi bộ lọc cột", m)
        self.a_reapply = _td_QAction("Áp dụng lại bộ lọc (sau khi sửa dữ liệu)", m)
        m.addAction(self.a_arrows)
        m.addSeparator()
        m.addAction(self.a_clear)
        m.addAction(self.a_reapply)
        b.setMenu(m)
        self.a_arrows.toggled.connect(self.set_arrows)
        b.toggled.connect(self.set_arrows)
        self.a_clear.triggered.connect(self.clear_all)
        self.a_reapply.triggered.connect(self.reapply)
        self.tbtn, self.tmenu = b, m
        self.tsep = self.toolbar.addSeparator()
        self.tact = self.toolbar.addWidget(b)
        self._update_toolbar()

    def _update_toolbar(self):
        if _dead(self.tbtn):
            return
        n = len(self.filters)
        self.tbtn.setText(f"Lọc kiểu Excel ({n})" if n else "Lọc kiểu Excel")
        tip = ("Lọc từng cột như Excel: bấm mũi tên ▾ trên tiêu đề cột.\n"
               "Bấm nút này để hiện / ẩn mũi tên (ẩn thì bỏ mọi bộ lọc cột).")
        if n:
            tip += "\n\nĐang lọc:\n" + "\n".join(f"• {self.alias_of(k)}: {cf.summary}" for k, cf in self.filters.items())
        self.tbtn.setToolTip(tip)
        self.a_clear.setEnabled(n > 0)
        self.a_reapply.setEnabled(n > 0)

    def _connect(self):
        fm = self.view.model()
        self._model_sigs = []
        if fm is not None:
            for sig in (fm.modelReset, fm.layoutChanged, fm.columnsInserted, fm.columnsRemoved, fm.columnsMoved,
                        fm.rowsInserted, fm.headerDataChanged):
                sig.connect(self._schedule)
                self._model_sigs.append(sig)
        self.layer.updatedFields.connect(self._fields_changed)
        self.layer.willBeDeleted.connect(self.remove)
        self.dv.filterChanged.connect(self._filter_changed)
        self.view.willShowContextMenu.connect(self._context_menu)
        st = self.mgr.layer_state(self.layer)
        if st is not None:
            st.changed.connect(self._tcvn_changed)
            self._st = st

    def _disconnect(self):
        for sig in getattr(self, "_model_sigs", []):
            try:
                sig.disconnect(self._schedule)
            except (TypeError, RuntimeError):
                pass
        self._model_sigs = []
        pairs = []
        try:
            if not _dead(self.layer):
                pairs += [(self.layer.updatedFields, self._fields_changed), (self.layer.willBeDeleted, self.remove)]
            if not _dead(self.dv):
                pairs.append((self.dv.filterChanged, self._filter_changed))
            if not _dead(self.view):
                pairs.append((self.view.willShowContextMenu, self._context_menu))
            if self._st is not None:
                pairs.append((self._st.changed, self._tcvn_changed))
        except RuntimeError:
            pass
        for sig, slot in pairs:
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass

    def dead(self) -> bool:
        return (self._removed or _dead(self) or _dead(self.view) or _dead(self.dlg) or _dead(self.layer)
                or _dead(self.dv))

    def on_dialog_destroyed(self, *_a):
        self._removed = True
        self.mgr.forget(self)

    def _schedule(self, *_a):
        if not self.dead():
            self._timer.start()

    # ---------- cột ↔ trường ----------
    def _columns_from_rows(self, fm) -> dict | None:
        if fm.rowCount() <= 0:
            return None
        out = {}
        for c in range(fm.columnCount()):
            ix = fm.index(0, c)
            if TYPE_ROLE is not None:
                t = fm.data(ix, TYPE_ROLE)
                if t is not None and _ival(t) != FIELD_COLUMN:
                    continue
            fi = fm.data(ix, FIELD_ROLE)
            if isinstance(fi, int) and not isinstance(fi, bool) and fi >= 0:
                out[c] = fi
        return out

    def _columns_from_config(self, fm) -> dict:
        try:
            cfg = self.dv.attributeTableConfig()
            cfg.update(self.layer.fields())
            mapping = []
            for cc in cfg.columns():
                if cc.hidden:
                    continue
                mapping.append(-1 if cc.type == QgsAttributeTableConfig.Type.Action
                               else self.layer.fields().lookupField(cc.name))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.col_filter:TableFilter._columns_from_config", _td_e)
            return {}
        if len(mapping) != fm.columnCount():
            return {}
        return {c: fi for c, fi in enumerate(mapping) if fi >= 0}

    @_guard
    def refresh_columns(self):
        if self.dead():
            return
        fm = self.view.model()
        if fm is None:
            return
        cols = self._columns_from_rows(fm)
        if cols is None:
            cols = self._columns_from_config(fm)
        self.cols = cols
        self.hb.rebuild(cols if self.arrows else {})

    def field_name(self, fi) -> str:
        try:
            return self.layer.fields().at(fi).name() if fi is not None and fi >= 0 else ""
        except (RuntimeError, IndexError):
            return ""

    def alias(self, fi) -> str:
        try:
            return self.layer.fields().at(fi).displayName()
        except (RuntimeError, IndexError):
            return ""

    def alias_of(self, name: str) -> str:
        fi = self.layer.fields().lookupField(name)
        return self.alias(fi) if fi >= 0 else name

    def col_of(self, fi: int):
        for c, f in self.cols.items():
            if f == fi:
                return c
        return None

    # ---------- TCVN3 ----------
    def tcvn_state(self, fi: int):
        """Trạng thái TCVN3 của lớp nếu cột này đang hiện Unicode, ngược lại None."""
        st = self.mgr.layer_state(self.layer)
        try:
            if st is not None and st.on and fi in st.target_fields():
                return st
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.col_filter:TableFilter.tcvn_state", _td_e)
            return None
        return None

    def value_text(self, fi: int) -> ValueText:
        return ValueText(self.layer, fi, self.tcvn_state(fi))

    def display_expr(self, fi: int) -> str | None:
        """Biểu thức chữ hiển thị của cột cho phép regexp (cột TCVN3: tcvn3_unicode(…))."""
        if self.tcvn_state(fi) is not None and expr_ok():
            return f"tcvn3_unicode({C.col(self.field_name(fi))})"
        return None

    @_guard
    def _tcvn_changed(self):
        self.hb.refresh_icons()
        self._update_toolbar()

    # ---------- điều kiện → bộ lọc của bảng ----------
    def expr_without(self, name: str) -> str:
        return C.combine(cf.expr for k, cf in self.filters.items() if k != name)

    def full_expr(self) -> str:
        return C.combine(cf.expr for cf in self.filters.values())

    def _filter_model(self):
        fm = self.view.model()
        if fm is None:
            return None
        if isinstance(fm, QgsAttributeTableFilterModel):
            return fm
        try:
            return sip.cast(fm, QgsAttributeTableFilterModel)
        except (TypeError, RuntimeError):
            return None

    def is_applied(self, expr: str) -> bool:
        try:
            if not expr:
                return self.dv.filterMode() != SHOW_FILTERED
            fm = self._filter_model()
            return self.dv.filterMode() == SHOW_FILTERED and fm is not None and fm.filterExpression() == expr
        except RuntimeError:
            return False

    def _ctx(self):
        return QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(self.layer))

    def _apply_direct(self, expr: str):
        if expr:
            self.dv.filterFeatures(QgsExpression(expr), self._ctx())
            self.dv.setFilterMode(SHOW_FILTERED)
        else:
            self.dv.setFilterMode(SHOW_ALL)

    def _refresh_stale(self, expr: str):
        """QGIS 3.x: khi bảng đã nạp lại dòng theo một biểu thức lọc trước đó (bảng mở ở chế độ dòng chọn / dòng trong
        khung bản đồ, hoặc biểu mẫu cần hình học), tập dòng lọc được tính TRƯỚC khi nạp lại → chỉ còn phần giao của bộ
        lọc cũ và mới (mở rộng bộ lọc không có tác dụng). Tính lại tập dòng trên dữ liệu vừa nạp."""
        if not expr:
            return
        try:
            # giữ `req` sống trong khi đọc biểu thức: filterExpression() trỏ vào bên trong req (gọi nối chuỗi
            # masterModel().request().filterExpression() làm bản sao req bị hủy ngay → con trỏ treo → QGIS đổ vỡ)
            req = self.dv.masterModel().request()
            fe = req.filterExpression()
            stale = fe is not None and bool(fe.expression())
            fe = None
            req = None
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.col_filter:TableFilter._refresh_stale", _td_e)
            stale = False
        if stale:
            self.dv.filterFeatures(QgsExpression(expr), self._ctx())

    @_guard
    def apply(self):
        """Đặt biểu thức của mọi cột vào bộ lọc của bảng (như nút “Filter features” của biểu mẫu tìm)."""
        if self.dead():
            return
        expr = self.full_expr()
        if expr:
            e = QgsExpression(expr)
            if e.hasParserError():
                self.warn(f"Biểu thức lọc lỗi: {e.parserErrorString()}")
                return
        self._applying = True
        try:
            if expr or self.applied:
                try:
                    self.dv.filterExpressionSet.emit(expr, REPLACE)  # bảng thuộc tính của QGIS nhận và áp dụng
                except Exception as ex:  # noqa: BLE001
                    log(f"filterExpressionSet: {ex}")
                if not self.is_applied(expr):
                    self._apply_direct(expr)  # bảng nhúng chỗ khác (không có ô biểu thức lọc): áp thẳng vào bảng
                self._refresh_stale(expr)
        finally:
            self._applying = False
        if (expr or self.applied) and not self.is_applied(expr):
            self.warn("Bảng thuộc tính chưa nhận bộ lọc kiểu Excel. Hãy đóng và mở lại bảng rồi lọc lại.")
        self.applied = expr
        self.hb.refresh_icons()
        self._update_toolbar()

    @_guard
    def _filter_changed(self, *_a):
        if self._applying or not self.applied:
            return
        QTimer.singleShot(0, self._check_external)

    @_guard
    def _check_external(self):
        if self.dead() or self._applying or not self.applied:
            return
        if not self.is_applied(self.applied):  # người dùng đổi bộ lọc của bảng (Show All, biểu thức khác…)
            self.filters.clear()
            self.applied = ""
            self.hb.refresh_icons()
            self._update_toolbar()

    def set_filter(self, cf):
        if cf is None:
            return
        self.filters[cf.field] = cf
        self.apply()

    def clear_filter(self, name: str):
        if self.filters.pop(name, None) is not None:
            self.apply()

    @_guard
    def clear_all(self, *_a):
        if self.filters:
            self.filters.clear()
            self.apply()

    @_guard
    def reapply(self, *_a):
        """Dựng lại các điều kiện chữ / 10 giá trị đầu / trung bình theo dữ liệu hiện tại rồi áp lại."""
        for name, cf in list(self.filters.items()):
            fi = self.layer.fields().lookupField(name)
            if fi < 0:
                self.filters.pop(name)
                continue
            if cf.mode != "values":
                build_rule_filter(self, fi, cf)
        self.apply()

    @_guard
    def set_arrows(self, on: bool):
        on = bool(on)
        for w in (self.tbtn, self.a_arrows):
            if not _dead(w) and w.isChecked() != on:
                w.blockSignals(True)
                w.setChecked(on)
                w.blockSignals(False)
        if on == self.arrows:
            return
        self.arrows = on
        self.mgr.remember_arrows(on)
        if not on:
            self.clear_all()  # như Excel: tắt lọc tự động thì bỏ mọi bộ lọc cột
        self.refresh_columns()

    @_guard
    def _fields_changed(self):
        names = {self.layer.fields().at(i).name() for i in range(self.layer.fields().count())}
        gone = [k for k in self.filters if k not in names]
        for k in gone:
            self.filters.pop(k)
        if gone:
            self.apply()
        self._schedule()

    # ---------- sắp xếp ----------
    @_guard
    def sort(self, col: int, fi: int, ascending: bool, sort_expr=None):
        order = Qt.SortOrder.AscendingOrder if ascending else Qt.SortOrder.DescendingOrder
        hdr = self.view.horizontalHeader()
        # cột chữ chứa ngày / số: xếp theo NGÀY / SỐ thật (sort_expr); cột TCVN3: theo chữ Unicode
        de = sort_expr or self.display_expr(fi)
        fm = self._filter_model()
        if de and fm is not None:
            # không ghi cách xếp vào cấu hình lớp (biểu thức riêng / hàm của plugin)
            fm.sort(de, order)
            hdr.blockSignals(True)
            try:
                hdr.setSortIndicatorShown(True)
                hdr.setSortIndicator(col, order)
            finally:
                hdr.blockSignals(False)
            hdr.viewport().update()
        else:
            self.view.sortByColumn(col, order)  # như bấm tiêu đề cột của QGIS

    # ---------- hộp lọc ----------
    @_guard
    def open_popup(self, col: int):
        if self.dead():
            return
        fi = self.cols.get(col)
        if fi is None:
            return
        if self.popup is not None and not _dead(self.popup):
            self.popup.close()
        p = FilterPopup(self, col, fi)
        self.popup = p
        p.show_at(self.hb.btns.get(col))

    # ---------- chuột phải ô ----------
    @_guard
    def _context_menu(self, menu, index):
        if self.dead() or menu is None or index is None or not index.isValid():
            return
        # QGIS gửi chỉ số ô của mô hình GỐC (QgsAttributeTableModel): lấy chỉ số trường từ ô, không từ số cột
        fi = index.data(FIELD_ROLE)
        if not isinstance(fi, int) or isinstance(fi, bool) or fi < 0 or fi >= self.layer.fields().count():
            return
        raw = index.data(Qt.ItemDataRole.EditRole)
        name = self.field_name(fi)
        txt = self.value_text(fi)(raw) if not C.is_blank(raw) else BLANK_TEXT
        short = txt if len(txt) <= 40 else txt[:38] + "…"
        menu.addSeparator()
        a = menu.addAction(f"Lọc kiểu Excel: chỉ giữ «{short}»")
        a.triggered.connect(lambda _c=False: self.keep_value(fi, raw))
        b = menu.addAction(f"Lọc kiểu Excel: bỏ «{short}»")
        b.triggered.connect(lambda _c=False: self.drop_value(fi, raw))
        if name in self.filters:
            c = menu.addAction(f"Lọc kiểu Excel: xóa bộ lọc cột «{self.alias(fi)}»")
            c.triggered.connect(lambda _c=False: self.clear_filter(name))

    def _values_filter(self, fi: int, keep: list, blanks: bool):
        name = self.field_name(fi)
        fld = self.layer.fields().at(fi)
        kind, is_dt = field_kind(fld)
        vtype, dorder = value_type(fld), ""
        if kind == "text":
            dorder = detect_text_dates(self.layer, fi)
            kind = "date" if dorder else kind
        all_raws = [v for v in self.layer.uniqueValues(fi) if not C.is_null(v)]
        kk = {_key(v) for v in keep}
        others = [v for v in all_raws if _key(v) not in kk]
        cf = C.ColFilter(field=name, mode="values", kind=kind, selected=list(keep), blanks=blanks, others=others,
                         is_datetime=is_dt, vtype=vtype, dorder=dorder)
        finish_values(self, fi, cf)
        return cf

    @_guard
    def keep_value(self, fi: int, raw):
        blank = C.is_blank(raw)
        keep = [] if C.is_null(raw) else [raw]
        if blank and "" in {v for v in self.layer.uniqueValues(fi) if isinstance(v, str)}:
            keep = [""]
        self.set_filter(self._values_filter(fi, keep, blank))

    @_guard
    def drop_value(self, fi: int, raw):
        name = self.field_name(fi)
        all_raws = [v for v in self.layer.uniqueValues(fi) if not C.is_null(v)]
        cur = self.filters.get(name)
        if cur is not None and cur.mode == "values":
            keep, blanks = list(cur.selected), cur.blanks
        else:
            keep, blanks = list(all_raws), True
        if C.is_blank(raw):
            blanks = False
            keep = [v for v in keep if v != ""]
        else:
            keep = [v for v in keep if _key(v) != _key(raw)]
        self.set_filter(self._values_filter(fi, keep, blanks))

    # ---------- thông báo ----------
    def warn(self, msg: str, level=None, secs: int = 8):
        self.last_message = msg
        bar = None
        try:
            from .attr_unicode import dialog_message_bar

            bar = dialog_message_bar(self.dlg)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.col_filter:TableFilter.warn", _td_e)
            bar = None
        if bar is None and self.mgr.iface is not None:
            bar = _tdbar(self.mgr.iface.messageBar())
        if bar is not None:
            bar.pushMessage(TITLE, K.esc(msg), Qgis.MessageLevel.Warning if level is None else level, secs)
        log(msg, Qgis.MessageLevel.Info)

    @_guard
    def _note_tab_index(self):
        """bảng MapInfo có chỉ mục ở cột chữ (bảng mã khác UTF-8) — báo MỘT lần mỗi lớp mỗi phiên QGIS: lọc của
        plugin vẫn đúng, còn các chức năng QGIS để GDAL lọc (Select by Expression, Query Builder, kiểu tô theo nhóm không
        có nhóm “giá trị khác”) bỏ sót dòng có chữ có dấu (core/localfilter.py)."""
        if self.dead():
            return
        risky = LF.tab_index_risk(self.layer)
        if not risky:
            return
        key = self.layer.source()
        if key in _TAB_NOTED:
            return
        _TAB_NOTED.add(key)
        cols = ", ".join(risky[:6]) + ("…" if len(risky) > 6 else "")
        self.warn(f"Bảng MapInfo «{self.layer.name()}» có chỉ mục ở cột chữ ({cols}). Lọc kiểu Excel của plugin vẫn lọc "
                  "đúng; các chức năng QGIS lọc qua GDAL (Select by Expression, Query Builder, kiểu tô theo nhóm không có "
                  "nhóm «giá trị khác») có thể bỏ sót dòng có chữ có dấu. Cách tránh: bỏ chỉ mục các cột chữ trong MapInfo "
                  "(Table ▸ Maintenance ▸ Table Structure) hoặc làm việc trên bản GeoPackage.",
                  Qgis.MessageLevel.Info, 30)

    # ---------- gỡ ----------
    def remove(self, *_a):
        if self._removed:
            return
        uses_plugin_fn = "tcvn3_unicode(" in (self.applied or "")
        if self.popup is not None and not _dead(self.popup):
            try:
                self.popup.close()
            except RuntimeError:
                pass
        self._disconnect()
        try:
            if not _dead(self.dlg):
                self.dlg.destroyed.disconnect(self.on_dialog_destroyed)
        except (TypeError, RuntimeError):
            pass
        try:
            if uses_plugin_fn and not self.dead():
                self.filters.clear()
                self.apply()  # biểu thức dùng hàm của plugin: bỏ trước khi gỡ hàm
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.col_filter:TableFilter.remove", _td_e)
        self._removed = True
        try:
            self.hb.remove()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.col_filter:TableFilter.remove", _td_e)
        try:
            if not _dead(self.toolbar):
                for a in (self.tact, self.tsep):
                    if a is not None:
                        self.toolbar.removeAction(a)
            if not _dead(self.tbtn):
                self.tbtn.hide()
                self.tbtn.deleteLater()
            if not _dead(self.dlg):
                self.dlg.setProperty(MARK, None)
        except RuntimeError:
            pass
        self.mgr.forget(self)


# ---------------- quản lý ----------------
class ColumnFilterManager(QObject):
    """Theo dõi các bảng thuộc tính đang mở, gắn lọc kiểu Excel (một lần mỗi bảng)."""

    def __init__(self, iface=None, tcvn=None):
        super().__init__()
        self.iface, self.tcvn = iface, tcvn
        self.opts = S.colfilter_options()
        self.tables = []
        self.running = False
        self._timer = QTimer(self)
        self._timer.setInterval(SCAN_MS)
        self._timer.timeout.connect(self.scan)

    def layer_state(self, layer):
        """Trạng thái TCVN3 của lớp (nếu tính năng TCVN3 đang chạy)."""
        m = self.tcvn
        try:
            if m is None or not m.running or _dead(layer):
                return None
            return m.state(layer)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.col_filter:ColumnFilterManager.layer_state", _td_e)
            return None

    def start(self):
        self.opts = S.colfilter_options()
        if self.running or not self.opts["enabled"]:
            return
        self.running = True
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._focus)
        self._timer.start()
        QTimer.singleShot(0, self.scan)

    def stop(self):
        if self.running:
            self._timer.stop()
            try:
                QApplication.instance().focusChanged.disconnect(self._focus)
            except (TypeError, RuntimeError, AttributeError):
                pass
            self.running = False
        for t in list(self.tables):
            t.remove()
        self.tables = []

    def refresh_options(self):
        self.opts = S.colfilter_options()
        if not self.opts["enabled"]:
            self.stop()
        else:
            self.start()

    def remember_arrows(self, on: bool):
        self.opts["arrows"] = bool(on)
        S.put("colfilter_arrows", bool(on))

    def forget(self, t):
        if t in self.tables:
            self.tables.remove(t)

    @_guard
    def _focus(self, _old, now):
        from .attr_unicode import is_table_dialog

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
        self.tables = [t for t in self.tables if not t.dead()]
        for dlg in table_dialogs():
            if not dlg.property(MARK):
                self.attach(dlg)

    def table_for(self, dlg):
        for t in self.tables:
            try:
                if not t.dead() and sip.unwrapinstance(t.dlg) == sip.unwrapinstance(dlg):
                    return t
            except (TypeError, RuntimeError):
                continue
        return None

    def attach(self, dlg):
        if not self.running or dlg.property(MARK):
            return None
        dv, tb = table_parts(dlg)
        if dv is None or tb is None:
            return None
        mm = dv.masterModel()
        layer = mm.layer() if mm is not None else None
        if layer is None or dv.tableView() is None:
            return None
        try:
            t = TableFilter(self, dlg, dv, tb)
        except Exception as e:  # noqa: BLE001
            log(f"lọc kiểu Excel: không gắn được vào bảng thuộc tính: {e}")
            return None
        self.tables.append(t)
        dlg.destroyed.connect(t.on_dialog_destroyed)  # không dùng lambda: lambda nối tín hiệu có thể bị dọn rác
        return t
