"""The region of a volume that is shown and read: the clip box (``update_scene(clip=...)``).

Boxes are ``[(start, stop)] * 3`` in source sample indices, half-open.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

PREVIEW_TARGET = 160  # max preview size along any axis
RENDER_SAMPLES = 2 ** 35  # of volume rendering, a byte each on the graphics card


@dataclass
class Slice:
    """A plane shown: ``index`` along ``axis`` (0, 1, 2). Named by ``id`` in patches and commands."""
    id: str
    axis: int
    index: int
    visible: bool = True


def nearest(position):
    """The sample nearest to a fractional index. Halves go up, as Math.round does in the pages:
    ``round`` and ``np.rint`` take them to the even neighbor, so the two sides would name different samples."""
    out = np.floor(np.asarray(position, dtype=np.float64) + 0.5).astype(np.int64)
    return out if out.ndim else int(out)


def region_box(clip, shape):
    """Samples kept by ``clip`` (its box when enabled; planes are not counted): the whole
    volume when there is none. Never empty."""
    box = [(0, int(n)) for n in shape]
    if not clip or not clip.get('enabled'):
        return box
    for a, name in enumerate('xyz'):
        kept = clip.get(name)
        if kept is None:
            continue
        n = int(shape[a])
        first, last = 0 if kept[0] is None else kept[0], n - 1 if kept[1] is None else kept[1]
        lo = min(max(math.ceil(first), 0), n - 1)
        hi = max(min(math.floor(last) + 1, n), lo + 1)  # sample i is kept when first <= i <= last
        box[a] = (lo, hi)
    return box


def ranges(region):
    """``{'x': [start, stop], ...}`` as given by a caller, checked: ``{axis number: (start, stop)}``."""
    how = "region must be like {'x': [start, stop], 'z': [start, stop]}"
    if region is None:
        return {}
    if not isinstance(region, Mapping):
        raise ValueError(f'{how}, not a {type(region).__name__}')
    out = {}
    for key, bounds in region.items():
        axis = 'xyz'.find(key) if isinstance(key, str) and len(key) == 1 else key
        if axis not in (0, 1, 2):
            raise ValueError(f'{how}: {key!r} is not an axis')
        try:
            start, stop = (float(b) for b in bounds)
        except (TypeError, ValueError):
            raise ValueError(f'{how}, got {key!r}: {bounds!r}') from None
        if not (start.is_integer() and stop.is_integer() and start <= stop):
            raise ValueError(f'{how} in whole samples with start <= stop, got {key!r}: {bounds!r}')
        out[int(axis)] = int(start), int(stop)
    return out


def check_rendering(box):
    """An error when the samples of ``box`` are more than ``RENDER_SAMPLES``. A graphics card may
    take fewer: then the page says so, before it reads them."""
    size = [hi - lo for lo, hi in box]
    if math.prod(size) > RENDER_SAMPLES:
        raise ValueError(f'volume rendering needs every sample on the graphics card, one byte each: '
                         f'{" x ".join(map(str, size))} samples are {math.prod(size) / 1e9:.1f} GB, more than '
                         f'{RENDER_SAMPLES / 1e9:.1f} GB. Clip the scene to a part, or show a thinned volume, '
                         'e.g. data[::4, ::4, ::4]')


def preview_stride(box):
    return max(1, math.ceil(max(hi - lo for lo, hi in box) / PREVIEW_TARGET))


def snap(box, stride, shape):
    """The box grown to multiples of ``stride`` (fewer distinct previews to read and cache)."""
    out = []
    for (lo, hi), n in zip(box, shape):
        lo = lo // stride * stride
        out.append((lo, min(int(n), lo + -(-(hi - lo) // stride) * stride)))
    return out


