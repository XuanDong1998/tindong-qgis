"""Settings of the public Forest and Parcel Toolkit plugin (QgsSettings under "tindong/"). Same functions and defaults as the full
build for the features this build has; options of features that are not in this build are not here."""
from __future__ import annotations

from qgis.core import QgsSettings

from .core.log import note as _log_note

PREFIX = "tindong/"


QUITTING = False   # QGIS đang đóng — khi gỡ plugin không chạm lớp / bảng / biểu mẫu QGIS đã hủy


def app_quitting() -> bool:
    """QGIS đang đóng: unload được gọi sau khi vòng lặp sự kiện chính đã dừng (QGIS đã đóng dự án, hủy lớp, bảng
    thuộc tính, biểu mẫu). Gỡ plugin từ Trình quản lý plugin chạy TRONG vòng lặp nên không bị coi là đang đóng;
    chương trình chạy độc lập (kiểm thử) không phải ứng dụng QGIS desktop."""
    if QUITTING:
        return True
    try:
        from qgis.core import QgsApplication
        from qgis.PyQt.QtCore import QThread

        if QgsApplication.instance() is None:
            return True
        if QgsApplication.platform() != "desktop":
            return False
        return QThread.currentThread().loopLevel() == 0
    except Exception as e:  # noqa: BLE001
        _log_note("settings:app_quitting", e)
        return False


def get(name: str, default=""):
    return QgsSettings().value(PREFIX + name, default)


def put(name: str, value) -> None:
    QgsSettings().setValue(PREFIX + name, value)


def remove(name: str) -> None:
    QgsSettings().remove(PREFIX + name)


def get_bool(name: str, default: bool) -> bool:
    v = get(name, default)
    if isinstance(v, str):
        return v.lower() in ("1", "true", "yes")
    return bool(v)


class defaults_mode:  # noqa: N801 — dùng như hàm: with settings.defaults_mode(): …
    """4.5.0 (G6): trong khối `with`, mọi lần đọc cài đặt trả giá trị MẶC ĐỊNH (không đọc, không ghi QgsSettings) — để
    dựng một bản hộp Cài đặt mang toàn giá trị mặc định rồi chép sang trang đang mở (nút “Mặc định trang này”)."""

    _NAMES = ("get", "get_bool", "json_get")

    def __enter__(self):
        g = globals()
        self._saved = {n: g[n] for n in self._NAMES}
        g["get"] = lambda name, default="": default
        g["get_bool"] = lambda name, default: bool(default)
        g["json_get"] = lambda name, default: default
        return self

    def __exit__(self, *exc):
        globals().update(self._saved)
        return False


def get_float(name: str, default: float) -> float:
    try:
        return float(get(name, default))
    except (TypeError, ValueError):
        return default


TCVN_DEFAULTS = {"tcvn_enabled": True, "tcvn_smart_case": True, "tcvn_edit_unicode": True, "tcvn_remember": True,
                 "tcvn_forms": True, "tcvn_labels": True, "tcvn_input": True}


def tcvn_options() -> dict:
    """enabled: thêm ô tích vào bảng thuộc tính; smart_case: tự viết hoa chữ có dấu theo ngữ cảnh;
    edit_unicode: sửa ô bằng chữ Unicode, lưu lại TCVN3; remember: nhớ trạng thái bật/tắt và cột theo từng lớp;
    forms: áp dụng cho hộp Feature Attributes và dạng biểu mẫu (Form view) của bảng; labels: áp dụng cho nhãn của lớp;
    input: chữ Unicode nhập vào cột TCVN3 ở bất kỳ chỗ nào → tự ghi TCVN3 ngay trước khi lưu lớp."""
    d = TCVN_DEFAULTS
    return {"enabled": get_bool("tcvn_enabled", d["tcvn_enabled"]),
            "smart_case": get_bool("tcvn_smart_case", d["tcvn_smart_case"]),
            "edit_unicode": get_bool("tcvn_edit_unicode", d["tcvn_edit_unicode"]),
            "remember": get_bool("tcvn_remember", d["tcvn_remember"]),
            "forms": get_bool("tcvn_forms", d["tcvn_forms"]),
            "labels": get_bool("tcvn_labels", d["tcvn_labels"]),
            "input": get_bool("tcvn_input", d["tcvn_input"])}


def save_tcvn_options(enabled: bool, smart_case: bool, edit_unicode: bool, remember: bool, forms: bool | None = None,
                      labels: bool | None = None, input_guard: bool | None = None) -> None:
    put("tcvn_enabled", bool(enabled))
    put("tcvn_smart_case", bool(smart_case))
    put("tcvn_edit_unicode", bool(edit_unicode))
    put("tcvn_remember", bool(remember))
    if forms is not None:
        put("tcvn_forms", bool(forms))
    if labels is not None:
        put("tcvn_labels", bool(labels))
    if input_guard is not None:
        put("tcvn_input", bool(input_guard))


COLFILTER_DEFAULTS = {"colfilter_enabled": True, "colfilter_arrows": True}


def colfilter_options() -> dict:
    """enabled: thêm “Lọc kiểu Excel” vào bảng thuộc tính; arrows: hiện mũi tên ▾ trên tiêu đề cột khi mở bảng."""
    d = COLFILTER_DEFAULTS
    return {"enabled": get_bool("colfilter_enabled", d["colfilter_enabled"]),
            "arrows": get_bool("colfilter_arrows", d["colfilter_arrows"])}


# ---------------------------------------------------------------- tự zoom tới lô khi chọn trong bảng thuộc tính
ZOOM_MODES = ("fit", "fixed", "pan")  # vừa lô + khoảng đệm | tỷ lệ cố định, lô ở giữa | chỉ dời, giữ tỷ lệ


ZOOM_PADS = (0, 10, 25, 50, 100, 200, 400)  # % khoảng đệm mỗi phía, tính theo cạnh dài của khung bao lô


ZOOM_SCALES = (500, 1000, 2000, 5000, 10000, 25000, 50000)


ZOOM_MIN_SCALES = (0, 250, 500, 1000, 2000, 5000)  # không phóng gần hơn 1:x (0 = không giới hạn)


ZOOM_DEFAULTS = {"zoom_on": True, "zoom_mode": "fit", "zoom_pad": 25, "zoom_scale": 2000, "zoom_min_scale": 1000,
                 "zoom_flash": True}


def zoom_options() -> dict:
    """Cách tự zoom tới lô khi chọn dòng trong bảng thuộc tính (dùng chung mọi bảng)."""
    d = ZOOM_DEFAULTS
    mode = str(get("zoom_mode", d["zoom_mode"]) or d["zoom_mode"])
    return {"on": get_bool("zoom_on", d["zoom_on"]),
            "mode": mode if mode in ZOOM_MODES else d["zoom_mode"],
            "pad": max(0.0, min(1000.0, get_float("zoom_pad", d["zoom_pad"]))),
            "scale": max(50.0, get_float("zoom_scale", d["zoom_scale"])),
            "min_scale": max(0.0, get_float("zoom_min_scale", d["zoom_min_scale"])),
            "flash": get_bool("zoom_flash", d["zoom_flash"])}


def save_zoom_options(**kw) -> None:
    """Lưu các khóa có mặt: on, mode, pad, scale, min_scale, flash."""
    for k, v in kw.items():
        if k == "mode" and v not in ZOOM_MODES:
            continue
        put("zoom_" + k, v)


# Tô lô còn lại sau khi lọc trong bảng thuộc tính: lớp phủ tạm trên khung bản đồ, không đụng lớp gốc
MARK_STYLES = ("outline", "fill", "hatch")  # viền đậm | viền đậm + tô nhạt | gạch chéo


MARK_COLORS = (("#ff1744", "Đỏ"), ("#ff9100", "Cam tươi"), ("#d500f9", "Tím hồng"), ("#00e5ff", "Xanh lơ"),
               ("#ffffff", "Trắng"))


MARK_WIDTHS = ((0.6, "Mảnh"), (1.0, "Vừa"), (1.6, "Đậm"))  # mm


MARK_DEFAULTS = {"mark_on": True, "mark_color": "#ff1744", "mark_style": "fill", "mark_width": 1.0, "mark_halo": True,
                 "mark_dim": False, "mark_zoom": False}


def mark_options() -> dict:
    """Cách tô các lô còn lại khi bảng thuộc tính đang lọc (dùng chung mọi bảng)."""
    d = MARK_DEFAULTS
    style = str(get("mark_style", d["mark_style"]) or d["mark_style"])
    color = str(get("mark_color", d["mark_color"]) or d["mark_color"])
    if not (color.startswith("#") and len(color) in (7, 9)):
        color = d["mark_color"]
    return {"on": get_bool("mark_on", d["mark_on"]), "color": color,
            "style": style if style in MARK_STYLES else d["mark_style"],
            "width": max(0.2, min(5.0, get_float("mark_width", d["mark_width"]))),
            "halo": get_bool("mark_halo", d["mark_halo"]), "dim": get_bool("mark_dim", d["mark_dim"]),
            "zoom": get_bool("mark_zoom", d["mark_zoom"])}


def save_mark_options(**kw) -> None:
    """Lưu các khóa có mặt: on, color, style, width, halo, dim, zoom."""
    for k, v in kw.items():
        if k == "style" and v not in MARK_STYLES:
            continue
        put("mark_" + k, v)


EXCEL_DEFAULTS = {"xls_scope": "all", "xls_header": "name", "xls_tcvn": "table", "xls_represent": True,
                  "xls_extras": "", "xls_info": True, "xls_open": True, "xls_dir": ""}


def excel_options() -> dict:
    """Tùy chọn “Xuất Excel” ở bảng thuộc tính: scope, header, tcvn, represent, extras, info, open, dir."""
    d = EXCEL_DEFAULTS
    scope = str(get("xls_scope", d["xls_scope"]) or d["xls_scope"])
    header = str(get("xls_header", d["xls_header"]) or d["xls_header"])
    tcvn = str(get("xls_tcvn", d["xls_tcvn"]) or d["xls_tcvn"])
    extras = tuple(x for x in str(get("xls_extras", "") or "").split(",") if x in ("fid", "area", "xy", "lonlat"))
    return {"scope": scope if scope in ("all", "table", "selected") else "all",
            "header": header if header in ("name", "alias", "both") else "name",
            "tcvn": tcvn if tcvn in ("table", "on", "off") else "table",
            "represent": get_bool("xls_represent", d["xls_represent"]), "extras": extras,
            "info": get_bool("xls_info", d["xls_info"]), "open": get_bool("xls_open", d["xls_open"]),
            "dir": str(get("xls_dir", "") or "")}


def save_excel_options(**kw) -> None:
    for k, v in kw.items():
        if "xls_" + k in EXCEL_DEFAULTS:
            put("xls_" + k, v)


def excel_layer_fields(key: str) -> list:
    """Các cột (tên trường, theo thứ tự) bạn đã chọn ở lần xuất trước của lớp này (khóa = mã băm nguồn dữ liệu)."""
    import json

    try:
        v = json.loads(str(get("xls_cols/" + key, "") or "[]"))
    except ValueError:
        return []
    return [str(x) for x in v] if isinstance(v, list) else []


def save_excel_layer_fields(key: str, names: list) -> None:
    import json

    put("xls_cols/" + key, json.dumps(list(names), ensure_ascii=True))


def save_colfilter_options(enabled: bool, arrows: bool | None = None) -> None:
    put("colfilter_enabled", bool(enabled))
    if arrows is not None:
        put("colfilter_arrows", bool(arrows))


def tcvn_layer_state(key: str) -> dict:
    """Trạng thái đã nhớ của một lớp (khóa = mã băm nguồn dữ liệu): on, include (cột chọn thêm), exclude (cột bỏ).
    Lưu trong cài đặt của plugin trên máy, không ghi vào lớp hay project."""
    import json

    try:
        st = json.loads(str(get("tcvn_layers/" + key, "") or "{}"))
    except ValueError:
        st = {}
    return {"on": bool(st.get("on", False)), "include": [str(x) for x in st.get("include", [])],
            "exclude": [str(x) for x in st.get("exclude", [])]}


def save_tcvn_layer_state(key: str, on: bool, include, exclude) -> None:
    import json

    put("tcvn_layers/" + key, json.dumps({"on": bool(on), "include": sorted(set(include)),
                                          "exclude": sorted(set(exclude))}, ensure_ascii=True))


# ---------------------------------------------------------------- ranh hành chính (1.7.1 / 1.7.2)
def admin_dir() -> str:
    """Thư mục bạn nạp ranh lần gần nhất (chỉ để mở sẵn trong hộp chọn thư mục). Ranh dùng hằng ngày nằm trong gói
    dữ liệu riêng đã nạp và bộ đệm trong hồ sơ QGIS, không phụ thuộc thư mục này."""
    return str(get("admin_dir", "") or "")


def plugin_data_dir() -> str:
    import os

    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def private_dir() -> str:
    """Thư mục “gói dữ liệu riêng” đã nạp: ranh hành chính nội bộ, bộ kiểu, thư viện ký hiệu, mẫu khung của
    người dùng — KHÔNG phát hành kèm plugin công khai. Nằm trong hồ sơ QGIS nên cài đè plugin không mất.
    Biến môi trường TINDONG_PRIVATE_DIR (bộ kiểm thử, máy phát triển) được ưu tiên."""
    import os

    env = os.environ.get("TINDONG_PRIVATE_DIR", "").strip()
    if env:
        return env
    from qgis.core import QgsApplication

    return os.path.join(QgsApplication.qgisSettingsDirPath(), "tindong", "goi_rieng")


def asset_dir(sub: str = "") -> str:
    """Thư mục chứa tài nguyên `sub` (“” = gốc, “stylekit”, “symbols”, “layouts”): gói dữ liệu riêng đã nạp, nếu không
    có thì thư mục data của plugin (bản cài cũ còn kèm dữ liệu). Không có ở đâu → trả đường dẫn trong gói riêng (chưa
    tồn tại; hàm gọi tự báo “cần nạp gói dữ liệu riêng”)."""
    import os

    for base in (private_dir(), plugin_data_dir()):
        p = os.path.join(base, sub) if sub else base
        probe = os.path.join(p, "ranh_vn.json") if not sub else p
        if os.path.exists(probe) and (sub or os.path.isfile(probe)):
            return p
    return os.path.join(private_dir(), sub) if sub else private_dir()


def set_admin_dir(path: str) -> None:
    put("admin_dir", path or "")


def admin_cache_dir() -> str:
    import os

    from qgis.core import QgsApplication

    return os.path.join(QgsApplication.qgisSettingsDirPath(), "cache", "tindong", "ranh")


def profile_cache_dir(sub: str) -> str:
    """Bộ đệm của plugin trong hồ sơ QGIS. Không ghi vào thư mục plugin: QGIS xóa sạch thư mục đó mỗi lần cài
    đè bản mới từ tệp ZIP, và khi cài dùng chung thư mục plugin có thể chỉ đọc."""
    import os

    from qgis.core import QgsApplication

    return os.path.join(QgsApplication.qgisSettingsDirPath(), "cache", "tindong", sub)


def admin_label_aoi() -> bool:
    return get_bool("admin_label_aoi", True)


def set_admin_label_aoi(on: bool) -> None:
    put("admin_label_aoi", bool(on))


def admin_recent() -> list:
    import json

    try:
        v = json.loads(str(get("admin_recent", "[]") or "[]"))
        return [str(x) for x in v][:12] if isinstance(v, list) else []
    except ValueError:
        return []


def push_admin_recent(key: str) -> list:
    import json

    r = [k for k in admin_recent() if k != key]
    r.insert(0, key)
    r = r[:12]
    put("admin_recent", json.dumps(r))
    return r


def _fixed_drive(root: str) -> bool:
    try:
        import ctypes

        return ctypes.windll.kernel32.GetDriveTypeW(root) == 3  # DRIVE_FIXED
    except Exception as _td_e:  # noqa: BLE001
        _log_note("settings:_fixed_drive", _td_e)
        return True


def kho_default_root() -> str:
    """Thư mục kho đề xuất: Windows → ổ dữ liệu (không phải ổ hệ thống) còn trống nhiều nhất (≥ 30 GB), không thì
    thư mục nhà. Không đặt trong hồ sơ QGIS (AppData) để không làm phình hồ sơ."""
    import os
    import shutil
    import sys

    home = os.path.expanduser("~")
    if sys.platform.startswith("win"):
        sysd = (os.environ.get("SystemDrive") or "C:").upper()
        try:
            drives = list(os.listdrives())
        except AttributeError:
            drives = [f"{c}:\\" for c in "DEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{c}:\\")]
        best = None
        for d in drives:
            if d.upper().startswith(sysd) or not _fixed_drive(d):
                continue
            try:
                free = shutil.disk_usage(d).free
            except OSError:
                continue
            if free >= 30 * 1024 ** 3 and (best is None or free > best[0]):
                best = (free, os.path.join(d, "TinDong_KhoAnh"))
        if best:
            return best[1]
    return os.path.join(home, "TinDong_KhoAnh")


OPT_DEFAULTS = {
    "as_auto": True,
    "as_palette": "auto",
    "as_width": 0.6,
    "as_halo": True,
    "as_fill": 0,
    "as_remember": True,
    "lbl_ask": True,
    "lbl_full_until": 10000,
    "lbl_code_until": 25000,
    "lbl_size": 8.0,
    "lbl_area_from": "auto",
    "qa_min_ha": 0.3,
    "qa_tiny_ha": 0.01,
    "qa_spike_deg": 1.0,
    "qa_gap_ha": 1.0,
    "qa_near_m": 0.5,
    "qa_area_pct": 5.0,
    "qa_hlvs_m": 0.0,
    "qa_decimals": 3,
    "qa_layer": True,
    "ar_root": "",
    "sn_area_ha": 0.1,
    "sn_area_pct": 5.0,
    "lbl_auto_scale": True,
    "lbl_offer": True,
    "lbl_min_fill": 50,
    "lbl_offer_auto": False,
    "as_scope": "simple",
    "sg_on": True,
    "si_on": True,
    "si_vertices": True,
    "si_numbers": True,
    "si_edges": True,
    "si_area": True,
    "si_perimeter": True,
    "si_count": True,
    "si_attrs": True,
    "si_owner": False,
    "si_coords": False,
    "si_azimuth": False,
    "si_box": True,
    "si_max_feats": 3,
    "si_max_vertices": 400,
    "si_color": "#ff00ff",
    "si_font": 8.0,
    "si_start": "B",
    "si_area_unit": "ha",
    "si_measure": "auto",
    "lt_on": True,
    "lt_row": False,
    "lt_buttons": "style,labels,selinfo,pick,textconv,folder,snap",
    "as_mode": "smart",
    "tm_fill": 45,
    "tm_max": 12,
    "tm_count": True,
    "tm_sem": True,
    "tm_remember": True,
    "tm_style": "fill",
    "si_extra": True,
    "si_extra_names": "",
    "si_alias": True,
    "si_sum_on": True,
    "si_sum_min": 2,
    "si_sum_corner": "br",
    "si_sum_by": "auto",
    "si_sum_rows": 8,
    "si_sum_doc": True,
    "fa_on": True,
    "fa_buttons": True,
    "fa_bar": True,
    "fa_auto_new": True,
    "fa_overlay": True,
    "fa_toggle": True,
    "fa_sort": "value",
    "ln_mode": "keep_next",
    "ln_split": "largest_letter",
    "ln_order": "z",
    "ln_far": "flag",
    "ln_tol": 0.0,
    "ln_old": True,
    "ln_scope": "all",
    "eg_on": True,
    "eg_dup": True,
    "eg_fmt": True,
    "tc_dst": "unicode",
    "tc_fmt": "gpkg",
    "tc_mode": "inplace",
    "tc_dir": "",
    "coord_copy": "vn2000",
    "coord_vn_num": True,
    "ocr_engine": "auto",
    "crs_auto": True,
    "crs_auto_wgs": True,
    "crs_auto_missing": True,
    "crs_auto_note": True,
    "ph_dir": "",
    "ph_tz": 7.0,
    "snap_tip": True,
    "snap_glow": True,
    "snap_glow_color": "auto",
    "snap_check_edit": True,
    "snap_last": "",
    "sel_mode": "qgis",
    "sel_opacity": 35,
    "sel_last_opacity": 35,
    "sel_width": 0.8,
    "sel_auto": True,
    "sel_color": "#FF00FF",
    "info_on_select": True,
    "qb_on": True,
    "qb_pos": "tl",
    "qb_collapsed": False,
    "qb_goto_sys": "auto",
    "qb_pin": "pin",
    "qb_show_goto": True,
    "qb_show_find": True,
    "qb_goto_input": "auto",
    "qb_goto_ktt": "auto",
    "qb_goto_utm": "auto",
    "qb_goto_crs": "",
    "qb_goto_scale": 5000,
    "qb_hist_on": True,
    "qb_find_scope": "visible",
    "qb_find_max": 8,
    "qb_find_select": False,
    "ui_lang": "auto",
    "lp_on": True,
    "lp_hover": True,
    "lp_reveal": True,
    "lp_tb_added": False,
    "lh_on": True,
    "lh_bg": "#FFF3CD",
    "lh_edit_bg": "#FFEBEE",
    "lh_text": "#5D4037",
    "lh_bar": "#FF8C00",
    "lh_edit_bar": "#D32F2F",
    "lh_width": 3,
    "lh_bold": True,
    "lh_all_edit": True,
    "lh_group": True,
    "fa_bg": True,
}


# mặc định theo ngôn ngữ giao diện (khi người dùng chưa tự đặt): số tọa độ viết dấu phẩy thập phân hay không
DYNAMIC_DEFAULTS = {"coord_vn_num": lambda: _lang_comma()}


def _lang_comma() -> bool:
    try:
        from . import i18n as I18N

        return I18N.comma_decimal()
    except Exception as e:  # noqa: BLE001
        _log_note("settings:_lang_comma", e)
        return True


def opt(name: str):
    """Giá trị cài đặt 1.14.0 theo kiểu của giá trị mặc định."""
    d = OPT_DEFAULTS[name]
    if name in DYNAMIC_DEFAULTS:
        v = get(name, None)
        if v is None or v == "":
            return DYNAMIC_DEFAULTS[name]()
    if isinstance(d, bool):
        return get_bool(name, d)
    if isinstance(d, int):
        return int(get_float(name, d))
    if isinstance(d, float):
        return get_float(name, d)
    v = get(name, d)
    return d if v is None else str(v)


def set_opt(name: str, value) -> None:
    if name in OPT_DEFAULTS:
        put(name, value)


def json_get(name: str, default):
    import json

    try:
        v = json.loads(get(name, "") or "null")
    except (TypeError, ValueError):
        return default
    return default if v is None or not isinstance(v, type(default)) else v


def json_put(name: str, value) -> None:
    import json

    # chỉ chữ ASCII (\uXXXX) — chữ có dấu trong tệp cài đặt .ini bị QGIS 3 (Qt5) / QGIS 4 (Qt6) đọc chéo nhau
    # làm giá trị nhân đôi mỗi lần, tệp phình hàng chục MB → mỗi lần đọc / ghi cài đặt mất cả giây (QGIS đơ)
    put(name, json.dumps(value, ensure_ascii=True))


BIG_VALUE = 1_000_000      # giá trị cài đặt của plugin dài hơn 1 MB = đã hỏng (phình) — bỏ khi mở QGIS


def heal(limit: int = BIG_VALUE) -> dict:
    """kiểm tệp cài đặt QGIS khi mở plugin: cỡ tệp; giá trị của plugin quá lớn (phình do đọc chéo Qt5 / Qt6) thì
    bỏ — mỗi lần đọc / ghi cài đặt không còn mất cả giây. {'tep_mb', 'da_bo': [(khóa, MB)]}"""
    import os

    out = {"tep_mb": None, "da_bo": []}
    try:
        st = QgsSettings()
        try:
            out["tep_mb"] = round(os.path.getsize(st.fileName()) / 1e6, 1)
        except OSError:
            pass
        st.beginGroup(PREFIX.rstrip("/"))
        keys = st.allKeys()
        st.endGroup()
        for k in keys:
            v = st.value(PREFIX + k)
            n = len(v) if isinstance(v, (str, bytes)) else 0
            if n > limit:
                st.remove(PREFIX + k)
                out["da_bo"].append((k, round(n / 1e6, 1)))
        if out["da_bo"]:
            st.sync()
            _log_note("settings:heal", msg="bỏ giá trị cài đặt phình: " + ", ".join(f"{k} {m} MB" for k, m in out["da_bo"]))
    except Exception as e:  # noqa: BLE001
        _log_note("settings:heal", e)
    return out


def remember(name: str, key: str, value, limit: int = 500) -> None:
    """Ghi nhớ key → value (mới nhất lên đầu, giữ tối đa limit mục)."""
    d = json_get(name, {})
    d.pop(key, None)
    d = {key: value, **d}
    json_put(name, dict(list(d.items())[:limit]))


def recall(name: str, key: str, default=None):
    return json_get(name, {}).get(key, default)


def forget(name: str, key: str) -> None:
    d = json_get(name, {})
    if d.pop(key, None) is not None:
        json_put(name, d)


def data_root(sub: str) -> str:
    """Thư mục dữ liệu đề xuất cạnh kho ảnh: <ổ dữ liệu>/TinDong_<sub> (không đặt trong hồ sơ QGIS)."""
    import os

    return os.path.join(os.path.dirname(kho_default_root()), "TinDong_" + sub)


def user_dir() -> str:
    """Folder of the plugin in the private data of this computer account, not in a QGIS profile: the codes in it have to be
    the same in every profile and in QGIS 3 beside QGIS 4, and to be there after a profile was reset."""
    import os

    from qgis.PyQt.QtCore import QStandardPaths

    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
    return os.path.join(base or os.path.expanduser("~"), "TinDong")      # Windows: C:\Users\<name>\AppData\Local\TinDong


def code_dir() -> str:
    """Member codes of the detailed statistics (core.sonhom.Registry)."""
    import os

    return os.path.join(user_dir(), "ma_thanh_vien")


def code_key_file() -> str:
    """The random key of the member codes: not in the folder of the codes — a copy of that folder alone tells nothing."""
    import os

    return os.path.join(user_dir(), "ma_tv.khoa")


def old_code_dirs(platform: str | None = None, drives: list | None = None, home: str | None = None) -> list:
    """Where 1.0.0–1.0.3 may have put the member codes: TinDong_ThongKe in the home folder or on a fixed data drive (the
    one with the most free space on that day, so every one of them counts)."""
    import os
    import sys

    roots = [home or os.path.expanduser("~")]
    if (platform or sys.platform).startswith("win"):
        sysd = (os.environ.get("SystemDrive") or "C:").upper()
        if drives is None:
            drives = [d for d in (f"{c}:\\" for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ") if _fixed_drive(d)]
        roots += [d for d in drives if not d.upper().startswith(sysd)]
    return [os.path.join(r, "TinDong_ThongKe", "ma_thanh_vien") for r in roots]


def archive_root() -> str:
    return opt("ar_root") or data_root("LuuTru")
