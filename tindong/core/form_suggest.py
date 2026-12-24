"""Gợi ý điền thuộc tính: lõi xếp hạng gợi ý cho từng trường của biểu mẫu — không có widget.

Nguồn gợi ý (theo độ tin cậy):
- calc     tính từ hình: diện tích (theo chính sách diện tích chung 2.0.0, đơn vị và số lẻ theo dữ liệu đã có), tọa độ tâm
           lô (trục và đơn vị theo giá trị đã có), chu vi;
- admin    ranh xã / tỉnh 2025 kèm plugin (tâm lô nằm trong xã nào);
- overlay  lớp khác đang mở có cùng vai trò trường (ranh tiểu khu / khoảnh, bản đồ hiện trạng, thửa…): lô nằm ≥ 90% trong
           một vùng thì chắc chắn;
- next     số lô tiếp theo trong khoảnh (theo Đánh số lô: giữ mã đã có, số tiếp theo số lớn nhất);
- owner    trường cá nhân (CCCD, năm sinh, SĐT, vợ / chồng…) theo CHỦ đang ghi trong biểu mẫu — không liệt kê CCCD của
           người khác;
- neighbor lô bên cạnh (chạm trước, gần sau);
- code     danh mục mã của Sổ tay kiểm kê rừng (core/codes.py);
- freq     giá trị hay dùng trong lớp (gộp cách viết, TCVN3 hiện Unicode nhưng ghi đúng bảng mã của trường);
- last     lần nhập trước (trong phiên QGIS);
- now      năm nay / hôm nay; common: tên loài hay gặp (chỉ khi lớp chưa có dữ liệu loài).
“Điền chắc chắn” chỉ điền ô đang trống bằng gợi ý từ 0,85 điểm trở lên.
Dữ liệu cá nhân: không đưa giá trị lên thông báo; nhãn trong menu che CCCD / SĐT (…7890).
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass

from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeatureRequest, QgsGeometry, QgsProject,
                       QgsRectangle, QgsSpatialIndex, QgsVectorLayerFeatureSource)

from . import area as AR
from . import codes as CD
from . import fingerprint as FP
from . import layer_ident as LI
from . import lotnum as LN
from . import vnenc as V
from . import vnsort as VS
from .log import note as _log_note
from .form_suggest_sugs import (  # noqa: F401 — 4.0.0: tách tệp, giữ tên cũ
    _plain,
    blank,
    CERTAIN,
    COMMON_SPECIES,
    CONST_CERTAIN_NAMES,
    CONST_CERTAIN_ROLES,
    Ctx,
    display,
    FieldInfo,
    mask,
    MASK_KINDS,
    MEASURE_ROLES,
    NB_CERTAIN,
    NO_COPY_ROLES,
    OVERLAY_CERTAIN,
    OVERLAY_ROLES,
    PERSON_KINDS,
    Sug,
    SuggestMixin,
    union_of,
)

SOURCE_NAMES = {"calc": "tính từ hình", "admin": "ranh xã 2025", "overlay": "lớp khác", "next": "số tiếp theo",
                "owner": "theo chủ", "neighbor": "lô bên cạnh", "rel": "theo ô đã điền", "const": "mọi lô như nhau",
                "code": "danh mục",
                "legend": "chú giải của lớp", "freq": "hay dùng", "last": "lần trước", "now": "hiện tại",
                "common": "hay gặp"}
# menu ▾ của ô: gợi ý theo ngữ cảnh lên đầu (theo độ tin cậy), các giá trị xếp từ nhỏ đến lớn / A → Z
SMART_SOURCES = frozenset({"calc", "admin", "overlay", "next", "owner", "neighbor", "rel", "const", "last"})
SORT_MODES = {"value": "Từ nhỏ đến lớn (A → Z)", "score": "Hay dùng trước (theo độ tin cậy)"}
TOP_MAX, LIST_MAX, SCORE_MAX = 4, 24, 14


def value_key(v):
    """Khóa so khớp một giá trị với Assist.stats (cùng cách gộp chữ của suggestions())."""
    return _plain(v) if isinstance(v, str) else v


def menu_order(sugs: list, mode: str = "value", counts: dict | None = None, top_max: int = TOP_MAX,
               list_max: int = LIST_MAX) -> tuple:
    """(phần đầu, danh sách) để hiện trong menu ▾ của một ô (bạn yêu cầu 4.0.2: gợi ý dạng số xếp từ nhỏ đến lớn,
    chữ từ A đến Z).

    mode "score":  — ([], tối đa SCORE_MAX gợi ý theo độ tin cậy).
    mode "value": phần đầu = tối đa `top_max` gợi ý theo ngữ cảnh (tính từ hình, ranh xã, lớp khác, số lô tiếp theo,
    theo chủ, lô bên cạnh, theo ô đã điền, mọi lô như nhau, lần trước) theo độ tin cậy; danh sách = các giá trị (hay
    dùng, danh mục, chú giải, năm nay / hiện tại…, cả gợi ý theo ngữ cảnh mà lớp đã có giá trị đó — để dãy xếp đủ, không
    hụt số nào) xếp theo core/vnsort.value_key: số từ nhỏ đến lớn, ngày cũ → mới, chữ A → Z kiểu tiếng Việt.
    counts: {value_key(giá trị): số lô} từ Assist.stats."""
    sugs = list(sugs or [])
    if mode != "value":
        return [], sugs[:SCORE_MAX]
    counts = counts or {}
    top = [s for s in sugs if s.per is not None or s.source in SMART_SOURCES][:max(0, top_max)]
    in_top = {id(s) for s in top}
    vals = []
    for s in sugs:
        if s.per is not None:
            continue
        if id(s) in in_top and value_key(s.value) not in counts:
            continue      # giá trị mới (VD diện tích tính từ hình) chưa có trong lớp: chỉ ở phần đầu
        vals.append(s)
        if len(vals) >= list_max:
            break
    vals.sort(key=lambda s: VS.value_key(s.value, s.label))
    return top, vals


def all_values_sorted(rows: list, mode: str = "value") -> list:
    """Hộp “Tìm trong N giá trị đã có…”: [(nhãn, giá trị gốc, số lô)] — "value": từ nhỏ đến lớn / A → Z; "score":
    nhiều lô trước ()."""
    rows = list(rows or [])
    if mode == "value":
        rows.sort(key=lambda r: VS.value_key(r[1], r[0]))
    return rows


# nhóm trường để chép từ lô khác
GROUP_NAMES = {"vitri": "Vị trí (tiểu khu, khoảnh, xã, thôn…)", "lo": "Lô rừng (loài cây, năm trồng, trạng thái…)",
               "chu": "Chủ rừng / chủ hộ", "thua": "Thửa đất / giấy chứng nhận", "khac": "Trường khác"}
ROLE_GROUP = {
    "tk": "vitri", "k": "vitri", "commune": "vitri", "district": "vitri", "province": "vitri", "village": "vitri",
    "place": "vitri",
    "species": "lo", "year": "lo", "month": "lo", "landuse": "lo", "status": "lo", "origin": "lo", "plant_origin": "lo",
    "purpose": "lo", "canopy": "lo", "age": "lo", "age_class": "lo", "volume": "lo", "d13": "lo", "hvn": "lo",
    "owner": "chu", "owner_code": "chu", "owner_type": "chu", "idno": "chu", "birth": "chu", "member": "chu",
    "fsc_year": "chu", "contract": "chu", "tenure": "chu", "dispute": "chu",
    "sheet": "thua", "parcel": "thua", "area_doc": "thua",
}
MAX_READ = 60000
MAX_DEP_ROWS = 20000      # số hàng dùng để học quan hệ giữa các trường
# lớp đổi (sửa một ô, áp sửa nhiều lô…) không đọc lại toàn bộ lớp ngay — gợi ý chỉ là tham khảo, thống kê cũ vẫn
# dùng được. Đọc lại sớm nhất sau REBUILD_MIN_S giây; lớp lớn (đọc lâu) thì thưa hơn: 40 × thời gian đọc, tối đa 5 phút.
# Đổi cấu trúc trường / nguồn dữ liệu thì đọc lại ngay (chỉ số trường cũ không còn đúng).
REBUILD_MIN_S = 20.0
REBUILD_MAX_S = 300.0
_BL = object()            # ô trống trong cột học quan hệ
# thống kê do giao diện dùng (Assist.ui_async, ui/form_assist đặt) của lớp lớn hơn BG_MIN_CELLS ô (hàng × trường;
# ~0,15 giây đọc) thì đọc ở luồng nền, không chặn QGIS. Lớp nhỏ và nơi gọi khác (kiểm thử, Kiểm tra plugin) đọc như cũ.
BG_MIN_CELLS = int(os.environ.get("TINDONG_FS_BG_MIN_CELLS", "25000"))   # biến môi trường: chỉ để kiểm thử luồng nền
BG_YIELD_ROWS = 400       # luồng nền nhường luồng chính sau từng ấy hàng
BG_DEP_S = 6.0            # luồng nền tính sẵn quan hệ giữa các trường tối đa từng ấy giây
MAX_SPATIAL = 300000
LOCAL_PROVIDERS = ("ogr", "memory", "spatialite", "postgres", "delimitedtext", "gpx", "mssql", "oracle", "virtual")


@dataclass
class Nb:
    fid: int
    dist: float
    touch: bool
    attrs: dict
    label: str


def _decimals(vals: list) -> int:
    """Số chữ số lẻ hay dùng của trường số thực; -1 khi chưa thấy giá trị có phần lẻ (để dùng độ chính xác / mặc định)."""
    c = Counter()
    for v in vals:
        if isinstance(v, float) and v == v:
            t = repr(v)
            c[len(t.split(".")[1].rstrip("0")) if "." in t and "e" not in t else 0] += 1
    frac = {k: n for k, n in c.items() if k > 0}
    if not frac:
        return -1
    tot = sum(frac.values())
    return min(6, max(k for k, n in frac.items() if n >= 0.2 * tot))


def _kind_of(fld) -> str:
    t = fld.typeName().lower()
    if fld.isNumeric():
        return "int" if any(x in t for x in ("int", "long")) or (fld.precision() == 0 and "real" not in t and
                                                                  "double" not in t and "float" not in t) else "real"
    if "date" in t or "time" in t:
        return "date"
    if "bool" in t:
        return "bool"
    return "text"


# ---------------------------------------------------------------- chỉ mục không gian có bộ nhớ đệm
class SpatialCache:
    """QgsSpatialIndex của dữ liệu ĐÃ LƯU (provider) + phần đang sửa trong bộ đệm của lớp. Dựng lại sau khi lưu."""

    def __init__(self, layer):
        self.layer = layer
        self.idx = None
        self.n = 0
        self.ms = 0
        self._hooked = False

    def _hook(self):
        if self._hooked:
            return
        self._hooked = True
        for sig in ("afterCommitChanges", "dataSourceChanged", "dataChanged"):
            try:
                getattr(self.layer, sig).connect(self.reset)
            except (AttributeError, TypeError, RuntimeError):
                pass

    def reset(self, *_a):
        self.idx = None

    def unhook(self):
        if not self._hooked:
            return
        for sig in ("afterCommitChanges", "dataSourceChanged", "dataChanged"):
            try:
                getattr(self.layer, sig).disconnect(self.reset)
            except (AttributeError, TypeError, RuntimeError):
                pass
        self._hooked = False

    def ensure(self):
        if self.idx is not None:
            return self.idx
        self._hook()
        t0 = time.monotonic()
        req = QgsFeatureRequest().setNoAttributes()
        self.idx = QgsSpatialIndex(self.layer.dataProvider().getFeatures(req), None,
                                   QgsSpatialIndex.Flag.FlagStoreFeatureGeometries)
        self.ms = int((time.monotonic() - t0) * 1000)
        return self.idx

    def candidates(self, rect: QgsRectangle) -> dict:
        """{fid: hình} giao khung (đã tính phần đang sửa: lô mới, lô xóa, lô đổi hình)."""
        idx = self.ensure()
        out = {}
        eb = self.layer.editBuffer() if self.layer.isEditable() else None
        deleted = set(eb.deletedFeatureIds()) if eb is not None else set()
        changed = eb.changedGeometries() if eb is not None else {}
        for fid in idx.intersects(rect):
            if fid in deleted:
                continue
            g = changed.get(fid)
            g = QgsGeometry(g) if g is not None else idx.geometry(fid)
            if g is not None and not g.isEmpty() and g.boundingBox().intersects(rect):
                out[fid] = g
        if eb is not None:
            for fid, g in changed.items():
                if fid not in out and fid not in deleted and g is not None and g.boundingBox().intersects(rect):
                    out[fid] = QgsGeometry(g)
            for fid, f in eb.addedFeatures().items():
                g = f.geometry()
                if f.hasGeometry() and not g.isEmpty() and g.boundingBox().intersects(rect):
                    out[fid] = QgsGeometry(g)
        return out


# ---------------------------------------------------------------- bộ gợi ý của một lớp
def dep_value(groups: dict, colb: list) -> float:
    """Độ chặt A → B từ chỉ mục ngược của A (giá trị → các hàng) và cột B — xem Assist.dep."""
    val = 0.0
    tot = good = both = 0
    for rows in groups.values():
        c = Counter(colb[r] for r in rows if r < len(colb) and colb[r] is not _BL)
        n = sum(c.values())
        both += n
        if n < 2:
            continue
        tot += n
        good += c.most_common(1)[0][1]
    if tot >= 10 and tot >= 0.3 * both:
        val = good / tot
    return val


class Assist(SuggestMixin):
    def __init__(self, layer, admin=None, overlays=None):
        self.layer = layer
        self.admin = admin                 # AdminIndex đã sẵn sàng (hoặc None)
        self.overlays = overlays           # hàm trả [lớp khác] (hoặc None)
        self.idn = None
        self.fields: dict = {}
        self.stats: dict = {}              # tên → [(khóa, giá trị gốc, số lần)] giảm dần
        self.nonblank: dict = {}
        self.owners: dict = {}             # khóa tên chủ → [(fid, {trường: giá trị})]
        self.lots: dict = {}               # (nhóm tk, k) → [mã lô]
        self.last: dict = {}               # lần nhập trước
        self.dirty = True
        self.struct_dirty = True           # đổi trường / nguồn → phải đọc lại ngay
        self.gen = 0
        self.built = 0.0
        self.build_ms = 0
        self.builds = 0
        self.spatial = SpatialCache(layer)
        self._ov_cache: dict = {}
        self._hooked = False
        self._bg = None                    # luồng nền đang đọc lớp
        self._bg_done = None
        self._bg_stop = False
        self._hook()

    # ---- theo dõi thay đổi
    _DATA_SIGS = ("attributeValueChanged", "featureAdded", "featuresDeleted", "afterCommitChanges", "afterRollBack")
    _STRUCT_SIGS = ("updatedFields", "dataSourceChanged")

    def _hook(self):
        if self._hooked:
            return
        self._hooked = True
        for sigs, slot in ((self._DATA_SIGS, self.mark), (self._STRUCT_SIGS, self.mark_struct)):
            for sig in sigs:
                try:
                    getattr(self.layer, sig).connect(slot)
                except (AttributeError, TypeError, RuntimeError):
                    pass

    def unhook(self):
        if self._hooked:
            for sigs, slot in ((self._DATA_SIGS, self.mark), (self._STRUCT_SIGS, self.mark_struct)):
                for sig in sigs:
                    try:
                        getattr(self.layer, sig).disconnect(slot)
                    except (AttributeError, TypeError, RuntimeError):
                        pass
            self._hooked = False
        self.cancel_bg()
        self.spatial.unhook()
        for c in self._ov_cache.values():
            c.unhook()
        self._ov_cache = {}

    def mark(self, *_a):
        self.dirty = True
        self.gen = getattr(self, "gen", 0) + 1      # biểu mẫu sửa nhiều lô biết khi nào cần tính lại

    def mark_struct(self, *_a):
        self.struct_dirty = True
        self.mark()

    def rebuild_wait(self) -> float:
        """Số giây tối thiểu giữa hai lần đọc lại cả lớp khi lớp chỉ đổi dữ liệu."""
        return min(REBUILD_MAX_S, max(REBUILD_MIN_S, self.build_ms / 1000.0 * 40))

    # ---- dựng thống kê
    def ensure(self, force: bool = False):
        self.poll()
        if not self.dirty and self.fields:
            return
        if self.fields and not force and not getattr(self, "struct_dirty", False):
            if time.monotonic() - self.built < self.rebuild_wait() or self.bg_alive():
                return              # dùng thống kê đã có — không đọc lại cả lớp sau mỗi lần sửa
            if self._async_ok():    # đến hạn đọc lại — đọc ở luồng nền, thống kê cũ vẫn dùng trong lúc chờ
                self.ensure_async()
                return
        if self.bg_alive():         # đang đọc ở luồng nền mà cần ngay (lần đầu / đổi cấu trúc): chờ nó xong
            self._bg.join()
            if self.poll() and not self.dirty and not getattr(self, "struct_dirty", False):
                return
        job = self._prepare()
        res = self._scan(job, self.layer.getFeatures(job["req"]))
        self._finish(job, res)

    def _async_ok(self) -> bool:
        """Đọc ở luồng nền khi: thống kê này do giao diện dùng (ui_async — ui/form_assist đặt), lớp đủ lớn để việc đọc
        làm QGIS khựng (số hàng × số trường > BG_MIN_CELLS) và luồng nền chưa từng hỏng trên lớp này."""
        if not getattr(self, "ui_async", False) or getattr(self, "_bg_failed", False):
            return False
        try:
            n = min(int(self.layer.featureCount()), MAX_READ)
            return n * max(1, self.layer.fields().count()) > BG_MIN_CELLS
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.form_suggest:_async_ok", _td_e)
            return False

    def bg_alive(self) -> bool:
        t = getattr(self, "_bg", None)
        return t is not None and t.is_alive()

    def ready(self) -> bool:
        """Thống kê dùng được ngay (kể cả thống kê cũ đang chờ bản mới); False = lần đầu / vừa đổi cấu trúc trường."""
        return bool(self.fields) and not getattr(self, "struct_dirty", False)

    def ensure_async(self) -> bool:
        """Như ensure() nhưng không chặn: cần đọc lại thì đọc ở luồng nền (QgsVectorLayerFeatureSource). Trả ready()."""
        self.poll()
        if self.bg_alive():
            return self.ready()
        if not self.dirty and self.fields:
            return True
        if self.fields and not getattr(self, "struct_dirty", False) and \
                time.monotonic() - self.built < self.rebuild_wait():
            return True
        if not self._async_ok():    # lớp nhỏ (đọc xong trong chớp mắt) / luồng nền từng hỏng → đọc 
            self.ensure()
            return self.ready()
        try:
            job = self._prepare()
            job["src"] = QgsVectorLayerFeatureSource(self.layer)
        except Exception as _td_e:  # noqa: BLE001 — lớp đã hủy / không đọc được
            _log_note("core.form_suggest:ensure_async", _td_e)
            return self.ready()
        self._bg_stop = False
        self._bg_done = None
        self._bg = threading.Thread(target=self._bg_run, args=(job,), name="tindong-goi-y", daemon=True)
        self._bg.start()
        return self.ready()

    def _bg_run(self, job):
        try:
            res = self._scan(job, job["src"].getFeatures(job["req"]), bg=True,
                             cancel=lambda: getattr(self, "_bg_stop", False))
            self._bg_done = (job, res, None)
        except Exception as e:  # noqa: BLE001 — luồng nền không được làm rơi lỗi
            self._bg_done = (job, None, e)
        finally:
            job.pop("src", None)

    def poll(self) -> bool:
        """Luồng chính: nhận kết quả luồng nền đã xong. True khi thống kê vừa được thay."""
        done = getattr(self, "_bg_done", None)
        if done is None:
            return False
        self._bg_done = None
        self._bg = None
        job, res, err = done
        if err is not None:
            self._bg_failed = True
            _log_note("core.form_suggest:bg", err)
            return False
        if res is None or getattr(self, "_bg_stop", False):
            return False
        try:
            self._finish(job, res)
        except RuntimeError as e:   # lớp bị hủy trong lúc đọc
            _log_note("core.form_suggest:poll", e)
            return False
        return True

    def cancel_bg(self, wait: float = 0.0):
        self._bg_stop = True
        t = getattr(self, "_bg", None)
        if t is not None and wait > 0:
            t.join(wait)

    def _prepare(self) -> dict:
        """Luồng chính: nhận diện lớp, danh sách trường, yêu cầu đọc — mọi thứ phải hỏi QgsVectorLayer."""
        t0 = time.monotonic()
        gen0 = getattr(self, "gen", 0)
        lyr = self.layer
        try:
            idn = LI.identify(lyr)             # có bộ nhớ đệm theo cấu trúc + số lô
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.form_suggest:ensure", _td_e)
            idn = LI.Identity()
        flds = lyr.fields()
        role_of = {v: k for k, v in idn.roles.items()}
        try:
            pk = set(lyr.primaryKeyAttributes())
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.form_suggest:Assist.ensure", _td_e)
            pk = set()
        infos = {}
        for i in range(flds.count()):
            f = flds.at(i)
            n = f.name()
            role = role_of.get(n, "")
            pers = idn.personal.get(n, "")
            cl = CD.for_field(n)
            grp = ROLE_GROUP.get(role) or ("chu" if pers in PERSON_KINDS else "thua" if pers == "gcn" else "khac")
            try:
                derived = int(getattr(flds.fieldOrigin(i), "value", flds.fieldOrigin(i))) in (2, 4)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.form_suggest:Assist.ensure", _td_e)
                derived = False
            infos[n] = FieldInfo(n, i, _kind_of(f), role, pers, n in idn.tcvn, cl, grp,
                                 role not in NO_COPY_ROLES and i not in pk and not derived, False, -1, f.length(),
                                 derived or i in pk)
        idxs = [fi.idx for fi in infos.values() if not fi.derived]
        req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(idxs)
        req.setLimit(MAX_READ)
        prec = {}
        for fi in infos.values():
            try:
                prec[fi.idx] = flds.at(fi.idx).precision()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.form_suggest:_prepare", _td_e)
        return {"t0": t0, "gen": gen0, "idn": idn, "infos": infos, "req": req, "prec": prec}

    def _scan(self, job: dict, feats, bg: bool = False, cancel=None):
        """Đọc giá trị và dựng thống kê — chỉ dùng dữ liệu trong job (chạy được ở luồng nền). None = bị hủy."""
        infos, idn = job["infos"], job["idn"]
        plain_of: dict = {}
        # đọc giá trị (không hình)
        cnt = {n: Counter() for n in infos}
        raw_of = {n: {} for n in infos}
        cols = {n: [] for n, fi in infos.items() if not fi.derived}
        nrow = 0
        nums = {n: [] for n in infos if infos[n].kind == "real"}
        nonblank = Counter()
        owners = defaultdict(list)
        lots = defaultdict(list)
        own_f = idn.roles.get("owner")
        per_f = [n for n, fi in infos.items() if fi.personal in PERSON_KINDS or fi.role in ("idno", "birth")]
        tk_f, k_f, lo_f = idn.roles.get("tk"), idn.roles.get("k"), idn.roles.get("lo")
        for f in feats:
            a = f.attributes()
            keep = nrow < MAX_DEP_ROWS
            nrow += 1
            if bg and nrow % BG_YIELD_ROWS == 0:      # luồng nền nhường luồng chính; dừng khi lớp đã gỡ
                if cancel is not None and cancel():
                    return None
                time.sleep(0.001)
            for n, fi in infos.items():
                if fi.derived:
                    continue
                v = a[fi.idx] if fi.idx < len(a) else None
                if blank(v) and not (fi.codes is not None and v == 0 and not isinstance(v, bool) and
                                     any(c == 0 for c, _l in fi.codes[2])):
                    if keep:
                        cols[n].append(_BL)
                    continue
                if fi.kind == "text":                # nhớ kết quả _plain theo giá trị (cột phân loại lặp nhiều)
                    key = plain_of.get(v) if isinstance(v, str) else None
                    if key is None:
                        key = _plain(v)
                        if isinstance(v, str) and len(plain_of) < 200000:
                            plain_of[v] = key
                else:
                    key = v
                try:
                    hash(key)
                except TypeError:
                    key = str(v)
                if keep:
                    cols[n].append(key)
                cnt[n][key] += 1
                _rc = raw_of[n].get(key)                 # không dựng Counter thừa ở mỗi ô
                if _rc is None:
                    _rc = raw_of[n][key] = Counter()
                _rc[v if isinstance(v, (str, int, float, bool)) else str(v)] += 1
                nonblank[n] += 1
                if n in nums and len(nums[n]) < 5000:
                    nums[n].append(v)
            if own_f and own_f in infos:
                ov = a[infos[own_f].idx]
                if not blank(ov):
                    owners[_plain(ov)].append((f.id(), {n: a[infos[n].idx] for n in per_f if n in infos}))
            if lo_f and lo_f in infos:
                grp = tuple(LN.group_value(a[infos[x].idx]) if x in infos else "" for x in (tk_f, k_f) if x)
                lots[grp].append(a[infos[lo_f].idx])
        stats = {}
        for n, c in cnt.items():
            rows = []
            for key, k in c.most_common(400):
                raws = raw_of[n].get(key)
                rows.append((key, raws.most_common(1)[0][0] if raws else key, k))
            stats[n] = rows
            fi = infos[n]
            nb = nonblank[n]
            fi.unique = nb >= 20 and len(c) >= 0.85 * nb
            if fi.kind == "real":
                fi.decimals = _decimals(nums.get(n, []))
                prec = job["prec"].get(fi.idx, 0)
                if fi.decimals < 0 and 0 < prec <= 4:
                    fi.decimals = prec
        for n, fi in infos.items():
            c = cnt[n]
            if fi.kind == "text":
                fi.categorical = 1 <= len(c) <= 200 and not fi.unique
            elif fi.kind in ("int", "real"):
                fi.categorical = 1 <= len(c) <= 100 and not fi.unique and all(
                    isinstance(k, (int, float)) and float(k).is_integer() for k in c)
            if fi.codes is not None:
                fi.categorical = True
        # học quan hệ giữa các trường: chỉ mục ngược khóa → hàng (trường không quá nhiều giá trị khác nhau)
        inv = {}
        for n, col in cols.items():
            fi = infos[n]
            if fi.unique or not (2 <= len(cnt[n]) <= 3000):
                continue
            d = defaultdict(list)
            for r, key in enumerate(col):
                if key is not _BL:
                    d[key].append(r)
            inv[n] = d
        deps = {}
        if bg:                      # luồng nền tính sẵn quan hệ giữa các trường (tối đa BG_DEP_S giây) — luồng chính khỏi tính
            t_dep = time.monotonic()
            for a, groups in inv.items():
                for b, colb in cols.items():
                    if a == b:
                        continue
                    deps[(a, b)] = dep_value(groups, colb)
                if cancel is not None and cancel():
                    return None
                if time.monotonic() - t_dep > BG_DEP_S:
                    break
                time.sleep(0.001)
        return {"cols": cols, "inv": inv, "deps": deps, "stats": stats, "nonblank": dict(nonblank),
                "owners": dict(owners), "lots": dict(lots), "nrows": nrow}

    def _finish(self, job: dict, res: dict):
        """Luồng chính: chú giải kiểu của lớp, thay thống kê, cặp trường đi đôi."""
        lyr = self.layer
        infos = job["infos"]
        stats, cols, inv = res["stats"], res["cols"], res["inv"]
        self.idn = job["idn"]
        self.nrows = res["nrows"]
        # chú giải của kiểu đang áp (phân loại / luật) = danh mục mã của chính lớp
        try:
            for n, items in legend_codes(lyr).items():
                if n in infos:
                    infos[n].legend = items
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.form_suggest:ensure", _td_e)
        self.cols, self.inv, self._deps = cols, inv, dict(res["deps"])
        self.rawmap = {n: {k: raw for k, raw, _c in rows} for n, rows in stats.items()}
        self.fields, self.stats, self.nonblank = infos, stats, res["nonblank"]
        self.owners, self.lots = res["owners"], res["lots"]
        self._twins()
        self.dirty = getattr(self, "gen", 0) != job["gen"]      # lớp đổi trong lúc đọc ở luồng nền → còn phải đọc lại
        self.struct_dirty = False
        self.built = time.monotonic()
        self.build_ms = int((time.monotonic() - job["t0"]) * 1000)
        self.builds = getattr(self, "builds", 0) + 1

    def info(self, name) -> FieldInfo | None:
        self.ensure()
        return self.fields.get(name)

    # ---- quan hệ giữa các trường (học từ dữ liệu của lớp)
    def dep(self, a: str, b: str) -> float:
        """Độ chặt A → B (0..1): trong các nhóm cùng giá trị A (nhóm ≥ 2 hàng), phần hàng có B bằng giá trị hay gặp
        nhất của nhóm. 1.0 = A quyết định B (ví dụ ldlr → maldlr). 0 khi không đủ dữ liệu."""
        k = (a, b)
        if k in self._deps:
            return self._deps[k]
        groups = self.inv.get(a)
        colb = self.cols.get(b)
        val = dep_value(groups, colb) if groups and colb else 0.0
        self._deps[k] = val
        return val

    def _twins(self):
        """Trường mã số đi đôi 1–1 với trường ký hiệu chữ (maldlr ↔ ldlr, mamdsd ↔ mdsd): ghi nhãn theo dữ liệu; nếu
        cặp mã–ký hiệu trong dữ liệu khác bảng mã Sổ tay thì bỏ nhãn Sổ tay của trường đó."""
        def personal(fi):
            return bool(fi.personal) or fi.role in ("idno", "birth", "owner")

        texts = [n for n, fi in self.fields.items() if fi.kind == "text" and fi.categorical and n in self.inv
                 and not personal(fi)]
        for n, fi in self.fields.items():
            if fi.kind not in ("int", "real") or not fi.categorical or n not in self.inv or personal(fi) or \
                    len(self.stats.get(n, [])) < 2:
                continue
            best = None
            for t in texts:
                nt, nn = len(self.stats.get(t, [])), len(self.stats.get(n, []))
                if not nt or not (nn - 1 <= nt <= 2 * nn + 3):     # chữ có thể nhiều hơn (mã 0 = trống)
                    continue
                if self.dep(n, t) >= 0.99 and self.dep(t, n) >= 0.99:
                    best = t
                    break
            if best is None:
                continue
            fi.twin = best
            if fi.codes is not None:
                bad = checked = 0
                for key, _raw, _c in self.stats.get(n, [])[:30]:
                    lab = CD.label_of(n, key)
                    m = re.search(r"\(([^()]+)\)\s*$", lab or "")
                    sym = self.twin_value(n, key)
                    if not m or not sym:
                        continue
                    checked += 1
                    if FP.norm(m.group(1)) != FP.norm(sym):
                        bad += 1
                fi.conflict = checked > 0 and bad >= max(1, 0.3 * checked)

    def twin_value(self, name: str, key):
        """Giá trị trường đôi hay đi cùng một mã (để ghi nhãn: 60 · RTG)."""
        fi = self.fields.get(name)
        if fi is None or not fi.twin:
            return ""
        rows = self.inv.get(name, {}).get(key)
        colt = self.cols.get(fi.twin)
        if not rows or not colt:
            return ""
        c = Counter(colt[r] for r in rows[:500] if r < len(colt) and colt[r] is not _BL)
        if not c:
            return ""
        k = c.most_common(1)[0][0]
        return display(self.rawmap.get(fi.twin, {}).get(k, k))

    def related(self, target: str, values: dict, limit: int = 3) -> list:
        """[(giá trị gốc, phần 0..1, số hàng, trường A, giá trị A, độ chặt A→đích)] gợi ý cho trường đích theo các ô
        đã có trên biểu mẫu. Trường cá nhân chỉ học từ tên chủ và trường cá nhân khác."""
        fi = self.fields.get(target)
        colb = self.cols.get(target)
        if fi is None or colb is None or fi.role in NO_COPY_ROLES:
            return []
        person = fi.personal in PERSON_KINDS or fi.role in ("idno", "birth")
        own_f = (self.idn.roles if self.idn else {}).get("owner")
        out = []
        for a, av in values.items():
            if a == target or a not in self.inv or self.is_blank(a, av):
                continue
            fa = self.fields.get(a)
            if fa is None:
                continue
            if person and not (a == own_f or fa.personal in PERSON_KINDS or fa.role in ("idno", "birth")):
                continue
            key = _plain(av) if fa.kind == "text" else av
            try:
                rows = self.inv[a].get(key)
            except TypeError:
                rows = None
            if not rows:
                continue
            c = Counter(colb[r] for r in rows if r < len(colb) and colb[r] is not _BL)
            n = sum(c.values())
            if n < 2:
                continue
            strength = self.dep(a, target)
            for key_b, k in c.most_common(limit):
                raw = self.rawmap.get(target, {}).get(key_b, key_b)
                out.append((raw, k / n, n, a, av, strength))
        return out

    # ---- chuyển giá trị cho đúng trường
    def coerce(self, fi: FieldInfo, v):
        """Giá trị Python → giá trị ghi vào trường (số, chữ đúng bảng mã TCVN3 / Unicode của trường)."""
        if v is None:
            return None
        if fi.kind == "int":
            try:
                return int(round(float(str(v).replace(",", "."))))
            except (TypeError, ValueError):
                return None
        if fi.kind == "real":
            try:
                return float(str(v).replace(",", ".")) if not isinstance(v, (int, float)) else float(v)
            except (TypeError, ValueError):
                return None
        if fi.kind == "text":
            s = str(v)
            if fi.tcvn and not V.looks_tcvn3(s) and V.has_unicode_vn(s):
                s = V.to_tcvn3(s)
                try:  # chuỗi TCVN3 plugin vừa đổi — lớp bảo vệ trước khi lưu không đổi lần nữa
                    from . import tcvn_input as _TI

                    _TI.note(self.layer.id(), s)
                except Exception as _td_e:  # noqa: BLE001 — gợi ý không được hỏng vì phần ghi nhận
                    _log_note("core.form_suggest:coerce/note", _td_e)
            elif not fi.tcvn and V.looks_tcvn3(s) and self.nonblank.get(fi.name, 0) > 0:
                s = V.to_unicode(s)       # chú giải kiểu TCVN3 áp cho dữ liệu Unicode
            if fi.length and fi.length > 0 and len(s) > fi.length:
                return None
            return s
        return v

    # ---- hình, lô bên cạnh
    def _metric_tol(self) -> float:
        return 1e-5 if self.layer.crs().isGeographic() else 1.0

    def local(self, layer=None) -> bool:
        """Lớp đọc nhanh tại máy (tệp, bộ nhớ, CSDL) và không quá lớn — mới dựng chỉ mục không gian."""
        lyr = layer or self.layer
        try:
            return lyr.dataProvider().name() in LOCAL_PROVIDERS and lyr.featureCount() <= MAX_SPATIAL
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.form_suggest:Assist.local", _td_e)
            return False

    def neighbours(self, ctx: Ctx, k: int = 6) -> list:
        self.ensure()
        g = ctx.geom
        if g is None or g.isEmpty() or not self.local():
            return []
        bb = g.boundingBox()
        u = self._metric_tol()
        r = max(60.0 * u, 0.5 * max(bb.width(), bb.height()))
        rect = QgsRectangle(bb)
        rect.grow(r)
        try:
            cands = self.spatial.candidates(rect)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.form_suggest:neighbours", _td_e)
            return []
        skip = set(ctx.fids or ()) | ({ctx.fid} if ctx.fid is not None else set())
        eng = QgsGeometry.createGeometryEngine(g.constGet())
        eng.prepareGeometry()
        out = []
        for fid, h in cands.items():
            if fid in skip:
                continue
            try:
                d = eng.distance(h.constGet())
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.form_suggest:Assist.neighbours", _td_e)
                continue
            if d > r:
                continue
            out.append((fid, d))
        out.sort(key=lambda x: x[1])
        out = out[:k]
        res = []
        if not out:
            return res
        feats = {f.id(): f for f in self.layer.getFeatures(
            QgsFeatureRequest().setFilterFids([fid for fid, _d in out]).setFlags(QgsFeatureRequest.Flag.NoGeometry))}
        for fid, d in out:
            f = feats.get(fid)
            if f is None:
                continue
            attrs = {n: f.attribute(fi.idx) for n, fi in self.fields.items() if fi.idx < len(f.attributes())}
            res.append(Nb(fid, d, d <= 0.5 * u, attrs, self.lot_label(attrs, d, d <= 0.5 * u, fid)))
        return res

    def lot_label(self, attrs: dict, d: float = 0.0, touch: bool = False, fid=None) -> str:
        r = self.idn.roles if self.idn else {}
        parts = []
        lo = attrs.get(r.get("lo", ""))
        parts.append(f"Lô {display(lo)}" if not blank(lo) else (f"fid {fid}" if fid is not None else "Lô"))
        tkk = [display(attrs.get(r.get(x, ""))) for x in ("tk", "k")]
        if any(tkk):
            parts.append("/".join(x or "?" for x in tkk))
        for role in ("species", "year"):
            v = attrs.get(r.get(role, ""))
            if not blank(v):
                parts.append(display(v))
        u = self._metric_tol()
        parts.append("chạm" if touch else (f"cách {d / u:.0f} m" if u == 1.0 else "gần"))
        return " · ".join(parts)

    # ---- lớp khác chồng lên
    def _overlay_layers(self) -> list:
        if self.overlays is None:
            return []
        try:
            return [x for x in self.overlays() if x is not None and x.id() != self.layer.id() and self.local(x)]
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.form_suggest:_overlay_layers", _td_e)
            return []

    def overlay(self, geom: QgsGeometry | None) -> dict:
        """{vai trò: [(giá trị chữ Unicode, giá trị gốc, tên lớp, phần lô nằm trong vùng 0..1)]}."""
        out = defaultdict(list)
        if geom is None or geom.isEmpty():
            return out
        a0 = geom.area()
        for ol in self._overlay_layers():
            try:
                idn = LI.identify(ol)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.form_suggest:Assist.overlay", _td_e)
                continue
            roles = {k: v for k, v in idn.roles.items() if k in OVERLAY_ROLES}
            if not roles or FP.layer_geom_kind(ol) != "polygon":
                continue
            g = QgsGeometry(geom)
            if ol.crs() != self.layer.crs():
                try:
                    g.transform(QgsCoordinateTransform(self.layer.crs(), ol.crs(), QgsProject.instance()))
                except Exception as _td_e:  # noqa: BLE001
                    _log_note("core.form_suggest:Assist.overlay", _td_e)
                    continue
            cache = self._ov_cache.get(ol.id())
            if cache is None or cache.layer is not ol:
                cache = self._ov_cache[ol.id()] = SpatialCache(ol)
            try:
                cands = cache.candidates(g.boundingBox())
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.form_suggest:overlay", _td_e)
                continue
            best = []
            pt = g.pointOnSurface()
            ga = g.area() if g.area() > 0 else a0
            for fid, h in cands.items():
                try:
                    if a0 > 0 and ga > 0:
                        inter = h.intersection(g)
                        share = inter.area() / ga if inter is not None and not inter.isEmpty() else 0.0
                    else:
                        share = 1.0 if h.contains(pt) else 0.0
                except Exception as _td_e:  # noqa: BLE001
                    _log_note("core.form_suggest:Assist.overlay", _td_e)
                    share = 0.0
                if share > 0.02:
                    best.append((share, fid))
            best.sort(reverse=True)
            for share, fid in best[:2]:
                f = ol.getFeature(fid)
                for role, fname in roles.items():
                    v = f[fname] if ol.fields().indexOf(fname) >= 0 else None
                    if not blank(v):
                        out[role].append((display(v), v, ol.name(), share))
        return out

    # ---- tính từ hình
    def calc(self, fi: FieldInfo, g: QgsGeometry | None):
        """(giá trị, nhãn, ghi chú) tính từ hình cho trường diện tích / tọa độ / chu vi, hoặc None."""
        if g is None or g.isEmpty():
            return None
        lyr = self.layer
        role = fi.role
        k = FP.norm(fi.name)
        if role == "area" and fi.kind in ("int", "real", "text"):
            calc = AR.for_layer(lyr)
            unit = (self.idn.area_unit if self.idn else "") or "ha"
            val = calc.m2(g) if unit == "m2" else calc.ha(g)
            dec = fi.decimals if fi.decimals >= 0 else (1 if unit == "m2" else 2)
            if fi.kind == "int":
                dec = 0
            val = round(val, dec)
            return (self._num_out(fi, val, dec), display(float(val), "real", dec) + (" m²" if unit == "m2" else " ha"),
                    "tính từ hình")
        if role == "area_doc":
            return None
        if k in ("chuvi", "perimeter", "chuvilo", "chuvim"):
            val = round(perimeter_m(g, lyr.crs()), 1)
            if fi.kind == "int":
                val = int(round(val))
            return self._num_out(fi, val, 1), display(float(val), "real", 1) + " m", "chu vi tính từ hình"
        if role in ("x", "y", "lon", "lat") or k in ("kd", "vd"):
            p = g.pointOnSurface()
            if p is None or p.isEmpty():
                return None
            pt = p.asPoint()
            crs = lyr.crs()
            have = [r[1] for r in self.stats.get(fi.name, [])[:20] if isinstance(r[1], (int, float))]
            ref = sorted(have)[len(have) // 2] if have else None
            ll = None
            try:
                xf = QgsCoordinateTransform(crs, QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
                ll = xf.transform(pt)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.form_suggest:Assist.calc", _td_e)
                ll = None
            cands = []
            if not crs.isGeographic():
                cands += [("north", pt.y(), "Bắc (X VN-2000)"), ("east", pt.x(), "Đông (Y VN-2000)")]
            if ll is not None:
                cands += [("lat", ll.y(), "vĩ độ"), ("lon", ll.x(), "kinh độ")]
            if not cands:
                return None
            if ref is not None:      # theo giá trị đã có: cùng cỡ số
                pick = min(cands, key=lambda c: abs(c[1] - ref) / max(1.0, abs(ref)))
            else:
                want = {"x": "north", "y": "east", "lat": "lat", "lon": "lon"}.get(role) or \
                       ("east" if k == "kd" else "north")
                if crs.isGeographic() and want in ("north", "east"):
                    want = "lat" if want == "north" else "lon"
                pick = next((c for c in cands if c[0] == want), cands[0])
            dec = 6 if pick[0] in ("lat", "lon") else 1
            dec = fi.decimals if fi.decimals >= 0 else dec
            val = round(pick[1], dec) if fi.kind != "int" else int(round(pick[1]))
            return self._num_out(fi, val, dec), display(float(val), "real", dec), f"tâm lô · {pick[2]}"
        return None

    def _num_out(self, fi: FieldInfo, val, dec: int):
        """Số tính được → giá trị ghi: trường chữ thì viết theo kiểu số đang dùng trong trường (dấu phẩy / chấm)."""
        if fi.kind != "text":
            return val
        raws = [r[1] for r in self.stats.get(fi.name, [])[:50] if isinstance(r[1], str)]
        dot = sum(1 for x in raws if re.fullmatch(r"\s*\d+\.\d+\s*", x))
        comma = sum(1 for x in raws if re.fullmatch(r"\s*\d+,\d+\s*", x))
        t = f"{float(val):.{max(0, dec)}f}"
        return t if dot > comma else t.replace(".", ",")

    def is_blank(self, name: str, v) -> bool:
        """Ô trống theo nghĩa của trường: số 0 là trống, trừ trường danh mục có mã 0 (malr3, nqh…)."""
        fi = self.fields.get(name)
        if fi is not None and fi.codes is not None and v is not None and not isinstance(v, bool):
            try:
                if float(str(v).replace(",", ".")) == 0 and any(c == 0 for c, _l in fi.codes[2]):
                    return False
            except (TypeError, ValueError):
                pass
        return blank(v)

    def copy_from(self, attrs: dict, groups: set) -> dict:
        self.ensure()
        out = {}
        for n, fi in self.fields.items():
            if not fi.copy or fi.group not in groups:
                continue
            v = attrs.get(n)
            if v is None:
                continue
            out[n] = v
        return out

    def remember(self, attrs: dict, fid=None):
        self.last = {k: v for k, v in attrs.items() if not blank(v)}
        # thống kê không đọc lại cả lớp ngay sau mỗi lần sửa → ghi nhận chủ vừa nhập để lô sau gợi ý được theo chủ
        try:
            own_f = self.idn.roles.get("owner") if getattr(self, "idn", None) is not None else None
            if self.fields and own_f and not blank(attrs.get(own_f)):
                per_f = [n for n, fi in self.fields.items() if fi.personal in PERSON_KINDS or fi.role in ("idno", "birth")]
                rec = (fid if fid is not None else -1, {n: attrs.get(n) for n in per_f})
                lst = self.owners.setdefault(_plain(attrs[own_f]), [])
                lst[:] = [r for r in lst if fid is None or r[0] != fid] + [rec]
        except Exception as e:  # noqa: BLE001
            _log_note("core.form_suggest:remember", e)

    def owner_choices(self, limit: int = 300) -> list:
        """[(nhãn, giá trị gốc, số lô)] chủ trong lớp (để tìm) — nhãn không có CCCD đầy đủ."""
        self.ensure()
        r = self.idn.roles if self.idn else {}
        own_f = r.get("owner")
        if not own_f:
            return []
        out = []
        for _key, raw, n in self.stats.get(own_f, [])[:limit]:
            out.append((display(raw), raw, n))
        return out

    def all_values(self, name: str, limit: int = 2000) -> list:
        """[(nhãn, giá trị gốc, số lô)] mọi giá trị của trường (hộp Tìm…)."""
        self.ensure()
        fi = self.fields.get(name)
        if fi is None:
            return []
        return [(self._label(fi, raw), raw, n) for _k, raw, n in self.stats.get(name, [])[:limit]]


_RULE = re.compile(r'^\s*"?([^"=\s]+)"?\s*=\s*(?:\'((?:[^\']|\'\')*)\'|(-?\d+(?:\.\d+)?))\s*$')


def legend_codes(layer) -> dict:
    """{trường: [(giá trị, nhãn)]} từ kiểu của lớp: kiểu phân loại theo một trường, kiểu theo luật và nhãn theo luật
    dạng "trường" = giá trị (bộ kiểu của bạn: ma = 7 → Tiểu khu…; ldlr → 93 trạng thái)."""
    out = defaultdict(list)
    seen = set()

    def put(fname, v, lab):
        idx = layer.fields().lookupField(fname)
        if idx < 0:
            return
        name = layer.fields().at(idx).name()
        k = (name, str(v))
        if k in seen or v in (None, ""):
            return
        seen.add(k)
        out[name].append((v, " ".join(str(lab or "").split())))

    def from_filter(expr, lab):
        m = _RULE.match(expr or "")
        if not m:
            return
        fname, sval, nval = m.group(1), m.group(2), m.group(3)
        if sval is not None:
            put(fname, sval.replace("\'\'", "\'"), lab)
        else:
            put(fname, int(float(nval)) if float(nval).is_integer() else float(nval), lab)

    r = layer.renderer()
    if r is not None:
        t = r.type()
        if t in ("mergedFeatureRenderer", "invertedPolygonRenderer"):
            try:
                r = r.embeddedRenderer() or r
                t = r.type()
            except AttributeError:
                pass
        if t == "categorizedSymbol":
            attr = r.classAttribute()
            for c in r.categories():
                v = c.value()
                if isinstance(v, (list, tuple)):
                    for x in v:
                        put(attr, x, c.label())
                else:
                    put(attr, v, c.label())
        elif t == "RuleRenderer":
            for rule in r.rootRule().descendants():
                from_filter(rule.filterExpression(), rule.label() or rule.description())
    try:
        lab = layer.labeling()
        if lab is not None and lab.type() == "rule-based":
            for rule in lab.rootRule().descendants():
                from_filter(rule.filterExpression(), rule.description())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.form_suggest:legend_codes", _td_e)
    return dict(out)


def perimeter_m(g, crs) -> float:
    """Chu vi (m): hệ mét thì đo phẳng như diện tích; hệ độ đo trên ellipsoid."""
    if not crs.isGeographic():
        return g.length()
    from qgis.core import QgsDistanceArea

    da = QgsDistanceArea()
    da.setSourceCrs(crs, QgsProject.instance().transformContext())
    da.setEllipsoid(crs.ellipsoidAcronym() or "EPSG:7030")
    try:
        return da.measurePerimeter(g)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.form_suggest:perimeter_m", _td_e)
        return 0.0


def _same(a, b) -> bool:
    return (_plain(a) == _plain(b)) if isinstance(a, str) or isinstance(b, str) else a == b


_ASSISTS: dict = {}


def assist_for(layer, admin=None, overlays=None) -> Assist:
    a = _ASSISTS.get(layer.id())
    if a is None or a.layer is not layer:
        if a is not None:
            a.unhook()
        a = _ASSISTS[layer.id()] = Assist(layer, admin, overlays)
    else:
        a.admin = admin if admin is not None else a.admin
        a.overlays = overlays if overlays is not None else a.overlays
    return a


def drop(layer_id: str | None = None):
    for k in ([layer_id] if layer_id else list(_ASSISTS)):
        a = _ASSISTS.pop(k, None)
        if a is not None:
            a.unhook()
            a.cancel_bg(1.5)        # luồng nền đang đọc lớp này dừng trước khi lớp / QGIS đóng
