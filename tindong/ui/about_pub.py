"""About Forest and Parcel Toolkit: version, what the plugin does, languages, contact, licence."""
from __future__ import annotations

import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QPixmap
from qgis.PyQt.QtWidgets import QDialogButtonBox, QHBoxLayout, QVBoxLayout

from .. import i18n as I18N
from ..i18n.qtx import QDialog
from ..i18n.qtx import QLabel as _td_QLabel

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PHONES = ("0911 590 969", "0328 874 774")


class AboutDialog(QDialog):
    def __init__(self, parent=None, version: str = ""):
        super().__init__(parent)
        self.setObjectName("tdpub_about")
        self.setWindowTitle("Giới thiệu Forest and Parcel Toolkit")
        v = QVBoxLayout(self)
        top = QHBoxLayout()
        logo = _td_QLabel()
        pm = QPixmap(os.path.join(HERE, "icon.png"))
        if not pm.isNull():
            logo.setPixmap(pm.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation))
        top.addWidget(logo)
        head = _td_QLabel(f"<b style='font-size:15pt'>Forest and Parcel Toolkit</b><br>{I18N.tr('Phiên bản')} {version}")
        I18N.keep(head)
        top.addWidget(head, 1)
        v.addLayout(top)
        body = _td_QLabel("Công cụ cho người làm bản đồ lâm nghiệp, đất đai trên QGIS: bảng thuộc tính (chữ TCVN3 → "
                      "Unicode, lọc kiểu Excel, tự zoom, tô lô lọc, xuất – nhập Excel, dọn lớp), tô màu và nhãn thông "
                      "minh, thông tin lô đang chọn, quản lý trường và đánh số lô, tọa độ VN-2000, ảnh thực địa, bắt "
                      "điểm, kiểm tra và thống kê lớp.")
        body.setWordWrap(True)
        v.addWidget(body)
        langs = _td_QLabel(I18N.tr("Ngôn ngữ: ") + ", ".join(n for _c, n in I18N.LANGS))
        I18N.keep(langs)
        langs.setWordWrap(True)
        v.addWidget(langs)
        contact = _td_QLabel(I18N.tr("Liên hệ") + f": Tín Đông — {PHONES[0]} · {PHONES[1]}")
        I18N.keep(contact)
        contact.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(contact)
        lic = _td_QLabel("Phần mềm tự do theo Giấy phép Công cộng GNU (GPL) phiên bản 2 trở lên. Plugin không tự gửi dữ liệu "
                     "của bạn đi đâu: mọi việc chạy trên máy này (nút mở Google Maps / Earth chỉ mở trình duyệt khi bạn "
                     "bấm).")
        lic.setWordWrap(True)
        lic.setStyleSheet("color:#555;")
        v.addWidget(lic)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.button(QDialogButtonBox.StandardButton.Close).setText("Đóng")
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        v.addWidget(bb)
        self.resize(520, 320)
