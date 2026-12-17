"""Hộp thoại vừa màn hình: có nút thu nhỏ / phóng to, kéo co lại được, nội dung dài cuộn dọc trong hộp,
hàng nút lệnh (Xuất, Đóng…) luôn thấy ở đáy; kích thước và vị trí ban đầu nằm gọn trong vùng màn hình (không lấp
dưới thanh tác vụ Windows).

Gọi `prepare(dlg)` ngay trước show() / exec(); gọi nhiều lần cũng chỉ làm một lần."""
from __future__ import annotations

from qgis.PyQt.QtCore import QPoint, QRect, QSize, Qt
from qgis.PyQt.QtGui import QCursor, QGuiApplication
from qgis.PyQt.QtWidgets import (
    QAbstractButton,
    QBoxLayout,
    QDialogButtonBox,
    QFrame,
    QLabel,
    QProgressBar,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

PROP = "td_fit"


def _m(w, name: str, *args):
    """Gọi hàm Qt của cửa sổ qua LỚP của nó, không qua thuộc tính đối tượng: hộp có ô đặt tên trùng hàm Qt (vd
    self.size = ô cỡ chữ) vẫn đo / đặt cỡ đúng — 1.16.1 lỗi “'QDoubleSpinBox' object is not callable” khi mở Nhãn thông
    minh vì thế."""
    return getattr(type(w), name)(w, *args)


MAX_FRAC = 0.92  # hộp mở ra tối đa 92% vùng màn hình dùng được
WRAP_FRAC = 0.62  # cao hơn 62% màn hình (hoặc không co được) → nội dung cho vào vùng cuộn


def screen_rect(w) -> QRect:
    """Vùng dùng được (trừ thanh tác vụ) của màn hình chứa cửa sổ cha / con trỏ chuột."""
    scr = None
    p = _m(w, "parentWidget") if w is not None else None
    for cand in (p, w):
        if cand is not None and hasattr(type(cand), "screen"):
            try:
                s = _m(_m(cand, "window"), "screen")
                if s is not None:
                    scr = s
                    break
            except RuntimeError:
                pass
    if scr is None:
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
    return scr.availableGeometry() if scr is not None else QRect(0, 0, 1280, 720)


def _is_bottom(kind: str, obj) -> bool:
    """Hàng nút / thanh tiến độ / dòng trạng thái ở cuối hộp: để ngoài vùng cuộn cho luôn thấy."""
    if kind == "w":   # khung “ⓘ Giải thích” (nhãn chữ dài đã thu) cũng là một dòng chữ cuối hộp
        return isinstance(obj, (QDialogButtonBox, QProgressBar, QAbstractButton, QLabel)) or \
            obj.objectName() == "td_explain"
    if kind == "l":
        for i in range(obj.count()):
            x = obj.itemAt(i).widget()
            if isinstance(x, (QAbstractButton, QDialogButtonBox)):
                return True
    return False


def _take_all(lay) -> list:
    """Gỡ mọi mục của lớp sắp xếp: [(loại, đối tượng, stretch, căn lề)].

    Ô (widget) gỡ bằng removeWidget để mục cũ bị xóa ngay: mục mới tạo khi thêm lại mới là mục Qt cập nhật bộ nhớ
    đệm cỡ (heightForWidth) — giữ mục cũ thì nhãn nhiều dòng đổi chữ sau đó vẫn mang chiều cao cũ, bị cắt dòng."""
    out = []
    while lay.count():
        st = lay.stretch(0)
        it = lay.itemAt(0)
        al = it.alignment()
        w, sub = it.widget(), it.layout()
        if w is not None:
            lay.removeWidget(w)
            out.append(("w", w, st, al))
        elif sub is not None:
            lay.takeAt(0)
            out.append(("l", sub, st, al))
        else:
            out.append(("i", lay.takeAt(0), st, al))
    return out


def scroll_wrap(dlg) -> QScrollArea | None:
    """Đưa phần thân hộp (lớp sắp xếp dọc trên cùng) vào vùng cuộn; giữ các hàng cuối (nút, tiến độ, trạng thái)
    bên ngoài. Trả vùng cuộn, None nếu không làm được (lớp trên cùng không phải QVBoxLayout)."""
    lay = _m(dlg, "layout")
    if not isinstance(lay, QBoxLayout) or lay.direction() != QBoxLayout.Direction.TopToBottom or lay.count() < 2:
        return None
    items = _take_all(lay)
    keep = 0
    for kind, obj, _st, _al in reversed(items):  # tối đa 4 hàng cuối là nút / tiến độ / trạng thái
        if keep >= 4 or not _is_bottom(kind, obj):
            break
        keep += 1
    if keep == len(items):  # cả hộp toàn nút: không cần cuộn
        keep = 1
    body, tail = items[:len(items) - keep], items[len(items) - keep:]
    inner = QWidget()
    il = QVBoxLayout(inner)
    m = lay.contentsMargins()
    il.setContentsMargins(0, 0, 0, 0)
    il.setSpacing(lay.spacing())
    for e in body:
        _readd(il, *e)
    sa = QScrollArea()
    sa.setObjectName("td_fit_scroll")
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.Shape.NoFrame)
    sa.setWidget(inner)
    lay.setContentsMargins(m)
    lay.addWidget(sa, 1)
    for e in tail:
        _readd(lay, *e)
    return sa


def _readd(layout, kind: str, obj, stretch: int, align) -> None:
    if kind == "w":
        layout.addWidget(obj, stretch, align)
    elif kind == "l":
        layout.addLayout(obj, stretch)
    elif obj is not None and obj.spacerItem() is not None:
        layout.addItem(obj)


def prepare(dlg, modal: bool = False) -> None:
    """Nút thu nhỏ / phóng to; nội dung cuộn khi hộp lớn so với màn hình; cỡ và vị trí vừa màn hình."""
    try:
        if _m(dlg, "property", PROP):
            return
        _m(dlg, "setProperty", PROP, True)
    except RuntimeError:
        return
    try:  # giao diện tiếng Anh — dịch nhãn, nút, nhóm, thẻ trước khi đo cỡ
        from .. import i18n as _i18n

        if _i18n.ui_lang() != "vi":
            _i18n.apply_widget(dlg)
    except Exception as e:  # noqa: BLE001
        from ..core.log import note as _log_note

        _log_note("ui.fit:i18n", e)
    try:  # (G3, G4): tiêu đề “X — Forest and Parcel Toolkit”, chữ nút Việt, nút “?” + F1, “ⓘ Giải thích” cho chữ dài
        from .dlg450 import standardize

        standardize(dlg)
    except Exception as e:  # noqa: BLE001
        from ..core.log import note as _log_note

        _log_note("ui.fit:dlg450", e)
    flags = _m(dlg, "windowFlags") | Qt.WindowType.WindowMaximizeButtonHint | Qt.WindowType.WindowCloseButtonHint
    if not modal:  # hộp chặn QGIS mà thu nhỏ xuống thì dễ tưởng QGIS bị treo: chỉ cho phóng to
        flags |= Qt.WindowType.WindowMinimizeButtonHint
    flags &= ~Qt.WindowType.WindowContextHelpButtonHint
    _m(dlg, "setWindowFlags", flags)
    avail = screen_rect(dlg)
    lay = _m(dlg, "layout")
    if lay is not None:
        lay.activate()
    hint = _m(dlg, "sizeHint")
    natural = _m(dlg, "size") if _m(dlg, "testAttribute", Qt.WidgetAttribute.WA_Resized) else hint
    natural = natural.expandedTo(hint)
    mins = _m(dlg, "minimumSizeHint")
    has_scroll = bool(_m(dlg, "findChildren", QScrollArea))
    big = mins.height() > avail.height() * WRAP_FRAC or mins.width() > avail.width() * MAX_FRAC
    if big and (not has_scroll or mins.height() > avail.height() * MAX_FRAC) and scroll_wrap(dlg) is not None:
        _m(dlg, "setMinimumSize", 0, 0)  # cỡ tối thiểu cũ (cả thân hộp) không còn ràng buộc
        lay = _m(dlg, "layout")
        lay.invalidate()
        lay.activate()
    cap = _cap(avail)
    size = natural.boundedTo(cap).expandedTo(QSize(min(360, cap.width()), min(240, cap.height())))
    size = size.expandedTo(_m(dlg, "minimumSizeHint").boundedTo(cap))
    _m(dlg, "resize", size)
    # giữa cửa sổ cha (hoặc giữa màn hình), rồi kéo vào trong vùng màn hình dùng được
    p = _m(dlg, "parentWidget")
    center = _m(_m(p, "window"), "frameGeometry").center() if p is not None else avail.center()
    _place(dlg, center, avail)


def _cap(avail: QRect) -> QSize:
    return QSize(int(avail.width() * MAX_FRAC), int(avail.height() * MAX_FRAC))


def _place(w, center: QPoint, avail: QRect) -> None:
    """Đặt cửa sổ quanh `center`, kéo vào trong vùng dùng được (chừa thanh tiêu đề ~30 px)."""
    size = _m(w, "size")
    x = min(max(avail.left(), center.x() - size.width() // 2), avail.right() - size.width())
    y = min(max(avail.top(), center.y() - size.height() // 2), avail.bottom() - size.height() - 30)
    _m(w, "move", QPoint(max(avail.left(), x), max(avail.top(), y)))


def clamp_window(w) -> None:
    """Cửa sổ riêng (khung ảnh / tách lô tách ra): to hơn màn hình thì thu lại, nằm ngoài thì kéo vào."""
    try:
        g = _m(w, "frameGeometry")
        scr = QGuiApplication.screenAt(g.center()) or QGuiApplication.primaryScreen()
        if scr is None:
            return
        avail = scr.availableGeometry()
        cap = QSize(avail.width(), avail.height() - 30)
        cur = _m(w, "size")
        if cur.width() > cap.width() or cur.height() > cap.height():
            _m(w, "resize", cur.boundedTo(_cap(avail)))
        g = _m(w, "frameGeometry")
        inside = avail.contains(g.topLeft()) and g.right() <= avail.right() and g.bottom() <= avail.bottom() + 1
        if not inside:
            _place(w, g.center() if QGuiApplication.screenAt(g.center()) is not None else avail.center(), avail)
    except RuntimeError:
        pass


def show(dlg) -> None:
    prepare(dlg)
    _m(dlg, "show")
    _m(dlg, "raise_")


def exec_modal(dlg) -> int:
    prepare(dlg, modal=True)
    return _m(dlg, "exec") if hasattr(type(dlg), "exec") else _m(dlg, "exec_")
