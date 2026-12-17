"""Ô tìm nhanh của QGIS (Ctrl+K) — tiền tố “lo”: tìm lô, đối tượng trên các lớp đang bật.

prepare() chạy ở luồng chính: chụp nguồn đọc của từng lớp (QgsVectorLayerFeatureSource) và bảng mã từng cột;
fetchResults() chạy ở luồng riêng của QGIS, chỉ đọc các nguồn đã chụp. Chọn một kết quả: phóng tới và nháy sáng đối tượng.
Tắt theo Chế độ nhẹ (không đăng ký bộ lọc khi Chế độ nhẹ đang bật)."""
from __future__ import annotations

from qgis.core import (QgsFeatureRequest, QgsLocatorFilter, QgsLocatorResult, QgsProject, QgsVectorLayerFeatureSource)

from ..core import find_all as FA
from ..core.log import note as _log_note

PER_LAYER = 8
MIN_CHARS = 2


class FindAllLocator(QgsLocatorFilter):
    def __init__(self, iface=None):
        super().__init__()
        self.iface = iface
        self.sources: list = []

    def clone(self):
        return FindAllLocator(self.iface)

    def name(self):
        return "tindong_tim_lo"

    def displayName(self):  # noqa: N802
        return "Forest and Parcel Toolkit — tìm lô, đối tượng trên các lớp đang bật"

    def prefix(self):
        return "lo"

    def prepare(self, string, context):
        self.sources = []
        if len(str(string or "").strip()) < MIN_CHARS:
            return []
        try:
            from .find_all_dock import layers_for
            from . import attr_write as AW
            from .find_replace_dialog import coders

            for lyr in layers_for("visible", self.iface)[:30]:
                names = lyr.fields().names()
                texts = [f.name() for f in lyr.fields() if AW.kind_of(f) == "text"]
                decode, _e, enc = coders(lyr, texts) if texts else (None, None, {})
                self.sources.append((lyr.id(), lyr.name(), names, QgsVectorLayerFeatureSource(lyr),
                                     decode if any(enc.values()) else None))
        except Exception as e:  # noqa: BLE001
            _log_note("ui.find_all_locator:prepare", e)
        return []

    def fetchResults(self, string, context, feedback):  # noqa: N802
        q = str(string or "").strip()
        if len(q) < MIN_CHARS:
            return
        try:
            match = FA.matcher(q)
        except ValueError:
            return
        req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)
        for lid, lname, names, src, decode in self.sources:
            def rows(src=src):
                for ft in src.getFeatures(req):
                    yield ft.id(), ft.attributes()
            found, _more = FA.search_rows(rows(), names, match, decode, PER_LAYER,
                                          (lambda: not feedback.isCanceled()) if feedback is not None else None)
            for fid, field, text in found:
                r = QgsLocatorResult()
                r.filter = self
                r.displayString = f"{text}"
                r.description = f"{lname} · {field}"
                data = [lid, int(fid)]
                try:
                    r.setUserData(data)
                except AttributeError:
                    r.userData = data
                r.score = 0.5
                self.resultFetched.emit(r)

    def triggerResult(self, result):  # noqa: N802
        try:
            data = result.userData() if callable(getattr(result, "userData", None)) else result.userData
            lid, fid = data[0], int(data[1])
            lyr = QgsProject.instance().mapLayer(lid)
            if lyr is None or self.iface is None:
                return
            canvas = self.iface.mapCanvas()
            if lyr.isSpatial():
                canvas.zoomToFeatureIds(lyr, [fid])
                canvas.flashFeatureIds(lyr, [fid])
        except Exception as e:  # noqa: BLE001
            _log_note("ui.find_all_locator:triggerResult", e)
