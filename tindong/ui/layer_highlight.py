"""Làm nổi lớp đang làm việc trên bảng Lớp.

Dòng của lớp đang làm việc (lớp hiện hành của QGIS) có nền màu, chữ đậm màu riêng và viền trái; lớp đó đang mở sửa thì
nền đỏ nhạt, viền đỏ. Tùy chọn: viền đỏ mảnh cho mọi lớp khác đang mở sửa (đỡ quên Lưu), viền ở nhóm đang thu gọn có
chứa lớp đang làm việc.

Thay hẳn bằng một bộ vẽ mới làm mất các biểu tượng đó, nên plugin BỌC bộ vẽ của QGIS: tô nền trước, để QGIS vẽ ô
tích, biểu tượng, chữ (bỏ trạng thái “đang chọn / có tiêu điểm” của riêng dòng đó, nếu không kiểu Fusion phủ lớp
xanh mờ lên nền), vẽ lại phần chữ bằng màu và độ đậm đã chọn, vẽ lại biểu tượng chỉ báo của QGIS lên trên, cuối cùng
là viền trái. Dòng khác đi thẳng vào bộ vẽ của QGIS. Màu chữ, phông do QGIS cấp cho từng dòng (tên lớp vốn đã đậm,
lớp hiện hành gạch chân) nên phải vẽ lại chữ.

Lỗi bất ngờ khi vẽ → tự trả bộ vẽ gốc (bảng Lớp không bao giờ trống). Gỡ plugin → trả bộ vẽ gốc nếu bộ vẽ đang dùng vẫn là
của plugin (không đè plugin khác). Cài đặt: Cài đặt ▸ Làm nổi lớp đang làm việc (lưu trong cài đặt của plugin)."""
from __future__ import annotations

from qgis.core import QgsLayerTree, QgsVectorLayer
from qgis.PyQt.QtCore import QObject, QRect, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QFont, QFontMetrics
from qgis.PyQt.QtWidgets import QStyle, QStyledItemDelegate, QStyleOption, QStyleOptionViewItem

from .. import settings as S
from ..core.log import note as _log_note
from ..i18n.qtx import tbar as _tdbar

KEYS = ("lh_on", "lh_bg", "lh_edit_bg", "lh_text", "lh_bar", "lh_edit_bar", "lh_width", "lh_bold", "lh_all_edit",
        "lh_group")


class Cfg:
    """Cài đặt đang dùng (đọc một lần, đọc lại khi đổi Cài đặt)."""

    def __init__(self):
        self.load()

    def load(self):
        self.on = bool(S.opt("lh_on"))
        self.bg = QColor(str(S.opt("lh_bg")))
        self.edit_bg = QColor(str(S.opt("lh_edit_bg")))
        self.text = QColor(str(S.opt("lh_text")))
        self.bar = QColor(str(S.opt("lh_bar")))
        self.edit_bar = QColor(str(S.opt("lh_edit_bar")))
        self.width = max(1, min(8, int(S.opt("lh_width"))))
        self.bold = bool(S.opt("lh_bold"))
        self.all_edit = bool(S.opt("lh_all_edit"))
        self.group = bool(S.opt("lh_group"))
        for name in ("bg", "edit_bg", "text", "bar", "edit_bar"):
            if not getattr(self, name).isValid():
                setattr(self, name, QColor(str(S.OPT_DEFAULTS["lh_" + name])))
        return self


_STRIP = QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_HasFocus


class LayerHighlightDelegate(QStyledItemDelegate):
    """Bộ vẽ bọc bộ vẽ của QGIS cho bảng Lớp (xem đầu tệp)."""

    def __init__(self, view, orig, cfg: Cfg, on_fail=None):
        super().__init__(view)
        self.view = view
        self.orig = orig
        self.cfg = cfg
        self.on_fail = on_fail
        self.failed = False

    # ---- trạng thái của một dòng
    def state(self, index) -> str:
        """'' | 'cur' | 'cur_edit' | 'edit' (lớp khác đang sửa) | 'group' (nhóm thu gọn chứa lớp đang làm việc)."""
        node = self.view.index2node(index)
        if node is None:
            return ""
        cur = self.view.currentLayer()
        if QgsLayerTree.isLayer(node):
            lyr = node.layer()
            if lyr is None:
                return ""
            editing = isinstance(lyr, QgsVectorLayer) and lyr.isEditable()
            if cur is not None and lyr.id() == cur.id():
                return "cur_edit" if editing else "cur"
            return "edit" if editing and self.cfg.all_edit else ""
        if self.cfg.group and cur is not None and QgsLayerTree.isGroup(node) and not self.view.isExpanded(index):
            if node.findLayer(cur.id()) is not None:
                return "group"
        return ""

    def _ind_rect(self, index, tr: QRect):
        """Vùng biểu tượng chỉ báo QGIS vẽ ở mép phải dòng (công thức của QgsLayerTreeViewProxyStyle)."""
        node = self.view.index2node(index)
        try:
            n = len(self.view.indicators(node)) if node is not None else 0
        except (AttributeError, TypeError):
            n = 0
        if not n:
            return None
        h = tr.height()
        mark = self.view.layerMarkWidth() if hasattr(self.view, "layerMarkWidth") else 0
        left = self.view.viewport().rect().width() - h * n - h // 10 - mark
        return QRect(left, tr.top(), h * n + h // 10, tr.height())

    # ---- vẽ
    def paint(self, painter, option, index):
        if self.failed:
            self.orig.paint(painter, option, index)
            return
        try:
            st = self.state(index)
            if st in ("cur", "cur_edit"):
                self._paint_current(painter, option, index, st == "cur_edit")
                return
            self.orig.paint(painter, option, index)
            if st == "edit":
                self._bar(painter, option.rect, self.cfg.edit_bar, max(2, self.cfg.width - 1))
            elif st == "group":
                self._bar(painter, option.rect, self.cfg.bar, self.cfg.width)
        except Exception as e:  # noqa: BLE001 — vẽ hỏng: trả bộ vẽ của QGIS ngay, ghi nhật ký
            self.failed = True
            _log_note("ui.layer_highlight:paint", e)
            try:
                self.orig.paint(painter, option, index)
            except Exception as e2:  # noqa: BLE001
                _log_note("ui.layer_highlight:paint/orig", e2)
            if self.on_fail is not None:
                self.on_fail(e)

    @staticmethod
    def _bar(painter, rect, color, width):
        """Viền trái ở mép trái bảng Lớp (mọi cấp lồng thẳng một hàng; không đè mũi tên mở / thu nhóm)."""
        painter.save()
        painter.fillRect(QRect(0, rect.top(), int(width), rect.height()), color)
        painter.restore()

    def _branch_fill(self, painter, option, index, color):
        """Tô cả phần thụt lề bên trái ô (Qt tô màu vùng chọn ở đó) để cả dòng một màu; vẽ lại mũi tên mở / thu chú
        giải của lớp nếu có."""
        r = option.rect
        if r.left() <= 0:
            return
        painter.save()
        painter.fillRect(QRect(0, r.top(), r.left(), r.height()), color)
        model = self.view.model()
        if model is not None and model.hasChildren(index):
            ind = self.view.indentation()
            o = QStyleOption()
            o.initFrom(self.view)
            o.rect = QRect(r.left() - ind, r.top(), ind, r.height())
            o.state = (QStyle.StateFlag.State_Item | QStyle.StateFlag.State_Children | QStyle.StateFlag.State_Enabled
                       | (QStyle.StateFlag.State_Open if self.view.isExpanded(index) else QStyle.StateFlag.State_None))
            self.view.style().drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorBranch, o, painter, self.view)
        painter.restore()

    def _paint_current(self, painter, option, index, editing: bool):
        cfg = self.cfg
        bg = cfg.edit_bg if editing else cfg.bg
        self._branch_fill(painter, option, index, bg)
        painter.save()
        painter.fillRect(option.rect, bg)
        painter.restore()
        opt = QStyleOptionViewItem(option)
        opt.state = opt.state & ~_STRIP
        self.orig.paint(painter, opt, index)
        o2 = QStyleOptionViewItem(opt)
        self.initStyleOption(o2, index)
        text = o2.text or ""
        if text:
            style = self.view.style()
            tr = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, o2, self.view)
            m = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, None, self.view) + 1
            ir = self._ind_rect(index, tr)
            f = QFont(o2.font)
            if cfg.bold:
                f.setBold(True)
            need = max(QFontMetrics(o2.font).horizontalAdvance(text), QFontMetrics(f).horizontalAdvance(text)) + 2 * m + 2
            right = min(tr.right(), ir.left() - 1) if ir is not None else tr.right()
            area = QRect(tr.left(), tr.top(), max(0, min(need, right - tr.left() + 1)), tr.height())
            painter.save()
            painter.fillRect(area, bg)
            painter.setFont(f)
            painter.setPen(cfg.text)
            t = area.adjusted(m, 0, -m, 0)
            painter.drawText(t, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             QFontMetrics(f).elidedText(text, o2.textElideMode, max(0, t.width())))
            painter.restore()
            if ir is not None:       # biểu tượng chỉ báo của QGIS nằm trên cùng
                painter.save()
                painter.setClipRect(ir)
                self.orig.paint(painter, opt, index)
                painter.restore()
        self._bar(painter, option.rect, cfg.edit_bar if editing else cfg.bar, cfg.width)

    # ---- chuyển cho bộ vẽ của QGIS
    def sizeHint(self, option, index):  # noqa: N802
        return self.orig.sizeHint(option, index)

    def helpEvent(self, event, view, option, index):  # noqa: N802 — gợi ý của biểu tượng chỉ báo
        try:
            return self.orig.helpEvent(event, view, option, index)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.layer_highlight:helpEvent", e)
            return False

    def editorEvent(self, event, model, option, index):  # noqa: N802 — ô tích hiện / ẩn lớp
        return self.orig.editorEvent(event, model, option, index)


class LayerHighlightManager(QObject):
    """Vòng đời: install() khi plugin nạp, uninstall() khi gỡ; refresh() sau khi đổi Cài đặt; toggle() bật / tắt."""

    def __init__(self, iface, open_settings=None, parent=None):
        super().__init__(parent)
        self.iface = iface
        self.open_settings = open_settings
        self.cfg = Cfg()
        self.delegate = None
        self.view = None
        self.action = None        # ô bật / tắt trên menu (đồng bộ khi đổi Cài đặt)

    @property
    def installed(self) -> bool:
        return self.delegate is not None

    def install(self) -> bool:
        if not self.cfg.on:
            return False
        if self.delegate is not None:
            return True
        view = self.iface.layerTreeView() if self.iface is not None else None
        if view is None:
            return False
        cur = view.itemDelegate()
        if isinstance(cur, LayerHighlightDelegate):     # bản cũ của plugin còn sót (nạp lại plugin)
            cur = cur.orig
        if cur is None:
            return False
        self.view = view
        self.delegate = LayerHighlightDelegate(view, cur, self.cfg, self._failed)
        view.setItemDelegate(self.delegate)
        try:
            view.currentLayerChanged.connect(self._repaint)
            view.expanded.connect(self._repaint)
            view.collapsed.connect(self._repaint)
        except (TypeError, RuntimeError) as e:
            _log_note("ui.layer_highlight:install", e)
        self._repaint()
        return True

    def uninstall(self, quick: bool = False):
        """Trả bộ vẽ gốc. quick: QGIS đang đóng — chỉ trả bộ vẽ (không ngắt tín hiệu của lớp đã bị hủy)."""
        d, view = self.delegate, self.view
        self.delegate = None
        self.view = None
        if d is None or view is None:
            return
        try:
            if not quick:
                for sig in (view.currentLayerChanged, view.expanded, view.collapsed):
                    try:
                        sig.disconnect(self._repaint)
                    except (TypeError, RuntimeError):
                        pass
            if view.itemDelegate() is d:
                view.setItemDelegate(d.orig)
            view.viewport().update()
            if not quick:
                d.deleteLater()
        except RuntimeError as e:   # bảng Lớp đã bị hủy
            _log_note("ui.layer_highlight:uninstall", e)

    def refresh(self):
        self.cfg.load()
        if self.cfg.on and self.delegate is None:
            self.install()
        elif not self.cfg.on and self.delegate is not None:
            self.uninstall()
        else:
            self._repaint()
        if self.action is not None:
            self.action.blockSignals(True)
            self.action.setChecked(self.cfg.on)
            self.action.blockSignals(False)

    def toggle(self, on: bool):
        S.set_opt("lh_on", bool(on))
        self.refresh()

    def mo_cai_dat(self):
        """Mở Cài đặt ▸ Làm nổi lớp đang làm việc."""
        if self.open_settings is not None:
            self.open_settings("lh460")

    def _repaint(self, *_a):
        v = self.view
        if v is not None:
            try:
                v.viewport().update()
            except RuntimeError:
                self.view = None

    def _failed(self, _e):
        if self.iface is not None:
            try:
                from .. import i18n as I18N

                _tdbar(self.iface.messageBar()).pushWarning("Forest and Parcel Toolkit", I18N.tr("Làm nổi lớp đang làm việc gặp lỗi khi vẽ bảng "
                                                                        "Lớp nên đã tự tắt (bảng Lớp vẫn bình thường)."))
            except Exception as e:  # noqa: BLE001
                _log_note("ui.layer_highlight:_failed", e)
        QTimer.singleShot(0, self.uninstall)        # không gỡ bộ vẽ ngay trong lúc nó đang vẽ
