"""seisvol containers (.slmdb, .szarr, .snpy) as volume sources.

A layer is addressed as a path: ``survey.slmdb/rgt/v1``; ``survey.slmdb`` alone is its default
layer. seisvol is imported only when such a path is used.
"""

import itertools
import os
from pathlib import Path

import numpy as np

from ..core.grid import OnGrid, on_grid
from ..core.optional import needs

SUFFIXES = ('.slmdb', '.szarr', '.snpy')


def split(path):
    """``(container, layer or None)`` of a path, or None when it is not in a seisvol container."""
    path = Path(path)
    for root in (path, *path.parents):
        if root.suffix.lower() in SUFFIXES and root.is_dir():
            return root, path.relative_to(root).as_posix() if path != root else None
    return None


def _open(root):
    with needs(f'{root.suffix} files'):
        import seisvol
        if root.suffix.lower() == '.slmdb':  # seisvol imports them only when it reads
            import lmdb  # noqa: F401
            import numcodecs  # noqa: F401
        return seisvol.open(root)


def layers(root):
    """Names of a container's volume layers ([] for a container that is a single volume)."""
    opened = _open(root)
    if not hasattr(opened, 'layers'):
        opened.close()
        return []
    return [name for name, entry in opened.layers.items() if entry['type'] == 'volume']


def open_layer(root, name=None):
    opened = _open(root)
    if not hasattr(opened, 'layers'):
        if name is not None:
            opened.close()
            raise ValueError(f'{root.name} has no layers; it is one volume')
        return SeisvolLayer(opened, root.name)
    name = name or opened.default_layer
    if name not in opened:
        raise ValueError(f'{root.name} has no layer {name!r}; layers are {", ".join(opened.layer_names)}')
    volume = opened[name]
    reference = volume.attrs.get('reference') or {}
    base = None
    if reference.get('layer') in opened.layer_names and reference['layer'] != name:
        with opened[reference['layer']] as other:
            base = dict(shape=other.shape, attrs=dict(other.attrs))
    return SeisvolLayer(volume, name if len(opened.layer_names) > 1 else root.name, base)


class SeisvolLayer:
    """Decoded values of a seisvol layer, read like an array.

    Strided reads (previews) come from the stored LOD that is fine enough. ``on_grid`` gives
    the layer on the grid of the layer its ``reference`` names, see ``core.grid``.
    """

    def __init__(self, volume, title, reference=None):
        self.volume, self.title, self.reference = volume, title, reference
        self.shape = tuple(volume.shape)
        self.dtype = np.dtype(volume.dtype)
        self.kind = volume.attrs.get('kind')  # 'seismic', 'rgt', ...
        self._levels = {f: volume.level_array(f).shape if f else volume.shape for f in volume.levels}

    @property
    def _place(self):
        place = (self.volume.attrs.get('reference') or {}) if self.reference is not None else {}
        return place.get('origin') or (0, 0, 0), place.get('step') or (1, 1, 1)

    def on_grid(self, shape):
        """This layer on a volume of ``shape``: itself, or placed on its reference grid."""
        if self.reference is None or tuple(self.reference['shape']) != tuple(shape):
            return self
        return on_grid(self, shape, *self._place)

    @property
    def coordinates(self):
        """Axes in survey coordinates (inline, crossline, time) for ``Viewer(coordinates=...)``,
        or None when the container does not hold them."""
        attrs, origin, step = self.volume.attrs, (0, 0, 0), (1, 1, 1)
        if 'iline_start' not in attrs and self.reference is not None:
            attrs = self.reference['attrs']
            origin, step = self._place
        if 'iline_start' not in attrs or len(self.shape) != 3:
            return None
        axes = [('Inline', '', attrs['iline_start'], attrs.get('iline_step')),
                ('Crossline', '', attrs.get('xline_start', 0), attrs.get('xline_step')),
                ('Time' if attrs.get('sample_unit') in ('ms', 's') else 'Sample', attrs.get('sample_unit') or '',
                 attrs.get('sample_start', 0), attrs.get('sample_interval'))]
        return [dict(name=name, unit=unit, origin=float(start) + o * float(inc or 1), step=s * float(inc or 1))
                for (name, unit, start, inc), o, s in zip(axes, origin, step)]

    @property
    def chunks(self):
        """Blocks to read at once: a chunk of the coarsest level, in full-resolution samples."""
        return tuple(c * max(1, *self._levels) for c in self.volume.chunks)

    def probe(self):
        """Some full-resolution values: the LOD of previews is averaged, its range is too small."""
        if len(self._levels) == 1 or self.volume.ndim != 3:
            return None
        # whole traces of 3 x 3 chunk columns: few chunks to decompress
        (ni, nj), (ci, cj) = self.volume.shape[:2], self.volume.chunks[:2]
        at = {(i * ni // 4 // ci * ci, j * nj // 4 // cj * cj) for i, j in itertools.product((1, 2, 3), repeat=2)}
        return np.concatenate([np.asarray(self.volume[i:i + ci:4, j:j + cj:4]).ravel() for i, j in sorted(at)])

    def __getitem__(self, key):
        return OnGrid(self, self.shape)[key]

    def read_at(self, at, stride):
        """The values at three index arrays, from the coarsest level not coarser than ``stride``."""
        level = max((f for f in self._levels if f <= stride), default=0)
        region, pick = [], []
        for a, n, m in zip(at, self.volume.shape, self._levels[level]):
            factor = level if level and m != n else 1  # axes the LOD keeps are read as they are
            a = np.minimum(a // factor, m - 1)
            steps = np.diff(a)
            step = int(steps[0]) if len(steps) and steps[0] > 0 and (steps == steps[0]).all() else 1
            # in full-resolution indices; read_region scales them to the level
            region.append(slice(int(a[0]) * factor, (int(a[-1]) + 1) * factor, step * factor))
            pick.append((a - a[0]) // step)
        block = np.asarray(self.volume.read_region(tuple(region), level=level))
        for axis, p in enumerate(pick):
            if len(p) != block.shape[axis] or (p != np.arange(len(p))).any():
                block = np.take(block, p, axis=axis)
        return block


def is_container(path):
    """A path that names several volumes, not one."""
    found = split(path)
    return found is not None and found[1] is None and len(layers(found[0])) > 1


def names_below(root, prefix):
    """The layers below ``prefix`` ('' or 'rgt') as names relative to it."""
    prefix = prefix and prefix + '/'
    return [name[len(prefix):] for name in layers(root) if name.startswith(prefix)]


def folder_of(path):
    """The folder to look in next to an opened file: the container when it holds several layers."""
    found = split(path)
    if found is None:
        return Path(path).parent
    return found[0] if is_container(found[0]) else Path(os.path.dirname(found[0]))
