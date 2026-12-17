"""Detailed statistics of a lot layer → Excel (same 9-sheet workbook as the full build: overview, members gathered
from the layer, lots, by commune – village, by planting year – species, area classes, issues, log). Members get stable
codes (TV0001…) kept per data source in the plugin's data folder."""
from __future__ import annotations

import hashlib
import os

from qgis.core import QgsProject, QgsVectorLayerFeatureSource
from qgis.PyQt.QtCore import Qt

from .. import settings as S
from ..core import fingerprint as FP
from ..core import layer_src as LS
from ..core import sonhom as SN
from ..i18n.qtx import QFileDialog, QgsTask


def layer_key(layer) -> str:
    info = LS.layer_source(layer)
    if info.path:
        return os.path.normcase(os.path.normpath(info.path)) + ("|" + info.sublayer if info.sublayer else "")
    return "lop:" + layer.id()


def registry_for(layer) -> SN.Registry:
    key = layer_key(layer)
    base = FP.norm(layer.name())[:40] or "lop"
    h = hashlib.sha1(key.encode("utf-8"), usedforsecurity=False).hexdigest()[:6]
    return SN.Registry(os.path.join(S.data_root("ThongKe"), "ma_thanh_vien", f"{base}_{h}.json"))


class BuildTask(QgsTask):
    """Read the layer (thread-safe source), build the book, write Excel — runs in the background or inline."""

    def __init__(self, layer, cfg: dict, write: bool = True, version: str = ""):
        super().__init__(f"Thống kê chi tiết: {layer.name()}", QgsTask.Flag.CanCancel)
        self.layer_id = layer.id()
        self.src = QgsVectorLayerFeatureSource(layer)
        self.names = layer.fields().names()
        self.crs = layer.crs()
        self.tctx = QgsProject.instance().transformContext()
        self.cfg = dict(cfg)
        self.write = write
        self.version = version
        self.reg = registry_for(layer)
        self.lname = layer.name()
        self.lkey = layer_key(layer)
        self.book = None
        self.stats = None
        self.error = ""
        self.locked = False

    def run(self):
        try:
            lots = SN.lots_from_features(self.src.getFeatures(), self.names, self.crs, self.tctx)
            self.book = SN.build(lots, self.names, self.reg, None, None, "", self.lname, self.lkey,
                                 float(S.opt("sn_area_ha")), float(S.opt("sn_area_pct")))
            self.stats = SN.stats(self.book)
            self.reg.log("Thống kê", f"{len(self.book.members)} thành viên, {len(lots)} lô")
            self.reg.save()
            if self.write:
                out = self.cfg.get("out")
                os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
                try:
                    SN.write_book(out, self.book, self.stats, [], self.reg, False, self.version)
                except PermissionError:
                    self.locked = True
                    try:
                        os.remove(out + ".tmp.xlsx")
                    except OSError:
                        pass
            return True
        except Exception as e:  # noqa: BLE001
            import traceback

            self.error = f"{e}\n{traceback.format_exc()[-1200:]}"
            return False


def export_stats(iface, layer, path: str | None = None, version: str = "") -> str | None:
    """Detailed statistics of one layer → Excel."""
    if path is None:
        path, _f = QFileDialog.getSaveFileName(iface.mainWindow() if iface is not None else None,
                                               "Thống kê chi tiết → Excel", f"ThongKe_{layer.name()}.xlsx",
                                               "Excel (*.xlsx)")
        if not path:
            return None
    from qgis.PyQt.QtWidgets import QApplication

    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        t = BuildTask(layer, {"out": path}, True, version)
        ok = t.run()
    finally:
        QApplication.restoreOverrideCursor()
    if not ok:
        raise RuntimeError(t.error or "Không lập được thống kê")
    if t.locked:
        raise PermissionError(f"Tệp đang mở: {path}")
    return path
