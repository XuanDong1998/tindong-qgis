"""Kiểm tra toàn diện một lớp: 49 phép, 8 nhóm, điểm sức khỏe, sửa an toàn.

Nhóm: A Tệp & định dạng · B Hệ tọa độ · C Hình học · D Topology · E Thuộc tính · F Hành chính & chéo lớp ·
G Dữ liệu cá nhân & hồ sơ · H EUDR. Mức: Lỗi / Cảnh báo / Thông tin.
- Điểm sức khỏe (0–100): mỗi lô không có Lỗi, không Cảnh báo = 1; chỉ có Cảnh báo = 0,7; có Lỗi = 0; lấy trung bình ×
  100, trừ 10 cho mỗi Lỗi cấp lớp. Thông tin không trừ điểm.
- Lời báo KHÔNG chứa giá trị cá nhân (tên, CCCD, SĐT…): chỉ đếm, chỉ số lô (fid).
- Đọc lớp qua QgsVectorLayerFeatureSource → chạy được trong luồng nền (QgsTask).
- Sửa an toàn (apply_fixes): sửa hình không hợp lệ khi diện tích đổi < 0,01%, bỏ đỉnh trùng, bỏ gai, cắt khoảng trắng,
  tính lại diện tích, xóa lô trùng hình; một lệnh hoàn tác. Không tự sửa chồng lấn, khe hở, khóa trùng, dữ liệu cá nhân.
"""
from __future__ import annotations

import datetime as dt
import math
import os
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass

from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry, QgsPointXY, QgsProject,
                       QgsRectangle, QgsSpatialIndex, QgsUnitTypes)

from . import area as AR
from . import fingerprint as FP
from . import qa_ref as R
from . import vnenc as V
from .log import note as _log_note
from .qa_tools import (  # noqa: F401 — 4.0.0: tách tệp, giữ tên cũ
    _area_field,
    _buffer,
    _closest,
    _codeish,
    _decimals_over,
    _ftype,
    _layer_area_ha,
    _lev,
    _near_len,
    _parse_date,
    _parts_apart,
    _polygonal,
    _rings,
    _ROWID,
    apply_fixes,
    blank_value,
    CB,
    collect,
    DEFAULTS,
    DELETE_KINDS,
    delete_rows,
    despike,
    dup_vertices,
    extra_space,
    find_empty_rows,
    gkey_of,
    hide_fields,
    key_fields,
    layer_row_fields,
    LayerData,
    LOI,
    number,
    Report,
    row_blank,
    row_fields,
    score,
    spikes,
    TT,
    vn,
    wkb_type_name,
)


def _e11_rule() -> str:
    """Legal basis shown for check E11 (lots under 0.3 ha)."""
    return "trừ khi cả diện tích của chủ nhỏ hơn; căn cứ: Luật Lâm nghiệp Điều 2 khoản 3 (rừng từ 0,3 ha)"


SEV_NAME = {LOI: "Lỗi", CB: "Cảnh báo", TT: "Thông tin"}
GROUPS = {"A": "Tệp & định dạng", "B": "Hệ tọa độ", "C": "Hình học", "D": "Topology", "E": "Thuộc tính",
          "F": "Hành chính & chéo lớp", "G": "Dữ liệu cá nhân & hồ sơ", "H": "EUDR"}
# mã → (tên, ngưỡng, mức mặc định, cách sửa)
CATALOG = {
    "A01": ("Định dạng, dung lượng, số đối tượng", "—", TT, ""),
    "A02": ("GeoJSON khai báo hệ khác WGS84", "thành viên crs khác CRS84", CB, "Xuất bản sao WGS84"),
    "A03": ("Giới hạn Shapefile", "tên trường quá 10 ký tự, thiếu tệp .cpg, quá 2 GB", CB, ""),
    "A04": ("Bảng mã chữ theo từng trường", "TCVN3, Unicode hay lẫn lộn", CB, "Bật hiển thị TCVN3 → Unicode"),
    "A05": ("Tên trường trùng nhau khi bỏ dấu, hoa thường", "—", CB, ""),
    "A06": ("Tọa độ thừa chữ số thập phân", "quá 3 chữ số khi đơn vị là mét", TT, "Làm tròn khi xuất"),
    "B01": ("Thiếu hoặc không rõ hệ tọa độ", "—", LOI, "Hướng dẫn chọn"),
    "B02": ("Kinh tuyến trục đúng tỉnh", "bảng TT 23/2025; tỉnh nhiều kinh tuyến trục thì đối chiếu vị trí", CB, ""),
    "B03": ("Tham số múi chiếu", "TM-3 k0 = 0,9999; UTM k0 = 0,9996", CB, ""),
    "B04": ("Dữ liệu ngoài lãnh thổ hoặc ngoài múi ±1,5°", "—", LOI, "Gợi ý hệ đúng"),
    "B05": ("Phép chuyển VN-2000 → WGS84", "phải là bộ 7 tham số", CB, "Đặt lại"),
    "C01": ("Hình rỗng", "hàng còn dữ liệu mà không có hình (hàng không có gì xem E12)", LOI,
            "Xóa hàng (hỏi) hoặc vẽ lại hình"),
    "C02": ("Hình không hợp lệ", "theo GEOS", LOI, "Sửa khi diện tích đổi < 0,01%"),
    "C03": ("Đỉnh trùng", "cách nhau < 1 mm", TT, "Bỏ đỉnh trùng"),
    "C04": ("Gai nhọn", "góc < 1°", CB, "Bỏ gai"),
    "C05": ("Lỗ thủng trong lô", "—", TT, ""),
    "C06": ("Nhiều phần rời nhau", "các phần cách nhau > 50 m", CB, "Tách phần (hỏi)"),
    "C07": ("Mảnh quá nhỏ", "< 0,01 ha", CB, ""),
    "C08": ("Hình quá mảnh", "4πA/P² < 0,05", CB, ""),
    "D01": ("Hai lô trùng hình", "—", LOI, "Xóa bản trùng (hỏi)"),
    "D02": ("Chồng lấn", "> 1 m²; từ 100 m² là Lỗi", LOI, "Hướng dẫn: chọn lô giữ phần chung"),
    "D03": ("Khe hở, vùng trống giữa các lô", "lỗ < 1 ha là khe hở; từ 1 ha là vùng trống", CB,
            "Hướng dẫn: gộp vào lô kề"),
    "D04": ("Ranh gần mà không chạm", "cách nhau < 0,5 m", CB, "Bắt dính (xem trước)"),
    "E01": ("Trường trống hoàn toàn", "—", TT, "Ẩn trong bảng thuộc tính"),
    "E02": ("Trường chỉ một giá trị", "—", TT, ""),
    "E03": ("Thiếu trường cốt lõi theo loại lớp", "lô rừng: tiểu khu, khoảnh, lô, diện tích, loài cây, năm trồng, chủ",
            CB, ""),
    "E04": ("Khóa lô trùng", "tiểu khu + khoảnh + lô", LOI, "Cấp mã ổn định"),
    "E05": ("Diện tích ghi lệch diện tích tính", "> 5% là Cảnh báo; > 20% hoặc bằng 0 là Lỗi", LOI, "Tính lại (hỏi)"),
    "E06": ("Năm, tháng trồng", "tháng 1–12; năm từ 1990 đến năm hiện tại", CB, ""),
    "E07": ("Giá trị ngoài danh mục", "gần giống giá trị khác; danh mục bạn sửa được", CB, "Gợi ý giá trị gần đúng"),
    "E08": ("Khoảng trắng thừa, hoa thường lẫn lộn", "—", TT, "Cắt khoảng trắng"),
    "E09": ("Tên trường lệch cấp hành chính", "ví dụ HUYEN chứa tên xã mới", CB, ""),
    "E10": ("Giá trị âm hoặc ngoài miền", "—", LOI, ""),
    "E11": ("Lô nhỏ hơn 0,3 ha", _e11_rule(), TT, ""),
    # hàng trống — thường còn lại sau khi xóa phần / xóa hết đỉnh / bấm “Thêm đối tượng” trong bảng thuộc tính
    "E12": ("Hàng trống", "không có hình và mọi ô trống (NULL, rỗng hoặc 0); không xét khóa của tệp, số thứ tự, trường "
                          "biểu thức", CB, "Xóa hàng trống (an toàn)"),
    "E13": ("Lô có hình nhưng chưa nhập thuộc tính", "mọi ô trống (NULL, rỗng hoặc 0)", TT,
            "Điền nhanh bằng gợi ý trong biểu mẫu"),
    "F01": ("Tên xã, tỉnh ghi khác vị trí", "ranh hành chính 2025", CB, "Điền lại bằng công cụ Điền xã / tỉnh"),
    "F02": ("Lô cắt ranh xã", "> 1% diện tích nằm ở xã khác", CB, ""),
    "F03": ("Chồng với lớp tham chiếu", "lớp bạn chọn (rừng tự nhiên, khu bảo tồn, HCV…)", CB, ""),
    "F04": ("Hành lang ven suối chưa tính", "lô giao suối mà trường HLVS bằng 0", CB, "Tính theo độ rộng bạn đặt"),
    "G01": ("CCCD đủ 12 chữ số", "—", CB, ""),
    "G02": ("CCCD và tên mâu thuẫn", "1 số gắn nhiều tên; 1 tên gắn nhiều số", CB, ""),
    "G03": ("Năm sinh hợp lý", "từ 1920 đến năm hiện tại trừ 18", CB, ""),
    "G04": ("Ngày cấp đúng định dạng", "dd/mm/yyyy, không sau hôm nay", CB, ""),
    "G05": ("Diện tích GCN so với diện tích lô", "GCN nhỏ hơn lô hoặc bằng 0", CB, ""),
    "G06": ("Trường cá nhân đang hiện nhãn hoặc nằm trong bản chia sẻ", "—", CB, "Che hoặc bỏ khi xuất"),
    "H01": ("Chuẩn EUDR: WGS84, ít nhất 6 chữ số thập phân", "—", TT, "Xuất bằng Save Features As… (GeoJSON, EPSG:4326)"),
    "H02": ("Lô trên 4 ha phải là vùng", "—", LOI, ""),
    "H03": ("Hình hợp lệ sau khi đổi sang WGS84", "làm tròn 6 chữ số như khi xuất EUDR", LOI, "Sửa như C02"),
}
SAFE_FIXES = {"C02": "makevalid", "C03": "dedup", "C04": "despike", "E08": "trim", "E12": "delete_empty"}
ASK_FIXES = {"E05": "area", "D01": "delete_dup", "E01": "hide_field", "C01": "delete_nogeom"}


@dataclass
class Issue:
    code: str
    severity: str
    fid: int | None
    msg: str
    wkt: str = ""             # vị trí sự cố (hệ của lớp); '' = hình lô
    fid2: int | None = None
    value: float | None = None
    fix: str = ""
    gkey: str = ""
    field: str = ""           # E05, E08: the field reported, the only one the fix may write
    fids: tuple = ()          # E08: the lots reported

    @property
    def group(self) -> str:
        return self.code[0]


# ---------------------------------------------------------------- chạy kiểm tra
class Checker:
    def __init__(self, data: LayerData, params: dict | None = None, admin_index=None, ref_layers=None,
                 stream_geoms=None, catalog: dict | None = None, ignore: set | None = None, progress=None,
                 cancel=None, transform_context=None, today: dt.date | None = None):
        self.d = data
        self.p = dict(DEFAULTS, **(params or {}))
        self.admin = admin_index
        self.refs = ref_layers or []      # [(tên, [QgsGeometry trong hệ của lớp])]
        self.streams = stream_geoms       # [QgsGeometry trong hệ của lớp] hoặc None
        self.catalog = catalog or {}
        self.ignore = ignore or set()
        self.progress = progress
        self.cancel = cancel
        self.tctx = transform_context or QgsProject.instance().transformContext()
        self.today = today or dt.date.today()
        self.issues: list = []
        self.skipped: list = []
        self.n_ignored = 0
        self.idx = {n: i for i, n in enumerate(data.fields)}
        self.metric = {}     # fid → hình theo mét (để đo)
        self.valid = {}      # fid → hình theo mét đã làm hợp lệ (đo diện tích, topology)
        self.area_ha = {}    # fid → diện tích tính (ha)
        self.gk = {}         # fid → dấu vân tay hình
        self.blank_rows = set()   # fid mọi ô trống
        self.empty_rows = set()   # fid hàng trống (không hình + mọi ô trống) — chỉ báo E12, không báo lỗi khác

    # ---- tiện ích
    def add(self, code, fid=None, msg="", severity=None, wkt="", fid2=None, value=None, fix=None, field="", fids=()):
        if fid is not None and code != "E12" and fid in self.empty_rows:
            return      # hàng trống sẽ xóa: lỗi khác của nó chỉ làm rối danh sách
        sev = severity or CATALOG[code][2]
        gk = self.gk.get(fid, "layer") if fid is not None else "layer"
        if f"{code}|{gk}" in self.ignore:
            self.n_ignored += 1
            return
        self.issues.append(Issue(code, sev, fid, msg, wkt, fid2, value,
                                 fix if fix is not None else (SAFE_FIXES.get(code) or ASK_FIXES.get(code, "")), gk,
                                 field, tuple(fids)))

    def val(self, attrs, name):
        i = self.idx.get(name)
        return None if i is None else attrs[i]

    def _stop(self):
        return self.cancel is not None and self.cancel()

    def _prog(self, frac, msg):
        if self.progress is not None:
            self.progress(frac, msg)

    # ---- chạy
    def run(self) -> Report:
        t0 = time.time()
        d = self.d
        names = d.fields
        n_sample = {n: [] for n in names}
        for _fid, _g, attrs in d.feats[:400]:
            for n, v in zip(names, attrs):
                n_sample[n].append(v)
        self.ltype, _c, self.roles, _w = FP.detect_type(names, d.geom_kind, len(d.feats))
        self.personal = FP.personal_fields(names, n_sample)
        self._prepare_geoms()
        self._prepare_rows()
        steps = [("A", self.check_a), ("B", self.check_b), ("C", self.check_c), ("D", self.check_d),
                 ("E", self.check_e), ("F", self.check_f), ("G", self.check_g), ("H", self.check_h)]
        for k, (gname, fn) in enumerate(steps):
            if self._stop():
                raise InterruptedError
            self._prog(k / len(steps), f"Nhóm {gname}: {GROUPS[gname]}")
            try:
                fn()
            except InterruptedError:
                raise
            except Exception as e:  # noqa: BLE001  — một nhóm hỏng không làm hỏng cả báo cáo
                self.skipped.append((gname, f"lỗi khi chạy: {e}"))
        self._prog(1.0, "Đã xong")
        rep = Report(d.name, len(d.feats), self.issues, 0.0, time.time() - t0, self._profile(), self.ltype,
                     self.roles, self.personal, self.n_ignored, self.skipped, self.p, d.crs.authid(),
                     dict(self.area_ha))
        rep.score = score(rep)
        return rep

    def _prepare_rows(self):
        """hàng trống / lô chưa có thuộc tính."""
        d = self.d
        self.row_idx = row_fields(d.fields, d.ftypes, d.pk, d.derived)
        nogeo_layer = d.geom_kind == "none"
        for fid, g, a in d.feats:
            if row_blank(a, self.row_idx):
                self.blank_rows.add(fid)
                if nogeo_layer or g is None or g.isEmpty():
                    self.empty_rows.add(fid)

    def _row_hint(self, attrs, k: int = 4) -> str:
        """Tóm tắt vài ô có dữ liệu của một hàng (bỏ trường cá nhân) để bạn nhận ra hàng."""
        out = []
        first = [self.idx[f] for role in ("tk", "k", "lo", "lot_name", "seq", "species", "year", "area")
                 for f in [self.roles.get(role)] if f and f in self.idx and self.idx[f] in self.row_idx]
        for i in first + [j for j in self.row_idx if j not in first]:
            n = self.d.fields[i]
            if n in self.personal or i >= len(attrs) or blank_value(attrs[i]):
                continue
            v = attrs[i]
            if isinstance(v, str):
                v = " ".join(v.split())
                v = V.to_unicode(v) if V.looks_tcvn3(v) else v
                v = v if len(v) <= 24 else v[:23] + "…"
            elif isinstance(v, float):
                v = vn(v, 4)
            out.append(f"{n} = {v}")
            if len(out) >= k:
                break
        return ", ".join(out) if out else "chỉ còn ô cá nhân"

    def _prepare_geoms(self):
        d = self.d
        crs = d.crs
        self.geographic = crs.isValid() and crs.isGeographic()
        self.unit_m = crs.isValid() and not crs.isGeographic() and crs.mapUnits() == QgsUnitTypes.DistanceUnit.DistanceMeters
        xf = None
        if self.geographic or (crs.isValid() and not self.unit_m):
            # đo trên UTM theo kinh độ tâm lớp (VN: 48N/49N)
            ext = QgsRectangle()
            for _fid, g, _a in d.feats:
                if g is not None and not g.isEmpty():
                    ext.combineExtentWith(g.boundingBox())
            to4326 = QgsCoordinateTransform(crs, QgsCoordinateReferenceSystem("EPSG:4326"), self.tctx)
            try:
                c = to4326.transform(ext.center())
                zone = int((c.x() + 180) // 6) + 1
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.qa:Checker._prepare_geoms", _td_e)
                zone = 48
            utm = QgsCoordinateReferenceSystem(f"EPSG:{32600 + max(1, min(60, zone))}")
            xf = QgsCoordinateTransform(crs, utm, self.tctx)
        # diện tích theo chính sách chung; m là hình ở hệ mét (hệ của lớp hoặc UTM)
        self.calc = AR.Calc(utm if xf is not None else crs, self.tctx, force=AR.policy(crs))
        for fid, g, _a in d.feats:
            self.gk[fid] = gkey_of(g)
            if g is None or g.isEmpty():
                continue
            m = g
            if xf is not None:
                m = QgsGeometry(g)
                try:
                    m.transform(xf)
                except Exception as _td_e:  # noqa: BLE001
                    _log_note("core.qa:Checker._prepare_geoms", _td_e)
                    continue
            self.metric[fid] = m
            v = m if m.isGeosValid() else _polygonal(m.makeValid(), d.geom_kind)
            if v is not None and not v.isEmpty():
                self.valid[fid] = v
                if d.geom_kind == "polygon":
                    self.area_ha[fid] = self.calc.ha(v)

    # ---------------------------------------------------------------- A
    def check_a(self):
        d = self.d
        src = d.source
        path = src.path if src.kind in ("file", "folder") else ""
        ext = os.path.splitext(path)[1].lower()
        size = os.path.getsize(path) if path and os.path.isfile(path) else 0
        fmt = {".shp": "Shapefile", ".gpkg": "GeoPackage", ".geojson": "GeoJSON", ".json": "GeoJSON",
               ".tab": "MapInfo TAB", ".mif": "MapInfo MIF", ".kml": "KML", ".kmz": "KMZ", ".gml": "GML",
               ".csv": "CSV", ".dxf": "DXF", ".sqlite": "SpatiaLite"}.get(ext, src.kind)
        size_txt = (f", {size / 1024 / 1024:.1f} MB" if size >= 1024 * 1024 else f", {size / 1024:.0f} KB") if size \
            else ""
        self.add("A01", None, f"{fmt}{size_txt}, {vn(len(d.feats))} đối tượng, {len(d.fields)} trường")
        if ext in (".geojson", ".json") and d.crs.isValid() and d.crs.authid() not in ("EPSG:4326", "OGC:CRS84"):
            self.add("A02", None, f"GeoJSON đang khai báo {d.crs.authid() or 'hệ riêng'} — chuẩn RFC 7946 chỉ nhận WGS 84; "
                                  "phần mềm khác (web, điện thoại, hệ thống EUDR) có thể đọc sai vị trí. Gửi đi thì "
                                  "xuất bản sao WGS 84")
        if ext == ".shp":
            base = os.path.splitext(path)[0]
            if not any(os.path.exists(base + e) for e in (".cpg", ".CPG")):
                self.add("A03", None, "Thiếu tệp .cpg (khai báo bảng mã): phần mềm khác có thể đọc sai chữ có dấu")
            if size > 2 * 1024 ** 3 or (os.path.exists(base + ".dbf") and os.path.getsize(base + ".dbf") > 2 * 1024 ** 3):
                self.add("A03", None, "Tệp vượt 2 GB — giới hạn của Shapefile; nên chuyển sang GeoPackage")
            long_names = [n for n in d.fields if len(n.encode("utf-8")) >= 10]
            if long_names:
                self.add("A03", None, f"{len(long_names)} trường có tên dài 10 byte (giới hạn Shapefile): tên có thể đã bị "
                                      "cắt khi lưu", severity=TT)
        # A04 bảng mã
        for n in d.fields:
            if d.ftypes.get(n) != "text":
                continue
            vals = [a[self.idx[n]] for _f, _g, a in d.feats[:3000]]
            det = V.detect(v for v in vals if isinstance(v, str))
            if det.n_tcvn and det.n_uni:
                self.add("A04", None, f"Trường {n}: lẫn lộn TCVN3 ({det.n_tcvn} ô) và Unicode ({det.n_uni} ô)")
            elif det.n_tcvn and det.n_tcvn >= max(1, 0.3 * det.n_text):
                self.add("A04", None, f"Trường {n}: chữ TCVN3 ({det.n_tcvn} ô) — bật ô “TCVN3 → Unicode” ở bảng thuộc "
                                      "tính để đọc", severity=TT)
        # A05 tên trùng khi bỏ dấu
        seen = defaultdict(list)
        for n in d.fields:
            seen[FP.norm(n)].append(n)
        for _k, ns in seen.items():
            if len(ns) > 1:
                self.add("A05", None, "Các trường trùng tên khi bỏ dấu, hoa thường: " + ", ".join(ns))
        # A06 chữ số thập phân
        if self.unit_m:
            dec = int(self.p["decimals"])
            nover = sum(1 for _fid, g, _a in d.feats if g is not None and not g.isEmpty() and _decimals_over(g, dec))
            if nover:
                self.add("A06", None, f"{nover} lô có tọa độ quá {dec} chữ số thập phân (đơn vị mét: 3 chữ số = 1 mm) — "
                                      "không sai, chỉ làm tệp nặng; làm tròn khi xuất", value=nover)

    # ---------------------------------------------------------------- B
    def check_b(self):
        d = self.d
        crs = d.crs
        if not crs.isValid() or not crs.authid() and not crs.toProj():
            self.add("B01", None, "Lớp chưa có hệ tọa độ (hoặc hệ không đọc được): chọn đúng hệ VN-2000 / kinh tuyến "
                                  "trục theo hồ sơ trước khi làm việc khác")
            return
        proj = crs.toProj() or ""
        lon0 = re.search(r"\+lon_0=([-\d.]+)", proj)
        k0 = re.search(r"\+k(?:_0)?=([-\d.]+)", proj)
        is_tm = "+proj=tmerc" in proj
        is_utm = "+proj=utm" in proj
        vn2000 = "VN-2000" in crs.description() or "vn2000" in proj.replace("-", "").lower() or \
            ("+towgs84=-191.904" in proj) or crs.authid() in ("EPSG:4756",) or \
            (crs.authid().startswith("EPSG:") and 3405 <= int(crs.authid()[5:] or 0) <= 3406) or \
            (crs.authid().startswith("EPSG:") and (5896 <= int(crs.authid()[5:] or 0) <= 5899 or
                                                   9205 <= int(crs.authid()[5:] or 0) <= 9218))
        # vị trí tâm lớp (kinh độ, vĩ độ)
        ext = QgsRectangle()
        for _fid, g, _a in d.feats:
            if g is not None and not g.isEmpty():
                ext.combineExtentWith(g.boundingBox())
        if ext.isEmpty():
            return
        to4326 = QgsCoordinateTransform(crs, QgsCoordinateReferenceSystem("EPSG:4326"), self.tctx)
        try:
            c = to4326.transform(ext.center())
            lo = to4326.transform(QgsPointXY(ext.xMinimum(), ext.yMinimum()))
            hi = to4326.transform(QgsPointXY(ext.xMaximum(), ext.yMaximum()))
        except Exception:  # noqa: BLE001
            self.add("B04", None, "Không đổi được vị trí lớp sang kinh độ / vĩ độ: hệ tọa độ có thể sai")
            return
        self.center_ll = (c.x(), c.y())
        # B04: ngoài lãnh thổ / ngoài múi
        province = ""
        if self.admin is not None:
            try:
                from .admin_index import TINH

                u = self.admin.units_at([(c.x(), c.y())], TINH)[0]
                province = u.name if u is not None else ""
                if u is None:
                    self.add("B04", None, f"Tâm lớp ({c.y():.4f}°B, {c.x():.4f}°Đ) không nằm trong ranh 34 tỉnh: kiểm tra "
                                          "hệ tọa độ (nhầm kinh tuyến trục, nhầm múi, đảo trục X/Y)")
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.qa:Checker.check_b", _td_e)
                province = ""
        else:
            x0, y0, x1, y1 = R.VN_BBOX
            if not (x0 <= c.x() <= x1 and y0 <= c.y() <= y1):
                self.add("B04", None, f"Tâm lớp ({c.y():.4f}°B, {c.x():.4f}°Đ) nằm ngoài lãnh thổ Việt Nam: kiểm tra hệ "
                                      "tọa độ")
        if is_tm and lon0:
            l0 = float(lon0.group(1))
            far = max(abs(lo.x() - l0), abs(hi.x() - l0))
            if far > 1.5 + 0.05:
                self.add("B04", None, f"Dữ liệu cách kinh tuyến trục {R.fmt_deg(l0)} tới {vn(far, 2)}° (> 1,5°): ngoài múi "
                                      "chiếu 3°, nghi khai báo sai kinh tuyến trục", value=far)
        # B02: kinh tuyến trục theo tỉnh
        if is_tm and lon0 and vn2000 and province:
            l0 = float(lon0.group(1))
            allowed = R.ktt_for(province)
            if allowed and not any(abs(l0 - a) < 1e-6 for a in allowed):
                self.add("B02", None, f"Kinh tuyến trục {R.fmt_deg(l0)} không có trong danh sách của {province} ("
                                      + ", ".join(R.fmt_deg(a) for a in allowed) + f") — {R.KTT_SOURCE}. Đối chiếu hồ "
                                      "sơ gốc trước khi sửa")
        elif is_tm and vn2000 and not province and self.admin is None:
            self.skipped.append(("B02", "cần ranh hành chính tỉnh (bản này không kèm)"))
        # B03: hệ số tỷ lệ
        if k0:
            k = float(k0.group(1))
            if is_tm and vn2000 and abs(k - 0.9999) > 1e-9:
                self.add("B03", None, f"Hệ số tỷ lệ k0 = {k:g}; VN-2000 múi 3° dùng 0,9999 (múi 6° dùng 0,9996)")
        elif is_utm:
            pass
        # B05: phép chuyển datum
        if vn2000 and crs.authid() != "EPSG:4326":
            try:
                t = QgsCoordinateTransform(crs, QgsCoordinateReferenceSystem("EPSG:4326"), self.tctx)
                op = t.coordinateOperation() or ""
                if not op:
                    from qgis.core import QgsDatumTransform

                    ops = QgsDatumTransform.operations(crs, QgsCoordinateReferenceSystem("EPSG:4326"))
                    op = ops[0].proj if ops else ""
                txt = op.replace(" ", "")
                seven = "+proj=helmert" in txt and all(f"+{p}=" in txt for p in ("rx", "ry", "rz", "s"))
                if "+towgs84=" in txt:
                    nums = re.search(r"\+towgs84=([-\d.,e]+)", txt)
                    seven = bool(nums) and len(nums.group(1).split(",")) >= 7
                if txt and not seven:
                    self.add("B05", None, "Phép chuyển VN-2000 → WGS 84 của project không phải bộ 7 tham số (QĐ 05/2007): "
                                          "vị trí trên ảnh vệ tinh, EUDR có thể lệch ~0,7 m. Đặt lại: Project ▸ "
                                          "Properties ▸ Transformations ▸ chọn VN-2000 to WGS 84 (2)")
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.qa:Checker.check_b", _td_e)

    # ---------------------------------------------------------------- C
    def check_c(self):
        d = self.d
        p = self.p
        poly = d.geom_kind == "polygon"
        tol = p["dup_mm"] / 1000.0
        for k, (fid, g, a) in enumerate(d.feats):
            if k % 500 == 0 and self._stop():
                raise InterruptedError
            if g is None or g.isEmpty():
                if d.geom_kind == "none" or fid in self.empty_rows:
                    continue        # bảng không có hình; hàng trống báo ở E12
                self.add("C01", fid, "Không có hình nhưng còn dữ liệu (" + self._row_hint(a) + ") — vẽ lại hình nếu "
                         "cần giữ, hoặc xóa hàng")
                continue
            if not g.isGeosValid():
                errs = g.validateGeometry(QgsGeometry.ValidationMethod.ValidatorGeos)
                where = ""
                if errs and errs[0].hasWhere():
                    w = errs[0].where()
                    where = QgsGeometry.fromPointXY(QgsPointXY(w.x(), w.y())).asWkt()
                self.add("C02", fid, "Hình không hợp lệ: " + (errs[0].what() if errs else "GEOS báo lỗi"), wkt=where)
            if not poly:
                continue
            m = self.metric.get(fid, g)
            dups = dup_vertices(m, tol)
            if dups:
                self.add("C03", fid, f"{len(dups)} đỉnh trùng (cách nhau < {p['dup_mm']:g} mm)", value=len(dups))
            sp = spikes(m, p["spike_deg"])
            if sp:
                self.add("C04", fid, f"{len(sp)} gai nhọn (góc nhỏ nhất {vn(min(a for _x, _y, a in sp), 2)}°)",
                         value=len(sp))
            holes = sum(1 for _r, h in _rings(g) if h)
            if holes:
                self.add("C05", fid, f"Lô có {holes} lỗ thủng bên trong", value=holes)
            v = self.valid.get(fid)
            if v is None:
                continue
            apart = _parts_apart(v, p["parts_m"])
            if apart > p["parts_m"]:
                self.add("C06", fid, f"Lô gồm {len(v.asMultiPolygon())} phần, có phần cách phần khác {apart:.0f} m",
                         value=apart)
            # mảnh nhỏ
            parts = v.asMultiPolygon() if v.isMultipart() else [v.asPolygon()]
            tiny = [pp for pp in parts if pp and QgsGeometry.fromPolygonXY(pp).area() < p["tiny_ha"] * 10000]
            if tiny:
                a = min(QgsGeometry.fromPolygonXY(pp).area() for pp in tiny)
                self.add("C07", fid, (f"Lô chỉ {a:.0f} m²" if len(parts) == 1 else
                                      f"{len(tiny)} phần nhỏ hơn {p['tiny_ha'] * 10000:.0f} m² (nhỏ nhất {a:.0f} m²)"),
                         value=a)
            per = v.length()
            ar = v.area()
            if per > 0 and ar > 0:
                comp = 4 * math.pi * ar / (per * per)
                if comp < p["thin"]:
                    self.add("C08", fid, f"Hình quá mảnh (độ đặc 4πA/P² = {vn(comp, 3)})", value=comp)

    # ---------------------------------------------------------------- D
    def check_d(self):
        d = self.d
        if d.geom_kind != "polygon":
            return
        p = self.p
        idx = QgsSpatialIndex()
        geoms = dict(self.valid)
        for fid, g in geoms.items():
            idx.addFeature(fid, g.boundingBox())
        done = set()
        near = p["near_m"]
        n = len(geoms)
        to_layer = self._metric_to_layer()
        for k, (fid, g) in enumerate(geoms.items()):
            if k % 200 == 0:
                if self._stop():
                    raise InterruptedError
                self._prog(0.375 + 0.12 * k / max(1, n), f"Topology: {vn(k)}/{vn(n)} lô")
            bb = g.boundingBox()
            bb.grow(near)
            eng = QgsGeometry.createGeometryEngine(g.constGet())
            eng.prepareGeometry()
            for o in idx.intersects(bb):
                if o == fid or (min(o, fid), max(o, fid)) in done:
                    continue
                done.add((min(o, fid), max(o, fid)))
                h = geoms[o]
                if eng.intersects(h.constGet()):
                    if eng.touches(h.constGet()):
                        continue
                    inter = g.intersection(h)
                    a = inter.area() if inter is not None else 0.0
                    if a <= 0:
                        continue
                    a_min = min(g.area(), h.area())
                    if a_min > 0 and a >= 0.999 * max(g.area(), h.area()) and abs(g.area() - h.area()) < 1e-3 * a_min:
                        self.add("D01", max(fid, o), f"Trùng hình với lô fid {min(fid, o)}", fid2=min(fid, o),
                                 wkt=to_layer(inter), value=a)
                    elif a > p["overlap_m2"]:
                        sev = LOI if a >= p["overlap_err_m2"] else CB
                        self.add("D02", fid, f"Chồng lấn {vn(a)} m² với lô fid {o}", severity=sev,
                                 fid2=o, wkt=to_layer(inter), value=a)
                elif near > 0:
                    dist = g.distance(h)
                    if p["dup_mm"] / 1000.0 <= dist < near and _near_len(g, h, near) >= 2.0:
                        self.add("D04", fid, f"Ranh cách lô fid {o} chỉ {vn(dist, 2)} m mà không chạm", fid2=o, value=dist,
                                 wkt=to_layer(g.shortestLine(h)))
        # D03: khe hở / vùng trống = lỗ của hợp các lô, trừ lỗ thủng của chính một lô
        if self._stop():
            raise InterruptedError
        self._prog(0.5, "Topology: tìm khe hở")
        own_holes = []
        for fid, g in geoms.items():
            for ring, hole in _rings(g):
                if hole:
                    own_holes.append(QgsGeometry.fromPolygonXY([ring]))
        tol = 0.01  # khép kín khe < 2 cm (lệch số, đỉnh không chung) trước khi tìm lỗ của hợp các lô
        try:
            u = QgsGeometry.unaryUnion([_buffer(g, tol) for g in geoms.values()])
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.qa:Checker.check_d", _td_e)
            u = None
        if u is None or u.isEmpty():
            return
        hole_idx = QgsSpatialIndex()
        for i, hg in enumerate(own_holes):
            hole_idx.addFeature(i, hg.boundingBox())
        gap_m2 = p["gap_ha"] * 10000
        for ring, hole in _rings(u):
            if not hole:
                continue
            hg = _buffer(QgsGeometry.fromPolygonXY([ring]), tol)
            a = hg.area()
            if a <= 0.05:
                continue
            pt = hg.pointOnSurface()
            mine = any(own_holes[i].contains(pt) and abs(own_holes[i].area() - a) < 0.02 * a + 0.05
                       for i in hole_idx.intersects(hg.boundingBox()))
            if mine:
                continue
            if a < gap_m2:
                self.add("D03", None, f"Khe hở {vn(a)} m² giữa các lô", wkt=to_layer(hg), value=a)
            else:
                self.add("D03", None, f"Vùng trống {vn(a / 10000, 2)} ha giữa các lô", wkt=to_layer(hg), value=a,
                         severity=CB)

    def _metric_to_layer(self):
        """Hàm đổi hình từ hệ đo (mét) về hệ của lớp → WKT."""
        d = self.d
        if self.unit_m:
            return lambda g: g.asWkt() if g is not None else ""
        ext = QgsRectangle()
        for _fid, g, _a in d.feats:
            if g is not None and not g.isEmpty():
                ext.combineExtentWith(g.boundingBox())
        to4326 = QgsCoordinateTransform(d.crs, QgsCoordinateReferenceSystem("EPSG:4326"), self.tctx)
        try:
            zone = int((to4326.transform(ext.center()).x() + 180) // 6) + 1
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.qa:Checker._metric_to_layer", _td_e)
            zone = 48
        back = QgsCoordinateTransform(QgsCoordinateReferenceSystem(f"EPSG:{32600 + zone}"), d.crs, self.tctx)

        def f(g):
            if g is None:
                return ""
            h = QgsGeometry(g)
            try:
                h.transform(back)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.qa:Checker._metric_to_layer.f", _td_e)
                return ""
            return h.asWkt()

        return f

    # ---------------------------------------------------------------- E
    def _values(self, name):
        i = self.idx[name]
        return [(fid, a[i]) for fid, _g, a in self.d.feats]

    @staticmethod
    def _empty(v) -> bool:
        return v is None or (isinstance(v, str) and not v.strip()) or str(v) == "NULL"

    def _planted_map(self) -> dict:
        """{fid: True / False / None} — lô có năm trồng không, theo trạng thái / loại đất loại rừng / nguồn gốc rừng."""
        from . import ldlr as LD

        cached = getattr(self, "_planted_cache", None)
        if cached is not None:
            return cached
        r = self.roles
        cols = [(role, r.get(role)) for role in ("origin", "plant_origin", "landuse", "status", "species") if r.get(role)]
        out = {}
        for fid, _g, a in self.d.feats:
            p = None
            for role, f in cols:
                p = LD.planted(self.val(a, f), role)
                if p is not None:
                    break
            out[fid] = p
        self._planted_cache = out
        return out

    def _num(self, v):
        return number(v)

    def check_e(self):
        d = self.d
        p = self.p
        r = self.roles
        # E01 / E02
        for n in d.fields:
            vals = [a[self.idx[n]] for _f, _g, a in d.feats]
            ne = [v for v in vals if not self._empty(v)]
            if not ne:
                self.add("E01", None, f"Trường {n} trống hoàn toàn", fix="hide_field")
                continue
            distinct = {str(v).strip() for v in ne}
            if len(distinct) == 1 and len(ne) == len(vals) and len(vals) > 1:
                same = "0" if distinct in ({"0"}, {"0.0"}) else "cùng giá trị"
                self.add("E02", None, f"Trường {n} chỉ có một giá trị cho mọi lô ({same})")
        # E03 trường cốt lõi
        if self.ltype == "lo_rung":
            need = [("tk", "tiểu khu"), ("k", "khoảnh"), ("lo", "lô"), ("area", "diện tích"), ("species", "loài cây"),
                    ("year", "năm trồng"), ("owner", "chủ rừng")]
            miss, empty = [], []
            for role, lab in need:
                f = r.get(role)
                if not f:
                    miss.append(lab)
                elif all(self._empty(v) for _fid, v in self._values(f)):
                    empty.append(f"{lab} ({f})")
            if miss:
                self.add("E03", None, "Thiếu trường: " + ", ".join(miss))
            if empty:
                self.add("E03", None, "Trường có nhưng trống hoàn toàn: " + ", ".join(empty))
        # E04 khóa lô trùng
        if all(r.get(k) for k in ("tk", "k", "lo")):
            groups = defaultdict(list)
            for fid, _g, a in d.feats:
                if fid in self.empty_rows:
                    continue
                key = tuple(FP.norm(str(self.val(a, r[k]) or "")) for k in ("tk", "k", "lo"))
                groups[key].append(fid)
            dup_groups = {k: v for k, v in groups.items() if len(v) > 1}
            for key, fids in dup_groups.items():
                why = "lô trống" if not key[2] else "trùng"
                for fid in fids:
                    self.add("E04", fid, f"Khóa tiểu khu–khoảnh–lô {why}: {len(fids)} lô cùng khóa "
                                         f"(fid {', '.join(str(x) for x in fids[:6])}{'…' if len(fids) > 6 else ''})")
        # E05 diện tích
        af = r.get("area")
        if af and d.geom_kind == "polygon":
            for fid, v in self._values(af):
                calc = self.area_ha.get(fid)
                if calc is None or calc <= 0:
                    continue
                rec = self._num(v)
                if rec is None or rec == 0:
                    self.add("E05", fid, f"Trường {af} trống hoặc bằng 0 (tính được {vn(calc, 4)} ha)", value=calc,
                             field=af)
                    continue
                # đơn vị: m² nếu số ghi gấp ~10.000 lần
                if rec > 50 * calc and abs(rec / 10000 - calc) / calc < 0.5:
                    rec = rec / 10000
                pct = abs(rec - calc) / calc * 100
                if pct > p["area_err_pct"]:
                    self.add("E05", fid, f"Diện tích ghi {vn(rec, 4)} ha lệch {vn(pct, 1)}% so với tính {vn(calc, 4)} ha",
                             value=pct, field=af)
                elif pct > p["area_pct"]:
                    self.add("E05", fid, f"Diện tích ghi {vn(rec, 4)} ha lệch {vn(pct, 1)}% so với tính {vn(calc, 4)} ha",
                             severity=CB, value=pct, field=af)
        # E06 năm / tháng trồng — không báo thiếu cho lô không phải rừng trồng (rừng tự nhiên, đất trống, mặt nước…)
        yf, mf = r.get("year"), r.get("month")
        if yf:
            planted = self._planted_map()
            for fid, v in self._values(yf):
                y = self._num(v)
                if y is None or y == 0:
                    if planted.get(fid) is False:
                        continue
                    self.add("E06", fid, f"Thiếu năm trồng ({yf})")
                elif not (1990 <= y <= self.today.year):
                    self.add("E06", fid, f"Năm trồng {int(y)} ngoài khoảng 1990–{self.today.year}", value=y)
        if mf:
            for fid, v in self._values(mf):
                m = self._num(v)
                if m is None:
                    continue
                if not (1 <= m <= 12) or m != int(m):
                    self.add("E06", fid, f"Tháng trồng {m:g} không hợp lệ (1–12)", value=m)
        # E07 giá trị gần giống / ngoài danh mục
        for role in ("species", "landuse", "status"):
            f = r.get(role)
            if not f or d.ftypes.get(f) != "text":
                continue
            vals = [(fid, " ".join(str(v).split())) for fid, v in self._values(f) if not self._empty(v)]
            cnt = Counter(V.to_unicode(v) if V.looks_tcvn3(v) else v for _fid, v in vals)
            cat = [c for c in self.catalog.get(role, [])]
            folded = {}
            for v, c in cnt.items():
                folded.setdefault(FP.norm(v), []).append((v, c))
            for fid, raw in vals:
                v = V.to_unicode(raw) if V.looks_tcvn3(raw) else raw
                if cat:
                    if FP.norm(v) not in {FP.norm(x) for x in cat}:
                        best = _closest(v, cat)
                        self.add("E07", fid, f"{f} = “{v}” không có trong danh mục" + (f"; gần nhất: “{best}”" if best
                                                                                     else ""))
                    continue
                if cnt[v] <= 2 and len(cnt) > 1:
                    best = _closest(v, [x for x, c in cnt.items() if c > cnt[v] and x != v])
                    if best and _codeish(v) and _codeish(best) and FP.norm(v) != FP.norm(best):
                        best = ""               # mã ngắn khác nhau một ký tự là mã khác (DT1 / DT2, TXB / TXG, IIa / IIb)
                    if best:
                        self.add("E07", fid, f"{f} = “{v}” gần giống “{best}” ({cnt[best]} lô) — nghi gõ sai")
        # E08 khoảng trắng / hoa thường
        for n in d.fields:
            if d.ftypes.get(n) != "text" or n in self.personal:
                continue
            bad = []
            forms = defaultdict(set)
            for fid, v in self._values(n):
                if not isinstance(v, str) or not v:
                    continue
                if extra_space(v):
                    bad.append(fid)
                forms[" ".join(v.split()).lower()].add(" ".join(v.split()))
            mixed = sum(1 for s in forms.values() if len(s) > 1)
            if bad:
                self.add("E08", None, f"Trường {n}: {len(bad)} ô có khoảng trắng thừa", value=len(bad), fix="trim",
                         field=n, fids=bad)
            if mixed:
                self.add("E08", None, f"Trường {n}: {mixed} giá trị viết hoa / thường không thống nhất", value=mixed,
                         fix="")
        # E09 tên trường lệch cấp
        if self.admin is None and r.get("district"):
            self.skipped.append(("E09", "cần ranh hành chính xã (bản này không kèm)"))
        if self.admin is not None and r.get("district"):
            try:
                from .admin_index import XA

                names_xa = {FP.norm(u.name) for u in self.admin.units() if getattr(u, "level", None) == XA}
                vals = [str(v) for _fid, v in self._values(r["district"]) if not self._empty(v)]
                hit = sum(1 for v in vals if FP.norm(V.to_unicode(v) if V.looks_tcvn3(v) else v) in names_xa)
                if vals and hit >= 0.5 * len(vals):
                    self.add("E09", None, f"Trường {r['district']} (huyện) đang chứa tên xã 2025 ở {hit}/{len(vals)} lô — "
                                          "từ 01/7/2025 không còn cấp huyện; nên đổi tên trường cho đúng nội dung")
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.qa:Checker.check_e", _td_e)
        # E10 âm / ngoài miền
        for n in d.fields:
            if d.ftypes.get(n) not in ("int", "real"):
                continue
            k = FP.norm(n)
            neg = [fid for fid, v in self._values(n) if (self._num(v) or 0) < 0]
            if neg and (k in ("dientich", "dt", "dtha", "dientichha", "dientichsodo", "namtrong", "d13", "hvn", "matdo")
                        or "dientich" in k or k.startswith("dt") or "hlvs" in k):
                for fid in neg:
                    self.add("E10", fid, f"{n} âm")
            if "pct" in k or "phantram" in k or k.endswith("tyle"):
                for fid, v in self._values(n):
                    x = self._num(v)
                    if x is not None and x > 100:
                        self.add("E10", fid, f"{n} = {x:g} > 100%")
        # E11 lô < 0,3 ha (trừ khi cả diện tích của chủ nhỏ hơn)
        if self.ltype in ("lo_rung", "khac", "thua_dat") and d.geom_kind == "polygon" and self.area_ha:
            mn = p["min_ha"]
            owner_total = defaultdict(float)
            okey = {}
            of, idf, bf = r.get("owner"), r.get("idno"), r.get("birth")
            for fid, _g, a in d.feats:
                k = "|".join(FP.norm(str(self.val(a, x) or "")) for x in (of, idf, bf) if x) or f"fid{fid}"
                okey[fid] = k
                owner_total[k] += self.area_ha.get(fid, 0.0)
            small = [(fid, ha) for fid, ha in self.area_ha.items() if ha < mn and owner_total[okey.get(fid, "")] >= mn]
            for fid, ha in small:
                self.add("E11", fid, f"Lô {vn(ha, 3)} ha < {vn(mn, 1)} ha (ngưỡng lô kiểm kê rừng)", value=ha)
        # E12 hàng trống / E13 lô có hình nhưng chưa có thuộc tính
        nogeo_layer = d.geom_kind == "none"
        for fid in sorted(self.empty_rows):
            self.add("E12", fid, "Hàng trống: không có hình, mọi ô trống" if not nogeo_layer else "Hàng trống: mọi ô trống")
        if not nogeo_layer:
            shaped = [fid for fid, g, _a in d.feats if g is not None and not g.isEmpty()]
            blank_shaped = [fid for fid in shaped if fid in self.blank_rows]
            if blank_shaped and len(blank_shaped) == len(shaped) and len(shaped) > 1:
                self.add("E13", None, f"Cả {vn(len(shaped))} lô có hình nhưng chưa nhập thuộc tính nào")
            else:
                for fid in blank_shaped:
                    self.add("E13", fid, "Lô có hình nhưng chưa nhập thuộc tính nào (điền nhanh: mở biểu mẫu, bấm ▾ "
                                         "cạnh từng ô)")

    # ---------------------------------------------------------------- F
    def check_f(self):
        d = self.d
        r = self.roles
        if d.geom_kind != "polygon":
            return
        if self.admin is not None and (r.get("commune") or r.get("province")):
            try:
                self._check_admin()
            except Exception as e:  # noqa: BLE001
                self.skipped.append(("F01", f"không đọc được ranh xã: {e}"))
        elif self.admin is None:
            self.skipped.append(("F01–F02", "cần ranh hành chính xã (bản này không kèm)"))
        # F03 lớp tham chiếu
        for name, geoms in self.refs:
            idx = QgsSpatialIndex()
            for i, g in enumerate(geoms):
                idx.addFeature(i, g.boundingBox())
            for fid, g, _a in d.feats:
                if g is None or g.isEmpty():
                    continue
                for i in idx.intersects(g.boundingBox()):
                    h = geoms[i]
                    if g.intersects(h) and not g.touches(h):
                        inter = g.intersection(h)
                        a = self._area_m2(inter)
                        if a > self.p["overlap_m2"]:
                            self.add("F03", fid, f"Chồng {vn(a)} m² với lớp “{name}”",
                                     wkt=inter.asWkt(), value=a)
        # F04 hành lang ven suối
        hl = [n for n in d.fields if "hlvs" in FP.norm(n)]
        if hl:
            all_zero = all((self._num(a[self.idx[n]]) or 0) == 0 for n in hl for _f, _g, a in d.feats)
            if self.streams:
                sidx = QgsSpatialIndex()
                for i, s in enumerate(self.streams):
                    sidx.addFeature(i, s.boundingBox())
                for fid, g, a in d.feats:
                    if g is None or g.isEmpty():
                        continue
                    if all((self._num(a[self.idx[n]]) or 0) == 0 for n in hl) and any(
                            g.intersects(self.streams[i]) for i in sidx.intersects(g.boundingBox())):
                        w = self.p.get("hlvs_m", 0) or 0
                        extra = ""
                        if w > 0:
                            strip = QgsGeometry.unaryUnion([self.streams[i] for i in sidx.intersects(g.boundingBox())])
                            strip = strip.buffer(w, 8).intersection(g)
                            extra = f"; hành lang {w:g} m mỗi bên ≈ {vn(self._area_m2(strip))} m²"
                        self.add("F04", fid, "Lô có suối chảy qua mà các trường HLVS đều bằng 0" + extra)
            elif all_zero:
                self.add("F04", None, f"{len(hl)} trường HLVS ({', '.join(hl)}) đều bằng 0 ở mọi lô — chọn lớp suối để "
                                      "kiểm lô nào có suối chảy qua", severity=TT)

    def _area_m2(self, g) -> float:
        if getattr(self, "_calc_src", None) is None:
            self._calc_src = AR.Calc(self.d.crs, self.tctx)
        return self._calc_src.m2(g)

    def _check_admin(self):
        from osgeo import ogr

        from .admin_index import TINH, XA

        d = self.d
        r = self.roles
        to4326 = QgsCoordinateTransform(d.crs, QgsCoordinateReferenceSystem("EPSG:4326"), self.tctx)
        cf, pf = r.get("commune"), r.get("province")
        cross = self.p["cross_pct"] / 100.0
        for fid, g, a in d.feats:
            if g is None or g.isEmpty():
                continue
            h = QgsGeometry(g)
            try:
                h.transform(to4326)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.qa:Checker._check_admin", _td_e)
                continue
            pt = h.pointOnSurface().asPoint()
            ux = self.admin.units_at([(pt.x(), pt.y())], XA)[0]
            ut = self.admin.units_at([(pt.x(), pt.y())], TINH)[0]
            for fname, unit, lab in ((cf, ux, "xã"), (pf, ut, "tỉnh")):
                if not fname or unit is None:
                    continue
                v = self.val(a, fname)
                if self._empty(v):
                    continue
                s = V.to_unicode(str(v)) if V.looks_tcvn3(str(v)) else str(v)
                names = {FP.norm(unit.name)} | {FP.norm(x) for x in (unit.old_names() or [])}
                vv = FP.norm(re.sub(r"(?i)^(xã|phường|thị trấn|đặc khu|tỉnh|thành phố|tp\.?)\s+", "", s.strip()))
                if vv and vv not in names and not any(vv in x or x in vv for x in names if len(x) >= 4):
                    self.add("F01", fid, f"Trường {fname} ghi {lab} khác vị trí lô theo ranh 2025 ({lab} tại lô: "
                                         f"{unit.name})")
            og = ogr.CreateGeometryFromWkt(h.asWkt())
            if og is None:
                continue
            ov = [(u, s) for u, s in self.admin.overlap(og, XA) if s >= 0.001]
            if len(ov) > 1 and ov[0][1] < 1 - cross:
                self.add("F02", fid, "Lô vắt " + ", ".join(f"{u.name} {s * 100:.0f}%" for u, s in ov[:3]),
                         value=(1 - ov[0][1]) * 100)

    # ---------------------------------------------------------------- G
    def check_g(self):
        d = self.d
        per = self.personal
        r = self.roles
        id_fields = [n for n, k in per.items() if k == "cccd" and FP.norm(n) not in ("cccdchong", "cccdvo")]
        idf = r.get("idno") if r.get("idno") in id_fields else (id_fields[0] if id_fields else None)
        name_f = r.get("owner") or next((n for n, k in per.items() if k == "ten"), None)
        birth_f = r.get("birth") or next((n for n, k in per.items() if k == "namsinh"), None)
        if idf:
            missing = 0
            for fid, v in self._values(idf):
                if self._empty(v):
                    missing += 1
                    continue
                s = re.sub(r"[\s.]", "", str(v))
                if isinstance(v, float) and v.is_integer():
                    s = str(int(v))
                if not re.fullmatch(r"\d{12}", s):
                    kind = "CMND 9 số (cũ)" if re.fullmatch(r"\d{9}", s) else f"{len(re.sub(r'[^0-9]', '', s))} chữ số"
                    self.add("G01", fid, f"Số CCCD ({idf}) không đủ 12 chữ số: {kind}")
            if missing:
                self.add("G01", None, f"{missing} lô chưa có số CCCD ({idf})", severity=TT, value=missing)
        # G02 mâu thuẫn
        if idf and name_f:
            by_id = defaultdict(set)
            by_name = defaultdict(set)
            fids_id = defaultdict(list)
            fids_name = defaultdict(list)
            for fid, _g, a in d.feats:
                iv, nv = self.val(a, idf), self.val(a, name_f)
                if self._empty(iv) or self._empty(nv):
                    continue
                i_s = re.sub(r"\D", "", str(int(iv) if isinstance(iv, float) and iv.is_integer() else iv))
                n_s = FP.norm(V.to_unicode(str(nv)) if V.looks_tcvn3(str(nv)) else str(nv))
                b_s = FP.norm(str(self.val(a, birth_f) or "")) if birth_f else ""
                by_id[i_s].add(n_s)
                fids_id[i_s].append(fid)
                by_name[(n_s, b_s)].add(i_s)
                fids_name[(n_s, b_s)].append(fid)
            for k, s in by_id.items():
                if len(s) > 1:
                    fl = fids_id[k]
                    self.add("G02", fl[0], f"Một số CCCD gắn {len(s)} tên khác nhau ở {len(fl)} lô (fid "
                                           f"{', '.join(map(str, fl[:6]))})")
            for k, s in by_name.items():
                if len(s) > 1:
                    fl = fids_name[k]
                    self.add("G02", fl[0], f"Một người (tên{' + năm sinh' if birth_f else ''}) gắn {len(s)} số CCCD ở "
                                           f"{len(fl)} lô (fid {', '.join(map(str, fl[:6]))})")
        # G03 năm sinh
        if birth_f:
            hi = self.today.year - 18
            for fid, v in self._values(birth_f):
                if self._empty(v):
                    continue
                m = re.search(r"(19|20)\d{2}", str(v))
                if not m:
                    self.add("G03", fid, f"Năm sinh ({birth_f}) không đọc được")
                    continue
                y = int(m.group(0))
                if not (1920 <= y <= hi):
                    self.add("G03", fid, f"Năm sinh ({birth_f}) ngoài khoảng 1920–{hi}")
        # G04 ngày cấp
        for n, k in per.items():
            if k not in ("ngaycap",) and not (k == "gcn" and "ngay" in FP.norm(n)):
                continue
            for fid, v in self._values(n):
                if self._empty(v):
                    continue
                dd = _parse_date(v)
                if dd is None:
                    self.add("G04", fid, f"{n}: không đúng dạng ngày dd/mm/yyyy")
                elif dd > self.today:
                    self.add("G04", fid, f"{n}: ngày cấp sau hôm nay")
        # G05 diện tích GCN
        adf = r.get("area_doc")
        if adf and self.area_ha:
            pairs = [(fid, self._num(v), self.area_ha.get(fid)) for fid, v in self._values(adf)]
            ratios = sorted(x / y for _f, x, y in pairs if x and y)
            m2 = bool(ratios) and ratios[len(ratios) // 2] > 100
            zero = 0
            for fid, x, y in pairs:
                if y is None:
                    continue
                if not x:
                    zero += 1
                    self.add("G05", fid, f"Diện tích giấy chứng nhận ({adf}) trống hoặc bằng 0")
                    continue
                xh = x / 10000 if m2 else x
                if xh < y * 0.99:
                    self.add("G05", fid, f"Diện tích GCN {vn(xh, 4)} ha nhỏ hơn diện tích lô {vn(y, 4)} ha "
                                         f"({vn((y - xh) / y * 100, 1)}%)", value=(y - xh) / y * 100)
        # G06 trường cá nhân trên nhãn
        if d.label_expr:
            used = [n for n in per if re.search(r'"' + re.escape(n) + r'"|\b' + re.escape(n) + r"\b", d.label_expr)]
            risky = [n for n in used if FP.SENSITIVITY.get(per[n], 0) >= 2 and "td_che_so" not in d.label_expr]
            if risky:
                self.add("G06", None, "Nhãn đang hiện trường cá nhân: " + ", ".join(risky) + " — che (td_che_so) hoặc bỏ "
                                      "trước khi in / chia sẻ")

    # ---------------------------------------------------------------- H
    def check_h(self):
        d = self.d
        if d.crs.isValid() and d.crs.authid() != "EPSG:4326":
            self.add("H01", None, f"Lớp đang ở {d.crs.authid() or 'hệ riêng'}: khi nộp EUDR phải đổi sang WGS 84, tọa "
                                  "độ ≥ 6 chữ số thập phân — xuất bằng Export ▸ Save Features As… (GeoJSON, EPSG:4326, "
                                  "COORDINATE_PRECISION=6)")
        if d.geom_kind == "point":
            af = self.roles.get("area")
            if af:
                for fid, v in self._values(af):
                    x = self._num(v)
                    if x is not None and x > 4:
                        self.add("H02", fid, f"Điểm đại diện cho lô {x:g} ha > 4 ha: EUDR yêu cầu ranh vùng")
            return
        if d.geom_kind != "polygon" or not d.crs.isValid():
            return
        to4326 = QgsCoordinateTransform(d.crs, QgsCoordinateReferenceSystem("EPSG:4326"), self.tctx)
        for k, (fid, g, _a) in enumerate(d.feats):
            if k % 500 == 0 and self._stop():
                raise InterruptedError
            if g is None or g.isEmpty() or not g.isGeosValid():
                continue  # đã báo ở C01/C02
            h = QgsGeometry(g)
            try:
                h.transform(to4326)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.qa:Checker.check_h", _td_e)
                continue
            h = h.snappedToGrid(1e-6, 1e-6)
            if h.isEmpty() or not h.isGeosValid():
                self.add("H03", fid, "Hình hỏng sau khi đổi sang WGS 84 và làm tròn 6 chữ số (như khi xuất EUDR)")

    # ---------------------------------------------------------------- hồ sơ trường
    def _profile(self) -> list:
        out = []
        for n in self.d.fields:
            vals = [a[self.idx[n]] for _f, _g, a in self.d.feats]
            empty = sum(1 for v in vals if self._empty(v))
            distinct = len({str(v) for v in vals if not self._empty(v)})
            enc = ""
            if self.d.ftypes.get(n) == "text":
                det = V.detect(v for v in vals[:3000] if isinstance(v, str))
                enc = "lẫn lộn" if det.n_tcvn and det.n_uni else ("TCVN3" if det.n_tcvn else ("Unicode" if det.n_uni
                                                                                            else "không dấu"))
            out.append((n, self.d.ftypes.get(n, ""), empty, distinct, enc,
                        FP.PERSONAL_KINDS[self.personal[n]][0] if n in self.personal else ""))
        return out


def run(layer, params=None, admin_index=None, ref_layers=None, stream_layer=None, catalog=None, ignore=None,
        fids=None, progress=None, cancel=None) -> Report:
    """Kiểm tra một lớp ngay ở luồng hiện tại (dùng trong kiểm thử và lớp nhỏ)."""
    data = collect(layer, fids)
    refs = []
    for rl in ref_layers or []:
        xf = QgsCoordinateTransform(rl.crs(), layer.crs(), QgsProject.instance())
        gs = []
        for f in rl.getFeatures():
            if f.hasGeometry():
                g = QgsGeometry(f.geometry())
                g.transform(xf)
                gs.append(g if g.isGeosValid() else g.makeValid())
        refs.append((rl.name(), gs))
    streams = None
    if stream_layer is not None:
        xf = QgsCoordinateTransform(stream_layer.crs(), layer.crs(), QgsProject.instance())
        streams = []
        for f in stream_layer.getFeatures():
            if f.hasGeometry():
                g = QgsGeometry(f.geometry())
                g.transform(xf)
                streams.append(g)
    return Checker(data, params, admin_index, refs, streams, catalog, ignore, progress, cancel).run()
