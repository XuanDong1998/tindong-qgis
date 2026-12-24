"""Field manager: renaming, converting and exporting lose nothing silently, exporting never harms a file that is already
there, a missing backup or unsaved edits are asked about, names from the data never become HTML."""
import json
import os
import shutil
import sqlite3
import time

os.environ["TZ"] = "Asia/Ho_Chi_Minh"          # not UTC: a local time saved in UTC would come back 7 hours early
if hasattr(time, "tzset"):
    time.tzset()
import _head as H
from osgeo import gdal, ogr
from qgis.core import QgsFeature, QgsGeometry, QgsProject, QgsVectorLayer, QgsVectorLayerJoinInfo
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QLabel, QMessageBox
from tindong.core import edit_guard as EG
from tindong.core import field_rewrite as FR
from tindong.core import fieldops as FO
from tindong.ui import edit_guard_ui as EGU
from tindong.ui import field_backups as FB
from tindong.ui import field_manager as FM

gdal.UseExceptions()
P = QgsProject.instance()
BIG = 123456789012345678                       # 18 digits; as a float it becomes …680
IMG = "<img src='file://may-khong-co/s/a.png'>"
IFACE = H.Iface()
ASKED = []                                     # (text, default button) of every question
ANSWER = [QMessageBox.StandardButton.Yes]


def _question(_parent, _title, text, *a, **_k):
    ASKED.append((text, a[1] if len(a) > 1 else None))
    return ANSWER[0]


QMessageBox.question = staticmethod(_question)


def gpkg(path, table="lo", fields=(), rows=(), geom=ogr.wkbPoint, driver="GPKG"):
    """Data file made with GDAL: fields (name, OGR type, subtype[, width, decimals]), rows of values (GDAL's spelling)."""
    drv = ogr.GetDriverByName(driver)
    ds = gdal.OpenEx(path, gdal.OF_VECTOR | gdal.OF_UPDATE) if os.path.exists(path) else drv.CreateDataSource(path)
    lyr = ds.CreateLayer(table, None, geom)
    for n, t, st, *size in fields:
        d = ogr.FieldDefn(n, t)
        if size:
            d.SetWidth(size[0])
            d.SetPrecision(size[1])
        if st:
            d.SetSubType(st)
        lyr.CreateField(d)
    for i, r in enumerate(rows):
        f = ogr.Feature(lyr.GetLayerDefn())
        if geom != ogr.wkbNone:
            f.SetGeometry(ogr.CreateGeometryFromWkt(f"POINT({431000 + i} 2330000)"))
        for (n, t, *_x), v in zip(fields, r):
            if v is None:
                continue
            if t == ogr.OFTBinary:
                f.SetFieldBinaryFromHexString(n, v)
            else:
                f.SetField(n, v)
        lyr.CreateFeature(f)
    f = lyr = ds = None
    return path


ALL = (("Ngay_do", ogr.OFTDateTime, 0), ("Gio", ogr.OFTTime, 0), ("Ma", ogr.OFTInteger64, 0), ("Anh", ogr.OFTBinary, 0),
       ("Kem", ogr.OFTString, ogr.OFSTJSON), ("Ten", ogr.OFTString, 0), ("Ds", ogr.OFTString, ogr.OFSTJSON))
ROW = ("2024/01/02 13:14:15.250", "13:14:15", BIG, "61FF10", '{"a": [1, "Đắk"]}', "", '[1, "b"]')


def sql(path, q):
    c = sqlite3.connect(path)
    try:
        return c.execute(q).fetchall()
    finally:
        c.close()


def plain(v):
    """Value for comparing: wall-clock text for dates and times, Python values for the rest."""
    if hasattr(v, "toPyDateTime"):
        return v.toString("yyyy-MM-dd HH:mm:ss.zzz")
    if hasattr(v, "toPyTime"):
        return v.toString("HH:mm:ss.zzz")
    if hasattr(v, "toPyDate"):
        return v.toString("yyyy-MM-dd")
    if hasattr(v, "toBase64"):
        return None if v.isNull() else bytes(v)
    return None if FO._blank(v) and v != "" else v


def rows(lyr):
    return [{n: plain(f[n]) for n in lyr.fields().names() if n != "fid"} for f in lyr.getFeatures()]


def typ(lyr, name):
    f = lyr.fields().field(name)
    return (int(getattr(f.type(), "value", f.type())), int(getattr(f.subType(), "value", f.subType())), f.length(),
            f.precision())


def opened(path, table=""):
    lyr = QgsVectorLayer(path + (f"|layername={table}" if table else ""), table or "lop", "ogr")
    if not lyr.isValid():
        raise RuntimeError("cannot open " + path)
    return lyr


def renamed(lyr, how):
    sp = FO.specs_of(lyr)
    for s in sp:
        if s.orig != "fid":
            s.name = how(s.orig)
    return sp


def folder(name):
    d = os.path.join(H.W, name)
    os.makedirs(d)
    return d


# ---------------------------------------------------------------- #13 exact type and value
def t_rename_gpkg():
    p = gpkg(os.path.join(folder("r1"), "lo.gpkg"), fields=ALL, rows=[ROW, (None,) * 6])
    v = opened(p)
    before, types = rows(v), {n: typ(v, n) for n in v.fields().names()}
    r = FO.apply(v, renamed(v, str.swapcase))
    c = FO.commit(v, backup=False)
    H.check("rename by letter case is applied and saved", r["ok"] and c["ok"], (r["errors"], c["errors"]))
    v = opened(p)
    after = rows(v)
    for n, old in before[0].items():
        new = n.swapcase()
        H.check(f"rename keeps the value of {n}", new in after[0] and after[0][new] == old and
                type(after[0][new]) is type(old), (old, after[0].get(new)))
        H.check(f"rename keeps the type of {n}", new in after[0] and typ(v, new) == types[n], types[n])
    H.check("rename keeps empty cells empty", all(x is None for x in after[1].values()), after[1])


def t_binary_nul():
    """QGIS 3 cannot store a binary value that starts with a zero byte in a field added in place."""
    p = gpkg(os.path.join(folder("r2"), "lo.gpkg"), fields=ALL[3:4], rows=[("00FF10",)])
    v = opened(p)
    r = FO.apply(v, renamed(v, str.lower))
    if r["ok"]:
        FO.commit(v, backup=False)
    got = [x for row in rows(opened(p)) for x in row.values()]
    H.check("binary value that starts with a zero byte is never lost", got == [b"\x00\xff\x10"], (got, r["errors"]))


def t_rename_shp():
    from tindong.compat import T_DBL, T_INT, T_LL, T_STR
    from qgis.core import QgsField, QgsFields

    d = folder("r3")
    flds = QgsFields()
    for f in (QgsField("Ma", T_LL, "Integer64", 18), QgsField("So", T_INT, "Integer", 9), QgsField("Dt", T_DBL, "Real", 12, 3),
              QgsField("Ten", T_STR, "String", 40), QgsField("Dai", T_DBL, "Real", 23, 15)):
        flds.append(f)
    mem = QgsVectorLayer("Point?crs=EPSG:5899", "m", "memory")
    mem.dataProvider().addAttributes(list(flds))
    mem.updateFields()
    f = QgsFeature(mem.fields())
    f.setGeometry(QgsGeometry.fromWkt("POINT(431000 2330000)"))
    f.setAttributes([BIG, 123456789, 1234.567, "Đắk", 431000.123456789])
    mem.dataProvider().addFeatures([f])
    p = os.path.join(d, "a.shp")
    r = FO.export_copy(mem, FO.specs_of(mem), p, "ESRI Shapefile", "a")
    v = opened(p)
    want = {"Ma": BIG, "So": 123456789, "Dt": 1234.567, "Ten": "Đắk", "Dai": 431000.123456789}
    H.check("export to Shapefile: values", r["n"] == 1 and rows(v) == [want], rows(v))
    H.check("export to Shapefile: large integer stays an integer", typ(v, "Ma")[0] == 4 and typ(v, "Ma")[2] == 18, typ(v, "Ma"))
    q = os.path.join(d, "b.shp")
    FO.export_copy(v, FO.specs_of(v), q, "ESRI Shapefile", "b")
    w = opened(q)
    H.check("Shapefile → Shapefile: types, lengths, decimals", all(typ(w, n) == typ(v, n) for n in want),
            [(n, typ(v, n), typ(w, n)) for n in want])
    H.check("Shapefile → Shapefile: values", rows(w) == [want], rows(w))
    types = {n: typ(w, n) for n in want}
    a = FO.apply(w, renamed(w, str.upper))
    c = FO.commit(w, backup=False)
    w = opened(q)
    got = rows(w)[0]
    H.check("Shapefile rename by case: values", a["ok"] and c["ok"] and all(got[n.upper()] == x for n, x in want.items()),
            (a["errors"], c["errors"], got))
    H.check("Shapefile rename by case: types", all(typ(w, n.upper()) == types[n] for n in ("Ma", "So", "Dt", "Ten")),
            [(n, types[n], typ(w, n.upper())) for n in types])


def t_rename_geojson():
    p = os.path.join(folder("r4"), "a.geojson")
    props = {"Sl": ["a", "b"], "Il": [1, 2], "Js": {"k": [1]}, "Gio": "03:04:05", "Dt": "2024-01-02T03:04:05"}
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"type": "FeatureCollection", "name": "a", "features": [
            {"type": "Feature", "properties": props, "geometry": {"type": "Point", "coordinates": [105, 21]}}]}, fh)
    v = opened(p)
    r = FO.apply(v, renamed(v, str.upper))
    c = FO.commit(v, backup=False)
    del v
    with open(p, encoding="utf-8") as fh:
        got = json.load(fh)["features"][0]["properties"]
    H.check("GeoJSON rename by case keeps lists, JSON, time", got == {k.upper(): x for k, x in props.items()},
            (r["errors"], c["errors"], got))


def t_export_types():
    p = gpkg(os.path.join(folder("e1"), "lo.gpkg"), fields=ALL, rows=[ROW, (None,) * 6])
    v = opened(p)
    q = os.path.join(H.W, "e1", "ban.gpkg")
    r = FO.export_copy(v, renamed(v, lambda n: n + "_2"), q, "GPKG", "ban")
    w = opened(q)
    old, new = rows(v), rows(w)
    H.check("export GeoPackage: every row", r["n"] == 2 and len(new) == 2, r)
    for n, x in old[0].items():
        H.check(f"export keeps the value of {n}", new[0].get(n + "_2") == x and type(new[0].get(n + "_2")) is type(x),
                (x, new[0].get(n + "_2")))
        H.check(f"export keeps the type of {n}", typ(w, n + "_2") == typ(v, n), (typ(v, n), typ(w, n + "_2")))
    H.check("export: date-time in the file has no other time zone", sql(q, "SELECT Ngay_do_2 FROM ban")[0][0] ==
            "2024-01-02T13:14:15.250", sql(q, "SELECT Ngay_do_2 FROM ban"))
    H.check("export: nothing counted as lost", not any(r["conv"].values()), r["conv"])
    # Shapefile has no such types: text that still holds everything; a picture cannot be kept and is counted
    q = os.path.join(H.W, "e1", "ban.shp")
    r = FO.export_copy(v, FO.specs_of(v), q, "ESRI Shapefile", "ban")
    got = rows(opened(q))[0]
    H.check("export Shapefile: date-time keeps its time", "13:14:15" in str(got["Ngay_do"]), got)
    H.check("export Shapefile: time, JSON, list", got["Gio"][:8] == "13:14:15" and json.loads(got["Kem"]) == {"a": [1, "Đắk"]}
            and json.loads(got["Ds"]) == [1, "b"], got)
    H.check("export Shapefile: large integer", got["Ma"] == BIG, got["Ma"])
    H.check("export Shapefile: the picture is counted as not converted", r["conv"]["failed"] == 1, r["conv"])


def t_convert():
    from qgis.PyQt.QtCore import QByteArray, QDate, QDateTime, QTime

    dt = QDateTime(QDate(2024, 1, 2), QTime(13, 14, 15))
    for v, k, a, want in ((BIG, "int64", (), (BIG, "")), (str(BIG), "int64", (), (BIG, "")),
                          (f"{BIG},4", "int64", (), (BIG, "rounded")), (-BIG, "int64", (), (-BIG, "")),
                          (BIG, "text", (), (str(BIG), "")), (BIG, "int", (), (None, "failed")),
                          ("-2147483648", "int", (), (-2 ** 31, "")), (-2 ** 31 - 1, "int", (), (None, "failed")),
                          (BIG, "real", (), (float(BIG), "rounded")), (2 ** 53, "real", (), (float(2 ** 53), "")),
                          ("1.234,5", "real", (), (1234.5, "")), ("12,5", "int", (), (12, "rounded")),
                          (2.5, "int", (), (2, "rounded")),
                          ("1.234,56", "real", (0, 1), (1234.6, "rounded")), (7, "real", (0, 2), (7.0, "")),
                          (BIG, "real", (0, 2), (float(BIG), "rounded")),
                          (True, "int", (), (1, "")),
                          ("abc", "int", (), (None, "failed")), ("1e999999999", "int64", (), (None, "failed")),
                          (float("nan"), "int", (), (None, "failed")),
                          (dt, "date", (), (QDate(2024, 1, 2), "truncated")),
                          (QDateTime(QDate(2024, 1, 2), QTime(0, 0)), "date", (), (QDate(2024, 1, 2), "")),
                          ("2024-01-02 10:20", "date", (), (QDate(2024, 1, 2), "truncated")),
                          ("2024-01-02T00:00:00", "date", (), (QDate(2024, 1, 2), "")),
                          ("2/1/2024", "date", (), (QDate(2024, 1, 2), "")),
                          (dt, "text", (), ("02/01/2024 13:14:15", "")), (QDate(2024, 1, 2), "text", (), ("02/01/2024", "")),
                          (QTime(3, 4, 5), "text", (), ("03:04:05", "")), ({"a": [1]}, "text", (), ('{"a": [1]}', "")),
                          (QByteArray(b"ab"), "text", (), (None, "failed")), ("Lô 12", "text", (3,), ("Lô ", "truncated"))):
        got = FO.convert(v, k, *a)
        H.check(f"convert {str(v)[:30]!r} → {k}", got == want and type(got[0]) is type(want[0]), got)


def t_retype():
    """A type change the user asks for: the lost time of day is counted and shown before anything is written."""
    p = gpkg(os.path.join(folder("t1"), "lo.gpkg"), fields=ALL, rows=[ROW, ROW])
    v = opened(p)
    sp = FO.specs_of(v)
    H.check("date-time and other types are not shown as date / text",
            {s.orig: s.kind for s in sp if s.orig in ("Ngay_do", "Anh", "Kem", "Ds")} ==
            {"Ngay_do": "datetime", "Anh": "other", "Kem": "other", "Ds": "other"}, [(s.orig, s.kind) for s in sp])
    next(s for s in sp if s.orig == "Ngay_do").kind = "date"
    pl = FO.plan(v, sp)
    c = pl.conversions.get("Ngay_do")
    H.check("date-time → date: both cells counted", c is not None and (c.total, c.truncated) == (2, 2), pl)
    H.check("date-time → date: warning", any("Ngay_do" in w and "giờ" in w for w in pl.warnings), pl.warnings)
    d = FM.FieldManagerDialog(IFACE, v)
    i = next(k for k, r in enumerate(d.rows) if r["spec"].orig == "Ngay_do")
    cb = d.tbl.cellWidget(i, FM.C_KIND)
    H.check("dialog: the type list shows the field's own type", cb.currentData() == "datetime", cb.currentText())
    H.check("dialog opened and closed without a change: nothing to do", FO.plan(v, d.specs()).empty(),
            FO.plan(v, d.specs()).lines())
    cb.setCurrentIndex(cb.findData("date"))
    del ASKED[:]
    ANSWER[0] = QMessageBox.StandardButton.No
    r = d.apply()
    H.check("dialog: asks before the time of day is lost", len(ASKED) == 1 and not r["ok"] and not v.isEditable(), (ASKED, r))
    cb = d.tbl.cellWidget(i, FM.C_KIND)
    cb.setCurrentIndex(cb.findData("datetime"))
    H.check("dialog: back to the own type = no change", FO.plan(v, d.specs()).empty(), FO.plan(v, d.specs()).lines())
    j = next(k for k, r in enumerate(d.rows) if r["spec"].orig == "Ma")
    for k, back in ((i, "datetime"), (j, "int64")):
        d.tbl.selectRow(k)
        s = d.dup_field()
        H.check(f"dialog: a duplicate has the same type ({back})", s.kind == back, s)
    ANSWER[0] = QMessageBox.StandardButton.Yes
    d.cb_save.setChecked(True)
    r = d.apply()
    got = rows(opened(p))[0]
    H.check("duplicates hold the exact values", r["ok"] and got.get("Ngay_do_2") == got["Ngay_do"] == "2024-01-02 13:14:15.250"
            and got.get("Ma_2") == BIG, (r["errors"], got))
    d.close()


def t_dup_real():
    p = gpkg(os.path.join(folder("t2"), "lo.gpkg"), fields=(("Dt", ogr.OFTReal, 0),), rows=[(1.23456789,)])
    v = opened(p)
    d = FM.FieldManagerDialog(IFACE, v)
    d.tbl.selectRow(1)
    d.dup_field()
    r = d.apply()
    got = rows(opened(p))[0]
    H.check("a duplicate of a real field is not rounded", r["ok"] and got.get("Dt_2") == 1.23456789, got)
    d.close()


def t_dup_then_retype():
    """Duplicate a field, then change the type of the first one: the duplicate keeps what could not be converted."""
    p = gpkg(os.path.join(folder("t3"), "lo.gpkg"), fields=(("Ma", ogr.OFTString, 0), ("Ten", ogr.OFTString, 0)),
             rows=[("12", "a"), ("12b", "b")])
    v = opened(p)
    sp = FO.specs_of(v)
    sp[1].kind = "int"
    sp[2].name = "ho_ten"
    sp += [FO.Spec(None, "Ma_cu", "text", copy_of="Ma"), FO.Spec(None, "Ten", "text", copy_of="Ten")]
    r = FO.apply(v, sp)
    c = FO.commit(v, backup=False)
    got = [{k: x[k] for k in ("Ma", "Ma_cu", "ho_ten", "Ten")} for x in rows(opened(p))]
    H.check("a duplicate keeps the values from before a type change", r["ok"] and c["ok"] and got == [
        {"Ma": 12, "Ma_cu": "12", "ho_ten": "a", "Ten": "a"}, {"Ma": None, "Ma_cu": "12b", "ho_ten": "b", "Ten": "b"}],
        (r["errors"], c["errors"], got))


def t_mapinfo():
    """MapInfo goes through a copy of the table: duplicate date-time / time / large integer, change date-time to date."""
    flds = (("Dt", ogr.OFTDateTime, 0), ("Gio", ogr.OFTTime, 0), ("Ma", ogr.OFTInteger64, 0), ("Ten", ogr.OFTString, 0))
    p = gpkg(os.path.join(folder("m1"), "lo.tab"), fields=flds, rows=[("2024/01/02 13:14:15", "13:14:15", BIG, "a")],
             driver="MapInfo File")
    v = opened(p)
    sp = renamed(v, str.upper)
    for n in ("Dt", "Gio", "Ma"):
        s = next(x for x in sp if x.orig == n)
        sp.append(FO.Spec(None, n + "_2", s.kind, s.length, s.precision, copy_of=n))
    r = FR.apply_safe(v, sp)
    H.check("MapInfo: applied", r["ok"], r["errors"])
    got = rows(opened(p))[0]
    want = {"Dt": "2024-01-02 13:14:15.000", "Gio": "13:14:15.000", "Ma": BIG}
    H.check("MapInfo: renamed fields and duplicates hold the same values",
            all(got.get(n + "_2") == got.get(n.upper()) == x for n, x in want.items()), got)
    H.check("MapInfo: large integers are compared digit by digit",
            not FR.same(BIG, BIG + 2, "int64") and FR.same(BIG, BIG, "int64"))


def t_mapinfo_sizes():
    """Duplicates of a real field that is filled to its last digit, of a wide real field joined from another file, of an
    empty time."""
    d = folder("m2")
    p = gpkg(os.path.join(d, "lo.tab"), fields=(("K", ogr.OFTInteger, 0), ("D", ogr.OFTReal, 0, 5, 2), ("G", ogr.OFTTime, 0)),
             rows=[(1, 12.34, "13:14:15"), (2, -1.25, None)], driver="MapInfo File")
    q = gpkg(os.path.join(d, "bang.shp"), table="bang", fields=(("K", ogr.OFTInteger, 0, 5, 0), ("R", ogr.OFTReal, 0, 24, 15)),
             rows=[(1, 1.5), (2, 12345.123456789)], driver="ESRI Shapefile")
    v, b = opened(p), opened(q)
    P.addMapLayers([v, b])
    j = QgsVectorLayerJoinInfo()
    j.setJoinLayer(b)
    j.setJoinFieldName("K")
    j.setTargetFieldName("K")
    j.setUsingMemoryCache(True)
    j.setPrefix("b_")
    v.addJoin(j)
    old = {s.orig: s for s in FO.specs_of(v)}
    for n in ("G", "D", "b_R"):
        sp = [s for s in FO.specs_of(v) if s.orig != "b_R"] if n != "b_R" else FO.specs_of(v)
        r = FR.apply_safe(v, sp + [FO.Spec(None, "X_" + n, old[n].kind, old[n].length, old[n].precision, copy_of=n)])
        H.check(f"MapInfo: duplicate of {n} is applied", r["ok"], r["errors"])
    got = rows(opened(p))
    H.check("MapInfo: 12.34 in a field of 5 digits, 2 of them decimals", [x.get("X_D") for x in got] == [12.34, -1.25], got)
    H.check("MapInfo: joined real field keeps its decimals", [x.get("X_b_R") for x in got] == [1.5, 12345.123456789], got)
    H.check("MapInfo: an empty time stays empty, not 00:00", [x.get("X_G", 0) for x in got] == ["13:14:15.000", None], got)
    P.removeAllMapLayers()


# ---------------------------------------------------------------- hidden rows, Shapefile column widths
def t_filter():
    """Rename by letter case and type change go through a temporary field: with rows hidden by a filter they are refused."""
    for drv, ext in (("GPKG", ".gpkg"), ("ESRI Shapefile", ".shp"), ("MapInfo File", ".tab")):
        d = folder("f" + ext[1:])
        p = gpkg(os.path.join(d, "lo" + ext), fields=(("Ma", ogr.OFTInteger, 0), ("Dt", ogr.OFTReal, 0, 12, 3)),
                 rows=[(1, 1.5), (2, 2.5), (3, 3.5)], driver=drv)
        v = opened(p)
        before = rows(v)
        H.check(f"filter set {ext}", v.setSubsetString('"Ma" = 1') and v.featureCount() == 1)
        for what in ("letter case", "type"):
            m = FM.FieldManagerDialog(IFACE, v)
            s = next(r["spec"] for r in m.rows if (r["spec"].orig or "").lower() == "dt")
            if what == "letter case":
                s.name = "DT"
            else:
                s.kind, s.length, s.precision = "text", 20, 0
            m.cb_save.setChecked(True)
            r = m.apply(False)
            m.close()
            after = [list(x.values()) for x in rows(opened(p))]
            if ext == ".tab":                             # works on the whole table, not on the rows shown
                H.check(f"filter, {what} {ext}: hidden rows keep their values",
                        r["ok"] and [x[0] for x in after] == [1, 2, 3] and all(x[1] not in (None, "") for x in after), after)
                continue
            H.check(f"filter, {what} {ext}: refused with the reason", not r["ok"] and "lọc" in m.prev.toPlainText(),
                    m.prev.toPlainText())
            H.check(f"filter, {what} {ext}: file unchanged, layer not in edit mode",
                    rows(opened(p)) == before and not v.isEditable(), after)
        if ext == ".tab":
            continue
        sp = FO.specs_of(v)
        next(s for s in sp if s.orig == "Dt").name = "Dtich"
        r, c = FO.apply(v, sp), FO.commit(v, backup=False)
        got = [x.get("Dtich") for x in rows(opened(p))]
        H.check(f"filter, another name {ext}: allowed, all rows keep their values", r["ok"] and c["ok"] and
                got == [1.5, 2.5, 3.5], (r["errors"], c["errors"], got))
        sp = renamed(v, str.upper)
        m = FM.FieldManagerDialog(None, v)
        m.specs = lambda sp=sp: sp
        x = m.export(os.path.join(d, "ban_sao.gpkg"))
        H.check(f"filter {ext}: exporting a copy is still possible", x["ok"] and x["n"] == 1, m.prev.toPlainText())
        m.close()


def t_shp_width():
    """A number that is too long for a Shapefile column would be cut like a text, 1234567.89 → 123456."""
    p = gpkg(os.path.join(folder("w1"), "lo.shp"), fields=(("Dt", ogr.OFTReal, 0, 19, 8),), rows=[(1234567.89,), (12.345,)],
             driver="ESRI Shapefile")
    v = opened(p)
    sp = FO.specs_of(v)
    sp[0].length, sp[0].precision = 5, 2
    c = FO.plan(v, sp).conversions.get("Dt")
    H.check("Shapefile, shorter real field: the number that does not fit is counted",
            c is not None and (c.failed, c.rounded) == (1, 1), c)
    r, k = FO.apply(v, sp), FO.commit(v, backup=False)
    got = [x["Dt"] for x in rows(opened(p))]
    H.check("Shapefile, shorter real field: empty, not a wrong number", r["ok"] and k["ok"] and got[0] is None and
            abs(got[1] - 12.345) < 0.006, got)
    m = H.layer(["TEN:string(10)", "DT:double(6,2)", "MA:int8"], [("Đắk Lắk số", 12345678.12, BIG), ("b", 123.45, 5)], add=False)
    sp = FO.specs_of(m) + [FO.Spec(None, "HA", "real", 0, 2, fill_expr="$area / 10000")]
    q = os.path.join(folder("w2"), "x.shp")
    out = FO.export_copy(m, sp, q, "ESRI Shapefile")
    got = rows(opened(q))
    H.check("Shapefile copy: an area of 1.35 ha is not written as 1", [round(x["HA"], 2) for x in got] == [1.35, 1.35], got)
    H.check("Shapefile copy: a number that does not fit is empty and counted", got[0]["DT"] is None and got[1]["DT"] == 123.45 and
            out["conv"]["failed"] == 1, (got, out["conv"]))
    H.check("Shapefile copy: a text written in full is not reported as cut", got[0]["TEN"] == "Đắk Lắk số" and
            out["conv"]["truncated"] == 0, (got, out["conv"]))
    H.check("Shapefile copy: 18-digit number of a temporary layer", got[0]["MA"] == BIG, got)


def t_old_index():
    """The attribute index of the Shapefile that is replaced must go too: with it a filter finds no rows, or wrong ones."""
    p = gpkg(os.path.join(folder("i1"), "lo.shp"), fields=(("TEN", ogr.OFTString, 0), ("SO", ogr.OFTInteger, 0)),
             rows=[("a", 1), ("b", 2), ("c", 3)], driver="ESRI Shapefile")
    ds = gdal.OpenEx(p, gdal.OF_VECTOR | gdal.OF_UPDATE)
    ds.ExecuteSQL("CREATE INDEX ON lo USING SO")
    ds = None
    H.check("test data has an index", os.path.exists(p[:-4] + ".idm"), os.listdir(os.path.dirname(p)))
    m = H.layer(["TEN:string(20)", "SO:integer"], [("p", 3), ("q", 2), ("r", 1), ("s", 9)], add=False)
    FO.export_copy(m, FO.specs_of(m), p, "ESRI Shapefile")
    got = {}
    for n in (1, 3, 9):
        v = opened(p)
        v.setSubsetString(f"SO = {n}")
        got[n] = [x["TEN"] for x in rows(v)]
    H.check("replaced Shapefile: filters find the new rows", got == {1: ["r"], 3: ["p"], 9: ["s"]}, got)


def t_disk_full():
    """No room for the whole copy (here: a limit on the size of a file): an error, and the file that was there stays."""
    import resource

    d = folder("d1")
    n = 3000
    text = H.layer(["TEN:string(200)"], [("t" * 190 + str(i),) for i in range(n)], kind="Point", add=False)
    num = H.layer(["SO:integer"], [(i,) for i in range(n)], kind="Point", add=False)
    whole = FO.export_copy(text, FO.specs_of(text), os.path.join(d, "du.shp"), "ESRI Shapefile")
    H.check("room enough: all rows", whole["n"] == n and whole["refused"] == 0, whole)
    size = os.path.getsize(os.path.join(d, "du.dbf"))
    for what, lyr, ext, limit in (("attributes", text, ".shp", 300000), ("last attributes", text, ".shp", size - 150),
                                  ("shapes", num, ".shp", 40000), ("table", text, ".gpkg", 300000)):
        q = gpkg(os.path.join(d, what.split()[-1] + str(limit) + ext), table="cu", fields=(("A", ogr.OFTInteger, 0),),
                 rows=[(7,)], driver="GPKG" if ext == ".gpkg" else "ESRI Shapefile")
        before = {x: os.path.getsize(os.path.join(d, x)) for x in os.listdir(d)}
        m = FM.FieldManagerDialog(None, lyr)
        gdal.PushErrorHandler("CPLQuietErrorHandler")
        resource.setrlimit(resource.RLIMIT_FSIZE, (limit, resource.RLIM_INFINITY))
        try:
            r = m.export(q)
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, (resource.RLIM_INFINITY, resource.RLIM_INFINITY))
            gdal.PopErrorHandler()
        H.check(f"no room for the {what} ({ext}): not reported as exported", not r["ok"] and "trên đĩa" in m.prev.toPlainText(),
                m.prev.toPlainText())
        H.check(f"no room for the {what} ({ext}): the old file is kept, nothing else is left", rows(opened(q)) == [{"A": 7}] and
                before == {x: os.path.getsize(os.path.join(d, x)) for x in os.listdir(d)}, os.listdir(d))
        m.close()


# ---------------------------------------------------------------- #4 / #15 exporting over a file that is there
def t_own_source():
    d = folder("x1")
    p = gpkg(os.path.join(d, "lo.gpkg"), "a", ALL[5:6], [("x",)])
    gpkg(p, "b", ALL[5:6], [("y",)])
    v = opened(p, "a")
    link = os.path.join(d, "khac.gpkg")
    os.symlink(p, link)
    hard = os.path.join(d, "cung.gpkg")
    os.link(p, hard)
    size = os.path.getsize(p)
    for q in (p, os.path.join(d, ".", "..", "x1", "lo.gpkg"), link, hard, p[:-5]):
        try:
            FO.export_copy(v, FO.specs_of(v), q, "GPKG", "lo")
            why = ""
        except RuntimeError as e:
            why = str(e)
        H.check(f"refuses the layer's own file ({os.path.basename(q)})", "chính lớp này" in why, why)
    H.check("own file untouched", os.path.getsize(p) == size and sorted(FO.file_tables(p)) == ["a", "b"], os.listdir(d))
    # Windows / macOS: the same file under another letter case — decided without touching the disk
    H.check("same path, other case: Windows", FO.same_path(r"D:\Data\Lo.gpkg", r"d:\data\LO.GPKG", "win32"))
    H.check("same path, other case: macOS", FO.same_path("/Users/a/Lo.gpkg", "/users/a/lo.gpkg", "darwin"))
    H.check("same path, slashes: Windows", FO.same_path(r"D:\Data\Lo.gpkg", "D:/Data/x/../Lo.gpkg", "win32"))
    H.check("other file: Linux tells letter case apart", not FO.same_path("/a/Lo.gpkg", "/a/lo.gpkg", "linux"))
    H.check("other file: Windows", not FO.same_path(r"D:\Data\Lo.gpkg", r"D:\Data\Lo2.gpkg", "win32"))
    s = os.path.join(d, "lo.shp")
    FO.export_copy(v, FO.specs_of(v), s, "ESRI Shapefile", "lo")
    w = opened(s)
    for t, q in ((w, s), (opened(os.path.join(d, "lo.dbf")), s)):
        try:
            FO.export_copy(t, FO.specs_of(t), q, "ESRI Shapefile", "lo")
            why = ""
        except RuntimeError as e:
            why = str(e)
        H.check(f"Shapefile refuses its own file ({os.path.basename(FR.src_path(t))})", "chính lớp này" in why, why)
    H.check("own Shapefile untouched", len(rows(opened(s))) == 1)
    dlg = FM.FieldManagerDialog(IFACE, v)
    r = dlg.export(p)
    H.check("dialog says why", not r["ok"] and "chính lớp này" in dlg.prev.toPlainText(), dlg.prev.toPlainText())
    dlg.close()


def t_other_tables():
    d = folder("x2")
    mem = H.layer(["TEN:string(20)"], [("a",), ("b",)], add=False)
    p = gpkg(os.path.join(d, "kho.gpkg"), "a", ALL[5:6], [("x",)])
    gpkg(p, "Kho", ALL[5:6], [("y",)])
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE qgis_projects(name TEXT, content BLOB)")
    c.execute("INSERT INTO qgis_projects VALUES('bando', x'01')")
    c.commit()
    c.close()
    dlg = FM.FieldManagerDialog(IFACE, mem)
    n = len(P.mapLayers())
    r = dlg.export(p)
    t = r.get("table", "")
    H.check("a GeoPackage with other tables: all kept", sorted(FO.file_tables(p)) == sorted(["a", "Kho", "qgis_projects", t]) and
            sql(p, "SELECT Ten FROM Kho") == [("y",)] and sql(p, "SELECT Ten FROM a") == [("x",)] and
            sql(p, "SELECT name FROM qgis_projects") == [("bando",)], FO.file_tables(p))
    H.check("the copy is a new table with a free name", r["ok"] and t.lower() not in ("a", "kho", "") and r["n"] == 2 and
            len(rows(opened(p, t))) == 2, r)
    H.check("the message names the new table", f"“{t}”" in dlg.prev.toPlainText(), dlg.prev.toPlainText())
    new = [x for x in P.mapLayers().values() if FR.src_path(x) and os.path.samefile(FR.src_path(x), p)]
    H.check("the copy, not another table, is loaded", len(P.mapLayers()) == n + 1 and len(new) == 1 and
            new[0].fields().names()[-1] == "TEN" and new[0].featureCount() == 2, [x.source() for x in new])
    # only the same table in the file (the copy made last time): replaced as the file dialog asked
    q = os.path.join(d, "ban.gpkg")
    for k in (1, 2):
        r = FO.export_copy(mem, FO.specs_of(mem), q, "GPKG", "ban")
    H.check("a file that holds only the last copy is replaced", FO.file_tables(q) == ["ban"] and len(rows(opened(q))) == 2 and
            not r["added"], (r, FO.file_tables(q)))
    # name typed without .gpkg: the file dialog did not ask about replacing ban.gpkg
    r = FO.export_copy(mem, FO.specs_of(mem), q[:-5], "GPKG", "ban")
    H.check("extension added later: the file is not replaced unasked", r["added"] and "ban" in FO.file_tables(q) and
            len(FO.file_tables(q)) == 2, (r, FO.file_tables(q)))
    os.mkdir(os.path.join(d, ".td_1"))            # left behind by a crash: not used, not deleted
    FO.export_copy(mem, FO.specs_of(mem), os.path.join(d, "khac.gpkg"), "GPKG", "khac")
    H.check("somebody else's folder is left alone",
            os.path.isdir(os.path.join(d, ".td_1")) and len(os.listdir(d)) == 4, os.listdir(d))
    os.rmdir(os.path.join(d, ".td_1"))
    os.remove(os.path.join(d, "khac.gpkg"))
    H.check("no scratch folders left", sorted(os.listdir(d)) == ["ban.gpkg", "kho.gpkg"], os.listdir(d))
    dlg.close()


def t_refused_and_failed():
    d = folder("x3")
    pt = H.layer(["TEN:string(20)"], [("a",), ("b",)], kind="Point", add=False)
    pt.startEditing()
    f = QgsFeature(pt.fields())
    f.setGeometry(QgsGeometry.fromWkt("POLYGON((0 0,1 0,1 1,0 0))"))
    f.setAttributes(["vùng"])
    pt.addFeature(f)
    dlg = FM.FieldManagerDialog(IFACE, pt)
    q = os.path.join(d, "a.shp")
    r = dlg.export(q)
    H.check("only rows really written are counted", r.get("n") == 2 == len(rows(opened(q))) and r.get("refused") == 1, r)
    H.check("refused rows are reported", "2 hàng" in dlg.prev.toPlainText() and "1 hàng không ghi được" in dlg.prev.toPlainText(),
            dlg.prev.toPlainText())
    dlg.close()
    pt.rollBack()
    # creating fails (a Shapefile has no mixed geometry): the file that was there stays as it was, no leftovers
    mix = QgsVectorLayer("GeometryCollection?crs=EPSG:5899&field=TEN:string(20)", "hop", "memory")
    for name in ("a.shp", "moi.shp"):
        before = {x: os.path.getsize(os.path.join(d, x)) for x in os.listdir(d)}
        try:
            FO.export_copy(mix, FO.specs_of(mix), os.path.join(d, name), "ESRI Shapefile", "a")
            ok = False
        except RuntimeError as e:
            ok = bool(str(e))
        H.check(f"creating {name} fails: nothing half-written, the old file kept", ok and
                before == {x: os.path.getsize(os.path.join(d, x)) for x in os.listdir(d)}, os.listdir(d))
    # reading breaks off half-way while a table is being added to a file with other tables
    p = gpkg(os.path.join(d, "kho.gpkg"), "a", ALL[5:6], [("x",)])

    class Broken(QgsVectorLayer):
        def getFeatures(self, *a):
            yield from list(pt.getFeatures())
            raise RuntimeError("đứt giữa chừng")

    b = Broken("Point?crs=EPSG:5899&field=TEN:string(20)", "b", "memory")
    for q in (p, os.path.join(d, "moi.gpkg")):
        try:
            FO.export_copy(b, FO.specs_of(b), q, "GPKG", "kho")
            ok = False
        except RuntimeError as e:
            ok = "đứt giữa chừng" in str(e)
        H.check(f"broken off: no half table / file left ({os.path.basename(q)})", ok and FO.file_tables(p) == ["a"] and
                not os.path.exists(os.path.join(d, "moi.gpkg")), (FO.file_tables(p), os.listdir(d)))


def t_conversion_message():
    mem = H.layer(["TEN:string(20)", "SO:double"], [("abc", 1.256), ("7", 2.5)], add=False)
    d = FM.FieldManagerDialog(IFACE, mem)
    d.rows[0]["spec"].kind = "int"
    d.rows[1]["spec"].precision = 1
    r = d.export(os.path.join(folder("x4"), "a.gpkg"))
    t = d.prev.toPlainText()
    H.check("lost values of an export are counted and shown", r["conv"] == {"failed": 1, "rounded": 1, "truncated": 0} and
            "1 làm tròn" in t and "1 không chuyển được" in t, (r, t))
    d.close()
    long = H.layer(["TEN:string(0)"], [("ặ" * 100,), ("a" * 254,)], add=False)      # 300 bytes: Shapefile holds 254
    r = FO.export_copy(long, FO.specs_of(long), os.path.join(H.W, "x4", "b.shp"), "ESRI Shapefile", "b")
    H.check("text too long for a Shapefile is counted", r["conv"]["truncated"] == 1, r["conv"])


# ---------------------------------------------------------------- #16 the promised backup
def t_backup():
    p = gpkg(os.path.join(folder("b1"), "lo.gpkg"), fields=ALL[5:6], rows=[("x",)])

    def edited():
        v = opened(p)
        v.startEditing()
        v.changeAttributeValue(1, 1, "sửa")
        return v

    v = edited()
    why = []
    c = FO.commit(v, limit_mb=0, ask=lambda t: why.append(t))
    H.check("file above the limit: asked, not saved without a yes", len(why) == 1 and not c["ok"] and v.isModified() and
            sql(p, "SELECT Ten FROM lo") == [("x",)], (why, c))
    c = FO.commit(v, limit_mb=0)
    H.check("nobody to ask: not saved, says why", not c["ok"] and c["errors"] and v.isModified(), c)
    c = FO.commit(v, limit_mb=0, ask=lambda t: True)
    H.check("yes: saved, reported as without a backup", c["ok"] and not c["backup"] and c["no_backup"] and
            sql(p, "SELECT Ten FROM lo") == [("sửa",)], c)
    v = edited()
    real = shutil.copy2

    def full(*_a, **_k):
        raise OSError(28, "No space left on device")

    FO.shutil.copy2 = full
    try:
        n = len(why)
        c = FO.commit(v, ask=lambda t: why.append(t))
        H.check("copying fails: asked, not saved without a yes", len(why) == n + 1 and not c["ok"] and v.isModified(), (why, c))
    finally:
        FO.shutil.copy2 = real
    root = os.path.join(H.W, "b1", "_td_saoluu")
    H.check("no half-made backup folder left", not os.path.isdir(root) or not os.listdir(root), root)
    c = FO.commit(v, ask=lambda t: why.append(t))
    H.check("normal file: backed up and saved, nothing asked", c["ok"] and os.path.isdir(c["backup"]) and len(why) == n + 1, c)
    # the dialog: the question's default is No
    v = opened(p)
    d = FM.FieldManagerDialog(IFACE, v)
    d.cb_save.setChecked(True)
    keep, FO.BACKUP_MB = FO.BACKUP_MB, 0
    try:
        d.rows[1]["spec"].name = "ho_ten"
        del ASKED[:]
        ANSWER[0] = QMessageBox.StandardButton.No
        r = d.apply()
        H.check("dialog: one question, default No", len(ASKED) == 1 and ASKED[0][1] == QMessageBox.StandardButton.No, ASKED)
        H.check("dialog: No = not saved, the edits stay", not r["commit"]["ok"] and v.isModified() and
                opened(p).fields().names()[-1] == "Ten", d.prev.toPlainText())
        ANSWER[0] = QMessageBox.StandardButton.Yes
        FM.ASK_PENDING = lambda *_a: "save"
        d.rows[1]["spec"].name = "ho_ten_2"
        d.apply()
        H.check("dialog: Yes = saved, says there is no backup", opened(p).fields().names()[-1] == "ho_ten_2" and
                "không có bản sao lưu" in d.prev.toPlainText(), d.prev.toPlainText())
    finally:
        FO.BACKUP_MB = keep
        FM.ASK_PENDING = None
        d.close()


# ---------------------------------------------------------------- #53 unsaved edits of other layers
def _tab(name):
    p = gpkg(os.path.join(folder(name), "lo.tab"), fields=ALL[5:6], rows=[("x",), ("y",)], driver="MapInfo File")
    a, b = opened(p), opened(p)
    a.setName("Bảng A")
    b.setName("Lớp B")
    P.addMapLayers([a, b])
    return p, a, b, FO.backup_files(a)


def t_restore_asks():
    g = EGU.EditGuard(IFACE)
    p, a, b, bak = _tab("g1")
    del ASKED[:]
    r = g.restore_tab(a.id(), bak)
    H.check("restore without unsaved edits: nothing asked", r["ok"] and not ASKED, (r, ASKED))
    b.startEditing()
    f = QgsFeature(b.fields())
    f.setGeometry(QgsGeometry.fromWkt("POINT(431000 2330000)"))
    b.addFeature(f)
    ANSWER[0] = QMessageBox.StandardButton.No
    r = g.restore_tab(a.id(), bak)
    H.check("unsaved edits in another layer: asked by name, default No", len(ASKED) == 1 and "Lớp B" in ASKED[0][0] and
            "Bảng A" not in ASKED[0][0] and ASKED[0][1] == QMessageBox.StandardButton.No, ASKED)
    H.check("No: the edits are still there", not r["ok"] and b.isModified() and b.featureCount() == 3, r)
    d = FB.BackupDialog(IFACE, a, broken=True)
    del ASKED[:]
    r = d.restore()
    H.check("backup dialog names the other layer too", len(ASKED) == 1 and "Lớp B" in ASKED[0][0] and b.isModified(), ASKED)
    d.close()
    ANSWER[0] = QMessageBox.StandardButton.Yes
    r = g.restore_tab(a.id(), bak)
    H.check("Yes: restored", r["ok"] and not b.isModified() and b.featureCount() == 2, r)
    P.removeAllMapLayers()


# ---------------------------------------------------------------- #34 / #1 names are text
def t_escape():
    p, a, b, bak = _tab("g2")
    a.setName(IMG)
    b.setName(IMG)
    d = FB.BackupDialog(IFACE, a)
    for broken in (False, True):
        d.is_broken = broken
        d.load()
        H.check(f"backup dialog head: no tag from the name (broken={broken})", "<img" not in d.head.text() and
                "&lt;img" in d.head.text(), d.head.text())
    H.check("backup dialog status line is plain text", d.status.textFormat() == Qt.TextFormat.PlainText)
    del ASKED[:]
    ANSWER[0] = QMessageBox.StandardButton.No
    d.restore()
    H.check("backup dialog question: no tag from the name",
            ASKED and "<img" not in ASKED[0][0] and "&lt;img" in ASKED[0][0], ASKED)
    d.close()
    m = FM.FieldManagerDialog(IFACE, a)
    t = [w.text() for w in m.findChildren(QLabel) if "<b>" in w.text()]
    H.check("field manager head: no tag from the name", t and all("<img" not in x for x in t), t)
    m.rows[0]["base"].name = IMG
    m.fill()
    H.check("field manager tooltip of a renamed field", "<img" not in m.tbl.item(0, FM.C_NAME).toolTip(),
            m.tbl.item(0, FM.C_NAME).toolTip())
    shown = []
    b.startEditing()
    b.changeAttributeValue(1, 0, "z")
    ex, QMessageBox.exec = QMessageBox.exec, lambda box: shown.append((box.textFormat(), box.text())) or 0
    try:
        m._pending_ok(True)
    finally:
        QMessageBox.exec = ex
    H.check("field manager “unsaved changes” box is plain text", shown and shown[0][0] == Qt.TextFormat.PlainText, shown)
    m.close()
    g = EGU.EditGuard(IFACE)
    IFACE.mb.clearWidgets()
    texts = []

    class Bar:
        def createMessage(self, title, text):  # noqa: N802
            texts.append(text)
            return IFACE.mb.createMessage(title, text)

        def pushWidget(self, *a):  # noqa: N802
            return IFACE.mb.pushWidget(*a)

    real, EGU._tdbar = EGU._tdbar, lambda _b: Bar()
    try:
        g.check_duplicates(a, force=True)
        g.make_others_readonly(a.id())
    finally:
        EGU._tdbar = real
    H.check("messages of the edit guard: no tag from the names",
            len(texts) == 2 and all("<img" not in x and "&lt;img" in x for x in texts),
            texts)
    del ASKED[:]
    real, EG.stale = EG.stale, lambda _l: {"n": 1, "added": 1, "fids": [5], "geom": [], "attr": [5], "del": []}
    try:
        g.salvage_now(b)
    finally:
        EG.stale = real
    H.check("“rescue” question: no tag from the name", ASKED and "<img" not in ASKED[0][0], ASKED)
    b.rollBack()
    P.removeAllMapLayers()


for fn in (t_convert, t_rename_gpkg, t_binary_nul, t_rename_shp, t_rename_geojson, t_export_types, t_retype, t_dup_real,
           t_dup_then_retype, t_mapinfo, t_mapinfo_sizes, t_filter, t_shp_width, t_old_index, t_disk_full, t_own_source,
           t_other_tables, t_refused_and_failed, t_conversion_message, t_backup, t_restore_asks, t_escape):
    print("==", fn.__name__, flush=True)
    H.run(fn.__name__, fn)
H.done()
