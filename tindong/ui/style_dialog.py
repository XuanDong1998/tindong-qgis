"""Hộp “Tùy chỉnh viền”: đổi màu, độ dày, kiểu nét, nét lót, tô nền của MỘT lớp — áp ngay khi đổi; Màu khác,
Kiểu gốc (trả ký hiệu trước khi tô); nhớ cho tệp để mở lại được đúng kiểu này."""
from __future__ import annotations

import html

from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QComboBox, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QSpinBox,
                                 QVBoxLayout)

from .. import settings as S
from . import autostyle as AS
from . import fit
from ..i18n.qtx import QCheckBox as _td_QCheckBox, QDialog as _td_QDialog, QLabel as _td_QLabel, QPushButton as _td_QPushButton

DASHES = (("solid", "Nét liền"), ("dash", "Nét gạch"), ("dot", "Nét chấm"))


class StyleDialog(_td_QDialog):
    def __init__(self, iface, layer, parent=None):
        super().__init__(parent or (iface.mainWindow() if iface is not None else None))
        self.setWindowTitle("Tùy chỉnh viền — Forest and Parcel Toolkit")
        self.iface = iface
        self.layer = layer
        self._busy = False
        if not AS.current_style(layer):
            AS.apply(layer)  # chưa tô thì tô trước (kiểu cũ vẫn cất để quay lại)
        st = AS.current_style(layer)
        v = QVBoxLayout(self)
        v.addWidget(_td_QLabel(f"<b>“{html.escape(layer.name())}”</b> — đổi gì áp ngay lên bản đồ"))
        f = QFormLayout()
        try:
            from qgis.gui import QgsColorButton

            self.color = QgsColorButton()
            self.color.setAllowOpacity(False)
            self.color.setColor(QColor(st.get("color", "#ffd60a")))
            self.color.colorChanged.connect(lambda _c: self._apply())
        except Exception:  # noqa: BLE001  — giao diện thử nghiệm không có QgsColorButton
            self.color = None
        self.width_sb = QDoubleSpinBox()
        self.width_sb.setToolTip("Độ dày viền.")
        self.width_sb.setRange(0.1, 5.0)
        self.width_sb.setSingleStep(0.1)
        self.width_sb.setDecimals(1)
        self.width_sb.setSuffix(" mm")
        self.width_sb.setValue(float(st.get("width", S.opt("as_width"))))
        self.dash = QComboBox()
        for k, t in DASHES:
            self.dash.addItem(t, k)
        self.dash.setCurrentIndex(max(0, self.dash.findData(st.get("dash", "solid"))))
        self.halo = _td_QCheckBox("Nét lót tương phản dưới viền (nổi trên mọi nền)")
        self.halo.setChecked(bool(st.get("halo", S.opt("as_halo"))))
        self.fill = QSpinBox()
        self.fill.setToolTip("Độ đậm phần tô nền (%); 0 = trong suốt.")
        self.fill.setRange(0, 60)
        self.fill.setSingleStep(5)
        self.fill.setSuffix(" % (0 = trong suốt)")
        self.fill.setValue(int(st.get("fill", S.opt("as_fill"))))
        if self.color is not None:
            f.addRow("Màu viền", self.color)
        f.addRow("Độ dày", self.width_sb)
        f.addRow("Kiểu nét", self.dash)
        f.addRow("", self.halo)
        f.addRow("Tô nền", self.fill)
        v.addLayout(f)
        self.remember = _td_QCheckBox("Nhớ cho tệp này (mở lại tệp được đúng kiểu này)")
        self.remember.setChecked(bool(S.opt("as_remember")))
        v.addWidget(self.remember)
        r = QHBoxLayout()
        self.b_other = _td_QPushButton("Màu khác")
        self.b_other.setToolTip("Màu khác hẳn màu đang có và màu các lớp đang hiện")
        self.b_prev = _td_QPushButton("Kiểu gốc")
        self.b_prev.setToolTip("Trả ký hiệu của lớp về như trước khi plugin tô (nhãn giữ nguyên)")
        self.b_prev.setEnabled(AS.layer_has_prev(layer))
        r.addWidget(self.b_other)
        r.addWidget(self.b_prev)
        r.addStretch(1)
        v.addLayout(r)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.b_other.clicked.connect(self.other)
        self.b_prev.clicked.connect(self.original)
        for w in (self.width_sb, self.fill):
            w.valueChanged.connect(lambda _v: self._apply())
        self.dash.currentIndexChanged.connect(lambda _i: self._apply())
        self.halo.toggled.connect(lambda _b: self._apply())
        self.finished.connect(lambda _r: self._save())

    def values(self) -> dict:
        col = self.color.color().name() if self.color is not None else AS.current_style(self.layer).get("color")
        return {"color": col, "dash": self.dash.currentData(), "width": float(self.width_sb.value()),
                "halo": self.halo.isChecked(), "fill": int(self.fill.value())}

    def _apply(self, remember: bool = False):
        if self._busy:
            return None
        v = self.values()
        cur = AS.current_style(self.layer)
        return AS.apply(self.layer, v["color"], v["dash"], cur.get("palette"), remember=remember, width=v["width"],
                        halo=v["halo"], fill_pct=v["fill"])

    def other(self):
        st = AS.recolor(self.layer)
        if st and self.color is not None:
            self._busy = True
            try:
                self.color.setColor(QColor(st["color"]))
                self.dash.setCurrentIndex(max(0, self.dash.findData(st.get("dash", "solid"))))
            finally:
                self._busy = False
            self._apply()

    def original(self):
        self._busy = True
        AS.restore(self.layer)
        self.done(2)

    def _save(self):
        if self.result() == 2:  # đã trả kiểu gốc
            return
        if self.remember.isChecked() and AS.current_style(self.layer):
            self._busy = False
            self._apply(remember=True)


def open_dialog(iface, layer, keep: list):
    from qgis.core import QgsVectorLayer

    if not isinstance(layer, QgsVectorLayer) or not layer.isSpatial():
        from .layer_need import need  # (G5)

        need(iface, "lớp vector có hình", lambda lyr: open_dialog(iface, lyr, keep))
        return None
    d = StyleDialog(iface, layer)
    keep.append(d)
    d.finished.connect(lambda _r: keep.remove(d) if d in keep else None)
    fit.show(d)
    return d
