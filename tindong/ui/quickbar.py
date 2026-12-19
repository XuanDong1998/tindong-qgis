"""Thanh nhanh trên bản đồ — hai ô làm hằng ngày ở một góc khung bản đồ.

- TỚI TỌA ĐỘ (cũng là lệnh “Nhảy tới tọa độ…”): hệ tọa độ chọn được — Tự nhận (dán chuỗi bất kỳ), độ thập phân,
  độ-phút-giây, VN-2000 (kinh tuyến trục tự chọn hoặc chọn tay), UTM (mọi múi), MGRS, hệ của dự án, hệ bất kỳ (EPSG…);
  kiểu nhập một ô (dán) hoặc hai ô với thứ tự đổi được (nút ⇅); ghim tạm / thêm điểm vào lớp “Điểm nhảy tới”; lịch sử.
  Chuỗi đọc được nhiều cách (vĩ độ trước hay kinh độ trước, X / Y đảo…): danh sách cách hiểu hiện ngay dưới ô.
- TÌM LÔ / ĐỐI TƯỢNG trên mọi lớp, gợi ý khi gõ như Google Maps: lịch sử khi bấm vào ô trống, gợi ý xếp theo độ khớp
  (mã lô, tên lô, số thửa, chủ… trước), gõ tọa độ vào ô tìm cũng được; Enter hoặc bấm một gợi ý để phóng tới.
Nút tròn: thu gọn / mở; nút ⋯: hiện / ẩn từng ô, kiểu nhập, vị trí, cài đặt; nút ×: ẩn thanh. Plugin không đặt phím tắt
(muốn gán phím: QGIS ▸ Cài đặt ▸ Phím tắt). Chỉ là giao diện: không lưu gì ngoài cài đặt và lịch sử của chính thanh."""
from __future__ import annotations

import math
import os
from dataclasses import dataclass

from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsPointXY, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QEvent, QSize, Qt, QTimer
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import (QActionGroup, QComboBox, QFrame, QHBoxLayout, QLineEdit, QToolButton, QVBoxLayout,
                                 QWidget)

from .. import i18n as I18N
from .. import settings as S
from ..core import suggest as SG
from ..core.log import note as _log_note
from ..i18n.qtx import QAction as _td_QAction, QLabel as _td_QLabel, QMenu as _td_QMenu
from ..i18n.qtx import QPushButton as _td_QPushButton, QToolButton as _td_QToolButton
from ..i18n.qtx import tbar as _tdbar
from .suggest_popup import Row, SuggestPopup

APP = "Forest and Parcel Toolkit"
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICONS = os.path.join(HERE, "icons")
POSITIONS = (("tl", "Trên, trái"), ("tr", "Trên, phải"), ("bl", "Dưới, trái"), ("br", "Dưới, phải"))
# (mã, tên ngắn trên thanh, tên đầy đủ khi trỏ chuột)
SYSTEMS = (("auto", "Tự nhận", "Tự nhận: dán chuỗi tọa độ bất kỳ — độ thập phân, độ-phút-giây, VN-2000 X Y, UTM, MGRS"),
           ("wgs", "Độ", "WGS 84 — độ thập phân (vĩ độ, kinh độ)"),
           ("dms", "Độ-phút-giây", "WGS 84 — độ-phút-giây, ví dụ 21°02′04″N 105°51′04″E"),
           ("vn2000", "VN-2000",
            "VN-2000 TM-3: X (Bắc), Y (Đông), mét — kinh tuyến trục theo dự án, theo tỉnh hoặc chọn tay"),
           ("utm", "UTM", "UTM (WGS 84): Đông (E), Bắc (N), mét — chọn múi ở nút bên cạnh"),
           ("mgrs", "MGRS", "Lưới MGRS, ví dụ 48QWJ 88123 25456"),
           ("proj", "Hệ của dự án", "Hệ tọa độ của dự án (project) đang mở"),
           ("crs", "Hệ khác…", "Một hệ tọa độ bất kỳ (EPSG…) — chọn ở nút bên cạnh"))
INPUTS = (("auto", "Tự động — Tự nhận, MGRS: một ô; hệ khác: hai ô"), ("one", "Luôn một ô (dán chuỗi tọa độ)"),
          ("two", "Luôn hai ô (X, Y)"))
# thứ tự hai ô theo hệ: (mã, tên) — mã đầu là mặc định
ORDERS = {"geo": (("latlon", "Vĩ độ trước, kinh độ sau (21,0345 105,8512)"),
                  ("lonlat", "Kinh độ trước, vĩ độ sau (105,8512 21,0345)")),
          "vn2000": (("ne", "X (Bắc) trước, Y (Đông) sau — như hồ sơ địa chính"),
                     ("en", "Y (Đông) trước, X (Bắc) sau")),
          "proj": (("en", "X (Đông) trước, Y (Bắc) sau"), ("ne", "Y (Bắc) trước, X (Đông) sau"))}
PIN_MODES = (("pin", "Ghim tạm (nút Xóa để bỏ)"), ("layer", "Thêm điểm vào lớp “Điểm nhảy tới”"),
             ("none", "Không ghim"))
SCALES = ((0, "Giữ tỷ lệ đang xem"), (1000, "1:1.000"), (2000, "1:2.000"), (5000, "1:5.000"), (10000, "1:10.000"),
          (25000, "1:25.000"), (50000, "1:50.000"))
SCOPES = (("visible", "Các lớp đang bật"), ("all", "Mọi lớp vector"), ("active", "Lớp đang chọn"))
JUMP_LAYER = "Điểm nhảy tới"

QSS = """
QFrame#tdqb_panel { background: rgba(250, 251, 252, 240); border: 1px solid #b0bec5; border-radius: 7px; }
QFrame#tdqb_panel QLabel { color: #263238; background: transparent; }
QFrame#tdqb_sep { color: #cfd8dc; }
QToolButton#tdqb_btn { border: 1px solid transparent; border-radius: 4px; padding: 2px; background: transparent; }
QToolButton#tdqb_btn:hover { background: #eceff1; border-color: #b0bec5; }
QToolButton#tdqb_btn:checked { background: #dcedc8; border-color: #8bc34a; }
QToolButton#tdqb_opt { border: 1px solid #cfd8dc; border-radius: 3px; padding: 1px 4px; background: #ffffff;
                       color: #37474f; }
QToolButton#tdqb_opt:hover { background: #eceff1; }
QToolButton#tdqb_opt::menu-indicator { image: none; width: 0px; }
QToolButton#tdqb_round { border: 1px solid #90a4ae; border-radius: 12px; background: rgba(255, 255, 255, 235); }
QToolButton#tdqb_round:hover { background: #eceff1; }
QLineEdit#tdqb_edit { border: 1px solid #b0bec5; border-radius: 3px; padding: 2px 4px; background: #ffffff;
                      color: #263238; }
QLineEdit#tdqb_edit:focus { border-color: #1f6b3a; }
QComboBox#tdqb_sys { padding: 1px 4px; }
QPushButton#tdqb_go { background: #1f6b3a; color: #ffffff; border: 0; border-radius: 3px; padding: 3px 12px;
                      font-weight: bold; }
QPushButton#tdqb_go:hover { background: #2e7d32; }
"""


def icon(name: str) -> QIcon:
    return QIcon(os.path.join(ICONS, name + ".svg"))


def _btn(name: str, tip: str, checkable: bool = False) -> QToolButton:
    b = _td_QToolButton()
    b.setObjectName("tdqb_btn")
    b.setIcon(icon(name))
    b.setIconSize(QSize(20, 20))
    b.setToolTip(tip)
    b.setAutoRaise(True)
    b.setCheckable(checkable)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return b


def _sep() -> QFrame:
    f = QFrame()
    f.setObjectName("tdqb_sep")
    f.setFrameShape(QFrame.Shape.VLine)
    f.setFrameShadow(QFrame.Shadow.Plain)
    return f


def _geo_icon(geom: int) -> QIcon:
    return icon({0: "qb_point", 1: "qb_line", 2: "qb_poly"}.get(geom, "qb_find"))


# ------------------------------------------------------------------------------------------------ cài đặt của thanh
def migrate() -> None:
    """Cài đặt của bản trước (thanh nhiều mục): UTM 48N / 49N thành hệ UTM + múi."""
    v = str(S.opt("qb_goto_sys") or "auto")
    if v in ("utm48", "utm49"):
        S.set_opt("qb_goto_sys", "utm")
        S.set_opt("qb_goto_utm", "48N" if v == "utm48" else "49N")


def system() -> str:
    v = str(S.opt("qb_goto_sys") or "auto")
    return v if v in dict((c, n) for c, n, _f in SYSTEMS) else "auto"


def order_group(sys_code: str, crs=None) -> str:
    if sys_code in ("wgs", "dms"):
        return "geo"
    if sys_code == "vn2000":
        return "vn2000"
    if sys_code in ("proj", "crs") and crs is not None and crs.isValid() and crs.isGeographic():
        return "geo"
    return "proj"


def order_of(group: str) -> str:
    d = S.json_get("qb_goto_order", {}) or {}
    v = d.get(group) if isinstance(d, dict) else None
    codes = [c for c, _n in ORDERS[group]]
    return v if v in codes else codes[0]


def set_order(group: str, code: str) -> None:
    d = S.json_get("qb_goto_order", {}) or {}
    if not isinstance(d, dict):
        d = {}
    d[group] = code
    S.json_put("qb_goto_order", d)


def two_boxes(sys_code: str) -> bool:
    mode = str(S.opt("qb_goto_input") or "auto")
    if sys_code == "mgrs":
        return False
    if mode == "one":
        return False
    if mode == "two":
        return True
    return sys_code != "auto"


def chosen_crs():
    a = str(S.opt("qb_goto_crs") or "")
    crs = QgsCoordinateReferenceSystem(a) if a else QgsCoordinateReferenceSystem()
    return crs if crs.isValid() else None


def _to_wgs_from(crs, x: float, y: float) -> tuple:
    t = QgsCoordinateTransform(crs, QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
    p = t.transform(QgsPointXY(x, y))
    return p.y(), p.x()


@dataclass
class Cand:
    lat: float
    lon: float
    title: str
    sub: str = ""


def _nums(s: str) -> list:
    from ..core import coords as C

    try:
        return C.parse_number(s)
    except Exception:  # noqa: BLE001
        return []


def _two_numbers(text: str) -> list:
    """[(a, b)] cách hiểu hai số trong chuỗi (theo thứ tự gõ)."""
    from ..core import coords as C

    import re

    nums = C.numbers_in(re.sub(r"(?<=\d),\s+(?=\d)", " ; ", text or ""))
    if len(nums) < 2:
        return []
    out = []
    for a in nums[0][1]:
        for b in nums[1][1]:
            out.append((a, b))
    return out


def _fmt(v: float, d: int, strip: bool = False) -> str:
    return I18N.num(v, d, strip=strip)


def _latlon_sub(lat: float, lon: float) -> str:
    return f"→ {_fmt(lat, 6)} · {_fmt(lon, 6)}"


class QuickBar(QWidget):
    def __init__(self, iface, hub):
        canvas = iface.mapCanvas()
        super().__init__(canvas)
        migrate()
        self.setObjectName("tdqb_bar")
        self.iface = iface
        self.hub = hub
        self.canvas = canvas
        self.pins: list = []
        self.last_point = None           # (vĩ độ, kinh độ, chuỗi) lần tới gần nhất
        self.sg = SG.Suggester()
        self._sg_layers: list = []
        self._sg_query = ""
        self._watched: dict = {}         # mã lớp → lớp (đã nối tín hiệu đổi dữ liệu)
        self.g_x = self.g_y = self.f_ed = None
        self.g_pop = self.f_pop = None
        self.setStyleSheet(QSS)
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(4)
        self.round = _td_QToolButton()
        self.round.setObjectName("tdqb_round")
        self.round.setFixedSize(24, 24)
        self.round.setIconSize(QSize(16, 16))
        self.round.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.round.clicked.connect(lambda _c=False: self.set_collapsed(not self.collapsed()))
        self.panel = QFrame(self)
        self.panel.setObjectName("tdqb_panel")
        self.rows = QVBoxLayout(self.panel)
        self.rows.setContentsMargins(6, 3, 4, 3)
        self.rows.setSpacing(2)
        self.parts: list = []
        self.build_timer = QTimer(self)
        self.build_timer.setInterval(15)
        self.build_timer.timeout.connect(self._build_tick)
        canvas.installEventFilter(self)
        p = QgsProject.instance()
        p.layersWillBeRemoved.connect(self._layers_removed)
        p.cleared.connect(self._project_cleared)
        self.rebuild()
        I18N.track(self)
        fn = self._lang_changed
        I18N.on_change(fn)
        self.destroyed.connect(lambda *_a, fn=fn: I18N.off_change(fn))

    # ------------------------------------------------------------------------------------------ trạng thái
    @staticmethod
    def collapsed() -> bool:
        return bool(S.opt("qb_collapsed"))

    def set_collapsed(self, on: bool) -> None:
        S.set_opt("qb_collapsed", bool(on))
        self._arrange()

    def _pos(self) -> str:
        v = str(S.opt("qb_pos") or "tl")
        return v if v in dict(POSITIONS) else "tl"

    def set_pos(self, code: str) -> None:
        S.set_opt("qb_pos", code)
        self._arrange()

    # ------------------------------------------------------------------------------------------ dựng thanh
    def rebuild(self) -> None:
        for pop in (self.g_pop, self.f_pop):
            if pop is not None:
                pop.hide()
        self._clear_rows()
        for w, _is_item in self.parts:
            w.deleteLater()
        self.parts = []
        self.g_x = self.g_y = self.f_ed = None
        self.g_pop = self.f_pop = None
        if S.opt("qb_show_goto"):
            try:
                self.parts.append((self._goto(), True))
            except Exception as e:  # noqa: BLE001 — một ô lỗi không làm mất cả thanh
                _log_note("ui.quickbar:build/goto", e)
        if S.opt("qb_show_find"):
            try:
                self.parts.append((self._find(), True))
            except Exception as e:  # noqa: BLE001
                _log_note("ui.quickbar:build/find", e)
        tail = QWidget(self.panel)
        th = QHBoxLayout(tail)
        th.setContentsMargins(0, 0, 0, 0)
        th.setSpacing(1)
        more = _btn("qb_more", "Hiện / ẩn từng ô, kiểu nhập tọa độ, vị trí thanh, cài đặt")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        mm = _td_QMenu(more)
        mm.aboutToShow.connect(lambda m=mm: self._fill_more(m))
        more.setMenu(mm)
        th.addWidget(more)
        close = _btn("qb_close", f"Ẩn thanh nhanh (bật lại: menu {APP} ▸ Lớp bản đồ ▸ Thanh nhanh trên bản đồ)")
        close.clicked.connect(lambda _c=False: self.hub.set_quickbar(False, say=True) if self.hub is not None
                              else self.hide())
        th.addWidget(close)
        self.parts.append((tail, False))
        I18N.apply_widget(self)
        if self.g_x is not None:
            self._goto_mode(relayout=False)
        self._arrange()

    def _clear_rows(self) -> None:
        while self.rows.count():
            it = self.rows.takeAt(0)
            lay = it.layout()
            if lay is None:
                continue
            while lay.count():
                sub = lay.takeAt(0)
                w = sub.widget()
                if w is not None and w.objectName() == "tdqb_sep":
                    w.deleteLater()
            lay.deleteLater()

    def _fit(self, avail: int) -> None:
        """Khung bản đồ hẹp: thu ô nhập lại (đến mức tối thiểu) để mỗi ô vừa một hàng."""
        if self.g_x is not None:
            two = two_boxes(self.g_sys.currentData() or "auto")
            self.g_x.setFixedWidth(118 if two else 270)
            self.g_y.setFixedWidth(118)
            w = self.g_x.parentWidget()
            extra = w.sizeHint().width() - avail if w is not None else 0
            if extra > 0:
                if two:
                    cut = (extra + 1) // 2
                    self.g_x.setFixedWidth(max(72, 118 - cut))
                    self.g_y.setFixedWidth(max(72, 118 - cut))
                else:
                    self.g_x.setFixedWidth(max(130, 270 - extra))
        if self.f_ed is not None:
            self.f_ed.setFixedWidth(230)
            w = self.f_ed.parentWidget()
            extra = w.sizeHint().width() - avail if w is not None else 0
            if extra > 0:
                self.f_ed.setFixedWidth(max(130, 230 - extra))

    def _flow(self) -> None:
        """Xếp các ô thành một hay nhiều hàng vừa bề ngang khung bản đồ."""
        self._clear_rows()
        try:
            avail = self.canvas.viewport().width() - 16 - 30 - 12
        except RuntimeError:
            return
        self._fit(avail)
        row, used = None, 0
        for w, is_item in self.parts:
            ww = w.sizeHint().width()
            need = ww + (9 if used else 0)
            if row is None or (used and used + need > avail):
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(3)
                self.rows.addLayout(row)
                used = 0
                need = ww
            elif used and is_item:
                row.addWidget(_sep())
            row.addWidget(w)
            w.show()
            used += need
        if row is not None:
            row.addStretch(1)

    def _arrange(self) -> None:
        self._flow()
        right = self._pos() in ("tr", "br")
        self.lay.removeWidget(self.round)
        self.lay.removeWidget(self.panel)
        if right:
            self.lay.addWidget(self.panel)
            self.lay.addWidget(self.round, 0, Qt.AlignmentFlag.AlignTop)
        else:
            self.lay.addWidget(self.round, 0, Qt.AlignmentFlag.AlignTop)
            self.lay.addWidget(self.panel)
        col = self.collapsed()
        self.panel.setVisible(not col)
        self.round.setIcon(icon(("qb_fold" if right else "qb_open") if col else ("qb_open" if right else "qb_fold")))
        self.round.setToolTip(I18N.tr("Mở thanh nhanh" if col else "Thu gọn thanh nhanh"))
        self.adjustSize()
        self._place()
        self.raise_()

    def _place(self) -> None:
        try:
            vp = self.canvas.viewport().geometry()
        except RuntimeError:
            return
        m = 8
        self.adjustSize()
        sz = self.sizeHint()
        w, h = sz.width(), sz.height()
        self.resize(w, h)
        pos = self._pos()
        x = vp.left() + m if pos in ("tl", "bl") else vp.right() - w - m
        y = vp.top() + m if pos in ("tl", "tr") else vp.bottom() - h - m
        self.move(max(0, x), max(0, y))

    def eventFilter(self, obj, ev):  # noqa: N802 (Qt)
        if obj is self.canvas and ev.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            QTimer.singleShot(0, self._relayout)
        return False

    def _lang_changed(self, _lang):
        try:
            QTimer.singleShot(0, self._relayout_lang)
        except RuntimeError:
            pass

    def _relayout_lang(self):
        try:
            if self.g_x is not None:
                self._goto_mode(relayout=False)
            self._arrange()
        except RuntimeError:
            pass

    def _relayout(self):
        try:
            self._arrange()
        except RuntimeError:
            pass

    def _fill_more(self, m) -> None:
        m.clear()
        for key, name in (("qb_show_goto", "Ô Tới tọa độ"), ("qb_show_find", "Ô Tìm lô / đối tượng trên mọi lớp")):
            a = _td_QAction(icon("qb_goto" if key == "qb_show_goto" else "qb_find"), name, m)
            a.setCheckable(True)
            a.setChecked(bool(S.opt(key)))
            a.toggled.connect(lambda c, k=key: self._show_part(k, c))
            m.addAction(a)
        m.addSeparator()
        im = m.addMenu("Kiểu nhập tọa độ")
        grp = QActionGroup(im)
        for code, name in INPUTS:
            a = _td_QAction(name, im)
            a.setCheckable(True)
            a.setChecked(str(S.opt("qb_goto_input") or "auto") == code)
            a.triggered.connect(lambda _c=False, c=code: self._set_input(c))
            grp.addAction(a)
            im.addAction(a)
        pm = m.addMenu("Vị trí trên bản đồ")
        grp2 = QActionGroup(pm)
        for code, name in POSITIONS:
            a = _td_QAction(name, pm)
            a.setCheckable(True)
            a.setChecked(self._pos() == code)
            a.triggered.connect(lambda _c=False, c=code: self.set_pos(c))
            grp2.addAction(a)
            pm.addAction(a)
        a = _td_QAction("Xóa lịch sử tìm và tọa độ", m)
        a.triggered.connect(lambda _c=False: self.clear_history())
        m.addAction(a)
        m.addSeparator()
        a = _td_QAction("Cài đặt thanh nhanh…", m)
        a.triggered.connect(lambda _c=False: self.hub.pl.open_settings("quickbar")
                            if self.hub is not None and getattr(self.hub, "pl", None) is not None else None)
        m.addAction(a)
        I18N.apply_menu(m)

    def _show_part(self, key: str, on: bool) -> None:
        S.set_opt(key, bool(on))
        if not S.opt("qb_show_goto") and not S.opt("qb_show_find"):
            S.set_opt("qb_show_find" if key == "qb_show_goto" else "qb_show_goto", True)
        QTimer.singleShot(0, self.rebuild)

    def _set_input(self, code: str) -> None:
        S.set_opt("qb_goto_input", code)
        QTimer.singleShot(0, self.rebuild)

    def clear_history(self) -> None:
        S.json_put("qb_goto_hist", [])
        S.json_put("qb_find_hist", [])
        self._say("Đã xóa lịch sử tìm và tọa độ của thanh nhanh.")

    # ------------------------------------------------------------------------------------------ tới tọa độ
    def _goto(self):
        w = QWidget(self.panel)          # con của thanh ngay khi tạo: bộ dịch (bản nội bộ) tìm thấy để dịch
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        lab = _td_QLabel()
        lab.setPixmap(icon("qb_goto").pixmap(18, 18))
        lab.setToolTip("Tới tọa độ")
        h.addWidget(lab)
        self.g_x = QLineEdit()
        self.g_y = QLineEdit()
        for e in (self.g_x, self.g_y):
            e.setObjectName("tdqb_edit")
            e.setClearButtonEnabled(True)
            e.returnPressed.connect(self._goto_enter)
            h.addWidget(e)
        self.g_swap = _btn("qb_swap", "Đổi thứ tự hai ô (ô trước ↔ ô sau)")
        self.g_swap.clicked.connect(lambda _c=False: self._swap_order())
        h.addWidget(self.g_swap)
        self.g_sys = QComboBox()
        self.g_sys.setObjectName("tdqb_sys")
        for i, (code, name, full) in enumerate(SYSTEMS):
            self.g_sys.addItem(I18N.tr(name), code)
            self.g_sys.setItemData(i, I18N.tr(full), Qt.ItemDataRole.ToolTipRole)
        self.g_sys.setToolTip("Hệ tọa độ của ô nhập")
        self.g_sys.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.g_sys.setMinimumContentsLength(9)         # ô gọn trên thanh; danh sách thả xuống hiện đủ tên
        try:
            self.g_sys.view().setMinimumWidth(280)
        except (AttributeError, RuntimeError):
            pass
        self.g_sys.setCurrentIndex(max(0, self.g_sys.findData(system())))
        self.g_sys.activated.connect(lambda _i: self._sys_picked())
        h.addWidget(self.g_sys)
        self.g_opt = _td_QToolButton()
        self.g_opt.setObjectName("tdqb_opt")
        self.g_opt.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.g_opt.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        om = _td_QMenu(self.g_opt)
        om.aboutToShow.connect(lambda m=om: self._fill_opt(m))
        self.g_opt.setMenu(om)
        h.addWidget(self.g_opt)
        go = _td_QPushButton("Tới")
        go.setObjectName("tdqb_go")
        go.setToolTip("Phóng tới tọa độ (Enter)")
        go.clicked.connect(lambda _c=False: self.goto())
        h.addWidget(go)
        pin = _btn("qb_pin", "Ghim điểm khi tới: ghim tạm / thêm vào lớp “Điểm nhảy tới” / không ghim")
        pin.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        pm = _td_QMenu(pin)
        pm.aboutToShow.connect(lambda m=pm: self._fill_pin(m))
        pin.setMenu(pm)
        h.addWidget(pin)
        clr = _btn("qb_clear", "Xóa ghim và xóa ô tọa độ")
        clr.clicked.connect(lambda _c=False: self.clear_pins())
        h.addWidget(clr)
        self.g_pop = SuggestPopup(self.g_x, self._goto_rows, self._goto_pick, self._goto_hist_rows, 220, 440)
        return w

    def _fill_pin(self, m) -> None:
        m.clear()
        grp = QActionGroup(m)
        for code, name in PIN_MODES:
            a = _td_QAction(name, m)
            a.setCheckable(True)
            a.setChecked(str(S.opt("qb_pin") or "pin") == code)
            a.triggered.connect(lambda _c=False, c=code: S.set_opt("qb_pin", c))
            grp.addAction(a)
            m.addAction(a)
        m.addSeparator()
        a = _td_QAction("Thêm điểm vừa tới vào lớp “Điểm nhảy tới”", m)
        a.setEnabled(self.last_point is not None)
        a.triggered.connect(lambda _c=False: self.add_last_point())
        m.addAction(a)
        I18N.apply_menu(m)

    def _sys_picked(self) -> None:
        code = self.g_sys.currentData() or "auto"
        if code == "crs" and chosen_crs() is None and not self.pick_crs():
            self.g_sys.setCurrentIndex(max(0, self.g_sys.findData(system())))
            return
        S.set_opt("qb_goto_sys", code)
        self._goto_mode()
        self.g_x.setFocus()

    def _crs_now(self):
        code = self.g_sys.currentData() or "auto"
        if code == "proj":
            crs = QgsProject.instance().crs()
            return crs if crs.isValid() else None
        if code == "crs":
            return chosen_crs()
        return None

    def _placeholders(self, code: str, two: bool) -> tuple:
        grp = order_group(code, self._crs_now())
        order = order_of(grp)
        if code == "auto":
            if two:
                return "Tọa độ thứ nhất", "Tọa độ thứ hai"
            return "Dán tọa độ: 21,0345 105,8512 · X=2.325.456 Y=588.123 · 48Q 588123 2325456…", ""
        if code == "mgrs":
            return "MGRS, ví dụ 48QWJ 88123 25456", ""
        if grp == "geo":
            if code == "dms":
                a, b = "Vĩ độ 21°02′04″N", "Kinh độ 105°51′04″E"
            else:
                a, b = "Vĩ độ (21,0345)", "Kinh độ (105,8512)"
            if order == "lonlat":
                a, b = b, a
        elif grp == "vn2000":
            a, b = ("X (Bắc)", "Y (Đông)") if order == "ne" else ("Y (Đông)", "X (Bắc)")
        else:
            if code == "utm":
                a, b = "Đông E (m)", "Bắc N (m)"
            else:
                a, b = "X (Đông)", "Y (Bắc)"
            if order == "ne":
                a, b = b, a
        return a, b

    def _goto_mode(self, relayout: bool = True) -> None:
        code = self.g_sys.currentData() or "auto"
        two = two_boxes(code)
        a, b = self._placeholders(code, two)
        ta, tb = I18N.tr(a), (I18N.tr(b) if b else "")
        if two:
            self.g_x.setPlaceholderText(ta)
            self.g_y.setPlaceholderText(tb)
        else:
            self.g_x.setPlaceholderText(f"{ta}  {tb}".strip())
            self.g_y.setPlaceholderText("")
        self.g_x.setToolTip(self.g_x.placeholderText())
        self.g_y.setToolTip(tb)
        self.g_y.setVisible(two)
        self.g_swap.setVisible(two and code != "auto")
        txt = self._opt_text(code)
        self.g_opt.setVisible(bool(txt))
        self.g_opt.setText(txt)
        if code == "crs":
            crs = chosen_crs()
            i = self.g_sys.findData("crs")
            if i >= 0:
                self.g_sys.setItemText(i, crs.authid() if crs is not None else I18N.tr("Hệ khác…"))
        if relayout:
            QTimer.singleShot(0, self._relayout)

    # ---- nút tùy chọn bên cạnh hệ (kinh tuyến trục / múi UTM / hệ tọa độ)
    def _opt_text(self, code: str) -> str:
        from ..core import coords as C

        if code in ("auto", "vn2000"):
            k = str(S.opt("qb_goto_ktt") or "auto")
            if k == "auto":
                return I18N.tr("KTT tự chọn") + " ▾"
            try:
                return f"KTT {C.fmt_ktt(float(k))} ▾"
            except ValueError:
                return I18N.tr("KTT tự chọn") + " ▾"
        if code == "utm":
            z = str(S.opt("qb_goto_utm") or "auto")
            return (I18N.tr("Múi tự chọn") if z == "auto" else I18N.tr("Múi") + f" {z}") + " ▾"
        if code == "crs":
            crs = chosen_crs()
            return (crs.authid() if crs is not None else I18N.tr("Chọn hệ…")) + " ▾"
        return ""

    def _fill_opt(self, m) -> None:
        from ..core import coords as C

        m.clear()
        code = self.g_sys.currentData() or "auto"
        if code in ("auto", "vn2000"):
            grp = QActionGroup(m)
            cur = str(S.opt("qb_goto_ktt") or "auto")
            a = _td_QAction("Kinh tuyến trục tự chọn: theo hệ VN-2000 của dự án, không có thì theo tỉnh ở giữa bản đồ",
                            m)
            a.setCheckable(True)
            a.setChecked(cur == "auto")
            a.triggered.connect(lambda _c=False: self._set_ktt("auto"))
            grp.addAction(a)
            m.addAction(a)
            m.addSeparator()
            for k, provs in C.all_ktt():
                a = _data_action(f"{C.fmt_ktt(k)} — {provs}", m)
                a.setCheckable(True)
                try:
                    a.setChecked(cur != "auto" and abs(float(cur) - k) < 1e-6)
                except ValueError:
                    pass
                a.triggered.connect(lambda _c=False, kk=k: self._set_ktt(str(kk)))
                grp.addAction(a)
                m.addAction(a)
        elif code == "utm":
            grp = QActionGroup(m)
            cur = str(S.opt("qb_goto_utm") or "auto")
            a = _td_QAction("Múi tự chọn theo giữa bản đồ", m)
            a.setCheckable(True)
            a.setChecked(cur == "auto")
            a.triggered.connect(lambda _c=False: self._set_utm("auto"))
            grp.addAction(a)
            m.addAction(a)
            m.addSeparator()
            z0, hemi = self._center_zone()
            for z in range(max(1, z0 - 3), min(60, z0 + 3) + 1):
                for hh in ((hemi, "S" if hemi == "N" else "N") if z == z0 else (hemi,)):
                    a = _data_action(f"{z}{hh}", m)
                    a.setCheckable(True)
                    a.setChecked(cur == f"{z}{hh}")
                    a.triggered.connect(lambda _c=False, v=f"{z}{hh}": self._set_utm(v))
                    grp.addAction(a)
                    m.addAction(a)
            m.addSeparator()
            a = _td_QAction("Múi khác…", m)
            a.triggered.connect(lambda _c=False: self._ask_zone())
            m.addAction(a)
        elif code == "crs":
            a = _td_QAction("Chọn hệ tọa độ…", m)
            a.triggered.connect(lambda _c=False: self.pick_crs())
            m.addAction(a)
        I18N.apply_menu(m)

    def _set_ktt(self, v: str) -> None:
        S.set_opt("qb_goto_ktt", v)
        self._goto_mode()
        if self.g_pop is not None and self.g_x.text().strip():
            self.g_pop.refresh()

    def _set_utm(self, v: str) -> None:
        S.set_opt("qb_goto_utm", v)
        self._goto_mode()

    def _ask_zone(self) -> None:
        import re

        from qgis.PyQt.QtWidgets import QInputDialog

        t, ok = QInputDialog.getText(self.iface.mainWindow(), I18N.tr("Múi UTM"),
                                     I18N.tr("Múi UTM (1–60) và bán cầu, ví dụ 48N, 31N, 55S:"))
        if not ok:
            return
        m = re.match(r"^\s*(\d{1,2})\s*([NnSs])?\s*$", t or "")
        if not m or not 1 <= int(m.group(1)) <= 60:
            self._say("Múi UTM chưa đúng — gõ số múi 1–60 và N / S, ví dụ 48N.", "warn")
            return
        self._set_utm(f"{int(m.group(1))}{(m.group(2) or 'N').upper()}")

    def pick_crs(self) -> bool:
        try:
            from qgis.gui import QgsProjectionSelectionDialog

            d = QgsProjectionSelectionDialog(self.iface.mainWindow())
            cur = chosen_crs()
            if cur is not None:
                d.setCrs(cur)
            if not d.exec():
                return False
            crs = d.crs()
            if not crs.isValid():
                return False
            S.set_opt("qb_goto_crs", crs.authid() or crs.toWkt())
            S.set_opt("qb_goto_sys", "crs")
            i = self.g_sys.findData("crs")
            if i >= 0:
                self.g_sys.setCurrentIndex(i)
            self._goto_mode()
            return True
        except Exception as e:  # noqa: BLE001
            _log_note("ui.quickbar:pick_crs", e)
            return False

    def _swap_order(self) -> None:
        code = self.g_sys.currentData() or "auto"
        grp = order_group(code, self._crs_now())
        codes = [c for c, _n in ORDERS[grp]]
        cur = order_of(grp)
        set_order(grp, codes[1] if cur == codes[0] else codes[0])
        a, b = self.g_x.text(), self.g_y.text()
        self.g_x.setText(b)
        self.g_y.setText(a)
        self._goto_mode()

    def _center_ll(self) -> tuple:
        from .coord_tools import to_wgs

        return to_wgs(self.canvas.center(), self.canvas.mapSettings().destinationCrs())

    def _center_zone(self) -> tuple:
        from ..core import coords as C

        try:
            lat, lon = self._center_ll()
            return C.utm_zone(lon, lat), "N" if lat >= 0 else "S"
        except Exception as e:  # noqa: BLE001
            _log_note("ui.quickbar:_center_zone", e)
            return 48, "N"

    def _zone(self) -> tuple:
        z = str(S.opt("qb_goto_utm") or "auto")
        if z != "auto":
            try:
                return int(z[:-1]), z[-1].upper()
            except (ValueError, IndexError):
                pass
        return self._center_zone()

    def _ktt(self) -> float:
        from ..core import coords as C
        from .coord_tools import _project_ktt

        k = str(S.opt("qb_goto_ktt") or "auto")
        if k != "auto":
            try:
                return float(k)
            except ValueError:
                pass
        pk = _project_ktt()
        if pk is not None:
            return float(pk)
        try:
            lat, lon = self._center_ll()
            _cm, prov = C.province_at(lon, lat)
            return float(C.ktt_choice(prov, lon)[0])
        except Exception as e:  # noqa: BLE001
            _log_note("ui.quickbar:_ktt", e)
            return 105.0

    # ---- đọc tọa độ
    def _vn_cand(self, x: float, y: float, note: str = "") -> Cand:
        from ..core import coords as C

        k = self._ktt()
        la, lo = C.vn2000_to_wgs(x, y, k)
        t = f"VN-2000  X {_fmt(x, 3, True)} · Y {_fmt(y, 3, True)}  (KTT {C.fmt_ktt(k)})"
        return Cand(la, lo, t + (f" — {I18N.tr(note)}" if note else ""), _latlon_sub(la, lo))

    def _auto_cands(self, text: str) -> list:
        from ..core import coords as C

        out = []
        for g in C.parse(text):
            try:
                if g.kind == "vn2000":
                    note = "X / Y ghi đảo, đã đổi lại" if (g.extra or {}).get("swapped") else ""
                    out.append(self._vn_cand(g.x, g.y, note))
                elif g.kind == "utm" and g.lat is None:
                    z, hemi = self._zone()
                    la, lo = C.utm_to_latlon(z, hemi, g.y, g.x)
                    out.append(Cand(la, lo, f"UTM {z}{hemi}  E {_fmt(g.y, 2, True)} · N {_fmt(g.x, 2, True)}",
                                    _latlon_sub(la, lo)))
                elif g.lat is not None and g.lon is not None:
                    out.append(Cand(g.lat, g.lon, f"{I18N.tr(g.desc)}: {_fmt(g.lat, 6)} · {_fmt(g.lon, 6)}"))
            except Exception as e:  # noqa: BLE001
                _log_note("ui.quickbar:_auto_cands", e)
        if not out:                       # ngoài Việt Nam: hai số là vĩ độ / kinh độ bất kỳ
            for a, b in _two_numbers(text):
                if -90 <= a <= 90 and -180 <= b <= 180:
                    out.append(Cand(a, b, f"{I18N.tr('WGS 84 vĩ độ, kinh độ')}: {_fmt(a, 6)} · {_fmt(b, 6)}"))
                if -90 <= b <= 90 and -180 <= a <= 180 and abs(a) > 90:
                    out.append(Cand(b, a, f"{I18N.tr('WGS 84 kinh độ, vĩ độ')}: {_fmt(b, 6)} · {_fmt(a, 6)}"))
                if out:
                    break
        seen, uniq = set(), []
        for c in out:
            k = (round(c.lat, 7), round(c.lon, 7))
            if k not in seen:
                seen.add(k)
                uniq.append(c)
        return uniq

    def _pair(self, code: str, x: str, y: str) -> list:
        """[(a, b)] theo thứ tự nghĩa (vĩ độ, kinh độ) / (Bắc, Đông) / (Đông, Bắc) từ ô nhập."""
        if y is None:
            pairs = _two_numbers(x)
        else:
            pairs = [(a, b) for a in _nums(x) for b in _nums(y)]
        grp = order_group(code, self._crs_now())
        order = order_of(grp)
        swap = order in ("lonlat",) if grp == "geo" else (order == "en" if grp == "vn2000" else order == "ne")
        return [(b, a) if swap else (a, b) for a, b in pairs]

    def candidates(self, x: str, y: str | None = None) -> list:
        """[Cand] — cách hiểu tọa độ từ ô nhập theo hệ đang chọn (y=None: một ô)."""
        from ..core import coords as C

        code = self.g_sys.currentData() if self.g_sys is not None else system()
        code = code or "auto"
        x = (x or "").strip()
        y = (y or "").strip() if y is not None else None
        if not x or (y is not None and not y and code not in ("auto", "dms")):
            return []
        try:
            if code == "auto":
                return self._auto_cands(x if y is None else f"{x} ; {y}")
            if code == "mgrs":
                mg = C.parse_mgrs(x)
                return [Cand(mg[0], mg[1], f"MGRS {x.upper()}", _latlon_sub(mg[0], mg[1]))] if mg else []
            if code == "dms":
                import re

                if y is None:
                    r = C.parse_dms_pair(x)
                    marked = bool(re.search(r"[NSEWnsewBĐTbđt]", x))
                    if r and order_of("geo") == "lonlat" and not marked:
                        r = (r[1], r[0])
                else:
                    first, second = (x, y) if order_of("geo") == "latlon" else (y, x)
                    r = C.parse_dms_pair(f"{first} {second}")
                if r and not -90 <= r[0] <= 90 and -90 <= r[1] <= 90:
                    r = (r[1], r[0])
                if r and -90 <= r[0] <= 90 and -180 <= r[1] <= 180:
                    return [Cand(r[0], r[1], f"{I18N.tr('Độ-phút-giây')}: {C.to_dms(r[0], 'N', 'S')} "
                                             f"{C.to_dms(r[1], 'E', 'W')}", _latlon_sub(r[0], r[1]))]
                return []
            pairs = self._pair(code, x, y)
            out = []
            for a, b in pairs:
                if code == "wgs":
                    if -90 <= a <= 90 and -180 <= b <= 180:
                        out.append(Cand(a, b, f"WGS 84: {_fmt(a, 6)} · {_fmt(b, 6)}"))
                elif code == "vn2000":
                    if 0 < a < 10000000 and 0 < b < 1000000:
                        out.append(self._vn_cand(a, b))
                elif code == "utm":
                    if y is None:
                        mu = [g for g in C.parse(x) if g.kind == "utm" and g.lat is not None]
                        if mu:
                            out.append(Cand(mu[0].lat, mu[0].lon, f"{mu[0].desc}", _latlon_sub(mu[0].lat, mu[0].lon)))
                            break
                    E, N = a, b
                    if 100000 <= E <= 900000 and 0 <= N <= 10000000:
                        z, hemi = self._zone()
                        la, lo = C.utm_to_latlon(z, hemi, E, N)
                        out.append(Cand(la, lo, f"UTM {z}{hemi}  E {_fmt(E, 2, True)} · N {_fmt(N, 2, True)}",
                                        _latlon_sub(la, lo)))
                else:                                   # hệ của dự án / hệ khác
                    crs = self._crs_now()
                    if crs is None:
                        return []
                    if crs.isGeographic():
                        la, lo = a, b
                        if not (-90 <= la <= 90 and -180 <= lo <= 180):
                            continue
                        X, Y = lo, la
                    else:
                        E, N = a, b
                        X, Y = E, N
                    la, lo = _to_wgs_from(crs, X, Y)
                    if math.isfinite(la) and math.isfinite(lo):
                        out.append(Cand(la, lo, f"{crs.authid() or crs.description()}  X {_fmt(X, 3, True)} · "
                                                f"Y {_fmt(Y, 3, True)}", _latlon_sub(la, lo)))
                if out:
                    break
            return out
        except Exception as e:  # noqa: BLE001
            _log_note("ui.quickbar:candidates", e)
            return []

    def _inputs(self) -> tuple:
        two = two_boxes(self.g_sys.currentData() or "auto")
        return self.g_x.text(), (self.g_y.text() if two else None)

    # ---- danh sách gợi ý của ô tọa độ
    def _goto_rows(self, _text: str) -> list:
        x, y = self._inputs()
        cands = self.candidates(x, y)
        rows = [Row("coord", c.title, c.sub, icon("qb_pin"), c) for c in cands[:6]]
        if not rows and x.strip():
            rows.append(Row("status", I18N.tr("Chưa đọc được tọa độ — xem lại chữ gõ và hệ tọa độ đang chọn"),
                            enabled=False))
        return rows

    def _goto_hist_rows(self) -> list:
        names = {c: n for c, n, _f in SYSTEMS}
        out = []
        for h in (S.json_get("qb_goto_hist", []) or [])[:8]:
            if not isinstance(h, dict) or not h.get("t"):
                continue
            out.append(Row("hist", str(h.get("t")), I18N.tr(names.get(h.get("s"), "")), icon("qb_hist"), h))
        return out

    def _goto_pick(self, row) -> None:
        if row.kind == "coord":
            self.goto(row.data)
        elif row.kind == "hist":
            h = row.data or {}
            s = h.get("s") or "auto"
            i = self.g_sys.findData(s)
            if i >= 0 and s != "crs":
                self.g_sys.setCurrentIndex(i)
                S.set_opt("qb_goto_sys", s)
                self._goto_mode()
            parts = str(h.get("t") or "").split(" ; ")
            if two_boxes(self.g_sys.currentData() or "auto") and len(parts) == 2:
                self.g_x.setText(parts[0])
                self.g_y.setText(parts[1])
            else:
                self.g_x.setText(" ".join(parts))
                self.g_y.clear()
            self.goto()

    def _goto_enter(self) -> None:
        if self.g_pop is not None and self.g_pop.has_current():
            return                                # dòng đang chọn trong danh sách: danh sách tự xử lý
        if self.g_pop is not None:
            self.g_pop.hide()
        self.goto()

    def _remember_goto(self) -> None:
        if not S.opt("qb_hist_on"):
            return
        x, y = self._inputs()
        t = x.strip() if y is None else f"{x.strip()} ; {y.strip()}"
        code = self.g_sys.currentData() or "auto"
        hist = [h for h in (S.json_get("qb_goto_hist", []) or []) if isinstance(h, dict)]
        hist = [{"t": t, "s": code}] + [h for h in hist if not (h.get("t") == t and h.get("s") == code)]
        S.json_put("qb_goto_hist", hist[:10])

    def goto(self, cand: Cand | None = None):
        """Phóng tới tọa độ đang gõ (hoặc cách hiểu `cand`). Trả (vĩ độ, kinh độ) hoặc None."""
        from .coord_tools import from_wgs

        if cand is None:
            x, y = self._inputs()
            cands = self.candidates(x, y)
            if not cands:
                self._say("Chưa đọc được tọa độ — xem lại ô nhập và hệ tọa độ đang chọn.", "warn")
                return None
            cand = cands[0]
        lat, lon = cand.lat, cand.lon
        try:
            p = from_wgs(lat, lon, self.canvas.mapSettings().destinationCrs())
            self.canvas.setCenter(p)
            sc = int(S.opt("qb_goto_scale") or 0)
            if sc > 0 and self.canvas.scale() > sc * 1.5:
                self.canvas.zoomScale(sc)
            self.canvas.refresh()
            x, y = self._inputs()
            text = x.strip() if y is None else f"{x.strip()} {y.strip()}"
            self.last_point = (lat, lon, text)
            mode = str(S.opt("qb_pin") or "pin")
            if mode == "pin":
                self._pin(p)
            elif mode == "layer":
                self._add_point(lat, lon, text)
            dock = getattr(self.hub, "coord_dock", None) if self.hub is not None else None
            try:
                if dock is not None and dock.isVisible():
                    dock.show_point(lat, lon, mark_at=None)
            except (RuntimeError, AttributeError, TypeError):
                pass
            self._remember_goto()
        except Exception as e:  # noqa: BLE001
            _log_note("ui.quickbar:goto", e)
            self._say(I18N.tr("Chưa tới được tọa độ") + f": {e}", "warn")
            return None
        if self.g_pop is not None:
            self.g_pop.hide()
        return lat, lon

    def focus_goto(self) -> None:
        """Lệnh “Nhảy tới tọa độ…”: hiện thanh (nếu đang ẩn / thu gọn) và đặt con trỏ vào ô tọa độ."""
        if not S.opt("qb_show_goto"):
            S.set_opt("qb_show_goto", True)
            self.rebuild()
        if self.collapsed():
            self.set_collapsed(False)
        self.show()
        self.raise_()
        if self.g_x is not None:
            self.g_x.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self.g_x.selectAll()

    def focus_find(self) -> None:
        if not S.opt("qb_show_find"):
            S.set_opt("qb_show_find", True)
            self.rebuild()
        if self.collapsed():
            self.set_collapsed(False)
        self.show()
        self.raise_()
        if self.f_ed is not None:
            self.f_ed.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self.f_ed.selectAll()

    def _pin(self, p) -> None:
        from qgis.gui import QgsVertexMarker
        from qgis.PyQt.QtGui import QColor

        m = QgsVertexMarker(self.canvas)
        m.setCenter(p)
        m.setIconType(QgsVertexMarker.IconType.ICON_CIRCLE)
        m.setIconSize(16)
        m.setPenWidth(3)
        m.setColor(QColor("#c62828"))
        m.setFillColor(QColor(255, 255, 255, 200))
        m2 = QgsVertexMarker(self.canvas)
        m2.setCenter(p)
        m2.setIconType(QgsVertexMarker.IconType.ICON_CROSS)
        m2.setIconSize(26)
        m2.setPenWidth(2)
        m2.setColor(QColor("#c62828"))
        self.pins += [m, m2]

    def _jump_layer(self):
        from qgis.core import QgsField

        from ..compat import T_DBL, T_STR

        for ly in QgsProject.instance().mapLayers().values():
            if ly.customProperty("tindong/coord") == "jump":
                return ly
        lyr = QgsVectorLayer("Point?crs=EPSG:4326", I18N.tr(JUMP_LAYER), "memory")
        lyr.dataProvider().addAttributes([QgsField("chuoi", T_STR), QgsField("vi_do", T_DBL),
                                          QgsField("kinh_do", T_DBL)])
        lyr.updateFields()
        lyr.setCustomProperty("tindong/coord", "jump")
        QgsProject.instance().addMapLayer(lyr)
        return lyr

    def _add_point(self, lat: float, lon: float, text: str = "") -> None:
        from qgis.core import QgsFeature, QgsGeometry

        lyr = self._jump_layer()
        f = QgsFeature(lyr.fields())
        f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(lon, lat)))
        f.setAttributes([text, lat, lon])
        lyr.dataProvider().addFeature(f)
        lyr.triggerRepaint()

    def add_last_point(self) -> None:
        if self.last_point is None:
            return
        lat, lon, text = self.last_point
        self._add_point(lat, lon, text)
        self._say("Đã thêm điểm vào lớp “Điểm nhảy tới”.")

    def clear_pins(self) -> None:
        for m in self.pins:
            try:
                self.canvas.scene().removeItem(m)
            except (RuntimeError, AttributeError):
                continue
        self.pins = []
        for e in (self.g_x, self.g_y):
            if e is not None:
                e.clear()

    # ------------------------------------------------------------------------------------------ tìm lô / đối tượng
    def _find(self):
        w = QWidget(self.panel)
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(3)
        lab = _td_QLabel()
        lab.setPixmap(icon("qb_find").pixmap(18, 18))
        lab.setToolTip("Tìm lô / đối tượng trên mọi lớp")
        h.addWidget(lab)
        self.f_ed = QLineEdit()
        self.f_ed.setObjectName("tdqb_edit")
        self.f_ed.setPlaceholderText("Tìm lô, chủ, số thửa, tên… (không cần dấu)")
        self.f_ed.setClearButtonEnabled(True)
        self.f_ed.setFixedWidth(230)
        self.f_ed.returnPressed.connect(self._find_enter)
        self.f_ed.installEventFilter(self._focus_watch())
        h.addWidget(self.f_ed)
        self.f_pop = SuggestPopup(self.f_ed, self._find_rows, self._find_pick, self._find_hist_rows, 160, 420)
        return w

    def _focus_watch(self):
        from qgis.PyQt.QtCore import QObject

        bar = self

        class _W(QObject):
            def eventFilter(self, obj, ev):  # noqa: N802 (Qt)
                if ev.type() == QEvent.Type.FocusIn:
                    QTimer.singleShot(0, bar._prewarm)
                return False

        self._fw = _W(self)
        return self._fw

    def scope_layers(self) -> list:
        scope = str(S.opt("qb_find_scope") or "visible")
        if scope == "active":
            lyr = self.iface.activeLayer() if self.iface is not None else None
            return [lyr] if isinstance(lyr, QgsVectorLayer) and lyr.isSpatial() else []
        root = QgsProject.instance().layerTreeRoot()
        out = []
        for node in root.findLayers():
            lyr = node.layer()
            if not isinstance(lyr, QgsVectorLayer) or not lyr.isSpatial():
                continue
            if lyr.customProperty("tindong/coord") == "jump":
                continue
            if scope == "visible" and not node.isVisible():
                continue
            out.append(lyr)
        return out

    def _decoder(self, layer, names):
        try:
            from .find_replace_dialog import coders

            dec, _enc, enc = coders(layer, names)
            return dec if any(enc.values()) else None
        except Exception as e:  # noqa: BLE001
            _log_note("ui.quickbar:_decoder", e)
            return None

    def _watch(self, layers) -> None:
        for lyr in layers:
            lid = lyr.id()
            if lid in self._watched:
                continue
            fn = (lambda *_a, i=lid: self._invalidate(i))
            for sig in ("dataChanged", "subsetStringChanged", "attributeValueChanged", "featureAdded",
                        "featureDeleted", "afterRollBack", "afterCommitChanges"):
                try:
                    getattr(lyr, sig).connect(fn)
                except (AttributeError, TypeError, RuntimeError):
                    pass
            self._watched[lid] = (lyr, fn)

    def _unwatch_all(self) -> None:
        for _lid, (lyr, fn) in list(self._watched.items()):
            for sig in ("dataChanged", "subsetStringChanged", "attributeValueChanged", "featureAdded",
                        "featureDeleted", "afterRollBack", "afterCommitChanges"):
                try:
                    getattr(lyr, sig).disconnect(fn)
                except (AttributeError, TypeError, RuntimeError):
                    pass
        self._watched.clear()

    def _invalidate(self, lid: str) -> None:
        self.sg.drop(lid)
        self._sg_layers = [li for li in self._sg_layers if li.layer_id != lid]

    def _layers_removed(self, ids) -> None:
        for lid in ids or []:
            self.sg.drop(lid)
            self._watched.pop(lid, None)

    def _project_cleared(self) -> None:
        self.sg.clear()
        self._watched.clear()

    def _sync(self) -> list:
        lays = self.scope_layers()
        self._watch(lays)
        self._sg_layers = self.sg.sync(lays, self._decoder)
        return self._sg_layers

    def _prewarm(self) -> None:
        try:
            lis = self._sync()
        except RuntimeError:
            return
        if self.sg.building(lis):
            self.build_timer.start()

    def _build_tick(self) -> None:
        try:
            done = self.sg.step(self._sg_layers, 0.025)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.quickbar:_build_tick", e)
            done = True
        if done:
            self.build_timer.stop()
        if self.f_pop is not None and self.f_ed is not None and self._sg_query and self.f_pop.visible():
            # cập nhật danh sách khi đọc thêm được (mỗi ~0,3 giây, và khi xong)
            self._tick_n = getattr(self, "_tick_n", 0) + 1
            if done or self._tick_n % 20 == 0:
                if self.f_ed.text().strip() == self._sg_query:
                    self.f_pop.refresh()

    def _find_rows(self, text: str) -> list:
        from ..core import coords as C

        q = text.strip()
        self._sg_query = q
        rows = []
        try:
            gs = [g for g in C.parse(q) if g.score >= 0.85] if any(ch.isdigit() for ch in q) else []
        except Exception:  # noqa: BLE001
            gs = []
        lis = self._sync()
        if self.sg.building(lis):
            self.sg.step(lis, 0.06)
            if self.sg.building(lis):
                self.build_timer.start()
        if len(SG.fold(q)) >= 1:
            limit = max(3, min(20, int(S.opt("qb_find_max") or 8)))
            hits = self.sg.search(lis, q, limit, per_layer=max(3, limit - 2))
            for hit in hits:
                rows.append(self._hit_row(hit, q))
        if gs:
            g = gs[0]
            try:
                if g.kind == "vn2000":
                    c = self._vn_cand(g.x, g.y)
                elif g.lat is not None:
                    c = Cand(g.lat, g.lon, f"{I18N.tr(g.desc)}: {_fmt(g.lat, 6)} · {_fmt(g.lon, 6)}")
                else:
                    c = None
                if c is not None:
                    rows.insert(0, Row("coord", I18N.tr("Tới tọa độ") + " " + c.title, c.sub, icon("qb_goto"), c))
            except Exception as e:  # noqa: BLE001
                _log_note("ui.quickbar:_find_rows/coord", e)
        name, pct = self.sg.progress(lis)
        if name:
            rows.append(Row("status", I18N.tr("Đang đọc lớp") + f" “{name}”… {pct}%", "", icon("qb_hist"),
                            enabled=False))
        if q:
            rows.append(Row("more", I18N.tr("Tìm đầy đủ trên mọi lớp") + f": “{q}”…",
                            I18N.tr("Mở khung Tìm lô, đối tượng trên mọi lớp (lọc theo trường, kiểu khớp)"),
                            icon("qb_find"), q))
        if not any(r.kind in ("hit", "coord") for r in rows) and not name and q:
            rows.insert(0, Row("status", I18N.tr("Không thấy ở các lớp đang tìm") + f": “{q}”", enabled=False))
        return rows

    def _hit_row(self, hit, q: str) -> Row:
        from ..core.find_all import text_of

        lyr = QgsProject.instance().mapLayer(hit.layer_id)
        title, ctx = hit.folded, []
        if isinstance(lyr, QgsVectorLayer):
            try:
                f = lyr.getFeature(hit.fid)
                attrs = {n: f[n] for n in lyr.fields().names()}
                raw = text_of(attrs.get(hit.field))
                li = self.sg.index.get(hit.layer_id)
                if li is not None and li.decode is not None and isinstance(attrs.get(hit.field), str):
                    raw = li.decode(hit.field, attrs.get(hit.field))
                    attrs = {n: (li.decode(n, v) if isinstance(v, str) else v) for n, v in attrs.items()}
                title = raw or title
                from ..core import fingerprint as FP

                ctx = SG.context(FP.roles_full(lyr.fields().names())[0], attrs, hit.field)
            except Exception as e:  # noqa: BLE001
                _log_note("ui.quickbar:_hit_row", e)
        bits = [f"{I18N.tr_label(lab)} {v}".strip() if lab else str(v) for lab, v in ctx]
        sub = f"{hit.layer_name} · {hit.field}" + ("  —  " + " · ".join(bits) if bits else "")
        return Row("hit", title, sub, _geo_icon(hit.geom), hit, SG.spans(title, q))

    def _find_hist_rows(self) -> list:
        return [Row("hist", q, I18N.tr("Tìm gần đây"), icon("qb_hist"), q)
                for q in (S.json_get("qb_find_hist", []) or [])[:8] if isinstance(q, str) and q]

    def _remember_find(self, q: str) -> None:
        if S.opt("qb_hist_on"):
            S.json_put("qb_find_hist", SG.hist_add(S.json_get("qb_find_hist", []) or [], q))

    def _find_pick(self, row) -> None:
        q = self.f_ed.text().strip() if self.f_ed is not None else ""
        if row.kind == "hit":
            self._remember_find(q)
            self._go_hit(row.data)
        elif row.kind == "coord":
            self._remember_find(q)
            self.goto(row.data)
        elif row.kind == "more":
            self._open_find_dock(str(row.data or q))
        elif row.kind == "hist":
            self.f_ed.setText(str(row.data))
            self.f_ed.setFocus()
            self.f_pop.refresh()

    def _find_enter(self) -> None:
        if self.f_pop is None:
            return
        if self.f_pop.has_current():
            return
        q = self.f_ed.text().strip()
        if not q:
            return
        self.f_pop.timer.stop()
        rows = self._find_rows(q)
        self.f_pop.set_rows(rows, show=False)
        first = self.f_pop.first(("coord", "hit"))
        self.f_pop.hide()
        if first is None:
            self._say(I18N.tr("Không thấy ở các lớp đang tìm") + f": “{q}”", "info")
            return
        self._find_pick(first)

    def find(self, q: str | None = None) -> list:
        """Tìm `q` (hoặc chữ trong ô) — trả [Hit] (dùng cho kiểm thử, lệnh khác)."""
        if q is None:
            q = self.f_ed.text() if self.f_ed is not None else ""
        lis = self._sync()
        while self.sg.building(lis):
            self.sg.step(lis, 0.5)
        return self.sg.search(lis, q, max(3, int(S.opt("qb_find_max") or 8)))

    def _go_hit(self, hit) -> None:
        lyr = QgsProject.instance().mapLayer(hit.layer_id)
        if lyr is None:
            return
        try:
            if lyr.isSpatial():
                if S.opt("qb_find_select"):
                    lyr.selectByIds([hit.fid])
                self.canvas.zoomToFeatureIds(lyr, [hit.fid])
                self.canvas.flashFeatureIds(lyr, [hit.fid])
        except Exception as e:  # noqa: BLE001
            _log_note("ui.quickbar:_go_hit", e)

    def _open_find_dock(self, q: str) -> None:
        try:
            from .find_all_dock import open_dock

            d = open_dock(self.iface, q)
            d.search()
        except Exception as e:  # noqa: BLE001
            _log_note("ui.quickbar:_open_find_dock", e)

    # ------------------------------------------------------------------------------------------ chung
    def _say(self, text: str, level: str = "info") -> None:
        try:
            bar = _tdbar(self.iface.messageBar())
            (bar.pushWarning if level == "warn" else bar.pushInfo)(APP, I18N.tr(text))
        except Exception as e:  # noqa: BLE001
            _log_note("ui.quickbar:_say", e)

    def stop(self) -> None:
        try:
            self.build_timer.stop()
        except RuntimeError:
            pass
        for pop in (self.g_pop, self.f_pop):
            if pop is not None:
                pop.hide()
        self.clear_pins()
        self._unwatch_all()
        self.sg.clear()
        try:
            QgsProject.instance().layersWillBeRemoved.disconnect(self._layers_removed)
        except (TypeError, RuntimeError):
            pass
        try:
            QgsProject.instance().cleared.disconnect(self._project_cleared)
        except (TypeError, RuntimeError):
            pass
        try:
            self.canvas.removeEventFilter(self)
        except RuntimeError:
            pass
        try:
            self.hide()
            self.deleteLater()
        except RuntimeError:
            pass


def _data_action(text: str, parent):
    """Mục menu mang chữ dữ liệu (tên tỉnh, giá trị…): không qua bộ dịch."""
    try:
        from qgis.PyQt.QtWidgets import QAction
    except ImportError:  # Qt 6
        from qgis.PyQt.QtGui import QAction
    a = QAction(text, parent)
    I18N.keep(a)
    return a
