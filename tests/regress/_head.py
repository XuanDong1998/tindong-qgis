"""Shared start of the regression tests: an offscreen QGIS, small layers with made-up data, counted checks.

A test is a plain script:   import _head as H   …   H.check("name", condition, info)   …   H.done()
Run it with the Python of a QGIS install, with HOME pointing to an empty folder (the plugin writes its settings and data
folders there):  QT_QPA_PLATFORM=offscreen python3 tests/regress/test_x.py [PLUGIN_PARENT_DIR]
"""
import os
import sys
import tempfile
import time
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
from qgis.core import (Qgis, QgsApplication, QgsFeature, QgsGeometry, QgsProject, QgsVectorLayer)  # noqa: E402
from qgis.gui import QgsMapCanvas, QgsMessageBar  # noqa: E402
from qgis.PyQt.QtWidgets import QMainWindow  # noqa: E402

app = QgsApplication([], True)
app.initQgis()
W = tempfile.mkdtemp(prefix="tdreg_")
RES = {"ok": 0, "fail": 0}
ERR = []


def _hook(t, v, tb):
    ERR.append("".join(traceback.format_exception(t, v, tb)))


sys.excepthook = _hook


def check(name, cond, info=""):
    RES["ok" if cond else "fail"] += 1
    print(("  OK   " if cond else "  FAIL ") + name + ("" if cond else f"  — {str(info)[:500]}"), flush=True)
    return bool(cond)


def run(name, fn):
    """One test function; an exception counts as a failure and the next test still runs."""
    try:
        fn()
    except Exception:  # noqa: BLE001
        check(name, False, traceback.format_exc()[-900:])


def pump(sec=0.05):
    t = time.time() + sec
    while True:
        app.processEvents()
        if time.time() >= t:
            return
        time.sleep(0.005)


def layer(fields, rows, name="Lo_thu", crs="EPSG:5899", kind="Polygon", add=True):
    """Memory layer: fields as "NAME:type(len)", one 150 × 90 m parcel (1.35 ha) or point per row of attributes."""
    lyr = QgsVectorLayer(f"{kind}?crs={crs}&" + "&".join("field=" + f for f in fields), name, "memory")
    fs = []
    for i, r in enumerate(rows):
        x, y = 431000 + i * 200, 2330000
        f = QgsFeature(lyr.fields())
        wkt = (f"POINT({x} {y})" if kind == "Point" else
               f"POLYGON(({x} {y},{x + 150} {y},{x + 150} {y + 90},{x} {y + 90},{x} {y}))")
        f.setGeometry(QgsGeometry.fromWkt(wkt))
        f.setAttributes(list(r))
        fs.append(f)
    lyr.dataProvider().addFeatures(fs)
    lyr.updateExtents()
    if add:
        QgsProject.instance().addMapLayer(lyr)
    return lyr


class Iface:
    """Just enough of QgisInterface for a dialog."""

    def __init__(self):
        self.mw = QMainWindow()
        self.mb = QgsMessageBar()
        self.c = QgsMapCanvas()
        self.lyr = None

    def mainWindow(self):  # noqa: N802
        return self.mw

    def messageBar(self):  # noqa: N802
        return self.mb

    def mapCanvas(self):  # noqa: N802
        return self.c

    def activeLayer(self):  # noqa: N802
        return self.lyr

    def layerTreeView(self):  # noqa: N802
        return None


def done():
    for e in ERR:
        check("no uncaught error", False, e[-700:])
    print(f"QGIS {Qgis.QGIS_VERSION}: {RES['ok']} passed, {RES['fail']} failed", flush=True)
    sys.stdout.flush()
    os._exit(1 if RES["fail"] else 0)
