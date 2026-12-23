"""Values read out of volumes."""

import numpy as np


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
    if isinstance(volume, np.ndarray):  # includes memmap: vectorized gather
        lo, hi = volume[i, j, k0], volume[i, j, k1]
    else:  # other array-likes (zarr, lazy sources): one column per (x, y) node
        cols = {key: np.asarray(volume[key[0], key[1], :]) for key in set(zip(i.tolist(), j.tolist()))}
        lo = np.array([cols[a, b][c] for a, b, c in zip(i, j, k0)])
        hi = np.array([cols[a, b][c] for a, b, c in zip(i, j, k1)])
    lo, hi = lo.astype(np.float64), hi.astype(np.float64)
    if interp == 'nearest':
        return np.where(w < 0.5, lo, hi)
    return np.where(w == 0, lo, lo * (1 - w) + hi * w)  # w 0: the next sample may be NaN
