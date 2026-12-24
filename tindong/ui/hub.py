"""Commands of the public Forest and Parcel Toolkit build: map-layer tools, attribute tools, coordinates, field photos, snapping,
layer check and statistics. Creates the QActions (each runs through the error guard) and keeps the background helpers
(automatic outline colours, selected-lot info, layer context menu, layers-panel buttons, form assistant, "which layer
is this?" pointer, working-layer highlight, VN-2000 auto CRS, find-lot locator)."""
from __future__ import annotations

import os

from qgis.core import QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QObject, QProcess, Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QApplication

from .. import settings as S
from ..compat import ival
from ..core import layer_src as LS
from ..core import safe as K
from ..core.log import note as _log_note
from ..i18n.qtx import QFileDialog, QMenu, QMessageBox, tbar
from .guard import guard
from ..i18n.qtx import QAction as _td_QAction

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICONS = os.path.join(HERE, "icons")
TITLE = "Forest and Parcel Toolkit"


def _icon(name: str) -> QIcon:
    return QIcon(os.path.join(ICONS, name))


class Hub(QObject):
    def __init__(self, iface, plugin=None, version: str = ""):
        super().__init__()
        self.iface = iface
        self.pl = plugin
        self.version = version
        self.dialogs: list = []
        self.a: dict = {}
        self.icons: dict = {}
        self.qa_dock = None
        self.autostyler = None
        self.sel_info = None
        self.layer_toolbar = None
        self.layer_menu = None
        self.snap = None
        self.snap_menu = None
        self.selstyle = None
        self.selstyle_menu = None
        self.quickbar = None
        self.info_sel = None
        self.coord_dock = None
        self.photo_dock = None
        self.form_assist = None
        self.edit_guard = None
        self.pointer = None
        self.pick_tool = None
        self.lh = None
        self.crs_auto = None
        self.locator = None
        self._label_bars: list = []
        self.launch = QProcess.startDetached      # replaced in tests
        self.launched: list = []

    @property
    def bar(self):       # draws its text as HTML: names, values, paths and error texts go through K.esc
        return tbar(self.iface.messageBar()) if self.iface is not None else None

    # ------------------------------------------------------------------------------------------------- actions
    def make_actions(self, mw) -> dict:
        """Create every command; returns the menu groups {"ly", "field", "qa", "table"} (None = separator)."""
        def act(key, text, slot, tip="", icon=None, checkable=False, checked=False):
            a = _td_QAction(icon or QIcon(), text, mw)
            a.setObjectName(f"tdpub_cmd_{key}")     # tên cố định: phím người dùng tự gán ở QGIS giữ qua mọi ngôn ngữ
            if checkable:
                a.setCheckable(True)
                a.setChecked(bool(checked))
            a.triggered.connect(lambda _c=False, f=guard(self.iface, text.replace("&&", "&").rstrip("…"), slot): f())
            if tip:
                a.setToolTip(tip)
                a.setStatusTip(tip)
            self.a[key] = a
            return a

        ic_ly = _icon("layerstyle.svg")
        self.icons = {"ly": ic_ly, "qa": _icon("check.svg"), "coords": _icon("coords.svg"), "photo": _icon("photo.svg"),
                      "snap": _icon("snap.svg"), "pick": _icon("pick.svg"), "label": _icon("label.svg"),
                      "selinfo": _icon("selinfo.svg"), "ident": _icon("ident.svg"), "folder": _icon("folder.svg"),
                      "textconv": _icon("textconv.svg"), "search": _icon("search.svg"), "tools": _icon("tools.svg")}
        # ---- map layer: colours, labels, layer info
        ly = [act("autostyle", "Tô màu viền tự động (lớp đang chọn)", lambda: self.autostyle(None),
                  "Viền màu dễ phân biệt, nền trong suốt; kiểu cũ cất trong Styles", ic_ly),
              act("thematic", "Tô màu theo trường (tự chọn thông minh)…", lambda: self.open_thematic(None),
                  "Tô màu theo trạng thái, loài cây, năm trồng, cấp tuổi… — plugin chọn trường đáng tô, chia nhóm, "
                  "chọn màu; đổi gì áp ngay; kiểu cũ cất để quay lại", ic_ly),
              act("style_custom", "Tùy chỉnh viền (màu, độ dày, nét)…", lambda: self.style_custom(None),
                  "Màu, độ dày, kiểu nét, nét lót, tô nền của lớp đang chọn; áp ngay; nhớ cho tệp"),
              act("style_all", "Tô viền mọi lớp đang mở", self.autostyle_all,
                  "Kiểu cũ của từng lớp vẫn cất để quay lại"),
              act("style_restore_all", "Trả kiểu gốc mọi lớp", self.restore_all,
                  "Trả ký hiệu trước khi tô cho mọi lớp đã tô (nhãn giữ nguyên)"),
              act("labels_quick", "Nhãn nhanh (lớp đang chọn)", lambda: self.labels_quick(None),
                  "Gắn ngay nhãn gợi ý tốt nhất theo dữ liệu của lớp: trường có dữ liệu, tỷ lệ theo cỡ lô",
                  self.icons["label"]),
              act("labels", "Nhãn thông minh…", lambda: self.open_labels(None),
                  "Tự nhận loại bản đồ (lô rừng, thửa, hành chính, OTC…), chọn trường theo % có dữ liệu, số kiểu "
                  "Việt Nam, tỷ lệ hiện theo cỡ lô"),
              act("ident", "Nhận diện lớp (loại bản đồ, trường)…", lambda: self.open_ident(None),
                  "Plugin nhận lớp là gì, trường nào là gì (theo tên, giá trị, hình); sửa và nhớ theo cấu trúc",
                  self.icons["ident"]),
              act("selinfo", "Thông tin lô đang chọn trên bản đồ", lambda: self.set_sel_info(not S.opt("si_on")),
                  "Lô đang chọn: viền sáng màu riêng, đỉnh đánh số như trích lục, độ dài cạnh, diện tích, chu vi",
                  self.icons["selinfo"], checkable=True, checked=S.opt("si_on")),
              act("info_on_select", "Chọn lô là hiện bảng thông tin", lambda: self.set_info_on_select(
                  not S.opt("info_on_select")),
                  "Bấm chọn một lô trên bản đồ là bảng thuộc tính hiện ngay — mỗi lớp một bảng: bấm lô khác cùng lớp, "
                  "vẫn bảng đó đổi sang lô mới; lớp đang sửa thì sửa được (có Gợi ý điền)",
                  self.icons["selinfo"], checkable=True, checked=S.opt("info_on_select")),
              act("textconv", "Chuyển mã chữ && Lưu thành…", lambda: self.open_textconv(None),
                  "Unicode, TCVN3, VNI, VIQR, Unicode tổ hợp, CP1258, không dấu; sửa lỗi bảng mã; tại chỗ hoặc ra "
                  "GeoPackage, Shapefile, GeoJSON, KML, CSV, Excel, MapInfo, DXF", self.icons["textconv"]),
              act("folder", "Mở thư mục chứa lớp", lambda: self.open_folder(None),
                  "Mở thư mục và chọn sẵn tệp của lớp đang chọn (Windows Explorer)", self.icons["folder"]),
              None,
              # ---- fields and numbering
              act("fields", "Quản lý trường…", lambda: self.open_fields(None),
                  "Đổi tên / kiểu / độ dài, thêm – nhân đôi – xóa trường, chuẩn hóa tên theo Sổ tay kiểm kê, xem trước "
                  "rồi áp trong một lệnh hoàn tác; lưu có sao lưu tệp"),
              act("lotnum", "Đánh số lô (mã lô)…", lambda: self.open_lotnum(None),
                  "Giữ mã đã có, lô chưa có số lấy số tiếp theo trong khoảnh; lô tách thêm A, B, C… hoặc số mới; trên "
                  "→ dưới, trái → phải theo tâm lô; xem trước rồi ghi"),
              act("cnbd460", "Cập nhật CNBD (thêm a/b/c mã trùng)…", lambda: self.open_cnbd(None),
                  "Mã xuất hiện một lần chép sang trường đích; mã trùng thêm a, b, c… (quá 26: aa, ab…) theo FID / vị "
                  "trí lô / trường khác, tránh mã đã có; xem trước rồi ghi, một lệnh hoàn tác"),
              act("stt460", "Đánh STT_moi theo STT và CNBD…", lambda: self.open_stt(None),
                  "Xếp tự nhiên theo STT rồi CNBD (2 < 10, 2a < 2b), đánh số từ số bắt đầu theo bước nhảy, có thể đánh "
                  "lại theo nhóm; xem trước rồi ghi"),
              act("seq470", "Đánh số thứ tự lô (nhiều tiêu chí)…", lambda: self.open_seq(None),
                  "Xếp theo tối đa 4 tiêu chí như Sort của Excel (trường bất kỳ nhỏ → lớn, A → Z, vị trí trên bản đồ, "
                  "diện tích), đánh lại theo nhóm, chỉ lô chưa có số, cùng giá trị cùng số; xem trước rồi ghi"),
              act("form_assist", "Gợi ý điền thuộc tính trên biểu mẫu", lambda: self.set_form_assist(not S.opt("fa_on")),
                  "Nút ▾ cạnh mỗi ô của biểu mẫu: danh mục mã, giá trị đã có, lô bên cạnh, diện tích tính từ hình…; "
                  "Điền chắc chắn một bấm; dùng cả khi sửa nhiều lô", checkable=True, checked=S.opt("fa_on")),
              None,
              # ---- saving, cleaning
              act("save_fix", "Sửa lỗi lưu lớp (feature … not found)…", lambda: self.open_save_fix(None),
                  "Lưu lỗi vì thay đổi trỏ tới lô không còn trong tệp: sao lưu lô mới ra tệp, bỏ phần hỏng, giữ thay "
                  "đổi hợp lệ rồi lưu; báo lớp nào cùng tệp đang nạp hai lần"),
              act("pack", "Dọn lớp (như Pack Table)…", lambda: self.open_pack(None),
                  "Như Pack Table của MapInfo: xóa hàng trống / hàng không hình / chấm vụn sau khi cắt (sao lưu "
                  "trước), sửa cột fid trùng / trống, đánh số thứ tự, ghi lại tệp cho fid liền 1..N"),
              None,
              # ---- which layer is this?
              act("lp_pick", "Chọn ở mọi lớp (như MapInfo)", lambda: self.toggle_pick(self.a["lp_pick"].isChecked()),
                  "Nhấp vào điểm / đường / lô ở bất kỳ lớp nào đang hiện: chọn đối tượng lớp vẽ trên cùng, lớp đó sáng "
                  "trong bảng Lớp. Nhấp lại đúng chỗ: lớp bên dưới. Shift + nhấp: thêm / bớt. Kéo khung: chọn ở mọi "
                  "lớp. Esc: bỏ chọn", self.icons["pick"], checkable=True),
              act("lp_status", "Lớp dưới con trỏ ở thanh trạng thái", lambda: self.set_lp_status(not S.opt("lp_on")),
                  "Góc dưới, cạnh ô Tọa độ: “Chỉ vào: lô 12a — lớp …”, “Đang chọn 3 — lớp …”; nhấp vào ô là lớp sáng "
                  "trong bảng Lớp", checkable=True, checked=S.opt("lp_on")),
              act("lp_reveal", "Tự sáng lớp khi chọn đối tượng",
                  lambda: self.set_lp_opt("lp_reveal", not S.opt("lp_reveal")),
                  "Chọn đối tượng ở lớp nào (bảng thuộc tính, chọn theo biểu thức, công cụ của plugin…) thì lớp đó "
                  "thành lớp hiện hành, nhóm chứa lớp mở ra; lớp đang sửa thì giữ nguyên",
                  checkable=True, checked=S.opt("lp_reveal")),
              act("lh460", "Làm nổi lớp đang làm việc", lambda: self.toggle_lh(),
                  "Bảng Lớp: dòng của lớp đang làm việc có nền màu, chữ đậm, viền trái; lớp đang sửa nền đỏ nhạt; giữ "
                  "nguyên biểu tượng chỉ báo của QGIS", checkable=True, checked=S.opt("lh_on")),
              act("lh460_set", "Cài đặt làm nổi lớp đang làm việc…", lambda: self.lh_settings(),
                  "Màu nền, màu nền khi đang sửa, màu chữ, màu viền, độ dày viền trái"),
              self._selstyle_entry(mw, act),
              act("quickbar", "Thanh nhanh trên bản đồ", lambda: self.set_quickbar(not S.opt("qb_on"), say=True),
                  "Thanh nổi ở góc bản đồ: Tới tọa độ (mọi hệ tọa độ, một ô hoặc hai ô) và Tìm lô / đối tượng trên mọi "
                  "lớp với gợi ý khi gõ; tùy chọn ở Cài đặt ▸ Thanh nhanh trên bản đồ", checkable=True,
                  checked=S.opt("qb_on")),
              None,
              # ---- find, replace, brush
              act("find490", "Tìm lô trên mọi lớp…", self.open_find,
                  "Gõ mã lô, tên chủ, số thửa… → tìm trên mọi lớp đang mở (không dấu cũng được); nhấp kết quả để tới "
                  "lô. Ô tìm nhanh của QGIS (Ctrl+K): gõ “lo ” rồi từ cần tìm", self.icons["search"]),
              act("findrep490", "Tìm và thay trong bảng thuộc tính…", self.open_findrep,
                  "Tìm – thay chữ trên nhiều trường, có xem trước từng ô; chuẩn hóa khoảng trắng, hoa thường; một bước "
                  "hoàn tác"),
              act("brush490", "Chổi thuộc tính, gán nhanh giá trị…", self.open_brush,
                  "Chép giá trị các trường đã chọn từ một lô sang lô khác bằng cách nhấp; gán một giá trị cho các lô "
                  "đang chọn")]
        # ---- coordinates, field photos, snapping
        from ..core.snapping import PRESETS

        for key, (name, tip) in PRESETS.items():
            act(f"snap_{key}", name, lambda k=key: self.ensure_snap().preset(k), tip)
        act("snap_only", "Chỉ bắt vào lớp đang chọn", lambda: self.snap_only(None), "Tắt bắt điểm ở mọi lớp khác")
        self.snap_menu = QMenu("Bắt điểm", mw)
        self.snap_menu.setIcon(self.icons["snap"])
        self.snap_menu.aboutToShow.connect(self._fill_snap_menu)
        self.a["snap_menu"] = self.snap_menu.menuAction()
        self._fill_snap_menu()
        act("snap_diag", "Vì sao không bắt được điểm?…", lambda: self.snap_diagnose(),
            "Kiểm 10+ nguyên nhân, mỗi lỗi một nút sửa", self.icons["snap"])
        field = [act("coord_dock", "Bắt tọa độ (VN-2000, WGS 84, UTM)", lambda: self.open_coord(True),
                     "Bấm vào bản đồ → tọa độ mọi hệ, tỉnh, kinh tuyến trục, lô; chép một bấm; mở Google Maps / Earth",
                     self.icons["coords"]),
                 act("coord_jump", "Nhảy tới tọa độ…", lambda: self.open_jump(),
                     "Ô Tới tọa độ trên thanh nhanh: dán chuỗi bất kỳ hoặc gõ X, Y theo hệ chọn (độ, độ-phút-giây, "
                     "VN-2000, UTM, MGRS, hệ của dự án, EPSG…) → phóng tới, ghim, thêm điểm"),
                 act("coord_table", "Bảng tọa độ…", lambda: self.open_coord_table(),
                     "Dán / mở CSV, Excel → kiểm X/Y đảo, trùng, tự cắt, diện tích → điểm + vùng; xuất Excel mọi hệ"),
                 act("coord_ocr", "Đọc tọa độ từ ảnh chụp (không dùng AI)…", lambda: self.open_coord_ocr(),
                     "Ảnh chụp bảng tọa độ → nhận chữ trong máy (Windows OCR / Tesseract / bộ đọc số tích hợp)"),
                 act("coordupd470", "Cập nhật tọa độ vào lớp (VN-2000 + WGS 84)…", lambda: self.open_coordupd(None),
                     "Ghi X, Y VN-2000 (kinh tuyến trục theo lớp / tỉnh) và kinh độ, vĩ độ WGS 84 của tâm từng lô vào "
                     "bảng thuộc tính, cùng một lần; tự nhận hệ tọa độ của lớp; xem trước rồi ghi"),
                 act("crsauto470", "Tự nhận hệ tọa độ VN-2000 khi mở lớp", lambda: self.toggle_crs_auto(),
                     "Lớp vừa mở khai VN-2000 bằng hệ tùy biến (MapInfo, .prj tự viết): tự dùng hệ có sẵn của QGIS "
                     "(mã EPSG) — không phải gán tay; có nút Hoàn lại", checkable=True, checked=S.opt("crs_auto")),
                 act("crsfix470", "Dùng hệ VN-2000 có sẵn của QGIS cho các lớp đang mở…", lambda: self.crs_fix_all(),
                     "Rà các lớp đang mở (cả lớp nạp từ project): lớp khai VN-2000 bằng hệ tùy biến → hệ có mã EPSG "
                     "của QGIS; hỏi trước khi đổi"),
                 act("cogo490", "Góc – cạnh và đỉnh bằng số…", self.open_cogo,
                     "Dựng thửa từ điểm đầu + bảng góc phương vị và chiều dài cạnh (báo sai số khép); xem, sửa tọa độ "
                     "đỉnh bằng số"),
                 None,
                 act("photos_import", "Nhập ảnh thực địa (EXIF, ghép vết GPX)…", lambda: self.open_photos_import(),
                     "Thư mục ảnh → lớp điểm có hướng chụp, giờ, lô, xã; ảnh không GPS ghép theo vết GPX",
                     self.icons["photo"]),
                 act("photos_dock", "Khung ảnh thực địa", lambda: self.open_photo_dock(),
                     "Xem ảnh theo điểm đang chọn, ◀ ▶ theo giờ chụp, ghi chú"),
                 act("photos_kmz", "Xuất ảnh thực địa ra KMZ…", lambda: self.photos_export("kmz"),
                     "Google Earth: điểm + ảnh thu nhỏ trong bóng chú thích"),
                 act("photos_album", "Xuất album ảnh (HTML)…", lambda: self.photos_export("album"), ""),
                 act("photos_relink", "Sửa đường dẫn ảnh đã chuyển thư mục…", lambda: self.photos_relink(None), ""),
                 None,
                 self.snap_menu.menuAction()]
        # ---- check, statistics
        qa = [act("qa", "Kiểm tra toàn diện lớp…", lambda: self.open_qa(None),
                  "49 phép kiểm tra (có hàng trống), điểm sức khỏe, sửa an toàn một lệnh hoàn tác, lớp lỗi, Excel",
                  self.icons["qa"]),
              act("stats", "Thống kê chi tiết lớp → Excel…", lambda: self.export_stats(None),
                  "Theo xã – thôn, năm trồng – loài, cấp diện tích, chủ rừng…")]
        return {"ly": ly, "field": field, "qa": qa}

    def _fill_snap_menu(self):
        self.ensure_snap().make_menu(None, self.snap_menu)

    def _selstyle_entry(self, mw, act):
        """Kiểu tô đối tượng đang chọn: lệnh đổi nhanh (nút trên thanh công cụ) + menu con (độ đục, viền, màu)."""
        act("selstyle", "Đổi nhanh kiểu tô đối tượng đang chọn (trong suốt ↔ tô màu)",
            lambda: self.ensure_selstyle().toggle(),
            "Bấm: đổi nhanh TRONG SUỐT (chỉ viền nổi) ↔ TÔ MÀU cho đối tượng đang chọn ở mọi lớp; màu tự động khác "
            "màu của lớp và nền bản đồ")
        self.selstyle_menu = QMenu("Kiểu tô đối tượng đang chọn", mw)
        self.selstyle_menu.aboutToShow.connect(self._fill_selstyle_menu)
        self.a["selstyle_menu"] = self.selstyle_menu.menuAction()
        self._fill_selstyle_menu()
        return self.selstyle_menu.menuAction()

    def _fill_selstyle_menu(self):
        m = self.ensure_selstyle().make_menu(None, self.selstyle_menu)
        m.insertAction(m.actions()[0] if m.actions() else None, self.a["selstyle"])
        if len(m.actions()) > 1:
            m.insertSeparator(m.actions()[1])

    def set_info_on_select(self, on: bool):
        S.set_opt("info_on_select", bool(on))
        a = self.a.get("info_on_select")
        if a is not None and a.isChecked() != bool(on):
            a.blockSignals(True)
            a.setChecked(bool(on))
            a.blockSignals(False)
        if on and self.info_sel is None and self.iface is not None:
            from .info_on_select import InfoOnSelect

            self.info_sel = InfoOnSelect(self.iface, self)
            self.info_sel.start()

    def set_quickbar(self, on: bool, say: bool = False):
        """Hiện / ẩn thanh nhanh trên bản đồ (nhớ cài đặt)."""
        S.set_opt("qb_on", bool(on))
        a = self.a.get("quickbar")
        if a is not None and a.isChecked() != bool(on):
            a.blockSignals(True)
            a.setChecked(bool(on))
            a.blockSignals(False)
        if on:
            if self.quickbar is None and self.iface is not None and self.iface.mapCanvas() is not None:
                from .quickbar import QuickBar

                self.quickbar = QuickBar(self.iface, self)
            if self.quickbar is not None:
                self.quickbar.show()
                self.quickbar.raise_()
        elif self.quickbar is not None:
            self.quickbar.stop()
            self.quickbar = None
            if say and self.bar is not None:
                self.bar.pushInfo("Forest and Parcel Toolkit", "Đã ẩn thanh nhanh. Bật lại: menu Forest and Parcel "
                                  "Toolkit ▸ Lớp bản đồ ▸ Thanh nhanh trên bản đồ.")
        return self.quickbar

    def _hook_jump(self, on: bool = True):
        """Nút “Nhảy tới tọa độ…” của khung Tọa độ cũng mở ô Tới tọa độ trên thanh nhanh."""
        from . import coord_tools as CT

        if on:
            CT.JUMP_HOOK["fn"] = self._jump_bar
        else:
            CT.JUMP_HOOK.pop("fn", None)

    def refresh_quickbar(self):
        if self.quickbar is not None:
            try:
                self.quickbar.rebuild()
            except RuntimeError:
                self.quickbar = None
        if bool(S.opt("qb_on")) != (self.quickbar is not None):
            self.set_quickbar(bool(S.opt("qb_on")))

    def ensure_selstyle(self):
        if self.selstyle is None:
            from .sel_style import SelStyle

            self.selstyle = SelStyle(self.iface)
            self.selstyle.button_action = self.a.get("selstyle")
            if self.selstyle.button_action is not None:
                self.selstyle.button_action.setIcon(self.selstyle.icon())
        return self.selstyle

    # ------------------------------------------------------------------------------------------------- life cycle
    def start(self, adopt: list | None = None):
        def run(name, fn):
            try:
                fn()
            except Exception as e:  # noqa: BLE001 — one part failing must not stop the plugin
                _log_note(f"ui.hub:start/{name}", e)

        def _autostyle():
            from .autostyle import AutoStyler

            self.autostyler = AutoStyler(self.iface)
            self.autostyler.start()

        def _selinfo():
            from .sel_info import SelInfo

            self.sel_info = SelInfo(self.iface)
            self.sel_info.start()

        def _menu():
            from .layer_menu import LayerMenu

            self.layer_menu = LayerMenu(self.iface, self)
            for key, getter in adopt or []:
                self.layer_menu.adopt(key, getter)
            self.layer_menu.start()

        def _toolbar():
            from .layer_toolbar import LayerToolbar

            self.layer_toolbar = LayerToolbar(self.iface, self)
            self.layer_toolbar.start()

        def _form():
            from .form_assist import FormAssist

            self.form_assist = FormAssist(self.iface, self)
            if FormAssist.wanted():
                self.form_assist.start()

        def _guard():
            from .edit_guard_ui import EditGuard

            self.edit_guard = EditGuard(self.iface)
            self.edit_guard.start()

        def _locator():
            from .find_all_locator import FindAllLocator

            self.locator = FindAllLocator(self.iface)
            self.iface.registerLocatorFilter(self.locator)

        run("autostyle", _autostyle)
        run("selinfo", _selinfo)
        run("layer_menu", _menu)
        run("layer_toolbar", _toolbar)
        run("snap", lambda: self.ensure_snap().start())
        run("sel_style", lambda: self.ensure_selstyle().start())
        run("info_on_select", lambda: self.set_info_on_select(True) if S.opt("info_on_select") else None)
        run("quickbar", lambda: self.set_quickbar(True) if S.opt("qb_on") else None)
        run("jump_hook", self._hook_jump)
        run("form_assist", _form)
        run("edit_guard", _guard)
        run("pointer", lambda: self._start_pointer() if S.opt("lp_on") else None)
        run("highlight", self.start_460)
        run("crs_auto", self.start_470)
        run("locator", _locator)

    def unload(self):
        def run(name, fn):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                _log_note(f"ui.hub:unload/{name}", e)

        for mod, fn in (("find_all_dock", "close_dock"), ("attr_brush_dock", "close_dock")):
            def _close(mod=mod, fn=fn):
                m = __import__(f"{__package__}.{mod}", fromlist=[fn])
                getattr(m, fn)(self.iface)

            run(mod, _close)
        for mod in ("find_replace_dialog", "cogo_dialog"):
            def _dlg(mod=mod):
                m = __import__(f"{__package__}.{mod}", fromlist=["_open"])
                d = getattr(m, "_open", {}).pop("dlg", None)
                if d is not None:
                    d.close()

            run(mod, _dlg)
        for kind in ("seq", "coord", "cnbd", "stt"):
            def _cs(kind=kind):
                from .cnbd_stt_dialog import _open

                d = _open.pop(kind, None)
                if d is not None:
                    d.close()

            run("cnbd_stt", _cs)
        if self.locator is not None:
            run("locator", lambda: self.iface.deregisterLocatorFilter(self.locator))
            self.locator = None
        if self.crs_auto is not None:
            run("crs_auto", self.crs_auto.stop)
            self.crs_auto = None
        if self.lh is not None:
            run("highlight", self.lh.uninstall)
            self.lh = None
        if self.pick_tool is not None:
            def _pick():
                c = self.iface.mapCanvas()
                if c.mapTool() is self.pick_tool:
                    c.unsetMapTool(self.pick_tool)
                self.pick_tool.deleteLater()

            run("pick", _pick)
            self.pick_tool = None
        if self.pointer is not None:
            run("pointer", self.pointer.stop)
            self.pointer = None
        if self.edit_guard is not None:
            run("edit_guard", self.edit_guard.stop)
            self.edit_guard = None
        if self.form_assist is not None:
            run("form_assist", self.form_assist.stop)
            self.form_assist = None
        if self.snap is not None:
            run("snap", self.snap.stop)
            self.snap = None
        run("jump_hook", lambda: self._hook_jump(False))
        if self.quickbar is not None:
            run("quickbar", self.quickbar.stop)
            self.quickbar = None
        if self.info_sel is not None:
            run("info_on_select", self.info_sel.stop)
            self.info_sel = None
        if self.selstyle is not None:
            run("sel_style", self.selstyle.stop)
            self.selstyle = None
        for obj in (self.layer_toolbar, self.sel_info, self.autostyler, self.layer_menu):
            if obj is not None:
                run(type(obj).__name__, obj.stop)
        self.layer_toolbar = self.sel_info = self.autostyler = self.layer_menu = None
        for name in ("coord_dock", "photo_dock", "qa_dock"):
            d = getattr(self, name, None)
            if d is None:
                continue

            def _dock(d=d, name=name):
                if name == "coord_dock":
                    d.set_capture(False)
                self.iface.removeDockWidget(d)
                d.deleteLater()

            run(name, _dock)
            setattr(self, name, None)
        for d in self.dialogs:
            try:
                d.close()
                d.deleteLater()
            except RuntimeError:
                pass
        self.dialogs = []

    def unload_quick(self):
        """QGIS is closing: layers, attribute tables and forms are already gone — only drop references, stop timers,
        remove the locator and the plugin's own docks."""
        def run(name, fn):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                _log_note(f"ui.hub:unload_quick/{name}", e)

        if self.locator is not None:
            run("locator", lambda: self.iface.deregisterLocatorFilter(self.locator))
            self.locator = None
        if self.crs_auto is not None:
            run("crs_auto", self.crs_auto.stop)
            self.crs_auto = None
        if self.lh is not None:
            run("highlight", lambda: self.lh.uninstall(quick=True))
            self.lh = None
        if self.pointer is not None:
            run("pointer", self.pointer.forget)
        self.pointer = None
        self.pick_tool = None
        if self.selstyle is not None:
            run("sel_style", lambda: (self.selstyle.timer.stop(), self.selstyle.live.stop()))
        self.selstyle = None
        self.quickbar = None
        self.info_sel = None
        if self.edit_guard is not None:
            run("edit_guard", self.edit_guard.forget_all)
        self.edit_guard = None
        self.form_assist = None
        for name in ("coord_dock", "photo_dock", "qa_dock"):
            d = getattr(self, name, None)
            if d is None:
                continue

            def _dock(d=d):
                self.iface.removeDockWidget(d)
                d.deleteLater()

            run(name, _dock)
            setattr(self, name, None)
        self.dialogs = []

    # ------------------------------------------------------------------------------------------------- helpers
    def _layer(self, layer=None, vector=True, polygon=False):
        lyr = layer
        if lyr is None:
            try:
                lyr = self.iface.layerTreeView().currentLayer()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.hub:_layer", _td_e)
                lyr = None
            lyr = lyr or self.iface.activeLayer()
        if vector and not isinstance(lyr, QgsVectorLayer):
            lyr = None
        if lyr is not None and polygon and ival(lyr.geometryType()) != 2:
            lyr = None
        if lyr is None and vector:
            for cand in QgsProject.instance().mapLayers().values():
                if isinstance(cand, QgsVectorLayer) and (not polygon or ival(cand.geometryType()) == 2):
                    lyr = cand
                    break
        return lyr

    def _need(self, lyr, what="lớp vector") -> bool:
        """Missing layer → "Choose layer…" / "Add layer…" buttons on the message bar; the command runs again with it."""
        if lyr is not None:
            return True
        if self.iface is None:
            return False
        rerun = None
        try:
            import inspect

            fr = inspect.currentframe().f_back
            info = inspect.getargvalues(fr)
            meth = getattr(self, fr.f_code.co_name, None)
            if callable(meth) and "layer" in info.args:
                kw = {a: info.locals[a] for a in info.args[1:] if a in info.locals}
                rerun = (lambda _m, _kw: lambda layer: _m(**{**_kw, "layer": layer}))(meth, kw)
            del fr
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.hub:_need/rerun", _td_e)
            rerun = None
        from .layer_need import need

        need(self.iface, what, rerun)
        return False

    def _vec(self, layer):
        layer = layer or (self.iface.activeLayer() if self.iface is not None else None)
        return layer if isinstance(layer, QgsVectorLayer) else None

    def _keep(self, d):
        if d is not None:
            self.dialogs.append(d)
        return d

    def _layers_sel(self, layers=None) -> list:
        if layers is None:
            try:
                layers = self.iface.layerTreeView().selectedLayers()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.hub:_layers_sel", _td_e)
                layers = []
            if not layers:
                lyr = self._layer()
                layers = [lyr] if lyr is not None else []
        return [x for x in layers if isinstance(x, QgsVectorLayer) and x.isSpatial()]

    # ------------------------------------------------------------------------------------------------- layer file
    def open_folder(self, layers=None):
        if layers is None:
            try:
                layers = self.iface.layerTreeView().selectedLayers()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.hub:open_folder", _td_e)
                layers = []
            if not layers and self.iface.activeLayer() is not None:
                layers = [self.iface.activeLayer()]
        infos = [LS.layer_source(lyr) for lyr in layers]
        folders, extra = LS.unique_folders(infos, 5)
        if not folders:
            kinds = {i.kind for i in infos}
            msg = ("Lớp tạm / lớp ảo không có thư mục trên máy: lưu lớp thành tệp trước (Xuất ▸ Lưu đối tượng thành…)."
                   if kinds & {"memory", "virtual"} else
                   "Lớp lấy từ mạng / CSDL, không có thư mục trên máy.")
            if self.iface is not None:
                self.bar.pushInfo(TITLE, msg)
            return []
        out = []
        for folder, path in folders:
            target = path if path and os.path.exists(path) else LS.nearest_existing(path or folder)
            if not target:
                continue
            prog, args = LS.open_folder_command(target, select=not os.path.isdir(target))
            self.launch(prog, args)
            self.launched.append((prog, args))
            out.append(target)
        if extra and self.iface is not None:
            self.bar.pushInfo(TITLE, f"Chỉ mở 5 thư mục đầu (còn {extra} thư mục khác).")
        return out

    def copy_path(self, layer):
        info = LS.layer_source(layer)
        QApplication.clipboard().setText(info.path or info.url or "")
        return info.path

    # ------------------------------------------------------------------------------------------------- colours
    def autostyle(self, layers=None):
        from .autostyle import apply_many

        if layers is None:
            try:
                layers = self.iface.layerTreeView().selectedLayers()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.hub:autostyle", _td_e)
                layers = []
            if not layers:
                lyr = self._layer()
                layers = [lyr] if lyr is not None else []
        res = apply_many([lyr for lyr in layers if isinstance(lyr, QgsVectorLayer)])
        if res and self.iface is not None:
            from ..core.colors import DASH_NAMES, name_of

            self.bar.pushInfo(TITLE, "Đã tô: " + "; ".join(
                f"{K.esc(lyr.name())} — {name_of(st['color'])}, {DASH_NAMES[st['dash']]}" for lyr, st in res[:6]))
        return res

    def restore_style(self, layer):
        from .autostyle import restore

        return restore(layer)

    def style_custom(self, layer=None):
        lyr = self._layer(layer)
        if not self._need(lyr):
            return None
        from . import thematic as TM

        if TM.is_thematic(lyr):
            return self.open_thematic(lyr)
        from .style_dialog import open_dialog

        return open_dialog(self.iface, lyr, self.dialogs)

    def open_thematic(self, layer=None, field_name=None):
        lyr = self._layer(layer)
        if not self._need(lyr):
            return None
        from .thematic_dialog import open_dialog

        return open_dialog(self.iface, lyr, self.dialogs, field_name)

    def thematic_auto(self, layers=None) -> list:
        from . import autostyle as AS
        from . import thematic as TM

        out, msg = [], []
        for lyr in self._layers_sel(layers):
            st = TM.apply_auto(lyr)
            if st:
                msg.append(f"“{K.esc(lyr.name())}” {K.esc(TM.describe(st))}")
            else:
                st = AS.apply(lyr)
                if st:
                    msg.append(f"“{K.esc(lyr.name())}”: không thấy trường đáng tô theo nhóm → tô viền")
            if st:
                out.append((lyr, st))
        if msg and self.iface is not None:
            self.bar.pushInfo(TITLE, "Đã tô " + "; ".join(msg[:4]) +
                              ". Đổi trường / màu: Tô màu theo trường…; Kiểu gốc trả lại kiểu cũ.")
        return out

    def thematic_field(self, layer, fname: str):
        from . import thematic as TM

        lyr = self._layer(layer)
        if not self._need(lyr):
            return None
        st, _plan = TM.apply_field(lyr, fname, min_score=0.0)
        if self.iface is not None:
            if st:
                self.bar.pushInfo(TITLE, f"Đã tô “{K.esc(lyr.name())}” {K.esc(TM.describe(st))}.")
            else:
                self.bar.pushWarning(TITLE, f"Trường “{K.esc(fname)}” không có giá trị để tô.")
        return st

    def thematic_style(self, layer, style: str):
        from ..core import thematic as TH
        from . import thematic as TM

        lyr = self._layer(layer)
        if not self._need(lyr):
            return None
        style = TH.style_key(style)
        S.set_opt("tm_style", style)
        st = TM.set_style(lyr, style) if TM.is_thematic(lyr) else TM.apply_field(lyr, None, {"style": style})[0]
        if self.iface is not None:
            if st:
                self.bar.pushInfo(TITLE, f"Đã tô “{K.esc(lyr.name())}” {K.esc(TM.describe(st))}.")
            else:
                self.bar.pushWarning(TITLE, f"“{K.esc(lyr.name())}”: không thấy trường đáng tô theo nhóm — chọn trường trong "
                                            "Tô màu theo trường….")
        return st

    def outline_only(self, layers=None) -> list:
        from .autostyle import apply_many

        return apply_many(self._layers_sel(layers))

    def smart_style(self, layers=None) -> list:
        if S.opt("as_mode") == "smart":
            return self.thematic_auto(layers)
        return self.autostyle(layers)

    def autostyle_all(self):
        from .autostyle import apply_all

        out = apply_all()
        if self.iface is not None:
            self.bar.pushSuccess(TITLE, f"Đã tô viền {len(out)} lớp đang mở, mỗi lớp một màu. Trả lại: Trả kiểu gốc mọi "
                                        "lớp.")
        return out

    def restore_all(self):
        from .autostyle import restore_all

        n = restore_all()
        if self.iface is not None:
            self.bar.pushInfo(TITLE, f"Đã trả kiểu gốc {n} lớp (nhãn giữ nguyên).")
        return n

    # ------------------------------------------------------------------------------------------------- layer info
    def open_ident(self, layer=None):
        lyr = self._layer(layer)
        if not self._need(lyr):
            return None
        from .ident_dialog import open_dialog

        return open_dialog(self.iface, lyr, self.dialogs, on_saved=lambda _l: self._ident_saved())

    def _ident_saved(self):
        if self.sel_info is not None:
            self.sel_info.refresh()

    def set_sel_info(self, on: bool):
        S.set_opt("si_on", bool(on))
        a = self.a.get("selinfo")
        if a is not None and a.isChecked() != bool(on):
            a.blockSignals(True)
            a.setChecked(bool(on))
            a.blockSignals(False)
        if self.layer_toolbar is not None:
            self.layer_toolbar.sync()
        if self.sel_info is not None:
            self.sel_info.refresh()

    def set_sel_opt(self, key: str, on: bool):
        S.set_opt(key, bool(on))
        if self.sel_info is not None:
            self.sel_info.refresh()

    def pick_sel_fields(self, layer=None):
        lyr = self._layer(layer)
        if not self._need(lyr):
            return None
        from .sel_fields_dialog import open_dialog

        return open_dialog(self.iface, lyr, self.dialogs, on_saved=lambda _l: self._ident_saved())

    def copy_sel_table(self, layer=None):
        si = self.sel_info
        n = si.copy_table(layer) if si is not None else 0
        if self.iface is not None:
            if n:
                self.bar.pushSuccess(TITLE, f"Đã chép bảng {n} đỉnh (số hiệu, X Bắc, Y Đông, cạnh) — dán vào Excel.")
            else:
                self.bar.pushWarning(TITLE, "Chọn một lô trên bản đồ trước (bật Thông tin lô đang chọn).")
        return n

    def copy_sel_summary(self, layer=None) -> int:
        si = self.sel_info
        lyr = layer or (si.layer if si is not None and si.layer is not None else self._layer())
        n = si.copy_summary(lyr) if si is not None else 0
        if self.iface is not None:
            if n:
                self.bar.pushSuccess(TITLE, f"Đã chép bảng tổng hợp {n} lô đang chọn — dán vào Excel.")
            else:
                self.bar.pushWarning(TITLE, "Chọn lô trên bản đồ trước (lớp vùng hoặc đường).")
        return n

    def set_sum_field(self, layer, fname):
        from ..core import layer_ident as LI
        from .sel_info import SUM_MEM

        lyr = self._layer(layer)
        if lyr is None:
            return None
        fp = LI.identify(lyr).fingerprint
        if fname is None:
            S.forget(SUM_MEM, fp)
        else:
            S.remember(SUM_MEM, fp, str(fname), limit=300)
        if self.sel_info is not None:
            self.sel_info.refresh()
        return fname

    def open_textconv(self, layer=None):
        from .textconv_dialog import open_dialog

        lyr = self._layer(layer)
        if not self._need(lyr):
            return None
        return open_dialog(self.iface, lyr, self.dialogs, self.pl)

    # ------------------------------------------------------------------------------------------------- labels
    def open_labels(self, layer=None):
        lyr = self._layer(layer)
        if not self._need(lyr):
            return None
        from .labels_dialog import open_dialog

        return open_dialog(self.iface, lyr, self.dialogs)

    def labels_quick(self, layer=None):
        lyr = self._layer(layer)
        if not self._need(lyr):
            return None
        from .labels_dialog import _log, feedback, quick, restore_labels, snapshot_labels

        snap = snapshot_labels(lyr)
        try:
            cfg, msg = quick(lyr)
        except Exception as e:  # noqa: BLE001
            try:
                restore_labels(lyr, snap)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.hub:labels_quick", _td_e)
            _log(f"Nhãn nhanh “{lyr.name()}” lỗi: {e}", warn=True)
            self.bar.pushWarning(TITLE, f"Chưa gắn được nhãn: {K.esc(e)}")
            return None
        try:
            feedback(self.iface, self._label_bars, [(lyr, cfg, msg, snap)], open_cb=lambda ly: self.open_labels(ly))
        except Exception as e:  # noqa: BLE001
            _log(f"Thanh báo nhãn lỗi: {e}", warn=True)
        return cfg

    def labels_template(self, layer, tid: str):
        lyr = self._layer(layer)
        if not self._need(lyr):
            return None
        from .labels_dialog import _log, feedback, restore_labels, snapshot_labels, tpl_apply

        snap = snapshot_labels(lyr)
        try:
            cfg, msg = tpl_apply(lyr, tid)
        except Exception as e:  # noqa: BLE001
            try:
                restore_labels(lyr, snap)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.hub:labels_template", _td_e)
            _log(f"Mẫu nhãn “{lyr.name()}” lỗi: {e}", warn=True)
            if self.iface is not None:
                self.bar.pushWarning(TITLE, f"Chưa gắn được nhãn theo mẫu: {K.esc(e)}")
            return None
        if cfg is None:
            if self.iface is not None:
                self.bar.pushWarning(TITLE, msg)
            return None
        try:
            feedback(self.iface, self._label_bars, [(lyr, cfg, msg, snap)], open_cb=lambda ly: self.open_labels(ly))
        except Exception as e:  # noqa: BLE001
            _log(f"Thanh báo nhãn lỗi: {e}", warn=True)
        return cfg

    def labels_save_tpl(self, layer=None, name: str | None = None):
        lyr = self._layer(layer)
        if not self._need(lyr):
            return None
        from .labels_dialog import layer_cfg, tpl_default_name, tpl_save_cfg

        cfg = layer_cfg(lyr) if lyr.labelsEnabled() else None
        if cfg is None:
            if self.iface is not None:
                self.bar.pushInfo(TITLE, f"Lớp “{K.esc(lyr.name())}” chưa có nhãn do plugin gắn. Gắn bằng Nhãn nhanh / Nhãn "
                                         "thông minh… (chỉnh trường, cỡ, màu chữ) rồi lưu thành mẫu.")
            return None
        if name is None:
            from ..i18n.qtx import QInputDialog

            name, ok = QInputDialog.getText(self.iface.mainWindow() if self.iface is not None else None,
                                            "Lưu mẫu nhãn — Forest and Parcel Toolkit", "Tên mẫu nhãn (trùng tên thì thay mẫu cũ):",
                                            text=str(cfg.get("tpl") or tpl_default_name(cfg)))
            if not ok or not str(name).strip():
                return None
        tpl = tpl_save_cfg(cfg, str(name))
        if self.iface is not None:
            self.bar.pushSuccess(TITLE, f"Đã lưu mẫu nhãn “{K.esc(tpl['name'])}”. Lần sau: nút Nhãn ▸ Mẫu nhãn của bạn.")
        return tpl

    def labels_manage_tpl(self):
        from .labels_dialog import open_manager

        return open_manager(self.iface, self.dialogs)

    # ------------------------------------------------------------------------------------------------- check, stats
    def ensure_qa_dock(self):
        if self.qa_dock is None:
            from .qa_dock import QADock

            self.qa_dock = QADock(self.iface, self)
            try:
                self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.qa_dock)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.hub:ensure_qa_dock", _td_e)
        return self.qa_dock

    def open_qa(self, layer=None, run: bool = True):
        lyr = self._layer(layer)
        d = self.ensure_qa_dock()
        d.set_layer(lyr)
        d.show()
        d.raise_()
        if run and lyr is not None:
            d.run()
        return d

    def snapshot(self, layer, label: str, kind: str = "tay", quiet: bool = False):
        """The full build saves a dated copy of the layer before a fix; this build relies on Undo (one command)."""
        return None

    def export_stats(self, layer=None, path: str | None = None):
        lyr = self._layer(layer, polygon=True)
        if not self._need(lyr, "lớp lô (vùng)"):
            return None
        from .stats_export import export_stats

        try:
            p = export_stats(self.iface, lyr, path, self.version)
        except Exception as e:  # noqa: BLE001
            if self.iface is not None:
                QMessageBox.warning(self.iface.mainWindow(), TITLE, K.tip(f"Không lập được thống kê: {e}"))
            return None
        if p and self.iface is not None:
            self.bar.pushSuccess(TITLE, f"Đã xuất thống kê chi tiết: {K.esc(p)}")
        return p

    # ------------------------------------------------------------------------------------------------- coordinates
    def open_coord(self, capture: bool = False):
        from .coord_tools import CoordDock

        if self.coord_dock is None:
            self.coord_dock = CoordDock(self.iface, self)
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.coord_dock)
        self.coord_dock.show()
        self.coord_dock.raise_()
        if capture:
            self.coord_dock.b_capture.setChecked(True)
        return self.coord_dock

    def _jump_bar(self):
        """Ô Tới tọa độ trên thanh nhanh (hiện thanh nếu đang ẩn, đặt con trỏ vào ô); None nếu không có khung bản đồ."""
        qb = self.quickbar if self.quickbar is not None else self.set_quickbar(True)
        if qb is None:
            return None
        qb.focus_goto()
        return qb

    def open_jump(self):
        """Nhảy tới tọa độ = ô Tới tọa độ trên thanh nhanh; không có khung bản đồ (kiểm thử) thì mở hộp cũ."""
        r = self._jump_bar()
        if r is not None:
            return r
        from .coord_tools import open_jump

        return open_jump(self.iface, self.coord_dock, self.dialogs)

    def open_coord_table(self):
        from .coord_tools import open_table

        return open_table(self.iface, self.dialogs)

    def open_coord_ocr(self):
        from .coord_tools import open_ocr

        return open_ocr(self.iface, self.dialogs)

    def open_coordupd(self, layer=None, *_a):
        from .coordupd_dialog import mo_cap_nhat_toa_do

        return mo_cap_nhat_toa_do(self.iface, layer)

    def open_cogo(self):
        from . import dlg490 as D
        from .cogo_dialog import open_dialog

        return open_dialog(self.iface, D.active_vector(self.iface))

    def _crs_settings(self):
        if self.pl is not None and hasattr(self.pl, "open_settings"):
            self.pl.open_settings("field")

    def toggle_crs_auto(self):
        a = self.a.get("crsauto470")
        on = a.isChecked() if a is not None else not bool(S.opt("crs_auto"))
        S.set_opt("crs_auto", bool(on))
        if self.iface is not None:
            self.bar.pushInfo(TITLE, "Tự nhận hệ tọa độ VN-2000 khi mở lớp: " + (
                "BẬT — lớp vừa mở khai VN-2000 bằng hệ tùy biến sẽ dùng hệ có sẵn của QGIS." if on else "TẮT."))

    def crs_fix_all(self):
        if self.crs_auto is None:
            self.start_470()
        return self.crs_auto.run_all() if self.crs_auto is not None else []

    def crs_fix_layer(self, layer):
        if self.crs_auto is None:
            self.start_470()
        return self.crs_auto.fix_layer(layer) if self.crs_auto is not None else None

    def crs_restore_layer(self, layer):
        from .crs_auto import restore

        n = restore([layer.id()], self.iface) if layer is not None else 0
        if self.iface is not None and n:
            self.bar.pushInfo(TITLE, f"“{K.esc(layer.name())}”: đã trả hệ tọa độ gốc của tệp (không tự đổi lại nữa).")
        return n

    def start_470(self):
        try:
            from .crs_auto import CrsAuto

            if self.crs_auto is None:
                self.crs_auto = CrsAuto(self.iface, open_settings=self._crs_settings)
            self.crs_auto.start()
        except Exception as e:  # noqa: BLE001
            _log_note("ui.hub:start_470", e)

    # ------------------------------------------------------------------------------------------------- field photos
    def open_photos_import(self):
        from .photos_ui import open_import

        return open_import(self.iface, self.dialogs)

    def open_photo_dock(self):
        from .photos_ui import PhotoDock

        if self.photo_dock is None:
            self.photo_dock = PhotoDock(self.iface)
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.photo_dock)
        self.photo_dock.show()
        self.photo_dock.raise_()
        try:
            self.photo_dock.refresh_layers()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.hub:open_photo_dock", _td_e)
        return self.photo_dock

    def _photo_layer(self, layer=None):
        from .photos_ui import is_photo_layer

        lyr = layer or self.iface.activeLayer()
        if lyr is not None and is_photo_layer(lyr):
            return lyr
        return next((x for x in QgsProject.instance().mapLayers().values() if is_photo_layer(x)), None)

    def photos_export(self, kind: str, layer=None, target: str | None = None):
        from .photos_ui import export_album, export_kmz

        lyr = self._photo_layer(layer)
        if not self._need(lyr, "lớp ảnh thực địa (Nhập ảnh thực địa trước)"):
            return None
        return export_kmz(self.iface, lyr, target) if kind == "kmz" else export_album(self.iface, lyr, target)

    def photos_relink(self, layer=None, folder: str | None = None):
        from .photos_ui import relink_layer

        lyr = self._photo_layer(layer)
        if not self._need(lyr, "lớp ảnh thực địa"):
            return None
        if folder is None:
            folder = QFileDialog.getExistingDirectory(self.iface.mainWindow(), "Thư mục ảnh mới — Forest and Parcel Toolkit")
            if not folder:
                return None
        n = relink_layer(lyr, folder)
        self.bar.pushSuccess(TITLE, f"Đã sửa đường dẫn {n} ảnh (một lệnh hoàn tác).")
        return n

    # ------------------------------------------------------------------------------------------------- snapping
    def ensure_snap(self):
        if self.snap is None:
            from .snap_ui import SnapManager

            self.snap = SnapManager(self.iface, self)
        return self.snap

    def snap_diagnose(self, layer=None):
        return self.ensure_snap().open_diagnose(layer)

    def snap_only(self, layer):
        return self.ensure_snap().only_this(layer)

    # ------------------------------------------------------------------------------------------------- fields, numbers
    def open_fields(self, layer=None):
        from .field_manager import open_for

        return self._keep(open_for(self.iface, self._vec(layer)))

    def open_lotnum(self, layer=None, *_a):
        from .lotnum_dialog import open_for

        return self._keep(open_for(self.iface, self._vec(layer)))

    def open_cnbd(self, layer=None, *_a):
        from .cnbd_stt_dialog import mo_cap_nhat_cnbd

        return mo_cap_nhat_cnbd(self.iface, layer)

    def open_stt(self, layer=None, *_a):
        from .cnbd_stt_dialog import mo_danh_stt_moi

        return mo_danh_stt_moi(self.iface, layer)

    def open_seq(self, layer=None, *_a):
        from .seqnum_dialog import mo_danh_so_thu_tu

        return mo_danh_so_thu_tu(self.iface, layer)

    def set_form_assist(self, on: bool, quiet: bool = False):
        S.set_opt("fa_on", bool(on))
        a = self.a.get("form_assist")
        if a is not None and a.isChecked() != bool(on):
            a.blockSignals(True)
            a.setChecked(bool(on))
            a.blockSignals(False)
        if self.form_assist is not None:
            self.form_assist.refresh_options()
        if self.iface is not None and not quiet:
            self.bar.pushInfo(TITLE, "Gợi ý điền thuộc tính: " + ("bật" if on else "tắt"))

    def open_pack(self, layer=None, *_a):
        from .pack_dialog import open_for

        return self._keep(open_for(self.iface, self._vec(layer)))

    def open_save_fix(self, layer=None):
        if self.edit_guard is None:
            from .edit_guard_ui import EditGuard

            self.edit_guard = EditGuard(self.iface)
            self.edit_guard.start()
        return self.edit_guard.open_for(layer)

    # ------------------------------------------------------------------------------------------------- pick, pointer
    def _start_pointer(self):
        if self.pointer is not None and self.pointer.running:
            return self.pointer
        try:
            from .layer_pick import LayerPointer

            self.pointer = LayerPointer(self.iface, self)
            if not self.pointer.start():
                self.pointer = None
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.hub:_start_pointer", _td_e)
            self.pointer = None
        if self.pick_tool is not None:
            self.pick_tool.pointer = self.pointer
        return self.pointer

    def toggle_pick(self, on: bool):
        c = self.iface.mapCanvas()
        a = self.a.get("lp_pick")
        if on:
            if self.pick_tool is None:
                from .layer_pick import PickTool

                self.pick_tool = PickTool(c, self.iface, self.pointer)
                if a is not None:
                    self.pick_tool.setAction(a)
            self.pick_tool.pointer = self.pointer
            c.setMapTool(self.pick_tool)
            return self.pick_tool
        if self.pick_tool is not None and c.mapTool() is self.pick_tool:
            c.unsetMapTool(self.pick_tool)
            pan = getattr(self.iface, "actionPan", None)
            if pan is not None:
                try:
                    pan().trigger()
                except Exception as _td_e:  # noqa: BLE001
                    _log_note("ui.hub:toggle_pick/pan", _td_e)
        return None

    def set_lp_status(self, on: bool):
        S.set_opt("lp_on", bool(on))
        if on:
            self._start_pointer()
        elif self.pointer is not None:
            self.pointer.stop()
            self.pointer = None
            if self.pick_tool is not None:
                self.pick_tool.pointer = None
        self.sync_402()
        if self.iface is not None:
            self.bar.pushInfo(TITLE, "Ô lớp dưới con trỏ / lớp đang chọn ở thanh trạng thái: "
                              + ("bật" if on else "tắt (bật lại: menu Lớp bản đồ)"))

    def set_lp_opt(self, key: str, on: bool):
        S.set_opt(key, bool(on))
        self.sync_402()

    def sync_402(self):
        for key, opt in (("lp_status", "lp_on"), ("lp_reveal", "lp_reveal")):
            a = self.a.get(key)
            if a is not None and a.isChecked() != bool(S.opt(opt)):
                a.blockSignals(True)
                a.setChecked(bool(S.opt(opt)))
                a.blockSignals(False)
        if S.opt("lp_on") and self.pointer is None:
            self._start_pointer()
        elif not S.opt("lp_on") and self.pointer is not None:
            self.pointer.stop()
            self.pointer = None

    # ------------------------------------------------------------------------------------------------- highlight
    def toggle_lh(self):
        a = self.a.get("lh460")
        on = a.isChecked() if a is not None else not bool(S.opt("lh_on"))
        if self.lh is None:
            S.set_opt("lh_on", bool(on))
            self.start_460()
        else:
            self.lh.toggle(on)

    def lh_settings(self):
        if self.pl is not None and hasattr(self.pl, "open_settings"):
            self.pl.open_settings("highlight")

    def open_settings_117(self):
        """Settings ▸ Selected lots · Layers panel (button “Selected lots ▾ ▸ Settings…”)."""
        if self.pl is not None and hasattr(self.pl, "open_settings"):
            return self.pl.open_settings("selinfo")
        return None

    def start_460(self):
        try:
            from .layer_highlight import LayerHighlightManager

            if self.lh is None:
                self.lh = LayerHighlightManager(self.iface, open_settings=lambda tab: self.lh_settings())
                self.lh.action = self.a.get("lh460")
            self.lh.install()
        except Exception as e:  # noqa: BLE001
            _log_note("ui.hub:start_460", e)

    # ------------------------------------------------------------------------------------------------- find, brush
    def open_find(self):
        from .find_all_dock import open_dock

        return open_dock(self.iface)

    def open_findrep(self):
        from . import dlg490 as D
        from .find_replace_dialog import open_dialog

        return open_dialog(self.iface, D.active_vector(self.iface))

    def open_brush(self):
        from . import dlg490 as D
        from .attr_brush_dock import open_dock

        return open_dock(self.iface, D.active_vector(self.iface))

    # ------------------------------------------------------------------------------------------------- settings
    def after_settings(self):
        """Settings changed: rebuild layers-panel buttons, refresh selected-lot info, sync check marks."""
        try:
            self.refresh_quickbar()
            self.set_info_on_select(bool(S.opt("info_on_select")))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.hub:after_settings/quickbar", _td_e)
        if self.layer_toolbar is not None:
            self.layer_toolbar.rebuild()
        elif S.opt("lt_on"):
            try:
                from .layer_toolbar import LayerToolbar

                self.layer_toolbar = LayerToolbar(self.iface, self)
                self.layer_toolbar.start()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.hub:after_settings", _td_e)
                self.layer_toolbar = None
        for key, opt in (("selinfo", "si_on"), ("form_assist", "fa_on"), ("crsauto470", "crs_auto"), ("lh460", "lh_on")):
            a = self.a.get(key)
            if a is not None:
                a.blockSignals(True)
                a.setChecked(bool(S.opt(opt)))
                a.blockSignals(False)
        if self.sel_info is not None:
            self.sel_info.refresh()
        try:
            self.sync_402()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.hub:after_settings/402", _td_e)
        if self.lh is not None:
            try:
                self.lh.refresh()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.hub:after_settings/lh", _td_e)
        elif S.opt("lh_on"):
            self.start_460()
        if self.form_assist is not None:
            try:
                self.form_assist.refresh_options()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.hub:after_settings/fa", _td_e)
        if self.autostyler is not None and hasattr(self.autostyler, "refresh_options"):
            try:
                self.autostyler.refresh_options()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.hub:after_settings/as", _td_e)


def busy(fn):
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        return fn()
    finally:
        QApplication.restoreOverrideCursor()
