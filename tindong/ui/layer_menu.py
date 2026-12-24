"""Right-click a layer ▸ “Forest and Parcel Toolkit ▸”: one entry that gathers every command of the plugin for that layer.

Items are rebuilt each time the menu opens, by layer type: open the folder / copy the file path; colours, labels, layer
identification, text encoding, snapping; fields and lot numbering; coordinates; save fix, pack; selected lots; layer
check and statistics; VN-2000 coordinate system; “TCVN3 → Unicode”.
"""
from __future__ import annotations

import os

from qgis.core import QgsRasterLayer, QgsVectorLayer
from qgis.PyQt.QtCore import QObject
from qgis.PyQt.QtGui import QIcon

from ..core import safe as K
from ..core.log import note as _log_note
from ..i18n.qtx import QMenu as _td_QMenu

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICON = os.path.join(HERE, "icon.png")
TITLE = "Forest and Parcel Toolkit"


def _layer_types():
    try:
        from qgis.core import Qgis

        LT = Qgis.LayerType
        out = [LT.Vector, LT.Raster, LT.VectorTile]
        for n in ("Mesh", "PointCloud"):
            if hasattr(LT, n):
                out.append(getattr(LT, n))
        return out
    except AttributeError:
        from qgis.core import QgsMapLayerType as T

        return [getattr(T, n) for n in ("VectorLayer", "RasterLayer", "VectorTileLayer", "MeshLayer", "PointCloudLayer")
                if hasattr(T, n)]


class LayerMenu(QObject):
    def __init__(self, iface, hub):
        super().__init__()
        self.iface = iface
        self.hub = hub
        mw = iface.mainWindow() if hasattr(iface, "mainWindow") else None
        self.menu = _td_QMenu(TITLE, mw)
        self.menu.setIcon(QIcon(ICON))
        self.menu.setToolTipsVisible(True)
        self.menu.aboutToShow.connect(self._fill)
        self.action = self.menu.menuAction()
        self.adopted: list = []       # [(khóa, QAction)] mục cũ chuyển vào menu con
        self.registered = False

    # ---- vòng đời
    def start(self):
        for lt in _layer_types():
            try:
                self.iface.addCustomActionForLayerType(self.action, "", lt, True)
                self.registered = True
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.layer_menu:LayerMenu.start", _td_e)

    def stop(self):
        if self.registered:
            try:
                self.iface.removeCustomActionForLayerType(self.action)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.layer_menu:LayerMenu.stop", _td_e)
            self.registered = False

    def adopt(self, key: str, getter) -> None:
        """Đưa một mục chuột phải cũ vào menu con. getter() trả QAction hiện hành (hoặc None) — hỏi lại mỗi lần mở
        vì mục có thể được tạo lại (vd tắt / bật TCVN3 trong Cài đặt)."""
        self.adopted.append((key, getter))

    # ---- mục
    def _layer(self):
        try:
            lyr = self.iface.layerTreeView().currentLayer()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_menu:LayerMenu._layer", _td_e)
            lyr = None
        return lyr or self.iface.activeLayer()

    def _selected_layers(self):
        try:
            ls = self.iface.layerTreeView().selectedLayers()
            if ls:
                return ls
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_menu:LayerMenu._selected_layers", _td_e)
        lyr = self._layer()
        return [lyr] if lyr is not None else []

    def items(self, layer) -> list:
        """[(khóa, chữ, hàm, gợi ý)] cho lớp; ('-', …) = gạch ngăn."""
        from ..core import layer_src as LS

        h = self.hub
        if layer is None:
            return []
        out = []
        info = LS.layer_source(layer)
        if info.kind in ("file", "folder"):
            out.append(("folder", "Mở thư mục chứa lớp", lambda: h.open_folder(self._selected_layers()),
                        LS.summary(info)))
            out.append(("copy_path", "Sao chép đường dẫn tệp", lambda: h.copy_path(layer), info.path))
        is_vec = isinstance(layer, QgsVectorLayer) and layer.isSpatial()
        if is_vec:
            out += [("-",), ("autostyle", "Tô màu viền tự động", lambda: h.autostyle(self._selected_layers()),
                             "Viền màu dễ phân biệt, nền trong suốt; kiểu cũ cất trong Styles"),
                    ("thematic", "Tô màu theo trường…", lambda: h.open_thematic(layer),
                     "Theo trạng thái, loài cây, năm trồng, cấp tuổi… — tự chọn trường, chia nhóm, chọn màu"),
                    ("style_custom", "Tùy chỉnh viền (màu, độ dày, nét)…", lambda: h.style_custom(layer),
                     "Áp ngay; Màu khác; Kiểu gốc; nhớ cho tệp"),
                    ("labels_quick", "Nhãn nhanh", lambda: h.labels_quick(layer),
                     "Gắn ngay nhãn gợi ý tốt nhất theo dữ liệu của lớp (không mở hộp)"),
                    ("labels", "Nhãn thông minh…", lambda: h.open_labels(layer),
                     "Chọn trường cho từng dòng (kèm % lô có dữ liệu), tỷ lệ hiện theo cỡ lô, số kiểu Việt Nam"),
                    ("ident", "Nhận diện lớp (loại bản đồ, trường)…", lambda: h.open_ident(layer),
                     "Plugin nhận lớp là gì, trường nào là gì; sửa và nhớ theo cấu trúc"),
                    ("textconv", "Chuyển mã chữ && Lưu thành…", lambda: h.open_textconv(layer),
                     "TCVN3, VNI, VIQR… ↔ Unicode, không dấu; tại chỗ (một lệnh hoàn tác) hoặc ra tệp mới 8 định dạng"),
                    ("snap_only", "Chỉ bắt điểm vào lớp này", lambda: h.snap_only(layer),
                     "Bắt đỉnh + cạnh chỉ của lớp này (tắt bắt điểm các lớp khác)"),
                    ("-",),
                    ("fields", "Quản lý trường…", lambda: h.open_fields(layer),
                     "Đổi tên, kiểu, bí danh, kiểu nhập; thêm – nhân đôi – xóa; một lệnh hoàn tác"),
                    ("lotnum", "Đánh số lô…", lambda: h.open_lotnum(layer),
                     "Giữ mã đã có, lô chưa có số lấy số tiếp theo trong khoảnh; lô tách thêm A, B, C…"),
                    ("cnbd460", "Cập nhật CNBD (thêm a/b/c mã trùng)…", lambda: h.open_cnbd(layer),
                     "Mã một lần chép sang trường đích, mã trùng thêm a, b, c…; xem trước rồi ghi"),
                    ("stt460", "Đánh STT_moi theo STT và CNBD…", lambda: h.open_stt(layer),
                     "Xếp tự nhiên STT rồi CNBD, đánh số từ số bắt đầu theo bước nhảy"),
                    ("seq470", "Đánh số thứ tự lô (nhiều tiêu chí)…", lambda: h.open_seq(layer),
                     "Xếp như Sort của Excel (trường, vị trí, diện tích), theo nhóm, chỉ lô chưa có số"),
                    ("coordupd470", "Cập nhật tọa độ vào lớp (VN-2000 + WGS 84)…", lambda: h.open_coordupd(layer),
                     "X, Y VN-2000 và kinh độ, vĩ độ của tâm từng lô vào bảng thuộc tính, cùng một lần"),
                    ("save_fix", "Sửa lỗi lưu lớp (feature … not found)…", lambda: h.open_save_fix(layer),
                     "Lưu lỗi vì thay đổi trỏ tới lô không còn trong tệp: sao lưu lô mới, bỏ phần hỏng, lưu lại; báo "
                     "lớp cùng tệp đang nạp hai lần"),
                    ("pack", "Dọn lớp (như Pack Table)…", lambda: h.open_pack(layer),
                     "Xóa hàng trống / hàng không hình / chấm vụn sau khi cắt (sao lưu trước), sửa fid trùng, đánh "
                     "số thứ tự, ghi lại tệp cho fid liền 1..N")]
            try:
                from .photos_ui import is_photo_layer

                if is_photo_layer(layer):
                    out += [("-",), ("photos_dock", "Khung ảnh thực địa", lambda: h.open_photo_dock(), ""),
                            ("photos_kmz", "Xuất KMZ…", lambda: h.photos_export("kmz", layer), ""),
                            ("photos_album", "Xuất album ảnh…", lambda: h.photos_export("album", layer), ""),
                            ("photos_relink", "Sửa đường dẫn ảnh…", lambda: h.photos_relink(layer), "")]
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.layer_menu:LayerMenu.items", _td_e)
            from .autostyle import PREV_STYLE

            if PREV_STYLE in layer.styleManager().styles():
                out.append(("restore_style", "Quay lại kiểu trước khi tô", lambda: h.restore_style(layer),
                            "Trả ký hiệu cũ (nhãn giữ nguyên)"))
            from ..core.fingerprint import layer_geom_kind

            if layer.selectedFeatureCount() and layer_geom_kind(layer) in ("polygon", "line"):
                out.append(("sel_copy", "Sao chép bảng tọa độ đỉnh lô đang chọn", lambda: h.copy_sel_table(layer),
                            "Số hiệu đỉnh (như trích lục), X Bắc, Y Đông, cạnh — dán vào Excel"))
                if layer.selectedFeatureCount() >= 2:
                    out.append(("sel_sum", "Sao chép bảng tổng hợp lô đang chọn",
                                lambda: h.copy_sel_summary(layer),
                                "Số lô, tổng diện tích (tính và hồ sơ), các nhóm — dán vào Excel"))
            out += [("-",), ("qa", "Kiểm tra toàn diện lớp…", lambda: h.open_qa(layer),
                             "49 phép: tệp, hệ tọa độ, hình học, topology, thuộc tính, hàng trống, hành chính, dữ liệu "
                             "cá nhân, EUDR"),
                    ("-",), ("stats", "Thống kê chi tiết → Excel…", lambda: h.export_stats(layer),
                             "Theo xã – thôn, năm trồng – loài, cấp diện tích, chủ rừng…")]
        # hệ tọa độ VN-2000 — dùng hệ có sẵn của QGIS / trả hệ gốc của tệp (lớp vector và ảnh)
        try:
            from .crs_auto import candidate, has_original

            if isinstance(layer, (QgsVectorLayer, QgsRasterLayer)):
                fx = candidate(layer, auto=False, ignore_keep=True)
                if fx is not None:
                    out += [("-",), ("crsfix470", f"Dùng hệ VN-2000 có sẵn của QGIS ({fx.crs.authid()})",
                                     lambda: h.crs_fix_layer(layer), f"Tệp {fx.note}; chỉ đổi trong QGIS")]
                if has_original(layer):
                    out.append(("crsback470", "Trả hệ tọa độ gốc của tệp", lambda: h.crs_restore_layer(layer),
                                "Bỏ hệ VN-2000 plugin đã tự gán khi mở lớp"))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_menu:LayerMenu.items/crs", _td_e)
        extra = []
        for key, getter in self.adopted:
            if key == "tcvn3" and not is_vec:
                continue
            try:
                a = getter()
            except RuntimeError:
                a = None
            if a is not None:
                extra.append((key, a))
        if extra:
            out.append(("-",))
            out += extra
        return out

    def _add(self, menu, it):
        if it[0] == "-":
            menu.addSeparator()
            return None
        if len(it) == 2:  # QAction có sẵn
            menu.addAction(it[1])
            return it[1]
        key, text, slot, tip = it
        a = menu.addAction(text)
        a.setData(key)
        a.triggered.connect(lambda _c=False, f=slot: f())
        if tip:
            a.setToolTip(K.tip(tip))        # may be a file path or a data source
            a.setStatusTip(tip)
        return a

    def _fill(self):
        m = self.menu
        m.clear()
        lyr = self._layer()
        its = self.items(lyr)
        last_sep = True
        for it in its:
            if it[0] == "-":
                if not last_sep:
                    m.addSeparator()
                last_sep = True
                continue
            self._add(m, it)
            last_sep = False

def is_vector_tile(layer) -> bool:
    return layer is not None and layer.__class__.__name__ == "QgsVectorTileLayer"


def is_raster(layer) -> bool:
    return isinstance(layer, QgsRasterLayer)
