"""Forest and Parcel Toolkit — QGIS plugin: attribute-table tools (TCVN3 → Unicode, Excel-style filter, auto zoom, highlight filtered
features, Excel export, pack), smart colours and labels, selected-feature information, layer tools, VN-2000
coordinates, field photos and snapping. The interface speaks Vietnamese, English, Spanish, French, Portuguese and
Chinese (Settings ▸ Language, or the Language menu)."""
from __future__ import annotations

import os

from qgis.core import Qgis, QgsApplication
from qgis.PyQt.QtCore import QTimer, QUrl
from qgis.PyQt.QtGui import QDesktopServices, QIcon
from qgis.PyQt.QtWidgets import QActionGroup, QToolButton

from . import i18n as I18N
from .core.log import note as _log_note
from .core.version import plugin_version
from .i18n.qtx import QMenu, tbar
from .i18n.qtx import QAction as _td_QAction, QToolButton as _td_QToolButton

HERE = os.path.dirname(os.path.abspath(__file__))
ICONS = os.path.join(HERE, "icons")
TITLE = "Forest and Parcel Toolkit"
MENU = "&Forest and Parcel Toolkit"
SCROLL_QSS = "QMenu { menu-scrollable: 1; }"


class TinDongPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.actions: list = []          # QActions added to the Vector menu
        self.named: dict = {}
        self.toolbar = None
        self.main_menu = None
        self._menubar = None
        self._group_menus: list = []
        self._tool_buttons: list = []
        self.lang_menu = None
        self.hub = None
        self.attr_unicode = None
        self.col_filter = None
        self.table_zoom = None
        self.table_mark = None
        self._dialogs: list = []
        self._timers: list = []

    # ------------------------------------------------------------------------------------------------- build the UI
    def initGui(self):  # noqa: N802 (QGIS)
        mw = self.iface.mainWindow()
        icon = QIcon(os.path.join(HERE, "icon.png"))
        ic_opt = QgsApplication.getThemeIcon("/mActionOptions.svg")
        from .ui.guard import guard
        from .ui.hub import Hub

        def act(key, text, slot, ic=None, tip="", checkable=False, checked=False):
            a = _td_QAction(ic or QIcon(), text, mw)
            if checkable:
                a.setCheckable(True)
                a.setChecked(bool(checked))
            a.triggered.connect(lambda _c=False, f=guard(self.iface, text.rstrip("…"), slot): f())
            if tip:
                a.setToolTip(tip)
                a.setStatusTip(tip)
            self.named[key] = a
            return a

        self.hub = Hub(self.iface, self, plugin_version())
        g = self.hub.make_actions(mw)
        self.named.update(self.hub.a)
        h = self.hub.a
        from . import settings as S

        a_colf = act("col_filter", "Lọc kiểu Excel trên bảng thuộc tính", self.toggle_col_filter, None,
                     "Mũi tên ▾ trên tiêu đề từng cột của bảng thuộc tính: sắp xếp, tìm không dấu, chọn giá trị, bộ lọc "
                     "văn bản / số / ngày như Excel; lớp bật TCVN3 → Unicode thì hiện và tìm theo chữ Unicode",
                     checkable=True, checked=S.colfilter_options()["enabled"])
        a_tcvn = act("tcvn3", "Chữ TCVN3 → Unicode: tùy chọn…", lambda: self.open_settings("table"), None,
                     "Ô tích “TCVN3 → Unicode” ở bảng thuộc tính, hộp Feature Attributes và chuột phải lớp: hiện chữ "
                     ".VnTime thành chữ Unicode ở bảng, biểu mẫu và nhãn của lớp, không đổi dữ liệu")
        a_tbl = act("table_opts", "Tùy chọn bảng thuộc tính (tự zoom, tô lô lọc)…", lambda: self.open_settings("table"))
        a_set = act("settings", "Cài đặt…", lambda: self.open_settings(), ic_opt,
                    "Ngôn ngữ, bảng thuộc tính, lớp và lô đang chọn, tọa độ, ảnh thực địa, biểu mẫu, bảng Lớp")
        a_help = act("help", "Hướng dẫn sử dụng…", self.open_help, QgsApplication.getThemeIcon("/mActionHelpContents.svg"),
                     "Mở hướng dẫn sử dụng trong trình duyệt (tệp đi kèm plugin, không cần mạng)")
        a_about = act("about", "Giới thiệu Forest and Parcel Toolkit…", self.open_about, icon)
        self._build_lang_menu(mw)

        groups = [("LỚP BẢN ĐỒ", self.hub.icons["ly"], g["ly"]),
                  ("THỰC ĐỊA · TỌA ĐỘ", self.hub.icons["coords"], g["field"]),
                  ("BẢNG THUỘC TÍNH", QIcon(os.path.join(ICONS, "tools.svg")), [a_colf, a_tcvn, a_tbl]),
                  ("KIỂM TRA · THỐNG KÊ", self.hub.icons["qa"], g["qa"])]
        self.main_menu = QMenu("Forest and Parcel Toolkit", mw)
        self.main_menu.setObjectName("TinDongPubMenu")
        self.main_menu.setToolTipsVisible(True)
        self.main_menu.setStyleSheet(SCROLL_QSS)
        for title, ic, acts in groups:
            m = QMenu(title, self.main_menu)
            m.setIcon(ic)
            m.setToolTipsVisible(True)
            m.setStyleSheet(SCROLL_QSS)
            for a in acts:
                if a is None:
                    m.addSeparator()
                else:
                    m.addAction(a)
            f = m.menuAction().font()
            f.setBold(True)
            m.menuAction().setFont(f)
            self._group_menus.append(m)
            self.main_menu.addMenu(m)
        self.main_menu.addSeparator()
        self.main_menu.addMenu(self.lang_menu)
        for a in (a_set, a_help, a_about):
            self.main_menu.addAction(a)
        self._add_main_menu()
        # Vector menu ▸ Forest and Parcel Toolkit: language, settings, help, about (every command is in the Forest and Parcel Toolkit menu)
        for a in (self.lang_menu.menuAction(), a_set, a_help, a_about):
            self.iface.addPluginToVectorMenu(MENU, a)
            self.actions.append(a)

        # Toolbar
        self.toolbar = self.iface.addToolBar(TITLE)
        self.toolbar.setObjectName("TinDongPubToolbar")
        self.toolbar.setToolTip(TITLE)
        field = [a for a in g["field"] if a is not h["snap_menu"]]
        self._add_btn(self._menu_button(self.hub.icons["coords"], "Tọa độ & ảnh thực địa — bấm: Bắt tọa độ; mũi tên: nhảy "
                                        "tới tọa độ, bảng tọa độ, đọc tọa độ từ ảnh, cập nhật tọa độ, ảnh thực địa",
                                        field, key="field"))
        b_snap = self._menu_button(self.hub.icons["snap"], "Bắt điểm — mẫu theo việc, chỉ bắt lớp đang chọn, dung sai, "
                                   "“Vì sao không bắt được điểm?”", [], instant=True, key="snap")
        b_snap.setMenu(self.hub.snap_menu)
        self._add_btn(b_snap)
        self._add_btn(self._action_button(h["lp_pick"], "pick"))
        b_sel = self._action_button(h["selstyle"], "selstyle")
        b_sel.setMenu(self.hub.selstyle_menu)
        b_sel.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self._add_btn(b_sel)
        self._add_btn(self._menu_button(self.hub.icons["ly"], "Lớp bản đồ — tô màu, nhãn, nhận diện lớp, quản lý "
                                        "trường, đánh số lô, tìm lô, tìm và thay, chổi thuộc tính",
                                        g["ly"], instant=True, key="layer"))
        self._add_btn(self._action_button(h["selinfo"], "selinfo"))
        self._add_btn(self._action_button(h["qa"], "qa"))
        b_lang = self._menu_button(QIcon(os.path.join(ICONS, "language.svg")), "Ngôn ngữ / Language", [],
                                   instant=True, key="lang")
        b_lang.setMenu(self.lang_menu)
        self._add_btn(b_lang)
        self._add_btn(self._action_button(a_set, "settings"))

        # Attribute tables: TCVN3 → Unicode, Excel-style filter, auto zoom, highlight filtered lots, Excel export, pack
        from . import exprfuncs
        from .ui.attr_unicode import AttrTableUnicode
        from .ui.col_filter import ColumnFilterManager
        from .ui.table_mark import TableMarkManager
        from .ui.table_zoom import TableZoomManager

        exprfuncs.register()
        self.attr_unicode = AttrTableUnicode(self.iface)
        self.attr_unicode.menu_host = True
        self.attr_unicode.start()
        self.col_filter = ColumnFilterManager(self.iface, self.attr_unicode)
        self.col_filter.start()
        self.table_zoom = TableZoomManager(self.iface)
        self.table_zoom.start()
        self.table_mark = TableMarkManager(self.iface)
        self.table_mark.export_cb = None
        self.table_mark.unicode_mgr = self.attr_unicode
        self.table_mark.start()

        self.hub.start(adopt=[("tcvn3", lambda: self.attr_unicode.layer_action if self.attr_unicode else None)])
        try:
            S.heal()
        except Exception as e:  # noqa: BLE001
            _log_note("plugin:heal", e)
        I18N.on_change(self._language_changed)
        self.apply_language()
        self._shortcuts(True)
        self._later(5000, self._first_run)
        self._later(20000, self._tidy_private)

    def _shortcuts(self, on: bool) -> None:
        """Đưa mọi lệnh của plugin vào hộp Phím tắt của QGIS (Cài đặt ▸ Phím tắt) để bạn tự gán phím nếu cần.
        Plugin KHÔNG đặt phím mặc định nào."""
        if not on:
            for a in getattr(self, "_sc_actions", []) or []:
                try:
                    self.iface.unregisterMainWindowAction(a)
                except (AttributeError, TypeError, RuntimeError):
                    pass
            self._sc_actions = []
            return
        self._sc_actions = []
        acts = (getattr(self.hub, "a", {}) or {}) if self.hub is not None else {}
        for a in acts.values():
            try:
                if a is None or not a.objectName() or a.menu() is not None:
                    continue
                self.iface.registerMainWindowAction(a, "")
                self._sc_actions.append(a)
            except (AttributeError, TypeError, RuntimeError) as e:
                _log_note("plugin:shortcuts", e)
                break

    def _add_btn(self, btn):
        self.toolbar.addWidget(btn)

    def _menu_button(self, icon, text, actions, instant: bool = False, key: str = ""):
        """Toolbar button with a drop-down menu. instant=False: click = first command, arrow = menu."""
        btn = _td_QToolButton(self.toolbar)
        if key:
            btn.setObjectName(f"tdpub_tb_{key}")
        menu = QMenu(btn)
        menu.setToolTipsVisible(True)
        for a in actions:
            if a is None:
                menu.addSeparator()
            else:
                menu.addAction(a)
        main = _td_QAction(icon, text, btn)
        main.setToolTip(text)
        if not instant and actions:
            main.triggered.connect(lambda _checked=False, a=actions[0]: a.trigger())
        btn.setDefaultAction(main)
        btn.setMenu(menu)
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup if instant
                         else QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self._tool_buttons.append(btn)
        return btn

    def _action_button(self, action, key: str):
        btn = _td_QToolButton(self.toolbar)
        btn.setObjectName(f"tdpub_tb_{key}")
        btn.setDefaultAction(action)
        btn.setAutoRaise(True)
        try:
            btn.setIconSize(self.toolbar.iconSize())
        except (AttributeError, RuntimeError):
            pass
        self._tool_buttons.append(btn)
        return btn

    def _add_main_menu(self):
        """Put the Forest and Parcel Toolkit menu in the main menu bar, before Help."""
        mw = self.iface.mainWindow()
        mb = mw.menuBar() if mw is not None and hasattr(mw, "menuBar") else None
        if mb is None or self.main_menu is None:
            return
        before = None
        try:
            right = self.iface.firstRightStandardMenu()
            before = right.menuAction() if right is not None else None
        except (AttributeError, RuntimeError, TypeError):
            before = None
        if before is not None and before in mb.actions():
            mb.insertMenu(before, self.main_menu)
        else:
            mb.addMenu(self.main_menu)
        self._menubar = mb

    # ------------------------------------------------------------------------------------------------- language
    def _build_lang_menu(self, mw):
        self.lang_menu = QMenu("Ngôn ngữ / Language", mw)
        self.lang_menu.setIcon(QIcon(os.path.join(ICONS, "language.svg")))
        self.lang_menu.setObjectName("TinDongPubLangMenu")
        grp = QActionGroup(self.lang_menu)
        grp.setExclusive(True)
        self._lang_actions = {}
        a = _td_QAction("Theo ngôn ngữ của QGIS", self.lang_menu)
        a.setCheckable(True)
        a.setData("auto")
        a.triggered.connect(lambda _c=False: self.set_language("auto"))
        grp.addAction(a)
        self.lang_menu.addAction(a)
        self._lang_actions["auto"] = a
        self.lang_menu.addSeparator()
        for code, name in I18N.LANGS:
            a = _td_QAction(name, self.lang_menu)
            I18N.keep(a)
            a.setCheckable(True)
            a.setData(code)
            a.triggered.connect(lambda _c=False, c=code: self.set_language(c))
            grp.addAction(a)
            self.lang_menu.addAction(a)
            self._lang_actions[code] = a
        self._lang_group = grp
        self._sync_lang_menu()

    def _sync_lang_menu(self):
        cur = I18N.chosen()
        for code, a in getattr(self, "_lang_actions", {}).items():
            a.setChecked(code == cur)
        auto = self._lang_actions.get("auto") if hasattr(self, "_lang_actions") else None
        if auto is not None:
            auto.setText(I18N.tr("Theo ngôn ngữ của QGIS") + f" ({I18N.lang_name(I18N.resolve('auto'))})")
            I18N.keep(auto)
        if self.lang_menu is not None:
            word = I18N.tr("Ngôn ngữ")
            self.lang_menu.setTitle(word if word == "Language" else f"{word} / Language")
            I18N.keep(self.lang_menu)

    def set_language(self, code: str):
        lang = I18N.set_lang(code)
        self._sync_lang_menu()
        try:
            tbar(self.iface.messageBar()).pushInfo(TITLE, I18N.tr("Ngôn ngữ của plugin: ") + I18N.lang_name(lang))
        except Exception as e:  # noqa: BLE001
            _log_note("plugin:set_language", e)
        return lang

    def _language_changed(self, _lang):
        """Menus, buttons, actions and open windows of the plugin are translated again by i18n (tracked objects);
        here: the plugin's own menus and the attribute-table helpers that keep texts of their own."""
        self.apply_language()
        for mgr in (self.attr_unicode, self.col_filter, self.table_zoom, self.table_mark):
            fn = getattr(mgr, "retranslate", None)
            if fn is not None:
                try:
                    fn()
                except Exception as e:  # noqa: BLE001
                    _log_note("plugin:language/table", e)

    def apply_language(self, lang: str | None = None) -> None:
        """Menus, toolbar buttons and commands in the chosen language (Vietnamese = the original text)."""
        try:
            lang = lang or I18N.ui_lang()
            from .core import xlsxw as _X

            _X.TR = None if lang == "vi" else (lambda s, _lg=lang: I18N.tr(s, _lg))   # Excel xuất theo ngôn ngữ
            for m in list(self._group_menus) + ([self.main_menu] if self.main_menu is not None else []):
                I18N.apply_menu(m, lang)
            for b in self._tool_buttons:
                if b.defaultAction() is not None:
                    I18N.apply_action(b.defaultAction(), lang)
                if b.menu() is not None:
                    I18N.apply_menu(b.menu(), lang)
            for a in list(self.named.values()) + list(self.actions):
                I18N.apply_action(a, lang)
            self._sync_lang_menu()
            if self.hub is not None and self.hub.snap_menu is not None:
                I18N.apply_menu(self.hub.snap_menu, lang)
        except Exception as e:  # noqa: BLE001
            _log_note("plugin:apply_language", e)

    # ------------------------------------------------------------------------------------------------- commands
    def toggle_col_filter(self, on=None):
        from . import settings

        if not isinstance(on, bool):
            on = self.named["col_filter"].isChecked()
        settings.save_colfilter_options(bool(on))
        if self.col_filter is not None:
            self.col_filter.refresh_options()
        tbar(self.iface.messageBar()).pushInfo(TITLE, "Lọc kiểu Excel trên bảng thuộc tính: " + (
            "bật — bấm mũi tên ▾ trên tiêu đề cột." if on else "tắt."))

    def open_settings(self, tab: str | None = None):
        from .ui.settings_pub import SettingsDialog

        d = SettingsDialog(self.iface.mainWindow(), tab=tab, plugin=self)
        self._dialogs.append(d)
        if d.exec():
            self.after_settings()
        return d

    def after_settings(self):
        from . import settings

        if self.hub is not None:
            self.hub.after_settings()
        a = self.named.get("col_filter")
        if a is not None:
            a.blockSignals(True)
            a.setChecked(settings.colfilter_options()["enabled"])
            a.blockSignals(False)
        for mgr in (self.attr_unicode, self.col_filter, self.table_zoom, self.table_mark):
            fn = getattr(mgr, "refresh_options", None)
            if fn is not None:
                try:
                    fn()
                except Exception as e:  # noqa: BLE001
                    _log_note("plugin:after_settings", e)
        self._sync_lang_menu()

    def open_help(self, anchor: str = ""):
        """User guide (docs/<language>.html, next to the plugin; no network) in the default browser."""
        lang = I18N.ui_lang()
        path = os.path.join(HERE, "docs", f"guide_{lang}.html")
        if not os.path.exists(path):
            path = os.path.join(HERE, "docs", "guide_en.html")
        if not os.path.exists(path):
            tbar(self.iface.messageBar()).pushWarning(TITLE, "Không tìm thấy tệp hướng dẫn trong thư mục plugin")
            return
        url = QUrl.fromLocalFile(path)
        if anchor:
            url.setFragment(anchor)
        QDesktopServices.openUrl(url)

    def open_about(self):
        from .ui.about_pub import AboutDialog

        d = AboutDialog(self.iface.mainWindow(), plugin_version())
        self._dialogs.append(d)
        d.show()
        return d

    def _later(self, ms, fn):
        t = QTimer()
        t.setSingleShot(True)
        t.timeout.connect(fn)
        t.start(ms)
        self._timers.append(t)

    def _first_run(self):
        """After a new install / upgrade: one message bar line with the language in use and where everything is."""
        from . import settings

        ver = plugin_version()
        if str(settings.get("last_version", "")) == ver:
            return
        settings.put("last_version", ver)
        try:
            msg = I18N.tr("Forest and Parcel Toolkit đã sẵn sàng: menu Forest and Parcel Toolkit trên thanh menu, nút trên bảng thuộc tính và bảng Lớp, "
                          "chuột phải lớp ▸ Forest and Parcel Toolkit. Ngôn ngữ: ") + I18N.lang_name(I18N.ui_lang())
            tbar(self.iface.messageBar()).pushMessage(TITLE, msg, Qgis.MessageLevel.Info, 12)
        except Exception as e:  # noqa: BLE001
            _log_note("plugin:first_run", e)

    def _tidy_private(self):
        """What 1.0.3 and earlier left on this computer is rewritten without personal data: member codes (readable ID
        numbers), colours remembered by owner name, paths of opened files. Next to nothing to do once it is done."""
        def run(name, fn):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                _log_note(f"plugin:tidy_private/{name}", e)

        from .ui import autostyle, stats_export, thematic

        run("codes", lambda: stats_export.move_old_codes(start=True))
        run("colours", thematic.memory)
        run("paths", autostyle.tidy_memory)

    # ------------------------------------------------------------------------------------------------- unload
    def unload(self):
        from . import settings as _S

        I18N.off_change(self._language_changed)
        if _S.app_quitting():
            _S.QUITTING = True
            self._unload_quitting()
            return
        for t in self._timers:
            t.stop()
        self._timers = []
        self._shortcuts(False)
        if self.hub is not None:
            self.hub.unload()
            self.hub = None
        try:
            from .ui import labels_dialog as _ld

            _ld.unhook()
        except Exception as e:  # noqa: BLE001
            _log_note("plugin:unload/labels", e)
        for d in list(self._dialogs):
            try:
                d.close()
            except RuntimeError:
                pass
        self._dialogs = []
        for name in ("col_filter", "table_zoom", "table_mark", "attr_unicode"):
            mgr = getattr(self, name)
            if mgr is not None:
                try:
                    mgr.stop()
                    mgr.deleteLater()
                except Exception as e:  # noqa: BLE001
                    _log_note(f"plugin:unload/{name}", e)
                setattr(self, name, None)
        from . import exprfuncs

        exprfuncs.unregister()
        self._remove_own_ui()

    def _unload_quitting(self):
        """QGIS is closing: the project, its layers, attribute tables and forms are already gone; touching them would
        crash QGIS. Only stop the plugin's own work and remove what QGIS cannot clean up after Python stops."""
        def run(name, fn):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                _log_note(f"plugin:unload_quitting/{name}", e)

        for t in self._timers:
            run("timer", t.stop)
        self._timers = []
        if self.hub is not None:
            run("hub", self.hub.unload_quick)
            self.hub = None
        if self.table_mark is not None:
            run("table_mark", self.table_mark.forget_all)
        for name in ("col_filter", "table_zoom", "table_mark", "attr_unicode"):
            setattr(self, name, None)
        self._dialogs = []

        def _expr():
            from . import exprfuncs

            exprfuncs.unregister()

        run("expr", _expr)
        run("own_ui", self._remove_own_ui)

    def _remove_own_ui(self):
        for a in self.actions:
            try:
                self.iface.removePluginVectorMenu(MENU, a)
            except RuntimeError:
                pass
        self.actions = []
        for m in self._group_menus:
            try:
                m.clear()
                m.deleteLater()
            except RuntimeError:
                pass
        self._group_menus = []
        if self.main_menu is not None:
            if self._menubar is not None:
                try:
                    self._menubar.removeAction(self.main_menu.menuAction())
                except RuntimeError:
                    pass
            try:
                self.main_menu.clear()
                self.main_menu.deleteLater()
            except RuntimeError:
                pass
            self.main_menu = None
            self._menubar = None
        if self.toolbar is not None:
            mw = self.iface.mainWindow()
            if mw is not None:
                mw.removeToolBar(self.toolbar)
            self.toolbar.deleteLater()
            self.toolbar = None
            self._tool_buttons = []
        if self.lang_menu is not None:
            try:
                self.lang_menu.deleteLater()
            except RuntimeError:
                pass
            self.lang_menu = None
