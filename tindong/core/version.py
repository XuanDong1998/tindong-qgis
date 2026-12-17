"""Plugin version, read from metadata.txt."""
from __future__ import annotations

import os
import re

_VER = None


def plugin_version() -> str:
    global _VER
    if _VER is None:
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "metadata.txt")
        try:
            with open(path, encoding="utf-8") as fh:
                m = re.search(r"^version\s*=\s*(\S+)", fh.read(), re.M)
            _VER = m.group(1) if m else "?"
        except OSError:
            _VER = "?"
    return _VER
