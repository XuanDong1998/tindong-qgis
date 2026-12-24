"""một mẫu cho mọi hộp thoại và khung của plugin (G3, G4). Gọi từ ui/fit.prepare (hộp thoại) và
ui/window_mode.DockWindowSwitch (khung neo).

G4  tiêu đề “<Chức năng> — Forest and Parcel Toolkit” (bỏ số phiên bản, bỏ tên plugin lặp); nút chuẩn của Qt chữ Việt (Lưu, Hủy, Đóng…).
G3  nút “?” và phím F1 mở đúng mục trong hướng dẫn (docs/huong_dan.html#neo); chữ hướng dẫn dài trong hộp thu vào
    khung “ⓘ Giải thích” — lần đầu mở hộp thì mở sẵn, từ lần sau thu gọn, chỉ hiện một câu tóm tắt. Không thu: nhãn
    trạng thái / kết quả (nhãn là thuộc tính của hộp — mã đổi chữ lúc chạy), nhãn có liên kết, nhãn đặt thuộc tính
    td_keep (chữ đồng ý gửi dữ liệu, thông báo quyền riêng tư). Nhãn đã thu mà mã đổi chữ thì tự bung ra đầy đủ."""
from __future__ import annotations

import html
import os
import re

from qgis.PyQt.QtCore import QEvent, QObject, Qt, QUrl
from qgis.PyQt.QtGui import QDesktopServices, QKeySequence
from qgis.PyQt.QtWidgets import (QAbstractButton, QBoxLayout, QDialogButtonBox, QFormLayout, QGridLayout, QHBoxLayout,
                                 QLabel,
                                 QMessageBox, QShortcut, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from .. import settings as S
from ..core import safe as K
from ..core.log import note as _note
from ..i18n.qtx import QLabel as _td_QLabel, QToolButton as _td_QToolButton

APP = "Forest and Parcel Toolkit"
SUFFIX = f" — {APP}"
GUIDE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "huong_dan.html")

# lớp hộp / khung → mục trong hướng dẫn (id trong docs/huong_dan.html)
ANCHORS = {
    "CoordDock": "thuc-dia", "CoordTableDialog": "thuc-dia", "JumpDialog": "thuc-dia", "OcrDialog": "thuc-dia",
    "PhotoDock": "anh-thuc-dia", "CustomFilterDialog": "bang", "TopDialog": "bang", "ValuePicker": "bang",
    "ExcelExportDialog": "bang", "ImportDialog": "bang", "DiagnoseDialog": "loi",
    "FieldManagerDialog": "quan-ly-truong", "IdentDialog": "nhan-dien-lop", "LabelsDialog": "lop-ban-do",
    "LotNumDialog": "danh-so-lo", "PackDialog": "don-lop", "CnbdDialog": "cnbd-hau-to", "SttDialog": "stt-moi",
    "PivotDialog": "bang-tong-hop", "QADock": "kiem-tra-lop", "SelFieldsDialog": "truong-hien-them",
    "SettingsDialog": "cai-dat", "StyleDialog": "lop-ban-do", "TextConvDialog": "chuyen-ma",
    "ThematicDialog": "to-mau-truong", "BackupDialog": "quan-ly-truong-mapinfo", "FindAllDock": "tim-lo",
    "FindReplaceDialog": "tim-va-thay", "AttrBrushDock": "choi-thuoc-tinh", "CogoDialog": "goc-canh",
}
DOCK_ANCHORS: dict = {}


# ---------------------------------------------------------------- G4: tiêu đề
_VER = re.compile(r"\s*\(\s*\d+\.\d+(\.\d+)?\s*\)\s*$")
_FULL = re.compile(r"\s*[·•—–\-:]?\s*Forest and Parcel Toolkit\s*[–-]\s*Giám sát rừng\s*", re.I)


def norm_title(t: str) -> str:
    """“X — Forest and Parcel Toolkit” từ mọi kiểu cũ: “Forest and Parcel Toolkit · X”, “X · Forest and Parcel Toolkit”, “Forest and Parcel Toolkit — X”, “X — Forest and Parcel Toolkit”,
    “X · Forest and Parcel Toolkit · Forest and Parcel Toolkit”, “Trợ lý Forest and Parcel Toolkit”, “X” (chưa có tên plugin). Phần giữa của X giữ nguyên. Rỗng → “Forest and Parcel Toolkit”."""
    s = _VER.sub("", str(t or "").strip())
    s = _FULL.sub(" · ", s).strip(" ·•—–-:")
    toks = re.split(r"(\s+[·•—–]\s+|\s+-\s+)", s)
    texts = toks[0::2]
    seps = toks[1::2]
    out = ""
    for i, txt in enumerate(texts):
        if txt.strip().lower() in ("forest and parcel toolkit", "tín đông", "tin dong", ""):
            continue
        out += (seps[i - 1] if out and i > 0 else "") + txt.strip()
    out = re.sub(r"^Forest and Parcel Toolkit\s+(?=\S)", "", out).strip()
    out = re.sub(r"\s+Forest and Parcel Toolkit$", "", out).strip(" ·•—–-:")
    if not out:
        return APP
    out = out[:1].upper() + out[1:]
    return out + SUFFIX


# ---------------------------------------------------------------- G4: chữ nút chuẩn
VI_BUTTONS = (
    (QDialogButtonBox.StandardButton.Ok, ("OK", "&OK"), "Đồng ý"),
    (QDialogButtonBox.StandardButton.Save, ("Save", "&Save"), "Lưu"),
    (QDialogButtonBox.StandardButton.Cancel, ("Cancel", "&Cancel"), "Hủy"),
    (QDialogButtonBox.StandardButton.Close, ("Close", "&Close"), "Đóng"),
    (QDialogButtonBox.StandardButton.Apply, ("Apply", "&Apply"), "Áp dụng"),
    (QDialogButtonBox.StandardButton.Yes, ("Yes", "&Yes"), "Có"),
    (QDialogButtonBox.StandardButton.No, ("No", "&No"), "Không"),
    (QDialogButtonBox.StandardButton.Reset, ("Reset",), "Đặt lại"),
    (QDialogButtonBox.StandardButton.RestoreDefaults, ("Restore Defaults",), "Mặc định"),
    (QDialogButtonBox.StandardButton.Discard, ("Discard",), "Bỏ"),
    (QDialogButtonBox.StandardButton.Open, ("Open", "&Open"), "Mở"),
    (QDialogButtonBox.StandardButton.Retry, ("Retry", "&Retry"), "Thử lại"),
    (QDialogButtonBox.StandardButton.Ignore, ("Ignore", "&Ignore"), "Bỏ qua"),
    (QDialogButtonBox.StandardButton.Abort, ("Abort", "&Abort"), "Dừng"),
    (QDialogButtonBox.StandardButton.Help, ("Help", "&Help"), "?"),
)


def _ui_vi() -> bool:
    try:
        from .. import i18n as I18N

        return I18N.ui_lang() == "vi"
    except Exception as e:  # noqa: BLE001 — không đọc được ngôn ngữ: coi như tiếng Việt
        _note("ui.dlg450:ui_lang", e)
        return True


def vi_buttons(box) -> None:
    """Nút chuẩn của Qt (QDialogButtonBox / QMessageBox) đang mang chữ tiếng Anh mặc định → chữ Việt. Nút mã đã đặt chữ
    riêng (vd “Chạy”) giữ nguyên."""
    for sb, en, vi in VI_BUTTONS:
        try:
            b = box.button(sb)
        except (RuntimeError, TypeError):
            continue
        if b is not None and b.text().replace("&", "") in {e.replace("&", "") for e in en}:
            b.setText(vi)


def tidy_buttons(dlg) -> None:
    if not _ui_vi():
        return
    for bb in QWidget.findChildren(dlg, QDialogButtonBox):
        vi_buttons(bb)


# ---------------------------------------------------------------- G3: hướng dẫn tại chỗ
def open_guide(anchor: str = "") -> bool:
    """User guide next to the plugin, in the interface language (docs/guide_<lang>.html; English when missing)."""
    from .. import i18n as I18N

    folder = os.path.dirname(GUIDE)
    path = os.path.join(folder, f"guide_{I18N.ui_lang()}.html")
    if not os.path.exists(path):
        path = os.path.join(folder, "guide_en.html")
    if not os.path.exists(path):
        return False
    url = QUrl.fromLocalFile(path)
    if anchor:
        url.setFragment(anchor)
    return bool(QDesktopServices.openUrl(url))


def anchor_for(w) -> str:
    v = w.property("td_help_anchor")
    if isinstance(v, str) and v:
        return v
    for cls in type(w).__mro__:
        a = ANCHORS.get(cls.__name__)
        if a:
            return a
    return ""


def help_button(anchor: str, parent=None) -> QToolButton:
    b = _td_QToolButton(parent)
    b.setObjectName("td_help")
    b.setText("?")
    b.setAutoRaise(True)
    b.setToolTip("Hướng dẫn mục này (F1)")
    b.clicked.connect(lambda _c=False, a=anchor: open_guide(a))
    return b


def _layout_pos(w):
    """(layout, chỉ số) của ô `w` trong layout của ô cha (tìm cả layout lồng)."""
    p = w.parentWidget()
    if p is None or p.layout() is None:
        return None

    def find(lay):
        for i in range(lay.count()):
            it = lay.itemAt(i)
            if it.widget() is w:
                return lay, i
            if it.layout() is not None:
                r = find(it.layout())
                if r:
                    return r
        return None

    return find(p.layout())


def add_help(dlg) -> None:
    if QWidget.findChild(dlg, QWidget, "td_help") is not None or isinstance(dlg, QMessageBox):
        return
    anchor = anchor_for(dlg)
    dlg.setProperty("td_help_anchor", anchor)
    sc = QShortcut(QKeySequence(Qt.Key.Key_F1), dlg)
    sc.setContext(Qt.ShortcutContext.WindowShortcut)
    sc.activated.connect(lambda a=anchor: open_guide(a))
    boxes = [bb for bb in QWidget.findChildren(dlg, QDialogButtonBox) if bb.window() is dlg]
    if boxes:
        bb = boxes[-1]
        b = bb.addButton("?", QDialogButtonBox.ButtonRole.HelpRole)
        b.setObjectName("td_help")
        b.setToolTip("Hướng dẫn mục này (F1)")
        b.setMaximumWidth(max(32, b.fontMetrics().horizontalAdvance("?") + 24))
        b.clicked.connect(lambda _c=False, a=anchor: open_guide(a))
        return
    lay = QWidget.layout(dlg)    # gọi qua lớp: hộp có thể có ô tên “layout”, “width”… (test_fit)
    if isinstance(lay, QBoxLayout) and lay.direction() == QBoxLayout.Direction.TopToBottom:
        for i in range(lay.count() - 1, max(-1, lay.count() - 4), -1):   # hàng nút ở đáy hộp
            sub = lay.itemAt(i).layout()
            if isinstance(sub, QBoxLayout) and sub.direction() == QBoxLayout.Direction.LeftToRight and any(
                    isinstance(sub.itemAt(j).widget(), QAbstractButton) for j in range(sub.count())):
                sub.insertWidget(0, help_button(anchor))
                return
    _Corner(dlg, help_button(anchor, dlg))


class _Corner(QObject):
    """Nút “?” nổi ở góc phải trên cho hộp không có hàng nút."""

    def __init__(self, host, button):
        super().__init__(host)
        self.host, self.b = host, button
        button.raise_()
        host.installEventFilter(self)
        self._place()

    def _place(self):
        try:
            s = self.b.sizeHint()
            self.b.setGeometry(QWidget.width(self.host) - s.width() - 4, 2, s.width(), s.height())
            self.b.raise_()
        except RuntimeError:
            pass
        except Exception as e:  # noqa: BLE001 — lỗi trong eventFilter làm PyQt dừng cả QGIS: chỉ ghi sổ
            _note("ui.dlg450:corner", e)

    def eventFilter(self, obj, ev):  # noqa: N802
        if ev.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self._place()
        return False


def add_dock_help(switch_button, key: str) -> None:
    """Khung neo (Xem ảnh lô, Ảnh vệ tinh, Tách lô, Xem trước trích lục): nút “?” đặt ngay sau nút Cửa sổ riêng."""
    anchor = DOCK_ANCHORS.get(key, "")
    pos = _layout_pos(switch_button)
    if pos is None:
        return
    lay, i = pos
    try:
        b = help_button(anchor)
        if hasattr(lay, "insertWidget"):
            lay.insertWidget(i + 1, b)
        elif hasattr(lay, "addWidget"):
            lay.addWidget(b)
        dock = switch_button.window()
        sc = QShortcut(QKeySequence(Qt.Key.Key_F1), switch_button.parentWidget())
        sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        sc.activated.connect(lambda a=anchor: open_guide(a))
        _ = dock
    except RuntimeError as e:
        _note("ui.dlg450:add_dock_help", e)


def add_help_dock_auto(dock, anchor: str) -> None:
    """Khung neo không có nút Cửa sổ riêng: nút “?” cuối hàng nút đầu khung (không có thì nổi ở góc phải trên) + F1."""
    body = dock.widget() if hasattr(dock, "widget") else None
    if body is None or body.findChild(QWidget, "td_help") is not None:
        return
    dock.setProperty("td_help_anchor", anchor)
    sc = QShortcut(QKeySequence(Qt.Key.Key_F1), body)
    sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
    sc.activated.connect(lambda a=anchor: open_guide(a))
    lay = body.layout()
    if isinstance(lay, QBoxLayout):
        for i in range(min(3, lay.count())):
            sub = lay.itemAt(i).layout()
            if isinstance(sub, QBoxLayout) and sub.direction() == QBoxLayout.Direction.LeftToRight:
                sub.addWidget(help_button(anchor))
                return
    _Corner(body, help_button(anchor, body))


def later_dock_help(dock, anchor: str) -> None:
    from qgis.PyQt.QtCore import QTimer

    QTimer.singleShot(0, lambda d=dock, a=anchor: _safe(add_help_dock_auto, d, a))


def _safe(fn, *a):
    try:
        fn(*a)
    except Exception as e:  # noqa: BLE001
        _note("ui.dlg450:dock_help", e)


# ---------------------------------------------------------------- G3: chữ dài → “ⓘ Giải thích”
EXPLAIN_SEEN = "explain_seen"
LIMIT = 400          # tổng chữ nhãn hiện mặc định tối đa mỗi hộp
MIN_LONG = 120       # chỉ thu các nhãn từ chừng này ký tự trở lên


_BLOCK = re.compile(r"<br\s*/?>|</?(p|div|li|ul|ol|tr|td|th|h\d|table)\b[^>]*>", re.I)


def _plain(s: str) -> str:
    """Chữ thuần của nhãn: thẻ khối (br, p, li…) thành khoảng trắng, thẻ dòng (b, i, span, a) bỏ hẳn — không sinh
    “chữ :” — rồi giải mã thực thể HTML."""
    t = _BLOCK.sub(" ", str(s or ""))
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    return " ".join(t.split())


def _summary(text: str, n: int = 72, sentence: int = 100) -> str:
    """Một dòng tóm tắt: câu đầu (kết thúc . ! ?) nếu dài 25..`sentence` ký tự (câu đầu được viết làm tóm tắt); không
    thì cắt ở dấu “:” “;” “ — ” (từ ký tự thứ 30) hoặc ở ranh giới từ gần n, thêm “…”. Không bao giờ chỉ còn “Tiêu đề:”."""
    t = _plain(text)
    if len(t) <= n:
        return t
    m = re.search(r"[.!?](?=\s|$)", t)
    if m and 25 <= m.end() <= sentence:
        return t[:m.end()]
    cut = None
    for m in re.finditer(r"[:;](?=\s)|\s[—–]\s", t[:n]):
        if m.start() >= 30:
            cut = m.start()
    if cut is None:
        cut = t.rfind(" ", 0, n)
        cut = cut if cut >= n * 0.6 else n
    return t[:cut].rstrip(" ,;:·—–-") + "…"


def _seen(cls: str) -> bool:
    v = str(S.get(EXPLAIN_SEEN, "") or "")
    return v == "*" or cls in v.split(",")


def _mark_seen(cls: str) -> None:
    v = str(S.get(EXPLAIN_SEEN, "") or "")
    if v == "*" or cls in v.split(","):
        return
    S.put(EXPLAIN_SEEN, ",".join([x for x in v.split(",") if x] + [cls]))


class Explain(QWidget):
    """Khung “ⓘ Giải thích”: một câu tóm tắt + nút mở toàn văn; nhãn gốc vẫn là đối tượng cũ (mã cũ dùng được)."""

    def __init__(self, label: QLabel, open_: bool):
        super().__init__()
        self.setObjectName("td_explain")
        self.label = label
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(1)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self.btn = _td_QToolButton()
        self.btn.setObjectName("td_explain_btn")
        self.btn.setCheckable(True)
        self.btn.setAutoRaise(True)
        self.btn.setText("ⓘ Giải thích")
        self.btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.btn.setToolTip("Mở / thu toàn văn hướng dẫn của mục này")
        self.short = _td_QLabel(_summary(label.text()))
        self.short.setWordWrap(True)
        self.short.setTextFormat(Qt.TextFormat.PlainText)     # the summary has its entities decoded
        self.short.setStyleSheet("color:#555;")
        row.addWidget(self.btn, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.short, 1)
        v.addLayout(row)
        v.addWidget(label)
        self.btn.toggled.connect(self._toggle)
        self.btn.setChecked(open_)
        self._toggle(open_)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

    def _toggle(self, on: bool) -> None:
        self.label.setVisible(on)
        self.short.setVisible(not on)

    def release(self) -> None:
        """Mã đổi chữ nhãn lúc chạy (trạng thái, kết quả): hiện đầy đủ, bỏ nút."""
        try:
            self.btn.hide()
            self.short.hide()
            self.label.show()
        except RuntimeError:
            pass


def _wrap(label: QLabel, open_: bool) -> bool:
    pos = _layout_pos(label)
    if pos is None:
        return False
    lay, i = pos
    if not isinstance(lay, QBoxLayout):
        if isinstance(lay, QFormLayout):
            row, role = lay.getWidgetPosition(label)
            if row < 0:
                return False
            lay.removeWidget(label)
            box = Explain(label, open_)
            lay.setWidget(row, role, box)
        elif isinstance(lay, QGridLayout):
            r, c, rs, cs = lay.getItemPosition(i)
            align = lay.itemAt(i).alignment()
            lay.removeWidget(label)
            box = Explain(label, open_)
            lay.addWidget(box, r, c, rs, cs, align)
        else:
            return False
    else:
        stretch = lay.stretch(i)
        lay.removeWidget(label)
        box = Explain(label, open_)
        lay.insertWidget(i, box, stretch)
    orig = label.setText

    def _set_text(text, _orig=orig, _box=box):
        _orig(text)
        _box.release()

    label.setText = _set_text
    return True


def _state_labels(dlg) -> set:
    """Nhãn là thuộc tính của hộp (self.status, self.estimate, self.rows[k]["status"]…): mã đổi chữ lúc chạy — là trạng
    thái, không phải chữ hướng dẫn, nên không thu."""
    out = set()

    def add(v, depth=0):
        if isinstance(v, QLabel):
            out.add(id(v))
        elif depth < 2 and isinstance(v, dict):
            for x in v.values():
                add(x, depth + 1)
        elif depth < 2 and isinstance(v, (list, tuple)):
            for x in v:
                add(x, depth + 1)

    try:
        for v in vars(dlg).values():
            add(v)
    except TypeError:
        pass
    return out


def collapsible(label: QLabel, state=frozenset()) -> bool:
    return (label.wordWrap() and len(_plain(label.text())) >= MIN_LONG and "<a " not in label.text()
            and not label.openExternalLinks() and not label.property("td_keep") and id(label) not in state)


def explain(dlg) -> int:
    """Thu chữ dài: tổng chữ các nhãn đang hiện > LIMIT → thu nhãn dài nhất (≥ MIN_LONG, không có liên kết, không phải
    nhãn trạng thái hay nhãn td_keep) cho tới khi ≤ LIMIT. Trả số nhãn đã thu."""
    cls = type(dlg).__name__
    open_ = not _seen(cls)
    labels = [x for x in QWidget.findChildren(dlg, QLabel) if x.isVisibleTo(dlg) and x.objectName() != "td_explain_short"
              and not isinstance(x.parentWidget(), Explain)]
    total = sum(len(_plain(x.text())) for x in labels)
    state = _state_labels(dlg)
    cand = sorted((x for x in labels if collapsible(x, state)), key=lambda x: -len(_plain(x.text())))
    n = 0
    for x in cand:
        if total <= LIMIT:
            break
        L = len(_plain(x.text()))
        if _wrap(x, open_):
            total -= L - len(_summary(x.text()))
            n += 1
    if n:
        _mark_seen(cls)
    return n


# ---------------------------------------------------------------- G9: gợi ý cho ô số
def _label_for(w) -> str:
    """Chữ của nhãn đứng trước ô (hàng biểu mẫu, hoặc nhãn liền trước trong cùng hàng)."""
    pos = _layout_pos(w)
    if pos is None:
        return ""
    lay, i = pos
    if isinstance(lay, QFormLayout):
        lab = lay.labelForField(w)
        if isinstance(lab, QLabel) and lab.text().strip():
            return _plain(lab.text()).rstrip(":")
    for j in range(i - 1, -1, -1):
        x = lay.itemAt(j).widget()
        if isinstance(x, QLabel) and _plain(x.text()).strip():
            return _plain(x.text()).rstrip(":")
        if x is not None and not isinstance(x, QLabel):
            break
    p = w.parentWidget()   # ô nằm trong một hàng (QWidget) của biểu mẫu
    if p is not None and p is not w.window():
        pp = _layout_pos(p)
        if pp is not None and isinstance(pp[0], QFormLayout):
            lab = pp[0].labelForField(p)
            if isinstance(lab, QLabel):
                return _plain(lab.text()).rstrip(":")
    return ""


def _num(v, dec: int) -> str:
    t = f"{v:,.{dec}f}" if dec else f"{int(round(v)):,}"
    return t.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def spin_tips(dlg) -> int:
    """Ô số chưa có gợi ý: ghi tên tham số, khoảng cho phép và giá trị lúc mở hộp (gợi ý riêng — mặc định, tăng / giảm
    thì kết quả đổi thế nào — viết ở các ô ngưỡng quan trọng)."""
    from qgis.PyQt.QtWidgets import QAbstractSpinBox, QDoubleSpinBox, QSpinBox

    n = 0
    for sp in QWidget.findChildren(dlg, QAbstractSpinBox):
        if not isinstance(sp, (QSpinBox, QDoubleSpinBox)) or sp.toolTip().strip():
            continue
        dec = sp.decimals() if isinstance(sp, QDoubleSpinBox) else 0
        suf = sp.suffix()
        lab = _label_for(sp) or sp.prefix().strip()
        tip = (f"{lab}: " if lab else "") + f"khoảng {_num(sp.minimum(), dec)}–{_num(sp.maximum(), dec)}{suf}"
        if sp.specialValueText():
            tip += f" ({_num(sp.minimum(), dec)} = “{sp.specialValueText()}”)"
        tip += f"; giá trị lúc mở hộp: {sp.text() or _num(sp.value(), dec)}."
        sp.setToolTip(K.tip(tip))
        n += 1
    return n


def standardize(dlg) -> None:
    """Tiêu đề, chữ nút, nút “?” + F1, “ⓘ Giải thích” — mỗi phần lỗi riêng không chặn phần khác."""
    for name, fn in (("title", lambda: dlg.setWindowTitle(norm_title(dlg.windowTitle()))), ("buttons", lambda:
                     tidy_buttons(dlg)), ("help", lambda: add_help(dlg)), ("explain", lambda: explain(dlg)),
                     ("tips", lambda: spin_tips(dlg))):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            _note(f"ui.dlg450:{name}", e)
