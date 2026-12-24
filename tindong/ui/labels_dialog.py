"""Nhãn thông minh: hộp chọn mẫu nhãn theo loại lớp và theo DỮ LIỆU THẬT của lớp, Nhãn nhanh
(một bấm, không mở hộp), đề nghị gắn nhãn khi thêm lớp lô / thửa / hành chính / OTC, và áp lại nhãn đã nhớ."""
from __future__ import annotations

import json

from qgis.core import QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QObject, Qt, QTimer
from qgis.PyQt.QtWidgets import (QComboBox, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGridLayout, QHBoxLayout,
                                 QListWidget, QMessageBox, QPlainTextEdit, QSpinBox, QVBoxLayout)

from .. import settings as S
from ..core import area as AR
from ..core import fingerprint as FP
from ..core import label_tpl as LT
from ..core import labels as L
from ..core import safe as K
from . import fit
from ..core.log import note as _log_note
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QGroupBox as _td_QGroupBox, QInputDialog as _td_QInputDialog, QLabel as _td_QLabel, QMenu as _td_QMenu, QMessageBox as _td_QMessageBox, QPushButton as _td_QPushButton, QToolButton as _td_QToolButton
from ..i18n.qtx import tbar as _tdbar

MEM = "lbl_mem"
AUTO = "lbl_auto"
NEVER = "lbl_never"
TITLE = "Nhãn thông minh — Forest and Parcel Toolkit"
OFFER_TYPES = ("lo_rung", "thua_dat", "hanh_chinh", "otc")
HIDE_KINDS = ("cccd", "sdt", "email", "ngaycap")  # không bao giờ cho chọn làm nhãn


def _tcvn(layer) -> set:
    try:
        from .attr_write import tcvn_fields

        return tcvn_fields(layer)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.labels_dialog:_tcvn", _td_e)
        return set()


def _on_imagery(layer) -> bool:
    try:
        from .autostyle import palette_for

        return palette_for(exclude=layer) == "bright"
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.labels_dialog:_on_imagery", _td_e)
        return True


def _identity(layer):
    """Nhận diện lớp — None nếu lỗi (nhãn vẫn chạy theo tên trường như trước)."""
    try:
        from ..core import layer_ident as LI

        return LI.identify(layer)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.labels_dialog:_identity", _td_e)
        return None


def _min_fill() -> float:
    return max(0.0, min(1.0, float(S.opt("lbl_min_fill")) / 100.0))


def suggest(layer, prof: dict | None = None, fill: dict | None = None, ltype: str | None = None,
            preset: str | None = None, area_from: str | None = None, owner: bool = False,
            size: float | None = None, overrides: dict | None = None, auto_scale: bool | None = None,
            scales: tuple | None = None) -> dict:
    """Cấu hình nhãn tốt nhất cho lớp theo dữ liệu thật (dùng chung cho hộp thoại, Nhãn nhanh, áp lại đã nhớ)."""
    prof = prof or FP.layer_profile(layer)
    names = layer.fields().names()
    fill = fill if fill is not None else L.layer_fill(layer)
    roles, info = L.smart_roles(names, fill, _min_fill())
    idn = _identity(layer)
    if idn is not None:  # vai trò nhận theo giá trị / bạn sửa trong hộp Nhận diện lớp
        mf = _min_fill()
        for role in ("tk", "k", "species", "year", "area", "landuse", "sheet", "parcel", "plot", "d13", "hvn", "name"):
            fld = idn.roles.get(role)
            forced = idn.how.get(role, "").startswith("bạn chọn")
            if idn.how.get(role) == "bạn chọn: không có":
                roles.pop(role, None)
                continue
            if fld and (role not in roles or forced) and (fill is None or forced or fill.get(fld, 1.0) >= mf):
                roles[role] = fld
        codes = idn.code_fields()
        if codes and (any(idn.how.get(k, "") == "bạn chọn" for k in ("lo", "lot_name", "seq")) or
                      not roles.get("_code")):
            keep = [c for c in codes if fill is None or fill.get(c, 1.0) > 0] or codes
            roles["_code"] = keep
    for role, v in (overrides or {}).items():
        if v is None:
            continue
        if role == "code":
            for k in ("_code", "lo", "lot_name"):
                roles.pop(k, None)
            if v:
                roles["_code"] = [v]
        elif v:
            roles[role] = v
        else:
            roles.pop(role, None)
    t = ltype or prof["type"]
    if not ltype and idn is not None and idn.type in L.PRESETS and (prof["type"] in ("khac", "diem") or
                                                                     idn.overridden):
        t = idn.type
    p = preset or L.DEFAULT_PRESET.get(t, "ten")
    af = area_from or S.opt("lbl_area_from")
    sz = float(size if size is not None else S.opt("lbl_size"))
    personal = dict(prof.get("personal") or {})
    if idn is not None:
        personal.update(idn.personal)
    cfg = L.build(t, p, roles, _tcvn(layer) | (idn.tcvn if idn is not None else set()), af, owner, personal, names,
                  geom_m2=AR.expr_m2(layer.crs()))
    auto = S.opt("lbl_auto_scale") if auto_scale is None else bool(auto_scale)
    if auto:
        med = L.median_area_ha(layer)
        fu, cu, fa = L.auto_scales(med, sz, max(1, len(cfg.get("lines") or []) or 3))
    elif scales:
        fu, cu, fa = (list(scales) + [0, 0, 0])[:3]
        med = None
    else:
        fu, cu, fa = int(S.opt("lbl_full_until")), int(S.opt("lbl_code_until")), 0
        med = None
    cfg.update({"type": t, "preset": p, "area_from": af, "owner": bool(owner), "size": sz, "full_until": int(fu),
                "code_until": int(cu), "far_until": int(fa), "auto_scale": bool(auto), "median_ha": med,
                "skipped": info["skipped"], "overrides": dict(overrides or {}), "v": 2})
    return cfg


CFG_PROP = "tindong/labels_cfg"   # cấu hình nhãn plugin vừa gắn (để Lưu nhãn lớp này thành mẫu)
CFG_KEEP = ("type", "preset", "area_from", "owner", "size", "auto_scale", "full_until", "code_until", "far_until",
            "overrides", "full", "built_full", "color", "buffer", "bold", "tpl")


def apply_cfg(layer, cfg: dict) -> None:
    L.apply(layer, cfg, on_imagery=_on_imagery(layer), size_pt=float(cfg.get("size", S.opt("lbl_size"))),
            full_until=int(cfg.get("full_until", S.opt("lbl_full_until"))),
            code_until=int(cfg.get("code_until", S.opt("lbl_code_until"))),
            far_until=int(cfg.get("far_until", 0)))
    try:
        layer.setCustomProperty(CFG_PROP, json.dumps({k: cfg[k] for k in CFG_KEEP if k in cfg}, ensure_ascii=False))
    except (TypeError, ValueError) as _td_e:
        _log_note("ui.labels_dialog:apply_cfg", _td_e)


# ---------------------------------------------------------------- 4.6.1: mẫu nhãn của bạn
def templates() -> list:
    return LT.load(S.json_get)


def save_templates(items: list) -> None:
    LT.save(S.json_put, items)


def tpl_text(tpl: dict) -> str:
    """Mô tả một dòng của mẫu (tên loại bản đồ, mẫu dòng, trường bạn chọn, cỡ / màu chữ)."""
    return LT.describe(tpl, dict(FP.TYPES), dict(L.PRESETS.get(tpl.get("type"), [])), L.ROLE_NAMES)


def tpl_default_name(cfg: dict) -> str:
    return LT.default_name({"type": cfg.get("type"), "preset": cfg.get("preset"), "size": cfg.get("size")},
                           dict(FP.TYPES), dict(L.PRESETS.get(cfg.get("type"), [])))


def tpl_cfg(layer, tpl: dict) -> tuple[dict, list]:
    """Cấu hình nhãn cho `layer` từ mẫu: trường khớp theo tên (đúng / gần), không có thì tự nhận theo nghĩa dòng;
    biểu thức tự sửa chỉ dùng khi mọi trường khớp. Trả (cấu hình, các dòng báo khớp trường)."""
    tpl = LT.clean(tpl)
    names = layer.fields().names()
    ov, notes = LT.map_overrides(tpl.get("overrides") or {}, names, L.ROLE_NAMES)
    fu, cu, fa = tpl["scales"]
    cfg = suggest(layer, ltype=tpl["type"], preset=tpl["preset"] or None, area_from=tpl.get("area_from") or None,
                  owner=tpl["owner"], size=tpl["size"], overrides=ov, auto_scale=tpl["auto_scale"],
                  scales=(fu, cu, fa))
    if tpl.get("expr"):
        ex, missing = LT.map_expr(tpl["expr"], names)
        err = L.check_expression(layer, ex) if ex is not None else ""
        if ex is not None and not err:
            cfg["built_full"] = cfg["full"]
            cfg["full"] = ex
        elif ex is None:
            notes.append("biểu thức tự sửa dùng trường lớp này không có (" + ", ".join(missing[:4]) +
                         ") → gắn theo mẫu dòng")
        else:
            notes.append(f"biểu thức tự sửa lỗi trên lớp này ({err}) → gắn theo mẫu dòng")
    cfg.update({"color": tpl["color"], "buffer": tpl["buffer"], "bold": tpl["bold"], "tpl": tpl["name"]})
    return cfg, notes


def tpl_apply(layer, tid: str) -> tuple[dict | None, str]:
    """Áp mẫu `tid` cho lớp. Trả (cấu hình | None khi không có mẫu, câu báo)."""
    tpl = LT.find(templates(), tid)
    if tpl is None:
        return None, "Không còn mẫu này (đã xóa?)."
    cfg, notes = tpl_cfg(layer, tpl)
    apply_cfg(layer, cfg)
    fill = L.layer_fill(layer)
    msg = f"Mẫu “{tpl['name']}”: " + L.describe(cfg, fill)
    if notes:
        msg += " Khớp trường: " + "; ".join(notes) + "."
    return cfg, msg


def layer_cfg(layer) -> dict | None:
    """Cấu hình nhãn plugin đã gắn cho lớp (None: nhãn không do plugin gắn / chưa có nhãn)."""
    try:
        raw = layer.customProperty(CFG_PROP)
        cfg = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        cfg = None
    return cfg if isinstance(cfg, dict) and cfg.get("full") else None


def tpl_save_cfg(cfg: dict, name: str) -> dict:
    """Lưu cấu hình thành mẫu tên `name` (trùng tên: thay mẫu cũ). Trả mẫu đã lưu."""
    tpl = LT.from_cfg(cfg, name, cfg.get("built_full") or cfg.get("full") or "")
    save_templates(LT.upsert(templates(), tpl))
    return next((t for t in templates() if t["name"].lower() == tpl["name"].lower()), tpl)


class TemplateManager(_td_QDialog):
    """Quản lý mẫu nhãn: đổi tên, xóa, xếp thứ tự (thứ tự hiện trong nút Nhãn ▸ Mẫu nhãn của bạn)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Mẫu nhãn của bạn — Forest and Parcel Toolkit")
        v = QVBoxLayout(self)
        self.hint = _td_QLabel("Thứ tự ở đây là thứ tự trong nút Nhãn ▸ Mẫu nhãn của bạn. Lưu mẫu mới: hộp Nhãn thông minh ▸ "
                           "Lưu thành mẫu…, hoặc nút Nhãn ▸ Lưu nhãn lớp này thành mẫu….")
        self.hint.setWordWrap(True)
        v.addWidget(self.hint)
        self.lst = QListWidget()
        v.addWidget(self.lst, 1)
        row = QHBoxLayout()
        self.b_ren = _td_QPushButton("Đổi tên…")
        self.b_del = _td_QPushButton("Xóa")
        self.b_up = _td_QPushButton("Lên")
        self.b_dn = _td_QPushButton("Xuống")
        for b in (self.b_ren, self.b_del, self.b_up, self.b_dn):
            row.addWidget(b)
        row.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.button(QDialogButtonBox.StandardButton.Close).setText("Đóng")
        bb.rejected.connect(self.reject)
        row.addWidget(bb)
        v.addLayout(row)
        self.b_ren.clicked.connect(lambda _c=False: self.rename())
        self.b_del.clicked.connect(lambda _c=False: self.remove())
        self.b_up.clicked.connect(lambda _c=False: self.move(-1))
        self.b_dn.clicked.connect(lambda _c=False: self.move(1))
        self.lst.currentRowChanged.connect(lambda _r: self._buttons())
        self.fill()
        self.resize(620, 360)

    def fill(self, select: str | None = None):
        from qgis.PyQt.QtCore import Qt
        from qgis.PyQt.QtWidgets import QListWidgetItem

        self.lst.clear()
        for t in templates():
            it = QListWidgetItem(t["name"])
            it.setData(Qt.ItemDataRole.UserRole, t["id"])
            it.setToolTip(K.tip(tpl_text(t)))
            self.lst.addItem(it)
            if t["id"] == select:
                self.lst.setCurrentItem(it)
        if self.lst.currentRow() < 0 and self.lst.count():
            self.lst.setCurrentRow(0)
        self._buttons()

    def current_id(self) -> str:
        from qgis.PyQt.QtCore import Qt

        it = self.lst.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it is not None else ""

    def _buttons(self):
        on = bool(self.current_id())
        for b in (self.b_ren, self.b_del, self.b_up, self.b_dn):
            b.setEnabled(on)

    def rename(self, name: str | None = None):
        tid = self.current_id()
        if not tid:
            return
        if name is None:

            cur = LT.find(templates(), tid) or {}
            name, ok = _td_QInputDialog.getText(self, self.windowTitle(), "Tên mới của mẫu:", text=cur.get("name", ""))
            if not ok:
                return
        save_templates(LT.rename(templates(), tid, name))
        self.fill(tid)

    def remove(self, confirm: bool = True):
        tid = self.current_id()
        if not tid:
            return
        if confirm:
            cur = LT.find(templates(), tid) or {}
            if _td_QMessageBox.question(self, self.windowTitle(), K.tip(f"Xóa mẫu nhãn “{cur.get('name', '')}”?")) != \
                    QMessageBox.StandardButton.Yes:
                return
        save_templates(LT.remove(templates(), tid))
        self.fill()

    def move(self, step: int):
        tid = self.current_id()
        if tid:
            save_templates(LT.move(templates(), tid, step))
            self.fill(tid)


def open_manager(iface, keep: list):
    d = TemplateManager(iface.mainWindow() if iface is not None else None)
    keep.append(d)
    d.finished.connect(lambda _r: keep.remove(d) if d in keep else None)
    fit.show(d)
    return d


def _remember(prof: dict, cfg: dict) -> None:
    keep = ("type", "preset", "area_from", "owner", "full", "short", "size", "full_until", "code_until", "far_until",
            "auto_scale", "overrides", "v", "color", "buffer", "bold")
    S.remember(MEM, prof["fingerprint"], {k: cfg[k] for k in keep if k in cfg}, limit=200)


def apply_remembered(layer, cfg: dict) -> dict:
    """Áp cấu hình đã nhớ cho lớp cùng cấu trúc. Bản 1.15 (v=2): tính lại trường và tỷ lệ theo dữ liệu lớp mới."""
    if int(cfg.get("v", 1)) >= 2:
        c = suggest(layer, ltype=cfg.get("type"), preset=cfg.get("preset"), area_from=cfg.get("area_from"),
                    owner=bool(cfg.get("owner")), size=cfg.get("size"), overrides=cfg.get("overrides"),
                    auto_scale=cfg.get("auto_scale"),
                    scales=(cfg.get("full_until"), cfg.get("code_until"), cfg.get("far_until", 0)))
        c.update({k: cfg[k] for k in ("color", "buffer", "bold") if k in cfg})   # màu / viền chữ đã nhớ
        apply_cfg(layer, c)
        return c
    apply_cfg(layer, cfg)
    return cfg


def quick(layer, remember: bool = True) -> tuple[dict, str]:
    """Nhãn nhanh: áp gợi ý tốt nhất, không mở hộp. Trả (cấu hình, câu báo)."""
    prof = FP.layer_profile(layer)
    fill = L.layer_fill(layer)
    mem = S.recall(MEM, prof["fingerprint"])
    if isinstance(mem, dict) and int(mem.get("v", 1)) >= 2:
        cfg = apply_remembered(layer, mem)
    else:
        cfg = suggest(layer, prof, fill)
        apply_cfg(layer, cfg)
        if remember:
            _remember(prof, cfg)
    return cfg, L.describe(cfg, fill)


class LabelsDialog(_td_QDialog):
    def __init__(self, iface, layer, parent=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.iface = iface
        self.layer = layer
        self.setWindowTitle(TITLE)
        self.prof = FP.layer_profile(layer)
        self.tcvn = _tcvn(layer)
        self.fill = L.layer_fill(layer)
        self.median = L.median_area_ha(layer)
        self.role_cbs: dict = {}
        v = QVBoxLayout(self)
        why = "; ".join(self.prof["why"]) or "theo tên trường"
        med = (" Lô trung vị " + f"{self.median:.2f}".replace(".", ",") + " ha." if self.median else "")
        self.info = _td_QLabel(f"Lớp “{K.esc(layer.name())}”: nhận là <b>{self.prof['type_name']}</b> "
                           f"(độ tin cậy {round(self.prof['confidence'] * 100)}% — {K.esc(why)}).{med} "
                           + (f"Trường chữ TCVN3 tự đổi sang Unicode: {K.esc(', '.join(sorted(self.tcvn)))}." if self.tcvn
                              else ""))
        self.info.setWordWrap(True)
        v.addWidget(self.info)
        f = QFormLayout()
        self.type_cb = QComboBox()
        for k, n in FP.TYPES.items():
            self.type_cb.addItem(n, k)
        self.type_cb.setCurrentIndex(self.type_cb.findData(self.prof["type"]))
        self.preset_cb = QComboBox()
        self.area_cb = QComboBox()
        for k, n in (("auto", "Trường diện tích nếu > 0, không thì tính từ hình"), ("field", "Chỉ trường diện tích"),
                     ("geom", "Tính từ hình")):
            self.area_cb.addItem(n, k)
        self.area_cb.setCurrentIndex(max(0, self.area_cb.findData(S.opt("lbl_area_from"))))
        self.owner_cb = _td_QCheckBox("In cả tên chủ rừng (chỉ dùng nội bộ; không in CCCD, SĐT)")
        self.size_sb = QDoubleSpinBox()
        self.size_sb.setToolTip("Cỡ chữ nhãn (mặc định theo Cài đặt, 8 pt).")
        self.size_sb.setRange(5, 20)
        self.size_sb.setSingleStep(0.5)
        self.size_sb.setSuffix(" pt")
        self.size_sb.setValue(float(S.opt("lbl_size")))
        f.addRow("Loại bản đồ", self.type_cb)
        f.addRow("Mẫu nhãn", self.preset_cb)
        # mẫu nhãn của bạn — chọn để nạp cách gắn đã lưu; lưu cách đang chọn thành mẫu có tên
        self.tpl_cb = QComboBox()
        self.tpl_cb.setToolTip("Mẫu nhãn bạn đã lưu: chọn để nạp (loại bản đồ, mẫu dòng, trường, cỡ / màu chữ…) rồi "
                               "bấm Áp dụng. Trường khác tên ở lớp này: plugin khớp tên gần, không có thì tự nhận theo "
                               "nghĩa dòng và báo.")
        self.b_tpl_save = _td_QPushButton("Lưu thành mẫu…")
        self.b_tpl_save.setToolTip("Lưu cách gắn nhãn đang chọn (kể cả biểu thức đã sửa, màu, viền chữ) thành mẫu có tên — "
                                   "lần sau chọn ở đây hoặc nút Nhãn ▸ Mẫu nhãn của bạn")
        self.b_tpl_mng = _td_QPushButton("Quản lý…")
        self.b_tpl_mng.setToolTip("Đổi tên, xóa, xếp thứ tự mẫu nhãn")
        trow = QHBoxLayout()
        trow.addWidget(self.tpl_cb, 1)
        trow.addWidget(self.b_tpl_save)
        trow.addWidget(self.b_tpl_mng)
        f.addRow("Mẫu của bạn", trow)
        v.addLayout(f)
        self.roles_box = _td_QGroupBox("Trường cho từng dòng (số % là tỷ lệ lô có giá trị)")
        self.roles_grid = QGridLayout(self.roles_box)
        v.addWidget(self.roles_box)
        f2 = QFormLayout()
        f2.addRow("Diện tích", self.area_cb)
        f2.addRow("", self.owner_cb)
        f2.addRow("Cỡ chữ", self.size_sb)
        from qgis.gui import QgsColorButton

        self.color_bt = QgsColorButton()   # màu chữ (trống = theo nền), viền chữ, chữ đậm
        self.color_bt.setShowNull(True, "Tự động theo nền")
        self.color_bt.setToNull()
        self.color_bt.setToolTip("Màu chữ nhãn. Tự động: trắng khi đang hiện ảnh vệ tinh, gần đen trên nền sáng.")
        self.buffer_cb = _td_QCheckBox("Viền chữ")
        self.buffer_cb.setToolTip("Viền mảnh quanh chữ (màu tương phản) để đọc rõ trên ảnh và nền nhiều màu")
        self.buffer_cb.setChecked(True)
        self.bold_cb = _td_QCheckBox("Chữ đậm")
        lrow = QHBoxLayout()
        lrow.addWidget(self.color_bt)
        lrow.addWidget(self.buffer_cb)
        lrow.addWidget(self.bold_cb)
        lrow.addStretch(1)
        f2.addRow("Màu chữ", lrow)
        self.auto_cb = _td_QCheckBox("Tự tính tỷ lệ hiện nhãn theo cỡ lô")
        self.auto_cb.setChecked(bool(S.opt("lbl_auto_scale")))
        f2.addRow("", self.auto_cb)
        self.full = QSpinBox()
        self.full.setToolTip("Nhãn đủ dòng khi bản đồ gần hơn tỷ lệ này (mặc định 1:10.000). Tăng số → đủ dòng ở cả tỷ lệ xa "
                             "hơn (dễ rối); “luôn đủ dòng” = không ẩn.")
        self.full.setRange(0, 1000000)
        self.full.setSingleStep(1000)
        self.full.setPrefix("1:")
        self.full.setSpecialValueText("luôn đủ dòng, không ẩn")
        self.full.setValue(int(S.opt("lbl_full_until")))
        self.code = QSpinBox()
        self.code.setToolTip("Chỉ hiện mã lô tới tỷ lệ này (mặc định 1:25.000); xa hơn ẩn nhãn.")
        self.code.setRange(0, 5000000)
        self.code.setSingleStep(5000)
        self.code.setPrefix("1:")
        self.code.setValue(int(S.opt("lbl_code_until")))
        self.far = QSpinBox()
        self.far.setToolTip("Lô đủ lớn vẫn hiện mã tới tỷ lệ này dù xa hơn mức “chỉ mã” (mặc định không).")
        self.far.setRange(0, 5000000)
        self.far.setSingleStep(10000)
        self.far.setPrefix("1:")
        self.far.setSpecialValueText("không")
        self.far.setValue(0)
        f2.addRow("Đủ dòng khi gần hơn", self.full)
        f2.addRow("Chỉ mã tới", self.code)
        f2.addRow("Mã ở lô đủ lớn tới", self.far)
        v.addLayout(f2)
        v.addWidget(_td_QLabel("Biểu thức (sửa được):"))
        self.expr = QPlainTextEdit()
        self.expr.setMaximumHeight(90)
        v.addWidget(self.expr)
        v.addWidget(_td_QLabel("Xem trước 5 lô nhiều dữ liệu nhất:"))
        self.prev = QListWidget()
        self.prev.setMaximumHeight(110)
        v.addWidget(self.prev)
        self.remember = _td_QCheckBox("Nhớ cho lớp cùng cấu trúc (mở lớp giống thế này sẽ hỏi áp nhãn)")
        self.remember.setChecked(True)
        v.addWidget(self.remember)
        self.msg = _td_QLabel("")
        self.msg.setWordWrap(True)
        self.msg.setTextFormat(Qt.TextFormat.PlainText)     # template names, field names, expression errors
        self.msg.setStyleSheet("color:#a00;")
        v.addWidget(self.msg)
        row = QHBoxLayout()
        b_off = _td_QPushButton("Tắt nhãn")
        b_off.clicked.connect(self._off)
        row.addWidget(b_off)
        row.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Close)
        bb.button(QDialogButtonBox.StandardButton.Apply).setText("Áp dụng")
        bb.button(QDialogButtonBox.StandardButton.Close).setText("Đóng")
        bb.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.apply)
        bb.rejected.connect(self.reject)
        row.addWidget(bb)
        v.addLayout(row)
        self.type_cb.currentIndexChanged.connect(self._presets)
        self.preset_cb.currentIndexChanged.connect(self._build)
        self.area_cb.currentIndexChanged.connect(self._build)
        self.owner_cb.toggled.connect(self._build)
        self.auto_cb.toggled.connect(self._build)
        self.size_sb.valueChanged.connect(lambda _v: self._build())
        self._tpl_expr = ""   # biểu thức tự sửa của mẫu vừa nạp (giữ tới khi bạn đổi lựa chọn)
        self._tpl_notes: list = []
        self.tpl_cb.activated.connect(lambda _i: self.load_template(self.tpl_cb.currentData()))
        self.b_tpl_save.clicked.connect(lambda _c=False: self.save_template())
        self.b_tpl_mng.clicked.connect(lambda _c=False: self._manage())
        self._fill_tpl()
        mem = S.recall(MEM, self.prof["fingerprint"])
        self._mem = mem if isinstance(mem, dict) else None
        if self._mem:
            self.type_cb.setCurrentIndex(max(0, self.type_cb.findData(self._mem.get("type"))))
        self._presets()
        if self._mem:
            self.preset_cb.setCurrentIndex(max(0, self.preset_cb.findData(self._mem.get("preset"))))
            self.owner_cb.setChecked(bool(self._mem.get("owner")))
            self._set_look(self._mem)
            if "auto_scale" in self._mem:
                self.auto_cb.setChecked(bool(self._mem.get("auto_scale")))
            for role, val in (self._mem.get("overrides") or {}).items():
                cb = self.role_cbs.get(role)
                if cb is not None and val is not None:
                    cb.setCurrentIndex(max(0, cb.findData(val)))
        self.resize(680, 760)

    # ---- trường theo vai trò
    def _field_items(self) -> list:
        personal = self.prof.get("personal") or {}
        names = [n for n in self.layer.fields().names() if personal.get(n) not in HIDE_KINDS]
        return sorted(names, key=lambda n: (-self.fill.get(n, 0.0), n.lower()))

    def _roles_ui(self, ltype: str):
        while self.roles_grid.count():
            it = self.roles_grid.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        self.role_cbs = {}
        auto_roles, _info = L.smart_roles(self.layer.fields().names(), self.fill, _min_fill())
        items = self._field_items()
        for i, role in enumerate(L.ROLES_FOR.get(ltype, ("name",))):
            cb = QComboBox()
            if role == "code":
                cur = (auto_roles.get("_code") or [None])[0]
            else:
                cur = auto_roles.get(role)
            cb.addItem(f"(tự động: {cur} — {round(self.fill.get(cur, 0) * 100)}%)" if cur else "(tự động: không có)",
                       None)
            cb.addItem("(không dùng)", "")
            for n in items:
                cb.addItem(f"{n} — {round(self.fill.get(n, 0) * 100)}%", n)
            cb.currentIndexChanged.connect(lambda _i: self._build())
            self.role_cbs[role] = cb
            self.roles_grid.addWidget(_td_QLabel(L.ROLE_NAMES.get(role, role)), i // 2, (i % 2) * 2)
            self.roles_grid.addWidget(cb, i // 2, (i % 2) * 2 + 1)
        self.roles_box.setVisible(bool(self.role_cbs))

    def _presets(self):
        t = self.type_cb.currentData()
        self.preset_cb.blockSignals(True)
        self.preset_cb.clear()
        for k, n in L.presets_for(t):
            self.preset_cb.addItem(n, k)
        d = L.DEFAULT_PRESET.get(t)
        self.preset_cb.setCurrentIndex(max(0, self.preset_cb.findData(d)))
        self.preset_cb.blockSignals(False)
        self._roles_ui(t)
        self._build()

    def overrides(self) -> dict:
        return {r: cb.currentData() for r, cb in self.role_cbs.items() if cb.currentData() is not None}

    def cfg(self) -> dict:
        auto = self.auto_cb.isChecked()
        c = suggest(self.layer, self.prof, self.fill, ltype=self.type_cb.currentData(),
                    preset=self.preset_cb.currentData(), area_from=self.area_cb.currentData(),
                    owner=self.owner_cb.isChecked(), size=self.size_sb.value(), overrides=self.overrides(),
                    auto_scale=auto, scales=(self.full.value(), self.code.value(), self.far.value()))
        c.update(self.look())
        return c

    # ---- 4.6.1: màu chữ, viền chữ, chữ đậm; mẫu nhãn của bạn
    def look(self) -> dict:
        col = "" if self.color_bt.isNull() else self.color_bt.color().name()
        return {"color": col, "buffer": self.buffer_cb.isChecked(), "bold": self.bold_cb.isChecked()}

    def _set_look(self, src: dict):
        from qgis.PyQt.QtGui import QColor

        if src.get("color"):
            self.color_bt.setColor(QColor(src["color"]))
        else:
            self.color_bt.setToNull()
        self.buffer_cb.setChecked(bool(src.get("buffer", True)))
        self.bold_cb.setChecked(bool(src.get("bold")))

    def _fill_tpl(self, select: str = ""):
        self.tpl_cb.blockSignals(True)
        self.tpl_cb.clear()
        items = templates()
        self.tpl_cb.addItem("(chọn mẫu đã lưu…)" if items else "(chưa có mẫu — chọn xong bấm Lưu thành mẫu…)", "")
        for t in items:
            self.tpl_cb.addItem(t["name"], t["id"])
            self.tpl_cb.setItemData(self.tpl_cb.count() - 1, K.tip(tpl_text(t)), 3)   # 3 = Qt.ToolTipRole
        self.tpl_cb.setCurrentIndex(max(0, self.tpl_cb.findData(select)))
        self.tpl_cb.blockSignals(False)

    def load_template(self, tid: str) -> bool:
        """Nạp mẫu vào hộp (chưa áp — bấm Áp dụng); trường của mẫu khớp sang trường của lớp này."""
        tpl = LT.find(templates(), tid) if tid else None
        if tpl is None:
            return False
        names = self.layer.fields().names()
        ov, notes = LT.map_overrides(tpl.get("overrides") or {}, names, L.ROLE_NAMES)
        self.tpl_cb.blockSignals(True)
        self.tpl_cb.setCurrentIndex(max(0, self.tpl_cb.findData(tid)))
        self.tpl_cb.blockSignals(False)
        self.type_cb.setCurrentIndex(max(0, self.type_cb.findData(tpl["type"])))   # dựng lại mẫu dòng + ô trường
        self.preset_cb.blockSignals(True)
        self.preset_cb.setCurrentIndex(max(0, self.preset_cb.findData(tpl["preset"])))
        self.preset_cb.blockSignals(False)
        self.area_cb.setCurrentIndex(max(0, self.area_cb.findData(tpl.get("area_from") or "auto")))
        self.owner_cb.setChecked(bool(tpl["owner"]))
        self.size_sb.setValue(float(tpl["size"]))
        self.auto_cb.setChecked(bool(tpl["auto_scale"]))
        if not tpl["auto_scale"]:
            for w, val in zip((self.full, self.code, self.far), tpl["scales"]):
                w.setValue(int(val))
        for role, cb in self.role_cbs.items():
            cb.setCurrentIndex(max(0, cb.findData(ov[role])) if role in ov else 0)
        self._set_look(tpl)
        self._tpl_expr, self._tpl_notes = "", list(notes)
        if tpl.get("expr"):
            ex, missing = LT.map_expr(tpl["expr"], names)
            if ex is not None:
                self._tpl_expr = ex
            else:
                self._tpl_notes.append("biểu thức tự sửa dùng trường lớp này không có (" + ", ".join(missing[:4]) +
                                       ") → dùng mẫu dòng")
        self._build()
        if self._tpl_expr:
            self.expr.setPlainText(self._tpl_expr)
            self._preview(self._tpl_expr, LT.expr_fields(self._tpl_expr))
        self.msg.setStyleSheet("color:#555;")
        self.msg.setText(f"Đã nạp mẫu “{tpl['name']}” — bấm Áp dụng để gắn." +
                         (" Khớp trường: " + "; ".join(self._tpl_notes) + "." if self._tpl_notes else ""))
        return True

    def save_template(self, name: str | None = None) -> dict | None:
        """Lưu cách đang chọn (kể cả biểu thức đã sửa) thành mẫu; trùng tên thì thay mẫu cũ."""
        try:
            c = self.cfg()
        except ValueError as e:
            _td_QMessageBox.warning(self, TITLE, K.tip(e))
            return None
        txt = self.expr.toPlainText().strip()
        c["built_full"] = c["full"]
        if txt and txt != c["full"]:
            err = L.check_expression(self.layer, txt)
            if err:
                _td_QMessageBox.warning(self, TITLE, K.tip("Biểu thức lỗi: " + err))
                return None
            c["full"] = txt
        if name is None:

            cur = self.tpl_cb.currentText() if self.tpl_cb.currentData() else tpl_default_name(c)
            name, ok = _td_QInputDialog.getText(self, TITLE, "Tên mẫu nhãn (trùng tên thì thay mẫu cũ):", text=cur)
            if not ok or not str(name).strip():
                return None
        tpl = tpl_save_cfg(c, str(name))
        self._fill_tpl(tpl["id"])
        self.msg.setStyleSheet("color:#060;")
        self.msg.setText(f"Đã lưu mẫu “{tpl['name']}”. Lần sau: nút Nhãn ▸ Mẫu nhãn của bạn, hoặc chọn ở ô Mẫu của bạn.")
        return tpl

    def _manage(self):
        d = TemplateManager(self)
        d.exec()
        self._fill_tpl(self.tpl_cb.currentData() or "")

    def _build(self):
        self.msg.setStyleSheet("color:#a00;")
        self.msg.setText("")
        try:
            c = self.cfg()
        except ValueError as e:
            self.msg.setText(str(e))
            return
        auto = self.auto_cb.isChecked()
        for w in (self.full, self.code, self.far):
            w.setEnabled(not auto)
        if auto:
            for w, val in ((self.full, c["full_until"]), (self.code, c["code_until"]), (self.far, c["far_until"])):
                w.blockSignals(True)
                w.setValue(int(val))
                w.blockSignals(False)
        self.expr.setPlainText(c["full"])
        self._preview(c["full"], c.get("fields"))
        self.msg.setStyleSheet("color:#555;")
        self.msg.setText(L.describe(c, self.fill))

    def _preview(self, expr, fields=None):
        self.prev.clear()
        err = L.check_expression(self.layer, expr)
        if err:
            self.msg.setText("Biểu thức lỗi: " + err)
            return
        for s in L.preview(self.layer, expr, 5, fields):
            self.prev.addItem(s.replace("\n", "  ⏎  ") or "(trống)")

    def apply(self):
        try:
            c = self.cfg()
        except ValueError as e:
            _td_QMessageBox.warning(self, TITLE, K.tip(e))
            return False
        txt = self.expr.toPlainText().strip()
        c["built_full"] = c["full"]
        if txt and txt != c["full"]:
            err = L.check_expression(self.layer, txt)
            if err:
                _td_QMessageBox.warning(self, TITLE, K.tip("Biểu thức lỗi: " + err))
                return False
            c["full"] = txt
        if self.tpl_cb.currentData():
            c["tpl"] = self.tpl_cb.currentText()
        apply_cfg(self.layer, c)
        if self.remember.isChecked():
            _remember(self.prof, c)
        self.msg.setStyleSheet("color:#060;")
        self.msg.setText("Đã gắn nhãn. " + L.describe(c, self.fill))
        return True

    def _off(self):
        self.layer.setLabelsEnabled(False)
        self.layer.triggerRepaint()
        self.msg.setText("Đã tắt nhãn của lớp.")


# ---------------------------------------------------------------- thanh hỏi nhanh khi thêm lớp (làm lại 1.16.1)
PROMPT_SECONDS = 60      # thanh hỏi gắn nhãn: đủ thời gian đọc
DONE_SECONDS = 20        # thanh báo đã gắn (có Hoàn tác)
GATHER_MS = 400          # gộp các lớp thêm liền nhau (kéo thả nhiều tệp) vào một thanh
LOG_TAG = "Forest and Parcel Toolkit"
LABEL_PROP = "tindong/labels"
_KEEP: list = []         # giữ tham chiếu thanh khi người gọi không đưa danh sách riêng
# thanh đang hiện [(ô thông báo, QuickBar)] và các thanh thông báo QGIS đã nối widgetRemoved.  mỗi
# thanh nối một lambda vào tín hiệu destroyed của ô thông báo: vòng tham chiếu QuickBar → ô → lambda → QuickBar có thể
# bị bộ dọn rác Python thu hồi khi ô còn chờ xóa (deleteLater) → Qt gọi hàm đã giải phóng → QGIS văng (bắt được bằng
# gdb khi gỡ plugin lúc còn thanh đang hiện). Nay danh sách cấp mô-đun giữ tham chiếu, hàm cấp mô-đun nhận tín hiệu.
_ITEMS: list = []
_HOOKED: list = []
# dấu chỉ lớp DO PLUGIN TẠO (kết quả, ảnh, nền, tọa độ, ảnh thực địa…) — không đề nghị gắn nhãn. Dấu plugin ghi lên
# lớp CỦA ANH (tô viền tự động “autostyle”, nhãn, trường năm trồng, mã lô…) không tính: 1.16.0 tính mọi dấu
# “tindong/…” nên lớp vừa được tự tô viền bị bỏ qua, không hỏi gắn nhãn.
MADE_BY_PLUGIN = ("role", "gpkg", "imagery", "s2", "hires", "native_zmax", "basemap", "bm2", "osm_tai_ve", "ghi_cong",
                  "coord", "photos")


def made_by_plugin(layer) -> bool:
    keys = {str(k) for k in layer.customPropertyKeys()}
    return any(f"tindong/{k}" in keys for k in MADE_BY_PLUGIN)


def _level(name: str = "Info"):
    from qgis.core import Qgis

    ml = getattr(Qgis, "MessageLevel", None)
    v = getattr(ml, name, None) if ml is not None else None
    return v if v is not None else getattr(Qgis, name)


def _log(text: str, warn: bool = False) -> None:
    """Ghi vào Nhật ký thông báo (thẻ “Forest and Parcel Toolkit”) để tra khi thanh hỏi không làm như mong đợi."""
    try:
        from qgis.core import QgsMessageLog

        QgsMessageLog.logMessage(text, LOG_TAG, _level("Warning" if warn else "Info"))
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.labels_dialog:_log", _td_e)


def visible_until(cfg: dict, geom: str = "polygon") -> int:
    """Mẫu số tỷ lệ xa nhất còn thấy nhãn theo đúng các luật L.apply đặt (0 = mọi tỷ lệ)."""
    fu = int(cfg.get("full_until") or 0)
    if not fu:
        return 0
    cu, fa = int(cfg.get("code_until") or 0), int(cfg.get("far_until") or 0)
    if not (cu > fu and cfg.get("short")):
        return fu
    return fa if fa > cu and geom == "polygon" else cu


def zoom_to_labels(canvas, layer, scale: float) -> None:
    """Phóng tới tỷ lệ có nhãn, giữ tâm bản đồ; lớp nằm ngoài khung đang xem thì đưa tâm về lớp. Phóng gần hơn ngưỡng
    một phần triệu (ô tỷ lệ QGIS vẫn hiện số tròn) cho chắc nằm trong luật nhãn."""
    try:
        ext = canvas.mapSettings().layerExtentToOutputExtent(layer, layer.extent())
        if not ext.isEmpty() and not canvas.extent().intersects(ext):
            canvas.setCenter(ext.center())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.labels_dialog:zoom_to_labels", _td_e)
    canvas.zoomScale(float(scale) * (1.0 - 1e-6))
    canvas.refresh()


def _short_name(name: str, n: int = 34) -> str:
    return name if len(name) <= n else name[: n // 2 - 1] + "…" + name[-(n - n // 2):]


def _lines_text(cfg: dict) -> str:
    return " / ".join(d for d, _f in (cfg.get("lines") or []) if d)


class _ElideLabel(_td_QLabel):
    """Chữ một dòng, thiếu chỗ thì rút gọn phần cuối (đầu câu là phần quan trọng: tên lớp, loại, tỷ lệ thấy nhãn); đủ
    nội dung ở chú thích. (Chữ trong thanh thông báo QGIS chỉ cao 1,75 dòng — câu dài bị cắt mất phần quan trọng.)"""

    def __init__(self, text: str, tip: str = ""):
        super().__init__()
        from qgis.PyQt.QtCore import Qt as _Qt
        from qgis.PyQt.QtWidgets import QSizePolicy

        self._full = text
        self.setTextFormat(_Qt.TextFormat.PlainText)
        self.setToolTip(K.tip(tip or text))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def full_text(self) -> str:
        return self._full

    def resizeEvent(self, e):  # noqa: N802
        from qgis.PyQt.QtCore import Qt as _Qt

        super().resizeEvent(e)
        t = self.fontMetrics().elidedText(self._full, _Qt.TextElideMode.ElideRight, max(40, self.width()))
        if t != self.text():
            self.setText(t)

    def minimumSizeHint(self):  # noqa: N802
        sh = super().minimumSizeHint()
        sh.setWidth(120)
        return sh


class QuickBar(QObject):
    """Một thanh hỏi nhanh trong thanh thông báo QGIS: tên plugin + chữ một dòng + nút (nút có thể kèm menu xổ).
    Bấm: gỡ đúng thanh của mình, chạy việc ở vòng sự kiện sau (không chạy khi Qt đang xóa nút); lỗi → ghi Nhật ký và
    báo rõ trên thanh thông báo, không im lặng. buttons = [(chữ, hàm, [(chữ menu, hàm)] | None, chú thích)]."""

    def __init__(self, iface, owner, text: str, tip: str, buttons: list, seconds: int = PROMPT_SECONDS,
                 level: str = "Info"):
        super().__init__()
        from qgis.PyQt.QtWidgets import QMenu, QSizePolicy, QToolButton, QWidget

        self.iface = iface
        self.owner = _KEEP if owner is None else owner
        self.item = None
        self.done = False
        self.ran = None          # hàm đã chạy (để kiểm thử)
        self.seconds = int(seconds)
        self.level = level
        self.widget = QWidget()
        self.widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        lay = QHBoxLayout(self.widget)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(_td_QLabel("<b>Forest and Parcel Toolkit:</b>"))
        self.label = _ElideLabel(text, tip)
        lay.addWidget(self.label, 1)
        self.buttons = []
        for spec in buttons:
            label, fn = spec[0], spec[1]
            menu = spec[2] if len(spec) > 2 else None
            tip_b = spec[3] if len(spec) > 3 else ""
            if menu:
                b = _td_QToolButton()
                b.setText(label)
                # không có việc chính → bấm là mở menu; menu có sẵn (QMenu) gắn thẳng (vd danh sách nền)
                b.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup if fn is not None
                               else QToolButton.ToolButtonPopupMode.InstantPopup)
                if isinstance(menu, QMenu):
                    m = menu
                    m.triggered.connect(lambda _a: self.close())
                else:
                    m = _td_QMenu(b)
                    m.setToolTipsVisible(True)
                    for entry in menu:
                        if entry[0] == "-":
                            m.addSeparator()
                            continue
                        act = m.addAction(entry[0])
                        if len(entry) > 2 and entry[2]:
                            act.setToolTip(entry[2])
                        act.triggered.connect(lambda _c=False, f=entry[1]: self.fire(f))
                b.setMenu(m)
            else:
                b = _td_QPushButton(label)
            if tip_b:
                b.setToolTip(tip_b)
            if fn is not None:
                b.clicked.connect(lambda _c=False, f=fn: self.fire(f))
            lay.addWidget(b)
            self.buttons.append(b)

    def show(self):
        mb = _tdbar(self.iface.messageBar())
        self.item = mb.pushWidget(self.widget, _level(self.level), self.seconds)
        self.owner.append(self)
        try:
            _track(mb, self.item, self)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.labels_dialog:QuickBar.show", _td_e)
        return self

    def _forget(self):
        try:
            self.owner.remove(self)
        except ValueError:
            pass

    def close(self):
        """Gỡ thanh (không chạy gì)."""
        self.done = True
        try:
            if self.item is not None:
                _tdbar(self.iface.messageBar()).popWidget(self.item)
        except (RuntimeError, TypeError):
            pass
        self._forget()

    def fire(self, fn):
        if self.done:
            return
        self.close()
        self.ran = fn
        QTimer.singleShot(0, lambda: run_safely(self.iface, fn))


def _deleted(obj) -> bool:
    try:
        from qgis.PyQt import sip

        return obj is None or sip.isdeleted(obj)
    except Exception:  # noqa: BLE001 — im lặng có chủ ý: không có sip (môi trường thử thuần Python) → coi như còn
        return False


def _track(mb, item, bar) -> None:
    """Ghi thanh đang hiện; nối widgetRemoved của thanh thông báo một lần (hàm cấp mô-đun, không phải lambda)."""
    _ITEMS[:] = [(it, qb) for it, qb in _ITEMS if not _deleted(it)]  # ô đã bị xóa mà không báo (thanh bị hủy)
    _HOOKED[:] = [x for x in _HOOKED if not _deleted(x)]
    if not any(x is mb for x in _HOOKED):
        mb.widgetRemoved.connect(_on_item_removed)
        _HOOKED.append(mb)
    _ITEMS.append((item, bar))


def _on_item_removed(item) -> None:
    """QgsMessageBar.widgetRemoved (bấm ×, hết giờ, popWidget, clearWidgets): ô còn sống, chỉ so trùng rồi bỏ khỏi
    danh sách thanh của người gọi."""
    for k, (it, qb) in enumerate(_ITEMS):
        if it is item:
            del _ITEMS[k]
            qb._forget()
            return


def unhook() -> None:
    """Gỡ plugin: ngắt tín hiệu đã nối vào thanh thông báo QGIS, bỏ tham chiếu các thanh còn lại."""
    for mb in _HOOKED:
        try:
            if not _deleted(mb):
                mb.widgetRemoved.disconnect(_on_item_removed)
        except (RuntimeError, TypeError):  # im lặng có chủ ý: chưa nối / thanh đã bị hủy
            pass
    _HOOKED.clear()
    _ITEMS.clear()


def run_safely(iface, fn, what: str = "Gắn nhãn"):
    """Chạy một việc của thanh hỏi nhanh; lỗi → Nhật ký (đủ vết lỗi) + báo trên thanh thông báo."""
    import traceback

    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        _log(f"{what} lỗi: {e}\n{traceback.format_exc()}", warn=True)
        try:
            _tdbar(iface.messageBar()).pushWarning(
                "Forest and Parcel Toolkit",
                f"{what} chưa làm được: {K.esc(e)} — chi tiết ở Nhật ký ▸ Forest and Parcel Toolkit.")
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.labels_dialog:run_safely", _td_e)
        return None


def snapshot_labels(layer) -> dict:
    """Trạng thái nhãn của lớp + mẫu nhãn đã nhớ cho cấu trúc lớp (để Hoàn tác trả đúng như cũ)."""
    lab = layer.labeling()
    fp = ""
    try:
        fp = FP.fingerprint(layer.fields().names())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.labels_dialog:snapshot_labels", _td_e)
    return {"on": bool(layer.labelsEnabled()), "lab": lab.clone() if lab is not None else None,
            "prop": layer.customProperty(LABEL_PROP), "fp": fp, "mem": S.recall(MEM, fp) if fp else None}


def restore_labels(layer, snap: dict) -> None:
    lab = snap.get("lab")
    layer.setLabeling(lab.clone() if lab is not None else None)
    layer.setLabelsEnabled(bool(snap.get("on")))
    if snap.get("prop") is None:
        layer.removeCustomProperty(LABEL_PROP)
    else:
        layer.setCustomProperty(LABEL_PROP, snap["prop"])
    fp = snap.get("fp")
    if fp:
        if snap.get("mem") is None:
            S.forget(MEM, fp)
        elif S.recall(MEM, fp) != snap["mem"]:
            S.remember(MEM, fp, snap["mem"], limit=200)
    layer.triggerRepaint()


def feedback(iface, keep, items: list, open_cb=None, auto_off=None):
    """Báo sau khi gắn nhãn (một thanh cho mọi lớp vừa gắn): các dòng nhãn; ở tỷ lệ đang xem chưa thấy nhãn thì nói rõ
    phải phóng tới đâu + nút phóng tới; Hoàn tác (trả nhãn và mẫu đã nhớ như cũ; kèm “thôi tự gắn” nếu đang tự gắn);
    Tùy chỉnh…. items = [(lớp, cấu hình, câu tả đầy đủ, ảnh chụp trạng thái cũ)]."""
    if not items:
        return None
    canvas = iface.mapCanvas()
    try:
        scale = float(canvas.scale())
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.labels_dialog:feedback", _td_e)
        scale = 0.0
    hidden = []
    for lyr, cfg, msg, _s in items:
        _log(f"Đã gắn nhãn “{lyr.name()}”: {msg}")
        try:
            geom = FP.layer_geom_kind(lyr)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.labels_dialog:feedback", _td_e)
            geom = "polygon"
        vu = visible_until(cfg, geom)
        if vu and scale > vu * (1.0 + 1e-6):  # cùng độ nới của luật nhãn
            hidden.append((vu, lyr))
    verb = "Tự gắn nhãn" if auto_off is not None else "Đã gắn nhãn"
    if len(items) == 1:
        lyr, cfg, msg, _s = items[0]
        who = f"“{_short_name(lyr.name())}”"
        tail = f"{who}: {_lines_text(cfg) or msg}."
        lead = verb
        tip = f"{verb} “{lyr.name()}”: {msg}"
    else:
        tail = ", ".join(f"“{_short_name(lyr.name(), 22)}”" for lyr, *_r in items) + "."
        lead = f"{verb} {len(items)} lớp"
        tip = "\n".join(f"“{lyr.name()}”: {m}" for lyr, _c, m, _s in items)
    text = f"{lead} {tail}" if len(items) == 1 else f"{lead}: {tail}"
    btns = []
    if hidden:
        target, tl = min(hidden, key=lambda x: x[0])
        # đầu câu là điều bạn cần biết ngay (chữ dài bị rút gọn ở cuối)
        text = f"{lead} — hiện khi phóng tới {L.fmt_scale(target)} (đang xem {L.fmt_scale(int(round(scale)))}). {tail}"
        btns.append((f"Phóng tới {L.fmt_scale(target)}", lambda t=target, ly=tl: zoom_to_labels(canvas, ly, t), None,
                     "Phóng tới tỷ lệ có nhãn (giữ tâm bản đồ; lớp ngoài khung thì đưa tâm về lớp)"))

    def undo():
        for lyr, _c, _m, snap in items:
            try:
                restore_labels(lyr, snap)
            except RuntimeError:  # lớp đã bị gỡ
                pass

    if auto_off is not None:
        def undo_off():
            undo()
            auto_off()

        btns.append(("Hoàn tác", undo, [("Hoàn tác", undo), ("Hoàn tác và thôi tự gắn", undo_off)],
                     "Trả nhãn về như trước khi gắn. Mũi tên: hoàn tác và tắt tự gắn"))
    else:
        btns.append(("Hoàn tác", undo, None, "Trả nhãn về như trước khi gắn"))
    if open_cb is not None:
        menu = None
        if len(items) > 1:
            menu = [(f"“{_short_name(lyr.name(), 40)}”", lambda ly=lyr: open_cb(ly)) for lyr, *_r in items]
        btns.append(("Tùy chỉnh…", lambda: open_cb(items[0][0]), menu,
                     "Mở hộp Nhãn thông minh: chọn mẫu, trường, cỡ chữ, tỷ lệ"))
    return QuickBar(iface, keep, text, tip, btns, seconds=DONE_SECONDS, level="Success").show()


class LabelAsk(QObject):
    """Khi THÊM lớp (không phải lúc mở project):
    - lớp cùng cấu trúc đã gắn nhãn → hỏi áp lại (hoặc tự áp nếu bạn đã chọn “Luôn tự áp”);
    - lớp lô rừng / thửa / ranh hành chính / OTC chưa có nhãn → một thanh: Gắn nhãn · Luôn tự gắn · Tùy chỉnh… ·
      Không hỏi lại ▾. Làm lại 1.16.1: chữ gọn một dòng, nói trước nhãn sẽ ghi gì; bấm là gắn ngay bằng gợi ý
      đã tính sẵn; nhiều lớp thêm cùng lúc gộp một thanh; sau khi gắn báo tỷ lệ thấy nhãn + nút phóng tới, Hoàn tác;
      lỗi ghi Nhật ký ▸ Forest and Parcel Toolkit và báo rõ (trước đây im lặng)."""

    def __init__(self, iface, project=None):
        super().__init__()
        self.iface = iface
        self.project = project or QgsProject.instance()
        self._loading = False
        self.asked: list = []
        self.applied: list = []
        self.offered: list = []
        self.bars: list = []     # thanh đang hiện (giữ tham chiếu)
        self.open_cb = None      # hàm mở hộp Nhãn thông minh cho một lớp (hub đặt)
        self._pending: list = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(GATHER_MS)
        self._timer.timeout.connect(self._flush)

    def start(self):
        p = self.project
        p.layersAdded.connect(self._added)
        p.loadingLayer.connect(self._on)
        p.readProject.connect(self._off)
        p.cleared.connect(self._off)

    def stop(self):
        p = self.project
        for sig, slot in ((p.layersAdded, self._added), (p.loadingLayer, self._on), (p.readProject, self._off),
                          (p.cleared, self._off)):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._timer.stop()
        self._pending = []
        for b in list(self.bars):
            b.close()
        self.bars = []

    def _on(self, *_a):
        self._loading = True

    def _off(self, *_a):
        self._loading = False

    def _added(self, layers):
        if self._loading or not (S.opt("lbl_ask") or S.opt("lbl_offer") or S.opt("lbl_offer_auto")):
            return
        for lyr in layers:
            if isinstance(lyr, QgsVectorLayer) and lyr.isSpatial() and lyr.id() not in self._pending:
                self._pending.append(lyr.id())
        if self._pending:
            self._timer.start()

    def _flush(self):
        ids, self._pending = self._pending, []
        if ids:
            run_safely(self.iface, lambda: self.check(ids), "Hỏi gắn nhãn")

    # ------------------------------------------------------------------ phân loại lớp vừa thêm
    def check(self, ids):
        self.present(self.classify(ids))

    def classify(self, ids) -> dict:
        """Xếp lớp vừa thêm: tự áp / tự gắn ngay (theo Cài đặt), lớp cần hỏi áp lại, lớp nên đề nghị gắn nhãn.
        Trả {'auto_new', 'auto_mem', 'remembered', 'offers'} — present() hoặc thanh gợi ý 1.17 hiện ra."""
        auto = set(S.json_get(AUTO, []))
        never = set(S.json_get(NEVER, []))
        remembered, offers, auto_mem, auto_new = [], [], [], []
        for lid in ids:
            lyr = self.project.mapLayer(lid)
            if not isinstance(lyr, QgsVectorLayer) or lyr.labelsEnabled():
                continue
            fp = FP.fingerprint(lyr.fields().names())
            if fp in never and fp not in auto:
                continue
            cfg = S.recall(MEM, fp)
            if isinstance(cfg, dict):
                if fp in auto or S.opt("lbl_offer_auto"):  # “Luôn tự áp” cấu trúc này / “Luôn tự gắn” mọi lớp
                    snap = snapshot_labels(lyr)
                    try:
                        c = apply_remembered(lyr, cfg)
                    except Exception as e:  # noqa: BLE001
                        restore_labels(lyr, snap)
                        self._failed(lyr, e)
                        continue
                    self.applied.append(lid)
                    if fp in auto:
                        auto_mem.append(((lyr, c, L.describe(c), snap), fp))
                    else:
                        auto_new.append((lyr, c, L.describe(c), snap))
                elif S.opt("lbl_ask"):
                    self.asked.append(lid)
                    remembered.append((lyr, fp, cfg))
                continue
            if lyr.providerType() == "memory":
                continue
            if made_by_plugin(lyr):
                continue  # lớp do plugin tạo (kết quả, ảnh, nền tải về…)
            idn = _identity(lyr)
            if idn is not None:  # nhận cả theo giá trị (tên trường lạ vẫn nhận ra lô)
                t, conf = idn.type, idn.confidence
            else:
                try:
                    t, conf, _r, _w = FP.detect_type(lyr.fields().names(), FP.layer_geom_kind(lyr),
                                                     lyr.featureCount())
                except Exception as e:  # noqa: BLE001
                    _log(f"Chưa nhận được loại lớp “{lyr.name()}”: {e}", warn=True)
                    continue
            if t not in OFFER_TYPES or conf < 0.6:
                continue
            if S.opt("lbl_offer_auto"):
                snap = snapshot_labels(lyr)
                try:
                    c, msg = quick(lyr)
                except Exception as e:  # noqa: BLE001
                    restore_labels(lyr, snap)
                    self._failed(lyr, e)
                    continue
                self.applied.append(lid)
                auto_new.append((lyr, c, msg, snap))
            elif S.opt("lbl_offer"):
                self.offered.append(lid)
                offers.append((lyr, fp, FP.TYPES.get(t, t), self._plan(lyr)))
        return {"auto_new": auto_new, "auto_mem": auto_mem, "remembered": remembered, "offers": offers}

    def present_auto(self, res: dict):
        """Thanh báo cho lớp vừa tự gắn / tự áp (có Hoàn tác, Phóng tới)."""
        if res["auto_new"]:
            feedback(self.iface, self.bars, res["auto_new"], self.open_cb,
                     auto_off=lambda: S.set_opt("lbl_offer_auto", False))
        if res["auto_mem"]:
            fps = [fp for _i, fp in res["auto_mem"]]

            def auto_mem_off():
                S.json_put(AUTO, [f for f in S.json_get(AUTO, []) if f not in fps])

            feedback(self.iface, self.bars, [i for i, _fp in res["auto_mem"]], self.open_cb, auto_off=auto_mem_off)

    def present(self, res: dict):
        self.present_auto(res)
        for lyr, fp, cfg in res["remembered"]:
            self._ask(lyr, fp, cfg)
        if res["offers"]:
            self._offer_many(res["offers"])

    @staticmethod
    def _plan(lyr):
        """(hồ sơ lớp, tỷ lệ có dữ liệu, cấu hình gợi ý) tính sẵn — nói trước nhãn sẽ ghi gì, bấm là gắn ngay."""
        try:
            prof = FP.layer_profile(lyr)
            fill = L.layer_fill(lyr, limit=1500)
            return prof, fill, suggest(lyr, prof, fill)
        except Exception as e:  # noqa: BLE001
            _log(f"Chưa tính trước được gợi ý nhãn cho “{lyr.name()}”: {e}", warn=True)
            return None

    def _custom(self, lid):
        lay = self.project.mapLayer(lid)
        if lay is not None and self.open_cb is not None:
            self.open_cb(lay)

    def _failed(self, lyr, e):
        _log(f"Gắn nhãn “{lyr.name()}” lỗi: {e}", warn=True)
        lid = lyr.id()
        btns = [("Tùy chỉnh…", lambda: self._custom(lid), None, "Mở hộp Nhãn thông minh để chọn trường")]
        QuickBar(self.iface, self.bars, f"Chưa gắn được nhãn “{_short_name(lyr.name())}”: {e}",
                 f"Chưa gắn được nhãn “{lyr.name()}”: {e}", btns if self.open_cb else [], seconds=30,
                 level="Warning").show()

    # ------------------------------------------------------------------ hỏi áp lại mẫu đã nhớ
    def ask_actions(self, lyr, fp, cfg) -> dict:
        """Các việc của câu hỏi “áp lại mẫu nhãn đã nhớ” cho một lớp: apply, always, custom, never."""
        lid = lyr.id()

        def do(always=False):
            lay = self.project.mapLayer(lid)
            if lay is None:
                return
            snap = snapshot_labels(lay)
            try:
                c = apply_remembered(lay, cfg)
            except Exception as e:  # noqa: BLE001
                restore_labels(lay, snap)
                self._failed(lay, e)
                return
            off = None
            if always:
                S.json_put(AUTO, ([f for f in S.json_get(AUTO, []) if f != fp] + [fp])[-200:])
                S.json_put(NEVER, [f for f in S.json_get(NEVER, []) if f != fp])

                def _turn_off():
                    S.json_put(AUTO, [f for f in S.json_get(AUTO, []) if f != fp])
                off = _turn_off
            feedback(self.iface, self.bars, [(lay, c, L.describe(c), snap)], self.open_cb, auto_off=off)

        def never():
            S.json_put(NEVER, ([f for f in S.json_get(NEVER, []) if f != fp] + [fp])[-500:])
            S.json_put(AUTO, [f for f in S.json_get(AUTO, []) if f != fp])

        return {"apply": lambda: do(False), "always": lambda: do(True), "custom": lambda: self._custom(lid),
                "never": never}

    def _ask(self, lyr, fp, cfg):
        a = self.ask_actions(lyr, fp, cfg)
        QuickBar(self.iface, self.bars,
                 f"“{_short_name(lyr.name())}” cùng cấu trúc lớp bạn đã gắn nhãn — áp lại mẫu nhãn đó?",
                 f"Lớp “{lyr.name()}” có cùng các trường với lớp bạn đã gắn nhãn trước đây. Áp lại mẫu nhãn đó "
                 "(trường và tỷ lệ tính lại theo dữ liệu lớp này)?",
                 [("Áp lại", a["apply"], None, "Áp mẫu nhãn đã nhớ cho lớp này (có Hoàn tác)"),
                  ("Luôn tự áp", a["always"], None, "Áp ngay; từ nay lớp cùng cấu trúc tự áp, không hỏi"),
                  ("Tùy chỉnh…", a["custom"], None, "Mở hộp Nhãn thông minh"),
                  ("Không hỏi lại", a["never"], None,
                   "Không hỏi lại với lớp cùng cấu trúc (hỏi lại: Cài đặt ▸ Tọa độ · Ảnh thực địa · Bắt điểm · "
                   "Đối tượng đang chọn)")]
                 ).show()

    # ------------------------------------------------------------------ đề nghị gắn nhãn (một thanh cho mọi lớp)
    def offer_actions(self, offers: list) -> dict:
        """Chữ và các việc của đề nghị gắn nhãn cho một / nhiều lớp: text, tip, go, label, always, custom(lid),
        never_struct, never_all, ids."""
        ids = [lyr.id() for lyr, _fp, _t, _p in offers]
        fps = [fp for _l, fp, _t, _p in offers]
        plans = {lyr.id(): plan for lyr, _fp, _t, plan in offers}
        if len(offers) == 1:
            lyr, _fp, tname, plan = offers[0]
            n = lyr.featureCount()
            cnt = f" {n:,} đối tượng".replace(",", ".") if n and n > 0 else ""
            what = _lines_text(plan[2]) if plan else ""
            text = (f"“{_short_name(lyr.name())}” — {tname.lower()}{',' + cnt if cnt else ''}, chưa có nhãn"
                    + (f". Gắn: {what}" if what else "") + ".")
            tip = (f"Lớp “{lyr.name()}” nhận là {tname.lower()}{',' + cnt if cnt else ''}, chưa có nhãn."
                   + (f"\nBấm Gắn nhãn sẽ ghi — {L.describe(plan[2], plan[1])}" if plan else ""))
            go = "Gắn nhãn"
        else:
            text = f"{len(offers)} lớp chưa có nhãn: " + ", ".join(
                f"“{_short_name(lyr.name(), 22)}” ({t.lower()})" for lyr, _f, t, _p in offers) + "."
            tip = "\n".join(f"“{lyr.name()}”: {t.lower()}" + (f" — gắn: {_lines_text(p[2])}" if p else "")
                            for lyr, _f, t, p in offers)
            go = f"Gắn nhãn cả {len(offers)}"

        def label_now(auto=False):
            done = []
            for lid in ids:
                lay = self.project.mapLayer(lid)
                if lay is None:
                    continue
                snap = snapshot_labels(lay)
                plan = plans.get(lid)
                try:
                    if plan is not None:
                        prof, fill, cfg = plan
                        apply_cfg(lay, cfg)
                        _remember(prof, cfg)
                        msg = L.describe(cfg, fill)
                    else:
                        cfg, msg = quick(lay)
                except Exception as e:  # noqa: BLE001
                    restore_labels(lay, snap)
                    self._failed(lay, e)
                    continue
                done.append((lay, cfg, msg, snap))
            feedback(self.iface, self.bars, done, self.open_cb,
                     auto_off=(lambda: S.set_opt("lbl_offer_auto", False)) if auto else None)

        def always():
            S.set_opt("lbl_offer_auto", True)
            label_now(auto=True)

        def never_struct():
            S.json_put(NEVER, ([f for f in S.json_get(NEVER, []) if f not in fps] + fps)[-500:])

        def never_all():
            S.set_opt("lbl_offer", False)
            S.set_opt("lbl_offer_auto", False)
            _tdbar(self.iface.messageBar()).pushInfo(
                "Forest and Parcel Toolkit", "Đã tắt đề nghị gắn nhãn khi thêm lớp. Bật lại: Cài đặt ▸ Tọa độ · "
                "Ảnh thực địa · Bắt điểm · Đối tượng đang chọn.")

        return {"ids": ids, "text": text, "tip": tip, "go": go, "label": label_now, "always": always,
                "custom": lambda lid=None: self._custom(lid or ids[0]), "never_struct": never_struct,
                "never_all": never_all}

    def _offer_many(self, offers: list):
        a = self.offer_actions(offers)
        custom_menu = None
        if len(offers) > 1:
            custom_menu = [(f"“{_short_name(lyr.name(), 40)}”", lambda lid=lyr.id(): self._custom(lid))
                           for lyr, _f, _t, _p in offers]
        QuickBar(self.iface, self.bars, a["text"], a["tip"], [
            (a["go"], a["label"], None, "Gắn nhãn theo gợi ý (trường có dữ liệu, tỷ lệ theo cỡ lô); có Hoàn tác"),
            ("Luôn tự gắn", a["always"], None, "Gắn ngay; từ nay lớp lô / thửa / ranh / OTC mới thêm tự gắn nhãn, "
                                               "không hỏi (tắt ở Cài đặt ▸ Tọa độ · Ảnh thực địa · Bắt điểm · "
                                               "Đối tượng đang chọn)"),
            ("Tùy chỉnh…", lambda: a["custom"](), custom_menu,
             "Mở hộp Nhãn thông minh: chọn mẫu, trường, cỡ chữ, tỷ lệ"),
            ("Không hỏi lại", a["never_struct"], [("Không hỏi lại lớp cùng cấu trúc này", a["never_struct"]),
                                                  ("Tắt hẳn đề nghị gắn nhãn", a["never_all"])],
             "Bấm: không hỏi lại lớp cùng cấu trúc. Mũi tên: tắt hẳn đề nghị"),
        ]).show()


def open_dialog(iface, layer, keep: list):
    d = LabelsDialog(iface, layer)
    keep.append(d)
    fit.show(d)
    return d
