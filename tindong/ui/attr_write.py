"""Ghi thuộc tính hàng loạt an toàn — dùng chung cho "Điền xã / tỉnh 2025" và "Nhập ngược từ Excel".

- Ghi trong phiên sửa của QGIS, gói thành MỘT lệnh hoàn tác (Ctrl+Z bỏ cả đợt); không tự lưu trừ khi bạn chọn.
- Trường đang chứa chữ TCVN3 → chữ Unicode ghi vào được đổi sang TCVN3 (có đọc lại kiểm tra); ký tự không có trong
  bảng mã thì giữ Unicode và báo.
- Đổi kiểu theo trường: số kiểu Việt Nam (1.234,5), ngày dd/mm/yyyy, đúng/sai.
"""
from __future__ import annotations

import datetime as dt
import math

from qgis.core import QgsField
from qgis.PyQt.QtCore import QDate, QDateTime, QMetaType, QTime, QVariant

from ..core import num as NUM
from ..core import vnenc as V
from ..core.log import note as _log_note
from ..compat import T_BOOL, T_DATE, T_DBL, T_DT, T_INT, T_LL, T_UINT, T_ULL  # kiểu trường hợp QGIS 3 / 4

TEXT_TYPES = ("String",)


def _tname(field) -> str:
    try:
        return QMetaType.typeName(field.type()) or ""
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.attr_write:_tname", _td_e)
        return str(field.typeName())


def kind_of(field) -> str:
    """'int' | 'float' | 'date' | 'datetime' | 'bool' | 'text'."""
    t = field.type()
    if t in (T_INT, T_UINT, T_LL, T_ULL):
        return "int"
    if t == T_DBL:
        return "float"
    if t == T_DATE:
        return "date"
    if t == T_DT:
        return "datetime"
    if t == T_BOOL:
        return "bool"
    return "text"


def is_null(v) -> bool:
    if v is None:
        return True
    try:
        if isinstance(v, QVariant) and v.isNull():
            return True
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.attr_write:is_null", _td_e)
    return isinstance(v, float) and math.isnan(v)


def parse_number(v, style: str | None = None):
    """Số từ ô Excel / chữ → float; không đọc được → None. style = cách viết của cả cột ('comma' | 'dot') nếu biết.

    Dùng chung core/num.py: '1.234,5' · '1,234.5' · '12,5' · ' 3 '. Ô đúng/sai của Excel → 1.0 / 0.0."""
    if isinstance(v, bool):
        return float(v)
    if style and isinstance(v, str):
        n = NUM.parse_styled(v, style)
        if n is not None:
            return n
    return NUM.parse_vn(v)


def parse_date(v):
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if not isinstance(v, str):
        return None
    t = v.strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d.%m.%Y", "%d/%m/%y", "%Y/%m/%d"):
        try:
            return dt.datetime.strptime(t[:10] if fmt.startswith("%Y") else t, fmt).date()
        except ValueError:
            continue
    return None


def convert(value, field, style: str | None = None):
    """(được?, giá trị theo kiểu trường, lý do). Ô trống → (True, None, '')."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return True, None, ""
    k = kind_of(field)
    if k in ("int", "float"):
        n = parse_number(value, style)
        if n is None:
            return False, None, f"«{value}» không phải số"
        if k == "int":
            if abs(n - round(n)) > 1e-9:
                return False, None, f"«{value}» không phải số nguyên"
            return True, int(round(n)), ""
        return True, float(n), ""
    if k in ("date", "datetime"):
        d = parse_date(value)
        if d is None:
            return False, None, f"«{value}» không phải ngày"
        qd = QDate(d.year, d.month, d.day)
        if k == "date":
            return True, qd, ""
        t = value.time() if isinstance(value, dt.datetime) else dt.time(0, 0)
        return True, QDateTime(qd, QTime(t.hour, t.minute, t.second)), ""
    if k == "bool":
        if isinstance(value, bool):
            return True, value, ""
        s = str(value).strip().lower()
        if s in ("1", "true", "đúng", "dung", "có", "co", "x", "yes"):
            return True, True, ""
        if s in ("0", "false", "sai", "không", "khong", "no", ""):
            return True, False, ""
        return False, None, f"«{value}» không phải đúng/sai"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, (dt.date, dt.datetime)):
        value = value.strftime("%d/%m/%Y")
    s = str(value)
    if field.length() and field.length() > 0 and len(s) > field.length() and field.length() < 255:
        return False, None, f"dài {len(s)} ký tự, trường chỉ chứa {field.length()}"
    return True, s, ""


def same(old, new, field) -> bool:
    if is_null(old) and is_null(new):
        return True
    if is_null(old) or is_null(new):
        return False
    k = kind_of(field)
    try:
        if k == "float":
            return abs(float(old) - float(new)) <= 1e-9 * max(1.0, abs(float(old)))
        if k == "int":
            return int(old) == int(new)
        if k == "date":
            return (old.toPyDate() if hasattr(old, "toPyDate") else old) == \
                (new.toPyDate() if hasattr(new, "toPyDate") else new)
    except (TypeError, ValueError):
        return False
    return str(old) == str(new)


def tcvn_fields(layer) -> set:
    """Tên các trường chữ đang chứa TCVN3 (theo mẫu dữ liệu, không phụ thuộc ô tích của bảng)."""
    try:
        from .attr_unicode import sample_detection

        det = sample_detection(layer)
        return {n for n, d in det.items() if d is not None and getattr(d, "is_tcvn3", False)}
    except Exception as _td_e:  # noqa: BLE001
        _log_note("ui.attr_write:tcvn_fields", _td_e)
        return set()


def to_field_text(layer, name: str, text, tcvn: set):
    """Chữ Unicode → giá trị ghi vào trường (TCVN3 nếu trường đang dùng TCVN3). Trả (giá trị, ghi chú)."""
    if text is None or not isinstance(text, str) or name not in tcvn:
        return text, ""
    try:
        from ..core import tcvn_input as TI
        from .attr_unicode import codec_for

        raw, why = TI.encode_for_column(text, codec_for(layer), layer.id())  # ghi nhận — không đổi lần nữa
    except Exception as e:  # noqa: BLE001
        return text, f"không đổi sang TCVN3 được ({e})"
    if raw is None:
        return text, f"giữ Unicode: {why}"
    return raw, ""


def decode_text(v, name: str, tcvn: set):
    """Giá trị đọc từ trường TCVN3 → Unicode để so sánh / hiện."""
    if isinstance(v, str) and name in tcvn:
        try:
            return V.to_unicode(v)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("ui.attr_write:decode_text", _td_e)
            return v
    return v


def apply_changes(layer, changes: dict, new_fields: list, command: str, commit: bool = False) -> tuple[int, list]:
    """changes: {fid: {tên trường: giá trị}}; new_fields: [QgsField] thêm trước. Trả (số ô đã ghi, lỗi)."""
    errors = []
    started = False
    if not layer.isEditable():
        if not layer.startEditing():
            return 0, ["Lớp không cho sửa (chỉ đọc hoặc nguồn không hỗ trợ)."]
        started = True
    layer.beginEditCommand(command)
    n = 0
    try:
        for f in new_fields:
            if layer.fields().indexOf(f.name()) < 0 and not layer.addAttribute(QgsField(f)):
                errors.append(f"Không thêm được trường {f.name()}")
        fields = layer.fields()
        for fid, vals in changes.items():
            m = {}
            for name, v in vals.items():
                i = fields.indexOf(name)
                if i >= 0:
                    m[i] = v
            if m and layer.changeAttributeValues(fid, m):
                n += len(m)
        layer.endEditCommand()
    except Exception as e:  # noqa: BLE001
        layer.destroyEditCommand()
        errors.append(str(e))
        if started:
            layer.rollBack()
        return 0, errors
    if commit:
        if not layer.commitChanges():
            errors.extend(layer.commitErrors())
    return n, errors
