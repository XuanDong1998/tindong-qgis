"""Khung “Kiểm tra lớp”: chạy 49 phép ở luồng nền, điểm sức khỏe, danh sách lỗi theo nhóm, phóng tới, chọn lô,
bỏ qua có trí nhớ, sửa an toàn (một lệnh hoàn tác, tự chụp lưu trước), lớp lỗi, xuất Excel."""
from __future__ import annotations


from qgis.core import (QgsApplication, QgsCategorizedSymbolRenderer, QgsCoordinateTransform, QgsFeature, QgsField,
                       QgsGeometry, QgsMapLayerProxyModel, QgsMarkerSymbol, QgsProject, QgsRendererCategory, QgsTask,
                       QgsVectorLayer, QgsVectorLayerFeatureSource)
from qgis.gui import QgsMapLayerComboBox
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QBrush, QColor, QFont
from qgis.PyQt.QtWidgets import (QDialogButtonBox, QHBoxLayout, QMessageBox, QProgressBar, QToolButton, QTreeWidget,
                                 QTreeWidgetItem, QVBoxLayout, QWidget)

from .common import bind_progress
from .. import i18n as I18N
from .. import settings as S
from ..core import fingerprint as FP
from ..core import qa as Q
from ..core import xlsxw as X
from ..compat import ival
from ..core.log import note as _log_note
from ..core.safe import esc, tip
from ..compat import T_DBL, T_LL, T_STR  # kiểu trường hợp QGIS 3 / 4
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QDockWidget as _td_QDockWidget, QFileDialog as _td_QFileDialog, QLabel as _td_QLabel, QMenu as _td_QMenu, QMessageBox as _td_QMessageBox, QPushButton as _td_QPushButton, QToolButton as _td_QToolButton, QgsTask as _td_QgsTask
from ..i18n.qtx import tbar as _tdbar

TITLE = "Kiểm tra lớp — Forest and Parcel Toolkit"
IGN = "qa_ignore"
SEV_COLOR = {Q.LOI: "#c62828", Q.CB: "#ef6c00", Q.TT: "#1565c0"}
ROLE_ISSUE = Qt.ItemDataRole.UserRole + 1


def _data_action(text: str, parent):
    """Mục menu mang dữ liệu của người dùng (tên lớp): hiện đúng như viết, không dịch."""
    try:
        from qgis.PyQt.QtWidgets import QAction as _QA
    except ImportError:  # Qt 6 không có tên tương thích trong QtWidgets
        from qgis.PyQt.QtGui import QAction as _QA

    a = _QA(text, parent)
    I18N.keep(a)
    return a


def params() -> dict:
    return {"min_ha": S.opt("qa_min_ha"), "tiny_ha": S.opt("qa_tiny_ha"), "spike_deg": S.opt("qa_spike_deg"),
            "gap_ha": S.opt("qa_gap_ha"), "near_m": S.opt("qa_near_m"), "area_pct": S.opt("qa_area_pct"),
            "hlvs_m": S.opt("qa_hlvs_m"), "decimals": S.opt("qa_decimals")}


def ignore_set(key: str) -> set:
    return set(S.json_get(IGN, {}).get(key, []))


def add_ignore(key: str, items: list) -> None:
    d = S.json_get(IGN, {})
    cur = list(dict.fromkeys(d.get(key, []) + items))[-5000:]
    d[key] = cur
    S.json_put(IGN, d)


class QATask(_td_QgsTask):
    """Chạy kiểm tra ở luồng nền: đọc lớp qua QgsVectorLayerFeatureSource (an toàn luồng)."""

    def __init__(self, layer, fids=None, refs=None, streams=None, ignore=None, use_admin=True):
        super().__init__(f"Kiểm tra lớp {layer.name()}", QgsTask.Flag.CanCancel)
        self.src = QgsVectorLayerFeatureSource(layer)
        flds = layer.fields()
        self.names = flds.names()
        self.ftypes = {f.name(): Q._ftype(f) for f in flds}
        tmp = Q.collect(layer, fids=[])  # chỉ lấy thông tin lớp (không đối tượng)
        self.meta = tmp
        self.fids = fids
        self.refs = refs or []
        self.streams = streams
        self.ignore = ignore or set()
        self.tctx = QgsProject.instance().transformContext()
        self.cache_dir = S.admin_cache_dir() if use_admin else ""
        self.report = None
        self.error = ""
        self.frac = 0.0
        self.msg = ""

    def run(self):
        try:
            from qgis.core import QgsFeatureRequest

            req = QgsFeatureRequest()
            if self.fids is not None:
                req.setFilterFids(list(self.fids))
            feats = []
            for f in self.src.getFeatures(req):
                if self.isCanceled():
                    return False
                g = f.geometry() if f.hasGeometry() else None
                feats.append((f.id(), QgsGeometry(g) if g is not None else None, list(f.attributes())))
            m = self.meta
            data = Q.LayerData(m.name, m.fields, m.ftypes, m.crs, feats, m.source, m.geom_kind, m.label_expr, m.key)
            idx = None
            if self.cache_dir:
                try:
                    from ..core.admin_index import TINH, AdminIndex

                    ai = AdminIndex(self.cache_dir)
                    idx = ai if ai.layer(TINH) is not None else None
                except Exception as _td_e:  # noqa: BLE001
                    _log_note("ui.qa_dock:QATask.run", _td_e)
                    idx = None

            def prog(frac, msg):
                self.frac, self.msg = frac, msg
                self.setProgress(frac * 100)

            self.report = Q.Checker(data, params(), idx, self.refs, self.streams, S.json_get("qa_catalog", {}),
                                    self.ignore, prog, self.isCanceled, self.tctx).run()
            return True
        except InterruptedError:
            return False
        except Exception as e:  # noqa: BLE001
            import traceback

            self.error = f"{e}\n{traceback.format_exc()[-1500:]}"
            return False


class QADock(_td_QDockWidget):
    def __init__(self, iface, hub=None, parent=None):
        super().__init__(TITLE, parent or (iface.mainWindow() if iface is not None else None))
        self.setObjectName("TinDongQADock")
        from .dlg450 import later_dock_help  # (G3)

        later_dock_help(self, "kiem-tra-lop")
        self.iface = iface
        self.hub = hub
        self.task = None
        self.report = None
        self.layer_id = ""
        self.rb = None
        w = QWidget()
        v = QVBoxLayout(w)
        row = QHBoxLayout()
        self.layer_cb = QgsMapLayerComboBox()
        self.layer_cb.setFilters(QgsMapLayerProxyModel.Filter.VectorLayer if hasattr(QgsMapLayerProxyModel, "Filter")
                                 else QgsMapLayerProxyModel.Filter.VectorLayer)
        row.addWidget(self.layer_cb, 1)
        self.run_btn = _td_QPushButton("Kiểm tra")
        self.run_btn.setDefault(True)
        self.run_btn.clicked.connect(self.run)
        row.addWidget(self.run_btn)
        v.addLayout(row)
        row2 = QHBoxLayout()
        self.sel_only = _td_QCheckBox("Chỉ lô đang chọn")
        row2.addWidget(self.sel_only)
        self.opt_btn = _td_QToolButton()
        self.opt_btn.setText("Lớp đối chiếu ▾")
        self.opt_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.opt_menu = _td_QMenu(self.opt_btn)
        self.opt_menu.aboutToShow.connect(self._fill_opt)
        self.opt_btn.setMenu(self.opt_menu)
        row2.addWidget(self.opt_btn)
        row2.addStretch(1)
        v.addLayout(row2)
        self.refs: list = []      # id lớp đối chiếu (F03)
        self.stream_id = ""       # id lớp suối (F04)
        self.score = _td_QLabel("Chọn lớp rồi bấm Kiểm tra.")
        self.score.setWordWrap(True)
        v.addWidget(self.score)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        v.addWidget(self.bar)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Mã / lô", "Nội dung"])
        self.tree.setColumnWidth(0, 200)
        self.tree.itemSelectionChanged.connect(self._sel_changed)
        self.tree.itemDoubleClicked.connect(lambda *_a: self.zoom())
        v.addWidget(self.tree, 1)
        btns = QHBoxLayout()
        for text, slot in (("Phóng tới", self.zoom), ("Chọn lô", self.select), ("Bỏ qua", self.ignore),
                           ("Sửa an toàn…", self.fix), ("Lớp lỗi", self.issue_layer), ("Excel…", self.export_excel)):
            b = _td_QPushButton(text)
            b.clicked.connect(lambda _c=False, f=slot: f())
            btns.addWidget(b)
        v.addLayout(btns)
        self.setWidget(w)
        fn = self._lang_changed
        I18N.on_change(fn)
        self.destroyed.connect(lambda *_a, fn=fn: I18N.off_change(fn))

    def _lang_changed(self, _lang):
        """Đổi ngôn ngữ: dựng lại bảng kết quả bằng ngôn ngữ mới (giữ kết quả đã kiểm)."""
        try:
            if self.report is not None:
                self.show_report()
        except RuntimeError:
            pass

    # ---- tùy chọn đối chiếu
    def _fill_opt(self):
        m = self.opt_menu
        m.clear()
        m.addSection("Lớp đối chiếu chồng lấn (F03)")
        cur = self.current_layer()
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and lyr is not cur and ival(lyr.geometryType()) == 2:
                a = _data_action(lyr.name(), m)          # tên lớp: dữ liệu của người dùng, không dịch
                m.addAction(a)
                a.setCheckable(True)
                a.setChecked(lyr.id() in self.refs)
                a.toggled.connect(lambda on, lid=lyr.id(): self._toggle_ref(lid, on))
        m.addSection("Lớp suối (F04 hành lang ven suối)")
        a0 = m.addAction("(không dùng)")
        a0.setCheckable(True)
        a0.setChecked(not self.stream_id)
        a0.triggered.connect(lambda _c=False: setattr(self, "stream_id", ""))
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and ival(lyr.geometryType()) == 1:
                a = _data_action(lyr.name(), m)
                m.addAction(a)
                a.setCheckable(True)
                a.setChecked(lyr.id() == self.stream_id)
                a.triggered.connect(lambda _c=False, lid=lyr.id(): setattr(self, "stream_id", lid))

    def _toggle_ref(self, lid, on):
        if on and lid not in self.refs:
            self.refs.append(lid)
        elif not on and lid in self.refs:
            self.refs.remove(lid)

    # ---- chạy
    def current_layer(self):
        lyr = self.layer_cb.currentLayer()
        return lyr if isinstance(lyr, QgsVectorLayer) else None

    def set_layer(self, layer):
        if layer is not None:
            self.layer_cb.setLayer(layer)

    def _geoms_of(self, lid, target):
        lyr = QgsProject.instance().mapLayer(lid)
        if lyr is None:
            return None, []
        xf = QgsCoordinateTransform(lyr.crs(), target.crs(), QgsProject.instance())
        out = []
        for f in lyr.getFeatures():
            if f.hasGeometry():
                g = QgsGeometry(f.geometry())
                g.transform(xf)
                out.append(g if g.isGeosValid() else g.makeValid())
        return lyr.name(), out

    def run(self, wait: bool = False):
        lyr = self.current_layer()
        if lyr is None:
            self.score.setText("Chưa chọn lớp vector.")
            return None
        if self.task is not None:
            return None
        fids = list(lyr.selectedFeatureIds()) if self.sel_only.isChecked() else None
        refs = [self._geoms_of(lid, lyr) for lid in self.refs]
        refs = [(n, g) for n, g in refs if n]
        streams = self._geoms_of(self.stream_id, lyr)[1] if self.stream_id else None
        self.layer_id = lyr.id()
        # the old report may be of another layer: dropped now, so “Sửa an toàn” has nothing wrong to apply if this run fails
        self.report = None
        self.tree.clear()
        key = Q.collect(lyr, fids=[]).key
        self.task = QATask(lyr, fids, refs, streams, ignore_set(key))
        bind_progress(self.task, self.bar)
        self.task.taskCompleted.connect(self._done)
        self.task.taskTerminated.connect(self._failed)
        self.bar.setVisible(True)
        self.bar.setValue(0)
        self.run_btn.setEnabled(False)
        self.score.setText(f"Đang kiểm tra {lyr.featureCount():,} lô…".replace(",", "."))
        if wait:  # kiểm thử: chạy ngay trong luồng này
            ok = self.task.run()
            (self._done if ok else self._failed)()
            return self.report
        QgsApplication.taskManager().addTask(self.task)
        return None

    def _failed(self):
        t = self.task
        self.task = None
        self.bar.setVisible(False)
        self.run_btn.setEnabled(True)
        self.score.setText(tip("Kiểm tra không xong: " + ((t.error.splitlines()[0] if t and t.error else "") or
                                                           "đã dừng")))

    def _done(self):
        t = self.task
        self.task = None
        self.bar.setVisible(False)
        self.run_btn.setEnabled(True)
        if t is None or t.report is None:
            return self._failed()
        self.report = t.report
        self.show_report()

    def show_report(self):
        r = self.report
        c = r.counts()
        T = I18N.tr
        col = "#2e7d32" if r.score >= 90 else ("#f9a825" if r.score >= 70 else "#c62828")

        def kv(label: str, value: str) -> str:
            return T(label) + ": " + value

        parts = [f"<span style='font-size:20pt;color:{col}'><b>{I18N.num(r.score, 1)}</b></span> / 100 · "
                 + kv("Số lô", I18N.num(r.n)) + " · " + kv("Loại", T(FP.TYPES.get(r.ltype, r.ltype))),
                 f"<span style='color:{SEV_COLOR[Q.LOI]}'>{kv('Lỗi', I18N.num(c[Q.LOI]))}</span> · "
                 f"<span style='color:{SEV_COLOR[Q.CB]}'>{kv('Cảnh báo', I18N.num(c[Q.CB]))}</span> · "
                 f"<span style='color:{SEV_COLOR[Q.TT]}'>{kv('Thông tin', I18N.num(c[Q.TT]))}</span> · "
                 + kv("Thời gian", I18N.num(r.seconds, 1) + " s")
                 + (" · " + kv("Đã bỏ qua", I18N.num(r.ignored)) if r.ignored else "")]
        if r.skipped:
            parts.append("<span style='color:#777'>" + kv("Chưa kiểm", "; ".join(f"{a}: {esc(T(b))}" for a, b in r.skipped))
                         + "</span>")
        self.score.setText("<br>".join(parts))
        self.tree.clear()
        by = r.by_code()
        bold = QFont()
        bold.setBold(True)
        for g, gname in Q.GROUPS.items():
            codes = [k for k in Q.CATALOG if k.startswith(g)]
            n = sum(len(by.get(k, [])) for k in codes)
            gi = QTreeWidgetItem([f"{g}  {T(gname)}", kv("Số mục", I18N.num(n)) if n else T("Đạt")])
            gi.setFont(0, bold)
            self.tree.addTopLevelItem(gi)
            for k in codes:
                its = by.get(k, [])
                if not its:
                    continue
                title, thr, _sev, fx = Q.CATALOG[k]
                worst = Q.LOI if any(i.severity == Q.LOI for i in its) else (
                    Q.CB if any(i.severity == Q.CB for i in its) else Q.TT)
                ci = QTreeWidgetItem([f"{k}  ({I18N.num(len(its))})", T(title) + (" — " + kv("Cách sửa", T(fx)) if fx else "")])
                ci.setForeground(0, QBrush(QColor(SEV_COLOR[worst])))
                ci.setToolTip(1, kv("Ngưỡng", T(thr)))
                gi.addChild(ci)
                for i in its[:2000]:
                    msg = T(i.msg)
                    li = QTreeWidgetItem([f"fid {i.fid}" if i.fid is not None else T("cả lớp"), msg])
                    li.setForeground(0, QBrush(QColor(SEV_COLOR[i.severity])))
                    li.setToolTip(1, tip(msg))          # holds attribute values and field names
                    li.setData(0, ROLE_ISSUE, i)
                    ci.addChild(li)
            gi.setExpanded(n > 0)

    # ---- thao tác
    def _layer(self):
        return QgsProject.instance().mapLayer(self.layer_id)

    def selected_issues(self) -> list:
        out = []
        for it in self.tree.selectedItems():
            i = it.data(0, ROLE_ISSUE)
            if i is not None:
                out.append(i)
            else:
                for k in range(it.childCount()):
                    c = it.child(k)
                    if c.data(0, ROLE_ISSUE) is not None:
                        out.append(c.data(0, ROLE_ISSUE))
        return out

    def _issue_geom(self, i):
        lyr = self._layer()
        if i.wkt:
            return QgsGeometry.fromWkt(i.wkt)
        if lyr is not None and i.fid is not None:
            f = lyr.getFeature(i.fid)
            if f.isValid() and f.hasGeometry():
                return QgsGeometry(f.geometry())
        return None

    def _sel_changed(self):
        its = self.selected_issues()[:1]
        if not its:
            return
        g = self._issue_geom(its[0])
        lyr = self._layer()
        if g is None or lyr is None or self.iface is None:
            return
        try:
            self.iface.mapCanvas().flashGeometries([g], lyr.crs())
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.qa_dock:QADock._sel_changed", _td_e)

    def zoom(self):
        its = self.selected_issues()
        lyr = self._layer()
        if not its or lyr is None or self.iface is None:
            return
        gs = [g for g in (self._issue_geom(i) for i in its[:200]) if g is not None and not g.isEmpty()]
        if not gs:
            return
        bb = gs[0].boundingBox()
        for g in gs[1:]:
            bb.combineExtentWith(g.boundingBox())
        canvas = self.iface.mapCanvas()
        xf = QgsCoordinateTransform(lyr.crs(), canvas.mapSettings().destinationCrs(), QgsProject.instance())
        try:
            bb = xf.transformBoundingBox(bb)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.qa_dock:QADock.zoom", _td_e)
            return
        if bb.width() == 0 or bb.height() == 0:
            bb.grow(20)
        bb.scale(1.6)
        canvas.setExtent(bb)
        canvas.refresh()
        try:
            canvas.flashGeometries(gs, lyr.crs())
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.qa_dock:QADock.zoom", _td_e)

    def select(self):
        lyr = self._layer()
        fids = sorted({f for i in self.selected_issues() for f in (i.fid, i.fid2) if f is not None})
        if lyr is not None and fids:
            lyr.selectByIds(fids)

    def ignore(self):
        its = self.selected_issues()
        lyr = self._layer()
        if not its or lyr is None:
            return
        key = Q.collect(lyr, fids=[]).key
        add_ignore(key, [f"{i.code}|{i.gkey}" for i in its])
        drop = set(map(id, its))
        self.report.issues = [i for i in self.report.issues if id(i) not in drop]
        self.report.ignored += len(its)
        self.report.score = Q.score(self.report)
        self.show_report()

    def fix(self, auto: dict | None = None):
        """Sửa an toàn. auto (kiểm thử): {'kinds': set, 'snapshot': bool} — không hỏi."""
        lyr = self._layer()
        if lyr is None or self.report is None:
            return None
        from collections import Counter

        cnt = Counter(i.fix for i in self.report.issues if i.fix)
        labels = [("delete_empty", "Xóa hàng trống (không có hình, mọi ô trống)", True),
                  ("delete_nogeom", "Xóa hàng không có hình nhưng còn dữ liệu (xem kỹ danh sách C01 trước)", False),
                  ("makevalid", "Sửa hình không hợp lệ (bỏ nếu diện tích đổi ≥ 0,01%)", True),
                  ("dedup", "Bỏ đỉnh trùng (< 1 mm)", True), ("despike", "Bỏ gai nhọn (< 1°)", True),
                  ("trim", "Cắt khoảng trắng thừa trong ô chữ", True),
                  ("area", "Ghi lại diện tích tính được vào trường diện tích (lô lệch > 5%)", False),
                  ("delete_dup", "Xóa lô trùng hình (giữ lô có fid nhỏ)", False),
                  ("hide_field", "Ẩn các trường trống hoàn toàn trong bảng thuộc tính", False)]
        if auto is None:
            d = _td_QDialog(self)
            d.setWindowTitle("Sửa an toàn — " + TITLE)
            vv = QVBoxLayout(d)
            vv.addWidget(_td_QLabel("Chọn việc cần sửa. Tất cả gộp trong MỘT lệnh hoàn tác (Ctrl+Z). Không tự sửa chồng lấn, "
                                "khe hở, khóa trùng, dữ liệu cá nhân."))
            boxes = {}
            for k, text, on in labels:
                n = cnt.get(k, 0) if k != "trim" else sum(1 for i in self.report.issues if i.code == "E08" and i.fix)
                cb = _td_QCheckBox(f"{text} — {n} mục")
                cb.setChecked(on and n > 0)
                cb.setEnabled(n > 0)
                boxes[k] = cb
                vv.addWidget(cb)
            snap = _td_QCheckBox()
            snap.setChecked(False)
            snap.setVisible(False)
            bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            bb.button(QDialogButtonBox.StandardButton.Ok).setText("Sửa")
            bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
            bb.accepted.connect(d.accept)
            bb.rejected.connect(d.reject)
            vv.addWidget(bb)
            if not d.exec():
                return None
            kinds = {k for k, cb in boxes.items() if cb.isChecked()}
            do_snap = snap.isChecked()
        else:
            kinds, do_snap = set(auto.get("kinds", ())), bool(auto.get("snapshot", True))
        if not kinds:
            return None
        if do_snap and self.hub is not None:
            try:
                self.hub.snapshot(lyr, "Trước khi sửa lỗi (Forest and Parcel Toolkit)", kind="truoc_sua", quiet=True)
            except Exception as e:  # noqa: BLE001
                if auto is None and _td_QMessageBox.question(
                        self, TITLE, tip(f"Không chụp lưu được ({e}). Vẫn sửa?")) != QMessageBox.StandardButton.Yes:
                    return None
        res = {"fixed": {}}
        geo_kinds = kinds - {"hide_field"}
        if geo_kinds:
            res = Q.apply_fixes(lyr, self.report.issues, geo_kinds)
        if "hide_field" in kinds:
            import re

            names = [m.group(1) for m in (re.match(r"^Trường (.+) trống hoàn toàn$", i.msg)
                                          for i in self.report.issues if i.code == "E01") if m]
            res.setdefault("fixed", {})["hide_field"] = Q.hide_fields(lyr, names)
        gone = set(res.get("deleted") or ())
        if gone:     # hàng đã xóa không còn trong lớp → bỏ khỏi danh sách để không phóng / chọn nhầm
            self.report.issues = [i for i in self.report.issues if i.fid not in gone and i.fid2 not in gone]
            self.report.n = max(0, self.report.n - len(gone))
            self.report.score = Q.score(self.report)
            try:
                self.show_report()
            except Exception as _td_e:  # noqa: BLE001
                _log_note("ui.qa_dock:fix", _td_e)
        names = {"delete_empty": "xóa hàng trống", "delete_nogeom": "xóa hàng không hình", "makevalid": "sửa hình",
                 "dedup": "bỏ đỉnh trùng", "despike": "bỏ gai", "trim": "cắt khoảng trắng", "area": "ghi diện tích",
                 "delete_dup": "xóa lô trùng", "hide_field": "ẩn trường trống"}
        msg = ", ".join(f"{names.get(k, k)}: {v}" for k, v in dict(res.get("fixed", {})).items() if v) \
            or "không có gì để sửa"
        if res.get("skipped"):
            msg += f"; giữ lại {len(res['skipped'])} mục đã đổi sau lần kiểm tra"
        if self.iface is not None:
            _tdbar(self.iface.messageBar()).pushInfo("Forest and Parcel Toolkit", f"Đã sửa ({msg}). Lớp đang ở chế độ sửa: Lưu để ghi, Ctrl+Z để "
                                                         "bỏ cả đợt." if lyr.isEditable() else f"Đã sửa ({msg}).")
            for n in res.get("area_unknown") or ():
                _tdbar(self.iface.messageBar()).pushWarning(
                    "Forest and Parcel Toolkit", f"Chưa ghi diện tích: không rõ trường {esc(n)} ghi bằng ha hay m².")
        return res

    def issue_layer(self):
        lyr = self._layer()
        r = self.report
        if lyr is None or r is None:
            return None
        ml = QgsVectorLayer(f"Point?crs={lyr.crs().authid() or 'EPSG:4326'}", f"Lỗi kiểm tra · {lyr.name()}", "memory")
        if not lyr.crs().authid():
            ml.setCrs(lyr.crs())
        pr = ml.dataProvider()
        pr.addAttributes([QgsField("ma", T_STR), QgsField("nhom", T_STR),
                          QgsField("muc", T_STR), QgsField("noi_dung", T_STR),
                          QgsField("fid_lo", T_LL), QgsField("fid_lo_2", T_LL),
                          QgsField("gia_tri", T_DBL)])
        ml.updateFields()
        feats = []
        for i in r.issues:
            g = self._issue_geom(i)
            if g is None or g.isEmpty():
                continue
            p = g.pointOnSurface() if ival(g.type()) == 2 else (g.interpolate(g.length() / 2) if ival(g.type()) == 1 else g)
            f = QgsFeature(ml.fields())
            f.setGeometry(p)
            f.setAttributes([i.code, Q.GROUPS[i.group], Q.SEV_NAME[i.severity], i.msg, i.fid, i.fid2, i.value])
            feats.append(f)
        pr.addFeatures(feats)
        cats = []
        for sev, col in SEV_COLOR.items():
            s = QgsMarkerSymbol.createSimple({"name": "circle", "color": col, "size": "3", "outline_color": "#ffffff",
                                              "outline_width": "0.4"})
            cats.append(QgsRendererCategory(Q.SEV_NAME[sev], s, Q.SEV_NAME[sev]))
        ml.setRenderer(QgsCategorizedSymbolRenderer("muc", cats))
        QgsProject.instance().addMapLayer(ml)
        return ml

    def export_excel(self, path: str | None = None):
        r = self.report
        if r is None:
            return None
        if not path:
            path, _f = _td_QFileDialog.getSaveFileName(self, "Xuất kết quả kiểm tra", f"KiemTra_{r.layer}.xlsx",
                                                   "Excel (*.xlsx)")
            if not path:
                return None
        write_excel(path, r)
        if self.iface is not None:
            _tdbar(self.iface.messageBar()).pushSuccess("Forest and Parcel Toolkit", f"Đã xuất kết quả kiểm tra: {esc(path)}")
        return path


def write_excel(path: str, r) -> dict:
    """Excel 4 trang: Tổng quan, Danh sách lỗi, Theo phép kiểm tra, Trường dữ liệu (không có giá trị cá nhân)."""
    c = r.counts()
    by = r.by_code()
    ov = [["Lớp", r.layer], ["Hệ tọa độ", r.crs], ["Số lô", str(r.n)], ["Loại lớp (tự nhận)", r.ltype],
          ["Điểm sức khỏe", Q.vn(r.score, 1)], ["Lỗi", str(c[Q.LOI])], ["Cảnh báo", str(c[Q.CB])],
          ["Thông tin", str(c[Q.TT])], ["Đã bỏ qua (bạn chọn)", str(r.ignored)],
          ["Cách tính điểm", "Lô không lỗi, không cảnh báo = 1; chỉ cảnh báo = 0,7; có lỗi = 0; trung bình × 100, trừ "
                             "10 cho mỗi lỗi cấp lớp"]]
    for g, gname in Q.GROUPS.items():
        n = sum(len(v) for k, v in by.items() if k.startswith(g))
        ov.append([f"Nhóm {g} — {gname}", str(n)])
    for a, b in r.skipped:
        ov.append([f"Chưa kiểm {a}", b])
    for k, v in r.params.items():
        ov.append([f"Ngưỡng {k}", str(v)])
    s1 = X.Sheet("Tổng quan", [X.Col("Mục", width=40), X.Col("Giá trị", width=70)], ov, filter=False)
    s2 = X.Sheet("Danh sách lỗi", [X.Col("Mã"), X.Col("Nhóm"), X.Col("Phép kiểm tra", width=36), X.Col("Mức"),
                                   X.Col("fid", "i"), X.Col("fid 2", "i"), X.Col("Giá trị đo", "f", 3),
                                   X.Col("Nội dung", width=70), X.Col("Cách sửa")],
                 [[i.code, Q.GROUPS[i.group], Q.CATALOG[i.code][0], Q.SEV_NAME[i.severity], i.fid, i.fid2, i.value,
                   i.msg, Q.CATALOG[i.code][3]] for i in r.issues])
    s3 = X.Sheet("Theo phép kiểm tra", [X.Col("Mã"), X.Col("Nhóm"), X.Col("Phép kiểm tra", width=40),
                                        X.Col("Ngưỡng", width=40), X.Col("Mức mặc định"), X.Col("Số mục", "i"),
                                        X.Col("Kết quả"), X.Col("Cách sửa")],
                 [[k, Q.GROUPS[k[0]], t, thr, Q.SEV_NAME[sev], len(by.get(k, [])),
                   "Đạt" if not by.get(k) else "Có mục", fx] for k, (t, thr, sev, fx) in Q.CATALOG.items()])
    s4 = X.Sheet("Trường dữ liệu", [X.Col("Trường"), X.Col("Kiểu"), X.Col("Số ô trống", "i"),
                                    X.Col("Số giá trị khác nhau", "i"), X.Col("Bảng mã chữ"), X.Col("Dữ liệu cá nhân")],
                 [list(p) for p in r.profile])
    return X.write(path, [s1, s2, s3, s4], title="Kiểm tra lớp", creator="Forest and Parcel Toolkit", app="QGIS")
