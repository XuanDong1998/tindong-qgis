"""Thông tin lô đang chọn trên bản đồ.

Khi chọn đối tượng ở lớp vùng / đường (công cụ chọn, bảng thuộc tính, biểu thức — mọi cách chọn của QGIS):
- viền sáng màu riêng (mặc định hồng tím, có nét lót), đỉnh tròn trắng;
- số đỉnh đánh như Trích lục: vòng ngoài theo chiều kim đồng hồ, bắt đầu đỉnh gần góc Tây Bắc (đổi được), số chạy liên
  tục qua lỗ / mảnh; điểm trùng (dưới 1 mm) gộp như Trích lục;
- độ dài từng cạnh (đặt dọc cạnh, cạnh quá ngắn trên màn hình thì không ghi để khỏi chồng chữ), góc phương vị (tùy);
- ô thông tin: mã lô (TK – khoảnh – lô theo nhận diện), loài, năm trồng, diện tích tính từ hình và diện tích hồ sơ,
  chu vi, số đỉnh; chủ rừng chỉ khi bạn bật (dữ liệu cá nhân);
- đo: lớp VN-2000 / UTM (mét) đo trên mặt phẳng chiếu như hồ sơ địa chính; lớp độ (WGS 84) đo trên ellipsoid.
Chỉ tính khi đổi chọn (≤ 3 lô chi tiết, mặc định); vẽ trên khung bản đồ, không thêm lớp, không đổi dữ liệu.

- trường hiện thêm trong ô thông tin: bạn chọn cho từng cấu trúc lớp (hộp Chọn trường, có nút Gợi ý) và / hoặc theo tên
  cho mọi lớp (Cài đặt); tên hiện theo bí danh (alias) của trường; chữ TCVN3 tự đổi; số kiểu Việt Nam; trường cá nhân
  chỉ hiện khi bật “Chủ rừng, trường cá nhân”;
- đổi tên tùy chọn dễ nhầm: “Số đỉnh” → “Đánh số đỉnh”, “Số đỉnh (đếm)” → “Đếm số đỉnh (ô thông tin)”;
- chọn từ 2 lô (đổi được): bảng tổng hợp ở góc khung bản đồ (mặc định dưới phải, đổi được): số lô, tổng diện tích tính
  từ hình và diện tích hồ sơ, nhỏ nhất – lớn nhất – trung bình, chia nhóm theo trường (tự chọn: trường đang tô màu →
  loài → năm trồng → trạng thái…, hoặc bạn chọn); sao chép bảng dán Excel.
"""
from __future__ import annotations

import math
import re

from qgis.core import (QgsCoordinateTransform, QgsDistanceArea, QgsFeatureRequest, QgsGeometry, QgsPointXY,
                       QgsProject, QgsUnitTypes, QgsVectorLayer)
from qgis.gui import QgsMapCanvasItem
from qgis.PyQt.QtCore import QObject, QPointF, QRectF, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen

from .. import settings as S
from ..core import area as AR
from ..core import coords as CO
from ..core import safe as SAFE
from ..core.log import note as _log_note
from ..i18n import tr as _tr
from ..i18n import tr_label as _tr_label

OPT_KEYS = ("si_vertices", "si_numbers", "si_edges", "si_area", "si_perimeter", "si_count", "si_attrs", "si_owner",
            "si_coords", "si_azimuth", "si_box", "si_extra")
OPT_NAMES = {"si_vertices": "Đỉnh (chấm tròn)", "si_numbers": "Đánh số đỉnh", "si_edges": "Độ dài cạnh",
             "si_area": "Diện tích", "si_perimeter": "Chu vi / chiều dài", "si_count": "Đếm số đỉnh (ô thông tin)",
             "si_attrs": "Mã lô, loài, năm trồng, trạng thái", "si_owner": "Chủ rừng, trường cá nhân (dữ liệu cá nhân)",
             "si_coords": "Tọa độ đỉnh", "si_azimuth": "Góc phương vị cạnh", "si_box": "Ô thông tin",
             "si_extra": "Trường bạn chọn thêm"}
EXTRA_MEM = "si_fields"     # dấu vân tay cấu trúc lớp → [trường hiện thêm] (hộp Chọn trường)
SUM_MEM = "si_sum_mem"      # dấu vân tay cấu trúc lớp → trường chia nhóm bảng tổng hợp ("" = không chia)
# tín hiệu của lớp đang theo dõi buộc tính lại (sửa hình / thuộc tính, đổi hệ, đổi cách tô → đổi trường chia nhóm)
WATCH_SIGNALS = ("geometryChanged", "featureDeleted", "attributeValueChanged", "crsChanged", "rendererChanged")
EXTRA_MAX = 12
SUM_LIMIT = 20000           # bảng tổng hợp: đo hình tới chừng này lô đang chọn
SUM_SYNC = 2000             # từ chừng này lô đang chọn, bảng tổng hợp tính dần (không khóa QGIS)
SUM_CHUNK = 1500            # số lô mỗi lượt tính dần (≈ vài chục mili giây)
HEAVY_VERTICES = 5000       # hình nhiều đỉnh hơn → chỉ vẽ viền đã rút gọn, đo bằng C++, không tính từng đỉnh / cạnh
CORNERS = {"br": "Dưới phải", "bl": "Dưới trái", "tr": "Trên phải", "tl": "Trên trái"}
SUM_BY = {"auto": "Tự chọn (trường đang tô màu → loài → năm trồng → trạng thái…)", "theme": "Trường đang tô màu",
          "species": "Loài cây", "year": "Năm trồng", "landuse": "Trạng thái / loại đất", "purpose": "3 loại rừng",
          "age_class": "Cấp tuổi", "commune": "Xã", "village": "Thôn", "none": "Không chia nhóm"}
AUTO_ROLES = ("species", "year", "landuse", "purpose", "age_class", "commune", "origin", "village", "road_class",
              "water_class")

def _ident_tcvn(the_layer):
    """Layer identification whose TCVN3 fields also include the columns of the attribute table's “TCVN3 → Unicode”
    when that is on for the layer (columns the sample of the identification missed)."""
    from ..core import layer_ident as LI

    idn = LI.identify(the_layer)
    try:
        if not S.tcvn_layer_state(_layer_key(the_layer)).get("on"):
            return idn
        from qgis.utils import plugins

        mgr = getattr(plugins.get("tindong"), "attr_unicode", None)
        if mgr is None:
            return idn
        names = the_layer.fields().names()
        cols = {names[i] for i in mgr.state(the_layer).target_fields() if 0 <= i < len(names)}
        if cols - set(getattr(idn, "tcvn", set()) or set()):
            import copy

            idn = copy.copy(idn)
            idn.tcvn = set(idn.tcvn or set()) | cols
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.sel_info:_ident_tcvn", _td_e)
    return idn


def _layer_key(layer) -> str:
    from .attr_unicode import layer_key

    return layer_key(layer)



def fmt(v: float, d: int = 2) -> str:
    return CO.fmt_num(v, d, vn=True, group=True)


def fmt_area(m2: float, unit: str = "ha") -> str:
    if unit == "m2":
        return f"{fmt(m2, 1)} m²"
    if unit == "both":
        return f"{fmt(m2 / 1e4, 4)} ha ({fmt(m2, 0)} m²)"
    return f"{fmt(m2 / 1e4, 4)} ha"


def fmt_az(deg: float) -> str:
    deg %= 360.0
    d = int(deg)
    m = int(round((deg - d) * 60))
    if m == 60:
        d, m = d + 1, 0
    return f"{d % 360}°{m:02d}′"


def _rotate(ring: list, option: str) -> list:
    """Như Trích lục (trichluc.vertices._rotate): A bắt đầu đỉnh thứ hai, B đỉnh gần góc Tây Bắc, C đỉnh đầu."""
    if not ring:
        return ring
    if option == "A":
        return ring[1:] + ring[:1]
    if option == "B":
        xs = [p[0] for p in ring]
        ys = [p[1] for p in ring]
        nx, ny = min(xs), max(ys)
        best = min(range(len(ring)), key=lambda i: ((ring[i][0] - nx) ** 2 + (ring[i][1] - ny) ** 2, i))
        return ring[best:] + ring[:best]
    return ring


def rings_of(geom: QgsGeometry, option: str = "B", tol: float = 0.001) -> list:
    """[(mảnh, vòng, [(x, y)])] theo thứ tự đánh số của Trích lục; bỏ điểm đóng, gộp điểm cách nhau < tol."""
    g = QgsGeometry(geom)
    try:
        if g.constGet().hasCurvedSegments():
            g = QgsGeometry(g.constGet().segmentize())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.sel_info:rings_of", _td_e)
    out = []
    try:
        poly = g.type() == FP_POLY
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.sel_info:rings_of", _td_e)
        poly = False
    if poly:
        try:
            g = g.forceRHR()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.sel_info:rings_of", _td_e)
        parts = g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]
        for pi, part in enumerate(parts):
            for ri, ring in enumerate(part):
                pts = [(p.x(), p.y()) for p in ring]
                if len(pts) > 1 and pts[0] == pts[-1]:
                    pts = pts[:-1]
                clean = []
                for p in pts:
                    if clean and math.hypot(p[0] - clean[-1][0], p[1] - clean[-1][1]) < tol:
                        continue
                    clean.append(p)
                if len(clean) > 1 and math.hypot(clean[0][0] - clean[-1][0], clean[0][1] - clean[-1][1]) < tol:
                    clean.pop()
                out.append((pi, ri, _rotate(clean, option)))
        return out
    lines = g.asMultiPolyline() if g.isMultipart() else [g.asPolyline()]
    for pi, line in enumerate(lines):
        out.append((pi, -1, [(p.x(), p.y()) for p in line]))
    return out


try:
    from qgis.core import Qgis

    FP_POLY = Qgis.GeometryType.Polygon
    FP_LINE = Qgis.GeometryType.Line
except AttributeError:  # QGIS cũ
    from qgis.core import QgsWkbTypes

    FP_POLY = QgsWkbTypes.GeometryType.PolygonGeometry
    FP_LINE = QgsWkbTypes.GeometryType.LineGeometry


class FeatInfo:
    """Số liệu đã tính của một đối tượng đang chọn (tính một lần khi đổi chọn)."""

    def __init__(self):
        self.fid = None
        self.rings = []        # [(mảnh, vòng, [đỉnh theo hệ khung bản đồ], [đỉnh theo hệ lớp], [số đỉnh])]
        self.edges = []        # [(điểm đầu khung, điểm cuối khung, độ dài m, góc phương vị °)]
        self.n_vertices = 0
        self.area_m2 = None
        self.perimeter_m = None
        self.length_m = None
        self.lines: list = []  # dòng chữ của ô thông tin
        self.bbox = None       # khung bao (hệ khung bản đồ)
        self.too_many = False
        self.planar = True


class Measurer:
    """Đo theo hệ của lớp: mét trên mặt phẳng chiếu (VN-2000, UTM…) hoặc ellipsoid (lớp độ / chọn trong Cài đặt)."""

    def __init__(self, layer, mode: str = "auto"):
        crs = layer.crs()
        try:
            from qgis.core import Qgis as _Q

            m_unit = _Q.DistanceUnit.Meters
        except AttributeError:  # QGIS cũ
            m_unit = QgsUnitTypes.DistanceUnit.DistanceMeters
        meters = crs.isValid() and not crs.isGeographic() and crs.mapUnits() == m_unit
        # "auto" theo chính sách chung (phẳng trên hệ mét Transverse Mercator); "planar" là bạn ép phẳng
        self.planar = (AR.policy(crs) == AR.PHANG) if mode == "auto" else (meters if mode == "planar" else False)
        self.da = QgsDistanceArea()
        self.da.setSourceCrs(crs, QgsProject.instance().transformContext())
        ell = QgsProject.instance().ellipsoid()
        self.da.setEllipsoid(ell if ell and ell != "NONE" else "EPSG:7030")

    def seg(self, a, b) -> float:
        if self.planar:
            return math.hypot(b[0] - a[0], b[1] - a[1])
        return self.da.measureLine(QgsPointXY(*a), QgsPointXY(*b))

    def az(self, a, b) -> float:
        if self.planar:
            return math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360.0
        return math.degrees(self.da.bearing(QgsPointXY(*a), QgsPointXY(*b))) % 360.0

    def area(self, g) -> float:
        return g.area() if self.planar else self.da.measureArea(g)

    def perimeter(self, g) -> float:
        return g.length() if self.planar else self.da.measurePerimeter(g)

    def length(self, g) -> float:
        return g.length() if self.planar else self.da.measureLength(g)


def _attr_text(v, tcvn: bool) -> str:
    if v is None or str(v).strip() in ("", "NULL"):
        return ""
    if isinstance(v, float) and v == int(v):
        v = int(v)
    t = str(v).strip()
    if tcvn:
        try:
            from ..core import vnenc as V

            if not V.has_unicode_vn(t):  # giá trị đã là Unicode (trường lẫn) thì không đổi lần nữa
                t = V.to_unicode(t)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.sel_info:_attr_text", _td_e)
    return t


def fmt_value(v, tcvn: bool = False, width: int = 60) -> str:
    """Giá trị một trường để hiện: số kiểu Việt Nam (số nguyên giữ nguyên như mã), ngày dd/mm/yyyy, TCVN3 → Unicode."""
    from . import thematic as TM

    v = TM._val(v)
    if v is None or (isinstance(v, str) and not v.strip()):
        return "—"
    if isinstance(v, bool):
        return "Có" if v else "Không"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            return "—"
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        return CO.fmt_num(v, 4, vn=True, group=True).rstrip("0").rstrip(",")
    t = _attr_text(v, tcvn)
    t = " ".join(t.split())
    return t if len(t) <= width else t[:width - 1] + "…"


def field_label(layer, fname: str, alias: bool = True) -> str:
    try:
        a = layer.attributeAlias(layer.fields().indexOf(fname)) if alias else ""
    except Exception:  # im lặng có chủ ý: lớp không có bí danh thì dùng tên trường
        a = ""
    return a.strip() or fname


def extra_fields(layer, idn=None, opts: dict | None = None) -> list:
    """Trường bạn chọn hiện thêm cho lớp: theo cấu trúc lớp (hộp Chọn trường) rồi theo tên (Cài đặt)."""
    o = opts or {}
    if not o.get("si_extra", True):
        return []
    names = layer.fields().names()
    if idn is not None and getattr(idn, "fingerprint", ""):
        fp = idn.fingerprint
    else:
        from ..core.fingerprint import fingerprint

        fp = fingerprint(names)
    out = []
    mem = S.recall(EXTRA_MEM, fp)
    if isinstance(mem, list):
        out += [n for n in mem if n in names]
    low = {n.lower(): n for n in names}
    for g in str(o.get("si_extra_names") or "").split(","):
        n = low.get(g.strip().lower())
        if n and n not in out:
            out.append(n)
    return out[:EXTRA_MAX]


def shown_fields(idn, opts: dict) -> set:
    """Trường đã có mặt trong ô thông tin theo vai trò (khỏi hiện hai lần khi bạn chọn thêm)."""
    if idn is None:
        return set()
    out = set()
    if opts.get("si_attrs", True):
        out |= {idn.roles.get(r) for r in ("tk", "k", "species", "year", "landuse", "sheet", "parcel")}
        out |= set(idn.code_fields()[:1])
        if opts.get("si_area", True):
            out.add(idn.roles.get("area"))
    if opts.get("si_owner", False):
        out.add(idn.roles.get("owner"))
    out.discard(None)
    return out


def compute(layer, feature, canvas_crs, opts: dict, idn=None) -> FeatInfo:
    """Tính số liệu hiển thị cho một đối tượng (đỉnh theo hệ khung bản đồ để vẽ; đo theo hệ của lớp)."""
    fi = FeatInfo()
    fi.fid = feature.id()
    g = feature.geometry()
    if g is None or g.isEmpty():
        return fi
    m = Measurer(layer, opts.get("si_measure", "auto"))
    fi.planar = m.planar
    xf = QgsCoordinateTransform(layer.crs(), canvas_crs, QgsProject.instance()) if layer.crs() != canvas_crs else None
    if _n_coords(g) > HEAVY_VERTICES:  # chống treo khi chọn hình rất nhiều đỉnh (ranh xã, lớp gộp…)
        return _compute_heavy(layer, feature, g, xf, m, fi, opts, idn)
    tol = 0.001 if m.planar else 1e-8
    rings = rings_of(g, opts.get("si_start", "B"), tol)
    fi.n_vertices = sum(len(r[2]) for r in rings)
    fi.too_many = fi.n_vertices > int(opts.get("si_max_vertices", 400))
    no = 0
    poly = g.type() == FP_POLY
    for pi, ri, pts in rings:
        cpts = []
        for x, y in pts:
            if xf is not None:
                try:
                    p = xf.transform(QgsPointXY(x, y))
                except Exception as _td_e:  # noqa: BLE001
                    _log_note("ui.sel_info:compute", _td_e)
                    continue
                cpts.append((p.x(), p.y()))
            else:
                cpts.append((x, y))
        nums = list(range(no + 1, no + len(pts) + 1))
        no += len(pts)
        fi.rings.append((pi, ri, cpts, pts, nums))
        k = len(pts)
        rng = range(k) if poly else range(k - 1)
        for i in rng:
            j = (i + 1) % k
            if j >= len(cpts) or i >= len(cpts):
                continue
            fi.edges.append((cpts[i], cpts[j], m.seg(pts[i], pts[j]), m.az(pts[i], pts[j]), nums[i], nums[j]))
    try:
        gc = QgsGeometry(g)
        if xf is not None:
            gc.transform(xf)
        fi.bbox = gc.boundingBox()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.sel_info:compute", _td_e)
        fi.bbox = None
    if poly:
        fi.area_m2 = m.area(g)
        fi.perimeter_m = m.perimeter(g)
    else:
        fi.length_m = m.length(g)
    fi.lines = info_lines(layer, feature, fi, opts, idn)
    return fi


def _n_coords(g) -> int:
    """Số tọa độ của hình (đếm bằng C++, không duyệt từng đỉnh trong Python)."""
    try:
        return int(g.constGet().nCoordinates())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.sel_info:_n_coords", _td_e)
        return 0


def _n_rings(ag) -> int:
    try:
        return sum(int(ag.ringCount(i)) for i in range(int(ag.partCount())))
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.sel_info:_n_rings", _td_e)
        return 0


def _compute_heavy(layer, feature, g, xf, m, fi: FeatInfo, opts: dict, idn=None) -> FeatInfo:
    """Hình quá nhiều đỉnh: đổi hệ và rút gọn bằng C++ chỉ để vẽ viền; diện tích, chu vi đo trên hình gốc; không
    đánh số đỉnh, không ghi độ dài cạnh (giống "quá nhiều đỉnh" trước đây nhưng không còn duyệt từng đỉnh trong Python)."""
    poly = g.type() == FP_POLY
    ag = g.constGet()
    fi.too_many = True
    fi.n_vertices = max(0, _n_coords(g) - (_n_rings(ag) if poly else 0))
    try:
        gc = QgsGeometry(g)
        if gc.constGet().hasCurvedSegments():
            gc = QgsGeometry(gc.constGet().segmentize())
        if xf is not None:
            gc.transform(xf)
        fi.bbox = gc.boundingBox()
        tol_c = max(fi.bbox.width(), fi.bbox.height()) / 4000.0
        gs = gc.simplify(tol_c) if tol_c > 0 else gc
        if gs is None or gs.isEmpty():
            gs = gc
        if poly:
            parts = gs.asMultiPolygon() if gs.isMultipart() else [gs.asPolygon()]
            for pi, part in enumerate(parts):
                for ri, ring in enumerate(part):
                    fi.rings.append((pi, ri, [(p.x(), p.y()) for p in ring], [], []))
        else:
            lines = gs.asMultiPolyline() if gs.isMultipart() else [gs.asPolyline()]
            for pi, line in enumerate(lines):
                fi.rings.append((pi, -1, [(p.x(), p.y()) for p in line], [], []))
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.sel_info:_compute_heavy", _td_e)
        fi.bbox = None
    if poly:
        fi.area_m2 = m.area(g)
        fi.perimeter_m = m.perimeter(g)
    else:
        fi.length_m = m.length(g)
    fi.lines = info_lines(layer, feature, fi, opts, idn)
    return fi


def info_lines(layer, feature, fi: FeatInfo, opts: dict, idn=None) -> list:
    """Dòng chữ của ô thông tin theo Cài đặt."""
    out = []
    if idn is None:
        try:

            idn = _ident_tcvn(layer)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.sel_info:info_lines", _td_e)
            idn = None

    def val(role):
        if idn is None:
            return ""
        f = idn.roles.get(role)
        if not f or layer.fields().indexOf(f) < 0:
            return ""
        return _attr_text(feature.attribute(f), f in idn.tcvn)

    if opts.get("si_attrs", True):
        head = []
        tk, k = val("tk"), val("k")
        code = ""
        if idn is not None:
            for f in idn.code_fields():
                code = _attr_text(feature.attribute(f), f in idn.tcvn) if layer.fields().indexOf(f) >= 0 else ""
                if code:
                    break
        if tk:
            head.append(f"TK {tk}")
        if k:
            head.append(f"K {k}")
        if code:
            head.append(_tr(f"Lô {code}") if idn is not None and idn.type in ("lo_rung", "khac") else code)
        sheet, parcel = val("sheet"), val("parcel")
        if parcel:
            head.append(_tr(f"Tờ {sheet} · Thửa {parcel}") if sheet else _tr(f"Thửa {parcel}"))
        if not head:
            head.append(_tr(f"Đối tượng {feature.id()}"))
        sp, yr, st = val("species"), val("year"), val("landuse")
        extra = [x for x in (sp, (_tr(f"trồng {yr}") if yr else ""), st) if x]
        out.append(" · ".join(head + extra))
    if fi.area_m2 is not None and opts.get("si_area", True):
        t = "Diện tích: " + fmt_area(fi.area_m2, opts.get("si_area_unit", "ha"))
        doc = ""
        if opts.get("si_attrs", True) and idn is not None and idn.roles.get("area"):
            raw = feature.attribute(idn.roles["area"])
            try:
                dv = float(str(raw).replace(",", "."))
                doc = fmt(dv, 4 if idn.area_unit != "m2" else 1) + (" m²" if idn.area_unit == "m2" else " ha")
            except (TypeError, ValueError):
                doc = ""
        if doc:
            t += f" (hồ sơ {doc})"
        out.append(t)
    parts = []
    if fi.perimeter_m is not None and opts.get("si_perimeter", True):
        parts.append(f"{_tr_label('chu vi')} {fmt(fi.perimeter_m, 2)} m")     # no accent: tr() would not see it
    if fi.length_m is not None and opts.get("si_perimeter", True):
        parts.append(f"dài {fmt(fi.length_m, 2)} m")
    if opts.get("si_count", True):
        parts.append(f"{fi.n_vertices} đỉnh")
    if parts:
        out.append((" · ".join(parts))[0].upper() + (" · ".join(parts))[1:])
    if opts.get("si_owner", False):
        ow = val("owner")
        if ow:
            out.append(f"Chủ: {ow}")
    # trường bạn chọn thêm (cá nhân chỉ khi bật “Chủ rừng, trường cá nhân”)
    shown = shown_fields(idn, opts)
    personal = set(getattr(idn, "personal", {}) or {})
    tcvn = set(getattr(idn, "tcvn", set()) or set())
    for fname in extra_fields(layer, idn, opts):
        if fname in shown or (fname in personal and not opts.get("si_owner", False)):
            continue
        out.append(f"{field_label(layer, fname, opts.get('si_alias', True))}: "
                   f"{fmt_value(feature.attribute(fname), fname in tcvn)}")
    if not fi.planar:
        out.append("(đo trên ellipsoid — lớp không phải hệ mét)")
    if fi.too_many:
        out.append("(nhiều đỉnh — chỉ vẽ viền, không ghi số / cạnh)")
    return out


# ================================================================== bảng tổng hợp khi chọn nhiều lô
def sum_fields(layer, idn, opts: dict) -> tuple:
    """(trường chia nhóm đã chốt hoặc None, [trường ứng viên khi tự chọn]) theo Cài đặt và lựa chọn nhớ theo cấu trúc."""
    names = layer.fields().names()
    fp = getattr(idn, "fingerprint", "") if idn is not None else ""
    if fp:
        mem = S.recall(SUM_MEM, fp)
        if mem == "":
            return None, []
        if isinstance(mem, str) and mem in names:
            return mem, []
    by = opts.get("si_sum_by", "auto")
    roles = getattr(idn, "roles", {}) if idn is not None else {}
    personal = set(getattr(idn, "personal", {}) or {})
    if by == "none":
        return None, []
    theme = ""
    try:
        from . import thematic as TM

        theme = TM.current(layer).get("field", "")
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.sel_info:sum_fields", _td_e)
    if by == "theme":
        return (theme, []) if theme in names else (None, [])
    if by not in ("auto", "theme"):
        f = roles.get(by)
        if f and f in names and (f not in personal or opts.get("si_owner", False)):
            return f, []
        return None, []
    if theme in names:
        return theme, []
    cands = [roles[r] for r in AUTO_ROLES if roles.get(r) in names and roles[r] not in personal]
    if not cands:  # không có trường vai trò quen: dùng trường gợi ý tô màu (đã xếp hạng, có bộ nhớ đệm)
        try:
            from . import thematic as TM

            cands = [c.field for c in TM.candidates(layer, idn)[:3]]
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.sel_info:sum_fields", _td_e)
    out = []
    for c in cands:
        if c not in out:
            out.append(c)
    return None, out[:4]


class SumAcc:
    """Tính bảng tổng hợp dần từng lượt: `step(n)` đo thêm tối đa n đối tượng, trả True khi xong; `result()`
    trả số liệu như `summarize`. Dùng cho chọn nhiều lô để QGIS không bị treo (tính dần bằng QTimer trên luồng chính)."""

    def __init__(self, layer, ids: list, idn, opts: dict, limit: int = SUM_LIMIT):
        from . import thematic as TM
        from ..core import thematic as TH

        self.TM, self.TH = TM, TH
        self.layer = layer
        self.ids = list(ids)
        self.limit = limit
        self.opts = opts
        self.poly = layer.geometryType() == FP_POLY
        self.m = Measurer(layer, opts.get("si_measure", "auto"))
        fixed, cands = sum_fields(layer, idn, opts)
        self.fixed, self.cands = fixed, cands
        gfields = [fixed] if fixed else cands
        flds = layer.fields()
        self.idx = {f: flds.indexOf(f) for f in gfields if flds.indexOf(f) >= 0}
        roles = getattr(idn, "roles", {}) if idn is not None else {}
        doc_f = roles.get("area") if (self.poly and opts.get("si_sum_doc", True)) else None
        self.doc_i = flds.indexOf(doc_f) if doc_f else -1
        self.unit_m2 = (getattr(idn, "area_unit", "") == "m2") if idn is not None else False
        self.role_of = {f: r for r, f in roles.items()}
        self.stats = {f: TH.Stats(f, self.role_of.get(f, ""), flds.at(i).isNumeric(), TM.decoder(layer, f, idn),
                                  "polygon" if self.poly else "line") for f, i in self.idx.items()}
        sub = sorted(set(list(self.idx.values()) + ([self.doc_i] if self.doc_i >= 0 else [])))
        req = QgsFeatureRequest().setFilterFids(self.ids[:limit]).setSubsetOfAttributes(sub)
        self.it = iter(layer.getFeatures(req))
        self.sizes: list = []
        self.doc = 0.0
        self.n_doc = 0
        self.done = False

    def step(self, n: int) -> bool:
        from ..core import num as NUM

        TM = self.TM
        k = 0
        while k < n:
            try:
                f = next(self.it)
            except StopIteration:
                self.done = True
                return True
            k += 1
            g = f.geometry()
            if g is None or g.isEmpty():
                sz = 0.0
            else:
                sz = float(self.m.area(g) if self.poly else self.m.length(g))
            self.sizes.append(sz)
            for fname, i in self.idx.items():
                self.stats[fname].add(TM._val(f.attribute(i)), sz)
            if self.doc_i >= 0:
                dv = NUM.parse_vn(TM._val(f.attribute(self.doc_i)))
                if dv is not None:
                    self.doc += dv * (1e4 if not self.unit_m2 else 1.0)  # về m²
                    self.n_doc += 1
        return False

    def progress(self) -> tuple:
        return len(self.sizes), min(len(self.ids), self.limit)

    def result(self) -> dict:
        TH = self.TH
        layer, opts, stats, sizes = self.layer, self.opts, self.stats, self.sizes
        fixed, cands, role_of, poly = self.fixed, self.cands, self.role_of, self.poly
        # chọn trường chia nhóm: trường đã chốt; hoặc ứng viên đầu tiên chia được 2–30 nhóm; hoặc ứng viên đầu tiên
        by = fixed
        if not by and cands:
            ok = [c for c in cands if c in stats and 2 <= stats[c].distinct <= 30]
            by = ok[0] if ok else next((c for c in cands if c in stats and stats[c].distinct >= 1), None)
        rows = []
        if by and by in stats:
            st = stats[by]
            ordinal = st.vkind == "year" or st.role in TH.ORDINAL_ROLES
            gs = TH._sorted_groups(st, ordinal) if ordinal else sorted(st.groups.values(),
                                                                         key=lambda g: (-g.size, -g.count))
            for g in gs:
                rows.append([g.label, g.count, g.size])
            if st.nulls:
                rows.append(["(trống)", st.nulls, st.null_size])
        n = len(sizes)
        tot = sum(sizes)
        title_role = ""
        if by:  # tên cột nhóm: bí danh của trường nếu có; không thì “Loài cây (SLDLR)” / tên trường
            alias = field_label(layer, by, opts.get("si_alias", True))
            rn = ROLE_TITLE.get(role_of.get(by, ""), "")
            if alias != by:
                title_role = alias
            elif rn and rn.lower() != by.lower():
                title_role = f"{rn} ({by})"
            else:
                title_role = by
        return {"n": n, "n_sel": len(self.ids), "total": tot, "min": min(sizes) if sizes else 0.0,
                "max": max(sizes) if sizes else 0.0, "doc": self.doc if self.n_doc else None, "n_doc": self.n_doc,
                "poly": poly, "by": by, "by_title": title_role, "rows": rows, "planar": self.m.planar,
                "truncated": len(self.ids) > self.limit, "layer": layer.name()}


def summarize(layer, ids: list, idn, opts: dict, limit: int = SUM_LIMIT) -> dict:
    """Số liệu bảng tổng hợp các đối tượng đang chọn: số lô, tổng / nhỏ nhất / lớn nhất / trung bình diện tích (vùng)
    hoặc chiều dài (đường), tổng diện tích hồ sơ, các nhóm theo trường chia nhóm (tính một mạch)."""
    acc = SumAcc(layer, ids, idn, opts, limit)
    while not acc.step(10 ** 9):
        pass
    return acc.result()


ROLE_TITLE = {"species": "Loài cây", "year": "Năm trồng", "landuse": "Trạng thái", "purpose": "3 loại rừng",
              "age_class": "Cấp tuổi", "commune": "Xã", "village": "Thôn", "origin": "Nguồn gốc", "owner": "Chủ rừng",
              "road_class": "Cấp đường", "water_class": "Loại sông suối"}


def _size_txt(x: float, poly: bool, unit: str = "ha") -> str:
    if poly:
        return fmt(x, 1) + " m²" if unit == "m2" else fmt(x / 1e4, 4) + " ha"
    return fmt(x, 1) + " m" if x < 10000 else fmt(x / 1e3, 3) + " km"


def table_lines(sm: dict, opts: dict) -> dict:
    """Bảng tổng hợp đã định dạng để vẽ: {'title', 'lines', 'head', 'rows', 'foot'}."""
    poly = sm["poly"]
    unit = opts.get("si_area_unit", "ha")
    word = "lô" if poly else "đối tượng"
    n = sm["n_sel"]
    title = f"Tổng hợp {n:,} {word} đang chọn".replace(",", ".")
    lines = []
    tot = _size_txt(sm["total"], poly, "m2" if unit == "m2" else "ha")
    if poly:
        t = f"Tổng diện tích: {tot}"
        if sm.get("doc") is not None:
            t += f" · hồ sơ {_size_txt(sm['doc'], True, 'm2' if unit == 'm2' else 'ha')}"
            if sm["n_doc"] < sm["n"]:
                t += f" ({sm['n_doc']} lô có số)"
        lines.append(t)
    else:
        lines.append(f"Tổng chiều dài: {tot}")
    if sm["n"] > 1:
        mean = sm["total"] / sm["n"]
        u = "m2" if unit == "m2" else "ha"
        lines.append(f"Nhỏ nhất {_size_txt(sm['min'], poly, u)} · lớn nhất {_size_txt(sm['max'], poly, u)} · "
                     f"trung bình {_size_txt(mean, poly, u)}")
    head, rows = [], []
    if sm["by"] and sm["rows"]:
        maxr = max(2, int(opts.get("si_sum_rows", 8)))
        rs = list(sm["rows"])
        if len(rs) > maxr:
            rest = rs[maxr - 1:]
            rs = rs[:maxr - 1] + [[f"Khác ({len(rest)} nhóm)", sum(r[1] for r in rest), sum(r[2] for r in rest)]]
        tot_s = sm["total"] or 1.0
        su = ("m²" if unit == "m2" else "ha") if poly else "km"
        head = [sm["by_title"] or sm["by"], word.capitalize() if poly else "Số lượng", su, "% ha" if poly and unit != "m2"
                else ("% m²" if poly else "% km")]
        for lab, cnt, sz in rs:
            if poly:
                v = fmt(sz, 1) if unit == "m2" else fmt(sz / 1e4, 4)
            else:
                v = fmt(sz / 1e3, 3)
            rows.append([str(lab) if len(str(lab)) <= 34 else str(lab)[:33] + "…", f"{cnt:,}".replace(",", "."), v,
                         fmt(100.0 * sz / tot_s, 1)])
    foot = []
    if sm["truncated"]:
        foot.append(f"đo {SUM_LIMIT:,} đối tượng đầu".replace(",", "."))
    foot.append("đo phẳng trên hệ mét của lớp" if sm["planar"] else "đo trên ellipsoid")
    return {"title": _tr(title), "lines": [_tr(x) for x in lines], "head": [_tr(x) for x in head],
            "rows": [[_tr(r[0])] + list(r[1:]) for r in rows], "foot": " · ".join(_tr(x) for x in foot)}


def _tsv_row(vals) -> str:
    """One line for pasting into a spreadsheet: values must not start a new cell, a new line or a formula."""
    return "\t".join(SAFE.cell(" ".join(re.split(r"[\t\r\n]+", str(v)))) for v in vals)


def table_tsv(sm: dict, opts: dict) -> str:
    t = table_lines(sm, opts)
    out = [_tsv_row([f"{t['title']} — lớp “{sm['layer']}”"])] + t["lines"]
    if t["head"]:
        out.append(_tsv_row(t["head"][:3] + ["Tỷ lệ diện tích (%)" if sm.get("poly") else "Tỷ lệ chiều dài (%)"]))
        out += [_tsv_row(r) for r in t["rows"]]
    out.append(t["foot"])
    return "\n".join(out)


class _Taken(list):
    """Ô chữ đã vẽ kèm lưới chỉ mục: kiểm tra chồng chữ gần như O(1) thay vì so với mọi ô đã vẽ."""

    CELL = 64.0

    def __init__(self):
        super().__init__()
        self._grid: dict = {}

    def _cells(self, r):
        c = self.CELL
        for gx in range(int(r.left() // c), int(r.right() // c) + 1):
            for gy in range(int(r.top() // c), int(r.bottom() // c) + 1):
                yield gx, gy

    def append(self, r):  # noqa: D401 — giữ giao diện list
        super().append(r)
        for k in self._cells(r):
            self._grid.setdefault(k, []).append(r)

    def hits(self, r) -> bool:
        seen = set()
        for k in self._cells(r):
            for t in self._grid.get(k, ()):
                if id(t) in seen:
                    continue
                seen.add(id(t))
                if t.intersects(r):
                    return True
        return False


class SelInfoItem(QgsMapCanvasItem):
    """Lớp vẽ trên khung bản đồ: viền, đỉnh, số đỉnh, độ dài cạnh, ô thông tin của đối tượng đang chọn."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self.cv = canvas
        self.feats: list = []
        self.summary: list = []     # ô tổng hợp khi chọn quá nhiều (tắt bảng tổng hợp)
        self.table: dict = {}       # bảng tổng hợp ở góc khung bản đồ
        self.table_rect = None
        self.box_rects: list = []   # chỗ các ô thông tin đã vẽ (đặt tránh nhau, tránh bảng)
        self.opts: dict = {}
        self.setZValue(150)

    def set_feats(self, feats: list, opts: dict, summary: list | None = None, table: dict | None = None):
        self.prepareGeometryChange()
        self.feats = feats
        self.opts = dict(opts)
        self.summary = list(summary or [])
        self.table = dict(table or {})
        self.table_rect = None
        self.update()

    def clear(self):
        self.set_feats([], self.opts, [], {})

    def boundingRect(self):  # noqa: N802
        s = self.cv.size()
        return QRectF(0, 0, s.width(), s.height())

    def _pt(self, p) -> QPointF:
        return self.toCanvasCoordinates(QgsPointXY(p[0], p[1]))

    def paint(self, painter, option=None, widget=None):  # noqa: ARG002
        if not self.feats and not self.summary and not self.table:
            return
        o = self.opts
        col = QColor(o.get("si_color", "#ff00ff"))
        if not col.isValid():
            col = QColor("#ff00ff")
        font = QFont()
        font.setPointSizeF(float(o.get("si_font", 8.0)))
        bold = QFont(font)
        bold.setBold(True)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        taken = _Taken()  # ô chữ đã vẽ (tránh chồng; 4.0.0: có lưới chỉ mục)
        if self.table:  # bảng tổng hợp giữ chỗ ở góc trước: số đỉnh, độ dài cạnh tránh đè lên bảng
            self.table_rect = self._table(painter, self.table, font, bold, col, taken)
        for fi in self.feats:
            self._outline(painter, fi, col)
        for fi in self.feats:
            if fi.too_many:
                continue
            if o.get("si_vertices", True):
                self._vertices(painter, fi, col)
            if o.get("si_numbers", True) or o.get("si_coords", False):  # số đỉnh trước: quan trọng hơn độ dài cạnh
                self._numbers(painter, fi, bold, col, taken)
            if o.get("si_edges", True) or o.get("si_azimuth", False):
                self._edges(painter, fi, font, col, taken)
        self.box_rects = []
        if o.get("si_box", True):
            big = [self.table_rect] if self.table and self.table_rect is not None else []
            for fi in self.feats:
                if fi.lines:
                    r = self._box(painter, fi.lines, self._box_anchor(fi), font, bold, col, taken, fi=fi, big=big)
                    big.append(r)
                    self.box_rects.append(r)
        if self.summary:
            self._box(painter, self.summary, QPointF(12, 12), font, bold, col, taken, corner=True)

    # ---- vẽ
    def _outline(self, painter, fi, col):
        halo = QPen(QColor(0, 0, 0, 150), 5.2)
        halo.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        main = QPen(col, 2.6)
        main.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        for _pi, ri, cpts, _pts, _nums in fi.rings:
            if len(cpts) < 2:
                continue
            path = QPainterPath(self._pt(cpts[0]))
            for p in cpts[1:]:
                path.lineTo(self._pt(p))
            if ri >= 0:
                path.closeSubpath()
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(halo)
            painter.drawPath(path)
            painter.setPen(main)
            painter.drawPath(path)

    def _vertices(self, painter, fi, col):
        painter.setPen(QPen(col.darker(160), 1.4))
        painter.setBrush(QColor(255, 255, 255))
        for _pi, _ri, cpts, _pts, _nums in fi.rings:
            for p in cpts:
                q = self._pt(p)
                painter.drawEllipse(q, 3.6, 3.6)

    def _free(self, r: QRectF, taken: list) -> bool:
        if not self.boundingRect().contains(r.center()):
            return False
        if isinstance(taken, _Taken):
            if taken.hits(r):
                return False
        else:
            for t in taken:
                if t.intersects(r):
                    return False
        taken.append(r)
        return True

    def _numbers(self, painter, fi, font, col, taken):
        fm = QFontMetricsF(font)
        painter.setFont(font)
        o = self.opts
        for _pi, ri, cpts, pts, nums in fi.rings:
            if not cpts:
                continue
            sc = [self._pt(p) for p in cpts]
            cx = sum(q.x() for q in sc) / len(sc)
            cy = sum(q.y() for q in sc) / len(sc)
            for q, n, raw in zip(sc, nums, pts):
                txt = str(n) if o.get("si_numbers", True) else ""
                if o.get("si_coords", False):
                    xy = f"X {fmt(raw[1], 2)} · Y {fmt(raw[0], 2)}" if fi.planar else \
                        f"{raw[1]:.6f}° · {raw[0]:.6f}°"
                    txt = f"{txt}  {xy}".strip()
                dx, dy = q.x() - cx, q.y() - cy  # ra xa tâm vòng (vòng lỗ: chữ nằm trong lô quanh lỗ)
                d = math.hypot(dx, dy) or 1.0
                w = fm.horizontalAdvance(txt) + 8
                h = fm.height() + 2
                ox, oy = q.x() + dx / d * 12, q.y() + dy / d * 12
                r = QRectF(ox - (0 if dx >= 0 else w), oy - h / 2, w, h)
                if not self._free(r, taken):
                    continue
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(col.red(), col.green(), col.blue(), 215))
                painter.drawRoundedRect(r, 3, 3)
                painter.setPen(QColor(255, 255, 255))
                painter.drawText(r, Qt.AlignmentFlag.AlignCenter, txt)

    def _edges(self, painter, fi, font, col, taken):
        fm = QFontMetricsF(font)
        painter.setFont(font)
        o = self.opts
        for a, b, length, az, _na, _nb in fi.edges:
            pa, pb = self._pt(a), self._pt(b)
            sx, sy = pb.x() - pa.x(), pb.y() - pa.y()
            slen = math.hypot(sx, sy)
            parts = []
            if o.get("si_edges", True):
                parts.append(f"{fmt(length, 2)} m")
            if o.get("si_azimuth", False):
                parts.append(fmt_az(az))
            txt = " · ".join(parts)
            w = fm.horizontalAdvance(txt) + 6
            if slen < w + 14:  # cạnh ngắn trên màn hình: không ghi (đỡ chồng chữ)
                continue
            ang = math.degrees(math.atan2(sy, sx))
            if ang > 90:
                ang -= 180
            elif ang < -90:
                ang += 180
            mx, my = (pa.x() + pb.x()) / 2, (pa.y() + pb.y()) / 2
            h = fm.height()
            box = QRectF(mx - w / 2, my - h / 2, w, h)
            if not self._free(box.adjusted(2, 2, -2, -2), taken):
                continue
            painter.save()
            painter.translate(mx, my)
            painter.rotate(ang)
            r = QRectF(-w / 2, -h - 1, w, h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 205))
            painter.drawRoundedRect(r, 2, 2)
            painter.setPen(QColor(col).darker(185))
            painter.drawText(r, Qt.AlignmentFlag.AlignCenter, txt)
            painter.restore()

    def _table(self, painter, t: dict, font, bold, col, taken) -> QRectF:
        """Bảng tổng hợp ở góc (Cài đặt ▸ Góc đặt bảng): tiêu đề, dòng tổng, bảng nhóm (cột số căn phải), chú thích."""
        fm, fb = QFontMetricsF(font), QFontMetricsF(bold)
        small = QFont(font)
        small.setPointSizeF(max(6.0, font.pointSizeF() - 1))
        fs = QFontMetricsF(small)
        pad, gap = 8.0, 10.0
        head, rows = t.get("head") or [], t.get("rows") or []
        cw = []
        if head:
            for j in range(len(head)):
                cells = [head[j]] + [r[j] for r in rows]
                cw.append(max(fb.horizontalAdvance(cells[0]), *[fm.horizontalAdvance(c) for c in cells[1:]] or [0]))
        w_tab = sum(cw) + gap * max(0, len(cw) - 1)
        w = max([fb.horizontalAdvance(t["title"])] + [fm.horizontalAdvance(x) for x in t["lines"]] +
                [fs.horizontalAdvance(t.get("foot", "")), w_tab]) + 2 * pad
        h = fb.height() + fm.height() * len(t["lines"]) + (fb.height() + 3 + fm.height() * len(rows) if head else 0) \
            + (fs.height() + 2 if t.get("foot") else 0) + 2 * pad - 2
        br = self.boundingRect()
        w = min(w, br.width() - 8)
        corner = self.opts.get("si_sum_corner", "br")
        x = 12.0 if corner in ("bl", "tl") else br.width() - w - 12.0
        y = 12.0 if corner in ("tl", "tr") else br.height() - h - 12.0
        x, y = max(4.0, x), max(4.0, y)
        r = QRectF(x, y, w, h)
        taken.append(r)
        painter.setPen(QPen(col, 1.6))
        painter.setBrush(QColor(255, 255, 255, 240))
        painter.drawRoundedRect(r, 6, 6)
        yy = y + pad - 1
        painter.setFont(bold)
        painter.setPen(QColor(col).darker(170))
        painter.drawText(QRectF(x + pad, yy, w - 2 * pad, fb.height()), Qt.AlignmentFlag.AlignLeft, t["title"])
        yy += fb.height()
        painter.setFont(font)
        painter.setPen(QColor(30, 30, 30))
        for ln in t["lines"]:
            painter.drawText(QRectF(x + pad, yy, w - 2 * pad, fm.height()), Qt.AlignmentFlag.AlignLeft, ln)
            yy += fm.height()
        if head:
            yy += 3
            painter.setPen(QPen(QColor(col).lighter(130), 0.8))
            painter.drawLine(QPointF(x + pad, yy - 1), QPointF(x + w - pad, yy - 1))
            xs, xx = [], x + pad
            for j, c in enumerate(cw):
                xs.append(xx)
                xx += c + gap
            painter.setFont(bold)
            painter.setPen(QColor(60, 60, 60))
            for j, hv in enumerate(head):
                al = Qt.AlignmentFlag.AlignLeft if j == 0 else Qt.AlignmentFlag.AlignRight
                painter.drawText(QRectF(xs[j], yy, cw[j], fb.height()), al, hv)
            yy += fb.height()
            painter.setFont(font)
            for i, row in enumerate(rows):
                if i % 2 == 0:
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(col.red(), col.green(), col.blue(), 18))
                    painter.drawRect(QRectF(x + pad - 3, yy, w - 2 * pad + 6, fm.height()))
                painter.setPen(QColor(30, 30, 30))
                for j, cell in enumerate(row):
                    al = Qt.AlignmentFlag.AlignLeft if j == 0 else Qt.AlignmentFlag.AlignRight
                    painter.drawText(QRectF(xs[j], yy, cw[j], fm.height()), al, cell)
                yy += fm.height()
        if t.get("foot"):
            yy += 2
            painter.setFont(small)
            painter.setPen(QColor(110, 110, 110))
            painter.drawText(QRectF(x + pad, yy, w - 2 * pad, fs.height()), Qt.AlignmentFlag.AlignLeft, t["foot"])
        return r

    def _box_anchor(self, fi) -> QPointF:
        if fi.bbox is None:
            return QPointF(12, 12)
        p = self._pt((fi.bbox.xMaximum(), fi.bbox.yMaximum()))
        return QPointF(p.x() + 14, p.y())

    def _place(self, fi, w: float, h: float, taken: list, big: list) -> QRectF | None:
        """chỗ đặt ô thông tin quanh lô — thử phải / trái / dưới / trên khung bao lô, chọn chỗ ít đè nhất lên
        ô thông tin khác và bảng tổng hợp (nặng), số đỉnh, độ dài cạnh (nhẹ).  ô luôn ở góc phải trên lô
        nên chọn vài lô kề nhau là các ô chồng lên nhau, che chữ."""
        if fi is None or fi.bbox is None:
            return None
        br = self.boundingRect()
        a = self._pt((fi.bbox.xMinimum(), fi.bbox.yMaximum()))
        b = self._pt((fi.bbox.xMaximum(), fi.bbox.yMinimum()))
        x0, y0, x1, y1 = min(a.x(), b.x()), min(a.y(), b.y()), max(a.x(), b.x()), max(a.y(), b.y())
        cands = [(x1 + 14, y0), (x0 - w - 14, y0), (x1 + 14, y1 - h), (x0 - w - 14, y1 - h), (x0, y1 + 10),
                 (x0, y0 - h - 10), (x1 - w, y1 + 10), (x1 - w, y0 - h - 10), ((x0 + x1 - w) / 2, (y0 + y1 - h) / 2)]

        def area(r: QRectF) -> float:
            return max(0.0, r.width()) * max(0.0, r.height())

        best, cost_b = None, None
        for i, (x, y) in enumerate(cands):
            r = QRectF(min(max(4.0, x), br.width() - w - 4), min(max(4.0, y), br.height() - h - 4), w, h)
            cost = 20.0 * sum(area(r.intersected(t)) for t in big) + sum(area(r.intersected(t)) for t in taken) + 40 * i
            if best is None or cost < cost_b:
                best, cost_b = r, cost
        return best

    def _box(self, painter, lines, at: QPointF, font, bold, col, taken, corner: bool = False, fi=None,
             big: list | None = None):
        lines = [_tr(t) for t in lines]
        fmh, fmb = QFontMetricsF(font), QFontMetricsF(bold)
        w = max([fmb.horizontalAdvance(lines[0])] + [fmh.horizontalAdvance(t) for t in lines[1:]]) + 16
        h = fmb.height() + fmh.height() * (len(lines) - 1) + 12
        br = self.boundingRect()
        r = None if corner else self._place(fi, w, h, taken, big or [])
        if r is None:
            x = min(max(4.0, at.x()), br.width() - w - 4)
            y = min(max(4.0, at.y()), br.height() - h - 4)
            if x + w > br.width() - 4 and not corner:  # không đủ chỗ bên phải lô: đặt sang trái
                x = max(4.0, at.x() - w - 28)
            r = QRectF(x, y, w, h)
        x, y = r.x(), r.y()
        taken.append(r)
        painter.setPen(QPen(col, 1.6))
        painter.setBrush(QColor(255, 255, 255, 236))
        painter.drawRoundedRect(r, 5, 5)
        yy = y + 6
        for i, t in enumerate(lines):
            f = bold if i == 0 else font
            fm = fmb if i == 0 else fmh
            painter.setFont(f)
            painter.setPen(QColor(30, 30, 30) if i else QColor(col).darker(170))
            painter.drawText(QRectF(x + 8, yy, w - 12, fm.height()), Qt.AlignmentFlag.AlignLeft, t)
            yy += fm.height()
        return r


class SelInfo(QObject):
    """Theo dõi chọn đối tượng trên khung bản đồ → tính → vẽ (SelInfoItem). Bật / tắt: Cài đặt hoặc nút Lô đang chọn."""

    def __init__(self, iface, project=None):
        super().__init__()
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.project = project or QgsProject.instance()
        self.item = None
        self.layer = None
        self.running = False
        self.last: list = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._auto)
        self._watched = None
        self.last_sum = None
        # bảng tổng hợp tính dần khi chọn nhiều lô; bỏ qua làm mới khi lựa chọn / cài đặt / hình không đổi
        self._sum_job = None
        self._sum_sig = None
        self._sum_timer = QTimer(self)
        self._sum_timer.setSingleShot(True)
        self._sum_timer.setInterval(0)
        self._sum_timer.timeout.connect(self._sum_tick)
        self._last_sig = None
        self._dirty = True
        self._pending = None

    # ---- vòng đời
    def start(self):
        if self.running:
            return
        self.item = SelInfoItem(self.canvas)
        self.canvas.selectionChanged.connect(self._sel)
        self.canvas.destinationCrsChanged.connect(self._later)
        self.canvas.layersChanged.connect(self._later)
        self.project.layersWillBeRemoved.connect(self._removed)
        self.running = True
        lyr = self.iface.activeLayer() if hasattr(self.iface, "activeLayer") else None
        if isinstance(lyr, QgsVectorLayer) and lyr.selectedFeatureCount():
            self._sel(lyr)

    def stop(self):
        if not self.running:
            return
        for sig, slot in ((self.canvas.selectionChanged, self._sel), (self.canvas.destinationCrsChanged, self._later),
                          (self.canvas.layersChanged, self._later), (self.project.layersWillBeRemoved, self._removed)):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._watch(None)
        self._timer.stop()
        self._stop_sum()
        self._last_sig = None
        if self.item is not None:
            try:
                self.canvas.scene().removeItem(self.item)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.sel_info:SelInfo.stop", _td_e)
            self.item = None
        self.running = False

    def enabled(self) -> bool:
        return bool(S.opt("si_on"))

    def set_enabled(self, on: bool):
        S.set_opt("si_on", bool(on))
        self._dirty = True
        self.refresh()

    def options(self) -> dict:
        o = {k: S.opt(k) for k in OPT_KEYS}
        for k in ("si_color", "si_font", "si_start", "si_area_unit", "si_measure", "si_max_feats", "si_max_vertices",
                  "si_extra_names", "si_alias", "si_sum_on", "si_sum_min", "si_sum_corner", "si_sum_by", "si_sum_rows",
                  "si_sum_doc"):
            o[k] = S.opt(k)
        return o

    # ---- theo dõi
    def _sel(self, layer):
        if isinstance(layer, QgsVectorLayer) and layer.selectedFeatureCount():
            self.layer = layer
        elif layer is self.layer:
            pass  # bỏ chọn ở lớp đang hiện → refresh sẽ xóa
        else:
            return
        self._later()

    def _later(self, *_a):
        self._timer.start()

    def _auto(self):
        """Làm mới tự động (đổi chọn, đổi lớp hiển thị, đổi hệ khung…): bỏ qua khi không có gì đổi."""
        self._refresh(force=False)

    def _changed(self, *_a):
        """Hình / thuộc tính của lớp đang theo dõi vừa sửa: buộc tính lại ở lần làm mới tới."""
        self._dirty = True
        self._timer.start()

    def _sig(self, lyr, ids: list, canvas_crs, opts: dict) -> tuple:
        try:
            return (lyr.id(), len(ids), hash(tuple(ids)), canvas_crs.authid() or canvas_crs.toWkt()[:200],
                    hash(repr(sorted((k, repr(v)) for k, v in opts.items()))))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.sel_info:_sig", _td_e)
            return (id(lyr), len(ids))

    def _stop_sum(self):
        self._sum_timer.stop()
        self._sum_job = None
        self._sum_sig = None

    def _sum_tick(self):
        """Một lượt tính dần bảng tổng hợp; xong thì vẽ lại (bỏ nếu lựa chọn đã đổi)."""
        job, sig = self._sum_job, self._sum_sig
        if job is None or sig != self._last_sig or self.item is None:
            self._stop_sum()
            return
        try:
            done = job.step(SUM_CHUNK)
        except Exception as _td_e:  # noqa: BLE001 — lớp bị xóa / đổi giữa chừng: bỏ bảng
            _log_note("ui.sel_info:_sum_tick", _td_e)
            self._stop_sum()
            return
        if not done:
            a, b = job.progress()
            self._show_pending(f"đang tính {a:,}/{b:,} lô".replace(",", "."))
            self._sum_timer.start()
            return
        sm = job.result()
        self._stop_sum()
        self.last_sum = sm
        table = table_lines(sm, self._pending["opts"]) if self._pending else {}
        if self._pending and table:
            maxf = self._pending["maxf"]
            if sm.get("n_sel", 0) > maxf:
                table["foot"] = (_tr(f"chi tiết đỉnh, cạnh: {maxf} lô đầu") + " · " + table["foot"]) if \
                    sm.get("poly") else (_tr(f"chi tiết: {maxf} đối tượng đầu") + " · " + table["foot"])
        if self._pending:
            self.item.set_feats(self._pending["feats"], self._pending["opts"], [], table)

    def _show_pending(self, txt: str):
        if self.item is None or not self._pending:
            return
        tbl = {"title": _tr(f"{self._pending['n']:,} đối tượng đang chọn".replace(",", ".")), "rows": [],
               "foot": _tr(txt)}
        try:
            self.item.set_feats(self._pending["feats"], self._pending["opts"], [], tbl)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.sel_info:_show_pending", _td_e)

    def _removed(self, ids):
        if self.layer is not None:
            try:
                if self.layer.id() in ids:
                    self._watch(None)
                    self.layer = None
                    if self.item is not None:
                        self.item.clear()
            except RuntimeError:
                self.layer = None

    def _watch(self, layer):
        old = self._watched
        if old is layer:
            return
        if old is not None:
            for sig in WATCH_SIGNALS:
                try:
                    getattr(old, sig).disconnect(self._changed)
                except (TypeError, RuntimeError, AttributeError):
                    pass
        self._watched = layer
        if layer is not None:
            for sig in WATCH_SIGNALS:
                try:
                    getattr(layer, sig).connect(self._changed)
                except (TypeError, RuntimeError, AttributeError):
                    pass

    def refresh(self):
        """Tính lại ngay theo lớp / lựa chọn hiện tại — lời gọi trực tiếp (đổi Cài đặt, đổi trường chia nhóm, bật /
        tắt) luôn tính lại; làm mới tự động theo tín hiệu đi qua `_auto` (bỏ qua khi không có gì đổi)."""
        self._refresh(force=True)

    def _refresh(self, force: bool):
        if self.item is None:
            return
        lyr = self.layer
        try:
            ok = self.enabled() and isinstance(lyr, QgsVectorLayer) and lyr.isValid() and \
                lyr.geometryType() in (FP_POLY, FP_LINE) and lyr.selectedFeatureCount() > 0 and \
                lyr in self.canvas.layers()  # lớp tắt hiển thị: không vẽ
        except RuntimeError:
            ok = False
        if not ok:
            self._watch(None)
            self._stop_sum()
            self._last_sig = None
            self.item.clear()
            self.last = []
            self.last_sum = None
            return
        self._watch(lyr)
        opts = self.options()
        ids = sorted(lyr.selectedFeatureIds())
        maxf = max(1, int(opts.get("si_max_feats", 3)))
        canvas_crs = self.canvas.mapSettings().destinationCrs()
        sig = self._sig(lyr, ids, canvas_crs, opts)
        if not force and sig == self._last_sig and not self._dirty:
            return  # không đổi gì (khung bản đồ đổi lớp hiển thị, đổi tỷ lệ…) → giữ kết quả đã vẽ
        self._last_sig = sig
        self._dirty = False
        self._stop_sum()
        try:

            idn = _ident_tcvn(lyr)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.sel_info:SelInfo.refresh", _td_e)
            idn = None
        feats = []
        summary = []
        req = QgsFeatureRequest().setFilterFids(ids[:maxf])
        for f in lyr.getFeatures(req):
            try:
                feats.append(compute(lyr, f, canvas_crs, opts, idn))
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.sel_info:SelInfo.refresh", _td_e)
                continue
        table = {}
        self.last_sum = None
        if opts.get("si_sum_on", True) and len(ids) > SUM_SYNC:
            # chọn rất nhiều lô → tính dần (QTimer), vẽ ngay phần chi tiết và dòng "đang tính…"
            try:
                self._pending = {"feats": feats, "opts": opts, "maxf": maxf, "layer": lyr, "n": len(ids)}
                self._sum_job = SumAcc(lyr, ids, idn, opts)
                self._sum_sig = sig
                self.last = feats
                self._show_pending("đang tính…")
                self._sum_timer.start()
                return
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.sel_info:SelInfo.refresh", _td_e)
                self._stop_sum()
        if opts.get("si_sum_on", True) and len(ids) >= max(2, int(opts.get("si_sum_min", 2))):
            try:  # bảng tổng hợp ở góc khung bản đồ
                sm = summarize(lyr, ids, idn, opts)
                self.last_sum = sm
                table = table_lines(sm, opts)
                if len(ids) > maxf:
                    table["foot"] = (f"chi tiết đỉnh, cạnh: {maxf} lô đầu · " + table["foot"]) if \
                        lyr.geometryType() == FP_POLY else (f"chi tiết: {maxf} đối tượng đầu · " + table["foot"])
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.sel_info:SelInfo.refresh", _td_e)
                table = {}
        if len(ids) > maxf and not table:
            tot, n = 0.0, 0
            m = Measurer(lyr, opts.get("si_measure", "auto"))
            for f in lyr.getFeatures(QgsFeatureRequest().setFilterFids(ids[:5000])):
                g = f.geometry()
                if g is not None and not g.isEmpty() and g.type() == FP_POLY:
                    tot += m.area(g)
                    n += 1
            summary = [f"Đang chọn {len(ids):,} đối tượng".replace(",", ".") + f" ở “{lyr.name()}”",
                       f"Chi tiết đỉnh, cạnh: {maxf} đối tượng đầu (Cài đặt ▸ số lô hiện chi tiết)"]
            if n:
                summary.insert(1, "Tổng diện tích: " + fmt_area(tot, opts.get("si_area_unit", "ha")) +
                               (" (5.000 đầu)" if len(ids) > 5000 else ""))
        self.last = feats
        self.item.set_feats(feats, opts, summary, table)

    def collect(self, layer, limit: int = 50) -> list:
        """Tính số liệu các đối tượng đang chọn của lớp (không vẽ) — cho Sao chép bảng tọa độ khi tắt hiển thị."""
        if not isinstance(layer, QgsVectorLayer) or not layer.selectedFeatureCount():
            return []
        opts = self.options()
        opts["si_max_vertices"] = 10 ** 9
        canvas_crs = self.canvas.mapSettings().destinationCrs()
        try:

            idn = _ident_tcvn(layer)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.sel_info:SelInfo.collect", _td_e)
            idn = None
        ids = sorted(layer.selectedFeatureIds())[:limit]
        return [compute(layer, f, canvas_crs, opts, idn) for f in layer.getFeatures(QgsFeatureRequest().setFilterFids(ids))]

    # ---- bảng tọa độ
    def table_text(self, feats: list | None = None) -> str:
        """Bảng đỉnh của đối tượng đang hiện (TSV dán Excel): STT, số hiệu đỉnh, X (Bắc), Y (Đông), cạnh tới đỉnh sau."""
        rows = ["Đối tượng\tSố hiệu đỉnh\tX (Bắc)\tY (Đông)\tCạnh tới đỉnh sau (m)"]
        for fi in (self.last if feats is None else feats):
            edge = {na: ln for _a, _b, ln, _az, na, _nb in fi.edges}
            for _pi, _ri, _cpts, pts, nums in fi.rings:
                for (x, y), n in zip(pts, nums):
                    ln = edge.get(n)
                    rows.append(f"{fi.fid}\t{n}\t{fmt(y, 3)}\t{fmt(x, 3)}\t{fmt(ln, 2) if ln is not None else ''}")
        return "\n".join(rows)

    def summary_for(self, layer=None) -> dict | None:
        """Số liệu bảng tổng hợp của lớp (dùng bảng đang vẽ nếu cùng lớp; không thì tính lại, kể cả khi tắt hiển thị)."""
        layer = layer or self.layer
        if not isinstance(layer, QgsVectorLayer) or layer.selectedFeatureCount() == 0 or \
                layer.geometryType() not in (FP_POLY, FP_LINE):
            return None
        if self.last_sum is not None and layer is self.layer:
            return self.last_sum
        try:

            idn = _ident_tcvn(layer)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.sel_info:SelInfo.summary_for", _td_e)
            idn = None
        return summarize(layer, sorted(layer.selectedFeatureIds()), idn, self.options())

    def copy_summary(self, layer=None) -> int:
        """Chép bảng tổng hợp lô đang chọn (TSV, số kiểu Việt Nam) — trả số lô."""
        from qgis.PyQt.QtWidgets import QApplication

        sm = self.summary_for(layer)
        if not sm:
            return 0
        QApplication.clipboard().setText(table_tsv(sm, self.options()))
        return int(sm["n_sel"])

    def copy_table(self, layer=None) -> int:
        from qgis.PyQt.QtWidgets import QApplication

        layer = layer or self.layer
        feats = self.last if self.last and layer is self.layer else self.collect(layer)
        if not feats:
            return 0
        QApplication.clipboard().setText(self.table_text(feats))
        return sum(fi.n_vertices for fi in feats)
