"""Hộp “Trường hiện thêm khi chọn lô”.

Hộp liệt kê mọi trường của lớp (tên, bí danh, vai trò plugin nhận ra, % lô có dữ liệu, giá trị ví dụ); bạn đánh dấu,
xếp thứ tự; nút Gợi ý chọn sẵn trường nên xem (xã, thôn, 3 loại rừng, cấp tuổi, nguồn gốc, trữ lượng… và trường ít
giá trị có đủ dữ liệu), không chọn trường đã có sẵn trong ô thông tin, trường cá nhân, mã định danh, tọa độ. Lựa
chọn nhớ theo cấu trúc lớp (lớp khác cùng bộ trường dùng lại); tùy chọn “cả mọi lớp có trường cùng tên” ghi vào Cài
đặt.
"""
from __future__ import annotations

import html

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QAbstractItemView, QDialogButtonBox, QHBoxLayout, QHeaderView, QTreeWidget,
                                 QTreeWidgetItem, QVBoxLayout)

from .. import i18n as I18N
from .. import settings as S
from ..core.fingerprint import ROLE_NAMES, norm
from ..core.log import note as _log_note
from . import fit
from . import sel_info as SI
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QLabel as _td_QLabel, QPushButton as _td_QPushButton

# vai trò nên xem thêm khi chọn lô (ngoài phần ô thông tin đã có)
SUGGEST_ROLES = ("commune", "village", "purpose", "age_class", "origin", "plant_origin", "canopy", "volume",
                 "owner_type", "place", "contract", "tenure", "dispute", "status", "district", "fsc_year", "month")
SKIP_ROLES = {"x", "y", "lon", "lat", "idno", "birth", "seq", "old_lot", "member"}


def suggest(rows: list, shown: set, personal: set, limit: int = 6) -> list:
    """Tên trường gợi ý từ [(tên, vai trò, % có dữ liệu, số giá trị khác nhau, số lô mẫu)] — thuần, để kiểm thử."""
    out = []
    by_role = {r: n for n, r, _f, _d, _t in rows if r}
    for role in SUGGEST_ROLES:
        n = by_role.get(role)
        if n and n not in shown and n not in personal and n not in out:
            out.append(n)
    for n, r, fill, dist, tot in rows:
        if len(out) >= limit:
            break
        if n in out or n in shown or n in personal or r in SKIP_ROLES or r in SI.AUTO_ROLES or \
                norm(n) in ("fid", "id", "gid", "objectid", "ogcfid", "shapeleng", "shapearea", "shapelength"):
            continue
        if fill >= 50 and 2 <= dist <= 40 and dist < 0.9 * max(1, tot):
            out.append(n)
    return out[:limit]


class SelFieldsDialog(_td_QDialog):
    def __init__(self, iface, layer, parent=None, on_saved=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        from ..core import layer_ident as LI
        from . import thematic as TM

        self.setWindowTitle("Trường hiện thêm khi chọn lô — Forest and Parcel Toolkit")
        self.iface = iface
        self.layer = layer
        self.on_saved = on_saved
        self.idn = LI.identify(layer)
        self.fp = self.idn.fingerprint
        opts = {k: S.opt(k) for k in ("si_attrs", "si_area", "si_owner")}
        self.shown = SI.shown_fields(self.idn, opts)
        self.personal = set(self.idn.personal or {})
        role_of = {f: r for r, f in self.idn.roles.items()}
        stats = {st.field: st for st in TM.sample_stats(layer, self.idn, 1000)}
        cur = S.recall(SI.EXTRA_MEM, self.fp)
        cur = [n for n in cur if n in layer.fields().names()] if isinstance(cur, list) else []
        v = QVBoxLayout(self)
        head = _td_QLabel(f"<b>“{html.escape(layer.name())}”</b> — đánh dấu trường muốn thấy trong ô thông tin khi chọn lô "
                      f"(kéo chọn rồi Lên / Xuống để xếp thứ tự). Nhớ cho mọi lớp cùng cấu trúc trường.")
        head.setWordWrap(True)
        v.addWidget(head)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["Trường", "Bí danh", "Plugin nhận là", "Có dữ liệu", "Ví dụ"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.rows = []
        names = layer.fields().names()
        try:  # khóa đối tượng của tệp (fid của GeoPackage…): ghi rõ để khỏi tưởng là mã lô
            pk = {layer.fields().at(i).name() for i in layer.primaryKeyAttributes()}
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.sel_fields_dialog:SelFieldsDialog.pk", _td_e)
            pk = set()
        order = cur + [n for n in names if n not in cur]
        for n in order:
            st = stats.get(n)
            fill = round(100.0 * st.nonnull / st.n) if st is not None and st.n else 0
            dist = st.distinct if st is not None else 0
            ex = ", ".join(g.label for g in sorted(st.groups.values(), key=lambda g: -g.count)[:3]) if st else ""
            role = role_of.get(n, "")
            rname = ROLE_NAMES.get(role, "")
            if not rname and n in pk:
                rname = "khóa của tệp (không phải mã lô)"
            note = ""
            if n in self.personal:
                rname = (rname + " · " if rname else "") + "dữ liệu cá nhân"
                ex = "(ẩn)"
            if n in self.shown:
                note = "đã có trong ô thông tin"
            it = QTreeWidgetItem([n, SI.field_label(layer, n) if SI.field_label(layer, n) != n else "",
                                  rname + (f" — {note}" if note else ""), f"{fill} %", ex[:60]])
            # cột "Plugin nhận là" (và "(ẩn)" của trường cá nhân) là chữ của plugin: theo ngôn ngữ đang chọn
            I18N.uitem(it, cols=(2, 4) if n in self.personal else (2,))
            it.setData(0, Qt.ItemDataRole.UserRole, n)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(0, Qt.CheckState.Checked if n in cur else Qt.CheckState.Unchecked)
            if n in self.personal or n in self.shown:
                for c in range(5):
                    it.setForeground(c, QColor("#777777"))
            if n in self.personal:
                it.setToolTip(0, I18N.tr("Trường cá nhân: chỉ hiện khi bật “Chủ rừng, trường cá nhân” (Cài đặt hoặc "
                                         "nút Lô đang chọn ▾)."))
            self.tree.addTopLevelItem(it)
            self.rows.append((n, role, fill, dist, st.n if st is not None else 0))
        hh = self.tree.header()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setStretchLastSection(True)
        v.addWidget(self.tree, 1)
        r = QHBoxLayout()
        self.b_suggest = _td_QPushButton("Gợi ý")
        self.b_suggest.setToolTip("Chọn sẵn trường nên xem: xã, thôn, 3 loại rừng, cấp tuổi, nguồn gốc, trữ lượng… và "
                                  "trường ít giá trị có đủ dữ liệu (không chọn trường cá nhân, mã, tọa độ)")
        self.b_none = _td_QPushButton("Bỏ chọn hết")
        self.b_up = _td_QPushButton("Lên")
        self.b_down = _td_QPushButton("Xuống")
        for b in (self.b_suggest, self.b_none, self.b_up, self.b_down):
            r.addWidget(b)
        r.addStretch(1)
        v.addLayout(r)
        self.all_layers = _td_QCheckBox("Cũng hiện các trường cùng tên ở mọi lớp khác (Cài đặt ▸ Lô đang chọn · Bảng Lớp)")
        v.addWidget(self.all_layers)
        note = _td_QLabel("Ô thông tin đã có sẵn mã lô, loài, năm trồng, trạng thái, diện tích (theo Nhận diện lớp): không "
                      "cần chọn lại. Trường cá nhân chỉ hiện khi bật “Chủ rừng, trường cá nhân”.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#555;")
        v.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.b_suggest.clicked.connect(self.do_suggest)
        self.b_none.clicked.connect(lambda: self.set_checked([]))
        self.b_up.clicked.connect(lambda: self.move(-1))
        self.b_down.clicked.connect(lambda: self.move(1))
        self.resize(820, 520)

    # ---- thao tác
    def items(self) -> list:
        return [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]

    def chosen(self) -> list:
        return [it.data(0, Qt.ItemDataRole.UserRole) for it in self.items() if it.checkState(0) == Qt.CheckState.Checked]

    def set_checked(self, names: list):
        for it in self.items():
            n = it.data(0, Qt.ItemDataRole.UserRole)
            it.setCheckState(0, Qt.CheckState.Checked if n in names else Qt.CheckState.Unchecked)

    def do_suggest(self) -> list:
        names = suggest(self.rows, self.shown, self.personal)
        self.set_checked(names)
        # đưa trường gợi ý lên đầu theo thứ tự gợi ý
        for n in reversed(names):
            for i, it in enumerate(self.items()):
                if it.data(0, Qt.ItemDataRole.UserRole) == n:
                    self.tree.insertTopLevelItem(0, self.tree.takeTopLevelItem(i))
                    break
        return names

    def move(self, d: int):
        it = self.tree.currentItem()
        if it is None:
            return
        i = self.tree.indexOfTopLevelItem(it)
        j = max(0, min(self.tree.topLevelItemCount() - 1, i + d))
        if j == i:
            return
        self.tree.insertTopLevelItem(j, self.tree.takeTopLevelItem(i))
        self.tree.setCurrentItem(it)

    def save(self) -> list:
        names = self.chosen()
        S.remember(SI.EXTRA_MEM, self.fp, names, limit=300)
        if names:
            S.set_opt("si_extra", True)
        if self.all_layers.isChecked() and names:
            cur = [x.strip() for x in str(S.opt("si_extra_names") or "").split(",") if x.strip()]
            low = {x.lower() for x in cur}
            cur += [n for n in names if n.lower() not in low]
            S.set_opt("si_extra_names", ", ".join(cur))
        return names

    def accept(self):
        try:
            self.save()
            if self.on_saved is not None:
                self.on_saved(self.layer)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.sel_fields_dialog:SelFieldsDialog.accept", _td_e)
            raise
        super().accept()


def open_dialog(iface, layer, keep: list, on_saved=None):
    from qgis.core import QgsVectorLayer

    if not isinstance(layer, QgsVectorLayer) or not layer.isSpatial():
        from .layer_need import need  # (G5)

        need(iface, "lớp vector có hình", lambda lyr: open_dialog(iface, lyr, keep, on_saved))
        return None
    d = SelFieldsDialog(iface, layer, on_saved=on_saved)
    keep.append(d)
    d.finished.connect(lambda _r: keep.remove(d) if d in keep else None)
    fit.show(d)
    return d
