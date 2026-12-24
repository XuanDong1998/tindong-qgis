"""Xuất bảng thuộc tính ra Excel (.xlsx) — nút “Xuất Excel” trên thanh công cụ của bảng thuộc tính.

- Bấm nút: xuất TOÀN BỘ (mọi đối tượng của lớp, mọi cột theo thứ tự cột của bảng).
- Bấm ▾: xuất đúng như bảng đang hiện (dòng sau lọc, cột đang hiện, thứ tự đang sắp) / các dòng đang chọn / Tùy chọn…
  (phạm vi, chọn và sắp cột, tiêu đề tên trường hay bí danh, đổi chữ TCVN3 → Unicode, giá trị hiển thị Value Map…, thêm
  cột fid / diện tích / tâm lô, trang “Thông tin”). Tùy chọn được nhớ; cột đã chọn nhớ theo từng lớp.

Số là số, ngày là ngày Excel, NULL là ô trống (core/xlsxw). Không đổi gì trong lớp, project hay bảng.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from dataclasses import dataclass, field

from qgis.core import (Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeatureRequest,
                       QgsGeometry, QgsProject)
from qgis.PyQt.QtCore import QDate, QDateTime, Qt, QTime, QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialogButtonBox, QFormLayout, QHBoxLayout,
                                 QLineEdit, QListWidget, QListWidgetItem, QToolButton, QVBoxLayout)

from .. import settings as S
from ..core import safe as SAFE
from ..core import vnenc as V
from ..core import xlsxw as X
from ..geom import POLYGON_GEOMETRY
from .attr_unicode import FIELD_ROLE, NO_GEOMETRY, TYPE_ROLE, FIELD_COLUMN, _ival, _is_null, is_text_field, layer_key
from .common import distance_area
from .dlg490 import may_replace, xlsx_path
from ..core.log import note as _log_note
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QFileDialog as _td_QFileDialog, QGroupBox as _td_QGroupBox, QLabel as _td_QLabel, QMenu as _td_QMenu, QMessageBox as _td_QMessageBox, QProgressDialog as _td_QProgressDialog, QPushButton as _td_QPushButton, QRadioButton as _td_QRadioButton, QToolButton as _td_QToolButton
from ..i18n.qtx import tbar as _tdbar

TITLE = "Forest and Parcel Toolkit – Xuất Excel"
REPRESENT_TYPES = {"ValueMap", "ValueRelation", "RelationReference", "CheckBox", "Classification"}
HEADER_MODES = (("name", "Tên trường"), ("alias", "Bí danh (alias) nếu có, không có thì tên trường"),
                ("both", "Tên trường (bí danh)"))
TCVN_MODES = (("table", "Theo bảng: ô “TCVN3 → Unicode” đang bật thì đổi"),
              ("on", "Luôn đổi các cột chữ TCVN3 sang Unicode"), ("off", "Giữ nguyên giá trị gốc"))
EXTRAS = (("fid", "fid (mã đối tượng của QGIS)"),
          ("area", "Diện tích tính lại (ha) – theo ellipsoid của project"),
          ("xy", "Tâm lô X, Y – theo hệ tọa độ của lớp"),
          ("lonlat", "Tâm lô kinh độ, vĩ độ (WGS 84)"))
SCOPES = (("all", "Toàn bộ lớp"), ("table", "Đúng như bảng đang hiện (dòng sau lọc, thứ tự đang sắp)"),
          ("selected", "Các dòng đang chọn"))
CHUNK = 2000
BIG_ROWS = 5000  # nhiều hơn: hiện hộp tiến độ có nút Dừng


# ---------------------------------------------------------------- giá trị
def _qt_int(t) -> int:
    try:
        return _ival(t)
    except (TypeError, ValueError):
        return -1


def field_kind(f) -> tuple[str, int | None]:
    """(kiểu cột Excel, số chữ số thập phân) theo kiểu trường."""
    t = _qt_int(f.type())
    name = (f.typeName() or "").lower()
    if t == 1 or name in ("bool", "boolean"):
        return "b", None
    if t in (2, 3, 4, 5) or name in ("integer", "int", "int4", "int8", "integer64", "bigint", "smallint", "int2"):
        return "i", None
    if t == 6 or name in ("double", "real", "float", "float8", "numeric", "decimal"):
        p = int(f.precision() or 0)
        return "f", (p if 0 < p <= 10 else None)
    if t == 14 or name == "date":
        return "d", None
    if t == 16 or name in ("datetime", "timestamp"):
        return "dt", None
    if t == 15 or name == "time":
        return "t", None
    return "s", None


def py_value(v):
    """Giá trị QGIS → giá trị Python cho Excel (None = ô trống)."""
    if v is None or _is_null(v):
        return None
    if isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, QDateTime):
        if not v.isValid():
            return None
        d, t = v.date(), v.time()
        return dt.datetime(d.year(), d.month(), d.day(), t.hour(), t.minute(), t.second(), t.msec() * 1000)
    if isinstance(v, QDate):
        return dt.date(v.year(), v.month(), v.day()) if v.isValid() else None
    if isinstance(v, QTime):
        return dt.time(v.hour(), v.minute(), v.second(), v.msec() * 1000) if v.isValid() else None
    if isinstance(v, (dt.date, dt.time)):
        return v
    if isinstance(v, (bytes, bytearray)) or type(v).__name__ == "QByteArray":
        return f"<dữ liệu nhị phân {len(v)} byte>"
    if isinstance(v, (list, tuple, dict)):
        try:
            return json.dumps(v, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return str(v)
    return str(v)


# ---------------------------------------------------------------- cột và dòng của bảng
def config_field_order(layer) -> list:
    """Mọi trường theo thứ tự cột trong cấu hình bảng của lớp (kể cả cột đang ẩn); trường không có trong cấu hình nối
    sau theo thứ tự lớp."""
    fields = layer.fields()
    out = []
    try:
        for c in layer.attributeTableConfig().columns():
            if c.name:
                i = fields.indexOf(c.name)
                if i >= 0 and i not in out:
                    out.append(i)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.table_excel:config_field_order", _td_e)
        out = []
    out += [i for i in range(fields.count()) if i not in out]
    return out


def table_columns(dv) -> list:
    """Chỉ số trường của các cột ĐANG HIỆN trên bảng, theo thứ tự đang thấy (kể cả khi bạn kéo đổi chỗ cột)."""
    try:
        view = dv.tableView()
        fm = view.model()
        hdr = view.horizontalHeader()
    except (RuntimeError, AttributeError):
        return []
    if fm is None:
        return []
    out = []
    for vis in range(hdr.count()):
        c = hdr.logicalIndex(vis)
        if view.isColumnHidden(c):
            continue
        ix = fm.index(0, c) if fm.rowCount() > 0 else None
        fi = None
        if ix is not None:
            if TYPE_ROLE is not None:
                t = fm.data(ix, TYPE_ROLE)
                if t is not None and _ival(t) != FIELD_COLUMN:
                    continue
            fi = fm.data(ix, FIELD_ROLE)
        if fi is None:
            try:
                fi = fm.fieldIdx(c) if hasattr(fm, "fieldIdx") else None
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.table_excel:table_columns", _td_e)
                fi = None
        if isinstance(fi, int) and not isinstance(fi, bool) and fi >= 0 and fi not in out:
            out.append(fi)
    return out


def table_row_ids(dv) -> list:
    """fid các dòng bảng đang hiện, đúng thứ tự đang sắp."""
    from .table_mark import filter_model

    fm = filter_model(dv)
    if fm is None:
        return []
    out = []
    try:
        for r in range(fm.rowCount()):
            out.append(int(fm.rowToId(fm.index(r, 0))))
    except (RuntimeError, AttributeError, TypeError):
        return []
    return out


# ---------------------------------------------------------------- xuất
@dataclass
class ExcelSpec:
    scope: str = "all"  # all | table | selected
    fields: list | None = None  # chỉ số trường theo thứ tự; None = mọi trường theo cấu hình bảng
    header: str = "name"
    tcvn: str = "table"
    represent: bool = True
    extras: tuple = ()
    info: bool = True
    notes: list = field(default_factory=list)


def tcvn_plan(layer, mode: str, unicode_mgr=None):
    """(tập chỉ số trường đổi sang Unicode, hàm đổi, mô tả)."""
    if mode == "off":
        return set(), None, "giữ nguyên"
    smart = True
    targets = set()
    on = False
    if unicode_mgr is not None and getattr(unicode_mgr, "running", False):
        try:
            st = unicode_mgr.state(layer)
            targets = set(st.target_fields())
            on = bool(st.on)
            smart = bool(unicode_mgr.opts.get("smart_case", True))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.table_excel:tcvn_plan", _td_e)
            targets = set()
    else:
        try:
            from .attr_unicode import sample_detection

            det = sample_detection(layer)
            fields = layer.fields()
            targets = {i for i in range(fields.count())
                       if is_text_field(fields.at(i)) and det.get(fields.at(i).name()) is not None
                       and det[fields.at(i).name()].is_tcvn3}
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.table_excel:tcvn_plan", _td_e)
            targets = set()
    if mode == "table" and not on:
        return set(), None, "giữ nguyên (ô “TCVN3 → Unicode” của bảng đang tắt)"
    if not targets:
        return set(), None, "không có cột chữ TCVN3"

    def conv(s, _smart=smart):
        if not isinstance(s, str) or not s or V.has_unicode_vn(s):
            return s
        return V.to_unicode(s, _smart)

    names = ", ".join(layer.fields().at(i).name() for i in sorted(targets))
    return targets, conv, f"đổi sang Unicode: {names}"


def _represent_plan(layer, idx: list, on: bool) -> dict:
    """{chỉ số trường: (formatter, config, cache)} cho các cột hiện giá trị theo kiểu sửa (Value Map…)."""
    if not on:
        return {}
    reg = QgsApplication.fieldFormatterRegistry()
    out = {}
    for i in idx:
        try:
            setup = layer.editorWidgetSetup(i)
            if setup.type() not in REPRESENT_TYPES:
                continue
            fmt = reg.fieldFormatter(setup.type())
            cfg = setup.config()
            out[i] = (fmt, cfg, fmt.createCache(layer, i, cfg))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.table_excel:_represent_plan", _td_e)
            continue
    return out


def _header(f, mode: str) -> str:
    name, alias = f.name(), (f.alias() or "").strip()
    if mode == "alias":
        return alias or name
    if mode == "both" and alias and alias != name:
        return f"{name} ({alias})"
    return name


def _center(g: QgsGeometry, polygon: bool):
    if g is None or g.isEmpty():
        return None
    c = g.centroid()
    if polygon and (c is None or c.isEmpty() or not g.contains(c)):
        c = g.pointOnSurface()
    if c is None or c.isEmpty():
        return None
    return c.asPoint()


def export(layer, spec: ExcelSpec, path: str, ids: list | None = None, unicode_mgr=None, version: str = "",
           progress=None, cancel=None) -> dict:
    """Ghi tệp .xlsx. ids: danh sách fid theo thứ tự muốn xuất (None = cả lớp, theo thứ tự của nguồn dữ liệu)."""
    fields = layer.fields()
    idx = list(spec.fields) if spec.fields else config_field_order(layer)
    idx = [i for i in idx if 0 <= i < fields.count()]
    targets, conv, tcvn_desc = tcvn_plan(layer, spec.tcvn, unicode_mgr)
    targets &= set(idx)
    rep = _represent_plan(layer, idx, spec.represent)
    cols = []
    for i in idx:
        f = fields.at(i)
        kind, dec = ("s", None) if i in rep else field_kind(f)
        cols.append(X.Col(_header(f, spec.header), kind, dec))
    extras = [e for e, _t in EXTRAS if e in spec.extras]
    polygon = layer.geometryType() == POLYGON_GEOMETRY if layer.isSpatial() else False
    crs = layer.crs()
    geographic = bool(crs.isGeographic()) if crs.isValid() else False
    need_geom = layer.isSpatial() and any(e in extras for e in ("area", "xy", "lonlat"))
    if not layer.isSpatial():
        extras = [e for e in extras if e == "fid"]
    for e in extras:
        if e == "fid":
            cols.append(X.Col("fid", "i"))
        elif e == "area":
            cols.append(X.Col("Diện tích tính lại (ha)", "f", 4))
        elif e == "xy":
            nd = 8 if geographic else 3
            cols += [X.Col("Tâm lô X", "f", nd), X.Col("Tâm lô Y", "f", nd)]
        elif e == "lonlat":
            cols += [X.Col("Kinh độ (WGS 84)", "f", 7), X.Col("Vĩ độ (WGS 84)", "f", 7)]
    da = distance_area(layer) if "area" in extras else None
    to_ll = None
    if "lonlat" in extras and crs.isValid():
        to_ll = QgsCoordinateTransform(crs, QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())

    def row_of(ft):
        a = ft.attributes()
        out = []
        for i in idx:
            v = a[i] if i < len(a) else None
            if i in rep and not _is_null(v) and v is not None:
                fmt, cfg, cache = rep[i]
                try:
                    v = fmt.representValue(layer, i, cfg, cache, v)
                except Exception as _td_e:  # noqa: BLE001
                    _log_note("ui.table_excel:export.row_of", _td_e)
            v = py_value(v)
            if conv is not None and i in targets and isinstance(v, str):
                v = conv(v)
            out.append(v)
        if extras:
            g = ft.geometry() if need_geom else None
            for e in extras:
                if e == "fid":
                    out.append(int(ft.id()))
                elif e == "area":
                    try:
                        out.append(None if g is None or g.isEmpty() else da.measureArea(g) / 10000.0)
                    except Exception:  # noqa: BLE001
                        out.append(None)
                elif e in ("xy", "lonlat"):
                    p = _center(g, polygon) if g is not None else None
                    if p is None:
                        out += [None, None]
                    elif e == "xy":
                        out += [p.x(), p.y()]
                    else:
                        try:
                            q = to_ll.transform(p) if to_ll is not None else None
                            out += [q.x(), q.y()] if q is not None else [None, None]
                        except Exception as _td_e:  # noqa: BLE001
                            _log_note("ui.table_excel:export.row_of", _td_e)
                            out += [None, None]
        return out

    def request():
        req = QgsFeatureRequest()
        if not need_geom:
            req.setFlags(NO_GEOMETRY)
        req.setSubsetOfAttributes(idx)
        return req

    count = [0]

    def rows():
        if ids is None:
            for ft in layer.getFeatures(request()):
                count[0] += 1
                yield row_of(ft)
            return
        for k in range(0, len(ids), CHUNK):
            part = ids[k:k + CHUNK]
            req = request()
            req.setFilterFids(part)
            got = {ft.id(): row_of(ft) for ft in layer.getFeatures(req)}
            for fid in part:
                r = got.get(fid)
                if r is not None:
                    count[0] += 1
                    yield r

    total = len(ids) if ids is not None else max(0, int(layer.featureCount()))
    sheets = [X.Sheet(_sheet_title(layer.name()), cols, rows())]
    if spec.info:
        sheets.append(X.Sheet("Thông tin", [X.Col("Mục", "s", width=34), X.Col("Nội dung", "s", width=100)],
                              _info_rows(layer, spec, cols, count, crs, tcvn_desc, rep, extras, fields, version),
                              filter=False))
    res = X.write(path, sheets, title=layer.name(), creator="Forest and Parcel Toolkit",
                  app=f"Forest and Parcel Toolkit {version}".strip(), progress=progress, cancel=cancel,
                  big=total * max(1, len(cols)) > 4_000_000)
    res.update(cols=len(cols), tcvn=tcvn_desc, represent=sorted(fields.at(i).name() for i in rep), expected=total)
    return res


def _info_rows(layer, spec, cols, count, crs, tcvn_desc, rep, extras, fields, version):
    """Trang “Thông tin” — sinh SAU khi đã ghi xong trang dữ liệu (số dòng thật)."""
    scope = dict(SCOPES).get(spec.scope, spec.scope)
    from ..core.layer_src import share_label

    info = [["Lớp", layer.name()], ["Nguồn dữ liệu", share_label(layer)],
            ["Hệ tọa độ", f"{crs.authid()} · {crs.description()}".strip(" ·") if crs.isValid() else ""],
            ["Phạm vi xuất", scope], ["Số dòng", count[0]], ["Số cột", len(cols)]]
    if layer.subsetString():
        info.append(["Bộ lọc của lớp (Provider Feature Filter)", layer.subsetString()])
    info.append(["Chữ TCVN3", tcvn_desc])
    if rep:
        info.append(["Giá trị theo kiểu hiển thị", ", ".join(fields.at(i).name() for i in sorted(rep))])
    if "area" in extras:
        ell = QgsProject.instance().ellipsoid()
        info.append(["Diện tích tính lại", "theo ellipsoid " + (ell if ell and ell.upper() != "NONE"
                                                                else "EPSG:7030 (WGS 84, project chưa đặt)")])
    if "xy" in extras or "lonlat" in extras:
        info.append(["Tâm lô", "trọng tâm; lô hình cong mà trọng tâm rơi ra ngoài thì lấy điểm nằm trong lô"])
    for n in spec.notes:
        info.append(["Ghi chú", n])
    info += [["Thời điểm xuất", dt.datetime.now().strftime("%d/%m/%Y %H:%M")],
             ["Phần mềm", f"QGIS {Qgis.version()} · plugin Forest and Parcel Toolkit {version}".strip()]]
    for r in info:
        yield [str(r[0]), str(r[1])]


def _sheet_title(name: str) -> str:
    return re.sub(r"\s+", " ", str(name or "Dữ liệu")).strip()[:31] or "Dữ liệu"


def safe_filename(name: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name or "bang")).strip(" .")
    return (s or "bang")[:80]


def default_path(layer) -> str:
    d = S.excel_options()["dir"]
    if not d or not os.path.isdir(d):
        from qgis.PyQt.QtCore import QStandardPaths

        d = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or os.path.expanduser("~")
    return os.path.join(d, f"{safe_filename(layer.name())}_{dt.date.today().strftime('%d-%m-%Y')}.xlsx")


def write_atomic(fn, path: str) -> tuple[str, str]:
    """Ghi qua tệp tạm rồi thay: (đường dẫn đã ghi, ghi chú). Tệp đích đang mở trong Excel (bị khóa) → thêm giờ vào tên."""
    part = path + ".part"
    try:
        fn(part)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    try:
        os.replace(part, path)
        return path, ""
    except PermissionError:
        stem, ext = os.path.splitext(path)
        alt = f"{stem}_{dt.datetime.now().strftime('%H%M%S')}{ext or '.xlsx'}"
        os.replace(part, alt)
        return alt, f"Tệp “{os.path.basename(path)}” đang mở (Excel khóa tệp) nên đã ghi sang “{os.path.basename(alt)}”."


# ---------------------------------------------------------------- giao diện
class ExcelExportDialog(_td_QDialog):
    """Hộp Tùy chọn xuất Excel."""

    def __init__(self, layer, dv=None, unicode_mgr=None, parent=None, scope: str | None = None):
        super().__init__(parent)
        self.layer, self.dv, self.unicode_mgr = layer, dv, unicode_mgr
        self.setWindowTitle(f"{TITLE} · {layer.name()}")
        o = S.excel_options()
        lay = QVBoxLayout(self)
        n_all = max(0, int(layer.featureCount()))
        self.ids_table = table_row_ids(dv) if dv is not None else []
        self.ids_sel = list(layer.selectedFeatureIds())
        g1 = _td_QGroupBox("Dòng")
        v1 = QVBoxLayout(g1)
        self.rb = {}
        counts = {"all": n_all, "table": len(self.ids_table), "selected": len(self.ids_sel)}
        for k, text in SCOPES:
            b = _td_QRadioButton(f"{text} — {_n(counts[k])} dòng")
            b.setEnabled(counts[k] > 0 or k == "all")
            v1.addWidget(b)
            self.rb[k] = b
        want = scope or o["scope"]
        if not self.rb.get(want) or not self.rb[want].isEnabled():
            want = "all"
        self.rb[want].setChecked(True)
        lay.addWidget(g1)

        g2 = _td_QGroupBox("Cột (tích để xuất, kéo hoặc dùng ↑ ↓ để đổi thứ tự)")
        v2 = QVBoxLayout(g2)
        self.cols = QListWidget()
        self.cols.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.cols.setMinimumHeight(180)
        fields = layer.fields()
        saved = S.excel_layer_fields(layer_key(layer))
        order = config_field_order(layer)
        shown = set(table_columns(dv)) if dv is not None else set(order)
        if saved:
            by_name = {fields.at(i).name(): i for i in order}
            first = [by_name[n] for n in saved if n in by_name]
            order = first + [i for i in order if i not in first]
            checked = set(first)
        else:
            checked = shown or set(order)
        for i in order:
            f = fields.at(i)
            alias = (f.alias() or "").strip()
            it = QListWidgetItem(f"{f.name()}" + (f"  ·  {alias}" if alias and alias != f.name() else "")
                                 + f"   [{f.typeName()}]")
            it.setData(Qt.ItemDataRole.UserRole, i)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if i in checked else Qt.CheckState.Unchecked)
            self.cols.addItem(it)
        v2.addWidget(self.cols)
        row = QHBoxLayout()
        for text, fn in (("Chọn hết", self._all), ("Bỏ hết", self._none), ("Như bảng đang hiện", self._like_table),
                         ("↑", lambda: self._move(-1)), ("↓", lambda: self._move(1))):
            b = _td_QPushButton(text)
            b.clicked.connect(lambda _c=False, f=fn: f())
            row.addWidget(b)
        row.addStretch(1)
        v2.addLayout(row)
        lay.addWidget(g2, 1)

        g3 = _td_QGroupBox("Cách ghi")
        f3 = QFormLayout(g3)
        self.header = QComboBox()
        for k, t in HEADER_MODES:
            self.header.addItem(t, k)
        self.header.setCurrentIndex(max(0, self.header.findData(o["header"])))
        self.tcvn = QComboBox()
        for k, t in TCVN_MODES:
            self.tcvn.addItem(t, k)
        self.tcvn.setCurrentIndex(max(0, self.tcvn.findData(o["tcvn"])))
        self.represent = _td_QCheckBox("Ghi giá trị như bảng hiển thị cho cột Value Map, Value Relation, Relation Reference, "
                                   "Check Box")
        self.represent.setChecked(o["represent"])
        f3.addRow("Tiêu đề cột", self.header)
        f3.addRow("Chữ TCVN3", self.tcvn)
        f3.addRow(self.represent)
        self.extra = {}
        ex_box = QVBoxLayout()
        for k, t in EXTRAS:
            c = _td_QCheckBox(t)
            c.setChecked(k in o["extras"])
            if k != "fid" and not layer.isSpatial():
                c.setEnabled(False)
            ex_box.addWidget(c)
            self.extra[k] = c
        f3.addRow("Thêm cột", ex_box)
        self.info = _td_QCheckBox("Trang “Thông tin”: nguồn dữ liệu, hệ tọa độ, phạm vi, bộ lọc, thời điểm xuất")
        self.info.setChecked(o["info"])
        self.open_after = _td_QCheckBox("Mở tệp sau khi xuất")
        self.open_after.setChecked(o["open"])
        f3.addRow(self.info)
        f3.addRow(self.open_after)
        lay.addWidget(g3)

        prow = QHBoxLayout()
        self.path = QLineEdit(default_path(layer))
        self._agreed = ""
        b = _td_QToolButton()
        b.setText("…")
        b.clicked.connect(self._browse)
        prow.addWidget(_td_QLabel("Tệp"))
        prow.addWidget(self.path, 1)
        prow.addWidget(b)
        lay.addLayout(prow)
        bb = QDialogButtonBox()
        self.go = bb.addButton("Xuất Excel", QDialogButtonBox.ButtonRole.AcceptRole)
        bb.addButton("Đóng", QDialogButtonBox.ButtonRole.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(640, 720)

    def _items(self):
        return [self.cols.item(r) for r in range(self.cols.count())]

    def _all(self):
        for it in self._items():
            it.setCheckState(Qt.CheckState.Checked)

    def _none(self):
        for it in self._items():
            it.setCheckState(Qt.CheckState.Unchecked)

    def _like_table(self):
        shown = table_columns(self.dv) if self.dv is not None else []
        if not shown:
            return
        items = {it.data(Qt.ItemDataRole.UserRole): it for it in self._items()}
        order = shown + [i for i in items if i not in shown]
        self.cols.blockSignals(True)
        for _ in range(self.cols.count()):
            self.cols.takeItem(0)
        for i in order:
            it = items[i]
            it.setCheckState(Qt.CheckState.Checked if i in shown else Qt.CheckState.Unchecked)
            self.cols.addItem(it)
        self.cols.blockSignals(False)

    def _move(self, d: int):
        r = self.cols.currentRow()
        if r < 0 or not (0 <= r + d < self.cols.count()):
            return
        it = self.cols.takeItem(r)
        self.cols.insertItem(r + d, it)
        self.cols.setCurrentRow(r + d)

    def _browse(self):
        p, _f = _td_QFileDialog.getSaveFileName(self, "Lưu tệp Excel", self.path.text(), "Excel (*.xlsx)")
        if p:
            self._agreed = p if os.path.exists(p) else ""      # the save dialog has just asked about this file
            self.path.setText(p if p.lower().endswith(".xlsx") else p + ".xlsx")

    def accept(self):
        p = self.path.text().strip()
        if p and not p.lower().endswith(".xlsx"):               # as run_export() does
            p += ".xlsx"
        if p and p != self._agreed and not may_replace(self, p):
            return
        super().accept()

    def scope(self) -> str:
        return next(k for k, b in self.rb.items() if b.isChecked())

    def spec(self) -> ExcelSpec:
        fields = [it.data(Qt.ItemDataRole.UserRole) for it in self._items()
                  if it.checkState() == Qt.CheckState.Checked]
        return ExcelSpec(scope=self.scope(), fields=fields, header=self.header.currentData(),
                         tcvn=self.tcvn.currentData(), represent=self.represent.isChecked(),
                         extras=tuple(k for k, c in self.extra.items() if c.isChecked() and c.isEnabled()),
                         info=self.info.isChecked())

    def ids(self):
        s = self.scope()
        return None if s == "all" else (self.ids_table if s == "table" else self.ids_sel)

    def remember(self):
        sp = self.spec()
        S.save_excel_options(scope=sp.scope, header=sp.header, tcvn=sp.tcvn, represent=sp.represent,
                             extras=",".join(sp.extras), info=sp.info, open=self.open_after.isChecked())
        names = [self.layer.fields().at(i).name() for i in sp.fields]
        S.save_excel_layer_fields(layer_key(self.layer), names)


def _n(x: int) -> str:
    return f"{int(x):,}".replace(",", ".")


def run_export(layer, spec: ExcelSpec, path: str, ids, parent=None, unicode_mgr=None, open_after: bool = True,
               bar=None) -> str | None:
    """Xuất có hộp tiến độ (bảng lớn), báo kết quả. Trả đường dẫn đã ghi hoặc None."""
    from ..core.version import plugin_version

    if not path:
        return None
    if not path.lower().endswith(".xlsx"):
        path += ".xlsx"
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    except OSError:
        pass
    total = len(ids) if ids is not None else int(layer.featureCount())
    dlg = None
    if total > BIG_ROWS:
        dlg = _td_QProgressDialog(f"Đang xuất {_n(total)} dòng ra Excel…", "Dừng", 0, max(1, total), parent)
        dlg.setWindowTitle(TITLE)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(400)

    def progress(n):
        if dlg is not None:
            dlg.setValue(min(total, int(n)))
            QApplication.processEvents()

    def cancel():
        return dlg is not None and dlg.wasCanceled()

    out = {}
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        def work(p):
            out.update(export(layer, spec, p, ids, unicode_mgr, plugin_version(), progress, cancel))

        written, note = write_atomic(work, path)
    except InterruptedError:
        _bar_msg(bar, "Đã dừng xuất Excel (không tạo tệp).", Qgis.MessageLevel.Info)
        return None
    except Exception as e:  # noqa: BLE001
        QApplication.restoreOverrideCursor()
        try:
            _td_QMessageBox.warning(parent, TITLE, f"Không ghi được tệp Excel:\n{path}\n\n{e}")
        finally:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)  # cân với lần trả ở finally
        return None
    finally:
        QApplication.restoreOverrideCursor()
        if dlg is not None:
            dlg.close()
    S.save_excel_options(dir=os.path.dirname(os.path.abspath(written)))
    msg = f"Đã xuất {_n(out.get('rows', 0))} dòng × {out.get('cols', 0)} cột ra {written}"
    if out.get("split"):
        msg += f" (quá giới hạn dòng của Excel: chia thêm {out['split']} trang)"
    if out.get("cut"):
        msg += f"; {out['cut']} ô chữ dài quá 32.767 ký tự đã bị cắt"
    if note:
        msg += ". " + note
    _bar_msg(bar, msg, Qgis.MessageLevel.Success, written)
    if open_after:
        QDesktopServices.openUrl(QUrl.fromLocalFile(written))
    return written


def _bar_msg(bar, text: str, level, path: str | None = None):
    try:
        if bar is None:
            from qgis.utils import iface

            bar = _tdbar(iface.messageBar()) if iface is not None else None
        if bar is None:
            return
        w = bar.createMessage(TITLE, SAFE.esc(text))       # the message bar draws HTML; text holds a path
        if path:
            for label, target in (("Mở tệp", path), ("Mở thư mục", os.path.dirname(path))):
                b = _td_QPushButton(label, w)
                b.clicked.connect(lambda _c=False, t=target: QDesktopServices.openUrl(QUrl.fromLocalFile(t)))
                w.layout().addWidget(b)
        bar.pushWidget(w, level, 12)
    except (RuntimeError, AttributeError):
        pass


class ExcelButton:
    """Nút “Xuất Excel” (MenuButtonPopup) trên thanh công cụ của MỘT bảng thuộc tính."""

    def __init__(self, owner, toolbar, layer, dv, dlg, unicode_mgr=None, bar_fn=None):
        self.owner, self.layer, self.dv, self.dlg = owner, layer, dv, dlg
        self.unicode_mgr = unicode_mgr
        self.bar_fn = bar_fn or (lambda: None)
        b = _td_QToolButton(toolbar)
        b.setObjectName("tdpub_excel_toolbutton")
        b.setText("Xuất Excel")
        b.setIcon(QgsApplication.getThemeIcon("/mIconTableLayer.svg"))
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        b.setToolTip("Xuất bảng ra Excel (.xlsx).\nBấm nút: xuất TOÀN BỘ (mọi dòng, mọi cột).\n"
                     "Bấm ▾: xuất đúng như bảng đang hiện, các dòng đang chọn, hoặc Tùy chọn… (chọn cột, đổi TCVN3, "
                     "thêm diện tích / tọa độ tâm lô).")
        m = _td_QMenu(b)
        self.a_all = m.addAction("Xuất toàn bộ (mọi dòng, mọi cột)…")
        self.a_table = m.addAction("Xuất đúng như bảng đang hiện (dòng sau lọc, cột đang hiện, thứ tự đang sắp)…")
        self.a_sel = m.addAction("Xuất các dòng đang chọn…")
        m.addSeparator()
        self.a_opts = m.addAction("Tùy chọn xuất Excel…")
        m.addSeparator()  # nhập ngược, tổng hợp diện tích
        self.a_import = m.addAction("Nhập từ Excel để cập nhật thuộc tính…")
        self.a_pivot = m.addAction("Bảng tổng hợp diện tích → Excel…")
        self.a_import.triggered.connect(lambda _c=False: self.import_excel())
        self.a_pivot.triggered.connect(lambda _c=False: self.pivot())
        self.a_all.triggered.connect(lambda _c=False: self.quick("all"))
        self.a_table.triggered.connect(lambda _c=False: self.quick("table"))
        self.a_sel.triggered.connect(lambda _c=False: self.quick("selected"))
        self.a_opts.triggered.connect(lambda _c=False: self.options())
        m.aboutToShow.connect(self._sync)
        b.setMenu(m)
        b.clicked.connect(lambda _c=False: self.quick("all"))
        self.btn, self.menu = b, m
        self.act = toolbar.addWidget(b)
        # “Dọn lớp” ngay trên bảng — như Pack Table của MapInfo (bạn tìm chức năng xóa hàng trống ở bảng)
        pb = _td_QToolButton(toolbar)
        pb.setObjectName("tdpub_pack_toolbutton")
        pb.setText("Dọn lớp")
        pb.setIcon(QgsApplication.getThemeIcon("/mActionDeleteSelectedFeatures.svg"))
        pb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        pb.setToolTip("Như Pack Table của MapInfo: xóa hàng trống / hàng không hình / chấm vụn sau khi cắt (sao lưu "
                      "trước), sửa cột fid trùng / trống, đánh số thứ tự, ghi lại tệp cho fid liền 1..N.")
        pb.clicked.connect(lambda _c=False: self.pack())
        self.pbtn = pb
        self.pact = toolbar.addWidget(pb)

    def pack(self):
        from . import fit
        from .pack_dialog import PackDialog

        try:
            from qgis.utils import iface as _iface
        except ImportError:
            _iface = None
        d = PackDialog(_iface, self.layer, self.dlg)
        fit.show(d)
        self._child = d
        return d

    def import_excel(self):
        from .table_import import ImportDialog

        d = ImportDialog(None, self.layer, self.dlg)
        d.show()
        self._child = d
        return d

    def pivot(self):
        from .table_pivot import PivotDialog

        try:
            from qgis.core import QgsWkbTypes

            if self.layer.geometryType() != QgsWkbTypes.GeometryType.PolygonGeometry:
                _td_QMessageBox.information(self.dlg, "Forest and Parcel Toolkit", "Bảng tổng hợp diện tích dùng cho lớp vùng (lô).")
                return None
        except RuntimeError:
            return None
        d = PivotDialog(None, self.layer, self.dlg)
        d.show()
        self._child = d
        return d

    def _sync(self):
        try:
            n_sel = int(self.layer.selectedFeatureCount())
            self.a_sel.setText(f"Xuất các dòng đang chọn ({_n(n_sel)})…")
            self.a_sel.setEnabled(n_sel > 0)
            from .table_mark import filter_model

            fm = filter_model(self.dv)
            n_tab = int(fm.rowCount()) if fm is not None else 0  # đếm nhanh, không duyệt từng dòng
            self.a_table.setText(f"Xuất đúng như bảng đang hiện ({_n(n_tab)} dòng, cột đang hiện)…")
            self.a_table.setEnabled(n_tab > 0)
            self.a_all.setText(f"Xuất toàn bộ ({_n(self.layer.featureCount())} dòng, mọi cột)…")
        except RuntimeError:
            pass

    def quick(self, scope: str):
        o = S.excel_options()
        p, _f = _td_QFileDialog.getSaveFileName(self.dlg, "Lưu tệp Excel", default_path(self.layer), "Excel (*.xlsx)")
        p = xlsx_path(self.dlg, p)
        if not p:
            return None
        if scope == "all":
            ids, fields = None, None
        elif scope == "table":
            ids, fields = table_row_ids(self.dv), table_columns(self.dv) or None
        else:
            ids, fields = list(self.layer.selectedFeatureIds()), table_columns(self.dv) or None
            order = table_row_ids(self.dv)  # theo thứ tự bảng đang sắp nếu có
            if order:
                want, seen = set(ids), set(order)
                ids = [i for i in order if i in want] + [i for i in ids if i not in seen]
        spec = ExcelSpec(scope=scope, fields=fields, header=o["header"], tcvn=o["tcvn"], represent=o["represent"],
                         extras=(), info=o["info"])
        return run_export(self.layer, spec, p, ids, self.dlg, self.unicode_mgr, o["open"], self.bar_fn())

    def options(self):
        d = ExcelExportDialog(self.layer, self.dv, self.unicode_mgr, self.dlg)
        try:
            from .fit import exec_modal as fit_exec

            ok = fit_exec(d)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.table_excel:ExcelButton.options", _td_e)
            ok = d.exec()
        if not ok:
            return None
        d.remember()
        sp = d.spec()
        if not sp.fields:
            _td_QMessageBox.information(self.dlg, TITLE, "Chưa chọn cột nào để xuất.")
            return None
        return run_export(self.layer, sp, d.path.text().strip(), d.ids(), self.dlg, self.unicode_mgr,
                          d.open_after.isChecked(), self.bar_fn())

    def remove(self, toolbar):
        try:
            if self.act is not None and toolbar is not None:
                toolbar.removeAction(self.act)
            self.btn.deleteLater()
            if getattr(self, "pact", None) is not None and toolbar is not None:
                toolbar.removeAction(self.pact)
            if getattr(self, "pbtn", None) is not None:
                self.pbtn.deleteLater()
        except RuntimeError:
            pass
