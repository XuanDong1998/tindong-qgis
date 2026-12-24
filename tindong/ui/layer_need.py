"""4.5.0 (G5): lệnh cần một lớp mà chưa chọn đúng lớp → không chỉ báo “Chọn … trong bảng Lớp trước” rồi dừng.

- Project CÓ lớp phù hợp: thanh thông báo có nút “Chọn lớp…” — chọn trong danh sách xong, lớp thành lớp hiện hành và
  lệnh CHẠY TIẾP (không phải bấm lại lệnh).
- Project CHƯA có lớp phù hợp: nút “Thêm lớp…” mở hộp thêm lớp của QGIS; lớp phù hợp vừa thêm (trong 5 phút) thì lệnh
  chạy tiếp với lớp đó.
Plugin không tự chọn lớp thay bạn ở đây (lệnh sửa dữ liệu luôn để bạn chọn)."""
from __future__ import annotations

from qgis.core import Qgis, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtWidgets import QDialogButtonBox, QListWidget, QListWidgetItem, QVBoxLayout

from ..core.layer_src import mask_secrets
from ..core.log import note as _note
from ..core.safe import tip as _tip
from ..i18n.qtx import QDialog as _td_QDialog, QLabel as _td_QLabel, QPushButton as _td_QPushButton
from ..i18n.qtx import tbar as _tdbar

TITLE = "Forest and Parcel Toolkit"
WAIT_ADD_MS = 5 * 60 * 1000


def kind_of(what: str):
    """Điều kiện lớp theo chữ mô tả của lệnh."""
    w = (what or "").lower()
    if "vùng" in w or "lớp lô" in w:
        return lambda lyr: isinstance(lyr, QgsVectorLayer) and lyr.isValid() and int(_gt(lyr)) == 2
    if "có hình" in w:
        return lambda lyr: isinstance(lyr, QgsVectorLayer) and lyr.isValid() and lyr.isSpatial()
    if "lớp" in w and "vector" not in w and "ảnh thực địa" not in w and "nền" not in w:
        return lambda lyr: lyr is not None and lyr.isValid()
    return lambda lyr: isinstance(lyr, QgsVectorLayer) and lyr.isValid()


def _gt(layer):
    try:
        v = layer.geometryType()
        return v.value if hasattr(v, "value") else int(v)
    except (AttributeError, TypeError, RuntimeError):
        return -1


def candidates(pred) -> list:
    out = []
    for lyr in QgsProject.instance().mapLayers().values():
        try:
            if pred(lyr):
                out.append(lyr)
        except RuntimeError:
            pass
    return sorted(out, key=lambda lyr: lyr.name().lower())


class _Pick(_td_QDialog):
    def __init__(self, layers, what: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Chọn lớp — Forest and Parcel Toolkit")
        v = QVBoxLayout(self)
        v.addWidget(_td_QLabel(f"Lệnh cần {what}. Chọn lớp (Enter hoặc nhấp đúp):"))
        self.list = QListWidget()
        for lyr in layers:
            it = QListWidgetItem(lyr.name())
            it.setToolTip(_tip(mask_secrets(lyr.source())[:300]))
            it.setData(256, lyr.id())
            self.list.addItem(it)
        self.list.setCurrentRow(0)
        self.list.itemActivated.connect(lambda _it: self.accept())
        v.addWidget(self.list, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Chọn và chạy tiếp")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.resize(420, 320)

    def layer(self):
        it = self.list.currentItem()
        return QgsProject.instance().mapLayer(it.data(256)) if it is not None else None


def _set_active(iface, lyr) -> None:
    try:
        iface.setActiveLayer(lyr)
    except (AttributeError, RuntimeError, TypeError) as e:
        _note("ui.layer_need:set_active", e)


def pick_and_run(iface, what: str, pred, rerun) -> bool:
    """Hộp chọn lớp; chọn xong → lớp hiện hành + chạy tiếp lệnh. Trả True nếu đã chạy tiếp."""
    layers = candidates(pred)
    if not layers:
        return False
    from .fit import exec_modal

    d = _Pick(layers, what, iface.mainWindow() if iface is not None else None)
    if not exec_modal(d):
        return False
    lyr = d.layer()
    if lyr is None:
        return False
    _set_active(iface, lyr)
    if rerun is not None:
        rerun(lyr)
    return True


class _AddWatch:
    """Chờ lớp phù hợp được thêm vào project (tối đa 5 phút) rồi chạy tiếp lệnh một lần."""

    def __init__(self, iface, pred, rerun):
        self.iface, self.pred, self.rerun = iface, pred, rerun
        self.timer = QTimer()
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.stop)
        QgsProject.instance().layersAdded.connect(self._added)
        self.timer.start(WAIT_ADD_MS)

    def _added(self, layers):
        for lyr in layers:
            try:
                ok = self.pred(lyr)
            except RuntimeError:
                ok = False
            if ok:
                self.stop()
                _set_active(self.iface, lyr)
                QTimer.singleShot(300, lambda lyr=lyr: self.rerun(lyr))
                return

    def stop(self):
        try:
            QgsProject.instance().layersAdded.disconnect(self._added)
        except (TypeError, RuntimeError):
            pass
        self.timer.stop()
        _WATCH.discard(self)


_WATCH: set = set()


def _open_add_layer(iface) -> bool:
    fn = getattr(iface, "openDataSourceManagerPage", None)
    if callable(fn):
        try:
            fn("ogr")
            return True
        except Exception as e:  # noqa: BLE001
            _note("ui.layer_need:add", e)
    try:
        iface.actionAddOgrLayer().trigger()
        return True
    except Exception as e:  # noqa: BLE001
        _note("ui.layer_need:add2", e)
        return False


def need(iface, what: str = "lớp vector", rerun=None, pred=None, level=Qgis.MessageLevel.Warning) -> None:
    """Báo thiếu lớp kèm nút làm tiếp. rerun(layer): chạy lại lệnh với lớp đã chọn / vừa thêm (None = chỉ báo)."""
    if iface is None:
        return
    pred = pred or kind_of(what)
    mb = _tdbar(iface.messageBar())
    have = candidates(pred)
    try:
        if have:
            w = mb.createMessage(TITLE, f"Chưa chọn {what}. Có {len(have)} lớp phù hợp trong project.")
            b = _td_QPushButton("Chọn lớp…")
            b.setToolTip("Chọn lớp trong danh sách — lệnh chạy tiếp ngay, không phải bấm lại")
            b.clicked.connect(lambda: (mb.popWidget(w), pick_and_run(iface, what, pred, rerun)))
        else:
            w = mb.createMessage(TITLE, f"Project chưa có {what}.")
            b = _td_QPushButton("Thêm lớp…")
            b.setToolTip("Mở hộp thêm lớp của QGIS; lớp phù hợp vừa thêm thì lệnh chạy tiếp")

            def add():
                mb.popWidget(w)
                if rerun is not None:
                    _WATCH.add(_AddWatch(iface, pred, rerun))
                _open_add_layer(iface)

            b.clicked.connect(add)
        w.layout().addWidget(b)
        mb.pushWidget(w, level, 12)
    except Exception as e:  # noqa: BLE001 — thanh thông báo giả (kiểm thử) không có createMessage
        _note("ui.layer_need:need", e)
        mb.pushWarning(TITLE, f"Chọn {what} trong bảng Lớp trước.")
