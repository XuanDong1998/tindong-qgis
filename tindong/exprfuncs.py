"""Hàm biểu thức của plugin (nhóm "Forest and Parcel Toolkit"): dùng khi lọc, sắp xếp, gắn nhãn, Field Calculator, layout in. Không sửa
dữ liệu.

- tcvn3_unicode / unicode_tcvn3: chữ TCVN3 ↔ Unicode (1.6).
- td_che_so / td_cccd: che bớt chữ số (số CCCD, số điện thoại) khi in bản chia sẻ.

Đăng ký khi plugin nạp (initGui) và trong tiến trình xuất atlas chạy nền; gỡ khi plugin tắt (unload).
Mỗi tên đăng ký riêng: tên nào đã có (plugin khác đăng ký) thì bỏ qua tên đó, không ghi đè, không gỡ hàm của họ.
Viết theo kiểu nhận danh sách tham số để chạy được cả QGIS 3.28 (bộ đăng ký cũ) lẫn 3.32+."""
from __future__ import annotations

from qgis.core import QgsExpression, QgsProject, qgsfunction

from .core import vnenc as V
from .core.log import note as _log_note

GROUP = "Forest and Parcel Toolkit"
NAMES = ("tcvn3_unicode", "unicode_tcvn3", "td_che_so", "td_cccd", "vn_doi_ma", "vn_khong_dau")
SHARE_VAR = "td_ban_chia_se"  # biến project: 1 = đang in bản chia sẻ (td_cccd che số)
FORCE_SHARE = False  # tiến trình xuất bản chia sẻ đặt True (chắc chắn che dù bản QGIS cũ không truyền ngữ cảnh)
# Giữ tham chiếu tới các hàm đã đăng ký: QGIS chỉ giữ con trỏ, nếu Python thu hồi đối tượng thì QGIS đổ vỡ.
_REGISTERED: list = []
_OWNED: list = []  # tên do plugin này đăng ký (chỉ gỡ những tên này)


def tcvn3_unicode_impl(value):
    return V.convert_value(value, True) if isinstance(value, str) else value


def unicode_tcvn3_impl(value):
    if not isinstance(value, str):
        return value
    raw = V.to_tcvn3(value)
    try:  # chuỗi đã là TCVN3 do bạn đổi bằng hàm — lớp bảo vệ trước khi lưu không đổi lần nữa
        from .core import tcvn_input as _TI

        _TI.note("", raw)
    except Exception as _td_e:  # noqa: BLE001 — hàm biểu thức không bao giờ được hỏng vì phần ghi nhận
        _log_note("exprfuncs:unicode_tcvn3/note", _td_e)
    return raw


def che_so(value, keep: int = 3, mask: str = "*"):
    """Thay mọi chữ số bằng dấu * trừ `keep` chữ số cuối; ký tự khác giữ nguyên. None → None."""
    if value is None:
        return None
    s = str(value)
    if s in ("", "NULL"):
        return value
    try:
        keep = max(0, int(keep))
    except (TypeError, ValueError):
        keep = 3
    total = sum(ch.isdigit() for ch in s)
    out, seen = [], 0
    for ch in s:
        if ch.isdigit():
            seen += 1
            out.append(ch if seen > total - keep else mask)
        else:
            out.append(ch)
    return "".join(out)


def _truthy(v) -> bool:
    if v is None:
        return False
    try:
        if hasattr(v, "isNull") and v.isNull():
            return False
    except Exception as _td_e:  # noqa: BLE001
        _log_note("exprfuncs:_truthy", _td_e)
    return str(v).strip().lower() in ("1", "true", "yes", "co", "có", "on")


def share_mode(context=None) -> bool:
    """Đang in bản chia sẻ? Đọc biến @td_ban_chia_se (ngữ cảnh biểu thức nếu có, không thì biến của project)."""
    if FORCE_SHARE:
        return True
    if context is not None:
        try:
            if context.hasVariable(SHARE_VAR):
                return _truthy(context.variable(SHARE_VAR))
        except Exception as _td_e:  # noqa: BLE001
            _log_note("exprfuncs:share_mode", _td_e)
    try:
        return _truthy(QgsProject.instance().customVariables().get(SHARE_VAR))
    except Exception as _td_e:  # noqa: BLE001
        _log_note("exprfuncs:share_mode", _td_e)
        return False


def cccd_impl(value, context=None):
    return che_so(value, 3) if share_mode(context) else value


def register() -> None:
    unregister()

    if not QgsExpression.isFunctionName("tcvn3_unicode"):
        @qgsfunction(args="auto", group=GROUP, usesgeometry=False, referenced_columns=[])
        def tcvn3_unicode(value, feature, parent):
            """<h3>tcvn3_unicode( text )</h3>
            Converts TCVN3 text (.VnTime, ABC code table), which QGIS shows garbled, to Unicode. Text that is already
            Unicode is returned unchanged. Only the expression result changes; the data is not modified.
            <p>TCVN3 has no codes for accented capitals: capitals are restored from the context (all-caps words,
            proper names).</p>
            <h4>Examples</h4>
            <ul>
              <li>tcvn3_unicode('NguyÔn V¨n An') → 'Nguyễn Văn An'</li>
              <li>Filter the attribute table: tcvn3_unicode("CHU_RUNG") ILIKE '%nguyễn%'</li>
              <li>Sort by Unicode text: right-click a column header ▸ Sort…, expression tcvn3_unicode("CHU_RUNG")</li>
            </ul>
            <p><i>Tiếng Việt:</i> đổi chữ TCVN3 đang hiện “méo” thành Unicode; chỉ đổi kết quả biểu thức, không sửa
            dữ liệu.</p>"""
            return tcvn3_unicode_impl(value)

        _REGISTERED.append(tcvn3_unicode)
        _OWNED.append("tcvn3_unicode")

    if not QgsExpression.isFunctionName("unicode_tcvn3"):
        @qgsfunction(args="auto", group=GROUP, usesgeometry=False, referenced_columns=[])
        def unicode_tcvn3(value, feature, parent):
            """<h3>unicode_tcvn3( text )</h3>
            Converts Unicode text to TCVN3 the way old data stores it (as the Unikey input method writes TCVN3). Use it
            to compare with a TCVN3 column without converting the whole column. Characters missing from TCVN3 are kept.
            <h4>Example</h4>
            <ul>
              <li>"CHU_RUNG" = unicode_tcvn3('Nguyễn Văn An')</li>
            </ul>
            <p><i>Tiếng Việt:</i> đổi chữ Unicode sang dạng TCVN3 để so sánh với cột TCVN3.</p>"""
            return unicode_tcvn3_impl(value)

        _REGISTERED.append(unicode_tcvn3)
        _OWNED.append("unicode_tcvn3")

    if not QgsExpression.isFunctionName("td_che_so"):
        @qgsfunction(args=-1, group=GROUP, usesgeometry=False, referenced_columns=[])
        def td_che_so(values, feature, parent):
            """<h3>td_che_so( text [, digits_to_keep] )</h3>
            Replaces digits with * and keeps only the last few digits (3 by default). Other characters are kept. Use it
            when printing ID or phone numbers on maps that are shared with others.
            <h4>Examples</h4>
            <ul>
              <li>td_che_so('001234567890') → '*********890'</li>
              <li>td_che_so('0123 456 789', 4) → '**** **6 789'</li>
            </ul>
            <p><i>Tiếng Việt:</i> che chữ số, chỉ giữ vài chữ số cuối (mặc định 3) — dùng khi in số CCCD, số điện
            thoại lên bản đồ gửi ra ngoài.</p>"""
            if not values:
                return None
            keep = values[1] if len(values) > 1 else 3
            return che_so(values[0], keep)

        _REGISTERED.append(td_che_so)
        _OWNED.append("td_che_so")

    if not QgsExpression.isFunctionName("td_cccd"):
        @qgsfunction(args=-1, group=GROUP, usesgeometry=False, referenced_columns=[])
        def td_cccd(values, feature, parent, context=None):
            """<h3>td_cccd( text )</h3>
            Shows an ID number in full, or only its last 3 digits when the project variable @td_ban_chia_se is 1 (a
            copy to share). Set the variable in Project ▸ Properties ▸ Variables before printing the shared copy.
            <h4>Example</h4>
            <ul>
              <li>Layout label: 'CCCD: ' || td_cccd("CCCD")</li>
            </ul>
            <p><i>Tiếng Việt:</i> số CCCD hiện đầy đủ; khi biến project @td_ban_chia_se = 1 (bản chia sẻ) thì chỉ còn
            3 chữ số cuối.</p>"""
            if not values:
                return None
            return cccd_impl(values[0], context)

        _REGISTERED.append(td_cccd)
        _OWNED.append("td_cccd")
    register_115()


def doi_ma_impl(value, src="auto", dst="unicode"):
    from .core import vnconv as VC

    if not isinstance(value, str):
        return value
    src = str(src or "auto").strip().lower()
    dst = str(dst or "unicode").strip().lower()
    alias = {"tcvn": "tcvn3", "abc": "tcvn3", "vni-windows": "vni", "1258": "cp1258", "windows-1258": "cp1258",
             "khong dau": "khongdau", "không dấu": "khongdau", "utf8": "utf8_loi", "to hop": "nfd", "tổ hợp": "nfd"}
    src, dst = alias.get(src, src), alias.get(dst, dst)
    if dst not in VC.ENCODINGS:
        return value
    return VC.convert(value, src, dst)


def khong_dau_impl(value):
    from .core import vnconv as VC

    if not isinstance(value, str):
        return value
    return VC.strip_marks(VC.convert(value, "auto", "unicode"))


def register_115() -> None:
    """Hàm chuyển mã chữ."""
    if not QgsExpression.isFunctionName("vn_doi_ma"):
        @qgsfunction(args=-1, group=GROUP, usesgeometry=False, referenced_columns=[])
        def vn_doi_ma(values, feature, parent):
            """<h3>vn_doi_ma( text [, from_encoding [, to_encoding]] )</h3>
            Converts Vietnamese text between encodings: 'unicode', 'tcvn3', 'vni', 'viqr', 'cp1258' (Windows-1258),
            'nfd' (combining Unicode), 'khongdau' (no diacritics); from_encoding also accepts 'auto' (detect, the
            default) and 'utf8_loi' (misread UTF-8 text). Only the expression result changes — use it in the Field
            Calculator to write to a new field.
            <h4>Examples</h4>
            <ul>
              <li>vn_doi_ma('NguyÔn V¨n An') → 'Nguyễn Văn An'</li>
              <li>vn_doi_ma("TEN", 'vni', 'unicode')</li>
              <li>vn_doi_ma('Nguyễn Văn An', 'unicode', 'tcvn3') → 'NguyÔn V¨n An'</li>
            </ul>
            <p><i>Tiếng Việt:</i> đổi chữ tiếng Việt giữa các bảng mã; chỉ đổi kết quả biểu thức, không sửa dữ
            liệu.</p>"""
            if not values:
                return None
            return doi_ma_impl(values[0], values[1] if len(values) > 1 else "auto",
                               values[2] if len(values) > 2 else "unicode")

        _REGISTERED.append(vn_doi_ma)
        _OWNED.append("vn_doi_ma")

    if not QgsExpression.isFunctionName("vn_khong_dau"):
        @qgsfunction(args="auto", group=GROUP, usesgeometry=False, referenced_columns=[])
        def vn_khong_dau(value, feature, parent):
            """<h3>vn_khong_dau( text )</h3>
            Removes Vietnamese diacritics (đ → d), detecting TCVN3 / VNI / Unicode text first. Useful for file names,
            unaccented codes and searching.
            <h4>Examples</h4>
            <ul>
              <li>vn_khong_dau('Đắk Lắk') → 'Dak Lak'</li>
              <li>vn_khong_dau('NguyÔn V¨n An') → 'Nguyen Van An'</li>
            </ul>
            <p><i>Tiếng Việt:</i> bỏ dấu tiếng Việt (tự nhận chữ TCVN3 / VNI / Unicode trước).</p>"""
            return khong_dau_impl(value)

        _REGISTERED.append(vn_khong_dau)
        _OWNED.append("vn_khong_dau")


def unregister() -> None:
    if not _OWNED:
        _REGISTERED.clear()
        return
    for n in list(_OWNED):
        try:
            QgsExpression.unregisterFunction(n)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("exprfuncs:unregister", _td_e)
    _OWNED.clear()
    _REGISTERED.clear()
