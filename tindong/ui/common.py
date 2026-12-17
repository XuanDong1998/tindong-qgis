"""Small helpers shared by dialogs: area measurement by the plugin's common policy, progress of background tasks."""
from __future__ import annotations

from qgis.PyQt import sip

from ..core import area as AR


def distance_area(layer):
    """Area measurer by the plugin's common policy (core/area.py): planar on metric Transverse Mercator systems,
    ellipsoidal on the others. Returns an object with .measureArea(g) (m²), .ha(g), .text()."""
    return AR.for_layer(layer)


def bind_progress(task, bar, alive=None, after=None):
    """Connect the progress of a background task to a progress bar — safe when the dialog / dock is already closed.
    alive(): extra condition (e.g. the task is still the current one); after(): extra work after setting the value."""
    def _set(p, bar=bar):
        try:
            if alive is not None and not alive():
                return
            if sip.isdeleted(bar):
                return
            bar.setValue(int(p))
            if after is not None:
                after()
        except RuntimeError:
            pass
    task.progressChanged.connect(_set)
    return _set
