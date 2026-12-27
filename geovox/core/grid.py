"""Data of another spacing or extent, read on the grid of the volume it is shown with.

Sample ``i`` of the data lies at ``origin + i * step`` of the volume's sample indices, per axis.
Each position takes the nearest sample (between two, the first). Positions the data does not
cover, and samples that hold the ``nodata`` value, are NaN: not drawn, None in ``sample`` and
counted as ``invalid`` in ``stats``. So integers become floats where values can be missing
(float32 up to 16 bits, else float64); colors become transparent.
"""

import math
from operator import index

import numpy as np


def _triple(value, name, default, least=None):
    if value is None:
        return (default,) * 3
    try:
        out = tuple(index(v) for v in (value if np.iterable(value) else (value,) * 3))
    except TypeError:
        raise ValueError(f'{name} must be whole samples of the volume, got {value!r}') from None
    if len(out) != 3 or (least is not None and min(out) < least):
        raise ValueError(f'{name} must be three integers' + (f' of at least {least}' if least is not None else '')
                         + f', got {value!r}')
    return out


def check_data(data):
    """An array of numbers: ``shape``, a numeric ``dtype`` and slicing. Data that name decimated
    copies (``lods``) must also say how to read them."""
    shape, dtype = getattr(data, 'shape', None), getattr(data, 'dtype', None)
    if shape is None or dtype is None:
        raise TypeError(f'{type(data).__name__} is not an array: it needs a shape, a dtype and slicing '
                        '(a NumPy array, a memory map, a Zarr or HDF5 array, ...)')
    kind = np.dtype(dtype).kind
    if kind == 'c':
        raise TypeError('complex values cannot be shown: pass np.abs(data), data.real or np.angle(data)')
    if kind not in 'biuf':
        raise TypeError(f'values of type {np.dtype(dtype)} cannot be shown: numbers are needed '
                        '(integers, floats or booleans)')
    if getattr(data, 'lods', ()) and not hasattr(data, 'read'):
        raise ValueError(f'{type(data).__name__} has lods but no read(key, spacing), which returns data[key] from a '
                         'copy of that spacing; see "Coarser copies" in the documentation')


def on_grid(data, shape, origin=None, step=None, nodata=None):
    """``data`` as a volume of ``shape``: see ``OnGrid``. Unchanged when nothing needs changing."""
    placed = OnGrid(data, shape, origin, step, nodata)
    whole = placed.origin == (0, 0, 0) and placed.step == (1, 1, 1) and placed.nodata is None
    return data if whole and tuple(data.shape) == placed.shape else placed


class OnGrid:
    """A read-only view of ``data`` with the shape of the volume; nothing is read or copied yet.

    origin: position of the data's first sample in the volume (may lie outside it).
    step: samples of the volume between two samples of the data, whole numbers of at least 1.
    nodata: the value that stands for "no value here", e.g. -9999.

    A source may offer ``lods``, the spacings of the decimated copies it stores, and
    ``read(key, spacing)``: ``data[key]``, for which a copy of that spacing is good enough; or
    ``read_at(at, stride)``: the same for the values at three index arrays.
    """

    wraps = True  # reads another source, ``data`` (see core.reads)

    def __init__(self, data, shape, origin=None, step=None, nodata=None, *, colors=False):
        self.data = data
        self.shape = tuple(int(n) for n in shape)
        self.origin = _triple(origin, 'origin', 0)
        self.step = _triple(step, 'step', 1, least=1)
        if len(data.shape) != 3 or len(self.shape) != 3:
            raise ValueError(f'expect 3D data, got shape {tuple(data.shape)}')
        source, self._colors = np.dtype(data.dtype), colors
        self.nodata = self._stored(nodata, source)
        covered = [((np.array([0, n - 1]) - o + (s - 1) // 2) // s, m)
                   for n, o, s, m in zip(self.shape, self.origin, self.step, data.shape)]
        if any(last < 0 or first >= m for (first, last), m in covered):
            raise ValueError(f'data of shape {tuple(data.shape)} at origin {self.origin} with step {self.step} '
                             f'lies outside the volume of shape {self.shape}')
        full = all(first >= 0 and last < m for (first, last), m in covered)
        self.dtype = source
        if source.kind in 'biu' and not colors and (not full or self.nodata is not None):
            self.dtype = np.dtype(np.float32 if source.itemsize <= 2 else np.float64)
        self.kind = getattr(data, 'kind', None)

    def _stored(self, nodata, dtype):
        if nodata is None or nodata != nodata:  # NaN is no data anyway
            return None
        if self._colors:
            raise ValueError('nodata is for values, not for RGB(A) colors (use alpha 0)')
        if dtype.kind in 'biu':
            low, high = (0, 1) if dtype.kind == 'b' else (np.iinfo(dtype).min, np.iinfo(dtype).max)
            if nodata != int(nodata) or not low <= nodata <= high:
                raise ValueError(f'nodata {nodata} cannot occur in data of type {dtype}')
            return int(nodata)
        return dtype.type(nodata).item()  # as it is rounded in the data

    @property
    def grid(self):
        """How the data lies on the volume, for ``describe``."""
        out = dict(shape=[int(n) for n in self.data.shape], origin=list(self.origin), step=list(self.step))
        return out if self.nodata is None else dict(out, nodata=self.nodata if math.isfinite(self.nodata)
                                                    else str(self.nodata))

    @property
    def source_dtype(self):
        """The type of the data itself (integers with missing values are read as floats)."""
        return np.dtype(getattr(self.data, 'source_dtype', self.data.dtype))

    @property
    def title(self):
        return getattr(self.data, 'title', None)

    @property
    def chunks(self):
        """Blocks to read at once, in samples of the volume."""
        chunks = getattr(self.data, 'chunks', None)
        return tuple(int(c) * s for c, s in zip(chunks, self.step)) if chunks else None

    @property
    def lods(self):
        """The spacings of decimated copies in the source, in samples of the volume."""
        return tuple(f * min(self.step) for f in getattr(self.data, 'lods', ()))

    @property
    def stats(self):
        """What the source says of its values, see ``Layer``."""
        return getattr(self.data, 'stats', None)

    def probe(self):
        """Some full-resolution values when the source has them to offer (its previews are averaged)."""
        values = self.data.probe() if hasattr(self.data, 'probe') else None
        return None if values is None else self._clean(np.asarray(values))

    def _clean(self, block):
        if block.dtype.kind in 'iu' and block.dtype.itemsize == 8 and self.dtype.kind == 'f' and (
                ((block > 2**53) | (block < -2**53)) & (block != (0 if self.nodata is None else self.nodata))).any():
            raise ValueError('integers beyond 2**53 cannot be kept apart in a layer with missing values; '
                             'number them anew')
        out = block.astype(self.dtype, copy=False)
        if self.nodata is not None:
            missing = block == self.nodata
            if missing.any():
                out = np.where(missing, np.array(np.nan, self.dtype), out)
        return out

    def __getitem__(self, key):
        return self.read(key)

    def read(self, key, spacing=None):
        """``self[key]``; with ``spacing``, from a decimated copy that is that coarse."""
        key = key if isinstance(key, tuple) else (key,)
        key += (slice(None),) * (3 - len(key))
        wanted, drop = [], []
        for axis, (item, n) in enumerate(zip(key, self.shape)):
            if isinstance(item, slice):
                wanted.append(np.arange(*item.indices(n)))
            else:
                i = index(item)
                if not -n <= i < n:
                    raise IndexError(f'index {i} is out of bounds for axis {axis} with size {n}')
                wanted.append(np.array([i % n]))
                drop.append(axis)
        # indices in the data, and which of them exist
        at = [(w - o + (s - 1) // 2) // s for w, o, s in zip(wanted, self.origin, self.step)]
        inside = [(a >= 0) & (a < n) for a, n in zip(at, self.data.shape)]
        size = tuple(map(len, wanted)) + ((4,) if self._colors else ())
        fill = np.nan if self.dtype.kind == 'f' else 0
        if not all(ok.any() for ok in inside):
            out = np.full(size, fill, self.dtype)
        else:
            at = [a[ok] for a, ok in zip(at, inside)]
            spacings = [int(np.abs(np.diff(a)).min()) for a in at if len(a) > 1]
            if spacing is not None:
                stride = max(1, spacing // max(self.step))
            else:
                stride = 1 if drop or not spacings else min(spacings)
            block = self._clean(self._read(at, stride))
            if all(ok.all() for ok in inside):
                out = block
            else:
                out = np.full(size, fill, self.dtype)
                out[np.ix_(*inside)] = block
        return out.reshape([n for axis, n in enumerate(size) if axis not in drop])

    def _read(self, at, stride):
        if hasattr(self.data, 'read_at'):
            return np.asarray(self.data.read_at(at, stride))
        # each sample once: a coarse sample covers several positions
        at, back = zip(*(np.unique(a, return_inverse=True) for a in at))
        steps = [np.diff(a) for a in at]
        if all(len(s) == 0 or (s == s[0]).all() for s in steps):
            key = tuple(slice(int(a[0]), int(a[-1]) + 1, int(s[0]) if len(s) else 1) for a, s in zip(at, steps))
            coarse = stride > 1 and getattr(self.data, 'lods', ())
            block = np.array(self.data.read(key, stride) if coarse else self.data[key])
        elif isinstance(self.data, np.ndarray):  # includes memory maps
            block = self.data[np.ix_(*at)]
        elif hasattr(self.data, 'oindex'):  # zarr
            block = np.asarray(self.data.oindex[tuple(at)])
        else:  # one plane at a time: the box around uneven positions may be far larger than memory
            box = tuple(slice(int(a[0]), int(a[-1]) + 1) for a in at[1:])
            pick = np.ix_(*(a - a[0] for a in at[1:]))
            block = np.stack([np.asarray(self.data[(int(i), *box)])[pick] for i in at[0]])
        for axis, b in enumerate(back):
            if len(b) != block.shape[axis] or (b != np.arange(len(b))).any():
                block = np.take(block, b.ravel(), axis=axis)
        return block
