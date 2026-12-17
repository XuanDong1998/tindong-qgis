"""Lớp tương thích Qt5 / Qt6 và QGIS 3 / QGIS 4.

Mục tiêu: một bộ mã chạy trên QGIS 3.34 – 3.44 (Qt5) và QGIS 4.x (Qt6).  toàn bộ bộ kiểm thử hồi quy chạy
trên cả QGIS 3.34 / Qt 5.15 và QGIS 4.4 / Qt 6.11 (môi trường conda-forge, cong_cu/run_all_q4.sh) → metadata.txt khai
qgisMaximumVersion=4.99 (bỏ cờ supportsQt6 — QGIS 4 không còn đọc cờ này).

Các khác biệt được gom về đây:
- enum: PyQt5 cho int(enum); PyQt6 dùng enum.Enum / enum.Flag của Python, phải lấy .value → ival().
- QFontDatabase: Qt6 chỉ còn hàm tĩnh, không tạo đối tượng được → font_families().
- QMouseEvent.globalPos(): Qt6 đổi thành globalPosition() → global_pos().
- Ký tự điều khiển (mã < 32, vd ký hiệu phông) trong tệp kiểu / thư viện ký hiệu: trình đọc XML của Qt6 từ chối
  cả tệp (kể cả viết dạng &#5;) → xml_ctrl() đổi sang vùng riêng U+F000 + mã (phông ký hiệu trên Windows vẫn vẽ đúng
  nét ở mã đó); Qt5 giữ nguyên ký tự như trước.
- Kiểu trường: QGIS ≥ 3.38 dùng QMetaType.Type, QGIS cũ dùng QVariant.Type → T_STR, T_INT… (xem dưới).
"""
from __future__ import annotations

import contextlib


def ival(x) -> int:
    """Giá trị số nguyên của một enum / tổ hợp cờ Qt hay QGIS. Số nguyên thường trả lại nguyên vẹn."""
    if isinstance(x, bool):
        return int(x)
    if isinstance(x, int):
        return int(x)
    v = getattr(x, "value", None)
    if isinstance(v, int):
        return v
    return int(x)


def font_families() -> list:
    """Tên các họ phông chữ máy đang có."""
    from qgis.PyQt.QtGui import QFontDatabase

    try:
        return [str(f) for f in QFontDatabase.families()]       # Qt6: hàm tĩnh
    except TypeError:
        return [str(f) for f in QFontDatabase().families()]     # Qt5: hàm của đối tượng


def global_pos(event):
    """Vị trí con trỏ trên màn hình (QPoint) của một sự kiện chuột / gợi ý."""
    gp = getattr(event, "globalPosition", None)
    if gp is not None:
        return gp().toPoint()
    return event.globalPos()


def is_qt6() -> bool:
    try:
        from qgis.PyQt.QtCore import QT_VERSION_STR

        return int(str(QT_VERSION_STR).split(".")[0]) >= 6
    except Exception:  # im lặng có chủ ý: không đọc được phiên bản Qt thì coi là Qt5 (môi trường đang hỗ trợ)
        return False


CTRL_PUA = 0xF000


def xml_ctrl(ch: str) -> str:
    """Ký tự điều khiển trong tệp XML của QGIS (vd ký tự của ký hiệu phông): Qt6 không đọc được → U+F000 + mã."""
    if ch and ord(ch[0]) < 32 and is_qt6():
        return chr(CTRL_PUA + ord(ch[0]))
    return ch


def _field_types():
    """Hằng kiểu trường hợp với QgsField của phiên bản QGIS đang chạy."""
    from qgis.PyQt.QtCore import QVariant

    with contextlib.suppress(Exception):  # im lặng có chủ ý: QGIS cũ / thiếu QMetaType → dùng QVariant như trước
        from qgis.core import Qgis
        from qgis.PyQt.QtCore import QMetaType

        if Qgis.QGIS_VERSION_INT >= 33800:
            T = QMetaType.Type
            return (T.QString, T.Int, T.Double, T.LongLong, T.Bool, T.QDate, T.QDateTime, T.UInt, T.ULongLong,
                    T.QVariantMap, T.QStringList, T.QTime, T.QByteArray)
    return (QVariant.String, QVariant.Int, QVariant.Double, QVariant.LongLong, QVariant.Bool, QVariant.Date,
            QVariant.DateTime, QVariant.UInt, QVariant.ULongLong, QVariant.Map, QVariant.StringList, QVariant.Time,
            QVariant.ByteArray)


(T_STR, T_INT, T_DBL, T_LL, T_BOOL, T_DATE, T_DT, T_UINT, T_ULL, T_MAP, T_STRLIST, T_TIME,
 T_BYTES) = _field_types()


# phiên bản QGIS tối thiểu (khớp metadata.txt). Dưới mức này plugin vẫn nạp nhưng báo rõ một lần: thư viện đi kèm
# (pypdf…) cần Python ≥ 3.10 và nhiều API QGIS (Qgis.GeometryType, Qgis.RenderUnit…) chưa có trên QGIS 3.22.
MIN_QGIS_INT = 33400
MIN_QGIS_TEXT = "3.34"


def old_qgis_text(version_int: int | None = None, version_text: str | None = None, py: str | None = None) -> str:
    """Chuỗi cảnh báo khi QGIS cũ hơn mức tối thiểu; rỗng nếu đủ mới (tham số chỉ để kiểm thử)."""
    import sys

    from qgis.core import Qgis

    vi = Qgis.QGIS_VERSION_INT if version_int is None else int(version_int)
    if vi >= MIN_QGIS_INT:
        return ""
    vt = (Qgis.QGIS_VERSION if version_text is None else version_text).split("-")[0]
    py = py or ".".join(str(x) for x in sys.version_info[:2])
    return (f"Forest and Parcel Toolkit cần QGIS {MIN_QGIS_TEXT} trở lên; máy này đang chạy QGIS {vt} "
            f"(Python {py}). Một số chức năng và hộp thoại có thể lỗi. Nên cài QGIS bản LTR mới từ qgis.org rồi "
            "cài lại plugin.")
