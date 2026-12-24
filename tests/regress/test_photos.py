"""Field photos (preview, open, print, KMZ, album, import), the folder / OCR programs that get started, masked keys.

A photo "on another computer" is a real JPEG here: on Linux a file may be called "\\\\may-la\\anh\\p1.jpg", so the check sees
whether the plugin opened it, without a network. What only Windows or macOS does (explorer, open, PowerShell) is checked
through the functions that build the command, with the platform passed in."""
import builtins
import json
import os
import re
import stat
import struct
import sys

import _head as H
from qgis.core import QgsProject, QgsVectorLayer
from qgis.PyQt import QtWidgets
from qgis.PyQt.QtGui import QImage

from tindong.core import layer_src as LS
from tindong.core import ocr_engines as E
from tindong.core import photos as P
from tindong.core import safe as K
from tindong.ui import layer_need as LN
from tindong.ui import photo_print as PP
from tindong.ui import photos_ui as PU

os.chdir(H.W)
UNC = "\\\\may-la\\anh\\"                      # \\may-la\anh\ — nobody's computer
MARK = 0xFF336699
YES, NO = QtWidgets.QMessageBox.StandardButton.Yes, QtWidgets.QMessageBox.StandardButton.No
ASKED, OPENED, STARTED, TOUCHED, PRINTED = [], [], [], [], []
ANSWER = [NO]


def fake_question(_parent, _title, text, _buttons=None, default=None, *_a, **_kw):
    ASKED.append((text, default))
    return ANSWER[0]


QtWidgets.QMessageBox.question = staticmethod(fake_question)


class Desk:
    @staticmethod
    def openUrl(url):  # noqa: N802
        OPENED.append(url.toLocalFile() or url.toString())
        return True


PU.QDesktopServices = Desk


class NoPreview(QtWidgets.QDialog):
    def exec(self):
        return 0


def fake_preview(_parent, path, _caption):
    """Stands for the print preview, which would wait for the user."""
    PRINTED.append(path)
    return NoPreview(), None, {}


PP.preview_dialog = fake_preview


class Watch:
    """Records every path Python looks at that names the other computer."""

    names = (("stat", os), ("lstat", os), ("isfile", os.path), ("exists", os.path), ("isdir", os.path), ("open", builtins))

    def __enter__(self):
        TOUCHED.clear()
        self.old = [(n, m, getattr(m, n)) for n, m in self.names]
        for n, m, fn in self.old:
            setattr(m, n, (lambda fn: lambda p, *a, **kw: (self.see(p), fn(p, *a, **kw))[1])(fn))
        return self

    @staticmethod
    def see(p):
        if "may-la" in str(p):
            TOUCHED.append(str(p))

    def __exit__(self, *_a):
        for n, m, fn in self.old:
            setattr(m, n, fn)


def jpeg(path, lat=None, lon=None, w=40, h=30):
    """A small JPEG; with lat / lon an EXIF block with a position, a time and a camera name."""
    im = QImage(w, h, QImage.Format.Format_RGB32)
    im.fill(MARK)
    im.save("tmp_out.jpg", "JPG", 95)
    with open("tmp_out.jpg", "rb") as f:
        data = f.read()
    os.remove("tmp_out.jpg")
    if lat is not None:
        def dms(v):
            d = int(v)
            m = int((v - d) * 60)
            return struct.pack("<6I", d, 1, m, 1, round(((v - d) * 60 - m) * 60 * 1000), 1000)

        # one IFD: (tag, type, count, 4-byte value or bytes stored after the IFD)
        def ifd(at, ents):
            out, extra, pos = struct.pack("<H", len(ents)), b"", at + 2 + 12 * len(ents) + 4
            for tag, typ, n, val in ents:
                if len(val) > 4:
                    out += struct.pack("<HHII", tag, typ, n, pos + len(extra))
                    extra += val + (b"\0" if len(val) % 2 else b"")
                else:
                    out += struct.pack("<HHI", tag, typ, n) + val.ljust(4, b"\0")
            return out + struct.pack("<I", 0) + extra

        when = b"2026:12:01 08:15:30\0"
        exif_at = 8 + 2 + 12 * 3 + 4 + 8
        gps_at = exif_at + 2 + 12 + 4 + 20
        main = ifd(8, [(0x010F, 2, 8, b"MayThu1\0"), (0x8769, 4, 1, struct.pack("<I", exif_at)),
                       (0x8825, 4, 1, struct.pack("<I", gps_at))])
        tiff = (b"II*\0" + struct.pack("<I", 8) + main + ifd(exif_at, [(0x9003, 2, 20, when)])
                + ifd(gps_at, [(1, 2, 2, b"N\0"), (2, 5, 3, dms(lat)), (3, 2, 2, b"E\0"), (4, 5, 3, dms(lon))]))
        app1 = b"Exif\0\0" + tiff
        data = data[:2] + b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + data[2:]
    with open(path, "wb") as f:
        f.write(data)
    return path


FIELDS = ["ten_anh:string(80)", "duong_dan:string(250)", "thoi_gian:string(20)", "lo:string(60)", "xa:string(60)",
          "huong:double", "ghi_chu:string(120)"]


def photos_layer(rows, name="Anh thu"):
    """rows: (name, path, time, lot, commune, direction, note)."""
    return H.layer(FIELDS, rows, name=name, crs="EPSG:4326", kind="Point")


def reset(answer=NO):
    for x in (ASKED, OPENED, STARTED, TOUCHED, PRINTED):
        x.clear()
    ANSWER[0] = answer
    getattr(P, "_AGREED", set()).clear()
    QgsProject.instance().clear()


def dock_on(lyr):
    ifc = H.Iface()
    d = PU.PhotoDock(ifc)
    d.set_layer(lyr)
    d.show()
    d.iface = ifc
    return d


def shown(d) -> bool:
    pm = d.img.pixmap()
    return pm is not None and not pm.isNull()


# ------------------------------------------------------------------------------------------------ #17 album
def t_album():
    reset()
    p1, p2 = jpeg(os.path.join(H.W, "a1.jpg")), jpeg(os.path.join(H.W, "a2.jpg"))
    lot = 'Lô <b>12"</b> & Đồi Chè <img src=x>'
    lyr = photos_layer([("a1.jpg", p1, "2026-12-01 08:00:00", lot, "Xã Thử", 90.0, "ghi <i>chú</i>"),
                        ("a2.jpg", p2, "2026-12-01 08:05:00", None, "Xã Thử", None, None)], name="Ảnh <u>thử</u>")
    out = PU.export_album(None, lyr, os.path.join(H.W, "album"))
    H.check("album: index.html written", out and os.path.isfile(out), out)
    html = open(out, encoding="utf-8").read()
    srcs = re.findall(r"<img src='([^']+)'", html)
    H.check("album: both pictures are in the page", len(srcs) == 2, srcs)
    for s in srcs:
        im = QImage(os.path.join(os.path.dirname(out), s))
        H.check(f"album: {s} opens from the page's folder", not im.isNull() and im.width() == 40, s)
    H.check("album: no stray folder", sorted(os.listdir(os.path.dirname(out))) == ["anh", "index.html"],
            os.listdir(os.path.dirname(out)))
    H.check("album: lot name escaped", K.esc(lot) in html and lot not in html and "<img src=x>" not in html)
    H.check("album: note and title escaped", "ghi &lt;i&gt;chú&lt;/i&gt;" in html and "<u>" not in html)
    # the default folder has only the date in its name: a second album of the day does not mix with the first one
    pick = PU._td_QFileDialog.getExistingDirectory
    PU._td_QFileDialog.getExistingDirectory = staticmethod(lambda *_a, **_k: H.W)
    try:
        a, b = PU.export_album(None, lyr), PU.export_album(None, lyr)
    finally:
        PU._td_QFileDialog.getExistingDirectory = pick
    H.check("album: a second one the same day has its own folder", a and b and a != b and os.path.isfile(a), (a, b))


# ------------------------------------------------------------------------------------------------ #12 #38 open file, folder
def t_open():
    reset()
    good, bat = jpeg(os.path.join(H.W, "tot.JPG")), os.path.join(H.W, "may.bat")
    hidden, dots = os.path.join(H.W, ".bat"), os.path.join(H.W, "x.jpg.exe. ")
    for p in (bat, hidden, dots):
        open(p, "w").close()
    folder_jpg = os.path.join(H.W, "thu_muc.jpg")
    os.makedirs(folder_jpg, exist_ok=True)
    rows = [("tot", good), ("bat", bat), ("hidden", hidden), ("dots", dots), ("folder", folder_jpg),
            ("gone", os.path.join(H.W, "khong_co.jpg")), ("inside", os.path.join(good, "a.jpg")), ("empty", None)]
    lyr = photos_layer([(n, p, None, None, None, 0.0, None) for n, p in rows])
    d = dock_on(lyr)
    ids = {f["ten_anh"]: f.id() for f in lyr.getFeatures()}
    for n, want in (("tot", [good]), ("bat", []), ("hidden", []), ("dots", []), ("folder", []), ("gone", []), ("empty", [])):
        d.show_fid(ids[n])
        OPENED.clear()
        d.open_file()
        H.check(f"open file: {n}", OPENED == want, OPENED)
        H.check(f"open file: {n} says why", bool(want) or "Không mở được ảnh" in d.info.text(), d.info.text())
    for n, want in (("tot", [H.W]), ("inside", []), ("empty", [])):
        d.show_fid(ids[n])
        OPENED.clear()
        d.open_folder()
        H.check(f"open folder: {n}", OPENED == want, OPENED)
    # macOS: a "folder" called X.app is a program
    app = os.path.join(H.W, "May.app")
    os.makedirs(app, exist_ok=True)
    lyr2 = photos_layer([("a", os.path.join(app, "a.jpg"), None, None, None, 0.0, None)])
    d.set_layer(lyr2)
    d.step(1)
    OPENED.clear()
    plat, sys.platform = sys.platform, "darwin"
    proc = getattr(PU, "QProcess", None)
    PU.QProcess = type("QP", (), {"startDetached": staticmethod(lambda prog, args: STARTED.append((prog, args)))})
    try:
        d.open_folder()
    finally:
        sys.platform = plat
        PU.QProcess = proc
    H.check("open folder: a macOS bundle is shown, not started", not OPENED and STARTED == [("open", ["-R", app])],
            (OPENED, STARTED))
    d.close()


# ------------------------------------------------------------------------------------------------ #19 #43 other computers
def t_decide():
    p = UNC + "p1.jpg"
    f = P.may_open
    asked = []

    def ask(yes):
        return lambda host: (asked.append(host), yes)[1]

    P._AGREED.clear()
    H.check("decide: photo on this computer", f(r"C:\anh\a.jpg") and f("Z:/a.jpg") and f("/home/a.jpg") and f("") and f(None))
    H.check("decide: another computer, nobody to ask", not f(p) and not f("//may-la/anh/a.jpg") and not f("file://may-la/a.jpg"))
    H.check("decide: layer on the same computer", f(p, ["C:/x.gpkg", r"\\MAY-LA\gis\lop.gpkg"]) and f(p, ["//may-la/gis/da.qgz"]))
    H.check("decide: layer on a third computer", not f(p, [r"\\may-khac\gis\lop.gpkg", "", None]))
    H.check("decide: a web address does not open the door to file sharing",
            not f(p, ["https://may-la/lop.geojson", "/vsicurl/https://may-la/lop.gpkg"]))
    H.check("decide: refused", not f(p, (), ask(False)) and asked == ["may-la"] and not f(p), asked)
    H.check("decide: agreed once, then no question", f(p, (), ask(True)) and f(r"\\MAY-LA\khac\b.jpg", (), ask(False))
            and len(asked) == 2, asked)
    H.check("decide: agreement is for that computer only", not f(r"\\may-khac\a.jpg"))
    P._AGREED.clear()


def t_network():
    reset()
    jpeg(UNC + "p1.jpg")
    jpeg(UNC + "p2.jpg")
    here = jpeg(os.path.join(H.W, "o_day.jpg"))
    lyr = photos_layer([("p1", UNC + "p1.jpg", "1", "L1", "X", 0.0, None), ("p2", UNC + "p2.jpg", "2", "L2", "X", 0.0, None),
                        ("o_day", here, "3", "L3", "X", 0.0, None)])
    d = dock_on(lyr)
    with Watch():
        d.step(1)
        H.check("network: preview does not open the photo", not shown(d) and not TOUCHED, TOUCHED)
        H.check("network: preview names the computer, no question by itself", "may-la" in d.img.text() and not ASKED,
                (d.img.text(), ASKED))
        d.open_file()
        d.open_folder()
        ok = d.print_photo()
        H.check("network: buttons ask, default No, nothing touched on No",
                len(ASKED) == 3 and all(a[1] == NO and "may-la" in a[0] for a in ASKED)
                and not OPENED and not TOUCHED and not ok and not PRINTED,
                (ASKED, OPENED, TOUCHED, PRINTED))
        b = getattr(d, "b_net", None)
        H.check("network: the preview offers a button", b is not None and b.isVisibleTo(d))
        ASKED.clear()
        k, a = PU.export_kmz(None, lyr, os.path.join(H.W, "m1.kmz")), PU.export_album(None, lyr, os.path.join(H.W, "m1"))
        H.check("network: exports ask once per computer and leave its photos out on No",
                len(ASKED) == 2 and not TOUCHED and os.path.getsize(k) and len(os.listdir(os.path.join(H.W, "m1", "anh"))) == 1,
                (ASKED, TOUCHED))
        H.check("network: the album still lists the photos left out", open(a, encoding="utf-8").read().count("class='c'") == 3)
    d.step(2)
    H.check("network: a photo on this computer is shown as before", shown(d) and not (b and b.isVisibleTo(d)))
    d.step(1)
    ASKED.clear()
    ANSWER[0] = YES
    if b is not None:
        b.click()
    H.check("network: after Yes the photo is shown", shown(d) and len(ASKED) == 1 and not b.isVisibleTo(d), ASKED)
    d.step(1)
    H.check("network: the next photo there needs no question", shown(d) and len(ASKED) == 1)
    H.check("network: … nor does printing it", d.print_photo() and PRINTED == [UNC + "p2.jpg"] and len(ASKED) == 1, PRINTED)
    a = PU.export_album(None, lyr, os.path.join(H.W, "m2"))
    H.check("network: export after Yes has all pictures", a and len(os.listdir(os.path.join(H.W, "m2", "anh"))) == 3
            and len(ASKED) == 1)
    # the project file is on that computer
    reset()
    jpeg(UNC + "p1.jpg")
    lyr = photos_layer([("p1", UNC + "p1.jpg", "1", "L1", "X", 0.0, None)])
    QgsProject.instance().setFileName("//MAY-LA/gis/du_an.qgz")
    d.set_layer(lyr)
    d.step(1)
    H.check("network: project on the same computer: shown, no question", shown(d) and not ASKED, ASKED)
    PU.export_album(None, lyr, os.path.join(H.W, "m3"))
    H.check("network: … exported too", len(os.listdir(os.path.join(H.W, "m3", "anh"))) == 1 and not ASKED, ASKED)
    d.close()


def t_known_files():
    """The files taken as 'opened by the user' are the project's and the layer's own."""
    reset()
    QgsProject.instance().setFileName("//nas1/gis/du_an.qgz")
    lyr = QgsVectorLayer("//nas2/gis/lop.gpkg|layername=anh", "x", "ogr")
    got = [K.remote_host(p) for p in PU.known_files(lyr)]
    H.check("known files: project and layer", sorted(got) == ["nas1", "nas2"], got)
    H.check("known files: no layer", len(list(PU.known_files(None))) == 1)


def t_print_direct():
    reset()
    jpeg(UNC + "p1.jpg")
    f = next(photos_layer([("p1", UNC + "p1.jpg", "1", "L1", "X", 0.0, None)]).getFeatures())
    with Watch():
        ok = PP.print_feature(None, f)
    H.check("print: a network photo nobody agreed to is not touched", not ok and not PRINTED and not TOUCHED, (PRINTED, TOUCHED))
    here = jpeg(os.path.join(H.W, "in.jpg"))
    f = next(photos_layer([("p1", here, "1", "L1", "X", 0.0, None)]).getFeatures())
    H.check("print: a photo on this computer goes to the preview", PP.print_feature(None, f) and PRINTED == [here], PRINTED)


def t_info():
    reset()
    p1 = jpeg(os.path.join(H.W, "i1.jpg"))
    lyr = photos_layer([('<img src="//may-la/x.png">', p1, "2026-12-01 08:00:00", "<i>L1</i>", "A & <u>B</u>", 45.0, "một"),
                        ("i2", p1, "2026-12-01 09:00:00", "L2", "X", None, "hai")])
    d = dock_on(lyr)
    d.step(1)
    t = d.info.text()
    H.check("info: values are escaped", "<img" not in t and "<i>" not in t and "<u>" not in t and "&lt;img" in t, t)
    H.check("info: still says name, lot, commune, direction", "<b>" in t and "lô" in t and "A &amp;" in t and "45°" in t, t)
    d.step(1)
    H.check("info: photo without a direction", "i2" in d.info.text() and "hướng" not in d.info.text(), d.info.text())
    H.check("info: note of that photo is shown", d.note.toPlainText() == "hai", d.note.toPlainText())
    # map tip of an imported layer: the same values as HTML
    from qgis.core import QgsExpression, QgsExpressionContext, QgsExpressionContextUtils

    PU.style_layer(lyr)
    f = next(lyr.getFeatures())
    ctx = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(lyr))
    ctx.setFeature(f)
    tip = QgsExpression.replaceExpressionText(lyr.mapTipTemplate(), ctx)
    H.check("map tip: values are escaped", tip.count("<img") == 1 and "<i>" not in tip and "&lt;i>L1" in tip, tip)
    d.close()


def t_text_columns():
    """A result file in CSV has only text columns: a photo without a direction has "" there, not NULL. The panel must not
    keep the text and the note of the photo shown before, because “Lưu ghi chú” writes the note box to the new one."""
    reset()
    p1 = jpeg(os.path.join(H.W, "c1.jpg"))
    lyr = H.layer([f.replace("double", "string(20)") for f in FIELDS],
                  [("c1", p1, "2026-12-01 08:00:00", "L1", "X", "45.0", "một"),
                   ("c2", p1, "2026-12-01 09:00:00", "L2", "X", "", "")],
                  name="Anh csv", crs="EPSG:4326", kind="Point")
    d = dock_on(lyr)
    d.step(1)
    H.check("text columns: direction shown", "45°" in d.info.text(), d.info.text())
    d.step(1)
    H.check("text columns: photo without a direction", "c2" in d.info.text() and "hướng" not in d.info.text(), d.info.text())
    H.check("text columns: the note box is that of the photo shown", d.note.toPlainText() == "", d.note.toPlainText())
    out = PU.export_kmz(None, lyr, os.path.join(H.W, "csv.kmz"))
    H.check("text columns: KMZ written", os.path.getsize(out) > 0)
    d.close()


def t_removed():
    """The photo layer is taken out of the project while the panel still shows one of its photos."""
    reset()
    jpeg(UNC + "p1.jpg")
    lyr = photos_layer([("p1", UNC + "p1.jpg", "1", "L1", "X", 0.0, None)])
    d = dock_on(lyr)
    d.step(1)
    QgsProject.instance().removeMapLayer(lyr.id())
    del lyr
    H.pump()
    d.open_file()
    d.open_folder()
    d.print_photo()
    H.check("layer removed: buttons ask as before, nothing opened on No", len(ASKED) == 3 and not OPENED and not PRINTED, ASKED)
    ANSWER[0] = YES
    d.show_net()
    H.check("layer removed: the photo can still be shown", shown(d) and len(ASKED) == 4, ASKED)
    d.layer = None
    d.close()


# ------------------------------------------------------------------------------------------------ #20 what a photo file may be
def t_formats():
    reset()
    from osgeo import gdal

    ok = jpeg(os.path.join(H.W, "f_ok.jpg"), 21.5, 104.25)
    ph = P.read_photo(ok)
    H.check("read: EXIF of a JPEG", ph.has_pos and abs(ph.lat - 21.5) < 1e-6 and abs(ph.lon - 104.25) < 1e-6
            and ph.make == "MayThu1" and ph.taken is not None and ph.width == 40, ph)
    im = QImage(12, 10, QImage.Format.Format_RGB32)
    im.fill(MARK)
    for ext in ("png", "tif", "webp"):
        p = os.path.join(H.W, "f_ok." + ext)
        if im.save(p):
            H.check(f"read: {ext} opens", P.read_photo(p).width == 12 and P._thumb_bytes(p, 100), P.read_photo(p).reason)
        renamed = os.path.join(H.W, f"f_{ext}_doi_ten.jpg")
        im.save(renamed, ext.upper())
        H.check(f"read: {ext} renamed to .jpg opens", P.read_photo(renamed).width == 12)
    vrt = os.path.join(H.W, "f_vrt.jpg")
    with open(vrt, "w") as f:
        f.write('<VRTDataset rasterXSize="40" rasterYSize="30"><VRTRasterBand dataType="Byte" band="1"><SimpleSource>'
                f'<SourceFilename relativeToVRT="0">{ok}</SourceFilename><SourceBand>1</SourceBand></SimpleSource>'
                '</VRTRasterBand></VRTDataset>')
    asc = os.path.join(H.W, "f_asc.jpg")
    with open(asc, "w") as f:
        f.write("ncols 2\nnrows 2\nxllcorner 0\nyllcorner 0\ncellsize 1\n1 2\n3 4\n")
    H.check("read: the test VRT is one GDAL would open", gdal.Open(vrt) is not None)
    for p in (vrt, asc):
        ph = P.read_photo(p)
        H.check(f"read: {os.path.basename(p)} is not opened as a photo", ph.width == 0 and ph.reason, (ph.width, ph.reason))
    # an SVG called .jpg would make Qt load the files it names
    svg = os.path.join(H.W, "f_svg.jpg")
    with open(svg, "w") as f:
        f.write('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="20" height="20">'
                f'<image xlink:href="{ok}" x="0" y="0" width="20" height="20"/></svg>')
    H.check("picture: an SVG named .jpg is not drawn (export)", P._thumb_bytes(svg, 100) is None)
    H.check("picture: … nor printed", PP.load_image(svg).isNull())
    lyr = photos_layer([("svg", svg, "1", None, None, 0.0, None), ("ok", ok, "2", None, None, 0.0, None)])
    d = dock_on(lyr)
    d.step(1)
    H.check("picture: … nor previewed", not shown(d))
    d.step(1)
    H.check("picture: a JPEG is previewed, exported, printed", shown(d) and P._thumb_bytes(ok, 100)
            and PP.load_image(ok).width() == 40)
    d.close()


# ------------------------------------------------------------------------------------------------ #39 #45 import
def tables(path) -> list:
    from osgeo import ogr

    ds = ogr.Open(path)
    return sorted(ds.GetLayer(i).GetName() for i in range(ds.GetLayerCount())) if ds is not None else []


def notes(path) -> list:
    lyr = QgsVectorLayer(path + ("|layername=anh_thuc_dia" if path.endswith(".gpkg") else ""), "x", "ogr")
    return [str(f["ghi_chu"]) for f in lyr.getFeatures()] if lyr.isValid() else ["?"]


def write_note(path, text):
    lyr = QgsVectorLayer(path + ("|layername=anh_thuc_dia" if path.endswith(".gpkg") else ""), "x", "ogr")
    i = lyr.fields().indexOf("ghi_chu")
    lyr.dataProvider().changeAttributeValues({f.id(): {i: text} for f in lyr.getFeatures()})


def t_import():
    reset()
    src = os.path.join(H.W, "nhap")
    os.makedirs(src, exist_ok=True)
    jpeg(os.path.join(src, "n1.jpg"), 21.5, 104.25)

    def dlg(fmt="gpkg"):
        d = PU.ImportDialog(None)
        d.fmt.setCurrentIndex(d.fmt.findData(fmt))
        d.folder.setText(src)
        return d

    d = dlg()
    lyr = d.start(wait=True)
    first = d.out.text()
    H.check("import: default file written", os.path.isfile(first) and lyr is not None and lyr.featureCount() == 1, d.msg.text())
    write_note(first, "ghi chu buoi sang")
    lyr2 = d.start(wait=True)
    second = d.out.text()
    H.check("import: second import the same day keeps the first file", notes(first) == ["ghi chu buoi sang"], notes(first))
    H.check("import: … and writes its own, shown in the box, no question", second != first and os.path.isfile(second)
            and lyr2.source().startswith(second) and not ASKED, (second, ASKED))
    d3 = dlg()
    d3.start(wait=True)
    H.check("import: a new dialog finds a free name too", d3.out.text() not in (first, second) and notes(first) ==
            ["ghi chu buoi sang"], d3.out.text())
    for fmt, side in (("shp", ".dbf"), ("tab", ".dat"), ("geojson", ".geojson")):
        d = dlg(fmt)
        ext = PU.OUT_FORMATS[fmt][1]
        typed = os.path.join(H.W, "go_tay" + ext)
        with open(typed[:-len(ext)] + side, "w") as f:
            f.write("du lieu cu")
        d.out.setText(typed)
        ASKED.clear()
        ANSWER[0] = NO
        H.check(f"import {fmt}: a typed existing name asks, default No, and No keeps the file",
                d.start(wait=True) is None and len(ASKED) == 1 and ASKED[0][1] == NO and "go_tay" in ASKED[0][0]
                and open(typed[:-len(ext)] + side).read() == "du lieu cu" and d.b_go.isEnabled(), ASKED)
        ANSWER[0] = YES
        lyr = d.start(wait=True)
        H.check(f"import {fmt}: Yes replaces it", lyr is not None and lyr.featureCount() == 1 and lyr.providerType() == "ogr",
                d.msg.text())
    # a name typed without the extension is the same file
    d = dlg()
    old = os.path.join(H.W, "kho.gpkg")
    other = H.layer(["a:string(10)"], [("x",)], name="khac", kind="Point", add=False)
    from qgis.core import QgsVectorFileWriter

    o = QgsVectorFileWriter.SaveVectorOptions()
    o.driverName, o.layerName = "GPKG", "ranh_lo"
    QgsVectorFileWriter.writeAsVectorFormatV3(other, old, QgsProject.instance().transformContext(), o)
    for typed in (old[:-5], old):
        d.out.setText(typed)
        ASKED.clear()
        ANSWER[0] = NO
        H.check(f"import gpkg: {os.path.basename(typed)}: asks, No keeps it", d.start(wait=True) is None and len(ASKED) == 1
                and tables(old) == ["ranh_lo"], (ASKED, tables(old)))
    ANSWER[0] = YES
    lyr = d.start(wait=True)
    H.check("import gpkg: Yes adds the photo layer, other tables stay", tables(old) == ["anh_thuc_dia", "ranh_lo"]
            and lyr is not None and lyr.featureCount() == 1, (tables(old), d.msg.text()))
    lyr = d.start(wait=True)
    H.check("import gpkg: again: photo layer replaced, other tables stay", tables(old) == ["anh_thuc_dia", "ranh_lo"]
            and len(ASKED) == 3, (tables(old), len(ASKED)))
    # chosen in the save dialog, which has already asked about the existing file
    pick = PU._td_QFileDialog.getSaveFileName
    PU._td_QFileDialog.getSaveFileName = staticmethod(lambda *_a, **_k: (old, ""))
    ASKED.clear()
    try:
        d._pick_out()
    finally:
        PU._td_QFileDialog.getSaveFileName = pick
    lyr = d.start(wait=True)
    H.check("import: no second question for a file agreed to in the save dialog", lyr is not None and not ASKED, ASKED)
    d.start(wait=True)
    H.check("import: … but that answer is for one import", len(ASKED) == 1, ASKED)
    texts = " ".join(w.text() for w in d.findChildren(QtWidgets.QLabel))
    H.check("import: the dialog says what the file keeps", "đường dẫn đầy đủ" in texts, texts[-300:])


def t_import_net():
    """Photos the user imports from another computer need no question afterwards in the same session."""
    reset()
    folder = "\\\\may-la\\kho"
    os.makedirs(folder, exist_ok=True)
    p = jpeg(os.path.join(folder, "n9.jpg"), 21.5, 104.25)
    d = PU.ImportDialog(None)
    d.folder.setText(folder)
    d.out.setText(os.path.join(H.W, "tu_mang.gpkg"))
    lyr = d.start(wait=True)
    k = dock_on(lyr)
    k.step(1)
    H.check("import from a network folder: preview without a question", shown(k) and not ASKED, (p, ASKED))
    k.close()
    reset()
    lyr = photos_layer([("n9.jpg", "/cu/n9.jpg", "1", None, None, 0.0, None)])
    H.check("relink to a network folder", PU.relink_layer(lyr, folder) == 1)
    k = dock_on(lyr)
    k.step(1)
    H.check("relink to a network folder: preview without a question", shown(k) and not ASKED, ASKED)
    k.close()
    lyr.rollBack()


# ------------------------------------------------------------------------------------------------ #32 folder commands
def t_folder_cmd():
    f = LS.open_folder_command
    for p in (r"D:\proj\.bat", r"D:\proj\lo.shp", "D:/proj/chay", r"D:\proj\x.hta"):
        prog, args = f(p, "win32", select=True)
        H.check(f"explorer: {p} is only selected", args == ["/select,", p.replace("/", "\\")], args)
    prog, args = f(r"D:\proj", "win32", select=False)
    H.check("explorer: a folder is opened", args == [r"D:\proj"], args)
    H.check("explorer: the one of Windows, by its full path", re.match(r"(?i)[a-z]:\\.*\\explorer\.exe$", prog), prog)
    H.check("open: a file is revealed", f("/x/lo.shp", "darwin", select=True) == ("open", ["-R", "/x/lo.shp"]))
    for p in ("/x/May.app", "/x/May.APP/", "/x/a.prefPane", "/x/lo.gdb"):
        H.check(f"open: {p} is revealed, not started", f(p, "darwin", select=False)[1][0] == "-R", f(p, "darwin", select=False))
    H.check("open: a plain folder is opened", f("/x/ban do", "darwin", select=False) == ("open", ["/x/ban do"]))
    H.check("xdg-open: the folder of a file", f("/x/.desktop", "linux", select=True) == ("xdg-open", ["/x"]),
            f("/x/.desktop", "linux", select=True))
    H.check("xdg-open: a folder", f(H.W, "linux", select=False) == ("xdg-open", [H.W]))
    # hub: a layer whose file is called ".bat"
    from tindong.ui.hub import Hub

    reset()
    bat = os.path.join(H.W, ".bat")
    open(bat, "w").close()

    class Fake:
        iface = None
        launched = []

        def launch(self, prog, args):
            STARTED.append((prog, args))

    lyr = QgsVectorLayer(bat, "x", "ogr")
    plat, sys.platform = sys.platform, "win32"
    try:
        Hub.open_folder(Fake(), [lyr])
    finally:
        sys.platform = plat
    H.check("hub: the layer's file is selected, not opened", len(STARTED) == 1 and STARTED[0][1][0] == "/select,"
            and len(STARTED[0][1]) == 2, STARTED)
    # neither a plain file nor a folder (on Windows: some links): never handed to Explorer to open
    STARTED.clear()
    odd = os.path.join(H.W, "la.shp")
    os.mkfifo(odd)
    src, LS.layer_source = LS.layer_source, lambda _l: LS.SourceInfo("file", path=odd, exists=True)
    plat, sys.platform = sys.platform, "win32"
    try:
        Hub.open_folder(Fake(), [lyr])
    finally:
        sys.platform = plat
        LS.layer_source = src
    H.check("hub: … also when it is not a plain file", len(STARTED) == 1 and STARTED[0][1][0] == "/select,", STARTED)


# ------------------------------------------------------------------------------------------------ #11 OCR programs
def t_ocr():
    bad = os.path.join(H.W, "du_an_la")
    good = os.path.join(H.W, "bin")
    os.makedirs(bad, exist_ok=True)
    os.makedirs(good, exist_ok=True)

    def exe(folder, name):
        os.makedirs(folder, exist_ok=True)
        p = os.path.join(folder, name)
        with open(p, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        return p

    for n in ("powershell", "tesseract"):
        exe(bad, n)
    env = dict(os.environ)
    ran = []

    class Sub:
        TimeoutExpired = E.subprocess.TimeoutExpired

        @staticmethod
        def run(args, **_kw):
            ran.append(args[0])
            raise OSError("not started")

    os.chdir(bad)
    old, avail = E.subprocess, E.windows_available
    try:
        # Windows looks in the current folder first; PATH with "." does the same here
        os.environ["PATH"] = os.pathsep.join([".", "", bad, env["PATH"]])
        H.check("tesseract: not the one in the current folder", E.tesseract_path() is None, E.tesseract_path())
        t = exe(good, "tesseract")
        os.environ["PATH"] = os.pathsep.join([".", good])
        H.check("tesseract: the one in a folder of PATH", E.tesseract_path() == t, E.tesseract_path())
        os.environ["PATH"] = "."
        os.environ.pop("LOCALAPPDATA", None)
        exe(os.path.join(bad, "Programs", "Tesseract-OCR"), "tesseract.exe")
        H.check("tesseract: no Programs folder of the current folder", E.tesseract_path() is None, E.tesseract_path())
        E.subprocess, E.windows_available = Sub, lambda: True
        os.environ["PATH"] = os.pathsep.join([".", bad])
        r = E.run_windows("x.png")
        H.check("powershell: the one in the current folder is never started", r.error and not ran, (ran, r.error))
        full = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
        real, E.powershell_path = getattr(E, "powershell_path", None), lambda: full
        try:
            E.run_windows("x.png")
        finally:
            E.powershell_path = real
        H.check("powershell: the full path is what gets started", ran[-1:] == [full], ran)
    finally:
        E.subprocess, E.windows_available = old, avail
        os.environ.clear()
        os.environ.update(env)
        os.chdir(H.W)
    full = r"\System32\WindowsPowerShell\v1.0\powershell.exe"
    for e, want in (({"SystemRoot": r"D:\Win"}, r"D:\Win"), ({}, r"C:\Windows"), ({"SystemRoot": ""}, r"C:\Windows"),
                    ({"SystemRoot": "Win"}, r"C:\Windows"), ({"windir": r"E:\W"}, r"E:\W")):
        got = E.powershell_path(e, exists=lambda _p: True)
        H.check(f"powershell: full path with {e}", got == want + full, got)
    H.check("powershell: none when Windows has none", E.powershell_path({}, exists=lambda _p: False) is None)
    H.check("ocr: engines still listed", E.available()["builtin"] is True and E.available()["windows"] is (os.name == "nt"))


# ------------------------------------------------------------------------------------------------ #6 #28 keys
def t_mask():
    m = LS.mask_secrets
    s = "S3cr3tV4lue"
    names = ("X-Amz-Credential", "X-Amz-Signature", "X-Amz-Security-Token", "x-amz-signature", "X-Goog-Signature",
             "X-Goog-Credential", "tk", "TK", "sig", "Sig", "signature", "SAS", "AWSAccessKeyId", "Key-Pair-Id", "Policy",
             "id_token", "refresh_token", "apiToken", "jwt", "hmac", "client_secret", "api_key", "apiKey", "access_token",
             "Ocp-Apim-Subscription-Key", "GoogleAccessId", "key", "token", "password", "secretKey", "app_code")
    for n in names:
        plain = m(f"https://h.vn/a.tif?layer=lo&{n}={s}&zmax=19")
        H.check(f"mask {n}", s not in plain and "layer=lo" in plain and "zmax=19" in plain and f"{n}=***" in plain, plain)
        enc = m(f"type=xyz&url=https://h.vn/%7Bz%7D.png%3Flayer%3Dlo%26{n}%3D{s}%26style%3Dxanh&zmax=19")
        H.check(f"mask {n} url-encoded", s not in enc and "layer%3Dlo" in enc and "style%3Dxanh" in enc and "zmax=19" in enc, enc)
    twice = m(f"/vsicurl?url=https%253A%252F%252Fh%252Fa.tif%253FX-Amz-Signature%253D{s}%2526x%253D1")
    H.check("mask encoded twice", s not in twice, twice)
    H.check("mask: an encoded & inside a value belongs to it", s not in m(f"https://h/a?sig=ab%26{s}&x=1"))
    H.check("mask after #", s not in m(f"https://h/a#access_token={s}"))
    for u in ("https://h.vn/wms?SERVICE=WMS&LAYERS=lo&STYLES=&CRS=EPSG:3857&FORMAT=image/png&tilePixelRatio=1&zmin=0",
              "https://h.vn/{z}/{x}/{y}.png?quadkey={q}&monkey=1&design=2&task=3&stk=4&se=2026&sp=r&sv=2020-08-04&sr=b",
              "dbname='kho' host=may1 port=5432 key='fid' table=\"public\".\"lo\" (geom)",
              r"C:\du an\tokens\lo.shp|layername=lo", ""):
        H.check(f"mask leaves {u[:60]!r}", m(u) == u, m(u))
    for v in (r"password='a\'b c'", "password='a b'", "password=ab", 'password="a b"', "PWD=ab", r"password='a\\' x=1"):
        got = m("host=h user='u' " + v + " sslmode=disable")
        H.check(f"mask {v}", got.startswith("host=h user='u' pass") or got.startswith("host=h user='u' PWD"), got)
        H.check(f"mask {v}: nothing left", not re.search(r"\ba|b\b.*sslmode|b c", got.split("***", 1)[-1].replace(
            "sslmode=disable", "")), got)
    H.check("mask user:password@", m("https://u:p4ss@h/x") == "https://u:***@h/x")
    for uri, prov, want in (
            (f"/vsicurl/https://h.vn/a.gpkg?X-Amz-Credential={s}&X-Amz-Signature={s}|layername=lo", "ogr", "h.vn/a.gpkg"),
            (f"/vsicurl?url=https%3A%2F%2Fh.vn%2Fa.gpkg%3FX-Amz-Signature%3D{s}", "ogr", "a.gpkg"),
            (f"/vsizip/vsicurl/https://h.vn/a.zip?X-Amz-Signature={s}/lo.shp", "ogr", "a.zip"),
            (f"GeoJSON:https://h.vn/a?token={s}", "ogr", "a?token=***"),
            (f"/vsis3/kho/lo.gpkg|layername=lo|credential:AWS_SECRET_ACCESS_KEY={s}|credential:AWS_SESSION_TOKEN={s}", "ogr",
             "lo.gpkg"),
            (f"url='https://h.vn/arcgis/FeatureServer/0?token={s}' http-header:authorization='Bearer {s}'",
             "arcgisfeatureserver", "h.vn/arcgis")):
        lyr = QgsVectorLayer(uri, "x", prov)
        got = LS.share_label(lyr)
        H.check(f"share label of {uri[:24]}… has no key", s not in got and want in got, got)
        got = LS.summary(LS.layer_source(lyr))
        H.check(f"menu hint of {uri[:24]}… has no key", s not in got, got)
        got = m(lyr.source())
        H.check(f"source of {uri[:24]}… has no key", s not in got and ("layername=lo" in got) == ("layername" in uri), got)


def t_picker_tip():
    reset()
    uri = "dbname='kho' host=127.0.0.1 port=1 user='u' password='" + "x" * 230 + " S3cr3t' key='id' table=\"p\".\"t\" (g)"
    lyr = QgsVectorLayer(uri, "pg", "postgres")
    web = QgsVectorLayer("https://h.vn/<b>/a.geojson?api_key=S3cr3t", "web", "ogr")
    d = LN._Pick([lyr, web], "lớp vector")
    tips = [d.list.item(i).toolTip() for i in range(2)]
    H.check("picker tip: no password, no key", "S3cr3t" not in tips[0] + tips[1] and "xxxx" not in tips[0], tips)
    H.check("picker tip: still says where the layer is", "kho" in tips[0] and "h.vn" in tips[1], tips)
    H.check("picker tip: no HTML from the source", "<b>" not in tips[1], tips[1])


def t_strings():
    """The word "bạn" (you) in a path, a file name or a key: "anh" (photo) lost in a search and replace."""
    root = os.path.dirname(os.path.abspath(PU.__file__ + "/.."))
    hits = []
    for r, _d, names in os.walk(root):
        for n in names:
            if n.endswith(".py"):
                src = open(os.path.join(r, n), encoding="utf-8").read()
                hits += [f"{n}: {m.group(0)}" for m in re.finditer(r"""["'/\\_]bạn["'/\\_]|bạn/|\bbạn\.(jpg|png|html)""", src)]
    H.check("no path or key with the word bạn", not hits, hits)
    names = json.load(open(os.path.join(root, "i18n", "en.json"), encoding="utf-8"))["cau"]
    H.check("catalog readable", len(names) > 1000)


for name, fn in list(globals().items()):
    if name.startswith("t_") and callable(fn):
        print("--", name, flush=True)
        H.run(name, fn)
H.done()
