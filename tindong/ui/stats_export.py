"""Detailed statistics of a lot layer → Excel (same 9-sheet workbook as the full build: overview, members gathered
from the layer, lots, by commune – village, by planting year – species, area classes, issues, log). Members get stable
codes (TV0001…) kept per data source in settings.user_dir(), without readable ID numbers or names (core.sonhom.Registry)."""
from __future__ import annotations

import hashlib
import os

from qgis.core import QgsProject, QgsVectorLayerFeatureSource
from qgis.PyQt.QtCore import Qt

from .. import settings as S
from ..core import fingerprint as FP
from ..core import layer_src as LS
from ..core import sonhom as SN
from ..i18n.qtx import QFileDialog, QgsTask, tbar

LOCK_WAIT = 10000        # ms: another QGIS window is exporting
MOVED = "sn_codes_moved"
CODES_NOTE = ("Không đọc hoặc không lưu được tệp nhớ mã thành viên: mã TV… ở lần xuất này có thể khác các lần trước.")


def layer_key(layer) -> str:
    info = LS.layer_source(layer)
    if info.path:
        return os.path.normcase(os.path.normpath(info.path)) + ("|" + info.sublayer if info.sublayer else "")
    return "lop:" + layer.id()


def code_file(layer) -> str:
    """Name of the file with the member codes of this layer (the same name since 1.0.0)."""
    key = layer_key(layer)
    base = FP.norm(layer.name())[:40] or "lop"
    h = hashlib.sha1(key.encode("utf-8"), usedforsecurity=False).hexdigest()[:6]
    return f"{base}_{h}.json"


def _code_lock(wait_ms: int):
    return SN.code_lock(S.code_key_file() + ".lock", wait_ms)


def _move_old(dirs: list) -> bool:
    if not any(SN.old_code_files(dirs)):
        return True
    return SN.move_old_codes(dirs, S.code_dir(), SN.profile_key(S.code_key_file()))


def move_old_codes(start: bool = False) -> bool:
    """Member codes of 1.0.0–1.0.3 (readable ID numbers in a folder at a drive root) → settings.user_dir(). True: none left.
    start: at start-up — when all has been moved once, the drives are not looked at again."""
    if start and S.get_bool(MOVED, False):
        return True
    with _code_lock(0) as held:
        done = held and _move_old(S.old_code_dirs())
    if done:
        S.put(MOVED, True)
    return done


def registry_for(name: str, held: bool) -> SN.Registry:
    """Codes of a layer (name: code_file). An old file that could not be moved is still read, so its codes stay right."""
    dirs = S.old_code_dirs()
    if held:
        _move_old(dirs)
    return SN.Registry(os.path.join(S.code_dir(), name), SN.profile_key(S.code_key_file(), held),
                       SN.old_code_files(dirs)[0].get(name, ()), not held)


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
        self.code_file = code_file(layer)
        self.reg = None
        self.lname = layer.name()
        self.lkey = layer_key(layer)
        self.book = None
        self.stats = None
        self.error = ""
        self.locked = False

    def run(self):
        try:
            lots = SN.lots_from_features(self.src.getFeatures(), self.names, self.crs, self.tctx)
            with _code_lock(LOCK_WAIT) as held:
                self.reg = registry_for(self.code_file, held)
                self.book = SN.build(lots, self.names, self.reg, None, None, "", self.lname, self.lkey,
                                     float(S.opt("sn_area_ha")), float(S.opt("sn_area_pct")))
                self.stats = SN.stats(self.book)
                self.reg.log("Thống kê", f"{len(self.book.members)} thành viên, {len(lots)} lô")
                self.reg.save(told=False)
            if self.reg.may_differ:
                self.reg.log("Mã thành viên", CODES_NOTE)      # in this workbook's log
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
                else:
                    if self.reg.lost and self.reg.may_differ:      # said in a workbook now: the next one need not say it
                        with _code_lock(0) as held:
                            registry_for(self.code_file, held).save()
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
    if t.reg.may_differ and iface is not None:
        tbar(iface.messageBar()).pushWarning("Forest and Parcel Toolkit", CODES_NOTE)
    return path
