"""The region of a volume that is shown and read: the clip box (``update_scene(clip=...)``).

Boxes are ``[(start, stop)] * 3`` in source sample indices, half-open.
"""

import math

PREVIEW_TARGET = 160  # max preview size along any axis
RENDER_SAMPLES = 2 ** 35  # of volume rendering, a byte each on the graphics card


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


def read(data, box, stride=1):
    return data[tuple(slice(lo, hi, stride) for lo, hi in box)]
