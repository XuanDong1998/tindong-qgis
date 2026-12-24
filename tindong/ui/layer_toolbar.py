"""Quick buttons on the toolbar of the Layers panel.

Default: Colours ▾ · Labels ▾ · Selected lots ▾ (on / off) · Select in all layers · Convert text encoding · Open folder ▾
· Snap to this layer only; more can be added (Check layer ▾, Identify layer, Forest and Parcel Toolkit ▾ with every right-click item)
and the buttons can be put on their own row (narrow Layers panel) in Settings ▸ Selected lots · Layers panel.
Every button works on the layer selected in the Layers panel and runs through the error guard; all is removed when the
plugin is unloaded.
"""
from __future__ import annotations

import os

from qgis.PyQt.QtCore import QObject, QSize
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QDockWidget, QToolBar, QToolButton

from .. import settings as S
from ..core import safe as K
from .guard import guard
from ..core.log import note as _log_note
from ..i18n.qtx import QMenu as _td_QMenu, QToolButton as _td_QToolButton

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICONS = os.path.join(HERE, "icons")
OBJ = "TinDongPubLayersBar"
ALL = ("style", "labels", "selinfo", "pick", "textconv", "folder", "snap", "qa", "ident", "menu")
NAMES = {"style": "Tô màu ▾", "labels": "Nhãn ▾", "selinfo": "Lô đang chọn ▾", "pick": "Chọn ở mọi lớp (như MapInfo)",
         "qa": "Kiểm tra lớp ▾", "textconv": "Chuyển mã chữ", "folder": "Mở thư mục ▾", "snap": "Chỉ bắt điểm lớp này",
         "ident": "Nhận diện lớp", "menu": "Forest and Parcel Toolkit ▾ (đủ mục chuột phải)"}
ICON = {"style": "layerstyle.svg", "labels": "label.svg", "selinfo": "selinfo.svg", "pick": "pick.svg", "qa": "check.svg",
        "textconv": "textconv.svg", "folder": "folder.svg", "snap": "snap.svg", "ident": "ident.svg"}
DEFAULT = ["style", "labels", "selinfo", "pick", "textconv", "folder", "snap"]


def chosen() -> list:
    cur = [k.strip() for k in str(S.opt("lt_buttons") or "").split(",") if k.strip() in ALL]
    return cur or list(DEFAULT)


def layers_toolbar(iface):
    """(dock bảng Lớp, thanh nút của nó) — QGIS đặt QToolBar ngay trên cây lớp trong dock “Layers”."""
    try:
        mw = iface.mainWindow()
        dock = mw.findChild(QDockWidget, "Layers")
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.layer_toolbar:layers_toolbar", _td_e)
        return None, None
    if dock is None or dock.widget() is None:
        return dock, None
    for bar in dock.widget().findChildren(QToolBar):
        if bar.objectName() != OBJ:
            return dock, bar
    return dock, None


class LayerToolbar(QObject):
    def __init__(self, iface, hub):
        super().__init__()
        self.iface = iface
        self.hub = hub
        self.buttons: dict = {}
        self.actions: list = []
        self.own_bar = None
        self.bar = None
        self.running = False

    # ---- vòng đời
    def start(self) -> bool:
        if self.running:
            return True
        if not S.opt("lt_on"):
            return False
        dock, qbar = layers_toolbar(self.iface)
        if dock is None:
            return False
        keys = chosen()
        if S.opt("lt_row") or qbar is None:
            body = dock.widget()
            lay = body.layout() if body is not None else None
            if lay is None:
                return False
            bar = QToolBar(body)
            bar.setObjectName(OBJ)
            bar.setIconSize(qbar.iconSize() if qbar is not None else QSize(16, 16))
            idx = lay.indexOf(qbar) + 1 if qbar is not None else 0
            lay.insertWidget(idx, bar)
            self.own_bar = bar
        else:
            bar = qbar
            self.actions.append(bar.addSeparator())
        self.bar = bar
        for k in keys:
            b = self._button(k, bar)
            if b is None:
                continue
            self.buttons[k] = b
            self.actions.append(bar.addWidget(b))
        self.running = True
        return True

    def stop(self):
        bar = self.bar
        for a in self.actions:
            try:
                if bar is not None:
                    bar.removeAction(a)
            except RuntimeError:
                pass
        for b in self.buttons.values():
            try:
                b.deleteLater()
            except RuntimeError:
                pass
        if self.own_bar is not None:
            try:
                self.own_bar.setParent(None)
                self.own_bar.deleteLater()
            except RuntimeError:
                pass
        self.buttons, self.actions, self.own_bar, self.bar = {}, [], None, None
        self.running = False

    def rebuild(self):
        self.stop()
        return self.start()

    # ---- lớp đang chọn
    def layer(self):
        try:
            lyr = self.iface.layerTreeView().currentLayer()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_toolbar:LayerToolbar.layer", _td_e)
            lyr = None
        return lyr or self.iface.activeLayer()

    def layers(self):
        try:
            ls = self.iface.layerTreeView().selectedLayers()
            if ls:
                return ls
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_toolbar:LayerToolbar.layers", _td_e)
        lyr = self.layer()
        return [lyr] if lyr is not None else []

    # ---- nút
    def _act(self, menu, text, fn, tip=""):
        a = menu.addAction(text)
        a.triggered.connect(lambda _c=False, f=guard(self.iface, text.rstrip("…"), fn): f())
        if tip:
            a.setToolTip(K.tip(tip))        # may hold field names; the status bar draws plain text
            a.setStatusTip(tip)
        return a

    def _icon(self, k):
        if k == "menu":
            return QIcon(os.path.join(HERE, "icon.png"))
        return QIcon(os.path.join(ICONS, ICON.get(k, "tools.svg")))

    def _button(self, k, parent):
        h = self.hub
        b = _td_QToolButton(parent)
        b.setIcon(self._icon(k))
        b.setAutoRaise(True)
        b.setObjectName(f"td_lt_{k}")
        m = _td_QMenu(b)
        m.setToolTipsVisible(True)
        main = None
        tip = ""
        if k == "style":
            from . import autostyle as AS

            def style_click():
                lyrs = [x for x in self.layers() if AS.style_kind(x) != "none"]
                done = [x for x in lyrs if AS.current_style(x)]
                if lyrs and len(done) == len(lyrs):
                    for x in lyrs:  # đã tô cả: bấm lại là đổi màu khác
                        AS.recolor(x)
                else:
                    h.smart_style(lyrs or None)

            main = style_click
            tip = "Tô màu lớp đang chọn: theo trường đáng tô (trạng thái, loài, năm trồng…) hoặc viền, theo Cài đặt " \
                  "(bấm lại: màu khác). Mũi tên: tô theo trường, kiểu gốc, tùy chỉnh, mọi lớp đang mở"
            self._act(m, "Tô màu theo trường (tự chọn thông minh)", lambda: h.thematic_auto(None),
                      "Plugin chọn trường đáng tô nhất, chia nhóm, chọn màu; không có trường đáng tô thì tô viền")
            sub = m.addMenu("Tô theo trường")
            sub.setToolTipsVisible(True)
            sub.aboutToShow.connect(lambda mm=sub: self._fill_fields(mm))
            self._act(m, "Tô màu theo trường…", lambda: h.open_thematic(self.layer()),
                      "Chọn trường, cách chia, số nhóm, bảng màu, độ đục; bảng nhóm (số lô, diện tích) sao chép được")
            self._act(m, "Tô màu viền lớp đang chọn", lambda: h.autostyle(None),
                      "Viền một màu dễ phân biệt, nền trong suốt (như bản 1.17)")
            self._act(m, "Màu khác", lambda: [AS.recolor(x) for x in self.layers() if AS.current_style(x)])
            self._act(m, "Tùy chỉnh viền…", lambda: h.style_custom(self.layer()),
                      "Màu, độ dày, kiểu nét, nét lót, tô nền của lớp; áp ngay; nhớ cho tệp (lớp đang tô theo trường: "
                      "mở hộp Tô màu theo trường)")
            self._act(m, "Kiểu gốc (trước khi tô)", lambda: [AS.restore(x) for x in self.layers()],
                      "Trả ký hiệu cũ của lớp (nhãn giữ nguyên)")
            m.addSeparator()
            self._act(m, "Tô mọi lớp đang mở (mỗi lớp một màu)", h.autostyle_all)
            self._act(m, "Trả kiểu gốc mọi lớp", h.restore_all)
        elif k == "labels":
            def labels_click():
                lyr = self.layer()
                if lyr is not None and hasattr(lyr, "labelsEnabled") and lyr.labelsEnabled():
                    lyr.setLabelsEnabled(False)  # đang có nhãn: bấm là tắt
                    lyr.triggerRepaint()
                else:
                    h.labels_quick(lyr)

            main = labels_click
            tip = "Gắn nhãn nhanh cho lớp đang chọn (đang có nhãn thì tắt). Mũi tên: Nhãn thông minh…"
            self._act(m, "Nhãn nhanh (gắn theo gợi ý)", lambda: h.labels_quick(self.layer()))
            self._act(m, "Nhãn thông minh…", lambda: h.open_labels(self.layer()))
            self._act(m, "Bật / tắt nhãn lớp này", lambda: self._toggle_labels())
            # mẫu nhãn của bạn — chọn là lớp đang chọn có nhãn đó
            m.addSeparator()
            sub = m.addMenu("Mẫu nhãn của bạn")
            sub.setToolTipsVisible(True)
            sub.aboutToShow.connect(lambda mm=sub: self._fill_tpl(mm))
            self._act(m, "Lưu nhãn lớp này thành mẫu…", lambda: h.labels_save_tpl(self.layer()),
                      "Lưu cách gắn nhãn đang có của lớp (plugin gắn) thành mẫu có tên để lần sau chọn nhanh")
            self._act(m, "Quản lý mẫu nhãn…", lambda: h.labels_manage_tpl(), "Đổi tên, xóa, xếp thứ tự mẫu nhãn")
        elif k == "selinfo":
            from . import sel_info as SI

            b.setCheckable(True)
            b.setChecked(bool(S.opt("si_on")))
            main = None
            tip = "Lô đang chọn: viền sáng, đỉnh đánh số, độ dài cạnh, diện tích ngay trên bản đồ (bật / tắt). " \
                  "Mũi tên: chọn thông tin hiện"
            b.toggled.connect(lambda on: h.set_sel_info(on))
            for key in SI.OPT_KEYS:
                a = m.addAction(SI.OPT_NAMES[key])
                a.setCheckable(True)
                a.setChecked(bool(S.opt(key)))
                a.toggled.connect(lambda on, kk=key: h.set_sel_opt(kk, on))
            m.addSeparator()
            self._act(m, "Chọn trường hiện thêm…", lambda: h.pick_sel_fields(self.layer()),
                      "Trường muốn thấy thêm trong ô thông tin (nhớ theo cấu trúc lớp; nút Gợi ý)")
            a_sum = m.addAction("Bảng tổng hợp khi chọn nhiều lô")
            a_sum.setObjectName("si_sum_on")
            a_sum.setCheckable(True)
            a_sum.setChecked(bool(S.opt("si_sum_on")))
            a_sum.setToolTip("Chọn từ 2 lô: bảng ở góc khung bản đồ — số lô, tổng diện tích, chia nhóm theo trường")
            a_sum.toggled.connect(lambda on: h.set_sel_opt("si_sum_on", on))
            sub = m.addMenu("Chia nhóm bảng tổng hợp theo")
            sub.setToolTipsVisible(True)
            sub.aboutToShow.connect(lambda mm=sub: self._fill_sum(mm))
            m.addSeparator()  # 4 cụm — thông tin hiện · trường thêm, bảng tổng hợp · sao chép · cài đặt
            self._act(m, "Sao chép bảng tọa độ đỉnh (lô đang chọn)", h.copy_sel_table,
                      "Số hiệu đỉnh, X (Bắc), Y (Đông), cạnh — dán vào Excel")
            self._act(m, "Sao chép bảng tổng hợp (lô đang chọn)", lambda: h.copy_sel_summary(None),
                      "Số lô, tổng diện tích, các nhóm — dán vào Excel")
            m.addSeparator()
            self._act(m, "Cài đặt…", lambda: h.open_settings_117())
            m.aboutToShow.connect(lambda mm=m: self._sync_sel_menu(mm))
        elif k == "qa":
            main = lambda: h.open_qa(self.layer())  # noqa: E731
            tip = "Kiểm tra toàn diện lớp đang chọn. Mũi tên: nhận diện lớp, thống kê chi tiết"
            self._act(m, "Kiểm tra toàn diện lớp…", lambda: h.open_qa(self.layer()))
            self._act(m, "Nhận diện lớp (loại bản đồ, trường)…", lambda: h.open_ident(self.layer()))
            m.addSeparator()
            self._act(m, "Thống kê chi tiết → Excel…", lambda: h.export_stats(self.layer()))
        elif k == "textconv":
            main = lambda: h.open_textconv(self.layer())  # noqa: E731
            tip = "Chuyển mã chữ & Lưu thành… (TCVN3, VNI… ↔ Unicode) cho lớp đang chọn"
            m = None
        elif k == "folder":
            main = lambda: h.open_folder(self.layers())  # noqa: E731
            tip = "Mở thư mục chứa lớp đang chọn. Mũi tên: sao chép đường dẫn"
            self._act(m, "Mở thư mục chứa lớp", lambda: h.open_folder(self.layers()))
            self._act(m, "Sao chép đường dẫn tệp", lambda: h.copy_path(self.layer()))
        elif k == "snap":
            main = lambda: h.snap_only(self.layer())  # noqa: E731
            tip = "Chỉ bắt điểm vào lớp đang chọn (đỉnh + cạnh)"
            m = None
        elif k == "ident":
            main = lambda: h.open_ident(self.layer())  # noqa: E731
            tip = "Nhận diện lớp: loại bản đồ, trường nào là gì (sửa nếu sai, nhớ theo cấu trúc)"
            m = None
        elif k == "pick":  # cùng lệnh (bật / tắt công cụ) với menu Lớp bản đồ và thanh công cụ Forest and Parcel Toolkit
            a = getattr(h, "a", {}).get("lp_pick")
            if a is None:
                b.deleteLater()
                return None
            b.setDefaultAction(a)
            tip = "Chọn ở mọi lớp (như MapInfo): nhấp vào đối tượng bất kỳ lớp nào đang hiện — lớp đó sáng ở bảng này. " \
                  "Nhấp lại đúng chỗ: lớp bên dưới; Shift: thêm / bớt; kéo khung: chọn ở mọi lớp; Esc: bỏ chọn"
            m = None
        elif k == "menu":
            lm = getattr(h, "layer_menu", None)
            if lm is None:
                return None
            m = lm.menu  # dùng chung menu chuột phải ▸ Forest and Parcel Toolkit (tự dựng lại theo lớp mỗi lần mở)
            tip = "Mọi việc của Forest and Parcel Toolkit cho lớp đang chọn (như chuột phải lớp ▸ Forest and Parcel Toolkit)"
        if main is not None:
            b.clicked.connect(lambda _c=False, f=guard(self.iface, NAMES[k].rstrip(" ▾"), main): f())
        if m is not None:
            b.setMenu(m)
            b.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup if (main is not None or k == "selinfo")
                           else QToolButton.ToolButtonPopupMode.InstantPopup)
        b.setToolTip(f"Forest and Parcel Toolkit — {tip}")
        return b

    def _toggle_labels(self):
        lyr = self.layer()
        if lyr is not None and hasattr(lyr, "setLabelsEnabled"):
            lyr.setLabelsEnabled(not lyr.labelsEnabled())
            lyr.triggerRepaint()

    def _sync_sel_menu(self, m):
        from . import sel_info as SI

        acts = [a for a in m.actions() if a.isCheckable() and not a.objectName()]
        for a, key in zip(acts, SI.OPT_KEYS):
            a.blockSignals(True)
            a.setChecked(bool(S.opt(key)))
            a.blockSignals(False)
        for a in m.actions():
            if a.objectName() == "si_sum_on":
                a.blockSignals(True)
                a.setChecked(bool(S.opt("si_sum_on")))
                a.blockSignals(False)

    def _fill_fields(self, mm):
        """Menu “Tô theo trường”: các trường đáng tô của lớp đang chọn (xếp theo gợi ý)."""
        from . import thematic as TM

        mm.clear()
        lyr = self.layer()
        cands = []
        try:
            from qgis.core import QgsVectorLayer

            if isinstance(lyr, QgsVectorLayer) and lyr.isSpatial():
                cands = TM.candidates(lyr)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_toolbar:LayerToolbar._fill_fields", _td_e)
        cur = TM.current(lyr).get("field") if lyr is not None else None
        for c in cands[:12]:
            a = self._act(mm, c.label, lambda f=c.field: self.hub.thematic_field(self.layer(), f), c.reason)
            a.setCheckable(True)
            a.setChecked(c.field == cur)
        if not cands:
            a = mm.addAction("(lớp không có trường đáng tô theo nhóm)")
            a.setEnabled(False)
        mm.addSeparator()
        self._act(mm, "Trường khác…", lambda: self.hub.open_thematic(self.layer()))
        # kiểu tô — nền mờ + viền / chỉ viền mỗi nhóm một màu / chỉ viền một màu (nền trong suốt)
        from ..core import thematic as TH

        mm.addSeparator()
        sec = mm.addAction("Kiểu tô")
        sec.setEnabled(False)
        cur_st = TH.style_key((TM.current(lyr) if lyr is not None else {}).get("style") or S.opt("tm_style"))
        tips = {"fill": "Tô nền mờ theo màu nhóm + viền (như trước)",
                "line": "Nền trong suốt, viền mỗi nhóm một màu — thấy ảnh vệ tinh bên dưới",
                "line1": "Nền trong suốt, mọi nhóm cùng một màu viền; vẫn giữ nhóm (chú giải, số lô, bật / tắt nhóm)"}
        for k, t in TH.STYLES.items():
            a = self._act(mm, t, lambda k=k: self.hub.thematic_style(self.layer(), k),
                          tips[k] + ". Nhớ làm kiểu mặc định khi tô theo trường.")
            a.setCheckable(True)
            a.setChecked(k == cur_st)

    def _fill_tpl(self, mm):
        """Menu “Mẫu nhãn của bạn”: các mẫu đã lưu (bấm là gắn cho lớp đang chọn)."""
        from . import labels_dialog as LD

        mm.clear()
        items = LD.templates()
        for t in items:
            self._act(mm, t["name"], lambda tid=t["id"]: self.hub.labels_template(self.layer(), tid), LD.tpl_text(t))
        if not items:
            a = mm.addAction("(chưa có mẫu — Nhãn thông minh… ▸ Lưu thành mẫu…)")
            a.setEnabled(False)

    def _fill_sum(self, mm):
        """Menu “Chia nhóm bảng tổng hợp theo”: Tự chọn, Không chia nhóm, các trường nên chia của lớp đang chọn."""
        from ..core import layer_ident as LI
        from . import sel_info as SI
        from . import thematic as TM

        mm.clear()
        lyr = self.layer()
        names, cur = [], None
        try:
            from qgis.core import QgsVectorLayer

            if isinstance(lyr, QgsVectorLayer) and lyr.isSpatial():
                idn = LI.identify(lyr)
                cur = S.recall(SI.SUM_MEM, idn.fingerprint)
                personal = set(idn.personal or {})
                for r in SI.AUTO_ROLES:
                    f = idn.roles.get(r)
                    if f and f not in names and f not in personal:
                        names.append(f)
                for c in TM.candidates(lyr, idn)[:10]:
                    if c.field not in names:
                        names.append(c.field)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.layer_toolbar:LayerToolbar._fill_sum", _td_e)
        for text, val in (("Tự chọn (trường đang tô màu → loài → năm trồng…)", None), ("Không chia nhóm", "")):
            a = self._act(mm, text, lambda v=val: self.hub.set_sum_field(self.layer(), v))
            a.setCheckable(True)
            a.setChecked(cur == val if val is not None else cur is None)
        mm.addSeparator()
        for n in names[:14]:
            a = self._act(mm, n, lambda v=n: self.hub.set_sum_field(self.layer(), v))
            a.setCheckable(True)
            a.setChecked(cur == n)

    def sync(self):
        """Đồng bộ nút Lô đang chọn với Cài đặt (đổi ở nơi khác)."""
        b = self.buttons.get("selinfo")
        if b is not None:
            b.blockSignals(True)
            b.setChecked(bool(S.opt("si_on")))
            b.blockSignals(False)
