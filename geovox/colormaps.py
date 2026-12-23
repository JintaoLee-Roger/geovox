"""Colormaps as 256-entry RGBA uint8 LUTs (sent to the browser, applied in shader).

A colormap can be given as
* a name: a bundled geoscience colormap (Petrel, stratum, od_seismic1, ...: ``names()``)
  or any matplotlib colormap;
* a matplotlib ``Colormap`` object;
* an array of colors, shape (n, 3) or (n, 4), floats in [0, 1] or uint8;
* a list of matplotlib color specs, resampled to 256 entries.

Non-name colormaps are registered under a content-derived name (see ``register``).
The LUT alpha channel is honoured for overlay layers and geometry, so
transparency rules (``with_alpha``), discrete classes (``discrete``) and
contour-like bands (``lines``) are just LUTs.

LUT entry ``i`` shows the value ``clim[0] + i / 255 * (clim[1] - clim[0])``.
"""

import hashlib
from functools import lru_cache
from pathlib import Path

import numpy as np

PRESETS = ['gray', 'seismic', 'Petrel', 'bwp', 'jet', 'stratum', 'Faults', 'viridis']

_BUNDLED = Path(__file__).parent / 'cmaps_bundled.npz'
_custom = {}


@lru_cache(maxsize=1)
def _bundled():
    with np.load(_BUNDLED) as z:
        return {k: z[k] for k in z.files}


def names():
    """The names of the colormaps that come with geovox; every matplotlib name works too."""
    return sorted(_bundled(), key=str.lower)


def lut(name, n=256) -> np.ndarray:
    """(256, 4) uint8 RGBA for a name, Colormap, color array or color list."""
    if not isinstance(name, str):
        return _to_lut(name)
    if name in _custom:
        return _custom[name]
    if name in _bundled():
        return np.ascontiguousarray(_bundled()[name])
    import matplotlib
    cmap = matplotlib.colormaps[name]
    rgba = np.asarray(cmap(np.linspace(0, 1, n)), dtype=np.float64)
    return np.ascontiguousarray(np.round(np.clip(rgba, 0, 1) * 255).astype(np.uint8))


def _to_lut(cmap):
    if hasattr(cmap, 'N') and callable(cmap):  # matplotlib Colormap
        rgba = np.asarray(cmap(np.linspace(0, 1, 256)), dtype=np.float64)
        return np.ascontiguousarray(np.round(np.clip(rgba, 0, 1) * 255).astype(np.uint8))
    if isinstance(cmap, (list, tuple)) and any(isinstance(c, str) for c in cmap):
        from matplotlib.colors import to_rgba
        cmap = np.array([to_rgba(c) for c in cmap])
    arr = np.asarray(cmap)
    if arr.ndim != 2 or arr.shape[1] not in (3, 4) or len(arr) < 2:
        raise ValueError('a colormap array must have shape (n, 3) or (n, 4) with n >= 2')
    arr = arr.astype(np.float64) / (255.0 if arr.dtype.kind in 'iu' else 1.0)
    if arr.shape[1] == 3:
        arr = np.c_[arr, np.ones(len(arr))]
    if len(arr) != 256:  # nearest resampling keeps discrete classes crisp
        arr = arr[np.round(np.linspace(0, len(arr) - 1, 256)).astype(int)]
    return np.ascontiguousarray(np.round(np.clip(arr, 0, 1) * 255).astype(np.uint8))


def register(cmap, name=None):
    """Make any colormap addressable by name (for layers, geometry and /cmap/)."""
    if isinstance(cmap, str):
        lut(cmap)  # validate
        return cmap
    table = _to_lut(cmap)
    name = name or 'custom-' + hashlib.sha1(table.tobytes()).hexdigest()[:10]
    _custom[name] = table
    return name


def resolve(cmap):
    """Name(s) for a layer cmap: a single colormap, or a dict of 'x'/'y'/'z' colormaps."""
    if isinstance(cmap, dict):
        if not cmap or set(cmap) - {'x', 'y', 'z'}:
            raise ValueError("a per-axis cmap maps 'x', 'y' and/or 'z' to colormaps")
        return {axis: register(value) for axis, value in cmap.items()}
    return register(cmap)


# ----------------------------------------------------------------- helpers
def _positions(clim):
    lo, hi = map(float, clim)
    return lo + np.arange(256) / 255.0 * (hi - lo)


def discrete(values, colors, clim=None):
    """LUT that shows each class value in its own color (use with interp='nearest').

    ``clim`` defaults to (min(values), max(values)); pass the same clim to the layer.
    Each LUT entry takes the color of the nearest class value.
    """
    from matplotlib.colors import to_rgba
    values = np.asarray(values, dtype=np.float64)
    if len(values) != len(colors) or not len(values):
        raise ValueError('give one color per class value')
    clim = (values.min(), values.max()) if clim is None else clim
    if clim[1] <= clim[0]:
        clim = (clim[0], clim[0] + 1)
    nearest = np.abs(_positions(clim)[:, None] - values[None, :]).argmin(axis=1)
    rgba = np.array([to_rgba(c) for c in colors])[nearest]
    return _to_lut(rgba)


def with_alpha(cmap, alpha=1.0, *, hide=None, clim=None):
    """Copy of a colormap with opacity ``alpha`` and hidden (fully transparent) entries.

    hide: None, 'min' (lowest entry), 'max' (highest entry), or class values to hide,
    which need the layer's ``clim``. Values outside clim clamp to the end entries,
    so ``hide='max'`` with ``clim=(lo, 120)`` hides everything above 120.
    """
    table = lut(cmap).copy()
    table[:, 3] = np.round(table[:, 3] * float(alpha)).astype(np.uint8)
    if isinstance(hide, str):
        if hide not in ('min', 'max'):
            raise ValueError("hide must be 'min', 'max' or a list of values")
        table[0 if hide == 'min' else -1, 3] = 0
    elif hide is not None:
        if clim is None:
            raise ValueError('hiding values needs the clim used by the layer')
        pos = _positions(clim)
        step = abs(pos[1] - pos[0])
        for value in np.atleast_1d(hide):
            table[np.abs(pos - float(value)) <= step, 3] = 0
    return table


def lines(n_lines=28, cmap='jet', width=1):
    """Sparse opaque bands on a transparent LUT, e.g. RGT shown as horizon lines."""
    table = lut(cmap).copy()
    out = np.zeros_like(table)
    centers = np.round(np.linspace(0, 255, n_lines + 2)[1:-1]).astype(int)
    for c in centers:
        out[max(0, c - width + 1):c + width] = table[c]
        out[max(0, c - width + 1):c + width, 3] = 255
    return out


def blend(*layers):
    """Per-vertex RGBA (n, 4) from layers composited bottom to top.

    Each layer is ``(values, cmap, clim)`` or ``(values, cmap, clim, alpha)``; the
    LUT alpha (e.g. ``with_alpha(..., hide='min')``) is honoured.
    Pass the result as ``colors=`` to ``add_mesh``.
    """
    out = None
    for layer in layers:
        values, cmap, clim, alpha = (*layer, 1.0) if len(layer) == 3 else layer
        values = np.asarray(values, dtype=np.float64).ravel()
        table = lut(cmap).astype(np.float64) / 255
        t = np.clip((np.nan_to_num(values) - clim[0]) / max(clim[1] - clim[0], 1e-20), 0, 1)
        rgba = table[np.round(t * 255).astype(int)]
        a = rgba[:, 3:4] * float(alpha)
        a[~np.isfinite(values)] = 0
        if out is None:
            out = np.zeros((len(values), 4))
        # "over" compositing with non-premultiplied colors
        alpha_out = a + out[:, 3:4] * (1 - a)
        out[:, :3] = (rgba[:, :3] * a + out[:, :3] * out[:, 3:4] * (1 - a)) / np.maximum(alpha_out, 1e-12)
        out[:, 3:4] = alpha_out
    return out.astype(np.float32)
