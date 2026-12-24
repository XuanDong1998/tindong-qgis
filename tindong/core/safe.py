"""Text and paths that come from opened data (attribute values, layer names, field names, file paths) are not trusted:
they must not turn into HTML in a label or tooltip, into a formula in a spreadsheet, or into a network connection."""
from __future__ import annotations

import html
import ntpath
import re

_NUM = re.compile(r"[+-]?(\d+([.,]\d+)*|[.,]\d+)([eE][+-]?\d+)?%?$")
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]+://")


def esc(x) -> str:
    """Data put inside a text that holds HTML tags (<b>…</b>)."""
    return html.escape("" if x is None else str(x), quote=True)


def tip(text) -> str:
    """Plain text for a tooltip: Qt draws a tooltip as HTML when it finds a tag in it. Text without “<” is returned
    unchanged, so catalog texts are still found and translated."""
    t = "" if text is None else str(text)
    if "<" not in t:
        return t
    return "<qt>" + html.escape(t, quote=True).replace("\n", "<br>") + "</qt>"


def cell(v):
    """Value for a CSV file or tab-separated clipboard text: a text that a spreadsheet would run as a formula gets a
    leading apostrophe. Numbers (also written as text: -12,5) and other types stay as they are."""
    if not isinstance(v, str) or not v:
        return v
    s = v.lstrip(" \t\r\n\u00a0")
    if s[:1] in ("=", "+", "-", "@", "＝", "＋", "－", "＠") and not _NUM.match(s.strip()):
        return "'" + v
    return v


def remote_host(path) -> str:
    """Name of the computer a path points to, "" for a path on this machine (drive letters, mapped drives, /…).
    Understands \\\\server\\share, //server/share, \\\\?\\UNC\\server\\share, file://server/share, http(s)://…, GDAL
    /vsi…/ addresses that hold one of these."""
    p = ("" if path is None else str(path)).strip().strip('"')
    if not p:
        return ""
    low = p.lower()
    if low.startswith("/vsi"):
        m = re.search(r"([a-z][a-z0-9+.\-]+)://([^/\\?#]+)", low)
        if m:
            return m.group(2)
        return "/".join(low.split("/")[:3]) if re.match(r"/vsi(s3|gs|az|adls|oss|swift|hdfs|webhdfs|curl)", low) else ""
    if low.startswith("file:"):
        rest = re.sub(r"^file:", "", p, flags=re.I).replace("\\", "/")
        if rest.startswith("//") and not rest.startswith("///"):
            host = rest[2:].split("/")[0]
            return "" if host.lower() in ("", "localhost") else host
        rest = re.sub(r"^/+", "/", rest) if not rest.startswith("////") else "//" + rest.lstrip("/")
        return remote_host(rest) if rest.startswith("//") else ""
    m = _URL.match(p)
    if m:
        return re.split(r"[/\\?#]", p[m.end():])[0] or p
    q = p.replace("/", "\\")
    if q.startswith("\\??\\"):                   # kernel spelling of \\?\
        q = "\\\\?\\" + q[4:]
    if q.startswith("\\\\"):
        body = q.lstrip("\\")
        if q[2:4] in ("?\\", ".\\"):
            body = q[4:]
            if not body.lower().startswith("unc\\"):
                # \\?\C:\… and \\?\Volume{…}: this machine; anything else (GLOBALROOT\Device\Mup\server…) may leave it
                return "" if re.match(r"(?i)[a-z]:|volume\{", body) else body.split("\\")[0]
            body = body[4:]
        return body.split("\\")[0]
    return ""


def ext_of(path) -> str:
    """Extension the operating system goes by, lower case with the dot — also for names like “.bat” (os.path.splitext
    finds none there) and with the trailing dots and spaces Windows ignores."""
    name = ntpath.basename(str(path or "").replace("/", "\\")).rstrip(". ")
    i = name.rfind(".")
    return name[i:].lower() if i >= 0 else ""
