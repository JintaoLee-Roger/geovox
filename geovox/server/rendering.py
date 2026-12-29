"""The samples for volume rendering: every one of a box, as 8-bit codes, in blocks for the HTTP endpoint;
before them a coarse picture of all of it, if the file has coarser levels."""

import asyncio
import math

import numpy as np

from ..core import reads, region
from .protocol import frame

BLOCK = 2 ** 23  # samples
FIRST = 2 ** 26  # samples of the coarse picture at most


def _pieces(edges, size):
    """``edges`` joined to steps of about ``size``, at least one each."""
    out, start = [], edges[0]
    for last, at in zip(edges, edges[1:]):
        if at - start > size and last > start:
            out.append((start, last))
            start = last
    return [*out, (start, edges[-1])]


def split(data, box):
    """The blocks of ``box``, each quick to read: cut where the file is."""
    layout = reads.Layout(data)
    major, minor, rest = layout.slowest([0, 1, 2])
    size = [hi - lo for lo, hi in box]

    def edges(axis):
        return layout.edges(axis, *box[axis]) if layout.kind == 'chunked' else range(size[axis] + 1)

    thick = _pieces(edges(major), max(1, BLOCK // (size[minor] * size[rest])))
    most = max(hi - lo for lo, hi in thick)
    out = []
    for i in thick:
        for j in _pieces(edges(minor), max(1, BLOCK // (most * size[rest]))):
            block = list(box)
            for axis, (lo, hi) in ((major, i), (minor, j)):
                block[axis] = (box[axis][0] + lo, box[axis][0] + hi)
            out.append(block)
    return out


def first_stride(data, box):
    """The spacing of the coarse picture; None when the file has no coarser levels."""
    lods = getattr(data, 'lods', ())
    if not lods:
        return None
    stride = min(lods)
    while math.prod(size := [-(-(hi - lo) // stride) for lo, hi in box]) > FIRST or max(size) > 2048:
        stride = min((f for f in lods if f > stride), default=2 * stride)
    return stride


async def body(layer, box, index=None, compress=True, log=False):
    """Block ``index`` of ``box`` as a frame. None: the ``boxes`` of all blocks, and the coarse
    picture (every ``first``-th sample). ``log``: codes of log(value)."""
    region.check_rendering(box)
    if layer.encoding == 'rgba':
        raise ValueError(f'layer {layer.name} is RGB(A): only values can be rendered')
    if not layer.has_preview and layer.previewed:
        raise LookupError('the value range is not known yet')
    boxes = split(layer.data, box)
    stride = 1 if index is not None else first_stride(layer.data, box)
    generation = layer.generation
    codes, least = await asyncio.to_thread(layer.log_codes) if log else (layer.byte_codes(), None)

    def read():
        parts, header = [], dict(type='volume', q=codes.scale, generation=generation)
        if stride is not None:
            values = reads.Volume(layer.data, box if index is None else boxes[index], stride).finish(lambda: (reads.WAITED_FOR,))
            if log:
                values = np.log(np.maximum(np.asarray(values, dtype=np.float32), np.float32(least)))
            array, dtype = codes.encode(values, dtype='u1')
            parts = [(0, array, dtype)]
        if index is None:
            header.update(boxes=boxes, first=stride)
        return frame(header, parts, compress=compress)

    return await asyncio.to_thread(read)
