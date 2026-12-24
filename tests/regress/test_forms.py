"""Form suggestions when many lots are edited at once (fill, undo, OK), tooltips made from data, and the safe fixes of
the layer check (area unit, duplicate lots, spaces)."""
import _head as H
from qgis.core import QgsEditorWidgetSetup, QgsFeature, QgsGeometry, QgsProject
from qgis.gui import QgsAttributeEditorContext, QgsAttributeForm, QgsGui
from qgis.PyQt.QtWidgets import QLabel, QMenu, QToolButton
from tindong.core import form_suggest as FS
from tindong.core import qa as Q
from tindong.ui import form_assist as FA
from tindong.ui import qa_dock as QD

QgsGui.editorWidgetRegistry().initEditors()
IMG = '<img src="//may-la/s/a.png">'
F1 = ["TK:string(40)", "KHOANH:string(40)", "LO:string(10)", "DTICH:double", "GHICHU:string(100)"]
# lot 1 has everything; the others have gaps written as NULL, "" and 0
R1 = [["12", "3", "1", 5.25, "a"], ["", None, "2", None, None], [None, "3", "3", 0.0, ""], ["12", "", "4", 1.42, "b"],
      ["7", None, "5", None, "c"], ["7", None, "6", None, "d"]]


def null(v):
    return v is None or (hasattr(v, "isNull") and v.isNull())


def dump(lyr):
    """Attributes by fid; NULL, "" and 0 stay three different things."""
    return {f.id(): [None if null(v) else v for v in f.attributes()] for f in lyr.getFeatures()}


def boxes(name, fields, items, crs="EPSG:5899"):
    """Polygon layer: one rectangle per (x from, x to, attributes), x counted in lots of H.layer()."""
    lyr = H.layer(fields, [], name=name, crs=crs)
    fs = []
    for a, b, attrs in items:
        x0, x1 = 431000 + a * 200 - 10, 431000 + b * 200 - 40
        f = QgsFeature(lyr.fields())
        f.setGeometry(QgsGeometry.fromWkt(f"POLYGON(({x0} 2329990,{x1} 2329990,{x1} 2330100,{x0} 2330100,{x0} 2329990))"))
        f.setAttributes(list(attrs))
        fs.append(f)
    lyr.dataProvider().addFeatures(fs)
    lyr.updateExtents()
    return lyr


def open_form(lyr, mode="multi", fid=None):
    if not lyr.isEditable():
        lyr.startEditing()
    form = QgsAttributeForm(lyr, lyr.getFeature(fid) if fid else next(lyr.getFeatures()), QgsAttributeEditorContext(), None)
    form.setMode(FA.MODES[mode])
    form.show()
    mgr = FA.FormAssist(None, None)
    mgr.running = True
    h = mgr.attach(form)
    H.pump()
    h._test_keep = mgr
    return form, h


def fresh(*layers):
    FS.drop()
    QgsProject.instance().removeAllMapLayers()
    H.pump()


def start(rows=R1, ranh=((0, 4, ["99", "8"]), (4, 6, ["99", "9"])), sel=5):
    """Six lots; an open compartment layer says TK = 99 everywhere (a common value), KHOANH = 8 / 9 (a value per lot)."""
    fresh()
    boxes("Ranh_khoanh", ["TIEUKHU:string(40)", "KHOANH:string(40)"], ranh)
    lyr = H.layer(F1, rows)
    fids = sorted(f.id() for f in lyr.getFeatures())
    lyr.selectByIds(fids[:sel])
    form, h = open_form(lyr)
    return lyr, form, h, fids


def with_cells(d, fids, cells):
    out = {k: list(v) for k, v in d.items()}
    for (lot, col), v in cells.items():
        out[fids[lot - 1]][col] = v
    return out


FILLED = {(2, 0): "99", (3, 0): "99", (2, 1): "8", (4, 1): "8", (5, 1): "9", (2, 3): 1.35, (3, 3): 1.35, (5, 3): 1.35}


# ---------------------------------------------------------------- 8, 9: many lots
def fill_many():
    lyr, form, h, fids = start()
    d0, n0 = dump(lyr), lyr.undoStack().count()
    H.check("the button counts the fields with gaps", sorted(h._cert) == ["DTICH", "KHOANH", "TK"], h._cert)
    h.fill_certain()
    want = with_cells(d0, fids, FILLED)
    H.check("fill: only blank cells of the selected lots", dump(lyr) == want, dump(lyr))
    H.check("fill: one undo step", lyr.undoStack().count() == n0 + 1, lyr.undoStack().count() - n0)
    H.pump()
    H.check("fill: nothing left to fill", not h._cert, h._cert)
    form.save()
    H.check("OK after the fill writes nothing over the lots", dump(lyr) == want, dump(lyr))
    H.check("undo is offered", not h.undo_btn.isHidden())
    lyr.changeAttributeValue(fids[4], 3, 7.7)              # the person corrects one of the filled cells
    n1 = lyr.undoStack().count()
    h.undo_btn.click()
    back = with_cells(d0, fids, {(5, 3): 7.7})
    H.check("undo: every cell as before, the corrected one left alone", dump(lyr) == back, dump(lyr))
    H.check("undo: one undo step", lyr.undoStack().count() == n1 + 1, lyr.undoStack().count() - n1)
    form.save()
    H.check("OK after the undo writes nothing", dump(lyr) == back, dump(lyr))
    H.check("undo is no longer offered", h.undo_btn.isHidden())


def undo_twice():
    lyr, form, h, fids = start(sel=2)
    d0 = dump(lyr)
    h.fill_certain()
    lyr.selectByIds(fids[2:6])
    H.pump()
    h.fill_certain()
    H.check("two fills, two selections", dump(lyr) == with_cells(d0, fids, {**FILLED, (6, 1): "9", (6, 3): 1.35}), dump(lyr))
    h.undo_auto()
    H.check("one press undoes both", dump(lyr) == d0, dump(lyr))
    h.fill_certain()
    lyr.undoStack().undo()
    h.undo_auto()
    H.check("undo after Ctrl+Z changes nothing", dump(lyr) == d0, dump(lyr))
    form.save()
    H.check("… nor does OK", dump(lyr) == d0, dump(lyr))


def typed_value():
    lyr, form, h, fids = start()
    d0 = dump(lyr)
    form.changeAttribute("DTICH", 3.3)                     # typed for all lots, not applied yet
    h.fill_certain()
    H.check("a value typed on the form is not replaced", h.editor_for("DTICH").currentValue() == 3.3,
            h.editor_for("DTICH").currentValue())
    H.check("… nor filled behind it", all(dump(lyr)[f][3] == d0[f][3] for f in fids), dump(lyr))
    h.undo_auto()
    H.check("undo keeps the typed value", h.editor_for("DTICH").hasChanged() and
            h.editor_for("DTICH").currentValue() == 3.3)
    form.save()
    H.check("OK applies the typed value to all", [dump(lyr)[f][3] for f in fids] == [3.3] * 5 + [None], dump(lyr))


def common_only_where_found():
    lyr, form, h, fids = start(rows=[["", None, "1", 1.0, ""], ["", None, "2", 1.0, ""], ["", None, "3", 1.0, ""]],
                               ranh=((0, 2, ["99", "8"]),), sel=3)
    h.fill_certain()
    H.check("a lot outside the compartments stays blank", [dump(lyr)[f][:2] for f in fids] ==
            [["99", "8"], ["99", "8"], ["", None]], dump(lyr))


def click_one():
    """A single suggestion is an explicit “for all selected lots”; undo puts every lot back, before and after OK."""
    lyr, form, h, fids = start()
    d0 = dump(lyr)
    sug = next(s for s in h.A.suggestions("TK", h.ctx()) if s.per is None and s.value == "99")
    h.apply("TK", sug)
    H.check("click: undo is offered", not h.undo_btn.isHidden())
    h.undo_auto()
    form.save()
    H.check("click, undo, OK: nothing written", dump(lyr) == d0, dump(lyr))
    h.apply("TK", sug)
    form.save()
    H.check("click, OK: all selected lots", dump(lyr) == with_cells(d0, fids, {(k, 0): "99" for k in range(1, 6)}), dump(lyr))
    lyr.changeAttributeValue(fids[1], 0, "55")
    h.undo_auto()
    H.check("click, OK, undo: as before, the lot changed since left alone", dump(lyr) == with_cells(d0, fids, {(2, 0): "55"}),
            dump(lyr))
    form.save()
    H.check("… and OK writes nothing", dump(lyr) == with_cells(d0, fids, {(2, 0): "55"}), dump(lyr))
    lyr.changeAttributeValue(fids[1], 0, "")
    form.changeAttribute("TK", "gõ tay")
    h.apply("TK", sug)
    h.undo_auto()
    H.check("undo brings back what was typed before the click", h.editor_for("TK").currentValue() == "gõ tay",
            h.editor_for("TK").currentValue())
    h._show(["TK"])
    h.set_value("GHICHU", None)                            # “Để trống ô này”
    form.save()
    H.check("empty for all", all(dump(lyr)[f][4] is None for f in fids[:5]))
    h.undo_auto()
    H.check("empty for all, undo", dump(lyr) == d0, dump(lyr))


def click_per_lot():
    lyr, form, h, fids = start()
    d0 = dump(lyr)
    sug = next(s for s in h.A.suggestions("KHOANH", h.ctx()) if s.per)
    h.apply("KHOANH", sug)
    H.check("per-lot click: every selected lot", [dump(lyr)[f][1] for f in fids] == ["8", "8", "8", "8", "9", None], dump(lyr))
    form.save()
    h.undo_auto()
    H.check("per-lot click, undo", dump(lyr) == d0, dump(lyr))
    form.save()
    H.check("… and OK writes nothing", dump(lyr) == d0, dump(lyr))


def copy_neighbour():
    lyr, form, h, fids = start(sel=4)
    d0 = dump(lyr)
    h.copy_from({"TK": "41", "KHOANH": "42", "GHICHU": "x", "DTICH": 9.0}, {"vitri"})
    form.save()
    H.check("like a neighbour: all selected lots", all(dump(lyr)[f][:2] == ["41", "42"] for f in fids[:4]), dump(lyr))
    h.undo_auto()
    H.check("like a neighbour, undo", dump(lyr) == d0, dump(lyr))


def after_save():
    lyr, form, h, fids = start()
    h.fill_certain()
    lyr.commitChanges(False)
    d1 = dump(lyr)
    H.check("saved: undo is no longer offered (fids may have been renumbered)", h.undo_btn.isHidden())
    h.undo_auto()
    form.save()
    H.check("saved: nothing changes any more", dump(lyr) == d1, dump(lyr))


def many_lots():
    fresh()
    rows = [["1", "1", str(i), 5.25, ""] for i in range(200)]
    rows[7][3], rows[150][3], rows[199][3] = None, 0, None
    lyr = H.layer(F1, rows)
    lyr.selectAll()
    form, h = open_form(lyr)
    d0 = dump(lyr)
    fids = sorted(d0)
    h.fill_certain()
    H.check("200 lots: three gaps filled, 197 recorded areas kept",
            dump(lyr) == with_cells(d0, fids, {(8, 3): 1.35, (151, 3): 1.35, (200, 3): 1.35}),
            [f for f in fids if dump(lyr)[f] != d0[f]])
    h.undo_auto()
    H.check("200 lots: undo", dump(lyr) == d0)
    old, FA.MULTI_MAX = getattr(FA, "MULTI_MAX", None), 100
    try:
        h._ctx_cache = None
        h.fill_certain()
        H.check("more lots than are computed at once: said", "100" in h.status.toolTip(), h.status.toolTip())
        # a hint that does not fit is cut after it was translated: a cut text would stay Vietnamese
        from qgis.PyQt.QtWidgets import QLabel
        from tindong import i18n as I18N
        I18N.set_lang("en")
        try:
            h.say("Không có ô trống nào có gợi ý chắc chắn (chỉ xét 100 lô đầu trong vùng chọn)")
            got = QLabel.text(h.status)
            H.check("the hint is in the language of the user, also when cut", got.startswith("No ") and not
                    set(got) & set("ôắẵọợ"), got)
        finally:
            I18N.set_lang("vi")
    finally:
        FA.MULTI_MAX = old


def numbers():
    """Lot numbers in “Điền chắc chắn” for many lots: as before (only with a known compartment), numbered lots kept."""
    rows = [["99", "8", "1", 1.0, ""], ["", None, "", 1.0, ""], ["", None, None, 1.0, ""], ["99", "8", "7", 1.0, ""]]
    lyr, form, h, fids = start(rows=rows, ranh=((0, 4, ["99", "8"]),), sel=4)
    h.fill_certain()
    H.check("numbers follow the compartment filled at the same time", [dump(lyr)[f][:3] for f in fids] ==
            [["99", "8", "1"], ["99", "8", "8"], ["99", "8", "9"], ["99", "8", "7"]], dump(lyr))


def two_communes():
    """The blank lots of one selection may lie in different communes: the value of the lots around one of them must not
    go into the others."""
    fresh()
    lyr = H.layer(["XA:string(40)", "GHICHU:string(20)"], [])
    fs = []
    for x0, gap, xa in ((431000, 0, "Xã A"), (440000, 5, "Xã B")):       # 3 × 3 lots; those of B do not quite touch
        for k in range(9):
            x, y = x0 + k % 3 * (150 + gap), 2330000 + k // 3 * (90 + gap)
            f = QgsFeature(lyr.fields())
            f.setGeometry(QgsGeometry.fromWkt(f"POLYGON(({x} {y},{x + 150} {y},{x + 150} {y + 90},{x} {y + 90},{x} {y}))"))
            f.setAttributes([None if k == 4 else xa, ""])
            fs.append(f)
    lyr.dataProvider().addFeatures(fs)
    lyr.updateExtents()
    fids = sorted(dump(lyr))
    for name, sel in (("all lots", fids), ("the two blank lots", [fids[4], fids[13]])):
        lyr.selectByIds(sel)
        form, h = open_form(lyr)
        d0 = dump(lyr)
        h.fill_certain()
        H.check(f"{name} selected: commune of the lots around, not of lots elsewhere",
                dump(lyr) == with_cells(d0, fids, {(5, 0): "Xã A"}), [dump(lyr)[fids[k]][0] for k in (4, 13)])
        h.undo_auto()
        h.remove()


def no_number_without_place():
    rows = [["", None, None, 1.0, ""] for _ in range(4)]
    lyr, form, h, fids = start(rows=rows, ranh=((2, 4, ["99", "8"]),), sel=4)
    h.fill_certain()
    H.check("a lot whose compartment stays blank gets no number", [dump(lyr)[f][:3] for f in fids] ==
            [["", None, None]] * 2 + [["99", "8", "1"], ["99", "8", "2"]], dump(lyr))


def locked_fields():
    """A field that is hidden or read-only in the form: 1.0.3 never put a common value into it."""
    for how in ("hidden", "read-only"):
        fresh()
        boxes("Ranh_khoanh", ["TIEUKHU:string(40)", "KHOANH:string(40)"], ((0, 3, ["99", "8"]),))
        lyr = H.layer(F1, [["", "", "1", 1.0, ""], ["", "", "2", 1.0, ""]])
        i = lyr.fields().indexOf("TK")
        if how == "hidden":
            lyr.setEditorWidgetSetup(i, QgsEditorWidgetSetup("Hidden", {}))
        else:
            c = lyr.editFormConfig()
            c.setReadOnly(i, True)
            lyr.setEditFormConfig(c)
        lyr.selectAll()
        form, h = open_form(lyr)
        h.fill_certain()
        H.check(f"{how} field is not filled, the others are", [v[:2] for v in dump(lyr).values()] == [["", "8"]] * 2, dump(lyr))


# ---------------------------------------------------------------- one lot: as before
def one_lot():
    lyr, form0, h0, fids = start()
    h0.remove()
    form, h = open_form(lyr, "single", fids[1])
    d0 = dump(lyr)
    h.fill_certain()
    vals = {n: h.editor_for(n).currentValue() for n in ("TK", "KHOANH", "LO", "DTICH")}
    H.check("one lot: gaps filled on the form", vals == {"TK": "99", "KHOANH": "8", "LO": "2", "DTICH": 1.35}, vals)
    H.check("one lot: nothing written before OK", dump(lyr) == d0)
    h.undo_auto()
    H.check("one lot: undo", null(h.editor_for("DTICH").currentValue()) and h.editor_for("LO").currentValue() == "2")
    h.fill_certain()
    form.setFeature(lyr.getFeature(fids[0]))               # form view of the table: another lot is shown now
    h.undo_auto()
    H.check("undo does not write one lot's values into another", h.editor_for("DTICH").currentValue() == 5.25 and
            h.editor_for("TK").currentValue() == "12", h.editor_for("TK").currentValue())


# ---------------------------------------------------------------- 21, 54: tooltips made from data
def form_tips():
    rows = [["12", "3", "1", 5.25, "a"], ["", "", "2", None, ""], [IMG, IMG, "3", 1.0, ""]]
    lyr, form, h, fids = start(rows=rows, ranh=((0, 3, [IMG, IMG]),), sel=2)

    def tips():
        out = [("status", h.status), ("cert", h.cert_btn)] + list(h.buttons.items())
        return {n: QToolButton.toolTip(b) if isinstance(b, QToolButton) else QLabel.toolTip(b) for n, b in out}

    def clean(when):
        bad = {n: t for n, t in tips().items() if "<img" in t}
        H.check(f"form tooltips hold no tag from the data ({when})", not bad, bad)

    clean("offered")
    H.check("the value can still be read", "&lt;img" in tips()["cert"], tips()["cert"])
    h.fill_certain()
    clean("filled")
    h.apply("TK", next(s for s in h.A.suggestions("TK", h.ctx()) if s.per is None and "<img" in s.label))
    clean("clicked")
    H.check("status line shows plain text", "PlainText" in str(h.status.textFormat()) or
            int(getattr(h.status.textFormat(), "value", h.status.textFormat())) == 0, h.status.textFormat())
    h.remove()
    form1, h1 = open_form(lyr, "single", fids[1])
    m = QMenu()
    h1._fill_nb_menu(m)
    subs = [a.toolTip() for a in m.actions()]
    H.check("neighbour menu: values without tags", subs and not [t for t in subs if "<img" in t], subs)


def dock_tips():
    fresh()
    rows = [["Keo lai"] for _ in range(6)] + [[IMG]]
    lyr = H.layer(["LOAICAY:string(60)", "TRONG<b>x</b>:string(5)"], [r + [None] for r in rows])
    from tindong import settings as S

    S.json_put("qa_catalog", {"species": ["Keo lai"]})
    dock = QD.QADock(H.Iface())
    dock.set_layer(lyr)
    dock.run(wait=True)
    S.json_put("qa_catalog", {})
    tips, texts = [], []

    def walk(it):
        tips.append(it.toolTip(1))
        texts.append(it.text(1))
        for k in range(it.childCount()):
            walk(it.child(k))

    for k in range(dock.tree.topLevelItemCount()):
        walk(dock.tree.topLevelItem(k))
    H.check("the check reports the value", any("<img" in t for t in texts), texts)
    H.check("check results: tooltips hold no tag from the data", not [t for t in tips if "<img" in t or "<b>" in t],
            [t for t in tips if "<" in t])
    H.check("… and still show it", any("&lt;img" in t for t in tips))
    dock.report.skipped = [("A", f"lỗi khi chạy: {IMG}")]
    dock.show_report()
    H.check("check summary: no tag from an error text", "<img" not in dock.score.text(), dock.score.text())


# ---------------------------------------------------------------- 40: area in the unit of the column
def area_col(name, vals, kind="double", fix="area"):
    """(values after the fix, result, E05 left) for a column holding vals; every lot measures 1.35 ha."""
    fresh()
    lyr = H.layer([f"{name}:{kind}"], [[v] for v in vals])
    rep = Q.run(lyr)
    res = Q.apply_fixes(lyr, rep.issues, {fix})
    left = [i.fid for i in Q.run(lyr).issues if i.code == "E05"]
    return [None if null(f.attribute(0)) else f.attribute(0) for f in lyr.getFeatures()], res, left


def area_unit():
    got, res, left = area_col("DTICH", [1.35, 1.36, 2.9, None, 0.0])
    H.check("ha column: ha", got == [1.35, 1.36, 1.35, 1.35, 1.35] and not left, (got, left))
    got, res, left = area_col("DT", [13500.0, 13490.0, 12000.0, None, 13600.0])
    H.check("m² column: m², also in the empty cell", got == [13500.0, 13490.0, 13500.0, 13500.0, 13600.0] and not left,
            (got, left))
    got, res, left = area_col("Shape_Area", [13500, 9000, None], "integer")
    H.check("whole-number m² column", got == [13500, 13500, 13500] and not left, (got, left))
    got, res, left = area_col("DTICH", ["13500", "13400", "11000", ""], "string(20)")
    H.check("m² written as text", [float(x) for x in got] == [13500, 13400, 13500, 13500] and not left, (got, left))
    got, res, left = area_col("dientich_gis", [1.35, 1.35, 2.0])
    H.check("the reported field is the one that is written", got == [1.35, 1.35, 1.35] and not left, (got, left))
    for name, vals in (("DT", [13500.0, 13500.0, 1.35, 1.35, 2.0, None]), ("DT", [37.5, 37.5, 30.0, None]),
                       ("DTICH", [13500.0, 13500.0, 13500.0, 1.35, 9000.0])):
        got, res, left = area_col(name, vals)
        H.check(f"unit cannot be told, column left alone {vals}", got == vals and not res["fixed"].get("area") and
                res.get("area_unknown") == [name], (got, res))
    got, res, left = area_col("DTICH", [None, None])
    H.check("empty column: ha, as the check reports it", got == [1.35, 1.35], got)
    got, res, left = area_col("dientich_m2", [None, 0.0])
    H.check("empty column named m²: m²", got == [13500.0, 13500.0], got)
    got, res, left = area_col("dientich_m2", [13500.0, 13500.0, 1.35, 9000.0])
    H.check("a few hectares in a column named m²: m²", got == [13500.0, 13500.0, 1.35, 13500.0], got)
    fresh()
    lyr = H.layer(["Shape_Area:double"], [], crs="EPSG:4326")
    fs = []
    for k in range(3):
        x = 105.1 + k * 0.01
        f = QgsFeature(lyr.fields())
        f.setGeometry(QgsGeometry.fromWkt(f"POLYGON(({x} 21,{x + 0.001} 21,{x + 0.001} 21.001,{x} 21.001,{x} 21))"))
        f.setAttributes([1e-6])
        fs.append(f)
    lyr.dataProvider().addFeatures(fs)
    res = Q.apply_fixes(lyr, Q.run(lyr).issues, {"area"})
    H.check("square degrees are neither ha nor m²", [v[0] for v in dump(lyr).values()] == [1e-6] * 3 and
            res.get("area_unknown") == ["Shape_Area"], (dump(lyr), res))


def area_dock():
    fresh()
    lyr = H.layer(["DT:double"], [[13500.0], [1.35], [9000.0]])
    ifc = H.Iface()
    dock = QD.QADock(ifc)
    dock.set_layer(lyr)
    dock.run(wait=True)
    dock.fix(auto={"kinds": {"area"}, "snapshot": False})
    texts = [i.text() for i in ifc.mb.items()]
    H.check("the dock says why no area was written", any("DT" in t and "m²" in t for t in texts), texts)
    H.check("… and writes none", [v[0] for v in dump(lyr).values()] == [13500.0, 1.35, 9000.0], dump(lyr))


# ---------------------------------------------------------------- 41: duplicate lots
def move(lyr, fid, dx):
    g = QgsGeometry(lyr.getFeature(fid).geometry())
    g.translate(dx, 0)
    lyr.changeGeometry(fid, g)


def twins(n=2, others=2):
    """n lots on the same place, then others elsewhere."""
    fresh()
    lyr = H.layer(["LO:string(5)"], [[str(i)] for i in range(n + others)])
    fids = sorted(f.id() for f in lyr.getFeatures())
    lyr.startEditing()
    for k in range(1, n):
        move(lyr, fids[k], -200 * k)
    lyr.commitChanges(False)
    return lyr, fids


def duplicates():
    lyr, fids = twins()
    rep = Q.run(lyr)
    res = Q.apply_fixes(lyr, rep.issues, {"delete_dup"})
    H.check("duplicate: the second one goes", sorted(dump(lyr)) == [fids[0]] + fids[2:] and res["fixed"]["delete_dup"] == 1,
            (sorted(dump(lyr)), res))
    H.check("the deleted lot is named in the result", res["deleted"] == [fids[1]], res)
    lyr, fids = twins()
    rep = Q.run(lyr)
    move(lyr, fids[1], 5000)
    res = Q.apply_fixes(lyr, rep.issues, {"delete_dup"})
    H.check("redrawn since the check: kept", sorted(dump(lyr)) == fids and not res["fixed"].get("delete_dup") and
            [f for f, _w in res["skipped"]] == [fids[1]], (sorted(dump(lyr)), res))
    lyr, fids = twins()
    rep = Q.run(lyr)
    lyr.deleteFeature(fids[0])
    Q.apply_fixes(lyr, rep.issues, {"delete_dup"})
    H.check("its twin was deleted by hand: kept", sorted(dump(lyr)) == fids[1:], sorted(dump(lyr)))
    lyr, fids = twins(3)
    rep = Q.run(lyr)
    rep.issues.reverse()
    Q.apply_fixes(lyr, rep.issues, {"delete_dup"})
    H.check("three copies: one stays", sorted(dump(lyr)) == [fids[0]] + fids[3:], sorted(dump(lyr)))
    lyr, fids = twins(3)
    rep = Q.run(lyr)
    lyr.deleteFeature(fids[0])
    Q.apply_fixes(lyr, rep.issues, {"delete_dup"})
    H.check("three copies, the first deleted by hand: one stays", sorted(dump(lyr)) == [fids[1]] + fids[3:],
            sorted(dump(lyr)))


def stale_report():
    """A check that is cancelled or fails must not leave the previous report to be applied."""
    a, _fa = twins()
    b = H.layer(["LO:string(5)", "GHICHU:string(20)"], [["1", "x "], ["2", ""], ["3", ""]], name="Lop_B")
    dock = QD.QADock(H.Iface())
    dock.set_layer(a)
    dock.run(wait=True)
    H.check("report of layer A is there", any(i.fix == "delete_dup" for i in dock.report.issues))
    real = QD.QATask.run
    QD.QATask.run = lambda self: False
    try:
        dock.set_layer(b)
        dock.run(wait=True)
    finally:
        QD.QATask.run = real
    H.check("no report after a check that did not finish", dock.report is None and not dock.tree.topLevelItemCount())
    db = dump(b)
    dock.fix(auto={"kinds": {"delete_dup", "trim", "area"}, "snapshot": False})
    H.check("layer B is not touched by the report of layer A", dump(b) == db, dump(b))
    dock.set_layer(a)
    dock.run(wait=True)
    dock.set_layer(b)                                      # only chosen in the list, not checked
    dock.fix(auto={"kinds": {"delete_dup"}, "snapshot": False})
    H.check("a report is applied to its own layer", dump(b) == db and a.featureCount() == 3, (dump(b), a.featureCount()))
    H.check("the deleted lot leaves the list", not [i for i in dock.report.issues if i.fix == "delete_dup"])


def stale_area():
    fresh()
    lyr = H.layer(["DTICH:double"], [[1.35], [1.35], [9.0], [9.0]])
    rep = Q.run(lyr)
    fids = sorted(dump(lyr))
    lyr.startEditing()
    move(lyr, fids[2], 3000)
    res = Q.apply_fixes(lyr, rep.issues, {"area"})
    H.check("area: a lot redrawn since the check (or another lot under this fid) is kept",
            [v[0] for v in dump(lyr).values()] == [1.35, 1.35, 9.0, 1.35] and len(res["skipped"]) == 1, (dump(lyr), res))


BOW = "((0 0,100 100,100 0,0 100,0 0))"                # crosses itself: measured as 0, really two halves of 0.25 ha


def crossing():
    """Lots that cross themselves: no area measured from such a shape is written, no repair that the file would lose."""
    from qgis.core import QgsVectorFileWriter, QgsVectorLayer

    fresh()
    lyr = H.layer(["DTICH:double"], [[1.35], [1.35], [1.35], [9.0]], kind="MultiPolygon")
    fid = max(dump(lyr))
    lyr.dataProvider().changeGeometryValues({fid: QgsGeometry.fromWkt("MULTIPOLYGON(" + BOW + ")")})
    rep = Q.run(lyr)
    res = Q.apply_fixes(lyr, rep.issues, {"area"})
    H.check("area of a lot that crosses itself is kept, with the reason", dump(lyr)[fid] == [9.0] and
            any("tự cắt" in why for i, why in res["skipped"] if i == fid), (dump(lyr), res))
    res = Q.apply_fixes(lyr, Q.run(lyr).issues, {"area", "makevalid"})
    H.check("repaired and measured in one go", dump(lyr)[fid] == [0.5], (dump(lyr), res))
    lyr.rollBack()
    for kind, ok in (("Polygon", False), ("MultiPolygon", True)):
        mem = QgsVectorLayer(f"{kind}?crs=EPSG:5899&field=ten:string(20)", "lo", "memory")
        f = QgsFeature(mem.fields())
        f.setGeometry(QgsGeometry.fromWkt("POLYGON" + BOW if kind == "Polygon" else "MULTIPOLYGON(" + BOW + ")"))
        mem.dataProvider().addFeatures([f])
        o = QgsVectorFileWriter.SaveVectorOptions()
        o.driverName = "GPKG"
        p = f"{H.W}/cat_{kind}.gpkg"
        QgsVectorFileWriter.writeAsVectorFormatV3(mem, p, QgsProject.instance().transformContext(), o)
        lyr = QgsVectorLayer(p, "lo", "ogr")
        res = Q.apply_fixes(lyr, Q.run(lyr).issues, {"makevalid"})
        lyr.commitChanges()
        area = next(QgsVectorLayer(p, "lo", "ogr").getFeatures()).geometry().area()
        H.check(f"repair in a {kind} file: what is counted is what is saved",
                res["fixed"].get("makevalid", 0) == (1 if ok else 0) and (area == 5000) == ok and len(res["skipped"]) == (not ok),
                (res, area))
    # a file that takes lots of one part and of several (reported as Polygon): the repair is not refused
    from osgeo import ogr, osr
    sr = osr.SpatialReference()
    sr.ImportFromEPSG(5899)
    p = f"{H.W}/cat_lan.geojson"
    ds = ogr.GetDriverByName("GeoJSON").CreateDataSource(p)
    la = ds.CreateLayer("lo", sr, ogr.wkbUnknown)
    for wkt in ("POLYGON" + BOW, "MULTIPOLYGON(((900 0,1000 0,1000 100,900 0)),((1100 0,1200 0,1200 100,1100 0)))"):
        f = ogr.Feature(la.GetLayerDefn())
        f.SetGeometry(ogr.CreateGeometryFromWkt(wkt))
        la.CreateFeature(f)
    f = la = ds = None
    lyr = QgsVectorLayer(p, "lo", "ogr")
    res = Q.apply_fixes(lyr, Q.run(lyr).issues, {"makevalid"})
    lyr.commitChanges()
    got = [round(f.geometry().area()) for f in QgsVectorLayer(p, "lo", "ogr").getFeatures()]
    H.check("repair in a file with both kinds: saved whole", res["fixed"].get("makevalid", 0) == 1 and not res["skipped"] and
            got == [5000, 10000], (res, got))


def many_areas():
    """Lots read in blocks: every one is written once, in the right row."""
    import time

    fresh()
    n = 12000
    lyr = H.layer(["DTICH:double", "k:int"], [[1.35 if k % 3 else 9.0, k] for k in range(n)])
    rep = Q.run(lyr)
    t = time.time()
    res = Q.apply_fixes(lyr, rep.issues, {"area"})
    got = dump(lyr)
    H.check("12,000 lots: all areas right", all(v[0] == 1.35 for v in got.values()) and [v[1] for v in got.values()] ==
            list(range(n)), res["fixed"])
    print(f"       {res['fixed'].get('area')} areas in {time.time() - t:.1f} s")


# ---------------------------------------------------------------- 42: spaces
def spaces():
    fresh()
    f = ["LOAI:string(40)", "GHICHU:string(200)", "HOTEN:string(60)", "MA_X:string(30)"]
    note = "Dòng 1\n\tthụt vào\nDòng 3"
    ids = ["099099000001 ", "099099000002", "099099000003", "099099000004"]
    rows = [["Keo lai ", note, "Người  Thử ", ids[0]], ["Keo  tai  tượng", " " + note + "  hết\n", "Người Hai", ids[1]],
            ["Bạch đàn", "a\tb", " Ba", ids[2]], ["Quế", None, "", ids[3]]]
    lyr = H.layer(f, rows)
    rep = Q.run(lyr)
    n = sum(int(i.value) for i in rep.issues if i.code == "E08" and i.fix)
    res = Q.apply_fixes(lyr, rep.issues, {"trim"})
    d = list(dump(lyr).values())
    H.check("spaces cut", [r[0] for r in d] == ["Keo lai", "Keo tai tượng", "Bạch đàn", "Quế"], [r[0] for r in d])
    H.check("line breaks and tabs inside a note stay", [r[1] for r in d] == [note, note + " hết", "a\tb", None],
            [r[1] for r in d])
    H.check("personal data are not touched", [[r[2], r[3]] for r in d] == [r[2:] for r in rows], d)
    H.check("as many cells as reported", res["fixed"]["trim"] == n == 3, (res, n))
    H.check("a new check reports none of them", not [i.msg for i in Q.run(lyr).issues if i.code == "E08" and i.fix])

    fresh()
    lyr = H.layer(f[:2], [["Keo lai ", "x"], ["Quế ", "y \n z"], ["Sa  mộc", "k "]])
    fids = sorted(dump(lyr))
    rep = Q.run(lyr, fids=fids[:1])                        # only the selected lot was checked
    Q.apply_fixes(lyr, rep.issues, {"trim"})
    H.check("only the checked lots", list(dump(lyr).values()) == [["Keo lai", "x"], ["Quế ", "y \n z"], ["Sa  mộc", "k "]],
            dump(lyr))
    rep = Q.run(lyr)
    rep.issues = [i for i in rep.issues if "GHICHU" not in i.msg]      # “Bỏ qua” for that field
    Q.apply_fixes(lyr, rep.issues, {"trim"})
    H.check("only the reported fields", list(dump(lyr).values()) == [["Keo lai", "x"], ["Quế", "y \n z"], ["Sa mộc", "k "]],
            dump(lyr))


for fn in (fill_many, undo_twice, typed_value, common_only_where_found, click_one, click_per_lot, copy_neighbour, after_save,
           many_lots, numbers, two_communes, no_number_without_place, locked_fields, one_lot, form_tips, dock_tips, area_unit,
           area_dock, duplicates, stale_report, stale_area, crossing, many_areas,
           spaces):
    print(fn.__name__)
    H.run(fn.__name__, fn)
H.done()
