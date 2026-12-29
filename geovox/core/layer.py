"""A volume layer: its data, value range and samples as they are sent (``Layer``).

Two sets of names that look alike: ``encoding`` is how a layer is sent (chosen at ``add_*``), and each part
that is sent has a ``dtype``. A layer with encoding 'u8' is sent as dtype 'u1' or, where that is too
coarse, 'q2'; dtype 'u8' means raw uint64 labels. See ``Codes.wire_dtype`` and web/protocol.js.

Encodings and dtypes (see ``Layer.prepare``):
    'u8'    continuous data quantized over a wide range: code 0 = NaN,
            value = qlo + (code - 1) * qscale
    'label' compact integer codes when exact, otherwise raw samples; see Layer.wire_dtype
    'f2'    float16 samples (encoding='f2')
    'q2'    float16 in u8 code space, value = qlo + code * qscale; sent on demand
            for u8 layers when clim is narrow (no overflow for large amplitudes) or
            their colors are by log(value): finer steps the closer to qlo
    'u2'    uint16 codes over the value range (encoding='u16'): code 0 = NaN,
            value = qlo + (code - 1) * qscale; compressed parts are first
            delta-coded along the last axis and byte-split ("filter": "ds")
    'f4'    float32
"""

import asyncio
import itertools
import math
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import NamedTuple

import numpy as np

from . import reads

MAX_VOLUME_LAYERS = 5  # each takes 3 of the 16 texture units WebGL2 guarantees per shader
WIRE_ITEMSIZE = dict(u1=1, u2=2, f2=2, q2=2, f4=4, f8=8, i8=8, u8=8, c4=4)
_generations = itertools.count(1)  # data versions of layers, unique in the process
_learning = threading.Lock()
CLIPPED = (0.05, 99.95)  # percentiles that u8 codes cover: a few spikes do not cost precision
FIRST_LOOK = 0.5         # s of reading a preview before it is judged
PATIENCE = 3.0           # s a preview may take while a layer is added; longer: read later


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


class Codes(NamedTuple):
    """How the values of a layer are sent: ``qlo + (code - 1) * qscale``, or as they are."""
    encoding: str
    qlo: float
    qscale: float

    @property
    def scale(self):
        return [self.qlo, self.qscale]

    def wire_dtype(self, arr, f2=False):
        """The wire dtype of a complete preview or slice."""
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
            return _steps(arr, self.qlo, self.qscale, np.float64, np.dtype('<u2')), 'u2'
        if dtype != 'u1':
            return np.ascontiguousarray(arr, dtype='<' + dtype), dtype
        if self.encoding != 'label':
            return _steps(arr, self.qlo, self.qscale, np.float32, np.dtype(np.uint8)), 'u1'
        if np.asarray(arr).dtype.kind in 'biu':  # the codes fit into a byte: count modulo 256
            code = np.array(arr, dtype=np.uint8, order='C')
            code += np.uint8((1 - int(self.qlo)) % 256)
            return code, 'u1'
        a = np.asarray(arr, dtype=np.float64)
        code = (a - self.qlo) + 1
        code[~np.isfinite(a)] = 0
        return np.ascontiguousarray(code, dtype=np.uint8), 'u1'


def _steps(arr, lo, step, kind, out_dtype):
    """Codes 1 ... of even steps from ``lo``, 0 for no value; computed as ``kind``, some rows at a
    time in the same small buffer, which is several times faster than whole arrays."""
    arr = np.asarray(arr)
    out, top = np.empty(arr.shape, out_dtype), np.iinfo(out_dtype).max
    todo = [(arr, out)]
    while todo:
        a, o = todo.pop()
        if a.ndim > 1 and len(a) and a[0].size > 2 ** 17:
            todo += zip(a, o)
            continue
        rows = max(1, 2 ** 16 // max(1, a[0].size)) if a.ndim and len(a) else 1
        for i in range(0, len(a) if a.ndim else 0, rows):
            code = np.array(a[i:i + rows], dtype=kind)
            none = ~np.isfinite(code)
            code -= lo
            code /= step
            np.rint(code, out=code)
            code += 1
            np.clip(code, 1, top, out=code)
            code[none] = 0
            o[i:i + rows] = code
    return out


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
    vrange_source: str = None  # 'value_range' (given), 'preview', 'source' (the data source says it) or 'estimate'
    qlo: float = 0.0
    qscale: float = 1.0
    generation: int = 0  # data version (unique in the process); keys the encoded preview cache
    uid: str = ''        # identity of this layer (a removed and re-added name is another layer)
    title: str = ''      # above the colorbar; '': the name
    classes: list = None  # [[value, name], ...] by value: the colorbar shows these classes
    translucent: bool = False  # RGBA colors with an alpha below 255 (in the preview)
    norm: str = 'linear'  # 'linear' | 'log': colors by log(value)
    blend: str = 'over'   # 'over' | 'add': colors added to those of the layers below
    contours: list = ()   # contour lines on the slices, see fields.CONTOUR
    scale: int = 0       # changes when the value range / clim are replaced (refresh_layer)
    previewed: bool = True  # False: its preview is never read (Viewer(preview=False)), the range stays an estimate
    placement: dict = field(default_factory=dict)  # origin, step, nodata as given; new data is placed the same
    _pv: np.ndarray = field(default=None, repr=False)  # base preview: every stride-th sample of box
    _pbox: list = field(default=None, repr=False)
    # a preview that takes long is read while the pages are open; until then the range is
    # estimated (and unsettled while the sample holds a single value)
    estimated: bool = field(default=False, repr=False)
    unsettled: bool = field(default=False, repr=False)
    _reading: object = field(default=None, repr=False)  # reads.Volume
    _turns: object = field(default=None, repr=False)    # reads.Turns of the file, None: in memory
    _own_clim: bool = field(default=False, repr=False)  # not given by the caller
    _guessed: bool = field(default=False, repr=False)   # the encoding is from a single value
    _drawn: object = field(default=None, repr=False)    # Codes of the volume rendering, without a preview
    _log: tuple = field(default=None, repr=False)       # (what they are for, codes), see log_codes

    def prepare(self, stride, box):
        """Read the base preview and derive from it how the values are encoded and shown. When
        that takes long, only an estimate: ``finish_preview`` reads it to the end later."""
        self.generation = next(_generations)
        self._pbox = [tuple(b) for b in box]
        self._pv, self.estimated, self.unsettled = None, False, False
        self._turns = reads.turns_of(self.data)
        if not self.previewed:
            self._reading = self._drawn = None
            return self._estimate()
        self._reading = reads.Volume(self.data, box, stride)
        progress = getattr(self.data, 'progress', None)  # app.browse: shown while a file opens
        started = time.monotonic()

        def slow(volume):
            if progress is not None:
                progress(volume.share)
            took = time.monotonic() - started
            return took > FIRST_LOOK and took / max(volume.share, 1e-3) > PATIENCE

        self._reading.finish(until=slow)
        if self._reading.done:
            self._have_preview(self._reading.values)
            probe = self.data.probe() if self.encoding != 'rgba' and hasattr(self.data, 'probe') else None
            # a decimated preview is averaged: take the value range from the probe
            self._scale(self._pv if probe is None else probe, 'preview' if probe is None else 'source')
        else:
            self._estimate()

    # What follows from the data: all that is another when the data are replaced
    FROM_DATA = ('data', 'vrange', 'vrange_source', 'qlo', 'qscale', 'clim', 'value_range', 'generation', 'encoding',
                 'estimated', 'unsettled', '_pv', '_pbox', '_reading', '_turns', '_own_clim', '_guessed', '_drawn')

    def with_data(self, data, clim, value_range, stride, box):
        """A copy of this layer over new data, prepared: ``take_data`` of it cannot fail."""
        kind = np.asarray(data[:1, :1, :1]).dtype.kind
        if kind not in 'biuf':
            raise ValueError(f'layer data must be numeric, got dtype kind {kind!r}')
        new = replace(self, data=data, clim=clim, value_range=value_range or self.value_range)
        new.prepare(stride, box)
        return new

    def take_data(self, other):
        """Become the layer ``other`` made by ``with_data``; id, name and style stay."""
        for name in self.FROM_DATA:
            setattr(self, name, getattr(other, name))

    def _have_preview(self, values):
        self._pv, self._reading = np.asarray(values), None
        if self.encoding == 'rgba':
            self.translucent = bool(self._pv[..., 3].min(initial=255) < 255)

    def _estimate(self):
        """The preview takes long or is not wanted: the range from what the file says of its values, else from some
        traces and the part of the preview that has been read."""
        if self.encoding == 'rgba':  # drawn as if some colors were translucent: known later
            self.translucent = True
            return self._scale(None, 'estimate')
        stats = getattr(self.data, 'stats', None) or {}
        sample = [] if stats.get('usual') else [reads.scattered(self.data, self._pbox)]
        if self._reading is not None and not getattr(self.data, 'lods', ()) and (seen := self._reading.seen()) is not None:
            sample.append(np.asarray(seen).ravel())
        self.estimated = True
        self._scale(np.concatenate(sample) if sample else np.zeros(0, self.data.dtype), 'estimate', stats)

    def _scale(self, values, source, stats=None):
        """Value range, encoding, quantization and clim from ``values``, a sample of the data.
        ``stats``: the exact range and the usual one (see ``readers.seisvol``), if known."""
        if self.encoding == 'rgba':  # colors are shown as stored: no range, clim or colormap
            self.vrange = self.clim = (0.0, 255.0)
            self.qlo, self.qscale = 0.0, 1.0
            return
        pv = self._pv
        kind = (values if pv is None else pv).dtype.kind
        finite = values[np.isfinite(values)].astype(np.float64)
        fixed = self.value_range is not None
        self.vrange_source = 'value_range' if fixed else source
        if fixed:  # data that changes later (refresh_layer): its range is known, not measured
            self.vrange = tuple(self.value_range)
        elif stats and stats.get('range'):
            self.vrange, self.vrange_source = stats['range'], 'source'
        else:
            self.vrange = (float(finite.min()), float(finite.max())) if finite.size else (0.0, 1.0)
        usual = (stats or {}).get('usual')
        span = self.vrange[1] - self.vrange[0]
        if source == 'estimate' and not fixed and usual is None:
            self.unsettled = span == 0 or not finite.size  # e.g. sparse faults: the traces met none
        if self.encoding == 'auto':
            integer = kind in 'biu' or (usual is None and np.all(finite == np.round(finite)))
            use_labels = integer and (self.overlay or ((fixed or finite.size > 0 or usual is not None) and span <= 254))
            self.encoding = 'label' if use_labels else 'u8'
            self._guessed = self.unsettled
        if pv is not None and self.encoding != 'label':
            self._pv = pv.astype(np.float32, copy=False)
        if self.encoding == 'label':
            self.qlo, self.qscale = float(np.floor(self.vrange[0])), 1.0
        elif self.encoding == 'u16':  # the whole range, 65534 even steps: no outlier clipping
            self._quantize(*self.vrange)
        else:
            if fixed:
                lo, hi = self.vrange
            elif usual:  # beyond the usual values: widened when more is met, see learn()
                wide = usual[1] - usual[0]
                lo, hi = max(self.vrange[0], usual[0] - wide), min(self.vrange[1], usual[1] + wide)
            else:
                lo, hi = np.percentile(finite, CLIPPED) if finite.size else (0.0, 1.0)
            if hi <= lo:
                lo, hi = self.vrange[0], self.vrange[0] + 1
            self._quantize(lo, hi)
        if self.clim is None:
            self._own_clim = True
            if usual and not self.overlay and not fixed and usual[1] > usual[0]:
                self.clim = usual
            elif fixed or self.overlay or finite.size == 0:
                self.clim = self._range_clim()
            else:
                lo, hi = np.percentile(finite, [1, 99])
                self.clim = (float(lo), float(hi)) if hi > lo else self.vrange

    def _range_clim(self):
        lo, hi = self.vrange
        if lo == hi != 0:  # one value, e.g. a mask of ones: it is not the background
            return (min(0.0, lo - 1), lo) if lo < 0 else (0.0, hi)
        return lo, hi

    def _quantize(self, lo, hi):
        if self.encoding == 'u16':
            self.qlo, self.qscale = float(lo), float(hi - lo) / 65534 if hi > lo else 1.0 / 65534
        else:
            self.qlo, self.qscale = float(lo), float(hi - lo) / 254

    def learn(self, values):
        """Values that have been read while the range is an estimate. Returns 'style' when the
        layer is shown another way now (its first values that differ), 'range' when more has to
        fit in the codes (what was sent stays right: it came with its own scale), else None."""
        if self.encoding == 'rgba':
            return None
        with _learning:
            return self._learn(np.asarray(values)) if self.estimated else None

    def _learn(self, values):
        finite = values[np.isfinite(values)] if values.dtype.kind == 'f' else values.ravel()
        if not finite.size:
            return None
        lo, hi = float(finite.min()), float(finite.max())
        if self.unsettled:
            if lo == hi == self.vrange[0]:
                return None
            if self._guessed:
                self.encoding = 'auto'
            if self._own_clim:
                self.clim = None
            both = np.append(finite[::max(1, finite.size // 500_000)].astype(np.float64), [lo, hi, *self.vrange])
            self._scale(both.astype(values.dtype) if values.dtype.kind in 'biu' else both, 'estimate')
            self.unsettled = False
            if not self.previewed:  # a volume rendering may be there already, in the codes from before
                self.generation, self._drawn = next(_generations), None
            return 'style'
        if self.value_range is None:
            self.vrange = (min(lo, self.vrange[0]), max(hi, self.vrange[1]))
        if self.encoding not in ('u8', 'u16') or self.value_range is not None:
            return None
        steps = 254 if self.encoding == 'u8' else 65534
        low, high = self.qlo, self.qlo + steps * self.qscale
        if self.encoding == 'u8' and (lo < low or hi > high):  # rare spikes are cut off, as always
            lo, hi = np.percentile(finite[::max(1, finite.size // 200_000)], CLIPPED)
        if low <= lo and hi <= high:
            return None
        more = 0.25 * (max(hi, high) - min(lo, low))  # not again for the next block
        self._quantize(lo - more if lo < low else low, hi + more if hi > high else high)
        return 'range'

    async def finish_preview(self, urgency, wanted=lambda: True):
        """Read the rest of a preview that takes long. Returns None when it is not ``wanted`` any
        more or other data came in between, else ``'style'`` when the layer is shown another way
        now (see ``learn``) or ``'preview'``."""
        reading = self._reading
        while not reading.done:
            if self._reading is not reading or not wanted():
                return None
            await reads.in_turn(reading.turns, urgency, reading.step)
        return await asyncio.to_thread(self._finish, reading)

    def _finish(self, reading):
        with _learning:
            if self._reading is not reading:
                return None
            values, news = np.asarray(reading.values), 'preview'
            if self.encoding != 'rgba' and not getattr(self.data, 'lods', ()):  # else averaged values
                if self._learn(values) == 'style':
                    news = 'style'
                if (self._own_clim and self.value_range is None and self.clim != self.vrange
                        and (self.overlay or self.encoding == 'label')):  # all the classes there are
                    self.clim, news = self._range_clim(), 'style'
            self.estimated = self.unsettled = False
            self._have_preview(values)
            if self.encoding not in ('label', 'rgba'):
                self._pv = self._pv.astype(np.float32, copy=False)
            return news

    @property
    def has_preview(self):
        return self._pv is not None

    def preview_values(self):
        """The samples of the base preview; an error while they are still being read."""
        if not self.previewed:
            raise ValueError(f'layer {self.name!r} is shown without a preview (Viewer(preview=False)): ask for a '
                             'slice or a region, or for exact=true, which reads the whole layer')
        if self._pv is None:
            raise ValueError(f'the preview of layer {self.name!r} is still being read (a large file): '
                             'try again later, or ask for a slice or a region')
        return self._pv

    def title_amplitude(self):
        """For a file opened as it is: call it Amplitude when it looks like seismic data (real
        values on both sides of zero) and does not say that it is something else."""
        if (getattr(self.data, 'kind', None) in (None, 'seismic') and self.encoding not in ('label', 'rgba')
                and self.vrange[0] < 0 < self.vrange[1]):
            self.title = 'Amplitude'

    @property
    def codes(self):
        """How values are encoded now. It may change while a large file is read: take it once for
        what belongs together, the codes and the scale that is sent with them."""
        with _learning:
            return Codes(self.encoding, self.qlo, self.qscale)

    def byte_codes(self):
        """Codes of one byte for volume rendering, whatever the slices are sent as."""
        codes = self.codes
        if not self.previewed:  # an estimated range still grows: all blocks get the same codes
            codes = self._drawn = self._drawn or codes
        if codes.encoding == 'u16':
            return Codes('u8', codes.qlo, codes.qscale * 65534 / 254)
        if codes.encoding == 'label':  # numbers up to 254 keep a code each
            low, high = self.vrange
            return Codes('u8', codes.qlo, max(1.0, (high - codes.qlo) / 254))
        return Codes('u8', codes.qlo, codes.qscale)

    def log_codes(self):
        """As ``byte_codes``, but of log(value), and the least value they hold (> 0; what is below
        counts as it): even steps of the values would leave a single code for the lower decades."""
        of = (self.generation, *(self.vrange if self.previewed else ()))
        if self._log is None or self._log[0] != of:
            pv = self._pv
            positive = reads.scattered(self.data, self._pbox) if pv is None else pv[::max(1, len(pv) // 64)]
            positive = positive[(positive > 0) & np.isfinite(positive)]
            low, high = (float(v) for v in self.vrange)
            if self.value_range is None or low <= 0:
                low = float(np.percentile(positive, CLIPPED[0])) if positive.size else high
            high = max(high, 1e-30)
            low = min(max(low, high * 1e-12), high)
            span = math.log(high / low) or 1.0
            self._log = of, (Codes('u8', math.log(low), span / 254), low)
        return self._log[1]

    def _preview_dtype(self, codes, values):
        # what the program shows by log(value) needs finer steps than those of one byte
        return codes.wire_dtype(values, f2=self.norm == 'log' or bool(self.contours))

    def preview(self, factor):
        """Base preview at ``factor`` x its stride: (codes, dtype, [qlo, qscale])."""
        codes, values = self.codes, self._pv[::factor, ::factor, ::factor]
        return (*codes.encode(values, dtype=self._preview_dtype(codes, values)), codes.scale)

    def region_preview(self, box, stride):
        """Every ``stride``-th sample of ``box``, read from the data and encoded like the
        base preview."""
        arr = reads.Volume(self.data, box, stride).finish(lambda: (reads.WAITED_FOR,))
        codes = self.codes
        if codes.encoding not in ('label', 'rgba'):
            arr = arr.astype(np.float32, copy=False)
        return (*codes.encode(arr, dtype=self._preview_dtype(codes, arr)), codes.scale)

    def refresh_preview(self, stride, box, data=None, superseded=None):
        """The source data changed inside ``box`` ([(start, stop)] x 3, source indices), or
        ``data`` (an array on the layer's grid) replaces it. Everything is read and checked
        first; the layer changes only when that succeeded, so a failed read leaves it as it
        was. Returns (start, encoded block, dtype, scale) in base-preview indices, or None when no
        preview sample lies in the box. The dtype is the one a complete preview would now be
        sent with. Value range, clim and quantization stay as they were when the layer was added.
        ``superseded()`` true just before the change: nothing changes, returns False. A preview
        that is still being read (or takes long) is read again: None, ``finish_preview`` next."""
        if self._pv is None:
            kind = np.dtype((self.data if data is None else data).dtype).kind
            if kind not in 'biuf':
                raise ValueError(f'layer data must be numeric, got dtype kind {kind!r}')
            if superseded is not None and superseded():
                return False
            if data is not None:
                self.data, self._turns = data, reads.turns_of(data)
            self._reading = reads.Volume(self.data, self._pbox, stride) if self.previewed else None
            self.generation, self._drawn = next(_generations), None
            return None
        # base-preview indices i with origin + i*stride in [lo, hi)
        pbox = [(min(max(-(-(lo - o) // stride), 0), n), min(max(-(-(hi - o) // stride), 0), n))
                for (lo, hi), (o, _), n in zip(box, self._pbox, self._pv.shape[:3])]
        inside = all(a < b for a, b in pbox)
        part = tuple(slice(a, b) for a, b in pbox)
        pv, changed = self._pv, None
        if data is not None:  # a fresh array: the old preview may be a view of the caller's old data
            pv = np.asarray(reads.Volume(data, self._pbox, stride).finish())
            if pv.dtype.kind not in 'biuf':
                raise ValueError(f'layer data must be numeric, got dtype {pv.dtype}')
            if self.encoding not in ('label', 'rgba'):
                pv = pv.astype(np.float32, copy=False)
        elif inside and not (isinstance(self.data, np.ndarray) and np.may_share_memory(pv, self.data)):
            # the preview is a copy of the source (else it already shows the change): read first
            changed = np.asarray(self.data[tuple(slice(o + a * stride, o + (b - 1) * stride + 1, stride)
                                                 for (a, b), (o, _) in zip(pbox, self._pbox))])
            if changed.dtype.kind not in 'biuf':
                raise ValueError(f'layer data must be numeric, got dtype {changed.dtype}')
        # read and checked: from here on the layer changes (``pv`` may be its preview itself)
        if superseded is not None and superseded():
            return False
        if changed is not None:
            if not pv.flags.writeable:
                pv = pv.copy()
            pv[part] = changed
        if data is not None:
            self.data, self._turns = data, reads.turns_of(data)
        self._pv = pv
        if self.encoding == 'rgba':
            self.translucent = bool(pv[..., 3].min(initial=255) < 255)
        self.generation = next(_generations)
        if not inside:
            return None
        codes = self.codes
        block, dtype = codes.encode(pv[part], dtype=self._preview_dtype(codes, pv))
        return [a for a, _ in pbox], block, dtype, codes.scale

    def slice(self, axis, index, window=None):
        """The plane at ``index``; ``window`` [(start, stop)] * 2 keeps a part of it."""
        idx = [slice(None)] * 3
        idx[axis] = int(index)
        if window is not None:
            for a, (lo, hi) in zip([a for a in range(3) if a != axis], window):
                idx[a] = slice(lo, hi)
        plane = reads.load(self.data, tuple(idx))
        # across the lines of an array: collected once, not again by everything that looks at it
        return plane if plane.strides[-1] == plane.itemsize else np.ascontiguousarray(plane)

    def coarse_slice(self, axis, index, window, spacing):
        """The plane from a decimated copy that the data offers (``lods``), or from data in memory."""
        idx = [slice(lo, hi, spacing) for lo, hi in window]
        idx.insert(axis, int(index))
        if self._turns is None:
            return np.asarray(self.data[tuple(idx)])
        return np.asarray(self.data.read(tuple(idx), spacing))

    @property
    def rounded(self):
        """Whether the pages get values rounded to the float type of ``encoding``."""
        dtype = getattr(self.data, 'dtype', None)
        return self.encoding in ('f2', 'f4') and not (dtype is not None and np.can_cast(dtype, self.encoding))

    def meta(self):
        # id: the layer's texture slot in the pages (internal); layers are named outside
        return dict(id=self.id, uid=self.uid, scale=self.scale, generation=self.generation, name=self.name, title=self.title, cmap=self.cmap,
                    clim=list(self.clim), range=list(self.vrange),
                    alpha=self.alpha, excpt=self.excpt, overlay=self.overlay,
                    encoding=self.encoding, rounded=self.rounded, qlo=self.qlo, qscale=self.qscale,
                    visible=self.visible, interp=self.interp, classes=self.classes, preview=self.has_preview,
                    translucent=self.translucent, norm=self.norm, blend=self.blend,
                    contours=list(self.contours))


class RGBVolume:
    """Colors per sample, read as a 3D volume whose samples are RGBA uint8.

    data: (nx, ny, nz, 3|4) or (3|4, nx, ny, nz). uint8 in [0, 255];
    floats in [0, 1]; other integers are clipped to [0, 255]; without alpha a sample
    is opaque.
    """

    wraps = True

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
