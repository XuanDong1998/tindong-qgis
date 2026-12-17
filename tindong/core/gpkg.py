"""Ghi kết quả ra GeoPackage và raster tháng khai thác. Thuần OGR/GDAL: chạy được trong luồng nền.

Bảng:
- lo_trang_thai   (vùng, CRS của lớp lô): mỗi lô một dòng — trạng thái, tiến độ, đợt gần nhất,
                   Sentinel-2, cột xác nhận xn_* (giữ nguyên khi chạy lại).
- dot_khai_thac   (vùng khai thác của từng đợt, CRS của lớp lô)
- lo_thang        (không hình học): lô × tháng — tỷ lệ dùng được, tỷ lệ trống, diện tích khai thác.
- lo_s2_quan_sat  (không hình học): lô × ngày chụp Sentinel-2.
- nhat_ky_ra_soat (không hình học): ai, lúc nào, ghi nhận gì (không bao giờ xóa khi chạy lại).
Raster `<tên>_thang_khai_thac.tif` (EPSG:3857, lưới z15): YYYYMM của lần khai thác gần nhất từng
điểm ảnh, 0 = không. Chỉ là số liệu dẫn xuất, không chứa ảnh gốc.
"""
from __future__ import annotations

import os

import numpy as np
from osgeo import gdal, ogr, osr
from . import gdalnp as GN

GN.use_exceptions()  # không nạp gdal_array (xem core/gdalnp.py)

S, I, F = "s", "i", "f"
LO_FIELDS = [
    ("fid_goc", I), ("ten_lo", S), ("dien_tich_ha", F), ("so_diem_anh", I), ("so_thang_co_anh", I),
    ("trang_thai", S), ("trang_thai_ma", S), ("tien_do_pct", F), ("so_dot", I), ("cac_dot", S),
    ("dot_gan_nhat", S), ("thang_bat_dau", S), ("thang_ket_thuc", S), ("nam_kt", I), ("dien_tich_kt_ha", F),
    ("thang_xanh_lai", S), ("tuoi_uoc_tinh_thang", I), ("luan_ky_thang", I), ("tin_cay", S), ("ly_do", S),
    ("s2_ngay_truoc", S), ("s2_ngay_sau", S), ("s2_bat_dau", S), ("s2_khop", S), ("s2_goi_y_chay", I),
    ("can_ra_soat", I), ("loi_hinh_hoc", S), ("thang_anh_cuoi", S), ("cap_nhat", S),
    ("thang_nghi_kt", S), ("pct_nghi_kt", F), ("dt_nghi_kt_ha", F), ("thang_xanh_moi", S),
    ("xn_thang", S), ("xn_trang_thai", S), ("xn_nguoi", S), ("xn_luc", S), ("ghi_chu", S),
]
CARRY = ("xn_thang", "xn_trang_thai", "xn_nguoi", "xn_luc", "ghi_chu")
DOT_FIELDS = [
    ("fid_goc", I), ("ten_lo", S), ("dot_so", I), ("khoang", S), ("thang_dau", S), ("thang_cuoi", S),
    ("thang_p5", S), ("thang_p95", S), ("thang_dinh", S), ("nam_kt", I), ("so_diem_anh", I), ("pct_lo", F),
    ("dien_tich_ha", F), ("thang_xanh_lai", S), ("ty_le_xanh_lai", F), ("tin_cay", S), ("ly_do", S),
    ("khop_ca_lo", I), ("s2_ngay_truoc", S), ("s2_ngay_sau", S), ("s2_bat_dau", S), ("s2_khop", S),
    ("s2_goi_y_chay", I),
]
THANG_FIELDS = [("fid_goc", I), ("thang", S), ("dung_duoc", F), ("dat_trong", F), ("kt_diem_anh", I),
                ("kt_ha", F), ("cong_don_pct", F),
                ("dt_trong_ha", F), ("dt_chua_trong_ha", F)]   # diện tích trống / chưa trống (ước tính cả lô)
S2_FIELDS = [("ky", S), ("fid_goc", I), ("ngay", S), ("canh", S), ("o_luoi", S), ("pct_sach", F), ("so_diem_sach", I),
             ("ndvi", F), ("nbr", F), ("pct_mat_xanh", F)]
LOG_FIELDS = [("luc", S), ("nguoi", S), ("fid_goc", I), ("hanh_dong", S), ("gia_tri", S), ("ghi_chu", S)]

KY_FIELDS = [
    ("ky", S), ("ky_tu", S), ("ky_den", S), ("fid_goc", I), ("ten_lo", S), ("dien_tich_ha", F),
    ("ket_qua", S), ("ket_qua_ma", S), ("thang_dau", S), ("thang_cuoi", S), ("thang_p5", S), ("thang_p95", S),
    ("dien_tich_kt_ha", F), ("pct_lo", F), ("tien_do_cuoi_ky_pct", F), ("theo_thang", S),
    ("so_thang_co_anh", I), ("so_thang_ky", I), ("tin_cay", S), ("ly_do", S),
    ("s2_ngay_truoc", S), ("s2_ngay_sau", S), ("s2_khop", S), ("s2_goi_y_chay", I),
    ("hs_nam_trong", S), ("hs_khai_thac", S), ("can_ra_soat", I), ("anh_moi_nhat", S), ("cap_nhat", S),
]
DC_FIELDS = [
    ("fid_goc", I), ("ten_lo", S), ("hs_nam_trong", S), ("hs_khai_thac", S), ("hs_ghi_chu", S),
    ("nt_ket_qua", S), ("nt_ma", S), ("nt_chi_tiet", S), ("nt_de_xuat", S),
    ("kt_ket_qua", S), ("kt_ma", S), ("kt_chi_tiet", S), ("kt_de_xuat", S),
    ("ket_qua_chung", S), ("ket_qua_ma", S), ("quy_uoc_nam_trong", S), ("sai_so_thang", I),
    ("anh_kt_gan_nhat", S), ("anh_xanh_lai", S), ("trang_thai_anh", S), ("can_ra_soat", I), ("cap_nhat", S),
]
COV_FIELDS = [("thang", S), ("so_canh", I), ("so_canh_it_may", I), ("o_luoi", S)]
T_COV = "s2_do_phu"
VUNG_FIELDS = [("ky", S), ("fid_goc", I), ("ten_lo", S), ("thang", S), ("nam", I), ("dien_tich_ha", F),
               ("pct_lo", F), ("xac_nhan", I)]

T_LO, T_DOT, T_THANG, T_S2, T_LOG = "lo_trang_thai", "dot_khai_thac", "lo_thang", "lo_s2_quan_sat", "nhat_ky_ra_soat"
T_KY, T_DC, T_VUNG = "ky_kiem_tra", "doi_chieu_ho_so", "vung_kt_thang"
T_SL = "sang_loc_eudr"
T_LR = "lech_ranh"  # rà lệch ranh cả lớp: mỗi lô một dòng, hình của lô
T_LRL = "lech_ranh_lop"  # rà lệch ranh cả lớp: kết luận chung, mỗi lần chạy một dòng
LR_FIELDS = [("fid_goc", I), ("ten_lo", S), ("trang_thai", S), ("dot_kt", S), ("ty_le_kt_pct", F),
             ("do_trung_pct", F), ("do_trung_dich_pct", F), ("dich_m", F), ("huong", S), ("dich_dong_m", F),
             ("dich_bac_m", F), ("cham_bien_do", I), ("lech_max_m", F), ("them_ha", F), ("bot_ha", F),
             ("lan_lo_ha", F), ("nhan_dinh_ma", S), ("du_can_cu", I), ("lech_chung", I), ("ghi_chu", S),
             ("cap_nhat", S)]
T_OL, T_OLT, T_OLK = "mau_olofsson", "mau_olofsson_tang", "ket_qua_olofsson"  # đánh giá độ chính xác (1.4)
OL_FIELDS = [("ma_mau", I), ("lop_ban_do", S), ("lop_tham_chieu", S), ("fid_goc", I), ("nguoi_kiem", S),
             ("ngay_kiem", S), ("ghi_chu", S)]
OLT_FIELDS = [("lop", S), ("dien_tich_ha", F), ("so_mau", I), ("truong_lop", S), ("lop_nguon", S), ("hat_giong", I),
              ("cap_nhat", S)]
OLK_FIELDS = [("lop", S), ("dien_tich_ban_do_ha", F), ("so_mau_ban_do", I), ("so_mau_tham_chieu", I),
              ("dien_tich_hieu_chinh_ha", F), ("ktc95_ha", F), ("dcx_nguoi_dung", F), ("ktc95_nguoi_dung", F),
              ("dcx_nha_san_xuat", F), ("ktc95_nha_san_xuat", F), ("dcx_toan_bo", F), ("ktc95_toan_bo", F),
              ("so_diem_da_kiem", I), ("cap_nhat", S)]
LRL_FIELDS = [("lan_chay", S), ("cap_nhat", S), ("so_lo", I), ("so_lo_du_can_cu", I), ("dich_trung_vi_m", F), ("huong", S),
              ("dich_dong_m", F), ("dich_bac_m", F), ("so_lo_cung_huong", I), ("ty_le_cung_huong_pct", F),
              ("do_phan_tan_m", F), ("ket_luan_ma", S), ("ket_luan", S), ("vung_dem_m", F), ("thang_anh", S)]
SL_FIELDS = [("fid_goc", I), ("ten_lo", S), ("ket_luan_ma", S), ("ket_luan", S), ("rung_tai_moc", S),
             ("pct_thuc_vat_moc", F), ("so_dot_sau_moc", I), ("dot_sau_moc", S), ("ly_do", S), ("n_thang", I),
             ("thang_anh_cuoi", S), ("cap_nhat", S)]
# ---- 1.8: EUDR (hồ sơ mốc 2020, kết luận, lô hàng) và kiểm chứng ----
T_NKBC = "nhat_ky_bang_chung"  # nhật ký nối chuỗi mã băm: chỉ thêm, không bao giờ ghi đè
NKBC_FIELDS = [("stt", I), ("thoi_gian", S), ("loai_su_kien", S), ("noi_dung_json", S), ("sha256_truoc", S),
               ("sha256", S)]
T_NTC = "nguon_tham_chieu"  # thống kê JRC GFT2020, Hansen theo lô (không lưu ảnh)
NTC_FIELDS = [("fid_goc", I), ("ten_lo", S), ("ma_hinh", S), ("gft_phien_ban", S), ("gft_so_diem", I),
              ("p_nguyen_sinh", F), ("p_tai_sinh_tn", F), ("p_rung_trong", F), ("p_ngoai_rung", F),
              ("hansen_phien_ban", S), ("hansen_so_diem", I), ("p_mat_2001_2015", F), ("p_mat_2016_2020", F),
              ("p_mat_sau_2020", F), ("nam_mat_chinh", I), ("mat_theo_nam", S), ("loi", S), ("ngay_doc", S)]
T_DVE = "dau_vao_eudr"  # bạn nhập tay theo lô (VFM2020, loại cây): giữ qua mọi lần chạy
DVE_FIELDS = [("fid_goc", I), ("ten_lo", S), ("vfm2020", S), ("loai_cay", S), ("ghi_chu", S), ("nguoi", S),
              ("luc", S)]
T_M20 = "moc_2020"
M20_FIELDS = [("fid_goc", I), ("ten_lo", S), ("dien_tich_ha", F), ("loai_cay", S), ("loai_tai_moc_ma", S),
              ("loai_tai_moc", S), ("tin_cay", S), ("quy_tac", S), ("bang_chung", S), ("mau_thuan", S),
              ("vfm2020", S), ("nam_trong_ho_so", I), ("su_kien_truoc_moc", S), ("pct_thuc_vat_moc", F),
              ("p_gft_nguyen_sinh", F), ("p_gft_tai_sinh_tn", F), ("p_gft_rung_trong", F), ("p_hansen_2001_2020", F),
              ("cap_nhat", S)]
T_KLE = "ket_luan_eudr"
KLE_FIELDS = [("fid_goc", I), ("ten_lo", S), ("dien_tich_ha", F), ("loai_tai_moc", S), ("su_kien_sau_moc", S),
              ("ket_luan_ma", S), ("ket_luan", S), ("viec_phai_lam", S), ("han_theo_doi", S), ("tin_cay", S),
              ("duong_di", S), ("ket_luan_may_ma", S), ("sua_tay", I), ("ly_do_sua", S), ("nguoi_sua", S),
              ("luc_sua", S), ("phien_ban", S), ("cap_nhat", S)]
T_DCN = "doi_chieu_nguon"
DCN_FIELDS = [("fid_goc", I), ("ten_lo", S), ("loai_plugin", S), ("lop_gft", S), ("p_gft", F), ("nhan_vfm2020", S),
              ("mat_tan_hansen", S), ("dong_thuan", S), ("can_kiem_thuc_dia", I)]
T_LH = "lo_hang"
LH_FIELDS = [("ma_lo_hang", S), ("ngay", S), ("ma_hs", S), ("san_pham", S), ("khach_hang", S), ("khoi_luong", F),
             ("don_vi", S), ("ghi_chu", S), ("cap_nhat", S)]
T_LHL = "lo_hang_lo"
LHL_FIELDS = [("ma_lo_hang", S), ("fid_goc", I), ("ten_lo", S), ("khoi_luong", F), ("don_vi", S),
              ("ngay_khai_thac", S), ("so_bang_ke", S), ("ngay_bang_ke", S), ("ma_so_rung_trong", S)]
T_BDT = "bang_diem_thuat_toan"
BDT_FIELDS = [("phien_ban", S), ("ngay", S), ("bo_du_lieu", S), ("so_lo", I), ("so_lo_co_ho_so", I), ("tp", I),
              ("fp", I), ("fn", I), ("p", F), ("r", F), ("f1", F), ("sai_so_thang_trung_vi", F),
              ("pct_nam_trong_dung", F), ("pct_nam_trong_1nam", F), ("dot_sai_sau_trong", I), ("tong_so_dot", I),
              ("k_thang", I)]
FULL_KY = "toan_bo"
_OGR_TYPE = {S: ogr.OFTString, I: ogr.OFTInteger, F: ogr.OFTReal}


def raster_path(gpkg: str) -> str:
    stem, _ = os.path.splitext(gpkg)
    return stem + "_thang_khai_thac.tif"


def latest_raster(gpkg: str) -> str:
    """Raster tháng khai thác mới nhất của GeoPackage (tệp cũ bị khóa thì lần chạy sau ghi tên có giờ)."""
    import glob

    stem, _ = os.path.splitext(gpkg)
    found = glob.glob(glob.escape(stem) + "_thang_khai_thac*.tif")
    return max(found, key=os.path.getmtime) if found else ""


def _open(gpkg: str):
    if os.path.exists(gpkg):
        return ogr.Open(gpkg, 1)
    return ogr.GetDriverByName("GPKG").CreateDataSource(gpkg)


def _layer(ds, name, fields, srs=None, gtype=ogr.wkbNone, overwrite=True):
    lyr = ds.GetLayerByName(name)
    if lyr is not None and not overwrite:
        return lyr
    if lyr is not None:
        ds.DeleteLayer(name)
    lyr = ds.CreateLayer(name, srs, gtype, options=["FID=fid", "SPATIAL_INDEX=YES"] if gtype != ogr.wkbNone else ["FID=fid"])
    for n, t in fields:
        fd = ogr.FieldDefn(n, _OGR_TYPE[t])
        if t == F:
            fd.SetPrecision(3)
        lyr.CreateField(fd)
    return lyr


def _set(feat, name, value):
    if value is None:
        feat.SetFieldNull(name)
        return
    if isinstance(value, (np.integer,)):
        value = int(value)
    if isinstance(value, (np.floating,)):
        value = float(value)
    if isinstance(value, float) and value != value:
        feat.SetFieldNull(name)
        return
    feat.SetField(name, value)


def read_carry(gpkg: str) -> dict:
    """{fid_goc: {xn_*...}} đã có trong GeoPackage (để chạy lại không mất xác nhận)."""
    if not os.path.exists(gpkg):
        return {}
    ds = ogr.Open(gpkg, 0)
    if ds is None:
        return {}
    lyr = ds.GetLayerByName(T_LO)
    out = {}
    if lyr is not None:
        names = {lyr.GetLayerDefn().GetFieldDefn(i).GetName() for i in range(lyr.GetLayerDefn().GetFieldCount())}
        for f in lyr:
            rec = {k: f.GetField(k) for k in CARRY if k in names}
            if any(v not in (None, "") for v in rec.values()):
                out[f.GetField("fid_goc")] = rec
    ds = None
    return out


def _tables():
    return {
        T_LO: (LO_FIELDS, ogr.wkbMultiPolygon), T_DOT: (DOT_FIELDS, ogr.wkbMultiPolygon),
        T_THANG: (THANG_FIELDS, ogr.wkbNone), T_S2: (S2_FIELDS, ogr.wkbNone), T_LOG: (LOG_FIELDS, ogr.wkbNone),
        T_KY: (KY_FIELDS, ogr.wkbMultiPolygon), T_DC: (DC_FIELDS, ogr.wkbMultiPolygon),
        T_VUNG: (VUNG_FIELDS, ogr.wkbMultiPolygon), T_COV: (COV_FIELDS, ogr.wkbNone),
        T_SL: (SL_FIELDS, ogr.wkbMultiPolygon), T_LR: (LR_FIELDS, ogr.wkbMultiPolygon), T_LRL: (LRL_FIELDS, ogr.wkbNone),
        T_OL: (OL_FIELDS, ogr.wkbPoint), T_OLT: (OLT_FIELDS, ogr.wkbNone), T_OLK: (OLK_FIELDS, ogr.wkbNone),
        T_NKBC: (NKBC_FIELDS, ogr.wkbNone), T_NTC: (NTC_FIELDS, ogr.wkbNone), T_DVE: (DVE_FIELDS, ogr.wkbNone),
        T_M20: (M20_FIELDS, ogr.wkbNone), T_KLE: (KLE_FIELDS, ogr.wkbMultiPolygon),
        T_DCN: (DCN_FIELDS, ogr.wkbMultiPolygon), T_LH: (LH_FIELDS, ogr.wkbNone), T_LHL: (LHL_FIELDS, ogr.wkbNone),
        T_BDT: (BDT_FIELDS, ogr.wkbNone),
    }


def _safe_value(v: str) -> str:
    import re

    if not re.fullmatch(r"[0-9A-Za-z_.\-]+", v or ""):
        raise ValueError(f"giá trị kỳ không hợp lệ: {v!r}")
    return v


def _has_fields(lyr, fields) -> bool:
    d = lyr.GetLayerDefn()
    have = {d.GetFieldDefn(i).GetName() for i in range(d.GetFieldCount())}
    return all(n in have for n, _t in fields)


def write_tables(gpkg_path: str, crs_wkt: str, tables: dict, replace_by: dict | None = None,
                 carry: dict | None = None) -> None:
    """Ghi nhiều bảng trong một giao dịch.

    tables: {tên bảng: [dict]}; bảng có trong `replace_by` ({tên: (cột, giá trị)}) chỉ thay các dòng có cùng
    giá trị (giữ dòng của kỳ khác), bảng còn lại ghi đè. Bảng nhật ký luôn được giữ."""
    replace_by = replace_by or {}
    specs = _tables()
    if T_LO in tables:
        carry = carry if carry is not None else read_carry(gpkg_path)
    srs = osr.SpatialReference()
    srs.ImportFromWkt(crs_wkt)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ds = _open(gpkg_path)
    try:
        ds.StartTransaction()
        for name, rows in tables.items():
            fields, gtype = specs[name]
            lsrs = srs if gtype != ogr.wkbNone else None
            if name in replace_by:
                col, val = replace_by[name]
                vals = list(val) if isinstance(val, (list, tuple, set)) else [val]
                lyr = ds.GetLayerByName(name)
                if lyr is None or not _has_fields(lyr, fields):
                    lyr = _layer(ds, name, fields, lsrs, gtype, overwrite=True)
                elif vals:
                    inlist = ", ".join(f"'{_safe_value(v)}'" for v in vals)
                    ds.ExecuteSQL(f"DELETE FROM \"{name}\" WHERE \"{col}\" IN ({inlist})")  # nosec B608  # tên nội bộ, giá trị đã lọc
                    lyr = ds.GetLayerByName(name)
            else:
                lyr = _layer(ds, name, fields, lsrs, gtype, overwrite=True)
            for r in rows:
                if name == T_LO:
                    r = dict(r)
                    for k, v in (carry.get(r.get("fid_goc")) or {}).items():
                        r[k] = v
                    if r.get("xn_thang") or r.get("xn_trang_thai"):
                        r["can_ra_soat"] = 0
                _add(lyr, fields, r)
        _layer(ds, T_LOG, LOG_FIELDS, overwrite=False)
        ds.CommitTransaction()
    finally:
        ds = None


def has_table(gpkg_path: str, name: str) -> bool:
    if not os.path.exists(gpkg_path):
        return False
    ds = ogr.Open(gpkg_path, 0)
    ok = ds is not None and ds.GetLayerByName(name) is not None
    ds = None
    return ok


def last_months(gpkg_path: str) -> dict:
    """{'toan_bo': tháng ảnh cuối của lần chạy toàn bộ, 'ky': tháng cuối của kỳ kiểm tra gần nhất} (có thể rỗng)."""
    out = {}
    if not os.path.exists(gpkg_path):
        return out
    ds = ogr.Open(gpkg_path, 0)
    if ds is None:
        return out
    for name, col, key in ((T_LO, "thang_anh_cuoi", "toan_bo"), (T_KY, "anh_moi_nhat", "ky")):
        lyr = ds.GetLayerByName(name)
        if lyr is None or lyr.GetLayerDefn().GetFieldIndex(col) < 0:
            continue
        sql = ds.ExecuteSQL(f'SELECT MAX("{col}") FROM "{name}"')  # nosec B608  # tên bảng/cột cố định
        if sql is not None:
            f = sql.GetNextFeature()
            if f is not None and f.GetField(0):
                out[key] = str(f.GetField(0))
            ds.ReleaseResultSet(sql)
    ds = None
    return out


def write(gpkg: str, crs_wkt: str, lots: list[dict], dots: list[dict], months_rows: list[dict],
          s2_rows: list[dict], carry: dict | None = None) -> None:
    """Ghi kết quả của lần chạy toàn bộ lịch sử (giữ tương thích bản 0.2)."""
    write_tables(gpkg, crs_wkt, {T_LO: lots, T_DOT: dots, T_THANG: months_rows,
                                 T_S2: [dict(r, ky=r.get("ky") or FULL_KY) for r in s2_rows]},
                 replace_by={T_S2: ("ky", FULL_KY)}, carry=carry)


def _add(lyr, fields, r: dict):
    f = ogr.Feature(lyr.GetLayerDefn())
    for n, _t in fields:
        _set(f, n, r.get(n))
    wkt = r.get("wkt")
    if wkt:
        g = ogr.CreateGeometryFromWkt(wkt)
        if g is not None:
            if ogr.GT_Flatten(lyr.GetGeomType()) == ogr.wkbMultiPolygon:
                g = ogr.ForceToMultiPolygon(g)
            f.SetGeometry(g)
    lyr.CreateFeature(f)


def append_log(gpkg: str, rows: list[dict]) -> None:
    ds = _open(gpkg)
    try:
        lyr = _layer(ds, T_LOG, LOG_FIELDS, overwrite=False)
        for r in rows:
            _add(lyr, LOG_FIELDS, r)
    finally:
        ds = None


def write_month_raster(path: str, z: int, windows: list[tuple], origin: float = 20037508.342789244) -> str | None:
    """windows = [(col0, row0, mask (h, w) bool, values (P,) int32 theo thứ tự np.nonzero(mask))]."""
    if not windows:
        return None
    c0 = min(w[0] for w in windows)
    r0 = min(w[1] for w in windows)
    c1 = max(w[0] + w[2].shape[1] for w in windows)
    r1 = max(w[1] + w[2].shape[0] for w in windows)
    res = 2 * origin / (256 * 2 ** z)
    W, H = c1 - c0, r1 - r0
    if os.path.exists(path):
        try:
            gdal.GetDriverByName("GTiff").Delete(path)
        except Exception:  # noqa: BLE001 — tệp đang bị mở (Windows): ghi tên mới
            import time

            path = os.path.splitext(path)[0] + time.strftime("_%Y%m%d_%H%M%S") + ".tif"
    ds = gdal.GetDriverByName("GTiff").Create(
        path, W, H, 1, gdal.GDT_Int32,
        ["TILED=YES", "COMPRESS=DEFLATE", "SPARSE_OK=TRUE", "BIGTIFF=IF_SAFER"],
    )
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(3857)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((c0 * res - origin, res, 0, origin - r0 * res, 0, -res))
    b = ds.GetRasterBand(1)
    b.SetNoDataValue(0)
    b.SetDescription("YYYYMM khai thac gan nhat")
    for col, row, mask, vals in windows:
        h, w = mask.shape
        cur = GN.read_band(b, col - c0, row - r0, w, h)
        ys, xs = np.nonzero(mask)
        cur[ys, xs] = np.where(vals > 0, vals, cur[ys, xs])
        GN.write_band(b, cur, col - c0, row - r0)
    b.FlushCache()
    ds = None
    return path


def export_xlsx(gpkg: str, out: str) -> str:
    """Các bảng kết quả → một tệp Excel nhiều trang (không có hình học)."""
    if os.path.exists(out):
        os.remove(out)
    layers = [T_LO, T_KY, T_DC, T_SL, T_LRL, T_LR, T_OLK, T_OLT, T_OL, T_DOT, T_VUNG, T_THANG, T_S2, T_COV, T_LOG,
              "tong_hop_tach", "lo_tach_nam_trong", "mau_kiem_tra", "ranh_lo_dieu_chinh"]  # bảng tách năm trồng (core.split_store)
    src = ogr.Open(gpkg, 0)
    have = [n for n in layers if src.GetLayerByName(n) is not None]
    src = None
    gdal.VectorTranslate(out, gpkg, format="XLSX", layers=have, geometryType="NONE")
    return out


def write_coverage(gpkg_path: str, rows: list[dict]) -> None:
    """Bảng độ phủ Sentinel-2 (ghi đè). Không đụng tới bảng khác."""
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    write_tables(gpkg_path, srs.ExportToWkt(), {T_COV: rows})
