"""Leftovers between the fix groups: names, values, paths and error texts shown as they are written (message bar, message
boxes, tooltips, labels), copied tables that hold no formula, the hint when editing starts, the TCVN3 display after a
conversion is undone, photo layers without all the fields."""
import types

import _head as H
from qgis.core import (NULL, QgsCoordinateReferenceSystem, QgsFeature, QgsFeatureRequest, QgsGeometry,
                       QgsPalLayerSettings, QgsProject, QgsVectorLayerSimpleLabeling)
from qgis.gui import QgsAttributeEditorContext, QgsDualView
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QTextDocument
from qgis.PyQt.QtWidgets import (QAction, QApplication, QDialog, QLabel, QMessageBox, QPushButton, QTextEdit, QToolBar,
                                 QVBoxLayout, QWidget)
from tindong import i18n as I18N
from tindong import settings as S
from tindong.core import vnenc as VN

I18N.set_lang("vi")
V = "<img src=file:///nope/x.png>"      # a local file that does not exist: no network is touched here
ODD = "Zq A & B <b>'1'</b> \"x\" &lt;"  # an exact copy must reach the eye: escaped once, not twice, not never
PRJ = QgsProject.instance()
KEEP = []


# ------------------------------------------------------------------------------------------------ what the eye sees
def is_html(text):
    """Does Qt take the text for HTML (label, tooltip, message box)? See test_html.py."""
    lab = QLabel(text)
    lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lab.setSelection(0, len(text))
    return bool(text) and lab.selectedText() == ""


def drawn(text):
    d = QTextDocument()
    d.setHtml(text)
    return d.toPlainText()


def seen(text):
    return drawn(text) if is_html(text) else text


def lab_seen(lab):
    f = lab.textFormat()
    t = QLabel.text(lab)
    return t if f == Qt.TextFormat.PlainText else drawn(t) if f == Qt.TextFormat.RichText else seen(t)


def shows(name, got, want=V):
    H.check(name, want in str(got) and "&lt;img" not in str(got) and "&lt;qt" not in str(got) and "<qt>" not in str(got), got)


def bar_seen(bar, clear=True):
    w = bar.currentItem()
    t = "\n".join(t.toPlainText() for t in w.findChildren(QTextEdit)) if w is not None else ""
    if clear:
        bar.clearWidgets()
        H.pump(0.02)
    return t


def box_seen(fn):
    """Runs fn, reads the message box it opens the way Qt draws it, closes the box (No, or just closed)."""
    got, stop = [], []

    def look():
        b = QApplication.activeModalWidget()
        if isinstance(b, QMessageBox):
            got.append(b.text() if b.textFormat() == Qt.TextFormat.PlainText else seen(b.text()))
            x = b.button(QMessageBox.StandardButton.No) or b.button(QMessageBox.StandardButton.Ok)
            x.click() if x is not None else b.done(0)
        elif not stop:
            QTimer.singleShot(20, look)
    QTimer.singleShot(20, look)
    fn()
    stop.append(1)
    return "\n".join(got)


def fresh():
    PRJ.removeAllMapLayers()
    H.pump(0.02)
    ifc = H.Iface()
    KEEP.append(ifc)
    return ifc


def lots(name="Lo_thu", lo="17", fields=("LO:string(120)", "KHOANH:string(20)", "DT:double"), **kw):
    lyr = H.layer(list(fields), [[lo, "3", 1.35], ["18", "3", 1.35]], name=name, **kw)
    KEEP.append(lyr)
    return lyr


class Swap:
    """with Swap(module, name=stand-in): the module gets its own names back at the end."""

    def __init__(self, where, **new):
        self.where, self.new = where, new

    def __enter__(self):
        self.old = {k: getattr(self.where, k) for k in self.new}
        for k, v in self.new.items():
            setattr(self.where, k, v)

    def __exit__(self, *_a):
        for k, v in self.old.items():
            setattr(self.where, k, v)


def fails(text):
    def fn(*_a, **_k):
        raise ValueError(text)
    return fn


def gives(value):
    return lambda *_a, **_k: value


def t_helper():
    H.check("helper: Qt draws a tag in the first line", is_html(V) and is_html(f"Tệp: {V}\nx") and not is_html("a < 3 & b"))
    H.check("helper: a tag after a line break is drawn as text", not is_html(f"Không đọc được tệp:\n{V}"))
    ifc = fresh()
    ifc.mb.pushMessage("T", "a <b>b</b> &lt;")
    H.check("helper: the message bar draws HTML", bar_seen(ifc.mb) == "T: a b <")


# ------------------------------------------------------------------------------------------------ messages of commands
def t_guard():
    from tindong.ui import guard as G

    for label, err in (("Kiểm tra lớp", V), ("Kiểm tra lớp", ODD), (V, "x"), ("Tô theo " + ODD, "a\nb")):
        ifc = fresh()
        G.report(ifc, label, ValueError(err))
        w = ifc.mb.currentItem()
        want = f"Toolkit: “{label}” gặp lỗi: {err}".replace("\n", " ")
        got = bar_seen(ifc.mb, clear=False)
        H.check(f"guard: message {label[:12]!r}, error {err[:12]!r}", got.endswith(want), got)
        b = next(x for x in w.findChildren(QPushButton) if "Chi tiết" in x.text())
        got = box_seen(b.click)
        H.check(f"guard: details of {label[:12]!r}", got.startswith(f"“{label}” gặp lỗi. Đã ghi đầy đủ"), got)
        H.check("guard: the kept text is the plain one", G.last_error["label"] == label and err in G.last_error["text"])


def t_hub():
    from tindong.ui import crs_auto as CA
    from tindong.ui import hub as HU
    from tindong.ui import labels_dialog as LD
    from tindong.ui import stats_export as SE
    from tindong.ui import thematic as TM

    ifc = fresh()
    lyr = lots(ODD, "17", (f"{V}:string(120)", "KHOANH:string(20)", "DT:double"))
    ifc.lyr = lyr
    h = HU.Hub(ifc, None, "1")
    KEEP.append(h)
    h.autostyle([lyr])
    shows("hub: outline", bar_seen(ifc.mb), f"Đã tô: {ODD} — ")
    st = {"field": V, "title": f"Loài cây ({V})", "n": 3}
    with Swap(TM, apply_auto=gives(st), apply_field=gives((st, None)), is_thematic=gives(False)):
        h.thematic_auto([lyr])
        shows("hub: by field, chosen by the plugin", bar_seen(ifc.mb), f"Đã tô “{ODD}” theo Loài cây ({V}), 3 nhóm")
        h.thematic_field(lyr, V)
        shows("hub: by field", bar_seen(ifc.mb), f"Đã tô “{ODD}” theo Loài cây ({V}), 3 nhóm.")
        h.thematic_style(lyr, "line")
        shows("hub: style of the groups", bar_seen(ifc.mb), f"Đã tô “{ODD}” theo Loài cây ({V}), 3 nhóm.")
    with Swap(TM, apply_auto=gives(None), apply_field=gives((None, None)), is_thematic=gives(False)):
        h.thematic_auto([lyr])
        shows("hub: no field worth it", bar_seen(ifc.mb), f"“{ODD}”: không thấy trường đáng tô theo nhóm → tô viền")
        h.thematic_field(lyr, V)
        shows("hub: field without values", bar_seen(ifc.mb), f"Trường “{V}” không có giá trị để tô.")
        h.thematic_style(lyr, "line")
        shows("hub: style, no field worth it", bar_seen(ifc.mb), f"“{ODD}”: không thấy trường đáng tô theo nhóm — chọn")
    with Swap(LD, quick=fails(V), tpl_apply=fails(V)):
        h.labels_quick(lyr)
        shows("hub: labels failed", bar_seen(ifc.mb), f"Chưa gắn được nhãn: {V}")
        h.labels_template(lyr, "x")
        shows("hub: label template failed", bar_seen(ifc.mb), f"Chưa gắn được nhãn theo mẫu: {V}")
    h.labels_save_tpl(lyr)
    shows("hub: no labels to keep", bar_seen(ifc.mb), f"Lớp “{ODD}” chưa có nhãn do plugin gắn.")
    lyr.setLabeling(QgsVectorLayerSimpleLabeling(QgsPalLayerSettings()))
    lyr.setLabelsEnabled(True)
    with Swap(LD, layer_cfg=gives({"full": "x"}), tpl_save_cfg=gives({"name": ODD})):
        h.labels_save_tpl(lyr, "x")
    shows("hub: labels kept as a template", bar_seen(ifc.mb), f"Đã lưu mẫu nhãn “{ODD}”.")
    with Swap(SE, export_stats=fails(V)):
        got = box_seen(lambda: h.export_stats(lyr))
    shows("hub: statistics failed", got, f"Không lập được thống kê: {V}")
    with Swap(SE, export_stats=gives(f"C:/{ODD}.xlsx")):
        h.export_stats(lyr)
    shows("hub: statistics written", bar_seen(ifc.mb), f"Đã xuất thống kê chi tiết: C:/{ODD}.xlsx")
    with Swap(CA, restore=gives(1)):
        h.crs_restore_layer(lyr)
    shows("hub: CRS of the file", bar_seen(ifc.mb), f"“{ODD}”: đã trả hệ tọa độ gốc")


class QgsAttributeTableDialog(QDialog):   # QGIS's attribute table is not in PyQGIS: same structure (as in the smoke test)
    pass


def open_table(ifc, layer):
    dlg = QgsAttributeTableDialog()
    lay = QVBoxLayout(dlg)
    tb = QToolBar(dlg)
    tb.setObjectName("mToolbar")
    lay.addWidget(tb)
    dv = QgsDualView(dlg)
    dv.setObjectName("mMainView")
    lay.addWidget(dv)
    dv.init(layer, ifc.c, QgsFeatureRequest(), QgsAttributeEditorContext())
    dlg.resize(900, 360)
    dlg.show()
    H.pump(0.8)
    KEEP.append((dlg, tb, dv))
    return dlg


def t_filter():
    from tindong.core import colfilter as C
    from tindong.ui import col_filter as CF

    ifc = fresh()
    fld = "Tên " + V
    lyr = lots("Lo_thu", "17", (f"{fld}:string(120)", "KHOANH:string(20)", "DT:double"))
    ifc.lyr = lyr
    dlg = open_table(ifc, lyr)
    mg = CF.ColumnFilterManager(ifc)
    mg.start()
    KEEP.append(mg)
    tf = mg.attach(dlg) or mg.tables[0]
    col = next(c for c, fi in tf.cols.items() if lyr.fields().at(fi).name() == fld)
    H.check("column filter: the arrow button exists", col in tf.hb.btns, list(tf.hb.btns))
    f = C.ColFilter.__new__(C.ColFilter)        # only the summary matters for the tooltips
    f.__dict__.update(field=fld, summary=f"chứa “{V}”")
    tf.hb.refresh_icons()
    shows("column filter: arrow tooltip", seen(tf.hb.btns[col].toolTip()), f"Lọc / sắp xếp cột «{fld}» (kiểu Excel)")
    tf.filters[fld] = f
    tf.hb.refresh_icons()
    tf._update_toolbar()
    shows("column filter: arrow tooltip, active", seen(tf.hb.btns[col].toolTip()), f"\nĐang lọc: chứa “{V}”")
    shows("column filter: toolbar tooltip", seen(tf.tbtn.toolTip()), f"\n• {fld}: chứa “{V}”")
    del tf.filters[fld]
    tf.warn(f"Không áp dụng được bộ lọc cột «{V}»: {ODD}")
    shows("column filter: message", bar_seen(ifc.mb), f"Không áp dụng được bộ lọc cột «{V}»: {ODD}")
    H.check("column filter: the kept text is the plain one", tf.last_message.endswith(ODD), tf.last_message)


def t_cogo():
    from tindong.ui import cogo_dialog as CO

    ifc = fresh()
    ifc.c.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:5899"))
    lyr = lots(ODD)
    ifc.lyr = lyr
    d = CO.CogoDialog(ifc, lyr)
    KEEP.append(d)
    d.set_legs_text(f"90\t10\n{V}\t10")
    shows("parcel from angles: paste", lab_seen(d.lb_res), f"không đọc được góc “{V}”")
    d.ed_x.setText("2330000")
    d.ed_y.setText("431000")
    d.set_legs([(V, "10"), ("90", "10")])
    d.compute()
    shows("parcel from angles: calculate", lab_seen(d.lb_res), V)
    d.set_legs([(0.0, 50.0), (135.0, 70.71), (0.0, 50.0), (225.0, 70.71)])       # a bow tie
    d.compute()
    t = lab_seen(d.lb_res)
    H.check("parcel from angles: the plugin's own bold text still works", "Hình tự cắt — kiểm lại" in t and "<b" not in t, t)
    d.set_legs([(0.0, 50.0), (90.0, 50.0), (180.0, 50.0), (270.0, 50.0)])
    d.compute()
    H.check("parcel from angles: added", d.add_feature(), lab_seen(d.lb_res))
    want = f"Đã thêm một đối tượng vào “{ODD}” (Ctrl+Z để bỏ; chưa lưu)."
    shows("parcel from angles: added, label", lab_seen(d.lb_res), want)
    shows("parcel from angles: added, message", bar_seen(ifc.mb), want)
    lyr.selectByIds([next(lyr.getFeatures()).id()])
    H.check("vertices: read", d.take_feature(), lab_seen(d.lb_lot))
    shows("vertices: lot", lab_seen(d.lb_lot), f"“{ODD}” · fid ")
    d.vt.item(0, 3).setText(V)
    d.apply_vertices()
    shows("vertices: not a number", lab_seen(d.lb_v), f"Chưa áp dụng: dòng 1: không đọc được số “{V}”")
    d._fill_vertices()
    d.vt.item(0, 3).setText("2330500")
    d.vt.item(0, 4).setText("431075")
    d.vt.item(2, 3).setText("2329500")
    d.vt.item(2, 4).setText("431075")
    d.apply_vertices()
    t = lab_seen(d.lb_v)
    H.check("vertices: the plugin's own bold text still works", "<b" not in t and t, t)
    lyr.rollBack()


def t_autostyle():
    from tindong.ui import autostyle as AS
    from tindong.ui import thematic as TM

    ifc = fresh()
    lyr = lots(ODD)
    a = AS.AutoStyler(ifc)
    KEEP.append(a)
    old = S.opt("as_mode")
    S.set_opt("as_mode", "smart")
    with Swap(TM, apply_auto=gives({"field": V, "title": f"Loài cây ({V})", "n": 3})):
        a._style_later([lyr.id()])
    S.set_opt("as_mode", old)
    shows("new layer: colours", bar_seen(ifc.mb), f"Đã tô màu “{ODD}” theo Loài cây ({V}), 3 nhóm. Kiểu cũ:")


def t_thematic():
    from tindong.core import thematic as TH
    from tindong.ui import thematic_dialog as TD

    ifc = fresh()
    TD.open_dialog(ifc, H.layer([], [[]], name=ODD), KEEP)
    shows("colours by field: layer without fields", bar_seen(ifc.mb), f"Lớp “{ODD}” không có trường nào để tô theo.")
    rows = [["=1+1", "3", 1.35], ["-", "3", 1.0], ["Keo\tlai\nx", "3", 1.0], ["-5", "3", 1.0], ["Keo", "3", 1.0]]
    lyr = H.layer([f"{V}:string(120)", "KHOANH:string(20)", "DT:double"], rows, name="@lop\tx")
    d = TD.ThematicDialog(ifc, lyr, field_name=V)
    KEEP.append((d, lyr))
    d.apply_now()
    shows("colours by field: note", lab_seen(d.note))
    t = d.copy()
    H.check("colours by field: the copied table is on the clipboard", QApplication.clipboard().text() == t)
    cells = [r.split("\t") for r in t.split("\n")]
    H.check("colours by field: a value that looks like a formula is copied as text", any(r[0] == "'=1+1" for r in cells) and
            any(r[0] == "'-" for r in cells), t)
    H.check("colours by field: a number stays a number", any(r[0] == "-5" for r in cells), t)
    H.check("colours by field: a tab or line break does not make a new cell", {len(r) for r in cells[1:]} == {4} and
            any(r[0] == "Keo lai x" for r in cells) and len(cells[0]) == 1, cells)
    plain = TH.table_tsv(d.plan, "Lo_thu").split("\n")
    H.check("colours by field: ordinary heading and rows as before", plain[0].endswith(" — lớp “Lo_thu”") and
            plain[1].split("\t")[0] == "Nhóm" and any(r.startswith("Keo\t1\t1,3500\t") for r in plain), plain)


def t_qa():
    from tindong.ui import qa_dock as QD

    ifc = fresh()
    lyr = lots("Lo_thu")
    d = QD.QADock(ifc, None)
    KEEP.append(d)
    d.layer_id = lyr.id()
    d.report = types.SimpleNamespace(issues=[], n=0, score=0, layer="Lo_thu")
    with Swap(QD.Q, apply_fixes=gives({"fixed": {"area": 1}, "area_unknown": ["R&amp;D"]})):
        d.fix(auto={"kinds": ["area"], "snapshot": False})
    shows("check: unit of the area not known", bar_seen(ifc.mb, clear=False),
          "Chưa ghi diện tích: không rõ trường R&amp;D ghi bằng ha hay m².")
    ifc.mb.clearWidgets()
    with Swap(QD, write_excel=gives({})):
        d.export_excel(f"C:/{ODD}.xlsx")
    shows("check: results written", bar_seen(ifc.mb), f"Đã xuất kết quả kiểm tra: C:/{ODD}.xlsx")


def t_form():
    from tindong.ui import form_assist as FA

    ifc = fresh()
    helper = types.SimpleNamespace(status=None, mgr=types.SimpleNamespace(iface=ifc))
    for name in (ODD, "R&amp;D"):
        FA.FormHelper.say(helper, f"Đã điền {name}")
        shows(f"form: message without a status line, {name[:4]!r}", bar_seen(ifc.mb), f"Đã điền {name}")


def t_admin():
    from tindong.ui import admin_service as AD

    ifc = fresh()
    AD.AdminService._bar(types.SimpleNamespace(iface=ifc), f"Chưa chuẩn bị được ranh xã / tỉnh: {ODD}", True)
    shows("commune boundaries: message", bar_seen(ifc.mb), f"Chưa chuẩn bị được ranh xã / tỉnh: {ODD}")


def t_boxes():
    from tindong.ui import table_import as TI
    from tindong.ui import table_pivot as TP

    ifc = fresh()
    lyr = lots("Lo_thu")
    p = TP.PivotDialog(ifc, lyr)
    KEEP.append(p)
    p.k[0].setCurrentIndex(1)
    p.expr.setText(f"\"LO\" = {V} (")
    got = box_seen(p.run)
    H.check("summary table: wrong filter", got.startswith("Biểu thức lọc sai: ") and "&lt;" not in got and got, got)
    from qgis.core import QgsExpression

    class Bad(QgsExpression):
        def hasParserError(self):  # noqa: N802 (QGIS)
            return True

        def parserErrorString(self):  # noqa: N802 (QGIS)
            return f"syntax error, unexpected {V}"
    with Swap(TP, QgsExpression=Bad):
        shows("summary table: wrong filter, text of the filter", box_seen(p.run),
              f"Biểu thức lọc sai: syntax error, unexpected {V}")
    d = TI.ImportDialog(ifc, lyr)
    KEEP.append(d)
    with Swap(TI.XR, sheet_names=fails(V)):
        shows("import: file not read (error on the second line)", box_seen(lambda: d._open(f"C:/{V}.xlsx")),
              f"Không đọc được tệp:\n{V}\n")


def t_settings():
    from tindong.ui import settings_pub as SP

    ifc = fresh()
    old = S.opt("qb_goto_crs")
    S.set_opt("qb_goto_crs", V)
    p = SP.QuickBarPage()
    KEEP.append(p)
    p.load()
    S.set_opt("qb_goto_crs", old)
    shows("settings: coordinate system", lab_seen(p.crs_lab))
    H.check("settings: the coordinate system is read back unchanged", p.crs_lab.text() == V, p.crs_lab.text())
    d = SP.SettingsDialog(ifc.mw)
    KEEP.append(d)
    d.msg.setText(f"Không dựng được giá trị mặc định: {V}")
    shows("settings: message", lab_seen(d.msg), f"Không dựng được giá trị mặc định: {V}")


# ------------------------------------------------------------------------------------------------ menus
def t_menu():
    from tindong.i18n import qtx
    from tindong.ui import labels_dialog as LD
    from tindong.ui import layer_toolbar as LT
    from tindong.ui import thematic as TM

    ifc = fresh()
    lyr = lots("Lo_thu")
    ifc.lyr = lyr
    b = LT.LayerToolbar(ifc, types.SimpleNamespace())
    m = qtx.QMenu()
    KEEP.append((b, m))
    with Swap(LD, templates=gives([{"id": "1", "name": V, "type": "x", "preset": "y", "overrides": {"species": V}}])):
        b._fill_tpl(m)
    a = m.actions()[0]
    shows("layer buttons: label template tooltip", seen(QAction.toolTip(a)), f" = {V}")
    H.check("layer buttons: status line stays plain", V in a.statusTip() and "&lt;" not in a.statusTip(), a.statusTip())
    c = types.SimpleNamespace(label=f"Loài cây ({V})", field=V, reason="loài cây; 3 giá trị khác nhau")
    with Swap(TM, candidates=gives([c])):
        b._fill_fields(m)
    H.check("layer buttons: ordinary tooltip as before", QAction.toolTip(m.actions()[0]) == c.reason)


def derived(a):
    """The action has no tooltip of its own: Qt makes one from the text, and a menu does not show it."""
    return QAction.toolTip(a) == QAction(QAction.text(a), None).toolTip()


def t_action():
    """Menu items whose text holds data get no tooltip of their own from the translator."""
    from tindong.i18n import qtx

    data = [f"dòng {V} Loài cây: cần hai ô góc và cạnh", f"Thêm “{V}” Thôn 5", V, "Mở &bảng thuộc tính...",
            "Lọc && sắp xếp", "Màu khác"]
    try:
        for lang in ("en", "de"):
            I18N.set_lang("vi")
            m = qtx.QMenu()
            m.setToolTipsVisible(True)
            acts = [m.addAction(t) for t in data]
            tipped = m.addAction("Màu khác")
            tipped.setToolTip("Đổi tên, xóa, xếp thứ tự mẫu nhãn")
            same = m.addAction("Màu khác")
            same.setToolTip("Màu khác")
            esc = m.addAction("Màu khác")
            esc.setToolTip(f"<qt>Màu khác<br>{V.replace('<', '&lt;').replace('>', '&gt;')}</qt>")
            qt = QAction("Màu khác", m)         # an action the plugin did not make through its own class
            qt.setToolTip("Đổi tên, xóa, xếp thứ tự mẫu nhãn")
            m.addAction(qt)
            KEEP.append(m)
            for lg in (lang, "vi", lang):
                I18N.set_lang(lg)
                I18N.apply_menu(m)
                I18N.apply_menu(m)
            bad = [QAction.toolTip(a) for a in acts if not derived(a)]
            H.check(f"menu {lang}: text with data makes no tooltip", not bad, bad)
            H.check(f"menu {lang}: the texts are translated", QAction.text(tipped) == I18N.tr("Màu khác") != "Màu khác")
            t = I18N.tr("Đổi tên, xóa, xếp thứ tự mẫu nhãn")
            H.check(f"menu {lang}: real tooltips are translated", QAction.toolTip(tipped) == QAction.toolTip(qt) == t !=
                    "Đổi tên, xóa, xếp thứ tự mẫu nhãn", (QAction.toolTip(tipped), QAction.toolTip(qt)))
            H.check(f"menu {lang}: tooltip equal to the text", QAction.toolTip(same) == I18N.tr("Màu khác"),
                    QAction.toolTip(same))
            shows(f"menu {lang}: escaped tooltip", seen(QAction.toolTip(esc)))
            I18N.set_lang("vi")
            I18N.apply_menu(m)
            H.check(f"menu {lang} and back: everything in Vietnamese again", QAction.toolTip(same) == "Màu khác" and
                    QAction.toolTip(tipped) == QAction.toolTip(qt) == "Đổi tên, xóa, xếp thứ tự mẫu nhãn" and
                    [QAction.text(a) for a in acts] == data, [QAction.toolTip(a) for a in m.actions()])
    finally:
        I18N.set_lang("vi")


# ------------------------------------------------------------------------------------------------ other languages
def t_english():
    """Escaping must not keep a text from being found in the catalog, and nothing is escaped twice."""
    from tindong.ui import col_filter as CF
    from tindong.ui import hub as HU
    from tindong.ui import stats_export as SE
    from tindong.ui import thematic as TM

    I18N.set_lang("en")
    try:
        ifc = fresh()
        lyr = lots(ODD)
        h = HU.Hub(ifc, None, "1")
        KEEP.append(h)
        for what, name in (("odd", ODD), ("ordinary", "Zq 5")):
            lyr.setName(name)
            with Swap(TM, apply_field=gives((None, None))):
                h.thematic_field(lyr, name)
            got = bar_seen(ifc.mb)
            want = I18N.tr("Trường “ZZZ” không có giá trị để tô.").replace("ZZZ", name)
            H.check(f"en: field without values, {what} name", got.endswith(want) and "Trường" not in got, got)
            with Swap(SE, export_stats=gives(f"C:/{name}.xlsx")):
                h.export_stats(lyr)
            got = bar_seen(ifc.mb)
            H.check(f"en: statistics written, {what} name", got.endswith(f": C:/{name}.xlsx") and "Đã xuất" not in got, got)
            with Swap(SE, export_stats=fails(name)):
                got = box_seen(lambda: h.export_stats(lyr))
            H.check(f"en: statistics failed, {what} name", got.endswith(f": {name}") and "Không lập" not in got, got)
        d = CF.HeaderButtons.__new__(CF.HeaderButtons)
        btn = CF._td_QToolButton()
        fake = types.SimpleNamespace(btns={0: btn}, button_size=gives(20), vp=QWidget(), tf=types.SimpleNamespace(
            cols={0: 0}, field_name=gives("F"), filters={}, alias=gives(V)))
        CF.HeaderButtons.refresh_icons(fake)
        t = seen(type(btn).__mro__[1].toolTip(btn))
        H.check("en: column tooltip", f"«{V}»" in t and "Lọc" not in t, t)
        KEEP.append((d, btn))
    finally:
        I18N.set_lang("vi")


# ------------------------------------------------------------------------------------------------ snapping hint
def t_snap():
    from tindong.core import snapping as SN
    from tindong.ui import snap_ui as U

    ifc = fresh()
    ifc.c.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:5899"))
    lyr = lots(ODD)
    mg = U.SnapManager(ifc)
    KEEP.append(mg)
    with Swap(SN, diagnose=gives([SN.Finding("D04", "loi", f"Lớp “{ODD}” đang ẩn.", "show", "Hiện lớp")])):
        mg.check_layer(lyr)
    w = ifc.mb.currentItem()
    H.check("snapping: the hint is on the message bar", w is not None and len(w.findChildren(QPushButton)) >= 2)
    if w is not None:
        lv = w.level()
        H.check("snapping: it is a warning", int(getattr(lv, "value", lv)) == 1, lv)
    shows("snapping: the hint", bar_seen(ifc.mb), f"Lớp “{ODD}” đang ẩn.")


# ------------------------------------------------------------------------------------------------ TCVN3 display
RAW = [VN.to_tcvn3(t) for t in ("Nguyễn Văn Hồ", "Lê Đình Lộc", "Trần Thị Lượm", "Đỗ Thị Sửu")]
PLAIN = ["Long", "An", "Minh", "Hoa"]           # a column the detection cannot recognise


def tcvn():
    """A layer with a TCVN3 column (CHU), a column picked by hand (TAY) and one unticked by hand (BO); its display is on."""
    from tindong.ui import attr_unicode as AU

    ifc = fresh()
    lyr = H.layer(["CHU:string(60)", "TAY:string(60)", "BO:string(60)"], [[a, b, a] for a, b in zip(RAW, PLAIN)], name="Lo cu",
                  kind="Point")
    mg = AU.AttrTableUnicode(ifc)
    mg.start()
    st = mg.state(lyr)
    st.set_on(True)
    st.set_field("TAY", True, False)
    st.set_field("BO", False, True)
    KEEP.append((lyr, mg))
    return ifc, lyr, mg, st


def shown(st):
    names = st.layer.fields().names()
    return {names[i] for i in st.target_fields()}


def convert(lyr, mg, only=None):
    """In place, as the dialog does it."""
    from tindong.core import textconv as TC
    from tindong.ui import textconv_dialog as TD

    ps = TC.plan(lyr, "unicode")
    for p in ps:
        p.src = "tcvn3"
        if only is not None and p.name not in only:
            p.dst = "keep"
    TC.convert_in_place(lyr, ps)
    TD.TextConvDialog._refresh_tcvn(types.SimpleNamespace(plugin=types.SimpleNamespace(attr_unicode=mg)), lyr)


def t_state():
    ifc, lyr, mg, st = tcvn()
    H.check("TCVN3: columns shown as Unicode", shown(st) == {"CHU", "TAY"}, shown(st))
    dlg = open_table(ifc, lyr)
    pt = mg.attach(dlg) or mg.patches[0]
    H.pump(0.2)
    H.check("TCVN3: the open table converts them", set(pt.converted_fields()) == {"CHU", "TAY"}, pt.converted_fields())
    n = []
    st.changed.connect(lambda: n.append(1))
    # undo, redo, undo
    convert(lyr, mg)
    H.check("TCVN3: converted in place, nothing left to show", shown(st) == set(), shown(st))
    lyr.undoStack().undo()
    H.check("TCVN3: undone, the display is back", shown(st) == {"CHU", "TAY"}, shown(st))
    H.pump(0.2)
    H.check("TCVN3: undone, the open table converts again", set(pt.converted_fields()) == {"CHU", "TAY"}, pt.converted_fields())
    lyr.undoStack().redo()
    H.check("TCVN3: redone, nothing left to show", shown(st) == set(), shown(st))
    lyr.undoStack().undo()
    # an ordinary edit does not start a new detection
    n.clear()
    lyr.changeAttributeValue(next(lyr.getFeatures()).id(), 1, "Lan")
    lyr.undoStack().undo()
    H.check("TCVN3: an ordinary edit and its undo cost nothing", n == [] and st.detected is not None, n)
    # rollback
    convert(lyr, mg)
    lyr.rollBack()
    H.check("TCVN3: rolled back, the display is back", shown(st) == {"CHU", "TAY"}, shown(st))
    H.pump(0.2)
    H.check("TCVN3: rolled back, the open table converts again", set(pt.converted_fields()) == {"CHU", "TAY"},
            pt.converted_fields())
    H.check("TCVN3: the choices are still stored", S.tcvn_layer_state(st.key) ==
            {"on": True, "include": ["TAY"], "exclude": ["BO"]}, S.tcvn_layer_state(st.key))
    # only another column converted: the picked one stays, also after saving
    convert(lyr, mg, {"CHU"})
    H.check("TCVN3: a picked column that was not converted stays", shown(st) == {"TAY"}, shown(st))
    lyr.commitChanges()
    H.check("TCVN3: … after saving too", shown(st) == {"TAY"} and st.include == {"TAY"} and st.exclude == {"BO"},
            (shown(st), st.include, st.exclude))
    mg.stop()


def t_state_saved():
    """Converted and saved: the picked column is Unicode for good and must not be read as TCVN3 any more."""
    _ifc, lyr, mg, st = tcvn()
    lyr.startEditing()
    fid = next(lyr.getFeatures()).id()
    convert(lyr, mg)
    H.check("TCVN3 saved: commit", lyr.commitChanges(), lyr.commitErrors())
    H.check("TCVN3 saved: nothing left to show", shown(st) == set() and "TAY" not in st.include, (shown(st), st.include))
    H.check("TCVN3 saved: … nor stored", S.tcvn_layer_state(st.key)["include"] == [], S.tcvn_layer_state(st.key))
    lyr.startEditing()
    lyr.changeAttributeValue(fid, 1, "Cá")
    lyr.undoStack().undo()
    lyr.changeAttributeValue(fid, 1, "Cá Đỏ")
    lyr.commitChanges()
    H.check("TCVN3 saved: Unicode typed later stays Unicode", lyr.getFeature(fid)["TAY"] == "Cá Đỏ", lyr.getFeature(fid)["TAY"])
    # a state made after the conversion (the table is opened later), then undone
    mg.stop()
    _ifc, lyr, mg, st = tcvn()
    convert(lyr, mg)
    mg.drop_state(st)
    st = mg.state(lyr)
    H.check("TCVN3 opened after the conversion: nothing to show", shown(st) == set(), shown(st))
    lyr.rollBack()
    H.check("TCVN3 opened after the conversion, rolled back: shown", shown(st) == {"CHU", "TAY"}, shown(st))
    # “detect again” in the table's menu
    st.redetect()
    H.check("TCVN3 detect again: choices kept", st.include == {"TAY"} and st.exclude == {"BO"}, (st.include, st.exclude))
    PRJ.removeMapLayer(lyr.id())        # the layer goes away: nothing is left connected
    H.pump(0.05)
    mg.stop()


def t_copy_rows():
    ifc = fresh()
    from tindong.ui import attr_unicode as AU

    rows = [["=1+1", -5.5, "a\tb\nc"], ["@x", 2.0, "-12,5"], ["Keo", 1.0, "+84 9"]]
    lyr = H.layer(["=TEN:string(60)", "SO:double", "GHI:string(60)"], rows, name="Lo_thu")
    KEEP.append(lyr)
    dlg = open_table(ifc, lyr)
    mg = AU.AttrTableUnicode(ifc)
    mg.start()
    KEEP.append(mg)
    pt = mg.attach(dlg) or mg.patches[0]
    lyr.selectAll()
    H.check("copied rows: count", pt.copy_rows() == 3)
    t = [r.split("\t") for r in QApplication.clipboard().text().split("\n")]
    t[1:] = sorted(t[1:])                                     # QGIS 4 gives the selected rows in any order
    want = [["'=TEN", "SO", "GHI"], ["'=1+1", "-5.5", "a b c"], ["'@x", "2.0", "-12,5"], ["Keo", "1.0", "'+84 9"]]
    H.check("copied rows: formulas are text, numbers and other values as they are", t == want, t)


# ------------------------------------------------------------------------------------------------ photos
def photos(fields, row, kind="Point"):
    lyr = H.layer(fields, [row], name="Anh", crs="EPSG:4326", kind=kind, add=False)
    f = QgsFeature(lyr.fields())
    f.setAttributes(list(row))
    f.setGeometry(QgsGeometry.fromWkt("POINT(105.8 21.0)"))
    lyr.dataProvider().truncate()
    lyr.dataProvider().addFeatures([f])
    PRJ.addMapLayer(lyr)
    KEEP.append(lyr)
    return lyr


def t_photos():
    from tindong.ui import photo_print as PP
    from tindong.ui import photos_ui as PU

    # any layer with these two names counts as a photo layer; the property alone is enough too
    for what, fields, row in (("two fields", ["ten_anh:string(80)", "duong_dan:string(250)"], [ODD, "khong_co.jpg"]),
                              ("no photo field at all", ["TEN:string(80)"], ["x"])):
        ifc = fresh()
        lyr = photos(fields, row)
        if len(fields) == 1:
            lyr.setCustomProperty(PU.P.PROP, "1")
        ifc.lyr = lots("Lo_thu")
        ifc.lyr.selectAll()
        H.check(f"photos, {what}: a photo layer", PU.is_photo_layer(lyr))
        d = PU.PhotoDock(ifc)
        KEEP.append(d)
        H.check(f"photos, {what}: the panel opens with the layer", d.layer is lyr and len(d.order) == 1, d.order)
        d.step(1)
        t = lab_seen(d.info)
        H.check(f"photos, {what}: the photo is shown", "không rõ giờ" in t and (len(fields) == 1 or ODD in t) and
                "None" not in t, t)
        d.note.setPlainText("x")
        H.check(f"photos, {what}: no note field, nothing saved", d.save_note() is False and not lyr.isEditable())
        d.show_net()
        d.zoom()
        d.open_file()
        d.open_folder()
        d.print_photo()
        d.only_lot.setChecked(True)
        H.check(f"photos, {what}: only the photos of the chosen lot: none", d.order == [], d.order)
        d.only_lot.setChecked(False)
        items = PU.items_of(lyr)
        H.check(f"photos, {what}: data for KMZ and album", len(items) == 1 and items[0]["lo"] is None and
                items[0]["ten"] == (ODD if len(fields) == 2 else None), items)
        out = PU.export_kmz(ifc, lyr, f"{H.W}/{'a' if len(fields) == 1 else 'b'}.kmz")
        H.check(f"photos, {what}: KMZ", out is not None and "Đã xuất KMZ" in bar_seen(ifc.mb))
        out = PU.export_album(ifc, lyr, f"{H.W}/{'a' if len(fields) == 1 else 'b'}_album")
        H.check(f"photos, {what}: album", out is not None and "Đã lập album" in bar_seen(ifc.mb))
        H.check(f"photos, {what}: relink", PU.relink_layer(lyr, H.W) == 0)
        PP.caption_of(next(lyr.getFeatures()))
    # a complete layer reads as before
    ifc = fresh()
    lyr = photos(["ten_anh:string(80)", "duong_dan:string(250)", "thoi_gian:string(20)", "lo:string(60)", "xa:string(60)",
                  "huong:double", "ghi_chu:string(120)"],
                 ["p1.jpg", "khong_co.jpg", "2026-12-01 08:15:30", "17", "Ea Súp", 90.0, "x"])
    d = PU.PhotoDock(ifc)
    KEEP.append(d)
    d.step(1)
    H.check("photos: a complete layer as before", d.note.toPlainText() == "x" and
            lab_seen(d.info) == "p1.jpg · 2026-12-01 08:15:30 · lô 17 · Ea Súp · hướng 90°", lab_seen(d.info))
    lyr.dataProvider().changeAttributeValues({next(lyr.getFeatures()).id(): {2: NULL, 3: NULL, 4: NULL, 5: NULL, 6: NULL}})
    d.step(1)
    H.check("photos: empty cells", lab_seen(d.info) == "p1.jpg · không rõ giờ" and d.note.toPlainText() == "", lab_seen(d.info))
    with Swap(PU.P, write_kmz=gives(1), write_album=gives(f"C:/{ODD}")):
        PU.export_kmz(ifc, lyr, f"C:/{ODD}.kmz")
        shows("photos: KMZ written", bar_seen(ifc.mb), f"Đã xuất KMZ 1 ảnh: C:/{ODD}.kmz")
        PU.export_album(ifc, lyr, f"C:/{ODD}")
        shows("photos: album written", bar_seen(ifc.mb), f"Đã lập album: C:/{ODD}")
    im = PU.ImportDialog(ifc)
    KEEP.append(im)
    for fmt in ("gpkg", "shp"):
        im.fmt.setCurrentIndex(im.fmt.findData(fmt))
        im.out.setText(f"C:/{V}.{fmt}")
        with Swap(PU.P, taken=gives(True)):
            shows(f"photos: replace the {fmt} file?", box_seen(im._settle_out), f"Tệp đã có: C:/{V}.{fmt}\n")


def t_perimeter():
    """“chu vi” has no accent, so the translator cannot tell it from data: the info box of a lot showed it in every language."""
    from tindong.ui import sel_info as SI

    fresh()
    lyr = H.layer(["TEN:string(20)"], [["1a"]])
    for lg, want in (("vi", "Chu vi 480"), ("en", "Perimeter 480"), ("zh", "周长 480"), ("km", "បរិមាត្រ 480")):
        I18N.set_lang(lg)
        try:
            f = next(lyr.getFeatures())
            fi = SI.compute(lyr, f, lyr.crs(), {})
            got = [I18N.tr(x) for x in SI.info_lines(lyr, f, fi, {})]
            H.check(f"{lg}: perimeter", any(x.startswith(want) for x in got), got)
        finally:
            I18N.set_lang("vi")


for name, fn in (("helper", t_helper), ("guard", t_guard), ("hub", t_hub), ("filter", t_filter), ("cogo", t_cogo),
                 ("autostyle", t_autostyle), ("thematic", t_thematic), ("qa", t_qa), ("form", t_form), ("admin", t_admin),
                 ("boxes", t_boxes), ("settings", t_settings), ("menu", t_menu), ("action", t_action), ("english", t_english),
                 ("snap", t_snap), ("state", t_state), ("state saved", t_state_saved), ("copy rows", t_copy_rows),
                 ("photos", t_photos), ("perimeter", t_perimeter)):
    H.run(name, fn)
H.done()
