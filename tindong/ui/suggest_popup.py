"""Danh sách gợi ý dưới một ô nhập (như ô tìm của Google Maps): hiện khi gõ và khi bấm vào ô đang trống (lịch sử), Lên /
Xuống để chọn, Enter hoặc bấm chuột để dùng, Esc để đóng. Mỗi dòng: biểu tượng, chữ chính (phần khớp in đậm), dòng phụ
màu xám. Không đổi chữ trong ô khi di chuyển trong danh sách."""
from __future__ import annotations

from dataclasses import dataclass, field

from qgis.PyQt.QtCore import QEvent, QModelIndex, QObject, QRect, QSize, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QFont, QFontMetrics, QIcon, QStandardItem, QStandardItemModel
from qgis.PyQt.QtWidgets import QApplication, QCompleter, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from ..core import safe as K
from ..core.log import note as _log_note

R_SUB = int(Qt.ItemDataRole.UserRole) + 11
R_SPANS = int(Qt.ItemDataRole.UserRole) + 12
R_ROW = int(Qt.ItemDataRole.UserRole) + 13
QSS = """
QListView#tdqb_popup { background: #ffffff; border: 1px solid #b0bec5; outline: 0; }
QListView#tdqb_popup::item { border: 0; padding: 0; }
QListView#tdqb_popup::item:selected { background: #e8f0fe; }
QListView#tdqb_popup::item:hover { background: #f1f3f4; }
"""
TEXT = QColor("#202124")
SUB = QColor("#5f6368")
OFF = QColor("#9aa0a6")


@dataclass
class Row:
    kind: str                         # "hit" | "coord" | "hist" | "more" | "status" | …
    title: str
    sub: str = ""
    icon: object = None               # QIcon
    data: object = None
    spans: list = field(default_factory=list)   # [(đầu, độ dài)] phần in đậm của chữ chính
    enabled: bool = True


def _segments(p, rect: QRect, text: str, spans: list, f: QFont, fb: QFont, color: QColor) -> None:
    segs, pos = [], 0
    for a, n in sorted((int(a), int(n)) for a, n in (spans or [])):
        if a < pos:
            continue
        if a > pos:
            segs.append((text[pos:a], False))
        segs.append((text[a:a + n], True))
        pos = a + n
    if pos < len(text):
        segs.append((text[pos:], False))
    x, right = rect.left(), rect.right()
    p.setPen(color)
    for s, bold in segs:
        font = fb if bold else f
        fm = QFontMetrics(font)
        w = fm.horizontalAdvance(s)
        if x + w > right:
            s = fm.elidedText(s, Qt.TextElideMode.ElideRight, max(0, right - x))
            w = fm.horizontalAdvance(s)
        p.setFont(font)
        p.drawText(QRect(x, rect.top(), w + 2, rect.height()),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), s)
        x += w
        if x >= right:
            break


class _Delegate(QStyledItemDelegate):
    def paint(self, painter, option, index):  # noqa: D102 (Qt)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        w = opt.widget
        style = w.style() if w is not None else QApplication.style()
        title = opt.text
        ic = QIcon(opt.icon)
        opt.text = ""
        opt.icon = QIcon()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, w)
        enabled = bool(index.flags() & Qt.ItemFlag.ItemIsEnabled)
        r = opt.rect.adjusted(8, 2, -8, -2)
        painter.save()
        x = r.left()
        if not ic.isNull():
            ic.paint(painter, QRect(x, r.top() + (r.height() - 18) // 2, 18, 18))
        x += 26
        sub = index.data(R_SUB) or ""
        f = QFont(opt.font)
        fb = QFont(f)
        fb.setBold(True)
        fs = QFont(f)
        if f.pointSizeF() > 0:
            fs.setPointSizeF(max(7.0, f.pointSizeF() * 0.9))
        top_h = r.height() // 2 if sub else r.height()
        _segments(painter, QRect(x, r.top(), r.right() - x, top_h), title, index.data(R_SPANS) or [], f, fb,
                  TEXT if enabled else OFF)
        if sub:
            painter.setFont(fs)
            painter.setPen(SUB if enabled else OFF)
            l2 = QRect(x, r.top() + top_h, r.right() - x, r.height() - top_h)
            painter.drawText(l2, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                             QFontMetrics(fs).elidedText(sub, Qt.TextElideMode.ElideRight, l2.width()))
        painter.restore()

    def sizeHint(self, option, index):  # noqa: N802 (Qt)
        h = QFontMetrics(option.font).height()
        return QSize(280, int(h * 2.25) + 8 if index.data(R_SUB) else h + 12)


class SuggestPopup(QObject):
    """Gắn danh sách gợi ý vào một QLineEdit. provider(chữ) → [Row]; on_empty() → [Row] khi ô trống (lịch sử);
    on_pick(Row) khi chọn một dòng."""

    def __init__(self, edit, provider, on_pick, on_empty=None, delay_ms: int = 180, min_width: int = 360):
        super().__init__(edit)
        self.edit = edit
        self.provider = provider
        self.on_pick = on_pick
        self.on_empty = on_empty
        self.min_width = min_width
        self.rows: list = []
        self.model = QStandardItemModel(self)
        self.comp = QCompleter(self)
        self.comp.setModel(self.model)
        self.comp.setWidget(edit)
        self.comp.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.comp.setMaxVisibleItems(9)
        self.comp.setWrapAround(False)
        pop = self.comp.popup()
        pop.setObjectName("tdqb_popup")
        self._delegate = _Delegate(pop)           # giữ tham chiếu: không thì Python thu hồi, Qt vẽ kiểu thường
        pop.setItemDelegate(self._delegate)
        pop.setStyleSheet(QSS)
        try:
            pop.setUniformItemSizes(False)
        except AttributeError:
            pass
        self.comp.activated[QModelIndex].connect(self._activated)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(delay_ms)
        self.timer.timeout.connect(self.refresh)
        edit.textEdited.connect(lambda _t: self.timer.start())
        edit.installEventFilter(self)

    # ------------------------------------------------------------------------------------------------ trạng thái
    def visible(self) -> bool:
        try:
            return self.comp.popup().isVisible()
        except RuntimeError:
            return False

    def has_current(self) -> bool:
        """Danh sách đang hiện và có dòng đang chọn (Enter sẽ dùng dòng đó)."""
        try:
            pop = self.comp.popup()
            return pop.isVisible() and pop.currentIndex().isValid()
        except RuntimeError:
            return False

    def hide(self) -> None:
        try:
            self.comp.popup().hide()
        except RuntimeError:
            pass

    def first(self, kinds=None):
        for r in self.rows:
            if r.enabled and (kinds is None or r.kind in kinds):
                return r
        return None

    # ------------------------------------------------------------------------------------------------ hiện
    def eventFilter(self, obj, ev):  # noqa: N802 (Qt)
        try:
            if obj is self.edit and ev.type() == QEvent.Type.FocusIn and not self.edit.text().strip():
                QTimer.singleShot(0, self.refresh)
        except RuntimeError:
            pass
        return False

    def refresh(self) -> None:
        try:
            text = self.edit.text()
        except RuntimeError:
            return
        try:
            if text.strip():
                rows = self.provider(text)
            else:
                rows = self.on_empty() if self.on_empty is not None else []
        except Exception as e:  # noqa: BLE001 — gợi ý hỏng không làm hỏng ô nhập
            _log_note("ui.suggest_popup:refresh", e)
            rows = []
        self.set_rows(rows)

    def set_rows(self, rows: list, show: bool = True) -> None:
        self.rows = list(rows or [])
        self.model.clear()
        for i, r in enumerate(self.rows):
            it = QStandardItem(r.title)
            if r.icon is not None:
                it.setIcon(r.icon)
            it.setData(r.sub, R_SUB)
            it.setData([list(s) for s in (r.spans or [])], R_SPANS)
            it.setData(i, R_ROW)
            it.setToolTip(K.tip(r.title + ("\n" + r.sub if r.sub else "")))      # title, sub: values of the layer
            it.setEditable(False)
            if not r.enabled:
                it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.model.appendRow(it)
        try:
            focused = self.edit.hasFocus() or self.visible()
            if not self.rows or not show or not focused or not self.edit.isVisible():
                self.hide()
                return
            w = max(self.edit.width(), self.min_width)
            self.comp.complete(QRect(0, 0, w, self.edit.height()))
        except RuntimeError:
            pass

    def _activated(self, index) -> None:
        try:
            i = index.data(R_ROW)
            row = self.rows[int(i)]
        except (TypeError, ValueError, IndexError, RuntimeError):
            return
        if not row.enabled:
            return
        QTimer.singleShot(0, lambda r=row: self._pick(r))

    def _pick(self, row) -> None:
        try:
            self.on_pick(row)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.suggest_popup:pick", e)
