"""Đọc / ghi điểm ảnh GDAL thành mảng NumPy mà KHÔNG cần osgeo.gdal_array.

gdal_array (phần nối GDAL với NumPy) được biên dịch theo một đời NumPy (QGIS 3.34 trên Windows: NumPy 1.x). Máy có
NumPy 2.x nằm trong thư mục python của hồ sơ QGIS (do công cụ / plugin khác cài) thì NumPy 2.x được nạp trước NumPy của
QGIS và gdal_array hỏng: "numpy.core.multiarray failed to import", khi QGIS không có luồng stderr còn hiện hộp lỗi
"AttributeError: 'NoneType' object has no attribute 'write'". Ở đây đọc bằng ReadRaster (trả bytes) rồi
numpy.frombuffer, ghi bằng WriteRaster – chạy với mọi bản NumPy, kết quả như ReadAsArray / WriteArray.
"""
from __future__ import annotations

import numpy as np
from osgeo import gdal
from .log import note as _log_note

_NP = {gdal.GDT_Byte: np.uint8, gdal.GDT_UInt16: np.uint16, gdal.GDT_Int16: np.int16, gdal.GDT_UInt32: np.uint32,
       gdal.GDT_Int32: np.int32, gdal.GDT_Float32: np.float32, gdal.GDT_Float64: np.float64}
for _name, _t in (("GDT_Int8", np.int8), ("GDT_UInt64", np.uint64), ("GDT_Int64", np.int64)):
    if hasattr(gdal, _name):
        _NP[getattr(gdal, _name)] = _t
_GDT = {np.dtype(v): k for k, v in _NP.items()}


def _types(dt: int) -> tuple[int, type]:
    t = _NP.get(dt)
    return (dt, t) if t is not None else (gdal.GDT_Float64, np.float64)  # kiểu lạ (số phức…) → float64


def read_band(band, xoff: int = 0, yoff: int = 0, win_xsize: int | None = None, win_ysize: int | None = None,
              buf_xsize: int | None = None, buf_ysize: int | None = None, resample_alg=None) -> np.ndarray | None:
    """Như Band.ReadAsArray(xoff, yoff, win_xsize, win_ysize, buf_xsize=, buf_ysize=, resample_alg=): mảng (h, w)
    ghi được."""
    w = band.XSize - int(xoff) if win_xsize is None else int(win_xsize)
    h = band.YSize - int(yoff) if win_ysize is None else int(win_ysize)
    bw = w if buf_xsize is None else int(buf_xsize)
    bh = h if buf_ysize is None else int(buf_ysize)
    dt, nt = _types(band.DataType)
    kw = {} if resample_alg is None else {"resample_alg": resample_alg}
    buf = band.ReadRaster(xoff=int(xoff), yoff=int(yoff), xsize=w, ysize=h, buf_xsize=bw, buf_ysize=bh, buf_type=dt,
                          **kw)
    if buf is None:
        return None
    return np.frombuffer(bytearray(buf), dtype=nt).reshape(bh, bw)


def read_ds(ds, xoff: int = 0, yoff: int = 0, win_xsize: int | None = None, win_ysize: int | None = None,
            buf_xsize: int | None = None, buf_ysize: int | None = None, resample_alg=None) -> np.ndarray | None:
    """Như Dataset.ReadAsArray: 1 kênh → (h, w); nhiều kênh → (số kênh, h, w). Một lần đọc cho mọi kênh (COG nhiều
    kênh chỉ tải một lượt)."""
    n = ds.RasterCount
    if n == 0:
        return None
    w = ds.RasterXSize - int(xoff) if win_xsize is None else int(win_xsize)
    h = ds.RasterYSize - int(yoff) if win_ysize is None else int(win_ysize)
    bw = w if buf_xsize is None else int(buf_xsize)
    bh = h if buf_ysize is None else int(buf_ysize)
    kinds = {ds.GetRasterBand(i + 1).DataType for i in range(n)}
    dt, nt = _types(kinds.pop()) if len(kinds) == 1 else (gdal.GDT_Float64, np.float64)
    kw = {} if resample_alg is None else {"resample_alg": resample_alg}
    buf = ds.ReadRaster(xoff=int(xoff), yoff=int(yoff), xsize=w, ysize=h, buf_xsize=bw, buf_ysize=bh, buf_type=dt,
                        **kw)
    if buf is None:
        return None
    arr = np.frombuffer(bytearray(buf), dtype=nt)
    return arr.reshape(bh, bw) if n == 1 else arr.reshape(n, bh, bw)


def write_band(band, arr, xoff: int = 0, yoff: int = 0) -> int:
    """Như Band.WriteArray(arr, xoff, yoff): đổi mảng sang kiểu của kênh rồi ghi."""
    dt, nt = _types(band.DataType)
    a = np.ascontiguousarray(np.asarray(arr).astype(nt, copy=False))
    h, w = a.shape
    return band.WriteRaster(int(xoff), int(yoff), w, h, a.tobytes(), w, h, dt)


def ogr_mem():
    """Trình điều khiển vector trong bộ nhớ: "MEM" khi GDAL ≥ 3.11 (trình "Memory" bị khai tử từ 3.11, báo
    DeprecationWarning) hoặc "Memory" (GDAL cũ hơn, như QGIS 3.34). ogr.GetDriverByName chỉ trả trình có khả năng vector
    nên GDAL cũ trả None cho "MEM" (MEM khi ấy chỉ là raster)."""
    from osgeo import ogr

    for name in ("MEM", "Memory"):
        d = ogr.GetDriverByName(name)
        if d is not None:
            return d
    raise RuntimeError("GDAL thiếu trình điều khiển vector trong bộ nhớ (MEM / Memory)")


def use_exceptions() -> None:
    """Bật ngoại lệ GDAL cho gdal, ogr, osr mà KHÔNG nạp gdal_array.

    Từ GDAL 3.7, gdal/ogr/osr.UseExceptions() nạp cả gdal_array; máy có NumPy lệch đời với GDAL thì mỗi lần nạp hỏng
    QGIS lại bật một hộp lỗi ("AttributeError: 'NoneType' object has no attribute 'write'"). Ở đây gọi hàm bật riêng
    từng mô-đun (_UseExceptions); GDAL cũ hơn 3.7 thì UseExceptions() vốn chỉ bật mô-đun đó."""
    from osgeo import ogr, osr

    for mod in (gdal, ogr, osr):
        fn = getattr(mod, "_UseExceptions", None)
        try:
            if fn is not None:
                fn()
            else:
                mod.UseExceptions()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.gdalnp:use_exceptions", _td_e)


def _pkg_version(site_dir: str, pkg: str) -> str | None:
    """Phiên bản gói `pkg` cài trong thư mục site_dir (đọc tên *.dist-info hoặc tệp version.py, không nạp gói)."""
    import glob
    import os
    import re

    for d in sorted(glob.glob(os.path.join(site_dir, f"{pkg}-*.dist-info")) +
                    glob.glob(os.path.join(site_dir, f"{pkg}-*.egg-info"))):
        m = re.match(rf"{pkg}-(\d[^-]*?)\.(?:dist|egg)-info$", os.path.basename(d))
        if m:
            return m.group(1)
    try:
        with open(os.path.join(site_dir, pkg, "version.py"), encoding="utf-8", errors="replace") as fh:
            txt = fh.read()
    except OSError:
        return None
    m = re.search(r"^(?:full_)?version(?:\s*:\s*str)?\s*=\s*['\"](\d[^'\"]*)['\"]", txt, re.M)
    return m.group(1) if m else None


def numpy_status() -> dict:
    """NumPy đang dùng so với NumPy cài cùng GDAL (bản gdal_array được biên dịch theo) – KHÔNG nạp gdal_array.

    Trả {"numpy", "numpy_dir", "gdal_numpy", "gdal_site", "mismatch"}. mismatch = đời chính khác nhau và NumPy đang dùng
    nằm ở thư mục khác (vd NumPy 2.x trong ...\\profiles\\default\\python che NumPy 1.x của QGIS 3.34)."""
    import os

    import osgeo

    loaded = str(getattr(np, "__version__", "?"))
    ndir = os.path.dirname(os.path.abspath(getattr(np, "__file__", "") or ""))
    site = os.path.dirname(os.path.dirname(os.path.abspath(osgeo.__file__)))
    built = _pkg_version(site, "numpy")
    same_dir = os.path.normcase(os.path.dirname(ndir)) == os.path.normcase(site)
    mismatch = bool(built) and not same_dir and built.split(".")[0] != loaded.split(".")[0]
    return {"numpy": loaded, "numpy_dir": ndir, "gdal_numpy": built, "gdal_site": site, "mismatch": mismatch}


def numpy_note() -> tuple[bool, str]:
    """(ổn?, mô tả) cho Kiểm tra hệ thống."""
    st = numpy_status()
    if not st["mismatch"]:
        return True, f"NumPy {st['numpy']}" + (f" (GDAL cài cùng NumPy {st['gdal_numpy']})" if st["gdal_numpy"] else "")
    return False, (f"NumPy {st['numpy']} ở {st['numpy_dir']} được nạp trước NumPy {st['gdal_numpy']} cài cùng GDAL của "
                   "QGIS; phần nối NumPy của GDAL (gdal_array) hỏng, công cụ QGIS hay plugin khác dùng nó sẽ hiện hộp "
                   "lỗi \"AttributeError … 'write'\". Forest and Parcel Toolkit không dùng gdal_array nên vẫn chạy. Cách sửa: đóng QGIS, "
                   f"đổi tên thư mục {st['numpy_dir']} (vd thêm _cu) cùng thư mục numpy-*.dist-info, numpy.libs bên "
                   "cạnh nếu có, rồi mở lại QGIS")
