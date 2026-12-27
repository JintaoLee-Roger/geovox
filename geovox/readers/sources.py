"""Volumes from files: which formats there are, and how to read the ones that do not say it.

``open_path`` opens a file that describes itself. ``open_volume`` also takes raw binary files
and files whose dimensions are not in the order (inline, crossline, time); what it cannot know
it asks for with ``Ask``.
"""

import json
import os
import re
import warnings
from pathlib import Path

import numpy as np

from . import seisvol
from ..core.optional import needs

RAW = ('.bin', '.dat', '.raw')
SEGY = ('.sgy', '.segy')
# the dimensions of a file, slowest first: i inline, x crossline, t time or depth
ORDERS = ('ixt', 'xit', 'itx', 'xti', 'tix', 'txi')
DTYPES = ('float32', 'float64', 'float16', 'int8', 'int16', 'int32', 'uint8', 'uint16', 'uint32')


class Ask(Exception):
    """The file does not say how to read it: ``form`` holds what is known and a guess."""

    def __init__(self, **form):
        super().__init__(f'{form["name"]}: the shape or the order of the dimensions is not known')
        self.form = form


# ------------------------------------------------------------------ files that say it
def open_path(path):
    """A read-only array from a .npy file (memory-mapped), a .zarr array, a SEG-Y file or a
    seisvol layer (``survey.slmdb/rgt/v1``; ``survey.slmdb`` is its default layer)."""
    path = Path(path)
    found = seisvol.split(path)
    if found is not None:
        return seisvol.open_layer(*found)
    suffix = path.suffix.lower()
    if suffix == '.npy':
        return np.load(path, mmap_mode='r', allow_pickle=False)
    if suffix in SEGY:
        with needs('SEG-Y files'):
            return SegyVolume(path)
    if suffix == '.zarr' or path.is_dir():
        with needs('.zarr files'):
            import zarr
            node = zarr.open(str(path), mode='r')
        if not hasattr(node, 'shape'):
            names = sorted(name for name, _ in node.arrays())
            raise ValueError(f'{path.name} is a Zarr group, not an array; open one of its arrays'
                             + (f', e.g. {path / names[0]} (it has {", ".join(names)})' if names else ': it has none'))
        return node
    if suffix in RAW:
        raise ValueError(f'{path.name}: a raw file does not say its shape; open it as '
                         'np.memmap(path, dtype, "r", shape=...)')
    raise ValueError(f'{path}: not a .npy or SEG-Y file, a .zarr array or a seisvol container')


class SegyVolume:
    """A post-stack SEG-Y file as (inline, crossline, time); missing traces are 0."""

    kind = 'seismic'

    def __init__(self, path):
        self.file = str(path)
        import cigsegy
        with warnings.catch_warnings(record=True) as told:
            warnings.simplefilter('always')  # what is no volume becomes 2D: told below
            self._segy = cigsegy.SegyNP(str(path))
            if self._segy.ndim == 2 and hasattr(cigsegy, 'inspect'):
                look = cigsegy.inspect(str(path))
                if look.shape and len(look.shape) == 3 and look.kind == 'prestack' and look.fill <= 1:
                    self._segy.close()  # shot gathers, one trace for each channel: a grid, too
                    self._segy = cigsegy.SegyNP(str(path), ndim=3)
        shape = tuple(int(n) for n in self._segy.shape)
        if len(shape) != 3:
            self._segy.close()
            raise ValueError(f'{path.name}: ' + (
                'prestack data (4D) cannot be shown' if len(shape) == 4 else
                f'not a post-stack volume ({shape[0]} traces of {shape[1]} samples). '
                + ' '.join(str(w.message) for w in told)).strip())
        self.shape, self.dtype = shape, np.dtype(self._segy.dtype)
        meta = self._segy.metainfo
        # bytes from sample to sample of a file sorted by inline: only used to choose what to read at once
        self.strides = (shape[1] * int(meta['tracesize']), int(meta['tracesize']), int(meta['esize']))
        axes = (('Inline', '', meta['start_iline'], meta['istep']), ('Crossline', '', meta['start_xline'], meta['xstep']),
                ('Time', 'ms', meta['start_time'], meta['dt'] / 1000))
        self.coordinates = [dict(name=name, unit=unit, origin=float(start), step=float(step or 1))
                            for name, unit, start, step in axes]

    def __getitem__(self, key):
        return np.asarray(self._segy[key])


# ------------------------------------------------------------------ files that do not
def has_order(path):
    """Whether the format leaves the order of the dimensions open."""
    path = Path(path)
    return seisvol.split(path) is None and path.suffix.lower() not in SEGY


def is_raw(path):
    return Path(path).suffix.lower() in RAW


def parse_order(text):
    order = re.sub(r'[\s,]', '', str(text)).lower()
    if order not in ORDERS:
        raise ValueError(f'order must be i, x and t in the order of the file, such as t,x,i; got {text!r}')
    return order


def volume_shape(shape, order):
    """(inline, crossline, time) of a file of this shape."""
    return tuple(int(shape[order.index(axis)]) for axis in 'ixt')


class Ordered:
    """Data whose dimensions are in another order, or not in native byte order, read as
    (inline, crossline, time). Nothing is copied but what is read."""

    wraps = reordered = True

    def __init__(self, data, order):
        self.data = data
        self._at = [order.index(axis) for axis in 'ixt']
        self.shape = volume_shape(data.shape, order)
        self.dtype = np.dtype(data.dtype).newbyteorder('=')
        for name in ('chunks', 'strides'):
            value = getattr(data, name, None)
            setattr(self, name, tuple(value[k] for k in self._at) if value else None)

    def __getitem__(self, key):
        key = key if isinstance(key, tuple) else (key,)
        key += (slice(None),) * (3 - len(key))
        wanted = [None] * 3
        for item, k in zip(key, self._at):
            wanted[k] = item
        left = [k for k in range(3) if isinstance(wanted[k], slice)]  # dimensions of what is read
        out = np.asarray(self.data[tuple(wanted)])
        out = out.transpose([left.index(k) for k in self._at if k in left])
        return np.array(out, self.dtype)


def open_raw(path, shape, dtype='float32', offset=0):
    """A raw binary file, C order: ``shape`` is written slowest dimension first, as for
    ``np.fromfile(path, dtype, offset=offset).reshape(shape)``."""
    path, dtype = Path(path), np.dtype(dtype)
    if dtype.newbyteorder('=').name not in DTYPES:
        raise ValueError(f'type must be one of {", ".join(DTYPES)}, with < or > for the byte order')
    shape, offset = tuple(int(n) for n in shape), int(offset)
    if len(shape) != 3 or min(shape) < 1 or offset < 0:
        raise ValueError('a raw file needs three positive dimensions and a header of 0 or more bytes')
    need, size = int(np.prod(shape, dtype=object)) * dtype.itemsize + offset, path.stat().st_size
    if need != size:
        raise ValueError(f'{path.name}: {" × ".join(map(str, shape))} {dtype.name} needs {need:,} bytes, '
                         f'the file has {size:,}')
    return np.memmap(path, dtype, 'r', offset, shape)


def _dtype_for(shape, size):
    """The usual type that makes the file exactly this large."""
    samples = int(np.prod(shape, dtype=object))
    return next((name for name, width in (('float32', 4), ('int16', 2), ('uint8', 1), ('float64', 8))
                 if samples and samples * width == size), None)


def guess_raw(path, like=None, near=None):
    """A first guess for the form: from the volume under it, the file name, or a file of the
    same size next to it. ``sure``: it accounts for every byte."""
    size = Path(path).stat().st_size
    if like and (dtype := _dtype_for(like['shape'], size)):
        return dict(shape=list(like['shape']), order=like['order'], dtype=dtype, offset=0, sure=True)
    for head, *numbers in re.findall(r'(h?)(\d+)[x_-](\d+)[x_-](\d+)', Path(path).stem):
        shape = [int(n) for n in numbers]
        if head:  # h462x951x651: fastest dimension first
            shape.reverse()
        if dtype := _dtype_for(shape, size):
            return dict(shape=shape, order='ixt', dtype=dtype, offset=0, sure=True)
    if near:
        return dict(near, sure=False)
    return dict(shape=[None] * 3, order='ixt', dtype='float32', offset=0, sure=False)


def open_volume(path, given=None, *, saved=None, like=None, near=None, ask=True):
    """``(data, how)`` with data as (inline, crossline, time).

    given: what the user said (shape, dtype, offset, order); saved: what was said for this file
    before; like: the volume it goes over, as ``dict(shape, order, volume)`` with the shape in
    the file and (inline, crossline, time). ``how`` is what was used, None for a format that
    says it. With ``ask`` a raw file seen for the first time raises ``Ask``, guess or not.
    """
    path = Path(path)
    if not has_order(path):
        if given:
            raise ValueError(f'{path.name}: the format says its shape and the order of its dimensions')
        return open_path(path), None
    raw = is_raw(path)
    said = dict(given or {})
    if raw:
        size = path.stat().st_size
        if 'shape' not in said and saved and saved.get('size') == size:
            said = {**saved, **said}
        if 'shape' not in said:
            guess = guess_raw(path, like, near)
            if ask or not guess['sure']:
                raise Ask(name=path.name, raw=True, size=size, orders=list(ORDERS), **{**guess, **said})
            said = {**guess, **said}
        how = dict(shape=[int(n) for n in said['shape']], dtype=said.get('dtype') or 'float32',
                   offset=int(said.get('offset') or 0), size=size)
        data = open_raw(path, how['shape'], how['dtype'], how['offset'])
    else:
        said = said or dict(saved or {})
        data = open_path(path)
        if len(data.shape) != 3:  # colors, or nothing that can be shown
            return data, None
        how = dict(shape=[int(n) for n in data.shape])
    order = parse_order(said['order']) if said.get('order') else None
    if like and not (given and order):
        fits = [o for o in ORDERS if volume_shape(how['shape'], o) == tuple(like['volume'])]
        order = next((o for o in (order, like['order'], 'ixt') if o in fits), fits[0] if len(fits) == 1 else None)
        if order is None and fits:
            if not ask:
                raise ValueError(f'{path.name}: several orders of the dimensions fit ({", ".join(fits)}); say which')
            raise Ask(name=path.name, raw=False, orders=fits, order=fits[0], shape=how['shape'],
                      keep={k: how[k] for k in ('shape', 'dtype', 'offset') if raw})
    how['order'] = order or 'ixt'
    if how['order'] != 'ixt' or not np.dtype(data.dtype).isnative:
        data = Ordered(data, how['order'])
    return data, how


class Remembered:
    """What was said about files, kept in ``~/.geovox/files.json``."""

    LIMIT = 2000  # files; the oldest are dropped

    def __init__(self, path=None):
        self.path = Path(path or Path.home() / '.geovox' / 'files.json')

    def _read(self):
        try:
            files = json.loads(self.path.read_text(encoding='utf-8'))
            return {k: v for k, v in files.items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            return {}

    def get(self, path):
        return self._read().get(str(path))

    def near(self, path):
        """The last raw file of the same size in the same folder."""
        size, folder = Path(path).stat().st_size, os.path.dirname(path)
        found = [v for k, v in self._read().items() if v.get('size') == size and os.path.dirname(k) == folder]
        return found[-1] if found else None

    def put(self, path, how):
        files = self._read()
        if files.get(str(path)) == how or (how == dict(shape=how['shape'], order='ixt') and str(path) not in files):
            return  # known, or nothing that the file does not say itself
        files.pop(str(path), None)
        files[str(path)] = how
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_name(f'{self.path.name}.{os.getpid()}')
        part.write_text(json.dumps(dict(list(files.items())[-self.LIMIT:]), indent=1), encoding='utf-8')
        os.replace(part, self.path)
