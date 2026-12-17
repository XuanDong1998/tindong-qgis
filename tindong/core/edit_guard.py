"""Bảo vệ khi sửa lớp.

Lỗi lưu “OGR error changing geometry: feature … not found” / “Feature … for attribute update not found” xảy ra khi
phiên sửa giữ thay đổi trỏ tới đối tượng mà tệp không còn (mã fid lệch giữa QGIS và tệp). QGIS dừng lưu ngay ở bước
đổi hình / đổi thuộc tính nên các lô mới vẽ (bước thêm đối tượng làm sau) cũng không được ghi.

Lỗi trên tái hiện y hệt khi CÙNG MỘT TỆP nạp thành hai lớp: lớp A xóa lô rồi lưu, lớp B vẫn giữ mã cũ (vùng chọn,
bảng thuộc tính) và sửa vào đó → lưu lỗi, lô mới của B mất; với GeoJSON thì không báo lỗi mà lô A đã xóa sống lại.
Shapefile và GeoJSON còn đánh lại số fid sau khi xóa.

Mô-đun này: nhận ra lớp cùng tệp, tìm thay đổi “mồ côi”, lọc mã trước khi plugin ghi, và dựng lại phiên sửa — giữ lô
mới (sao lưu ra tệp trước) cùng các thay đổi hợp lệ, bỏ phần trỏ tới đối tượng không còn.
"""
from __future__ import annotations

import os
import re
import time

from qgis.core import (QgsCoordinateTransformContext, QgsFeature, QgsFeatureRequest, QgsField, QgsFields, QgsGeometry,
                       QgsProject, QgsProviderRegistry, QgsVectorFileWriter, QgsVectorLayer, QgsWkbTypes)

from .log import note as _log_note

NO_GEOM = QgsFeatureRequest.Flag.NoGeometry
# đuôi tệp chứa nhiều lớp: phân biệt theo tên lớp; còn lại một tệp = một lớp
CONTAINERS = {".gpkg", ".sqlite", ".db", ".gdb", ".kml", ".kmz", ".gml", ".dxf", ".xlsx", ".ods", ".mdb", ".accdb"}
# định dạng đánh lại số fid sau khi xóa / đọc lại (đã thử: Shapefile, GeoJSON)
RENUMBER = {"ESRI Shapefile", "GeoJSON", "GeoJSONSeq"}


# ---------------------------------------------------------------- lớp cùng tệp
def source_key(layer):
    """(nhà cung cấp, đường dẫn tệp chuẩn hóa, tên lớp trong tệp chứa nhiều lớp) — None nếu không phải lớp từ tệp."""
    try:
        if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
            return None
        prov = layer.providerType()
        parts = QgsProviderRegistry.instance().decodeUri(prov, layer.source()) or {}
        path = str(parts.get("path") or "")
        if not path or not os.path.isfile(path):
            return None
        p = os.path.normcase(os.path.realpath(path))
        sub = ""
        if os.path.splitext(p)[1].lower() in CONTAINERS:
            name = parts.get("layerName") or ""
            lid = parts.get("layerId")
            sub = str(name or (lid if lid not in (None, "") else "") or "#0").lower()
        return (prov, p, sub)
    except Exception as e:  # noqa: BLE001
        _log_note("core.edit_guard:source_key", e)
        return None


def same_source_layers(layer, project=None) -> list:
    """Các lớp KHÁC trong dự án đọc cùng tệp (cùng bảng) với lớp này."""
    key = source_key(layer)
    if key is None:
        return []
    out = []
    for lyr in (project or QgsProject.instance()).mapLayers().values():
        try:
            if lyr is not layer and lyr.id() != layer.id() and isinstance(lyr, QgsVectorLayer) and \
                    source_key(lyr) == key:
                out.append(lyr)
        except RuntimeError:
            continue
    return out


def storage(layer) -> str:
    try:
        return str(layer.dataProvider().storageType() or "")
    except Exception as e:  # noqa: BLE001
        _log_note("core.edit_guard:storage", e)
        return ""


def renumbers(layer) -> bool:
    """Định dạng đánh lại số fid khi xóa đối tượng (kết quả lưu theo fid có thể gán nhầm lô)."""
    return storage(layer) in RENUMBER


# ---------------------------------------------------------------- mã đối tượng
def provider_existing(layer, fids) -> set:
    """Trong các mã này, mã nào tệp (provider) còn có."""
    ids = sorted({int(f) for f in fids if int(f) >= 0})
    if not ids:
        return set()
    req = QgsFeatureRequest().setFilterFids(ids).setNoAttributes().setFlags(NO_GEOM)
    try:
        return {f.id() for f in layer.dataProvider().getFeatures(req)}
    except Exception as e:  # noqa: BLE001
        _log_note("core.edit_guard:provider_existing", e)
        return set(ids)


def saved_fid(layer, geom):
    """mã thật của một lô vừa lưu (lúc chưa lưu mang mã tạm âm) — tìm đối tượng đã lưu có hình trùng `geom`.
    None nếu không có hoặc có hơn một (không đoán)."""
    if layer is None or geom is None or geom.isEmpty():
        return None
    try:
        req = QgsFeatureRequest().setFilterRect(geom.boundingBox()).setNoAttributes()
        hits = [f.id() for f in layer.getFeatures(req) if f.id() >= 0 and f.hasGeometry()
                and (f.geometry().equals(geom) or f.geometry().isGeosEqual(geom))]
    except RuntimeError:
        return None
    return hits[0] if len(hits) == 1 else None


def existing_fids(layer, fids) -> list:
    """Giữ các mã còn trong lớp (tính cả lô mới, bỏ lô đã xóa trong phiên sửa), đúng thứ tự cũ. Plugin gọi trước khi
    ghi vào nhiều lô theo vùng chọn / kết quả kiểm tra tính từ trước."""
    ids = [int(f) for f in fids]
    if not ids:
        return []
    req = QgsFeatureRequest().setFilterFids(ids).setNoAttributes().setFlags(NO_GEOM)
    try:
        ok = {f.id() for f in layer.getFeatures(req)}
    except Exception as e:  # noqa: BLE001
        _log_note("core.edit_guard:existing_fids", e)
        return ids
    return [f for f in ids if f in ok]


def pending(layer) -> dict:
    """Thay đổi đang chờ lưu trên đối tượng đã có trong tệp (mã ≥ 0)."""
    eb = layer.editBuffer() if layer is not None and layer.isEditable() else None
    if eb is None:
        return {"geom": set(), "attr": set(), "del": set(), "added": 0}
    return {"geom": {int(f) for f in eb.changedGeometries() if int(f) >= 0},
            "attr": {int(f) for f in eb.changedAttributeValues() if int(f) >= 0},
            "del": {int(f) for f in eb.deletedFeatureIds() if int(f) >= 0},
            "added": len(eb.addedFeatures())}


def stale(layer) -> dict:
    """Thay đổi trỏ tới đối tượng tệp không còn — lưu sẽ lỗi “feature … not found”."""
    p = pending(layer)
    want = p["geom"] | p["attr"] | p["del"]
    bad = want - provider_existing(layer, want) if want else set()
    return {"geom": sorted(p["geom"] & bad), "attr": sorted(p["attr"] & bad), "del": sorted(p["del"] & bad),
            "fids": sorted(bad), "n": len(bad), "added": p["added"]}


def fid_text(fids, limit: int = 8) -> str:
    fids = list(fids)
    s = ", ".join(str(f) for f in fids[:limit])
    return s + (f"… (+{len(fids) - limit})" if len(fids) > limit else "")


# ---------------------------------------------------------------- sao lưu lô mới
def backup_dir(layer) -> str:
    """Thư mục sao lưu cạnh tệp dữ liệu (_td_saoluu), không ghi được thì vào thư mục dữ liệu của plugin."""
    key = source_key(layer)
    cands = []
    if key is not None:
        cands.append(os.path.join(os.path.dirname(key[1]), "_td_saoluu"))
    try:
        from .. import settings as S

        cands.append(S.data_root("SaoLuu"))
    except Exception as e:  # noqa: BLE001
        _log_note("core.edit_guard:backup_dir", e)
    import tempfile

    cands.append(os.path.join(tempfile.gettempdir(), "TinDong_SaoLuu"))
    for d in cands:
        try:
            os.makedirs(d, exist_ok=True)
            probe = os.path.join(d, ".td_ghi_thu")
            with open(probe, "w", encoding="utf-8") as fh:
                fh.write("ok")
            os.remove(probe)
            return d
        except OSError:
            continue
    return ""


def _safe_name(text: str) -> str:
    s = re.sub(r"[^\w\-]+", "_", str(text or "lop"), flags=re.UNICODE).strip("_")
    return s[:60] or "lop"


def backup_added(layer, feats, folder: str = "", tag: str = "lo_moi", layer_name: str = "lo_moi") -> str:
    """Ghi các lô mới (chưa lưu được) ra một GeoPackage riêng trước khi dựng lại phiên sửa. Trả đường dẫn.
    dùng chung cho Dọn lớp (tag / layer_name: hàng sắp xóa, hình trước khi gỡ phần vụn)."""
    feats = list(feats)
    if not feats:
        return ""
    folder = folder or backup_dir(layer)
    if not folder:
        raise OSError("không tìm được thư mục ghi được để sao lưu")
    path = os.path.join(folder, f"{_safe_name(layer.name())}_{tag}_{time.strftime('%Y%m%d_%H%M%S')}.gpkg")
    k = 2
    while os.path.exists(path):
        path = path[:-5] + f"_{k}.gpkg"
        k += 1
    pk = set(layer.dataProvider().pkAttributeIndexes())
    src = layer.fields()
    keep = [i for i in range(src.count()) if i not in pk and src.at(i).name().lower() != "fid"]
    flds = QgsFields()
    for i in keep:
        flds.append(QgsField(src.at(i)))
    opts = QgsVectorFileWriter.SaveVectorOptions()
    opts.driverName = "GPKG"
    opts.layerName = layer_name
    opts.fileEncoding = "UTF-8"
    wkb = QgsWkbTypes.multiType(layer.wkbType())    # lớp TAB lẫn hình một phần / nhiều phần → ghi dạng nhiều phần
    w = QgsVectorFileWriter.create(path, flds, wkb, layer.crs(), QgsCoordinateTransformContext(), opts)
    if w.hasError() != QgsVectorFileWriter.WriterError.NoError:
        msg = w.errorMessage()
        del w
        raise OSError(msg)
    for f in feats:
        nf = QgsFeature(flds)
        if f.hasGeometry():
            g = QgsGeometry(f.geometry())
            g.convertToMultiType()
            nf.setGeometry(g)
        a = f.attributes()
        nf.setAttributes([a[i] if i < len(a) else None for i in keep])
        if not w.addFeature(nf):
            del w
            raise OSError("không ghi được lô mới vào tệp sao lưu")
    del w
    return path


# ---------------------------------------------------------------- dựng lại phiên sửa
def _schema_renamed(layer) -> bool:
    """Có trường đổi tên chưa lưu: tên trường của lớp khác tên trường trong tệp (cùng số trường)."""
    try:
        a = [f.name() for f in layer.fields()]
        b = [f.name() for f in layer.dataProvider().fields()]
        return len(a) == len(b) and a != b
    except Exception as e:  # noqa: BLE001
        _log_note("core.edit_guard:_schema_renamed", e)
        return False


def salvage(layer, backup: bool = True) -> dict:
    """Dựng lại phiên sửa sau lỗi lưu vì đối tượng không còn: sao lưu lô mới ra tệp, bỏ phiên cũ, mở phiên mới rồi
    ghi lại các thay đổi hợp lệ + lô mới trong MỘT lệnh hoàn tác. Không tự lưu — người gọi lưu (commitChanges).

    Trả {'ok', 'why', 'stale', 'deleted', 'geoms', 'attrs', 'added', 'backup'}."""
    out = {"ok": False, "why": "", "stale": [], "deleted": 0, "geoms": 0, "attrs": 0, "added": 0, "backup": ""}
    if layer is None or not layer.isEditable():
        out["why"] = "lớp không ở chế độ sửa"
        return out
    try:
        from qgis.core import Qgis

        if QgsProject.instance().transactionMode() != Qgis.TransactionMode.Disabled:
            out["why"] = "dự án đang bật chế độ giao dịch (Transaction mode) — tắt trong Thuộc tính dự án rồi làm lại"
            return out
    except Exception as e:  # noqa: BLE001
        _log_note("core.edit_guard:salvage/transaction", e)
    eb = layer.editBuffer()
    renamed = getattr(eb, "renamedAttributes", None)       # PyQGIS 3.34 không có hàm này
    if eb.addedAttributes() or eb.deletedAttributeIds() or (renamed() if callable(renamed) else None) or \
            _schema_renamed(layer):
        out["why"] = ("phiên sửa có thêm / xóa / đổi tên trường — plugin không tự dựng lại; hãy xuất lớp (Save Features "
                      "As…) ra GeoPackage để giữ lô mới")
        return out
    added = [QgsFeature(f) for f in eb.addedFeatures().values()]
    geoms = {int(fid): QgsGeometry(g) for fid, g in eb.changedGeometries().items() if int(fid) >= 0}
    attrs = {int(fid): dict(v) for fid, v in eb.changedAttributeValues().items() if int(fid) >= 0}
    dels = [int(fid) for fid in eb.deletedFeatureIds() if int(fid) >= 0]
    want = set(geoms) | set(attrs) | set(dels)
    found = provider_existing(layer, want)
    bad = sorted(want - found)
    out["stale"] = bad
    if not bad:
        out["why"] = "không có thay đổi nào trỏ tới đối tượng không còn"
        return out
    if backup and added:
        try:
            out["backup"] = backup_added(layer, added)
        except Exception as e:  # noqa: BLE001
            _log_note("core.edit_guard:salvage/backup", e)
            out["why"] = f"không sao lưu được lô mới ({e}) — dừng để khỏi mất lô; hãy xuất lớp ra GeoPackage"
            return out
    pk = set(layer.dataProvider().pkAttributeIndexes())
    if not layer.rollBack():
        out["why"] = "QGIS không bỏ được phiên sửa cũ"
        return out
    if not layer.startEditing():
        out["why"] = "QGIS không mở lại được chế độ sửa (lô mới đã sao lưu: " + (out["backup"] or "không có") + ")"
        return out
    layer.beginEditCommand("Forest and Parcel Toolkit: dựng lại phiên sửa sau lỗi lưu (bỏ thay đổi trỏ tới đối tượng không còn)")
    try:
        ok_del = [f for f in dels if f in found]
        if ok_del and layer.deleteFeatures(ok_del):
            out["deleted"] = len(ok_del)
        for fid, g in geoms.items():
            if fid in found and layer.changeGeometry(fid, g):
                out["geoms"] += 1
        for fid, av in attrs.items():
            if fid in found and layer.changeAttributeValues(fid, av):
                out["attrs"] += 1
        new = []
        for f in added:
            nf = QgsFeature(layer.fields())
            if f.hasGeometry():
                nf.setGeometry(QgsGeometry(f.geometry()))
            a = list(f.attributes())
            a += [None] * (layer.fields().count() - len(a))
            for i in pk:
                if i < len(a):
                    a[i] = None
            nf.setAttributes(a[:layer.fields().count()])
            new.append(nf)
        if new and layer.addFeatures(new):
            out["added"] = len(new)
        layer.endEditCommand()
    except Exception as e:  # noqa: BLE001
        layer.destroyEditCommand()
        _log_note("core.edit_guard:salvage", e)
        out["why"] = f"lỗi khi ghi lại thay đổi: {e} (lô mới đã sao lưu: {out['backup'] or 'không có'})"
        return out
    out["ok"] = True
    return out


def refresh_layer(layer) -> int:
    """Nạp lại một lớp KHÔNG đang sửa (đọc lại tệp), bỏ khỏi vùng chọn các mã không còn. Trả số mã bị bỏ."""
    if layer is None or layer.isEditable():
        return 0
    try:
        sel = list(layer.selectedFeatureIds())      # đọc trước: nạp lại có thể xóa vùng chọn
        layer.reload()
        drop = 0
        if sel:
            keep = existing_fids(layer, sel)
            drop = len(sel) - len(keep)
            if sorted(layer.selectedFeatureIds()) != sorted(keep):
                layer.selectByIds(keep)
        layer.triggerRepaint()
        return drop
    except Exception as e:  # noqa: BLE001
        _log_note("core.edit_guard:refresh_layer", e)
        return 0
