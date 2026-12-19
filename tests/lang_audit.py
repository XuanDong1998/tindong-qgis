"""Language audit: runs every command in the given languages and lists the Vietnamese text left in dialogs, docks,
message boxes and the message bar (TSV per language). Run like smoke_test.py; languages as argv[2] (comma list)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
exec(compile(open(os.path.join(HERE, "_audit_head.py"), encoding="utf-8").read(), "_audit_head.py", "exec"))

from qgis.gui import QgsMessageBar as _QMB  # noqa: E402

for _nm in ("pushInfo", "pushWarning", "pushCritical", "pushSuccess"):
    _orig_m = getattr(_QMB, _nm)
    setattr(_QMB, _nm, (lambda _m: (lambda self, *a, **k: (MSGS.extend(x for x in a if isinstance(x, str)), _m(self, *a, **k))[1]))(_orig_m))
_orig_pm = _QMB.pushMessage
_QMB.pushMessage = lambda self, *a, **k: (MSGS.extend(x for x in a if isinstance(x, str)), _orig_pm(self, *a, **k))[1]

langs = (sys.argv[2] if len(sys.argv) > 2 else "en").split(",")
out_dir = os.environ.get("TD_AUDIT_OUT", "/tmp")

# lot layer like smoke_test (TCVN3 commune names, two lots selected), attribute table open
flds = QgsFields()
for n, t in (("TK", QVariant.String), ("KHOANH", QVariant.String), ("LO", QVariant.String), ("SLDLR", QVariant.String),
             ("NAMTR", QVariant.Int), ("DTICH", QVariant.Double), ("LDLR", QVariant.String), ("XA", QVariant.String)):
    flds.append(QgsField(n, t))
o = QgsVectorFileWriter.SaveVectorOptions()
o.driverName = "GPKG"
path = os.path.join(W, "lo.gpkg")
wr = QgsVectorFileWriter.create(path, flds, QgsWkbTypes.Type.Polygon, VN, QgsCoordinateTransformContext(), o)
XA_TCVN3 = ["§¾k Roong", "Kr«ng", "§¾k Roong", "Ia Bang"]
for i in range(12):
    x, y = 431000 + (i % 4) * 130, 2330000 + (i // 4) * 110
    f = QgsFeature(flds)
    f.setGeometry(QgsGeometry.fromPolygonXY([[QgsPointXY(x, y), QgsPointXY(x + 120, y), QgsPointXY(x + 120, y + 100),
                                              QgsPointXY(x, y + 100), QgsPointXY(x, y)]]))
    f.setAttributes(["312", "3", f"{i + 1}a", "Keo lai", 2015 + i % 8, 1.2, "RTG", XA_TCVN3[i % 4]])
    wr.addFeature(f)
del wr
lyr = QgsVectorLayer(path, "Lô thử", "ogr")
PROJ.addMapLayer(lyr)
pump(1.0)
IFACE.view.setCurrentLayer(lyr)
IFACE.lyr = lyr
lyr.selectByIds([f.id() for f in lyr.getFeatures(QgsFeatureRequest().setLimit(2))])
IFACE.c.setExtent(QgsRectangle(430900, 2329900, 431700, 2330500))
pump(0.5)

for code in langs:
    LANG[0] = code
    PL.set_language(code)
    pump(0.3)
    IFACE.mb.clearWidgets()          # messages of the setup (layer added in the previous language) are not this pass's
    MSGS.clear()
    LEFT = {}
    run_pass(f"[{code}]")
    mt = [t for t in menu_texts() if left_vi(t)]
    for t in mt:
        LEFT.setdefault(t, "menu")
    with open(os.path.join(out_dir, f"left_{code}.tsv"), "w", encoding="utf-8") as fh:
        for t, pth in LEFT.items():
            fh.write(t.replace("\n", "\\n").replace("\t", " ") + "\t" + pth + "\n")
    print(f"  {code}: còn tiếng Việt: {len(LEFT)} chữ")
    LEFT = None
PL.set_language("vi")
pump(0.2)
closer.stop()
print(f"KẾT QUẢ: {RES['ok']} đạt, {RES['fail']} hỏng")
sys.stdout.flush()
os._exit(0)
