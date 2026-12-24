"""Hộp lọc kiểu Excel của từng cột, bộ lọc giá trị / văn bản / số / ngày và các hàm dựng bộ lọc (tách từ col_filter.py
ở 4.0.0, không đổi hành vi)."""
from __future__ import annotations

import collections
import datetime as _dt
import re

from qgis.core import QgsFeatureRequest
from qgis.gui import QgsFilterLineEdit
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCollator, QDate, QLocale, QPoint, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QGuiApplication
from qgis.PyQt.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QComboBox, QDateEdit, QDialog,
                                 QDialogButtonBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QMenu,
                                 QPushButton, QSizeGrip, QSizePolicy, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from .. import settings as S
from ..core import colfilter as C
from ..core import localfilter as LF
from ..core import safe as K
from .fit import exec_modal as fit_exec
from .attr_unicode import (NO_GEOMETRY, _guard, _ival, log)
from ..compat import ival
from ..core.log import note as _log_note
from ..i18n.qtx import QDialog as _td_QDialog, QLabel as _td_QLabel, QMenu as _td_QMenu, QPushButton as _td_QPushButton, QRadioButton as _td_QRadioButton


MAX_ITEMS = 10000          # như Excel: tối đa 10.000 mục trong danh sách
BLANK_TEXT = "(Trống)"
ALL_TEXT, ALL_FOUND_TEXT = "(Chọn tất cả)", "(Chọn tất cả kết quả tìm kiếm)"
ADD_TEXT = "Thêm vùng chọn hiện tại vào bộ lọc"
ROLE_KEY = Qt.ItemDataRole.UserRole + 1     # chỉ số mục giá trị trong popup.entries
ROLE_SPECIAL = Qt.ItemDataRole.UserRole + 2  # 'all' | 'add'
CHECKED, UNCHECKED, PARTIAL = Qt.CheckState.Checked, Qt.CheckState.Unchecked, Qt.CheckState.PartiallyChecked


def _dead(o) -> bool:
    try:
        return o is None or sip.isdeleted(o)
    except RuntimeError:
        return True


def field_kind(f) -> tuple[str, bool]:
    """(kiểu cột: text | number | date | bool | time | other, có phải ngày giờ)."""
    try:
        t = _ival(f.type())
    except (TypeError, ValueError):
        t = -1
    try:
        if f.isNumeric():
            return "number", False
    except AttributeError:
        pass
    if t == 14:
        return "date", False
    if t == 16:
        return "date", True
    if t == 1:
        return "bool", False
    if t == 15:
        return "time", False
    if t == 10 or f.typeName().lower() in ("string", "text", "varchar", "char", "character", "character varying",
                                           "memo"):
        return "text", False
    return "other", False


_COLLATOR = None


def collator():
    global _COLLATOR
    if _COLLATOR is None:
        c = QCollator(QLocale("vi_VN"))
        c.setNumericMode(True)
        c.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        _COLLATOR = c
    return _COLLATOR


def _key(v):
    """Khóa băm được của một giá trị gốc (NULL → None, ngày → chuỗi)."""
    if C.is_null(v):
        return None
    if isinstance(v, (str, int, float, bool)):
        return (type(v) is bool, v) if isinstance(v, bool) else v
    d = C._date_key(v)
    if d is not None:
        try:
            return ("dt", v.toString("yyyy-MM-ddTHH:mm:ss.zzz")) if hasattr(v, "time") else ("d", d)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.col_filter:_key", _td_e)
            return ("d", d)
    return ("o", repr(v))


# ---------------- dựng điều kiện ----------------
def value_type(f) -> str:
    """Kiểu LƯU của trường: text | number | date | datetime | bool | time | other."""
    kind, is_dt = field_kind(f)
    if kind == "date":
        return "datetime" if is_dt else "date"
    return kind


def detect_text_dates(layer, fi: int, limit: int = 5000) -> str:
    """Xét các giá trị khác nhau của cả cột (không theo bộ lọc) để cột không đổi kiểu khi lọc cột khác."""
    try:
        vals = [v for v in layer.uniqueValues(fi, limit) if isinstance(v, str)]
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.col_filter:detect_text_dates", _td_e)
        return ""
    det = C.detect_date_text(vals)
    return det[0] if det else ""


def detect_text_numbers(layer, fi: int, limit: int = 5000) -> str:
    """Cột chữ chứa số (12 · 3,2 · 1.234,5) → 'comma' | 'dot'; không phải (hoặc là mã như CCCD) → ''."""
    try:
        vals = [v for v in layer.uniqueValues(fi, limit) if isinstance(v, str)]
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.col_filter:detect_text_numbers", _td_e)
        return ""
    return C.detect_number_text(vals) or ""


def _date_sample(values, order: str) -> list:
    out = {}
    for v in values:
        dt = C.as_date(v, order)
        if dt is None:
            continue
        mon = C.parse_month_text(v) is not None
        out[(dt[0], mon)] = dt[0].strftime("%m/%Y") if mon else C.fmt_date(dt[0])
    return [out[k] for k in sorted(out)[:3]]


def finish_values(tf, fi: int, cf):
    """Biểu thức + mô tả cho điều kiện 'chọn trong danh sách' (biểu thức theo kiểu lưu của trường)."""
    cf.expr = C.typed_values_expr(cf.field, cf.storage(), cf.selected, cf.others, cf.blanks)
    if cf.kind == "date":
        sample = _date_sample(cf.selected, cf.dorder or "dmy")
    else:
        vt = tf.value_text(fi)
        sample = [vt(v) or "''" for v in cf.selected[:3]]
    n = sum(1 for v in cf.selected if not C.is_blank(v))  # chuỗi rỗng thuộc “(Trống)”, không đếm là giá trị
    cf.summary = C.values_text(n, cf.blanks, sample)


def build_rule_filter(tf, fi: int, cf):
    """Biểu thức + mô tả cho bộ lọc tự chọn / ngày động / 10 giá trị đầu / trung bình (theo dữ liệu hiện tại)."""
    name = cf.field
    if cf.mode == "text":
        raws = list(tf.layer.uniqueValues(fi))
        cf.expr = C.text_rules_expr(name, cf.rules, cf.join, raws, tf.value_text(fi), tf.display_expr(fi))
        cf.summary = C.rules_text(cf.rules, cf.join, str, "text")
    elif cf.mode == "number":
        if cf.storage() == "text":  # cột chữ chứa số: so giá trị số của từng chữ rồi giữ danh sách giá trị gốc
            style = cf.nstyle or "comma"
            blank_ok = C.number_rules_match(None, cf.rules, cf.join)
            match, miss, blank_ok = C.split_by_number(list(tf.layer.uniqueValues(fi)),
                                                      lambda x: C.number_rules_match(x, cf.rules, cf.join), style,
                                                      blank_ok)
            cf.expr = C.typed_values_expr(name, "text", match, miss, blank_ok)
        else:
            cf.expr = C.number_rules_expr(name, cf.rules, cf.join)
        cf.summary = C.rules_text(cf.rules, cf.join, C.fmt_number, "number")
    elif cf.mode in ("date", "dyn"):
        # lưu, và bộ lọc động (hôm nay, tháng này…) được tính lại khi bấm “Áp dụng lại”.
        now = C.today()
        if cf.mode == "dyn":
            def pred(dt):
                return dt is not None and C.dynamic_match(dt[0], cf.dyn, now)
            blank_ok = False
            cf.summary = C.dynamic_text(cf.dyn, now)
        else:
            def pred(dt):
                return C.date_rules_match(dt[0] if dt is not None else None, cf.rules, cf.join)
            blank_ok = C.date_rules_match(None, cf.rules, cf.join)
            cf.summary = C.rules_text(cf.rules, cf.join, C.fmt_date, "date")
        match, miss, blank_ok = C.split_by_date(list(tf.layer.uniqueValues(fi)), pred, cf.dorder or "dmy", blank_ok)
        cf.expr = C.typed_values_expr(name, cf.storage(), match, miss, blank_ok)
    elif cf.mode == "top":
        n, unit, which = cf.top
        vals = _numbers(all_values(tf.layer, fi), cf)
        thr = C.top_threshold(vals, n, unit, which)
        if thr is not None and cf.storage() == "text":
            def keep(x):
                return x is not None and (x >= thr if which == "top" else x <= thr)
            match, miss, _b = C.split_by_number(list(tf.layer.uniqueValues(fi)), keep, cf.nstyle or "comma")
            cf.expr = C.typed_values_expr(name, "text", match, miss, False)
        else:
            cf.expr = C.top_expr(name, thr, which) if thr is not None else "FALSE"
        cf.summary = (f"{C.fmt_number(n)}{'%' if unit == 'percent' else ''} giá trị "
                      f"{'lớn' if which == 'top' else 'nhỏ'} nhất")
    elif cf.mode == "avg":
        avg = C.average(_numbers(all_values(tf.layer, fi), cf))
        if avg is not None and cf.storage() == "text":
            def keep(x):
                return x is not None and (x > avg if cf.avg == "above" else x < avg)
            match, miss, _b = C.split_by_number(list(tf.layer.uniqueValues(fi)), keep, cf.nstyle or "comma")
            cf.expr = C.typed_values_expr(name, "text", match, miss, False)
        else:
            cf.expr = C.avg_expr(name, avg, cf.avg) if avg is not None else "FALSE"
        cf.summary = f"{'trên' if cf.avg == 'above' else 'dưới'} trung bình ({C.fmt_number(avg) if avg is not None else '—'})"
    return cf


def _numbers(vals, cf) -> list:
    """Giá trị số để tính 10 giá trị đầu / trung bình (cột chữ chứa số: đọc số từ chữ)."""
    if cf.storage() != "text":
        return vals
    out = [C.parse_number_text(v, cf.nstyle or "comma") for v in vals]
    return [x for x in out if x is not None]


def all_values(layer, fi: int) -> list:
    req = QgsFeatureRequest()
    req.setFlags(NO_GEOMETRY)
    req.setSubsetOfAttributes([fi])
    return [f.attribute(fi) for f in layer.getFeatures(req)]


def gather(layer, fi: int, filter_expr: str = "", stats=None):
    """(số dòng theo khóa giá trị, khóa → giá trị gốc) của cột fi, chỉ trong các dòng thỏa `filter_expr` (bộ lọc
    các cột khác).

    QGIS đánh giá `filter_expr` trên từng dòng — đúng như bảng thuộc tính tự lọc — thay vì để nguồn dữ liệu lọc
    trước: bảng MapInfo TAB có chỉ mục trên cột chữ (bảng mã WindowsLatin1…) bị GDAL trả 0 dòng cho “IN” / “=” trên
    chữ có dấu, nên danh sách các cột khác trống dù bảng vẫn còn dòng (core/localfilter.py)."""
    cnt = collections.Counter()
    raws = {}
    for f in LF.iter_matching(layer, filter_expr, attrs=[fi], stats=stats):
        v = f.attribute(fi)
        k = _key(v)
        cnt[k] += 1
        if k not in raws:
            raws[k] = v
    return cnt, raws


# ---------------- hộp lọc thả xuống ----------------
class FilterPopup(QFrame):
    """Hộp lọc kiểu Excel của MỘT cột.

    Danh sách là các MỤC LÁ có ô tích (một giá trị; cột ngày: một ngày hoặc một giờ trong ngày). Khi gõ ô tìm, chỉ các
    mục khớp còn hiện và được tích sẵn; bấm OK (hoặc Enter) thì CHỈ giữ các mục đang hiện được tích — mục bị ẩn coi như
    không chọn (như Excel), trừ khi tích “Thêm vùng chọn hiện tại vào bộ lọc” (giữ thêm các mục đã tích trước khi tìm)."""

    def __init__(self, tf, col: int, fi: int):
        super().__init__(tf.view, Qt.WindowType.Popup)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.tf, self.col, self.fi = tf, col, fi
        self.layer = tf.layer
        self.name = tf.field_name(fi)
        self.alias = tf.alias(fi)
        fld = self.layer.fields().at(fi)
        self.kind, self.is_dt = field_kind(fld)
        self.vtype = value_type(fld)
        self.dorder = ""           # cột chữ chứa ngày: 'dmy' | 'mdy'
        self.nstyle = ""           # cột chữ chứa số: 'comma' | 'dot'
        self.cur = tf.filters.get(self.name)
        self.vt = tf.value_text(fi)
        self.entries = []          # [{'disp', 'raws', 'keys', 'n', 'blank', 'v', 'on', 'dt'}]
        self.leaf_items = []       # mục lá trên cây, theo thứ tự
        self.leaf_idx = []         # mục lá k → các chỉ số trong entries
        self.leaf_blank = []       # mục lá k là “(Trống)”
        self.hay = []              # mục lá k → chữ để tìm (không dấu, chữ thường)
        self._busy = False
        self._done = False
        self._saved = None         # trạng thái tích các mục lá ngay trước khi bắt đầu tìm
        self.truncated = 0
        self._stimer = QTimer(self)  # gõ tìm trên danh sách lớn: chờ ngừng gõ một chút
        self._stimer.setSingleShot(True)
        self._stimer.setInterval(150)
        self._stimer.timeout.connect(self._apply_search)
        self._sync_timer = QTimer(self)  # gom nhiều lần đổi tích (tích cả năm) thành một lần cập nhật
        self._sync_timer.setSingleShot(True)
        self._sync_timer.setInterval(0)
        self._sync_timer.timeout.connect(self._sync_all)
        self._gather()
        self._build()
        self._fill_tree()
        self._notes()

    # ---------- nạp giá trị ----------
    def _gather(self):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self._gather_error = ""
        try:
            other = self.tf.expr_without(self.name)
            st = {}
            try:
                cnt, raws = gather(self.layer, self.fi, other, stats=st)
            except ValueError as e:  # biểu thức các cột khác sai cú pháp (không nên xảy ra: apply() đã kiểm)
                log(f"FilterPopup._gather: {e}")
                self._gather_error = f"Bộ lọc các cột khác lỗi: {e}"
                cnt, raws = collections.Counter(), {}
            if st.get("loi"):
                self._gather_error = (f"{st['loi']:,} dòng không tính được bộ lọc các cột khác "
                                      f"({st.get('loi_dau', '')}) — không liệt kê.").replace(",", ".")
            if other and not cnt:
                self._check_table_rows()
            passing = None
            if self.cur is not None and self.cur.mode != "values" and self.cur.expr:
                try:
                    pc, _r = gather(self.layer, self.fi, C.combine([other, self.cur.expr]))
                    passing = set(pc.keys())
                except ValueError as e:
                    log(f"FilterPopup._gather (cột đang lọc): {e}")
            if self.kind == "text":
                self.dorder = detect_text_dates(self.layer, self.fi)
                if self.dorder:
                    self.kind = "date"
                else:
                    self.nstyle = detect_text_numbers(self.layer, self.fi)
                    if self.nstyle:
                        self.kind = "number"
        finally:
            QApplication.restoreOverrideCursor()
        self._other = other
        groups = collections.OrderedDict()
        blank_n, blank_raws = 0, []
        for k, n in cnt.items():
            v = raws[k]
            if C.is_blank(v):
                blank_n += n
                blank_raws.append(v)
                continue
            disp = self.vt(v)
            g = groups.get(disp)
            if g is None:
                g = groups[disp] = {"disp": disp, "raws": [], "keys": [], "n": 0, "blank": False, "v": v}
            g["raws"].append(v)
            g["keys"].append(k)
            g["n"] += n
        ents = list(groups.values())
        col = collator()
        if self.kind == "number":
            for g in ents:
                g["num"] = C.parse_number_text(g["v"], self.nstyle or "comma")
            ents.sort(key=lambda g: (g["num"] is None, g["num"] if g["num"] is not None else 0.0))
        elif self.kind == "date":
            order = self.dorder or "dmy"
            for g in ents:
                g["dt"] = C.as_date(g["v"], order)
                g["mon"] = C.parse_month_text(g["v"]) is not None  # chỉ có tháng/năm (VD Tháng khai thác 05/2024)
            dated = sorted((g for g in ents if g["dt"] is not None),
                           key=lambda g: (g["dt"][0], g["dt"][1] or C.MIDNIGHT))
            undated = sorted((g for g in ents if g["dt"] is None), key=lambda g: col.sortKey(g["disp"]))
            ents = dated + undated
        else:
            ents.sort(key=lambda g: col.sortKey(g["disp"]))
        if len(ents) > MAX_ITEMS:
            self.truncated = len(ents)
            ents = ents[:MAX_ITEMS]
        if blank_n:
            ents.append({"disp": BLANK_TEXT, "raws": blank_raws, "keys": [_key(v) for v in blank_raws], "n": blank_n,
                         "blank": True, "v": None, "dt": None})
        for g in ents:  # trạng thái tích ban đầu theo bộ lọc đang có của cột
            if self.cur is None:
                g["on"] = True
            elif self.cur.mode == "values":
                if g["blank"]:
                    g["on"] = bool(self.cur.blanks) or any(r == "" for r in self.cur.selected)
                else:
                    sel = {_key(v) for v in self.cur.selected}
                    g["on"] = any(k in sel for k in g["keys"])
            else:
                g["on"] = passing is not None and any(k in passing for k in g["keys"])
        self.entries = ents

    def _check_table_rows(self):
        """Danh sách rỗng trong khi bảng đang hiện dòng theo đúng bộ lọc này: ghi nhật ký để lần sau lần ra nguyên nhân
        (4.6.4 — trước đây do GDAL lọc theo chỉ mục bảng MapInfo)."""
        try:
            fm = self.tf._filter_model()
            n = fm.rowCount() if fm is not None else 0
            if n and self.tf.is_applied(self.tf.full_expr()) and self.name not in self.tf.filters:
                _log_note("ui.col_filter:FilterPopup.empty_list",
                          RuntimeError(f"bảng còn {n} dòng nhưng danh sách cột «{self.name}» rỗng "
                                       f"(nguồn {self.layer.providerType()})"))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.col_filter:FilterPopup._check_table_rows", _td_e)

    # ---------- dựng ----------
    def _build(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 4)
        v.setSpacing(2)
        if self.kind == "number":
            up, down = "Sắp xếp nhỏ → lớn", "Sắp xếp lớn → nhỏ"
        elif self.kind == "date":
            up, down = "Sắp xếp cũ → mới", "Sắp xếp mới → cũ"
        else:
            up, down = "Sắp xếp A → Z", "Sắp xếp Z → A"
        self.b_up = self._flat(up, lambda: self._sort(True))
        self.b_down = self._flat(down, lambda: self._sort(False))
        v.addWidget(self.b_up)
        v.addWidget(self.b_down)
        v.addWidget(self._line())
        self.b_clear = self._flat(f"Xóa bộ lọc khỏi «{self.alias}»", self._clear)
        self.b_clear.setEnabled(self.cur is not None)
        v.addWidget(self.b_clear)
        self.b_rules = self._flat({"number": "Bộ lọc số", "date": "Bộ lọc ngày"}.get(self.kind, "Bộ lọc văn bản"),
                                  None)
        self.rmenu = _td_QMenu(self.b_rules)
        self._fill_rule_menu(self.rmenu)
        self.b_rules.setMenu(self.rmenu)
        v.addWidget(self.b_rules)
        if self.cur is not None and self.cur.mode != "values":
            lab = _td_QLabel(f"Đang lọc: {self.cur.summary}")
            lab.setTextFormat(Qt.TextFormat.PlainText)
            lab.setWordWrap(True)
            lab.setStyleSheet("color: #1f6fb2; padding: 2px 6px;")
            v.addWidget(lab)
        v.addWidget(self._line())
        self.search = QgsFilterLineEdit(self)
        self.search.setPlaceholderText("Tìm (không cần gõ dấu; * ? như Excel)")
        self.search.setShowClearButton(True)
        self.search.textChanged.connect(self._search_changed)
        self.search.returnPressed.connect(self._return_pressed)
        v.addWidget(self.search)
        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setRootIsDecorated(self.kind == "date")
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemChanged.connect(self._item_changed)
        v.addWidget(self.tree, 1)
        self.note = _td_QLabel("")
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setStyleSheet("color: #666;")
        self.note.hide()
        v.addWidget(self.note)
        bl = QHBoxLayout()
        bl.setContentsMargins(0, 2, 0, 0)
        bl.addStretch(1)
        self.ok = _td_QPushButton("OK", self)
        self.ok.setDefault(True)
        # nút bấm gửi kèm clicked(bool): nối qua lambda để hàm chắc chắn chạy (lỗi 1.5.0)
        self.ok.clicked.connect(lambda _c=False: self._accept())
        self.cancel = _td_QPushButton("Hủy", self)
        self.cancel.clicked.connect(lambda _c=False: self.close())
        bl.addWidget(self.ok)
        bl.addWidget(self.cancel)
        grip = QSizeGrip(self)
        bl.addWidget(grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        v.addLayout(bl)
        w = int(S.get_float("colfilter_popup_w", 330))
        h = int(S.get_float("colfilter_popup_h", 470))
        self.resize(max(260, w), max(320, h))
        self.setMinimumSize(240, 300)

    def _flat(self, text, slot) -> QPushButton:
        """Dòng lệnh phẳng, chữ canh trái như danh sách lệnh của Excel."""
        b = _td_QPushButton(text, self)
        b.setFlat(True)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        b.setStyleSheet("QPushButton { text-align: left; padding: 4px 8px; border: none; }"
                        "QPushButton:hover:enabled { background: palette(highlight); color: palette(highlighted-text); }"
                        "QPushButton:disabled { color: palette(mid); }"
                        "QPushButton::menu-indicator { subcontrol-position: right center; right: 6px; }")
        if slot is not None:
            b.clicked.connect(lambda _c=False: slot())
        return b

    def _line(self) -> QFrame:
        ln = QFrame(self)
        ln.setFrameShape(QFrame.Shape.HLine)
        ln.setFrameShadow(QFrame.Shadow.Sunken)
        return ln

    def _is_current(self, code: str) -> bool:
        c = self.cur
        if c is None:
            return False
        if c.mode == "top":
            return code == "top"
        if c.mode == "avg":
            return code == ("above" if c.avg == "above" else "below")
        if c.mode == "dyn":
            return code == f"dyn:{c.dyn}"
        if c.mode in ("text", "number", "date") and c.rules:
            ops = [op for op, _v in c.rules]
            if code == "between":
                return sorted(ops) == ["ge", "le"] and c.join == "and"
            return len(ops) == 1 and ops[0] == code
        return False

    def _rule_action(self, menu: QMenu, code: str, text: str):
        a = menu.addAction(text)
        if self._is_current(code):
            a.setCheckable(True)
            a.setChecked(True)
        a.triggered.connect(lambda _c=False, k=code: self._rule(k))
        return a

    def _fill_rule_menu(self, m: QMenu):
        if self.kind == "number":
            items = [("eq", "Bằng…"), ("ne", "Không bằng…"), ("gt", "Lớn hơn…"), ("ge", "Lớn hơn hoặc bằng…"),
                     ("lt", "Nhỏ hơn…"), ("le", "Nhỏ hơn hoặc bằng…"), ("between", "Trong khoảng…"), None,
                     ("top", "10 giá trị đầu…"), ("above", "Trên trung bình"), ("below", "Dưới trung bình"), None,
                     ("custom", "Bộ lọc tự chọn…")]
        elif self.kind == "date":  # như “Bộ lọc ngày” của Excel
            items = [("eq", "Bằng…"), ("lt", "Trước…"), ("gt", "Sau…"), ("between", "Giữa…"), None]
            items += [(f"dyn:{c[0]}", c[1]) if c else None for c in C.DATE_DYNAMIC]
            items += [None, ("period", "Tất cả ngày trong khoảng thời gian"), None, ("custom", "Bộ lọc tự chọn…")]
        else:
            items = [("eq", "Bằng…"), ("ne", "Không bằng…"), None, ("bw", "Bắt đầu bằng…"), ("ew", "Kết thúc bằng…"),
                     None, ("ct", "Chứa…"), ("nct", "Không chứa…"), None, ("custom", "Bộ lọc tự chọn…")]
        for it in items:
            if it is None:
                m.addSeparator()
            elif it[0] == "period":
                sub = m.addMenu(it[1])
                for q in range(1, 5):
                    self._rule_action(sub, f"dyn:q{q}", f"Quý {q}")
                sub.addSeparator()
                for mo in range(1, 13):
                    self._rule_action(sub, f"dyn:m{mo}", C.MONTH_VI[mo - 1])
            else:
                self._rule_action(m, it[0], it[1])

    # ---------- cây giá trị ----------
    def _new_item(self, parent, text, n=None, key=None, special=None, tristate=False):
        it = QTreeWidgetItem(parent)
        it.setText(0, text)
        if n is not None:
            it.setText(1, f"{n:,}".replace(",", "."))
            it.setForeground(1, QColor("#777"))
            it.setTextAlignment(1, ival(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
        fl = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
        if tristate:
            fl |= Qt.ItemFlag.ItemIsAutoTristate
        it.setFlags(fl)
        if key is not None:
            it.setData(0, ROLE_KEY, key)
        if special is not None:
            it.setData(0, ROLE_SPECIAL, special)
            it.setFirstColumnSpanned(True)  # dòng “(Chọn tất cả…)” chiếm cả hai cột, không bị cắt chữ
        return it

    def _n(self, idxs) -> int:
        return sum(self.entries[i]["n"] for i in idxs)

    def _leaf(self, parent, text, idxs, hay, tip=None, blank=False):
        it = self._new_item(parent, text, self._n(idxs), key=len(self.leaf_items))
        if tip:
            it.setToolTip(0, tip)
        it.setCheckState(0, CHECKED if any(self.entries[i]["on"] for i in idxs) else UNCHECKED)
        self.leaf_items.append(it)
        self.leaf_idx.append(list(idxs))
        self.leaf_blank.append(bool(blank))
        self.hay.append(C.fold(hay))
        return it

    def _fill_tree(self):
        self._busy = True
        t = self.tree
        t.setUpdatesEnabled(False)
        try:
            t.clear()
            self.leaf_items, self.leaf_idx, self.leaf_blank, self.hay = [], [], [], []
            self.it_all = self._new_item(t, ALL_TEXT, special="all")
            self.it_add = self._new_item(t, ADD_TEXT, special="add")
            self.it_add.setCheckState(0, UNCHECKED)
            self.it_add.setToolTip(0, "Giữ thêm các mục đã tích trước khi tìm (bộ lọc cũ của cột) cùng với kết quả tìm.")
            self.it_add.setHidden(True)
            if self.kind == "date":
                self._fill_dates(t)
            else:
                for i, g in enumerate(self.entries):
                    li = self._leaf(t, g["disp"] if g["disp"] != "" else "''", [i], "" if g["blank"] else g["disp"],
                                    blank=g["blank"])
                    if len(g["disp"]) > 60:
                        li.setToolTip(0, K.tip(g["disp"]))
        finally:
            t.setUpdatesEnabled(True)
            self._busy = False
        self._sync_all()

    def _fill_dates(self, t):
        """Năm (mới → cũ) ▸ Tháng Giêng… ▸ ngày (▸ giờ nếu cột có giờ), như danh sách lọc ngày của Excel; giá trị không
        phải ngày xếp sau, “(Trống)” cuối cùng."""
        years = {}
        whole = {}  # (năm, tháng) → giá trị chỉ có tháng/năm
        undated = []
        for i, g in enumerate(self.entries):
            if g["blank"]:
                continue
            dt = g.get("dt")
            if dt is None:
                undated.append(i)
                continue
            d, tm = dt
            months = years.setdefault(d.year, {})
            if g.get("mon"):
                months.setdefault(d.month, {})
                whole.setdefault((d.year, d.month), []).append(i)
                continue
            months.setdefault(d.month, {}).setdefault(d.day, []).append((tm, i))
        for y in sorted(years, reverse=True):
            months = years[y]
            yi = self._new_item(t, str(y), self._n([i for ds in months.values() for its in ds.values() for _t, i in its]
                                                   + [i for mo in months for i in whole.get((y, mo), [])]),
                                tristate=True)
            for mo in sorted(months):
                days = months[mo]
                wh = whole.get((y, mo), [])
                mhay = f"{mo:02d}/{y} {mo}/{y} {y}-{mo:02d} {C.MONTH_VI[mo - 1]} thang {mo} {y}"
                if not days:  # cột tháng/năm: tháng là mục lá
                    self._leaf(yi, C.MONTH_VI[mo - 1], wh, mhay, tip=f"{mo:02d}/{y}")
                    continue
                mi = self._new_item(yi, C.MONTH_VI[mo - 1], self._n([i for its in days.values() for _t, i in its] + wh),
                                    tristate=True)
                if wh:
                    self._leaf(mi, "(cả tháng)", wh, mhay, tip=f"{mo:02d}/{y}")
                for dd in sorted(days):
                    its = days[dd]
                    day = _dt.date(y, mo, dd)
                    base = f"{day:%d/%m/%Y} {dd}/{mo}/{y} {day:%Y-%m-%d} {C.MONTH_VI[mo - 1]} thang {mo}"
                    if any(tm is not None and tm != C.MIDNIGHT for tm, _i in its):
                        di = self._new_item(mi, f"{dd:02d}", self._n(i for _t, i in its), tristate=True)
                        di.setToolTip(0, day.strftime("%d/%m/%Y"))
                        by_t = collections.OrderedDict()
                        for tm, i in sorted(its, key=lambda x: x[0] or C.MIDNIGHT):
                            by_t.setdefault(tm or C.MIDNIGHT, []).append(i)
                        secs = any(tm.second for tm in by_t)
                        for tm, idxs in by_t.items():
                            txt = tm.strftime("%H:%M:%S" if secs else "%H:%M")
                            self._leaf(di, txt, idxs, f"{base} {txt}", tip=f"{day:%d/%m/%Y} {txt}")
                    else:
                        self._leaf(mi, f"{dd:02d}", [i for _t, i in its], base, tip=day.strftime("%d/%m/%Y"))
        for i in undated:  # chữ không phải ngày trong cột ngày (như Excel liệt kê riêng)
            g = self.entries[i]
            self._leaf(t, g["disp"] if g["disp"] != "" else "''", [i], g["disp"])
        for i, g in enumerate(self.entries):
            if g["blank"]:
                self._leaf(t, g["disp"], [i], "", blank=True)
        if len(years) <= 2:
            t.expandToDepth(0)

    def _notes(self):
        notes = []
        if self._other:
            notes.append("Danh sách chỉ gồm các dòng còn hiện theo bộ lọc của cột khác.")
        if self.truncated:
            notes.append(f"Cột có {self.truncated:,} giá trị khác nhau; hiện {MAX_ITEMS:,} giá trị đầu — dùng ô tìm hoặc "
                         "bộ lọc văn bản.".replace(",", "."))
        if self.kind == "date" and self.vtype == "text":
            dated = [g for g in self.entries if g.get("dt") is not None]
            if dated and all(g.get("mon") for g in dated):
                notes.append("Cột chữ chứa tháng/năm: xếp theo năm ▸ tháng.")
            else:
                notes.append("Cột chữ chứa ngày: xếp theo năm ▸ tháng ▸ ngày.")
        if self.kind == "number" and self.vtype == "text":
            notes.append("Cột chữ chứa số: xếp và lọc theo giá trị số.")
        if self._gather_error:
            notes.append(self._gather_error)
        if not self.entries:
            notes.append("Không có dòng nào.")
        if notes:
            self.note.setText(" ".join(notes))
            self.note.show()

    # ---------- tích / tìm ----------
    def _visible(self, it) -> bool:
        p = it
        while p is not None:
            if p.isHidden():
                return False
            p = p.parent()
        return True

    def _visible_leaves(self):
        return [li for li in self.leaf_items if self._visible(li)]

    def searching(self) -> bool:
        return bool(C.fold(self.search.text().strip()))

    @_guard
    def _sync_all(self):
        if _dead(self) or _dead(self.tree):
            return
        vis = self._visible_leaves()
        n_on = sum(1 for li in vis if li.checkState(0) == CHECKED)
        st = CHECKED if vis and n_on == len(vis) else (UNCHECKED if n_on == 0 else PARTIAL)
        self._busy = True
        try:
            self.it_all.setCheckState(0, st)
        finally:
            self._busy = False
        ok = n_on > 0
        if not ok and self.searching() and self.it_add.checkState(0) == CHECKED and self._saved:
            ok = any(s == CHECKED for s in self._saved)  # chỉ giữ bộ lọc cũ: vẫn cho OK
        self.ok.setEnabled(ok)

    @_guard
    def _item_changed(self, item, column):
        if self._busy or column != 0:
            return
        sp = item.data(0, ROLE_SPECIAL)
        if sp == "all":
            st = item.checkState(0)
            if st == PARTIAL:
                st = CHECKED
            self._busy = True
            self.tree.setUpdatesEnabled(False)
            try:
                for li in self._visible_leaves():
                    li.setCheckState(0, st)
                item.setCheckState(0, st)
            finally:
                self.tree.setUpdatesEnabled(True)
                self._busy = False
            self._sync_all()
            return
        self._sync_timer.start()  # mục lá, năm/tháng (Qt tự tích các mục con): cập nhật một lần

    @_guard
    def _search_changed(self, _text: str):
        if len(self.leaf_items) > 2000:
            self._stimer.start()
        else:
            self._apply_search()

    @_guard
    def _apply_search(self):
        if _dead(self) or _dead(self.tree):
            return
        q = C.fold(self.search.text().strip())
        rx = None
        if q and ("*" in q or "?" in q):
            try:
                rx = re.compile(C.wildcard_regex(q), re.IGNORECASE | re.DOTALL)
            except re.error:
                rx = None
        if q and self._saved is None:
            self._saved = [li.checkState(0) for li in self.leaf_items]
        self._busy = True
        self.tree.setUpdatesEnabled(False)
        try:
            for k, li in enumerate(self.leaf_items):
                if not q:
                    hit = True
                elif self.leaf_blank[k]:
                    hit = False  # như Excel: khi tìm không hiện “(Trống)”
                elif rx is not None:
                    hit = rx.search(self.hay[k]) is not None
                else:
                    hit = q in self.hay[k]
                li.setHidden(not hit)
                if q:
                    li.setCheckState(0, CHECKED if hit else UNCHECKED)  # như Excel: mọi kết quả tìm được tích sẵn
            self._update_parents(expand=bool(q))
            if not q and self._saved is not None:
                for li, st in zip(self.leaf_items, self._saved):
                    li.setCheckState(0, st)
                self._saved = None
                self.it_add.setCheckState(0, UNCHECKED)
            self.it_all.setText(0, ALL_FOUND_TEXT if q else ALL_TEXT)
            self.it_add.setHidden(not q)
        finally:
            self.tree.setUpdatesEnabled(True)
            self._busy = False
        self._sync_all()

    def _update_parents(self, expand: bool = False):
        """Năm / tháng / ngày (có giờ) hiện khi còn ít nhất một mục con hiện; khi tìm thì mở ra để thấy kết quả."""
        def walk(it):
            if it.childCount() == 0:
                return not it.isHidden()
            shown = False
            for c in range(it.childCount()):
                shown = walk(it.child(c)) or shown
            it.setHidden(not shown)
            if expand and shown:
                it.setExpanded(True)
            return shown

        for k in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(k)
            if it.childCount():
                walk(it)

    # ---------- hành động ----------
    def _sort(self, asc: bool):
        col, fi, tf = self.col, self.fi, self.tf
        expr = None
        if self.vtype == "text" and self.kind == "date":
            expr = C.text_date_sort_expr(self.name, self.dorder or "dmy")
        elif self.vtype == "text" and self.kind == "number":
            expr = C.text_number_sort_expr(self.name, self.nstyle or "comma")
        self.close()
        tf.sort(col, fi, asc, expr)

    def _clear(self):
        tf, name = self.tf, self.name
        self.close()
        tf.clear_filter(name)

    def _return_pressed(self):
        if self.ok.isEnabled():
            self._accept()

    def keyPressEvent(self, ev):  # noqa: N802
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            ev.accept()
            self._return_pressed()  # Enter ở bất cứ đâu trong hộp = OK (như Excel)
            return
        super().keyPressEvent(ev)

    def picked_leaves(self) -> set:
        """Các mục lá sẽ giữ khi bấm OK."""
        if self.searching():
            picked = {k for k, li in enumerate(self.leaf_items) if li.checkState(0) == CHECKED and self._visible(li)}
            if self.it_add.checkState(0) == CHECKED and self._saved is not None:
                picked |= {k for k, st in enumerate(self._saved) if st == CHECKED}
            return picked
        return {k for k, li in enumerate(self.leaf_items) if li.checkState(0) == CHECKED}

    def _accept(self):
        if self._done:
            return
        try:
            self._sync_all()
            if not self.ok.isEnabled():
                return
            self._done = True
            self._accept_impl()
        except Exception as e:  # noqa: BLE001 — báo ra thanh thông báo, không im lặng như 
            log(f"FilterPopup._accept: {e}")
            tf, alias = self.tf, self.alias
            try:
                self.close()
            except RuntimeError:
                pass
            tf.warn(f"Không áp dụng được bộ lọc cột «{alias}»: {e}")

    def _accept_impl(self):
        picked = self.picked_leaves()
        everything = len(picked) == len(self.leaf_items) and not self.truncated
        chosen, blanks = [], False
        for k in sorted(picked):
            for i in self.leaf_idx[k]:
                g = self.entries[i]
                if g["blank"]:
                    blanks = True
                    chosen += [v for v in g["raws"] if not C.is_null(v)]  # chuỗi rỗng ''
                else:
                    chosen += g["raws"]
        tf, fi, name = self.tf, self.fi, self.name
        kind, vtype, dorder, is_dt = self.kind, self.vtype, self.dorder, self.is_dt
        self._remember_size()
        self.close()
        if everything:
            tf.clear_filter(name)
            return
        all_raws = [v for v in tf.layer.uniqueValues(fi) if not C.is_null(v)]
        kk = {_key(v) for v in chosen}
        others = [v for v in all_raws if _key(v) not in kk]
        cf = C.ColFilter(field=name, mode="values", kind=kind, selected=chosen, blanks=blanks, others=others,
                         is_datetime=is_dt, vtype=vtype, dorder=dorder)
        finish_values(tf, fi, cf)
        tf.set_filter(cf)

    def _rule(self, code: str):
        tf, fi = self.tf, self.fi
        kind, is_dt, alias, name, cur = self.kind, self.is_dt, self.alias, self.name, self.cur
        vtype, dorder = self.vtype, self.dorder
        choices = [g["disp"] for g in self.entries if not g["blank"]][:2000]
        nstyle = self.nstyle
        num_choices = ([g["num"] for g in self.entries if not g["blank"] and g.get("num") is not None][:2000]
                       if kind == "number" else [])
        self._remember_size()
        self.close()

        def run():
            if tf.dead():
                return
            try:
                if code.startswith("dyn:"):
                    cf = C.ColFilter(field=name, mode="dyn", kind="date", dyn=code[4:], is_datetime=is_dt, vtype=vtype,
                                     dorder=dorder)
                    tf.set_filter(build_rule_filter(tf, fi, cf))
                    return
                if code in ("above", "below"):
                    cf = C.ColFilter(field=name, mode="avg", kind=kind, avg="above" if code == "above" else "below",
                                     vtype=vtype, nstyle=nstyle)
                    tf.set_filter(build_rule_filter(tf, fi, cf))
                    return
                if code == "top":
                    d = TopDialog(tf.view, alias, cur.top if cur is not None and cur.mode == "top" else None)
                    if fit_exec(d) != QDialog.DialogCode.Accepted:
                        return
                    cf = C.ColFilter(field=name, mode="top", kind=kind, top=d.result_top(), vtype=vtype,
                                     nstyle=nstyle)
                    tf.set_filter(build_rule_filter(tf, fi, cf))
                    return
                d = CustomFilterDialog(tf.view, alias, kind, choices, num_choices, code, cur)
                if fit_exec(d) != QDialog.DialogCode.Accepted:
                    return
                rules, join = d.result_rules()
                if not rules:
                    return
                mode = "number" if kind == "number" else ("date" if kind == "date" else "text")
                cf = C.ColFilter(field=name, mode=mode, kind=kind, rules=rules, join=join, is_datetime=is_dt,
                                 vtype=vtype, dorder=dorder, nstyle=nstyle)
                tf.set_filter(build_rule_filter(tf, fi, cf))
            except Exception as e:  # noqa: BLE001
                log(f"FilterPopup._rule: {e}")
                tf.warn(f"Không áp dụng được bộ lọc cột «{alias}»: {e}")

        QTimer.singleShot(0, _guard(run))

    def _remember_size(self):
        try:
            S.put("colfilter_popup_w", int(self.width()))
            S.put("colfilter_popup_h", int(self.height()))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.col_filter:FilterPopup._remember_size", _td_e)

    def closeEvent(self, ev):  # noqa: N802
        self._remember_size()
        if self.tf.popup is self:
            self.tf.popup = None
        super().closeEvent(ev)

    # ---------- vị trí ----------
    def show_at(self, btn):
        hdr = self.tf.view.horizontalHeader()
        x = hdr.sectionViewportPosition(self.col)
        pt = hdr.viewport().mapToGlobal(QPoint(max(0, x), hdr.viewport().height()))
        if btn is not None and not _dead(btn) and btn.isVisible():
            bp = btn.mapToGlobal(QPoint(btn.width(), btn.height()))
            pt = QPoint(max(pt.x(), bp.x() - self.width()), bp.y())
        scr = QGuiApplication.screenAt(pt) or QGuiApplication.primaryScreen()
        if scr is not None:
            ag = scr.availableGeometry()
            x = min(max(ag.left(), pt.x()), ag.right() - self.width())
            y = pt.y()
            if y + self.height() > ag.bottom():
                y = max(ag.top(), ag.bottom() - self.height())
            pt = QPoint(x, y)
        self.move(pt)
        self.show()
        self.search.setFocus()


# ---------------- hộp lọc tự chọn ----------------
class CustomFilterDialog(_td_QDialog):
    """Bộ lọc tự chọn như Excel: 2 điều kiện, VÀ / HOẶC; chữ có ? và *."""

    def __init__(self, parent, alias: str, kind: str, choices, num_choices, preset: str, cur=None):
        super().__init__(parent)
        self.kind = kind
        self.setWindowTitle(f"Bộ lọc tự chọn — {alias}")
        ops = C.NUM_OPS if kind == "number" else (C.DATE_OPS if kind == "date" else C.TEXT_OPS)
        self.ops = ops
        lay = QVBoxLayout(self)
        head = _td_QLabel(f"Giữ các dòng có «{alias}»:")
        head.setTextFormat(Qt.TextFormat.PlainText)
        lay.addWidget(head)
        g = QGridLayout()
        self.op1, self.v1 = self._op_combo(False), self._value_widget(choices, num_choices)
        self.op2, self.v2 = self._op_combo(True), self._value_widget(choices, num_choices)
        g.addWidget(self.op1, 0, 0)
        g.addWidget(self.v1, 0, 1)
        jl = QHBoxLayout()
        self.r_and = _td_QRadioButton("VÀ")
        self.r_or = _td_QRadioButton("HOẶC")
        self.r_and.setChecked(True)
        grp = QButtonGroup(self)
        grp.addButton(self.r_and)
        grp.addButton(self.r_or)
        jl.addWidget(self.r_and)
        jl.addWidget(self.r_or)
        jl.addStretch(1)
        g.addLayout(jl, 1, 0, 1, 2)
        g.addWidget(self.op2, 2, 0)
        g.addWidget(self.v2, 2, 1)
        g.setColumnStretch(1, 1)
        lay.addLayout(g)
        if kind not in ("number", "date"):
            n = _td_QLabel("Dùng ? thay một ký tự bất kỳ, * thay một chuỗi ký tự bất kỳ. Không phân biệt chữ hoa / thường.")
            n.setWordWrap(True)
            n.setStyleSheet("color: #555;")
            lay.addWidget(n)
        self.err = _td_QLabel("")
        self.err.setStyleSheet("color: #c62828;")
        self.err.hide()
        lay.addWidget(self.err)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(520, self.sizeHint().height())
        self._preset(preset, cur)

    def _op_combo(self, optional: bool) -> QComboBox:
        cb = QComboBox(self)
        if optional:
            cb.addItem("(không dùng)", "")
        for code, text in self.ops:
            cb.addItem(text, code)
        return cb

    def _value_widget(self, choices, num_choices):
        if self.kind == "date":
            w = QDateEdit(self)
            w.setCalendarPopup(True)
            w.setDisplayFormat("dd/MM/yyyy")
            w.setDate(QDate.currentDate())
            return w
        cb = QComboBox(self)
        cb.setEditable(True)
        cb.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        if self.kind == "number":
            for v in num_choices[:500]:
                cb.addItem(C.fmt_number(v), v)
        else:
            cb.addItems([c for c in choices[:2000]])
        cb.setCurrentIndex(-1)
        cb.setEditText("")
        return cb

    def _set_op(self, cb: QComboBox, code: str):
        i = cb.findData(code)
        if i >= 0:
            cb.setCurrentIndex(i)

    def _set_val(self, w, v):
        if self.kind == "date":
            d = QDate.fromString(C._date_key(v) or str(v), "yyyy-MM-dd")
            if d.isValid():
                w.setDate(d)
        elif self.kind == "number":
            w.setEditText(C.fmt_number(v))
        else:
            w.setEditText(str(v))

    def _preset(self, preset: str, cur):
        if cur is not None and cur.mode in ("text", "number", "date") and cur.rules and preset == "custom":
            self._set_op(self.op1, cur.rules[0][0])
            self._set_val(self.v1, cur.rules[0][1])
            if len(cur.rules) > 1:
                self._set_op(self.op2, cur.rules[1][0])
                self._set_val(self.v2, cur.rules[1][1])
            (self.r_and if cur.join == "and" else self.r_or).setChecked(True)
            return
        if preset == "between":
            self._set_op(self.op1, "ge")
            self._set_op(self.op2, "le")
            self.r_and.setChecked(True)
        elif preset not in ("custom", ""):
            self._set_op(self.op1, preset)

    def _value(self, w):
        if self.kind == "date":
            return w.date().toString("yyyy-MM-dd")
        txt = w.currentText()
        if self.kind == "number":
            i = w.findText(txt)
            if i >= 0 and w.itemData(i) is not None and C.parse_number(txt) is not None:
                return float(w.itemData(i))
            return C.parse_number(txt)
        return txt

    def result_rules(self):
        rules = []
        for op_cb, w, opt in ((self.op1, self.v1, False), (self.op2, self.v2, True)):
            code = op_cb.currentData()
            if not code:
                continue
            v = self._value(w)
            if self.kind == "number" and v is None:
                return None, None
            if opt and self.kind not in ("number", "date") and v == "":
                continue  # điều kiện thứ hai để trống: bỏ qua
            rules.append((code, v))
        return rules, ("and" if self.r_and.isChecked() else "or")

    def _ok(self):
        rules, _j = self.result_rules()
        if rules is None:
            self.err.setText("Giá trị số không đọc được (VD 12, 3,5 hoặc 1.234,5).")
            self.err.show()
            return
        if not rules:
            self.err.setText("Chưa có điều kiện nào.")
            self.err.show()
            return
        self.accept()


class TopDialog(_td_QDialog):
    """10 giá trị đầu: lớn nhất / nhỏ nhất, n mục hoặc n %."""

    def __init__(self, parent, alias: str, cur=None):
        super().__init__(parent)
        self.setWindowTitle(f"10 giá trị đầu — {alias}")
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(_td_QLabel("Hiện"))
        self.which = QComboBox(self)
        self.which.addItem("lớn nhất", "top")
        self.which.addItem("nhỏ nhất", "bottom")
        self.n = QDoubleSpinBox(self)
        self.n.setDecimals(0)
        self.n.setRange(1, 1000000)
        self.n.setValue(10)
        self.unit = QComboBox(self)
        self.unit.addItem("mục", "items")
        self.unit.addItem("%", "percent")
        for w in (self.which, self.n, self.unit):
            row.addWidget(w)
        lay.addLayout(row)
        if cur:
            n, unit, which = cur
            self.n.setValue(float(n))
            self.unit.setCurrentIndex(max(0, self.unit.findData(unit)))
            self.which.setCurrentIndex(max(0, self.which.findData(which)))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def result_top(self):
        return (float(self.n.value()), self.unit.currentData(), self.which.currentData())
