"""Two helpers of the full build's snapshot archive that the statistics workbook uses (same code)."""
from __future__ import annotations

import datetime as dt

from . import area as AR
from .log import note as _log_note


def _jsonable(v):
    if v is None or isinstance(v, (str, int, float, bool)):
        if isinstance(v, float) and v != v:
            return None
        return v
    try:
        from qgis.PyQt.QtCore import QDate, QDateTime, QTime

        if isinstance(v, QDate):
            return v.toString("yyyy-MM-dd") if v.isValid() else None
        if isinstance(v, QDateTime):
            return v.toString("yyyy-MM-ddTHH:mm:ss") if v.isValid() else None
        if isinstance(v, QTime):
            return v.toString("HH:mm:ss") if v.isValid() else None
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core._archive_bits:_jsonable", _td_e)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    s = str(v)
    return None if s == "NULL" else s


def area_ha_of(g, crs, tctx=None) -> float:
    """Area in ha by the common policy (core/area.py)."""
    return AR.Calc(crs, tctx).ha(g)
