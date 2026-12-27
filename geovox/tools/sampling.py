"""Values read out of volumes."""

import numpy as np

from ..core import reads


def sample_volume(volume, points, interp=None):
    """Values at fractional [x, y, z] sample positions: nearest in x/y, in z as ``interp`` says.

    'linear' suits amplitudes and properties. 'nearest' suits labels: between classes 0 and 4
    lies no class 2. None: nearest for integer data, linear for floats; labels kept as floats
    need ``interp='nearest'``."""
    if interp not in (None, 'linear', 'nearest'):
        raise ValueError("interp must be 'linear', 'nearest' or None")
    if interp is None:
        dtype = np.dtype(getattr(volume, 'source_dtype', volume.dtype))
        interp = 'nearest' if dtype.kind in 'biu' else 'linear'
    pts = np.asarray(points, dtype=np.float64)
    shape = volume.shape
    i = np.clip(np.rint(pts[:, 0]).astype(int), 0, shape[0] - 1)
    j = np.clip(np.rint(pts[:, 1]).astype(int), 0, shape[1] - 1)
    z = np.clip(pts[:, 2], 0, shape[2] - 1)
    k0 = np.floor(z).astype(int)
    k1 = np.minimum(k0 + 1, shape[2] - 1)
    w = z - k0
    n = len(pts)  # both at once: the file is read once
    both = reads.points(volume, np.tile(i, 2), np.tile(j, 2), np.concatenate([k0, k1])).astype(np.float64)
    lo, hi = both[:n], both[n:]
    if interp == 'nearest':
        return np.where(w < 0.5, lo, hi)
    return np.where(w == 0, lo, lo * (1 - w) + hi * w)  # w 0: the next sample may be NaN
