"""Text encoding conversion (core/textconv.py, ui/textconv_dialog.py) and the guard that writes typed Unicode as TCVN3
(ui/tcvn_input.py): real Shapefile, MapInfo and GeoPackage files, read back from the disk after saving. All names are made up."""
import os
import re
from types import SimpleNamespace

import _head as H
from osgeo import gdal, ogr, osr
from qgis.core import (Qgis, QgsFeature, QgsField, QgsGeometry, QgsProject, QgsVectorFileWriter, QgsVectorLayer,
                       QgsVectorLayerJoinInfo)
from qgis.PyQt.QtCore import Qt, QVariant
from qgis.PyQt.QtWidgets import QTextBrowser
from tindong import i18n as I18N
from tindong import settings as S
from tindong.core import log as LOG
from tindong.core import tcvn_input as TI
from tindong.core import textconv as TC
from tindong.core import vnconv as VC
from tindong.core import vnenc as V
from tindong.ui import textconv_dialog as TD
from tindong.ui.attr_unicode import AttrTableUnicode, layer_key

gdal.UseExceptions()
I18N.set_lang("vi")                                                     # the checks read the source texts
PROJ = QgsProject.instance()
IFACE = H.Iface()
MGR = AttrTableUnicode(IFACE)
MGR.menu_host = True
MGR.start()
NAMES = ["Nguyễn Văn Hồ", "Lê Đình Lộc", "Trần Thị Lượm"]
RAW = [V.to_tcvn3(t) for t in NAMES]
SAVE_AS = "Lưu thành tệp mới"
_N = [0]


def _path(ext):
    _N[0] += 1
    d = os.path.join(H.W, f"f{_N[0]}")
    os.makedirs(d)
    return os.path.join(d, "lo" + ext)


def make_file(ext, values, width=60, ldid=0x57, cpg=None, charset="WindowsLatin1", field=b"TEN"):
    """Shapefile (language byte ldid, .cpg text or none) or MapInfo TAB (!charset), one point per value; a value is given as
    the bytes the file holds. Returns the path."""
    p = _path(ext)
    sr = osr.SpatialReference()
    sr.ImportFromEPSG(5899)
    ds = ogr.GetDriverByName("ESRI Shapefile" if ext == ".shp" else "MapInfo File").CreateDataSource(p)
    lyr = ds.CreateLayer("lo", sr, ogr.wkbPoint, options=["ENCODING="] if ext == ".shp" else ["BOUNDS=0,0,1000000,4000000"])
    fd = ogr.FieldDefn("X" * len(field), ogr.OFTString)
    fd.SetWidth(width)
    lyr.CreateField(fd)
    marks = [f"~{i:03d}~".ljust(max(5, len(v)), "~") for i, v in enumerate(values)]
    for i, m in enumerate(marks):
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetGeometry(ogr.CreateGeometryFromWkt(f"POINT({431000 + i * 10} 2330000)"))
        f.SetField(0, m)
        lyr.CreateFeature(f)
    f = lyr = ds = None
    base = p[:-4]
    data = base + (".dbf" if ext == ".shp" else ".dat")
    with open(data, "rb") as fh:
        b = fh.read()
    for m, v in zip(marks, values):
        b = b.replace(m.encode(), v.ljust(len(m), b" " if ext == ".shp" else b"\0"))
    b = b.replace(b"X" * len(field), field)
    if ext == ".shp":
        b = b[:29] + bytes([ldid]) + b[30:]
        for e in (".cpg", ".CPG"):
            if os.path.exists(base + e):
                os.remove(base + e)
        if cpg is not None:
            with open(base + ".cpg", "w") as fh:
                fh.write(cpg)
    else:
        with open(p, "rb") as fh:
            t = fh.read().replace(b"X" * len(field), field)
        t = re.sub(rb"!charset\s+\S+", b"!charset " + charset.encode(), t)
        with open(p, "wb") as fh:
            fh.write(re.sub(rb'Charset\s+"[^"]*"', b'Charset "' + charset.encode() + b'"', t))
    with open(data, "wb") as fh:
        fh.write(b)
    return p


def gpkg(rows, name="lo", fields=("TEN:string(60)",), kind="Point"):
    m = H.layer(list(fields), rows, name=name, kind=kind, add=False)
    p = _path(".gpkg")
    o = QgsVectorFileWriter.SaveVectorOptions()
    o.driverName = "GPKG"
    QgsVectorFileWriter.writeAsVectorFormatV3(m, p, PROJ.transformContext(), o)
    return p


def opened(path, name="lo"):
    lyr = QgsVectorLayer(path, name, "ogr")
    PROJ.addMapLayer(lyr)
    return lyr


def on_disk(path, field="TEN"):
    lyr = QgsVectorLayer(path, "x", "ogr")
    return [f[field] for f in lyr.getFeatures()]


def data_bytes(path):
    with open(path[:-4] + (".dbf" if path.endswith(".shp") else ".dat"), "rb") as fh:
        return fh.read()


def latin(texts):
    return [t.encode("latin-1") for t in texts]


def convert(lyr, dst="unicode", rename=False, **kw):
    """(counts, error) of the core function."""
    ps = TC.plan(lyr, dst)
    for p in ps:
        for k, v in kw.items():
            setattr(p, k, v)
    try:
        return TC.convert_in_place(lyr, ps, rename), ""
    except ValueError as e:
        return None, str(e)


def dialog(layers, plugin=None, **opt):
    for k, v in opt.items():
        S.set_opt(k, v)
    d = TD.TextConvDialog(IFACE, layers[0], plugin=plugin)
    for i in range(d.layers.count()):
        it = d.layers.item(i)
        it.setCheckState(Qt.CheckState.Checked if it.data(Qt.ItemDataRole.UserRole) in [x.id() for x in layers]
                         else Qt.CheckState.Unchecked)
    return d


def clear():
    PROJ.removeAllMapLayers()


# ------------------------------------------------------------------------------------ 2: letters the file cannot hold
def test_refuse():
    mojibake = [t.encode("utf-8") for t in NAMES]                       # correct UTF-8 bytes in a file that says ANSI
    cases = [("shp 0x57", make_file(".shp", latin(RAW), ldid=0x57)), ("shp 0x03", make_file(".shp", latin(RAW), ldid=3)),
             ("shp cpg 1252", make_file(".shp", latin(RAW), ldid=0, cpg="1252")),
             ("shp cpg 1258", make_file(".shp", latin(RAW), ldid=0x57, cpg="1258")),
             ("shp 0x57 UTF-8 bytes", make_file(".shp", mojibake, ldid=0x57)),
             ("tab WindowsLatin1", make_file(".tab", latin(RAW))),
             ("tab ISO8859_1", make_file(".tab", latin(RAW), charset="ISO8859_1"))]
    MGR.guard.stop()                                                      # with the guard off nothing else saves the letters
    for name, p in cases:
        lyr, before = opened(p), data_bytes(p)
        counts, err = convert(lyr)
        H.check(f"2 {name}: conversion to Unicode is refused", counts is None, counts)
        H.check(f"2 {name}: says what to do instead", SAVE_AS in err, err)
        H.check(f"2 {name}: nothing started", not lyr.isEditable() and not lyr.undoStack().count())
        if lyr.isEditable():
            lyr.commitChanges()
        H.check(f"2 {name}: file unchanged after saving", data_bytes(p) == before, on_disk(p))
        clear()
    MGR.guard.start()


def test_refuse_keeps_other_edits():
    p = make_file(".shp", latin(RAW + ["Keo lai"]))
    lyr = opened(p)
    lyr.startEditing()
    lyr.changeAttributeValue(3, 0, "Thong")
    n = lyr.undoStack().index()
    counts, err = convert(lyr)
    H.check("2 open edit session: refused, your own edits stay", counts is None and lyr.isEditable()
            and lyr.undoStack().index() == n and lyr.getFeature(3)["TEN"] == "Thong", (counts, err))
    lyr.rollBack()
    clear()


def test_stored():
    """What the file can hold is converted as before and is on the disk after saving."""
    utf = [t.encode("utf-8") for t in RAW]
    for name, p in (("shp cpg UTF-8", make_file(".shp", utf, ldid=0x57, cpg="UTF-8")),
                    ("shp no code page", make_file(".shp", utf, ldid=0)),
                    ("tab Neutral", make_file(".tab", utf, charset="Neutral")),
                    ("tab WindowsVietnamese", make_file(".tab", utf, charset="WindowsVietnamese")),
                    ("gpkg", gpkg([[r] for r in RAW]))):
        lyr = opened(p)
        counts, err = convert(lyr)
        ok = lyr.commitChanges()
        H.check(f"2 {name}: Unicode is converted and saved", counts == {"TEN": 3} and ok and on_disk(p) == NAMES,
                (counts, err, on_disk(p)))
        clear()
    lyr = H.layer(["TEN:string(60)"], [[r] for r in RAW])
    counts, err = convert(lyr)
    lyr.commitChanges()
    H.check("2 memory layer: converted", [f["TEN"] for f in lyr.getFeatures()] == NAMES, err)
    clear()
    vni = [VC.to_vni(t) for t in NAMES]
    for name, p in (("shp 0x57", make_file(".shp", latin(vni))), ("tab WindowsLatin1", make_file(".tab", latin(vni)))):
        lyr = opened(p)
        counts, err = convert(lyr, "tcvn3")
        lyr.commitChanges()
        H.check(f"2 {name}: VNI to TCVN3 is converted and saved", counts == {"TEN": 3} and on_disk(p) == RAW,
                (counts, err, on_disk(p)))
        clear()
    p = make_file(".shp", latin([V.to_tcvn3("Hà Tây"), "Keo"]))         # à, â: letters Latin-1 has
    lyr = opened(p)
    counts, err = convert(lyr)
    lyr.commitChanges()
    H.check("2 shp 0x57: letters the file has are converted", counts == {"TEN": 1} and on_disk(p) == ["Hà Tây", "Keo"],
            (counts, err, on_disk(p)))
    clear()
    p = make_file(".shp", [VC.to_viqr(t).encode() for t in NAMES], cpg="1258")
    lyr = opened(p)
    counts, err = convert(lyr, "nfd", src="viqr")
    lyr.commitChanges()
    H.check("2 shp cpg 1258: combining Unicode fits", [VC.to_unicode_from(x, "nfd") for x in on_disk(p)] == NAMES,
            (counts, err, on_disk(p)))
    clear()


def test_width():
    """A MapInfo field counts bytes: “Nguyễn Văn Hồ” is 13 letters, 18 bytes in UTF-8."""
    p = make_file(".tab", [t.encode("utf-8") for t in ["Nguyen Van Ho", "x"]], width=13, charset="Neutral")
    lyr = opened(p)
    ps = TC.plan(lyr)
    ps[0].src = "viqr"
    lyr.startEditing()
    lyr.changeAttributeValue(1, 0, "Nguye^~n Va(")                       # VIQR: 12 letters, “Nguyễn Vă” is 12 bytes
    H.check("2 tab: a value that just fits is converted", TC.convert_in_place(lyr, ps) == {"TEN": 1})
    lyr.commitChanges()
    H.check("2 tab: … and saved whole", on_disk(p)[0] == "Nguyễn Vă", on_disk(p))
    lyr.startEditing()
    lyr.changeAttributeValue(1, 0, "Lo^. Ho^` Ho^`")
    try:
        r = TC.convert_in_place(lyr, ps)
    except ValueError as e:
        r = str(e)
    H.check("2 tab: a value longer than the field is refused", isinstance(r, str) and SAVE_AS in r, r)
    lyr.rollBack()
    clear()


def test_field_names():
    field = V.to_tcvn3("Diện_tích").encode("latin-1")
    for ext in (".shp", ".tab"):
        p = make_file(ext, [b"Ha", b"Keo"], field=field)
        lyr = opened(p)
        names = lyr.fields().names()
        counts, err = convert(lyr, rename=True)
        H.check(f"2 {ext}: a field name the file cannot hold is refused", counts is None and SAVE_AS in err, (counts, err))
        if lyr.isEditable():
            lyr.commitChanges()
        H.check(f"2 {ext}: field names unchanged", QgsVectorLayer(p, "x", "ogr").fields().names() == names,
                QgsVectorLayer(p, "x", "ogr").fields().names())
        clear()
    p = make_file(".shp", [b"Ha"], field="Tªn".encode("latin-1"))
    lyr = opened(p)
    counts, err = convert(lyr, rename=True)
    lyr.commitChanges()
    H.check("2 .shp: a field name the file has letters for is renamed", QgsVectorLayer(p, "x", "ogr").fields().names() == ["Tên"],
            err)
    clear()


def disk_names(path):
    return QgsVectorLayer(path, "x", "ogr").fields().names()


def test_field_names_limits():
    """A dbf field name has 10 bytes; names of joined columns are not in the file; UTF-8 tables: only a GDAL that knows them."""
    for name, fits in (("Lô_rừng", True), ("Chủ_rừng", False)):                      # 10 and 12 bytes in UTF-8
        old = V.to_tcvn3(name)
        p = make_file(".shp", [b"Keo"], cpg="UTF-8", field=old.encode("utf-8"))
        lyr = opened(p)
        counts, err = convert(lyr, rename=True)
        if lyr.isEditable():
            lyr.commitChanges()
        H.check(f"2 shp UTF-8: field name “{name}” is " + ("renamed" if fits else "refused, not cut"),
                disk_names(p) == [name if fits else old] and (SAVE_AS in err) == (not fits), (err, disk_names(p)))
        clear()
    p = make_file(".shp", latin([V.to_tcvn3("Hà Tây"), "Keo"]))
    lyr = opened(p)
    j = H.layer(["MA:string(20)", V.to_tcvn3("Diện") + ":string(60)"], [["Keo", "Ha"]], name="Noi")
    info = QgsVectorLayerJoinInfo()
    info.setJoinLayer(j)
    info.setJoinFieldName("MA")
    info.setTargetFieldName("TEN")
    lyr.addJoin(info)
    counts, err = convert(lyr, rename=True)
    lyr.commitChanges()
    H.check("2 the name of a joined column does not stop the conversion", on_disk(p) == ["Hà Tây", "Keo"], (err, on_disk(p)))
    clear()
    name = "Diện_tích"
    old = V.to_tcvn3(name)
    p = make_file(".tab", [b"Keo"], charset="UTF-8", field=old.encode("utf-8"))
    lyr = opened(p)
    counts, err = convert(lyr, rename=True)
    if lyr.isEditable():
        lyr.commitChanges()
    new_gdal = int(gdal.VersionInfo("VERSION_NUM")) >= 3130000                      # measured: 3.8 garbles the name, 3.13 not
    H.check("2 tab UTF-8: the field name is whole, new or old", disk_names(p) == ([name] if not err else [old]), disk_names(p))
    H.check("2 tab UTF-8: renamed when GDAL can write it", not (new_gdal and err), err)
    clear()


def test_windows_utf8_code_page():
    """Windows only: with code page 65001 (“Use Unicode UTF-8 for worldwide language support”) the Windows API refuses the
    flags Python's “mbcs” codec passes. Stood in for by a codec that raises the OSError Python makes of it."""
    import codecs

    def encode(_text, _errors="strict"):
        raise OSError(87, "The parameter is incorrect")

    def find(n):
        return codecs.CodecInfo(encode, lambda b, e="strict": (b"", 0), name="mbcs") if n == "mbcs" else None

    codecs.register(find)
    try:
        r = TC._codec("System", "win32")
        H.check("2 System on Windows with code page UTF-8: every letter fits", not r, r)
    finally:
        codecs.unregister(find)


def test_windows_code_page():
    """Windows only: a source without a declared encoding is written in the ANSI code page of the machine. Here the deciding
    function gets the platform; “mbcs” (Windows' own codec) is stood in for by cp1252."""
    import codecs

    fn = getattr(TC, "_codec", None)
    if not H.check("2 encoding name to codec", fn is not None):
        return
    codecs.register(lambda n: codecs.lookup("cp1252") if n == "mbcs" else None)
    H.check("2 System on Windows = ANSI code page", fn("System", "win32") == "cp1252", fn("System", "win32"))
    for n, want in (("UTF-8", ""), ("", ""), (None, ""), ("windows-1252", "cp1252"), ("ISO-8859-1", "latin-1"),
                    ("windows-1258", "cp1258"), ("CP1252", "cp1252"), ("no-such-page", "ascii")):
        H.check(f"2 codec {n!r}", fn(n) == want, fn(n))


def test_refuse_dialog():
    a, b = opened(make_file(".shp", latin(RAW)), "Cu"), opened(gpkg([[r] for r in RAW]), "Moi")
    d = dialog([a, b], tc_dst="unicode", tc_mode="inplace")
    d.run(wait=True)
    t = d.msg.text()
    H.check("2 dialog: tells which layer and what to do, converts the other one", SAVE_AS.lower() in t.lower() and "Cu" in t
            and not a.isEditable() and [f["TEN"] for f in b.getFeatures()] == NAMES, t)
    b.rollBack()
    clear()


# ------------------------------------------------------------------------- 7: conversion and the before-save guard
def _guard_files():
    return (("gpkg", gpkg([[r, "Keo", r] for r in RAW], fields=("TEN:string(60)", "LOAI:string(60)", "CHU:string(60)")), "TEN"),
            ("shp UTF-8", make_file(".shp", [r.encode("utf-8") for r in RAW], cpg="UTF-8"), "TEN"))


def test_survives_save():
    H.check("7 the guard is on by default", MGR.guard.running and S.tcvn_options()["input"])
    plugin = SimpleNamespace(attr_unicode=MGR, named={})
    for name, p, _f in _guard_files():
        lyr = opened(p)
        d = dialog([lyr], plugin, tc_dst="unicode", tc_mode="inplace")
        d.run(wait=True)
        lyr.changeAttributeValue(lyr.getFeatures().__next__().id(), lyr.fields().indexOf("TEN"), "Đỗ Thị Sửu")
        ok = lyr.commitChanges(False)
        H.check(f"7 {name}: Unicode is still there after saving", ok and on_disk(p) == ["Đỗ Thị Sửu"] + NAMES[1:], on_disk(p))
        lyr.changeAttributeValue(lyr.getFeatures().__next__().id(), lyr.fields().indexOf("TEN"), "Vũ Thị Hạnh")
        lyr.commitChanges()
        H.check(f"7 {name}: … and after the next save", on_disk(p)[0] == "Vũ Thị Hạnh", on_disk(p))
        clear()


def test_survives_new_field():
    from qgis.PyQt.QtCore import QVariant
    from qgis.core import QgsField
    p = gpkg([[r] for r in RAW], fields=(V.to_tcvn3("Diện") + ":string(60)",))
    lyr = opened(p)
    counts, err = convert(lyr, rename=True)
    lyr.addAttribute(QgsField("GHI_CHU", QVariant.String if hasattr(QVariant, "String") else 10))
    lyr.commitChanges()
    f = [n for n in QgsVectorLayer(p, "x", "ogr").fields().names() if n.startswith("D")][0]
    H.check("7 renamed column, field added afterwards: still Unicode", f == "Diện" and on_disk(p, f) == NAMES, (f, on_disk(p, f)))
    clear()


def _type_and_save(lyr, text, field="TEN"):
    fid = next(lyr.getFeatures()).id()
    if not lyr.isEditable():
        lyr.startEditing()
    lyr.changeAttributeValue(fid, lyr.fields().indexOf(field), text)
    lyr.commitChanges()


def test_guard_still_works():
    typed, want = "Đỗ Thị Sửu", V.to_tcvn3("Đỗ Thị Sửu")
    for name, p, _f in _guard_files():
        lyr = opened(p)
        _type_and_save(lyr, typed)
        H.check(f"7 {name}, not converted: typed Unicode is saved as TCVN3", on_disk(p) == [want] + RAW[1:], on_disk(p))
        clear()
    for name, p, _f in _guard_files():
        lyr = opened(p)
        convert(lyr)
        lyr.rollBack()
        _type_and_save(lyr, typed)
        H.check(f"7 {name}, conversion rolled back: the guard is back", on_disk(p) == [want] + RAW[1:], on_disk(p))
        clear()
    for name, p, _f in _guard_files():
        lyr = opened(p)
        convert(lyr)
        lyr.undoStack().undo()
        _type_and_save(lyr, typed)
        H.check(f"7 {name}, conversion undone (Ctrl+Z): the guard is back", on_disk(p) == [want] + RAW[1:], on_disk(p))
        clear()
    p = _guard_files()[0][1]
    lyr = opened(p)
    ps = TC.plan(lyr)
    next(x for x in ps if x.name == "CHU").dst = "keep"
    TC.convert_in_place(lyr, ps)
    _type_and_save(lyr, typed, "CHU")
    H.check("7 a column left as TCVN3 is still guarded", on_disk(p, "CHU") == [want] + RAW[1:] and on_disk(p) == NAMES,
            (on_disk(p, "CHU"), on_disk(p)))
    clear()


def test_to_tcvn3_not_encoded_twice():
    """“cỏ” in TCVN3 is written “cá”: the guard must not take the text the conversion wrote for typed Unicode."""
    rows = [[r] for r in RAW] + [["cỏ"], ["Số cũ"]]
    p = gpkg(rows)
    lyr = opened(p)
    convert(lyr, "tcvn3", mixed=True)
    lyr.commitChanges()
    got = [V.to_unicode(x) for x in on_disk(p)]
    H.check("7 mixed column to TCVN3: every word reads the same after saving", got == NAMES + ["cỏ", "Số cũ"], got)
    clear()


def test_legacy_file_keeps_the_guard():
    """The file cannot store Unicode: what is typed after the conversion, before saving, must not become “?”."""
    typed, want = "Đỗ Thị Sửu", V.to_tcvn3("Đỗ Thị Sửu")
    field = QgsField("GHI_CHU", QVariant.String if hasattr(QVariant, "String") else 10, "", 60)
    for name, make in (("shp 0x57", lambda: make_file(".shp", latin(RAW), ldid=0x57)),
                       ("shp cpg 1252", lambda: make_file(".shp", latin(RAW), cpg="1252")),
                       ("tab WindowsLatin1", lambda: make_file(".tab", latin(RAW)))):
        for dst in ("khongdau", "vni"):
            p = make()
            lyr = opened(p)
            counts, err = convert(lyr, dst)
            lyr.addAttribute(field)
            lyr.changeAttributeValue(next(lyr.getFeatures()).id(), lyr.fields().indexOf("GHI_CHU"), typed)
            _type_and_save(lyr, typed)
            H.check(f"7 {name} to {dst}: text typed before saving is kept as TCVN3",
                    on_disk(p)[0] == want == on_disk(p, "GHI_CHU")[0], (counts, err, on_disk(p), on_disk(p, "GHI_CHU")))
            H.check(f"7 {name} to {dst}: the converted cells stay as converted",
                    on_disk(p)[1:] == [VC.from_unicode_to(t, dst) for t in NAMES[1:]], on_disk(p))
            clear()


def test_columns_ticked_earlier():
    """Columns ticked as TCVN3 in an earlier session are remembered: after the conversion they must be forgotten."""
    p = gpkg([[r, "Keo"] for r in RAW], fields=("TEN:string(60)", "LOAI:string(60)"))
    lyr = opened(p)
    S.save_tcvn_layer_state(layer_key(lyr), False, {"TEN", "LOAI"}, set())
    MGR.states.pop(lyr.id(), None)
    d = dialog([lyr], SimpleNamespace(attr_unicode=MGR, named={}), tc_dst="unicode", tc_mode="inplace")
    next(x for x in d.plans_for(lyr) if x.name == "LOAI").dst = "keep"
    d.run(wait=True)
    lyr.commitChanges()
    _type_and_save(lyr, "Đỗ Thị Sửu")
    H.check("7 a column ticked in an earlier session stays Unicode after the conversion",
            on_disk(p) == ["Đỗ Thị Sửu"] + NAMES[1:], on_disk(p))
    H.check("7 a ticked column that was not converted keeps its tick", MGR.state(lyr).include == {"LOAI"}, MGR.state(lyr).include)
    clear()


def test_ticked_in_legacy_file():
    """TCVN3 → plain letters in a file that cannot store Unicode: a ticked column is no longer shown as TCVN3, undo brings it back."""
    for dst, still in (("khongdau", set()), ("tcvn3", {"TEN"})):
        lyr = opened(make_file(".shp", latin(RAW), ldid=0x57))
        st = MGR.state(lyr)
        st.set_on(True)
        st.set_field("TEN", True, False)
        d = dialog([lyr], SimpleNamespace(attr_unicode=MGR, named={}), tc_dst=dst, tc_mode="inplace")

        def shown():
            return {lyr.fields().at(i).name() for i in st.target_fields()}
        d.run(wait=True)
        H.check(f"7 to {dst}: the ticked column", shown() == still, shown())
        while lyr.undoStack().canUndo():
            lyr.undoStack().undo()
        H.check(f"7 to {dst}, undone: shown as TCVN3 again", shown() == {"TEN"} and st.include == {"TEN"}, (shown(), st.include))
        lyr.rollBack()
        clear()


def test_unticked_then_tcvn3():
    """A VNI column that is taken for TCVN3 is unticked by hand and converted to TCVN3: from then on it is a TCVN3 column."""
    typed = "Đỗ Thị Sửu"
    want = V.to_tcvn3(typed)
    for undo in (False, True):
        vni = [VC.from_unicode_to(t, "vni") for t in NAMES]
        p = make_file(".shp", latin(vni), ldid=0x57)
        lyr = opened(p)
        st = MGR.state(lyr)
        st.set_on(True)
        st.set_field("TEN", False, True)
        d = dialog([lyr], SimpleNamespace(attr_unicode=MGR, named={}), tc_dst="tcvn3", tc_mode="inplace")
        d.run(wait=True)
        H.check("7 unticked, then to TCVN3: shown as TCVN3", {lyr.fields().at(i).name() for i in st.target_fields()} == {"TEN"},
                (st.include, st.exclude))
        if undo:
            while lyr.undoStack().canUndo():
                lyr.undoStack().undo()
            H.check("7 undone: unticked again", not st.target_fields() and st.exclude == {"TEN"}, (st.include, st.exclude))
            lyr.rollBack()
        else:
            _type_and_save(lyr, typed)                      # typed before the conversion is saved
            H.check("7 unticked, then to TCVN3: typed before saving", on_disk(p) == [want] + RAW[1:], on_disk(p))
            _type_and_save(lyr, NAMES[0])                   # and in a later edit session
            H.check("7 unticked, then to TCVN3: typed after saving", on_disk(p) == RAW, on_disk(p))
        clear()


def test_written_between_conversion_and_save():
    """Unicode → TCVN3 in a GeoPackage: text written by another tool (field calculator, paste) before the save is TCVN3 too."""
    typed = "Đỗ Thị Sửu"
    p = gpkg([[t] for t in NAMES])
    lyr = opened(p)
    convert(lyr, "tcvn3")
    _type_and_save(lyr, typed)
    H.check("7 to TCVN3, text written before the save", on_disk(p) == [V.to_tcvn3(typed)] + RAW[1:], on_disk(p))
    clear()


def test_ticked_while_unsaved():
    """Converted to VNI, not saved yet: a tick set by hand afterwards counts; the one set before does not."""
    lyr = opened(gpkg([[r, "Keo"] for r in RAW], fields=("TEN:string(60)", "LOAI:string(60)")))
    st = MGR.state(lyr)
    st.set_on(True)
    st.set_field("TEN", True, False)

    def shown():
        return {lyr.fields().at(i).name() for i in st.target_fields()}
    d = dialog([lyr], SimpleNamespace(attr_unicode=MGR, named={}), tc_dst="khongdau", tc_mode="inplace")
    d.run(wait=True)
    one = shown()
    st.set_field("TEN", True, False)
    two = shown()
    lyr.commitChanges()
    H.check("7 ticked again before saving: the tick counts", (one, two, shown()) == (set(), {"TEN"}, {"TEN"}), (one, two, shown()))
    clear()


def test_run_twice():
    p = gpkg([[V.to_tcvn3(t)] for t in ("Lê Văn Tô", "Nguyễn Văn Bé")])
    lyr = opened(p)
    d = dialog([lyr], tc_dst="unicode", tc_mode="inplace")
    d.run(wait=True)
    d.run(wait=True)
    got = [f["TEN"] for f in lyr.getFeatures()]
    H.check("7 Run pressed twice: Unicode is not decoded again", got == ["Lê Văn Tô", "Nguyễn Văn Bé"], got)
    lyr.undoStack().setIndex(0)
    d.run(wait=True)
    got = [f["TEN"] for f in lyr.getFeatures()]
    H.check("7 undone, then Run again: converted again", got == ["Lê Văn Tô", "Nguyễn Văn Bé"], got)
    lyr.rollBack()
    clear()


# ------------------------------------------------------------------------------------------- 3: rows really written
def test_refused_rows():
    long = "Rừng trồng keo lai " * 20                                     # 380 letters: more than a Shapefile field takes
    lyr = H.layer(["TEN:string(0)"], [["a"], [long], ["b"]], name="Lo dai", kind="Point")
    d = dialog([lyr], tc_dst="unicode", tc_mode="file", tc_fmt="shp", tc_dir=os.path.dirname(_path(".x")))
    r = d.run(wait=True)
    n = len(on_disk(r[0]["path"]))
    H.check("3 the count is the number of rows in the file", r[0]["features"] == n == 2, (r[0]["features"], n))
    H.check("3 the refused row is reported", r[0].get("refused") == 1 and "1 đối tượng không ghi được" in d.msg.text(),
            d.msg.text())
    notes = [x for x in LOG.recent() if x["noi"] == "core.textconv:write_copy"]
    H.check("3 the diagnostics name the refusal, not the value", len(notes) == 1 and "keo lai" not in str(notes), notes)
    clear()
    lyr = H.layer(["TEN:string(60)"], [["a"], ["b"]], name="Lo du", kind="Point")
    d = dialog([lyr], tc_fmt="shp", tc_dir=os.path.dirname(_path(".x")))
    r = d.run(wait=True)
    H.check("3 nothing refused: message as before", r[0]["features"] == 2 and "không" not in d.msg.text(), d.msg.text())
    clear()


def test_longer_text_is_written():
    """VNI, VIQR and combining Unicode take more letters than the source: a full field must not cost the whole row."""
    for dst in ("vni", "viqr", "nfd", "cp1258", "unicode"):
        for fmt in ("shp", "tab", "gpkg", "csv"):
            lyr = H.layer(["TEN:string(13)"], [[RAW[0]], ["Keo"]], kind="Point")
            r = TC.write_copy(lyr, lyr.fields(), lyr.crs(), lyr.wkbType(), TC.plan(lyr, dst), _path("." + fmt), fmt)
            back = QgsVectorLayer(r["path"], "x", "ogr")
            if fmt == "tab" and dst in ("vni", "cp1258"):                 # GDAL writes these bytes without naming the charset
                back.setProviderEncoding("windows-1258" if dst == "cp1258" else "ISO-8859-1")
            got = [f["TEN"] for f in back.getFeatures()] if fmt != "csv" or dst not in ("vni", "cp1258") else None
            if got is not None:
                got = [VC.to_unicode_from(x, "nfd" if dst == "cp1258" else dst) for x in got]
            H.check(f"3 {dst} → {fmt}: both rows, whole text", r["features"] == 2 and got in (None, [NAMES[0], "Keo"]),
                    (r["features"], got))
            clear()


def test_tab_fields():
    """MapInfo fields are only as wide as the text needs (GDAL cannot read rows over 32,767 bytes back), and a text over 254
    bytes is cut, not its row dropped."""
    n = 140
    lyr = H.layer([f"F{i}:string(100)" for i in range(n)], [[RAW[0]] * n, ["Keo"] * n], kind="Point")
    r = TC.write_copy(lyr, lyr.fields(), lyr.crs(), lyr.wkbType(), TC.plan(lyr), _path(".tab"), "tab")
    back = [f.attributes() for f in QgsVectorLayer(r["path"], "x", "ogr").getFeatures()]
    H.check("3 tab with 140 text fields can be read back", back == [[NAMES[0]] * n, ["Keo"] * n], (r["features"], str(back)[:80]))
    clear()
    long = "Rừng " + "x" * 275
    lyr = H.layer(["TEN:string(300)"], [[long], ["Keo"]], kind="Point")
    r = TC.write_copy(lyr, lyr.fields(), lyr.crs(), lyr.wkbType(), TC.plan(lyr), _path(".tab"), "tab")
    got = on_disk(r["path"])
    H.check("3 tab: a text over 254 bytes is cut and counted, the row is there", len(got) == 2 and long.startswith(got[0])
            and (r["features"], r["refused"], r["lost"]) == (2, 0, 1), (r, got))
    clear()


def test_lost_letters_in_copy():
    """One file has one encoding: letters that do not fit it are counted, not lost in silence."""
    lyr = H.layer(["TEN:string(60)", "XA:string(60)"], [["Nguyễn Văn Hồ", "Đắk Lắk"], ["Keo", "Ha"]], kind="Point", name="Lo")
    ps = TC.plan(lyr, "unicode")
    next(p for p in ps if p.name == "TEN").dst = "tcvn3"
    r = TC.write_copy(lyr, lyr.fields(), lyr.crs(), lyr.wkbType(), ps, _path(".shp"), "shp")
    H.check("3 letters that the encoding of the copy lacks are counted", r.get("lost") == 1, (r, on_disk(r["path"], "XA")))
    long = "Rừng ở xã Hồ Lễ " * 15                                        # 240 letters, more than 254 bytes in UTF-8
    clear()
    lyr = H.layer(["TEN:string(254)"], [[long], ["Keo"]], kind="Point", name="Lo")
    for fmt, want in (("shp", 1), ("tab", 1), ("gpkg", 0)):
        r = TC.write_copy(lyr, lyr.fields(), lyr.crs(), lyr.wkbType(), TC.plan(lyr), _path("." + fmt), fmt)
        H.check(f"3 {fmt}: text cut by the format is counted",
                r.get("lost") == want and (on_disk(r["path"])[0] == long) == (not want), r)
    d = dialog([lyr], tc_dst="unicode", tc_mode="file", tc_fmt="shp", tc_dir=os.path.dirname(_path(".x")))
    d.run(wait=True)
    H.check("3 dialog tells about cut text", "1 ô không giữ đủ chữ" in d.msg.text(), d.msg.text())
    clear()


# -------------------------------------------------------------------------------------- 22: one file for each layer
def test_unique_paths():
    names = ["Lô rừng", "Lo rung", "LO RUNG", "lô rừng"]
    for fmt in ("shp", "gpkg", "tab"):
        out = os.path.dirname(_path(".x"))
        lyrs = [H.layer(["TEN:string(60)"], [[f"xa {i}"]] * (i + 1), name=n, kind="Point") for i, n in enumerate(names)]
        d = dialog(lyrs, tc_dst="unicode", tc_mode="file", tc_fmt=fmt, tc_dir=out)
        for _k in (1, 2):                                                 # the second run also finds files on the disk
            r = d.run(wait=True)
            paths = [x["path"] for x in r]
            H.check(f"22 {fmt}: every layer has its own file", len({p.lower() for p in paths}) == 4, paths)
            got = sorted((len(on_disk(p)), on_disk(p)[0]) for p in set(paths))
            H.check(f"22 {fmt}: every file holds its own layer", got == [(i + 1, f"xa {i}") for i in range(4)], got)
        clear()


# ------------------------------------------------------------------------------------- 27, 30: message label, button
def test_plain_message():
    evil = "<img src='file:///nowhere/x.png'>"
    lyr = H.layer(["TEN:string(60)"], [[RAW[0]]], name="Lo " + evil, kind="Point")
    d = dialog([lyr], tc_dst="unicode", tc_mode="inplace")
    d.run(wait=True)
    H.check("27 layer and field names in the message are plain text", evil in d.msg.text()
            and d.msg.textFormat() == Qt.TextFormat.PlainText, (d.msg.textFormat(), d.msg.text()))
    lyr.rollBack()
    p = gpkg([[r] for r in RAW])
    lyr = opened(p, "Lo <b>x</b> & y")
    IFACE.mb.clearWidgets()
    _type_and_save(lyr, "Đỗ Thị Sửu")
    t = " ".join(b.toPlainText() for b in IFACE.mb.findChildren(QTextBrowser))
    H.check("27 the guard's message shows the layer name as written", "«Lo <b>x</b> & y»" in t, t)
    IFACE.mb.clearWidgets()
    clear()


def test_display_button():
    lyr, other = opened(gpkg([[r] for r in RAW]), "Lo"), opened(gpkg([["Keo"]]), "Khac")
    hits = []
    plugin = SimpleNamespace(attr_unicode=MGR, named={"tcvn3": SimpleNamespace(trigger=lambda: hits.append(1))})
    before = data_bytes_gpkg = on_disk(lyr.source())
    d = dialog([lyr], plugin)
    n = len(H.ERR)
    d.b_tcvn.click()
    H.check("30 the button runs without an error", len(H.ERR) == n, H.ERR[n:])
    del H.ERR[n:]
    H.check("30 the layer is now shown as Unicode", MGR.state(lyr).on and MGR.state(lyr).show_text(RAW[0]) == NAMES[0])
    H.check("30 other layers are left alone", not MGR.state(other).on)
    H.check("30 the options in Settings open", hits == [1], hits)
    H.check("30 the data is not changed", not lyr.isEditable() and on_disk(lyr.source()) == before == data_bytes_gpkg)
    n = len(H.ERR)
    dialog([lyr]).b_tcvn.click()
    H.check("30 without the plugin: no error", len(H.ERR) == n, H.ERR[n:])
    del H.ERR[n:]
    clear()


for _name, _fn in list(globals().items()):
    if _name.startswith("test_") and callable(_fn):
        H.run(_name, _fn)
        clear()
MGR.stop()
H.done()
