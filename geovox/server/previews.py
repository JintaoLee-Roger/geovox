"""The encoded previews of a dataset, kept for the HTTP endpoint."""

import asyncio
import hashlib

from ..core import region
from .protocol import frame

CACHE_BYTES = 512 * 2 ** 20


class Previews:
    def __init__(self, viewer):
        self._viewer = viewer
        self._cache = {}  # (layer name, factor, box) -> (generation, body, etag)

    async def body(self, layer, factor, box=None):
        """One layer's preview as a frame, with its ETag: the base preview at ``factor`` x its
        stride, or a region ``box`` at the stride that fits it (snapped to that stride). Encoded
        once per data generation and shared by all pages."""
        v = self._viewer
        if box is not None:
            stride = region.preview_stride(box)
            box = region.snap(box, stride, v.shape)
            if box == list(layer._pbox) and stride == v._stride:
                box = None  # the base preview
        if box is None and not layer.has_preview:
            raise LookupError('the preview is still being read')
        if box is None:
            stride, origin = v._stride * factor, [lo for lo, _ in layer._pbox]
        else:
            stride, origin = region.preview_stride(box), [lo for lo, _ in box]
        key = (layer.name, factor, None if box is None else tuple(box))
        cached = self._cache.get(key)
        if cached is not None and cached[0] == layer.generation:
            return cached[1], cached[2]
        generation = layer.generation

        def encode():
            arr, dtype, scale = layer.preview(factor) if box is None else layer.region_preview(box, stride)
            # no layer id or generation inside: equal data gives an equal body (and ETag)
            return frame(dict(type='preview', stride=stride, origin=origin, q=scale), [(0, arr, dtype)],
                          compress=v.compression == 'auto')

        body = await asyncio.to_thread(encode)
        etag = '"' + hashlib.sha1(body).hexdigest()[:24] + '"'
        if layer.generation == generation and layer in v.layers:
            cache = self._cache
            cache.pop(key, None)
            cache[key] = (generation, body, etag)
            while len(cache) > 1 and sum(len(c[1]) for c in cache.values()) > CACHE_BYTES:
                del cache[next(iter(cache))]  # the oldest
        return body, etag

    def drop(self, name):
        """Forget the previews of a layer (its data changed or it is gone)."""
        for key in [k for k in self._cache if k[0] == name]:
            del self._cache[key]
