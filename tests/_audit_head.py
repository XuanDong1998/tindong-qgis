"""Smoke test of the public Forest and Parcel Toolkit plugin in a fake QGIS window (offscreen).

Loads the plugin, triggers every command of the Forest and Parcel Toolkit menu, the toolbar buttons, the layer context menu and the
Layers-panel buttons (empty project, then a lot layer with one selected lot and an attribute table open), switches
through every language, then unloads and checks that nothing is left behind. File / question dialogs answer Cancel / No,
so nothing is written outside the temporary folder.

Run:  QT_QPA_PLATFORM=offscreen PYTHONPATH=/usr/share/qgis/python python3.12 tests/smoke_test.py [PLUGIN_PARENT_DIR]
"""
import os
import signal
import sys
import tempfile
import time
import traceback

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["QGIS_AUTH_DB_DIR_PATH"] = tempfile.mkdtemp(prefix="qauth_pub_")
from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext,  # noqa: E402
                       QgsFeature, QgsFeatureRequest, QgsField, QgsFields, QgsGeometry, QgsLayerTreeModel, QgsPointXY,
                       QgsProject, QgsRectangle, QgsVectorFileWriter, QgsVectorLayer, QgsWkbTypes)
from qgis.PyQt.QtCore import QEvent, Qt, QTimer, QVariant  # noqa: E402
from qgis.PyQt.QtGui import QDesktopServices  # noqa: E402
from qgis.PyQt.QtWidgets import (QAction, QApplication, QCheckBox, QDialog, QDockWidget, QFileDialog,  # noqa: E402
                                 QInputDialog, QMainWindow, QMenu, QMessageBox, QToolBar, QToolButton, QVBoxLayout,
                                 QWidget)

app = QgsApplication([], True)
app.initQgis()
from qgis.analysis import QgsNativeAlgorithms  # noqa: E402

QgsApplication.processingRegistry().addProvider(QgsNativeAlgorithms())
from qgis.gui import (QgsAttributeEditorContext, QgsDualView, QgsLayerTreeMapCanvasBridge,  # noqa: E402
                      QgsLayerTreeView, QgsMapCanvas, QgsMessageBar)

PROJ = QgsProject.instance()
VN = QgsCoordinateReferenceSystem("EPSG:5899")
W = tempfile.mkdtemp(prefix="smpub_")
ERR = []
RES = {"ok": 0, "fail": 0}


def check(name, cond, info=""):
    RES["ok" if cond else "fail"] += 1
    print(("  OK   " if cond else "  FAIL ") + name + ("" if cond else f"  — {str(info)[:300]}"))
    return cond


def hook(t, v, tb):
    ERR.append(("excepthook", "".join(traceback.format_exception(t, v, tb))))


sys.excepthook = hook
QgsApplication.messageLog().messageReceived.connect(
    lambda msg, tag, level: ERR.append(("log", f"[{tag}] {msg}")) if int(level) == 2 else None)
QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: ("", ""))
QFileDialog.getOpenFileNames = staticmethod(lambda *a, **k: ([], ""))
QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: ("", ""))
QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: "")
SB = QMessageBox.StandardButton
MSGS = []
for nm, ret in (("information", SB.Ok), ("warning", SB.Ok), ("critical", SB.Ok), ("question", SB.No)):
    setattr(QMessageBox, nm, staticmethod(lambda *a, _r=ret, **k: (MSGS.extend(x for x in a[1:3] if isinstance(x, str)), _r)[1]))
QInputDialog.getText = staticmethod(lambda *a, **k: ("", False))
QInputDialog.getItem = staticmethod(lambda *a, **k: ("", False))
QInputDialog.getInt = staticmethod(lambda *a, **k: (0, False))
QInputDialog.getDouble = staticmethod(lambda *a, **k: (0.0, False))
OPENED = []
QDesktopServices.openUrl = staticmethod(lambda u: OPENED.append(u.toString()) or True)


class FakeIface:
    def __init__(self):
        self.mw = QMainWindow()
        central = QWidget()
        cl = QVBoxLayout(central)
        self.mb = QgsMessageBar()
        cl.addWidget(self.mb)
        self.c = QgsMapCanvas()
        self.c.setDestinationCrs(VN)
        cl.addWidget(self.c, 1)
        PROJ.setCrs(VN)
        self.mw.setCentralWidget(central)
        self.help_menu = self.mw.menuBar().addMenu("Help")
        self.model = QgsLayerTreeModel(PROJ.layerTreeRoot())
        self.view = QgsLayerTreeView()
        self.view.setModel(self.model)
        self.layers_dock = QDockWidget("Layers", self.mw)
        self.layers_dock.setObjectName("Layers")
        body = QWidget()
        bl = QVBoxLayout(body)
        self.qgis_bar = QToolBar(body)
        bl.addWidget(self.qgis_bar)
        bl.addWidget(self.view, 1)
        self.layers_dock.setWidget(body)
        self.mw.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.layers_dock)
        self.bridge = QgsLayerTreeMapCanvasBridge(PROJ.layerTreeRoot(), self.c)
        self.mw.resize(1500, 900)
        self.mw.show()
        self.lyr = None
        self.vector_menu, self.custom, self.toolbars, self.docks, self.locators = [], [], [], [], []

    def mapCanvas(self): return self.c  # noqa: E704
    def messageBar(self): return self.mb  # noqa: E704
    def mainWindow(self): return self.mw  # noqa: E704
    def activeLayer(self): return self.lyr  # noqa: E704
    def setActiveLayer(self, lyr): self.lyr = lyr  # noqa: E704
    def layerTreeView(self): return self.view  # noqa: E704
    def addPluginToVectorMenu(self, m, a): self.vector_menu.append(a)  # noqa: E704
    def removePluginVectorMenu(self, m, a): self.vector_menu.remove(a) if a in self.vector_menu else None  # noqa: E704
    def firstRightStandardMenu(self): return self.help_menu  # noqa: E704
    def showAttributeTable(self, lyr, *a): return None  # noqa: E704
    def addCustomActionForLayerType(self, a, menu, lt, all_layers): self.custom.append(a)  # noqa: E704
    def removeCustomActionForLayerType(self, a): self.custom = [x for x in self.custom if x is not a]  # noqa: E704
    def registerLocatorFilter(self, f): self.locators.append(f)  # noqa: E704
    def deregisterLocatorFilter(self, f): self.locators = [x for x in self.locators if x is not f]  # noqa: E704

    def addToolBar(self, name):
        tb = QToolBar(name)
        self.mw.addToolBar(tb)
        self.toolbars.append(tb)
        return tb

    def addDockWidget(self, area, dock):
        self.docks.append(dock)
        self.mw.addDockWidget(area, dock)

    def removeDockWidget(self, dock): self.mw.removeDockWidget(dock)  # noqa: E704
    def openURL(self, url, useQgisDocDirectory=False): OPENED.append(url)  # noqa: E704
    def zoomToActiveLayer(self): pass  # noqa: E704
    def actionSelect(self): return QAction("select", self.mw)  # noqa: E704
    def actionPan(self): return QAction("pan", self.mw)  # noqa: E704


def pump(sec):
    t = time.time() + sec
    while time.time() < t:
        app.processEvents()
        QgsApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        time.sleep(0.01)


IFACE = FakeIface()
pump(0.1)
import tindong as P  # noqa: E402
from tindong import i18n as I18N  # noqa: E402
from tindong import settings as S  # noqa: E402

S.data_root = lambda sub: os.path.join(W, "data", "TinDong_" + sub)
S.set_opt("ui_lang", "vi")
I18N.set_lang("vi")
PL = P.classFactory(IFACE)
t0 = time.time()
PL.initGui()
pump(0.5)
print(f"initGui: {time.time() - t0:.2f} s")
HUB = PL.hub
HUB.launch = lambda prog, args: OPENED.append(f"{prog} {args}") or True
from tindong.ui import guard as GD  # noqa: E402

print("== nạp plugin")
mb_titles = [a.text() for a in IFACE.mw.menuBar().actions()]
check("menu Forest and Parcel Toolkit trên thanh menu, trước Help", mb_titles.index("Forest and Parcel Toolkit") < mb_titles.index("Help"), mb_titles)
check("menu Vector ▸ Forest and Parcel Toolkit có 4 mục", len(IFACE.vector_menu) == 4, len(IFACE.vector_menu))
check("thanh công cụ Forest and Parcel Toolkit", len(IFACE.toolbars) == 1 and IFACE.toolbars[0].objectName() == "TinDongPubToolbar")
check("mục chuột phải lớp", len(IFACE.custom) >= 1)
check("bộ tìm nhanh (Ctrl+K) đăng ký", len(IFACE.locators) == 1)
bar = IFACE.layers_dock.findChild(QToolBar, "TinDongPubLayersBar")
lt_btns = [b.objectName() for b in IFACE.layers_dock.findChildren(QToolButton) if b.objectName().startswith("td_lt_")]
check("nút bảng Lớp mặc định đúng 7 nút khoanh", lt_btns == ["td_lt_" + k for k in
      ("style", "labels", "selinfo", "pick", "textconv", "folder", "snap")], lt_btns)

closer = QTimer()
closer.setInterval(40)


def close_modal():
    w = QApplication.activeModalWidget() or QApplication.activePopupWidget()
    if w is not None and LEFT is not None:
        try:
            for t in visible_texts(w) + MSGS:
                if left_vi(t):
                    LEFT.setdefault(t, CUR[0])
        except Exception:  # noqa: BLE001
            pass
    if w is not None:
        try:
            w.reject() if isinstance(w, QDialog) else w.close()
        except Exception:  # noqa: BLE001
            w.close()


closer.timeout.connect(close_modal)
closer.start()


def leaves(menu, path, seen, out, depth=0):
    if menu is None or depth > 6 or id(menu) in seen:
        return
    seen.add(id(menu))
    try:
        menu.aboutToShow.emit()
    except Exception:  # noqa: BLE001
        pass
    for a in menu.actions():
        if a.isSeparator():
            continue
        if a.menu() is not None:
            leaves(a.menu(), path + [a.text().replace("&", "")], seen, out, depth + 1)
        elif a.isEnabled():
            out.append((" ▸ ".join(path + [a.text().replace("&", "")]), a))


def all_actions():
    out, seen = [], set()
    leaves(PL.main_menu, ["Menu"], seen, out)
    for b in PL._tool_buttons:
        if b.menu() is not None:
            leaves(b.menu(), ["Nút " + b.objectName()], seen, out)
        if b.defaultAction() is not None and b.defaultAction().menu() is None:
            out.append(("Nút (bấm) " + b.objectName(), b.defaultAction()))
    lm = HUB.layer_menu
    if lm is not None:
        leaves(lm.menu, ["Chuột phải lớp"], seen, out)
    for b in IFACE.layers_dock.findChildren(QToolButton):
        if not b.objectName().startswith("td_lt_"):
            continue
        if b.menu() is not None:
            leaves(b.menu(), ["Bảng Lớp " + b.objectName()], seen, out)
    uniq, ids = [], set()
    for path, a in out:
        if id(a) not in ids:
            ids.add(id(a))
            uniq.append((path, a))
    return uniq


class Timeout(Exception):
    pass


def alarm(*_a):
    raise Timeout()


signal.signal(signal.SIGALRM, alarm)
SKIP = ()


def run_pass(label):
    acts = all_actions()
    res = []
    lang_acts = set(id(x) for x in PL.lang_menu.actions())
    for path, a in acts:
        if id(a) in lang_acts or any(k in path for k in SKIP):
            res.append((path, "bỏ qua", ""))
            continue
        ERR.clear()
        GD.last_error.clear()
        before = {w for w in QApplication.topLevelWidgets() if w.isVisible()}
        docks_before = {d for d in IFACE.mw.findChildren(QDockWidget) if d.isVisible()}
        t0 = time.time()
        CUR[0] = path
        MSGS.clear()
        status, detail = "ok", ""
        signal.alarm(25)
        try:
            a.trigger()
            pump(0.2)
        except Timeout:
            status = "quá 25 giây"
        except Exception as e:  # noqa: BLE001
            status, detail = "ngoại lệ", "".join(traceback.format_exception(type(e), e, e.__traceback__))
        finally:
            signal.alarm(0)
        if GD.last_error:
            status, detail = "lỗi (guard)", GD.last_error.get("text", "")
        elif any(s == "excepthook" for s, _ in ERR):
            status, detail = "lỗi (không bắt)", next(t for s, t in ERR if s == "excepthook")
        elif ERR and status == "ok":
            status, detail = "ghi lỗi vào nhật ký", ERR[0][1]
        dt = time.time() - t0
        if LEFT is not None:
            for t in MSGS + [it.text() for it in IFACE.mb.items()] + [it.title() for it in IFACE.mb.items()]:
                if left_vi(t):
                    LEFT.setdefault(t, path)
            for w in [w for w in QApplication.topLevelWidgets() if w.isVisible() and w not in before
                      and w is not IFACE.mw] + [d for d in IFACE.mw.findChildren(QDockWidget)
                                                if d.isVisible() and d not in docks_before]:
                try:
                    for t in visible_texts(w):
                        if left_vi(t):
                            LEFT.setdefault(t, path)
                except RuntimeError:
                    pass
        for w in [w for w in QApplication.topLevelWidgets() if w.isVisible() and w not in before and w is not IFACE.mw]:
            try:
                w.close()
            except Exception:  # noqa: BLE001
                pass
        for d in [d for d in IFACE.mw.findChildren(QDockWidget) if d.isVisible() and d not in docks_before]:
            try:
                d.close()
            except Exception:  # noqa: BLE001
                pass
        IFACE.mb.clearWidgets()
        pump(0.03)
        res.append((path, status, detail if status != "ok" else f"{dt:.1f}s"))
    bad = [r for r in res if r[1] not in ("ok", "bỏ qua")]
    print(f"\n===== LƯỢT {label}: {len(res)} lệnh; chạy êm {sum(1 for r in res if r[1] == 'ok')}; có vấn đề {len(bad)}")
    for path, st, det in bad:
        last = [ln for ln in det.strip().splitlines() if ln.strip()][-1] if det.strip() else ""
        loc = [ln.strip() for ln in det.splitlines() if "tindong" in ln and "File" in ln]
        print(f"- [{st}] {path}\n    {last[:220]}\n    {loc[-1][:170] if loc else ''}")
    check(f"lượt {label}: mọi lệnh chạy êm", not bad, f"{len(bad)} lệnh có vấn đề")
    return res


import re as _re  # noqa: E402

# letters only Vietnamese uses (â ê ô also occur in French / Portuguese)
VI_LEFT = _re.compile(r"[ăắằẳẵặấầẩẫậđếềểễệốồổỗộơớờởỡợưứừửữựạảẹẻẽịỉĩọỏụủũỳỷỹỵĂĐƠƯ]")
LEFT = None


CUR = [""]
LANG = ["en"]


# Vietnamese letters by name, not a code-point range: À-ỹ also holds Thai, Lao, Khmer and Myanmar letters
VI_PRECISE = _re.compile("[ÀÁÂÃÈÉÊÌÍÒÓÔÕÙÚÝàáâãèéêìíòóôõùúýĂăĐđĨĩŨũƠơƯư\u1ea0-\u1ef9]")
MERIDIAN_ROW = _re.compile(r"^\d{3}°\d{2}′ — ")      # VN-2000 central meridian + its provinces (place names)


def left_vi(t):
    if not isinstance(t, str) or not t.strip():
        return False
    if MERIDIAN_ROW.match(t):
        return False
    t = t.replace("Forest and Parcel Toolkit", "")
    for skip in SKIP_TEXTS:
        t = t.replace(skip, "")
    if LANG[0] == "en":
        return bool(VI_LEFT.search(t) or _re.search(r"[ạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]", t))
    if LANG[0] in ("zh", "th", "km", "lo", "my", "id", "ms"):
        return bool(VI_PRECISE.search(t))
    return bool(VI_LEFT.search(t))


SKIP_TEXTS = ["Lô thử", "Đắk Roong", "Krông", "Ia Bang", "Lô rừng", "Keo lai", "Tiếng Việt", "Dữ liệu minh họa",
              "Português"]                    # language names are written in their own language


def visible_texts(w):
    # read what Qt shows (the C++ getters), not the plugin's text() that gives back the original wording
    from qgis.PyQt.QtWidgets import (QAbstractButton, QAbstractSpinBox, QComboBox, QGroupBox, QLabel, QLineEdit,
                                     QListWidget, QTableWidget, QTabWidget, QTreeWidget, QTreeWidgetItemIterator)
    out = [QWidget.windowTitle(w)]
    for x in [w] + w.findChildren(QWidget):
        try:
            if not x.isVisible():
                continue
            out.append(QWidget.toolTip(x))
            if isinstance(x, QLabel):
                out.append(QLabel.text(x))
            elif isinstance(x, QAbstractButton):
                out.append(QAbstractButton.text(x))
            elif isinstance(x, QGroupBox):
                out.append(QGroupBox.title(x))
            elif isinstance(x, QLineEdit):
                out.append(x.placeholderText())
            elif isinstance(x, QComboBox):
                out += [QComboBox.itemText(x, i) for i in range(min(x.count(), 80))]
            elif isinstance(x, QAbstractSpinBox) and hasattr(x, "suffix"):
                out += [x.suffix(), x.prefix(), x.specialValueText()]
            if isinstance(x, QTabWidget):
                out += [x.tabText(i) for i in range(x.count())] + [x.tabToolTip(i) for i in range(x.count())]
            if isinstance(x, QListWidget):
                out += [x.item(i).text() for i in range(min(x.count(), 80))]
            if isinstance(x, QTreeWidget):
                hi = x.headerItem()
                out += [hi.text(c) for c in range(x.columnCount())] if hi is not None else []
                it = QTreeWidgetItemIterator(x)
                k = 0
                while it.value() is not None and k < 120:
                    node = it.value()
                    out += [node.text(c) for c in range(node.columnCount())] + [node.toolTip(c) for c in range(node.columnCount())]
                    it += 1
                    k += 1
            if isinstance(x, QTableWidget):
                out += [x.horizontalHeaderItem(c).text() for c in range(x.columnCount()) if x.horizontalHeaderItem(c)]
                for r in range(min(x.rowCount(), 40)):
                    for c in range(x.columnCount()):
                        cell = x.item(r, c)
                        if cell is not None:
                            out += [cell.text(), cell.toolTip()]
        except RuntimeError:
            continue
    return [t for t in out if isinstance(t, str) and t.strip()]


_QA = QAction


def menu_texts():
    out = []
    seen = set()

    def walk(m, depth=0):
        if m is None or id(m) in seen or depth > 6:
            return
        seen.add(id(m))
        try:
            m.aboutToShow.emit()
        except Exception:  # noqa: BLE001
            pass
        out.append(QMenu.title(m))
        for a in m.actions():
            if a.isSeparator():
                continue
            out.append(_QA.text(a))
            if a.menu() is not None:
                walk(a.menu(), depth + 1)
    walk(PL.main_menu)
    for b in PL._tool_buttons:
        walk(b.menu())
    walk(HUB.layer_menu.menu if HUB.layer_menu else None)
    for b in IFACE.layers_dock.findChildren(QToolButton):
        if b.objectName().startswith("td_lt_"):
            out.append(QWidget.toolTip(b))
            walk(b.menu())
    return [t for t in out if t]


