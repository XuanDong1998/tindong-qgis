# Forest and Parcel Toolkit — QGIS plugin
# Copyright (C) 2025-2026 Tín Đông
# This program is free software; you can redistribute it and/or modify it under the terms of the GNU General Public
# License as published by the Free Software Foundation; either version 2 of the License, or (at your option) any
# later version. This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without
# even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU General Public License
# (file LICENSE) for more details.


def classFactory(iface):  # noqa: N802 (name required by QGIS)
    from .plugin import TinDongPlugin

    return TinDongPlugin(iface)
