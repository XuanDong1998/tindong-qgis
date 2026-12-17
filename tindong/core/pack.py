"""Dọn lớp như Pack Table của MapInfo.

Anh chọn:
- hàng cần dọn: (1) không hình + mọi ô trống; (2) mọi hàng không có hình; (3) lô có hình, có dữ liệu nhưng là chấm vụn
  sau khi cắt (hình siêu nhỏ);
- auto fid: (a) fid liên tục 1..N sau khi dọn (như MapInfo sau Pack), (b) sửa cột fid trùng / trống, (c) đánh số thứ
  tự vào một trường, lô mới vẽ tự lấy số kế tiếp.

Nguyên tắc an toàn:
- Mọi hàng sắp xóa và hình trước khi gỡ phần vụn được sao lưu ra GeoPackage (_td_saoluu cạnh tệp) TRƯỚC khi sửa.
- Xóa / sửa trong một lệnh hoàn tác, kiểm lại từng hàng lúc xóa (dữ liệu có thể đổi sau lần quét).
- Ghi lại tệp (pack) bằng GDAL: đọc tệp đã lưu, ghi tệp mới, KIỂM TRA từng hàng (chữ, số, hình lệch ≤ 1 mm) rồi mới
  thay tệp gốc tại chỗ (tên tệp giữ nguyên); bản tệp gốc cũ vào _td_saoluu. Không bao giờ đổi tên / xóa tệp một lớp
  đang mở (Windows không cho — xem _replace_tab). Không thay được (MapInfo đang mở bảng) thì trả lại tệp gốc, lớp ở lại
  tệp gốc (đã dọn, fid chưa liền), không để lại tệp …_pack.

- quét đếm số hàng đã đánh dấu xóa còn nằm trong tệp (.DAT của TAB, .DBF của Shapefile) — disk_deleted();
- trước khi dọn / ghi lại, hỏi Windows chương trình nào khác đang mở bảng (Restart Manager) — lock_holders(): MapInfo
  đang mở bảng thì KHÔNG xóa gì, báo đóng bảng rồi Thử lại (trước đây xóa xong mới biết không ghi lại được);
- sau khi ghi lại, đọc lại tệp trên đĩa: còn hàng đánh dấu xóa thì báo (không báo “đã dọn” khi MapInfo vẫn thấy vạch xám);
- Shapefile còn hàng đánh dấu xóa (QGIS không đóng gói được vì chương trình khác giữ tệp) cũng ghi lại như TAB.
"""
from __future__ import annotations

import os
import re
import time

from qgis.core import QgsDefaultValue, QgsFeatureRequest, QgsGeometry, QgsProviderRegistry, QgsVectorLayer, QgsWkbTypes

from . import area as AR
from . import edit_guard as EG
from . import file_state as FS
from . import fingerprint as FP
from . import qa as QA
from .log import note as _log_note

TINY_M2 = 1.0                  # mặc định: hình / phần hình nhỏ hơn 1 m² là chấm vụn sau khi cắt
GEOM_TOL_M = 0.001             # ghi lại tệp: hình lệch quá 1 mm thì không dùng tệp mới
BOUNDS_MARGIN_M = 500000.0     # khung tọa độ (BOUNDS) tệp TAB mới: rộng hơn dữ liệu 500 km mỗi phía → phân giải < 0,2 mm
BOUNDS_MARGIN_DEG = 5.0
TAB_EXT = (".tab", ".dat", ".map", ".id", ".ind", ".cpg")
SHP_EXT = (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qix", ".sbn", ".sbx", ".qpj")
REPLACE_WAIT_S = 8.0           # chờ QGIS nhả tệp gốc (lượt vẽ / chỉ mục bắt điểm đang đọc) trước khi bỏ cuộc

# bảng mã MapInfo (!charset trong tệp .tab) → tên bảng mã của GDAL (cùng bảng trong mã nguồn trình đọc MapInfo của GDAL)
CHARSET_ENC = {
    "": "", "neutral": "", "iso8859_1": "ISO-8859-1", "iso8859_2": "ISO-8859-2", "iso8859_3": "ISO-8859-3",
    "iso8859_4": "ISO-8859-4", "iso8859_5": "ISO-8859-5", "iso8859_6": "ISO-8859-6", "iso8859_7": "ISO-8859-7",
    "iso8859_8": "ISO-8859-8", "iso8859_9": "ISO-8859-9", "windowslatin1": "CP1252", "windowslatin2": "CP1250",
    "windowsarabic": "CP1256", "windowscyrillic": "CP1251", "windowsbalticrim": "CP1257", "windowsgreek": "CP1253",
    "windowshebrew": "CP1255", "windowsturkish": "CP1254", "windowstradchinese": "CP950",
    "windowssimpchinese": "CP936", "windowsjapanese": "CP932", "windowskorean": "CP949", "codepage437": "CP437",
    "codepage850": "CP850", "codepage852": "CP852", "codepage855": "CP855", "codepage857": "CP857",
    "codepage860": "CP860", "codepage861": "CP861", "codepage863": "CP863", "codepage864": "CP864",
    "codepage865": "CP865", "codepage869": "CP869", "utf-8": "UTF-8",
}


# ---------------------------------------------------------------- nguồn tệp
def source_path(layer) -> str:
    key = EG.source_key(layer)
    return key[1] if key else ""


def sublayer(layer) -> str:
    """Tên lớp trong tệp chứa nhiều lớp (GeoPackage) đúng chữ hoa / thường; '' nếu không có."""
    try:
        parts = QgsProviderRegistry.instance().decodeUri(layer.providerType(), layer.source()) or {}
        return str(parts.get("layerName") or "")
    except Exception as e:  # noqa: BLE001
        _log_note("core.pack:sublayer", e)
        return ""


def tab_header(path: str) -> dict:
    """Đọc phần đầu tệp .tab: {'charset': tên hoặc None, 'native': bảng MapInfo gốc (không phải seamless / raster / dbf)}."""
    try:
        with open(path, "rb") as fh:
            txt = fh.read(8192).decode("latin-1")
    except OSError:
        return {"charset": None, "native": False}
    m = re.search(r"!charset\s+(\S+)", txt, re.I)
    t = re.search(r"\bType\s+(\w+)", txt, re.I)
    return {"charset": m.group(1) if m else "", "native": bool(t) and t.group(1).upper() == "NATIVE"}


def pack_support(layer) -> tuple[str, str]:
    """(kiểu đóng gói, lý do nếu không làm được): 'tab' ghi lại TAB, 'gpkg' ghi GeoPackage mới, 'shp' (Shapefile tự đóng
    gói khi lưu — không cần), '' không hỗ trợ."""
    path = source_path(layer)
    if not path:
        return "", "lớp không đọc từ tệp trên máy"
    ext = os.path.splitext(path)[1].lower()
    if ext == ".tab":
        h = tab_header(path)
        if not h["native"]:
            return "", "tệp .tab không phải bảng MapInfo gốc (seamless / raster / DBF)"
        if (h["charset"] or "").lower() not in CHARSET_ENC:
            return "", f"bảng mã MapInfo “{h['charset']}” chưa hỗ trợ ghi lại"
        return "tab", ""
    if ext == ".shp":
        return "shp", ""
    if ext == ".gpkg":
        return "gpkg", ""
    return "", "định dạng này không cần / chưa hỗ trợ ghi lại tệp"


# ---------------------------------------------------------------- quét
def fid_field(layer) -> str:
    """Cột thuộc tính tên “fid” (không phải khóa của tệp) — thường có khi lớp TAB / SHP chép từ GeoPackage."""
    try:
        pk = set(layer.primaryKeyAttributes())
    except Exception as e:  # noqa: BLE001
        _log_note("core.pack:fid_field", e)
        pk = set()
    for i, f in enumerate(layer.fields()):
        if f.name().lower() == "fid" and i not in pk:
            return f.name()
    return ""


def _parts(g: QgsGeometry) -> list:
    """Các phần (QgsAbstractGeometry) của hình nhiều phần; hình một phần → [chính nó]."""
    a = g.constGet()
    if a is None:
        return []
    if QgsWkbTypes.isMultiType(a.wkbType()):
        return [a.geometryN(i) for i in range(a.numGeometries())]
    return [a]


def scan(layer, tiny_m2: float = TINY_M2) -> dict:
    """Quét lớp (không đổi gì): hàng trống, hàng không hình, chấm vụn, lô có phần vụn, cột fid, lỗ fid."""
    out = {"n": 0, "empty": [], "nogeom": [], "tiny": [], "tiny_parts": [], "fid_field": "", "fid_dup": 0,
           "fid_null": 0, "gaps": 0, "pack": "", "pack_why": "", "poly": False, "tiny_m2": float(tiny_m2),
           "disk_records": None, "disk_deleted": None}
    if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
        return out
    out["empty"], out["nogeom"] = QA.find_empty_rows(layer)
    out["poly"] = FP.layer_geom_kind(layer) == "polygon"
    out["pack"], out["pack_why"] = pack_support(layer)
    if out["pack"] in ("tab", "shp"):            # hàng đã xóa còn nằm trong tệp (MapInfo hiện vạch xám)
        out["disk_records"], out["disk_deleted"] = disk_deleted(_uri_path(layer))
    ff = fid_field(layer)
    out["fid_field"] = ff
    calc = AR.for_layer(layer)
    seen, ids = {}, []
    fi = layer.fields().indexOf(ff) if ff else -1
    req = QgsFeatureRequest()
    if fi >= 0:
        req.setSubsetOfAttributes([fi])
    else:
        req.setNoAttributes()
    for f in layer.getFeatures(req):
        ids.append(f.id())
        if fi >= 0:
            v = f.attributes()[fi]
            if QA.blank_value(v):
                out["fid_null"] += 1
            else:
                seen[v] = seen.get(v, 0) + 1
        if not out["poly"] or not f.hasGeometry() or f.geometry().isEmpty():
            continue
        g = f.geometry()
        total = calc.m2(g)
        if total < tiny_m2:
            out["tiny"].append((f.id(), total))
            continue
        parts = _parts(g)
        if len(parts) > 1:
            small = [calc.m2(QgsGeometry(p.clone())) for p in parts]
            bad = [a for a in small if a < tiny_m2]
            if bad and len(bad) < len(parts):
                out["tiny_parts"].append((f.id(), len(bad), sum(bad)))
    out["n"] = len(ids)
    out["fid_dup"] = sum(c - 1 for c in seen.values() if c > 1)
    ids.sort()
    out["gaps"] = sum(1 for a, b in zip(ids, ids[1:]) if b - a > 1) if ids else 0
    if out["pack"] == "tab" and ids and ids[0] != 1:
        out["gaps"] += 1
    return out


# ---------------------------------------------------------------- sửa (trong một lệnh hoàn tác)
def _drop_tiny_parts(g: QgsGeometry, calc, tiny_m2: float):
    parts = _parts(g)
    keep = [p for p in parts if calc.m2(QgsGeometry(p.clone())) >= tiny_m2]
    if not keep or len(keep) == len(parts):
        return None
    coll = g.constGet().createEmptyWithSameType()
    for p in keep:
        coll.addGeometry(p.clone())
    return QgsGeometry(coll)


def _order(layer, fids: list, how: str) -> list:
    if how != "pos":
        return sorted(fids)
    pos = {}
    for f in layer.getFeatures(QgsFeatureRequest().setFilterFids(fids).setNoAttributes()):
        if f.hasGeometry() and not f.geometry().isEmpty():
            c = f.geometry().pointOnSurface().asPoint()
            pos[f.id()] = (-round(c.y(), 1), round(c.x(), 1))        # bắc → nam, tây → đông
        else:
            pos[f.id()] = (float("inf"), float("inf"))
    return sorted(fids, key=lambda i: (pos.get(i, (float("inf"), float("inf"))), i))


def apply(layer, sc: dict, opts: dict) -> dict:
    """Thực hiện các mục đã chọn trên kết quả quét `sc`. opts: del_empty, del_nogeom, del_tiny, fix_parts (bool),
    fix_fid (bool), seq_field (tên trường hoặc ''), seq_order ('row' / 'pos'), seq_start (int). Lưu lớp ở cuối.
    Trả {'deleted': n, 'parts': n, 'fid': n, 'seq': n, 'backup': [đường dẫn], 'skipped': [(fid, lý do)], 'saved': bool,
    'errors': [..]}."""
    out = {"deleted": 0, "parts": 0, "fid": 0, "seq": 0, "backup": [], "skipped": [], "saved": False, "errors": []}
    if layer.isEditable() and layer.isModified():
        raise RuntimeError("lớp đang có thay đổi chưa lưu — lưu (hoặc bỏ) thay đổi trước khi dọn")
    tiny_m2 = float(sc.get("tiny_m2", TINY_M2))
    calc = AR.for_layer(layer)
    want_del = []
    if opts.get("del_empty"):
        want_del += [(i, "empty") for i in sc.get("empty", [])]
    if opts.get("del_nogeom"):
        want_del += [(i, "nogeom") for i in sc.get("nogeom", [])]
    if opts.get("del_tiny"):
        want_del += [(i, "tiny") for i, _a in sc.get("tiny", [])]
    # kiểm lại từng hàng ngay lúc xóa
    idx = QA.layer_row_fields(layer)
    dels = []
    for fid, kind in want_del:
        f = layer.getFeature(fid)
        if not f.isValid():
            out["skipped"].append((fid, "không còn trong lớp"))
            continue
        has_g = f.hasGeometry() and not f.geometry().isEmpty()
        if kind in ("empty", "nogeom") and has_g:
            out["skipped"].append((fid, "đã có hình sau lần quét — giữ lại"))
            continue
        if kind == "empty" and not QA.row_blank(f.attributes(), idx):
            out["skipped"].append((fid, "đã có dữ liệu sau lần quét — giữ lại"))
            continue
        if kind == "tiny" and has_g and calc.m2(f.geometry()) >= tiny_m2:
            out["skipped"].append((fid, "hình đã lớn hơn ngưỡng — giữ lại"))
            continue
        dels.append(f)
    fixes = []
    if opts.get("fix_parts"):
        for fid, _n, _a in sc.get("tiny_parts", []):
            f = layer.getFeature(fid)
            if f.isValid() and f.hasGeometry():
                ng = _drop_tiny_parts(f.geometry(), calc, tiny_m2)
                if ng is not None:
                    fixes.append((f, ng))
    # sao lưu trước khi sửa
    try:
        if dels:
            out["backup"].append(EG.backup_added(layer, dels, tag="hang_da_xoa", layer_name="hang_da_xoa"))
        if fixes:
            out["backup"].append(EG.backup_added(layer, [f for f, _g in fixes], tag="hinh_truoc_khi_go_vun",
                                                 layer_name="hinh_truoc_khi_go_vun"))
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"không sao lưu được, chưa xóa gì: {e}") from e
    flds = layer.fields()
    ff = sc.get("fid_field") if opts.get("fix_fid") else ""
    seq_f = opts.get("seq_field") or ""
    i_ff = flds.indexOf(ff) if ff else -1
    i_seq = flds.indexOf(seq_f) if seq_f else -1
    if not (dels or fixes or i_ff >= 0 or i_seq >= 0):
        return out
    started = False
    if not layer.isEditable():
        if not layer.startEditing():
            raise RuntimeError("lớp không cho sửa (chỉ đọc hoặc định dạng không ghi được)")
        started = True
    layer.beginEditCommand("Forest and Parcel Toolkit: dọn lớp (như Pack Table)")
    try:
        if dels and not layer.deleteFeatures([f.id() for f in dels]):
            raise RuntimeError("lớp không cho xóa đối tượng")
        out["deleted"] = len(dels)
        for f, ng in fixes:
            if layer.changeGeometry(f.id(), ng):
                out["parts"] += 1
        alive = sorted(layer.allFeatureIds())
        if i_ff >= 0:
            for k, fid in enumerate(alive, start=1):
                if layer.changeAttributeValue(fid, i_ff, k):
                    out["fid"] += 1
        if i_seq >= 0:
            fld = flds.at(i_seq)
            start = int(opts.get("seq_start", 1) or 1)
            for k, fid in enumerate(_order(layer, alive, opts.get("seq_order", "row")), start=start):
                v = k if fld.isNumeric() else str(k)
                if layer.changeAttributeValue(fid, i_seq, v):
                    out["seq"] += 1
        layer.endEditCommand()
    except Exception as e:  # noqa: BLE001
        layer.destroyEditCommand()
        if started:
            layer.rollBack()
        raise RuntimeError(f"dọn không xong, đã hoàn tác: {e}") from e
    if not layer.commitChanges(started):        # đang sửa từ trước thì giữ chế độ sửa
        out["errors"] = list(layer.commitErrors())
        layer.rollBack()
        return out
    out["saved"] = True
    return out


# ---------------------------------------------------------------- lô mới tự lấy số kế tiếp
def set_auto_next(layer, names: list) -> list:
    """Giá trị mặc định cho lô mới: lớn nhất hiện có + 1 (QGIS tự điền khi vẽ lô; lưu trong project)."""
    done = []
    for n in names:
        i = layer.fields().indexOf(n)
        if i < 0:
            continue
        f = layer.fields().at(i)
        expr = f'coalesce(maximum("{n}"), 0) + 1' if f.isNumeric() else \
            f'to_string(coalesce(maximum(to_int("{n}")), 0) + 1)'
        layer.setDefaultValueDefinition(i, QgsDefaultValue(expr, False))
        done.append(n)
    return done


# ---------------------------------------------------------------- ghi lại tệp: fid liên tục
def _bounds(layer) -> str:
    e = layer.extent()
    m = BOUNDS_MARGIN_DEG if layer.crs().isGeographic() else BOUNDS_MARGIN_M
    return f"BOUNDS={e.xMinimum() - m},{e.yMinimum() - m},{e.xMaximum() + m},{e.yMaximum() + m}"


def _files(path: str) -> list:
    """Các tệp của một bảng: TAB gồm .tab/.dat/.map/.id/.ind…, Shapefile gồm .shp/.shx/.dbf/.prj/.cpg/chỉ mục — tên
    đúng như trên đĩa, mỗi tệp một lần (Windows không phân biệt hoa / thường: “BD.TAB” và “bd.tab” là một tệp)."""
    low = path.lower()
    exts = TAB_EXT if low.endswith(".tab") else SHP_EXT if low.endswith(".shp") else None
    if exts is None:
        return [path] if os.path.exists(path) else []
    folder, stem = os.path.split(os.path.splitext(path)[0])
    want = {stem.lower() + e for e in exts}
    try:
        names = sorted(os.listdir(folder or "."))
    except OSError:
        return []
    return [os.path.join(folder, n) for n in names if n.lower() in want and os.path.isfile(os.path.join(folder, n))]


def table_files(path: str) -> list:
    """Các tệp của bảng chứa lớp (đường dẫn .tab / .shp / tệp khác) — dùng để hỏi chương trình nào đang mở bảng."""
    return _files(path)


# ---------------------------------------------------------------- 4.6.3: hàng đã xóa còn trong tệp, chương trình giữ tệp
def disk_deleted(path: str) -> tuple:
    """(số bản ghi trong tệp, số hàng đã đánh dấu xóa chưa đóng gói) của bảng TAB / Shapefile; khác: (None, None).
    MapInfo hiện các hàng đánh dấu xóa thành vạch xám trong cửa sổ Browser cho tới khi bảng được Pack."""
    low = (path or "").lower()
    want = ".dat" if low.endswith(".tab") else ".dbf" if low.endswith(".shp") else ""
    if not want:
        return None, None
    db = next((f for f in _files(path) if f.lower().endswith(want)), "")
    return FS.dbase_counts(db) if db else (None, None)


def lock_holders(paths: list, wait_s: float = 0.0) -> list:
    """Windows: [(mã tiến trình, tên chương trình)] các chương trình KHÁC (không tính QGIS này) đang mở một trong các tệp
    `paths` — hỏi Windows qua Restart Manager (rstrtmgr.dll), không mở / khóa tệp. wait_s > 0: hỏi lại trong khoảng đó
    để bỏ qua chương trình chỉ mở tệp thoáng qua (bộ quét virus, lập chỉ mục). Máy khác Windows hoặc không hỏi được: []."""
    files = [os.path.abspath(p) for p in (paths or []) if p and os.path.exists(p)]
    if not files:
        return []
    t_end = time.monotonic() + max(0.0, wait_s)
    while True:
        got = FS.holders(files)
        if not got or time.monotonic() >= t_end:
            return got
        _pump(0.3)


holders_text = FS.holders_text


def _new_name(path: str, tag: str) -> str:
    base, ext = os.path.splitext(path)
    ext = ext.lower()                  # GDAL ghi tệp MapInfo mới với phần mở rộng chữ thường (.tab/.dat/.map/.id)
    out = f"{base}_{tag}{ext}"
    k = 2
    while os.path.exists(out):
        out = f"{base}_{tag}{k}{ext}"
        k += 1
    return out


def _shp_encoding(src: str) -> list:
    """Bảng mã cho Shapefile ghi lại: giữ như tệp gốc (.cpg, không có thì mã LDID trong đầu .dbf)."""
    base = os.path.splitext(src)[0]
    for f in _files(src):
        if f.lower().endswith(".cpg"):
            try:
                with open(f, "rb") as fh:
                    v = fh.read(64).decode("ascii", "ignore").strip()
                if v:
                    return [f"ENCODING={v}"]
            except OSError as e:
                _log_note("core.pack:_shp_encoding", e)
    db = next((f for f in _files(src) if f.lower().endswith(".dbf")), base + ".dbf")
    try:
        with open(db, "rb") as fh:
            head = fh.read(32)
        if len(head) > 29 and head[29]:
            return [f"ENCODING=LDID/{head[29]}"]
    except OSError as e:
        _log_note("core.pack:_shp_encoding", e)
    return []


def _translate(src: str, dst: str, kind: str, layer) -> None:
    from osgeo import gdal

    from .gdalnp import use_exceptions

    use_exceptions()  # hàm UseExceptions của gdal nạp gdal_array từ GDAL 3.7 (NumPy 2 → hộp lỗi)
    if kind == "tab":
        enc = CHARSET_ENC[(tab_header(src)["charset"] or "").lower()]
        o = gdal.VectorTranslateOptions(format="MapInfo File", layerCreationOptions=[f"ENCODING={enc}", _bounds(layer)])
        res = gdal.VectorTranslate(dst, src, options=o)
    elif kind == "shp":
        o = gdal.VectorTranslateOptions(format="ESRI Shapefile", layerCreationOptions=_shp_encoding(src))
        res = gdal.VectorTranslate(dst, src, options=o)
    else:
        sub = sublayer(layer)
        o = gdal.VectorTranslateOptions(format="GPKG", layers=[sub] if sub else None)
        res = gdal.VectorTranslate(dst, src, options=o)
    if res is None:
        raise RuntimeError("GDAL không ghi được tệp mới")
    res = None
    if kind == "tab":
        _keep_charset(src, dst)


def _keep_charset(src: str, dst: str) -> bool:
    """GDAL cũ (đo được: GDAL 3.8) không ghi được bảng mã MapInfo “UTF-8” (MapInfo 15.2+): tệp mới thành “Neutral” dù
    các byte chữ chép nguyên. Ghi lại đúng dòng !version / !charset / Charset "…" của tệp gốc để MapInfo vẫn đọc đúng
    bảng mã. True nếu đã sửa."""
    try:
        with open(src, "rb") as fh:
            old = fh.read(8192)
        new_tab = next((f for f in _files(dst) if f.lower().endswith(".tab")), dst)
        with open(new_tab, "rb") as fh:
            new = fh.read()
    except OSError as e:
        _log_note("core.pack:_keep_charset", e)
        return False
    m_cs = re.search(rb"!charset\s+(\S+)", old, re.I)
    m_new = re.search(rb"!charset\s+(\S+)", new, re.I)
    if not m_cs or not m_new or m_cs.group(1).lower() == m_new.group(1).lower():
        return False
    cs = m_cs.group(1)
    fixed = re.sub(rb"(!charset\s+)\S+", lambda m: m.group(1) + cs, new, count=1, flags=re.I)
    fixed = re.sub(rb'(\bCharset\s+")[^"]*(")', lambda m: m.group(1) + cs + m.group(2), fixed, count=1)
    m_ver = re.search(rb"!version\s+(\d+)", old, re.I)
    if m_ver:
        fixed = re.sub(rb"(!version\s+)\d+", lambda m: m.group(1) + m_ver.group(1), fixed, count=1, flags=re.I)
    try:
        with open(new_tab, "wb") as fh:
            fh.write(fixed)
    except OSError as e:
        _log_note("core.pack:_keep_charset", e)
        return False
    return True


def _count(layer) -> int:
    req = QgsFeatureRequest().setNoAttributes().setFlags(QgsFeatureRequest.Flag.NoGeometry)
    return sum(1 for _f in layer.getFeatures(req))


def _verify(old, new, enc: str) -> str:
    """'' nếu tệp mới khớp từng hàng (theo thứ tự): số hàng, giá trị mọi trường (trừ khóa), hình lệch ≤ 1 mm."""
    if enc and new.dataProvider().encoding() != enc:
        new.setProviderEncoding(enc)
    n_old, n_new = _count(old), _count(new)       # đếm thật: Shapefile còn hàng đánh dấu xóa thì số đếm nhanh tính cả
    if n_new != n_old:
        return f"số hàng khác nhau ({n_old} → {n_new})"
    pk, derived = QA.key_fields(old)
    names = [f.name() for f in old.fields() if f.name() not in pk and f.name() not in derived]
    new_names = set(new.fields().names())
    miss = [n for n in names if n not in new_names]
    if miss:
        return "tệp mới thiếu trường: " + ", ".join(miss[:5])
    tol = GEOM_TOL_M if not old.crs().isGeographic() else GEOM_TOL_M / 111000.0
    it_old = old.getFeatures(QgsFeatureRequest().addOrderBy("$id"))
    it_new = new.getFeatures(QgsFeatureRequest().addOrderBy("$id"))
    for k, (a, b) in enumerate(zip(it_old, it_new)):
        for n in names:
            va, vb = a[n], b[n]
            if QA.blank_value(va) and QA.blank_value(vb):
                continue
            if va != vb:
                try:
                    if abs(float(va) - float(vb)) <= 1e-9 * max(1.0, abs(float(va))):
                        continue
                except (TypeError, ValueError):
                    pass
                return f"hàng {k + 1}, trường {n}: “{va}” → “{vb}”"
        ga, gb = a.geometry(), b.geometry()
        if ga.isEmpty() != gb.isEmpty():
            return f"hàng {k + 1}: hình rỗng khác nhau"
        if not ga.isEmpty() and not ga.equals(gb):
            va_ = list(ga.vertices())
            vb_ = list(gb.vertices())
            if len(va_) != len(vb_):
                return f"hàng {k + 1}: số đỉnh khác nhau ({len(va_)} → {len(vb_)})"
            d = max((max(abs(p.x() - q.x()), abs(p.y() - q.y())) for p, q in zip(va_, vb_)), default=0.0)
            if d > tol:
                return f"hàng {k + 1}: hình lệch {d:.4f} (quá 1 mm)"
    return ""


def _switch(layers: list, path: str, sub: str = "") -> None:
    from qgis.core import QgsDataProvider

    uri = path if not sub else f"{path}|layername={sub}"
    for lyr in layers:
        lyr.setDataSource(uri, lyr.name(), "ogr", QgsDataProvider.ProviderOptions())


def _switch_back(uris: list) -> None:
    """Đưa từng lớp về đúng chuỗi nguồn cũ (giữ chữ hoa / thường, phần |layername=… nếu có)."""
    from qgis.core import QgsDataProvider

    for lyr, uri, prov in uris:
        lyr.setDataSource(uri, lyr.name(), prov, QgsDataProvider.ProviderOptions())


def _uri_path(layer) -> str:
    """Đường dẫn tệp như lớp đang lưu (đúng chữ hoa / thường) — source_path() đã chuẩn hóa để so sánh."""
    try:
        parts = QgsProviderRegistry.instance().decodeUri(layer.providerType(), layer.source()) or {}
        p = str(parts.get("path") or "")
        if p and os.path.isfile(p):
            return p
    except Exception as e:  # noqa: BLE001
        _log_note("core.pack:_uri_path", e)
    return source_path(layer)


def _swap_plan(src: str, dst: str) -> tuple:
    """([(tệp mới, tên tệp gốc)], [tệp gốc thừa]). Tên tệp gốc lấy đúng như trên đĩa; phần mở rộng tệp mới không có ở
    tệp gốc thì đặt theo tên tệp .tab gốc. Tệp gốc thừa (thường là chỉ mục .ind — tệp .tab mới không khai báo chỉ mục)
    bỏ đi sau khi thay."""
    old = {}
    for f in _files(src):
        old.setdefault(os.path.splitext(f)[1].lower(), f)
    base = os.path.splitext(old.get(".tab") or src)[0]
    pairs, seen = [], set()
    for f in _files(dst):
        e = os.path.splitext(f)[1].lower()
        seen.add(e)
        pairs.append((f, old.get(e) or base + os.path.splitext(f)[1]))
    stale = [f for e, f in old.items() if e not in seen]
    return pairs, stale


def _restore(done: list, copies: dict) -> list:
    """Trả lại tệp gốc sau khi thay dở: tệp mới về tên …_pack, nội dung gốc chép từ bản sao (qua tệp tạm, đổi tên một
    lần — không để tệp gốc dở dang). Trả danh sách lỗi."""
    import shutil

    errs = []
    for a, b, existed in reversed(done):
        try:
            os.replace(b, a)
            if existed:
                tmp = b + ".td_tmp"
                shutil.copyfile(copies[b], tmp)
                os.replace(tmp, b)
        except (OSError, KeyError) as e:
            errs.append(f"{os.path.basename(b)}: {e}")
            _log_note("core.pack:_restore", e)
    return errs


def _drop_folder(folder: str, wait_s: float = 1.0) -> bool:
    """Xóa thư mục bản sao tạm (dùng khi không thay được tệp gốc). Lớp vừa nhả tệp — chờ một chút nếu còn bị giữ."""
    t_end = time.monotonic() + wait_s
    while True:
        try:
            for n in os.listdir(folder):
                os.remove(os.path.join(folder, n))
            os.rmdir(folder)
            return True
        except FileNotFoundError:
            return True
        except OSError as e:
            if time.monotonic() > t_end:
                _log_note("core.pack:_drop_folder", e)
                return False
            _pump(0.2)


def pack_file(layer, project=None, try_replace: bool = True, wait_s: float | None = None) -> dict:
    """Ghi lại tệp để fid liên tục 1..N và bỏ hẳn các hàng đã đánh dấu xóa (như Pack Both Types of Data). Lớp phải đã lưu.
    Trả {'kind', 'path': tệp lớp đang dùng, 'replaced': đã thay tệp gốc tại chỗ, 'kept': không thay được — lớp ở lại
    tệp gốc (đã dọn, fid chưa liền), 'old': thư mục giữ bản tệp gốc cũ, 'n', 'why', 'holders': [(pid, tên)] chương
    trình khác đang mở bảng (Windows), 'disk': (số bản ghi, số hàng đánh dấu xóa) của tệp lớp đang dùng sau cùng}."""
    out = {"kind": "", "path": "", "replaced": False, "kept": False, "old": "", "n": 0, "why": "", "holders": [],
           "locked": False, "disk": (None, None)}
    wait_s = REPLACE_WAIT_S if wait_s is None else float(wait_s)
    kind, why = pack_support(layer)
    out["kind"] = kind
    if kind == "":
        out["why"] = why
        return out
    src = _uri_path(layer)
    if kind == "shp":
        n_rec, n_del = disk_deleted(src)
        out["disk"] = (n_rec, n_del)
        if not n_del:
            out["why"] = "Shapefile: QGIS đã tự đóng gói khi lưu — tệp không còn hàng đã xóa"
            return out
    if layer.isEditable():
        if layer.isModified():
            raise RuntimeError("lớp còn thay đổi chưa lưu")
        layer.rollBack()
    if kind in ("tab", "shp") and try_replace:
        held = lock_holders(_files(src), wait_s=1.5)
        if held:                                    # MapInfo đang mở bảng → không ghi gì, báo đóng bảng
            out.update(path=src, kept=True, holders=held, locked=True, disk=disk_deleted(src),
                       why=f"{holders_text(held)} đang mở bảng này nên chưa thay được tệp — đóng bảng trong "
                           f"{holders_text(held)} rồi bấm Thử lại (hoặc Dọn lại)")
            return out
    sub = sublayer(layer) if kind == "gpkg" else ""
    dst = _new_name(src, "pack")
    _translate(src, dst, kind, layer)
    new = QgsVectorLayer(dst if not sub else f"{dst}|layername={sub}", "kiem", "ogr")
    if not new.isValid():
        del new
        _remove_files(dst)
        raise RuntimeError("tệp mới không mở được")
    bad = _verify(layer, new, layer.dataProvider().encoding())
    n = new.featureCount()
    try:                                       # đóng cả kết nối đọc nhàn rỗi (không thì QGIS giữ tệp thêm 1 phút)
        new.dataProvider().reloadData()
    except Exception as e:  # noqa: BLE001
        _log_note("core.pack:pack_file:release", e)
    del new                                    # đóng tệp mới: sau đây chưa lớp nào mở nó
    if bad:
        _remove_files(dst)
        raise RuntimeError(f"tệp mới không khớp tệp gốc ({bad}) — giữ nguyên tệp gốc")
    out["n"] = n
    layers = [layer] + EG.same_source_layers(layer, project)
    if kind not in ("tab", "shp") or not try_replace:
        _switch(layers, dst, sub)
        out.update(path=dst, old=src)
        return out
    _replace_tab(layers, src, dst, out, wait_s)
    out["disk"] = disk_deleted(out["path"]) if out.get("path") else (None, None)
    if out.get("replaced") and out["disk"][1]:     # đã thay mà tệp vẫn còn hàng đánh dấu xóa: không báo “đã dọn”
        out["why"] = (f"tệp vẫn còn {out['disk'][1]} hàng đánh dấu xóa sau khi ghi lại — MapInfo sẽ còn thấy vạch xám")
    if out.get("kept") and not out.get("holders"):
        out["holders"] = lock_holders(_files(src))
        if out["holders"]:
            out["why"] = (f"{holders_text(out['holders'])} đang mở bảng này nên chưa thay được tệp — đóng bảng trong "
                          f"{holders_text(out['holders'])} rồi bấm Thử lại (hoặc Dọn lại)")
    return out


def _replace_tab(layers: list, src: str, dst: str, out: dict, wait_s: float) -> dict:
    """Thay tệp TAB / Shapefile gốc tại chỗ như MapInfo (tên tệp giữ nguyên, project không đổi).

    Windows không cho đổi tên hay xóa tệp đang mở: GDAL mở tệp với FILE_SHARE_READ | FILE_SHARE_WRITE, không có
    FILE_SHARE_DELETE. Vì vậy không bao giờ đổi tên tệp một lớp đang mở:
    1) chép tệp gốc vào thư mục sao lưu (đọc tệp đang mở thì được);
    2) mọi lớp đọc tệp này chuyển sang bản chép → QGIS nhả tệp gốc;
    3) đổi tên từng tệp mới (…_pack, chưa ai mở) đè lên tên tệp gốc — mỗi tệp đổi một lần, không có tệp dở dang;
    4) bỏ tệp gốc thừa (.ind), các lớp về đúng nguồn cũ.
    Không thay được (MapInfo đang mở bảng…) → trả lại tệp gốc, các lớp về tệp gốc (đã dọn, fid chưa liền), xóa tệp mới
    và bản chép tạm."""
    import shutil

    uris = [(lyr, lyr.source(), lyr.providerType()) for lyr in layers]
    stem = EG._safe_name(os.path.basename(os.path.splitext(src)[0]))
    folder = os.path.join(EG.backup_dir(layers[0]) or os.path.dirname(src),
                          f"{stem}_truoc_khi_don_{time.strftime('%Y%m%d_%H%M%S')}")
    copies = {}

    def give_up(reason: str) -> dict:
        _remove_files(dst)
        _drop_folder(folder)
        out.update(path=src, kept=True, old="", n=0,
                   why=f"không thay được tệp gốc ({reason}) — lớp vẫn dùng tệp gốc (đã dọn), fid chưa liền 1..N. "
                       "Đóng bảng này trong MapInfo / chương trình khác rồi bấm Dọn lại")
        return out

    try:
        os.makedirs(folder, exist_ok=True)
        for f in _files(src):
            tgt = os.path.join(folder, os.path.basename(f))
            shutil.copy2(f, tgt)
            copies[f] = tgt
    except OSError as e:
        return give_up(f"không chép được tệp gốc: {e.strerror or e}")
    main_ext = os.path.splitext(src)[1].lower()                  # .tab hoặc .shp
    bak_tab = next((t for t in copies.values() if t.lower().endswith(main_ext)), "")
    if not bak_tab:
        return give_up(f"không thấy tệp {main_ext} gốc")
    for lyr in layers:                  # QGIS đóng kết nối đọc nhàn rỗi (vẽ, bảng thuộc tính) — không thì giữ tệp
        try:
            if lyr.isValid() and lyr.dataProvider() is not None:
                lyr.dataProvider().reloadData()
        except Exception as e:  # noqa: BLE001
            _log_note("core.pack:_replace_tab:release", e)
    _switch(layers, bak_tab)
    if not all(lyr.isValid() for lyr in layers):
        _switch_back(uris)
        return give_up("bản chép tệp gốc không mở được")
    pairs, stale = _swap_plan(src, dst)
    t_end = time.monotonic() + wait_s
    while True:
        done = []
        try:
            for a, b in pairs:
                existed = os.path.exists(b)
                os.replace(a, b)
                done.append((a, b, existed))
            break
        except OSError as e:
            errs = _restore(done, copies)
            if errs:
                # không trả lại được tệp gốc: để các lớp ở bản chép (nguyên vẹn), báo rõ để chép trả bằng tay
                out.update(path=bak_tab, kept=False, old=folder, n=0,
                           why=f"không thay được tệp gốc ({e.strerror or e}) và chưa trả lại được ({'; '.join(errs[:2])}"
                               f"). Lớp đang dùng bản chép nguyên vẹn của tệp gốc trong {folder}")
                return out
            if time.monotonic() > t_end:
                _switch_back(uris)
                out["locked"] = True                  # bị giữ tệp (không phải lỗi khác) — Thử lại có ích
                return give_up(f"tệp đang mở ở chương trình khác — {e.strerror or e}")
            _pump(0.3)
    for f in stale:
        try:
            os.remove(f)
        except OSError as e:
            _log_note("core.pack:_replace_tab:stale", e)
    _switch_back(uris)
    out.update(path=src, replaced=True, old=folder)
    return out


def _pump(sec: float):
    from qgis.PyQt.QtCore import QCoreApplication

    t = time.monotonic() + sec
    while time.monotonic() < t:
        QCoreApplication.processEvents()
        time.sleep(0.02)


def _remove_files(path: str):
    for f in _files(path):
        try:
            os.remove(f)
        except OSError as e:
            _log_note("core.pack:_remove_files", e)
