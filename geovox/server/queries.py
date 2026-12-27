"""Questions about the data, answered from its source without a page: ``sample``, ``stats``.

Which values count:

* ``sample`` and ``stats`` of a region or a whole volume: the source data. What ``update_slice``
  put in place of a slice is a picture shown there for now, no data, and does not count.
* ``stats`` of one slice (axis and index): what that slice shows, so with ``update_slice`` its array.

Statistics are computed here, from every sample, and not in a page: a page holds decimated or
rounded values, fit for colors and a readout under the pointer only. The one exception is a whole
volume above ``MAX_WHOLE_SAMPLES`` when nobody asked for ``exact``: its preview is summarized,
and the result says so (``complete=False``).

Everything is read a block at a time in the turns of the file (``core.reads``), behind the slices the
pages wait for: a question about a large file never holds up a drag. The functions run in a thread.
"""

import math

import numpy as np

from ..core import reads
from ..core.region import nearest, ranges
from .live import find_layer

MAX_POINTS = 4096
MAX_SAMPLES = 64 * 2**20         # of a region, unless ``exact`` is asked for; up to here percentiles are exact
MAX_WHOLE_SAMPLES = 256 * 2**20  # of a whole volume
BLOCK_SAMPLES = 16 * 2**20       # held at a time
PERCENTILES = (0.5, 1, 5, 25, 50, 75, 95, 99, 99.5)
MAX_LABELS = 256


def number(value):
    """JSON-safe scalar: ints stay ints, NaN/inf become None."""
    if isinstance(value, (np.integer, int, bool, np.bool_)):
        return int(value)
    value = float(value)
    if not math.isfinite(value):
        return None
    return int(value) if value.is_integer() and abs(value) < 2**53 else value


def region_of(box):
    return {axis: [int(lo), int(hi)] for axis, (lo, hi) in zip('xyz', box)}


def _bounds(viewer):
    return ', '.join(f'{c["name"]} 0..{n - 1}' for c, n in zip(viewer.coordinates, viewer.shape))


def _layers(viewer, names):
    """Volume layers by name (None: all of them)."""
    if not viewer.layers:
        raise ValueError(f'{viewer.name} has no volume, only points and meshes')
    if names is None:
        return list(viewer.layers)
    if isinstance(names, str):
        names = [names]
    if not isinstance(names, list) or not all(isinstance(k, str) for k in names):
        raise ValueError('layers are referenced by name; layers are ' + ', '.join(l.name for l in viewer.layers))
    return [find_layer(viewer, key) for key in names]


# ------------------------------------------------------------------ values at points
def sample(viewer, points, *, layers=None, space='index', shown_on=None):
    """``[{index, coordinate, values: {layer: value}}, ...]`` at the samples nearest to ``points``.
    ``shown_on``: the axis of a slice through them; values are then what that slice shows."""
    pts = np.asarray(points, dtype=np.float64)
    if pts.ndim == 1:
        pts = pts[None]
    if pts.ndim != 2 or pts.shape[1] != 3 or not len(pts) or len(pts) > MAX_POINTS:
        raise ValueError(f'points must be 1–{MAX_POINTS} positions of [x, y, z]')
    if not np.isfinite(pts).all():
        raise ValueError('points must be finite')
    if space == 'coordinate':
        pts = (pts - [c['origin'] for c in viewer.coordinates]) / [c['step'] for c in viewer.coordinates]
    elif space != 'index':
        raise ValueError("space must be 'index' or 'coordinate'")
    idx = nearest(pts)
    chosen = _layers(viewer, layers)
    outside = ~np.all((idx >= 0) & (idx < np.array(viewer.shape)), axis=1)
    if outside.any():
        raise ValueError(f'point {pts[np.argmax(outside)].tolist()} is outside the volume ({_bounds(viewer)})')
    rows = [dict(index=p.tolist(), coordinate=[c['origin'] + int(i) * c['step'] for i, c in zip(p, viewer.coordinates)],
                 values={}) for p in idx]
    for layer in chosen:
        values = reads.points(layer.data, *idx.T, urgency=lambda: (reads.ASKED,))
        for p, value, row in zip(idx, values, rows):
            written = None if shown_on is None else viewer.overrides.get((layer.name, shown_on, int(p[shown_on])))
            if written is not None:
                value = written[tuple(int(i) for a, i in enumerate(p) if a != shown_on)]
            row['values'][layer.name] = ([int(c) for c in np.ravel(value)] if layer.encoding == 'rgba'
                                         else number(value))  # RGB(A) layers: [r, g, b, a]
    return rows


# ------------------------------------------------------------------ statistics
def stats(viewer, *, layers=None, axis=None, index=None, region=None, exact=False):
    """``(selection, [summary of each layer])`` of a slice, a box or (without either) the whole
    volume. ``exact``: read everything, whatever the size."""
    chosen = _layers(viewer, layers)
    box = [(0, n) for n in viewer.shape]
    if axis is not None:
        axis = 'xyz'.find(axis) if isinstance(axis, str) else int(axis)
        if axis not in (0, 1, 2) or index is None or not 0 <= int(index) < viewer.shape[axis]:
            raise ValueError(f'axis must be 0–2 (or x/y/z) with an index inside ({_bounds(viewer)})')
        index = int(index)
        box[axis] = (index, index + 1)
    if region is not None:
        if axis is not None:
            raise ValueError('give either axis/index or region')
        for a, (lo, hi) in ranges(region).items():
            if not 0 <= lo < hi <= viewer.shape[a]:
                raise ValueError(f'region bounds are [start, stop) inside ({_bounds(viewer)})')
            box[a] = lo, hi
    size = math.prod(hi - lo for lo, hi in box)
    whole_volume = axis is None and region is None
    if size > MAX_SAMPLES and not exact and not whole_volume:
        raise ValueError(f'region has {size} samples; above {MAX_SAMPLES} pass exact=true '
                         '(reads all of them, block by block)')
    from_preview = whole_volume and size > MAX_WHOLE_SAMPLES and not exact
    selection = dict(axis=axis, index=index, region=None if region is None else {k: list(v) for k, v in region.items()})
    if from_preview:
        return selection, [_of_preview(viewer, layer, size) for layer in chosen]
    return selection, [_of_box(viewer, layer, box, axis, index) for layer in chosen]


def _of_box(viewer, layer, box, axis, index):
    size = math.prod(hi - lo for lo, hi in box)
    summary = _Summary(layer.encoding == 'rgba', size)
    written = None if axis is None else viewer.overrides.get((layer.name, axis, index))
    if written is not None:
        summary.add(written)
    else:
        # someone waits for the answer, but not as they wait for a large file to be read through
        urgency = (reads.ASKED,) if size <= MAX_SAMPLES else (reads.SCAN,)
        for part in reads.Scan(layer.data, box, BLOCK_SAMPLES).parts(lambda: urgency):
            summary.add(part)
    source = 'exact' if written is None else 'exact, of the array given to update_slice'
    return dict(layer=layer.name, source=source, complete=True, **summary.result())


def _of_preview(viewer, layer, size):
    """The decimated preview already in memory (with ``Viewer(clip=...)``: of that region)."""
    values = layer.preview_values()
    summary = _Summary(layer.encoding == 'rgba', values.size)
    summary.add(values)
    found, stride = summary.result(), viewer._stride
    # counts of the looked at samples only: not under the names of real counts
    found.update({f'sampled_{k}': found.pop(k) for k in ('labels', 'label_count') if k in found})
    return dict(layer=layer.name, source=f'preview, every {stride} samples', complete=False, **found,
                region=region_of(layer._pbox), stride=stride,
                note=f'{size} samples: only one in {stride} along each axis was looked at, so thin or rare features '
                     '(a fault one sample wide) can be missing. Do not conclude from this that something is absent: '
                     'use exact=true (reads the whole layer), a region or a slice')


class _Summary:
    """Range, mean, percentiles and labels of the values given part by part. All of it is exact but
    the percentiles of more than ``MAX_SAMPLES`` values, which come from a part of them."""

    def __init__(self, rgba, size):
        self.rgba = rgba
        self.every = 1 if size <= MAX_SAMPLES else math.ceil(size / (MAX_SAMPLES // 4))
        self.count = self.valid = 0
        self.low, self.high = [], []
        self.mean = self.squares = 0.0  # squares: summed distances from the mean
        self.kept, self.labels = [], {}

    def add(self, part):
        flat = np.asarray(part).reshape(-1, 4) if self.rgba else np.asarray(part).ravel()
        self.count += len(flat)
        if flat.dtype.kind == 'b':
            flat = flat.view(np.uint8)
        if flat.dtype.kind == 'f':
            finite = np.isfinite(flat)
            flat = flat if finite.all() else flat[finite]
        n = len(flat)
        if not n:
            return
        self.low.append(flat.min(axis=0))
        self.high.append(flat.max(axis=0))
        mean, squares = flat.mean(axis=0, dtype=np.float64), flat.var(axis=0, dtype=np.float64) * n
        away, both = mean - self.mean, self.valid + n
        self.squares = self.squares + squares + away ** 2 * (self.valid * n / both)
        self.mean = self.mean + away * n / both
        self.valid = both
        if self.rgba:
            return
        every = self.every
        while every > 1 and math.gcd(every, n) > 1:  # else always the same depths of the traces
            every += 1
        self.kept.append(flat if every == 1 else flat[::every].copy())
        if self.labels is not None:
            self._count_labels(flat)

    def _count_labels(self, values):
        """Count integer values as labels, up to ``MAX_LABELS`` of them; else there are none (None)."""
        if values.dtype.kind == 'f' and not np.array_equal(values, np.rint(values)):
            self.labels = None
            return
        low, high = values.min().item(), values.max().item()
        if high - low < 2 ** 16:  # far faster than sorting
            offsets = values - low if values.dtype.kind == 'u' else values.astype(np.int64) - int(low)
            counts = np.bincount(offsets.astype(np.intp))
            new = {low + int(k): int(counts[k]) for k in np.flatnonzero(counts)}
        else:
            found, counts = np.unique(values, return_counts=True)
            new = {v.item(): int(n) for v, n in zip(found[:MAX_LABELS + 1], counts)}
        for value, n in new.items():
            self.labels[value] = self.labels.get(value, 0) + n
        if len(self.labels) > MAX_LABELS:
            self.labels = None

    def result(self):
        if self.rgba:  # colors: per-channel ranges, no clim or labels
            low, high = np.min(self.low, axis=0), np.max(self.high, axis=0)
            return dict(count=self.count, kind='rgba', channels={
                c: dict(min=int(low[i]), max=int(high[i]), mean=float(self.mean[i])) for i, c in enumerate('rgba')})
        out = dict(count=self.count, invalid=self.count - self.valid)
        if not self.valid:
            return out
        percent = np.percentile(np.concatenate(self.kept).astype(np.float64), PERCENTILES)
        out.update(min=number(min(self.low)), max=number(max(self.high)), mean=number(self.mean),
                   std=number((self.squares / self.valid) ** 0.5),
                   percentiles={str(p): number(v) for p, v in zip(PERCENTILES, percent)},
                   suggested_clim=[number(percent[1]), number(percent[-2])])
        if self.every > 1:
            out['percentiles_source'] = f'about one in {self.every} samples, spread over all that was read'
        if self.labels:
            order = sorted(self.labels, key=self.labels.get, reverse=True)
            out.update(labels=[dict(value=number(v), count=self.labels[v]) for v in order[:32]],
                       label_count=len(self.labels))
        return out
