"""In ảnh thực địa đang xem — nút “In ảnh…” trong khung Ảnh thực địa.

Hộp xem trước của Qt (chọn máy in, khổ giấy, hướng giấy; in ra PDF bằng “Microsoft Print to PDF”) thêm hai điều khiển
như hộp in ảnh của Windows: Vừa trang (giữ trọn ảnh) / Lấp đầy trang (cắt mép), và dòng chú thích dưới ảnh (tên ảnh,
giờ chụp, lô, xã, hướng chụp, ghi chú). Hướng giấy mặc định theo ảnh (ảnh ngang → giấy ngang); ảnh xoay theo EXIF như
khi xem.
"""
from __future__ import annotations

import os

from qgis.PyQt.QtCore import QRect, QRectF, QSize, Qt
from qgis.PyQt.QtGui import QFont, QFontMetrics, QImage, QPageLayout, QPageSize, QPainter
from qgis.PyQt.QtWidgets import QComboBox, QToolBar

from .. import settings as S
from ..compat import ival
from ..core import photos as P
from ..core.log import note as _log_note
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QLabel as _td_QLabel

TITLE = "In ảnh — Forest and Parcel Toolkit"
PAPERS = {"A4": QPageSize.PageSizeId.A4, "A3": QPageSize.PageSizeId.A3, "A5": QPageSize.PageSizeId.A5,
          "Letter": QPageSize.PageSizeId.Letter}
DEFAULT = {"mode": "fit", "caption": True, "paper": "A4"}


def opts() -> dict:
    o = dict(DEFAULT)
    try:
        got = S.json_get("photo_print", {}) or {}
        if isinstance(got, dict):
            o.update({k: got[k] for k in DEFAULT if k in got})
    except Exception as e:  # noqa: BLE001
        _log_note("ui.photo_print:opts", e)
    return o


def save_opts(o: dict) -> None:
    try:
        S.json_put("photo_print", {k: o.get(k, DEFAULT[k]) for k in DEFAULT})
    except Exception as e:  # noqa: BLE001
        _log_note("ui.photo_print:save_opts", e)


def load_image(path: str) -> QImage:
    """Ảnh đã xoay theo EXIF (như khung xem). QImage rỗng nếu không đọc được."""
    return P.load_image(path)


def _val(f, name: str):
    try:
        v = f[name]
    except (KeyError, IndexError):
        return None
    try:
        if v is None or (hasattr(v, "isNull") and v.isNull()):
            return None
    except TypeError:
        pass
    return v


def caption_of(f, with_note: bool = True) -> str:
    """Dòng chú thích: tên ảnh · giờ chụp · lô · xã · hướng chụp (+ ghi chú)."""
    parts = []
    for name, fmt in (("ten_anh", "{}"), ("thoi_gian", "{}"), ("lo", "lô {}"), ("xa", "{}")):
        v = _val(f, name)
        if v not in (None, ""):
            parts.append(fmt.format(v))
    h = _val(f, "huong")
    if h is not None:
        try:
            parts.append(f"hướng {float(h):.0f}°")
        except (TypeError, ValueError):
            pass
    text = " · ".join(str(p) for p in parts)
    note = _val(f, "ghi_chu") if with_note else None
    if note:
        text += ("\n" if text else "") + str(note).strip()
    return text


def orientation_for(img: QImage, how: str = "auto"):
    if how == "landscape" or (how == "auto" and not img.isNull() and img.width() > img.height()):
        return QPageLayout.Orientation.Landscape
    return QPageLayout.Orientation.Portrait


def render(painter: QPainter, rect: QRect, img: QImage, caption: str = "", mode: str = "fit") -> QRectF:
    """Vẽ ảnh vào vùng in `rect` (đơn vị điểm ảnh của thiết bị): vừa trang (giữ trọn ảnh, căn giữa) hoặc lấp đầy (cắt
    mép); chú thích căn giữa dưới ảnh. Trả khung ảnh đã vẽ."""
    cap_h = 0
    font = QFont("Arial")
    font.setPointSizeF(10.0)
    if caption:
        fm = QFontMetrics(font, painter.device())
        lines = max(1, caption.count("\n") + 1)
        wrap = fm.boundingRect(QRect(0, 0, max(1, rect.width()), 100000),
                               ival(Qt.AlignmentFlag.AlignHCenter) | ival(Qt.TextFlag.TextWordWrap), caption)
        cap_h = max(wrap.height(), fm.height() * lines) + int(fm.height() * 0.8)
    area = QRect(rect.x(), rect.y(), rect.width(), max(1, rect.height() - cap_h))
    drawn = QRectF()
    cap_rect = QRect(rect.x(), area.bottom() + 1, rect.width(), cap_h)
    cap_align = Qt.AlignmentFlag.AlignBottom
    if not img.isNull() and img.width() > 0 and img.height() > 0:
        sx, sy = area.width() / img.width(), area.height() / img.height()
        k = max(sx, sy) if mode == "fill" else min(sx, sy)
        w, h = img.width() * k, img.height() * k
        if mode == "fill":
            drawn = QRectF(area.x() + (area.width() - w) / 2.0, area.y() + (area.height() - h) / 2.0, w, h)
        else:                       # vừa trang: ảnh + chú thích thành một khối căn giữa trang, chú thích sát dưới ảnh
            top = rect.y() + (rect.height() - (h + cap_h)) / 2.0
            drawn = QRectF(area.x() + (area.width() - w) / 2.0, top, w, h)
            cap_rect = QRect(rect.x(), int(drawn.bottom()) + 1, rect.width(), cap_h)
            cap_align = Qt.AlignmentFlag.AlignTop
        src = img
        # ảnh lớn hơn nhiều so với chỗ in: thu nhỏ trước (tệp PDF / lệnh in nhẹ, nét như nhau)
        if k < 0.5:
            src = img.scaled(QSize(max(1, int(w)), max(1, int(h))), Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setClipRect(area)
        painter.drawImage(drawn, src)
        painter.restore()
    if caption:
        painter.save()
        painter.setFont(font)
        painter.drawText(cap_rect.adjusted(0, int(cap_h * 0.15) if cap_align == Qt.AlignmentFlag.AlignTop else 0, 0, 0),
                         ival(Qt.AlignmentFlag.AlignHCenter) | ival(cap_align) | ival(Qt.TextFlag.TextWordWrap),
                         caption)
        painter.restore()
    return drawn


def _printer(img: QImage, o: dict, orientation: str = "auto"):
    from qgis.PyQt.QtPrintSupport import QPrinter

    p = QPrinter(QPrinter.PrinterMode.HighResolution)
    p.setPageSize(QPageSize(PAPERS.get(o.get("paper"), QPageSize.PageSizeId.A4)))
    p.setPageOrientation(orientation_for(img, orientation))
    p.setDocName(TITLE)
    return p


def paint_on(printer, img: QImage, caption: str, mode: str) -> bool:
    painter = QPainter()
    if not painter.begin(printer):
        return False
    try:
        render(painter, painter.viewport(), img, caption, mode)
    finally:
        painter.end()
    return True


def print_pdf(img_path: str, out_pdf: str, caption: str = "", mode: str = "fit", paper: str = "A4",
              orientation: str = "auto") -> bool:
    """In ảnh ra tệp PDF (không hỏi) — dùng cho kiểm thử / in hàng loạt."""
    from qgis.PyQt.QtPrintSupport import QPrinter

    img = load_image(img_path)
    if img.isNull():
        return False
    pr = _printer(img, {"paper": paper}, orientation)
    pr.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    pr.setOutputFileName(out_pdf)
    return paint_on(pr, img, caption, mode) and os.path.isfile(out_pdf)


def preview_dialog(parent, img_path: str, caption: str):
    """Hộp xem trước & in: (hộp, máy in, trạng thái) — chưa hiện. Thanh công cụ có thêm Vừa trang / Lấp đầy và Chú
    thích; đổi là xem trước vẽ lại ngay."""
    from qgis.PyQt.QtPrintSupport import QPrintPreviewDialog

    img = load_image(img_path)
    o = opts()
    state = {"mode": o["mode"], "caption": bool(o["caption"]), "img": img, "text": caption}
    printer = _printer(img, o)
    dlg = QPrintPreviewDialog(printer, parent)
    dlg.setWindowTitle(f"{TITLE} · {os.path.basename(img_path)}")
    dlg.paintRequested.connect(lambda pr: paint_on(pr, state["img"], state["text"] if state["caption"] else "",
                                                   state["mode"]))
    bar = dlg.findChild(QToolBar)
    if bar is not None:
        bar.addSeparator()
        bar.addWidget(_td_QLabel(" Đặt ảnh: "))
        cb = QComboBox()
        cb.addItem("Vừa trang (giữ trọn ảnh)", "fit")
        cb.addItem("Lấp đầy trang (cắt mép)", "fill")
        cb.setCurrentIndex(max(0, cb.findData(state["mode"])))
        bar.addWidget(cb)
        chk = _td_QCheckBox("Chú thích dưới ảnh")
        chk.setChecked(state["caption"])
        bar.addWidget(chk)

        def changed(*_a):
            state["mode"] = cb.currentData()
            state["caption"] = chk.isChecked()
            save_opts({"mode": state["mode"], "caption": state["caption"],
                       "paper": next((k for k, v in PAPERS.items() if QPageSize(v).id() == printer.pageLayout()
                                      .pageSize().id()), o["paper"])})
            from qgis.PyQt.QtPrintSupport import QPrintPreviewWidget

            w = dlg.findChild(QPrintPreviewWidget)
            if w is not None:
                w.updatePreview()

        cb.currentIndexChanged.connect(changed)
        chk.toggled.connect(changed)
        state["controls"] = (cb, chk)
    return dlg, printer, state


def print_feature(parent, f, allow=P.may_open) -> bool:
    """Nút “In ảnh…”: xem trước rồi in ảnh của đối tượng f (lớp ảnh thực địa). allow(path): may the path be touched
    (photos.may_open; by itself it refuses photos on other computers)."""
    path = str(_val(f, "duong_dan") or "")
    if not path or not allow(path) or not os.path.isfile(path):
        return False
    dlg, _printer_, _state = preview_dialog(parent, path, caption_of(f))
    from . import fit

    try:                                 # hộp của Qt: không bọc lại bố cục (fit.prepare) — chỉ đặt cỡ vừa màn hình
        avail = fit.screen_rect(dlg)
        dlg.resize(int(avail.width() * 0.8), int(avail.height() * 0.85))
    except Exception as e:  # noqa: BLE001
        _log_note("ui.photo_print:print_feature", e)
    fit._m(dlg, "exec") if hasattr(type(dlg), "exec") else fit._m(dlg, "exec_")
    return True
