"""Names and values from opened data are shown as they are written, never drawn as HTML (a drawn <img src=//host/…>
makes Windows contact that computer); the “Điểm nhảy tới” layer gets its values by field name."""
import os

import _head as H
from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeatureRequest, QgsPointXY, QgsProject,
                       QgsVectorFileWriter, QgsVectorLayer)
from qgis.gui import QgsAttributeEditorContext, QgsDualView
from qgis.PyQt.QtCore import QEvent, QPoint, Qt, QTimer
from qgis.PyQt.QtGui import QHelpEvent, QTextDocument
from qgis.PyQt.QtWidgets import (QApplication, QDialog, QLabel, QMenu, QMessageBox, QSpinBox, QStyleOptionViewItem,
                                 QTextEdit, QToolBar, QVBoxLayout, QWidget)
from tindong import i18n as I18N
from tindong import settings as S

I18N.set_lang("vi")
V = "<img src=file:///nope/x.png>"      # a local file that does not exist: no network is touched here
LONG = V + " " + "keo lai " * 8          # over 60 characters: the column filter gives such a value a tooltip
PRJ = QgsProject.instance()
KEEP = []                                # layers, dialogs that must outlive the function


def is_html(text):
    """Does Qt take the text for HTML? Asked through a label: Qt.mightBeRichText, which labels, tooltips and message
    boxes use, cannot be reached from Python in QGIS 4. The drawn text of an HTML source is shorter than the source,
    so selecting len(text) characters fails."""
    lab = QLabel(text)
    lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lab.setSelection(0, len(text))
    return bool(text) and lab.selectedText() == ""


def drawn(text):
    d = QTextDocument()
    d.setHtml(text)
    return d.toPlainText()


def seen(text):
    """What the eye sees where Qt itself guesses plain text or HTML (tooltip, message box, label by default)."""
    return drawn(text) if is_html(text) else text


def lab_seen(lab):
    f = lab.textFormat()
    return lab.text() if f == Qt.TextFormat.PlainText else drawn(lab.text()) if f == Qt.TextFormat.RichText else \
        seen(lab.text())


def shows(name, got, want=V):
    H.check(name, want in str(got) and "&lt;" not in str(got), got)


def bar_seen(bar):
    w = bar.currentItem()
    return "\n".join(t.toPlainText() for t in w.findChildren(QTextEdit)) if w is not None else ""


def box_seen(fn, button=QMessageBox.StandardButton.No):
    """Runs fn, reads the message box it opens the way Qt draws it, closes the box."""
    got = []

    def look():
        b = QApplication.activeModalWidget()
        if isinstance(b, QMessageBox):
            t = b.text()
            got.append(t if b.textFormat() == Qt.TextFormat.PlainText else seen(t))
            x = b.button(button)
            (x or b.buttons()[-1]).click()
        elif not stop:
            QTimer.singleShot(20, look)
    stop = []
    QTimer.singleShot(20, look)
    fn()
    stop.append(1)
    return "\n".join(got)


def unexpected():
    """A message box nobody waits for would stop the test for ever: close it and count a failure."""
    b = QApplication.activeModalWidget()
    if b is not None and b is WAIT.get("w"):
        H.check("no unexpected message box", False, getattr(b, "text", str)())
        b.close()
        b = None
    WAIT["w"] = b


WAIT = {}
GUARD = QTimer()
GUARD.timeout.connect(unexpected)
GUARD.start(1500)


class Tip:
    """Stands for QToolTip: keeps what the plugin asks it to show."""
    got = []

    @staticmethod
    def showText(_pos, text, *_a):  # noqa: N802 (Qt)
        Tip.got.append(text)


def t_helper():
    for t, want in ((V, True), (f"a {V}\nb", True), ("a &lt;b", True), (f"a\n{V}", False), ("a < 3 & b", False),
                    ("Lô <1> 'a'", False), ("", False)):
        H.check(f"helper: {t!r} is HTML: {want}", is_html(t) == want)


def fresh():
    PRJ.removeAllMapLayers()
    H.pump(0.02)
    return H.Iface()


def lots(name="Lo_thu", lo="17", fields=("LO:string(120)", "KHOANH:string(20)", "DT:double"), **kw):
    lyr = H.layer(list(fields), [[lo, "3", 1.35], ["18", "3", 1.35]], name=name, **kw)
    KEEP.append(lyr)
    return lyr


# ------------------------------------------------------------------------------------------------ 0: status bar label
def t_pointer():
    from tindong.core import layer_pick as LP
    from tindong.ui import layer_pick as P

    for lo, name in ((V, "Lo_thu"), ("17", V), ("17", "Lô A & B")):
        ifc = fresh()
        lyr = lots(name, lo)
        ifc.lyr = lyr
        ptr = P.LayerPointer(ifc)
        KEEP.append((ptr, ifc))
        ptr._build()
        for lb in (ptr.l_ptr, ptr.l_sel):       # wide enough: nothing is cut
            lb.max_px = 3000
            lb.resize(3000, 20)
        fid = next(lyr.getFeatures()).id()
        LP.warm(lyr)
        ptr.show_probe(LP.Probe(hits=[LP.Hit(lyr, fid)]))
        what = V if V in (lo, name) else name
        shows(f"0 pointer label, value {what[:14]!r}", lab_seen(ptr.l_ptr), what[:22])
        shows(f"0 pointer tooltip, value {what[:14]!r}", seen(ptr.l_ptr.toolTip()), what)
        lyr.selectByIds([fid])
        ptr.refresh_selection()
        shows(f"0 selection label {name[:14]!r}", lab_seen(ptr.l_sel), name[:22])
        shows(f"0 selection tooltip {name[:14]!r}", seen(ptr.l_sel.toolTip()), f"{name}: 1")
    tip = LP.pointer_tip(ptr.probe)
    H.check("0 ordinary tooltip is the same text as before", ptr.l_ptr.toolTip() == tip, ptr.l_ptr.toolTip())


# ------------------------------------------------------------------------------------------------ 1: other labels
def t_coord():
    from tindong.ui import coord_tools as CO

    ifc = fresh()
    lyr = lots("Lo_thu", V)
    d = CO.CoordDock(ifc)
    KEEP.append((d, ifc))
    lat, lon = CO.to_wgs(QgsPointXY(431050, 2330040), lyr.crs())
    d.show_point(lat, lon)
    shows("1 coordinate frame: lot code", lab_seen(d.info))
    o = CO.OcrDialog(None)
    KEEP.append(o)
    o.status.setText(f"Lỗi {V}")
    shows("1 coordinate table from a picture: status", lab_seen(o.status))


def t_brush():
    from tindong.ui import attr_brush_dock as B

    ifc = fresh()
    lyr = lots("Lo_thu", V, (f"{V}:string(120)", "KHOANH:string(20)", "DT:double"))
    ifc.lyr = lyr
    d = B.AttrBrushDock(ifc)
    KEEP.append((d, ifc))
    d.set_checked(d.all_names())
    d.set_source(next(lyr.getFeatures()))
    shows("1 brush source", lab_seen(d.lb_src), f"{V} = {V}")
    d._set_pending({}, "", f"Trường {V}: sai")
    shows("1 brush status", lab_seen(d.status), f"Trường {V}: sai")


def t_crs():
    from tindong.ui import crs_auto as A

    ifc = fresh()
    c = A.CrsAuto(ifc)
    KEEP.append((c, ifc))
    info = {"id": "x", "name": V, "old": "cũ", "new": "USER:1", "desc": V, "note": "ghi chú", "reason": "la",
            "shift": None}
    c.notify([info])
    H.check("1 CRS message: name and CRS description", bar_seen(ifc.mb).count(V) == 2, bar_seen(ifc.mb))
    shows("1 CRS message tooltip", seen(ifc.mb.currentItem().toolTip()), f"{V}: cũ → USER:1 {V} — ghi chú")
    c.notify([dict(info, name="Lô A & B", desc="VN-2000 'thử'")])
    shows("1 CRS message, ordinary name", bar_seen(ifc.mb), "“Lô A & B”: dùng USER:1 (VN-2000 'thử')")
    ifc.mb.clearWidgets()
    lyr = lots(V)
    c.fix_layer(lyr)
    shows("1 CRS: nothing to change", bar_seen(ifc.mb), f"“{V}”")


# ------------------------------------------------------------------------------------------------ 21: labels, pack
def t_labels():
    from tindong.ui import labels_dialog as LD

    ifc = fresh()
    lyr = lots(V)
    d = LD.LabelsDialog(ifc, lyr)
    KEEP.append((d, ifc))
    shows("21 labels: layer name", lab_seen(d.info), f"Lớp “{V}”: nhận là ")
    H.check("21 labels: the type is still bold", "<b>" in d.info.text(), d.info.text())
    d.expr.setPlainText(f"\"{V}\" +")
    d._preview(f"\"{V}\" +")
    H.check("21 labels: message is plain", d.msg.textFormat() == Qt.TextFormat.PlainText, d.msg.text())
    d._build()
    tpl = d.save_template(V)
    H.check("21 labels: template saved", bool(tpl) and tpl["name"] == V, tpl)
    shows("21 labels: saved template message", lab_seen(d.msg))
    i = d.tpl_cb.findData(tpl["id"])
    H.check("21 labels: template tooltip is the same text", d.tpl_cb.itemData(i, Qt.ItemDataRole.ToolTipRole) ==
            LD.tpl_text(tpl), d.tpl_cb.itemData(i, Qt.ItemDataRole.ToolTipRole))
    m = LD.TemplateManager(d)
    KEEP.append(m)
    m.fill(tpl["id"])
    shows("21 labels: delete question", box_seen(m.remove), f"Xóa mẫu nhãn “{V}”?")
    old = LD.L.check_expression
    LD.L.check_expression = lambda *_a: V + " lỗi"
    d.expr.setPlainText("1 +")
    shows("21 labels: expression error (save)", box_seen(lambda: d.save_template("x"), QMessageBox.StandardButton.Ok))
    shows("21 labels: expression error (apply)", box_seen(d.apply, QMessageBox.StandardButton.Ok))
    LD.L.check_expression = old
    e = LD._ElideLabel(f"“{V}”")
    KEEP.append(e)
    shows("21 labels: one-line text", lab_seen(e))
    shows("21 labels: its tooltip", seen(e.toolTip()), f"“{V}”")
    shows("21 labels: its own tooltip", seen(LD._ElideLabel("a", f"Đã gắn “{V}”: x").toolTip()), f"Đã gắn “{V}”: x")
    old = LD.tpl_text
    LD.tpl_text = lambda _t: f"Trường: {V}"
    d._fill_tpl()
    m.fill()
    LD.tpl_text = old
    shows("21 labels: template tooltip", seen(d.tpl_cb.itemData(1, Qt.ItemDataRole.ToolTipRole)), f"Trường: {V}")
    shows("21 labels: template tooltip (list)", seen(m.lst.item(0).toolTip()), f"Trường: {V}")

    def bad():
        raise ValueError(V)
    LD.run_safely(ifc, bad)
    shows("21 labels: error in the message bar", bar_seen(ifc.mb), f"Gắn nhãn chưa làm được: {V}")


def t_pack():
    from tindong.ui import pack_dialog as PD

    ifc = fresh()
    lyr = lots(V)
    d = PD.PackDialog(ifc, lyr)
    KEEP.append((d, ifc))
    d._select("empty")
    shows("21 pack: status", lab_seen(d.status), f"“{V}”")
    d.lb_fid.setText(f"Cột “{V}”")
    shows("21 pack: fid column", lab_seen(d.lb_fid), f"Cột “{V}”")
    old = PD.PK.holders_text
    PD.PK.holders_text = lambda _h: "MapInfo"
    shows("21 pack: table open elsewhere", box_seen(lambda: d._held_box([], "x")), f"Bảng “{V}” đang mở trong MapInfo.")
    PD.PK.holders_text = old
    lyr.startEditing()
    lyr.changeAttributeValue(next(lyr.getFeatures()).id(), 1, "9")
    d.cb_seq.setChecked(True)
    d.c_seq.setCurrentIndex(max(0, d.c_seq.findData("LO")))
    d.cb_next.setChecked(True)
    shows("21 pack: unsaved changes", box_seen(d.run, QMessageBox.StandardButton.Ok), f"Lớp “{V}” đang có thay đổi")
    lyr.rollBack()
    shows("21 pack: question", box_seen(d.run), f"Dọn lớp “{V}”:")
    PD.ASK = False
    d.run()
    PD.ASK = True
    shows("21 pack: result on the message bar", bar_seen(ifc.mb), f"“{V}”")
    shows("21 pack: result in the box", lab_seen(d.status), f"“{V}”")
    old = PD.PK.apply

    def bad(*_a, **_k):
        raise RuntimeError(V)
    PD.PK.apply = bad
    PD._td_QMessageBox.question = staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    shows("21 pack: failure", box_seen(d.run, QMessageBox.StandardButton.Ok), f"Không dọn xong: {V}")
    PD.PK.apply = old
    # an ordinary layer: the text handed to Qt has no markup added
    lyr2 = lots("Lô thử")
    d2 = PD.PackDialog(ifc, lyr2)
    KEEP.append(d2)
    d2.cb_seq.setChecked(True)
    d2.cb_next.setChecked(True)
    asked = []
    PD._td_QMessageBox.question = staticmethod(lambda *a, **_k: asked.append(a[2]) or QMessageBox.StandardButton.No)
    d2.run()
    H.check("21 pack: ordinary question unchanged", asked and asked[0].startswith("Dọn lớp “Lô thử”:\n• "), asked)


# ------------------------------------------------------------------------------------------------ 35: snapping, filter
def t_snap():
    from tindong.core import snapping as SN
    from tindong.ui import snap_ui as U

    ifc = fresh()
    ifc.c.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:5899"))
    lyr = lots("Lo_thu", V)
    ifc.lyr = lyr

    class M:                                    # a snapping match on the first lot
        @staticmethod
        def type():
            return 1

        @staticmethod
        def layer():
            return lyr

        @staticmethod
        def featureId():  # noqa: N802
            return next(lyr.getFeatures()).id()

        @staticmethod
        def point():
            return QgsPointXY(431000, 2330000)
    tip = U.SnapTip(ifc.c)
    KEEP.append((tip, ifc))
    tip.configure(True, False)
    tip._match = lambda _pt: M()
    tip._pt = QgsPointXY(431000, 2330000)
    tip._update()
    shows("35 snapping hint next to the pointer", lab_seen(tip.label), f"lô {V}")
    bad = lots(V)
    old = SN.diagnose
    SN.diagnose = lambda *_a, **_k: [SN.Finding("D04", "loi", f"Lớp “{V}” đang ẩn.", "show", "Hiện lớp")]
    dg = U.DiagnoseDialog(ifc, bad)
    KEEP.append(dg)
    txt = [lab_seen(x) for x in dg.body.findChildren(QLabel)]
    shows("35 why no snapping", "\n".join(txt), f"✖ Lớp “{V}” đang ẩn.")
    mg = U.SnapManager(ifc)
    KEEP.append(mg)

    class Bar:                                  # keeps the message itself: QGIS 4 refuses the level the code passes (1)
        items = []

        def pushWidget(self, w, *_a):  # noqa: N802 (QGIS)
            self.items.append(w)
    bar, U._tdbar = U._tdbar, lambda _b: Bar()
    mg.check_layer(bad)
    U._tdbar = bar
    KEEP.append(Bar.items)
    shows("35 hint when editing starts", "\n".join(t.toPlainText() for w in Bar.items for t in w.findChildren(QTextEdit)),
          f"Lớp “{V}” đang ẩn.")
    SN.diagnose = old
    dg._fix("enable")
    shows("35 fixed message", bar_seen(ifc.mb))
    ifc.mb.clearWidgets()
    mg.preset("lo_sat_lo", bad)
    shows("35 preset message", bar_seen(ifc.mb))
    ifc.mb.clearWidgets()
    mg.only_this(bad)
    shows("35 only this layer", bar_seen(ifc.mb), f"Chỉ bắt điểm vào “{V}”.")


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
    from tindong.ui import col_filter_popup as FP

    ifc = fresh()
    lyr = lots("Lo_thu", LONG)
    ifc.lyr = lyr
    dlg = open_table(ifc, lyr)
    mg = CF.ColumnFilterManager(ifc)
    mg.start()
    KEEP.append(mg)
    tf = mg.attach(dlg) or (mg.tables[0] if mg.tables else None)
    H.check("35 filter attached", tf is not None)
    col = next(c for c, fi in tf.cols.items() if lyr.fields().at(fi).name() == "LO")
    p = FP.FilterPopup(tf, col, tf.cols[col])
    KEEP.append(p)
    tips = [seen(i.toolTip(0)) for i in p.leaf_items if i.toolTip(0)]
    H.check("35 long value tooltip", tips == [LONG.strip()] or tips == [LONG], tips)
    p.note.setText(f"Lỗi {V}")
    shows("35 filter note", lab_seen(p.note), f"Lỗi {V}")
    tf.filters["LO"] = C.ColFilter("LO", "text", summary=f"chứa “{V}”") if "summary" in \
        C.ColFilter.__init__.__code__.co_varnames else p.cur
    p2 = FP.FilterPopup(tf, col, tf.cols[col])
    KEEP.append(p2)
    shows("35 active filter", "\n".join(lab_seen(x) for x in p2.findChildren(QLabel)), f"Đang lọc: chứa “{V}”")
    c = FP.CustomFilterDialog(None, V, "text", [], [], "custom")
    KEEP.append(c)
    shows("35 custom filter: field name", lab_seen(c.findChildren(QLabel)[0]), f"Giữ các dòng có «{V}»:")


# ------------------------------------------------------------------------------------------------ 44: ident
def t_ident():
    from tindong.ui import ident_dialog as D

    ifc = fresh()
    fld = "CCCD " + V
    rows = [[f"00109900{i:04d}", f"Hộ thử {i}", 1.0] for i in range(30)]     # made-up numbers
    lyr = H.layer([f"{fld}:string(40)", "CHU:string(60)", "DT:double"], rows, name="Lo_thu")
    KEEP.append(lyr)
    d = D.IdentDialog(ifc, lyr)
    KEEP.append((d, ifc))
    H.check("44 the made-up column counts as personal data", fld in d.idn.personal, d.idn.personal)
    shows("44 notes: field name", lab_seen(d.notes), "Dữ liệu cá nhân: ")
    shows("44 notes: field name as written", lab_seen(d.notes), fld)
    H.check("44 reason is plain", d.why.textFormat() == Qt.TextFormat.PlainText)
    d.auto.how["owner_id"] = f"tên “{V}”"
    for i in range(d.table.rowCount()):
        role = d.table.item(i, 0).data(Qt.ItemDataRole.UserRole)
        if d.table.cellWidget(i, 1).currentData():
            d.auto.how[role] = f"tên “{V}”"
            d._row_info(i)
            shows("44 how it was found", seen(d.table.item(i, 2).toolTip()), f"“{V}”")
            break


# ------------------------------------------------------------------------------------------------ 51: find, TCVN3 table
def t_find():
    from tindong.ui import find_all_dock as F

    ifc = fresh()
    lyr = lots(V, "Lo17")
    ifc.lyr = lyr
    d = F.FindAllDock(ifc)
    KEEP.append((d, ifc))
    d.cb_scope.setCurrentIndex(max(0, d.cb_scope.findData("active")))
    texts = []
    old = d.status.setText
    d.status.setText = lambda t: (old(t), texts.append(lab_seen(d.status)))
    d.ed.setText("Lo17")
    d.search()
    shows("51 searching in layer", texts[0] if texts else "", f"Đang tìm trong “{V}”")
    n = d.select_all()
    shows("51 selected in layer", lab_seen(d.status), f"Đã chọn {n} đối tượng của “{V}”.")
    lim, F.FA.LIMIT = F.FA.LIMIT, 1
    d.ed.setText("1")
    d.cb_mode.setCurrentIndex(0)
    d.search()
    F.FA.LIMIT = lim
    shows("51 more hits in", lab_seen(d.status), V)


def t_unicode():
    from tindong.ui import attr_unicode as AU
    from tindong.ui import tcvn_forms as TF

    ifc = fresh()
    fld = "XA " + V
    lyr = H.layer(["STT:int", f"{fld}:string(200)"], [[i, x] for i, x in enumerate(
        ("§¾k Roong", "§¾k R¬ Wa", V + " Phó Thä", "Hoµ B×nh", "§ång Híi", "Qu¶ng B×nh"))], name="Lo_thu")
    KEEP.append(lyr)
    ifc.lyr = lyr
    dlg = open_table(ifc, lyr)
    mg = AU.AttrTableUnicode(ifc)
    mg.start()
    KEEP.append(mg)
    pt = mg.attach(dlg) or (mg.patches[0] if mg.patches else None)
    H.check("51 table: TCVN3 box added", pt is not None)
    pt.st.set_field(fld, True, False)
    pt.st.set_on(True) if hasattr(pt.st, "set_on") else pt.cb.setChecked(True)
    H.pump(0.2)
    pt.apply()
    H.check("51 table: column is converted", fld in pt.converted_fields(), pt.converted_fields())
    shows("51 table: box tooltip", seen(pt.cb.toolTip()), f"Đang hiện chữ Unicode ở {fld}")
    old, AU.QToolTip = AU.QToolTip, Tip
    try:
        c = next(iter(pt.delegates))
        m = pt.view.model()
        for r in range(m.rowCount()):
            Tip.got = []
            ix = m.index(r, c)
            ev = QHelpEvent(QEvent.Type.ToolTip, QPoint(1, 1), QPoint(1, 1))
            pt.delegates[c][0].helpEvent(ev, pt.view, QStyleOptionViewItem(), ix)
            if V in str(ix.data(Qt.ItemDataRole.ToolTipRole)):
                shows("51 table: cell tooltip", seen(Tip.got[-1]) if Tip.got else "", f"{V} Phú Thọ")
            elif Tip.got and "Đắk" in Tip.got[-1]:
                H.check("51 table: ordinary cell tooltip unchanged", Tip.got[-1] in ("Đắk Roong", "Đắk Rơ Wa"), Tip.got)
        Tip.got = []
        pt.warn(f"Không ghi ô «{V}»: x.")
        shows("51 table: warning tooltip", seen(Tip.got[-1]), f"Không ghi ô «{V}»: x.")
        shows("51 table: warning on the message bar", bar_seen(ifc.mb), f"Không ghi ô «{V}»: x.")
        H.check("51 table: the kept text is the plain one", pt.last_warning == f"Không ghi ô «{V}»: x.")
    finally:
        AU.QToolTip = old
    # the same two functions of the form patch
    ifc.mb.clearWidgets()
    old, TF.QToolTip = TF.QToolTip, Tip
    try:
        fp = TF.FormPatch.__new__(TF.FormPatch)
        TF.QObject.__init__(fp)
        fp.mgr, fp.cb, fp.form = mg, pt.cb, QWidget()
        Tip.got = []
        fp.warn(f"Không ghi ô «{V}»: x.")
        shows("51 form: warning tooltip", seen(Tip.got[-1]), f"Không ghi ô «{V}»: x.")
        shows("51 form: warning on the message bar", bar_seen(ifc.mb), f"Không ghi ô «{V}»: x.")
        px = TF._Proxy.__new__(TF._Proxy)
        TF.QObject.__init__(px)
        px.le, px.px, px._removed, px._error, px.flt = TF.QgsFilterLineEdit(), TF.QgsFilterLineEdit(), False, "", None
        KEEP.append((fp, px))
        px.le.setToolTip("Tên xã")
        px._mirror()
        H.check("51 form: QGIS's own tooltip is kept", px.px.toolTip() == "Tên xã", px.px.toolTip())
        Tip.got = []
        px._set_error(f"Ký tự {V}")
        shows("51 form: error tooltip", seen(px.px.toolTip()), f"Ký tự {V}")
        shows("51 form: error tooltip shown", seen(Tip.got[-1]), f"Ký tự {V}")
    finally:
        TF.QToolTip = old


# ------------------------------------------------------------------------------------------------ 55: quick search
def t_suggest():
    from tindong.core import suggest as SG
    from tindong.ui import quickbar as Q
    from tindong.ui import suggest_popup as SP

    ifc = fresh()
    lyr = lots(V, V)
    qb = Q.QuickBar(ifc, None)
    KEEP.append((qb, ifc))
    fid = next(lyr.getFeatures()).id()
    row = qb._hit_row(SG.Hit(lyr.id(), lyr.name(), fid, "LO", V, 1.0), "img")
    qb.f_pop.set_rows([row, SP.Row("hist", "17", "Tìm gần đây")], show=False)
    shows("55 suggestion tooltip: value", seen(qb.f_pop.model.item(0).toolTip()), f"{V}\n{V} · LO")
    H.check("55 suggestion text unchanged", qb.f_pop.model.item(0).text() == V, qb.f_pop.model.item(0).text())
    H.check("55 ordinary tooltip unchanged", qb.f_pop.model.item(1).toolTip() == "17\nTìm gần đây")
    qb.f_ed.setText("zz" + V)
    qb._find_enter()
    shows("55 nothing found", bar_seen(ifc.mb), f"“zz{V}”")
    ifc.mb.clearWidgets()
    qb._say(f"Đã xong “{V}”")          # callers escape: _say itself takes text that is already safe
    ifc.mb.clearWidgets()
    old = qb._remember_goto

    def bad():
        raise ValueError(V)
    qb._remember_goto = bad
    qb.g_sys.setCurrentIndex(max(0, qb.g_sys.findData("auto")))
    qb.g_x.setText("21.0345 105.8512")
    qb.goto()
    qb._remember_goto = old
    shows("55 go to a coordinate: error", bar_seen(ifc.mb), f": {V}")


# ------------------------------------------------------------------------------------------------ the same hole elsewhere
def t_others():
    from qgis.PyQt.QtWidgets import QFormLayout

    from tindong.core import safe as K
    from tindong.ui import dlg450 as D4
    from tindong.ui import dlg490 as D9
    from tindong.ui import find_replace_dialog as FR
    from tindong.ui import layer_menu as LM
    from tindong.ui import seqnum_dialog as SQ

    ifc = fresh()
    lab = QLabel(f"<b>Lớp</b> “{K.esc(V)}”: " + "câu giải thích dài cho đủ độ dài. " * 6)
    x = D4.Explain(lab, False)
    KEEP.append(x)
    shows("text 450: summary of an escaped label", lab_seen(x.short))
    w = QWidget()
    f = QFormLayout(w)
    sp = QSpinBox()
    f.addRow(QLabel(K.esc(V)), sp)
    KEEP.append(w)
    D4.spin_tips(w)
    shows("text 450: tooltip of a number box", seen(sp.toolTip()), f"{V}: khoảng 0–99")
    m = QMenu()
    lm = LM.LayerMenu.__new__(LM.LayerMenu)
    a = lm._add(m, ("k", "Mở thư mục", lambda: None, f"/tmp/{V}/a.shp"))
    b = lm._add(m, ("k", "Mở thư mục", lambda: None, "/tmp/Lô A/a.shp"))
    KEEP.append(m)
    shows("layer menu: file path tooltip", seen(a.toolTip()), f"/tmp/{V}/a.shp")
    H.check("layer menu: status text is raw", a.statusTip() == f"/tmp/{V}/a.shp", a.statusTip())
    H.check("layer menu: ordinary path unchanged", b.toolTip() == "/tmp/Lô A/a.shp", b.toolTip())
    lyr = lots(V, "Keo")
    ifc.lyr = lyr
    d = FR.FindReplaceDialog(ifc)
    KEEP.append((d, ifc))
    H.check("find and replace: status is plain", d.status.textFormat() == Qt.TextFormat.PlainText)
    old = FR.apply
    FR.apply = lambda *_a, **_k: (1, [])
    d.changes = [1]
    d.apply()
    FR.apply = old
    shows("find and replace: result", lab_seen(d.status), f"Đã đổi 1 ô của “{V}”")
    shows("find and replace: result on the message bar", bar_seen(ifc.mb), f"Đã đổi 1 ô của “{V}”")
    fl = f"{V}:string(120)"
    ly2 = H.layer([fl, "STT:int"], [["", 1], ["b", 2]], name="Lo_thu")
    KEEP.append(ly2)
    s = SQ.SeqDialog(ifc, ly2)
    KEEP.append(s)
    s.c_dst.setEditText(V + "x")
    shows("lot numbers: field note", lab_seen(s.dst_note), f"Trường {V}x chưa có")
    ck = s.crit[0][0]
    for i in range(1, len(s.crit)):
        s.crit[i][0].setCurrentIndex(0)
    ck.setCurrentIndex(ck.findData(V))
    s.c_dst.setEditText("STT")
    s.e_pre.setText(V[:20])
    H.check("lot numbers: example is plain", s.fmt_note.textFormat() == Qt.TextFormat.PlainText)
    s.preview()
    shows("lot numbers: empty cells per field", lab_seen(s.stats), f"{V} trống: 1")
    H.check("lot numbers: the count is still bold", "sẽ đổi <b>" in s.stats.text(), s.stats.text())
    KEEP.append(D9)


def t_hub():
    """Commands of the hub that name the layer, a field or a template on the message bar."""
    from tindong.ui import crs_auto as A
    from tindong.ui import photos_ui as PU
    from tindong.ui import stats_export as SE
    from tindong.ui.hub import Hub

    ifc = fresh()
    lyr = lots(V)
    ifc.lyr = lyr
    h = Hub(ifc)
    KEEP.append((h, ifc))
    lyr.setCustomProperty(A.P_OLD, lyr.crs().toWkt())
    for name, fn, want in (
            ("outline", lambda: h.autostyle([lyr]), f"Đã tô: {V} — "),
            ("colour by itself", lambda: h.thematic_auto([lyr]), f"Đã tô “{V}”"),
            ("colour by field", lambda: h.thematic_field(lyr, "LO"), f"Đã tô “{V}” theo LO, 2 nhóm."),
            ("fill style", lambda: h.thematic_style(lyr, "fill"), f"Đã tô “{V}” theo LO"),
            ("no labels to save", lambda: h.labels_save_tpl(lyr), f"Lớp “{V}” chưa có nhãn"),
            ("file's own CRS", lambda: h.crs_restore_layer(lyr), f"“{V}”: đã trả hệ tọa độ gốc")):
        ifc.mb.clearWidgets()
        fn()
        shows(f"hub: {name}", bar_seen(ifc.mb), want)
    typed = H.layer(["LO:string(10)", "LDLR:string(20)"], [(str(i), ("RTG", "TXB", "DT1")[i % 3]) for i in range(12)], name=V)
    KEEP.append(typed)
    ifc.mb.clearWidgets()
    h.thematic_auto([typed])
    shows("hub: colour by itself, land types", bar_seen(ifc.mb), f"Đã tô “{V}” theo ")
    h.labels_quick(lyr)
    ifc.mb.clearWidgets()
    h.labels_save_tpl(lyr, "Mẫu <b>1</b> & 2")
    shows("hub: template saved", bar_seen(ifc.mb), "Đã lưu mẫu nhãn “Mẫu <b>1</b> & 2”.")
    old, folder = SE.export_stats, os.path.join(H.W, V.split("/")[0] + ">")
    try:
        SE.export_stats = lambda *_a: folder
        ifc.mb.clearWidgets()
        h.export_stats(lyr)
        shows("hub: statistics file", bar_seen(ifc.mb), folder)

        def fail(*_a):
            raise ValueError(V)
        SE.export_stats = fail
        shows("hub: statistics failed", box_seen(lambda: h.export_stats(lyr)), f"Không lập được thống kê: {V}")
    finally:
        SE.export_stats = old
    pic = H.layer(["ten_anh:string(20)", "duong_dan:string(20)", "thoi_gian:string(20)", "lo:string(20)", "xa:string(20)",
                   "huong:double", "ghi_chu:string(20)"], [], name="Anh", crs="EPSG:4326", kind="Point")
    KEEP.append(pic)
    os.makedirs(folder, exist_ok=True)
    ifc.mb.clearWidgets()
    PU.export_kmz(ifc, pic, os.path.join(folder, "a.kmz"))
    shows("photos: KMZ file", bar_seen(ifc.mb), os.path.join(folder, "a.kmz"))
    ifc.mb.clearWidgets()
    PU.export_album(ifc, pic, os.path.join(folder, "al"))
    shows("photos: album file", bar_seen(ifc.mb), os.path.join(folder, "al", "index.html"))


def t_english():
    """The same texts after translation: the value stays as written and the words around it are still translated."""
    from tindong.ui import attr_brush_dock as B
    from tindong.ui import crs_auto as A
    from tindong.ui import find_all_dock as F
    from tindong.ui import labels_dialog as LD
    from tindong.ui import pack_dialog as PD
    from tindong.ui import snap_ui as U

    I18N.set_lang("en")
    try:
        ifc = fresh()
        lyr = lots(V, "Lo17")
        ifc.lyr = lyr
        d = LD.LabelsDialog(ifc, lyr)
        d.show()
        H.pump(0.05)
        shows("en labels", QLabel.text(d.info).replace("&lt;", "<").replace("&gt;", ">"), f"Layer “{V}”")
        H.check("en labels: escaped in the source", "&lt;img" in QLabel.text(d.info), QLabel.text(d.info))
        f = F.FindAllDock(ifc)
        f.ed.setText("Lo17")
        f.search()
        f.select_all()
        shows("en find", QLabel.text(f.status), f"of “{V}”")
        b = B.AttrBrushDock(ifc)
        b._set_pending({}, "", f"Trường {V}: sai")
        shows("en brush", QLabel.text(b.status))
        p = PD.PackDialog(ifc, lyr)
        p.cb_seq.setChecked(True)
        p.cb_next.setChecked(True)
        PD._td_QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.question(a[0], a[1], I18N.tr(a[2]), *a[3:]))
        shows("en pack question", box_seen(p.run), f"“{V}”")
        U.SnapManager(ifc).only_this(lyr)
        shows("en snapping", bar_seen(ifc.mb), f"“{V}”")
        H.check("en snapping: translated", "Chỉ bắt" not in bar_seen(ifc.mb), bar_seen(ifc.mb))
        ifc.mb.clearWidgets()
        A.CrsAuto(ifc).notify([{"id": "x", "name": V, "old": "cũ", "new": "USER:1", "desc": V, "note": "n", "reason": "la",
                                "shift": None}])
        shows("en CRS message", bar_seen(ifc.mb), f"“{V}”")
        shows("en CRS tooltip", seen(ifc.mb.currentItem().toolTip()), f"{V}: ")
        KEEP.extend([d, f, b, p, ifc])
    finally:
        I18N.set_lang("vi")


# ------------------------------------------------------------------------------------------------ 50: jump points
LAT, LON, TXT = 21.0345, 105.8512, "21.0345 105.8512"


def last(lyr):
    """(chuoi, vi_do, kinh_do, x, y) of the last point as stored in the file."""
    lyr.dataProvider().reloadData()
    fs = list(lyr.getFeatures())
    f = fs[-1]
    p = f.geometry().asPoint()
    return [f["chuoi"], f["vi_do"], f["kinh_do"], round(p.x(), 5), round(p.y(), 5)]


def save_as(lyr, crs):
    """Like “Make Permanent”: writes a GeoPackage and points the same layer at it (the layer keeps its properties)."""
    path = os.path.join(H.W, f"nhay_{len(KEEP)}.gpkg")
    o = QgsVectorFileWriter.SaveVectorOptions()
    o.driverName = "GPKG"
    o.ct = QgsCoordinateTransform(lyr.crs(), QgsCoordinateReferenceSystem(crs), PRJ)
    r = QgsVectorFileWriter.writeAsVectorFormatV3(lyr, path, PRJ.transformContext(), o)
    lyr.setDataSource(path, lyr.name(), "ogr")
    H.check(f"50 saved as GeoPackage {crs}", r[0] == QgsVectorFileWriter.WriterError.NoError and lyr.isValid() and
            lyr.fields().names()[0] == "fid" and lyr.customProperty("tindong/coord") == "jump", r)


def adders(ifc):
    from tindong.ui import coord_tools as CO
    from tindong.ui import quickbar as Q

    qb = Q.QuickBar(ifc, None)
    qb.last_point = (LAT, LON, TXT)
    d = CO.JumpDialog(ifc)
    KEEP.append((qb, d, ifc))

    def by_dialog():
        d.ed.setText(TXT)
        d.go(True)
    return (("quick bar", qb.add_last_point), ("dialog", by_dialog))


def jump_layers():
    return [x for x in PRJ.mapLayers().values() if x.customProperty("tindong/coord") == "jump"]


def t_jump():
    want = [TXT, LAT, LON, LON, LAT]
    for k in (0, 1):
        ifc = fresh()
        who, add = adders(ifc)[k]
        add()
        js = jump_layers()
        H.check(f"50 {who}: new layer, right columns", len(js) == 1 and last(js[0]) == want, js and last(js[0]))
        if k == 0:
            H.check("50 quick bar: says it was added", "Đã thêm điểm vào lớp “Điểm nhảy tới”." in bar_seen(ifc.mb))
        ifc.mb.clearWidgets()
        # the copy saved as a file
        lyr = js[0]
        KEEP.append(lyr)
        save_as(lyr, "EPSG:4326")
        add()
        H.check(f"50 {who}: saved copy gets the right columns", lyr.featureCount() == 2 and last(lyr) == want, last(lyr))
        H.check(f"50 {who}: still one layer", len(jump_layers()) == 1)
        lyr.setSubsetString("")
        # a copy saved in another coordinate system
        ifc = fresh()
        who, add = adders(ifc)[k]
        add()
        lyr = jump_layers()[0]
        KEEP.append(lyr)
        save_as(lyr, "EPSG:5899")
        x0, y0 = last(lyr)[3:]
        add()
        g = last(lyr)
        H.check(f"50 {who}: copy in VN-2000, right place", lyr.featureCount() == 2 and g[:3] == want[:3] and
                abs(g[3] - x0) < 0.01 and abs(g[4] - y0) < 0.01, (g, x0, y0))
        # the user removed / replaced the columns: a layer of other data is left alone
        ifc = fresh()
        who, add = adders(ifc)[k]
        other = H.layer(["TEN:string(50)", "GHI_CHU:string(50)", "SO:double"], [["a", "b", 1.0]], name="Khac",
                        crs="EPSG:4326", kind="Point")
        other.setCustomProperty("tindong/coord", "jump")
        KEEP.append(other)
        add()
        js = [x for x in jump_layers() if x.id() != other.id()]
        H.check(f"50 {who}: other data untouched, own layer made", other.featureCount() == 1 and len(js) == 1 and
                last(js[0]) == want, (other.featureCount(), len(js)))
        # a layer that cannot be written: say so
        ifc = fresh()
        who, add = adders(ifc)[k]
        csv = os.path.join(H.W, f"nhay_{k}.csv")
        with open(csv, "w", encoding="utf-8") as fh:
            fh.write("chuoi,vi_do,kinh_do\na,21.0,105.0\n")
        ro = QgsVectorLayer(f"file://{csv}?type=csv&xField=kinh_do&yField=vi_do&crs=EPSG:4326&detectTypes=yes",
                            "Chỉ đọc & <b>", "delimitedtext")
        ro.setCustomProperty("tindong/coord", "jump")
        PRJ.addMapLayer(ro)
        KEEP.append(ro)
        H.check("50 read-only layer opens", ro.isValid() and ro.featureCount() == 1)
        ifc.mb.clearWidgets()
        add()
        t = bar_seen(ifc.mb)
        H.check(f"50 {who}: says the point was not added", "Chưa thêm được điểm vào lớp “Chỉ đọc & <b>”" in t, t)
    # a virtual field put before nothing: the point still goes in
    ifc = fresh()
    who, add = adders(ifc)[0]
    add()
    lyr = jump_layers()[0]
    KEEP.append(lyr)
    from qgis.core import QgsField

    from tindong.compat import T_INT

    lyr.addExpressionField("1", QgsField("ao", T_INT))
    add()
    H.check("50 a virtual field does no harm", lyr.featureCount() == 2 and last(lyr) == want, last(lyr))
    # the quick bar set to “add to the layer” when it goes to a coordinate
    old = S.opt("qb_pin")
    S.set_opt("qb_pin", "layer")
    ifc = fresh()
    csv = os.path.join(H.W, "nhay_0.csv")
    ro = QgsVectorLayer(f"file://{csv}?type=csv&xField=kinh_do&yField=vi_do&crs=EPSG:4326&detectTypes=yes", "Chỉ đọc",
                        "delimitedtext")
    ro.setCustomProperty("tindong/coord", "jump")
    PRJ.addMapLayer(ro)
    adders(ifc)
    qb = KEEP[-1][0]
    qb.g_sys.setCurrentIndex(max(0, qb.g_sys.findData("auto")))
    qb.g_x.setText(TXT)
    qb.goto()
    S.set_opt("qb_pin", old)
    H.check("50 go to + add: says it was not added", "Chưa thêm được điểm" in bar_seen(ifc.mb), bar_seen(ifc.mb))


for name, fn in (("helper", t_helper), ("pointer", t_pointer), ("coord", t_coord), ("brush", t_brush), ("crs", t_crs),
                 ("labels", t_labels), ("pack", t_pack), ("snap", t_snap), ("filter", t_filter), ("ident", t_ident),
                 ("find", t_find), ("unicode", t_unicode), ("suggest", t_suggest), ("others", t_others), ("hub", t_hub),
                 ("english", t_english),
                 ("jump", t_jump)):
    H.run(name, fn)
H.done()
