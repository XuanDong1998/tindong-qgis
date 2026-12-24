"""Settings of the public Forest and Parcel Toolkit plugin: language, attribute table, map layers and layer check, selected lots and the
Layers panel, coordinates – field photos – snapping, forms and lot numbering, working-layer highlight.

Pages are listed on the left (with a search box, like the Options dialog of QGIS); "Defaults for this page" puts every
box of the page shown back to its default value (saved only with Save)."""
from __future__ import annotations

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QCheckBox, QComboBox, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGridLayout,
                                 QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QScrollArea, QSpinBox,
                                 QTabWidget, QVBoxLayout, QWidget)

from .. import i18n as I18N
from .. import settings as S
from ..core.log import note as _log_note
from ..i18n.qtx import QDialog
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QGroupBox as _td_QGroupBox, QLabel as _td_QLabel, QPushButton as _td_QPushButton

TABS = ("lang", "table", "layers", "selinfo", "field", "forms", "highlight", "quickbar")


def _hint(text: str) -> QLabel:
    lb = _td_QLabel(text)
    lb.setWordWrap(True)
    lb.setStyleSheet("color: #555;")
    return lb


def _dspin(lo, hi, val, step, dec, suffix=""):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setSingleStep(step)
    s.setValue(float(val))
    if suffix:
        s.setSuffix(suffix)
    return s


def _ispin(lo, hi, val, step, prefix=""):
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setSingleStep(step)
    s.setValue(int(val))
    if prefix:
        s.setPrefix(prefix)
    return s


def _combo(items, cur):
    c = QComboBox()
    for k, t in items:
        c.addItem(t, k)
    c.setCurrentIndex(max(0, c.findData(cur)))
    return c


def _grid(boxes: list, cols: int = 2) -> QGridLayout:
    g = QGridLayout()
    for i, b in enumerate(boxes):
        g.addWidget(b, i // cols, i % cols)
    return g


# ------------------------------------------------------------------------------------------------------- language
class LangPage(QWidget):
    """Language of the plugin; switching applies at once to menus, buttons and open windows (Cancel switches back)."""

    def __init__(self, parent=None, dialog=None):
        super().__init__(parent)
        self.dialog = dialog
        self.start = I18N.chosen()
        v = QVBoxLayout(self)
        g = _td_QGroupBox("Ngôn ngữ")
        f = QFormLayout(g)
        self.combo = QComboBox()
        I18N.keep(self.combo)
        self.combo.setObjectName("tdpub_lang")
        self._fill()
        self.combo.currentIndexChanged.connect(self._changed)
        f.addRow("Ngôn ngữ của plugin", self.combo)
        f.addRow(_hint("Đổi là áp ngay cho menu, nút và các hộp thoại đang mở của plugin (bấm Hủy để trở lại ngôn ngữ "
                       "cũ). “Theo ngôn ngữ của QGIS”: dùng ngôn ngữ QGIS đang hiện; QGIS dùng ngôn ngữ plugin chưa có "
                       "thì hiện tiếng Anh."))
        f.addRow(_hint("Chỉ chữ của plugin được dịch. Dữ liệu của bạn (tên lớp, tên trường, giá trị trong bảng) và "
                       "QGIS không bị đổi. Câu chưa có bản dịch ở ngôn ngữ đã chọn hiện bằng tiếng Anh."))
        self.cov = _hint("")
        f.addRow(self.cov)
        v.addWidget(g)
        v.addStretch(1)
        self._coverage()

    def _fill(self):
        cur = I18N.chosen()
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem(I18N.tr("Theo ngôn ngữ của QGIS") + f" ({I18N.lang_name(I18N.resolve('auto'))})", "auto")
        for code, name in I18N.LANGS:
            self.combo.addItem(name, code)
        self.combo.setCurrentIndex(max(0, self.combo.findData(cur)))
        self.combo.blockSignals(False)

    def _coverage(self):
        try:
            base = I18N.catalog("en")
            n = len(base)
            parts = []
            for code, name in I18N.LANGS:
                if code in ("vi", "en") or not n:
                    continue
                cat = I18N.catalog(code)
                pct = 100.0 * sum(1 for k in base if k in cat) / n
                parts.append(f"{name} {pct:.0f} %")
            self.cov.setText(I18N.tr("Mức dịch (so với tiếng Anh): ") + " · ".join(parts) if parts else "")
            I18N.keep(self.cov)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.settings_pub:LangPage._coverage", e)

    def _changed(self, _i):
        code = self.combo.currentData()
        if code and code != I18N.chosen():
            I18N.set_lang(code)
            self._fill()
            self._coverage()

    def revert(self):
        if I18N.chosen() != self.start:
            I18N.set_lang(self.start)

    def save(self):
        self.start = I18N.chosen()


# ------------------------------------------------------------------------------------------------ attribute table
class TablePage(QWidget):
    """Attribute table: TCVN3 → Unicode, Excel-style filter, auto zoom, highlight filtered lots."""

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        to = S.tcvn_options()
        self.tcvn_on = _td_QCheckBox("Thêm ô tích “TCVN3 → Unicode” vào cuối thanh công cụ của bảng thuộc tính")
        self.tcvn_on.setChecked(to["enabled"])
        self.tcvn_case = _td_QCheckBox("Tự viết hoa chữ có dấu theo từ (TCVN3 không có mã cho chữ hoa có dấu)")
        self.tcvn_case.setChecked(to["smart_case"])
        self.tcvn_edit = _td_QCheckBox("Khi sửa ô: gõ chữ Unicode, plugin lưu lại đúng bảng mã TCVN3 của cột")
        self.tcvn_edit.setChecked(to["edit_unicode"])
        self.tcvn_mem = _td_QCheckBox("Nhớ trạng thái bật và các cột đã chọn cho từng lớp (lưu trong cài đặt plugin)")
        self.tcvn_mem.setChecked(to["remember"])
        self.tcvn_forms = _td_QCheckBox("Áp dụng cho hộp Feature Attributes (cả “Modify Attributes of Selected Features”) "
                                    "và dạng biểu mẫu (Form view) của bảng")
        self.tcvn_forms.setChecked(to["forms"])
        self.tcvn_labels = _td_QCheckBox("Áp dụng cho nhãn trên bản đồ của lớp đang bật")
        self.tcvn_labels.setChecked(to["labels"])
        self.tcvn_input = _td_QCheckBox("Chữ Unicode gõ vào lớp TCVN3 → tự ghi TCVN3 ở mọi chỗ nhập (bảng, biểu mẫu, sửa "
                                    "nhiều đối tượng, máy tính trường, dán, gợi ý…), kể cả khi chưa bật ô tích")
        self.tcvn_input.setToolTip("Ngay trước khi QGIS lưu lớp, plugin xét mọi ô chữ mới / đã sửa ở cột TCVN3: chữ "
                                   "Unicode được ghi thành TCVN3 cho khớp cả lớp (một lệnh hoàn tác). Ô có ký tự TCVN3 "
                                   "không có hoặc lẫn hai bảng mã: để nguyên và báo.")
        self.tcvn_input.setChecked(to.get("input", True))
        g10 = _td_QGroupBox("Bảng thuộc tính: chữ TCVN3 → Unicode (bảng, biểu mẫu, nhãn) và lọc kiểu Excel")
        v10 = QVBoxLayout(g10)
        for w in (self.tcvn_on, self.tcvn_forms, self.tcvn_labels, self.tcvn_case, self.tcvn_edit, self.tcvn_input,
                  self.tcvn_mem):
            v10.addWidget(w)
        v10.addWidget(_hint("Bật/tắt theo từng lớp, ở bảng thuộc tính, hộp Feature Attributes hoặc chuột phải lớp: mọi "
                            "chỗ của lớp đó cùng chuyển. Chỉ đổi cách hiển thị: dữ liệu không đổi; nhãn được bọc tạm "
                            "trong tcvn3_unicode(), khi lưu project plugin ghi lại đúng nhãn gốc. Plugin tự nhận cột "
                            "TCVN3 (đọc mẫu 500 dòng); nút ▾ cạnh ô tích trên bảng để chọn cột. Ô chữ bạn sửa ở cột "
                            "TCVN3 luôn được ghi lại bằng TCVN3 (cả ô trước đó lỡ ghi Unicode); ô không sửa giữ nguyên "
                            "từng byte."))
        co = S.colfilter_options()
        self.cf_on = _td_QCheckBox("Lọc kiểu Excel trong bảng thuộc tính: mũi tên ▾ trên tiêu đề từng cột (sắp xếp, tìm "
                               "không dấu, chọn giá trị, bộ lọc văn bản / số / ngày)")
        self.cf_on.setChecked(co["enabled"])
        self.cf_arrows = _td_QCheckBox("Hiện sẵn mũi tên khi mở bảng (tắt thì bấm nút “Lọc kiểu Excel” trên thanh công cụ "
                                   "bảng để hiện)")
        self.cf_arrows.setChecked(co["arrows"])
        self.cf_arrows.setEnabled(co["enabled"])
        self.cf_on.toggled.connect(self.cf_arrows.setEnabled)
        v10.addWidget(self.cf_on)
        v10.addWidget(self.cf_arrows)
        v10.addWidget(_hint("Lớp bật “TCVN3 → Unicode”: danh sách giá trị, ô tìm, bộ lọc văn bản, sắp xếp và các ô tìm "
                            "của “chọn / lọc bằng biểu mẫu”, “Field Filter”, “Select Features by Value” đều theo chữ "
                            "Unicode; bộ lọc vẫn so với giá trị gốc nên lọc đúng."))
        v.addWidget(g10)

        from .table_zoom import MODE_TEXT, fmt_scale, pad_text

        zo = S.zoom_options()
        gZ = _td_QGroupBox("Bảng thuộc tính: tự zoom tới lô khi chọn dòng")
        fz = QFormLayout(gZ)
        self.zoom_on = _td_QCheckBox("Bật (nút “Tự zoom” trên thanh công cụ của bảng; chọn dòng → bản đồ đưa tới lô)")
        self.zoom_on.setChecked(zo["on"])
        fz.addRow(self.zoom_on)
        self.zoom_mode = QComboBox()
        for k in S.ZOOM_MODES:
            self.zoom_mode.addItem(MODE_TEXT[k], k)
        self.zoom_mode.setCurrentIndex(max(0, self.zoom_mode.findData(zo["mode"])))
        fz.addRow("Cách đưa tới lô:", self.zoom_mode)
        self.zoom_pad = QComboBox()
        for p_ in S.ZOOM_PADS:
            self.zoom_pad.addItem(pad_text(p_).capitalize() + ("" if p_ else " (gần nhất)") +
                                  (" (xa nhất)" if p_ == S.ZOOM_PADS[-1] else ""), float(p_))
        i = min(range(len(S.ZOOM_PADS)), key=lambda k: abs(S.ZOOM_PADS[k] - zo["pad"]))
        self.zoom_pad.setCurrentIndex(i)
        self.zoom_pad.setToolTip("Khoảng chừa quanh lô, tính theo cạnh dài của lô. 25%: lô chiếm khoảng 2/3 khung; "
                                 "100%: khoảng 1/3.")
        fz.addRow("Khoảng đệm (zoom vừa lô):", self.zoom_pad)
        self.zoom_min = QComboBox()
        for sc in S.ZOOM_MIN_SCALES:
            self.zoom_min.addItem("Không giới hạn" if sc == 0 else fmt_scale(sc), float(sc))
        self.zoom_min.setCurrentIndex(max(0, self.zoom_min.findData(float(zo["min_scale"]))))
        self.zoom_min.setToolTip("Lô nhỏ không bị phóng quá gần (ảnh nền vỡ hạt). Chỉ dùng khi zoom vừa lô.")
        fz.addRow("Không phóng gần hơn:", self.zoom_min)
        self.zoom_scale = QSpinBox()
        self.zoom_scale.setToolTip("Tỷ lệ bản đồ khi chế độ tự zoom là “Tỷ lệ cố định”. Số nhỏ hơn → phóng gần hơn.")
        self.zoom_scale.setRange(100, 1_000_000)
        self.zoom_scale.setSingleStep(500)
        self.zoom_scale.setPrefix("1:")
        self.zoom_scale.setGroupSeparatorShown(True)
        self.zoom_scale.setValue(int(round(zo["scale"])))
        fz.addRow("Tỷ lệ cố định:", self.zoom_scale)
        self.zoom_flash = _td_QCheckBox("Nháy sáng lô sau khi zoom (tối đa 50 lô một lần)")
        self.zoom_flash.setChecked(zo["flash"])
        fz.addRow(self.zoom_flash)
        fz.addRow(_hint("Chỉ tự zoom khi chọn trong chính bảng (bấm dòng, phím ↑ ↓, Shift/Ctrl chọn nhiều, chọn bằng "
                        "biểu thức mở từ bảng); chọn trên bản đồ thì bản đồ không nhảy. Chọn nhiều lô: zoom bao tất cả. "
                        "Nút ▾ cạnh “Tự zoom” trên bảng có thanh trượt Gần ↔ Xa, chỉnh là thấy ngay."))

        def _zoom_enable(*_a):
            m = self.zoom_mode.currentData()
            self.zoom_pad.setEnabled(m == "fit")
            self.zoom_min.setEnabled(m == "fit")
            self.zoom_scale.setEnabled(m == "fixed")

        self.zoom_mode.currentIndexChanged.connect(_zoom_enable)
        _zoom_enable()
        v.addWidget(gZ)

        from qgis.gui import QgsColorButton

        from .table_mark import STYLE_TEXT

        mo = S.mark_options()
        gM = _td_QGroupBox("Bảng thuộc tính: tô trên bản đồ các lô còn lại khi lọc")
        fm_ = QFormLayout(gM)
        self.mark_on = _td_QCheckBox("Bật (nút “Tô lô lọc” trên thanh công cụ của bảng; lọc bảng → lô còn lại nổi bật)")
        self.mark_on.setChecked(mo["on"])
        fm_.addRow(self.mark_on)
        self.mark_color = QgsColorButton()
        self.mark_color.setColor(QColor(mo["color"]))
        self.mark_color.setAllowOpacity(False)
        self.mark_color.setShowNoColor(False)
        fm_.addRow("Màu:", self.mark_color)
        self.mark_style = QComboBox()
        for k in S.MARK_STYLES:
            self.mark_style.addItem(STYLE_TEXT[k], k)
        self.mark_style.setCurrentIndex(max(0, self.mark_style.findData(mo["style"])))
        fm_.addRow("Kiểu tô:", self.mark_style)
        self.mark_width = QComboBox()
        for mm, name in S.MARK_WIDTHS:
            self.mark_width.addItem(f"{name} ({mm:g} mm)", float(mm))
        self.mark_width.setCurrentIndex(max(0, self.mark_width.findData(float(mo["width"]))))
        fm_.addRow("Độ dày viền:", self.mark_width)
        self.mark_halo = _td_QCheckBox("Viền trắng bao ngoài (dễ thấy trên ảnh vệ tinh)")
        self.mark_halo.setChecked(mo["halo"])
        fm_.addRow(self.mark_halo)
        self.mark_dim = _td_QCheckBox("Làm mờ các lô không thuộc bộ lọc")
        self.mark_dim.setChecked(mo["dim"])
        fm_.addRow(self.mark_dim)
        self.mark_zoom = _td_QCheckBox("Tự phóng tới các lô mỗi khi đổi bộ lọc")
        self.mark_zoom.setChecked(mo["zoom"])
        fm_.addRow(self.mark_zoom)
        fm_.addRow(_hint("Phần tô là lớp phủ tạm trên khung bản đồ: không thêm lớp vào bảng Lớp, không đổi kiểu hiển "
                         "thị, vùng chọn, bộ lọc hay dữ liệu của lớp gốc, không lưu vào project, không vào bản in. Bỏ "
                         "lọc hoặc đóng bảng là hết tô."))
        v.addWidget(gM)
        v.addStretch(1)

    def save(self):
        S.save_tcvn_options(self.tcvn_on.isChecked(), self.tcvn_case.isChecked(), self.tcvn_edit.isChecked(),
                            self.tcvn_mem.isChecked(), self.tcvn_forms.isChecked(), self.tcvn_labels.isChecked(),
                            self.tcvn_input.isChecked())
        S.save_colfilter_options(self.cf_on.isChecked(), self.cf_arrows.isChecked())
        S.save_zoom_options(on=self.zoom_on.isChecked(), mode=self.zoom_mode.currentData(),
                            pad=float(self.zoom_pad.currentData()), min_scale=float(self.zoom_min.currentData()),
                            scale=float(self.zoom_scale.value()), flash=self.zoom_flash.isChecked())
        S.save_mark_options(on=self.mark_on.isChecked(), color=self.mark_color.color().name(),
                            style=self.mark_style.currentData(), width=float(self.mark_width.currentData()),
                            halo=self.mark_halo.isChecked(), dim=self.mark_dim.isChecked(),
                            zoom=self.mark_zoom.isChecked())


# ---------------------------------------------------------------------------------------- map layers, layer check
class LayersPage(QWidget):
    """Automatic colours, smart labels, layer check thresholds, statistics."""

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        g1 = _td_QGroupBox("Lớp bản đồ: tô màu tự động, nhãn thông minh")
        f1 = QFormLayout(g1)
        self.as_auto = _td_QCheckBox("Tự tô màu khi thêm lớp (kiểu cũ cất để quay lại: Kiểu gốc)")
        self.as_auto.setChecked(S.opt("as_auto"))
        self.as_mode = _combo((("smart", "Thông minh: tô màu theo trường khi có trường đáng tô (trạng thái, loài cây, "
                                         "năm trồng…), còn lại tô viền — mặc định"),
                               ("outline", "Chỉ tô viền một màu, nền trong suốt")), S.opt("as_mode"))
        self.tm_fill = _ispin(10, 95, S.opt("tm_fill"), 5)
        self.tm_fill.setSuffix(" % độ đục khi tô theo trường")
        self.tm_fill.setToolTip("Trên nền sáng. Đang hiện ảnh vệ tinh / nền tối: plugin tự cộng thêm 20 điểm (tối đa "
                                "85 %) và viền trắng mảnh để màu không bị ảnh nuốt")
        from ..core import thematic as _TH

        self.tm_style = QComboBox()
        for k, t in _TH.STYLES.items():
            self.tm_style.addItem(t, k)
        self.tm_style.setCurrentIndex(max(0, self.tm_style.findData(_TH.style_key(S.opt("tm_style")))))
        self.tm_style.setToolTip("Kiểu tô mặc định khi tô theo trường (tự tô lúc thêm lớp, nút Tô màu). Chỉ viền: nền "
                                 "trong suốt, thấy ảnh vệ tinh bên dưới; vẫn chia nhóm theo trường.")
        self.tm_max = _ispin(3, 30, S.opt("tm_max"), 1)
        self.tm_max.setSuffix(" nhóm (còn lại gộp “Khác”)")
        self.tm_count = _td_QCheckBox("Hiện số lô mỗi nhóm trong bảng Lớp (QGIS tự đếm)")
        self.tm_count.setChecked(S.opt("tm_count"))
        self.tm_sem = _td_QCheckBox("Màu theo nghĩa của mã trạng thái / loại đất (rừng xanh lá, đất trống vàng, nước xanh "
                                "dương… — quy ước của plugin)")
        self.tm_sem.setChecked(S.opt("tm_sem"))
        self.tm_remember = _td_QCheckBox("Nhớ màu theo giá trị (cùng loài, cùng trạng thái cùng màu ở mọi lớp)")
        self.tm_remember.setChecked(S.opt("tm_remember"))
        self.as_scope = _combo((("default", "Chỉ lớp còn kiểu mặc định của QGIS"),
                                ("simple", "Cả lớp một ký hiệu và kiểu nhúng trong tệp (MapInfo TAB, KML, DWG) — mặc "
                                           "định"),
                                ("all", "Mọi lớp, kể cả lớp tô phân loại (trạng thái, loài…)")), S.opt("as_scope"))
        self.as_palette = _combo((("auto", "Tự chọn: có ảnh vệ tinh bên dưới → màu sáng; nền sáng → màu đậm"),
                                  ("bright", "Luôn màu sáng (vàng, xanh lơ, hồng tím… nổi trên ảnh)"),
                                  ("dark", "Luôn màu đậm (đỏ, xanh dương, xanh lá… nổi trên nền trắng)")),
                                 S.opt("as_palette"))
        self.as_width = _dspin(0.2, 3.0, S.opt("as_width"), 0.1, 1, " mm")
        self.as_halo = _td_QCheckBox("Nét lót tương phản dưới viền (nổi trên mọi nền)")
        self.as_halo.setChecked(S.opt("as_halo"))
        self.as_fill = _ispin(0, 60, S.opt("as_fill"), 5)
        self.as_fill.setSuffix(" % tô nền (0 = trong suốt)")
        self.as_remember = _td_QCheckBox("Nhớ màu theo tệp (mở lại cùng tệp được cùng màu)")
        self.as_remember.setChecked(S.opt("as_remember"))
        self.lbl_full = _ispin(0, 1000000, S.opt("lbl_full_until"), 1000, "1:")
        self.lbl_full.setToolTip("Nhãn đủ các dòng khi bản đồ gần hơn tỷ lệ này (mặc định 1:10.000); xa hơn chỉ hiện "
                                 "mã. 0 = luôn đủ dòng.")
        self.lbl_code = _ispin(0, 5000000, S.opt("lbl_code_until"), 5000, "1:")
        self.lbl_code.setToolTip("Nhãn chỉ mã lô tới tỷ lệ này (mặc định 1:25.000); xa hơn ẩn nhãn cho bản đồ đỡ rối.")
        self.lbl_size = _dspin(5, 20, S.opt("lbl_size"), 0.5, 1, " pt")
        self.lbl_size.setToolTip("Cỡ chữ nhãn (mặc định 8 pt).")
        self.lbl_auto = _td_QCheckBox("Tự tính ngưỡng tỷ lệ nhãn theo cỡ lô")
        self.lbl_auto.setChecked(bool(S.opt("lbl_auto_scale")))
        self.lbl_fill = _ispin(5, 100, int(S.opt("lbl_min_fill") or 50), 5)
        self.lbl_fill.setToolTip("Nhãn thông minh chỉ dùng trường có dữ liệu ở ít nhất mức này số lô.")
        self.lbl_fill.setSuffix(" % lô có dữ liệu")
        for w, t in ((self.as_auto, ""), (self.as_mode, "Cách tô khi thêm lớp"), (self.as_scope, "Tự tô với"),
                     (self.tm_style, "Kiểu tô theo trường"), (self.tm_fill, "Tô theo trường"),
                     (self.tm_max, "Số nhóm tối đa"), (self.tm_count, ""), (self.tm_sem, ""), (self.tm_remember, ""),
                     (self.as_palette, "Bảng màu viền"), (self.as_width, "Độ dày viền"), (self.as_halo, ""),
                     (self.as_fill, "Tô nền"), (self.as_remember, ""),
                     (self.lbl_full, "Nhãn đủ dòng khi gần hơn"), (self.lbl_code, "Nhãn chỉ mã tới"),
                     (self.lbl_size, "Cỡ chữ nhãn"), (self.lbl_auto, ""),
                     (self.lbl_fill, "Nhãn: chỉ dùng trường có ít nhất")):
            f1.addRow(t, w)
        v.addWidget(g1)
        g2 = _td_QGroupBox("Kiểm tra toàn diện lớp")
        f2 = QFormLayout(g2)
        self.qa_min = _dspin(0, 10, S.opt("qa_min_ha"), 0.05, 2, " ha")
        self.qa_min.setToolTip("Lô nhỏ (E11): báo lô có diện tích dưới mức này (mặc định 0,3 ha). Tăng → báo nhiều lô "
                               "hơn.")
        self.qa_tiny = _dspin(0, 1, S.opt("qa_tiny_ha"), 0.005, 3, " ha")
        self.qa_tiny.setToolTip("Mảnh quá nhỏ (C07): phần hình dưới mức này coi là mảnh vụn (mặc định 0,01 ha = 100 "
                                "m²). Tăng → bắt được nhiều mảnh vụn hơn, dễ báo cả mảnh thật nhỏ.")
        self.qa_spike = _dspin(0.1, 10, S.opt("qa_spike_deg"), 0.5, 1, "°")
        self.qa_spike.setToolTip("Gai nhọn (C04): đỉnh có góc nhỏ hơn mức này coi là gai (mặc định 1°). Tăng → bắt "
                                 "được gai tù hơn, dễ báo nhầm góc thật.")
        self.qa_gap = _dspin(0.01, 100, S.opt("qa_gap_ha"), 0.5, 2, " ha")
        self.qa_gap.setToolTip("Khe hở / vùng trống giữa các lô nhỏ hơn mức này mới báo là khe số hóa (mặc định 1 ha); "
                               "lớn hơn coi là đất ngoài lô.")
        self.qa_near = _dspin(0, 10, S.opt("qa_near_m"), 0.1, 2, " m")
        self.qa_near.setToolTip("Ranh gần không chạm (D04): hai lô cách nhau dưới mức này mà không chung ranh thì báo "
                                "(mặc định 0,5 m). Tăng → bắt được hở ranh lớn hơn.")
        self.qa_area = _dspin(0.5, 50, S.opt("qa_area_pct"), 0.5, 1, " %")
        self.qa_area.setToolTip("Lệch diện tích (E05): diện tích ghi trong trường lệch diện tích tính từ hình quá mức "
                                "này thì báo (mặc định 5 %). Giảm → chặt hơn, báo nhiều lô hơn.")
        self.qa_hlvs = _dspin(0, 200, S.opt("qa_hlvs_m"), 5, 0, " m mỗi bên")
        self.qa_hlvs.setToolTip("Hành lang ven suối (F04) mỗi bên; mặc định tắt — đặt theo quy định áp dụng cho nơi "
                                "bạn làm việc.")
        self.qa_hlvs.setSpecialValueText("tắt (chưa đặt)")
        for w, t in ((self.qa_min, "Lô nhỏ (E11) dưới"), (self.qa_tiny, "Mảnh quá nhỏ (C07) dưới"),
                     (self.qa_spike, "Gai nhọn (C04) góc dưới"), (self.qa_gap, "Khe hở / vùng trống ranh giới"),
                     (self.qa_near, "Ranh gần không chạm (D04) dưới"), (self.qa_area, "Lệch diện tích (E05) quá"),
                     (self.qa_hlvs, "Độ rộng hành lang ven suối (F04)")):
            f2.addRow(t, w)
        f2.addRow(_hint("Độ rộng hành lang ven suối tùy quy định áp dụng cho từng nơi: bạn tự đặt; plugin không mặc "
                        "định một con số."))
        v.addWidget(g2)
        g3 = _td_QGroupBox("Thống kê chi tiết lớp → Excel")
        f3 = QFormLayout(g3)
        self.sn_ha = _dspin(0, 10, S.opt("sn_area_ha"), 0.05, 2, " ha")
        self.sn_pct = _dspin(0, 50, S.opt("sn_area_pct"), 0.5, 1, " %")
        f3.addRow("Diện tích khai lệch quá (S03)", self.sn_ha)
        f3.addRow("và quá", self.sn_pct)
        v.addWidget(g3)
        v.addStretch(1)

    def save(self):
        vals = {"as_auto": self.as_auto.isChecked(), "as_scope": self.as_scope.currentData(),
                "as_mode": self.as_mode.currentData(), "tm_fill": self.tm_fill.value(), "tm_max": self.tm_max.value(),
                "tm_count": self.tm_count.isChecked(), "tm_sem": self.tm_sem.isChecked(),
                "tm_remember": self.tm_remember.isChecked(), "tm_style": self.tm_style.currentData(),
                "as_palette": self.as_palette.currentData(), "as_width": self.as_width.value(),
                "as_halo": self.as_halo.isChecked(), "as_fill": self.as_fill.value(),
                "as_remember": self.as_remember.isChecked(), "lbl_full_until": self.lbl_full.value(),
                "lbl_code_until": self.lbl_code.value(), "lbl_size": self.lbl_size.value(),
                "lbl_auto_scale": self.lbl_auto.isChecked(), "lbl_min_fill": self.lbl_fill.value(),
                "qa_min_ha": self.qa_min.value(), "qa_tiny_ha": self.qa_tiny.value(),
                "qa_spike_deg": self.qa_spike.value(), "qa_gap_ha": self.qa_gap.value(),
                "qa_near_m": self.qa_near.value(), "qa_area_pct": self.qa_area.value(),
                "qa_hlvs_m": self.qa_hlvs.value(), "sn_area_ha": self.sn_ha.value(), "sn_area_pct": self.sn_pct.value()}
        for k, val in vals.items():
            S.set_opt(k, val)


# ------------------------------------------------------------------------------- selected lots, Layers panel
class SelPage(QWidget):
    """Selected lots on the map, summary of several lots, Layers-panel buttons, "which layer is this?"."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from . import layer_toolbar as LT
        from . import sel_info as SI

        v = QVBoxLayout(self)
        g2 = _td_QGroupBox("Lô đang chọn trên bản đồ")
        f2 = QVBoxLayout(g2)
        self.si_on = _td_QCheckBox("Chọn lô (vùng / đường) → viền sáng màu riêng và thông tin ngay trên bản đồ")
        self.si_on.setChecked(bool(S.opt("si_on")))
        f2.addWidget(self.si_on)
        g0 = _td_QGroupBox("Bảng thông tin lô (Feature Attributes)")
        f0 = QVBoxLayout(g0)
        self.info_sel = _td_QCheckBox("Chọn lô là hiện bảng thông tin (bật sẵn khi cài)")
        self.info_sel.setChecked(bool(S.opt("info_on_select")))
        f0.addWidget(self.info_sel)
        f0.addWidget(_hint("Bấm chọn một lô trên bản đồ → bảng thuộc tính của lớp đó hiện ra. Bấm lô khác cùng lớp → vẫn "
                           "bảng đó, chỉ đổi sang thông tin lô mới; lô của lớp khác → bảng riêng của lớp đó. Lớp đang "
                           "sửa thì sửa được ngay trên bảng (ô vừa sửa được ghi vào lớp trước khi chuyển lô)."))
        v.addWidget(g0)
        self.si_boxes = {}
        for k in SI.OPT_KEYS:
            b = _td_QCheckBox(SI.OPT_NAMES[k])
            b.setChecked(bool(S.opt(k)))
            self.si_boxes[k] = b
        f2.addLayout(_grid(list(self.si_boxes.values()), 3))
        ff = QFormLayout()
        try:
            from qgis.gui import QgsColorButton

            self.si_color = QgsColorButton()
            self.si_color.setAllowOpacity(False)
            self.si_color.setColor(QColor(S.opt("si_color") or "#ff00ff"))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.settings_pub:SelPage", _td_e)
            self.si_color = None
        self.si_font = _dspin(6, 16, float(S.opt("si_font") or 8), 0.5, 1, " pt")
        self.si_font.setToolTip("Cỡ chữ số đỉnh, độ dài cạnh khi hiện thông tin lô đang chọn.")
        self.si_start = _combo((("B", "Đỉnh gần góc Tây Bắc (như Trích lục)"), ("C", "Đỉnh số hóa đầu tiên"),
                                ("A", "Đỉnh thứ hai theo thứ tự số hóa")), S.opt("si_start"))
        self.si_unit = _combo((("ha", "ha (0,7512 ha)"), ("m2", "m² (7.512,3 m²)"), ("both", "cả hai")),
                              S.opt("si_area_unit"))
        self.si_measure = QComboBox()
        for k, t, tip in (("auto", "Tự chọn (lớp mét: mặt phẳng như hồ sơ; lớp độ: ellipsoid)",
                           "Lớp VN-2000 / UTM (mét): đo trên mặt phẳng chiếu như hồ sơ địa chính, trích lục. Lớp kinh "
                           "độ / vĩ độ (WGS 84): đo trên ellipsoid."),
                          ("ellipsoid", "Luôn đo trên ellipsoid", "Mọi lớp đo trên ellipsoid của project (khác số "
                                                                   "trong hồ sơ VN-2000 một chút)")):
            self.si_measure.addItem(t, k)
            self.si_measure.setItemData(self.si_measure.count() - 1, tip, Qt.ItemDataRole.ToolTipRole)
        self.si_measure.setCurrentIndex(max(0, self.si_measure.findData(S.opt("si_measure"))))
        self.si_feats = _ispin(1, 20, int(S.opt("si_max_feats") or 3), 1)
        self.si_feats.setToolTip("Chỉ vẽ chi tiết (đỉnh, cạnh) khi chọn không quá số lô này — nhiều hơn chỉ tô viền cho "
                                 "nhanh.")
        self.si_feats.setSuffix(" lô")
        self.si_verts = _ispin(20, 5000, int(S.opt("si_max_vertices") or 400), 50)
        self.si_verts.setToolTip("Chỉ ghi số đỉnh, độ dài cạnh khi lô có không quá số đỉnh này.")
        self.si_verts.setSuffix(" đỉnh")
        if self.si_color is not None:
            ff.addRow("Màu viền, số đỉnh", self.si_color)
        ff.addRow("Cỡ chữ", self.si_font)
        ff.addRow("Đánh số đỉnh bắt đầu ở", self.si_start)
        ff.addRow("Đơn vị diện tích", self.si_unit)
        ff.addRow("Cách đo", self.si_measure)
        ff.addRow("Chi tiết khi chọn tối đa", self.si_feats)
        ff.addRow("Ghi số đỉnh, cạnh khi lô có tối đa", self.si_verts)
        self.si_names = QLineEdit(str(S.opt("si_extra_names") or ""))
        self.si_names.setPlaceholderText("VD: XA, THON, MDSD (cách nhau dấu phẩy) — hiện ở mọi lớp có trường tên này")
        self.si_pick = _td_QPushButton("Chọn trường cho lớp đang chọn…")
        self.si_pick.setToolTip("Hộp chọn trường của lớp đang chọn trong bảng Lớp (nút Gợi ý; nhớ theo cấu trúc lớp). "
                                "Cũng mở được ở nút Lô đang chọn ▾ ▸ Chọn trường hiện thêm…")
        self.si_pick.clicked.connect(self._pick)
        rr = QHBoxLayout()
        rr.addWidget(self.si_names, 1)
        rr.addWidget(self.si_pick)
        self.si_alias = _td_QCheckBox("Ghi tên trường theo bí danh (alias) của lớp nếu có")
        self.si_alias.setChecked(bool(S.opt("si_alias")))
        ff.addRow("Trường hiện thêm", rr)
        ff.addRow("", self.si_alias)
        f2.addLayout(ff)
        v.addWidget(g2)
        g4 = _td_QGroupBox("Bảng tổng hợp khi chọn nhiều lô")
        f4 = QFormLayout(g4)
        self.sum_on = _td_QCheckBox("Hiện bảng ở góc khung bản đồ: số lô, tổng diện tích (tính và hồ sơ), nhỏ nhất – lớn "
                                "nhất – trung bình, chia nhóm theo trường")
        self.sum_on.setChecked(bool(S.opt("si_sum_on")))
        self.sum_min = _ispin(2, 100, int(S.opt("si_sum_min") or 2), 1)
        self.sum_min.setToolTip("Hiện bảng tổng hợp khi chọn từ số lô này trở lên.")
        self.sum_min.setSuffix(" lô trở lên")
        self.sum_corner = _combo(list(SI.CORNERS.items()), S.opt("si_sum_corner"))
        self.sum_by = _combo(list(SI.SUM_BY.items()), S.opt("si_sum_by"))
        self.sum_by.setToolTip("Mặc định cho mọi lớp. Từng lớp chọn riêng được: nút Lô đang chọn ▾ ▸ Chia nhóm bảng "
                               "tổng hợp theo (nhớ theo cấu trúc lớp)")
        self.sum_rows = _ispin(3, 25, int(S.opt("si_sum_rows") or 8), 1)
        self.sum_rows.setToolTip("Số dòng nhóm tối đa của bảng tổng hợp; còn lại gộp “Khác”.")
        self.sum_rows.setSuffix(" dòng (còn lại gộp “Khác”)")
        self.sum_doc = _td_QCheckBox("Thêm tổng diện tích hồ sơ khi lớp có trường diện tích")
        self.sum_doc.setChecked(bool(S.opt("si_sum_doc")))
        f4.addRow("", self.sum_on)
        f4.addRow("Hiện khi chọn", self.sum_min)
        f4.addRow("Góc đặt bảng", self.sum_corner)
        f4.addRow("Chia nhóm theo", self.sum_by)
        f4.addRow("Số dòng nhóm tối đa", self.sum_rows)
        f4.addRow("", self.sum_doc)
        v.addWidget(g4)
        g3 = _td_QGroupBox("Nút nhanh trên thanh nút của bảng Lớp")
        f3 = QVBoxLayout(g3)
        self.lt_on = _td_QCheckBox("Hiện nút Forest and Parcel Toolkit trên thanh nút của bảng Lớp")
        self.lt_on.setChecked(bool(S.opt("lt_on")))
        self.lt_row = _td_QCheckBox("Đặt thành hàng riêng dưới thanh nút của QGIS (bảng Lớp hẹp, nút bị khuất)")
        self.lt_row.setChecked(bool(S.opt("lt_row")))
        f3.addWidget(self.lt_on)
        f3.addWidget(self.lt_row)
        cur = LT.chosen()
        self.lt_boxes = {}
        for k in LT.ALL:
            b = _td_QCheckBox(LT.NAMES[k])
            b.setChecked(k in cur)
            self.lt_boxes[k] = b
        f3.addLayout(_grid(list(self.lt_boxes.values()), 2))
        v.addWidget(g3)
        g5 = _td_QGroupBox("Đối tượng này của lớp nào? (thanh trạng thái, bảng Lớp)")
        f5 = QVBoxLayout(g5)
        self.lp_on = _td_QCheckBox("Ô ở thanh trạng thái (cạnh Tọa độ): lớp dưới con trỏ, lớp đang có đối tượng được chọn")
        self.lp_on.setChecked(bool(S.opt("lp_on")))
        self.lp_hover = _td_QCheckBox("Rê chuột dừng trên bản đồ là hiện lớp dưới con trỏ (lớp đọc từ máy; lớp mạng, lớp "
                                  "lớn chậm chỉ tìm khi nhấp)")
        self.lp_hover.setChecked(bool(S.opt("lp_hover")))
        self.lp_reveal = _td_QCheckBox("Chọn đối tượng ở lớp nào thì lớp đó tự sáng trong bảng Lớp (lớp đang sửa giữ "
                                   "nguyên)")
        self.lp_reveal.setChecked(bool(S.opt("lp_reveal")))
        for b in (self.lp_on, self.lp_hover, self.lp_reveal):
            f5.addWidget(b)
        f5.addWidget(_hint("Công cụ “Chọn ở mọi lớp (như MapInfo)”: thanh công cụ Forest and Parcel Toolkit, nút trên bảng Lớp, menu "
                           "Lớp bản đồ. Nhấp lại đúng chỗ: chọn lớp bên dưới; Shift: thêm / bớt; kéo khung: chọn ở "
                           "mọi lớp."))
        v.addWidget(g5)
        v.addStretch(1)

    def _pick(self):
        try:
            from qgis.utils import iface as qiface
        except ImportError:
            qiface = None
        lyr = None
        if qiface is not None:
            try:
                lyr = qiface.layerTreeView().currentLayer() or qiface.activeLayer()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.settings_pub:SelPage._pick", _td_e)
        if lyr is None:
            from ..i18n.qtx import QMessageBox

            QMessageBox.information(self, "Forest and Parcel Toolkit", "Chọn một lớp vùng / đường trong bảng Lớp rồi bấm lại (hoặc dùng "
                                                      "nút Lô đang chọn ▾ ▸ Chọn trường hiện thêm…).")
            return None
        from .sel_fields_dialog import SelFieldsDialog

        d = SelFieldsDialog(qiface, lyr, parent=self)
        d.exec()
        self.si_names.setText(str(S.opt("si_extra_names") or ""))
        return d

    def save(self):
        from . import layer_toolbar as LT

        S.set_opt("si_on", self.si_on.isChecked())
        S.set_opt("info_on_select", self.info_sel.isChecked())
        for k, b in self.si_boxes.items():
            S.set_opt(k, b.isChecked())
        if self.si_color is not None:
            S.set_opt("si_color", self.si_color.color().name())
        S.set_opt("si_font", float(self.si_font.value()))
        S.set_opt("si_start", self.si_start.currentData())
        S.set_opt("si_area_unit", self.si_unit.currentData())
        S.set_opt("si_measure", self.si_measure.currentData())
        S.set_opt("si_max_feats", int(self.si_feats.value()))
        S.set_opt("si_max_vertices", int(self.si_verts.value()))
        S.set_opt("si_extra_names", ", ".join(x.strip() for x in self.si_names.text().split(",") if x.strip()))
        S.set_opt("si_alias", self.si_alias.isChecked())
        S.set_opt("si_sum_on", self.sum_on.isChecked())
        S.set_opt("si_sum_min", int(self.sum_min.value()))
        S.set_opt("si_sum_corner", self.sum_corner.currentData())
        S.set_opt("si_sum_by", self.sum_by.currentData())
        S.set_opt("si_sum_rows", int(self.sum_rows.value()))
        S.set_opt("si_sum_doc", self.sum_doc.isChecked())
        S.set_opt("lt_on", self.lt_on.isChecked())
        S.set_opt("lt_row", self.lt_row.isChecked())
        keys = [k for k in LT.ALL if self.lt_boxes[k].isChecked()]
        S.set_opt("lt_buttons", ",".join(keys) or "style")
        S.set_opt("lp_on", self.lp_on.isChecked())
        S.set_opt("lp_hover", self.lp_hover.isChecked())
        S.set_opt("lp_reveal", self.lp_reveal.isChecked())


# ------------------------------------------------------------------------------ coordinates, photos, snapping
class FieldPage(QWidget):
    """Coordinates (copy format, Vietnamese numbers, text recognition, VN-2000 on opening layers), field photos,
    snapping."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from ..core import coords as C

        v = QVBoxLayout(self)
        g1 = _td_QGroupBox("Tọa độ")
        f1 = QFormLayout(g1)
        self.copy = _combo([(k, t) for k, t in C.FORMATS.items()], S.opt("coord_copy"))
        self.vn = _td_QCheckBox("Dấu thập phân là dấu phẩy (1.234,56)")
        self.vn.setChecked(bool(S.opt("coord_vn_num")))
        self.ocr = _combo([("auto", "Tự chọn: Windows OCR → Tesseract → bộ đọc số tích hợp"),
                           ("windows", "Windows OCR"), ("tesseract", "Tesseract"),
                           ("builtin", "Bộ đọc chữ số tích hợp (không cần cài gì)")], S.opt("ocr_engine"))
        f1.addRow("Chép tọa độ mặc định", self.copy)
        f1.addRow("", self.vn)
        f1.addRow("Đọc tọa độ từ ảnh", self.ocr)
        f1.addRow(_hint("VN-2000: X là Bắc, Y là Đông (theo hồ sơ địa chính); kinh tuyến trục tự chọn theo tỉnh tại "
                        "điểm."))
        self.crs_auto = _td_QCheckBox("Tự nhận hệ tọa độ VN-2000 khi mở lớp (dùng hệ có sẵn của QGIS — mã EPSG)")
        self.crs_auto.setToolTip("Lớp vừa mở khai VN-2000 bằng hệ tùy biến (tệp MapInfo, .prj tự viết) → dùng “VN-2000 / "
                                 "TM-3 …” có sẵn của QGIS, không phải gán tay. Chỉ đổi trong QGIS, không ghi vào tệp; "
                                 "thanh thông báo có nút Hoàn lại. Không đụng lớp nạp lại khi mở project.")
        self.crs_wgs = _td_QCheckBox("Tệp TM-3 khai datum WGS 84 (MapInfo datum 104) cũng hiểu là VN-2000")
        self.crs_wgs.setToolTip("Tọa độ đo VN-2000 mà tệp ghi nhầm datum: vị trí trên bản đồ dời ≈ 225 m về đúng chỗ. "
                                "Bỏ tích nếu bạn có lớp số hóa theo WGS 84 trên phép chiếu TM-3.")
        self.crs_missing = _td_QCheckBox("Lớp chưa có hệ tọa độ: tự gán VN-2000 khi xác định chắc chắn được tỉnh")
        self.crs_missing.setToolTip("Chỉ khi tọa độ hợp với đúng một kinh tuyến trục (chỉ một tỉnh hợp, trùng vùng với "
                                    "lớp đang mở hoặc cùng hệ với project); nhập nhằng thì thanh gợi ý để bạn chọn tỉnh")
        self.crs_note = _td_QCheckBox("Báo trên thanh thông báo mỗi khi tự đổi (có nút Hoàn lại)")
        for cb, key in ((self.crs_auto, "crs_auto"), (self.crs_wgs, "crs_auto_wgs"),
                        (self.crs_missing, "crs_auto_missing"), (self.crs_note, "crs_auto_note")):
            cb.setChecked(bool(S.opt(key)))
        for cb in (self.crs_wgs, self.crs_missing, self.crs_note):
            cb.setEnabled(self.crs_auto.isChecked())
            self.crs_auto.toggled.connect(cb.setEnabled)
        f1.addRow("Hệ tọa độ khi mở lớp", self.crs_auto)
        f1.addRow("", self.crs_wgs)
        f1.addRow("", self.crs_missing)
        f1.addRow("", self.crs_note)
        v.addWidget(g1)
        g2 = _td_QGroupBox("Ảnh thực địa")
        f2 = QFormLayout(g2)
        self.ph_dir = QLineEdit(S.opt("ph_dir") or "")
        self.ph_dir.setPlaceholderText("(thư mục lần trước)")
        self.ph_tz = _dspin(-12, 14, float(S.opt("ph_tz") or 7.0), 0.5, 1, " giờ (UTC+)")
        self.ph_tz.setToolTip("Múi giờ máy ảnh mặc định khi nhập ảnh thực địa (Việt Nam UTC +7).")
        f2.addRow("Thư mục ảnh mặc định", self.ph_dir)
        f2.addRow("Giờ máy ảnh so với UTC", self.ph_tz)
        v.addWidget(g2)
        g3 = _td_QGroupBox("Bắt điểm")
        f3 = QVBoxLayout(g3)
        self.snap_tip = _td_QCheckBox("Gợi ý cạnh con trỏ khi vẽ / sửa (bắt vào gì, lớp nào, lô nào)")
        self.snap_tip.setChecked(bool(S.opt("snap_tip")))
        self.snap_check = _td_QCheckBox("Tự kiểm bắt điểm khi bắt đầu sửa lớp")
        self.snap_check.setChecked(bool(S.opt("snap_check_edit")))
        self.snap_glow = _td_QCheckBox("Tô sáng chỗ bắt điểm: cạnh đang bắt sáng lên và viền cả đối tượng; đỉnh đang "
                                       "bắt nổi một vòng sáng")
        self.snap_glow.setChecked(bool(S.opt("snap_glow")))
        self.glow_color = _combo([("auto", "Màu tô sáng: tự động (khác màu của lớp đang bắt)"),
                                  ("#FF00FF", "Màu tô sáng: hồng sen"), ("#00E5FF", "Màu tô sáng: xanh lơ"),
                                  ("#FFEA00", "Màu tô sáng: vàng chanh"), ("#FF1744", "Màu tô sáng: đỏ")],
                                 str(S.opt("snap_glow_color") or "auto"))
        cur_glow = str(S.opt("snap_glow_color") or "auto")
        if self.glow_color.findData(cur_glow) < 0:
            self.glow_color.addItem(f"Màu tô sáng: màu đã chọn ({cur_glow})", cur_glow)
            self.glow_color.setCurrentIndex(self.glow_color.count() - 1)
        f3.addWidget(self.snap_tip)
        f3.addWidget(self.snap_check)
        f3.addWidget(self.snap_glow)
        f3.addWidget(self.glow_color)
        v.addWidget(g3)
        g4 = _td_QGroupBox("Kiểu tô đối tượng đang chọn")
        f4 = QFormLayout(g4)
        self.sel_mode = _combo([("qgis", "Kiểu mặc định của QGIS (màu chọn của dự án)"),
                                ("fill", "Tô màu"), ("clear", "Trong suốt — chỉ viền nổi")],
                               "qgis" if S.opt("sel_mode") != "on" else ("clear" if int(S.opt("sel_opacity")) == 0
                                                                          else "fill"))
        self.sel_op = QSpinBox()
        self.sel_op.setRange(5, 100)
        self.sel_op.setSuffix(" %")
        self.sel_op.setValue(max(5, int(S.opt("sel_last_opacity") or 35)))
        self.sel_w = _dspin(0.2, 3.0, float(S.opt("sel_width")), 0.1, 1, " mm")
        self.sel_auto = _td_QCheckBox("Màu tự động (khác màu của lớp và nền bản đồ quanh chỗ chọn)")
        self.sel_auto.setChecked(bool(S.opt("sel_auto")))
        f4.addRow("Kiểu", self.sel_mode)
        f4.addRow("Độ đục khi tô màu", self.sel_op)
        f4.addRow("Độ dày viền", self.sel_w)
        f4.addRow("", self.sel_auto)
        f4.addRow(_hint("Đổi nhanh trên bản đồ: nút Kiểu tô đối tượng đang chọn trên thanh công cụ hoặc thanh nhanh "
                        "(bấm: trong suốt ↔ tô màu; thanh trượt: độ đục)."))
        v.addWidget(g4)
        v.addStretch(1)

    def save(self):
        vals = {"coord_copy": self.copy.currentData(), "coord_vn_num": self.vn.isChecked(),
                "ocr_engine": self.ocr.currentData(), "ph_dir": self.ph_dir.text().strip(), "ph_tz": self.ph_tz.value(),
                "snap_tip": self.snap_tip.isChecked(), "snap_check_edit": self.snap_check.isChecked(),
                "snap_glow": self.snap_glow.isChecked(), "snap_glow_color": self.glow_color.currentData(),
                "sel_last_opacity": int(self.sel_op.value()), "sel_width": float(self.sel_w.value()),
                "sel_auto": self.sel_auto.isChecked(),
                "crs_auto": self.crs_auto.isChecked(), "crs_auto_wgs": self.crs_wgs.isChecked(),
                "crs_auto_missing": self.crs_missing.isChecked(), "crs_auto_note": self.crs_note.isChecked()}
        for k, val in vals.items():
            S.set_opt(k, val)
        mode = self.sel_mode.currentData()
        S.set_opt("sel_mode", "qgis" if mode == "qgis" else "on")
        if mode == "clear":
            S.set_opt("sel_opacity", 0)
        elif mode == "fill":
            S.set_opt("sel_opacity", int(self.sel_op.value()))


# ------------------------------------------------------------------------------- forms, lot numbers, editing
FA_KEYS = {"fa_on": "Bật gợi ý điền thuộc tính trên biểu mẫu (nút ▾ cạnh mỗi ô)",
           "fa_buttons": "Hiện nút ▾ cạnh từng ô",
           "fa_bar": "Hiện thanh “Điền chắc chắn · Như lô bên cạnh · Như lần trước” đầu biểu mẫu",
           "fa_auto_new": "Lô mới vẽ: tự điền các giá trị chắc chắn (diện tích, hành chính, mã theo danh mục…)",
           "fa_overlay": "Lấy gợi ý từ lớp vùng khác đang mở (tiểu khu, khoảnh, xã… chứa lô)",
           "fa_toggle": "Hiện ô tích “Gợi ý” trên dòng Actions của hộp thuộc tính (bật / tắt gợi ý ngay trên hộp)",
           "fa_bg": "Lớp lớn: đọc dữ liệu cho gợi ý điền ở luồng nền — biểu mẫu mở ngay, gợi ý hiện sau ít giây thay vì "
                    "làm QGIS đứng; tắt nếu cần gợi ý có ngay khi mở biểu mẫu"}
EG_KEYS = {"eg_on": "Bảo vệ khi lưu: lưu lỗi vì thay đổi trỏ tới lô không còn trong tệp → đề nghị cứu lô mới và lưu "
                    "lại; lưu xong làm mới lớp cùng tệp",
           "eg_dup": "Bật chế độ sửa: cảnh báo khi tệp của lớp đang nạp thêm ở lớp khác",
           "eg_fmt": "Bật chế độ sửa lớp Shapefile / GeoJSON: nhắc một lần rằng xóa lô sẽ đánh lại số fid"}


class FormsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        from ..core import form_suggest as FS
        from ..core import lotnum as LN

        v = QVBoxLayout(self)
        g1 = _td_QGroupBox("Gợi ý điền thuộc tính (biểu mẫu một lô, dạng biểu mẫu của bảng, sửa nhiều lô)")
        f1 = QVBoxLayout(g1)
        self.fa = {}
        for k, t in FA_KEYS.items():
            b = _td_QCheckBox(t)
            b.setChecked(bool(S.opt(k)))
            self.fa[k] = b
            f1.addWidget(b)
        hs = QHBoxLayout()
        hs.addWidget(_td_QLabel("Thứ tự giá trị trong menu ▾"))
        cs = QComboBox()
        for k, t in FS.SORT_MODES.items():
            cs.addItem(t, k)
        cs.setCurrentIndex(max(0, cs.findData(str(S.opt("fa_sort") or "value"))))
        cs.setToolTip("Từ nhỏ đến lớn: số 2019 → 2027, tháng 1 → 12; chữ A → Z theo bảng chữ tiếng Việt. Gợi ý theo "
                      "ngữ cảnh (lô bên cạnh, theo chủ, tính từ hình, lần trước) vẫn đứng đầu.")
        hs.addWidget(cs, 1)
        f1.addLayout(hs)
        self.c = {"fa_sort": cs}
        f1.addWidget(_hint("Gợi ý lấy từ dữ liệu của chính lớp (giá trị đã có, lô bên cạnh, quan hệ giữa các trường), "
                           "danh mục mã của Sổ tay kiểm kê rừng, chú giải của kiểu đang dùng, ranh hành chính và hình "
                           "lô. Không gửi dữ liệu ra ngoài, không dùng AI. Trường cá nhân (CCCD, năm sinh…) chỉ gợi ý "
                           "theo đúng chủ đã chọn."))
        v.addWidget(g1)
        g0 = _td_QGroupBox("Bảo vệ khi sửa lớp")
        f0 = QVBoxLayout(g0)
        for k, t in EG_KEYS.items():
            b = _td_QCheckBox(t)
            b.setChecked(bool(S.opt(k)))
            self.fa[k] = b
            f0.addWidget(b)
        v.addWidget(g0)
        g2 = _td_QGroupBox("Đánh số lô — mặc định")
        f2 = QFormLayout(g2)
        for key, opts, lab in (("ln_mode", LN.MODES, "Chế độ"), ("ln_split", LN.SPLITS, "Lô tách"),
                               ("ln_order", LN.ORDERS, "Thứ tự đọc"), ("ln_far", LN.FARS, "Trùng mã không liền nhau")):
            cb = QComboBox()
            for k, t in opts.items():
                cb.addItem(t, k)
            cb.setCurrentIndex(max(0, cb.findData(S.opt(key))))
            self.c[key] = cb
            f2.addRow(lab, cb)
        v.addWidget(g2)
        v.addStretch(1)

    def save(self):
        for k, b in self.fa.items():
            S.set_opt(k, bool(b.isChecked()))
        for k, cb in self.c.items():
            S.set_opt(k, cb.currentData())


# ------------------------------------------------------------------------------------------ working-layer highlight
COLORS = (("lh_bg", "Màu nền lớp đang chọn"), ("lh_edit_bg", "Màu nền lớp đang sửa"), ("lh_text", "Màu chữ"),
          ("lh_bar", "Màu viền trái"), ("lh_edit_bar", "Màu viền khi đang sửa"))


class HighlightPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        from qgis.gui import QgsColorButton

        v = QVBoxLayout(self)
        g1 = _td_QGroupBox("Làm nổi lớp đang làm việc trên bảng Lớp")
        f1 = QFormLayout(g1)
        self.on = _td_QCheckBox("Bật / tắt tính năng")
        self.on.setToolTip("Dòng của lớp đang làm việc có nền màu, chữ đậm và viền trái; lớp đang mở sửa thì nền đỏ "
                           "nhạt. Biểu tượng chỉ báo của QGIS (lọc, lớp tạm…) giữ nguyên.")
        f1.addRow(self.on)
        self.colors = {}
        for key, label in COLORS:
            b = QgsColorButton()
            b.setAllowOpacity(False)
            b.setShowNoColor(False)
            b.setDefaultColor(QColor(str(S.OPT_DEFAULTS[key])))
            b.setMinimumWidth(90)
            self.colors[key] = b
            f1.addRow(label, b)
        self.bar_width = QSpinBox()
        self.bar_width.setRange(1, 8)
        self.bar_width.setSuffix(" px")
        f1.addRow("Độ dày viền trái", self.bar_width)
        self.bold = _td_QCheckBox("Chữ đậm")
        self.all_edit = _td_QCheckBox("Đánh dấu cả lớp khác đang sửa (viền mảnh)")
        self.group = _td_QCheckBox("Đánh dấu nhóm thu gọn chứa lớp đang làm việc")
        self.all_edit.setToolTip("Lớp khác đang mở sửa có viền trái mảnh màu “viền khi đang sửa” — đỡ quên Lưu")
        self.group.setToolTip("Nhóm đang thu gọn có chứa lớp đang làm việc được đánh dấu viền trái")
        for w in (self.bold, self.all_edit, self.group):
            f1.addRow(w)
        v.addWidget(g1)
        v.addStretch(1)
        self.load()

    def load(self, defaults: bool = False):
        def get(k):
            return S.OPT_DEFAULTS[k] if defaults else S.opt(k)

        self.on.setChecked(bool(get("lh_on")))
        for key, b in self.colors.items():
            b.setColor(QColor(str(get(key))))
        self.bar_width.setValue(int(get("lh_width")))
        self.bold.setChecked(bool(get("lh_bold")))
        self.all_edit.setChecked(bool(get("lh_all_edit")))
        self.group.setChecked(bool(get("lh_group")))

    def save(self):
        S.set_opt("lh_on", self.on.isChecked())
        for key, b in self.colors.items():
            S.set_opt(key, b.color().name().upper())
        S.set_opt("lh_width", int(self.bar_width.value()))
        S.set_opt("lh_bold", self.bold.isChecked())
        S.set_opt("lh_all_edit", self.all_edit.isChecked())
        S.set_opt("lh_group", self.group.isChecked())


# ------------------------------------------------------------------------------------------- quick bar on the map
class QuickBarPage(QWidget):
    """Thanh nhanh trên bản đồ: hiện / ẩn, vị trí; ô Tới tọa độ (hệ, kiểu nhập, thứ tự, kinh tuyến trục, múi UTM, tỷ lệ,
    ghim) và ô Tìm lô / đối tượng (phạm vi, số gợi ý, chọn khi tới); lịch sử; phím tắt."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from ..core import coords as C
        from . import quickbar as QB

        v = QVBoxLayout(self)
        g = _td_QGroupBox("Thanh nhanh trên bản đồ")
        f = QFormLayout(g)
        self.on = _td_QCheckBox("Hiện thanh nhanh ở góc khung bản đồ")
        self.pos = _combo(list(QB.POSITIONS), S.opt("qb_pos"))
        self.fold = _td_QCheckBox("Thu gọn — chỉ còn nút tròn (bấm nút tròn để mở thanh)")
        self.show_goto = _td_QCheckBox("Ô Tới tọa độ (cũng là lệnh Nhảy tới tọa độ…)")
        self.show_find = _td_QCheckBox("Ô Tìm lô / đối tượng trên mọi lớp (gợi ý khi gõ)")
        f.addRow(self.on)
        f.addRow("Vị trí", self.pos)
        f.addRow(self.fold)
        f.addRow(self.show_goto)
        f.addRow(self.show_find)
        v.addWidget(g)
        g2 = _td_QGroupBox("Tới tọa độ")
        f2 = QFormLayout(g2)
        self.sys = _combo([(c, n) for c, n, _f in QB.SYSTEMS if c != "crs"] + [("crs", "Hệ khác (EPSG…)")],
                          S.opt("qb_goto_sys"))
        self.input = _combo(list(QB.INPUTS), S.opt("qb_goto_input"))
        self.o_geo = _combo(list(QB.ORDERS["geo"]), QB.order_of("geo"))
        self.o_vn = _combo(list(QB.ORDERS["vn2000"]), QB.order_of("vn2000"))
        self.o_proj = _combo(list(QB.ORDERS["proj"]), QB.order_of("proj"))
        ktt = [("auto", "Tự chọn: theo hệ VN-2000 của dự án, không có thì theo tỉnh ở giữa bản đồ")]
        ktt += [(str(k), f"{C.fmt_ktt(k)} — {provs}") for k, provs in C.all_ktt()]
        self.ktt = QComboBox()
        for code, name in ktt:
            self.ktt.addItem(name, code)
        I18N.keep(self.ktt)
        self.ktt.setItemText(0, I18N.tr(ktt[0][1]))
        self.utm = QLineEdit(str(S.opt("qb_goto_utm") or "auto"))
        self.utm.setToolTip("Múi UTM khi gõ hai số Đông, Bắc: auto = theo giữa bản đồ; hoặc ví dụ 48N, 49N, 31N, 55S")
        self.crs_btn = _td_QPushButton("Chọn hệ tọa độ…")
        self.crs_lab = _td_QLabel(str(S.opt("qb_goto_crs") or "") or "—")
        self.crs_lab.setTextFormat(Qt.TextFormat.PlainText)     # name or WKT of a coordinate system
        self.crs_btn.clicked.connect(lambda _c=False: self._pick_crs())
        crs_row = QHBoxLayout()
        crs_row.addWidget(self.crs_lab, 1)
        crs_row.addWidget(self.crs_btn)
        self.scale = _combo(list(QB.SCALES), S.opt("qb_goto_scale"))
        self.pin = _combo(list(QB.PIN_MODES), S.opt("qb_pin"))
        f2.addRow("Hệ tọa độ mặc định", self.sys)
        f2.addRow("Kiểu nhập", self.input)
        f2.addRow("Thứ tự hai ô — độ, độ-phút-giây", self.o_geo)
        f2.addRow("Thứ tự hai ô — VN-2000", self.o_vn)
        f2.addRow("Thứ tự hai ô — UTM, hệ mét khác", self.o_proj)
        f2.addRow("Kinh tuyến trục (VN-2000)", self.ktt)
        f2.addRow("Múi UTM", self.utm)
        f2.addRow("Hệ khác", crs_row)
        f2.addRow("Khi tới, phóng tới tỷ lệ", self.scale)
        f2.addRow("Ghim điểm khi tới", self.pin)
        v.addWidget(g2)
        g3 = _td_QGroupBox("Tìm lô / đối tượng trên mọi lớp")
        f3 = QFormLayout(g3)
        self.scope = _combo(list(QB.SCOPES), S.opt("qb_find_scope"))
        self.fmax = QSpinBox()
        self.fmax.setRange(3, 20)
        self.fmax.setValue(int(S.opt("qb_find_max") or 8))
        self.fsel = _td_QCheckBox("Chọn luôn đối tượng khi bấm một gợi ý (không chỉ phóng tới, nháy sáng)")
        self.hist = _td_QCheckBox("Nhớ lịch sử tìm và tọa độ (hiện khi bấm vào ô đang trống)")
        clr = _td_QPushButton("Xóa lịch sử")
        clr.clicked.connect(lambda _c=False: (S.json_put("qb_goto_hist", []), S.json_put("qb_find_hist", [])))
        hh = QHBoxLayout()
        hh.addWidget(self.hist, 1)
        hh.addWidget(clr)
        f3.addRow("Tìm trong", self.scope)
        f3.addRow("Số gợi ý tối đa", self.fmax)
        f3.addRow(self.fsel)
        f3.addRow(hh)
        v.addWidget(g3)
        v.addWidget(_hint("Gợi ý như Google Maps: bấm vào ô trống để thấy lịch sử; gõ vài chữ (không cần dấu) để thấy lô, "
                          "chủ, số thửa, tên khớp nhất trên các lớp; gõ tọa độ vào ô tìm cũng được. Lên / Xuống để chọn, "
                          "Enter để tới. Không đưa số giấy tờ, năm sinh vào gợi ý; lịch sử không lưu chuỗi giống số giấy "
                          "tờ / số điện thoại."))
        v.addWidget(_hint("Phím tắt: plugin không đặt phím tắt mặc định nào. Muốn gán phím cho một lệnh (ví dụ Nhảy tới "
                          "tọa độ…): QGIS ▸ Cài đặt ▸ Phím tắt (Settings ▸ Keyboard Shortcuts), gõ tên lệnh để tìm."))
        v.addStretch(1)
        self.load()

    def _pick_crs(self):
        try:
            from qgis.gui import QgsProjectionSelectionDialog
            from qgis.core import QgsCoordinateReferenceSystem

            d = QgsProjectionSelectionDialog(self)
            cur = self.crs_lab.text()
            if cur and cur != "—":
                d.setCrs(QgsCoordinateReferenceSystem(cur))
            if d.exec() and d.crs().isValid():
                self.crs_lab.setText(d.crs().authid() or d.crs().toWkt())
        except Exception as e:  # noqa: BLE001
            _log_note("ui.settings_pub:QuickBarPage._pick_crs", e)

    def load(self, defaults: bool = False):
        from . import quickbar as QB

        def val(k):
            return S.OPT_DEFAULTS[k] if defaults else S.opt(k)

        self.on.setChecked(bool(val("qb_on")))
        self.pos.setCurrentIndex(max(0, self.pos.findData(val("qb_pos"))))
        self.fold.setChecked(bool(val("qb_collapsed")))
        self.show_goto.setChecked(bool(val("qb_show_goto")))
        self.show_find.setChecked(bool(val("qb_show_find")))
        self.sys.setCurrentIndex(max(0, self.sys.findData(val("qb_goto_sys"))))
        self.input.setCurrentIndex(max(0, self.input.findData(val("qb_goto_input"))))
        for cb, grp in ((self.o_geo, "geo"), (self.o_vn, "vn2000"), (self.o_proj, "proj")):
            code = QB.ORDERS[grp][0][0] if defaults else QB.order_of(grp)
            cb.setCurrentIndex(max(0, cb.findData(code)))
        k = str(val("qb_goto_ktt") or "auto")
        i = self.ktt.findData(k)
        if i < 0:
            try:
                i = next((j for j in range(self.ktt.count()) if self.ktt.itemData(j) != "auto"
                          and abs(float(self.ktt.itemData(j)) - float(k)) < 1e-6), 0)
            except ValueError:
                i = 0
        self.ktt.setCurrentIndex(max(0, i))
        self.utm.setText(str(val("qb_goto_utm") or "auto"))
        self.crs_lab.setText(str(val("qb_goto_crs") or "") or "—")
        self.scale.setCurrentIndex(max(0, self.scale.findData(val("qb_goto_scale"))))
        self.pin.setCurrentIndex(max(0, self.pin.findData(val("qb_pin"))))
        self.scope.setCurrentIndex(max(0, self.scope.findData(val("qb_find_scope"))))
        self.fmax.setValue(int(val("qb_find_max") or 8))
        self.fsel.setChecked(bool(val("qb_find_select")))
        self.hist.setChecked(bool(val("qb_hist_on")))

    def save(self):
        import re

        from . import quickbar as QB

        S.set_opt("qb_on", self.on.isChecked())
        S.set_opt("qb_pos", self.pos.currentData())
        S.set_opt("qb_collapsed", self.fold.isChecked())
        goto, find = self.show_goto.isChecked(), self.show_find.isChecked()
        if not goto and not find:
            goto = True
        S.set_opt("qb_show_goto", goto)
        S.set_opt("qb_show_find", find)
        crs = self.crs_lab.text().strip()
        crs = "" if crs == "—" else crs
        sys_code = self.sys.currentData()
        if sys_code == "crs" and not crs:
            sys_code = "auto"
        S.set_opt("qb_goto_sys", sys_code)
        S.set_opt("qb_goto_crs", crs)
        S.set_opt("qb_goto_input", self.input.currentData())
        for cb, grp in ((self.o_geo, "geo"), (self.o_vn, "vn2000"), (self.o_proj, "proj")):
            QB.set_order(grp, cb.currentData())
        S.set_opt("qb_goto_ktt", self.ktt.currentData() or "auto")
        z = self.utm.text().strip().upper()
        m = re.match(r"^(\d{1,2})\s*([NS])?$", z)
        S.set_opt("qb_goto_utm", f"{int(m.group(1))}{m.group(2) or 'N'}" if m and 1 <= int(m.group(1)) <= 60 else "auto")
        S.set_opt("qb_goto_scale", int(self.scale.currentData() or 0))
        S.set_opt("qb_pin", self.pin.currentData())
        S.set_opt("qb_find_scope", self.scope.currentData())
        S.set_opt("qb_find_max", int(self.fmax.value()))
        S.set_opt("qb_find_select", self.fsel.isChecked())
        S.set_opt("qb_hist_on", self.hist.isChecked())


# ------------------------------------------------------------------------------------------------------- dialog
class SettingsDialog(QDialog):
    def __init__(self, parent=None, tab: str | None = None, plugin=None):
        super().__init__(parent)
        self.setObjectName("tdpub_settings")
        self.setWindowTitle("Cài đặt — Forest and Parcel Toolkit")
        self.plugin = plugin
        self.tabs = QTabWidget()
        self.p_lang = LangPage(dialog=self)
        self.p_table = TablePage()
        self.p_layers = LayersPage()
        self.p_sel = SelPage()
        self.p_field = FieldPage()
        self.p_forms = FormsPage()
        self.p_hl = HighlightPage()
        self.p_qb = QuickBarPage()
        self.pages = [self.p_lang, self.p_table, self.p_layers, self.p_sel, self.p_field, self.p_forms, self.p_hl,
                      self.p_qb]
        names = ["Ngôn ngữ", "Bảng thuộc tính", "Lớp bản đồ · Kiểm tra · Thống kê", "Lô đang chọn · Bảng Lớp",
                 "Tọa độ · Ảnh thực địa · Bắt điểm · Đối tượng đang chọn", "Biểu mẫu · Đánh số lô · Bảo vệ khi sửa",
                 "Làm nổi lớp đang làm việc", "Thanh nhanh trên bản đồ"]
        for w, name in zip(self.pages, names):
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setWidget(w)
            self.tabs.addTab(sc, name)
        self.tabs.tabBar().hide()
        self.nav = QListWidget()
        self.nav.setObjectName("tdpub_settings_nav")
        self._fill_nav()
        self.nav.currentRowChanged.connect(lambda r: self.tabs.setCurrentIndex(r) if r >= 0 else None)
        self.tabs.currentChanged.connect(lambda i: self.nav.setCurrentRow(i) if self.nav.currentRow() != i else None)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Tìm cài đặt…")
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(self._search)
        self.msg = _td_QLabel("")
        self.msg.setTextFormat(Qt.TextFormat.PlainText)
        self.msg.setWordWrap(True)
        self.def_b = _td_QPushButton("Mặc định trang này")
        self.def_b.setToolTip("Đưa mọi ô của trang đang xem về giá trị mặc định (chưa lưu cho tới khi bấm Lưu)")
        self.def_b.clicked.connect(self._defaults_page)
        self._hl = []
        if tab in TABS:
            self.tabs.setCurrentIndex(TABS.index(tab))
        self.nav.setCurrentRow(self.tabs.currentIndex())
        left = QVBoxLayout()
        left.addWidget(self.find)
        left.addWidget(self.nav, 1)
        body = QHBoxLayout()
        body.addLayout(left)
        body.addWidget(self.tabs, 1)
        lay = QVBoxLayout(self)
        lay.addLayout(body, 1)
        lay.addWidget(self.msg)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Save).setText("Lưu")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        bb.addButton(self.def_b, QDialogButtonBox.ButtonRole.ResetRole)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(900, 640)
        try:
            scr = self.screen().availableGeometry() if hasattr(self, "screen") and self.screen() else None
            if scr is not None and self.height() > 0.9 * scr.height():
                self.resize(self.width(), int(0.9 * scr.height()))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.settings_pub:SettingsDialog", _td_e)
        I18N.on_change(self._lang_changed)
        self.finished.connect(lambda _r: I18N.off_change(self._lang_changed))

    def _fill_nav(self):
        row = self.nav.currentRow()
        self.nav.clear()
        for i in range(self.tabs.count()):
            self.nav.addItem(I18N.tr(self.tabs.tabText(i)).replace("&&", "&"))
        self.nav.setFixedWidth(min(320, max(180, self.nav.sizeHintForColumn(0) + 2 * self.nav.frameWidth() + 12)))
        if row >= 0:
            self.nav.setCurrentRow(row)

    def _lang_changed(self, _lang):
        try:
            self._fill_nav()
        except RuntimeError:
            pass

    def _page_texts(self, i: int) -> str:
        from qgis.PyQt.QtWidgets import QAbstractButton

        from ..core.vnconv import strip_marks

        w = self.tabs.widget(i)
        parts = [self.nav.item(i).text() if self.nav.item(i) else ""]
        for x in w.findChildren(QLabel):
            parts.append(x.text())
        for x in w.findChildren(QAbstractButton):
            parts += [x.text(), x.toolTip()]
        for x in w.findChildren(QGroupBox):
            parts.append(x.title())
        for x in w.findChildren(QComboBox):
            parts += [QComboBox.itemText(x, j) for j in range(x.count())] + [x.toolTip()]
        return strip_marks(" ".join(p for p in parts if p)).lower()

    def _search(self, text: str):
        from qgis.PyQt.QtWidgets import QAbstractButton

        from ..core.vnconv import strip_marks

        for x, old in self._hl:
            try:
                x.setStyleSheet(old)
            except RuntimeError:
                pass
        self._hl = []
        words = strip_marks(text or "").lower().split()
        first = None
        for i in range(self.nav.count()):
            ok = not words or all(wd in self._page_texts(i) for wd in words)
            self.nav.item(i).setHidden(not ok)
            if ok and first is None:
                first = i
        if not words:
            return
        if first is not None and self.nav.item(self.tabs.currentIndex()).isHidden():
            self.nav.setCurrentRow(first)
        page = self.tabs.currentWidget()
        for x in page.findChildren(QLabel) + page.findChildren(QAbstractButton) + page.findChildren(QGroupBox):
            t = x.title() if isinstance(x, QGroupBox) else x.text()
            if t and all(wd in strip_marks(t).lower() for wd in words):
                self._hl.append((x, x.styleSheet()))
                x.setStyleSheet("background:#fff59d;")

    def _defaults_page(self):
        """Build the page shown with every default value (settings.defaults_mode) and copy its boxes here."""
        from qgis.PyQt.QtWidgets import QAbstractSlider, QRadioButton

        i = self.tabs.currentIndex()
        page = self.pages[i]
        if isinstance(page, (HighlightPage, QuickBarPage)):
            page.load(defaults=True)
            self.msg.setText("Trang đang xem: các ô về mặc định (chưa lưu — bấm Lưu).")
            return 1
        if isinstance(page, LangPage):
            page.combo.setCurrentIndex(max(0, page.combo.findData("auto")))
            return 1
        try:
            with S.defaults_mode():
                fresh = type(page)()
        except Exception as e:  # noqa: BLE001
            _log_note("ui.settings_pub:_defaults_page", e)
            self.msg.setText(f"Không dựng được giá trị mặc định: {e}")
            return 0
        n = skipped = 0
        try:
            for cls, get, put in ((QCheckBox, "isChecked", "setChecked"), (QRadioButton, "isChecked", "setChecked"),
                                  (QComboBox, "currentIndex", "setCurrentIndex"), (QSpinBox, "value", "setValue"),
                                  (QDoubleSpinBox, "value", "setValue"), (QAbstractSlider, "value", "setValue"),
                                  (QLineEdit, "text", "setText")):
                a = [x for x in fresh.findChildren(cls) if type(x) is cls or cls is QAbstractSlider]
                b = [x for x in page.findChildren(cls) if type(x) is cls or cls is QAbstractSlider]
                if cls is QLineEdit:
                    a = [x for x in a if x.parent() is not None and not isinstance(x.parent(), (QComboBox, QSpinBox,
                                                                                                QDoubleSpinBox))]
                    b = [x for x in b if x.parent() is not None and not isinstance(x.parent(), (QComboBox, QSpinBox,
                                                                                                QDoubleSpinBox))]
                if len(a) != len(b):
                    skipped += len(b)
                    continue
                for x, y in zip(a, b):
                    val = getattr(x, get)()
                    if getattr(y, get)() != val:
                        getattr(y, put)(val)
                        n += 1
        finally:
            fresh.deleteLater()
        self.msg.setText(f"Trang đang xem: {n} ô về mặc định (chưa lưu — bấm Lưu)."
                         + (f" {skipped} ô không đối chiếu được, giữ nguyên." if skipped else ""))
        return n

    def _save(self):
        for p in self.pages:
            try:
                p.save()
            except Exception as e:  # noqa: BLE001 — one page failing must not lose the others
                _log_note(f"ui.settings_pub:save/{type(p).__name__}", e)
        self.accept()

    def reject(self):
        try:
            self.p_lang.revert()
        except Exception as e:  # noqa: BLE001
            _log_note("ui.settings_pub:reject", e)
        super().reject()
