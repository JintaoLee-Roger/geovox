"""Surfaces as meshes, in sample-index coordinates.

Every function returns a dict that ``Viewer.add_mesh`` (or ``SceneClient.upsert_mesh``) takes:
``viewer.add_mesh('h1', **tools.horizon(depth, volume=vol))``.
"""

import numpy as np

from ..core import reads
from ..core.optional import needs
from .sampling import sample_volume


def _grid_faces(n0, n1, valid=None):
    """Two triangles per grid cell; cells touching invalid nodes are dropped."""
    idx = np.arange(n0 * n1).reshape(n0, n1)
    a, b, c, d = idx[:-1, :-1], idx[1:, :-1], idx[:-1, 1:], idx[1:, 1:]
    faces = np.concatenate([np.stack([a, b, c], -1).reshape(-1, 3),
                            np.stack([c, b, d], -1).reshape(-1, 3)])
    if valid is not None:
        faces = faces[valid.ravel()[faces].all(axis=1)]
    return faces.astype(np.uint32)


def horizon(depth, *, volume=None, values=None, step=1, cmap=None, clim=None, color=None, interp=None):
    """Mesh of a horizon.

    depth: (n0, n1) z per (x, y) node (NaN = no pick), or (N, 3) scattered [x, y, z]
           points (triangulated in x/y; needs scipy).
    volume: color by the volume sampled on the surface (``values`` alternative); ``interp`` as
            in ``sample_volume``.
    values: per-node values, same shape as ``depth`` (or (N,)), or ``'depth'`` to
            color by z (``cmap`` 'jet' unless given).
    """
    by_depth = isinstance(values, str)
    if by_depth:
        if values != 'depth':
            raise ValueError("values must be an array or 'depth'")
        values = None
    depth = np.asarray(depth, dtype=np.float64)
    if depth.ndim == 2 and depth.shape[1] == 3 and depth.shape[0] > 3:  # scattered points
        with needs('Horizons from scattered points', then='and try again', error=ImportError):
            from scipy.spatial import Delaunay
        vertices = depth
        faces = Delaunay(vertices[:, :2]).simplices.astype(np.uint32)
        node_values = None if values is None else np.asarray(values, dtype=np.float64).ravel()
    else:
        d = depth[::step, ::step]
        n0, n1 = d.shape
        x, y = np.meshgrid(np.arange(n0) * step, np.arange(n1) * step, indexing='ij')
        valid = np.isfinite(d)
        vertices = np.stack([x, y, np.where(valid, d, 0)], -1).reshape(-1, 3)
        faces = _grid_faces(n0, n1, valid)
        node_values = None if values is None else np.asarray(values, dtype=np.float64)[::step, ::step].ravel()
    if volume is not None:
        node_values = sample_volume(volume, vertices, interp)
    elif by_depth:
        node_values = vertices[:, 2].copy()
        if clim is None:  # range of the picked (drawn) nodes only
            used = vertices[np.unique(faces), 2]
            clim = (float(used.min()), float(used.max())) if len(used) else None
    mesh = dict(vertices=vertices.astype(np.float32), faces=faces)
    if node_values is not None:
        mesh.update(values=node_values.astype(np.float32), cmap=cmap or ('jet' if by_depth else 'gray'))
        if clim is not None:
            mesh['clim'] = tuple(map(float, clim))
    elif color is not None:
        mesh['color'] = color
    return mesh


def isosurface(volume, level, *, step=1, margin=None, filter_sigma=None, color=None):
    """Geobody surface at ``level`` (e.g. 0.5 for a 0/1 label). Needs scikit-image.

    margin: value written on the six outer faces (on a copy) so bodies cut by the
            volume boundary come out closed; use a value on the outside of ``level``
            (e.g. 0 for a 0/1 label). None leaves them open.
    filter_sigma: Gaussian smoothing before contouring (needs scipy).
    """
    with needs('Isosurfaces', then='and try again', error=ImportError):
        from skimage.measure import marching_cubes
    data = np.array(volume[::step, ::step, ::step], dtype=np.float32)
    if filter_sigma is not None:
        with needs('Smoothed isosurfaces', then='and try again', error=ImportError):
            from scipy.ndimage import gaussian_filter
        data = gaussian_filter(data, filter_sigma)
    if margin is not None:
        data[[0, -1], :, :] = margin
        data[:, [0, -1], :] = margin
        data[:, :, [0, -1]] = margin
    vertices, faces, _, _ = marching_cubes(data, level)
    mesh = dict(vertices=(vertices * step).astype(np.float32), faces=faces.astype(np.uint32))
    if color is not None:
        mesh['color'] = color
    return mesh


def section(volume, path, *, z_range=None, z_step=1, cmap='gray', clim=None):
    """Vertical section through ``volume`` along a polyline of [x, y] anchors.

    Sampled once per trace (unit spacing along the path) and every ``z_step``
    samples, colored per vertex (unlit).
    """
    anchors = np.asarray(path, dtype=np.float64)
    if anchors.ndim != 2 or anchors.shape[1] != 2 or len(anchors) < 2:
        raise ValueError('path must be at least two [x, y] anchors')
    traces = [anchors[0]]
    for a, b in zip(anchors[:-1], anchors[1:]):
        n = max(1, int(np.ceil(np.hypot(*(b - a)))))
        traces.extend(a + (b - a) * t for t in np.arange(1, n + 1) / n)
    traces = np.asarray(traces)
    z0, z1 = z_range or (0, volume.shape[2] - 1)
    zs = np.arange(z0, z1 + 1, z_step)
    ix = np.clip(np.rint(traces[:, 0]).astype(int), 0, volume.shape[0] - 1)
    iy = np.clip(np.rint(traces[:, 1]).astype(int), 0, volume.shape[1] - 1)
    if isinstance(volume, np.ndarray):
        columns = np.stack([np.asarray(volume[a, b, z0:z1 + 1:z_step], dtype=np.float32) for a, b in zip(ix, iy)])
    else:
        columns = np.empty((len(ix), len(zs)), np.float32)
        for which, rows, cols, at in reads.columns(volume, ix, iy):
            columns[which] = np.asarray(volume[rows, cols, z0:z1 + 1:z_step])[at]
    n0, n1 = columns.shape
    tx = np.repeat(traces[:, 0][:, None], n1, 1)
    ty = np.repeat(traces[:, 1][:, None], n1, 1)
    tz = np.repeat(zs[None, :].astype(np.float64), n0, 0)
    vertices = np.stack([tx, ty, tz], -1).reshape(-1, 3).astype(np.float32)
    mesh = dict(vertices=vertices, faces=_grid_faces(n0, n1), values=columns.ravel(), cmap=cmap,
                lighting=False)
    if clim is not None:
        mesh['clim'] = clim
    return mesh


def tube(path, radius=1.0, *, values=None, sides=16, cmap=None, clim=None, color=None):
    """A closed pipe around a path, e.g. a well log.

    path: (n, 3) positions. radius: in samples, one number or one per position, such as a log
    scaled to 1 ... 3. values: one per position, colored by ``cmap`` / ``clim``. ``sides``: corners
    of the cross-section. Positions that repeat the one before are left out.
    """
    path = np.asarray(path, dtype=np.float64)
    if path.ndim != 2 or path.shape[1] != 3:
        raise ValueError(f'path must have shape (n, 3), got {path.shape}')
    if sides < 3:
        raise ValueError('sides must be at least 3')
    n = len(path)
    radius = np.asarray(radius, dtype=np.float64)
    if radius.shape not in ((), (n,)):
        raise ValueError(f'radius must be a number or one per position ({n}), got shape {radius.shape}')
    radius = np.broadcast_to(radius, (n,))
    if not np.isfinite(path).all() or not np.isfinite(radius).all() or (radius < 0).any():
        raise ValueError('path and radius must be finite and the radius not negative; '
                         'fill or cut out positions without a value first')
    if values is not None:
        values = np.asarray(values, dtype=np.float64).ravel()
        if len(values) != n:
            raise ValueError(f'values must be one per position ({n}), got {len(values)}')
    keep = np.r_[True, (np.diff(path, axis=0) != 0).any(axis=1)] if n else np.zeros(0, bool)
    path, radius = path[keep], radius[keep]
    n = len(path)
    if n < 2:
        raise ValueError('path must have at least two different positions')

    # directions, and across each a normal turned as little as possible from the one before
    steps = np.diff(path, axis=0)
    steps /= np.linalg.norm(steps, axis=1, keepdims=True)
    along = np.concatenate([steps[:1], steps[:-1] + steps[1:], steps[-1:]])
    length = np.linalg.norm(along, axis=1, keepdims=True)
    along = np.where(length > 1e-6, along / np.maximum(length, 1e-6), np.concatenate([steps, steps[-1:]]))
    normal = np.empty_like(path)
    last = np.eye(3)[np.abs(along[0]).argmin()]
    for i, t in enumerate(along):
        across = last - t * (last @ t)
        size = np.linalg.norm(across)
        if size < 1e-6:  # a right-angled bend into the old normal: any other one
            across = np.cross(t, np.eye(3)[np.abs(t).argmin()])
            size = np.linalg.norm(across)
        normal[i] = last = across / size
    side = np.cross(along, normal)

    angle = np.arange(sides) * 2 * np.pi / sides
    rings = path[:, None] + radius[:, None, None] * (np.cos(angle)[None, :, None] * normal[:, None]
                                                     + np.sin(angle)[None, :, None] * side[:, None])
    k = np.arange(sides)
    a = (np.arange(n - 1)[:, None] * sides + k).ravel()
    b = (np.arange(n - 1)[:, None] * sides + (k + 1) % sides).ravel()
    fan = np.stack([np.zeros(sides - 2, int), k[1:-1], k[2:]], -1)  # ends: own corners, so their edge stays sharp
    faces = np.concatenate([np.stack([a, b, a + sides], -1), np.stack([b, b + sides, a + sides], -1),
                            n * sides + fan[:, ::-1], (n + 1) * sides + fan])
    mesh = dict(vertices=np.concatenate([rings, rings[:1], rings[-1:]]).reshape(-1, 3).astype(np.float32),
                faces=faces.astype(np.uint32))
    if values is not None:
        values = values[keep]
        mesh.update(values=np.repeat(np.r_[values, values[0], values[-1]], sides).astype(np.float32), cmap=cmap or 'jet')
        if clim is not None:
            mesh['clim'] = tuple(map(float, clim))
    elif color is not None:
        mesh['color'] = color
    return mesh
