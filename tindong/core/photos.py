"""Ảnh thực địa: đọc EXIF bằng GDAL có sẵn trong QGIS (không cài thêm), gán tọa độ theo vết GPX, gắn lô / xã,
ghi lớp điểm, xuất KMZ và album HTML. Ảnh gốc chỉ được đọc — không chép, không sửa, không gửi đi đâu (KMZ / album là bản
thu nhỏ do bạn chủ động xuất).
"""
from __future__ import annotations

import datetime as dt
import math
import os
import re
from dataclasses import dataclass, field

from . import safexml as ET
from .log import note as _log_note
from .safe import remote_host

EXTS = (".jpg", ".jpeg", ".jpe", ".heic", ".heif", ".tif", ".tiff", ".png", ".webp")
FIELDS = [("ten_anh", "s"), ("duong_dan", "s"), ("duong_dan_tg", "s"), ("thu_muc", "s"), ("thoi_gian", "s"),
          ("do_cao", "f"), ("huong", "f"), ("huong_ref", "s"), ("may_anh", "s"), ("sai_so_gps", "f"),
          ("x_vn2000", "f"), ("y_vn2000", "f"), ("ktt", "f"), ("lo", "s"), ("lop_lo", "s"), ("xa", "s"), ("tinh", "s"),
          ("nguon_toa_do", "s"), ("ghi_chu", "s")]
PROP = "tindong/photos"
# What a photo file may be. GDAL and Qt go by the content, not by the name: a file called .jpg can also be a VRT, a web map
# description or an SVG, which make them load other files, also from other computers.
DRIVERS = ("JPEG", "PNG", "GTiff", "HEIF", "WEBP", "BMP")
PICTURES = {"jpeg", "jpg", "jpe", "jfif", "png", "tif", "tiff", "webp", "heic", "heif", "avif", "bmp", "gif", "jp2", "jxl"}
_AGREED: set = set()        # computers the user agreed to open photos from, until QGIS closes


def _file_host(path) -> str:
    """Computer that shares an opened file; "" for a web address: having read a web page is no reason to sign in to the
    shared folders of the same computer."""
    return remote_host(path).lower() if re.match(r"(?i)\s*(?:[\\/]{2}|file:)", str(path or "")) else ""


def agree(path) -> None:
    """The user chose this folder: its computer needs no question in this session."""
    if _file_host(path):
        _AGREED.add(_file_host(path))


def may_open(path, known=(), ask=None) -> bool:
    """May this photo path be touched at all? Looking at a path on another computer (even “does it exist”) makes Windows
    sign in there, and the path comes from the layer's data. Yes for a path on this computer, on the computer of one of the
    `known` files (the layer's own file, the project) and on a computer agreed to before; else ask(computer) decides, and
    without `ask` it is no."""
    host = remote_host(path)
    low = host.lower()
    if not host or low in _AGREED or any(_file_host(k) == low for k in known):
        return True
    if ask is None or not ask(host):
        return False
    _AGREED.add(low)
    return True


def free_path(path: str, sides: tuple = ()) -> str:
    """path, or path_2, path_3… when the file (or one of its side files, by extension) is already there."""
    base, ext = os.path.splitext(path)
    cand, n = base, 1
    while taken(cand + ext, sides):
        n += 1
        cand = f"{base}_{n}"
    return cand + ext


def taken(path: str, sides: tuple = ()) -> bool:
    base, ext = os.path.splitext(path)
    return any(os.path.exists(base + e) for e in (ext, *sides))


@dataclass
class Photo:
    path: str
    name: str = ""
    folder: str = ""
    lat: float | None = None
    lon: float | None = None
    alt: float | None = None
    direction: float | None = None
    dir_ref: str = ""
    taken: dt.datetime | None = None
    make: str = ""
    model: str = ""
    gps_err: float | None = None
    width: int = 0
    height: int = 0
    orientation: int = 1
    source: str = ""            # 'GPS ảnh' | 'Vết GPX' | ''
    reason: str = ""            # lý do không có tọa độ
    extra: dict = field(default_factory=dict)

    @property
    def has_pos(self) -> bool:
        return self.lat is not None and self.lon is not None


# ---------------------------------------------------------------- EXIF
_RAT = re.compile(r"\(([^)]*)\)")


def _rationals(s) -> list:
    """'(21) (2) (3.45)' → [21.0, 2.0, 3.45]; '21/1 2/1 345/100' → [21, 2, 3.45]."""
    if s is None:
        return []
    s = str(s).strip()
    vals = _RAT.findall(s) or re.split(r"[\s,]+", s)
    out = []
    for v in vals:
        v = v.strip()
        if not v:
            continue
        try:
            if "/" in v:
                a, b = v.split("/", 1)
                out.append(float(a) / float(b) if float(b) else float("nan"))
            else:
                out.append(float(v))
        except ValueError:
            continue
    return out


def _dms_to_deg(vals: list) -> float | None:
    if not vals:
        return None
    d = vals[0] + (vals[1] / 60.0 if len(vals) > 1 else 0) + (vals[2] / 3600.0 if len(vals) > 2 else 0)
    return d if math.isfinite(d) else None


def _clean(s) -> str:
    return re.sub(r"[\x00-\x1f]", "", str(s or "")).strip()


def parse_exif(md: dict) -> dict:
    """Siêu dữ liệu EXIF của GDAL (EXIF_GPSLatitude…) → dict gọn."""
    out: dict = {}
    lat = _dms_to_deg(_rationals(md.get("EXIF_GPSLatitude")))
    lon = _dms_to_deg(_rationals(md.get("EXIF_GPSLongitude")))
    if lat is not None and lon is not None and not (lat == 0 and lon == 0):
        if _clean(md.get("EXIF_GPSLatitudeRef")).upper().startswith("S"):
            lat = -lat
        if _clean(md.get("EXIF_GPSLongitudeRef")).upper().startswith("W"):
            lon = -lon
        out["lat"], out["lon"] = lat, lon
    alt = _rationals(md.get("EXIF_GPSAltitude"))
    if alt and math.isfinite(alt[0]):
        ref = _clean(md.get("EXIF_GPSAltitudeRef"))
        out["alt"] = -alt[0] if ref in ("1", "0x01", "(1)") or ref.endswith("1)") else alt[0]
    d = _rationals(md.get("EXIF_GPSImgDirection"))
    if d and math.isfinite(d[0]):
        out["direction"] = d[0] % 360.0
        out["dir_ref"] = _clean(md.get("EXIF_GPSImgDirectionRef")) or "T"
    err = _rationals(md.get("EXIF_GPSHPositioningError"))
    if err and math.isfinite(err[0]):
        out["gps_err"] = err[0]
    t = _clean(md.get("EXIF_DateTimeOriginal") or md.get("EXIF_DateTimeDigitized") or md.get("EXIF_DateTime"))
    m = re.match(r"(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})", t)
    if m:
        try:
            out["taken"] = dt.datetime(*[int(x) for x in m.groups()])
        except ValueError:
            pass
    off = _clean(md.get("EXIF_OffsetTimeOriginal") or md.get("EXIF_OffsetTime"))
    if re.fullmatch(r"[+-]\d{2}:\d{2}", off):
        out["tz"] = off
    out["make"] = _clean(md.get("EXIF_Make"))
    out["model"] = _clean(md.get("EXIF_Model"))
    try:
        out["orientation"] = int(_rationals(md.get("EXIF_Orientation"))[0])
    except (IndexError, ValueError):
        pass
    return out


def read_photo(path: str) -> Photo:
    """Đọc EXIF một ảnh bằng GDAL (chỉ đọc đầu tệp)."""
    from osgeo import gdal

    from . import gdalnp as GN

    GN.use_exceptions()
    p = Photo(path, os.path.basename(path), os.path.dirname(path))
    try:
        ds = gdal.OpenEx(path, gdal.OF_RASTER,
                         allowed_drivers=[n for n in DRIVERS if gdal.GetDriverByName(n) is not None] or ["JPEG"])
    except Exception as e:  # noqa: BLE001
        p.reason = f"không mở được ({e})"[:120]
        return p
    if ds is None:
        p.reason = "không mở được"
        return p
    md = dict(ds.GetMetadata() or {})
    for dom in ("EXIF", "xml:XMP"):
        try:
            extra = ds.GetMetadata(dom) or {}
            if isinstance(extra, dict):
                md.update({k: v for k, v in extra.items() if k not in md})
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.photos:read_photo", _td_e)
    p.width, p.height = ds.RasterXSize, ds.RasterYSize
    ds = None
    ex = parse_exif(md)
    p.lat, p.lon = ex.get("lat"), ex.get("lon")
    p.alt, p.direction, p.dir_ref = ex.get("alt"), ex.get("direction"), ex.get("dir_ref", "")
    p.gps_err, p.taken = ex.get("gps_err"), ex.get("taken")
    p.make, p.model = ex.get("make", ""), ex.get("model", "")
    p.orientation = ex.get("orientation", 1)
    if ex.get("tz"):
        p.extra["tz"] = ex["tz"]
    if p.has_pos:
        p.source = "GPS ảnh"
    else:
        p.reason = "ảnh không có tọa độ GPS" + ("" if p.taken else ", không có giờ chụp")
    return p


def scan(folder: str, recursive: bool = True, cancel=None, progress=None) -> list:
    """[Photo] mọi ảnh trong thư mục (có thư mục con)."""
    files = []
    if recursive:
        for root, _dirs, names in os.walk(folder):
            for n in names:
                if n.lower().endswith(EXTS):
                    files.append(os.path.join(root, n))
    else:
        files = [os.path.join(folder, n) for n in os.listdir(folder) if n.lower().endswith(EXTS)]
    files.sort()
    out = []
    for i, f in enumerate(files):
        if cancel is not None and cancel():
            raise InterruptedError()
        out.append(read_photo(f))
        if progress is not None and i % 10 == 0:
            progress((i + 1) / max(1, len(files)))
    return out


# ---------------------------------------------------------------- vết GPX
def read_gpx(path: str) -> list:
    """[(thời điểm UTC, vĩ độ, kinh độ, độ cao | None)] từ trkpt (và wpt có thời gian), sắp theo thời gian."""
    pts = []
    tree = ET.parse(path)
    for el in tree.iter():
        tag = el.tag.split("}")[-1]
        if tag not in ("trkpt", "rtept", "wpt"):
            continue
        try:
            lat, lon = float(el.get("lat")), float(el.get("lon"))
        except (TypeError, ValueError):
            continue
        t = ele = None
        for ch in el:
            ct = ch.tag.split("}")[-1]
            if ct == "time" and ch.text:
                t = parse_iso(ch.text.strip())
            elif ct == "ele" and ch.text:
                try:
                    ele = float(ch.text)
                except ValueError:
                    pass
        if t is not None:
            pts.append((t, lat, lon, ele))
    pts.sort(key=lambda x: x[0])
    return pts


def parse_iso(s: str) -> dt.datetime | None:
    """'2026-11-30T01:15:22Z' / '…+07:00' / '….123Z' → datetime UTC không múi giờ."""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(\.\d+)?(Z|[+-]\d{2}:?\d{2})?", s)
    if not m:
        return None
    t = dt.datetime(*[int(x) for x in m.groups()[:6]])
    if m.group(7):
        t += dt.timedelta(seconds=float(m.group(7)))
    z = m.group(8)
    if z and z != "Z":
        sign = 1 if z[0] == "+" else -1
        hh, mm = int(z[1:3]), int(z[-2:])
        t -= sign * dt.timedelta(hours=hh, minutes=mm)
    return t


def match_track(photos: list, track: list, tz_hours: float = 7.0, offset_s: float = 0.0, max_gap_s: float = 300.0,
                only_missing: bool = True) -> int:
    """Gán tọa độ cho ảnh theo vết GPX: giờ chụp (giờ máy ảnh, múi tz_hours, lệch offset_s giây) → UTC → nội suy giữa
    hai điểm vết; xa điểm vết quá max_gap_s thì bỏ. Trả số ảnh được gán."""
    if not track:
        return 0
    times = [t for t, *_ in track]
    n = 0
    import bisect

    for p in photos:
        if p.taken is None or (only_missing and p.has_pos):
            continue
        tz = tz_hours
        if p.extra.get("tz"):
            s = p.extra["tz"]
            tz = (1 if s[0] == "+" else -1) * (int(s[1:3]) + int(s[4:6]) / 60.0)
        tu = p.taken - dt.timedelta(hours=tz) + dt.timedelta(seconds=offset_s)
        i = bisect.bisect_left(times, tu)
        cands = []
        if 0 < i < len(times):
            t0, la0, lo0, e0 = track[i - 1]
            t1, la1, lo1, e1 = track[i]
            span = (t1 - t0).total_seconds()
            if span <= 2 * max_gap_s:
                f = 0.0 if span <= 0 else (tu - t0).total_seconds() / span
                cands.append((min((tu - t0).total_seconds(), (t1 - tu).total_seconds()),
                              la0 + f * (la1 - la0), lo0 + f * (lo1 - lo0),
                              (e0 + f * (e1 - e0)) if (e0 is not None and e1 is not None) else None))
        for k in (i - 1, i):
            if 0 <= k < len(times):
                gap = abs((times[k] - tu).total_seconds())
                cands.append((gap, track[k][1], track[k][2], track[k][3]))
        if not cands:
            continue
        gap, la, lo, ele = min(cands, key=lambda c: c[0])
        if gap > max_gap_s:
            p.reason = f"giờ chụp cách vết GPX {int(gap)} giây (quá {int(max_gap_s)} giây)"
            continue
        p.lat, p.lon = la, lo
        if p.alt is None and ele is not None:
            p.alt = ele
        p.source = "Vết GPX"
        p.reason = ""
        n += 1
    return n


# ---------------------------------------------------------------- KMZ, album
def load_image(path: str, orientation_fix: bool = True):
    """QImage of a photo, turned by its EXIF orientation; empty when it cannot be read or is not a picture format."""
    from qgis.PyQt.QtGui import QImage, QImageReader

    r = QImageReader(str(path))
    r.setAutoTransform(orientation_fix)
    return r.read() if bytes(r.format()).decode("ascii", "replace").lower() in PICTURES else QImage()


def _thumb_bytes(path: str, max_px: int, orientation_fix: bool = True) -> bytes | None:
    from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice, Qt

    img = load_image(path, orientation_fix)
    if img.isNull():
        return None
    if max(img.width(), img.height()) > max_px:
        img = img.scaled(max_px, max_px, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "JPG", 85)
    return bytes(ba)


def _esc(s) -> str:
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def write_kmz(path: str, items: list, title: str = "Ảnh thực địa", max_px: int = 1600, cancel=None) -> int:
    """items: [dict(ten, lat, lon, duong_dan, thoi_gian, lo, xa, ghi_chu, huong)] → KMZ có ảnh thu nhỏ (Google Earth)."""
    import zipfile

    pm = []
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for i, it in enumerate(items):
            if cancel is not None and cancel():
                raise InterruptedError()
            if it.get("lat") is None:
                continue
            data = _thumb_bytes(it["duong_dan"], max_px) if it.get("duong_dan") else None
            img_name = f"files/{i + 1:04d}.jpg"
            if data:
                z.writestr(img_name, data)
            desc = []
            for k, lab in (("thoi_gian", "Giờ chụp"), ("lo", "Lô"), ("xa", "Xã"), ("ghi_chu", "Ghi chú")):
                if it.get(k):
                    desc.append(f"<b>{lab}:</b> {_esc(it[k])}")
            img_html = f'<img src="{img_name}" width="480"/><br/>' if data else ""
            pm.append(f"<Placemark><name>{_esc(it.get('ten'))}</name><description><![CDATA[{img_html}"
                      f"{'<br/>'.join(desc)}]]></description>"
                      + (f"<Style><IconStyle><heading>{float(it['huong']):.1f}</heading></IconStyle></Style>"
                         if it.get("huong") is not None else "")
                      + f"<Point><coordinates>{it['lon']:.7f},{it['lat']:.7f},0</coordinates></Point></Placemark>")
        kml = ('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
               f"<name>{_esc(title)}</name>" + "".join(pm) + "</Document></kml>")
        z.writestr("doc.kml", kml.encode("utf-8"))
    return len(pm)


def write_album(folder: str, items: list, title: str = "Ảnh thực địa", max_px: int = 1280, cancel=None) -> str:
    """Album HTML theo lô: thư mục folder/index.html + folder/anh/*.jpg (ảnh thu nhỏ). Trả đường dẫn index.html."""
    os.makedirs(os.path.join(folder, "anh"), exist_ok=True)
    groups: dict = {}
    for it in items:
        groups.setdefault(it.get("lo") or "Chưa gắn lô", []).append(it)
    parts = [f"<!DOCTYPE html><html lang='vi'><head><meta charset='utf-8'><title>{_esc(title)}</title><style>"
             "body{font-family:Arial,sans-serif;margin:24px;color:#222}h1{font-size:22px}h2{font-size:17px;"
             "border-bottom:1px solid #ccc;padding-bottom:4px;margin-top:28px}.g{display:flex;flex-wrap:wrap;gap:12px}"
             ".c{width:300px}.c img{width:300px;border-radius:4px}.c p{font-size:12px;margin:4px 0}</style></head><body>",
             f"<h1>{_esc(title)}</h1><p>{sum(len(v) for v in groups.values())} ảnh, {len(groups)} nhóm. "
             f"Lập {dt.datetime.now():%d/%m/%Y %H:%M} bằng Forest and Parcel Toolkit.</p>"]
    k = 0
    for g in sorted(groups, key=lambda s: (s == "Chưa gắn lô", str(s))):
        parts.append(f"<h2>Lô {_esc(g)}</h2><div class='g'>" if g != "Chưa gắn lô" else
                     f"<h2>{_esc(g)}</h2><div class='g'>")
        for it in sorted(groups[g], key=lambda x: str(x.get("thoi_gian") or "")):
            if cancel is not None and cancel():
                raise InterruptedError()
            k += 1
            data = _thumb_bytes(it["duong_dan"], max_px) if it.get("duong_dan") else None
            name = f"anh/{k:04d}.jpg"
            if data:
                with open(os.path.join(folder, name), "wb") as f:
                    f.write(data)
            coord = f"{it['lat']:.6f}, {it['lon']:.6f}" if it.get("lat") is not None else "không có tọa độ"
            parts.append("<div class='c'>" + (f"<a href='{name}'><img src='{name}'/></a>" if data else "")
                         + f"<p><b>{_esc(it.get('ten'))}</b></p><p>{_esc(it.get('thoi_gian') or '')} · {coord}</p>"
                         + (f"<p>{_esc(it.get('ghi_chu'))}</p>" if it.get("ghi_chu") else "") + "</div>")
        parts.append("</div>")
    parts.append("</body></html>")
    out = os.path.join(folder, "index.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write("".join(parts))
    return out


def relink(paths: list, new_root: str) -> dict:
    """{đường dẫn cũ: đường dẫn mới} — tìm theo tên tệp (và thư mục cha gần nhất) trong thư mục mới."""
    index: dict = {}
    for root, _d, names in os.walk(new_root):
        for n in names:
            if n.lower().endswith(EXTS):
                index.setdefault(n.lower(), []).append(os.path.join(root, n))
    out = {}
    for p in paths:
        cands = index.get(os.path.basename(p).lower(), [])
        if not cands:
            continue
        if len(cands) > 1:
            parent = os.path.basename(os.path.dirname(p)).lower()
            pick = [c for c in cands if os.path.basename(os.path.dirname(c)).lower() == parent]
            cands = pick or cands
        out[p] = cands[0]
    return out
