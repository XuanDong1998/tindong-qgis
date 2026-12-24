"""Dịch vụ ranh xã / tỉnh nội bộ dùng chung cho cả plugin.

- Lập chỉ mục ở luồng nền và CHỈ KHI CẦN (lần đầu, hoặc tệp ranh đổi); mở QGIS không chậm đi.
- Nạp sẵn tên ở luồng nền ngay sau đó, nên lần gõ tìm đầu tiên cũng tức thì.
- Tìm, lấy hình, đặt tên nơi chốn cho vùng tìm, hiện ranh lên bản đồ (lớp tỉnh rút gọn + lớp xã chỉ hiện khi phóng
  gần, nhãn tên khi phóng gần hơn nữa).
- Ổ chứa thư mục ranh chưa cắm: vẫn dùng bộ đệm đã có.
"""
from __future__ import annotations

import os

from osgeo import ogr
from qgis.core import (
    Qgis,
    QgsApplication,
    QgsFillSymbol,
    QgsMessageLog,
    QgsPalLayerSettings,
    QgsProject,
    QgsSingleSymbolRenderer,
    QgsTask,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)
from qgis.PyQt.QtCore import QObject, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor

from .. import settings
from ..core import admin_index as AI
from ..core.log import note as _log_note
from ..core.safe import esc
from ..i18n.qtx import QgsTask as _td_QgsTask
from ..i18n.qtx import tbar as _tdbar

TITLE = "Forest and Parcel Toolkit"
ROLE = "tindong/role"
GROUP_NAME = "Ranh hành chính (nội bộ)"
XA_MAX_SCALE = 600000  # lớp xã chỉ vẽ khi phóng gần hơn 1:600.000 (cả nước 3.321 xã nặng)
LABEL_SCALE = 250000

_INSTANCE = None


def instance():
    """Dịch vụ đang chạy (do plugin tạo), hoặc None."""
    return _INSTANCE


def log(msg: str, level=Qgis.MessageLevel.Info) -> None:
    QgsMessageLog.logMessage(msg, TITLE, level)


class AdminTask(_td_QgsTask):
    """Ở luồng nền: 'ensure' = giải nén ranh của gói dữ liệu riêng nếu máy chưa có / plugin có bản mới; 'bundle' = dùng
    lại ranh có sẵn; 'import' = nạp ranh từ một thư mục. Xong thì nạp sẵn tên để lần tìm đầu cũng tức thì."""

    def __init__(self, mode: str, cache_dir: str, data_dir: str, folder: str = ""):
        super().__init__("Forest and Parcel Toolkit · ranh xã / tỉnh", QgsTask.Flag.CanCancel)
        self.mode, self.cache_dir, self.data_dir, self.folder = mode, cache_dir, data_dir, folder
        self.built = None  # BuildResult khi nạp từ thư mục
        self.installed = None  # con trỏ khi giải nén gói ranh
        self.units = None
        self.path = None
        self.reason = ""
        self.error = None

    def run(self) -> bool:
        try:
            if self.mode == "import":
                self.built = AI.build(self.folder, self.cache_dir, progress=lambda p, _m: self.setProgress(p),
                                      cancel=self.isCanceled, origin=AI.ORIGIN_FOLDER)
            elif self.mode == "bundle":
                self.installed = AI.install_bundle(self.data_dir, self.cache_dir, cancel=self.isCanceled)
            else:
                act, self.reason = AI.plan(self.cache_dir, self.data_dir)
                if act == "install":
                    self.installed = AI.install_bundle(self.data_dir, self.cache_dir, cancel=self.isCanceled)
            info = AI.read_pointer(self.cache_dir)
            if info:
                self.path = os.path.join(self.cache_dir, info["file"])
                self.units = AI.read_units_file(self.path)
            return True
        except AI.Cancelled:
            return False
        except Exception as e:  # noqa: BLE001
            self.error = str(e) or e.__class__.__name__
            return False


class AdminService(QObject):
    changed = pyqtSignal()  # ranh sẵn sàng / vừa đổi
    busy = pyqtSignal(bool)

    def __init__(self, iface=None, parent=None):
        super().__init__(parent)
        global _INSTANCE
        self.iface = iface
        self.cache_dir = settings.admin_cache_dir()
        self.data_dir = settings.asset_dir("")
        self.index = AI.AdminIndex(self.cache_dir)
        self.task = None
        self._closed = False
        self._notify_next = False
        # Mở project có lớp ranh lưu ở máy khác (đường dẫn hồ sơ QGIS khác): trỏ lại ranh của máy này.
        # Không dùng QgsPathResolver.setPathPreprocessor: làm QGIS 3.34 (bản thử) đổ vỡ ngay khi đăng ký.
        QgsProject.instance().layersAdded.connect(self._layers_added)
        _INSTANCE = self

    # ---- vòng đời
    def start(self, delay_ms: int = 5000) -> None:
        """Chuẩn bị ranh sau khi QGIS mở xong (máy mới: giải nén ranh có sẵn ~1–2 giây ở luồng nền)."""
        QTimer.singleShot(max(0, int(delay_ms)), lambda: None if self._closed else self.refresh())

    def shutdown(self) -> None:
        global _INSTANCE
        self._closed = True
        t, self.task = self.task, None
        if t is not None:
            try:
                t.cancel()
            except RuntimeError:
                pass
        self.index.close()
        try:
            QgsProject.instance().layersAdded.disconnect(self._layers_added)
        except (TypeError, RuntimeError):
            pass
        if _INSTANCE is self:
            _INSTANCE = None

    def _layers_added(self, layers) -> None:
        if any(str(lyr.customProperty(ROLE) or "").startswith("admin_") for lyr in layers):
            self._retarget_layers()

    # ---- trạng thái
    def ready(self) -> bool:
        return self.index.ready()

    def building(self) -> bool:
        return self.task is not None

    def origin(self) -> str:
        return self.index.origin()

    def bundle(self) -> dict | None:
        return AI.bundle_info(self.data_dir)

    def status(self) -> str:
        if self.building():
            return "Đang chuẩn bị ranh xã / tỉnh…"
        if not self.ready():
            if self.bundle() is None:
                return ("Chưa có ranh xã / tỉnh: nạp gói dữ liệu riêng (Công cụ ▸ Nạp gói dữ liệu riêng…) hoặc nạp ranh từ "
                        "thư mục của bạn.")
            return "Chưa có ranh trên máy này (đang chờ giải nén ranh có sẵn)."
        counts = self.index.describe().split(" · lập")[0]
        if self.origin() == AI.ORIGIN_PLUGIN:
            src = (self.index.info or {}).get("sources", {})
            day = max((str(v.get("ngay_sua", "")) for v in src.values()), default="")
            when = f" · dữ liệu {day[8:10]}/{day[5:7]}/{day[:4]}" if len(day) == 10 else ""
            return f"Gói dữ liệu riêng: {counts}{when}"
        folder = (self.index.info or {}).get("folder", "")
        return f"Nạp từ thư mục {folder}: {counts} · {(self.index.info or {}).get('built_at', '')}"

    def sources_note(self) -> str:
        src = (self.index.info or {}).get("sources", {})
        names = [f"{AI.LEVEL_WORD.get(int(k), k)}: {os.path.basename(v.get('path', ''))}" for k, v in sorted(src.items())]
        return " · ".join(names)

    # ---- chuẩn bị / đổi nguồn ranh
    def refresh(self, notify: bool = False) -> bool:
        """Kiểm tra và (nếu cần) giải nén ranh của gói dữ liệu riêng, ở nền."""
        return self._run("ensure", notify=notify)

    def import_folder(self, folder: str) -> bool:
        """Nạp ranh từ một thư mục (khi ranh thay đổi). Kết quả lưu trong hồ sơ QGIS, không phụ thuộc thư mục nữa."""
        settings.set_admin_dir(folder)
        return self._run("import", folder=folder, notify=True)

    def use_bundled(self) -> bool:
        """Quay về ranh của gói dữ liệu riêng."""
        return self._run("bundle", notify=True)

    def _run(self, mode: str, folder: str = "", notify: bool = False) -> bool:
        if self._closed or self.task is not None:
            return False
        self.data_dir = settings.asset_dir("")       # ranh nằm trong gói dữ liệu riêng đã nạp
        t = AdminTask(mode, self.cache_dir, self.data_dir, folder)
        self._notify_next = notify
        t.taskCompleted.connect(lambda t=t: self._done(t))
        t.taskTerminated.connect(lambda t=t: self._done(t))
        self.task = t
        self.busy.emit(True)
        QgsApplication.taskManager().addTask(t)
        return True

    def _done(self, t: AdminTask) -> None:
        if self._closed or t is not self.task:
            return
        self.task = None
        notify, self._notify_next = self._notify_next, False
        old = self.index.path
        if t.built is not None or t.installed is not None or t.path != old:
            self.index.reload()
            self._retarget_layers()
            if self.index.path:  # tệp ranh cũ không còn lớp nào mở: xóa
                AI.cleanup(self.cache_dir, keep=os.path.basename(self.index.path))
        else:
            self._retarget_layers()
        if t.units is not None and t.path and self.index.path == t.path:
            self.index.adopt(t.units)
        self.busy.emit(False)
        counts = self.index.describe().split(" · lập")[0] if self.ready() else ""
        if t.error:
            log(f"Ranh xã / tỉnh: {t.error}", Qgis.MessageLevel.Warning)
            if notify or not self.index.ready():
                self._bar(f"Chưa chuẩn bị được ranh xã / tỉnh: {t.error}", warn=True)
        elif t.built is not None:
            self._bar(f"Đã nạp ranh từ thư mục: {counts} ({t.built.seconds:.0f} giây). Plugin giữ bản này trong hồ sơ "
                      "QGIS; thư mục gốc không cần nữa.")
        elif t.installed is not None:
            self._bar(f"Ranh xã / tỉnh đã sẵn sàng: {counts}. Tìm xã ngay trong khung Ảnh vệ tinh.")
        elif notify:
            self._bar(f"Ranh xã / tỉnh: {t.reason or 'đã sẵn sàng'}.")
        self.changed.emit()

    def _bar(self, text: str, warn: bool = False) -> None:
        if self.iface is None:
            return
        try:
            bar = _tdbar(self.iface.messageBar())
            (bar.pushWarning if warn else bar.pushInfo)(TITLE, esc(text))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.admin_service:AdminService._bar", _td_e)

    # ---- tìm, hình, tên nơi chốn
    def search(self, query: str, limit: int = 30, level: int | None = None) -> list:
        if not self.ready():
            return []
        return self.index.search(query, limit=limit, level=level, recent=settings.admin_recent())

    def recent_units(self, n: int = 8) -> list:
        if not self.ready():
            return []
        out = [self.index.by_key(k) for k in settings.admin_recent()]
        return [u for u in out if u is not None][:n]

    def remember(self, units) -> None:
        for u in reversed(list(units)):
            settings.push_admin_recent(u.key)

    def geometry_wkt(self, units: list) -> str | None:
        g = self.index.union(list(units)) if self.ready() else None
        return g.ExportToIsoWkt() if g is not None else None

    def place_label(self, g_wgs) -> str | None:
        """Tên xã của một vùng (QgsGeometry WGS 84), hoặc None nếu chưa có chỉ mục / tắt tùy chọn / ngoài ranh."""
        if not self.ready() or not settings.admin_label_aoi() or g_wgs is None or g_wgs.isEmpty():
            return None
        try:
            og = ogr.CreateGeometryFromWkb(bytes(g_wgs.asWkb()))
            return self.index.place_label(og) if og is not None else None
        except Exception as e:  # noqa: BLE001
            log(f"Tên xã của vùng: {e}", Qgis.MessageLevel.Info)
            return None

    @staticmethod
    def units_label(units: list) -> str:
        """'xã An Khánh, Hà Nội' · '3 xã: A, B, C (Hà Nội)'."""
        if len(units) == 1:
            return units[0].label()
        provs = []
        for u in units:
            p = u.province or u.name
            if p not in provs:
                provs.append(p)
        lv = "tỉnh" if all(u.level == AI.TINH for u in units) else "xã"
        names = ", ".join(u.name for u in units[:3]) + ("…" if len(units) > 3 else "")
        if lv == "tỉnh":
            return f"{len(units)} tỉnh: {names}"
        where = provs[0] if len(provs) == 1 else ", ".join(provs[:2]) + ("…" if len(provs) > 2 else "")
        return f"{len(units)} xã: {names} ({where})"

    # ---- hiện ranh lên bản đồ
    def _admin_layers(self) -> list:
        return [lyr for lyr in QgsProject.instance().mapLayers().values()
                if str(lyr.customProperty(ROLE) or "").startswith("admin_")]

    def show_layers(self) -> list:
        """Thêm (hoặc bật lại) nhóm ranh tỉnh / xã từ bộ đệm. Trả các lớp."""
        if not self.ready():
            self._bar("Chưa có chỉ mục ranh xã / tỉnh để hiện.", warn=True)
            return []
        have = self._admin_layers()
        root = QgsProject.instance().layerTreeRoot()
        if have:
            for lyr in have:
                node = root.findLayer(lyr.id())
                if node is not None:
                    node.setItemVisibilityCheckedParentRecursive(True)
            return have
        path = self.index.path
        out = []
        group = root.insertGroup(0, GROUP_NAME)
        for table, name, role, width, color in ((AI.DISPLAY_TABLE, "Ranh tỉnh", "admin_tinh", "0.6", "#3c3c3c"),
                                                (AI.TABLE[AI.XA], "Ranh xã / phường", "admin_xa", "0.25", "#6e6e6e")):
            lyr = QgsVectorLayer(f"{path}|layername={table}", name, "ogr")
            if not lyr.isValid():
                continue
            lyr.setReadOnly(True)
            lyr.setCustomProperty(ROLE, role)
            sym = QgsFillSymbol.createSimple({"style": "no", "outline_color": color, "outline_width": width})
            lyr.setRenderer(QgsSingleSymbolRenderer(sym))
            if role == "admin_xa":
                lyr.setScaleBasedVisibility(True)
                lyr.setMinimumScale(XA_MAX_SCALE)
                lyr.setMaximumScale(0)
                ls = QgsPalLayerSettings()
                ls.fieldName = "ten"
                ls.enabled = True
                ls.scaleVisibility = True
                ls.minimumScale = LABEL_SCALE
                ls.maximumScale = 0
                fmt = QgsTextFormat()
                fmt.setSize(8)
                fmt.setColor(QColor("#303030"))
                buf = QgsTextBufferSettings()
                buf.setEnabled(True)
                buf.setSize(0.8)
                buf.setColor(QColor("white"))
                fmt.setBuffer(buf)
                ls.setFormat(fmt)
                lyr.setLabeling(QgsVectorLayerSimpleLabeling(ls))
                lyr.setLabelsEnabled(True)
            QgsProject.instance().addMapLayer(lyr, False)
            group.addLayer(lyr)
            out.append(lyr)
        return out

    def _retarget_layers(self) -> None:
        """Bộ đệm vừa đổi tệp: trỏ các lớp ranh đang hiện sang tệp mới."""
        path = self.index.path
        if not path:
            return
        for lyr in self._admin_layers():
            table = AI.DISPLAY_TABLE if lyr.customProperty(ROLE) == "admin_tinh" else AI.TABLE[AI.XA]
            src = f"{path}|layername={table}"
            if os.path.normcase(lyr.source()) == os.path.normcase(src) and lyr.isValid():
                continue
            try:
                lyr.setDataSource(src, lyr.name(), "ogr")
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.admin_service:AdminService._retarget_layers", _td_e)
