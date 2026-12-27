"""Several labels as one label volume."""

import os

import numpy as np

from ..readers.sources import open_path


def merge_labels(parts, shape=None):
    """One label volume out of several masks and label volumes, for one ``add_mask``.

    parts: list of ``(data, value)`` or ``(data, value, above)``, e.g.
           ``[(channel, 1), (fault_probability, 2, 0.5)]``. Where ``data > above`` (0 unless
           given; never where it is NaN) the result is the class ``value``. ``value=None`` keeps
           the numbers of a label volume that already has several classes. Data is an array or
           a path (.npy, .zarr, SEG-Y, seisvol).
    shape: the shape of the volume; that of the first part unless given.

    Where parts overlap the later one is kept. Samples of no part are 0. Nothing is read or
    copied yet: each slice is merged when it is read, so the parts may be larger than memory.
    """
    return MergedLabels(parts, shape)


class MergedLabels:
    """See ``merge_labels``: a read-only array."""

    def __init__(self, parts, shape=None):
        parts = [tuple(part) for part in parts]
        if not parts or any(len(part) not in (2, 3) for part in parts):
            raise ValueError('parts must be a list of (data, value) or (data, value, above)')
        self._parts, kinds = [], []
        for data, value, *above in parts:
            if isinstance(data, (str, os.PathLike)):
                data = open_path(data)
            shape = tuple(int(n) for n in (data.shape if shape is None else shape))
            if hasattr(data, 'on_grid'):  # a seisvol layer knows where it lies
                data = data.on_grid(shape)
            if tuple(data.shape) != shape or len(shape) != 3:
                raise ValueError(f'expect 3D parts of one shape, got {tuple(data.shape)} and {shape}; for data of '
                                 'another spacing or extent use tools.on_grid first')
            if value is None:
                dtype = np.dtype(data.dtype)
                kinds.append(dtype if dtype.kind in 'iu' else np.dtype(np.uint8 if dtype.kind == 'b' else np.int32))
            else:
                if value != int(value) or value == 0:
                    raise ValueError(f'a class value is a whole number other than 0, got {value!r}')
                value = int(value)
                kinds.append(np.min_scalar_type(value))
            self._parts.append((data, value, *(above or [0])))
        self.shape = shape
        self.dtype = np.result_type(*kinds)
        if self.dtype.kind == 'f':  # int64 with uint64
            self.dtype = np.dtype(np.int64)

    @property
    def chunks(self):
        """Blocks to read at once: those of the first part that has any."""
        return next((c for c in (getattr(data, 'chunks', None) for data, *_ in self._parts) if c), None)

    def probe(self):
        """The classes, so that a thin one the preview misses still counts in the value range."""
        found = [0]
        for data, value, above in self._parts:
            if value is not None:
                found.append(value)
                continue
            some = np.asarray(data[tuple(slice(None, None, max(1, n // 64)) for n in self.shape)])
            found.extend(np.unique(some[some > above]))
        return np.unique(np.array(found, self.dtype))

    def __getitem__(self, key):
        out = None
        for data, value, above in self._parts:
            block = np.asarray(data[key])
            if out is None:
                out = np.zeros(block.shape, self.dtype)
            there = block > above
            out[there] = block[there] if value is None else value
        return out if out.ndim else out[()]
