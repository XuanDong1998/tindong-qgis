"""Qt classes that show text, translated through i18n.tr. The plugin's modules import these instead of the Qt ones
(the build rewrites the imports), so every dialog, message box, file dialog, menu and task name follows the language
chosen in the plugin. Only objects created by this plugin are affected — QGIS and other plugins are not touched."""
from __future__ import annotations

from qgis.core import QgsTask as _QgsTask
from qgis.PyQt import QtWidgets as _W
from qgis.PyQt.QtCore import QEvent, QObject, QTimer

from . import apply_action, apply_menu, apply_widget, hook_menu, note_get, note_set, tr, tr_filter, track

_PASSES = (0, 250)


def _tr_args(a: tuple, idx: tuple) -> tuple:
    a = list(a)
    for i in idx:
        if i < len(a) and isinstance(a[i], str):
            a[i] = tr(a[i])
    return tuple(a)


def _tr_kw(kw: dict, names: tuple) -> dict:
    for n in names:
        if isinstance(kw.get(n), str):
            kw[n] = tr(kw[n])
    return kw


class _Watcher(QObject):
    """Re-translates a dialog when widgets are added to it after it is shown (rows built on the fly)."""

    def __init__(self, top):
        super().__init__(top)
        self.top = top
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._run)

    def eventFilter(self, obj, ev):  # noqa: N802 (Qt)
        if ev.type() == QEvent.Type.ChildAdded:
            self.timer.start()
        return False

    def watch(self):
        try:
            from qgis.PyQt.QtWidgets import QAbstractScrollArea, QGroupBox, QStackedWidget, QTabWidget, QWidget

            for w in [self.top] + self.top.findChildren(QWidget):
                if w.layout() is not None or isinstance(w, (QGroupBox, QStackedWidget, QTabWidget,
                                                             QAbstractScrollArea)):
                    if not w.property("tdo_watch"):
                        w.setProperty("tdo_watch", True)
                        w.installEventFilter(self)
        except RuntimeError:
            pass

    def _run(self):
        try:
            apply_widget(self.top)
            self.watch()
        except RuntimeError:
            pass


def _shim(fn):
    """Mark a method of these classes as translating by itself (i18n.apply_widget then does not wrap it again)."""
    fn._td_shim = True
    return fn


def _translate_top(w) -> None:
    try:
        apply_widget(w)
        track(w)
        watcher = getattr(w, "_td_watcher", None)
        if watcher is None:
            watcher = _Watcher(w)
            w._td_watcher = watcher
        watcher.watch()
    except RuntimeError:
        pass


class QDialog(_W.QDialog):
    def showEvent(self, ev):  # noqa: N802 (Qt)
        _translate_top(self)
        super().showEvent(ev)

    @_shim
    def setWindowTitle(self, t):  # noqa: N802 (Qt)
        super().setWindowTitle(note_set(self, "title", t))

    @_shim
    def windowTitle(self):  # noqa: N802 (Qt)
        return note_get(self, "title", super().windowTitle())


class QDockWidget(_W.QDockWidget):
    def __init__(self, *a, **kw):
        orig = a[0] if a and isinstance(a[0], str) else None
        if orig is not None:
            a = (tr(orig),) + tuple(a[1:])
        super().__init__(*a, **kw)
        if orig is not None:
            self.setProperty("tdo_title", orig)
            self.setProperty("tdo_s_title", tr(orig))
        track(self)

    def showEvent(self, ev):  # noqa: N802 (Qt)
        _translate_top(self)
        super().showEvent(ev)

    @_shim
    def setWindowTitle(self, t):  # noqa: N802 (Qt)
        super().setWindowTitle(note_set(self, "title", t))

    @_shim
    def windowTitle(self):  # noqa: N802 (Qt)
        return note_get(self, "title", super().windowTitle())


class QMenu(_W.QMenu):
    def __init__(self, *a, **kw):
        if a and isinstance(a[0], str):
            title = a[0]
            super().__init__(tr(title), *a[1:], **kw)
            self.setProperty("tdo_title", title)
            self.setProperty("tdo_s_title", tr(title))
        else:
            super().__init__(*a, **kw)
        hook_menu(self)
        track(self)

    @_shim
    def setTitle(self, t):  # noqa: N802 (Qt)
        super().setTitle(note_set(self, "title", t))

    @_shim
    def title(self):
        return note_get(self, "title", super().title())

    def addAction(self, *a, **kw):  # noqa: N802 (Qt)
        res = super().addAction(*a, **kw)
        act = res if res is not None else (a[0] if a and not isinstance(a[0], str) else None)
        try:
            if act is not None and hasattr(act, "isSeparator"):
                apply_action(act)
        except RuntimeError:
            pass
        return res

    def insertAction(self, before, action):  # noqa: N802 (Qt)
        super().insertAction(before, action)
        apply_action(action)

    def addMenu(self, *a):  # noqa: N802 (Qt)
        # addMenu(QMenu) | addMenu(title) | addMenu(icon, title)
        if len(a) == 1 and isinstance(a[0], str):
            sub = QMenu(a[0], self)
            super().addMenu(sub)
            return sub
        if len(a) == 2 and isinstance(a[1], str):
            sub = QMenu(a[1], self)
            sub.setIcon(a[0])
            super().addMenu(sub)
            return sub
        res = super().addMenu(*a)
        if a and isinstance(a[0], _W.QMenu):
            apply_menu(a[0])
            hook_menu(a[0])
        return res

    def addSection(self, *a):  # noqa: N802 (Qt)
        a = tuple(tr(x) if isinstance(x, str) else x for x in a)
        return super().addSection(*a)

    def exec(self, *a, **kw):
        apply_menu(self)
        return super().exec(*a, **kw)


class QMessageBox(_W.QMessageBox):
    def __init__(self, *a, **kw):
        # QMessageBox(parent=None) | QMessageBox(icon, title, text, buttons=…, parent=None, flags=…)
        if len(a) >= 3 and isinstance(a[1], str):
            a = _tr_args(a, (1, 2))
        kw = _tr_kw(kw, ("windowTitle", "text"))
        super().__init__(*a, **kw)

    def setText(self, t):  # noqa: N802 (Qt)
        super().setText(tr(t))

    def setInformativeText(self, t):  # noqa: N802 (Qt)
        super().setInformativeText(tr(t))

    def setDetailedText(self, t):  # noqa: N802 (Qt)
        super().setDetailedText(tr(t))

    def setWindowTitle(self, t):  # noqa: N802 (Qt)
        super().setWindowTitle(tr(t))

    def addButton(self, *a, **kw):  # noqa: N802 (Qt)
        return super().addButton(*_tr_args(a, (0,)), **kw)

    def showEvent(self, ev):  # noqa: N802 (Qt)
        try:
            cb = self.checkBox()
            if cb is not None and cb.text():
                cb.setText(tr(cb.text()))
        except RuntimeError:
            pass
        super().showEvent(ev)

    @staticmethod
    def information(parent, title, text, *a, **kw):
        return _W.QMessageBox.information(parent, tr(title), tr(text), *a, **kw)

    @staticmethod
    def warning(parent, title, text, *a, **kw):
        return _W.QMessageBox.warning(parent, tr(title), tr(text), *a, **kw)

    @staticmethod
    def critical(parent, title, text, *a, **kw):
        return _W.QMessageBox.critical(parent, tr(title), tr(text), *a, **kw)

    @staticmethod
    def question(parent, title, text, *a, **kw):
        return _W.QMessageBox.question(parent, tr(title), tr(text), *a, **kw)

    @staticmethod
    def about(parent, title, text):
        return _W.QMessageBox.about(parent, tr(title), tr(text))


class QInputDialog(_W.QInputDialog):
    @staticmethod
    def getText(parent, title, label, *a, **kw):  # noqa: N802 (Qt)
        return _W.QInputDialog.getText(parent, tr(title), tr(label), *a, **kw)

    @staticmethod
    def getMultiLineText(parent, title, label, *a, **kw):  # noqa: N802 (Qt)
        return _W.QInputDialog.getMultiLineText(parent, tr(title), tr(label), *a, **kw)

    @staticmethod
    def getInt(parent, title, label, *a, **kw):  # noqa: N802 (Qt)
        return _W.QInputDialog.getInt(parent, tr(title), tr(label), *a, **kw)

    @staticmethod
    def getDouble(parent, title, label, *a, **kw):  # noqa: N802 (Qt)
        return _W.QInputDialog.getDouble(parent, tr(title), tr(label), *a, **kw)

    @staticmethod
    def getItem(parent, title, label, items, *a, **kw):  # noqa: N802 (Qt)
        items = list(items)
        shown = [tr(x) if isinstance(x, str) else x for x in items]
        back = dict(zip(shown, items))
        res, ok = _W.QInputDialog.getItem(parent, tr(title), tr(label), shown, *a, **kw)
        return back.get(res, res), ok


def _fd(a: tuple, kw: dict, cap_i: int = 1, flt_i: int = 3) -> tuple:
    a = list(a)
    if len(a) > cap_i and isinstance(a[cap_i], str):
        a[cap_i] = tr(a[cap_i])
    if len(a) > flt_i and isinstance(a[flt_i], str):
        a[flt_i] = tr_filter(a[flt_i])
    if isinstance(kw.get("caption"), str):
        kw["caption"] = tr(kw["caption"])
    if isinstance(kw.get("filter"), str):
        kw["filter"] = tr_filter(kw["filter"])
    return tuple(a), kw


class QFileDialog(_W.QFileDialog):
    @staticmethod
    def getOpenFileName(*a, **kw):  # noqa: N802 (Qt)
        a, kw = _fd(a, kw)
        return _W.QFileDialog.getOpenFileName(*a, **kw)

    @staticmethod
    def getOpenFileNames(*a, **kw):  # noqa: N802 (Qt)
        a, kw = _fd(a, kw)
        return _W.QFileDialog.getOpenFileNames(*a, **kw)

    @staticmethod
    def getSaveFileName(*a, **kw):  # noqa: N802 (Qt)
        a, kw = _fd(a, kw)
        return _W.QFileDialog.getSaveFileName(*a, **kw)

    @staticmethod
    def getExistingDirectory(*a, **kw):  # noqa: N802 (Qt)
        a, kw = _fd(a, kw, 1, 99)
        return _W.QFileDialog.getExistingDirectory(*a, **kw)


class QProgressDialog(_W.QProgressDialog):
    def __init__(self, *a, **kw):
        # QProgressDialog(labelText, cancelButtonText, minimum, maximum, parent=None, flags=…) | (parent=None, …)
        if a and isinstance(a[0], str):
            a = _tr_args(a, (0, 1))
        super().__init__(*a, **kw)

    def setLabelText(self, t):  # noqa: N802 (Qt)
        super().setLabelText(tr(t))

    def setWindowTitle(self, t):  # noqa: N802 (Qt)
        super().setWindowTitle(tr(t))

    def setCancelButtonText(self, t):  # noqa: N802 (Qt)
        super().setCancelButtonText(tr(t))


class QgsTask(_QgsTask):
    def __init__(self, *a, **kw):
        if a and isinstance(a[0], str):
            a = (tr(a[0]),) + tuple(a[1:])
        if isinstance(kw.get("description"), str):
            kw["description"] = tr(kw["description"])
        super().__init__(*a, **kw)

    def setDescription(self, t):  # noqa: N802 (Qt)
        super().setDescription(tr(t))


class _Bar:
    """Translating front of a QgsMessageBar (iface.messageBar() of the plugin's own calls)."""

    def __init__(self, bar):
        self._b = bar

    def __getattr__(self, name):
        return getattr(self._b, name)

    def __eq__(self, other):
        return self._b == (other._b if isinstance(other, _Bar) else other)

    def __hash__(self):
        return hash(self._b)

    def __bool__(self):
        return self._b is not None

    def pushMessage(self, *a, **kw):  # noqa: N802 (QGIS)
        a = _tr_args(a, (0, 1))
        kw = _tr_kw(kw, ("title", "text", "message"))
        return self._b.pushMessage(*a, **kw)

    def pushInfo(self, *a, **kw):  # noqa: N802 (QGIS)
        return self._b.pushInfo(*_tr_args(a, (0, 1)), **kw)

    def pushWarning(self, *a, **kw):  # noqa: N802 (QGIS)
        return self._b.pushWarning(*_tr_args(a, (0, 1)), **kw)

    def pushCritical(self, *a, **kw):  # noqa: N802 (QGIS)
        return self._b.pushCritical(*_tr_args(a, (0, 1)), **kw)

    def pushSuccess(self, *a, **kw):  # noqa: N802 (QGIS)
        return self._b.pushSuccess(*_tr_args(a, (0, 1)), **kw)

    def createMessage(self, *a, **kw):  # noqa: N802 (QGIS)
        return self._b.createMessage(*_tr_args(a, (0, 1)), **kw)

    def pushWidget(self, w, *a, **kw):  # noqa: N802 (QGIS)
        try:
            apply_widget(w)
        except RuntimeError:
            pass
        return self._b.pushWidget(w, *a, **kw)

    def pushItem(self, item, *a, **kw):  # noqa: N802 (QGIS)
        try:
            apply_widget(item)
        except RuntimeError:
            pass
        return self._b.pushItem(item, *a, **kw)


# ------------------------------------------------------------------ widgets created by the plugin outside its dialogs
def _first_str(a: tuple):
    for i, x in enumerate(a):
        if isinstance(x, str):
            return i
    return -1


def _text_shim(base, has_text: bool = True, has_title: bool = False):
    """Subclass of a Qt widget class (same class name): the text given at creation and later through setText /
    setTitle / setToolTip is shown translated; text() / title() give back the original text; the language switch
    translates it again from the original."""
    part = "title" if has_title else "text"

    def __init__(self, *a, **kw):
        i = _first_str(a) if (has_text or has_title) else -1
        orig = a[i] if i >= 0 else None
        if orig is not None:
            a = a[:i] + (tr(orig),) + a[i + 1:]
        base.__init__(self, *a, **kw)
        if orig is not None:
            self.setProperty("tdo_" + part, orig)
            self.setProperty("tdo_s_" + part, tr(orig))
        track(self)

    @_shim
    def setToolTip(self, t):  # noqa: N802 (Qt)
        base.setToolTip(self, note_set(self, "tip", t))

    @_shim
    def toolTip(self):  # noqa: N802 (Qt)
        return note_get(self, "tip", base.toolTip(self))

    def _setter(name):
        @_shim
        def f(self, t):
            getattr(base, name)(self, note_set(self, part, t))
        return f

    def _getter(name):
        @_shim
        def f(self):
            return note_get(self, part, getattr(base, name)(self))
        return f

    ns = {"__init__": __init__, "setToolTip": setToolTip, "toolTip": toolTip, "__module__": __name__}
    if has_text:
        ns.update(setText=_setter("setText"), text=_getter("text"))
    if has_title:
        ns.update(setTitle=_setter("setTitle"), title=_getter("title"))
    return type(base.__name__, (base,), ns)


QLabel = _text_shim(_W.QLabel)
QPushButton = _text_shim(_W.QPushButton)
QToolButton = _text_shim(_W.QToolButton)
QCheckBox = _text_shim(_W.QCheckBox)
QRadioButton = _text_shim(_W.QRadioButton)
QGroupBox = _text_shim(_W.QGroupBox, has_text=False, has_title=True)

try:
    _QAction = _W.QAction
except AttributeError:  # Qt 6 without the qgis.PyQt compatibility name
    from qgis.PyQt.QtGui import QAction as _QAction


class QAction(_QAction):
    """Action whose text, tooltip and status tip are shown translated; text() gives back the original text."""

    def __init__(self, *a, **kw):
        i = _first_str(a)
        orig = a[i] if i >= 0 else None
        if orig is not None:
            a = a[:i] + (tr(orig),) + a[i + 1:]
        super().__init__(*a, **kw)
        if orig is not None:
            self.setProperty("tdo_text", orig)
            self.setProperty("tdo_s_text", tr(orig))
        track(self)

    @_shim
    def setText(self, t):  # noqa: N802 (Qt)
        super().setText(note_set(self, "text", t))

    @_shim
    def text(self):
        return note_get(self, "text", super().text())

    @_shim
    def setToolTip(self, t):  # noqa: N802 (Qt)
        super().setToolTip(note_set(self, "tip", t))

    @_shim
    def toolTip(self):  # noqa: N802 (Qt)
        return note_get(self, "tip", super().toolTip())

    @_shim
    def setStatusTip(self, t):  # noqa: N802 (Qt)
        super().setStatusTip(note_set(self, "status", t))

    @_shim
    def statusTip(self):  # noqa: N802 (Qt)
        return note_get(self, "status", super().statusTip())


def tbar(bar):
    """iface.messageBar() → a front that translates the plugin's messages (None stays None)."""
    if bar is None or isinstance(bar, _Bar):
        return bar
    return _Bar(bar)


def menu(*a, **kw):
    return QMenu(*a, **kw)


__all__ = ["QDialog", "QDockWidget", "QMenu", "QMessageBox", "QInputDialog", "QFileDialog", "QProgressDialog",
           "QgsTask", "QLabel", "QPushButton", "QToolButton", "QCheckBox", "QRadioButton", "QGroupBox", "QAction",
           "tbar", "_PASSES"]
