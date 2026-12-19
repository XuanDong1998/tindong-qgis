"""Nguồn của lớp: tệp nào, thư mục nào, mở thư mục và chọn sẵn tệp, che khóa trong địa chỉ mạng.

- Tệp (Shapefile, GeoPackage, GeoJSON, TAB, KML, CSV, GeoTIFF…): lấy đường dẫn bằng QgsProviderRegistry.decodeUri
  (đúng cả nguồn có "|layername=…", "/vsizip/…"), mở thư mục và chọn sẵn tệp: Windows explorer /select, macOS open -R,
  Linux mở thư mục (trình quản lý tệp không có lệnh chọn chung).
- Lớp tạm (memory), lớp ảo (virtual): không có thư mục → gợi ý Lưu thành tệp.
- Nguồn mạng (XYZ, WMS, vector tile, ArcGIS, /vsicurl/): không có thư mục → sao chép địa chỉ đã che khóa / mật khẩu.
- Cơ sở dữ liệu (PostGIS, MSSQL, Oracle…): báo máy chủ / CSDL, che mật khẩu.
Hàm thuần (không cần QGIS) để kiểm thử: mask_secrets, split_vsi, open_folder_command, unique_folders.
"""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from .log import note as _log_note

SECRET_KEYS = ("key", "apikey", "api_key", "api-key", "x-api-key", "token", "access_token", "accesstoken", "auth",
               "password", "passwd", "pwd", "pass", "secret", "client_secret", "signature", "sig", "sas", "code",
               "authcfg_key", "subscription-key", "subscriptionkey", "ak", "app_key", "appkey")
_QS = re.compile(r"(?i)([?&;\s]|^|%26|%3F)(" + "|".join(re.escape(k) for k in SECRET_KEYS) + r")(=|%3D)([^&;\s'\"]*)")
_USERINFO = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)([^/@\s:]+):([^/@\s]+)@")
_CONN_PW = re.compile(r"(?i)\b(password|pwd)\s*=\s*('(?:[^']|\\')*'|\"[^\"]*\"|[^\s]+)")
MASK = "***"

FILE_PROVIDERS = {"ogr", "gdal", "delimitedtext", "spatialite", "gpx", "mdal", "pdal", "copc", "ept", "vectortile",
                  "mbtiles", "virtualraster"}
WEB_PROVIDERS = {"wms", "wcs", "wfs", "arcgismapserver", "arcgisfeatureserver", "xyz", "oapif", "sensorthings",
                 "tiledscene"}
DB_PROVIDERS = {"postgres", "postgresraster", "mssql", "oracle", "hana", "db2", "spatialite_db"}


def mask_secrets(text: str) -> str:
    """Che giá trị khóa / mã thông báo / mật khẩu trong địa chỉ mạng hoặc chuỗi kết nối (giữ tên tham số)."""
    if not text:
        return text or ""
    s = _USERINFO.sub(lambda m: f"{m.group(1)}{m.group(2)}:{MASK}@", str(text))
    s = _QS.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{MASK if m.group(4) else ''}", s)
    s = _CONN_PW.sub(lambda m: f"{m.group(1)}={MASK}", s)
    return s


def split_vsi(path: str) -> tuple[str, str]:
    """('/vsizip/D:/a/b.zip/x.shp') → ('D:/a/b.zip', 'zip'); '/vsicurl/http…' → (url, 'curl'); thường → (path, '')."""
    p = path or ""
    m = re.match(r"^/vsi(zip|gzip|tar|7z|rar)/(.+)$", p, re.I)
    if m:
        inner = m.group(2)
        k = re.search(r"(?i)\.(zip|kmz|gz|tgz|tar|7z|rar)(?=[/\\]|$)", inner)
        return (inner[:k.end()] if k else inner), m.group(1).lower()
    m = re.match(r"^/vsi(curl|s3|gs|az|adls|oss|swift|webhdfs)(?:_streaming)?/(.+)$", p, re.I)
    if m:
        return m.group(2), m.group(1).lower()
    return p, ""


@dataclass
class SourceInfo:
    kind: str            # file | folder | memory | virtual | web | db | other
    provider: str = ""
    path: str = ""       # tệp/thư mục trên máy (đã bỏ phần /vsizip/, |layername…)
    exists: bool = False
    sublayer: str = ""   # tên lớp trong GeoPackage / tệp nhiều lớp
    url: str = ""        # địa chỉ mạng đã che khóa
    detail: str = ""     # mô tả ngắn cho người dùng (máy chủ CSDL…)
    extra: dict = field(default_factory=dict)

    @property
    def folder(self) -> str:
        if self.kind == "folder":
            return self.path
        if self.kind == "file" and self.path:
            return os.path.dirname(self.path)
        return ""


def describe_path(path: str) -> SourceInfo:
    """SourceInfo cho một đường dẫn (không cần QGIS)."""
    p, vsi = split_vsi(path)
    if vsi in ("curl", "s3", "gs", "az", "adls", "oss", "swift", "webhdfs"):
        return SourceInfo("web", url=mask_secrets(p))
    if re.match(r"(?i)^(https?|ftp)://", p):
        return SourceInfo("web", url=mask_secrets(p))
    p = p.strip().strip('"')
    if not p:
        return SourceInfo("other")
    ex = os.path.exists(p)
    kind = "folder" if ex and os.path.isdir(p) else "file"
    if not ex and re.search(r"(?i)\.(gdb|gtfs)$", p):
        kind = "folder"
    return SourceInfo(kind, path=os.path.normpath(p), exists=ex)


def layer_source(layer) -> SourceInfo:
    """SourceInfo của một lớp QGIS."""
    from qgis.core import QgsProviderRegistry

    try:
        prov = (layer.providerType() or "").lower()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_src:layer_source", _td_e)
        prov = ""
    src = layer.source() if layer is not None else ""
    if prov == "memory":
        return SourceInfo("memory", provider=prov, detail="lớp tạm (chỉ trong bộ nhớ)")
    if prov == "virtual":
        return SourceInfo("virtual", provider=prov, detail="lớp ảo (truy vấn SQL trên lớp khác)")
    try:
        parts = QgsProviderRegistry.instance().decodeUri(prov, src) or {}
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_src:layer_source", _td_e)
        parts = {}
    if prov in DB_PROVIDERS or (prov == "spatialite" and parts.get("path") is None and "dbname=" in src):
        host = parts.get("host") or ""
        db = parts.get("dbname") or parts.get("database") or ""
        if prov == "spatialite" and db and os.path.exists(str(db)):
            info = describe_path(str(db))
            info.provider = prov
            return info
        return SourceInfo("db", provider=prov, url=mask_secrets(src),
                          detail=f"CSDL {prov}: {host or 'máy này'}{(' / ' + str(db)) if db else ''}")
    url = parts.get("url") or ""
    if prov in WEB_PROVIDERS or (url and re.match(r"(?i)^https?://", str(url))):
        if prov == "vectortile" and parts.get("path"):
            pass
        else:
            return SourceInfo("web", provider=prov, url=mask_secrets(str(url or src)))
    path = parts.get("path") or ""
    if not path and prov in FILE_PROVIDERS:
        path = src.split("|")[0]
        if path.startswith("file://"):
            from urllib.parse import unquote, urlparse

            path = unquote(urlparse(path).path)
            if re.match(r"^/[A-Za-z]:/", path):
                path = path[1:]
    if not path:
        return SourceInfo("other", provider=prov, url=mask_secrets(src))
    info = describe_path(str(path))
    info.provider = prov
    info.sublayer = str(parts.get("layerName") or "")
    return info


def share_label(layer) -> str:
    """Nguồn dữ liệu ghi vào tệp xuất để chia sẻ (Excel, báo cáo): CHỈ tên tệp (và tên lớp con) — không ghi đường dẫn
    trên máy (tên người dùng, thư mục), không ghi khóa / mật khẩu. CSDL: loại + tên CSDL; dịch vụ web: địa chỉ đã che."""
    try:
        info = layer_source(layer)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_src:share_label", _td_e)
        return ""
    kind = getattr(info, "kind", "")
    if kind in ("memory", "virtual"):
        return getattr(info, "detail", "") or kind
    if kind == "db":
        return getattr(info, "detail", "")
    if kind == "web":
        return getattr(info, "url", "")
    path = getattr(info, "path", "") or ""
    name = os.path.basename(str(path).replace("\\", "/").rstrip("/")) if path else ""
    sub = getattr(info, "sublayer", "") or ""
    if name and sub and sub != os.path.splitext(name)[0]:
        return f"{name} | {sub}"
    return name or mask_secrets(getattr(info, "url", "") or "")


def open_folder_command(path: str, platform: str | None = None, select: bool = True) -> tuple[str, list]:
    """Lệnh mở thư mục chứa path (chọn sẵn tệp nếu được). Trả (chương trình, [tham số]) cho QProcess.startDetached.

    Windows: explorer /select, "<tệp>" — "/select," là một tham số riêng để QProcess không bọc chung trong ngoặc kép
    (explorer không nhận "/select,C:\\a b\\c.shp" trong một cặp ngoặc)."""
    plat = platform or sys.platform
    p = path
    if plat.startswith("win"):
        native = p.replace("/", "\\")
        if select and os.path.splitext(native)[1]:
            return "explorer", ["/select,", native]
        return "explorer", [native]
    if plat == "darwin":
        return ("open", ["-R", p]) if select else ("open", [p])
    d = p if not os.path.splitext(p)[1] or os.path.isdir(p) else os.path.dirname(p)
    return "xdg-open", [d or "."]


def nearest_existing(path: str) -> str:
    """Thư mục gần nhất còn tồn tại (tệp đã bị xóa / ổ mạng mất kết nối)."""
    p = os.path.normpath(path)
    for _ in range(64):
        if os.path.exists(p):
            return p
        q = os.path.dirname(p)
        if not q or q == p:
            break
        p = q
    return ""


def unique_folders(infos: list, limit: int = 5) -> tuple[list, int]:
    """[(thư mục, tệp đại diện)] không trùng, tối đa limit; trả kèm số thư mục bị bỏ vì quá giới hạn."""
    seen, out = set(), []
    for i in infos:
        f = i.folder
        if not f:
            continue
        key = os.path.normcase(os.path.normpath(f))
        if key in seen:
            continue
        seen.add(key)
        out.append((f, i.path))
    return out[:limit], max(0, len(out) - limit)


def summary(info: SourceInfo) -> str:
    """Một dòng mô tả nguồn cho thanh thông báo / chú giải."""
    if info.kind in ("file", "folder"):
        s = info.path + (f" (lớp {info.sublayer})" if info.sublayer else "")
        return s + ("" if info.exists else " — KHÔNG CÒN TRÊN MÁY")
    if info.kind == "web":
        return "Nguồn mạng: " + info.url
    return info.detail or info.url or info.kind
