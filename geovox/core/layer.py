"""A volume layer: its data, value range and samples as they are sent (``Layer``).

Wire encodings (per layer, see ``Layer.prepare``):
    'u8'    continuous data quantized over a wide range: code 0 = NaN,
            value = qlo + (code - 1) * qscale
    'label' compact integer codes when exact, otherwise raw samples; see Layer.wire_dtype
    'f2'    float16 samples (encoding='f2')
    'q2'    float16 in u8 code space, value = qlo + code * qscale; sent on demand
            for u8 layers when clim is narrow (no overflow for large amplitudes)
    'u2'    uint16 codes over the value range (encoding='u16'): code 0 = NaN,
            value = qlo + (code - 1) * qscale; compressed parts are first
            delta-coded along the last axis and byte-split ("filter": "ds")
    'f4'    float32
"""

import itertools
import math
from collections.abc import Mapping
from dataclasses import dataclass, field

import numpy as np

from . import region

MAX_VOLUME_LAYERS = 5  # each takes 3 of the 16 texture units WebGL2 guarantees per shader
WIRE_ITEMSIZE = dict(u1=1, u2=2, f2=2, q2=2, f4=4, f8=8, i8=8, u8=8, c4=4)
_generations = itertools.count(1)  # data versions of layers, unique in the process


def class_names(classes):
    """``{value: name}`` as ``[[value, name], ...]`` sorted by value; None stays None."""
    if classes is None:
        return None
    if not isinstance(classes, Mapping) or not classes:
        raise ValueError("classes must name class values, e.g. {1: 'channel', 2: 'levee'}")
    try:  # JSON has text keys
        out = {float(value): str(name) for value, name in classes.items()}
    except (TypeError, ValueError):
        raise ValueError(f'the keys of classes must be class values (numbers), got {list(classes)}') from None
    if not all(map(math.isfinite, out)):
        raise ValueError('the keys of classes must be finite numbers')
    return [[value, out[value]] for value in sorted(out)]


@dataclass
class Layer:
    id: int
    name: str
    data: object  # 3D array-like supporting basic slicing
    cmap: str = 'gray'
    clim: tuple = None
    alpha: float = 1.0
    excpt: str = None  # None | 'min': values <= clim[0] become transparent
    overlay: bool = False
    encoding: str = 'auto'
    visible: bool = True
    interp: str = 'linear'  # 'linear' | 'nearest' (texture sampling of raw values)
    value_range: tuple = None  # fixed (lo, hi) for encoding and default clim; None: from the data
    vrange: tuple = None
    vrange_source: str = None  # 'value_range' (given), 'preview' or 'source' (samples of the data source)
    qlo: float = 0.0
    qscale: float = 1.0
    generation: int = 0  # data version (unique in the process); keys the encoded preview cache
    uid: str = ''        # identity of this layer (a removed and re-added name is another layer)
    title: str = ''      # above the colorbar; '': the name
    classes: list = None  # [[value, name], ...] by value: the colorbar shows these classes
    translucent: bool = False  # RGBA colors with an alpha below 255 (in the preview)
    scale: int = 0       # changes when the value range / clim are replaced (refresh_layer)
    placement: dict = field(default_factory=dict)  # origin, step, nodata as given; new data is placed the same
    _pv: np.ndarray = field(default=None, repr=False)  # base preview: every stride-th sample of box
    _pbox: list = field(default=None, repr=False)

    def prepare(self, stride, box):
        self.generation = next(_generations)
        self._pbox = [tuple(b) for b in box]
        pv = np.asarray(region.read(self.data, box, stride))
        if self.encoding == 'rgba':  # colors are shown as stored: no range, clim or colormap
            self._pv = pv
            self.translucent = bool(pv[..., 3].min(initial=255) < 255)
            self.vrange = self.clim = (0.0, 255.0)
            self.qlo, self.qscale = 0.0, 1.0
            return
        finite = pv[np.isfinite(pv)].astype(np.float64)
        probe = self.data.probe() if hasattr(self.data, 'probe') else None
        if probe is not None:  # the preview is averaged: take the value range from these
            finite = probe[np.isfinite(probe)].astype(np.float64)
        fixed = self.value_range is not None
        self.vrange_source = 'value_range' if fixed else 'preview' if probe is None else 'source'
        if fixed:  # data that changes later (refresh_layer): its range is known, not measured
            self.vrange = tuple(self.value_range)
        else:
            self.vrange = (float(finite.min()), float(finite.max())) if finite.size else (0.0, 1.0)
        span = self.vrange[1] - self.vrange[0]
        if self.encoding == 'auto':
            integer = pv.dtype.kind in 'biu' or np.all(finite == np.round(finite))
            use_labels = integer and (self.overlay or ((fixed or finite.size > 0) and span <= 254))
            self.encoding = 'label' if use_labels else 'u8'
        self._pv = pv if self.encoding == 'label' else pv.astype(np.float32, copy=False)
        if self.encoding == 'label':
            self.qlo, self.qscale = float(np.floor(self.vrange[0])), 1.0
        elif self.encoding == 'u16':  # the whole range, 65534 even steps: no outlier clipping
            lo, hi = self.vrange
            self.qlo, self.qscale = float(lo), float(hi - lo) / 65534 if hi > lo else 1.0 / 65534
        else:
            if fixed:
                lo, hi = self.vrange
            else:
                lo, hi = np.percentile(finite, [0.05, 99.95]) if finite.size else (0.0, 1.0)
            if hi <= lo:
                lo, hi = self.vrange[0], self.vrange[0] + 1
            self.qlo, self.qscale = float(lo), float(hi - lo) / 254
        if self.clim is None:
            if fixed or self.overlay or finite.size == 0:
                self.clim = self.vrange
                lo, hi = self.vrange
                if lo == hi != 0:  # one value, e.g. a mask of ones: it is not the background
                    self.clim = (min(0.0, lo - 1), lo) if lo < 0 else (0.0, hi)
            else:
                lo, hi = np.percentile(finite, [1, 99])
                self.clim = (float(lo), float(hi)) if hi > lo else self.vrange

    def title_amplitude(self):
        """For a file opened as it is: call it Amplitude when it looks like seismic data (real
        values on both sides of zero) and does not say that it is something else."""
        if (getattr(self.data, 'kind', None) in (None, 'seismic') and self.encoding not in ('label', 'rgba')
                and self.vrange[0] < 0 < self.vrange[1]):
            self.title = 'Amplitude'

    def wire_dtype(self, arr, f2=False):
        """Select one wire dtype for a complete preview or slice."""
        if self.encoding == 'rgba':
            return 'c4'  # RGBA uint8, four bytes per sample
        if self.encoding != 'label':
            if self.encoding in ('f4', 'f2'):
                return self.encoding
            if self.encoding == 'u16':
                return 'u2'
            # refinement of u8 data: float16 in code space, (v - qlo) / qscale, so large
            # amplitudes cannot overflow and the precision follows the data range
            return 'q2' if f2 else 'u1'

        integer = arr.dtype.kind in 'biu'
        if integer:
            low, high = int(arr.min()), int(arr.max())
        else:
            finite = arr[np.isfinite(arr)]
            if not finite.size:
                return 'u1'
            low, high = float(finite.min()), float(finite.max())
            integer = np.all(finite == np.rint(finite))

        # Both the codes and their offset must be exactly representable by the GPU.
        if (integer and abs(low) <= 2**24 and abs(high) <= 2**24
                and self.qlo.is_integer() and self.qlo <= low <= high <= self.qlo + 254):
            return 'u1'
        if arr.dtype.kind in 'biu':
            if -2**24 <= low <= high <= 2**24:
                return 'f4'
            if -(2**53 - 1) <= low <= high <= 2**53 - 1:
                return 'f8'
            return 'u8' if arr.dtype.kind == 'u' else 'i8'
        return 'f4' if arr.dtype.itemsize <= 4 else 'f8'

    def encode(self, arr, f2=False, *, dtype=None):
        """Encode samples using a dtype selected for the complete image."""
        dtype = self.wire_dtype(arr, f2) if dtype is None else dtype
        if dtype == 'c4':
            return np.ascontiguousarray(arr, dtype=np.uint8), 'c4'
        if dtype == 'q2':
            code = (np.asarray(arr, dtype=np.float32) - np.float32(self.qlo)) / np.float32(self.qscale)
            np.clip(code, -65504, 65504, out=code)  # extreme outliers saturate instead of inf
            return np.ascontiguousarray(code, dtype='<f2'), 'q2'
        if dtype == 'u2':
            a = np.asarray(arr, dtype=np.float64)
            code = np.clip(np.round((a - self.qlo) / self.qscale) + 1, 1, 65535)
            code[~np.isfinite(a)] = 0
            return np.ascontiguousarray(code, dtype='<u2'), 'u2'
        if dtype != 'u1':
            return np.ascontiguousarray(arr, dtype='<' + dtype), dtype
        if self.encoding == 'label':
            a = np.asarray(arr, dtype=np.float64)
            code = (a - self.qlo) + 1
        else:
            a = np.asarray(arr, dtype=np.float32)
            code = np.clip(np.round((a - self.qlo) / self.qscale) + 1, 1, 255)
        code[~np.isfinite(a)] = 0
        return np.ascontiguousarray(code, dtype=np.uint8), 'u1'

    def preview(self, factor):
        """Base preview at ``factor`` x its stride, encoded."""
        return self.encode(self._pv[::factor, ::factor, ::factor])

    def region_preview(self, box, stride):
        """Every ``stride``-th sample of ``box``, read from the data and encoded like the
        base preview (same value range and quantization)."""
        arr = np.asarray(region.read(self.data, box, stride))
        if self.encoding not in ('label', 'rgba'):
            arr = arr.astype(np.float32, copy=False)
        return self.encode(arr)

    def refresh_preview(self, stride, box, data=None, superseded=None):
        """The source data changed inside ``box`` ([(start, stop)] x 3, source indices), or
        ``data`` (an array on the layer's grid) replaces it. Everything is read and checked
        first; the layer changes only when that succeeded, so a failed read leaves it as it
        was. Returns (start, encoded block, dtype) in base-preview indices, or None when no
        preview sample lies in the box. The dtype is the one a complete preview would now be
        sent with. Value range, clim and quantization stay as they were when the layer was added.
        ``superseded()`` true just before the change: nothing changes, returns False."""
        # base-preview indices i with origin + i*stride in [lo, hi)
        pbox = [(min(max(-(-(lo - o) // stride), 0), n), min(max(-(-(hi - o) // stride), 0), n))
                for (lo, hi), (o, _), n in zip(box, self._pbox, self._pv.shape[:3])]
        inside = all(a < b for a, b in pbox)
        part = tuple(slice(a, b) for a, b in pbox)
        pv = self._pv
        if data is not None:  # a fresh array: the old preview may be a view of the caller's old data
            pv = np.asarray(region.read(data, self._pbox, stride))
            if pv.dtype.kind not in 'biuf':
                raise ValueError(f'layer data must be numeric, got dtype {pv.dtype}')
            if self.encoding not in ('label', 'rgba'):
                pv = pv.astype(np.float32, copy=False)
        elif inside and not (isinstance(self.data, np.ndarray) and np.may_share_memory(pv, self.data)):
            # the preview is a copy of the source (else it already shows the change): read first
            src = np.asarray(self.data[tuple(slice(o + a * stride, o + (b - 1) * stride + 1, stride)
                                             for (a, b), (o, _) in zip(pbox, self._pbox))])
            if src.dtype.kind not in 'biuf':
                raise ValueError(f'layer data must be numeric, got dtype {src.dtype}')
            if not pv.flags.writeable:
                pv = pv.copy()
            pv[part] = src
        # read and checked: commit
        if superseded is not None and superseded():
            return False
        if data is not None:
            self.data = data
        self._pv = pv
        if self.encoding == 'rgba':
            self.translucent = bool(pv[..., 3].min(initial=255) < 255)
        self.generation = next(_generations)
        if not inside:
            return None
        dtype = self.wire_dtype(pv)
        block, dtype = self.encode(pv[part], dtype=dtype)
        return [a for a, _ in pbox], block, dtype

    def slice(self, axis, index, window=None):
        """The plane at ``index``; ``window`` [(start, stop)] * 2 keeps a part of it."""
        idx = [slice(None)] * 3
        idx[axis] = int(index)
        if window is not None:
            for a, (lo, hi) in zip([a for a in range(3) if a != axis], window):
                idx[a] = slice(lo, hi)
        out = self.data[tuple(idx)]
        # a memory map is only read when used: read it here, in the reading thread, not while
        # encoding in the event loop (a time slice of a large file would stop the whole server)
        return np.array(out) if isinstance(out, np.memmap) else np.asarray(out)

    @property
    def rounded(self):
        """Whether the pages get values rounded to the float type of ``encoding``."""
        dtype = getattr(self.data, 'dtype', None)
        return self.encoding in ('f2', 'f4') and not (dtype is not None and np.can_cast(dtype, self.encoding))

    def meta(self):
        # id: the layer's texture slot in the pages (internal); layers are named outside
        return dict(id=self.id, uid=self.uid, scale=self.scale, name=self.name, title=self.title, cmap=self.cmap,
                    clim=list(self.clim), range=list(self.vrange),
                    alpha=self.alpha, excpt=self.excpt, overlay=self.overlay,
                    encoding=self.encoding, rounded=self.rounded, qlo=self.qlo, qscale=self.qscale,
                    visible=self.visible, interp=self.interp, classes=self.classes,
                    translucent=self.translucent)


class RGBVolume:
    """Colors per sample, read as a 3D volume whose samples are RGBA uint8.

    data: (nx, ny, nz, 3|4) or (3|4, nx, ny, nz). uint8 in [0, 255];
    floats in [0, 1]; other integers are clipped to [0, 255]; without alpha a sample
    is opaque.
    """

    def __init__(self, data):
        shape = tuple(int(s) for s in data.shape)
        if len(shape) == 4 and shape[3] in (3, 4):
            self.last, self.channels, self.shape = True, shape[3], shape[:3]
        elif len(shape) == 4 and shape[0] in (3, 4):
            self.last, self.channels, self.shape = False, shape[0], shape[1:]
        else:
            raise ValueError(f'RGB(A) volume must be (nx, ny, nz, 3|4) or (3|4, nx, ny, nz), got {shape}')
        self.data = data
        self.dtype = np.dtype(np.uint8)

    def __getitem__(self, key):
        key = key if isinstance(key, tuple) else (key,)
        key = key + (slice(None),) * (3 - len(key))
        if self.last:
            raw = np.asarray(self.data[key + (slice(None),)])
        else:
            raw = np.moveaxis(np.asarray(self.data[(slice(None),) + key]), 0, -1)
        if raw.dtype.kind == 'f':
            raw = np.rint(np.clip(np.nan_to_num(raw, nan=0.0) * 255, 0, 255)).astype(np.uint8)
        elif raw.dtype != np.uint8:
            raw = np.clip(raw, 0, 255).astype(np.uint8)
        if self.channels == 3:
            out = np.empty(raw.shape[:-1] + (4,), np.uint8)
            out[..., :3] = raw
            out[..., 3] = 255
            return out
        return raw
