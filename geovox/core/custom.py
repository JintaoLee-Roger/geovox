"""Custom objects: what a script of the user draws with three.js, and the data it gets.

The page runs the script (``web/custom.js``); here its source and data are packed. An object of this
kind sits among the points, lines and meshes of a viewer and has the parts of ``Geometry`` that
serving, removing and exporting use. What the data mean is up to the script.
"""

import json
import re
from collections.abc import Mapping
from pathlib import Path

import numpy as np

from .geometry import RECENT_BYTES

# arrays the browser has a type for; nothing is converted silently
DTYPES = ('i1', 'u1', 'i2', 'u2', 'i4', 'u4', 'f4', 'f8')
HINTS = {'i8': "int64: a browser draws 32-bit integers, use .astype('uint32') or 'int32'",
         'u8': "uint64: a browser draws 32-bit integers, use .astype('uint32')",
         'f2': "float16: use .astype('float32')", 'b1': "bool: use .astype('uint8')"}
# import ... from './x.js', export ... from './x.js', import './x.js', import('./x.js')
_IMPORT = re.compile(r'''(\bfrom\s*|\bimport\s*\(?\s*)(['"])(\.{1,2}/[^'"\n]+)\2''')
_LINK = 'geovox-module:'  # in the packed source: + the number of the imported module


def read_script(script):
    """The modules of a script, each after those it imports, the script last: ``[{name, source}]``.

    ``script``: a path of a ``.js`` file (``Path``, or a string that ends in .js), or the source itself. Files
    that it imports by a relative path (``import {f} from './lib/f.js'``) are packed with it, and theirs."""
    if isinstance(script, list):  # packed already, by a client
        return _checked(script)
    if isinstance(script, Path) or isinstance(script, str) and '\n' not in script and script.strip().endswith('.js'):
        entry = Path(script).resolve()
        if not entry.is_file():
            raise FileNotFoundError(f'no script {entry}')
    elif isinstance(script, str) and script.strip():
        if found := _IMPORT.search(script):
            raise ValueError(f'the script imports {found[3]!r}: only a script given as a file can import files beside it')
        return [dict(name='script', source=script)]
    else:
        raise ValueError('script must be a .js file or JavaScript source')
    modules, numbers = [], {}  # file -> its number, None while its own imports are read

    def add(file, by=None):
        if file in numbers:
            if numbers[file] is None:
                raise ValueError(f'{by.name} and {file.name} import each other, which a packed script cannot do')
            return numbers[file]
        if not file.is_file():
            raise FileNotFoundError(f'{by.name} imports {file}, which does not exist')
        numbers[file] = None
        source = _IMPORT.sub(lambda m: f'{m[1]}{m[2]}{_LINK}{add((file.parent / m[3]).resolve(), file)}{m[2]}',
                             file.read_text(encoding='utf-8'))
        numbers[file] = len(modules)
        modules.append(dict(name=file.name, source=source))
        return numbers[file]

    add(entry)
    return modules


def _checked(modules):
    if not modules or any(not isinstance(m, dict) or set(m) != {'name', 'source'}
                          or not all(isinstance(x, str) for x in m.values()) for m in modules):
        raise ValueError('a packed script is a list of {name, source}')
    return modules


def split_data(data):
    """``(params, arrays, files)`` of the ``data`` of a custom object: numeric arrays, bytes, and the rest,
    which has to be JSON (numbers, text, lists, dicts of them)."""
    if data is None:
        return {}, {}, {}
    if not isinstance(data, Mapping) or any(not isinstance(k, str) or not k for k in data):
        raise ValueError('data must be a dict with names as keys')
    params, arrays, files = {}, {}, {}
    for key, value in data.items():
        if isinstance(value, np.ndarray) and value.ndim:
            kind = value.dtype.str[1:]
            if kind not in DTYPES:
                raise ValueError(f'data[{key!r}] is {HINTS.get(kind, f"{value.dtype}, which a browser has no type for")}')
            arrays[key] = np.ascontiguousarray(value, value.dtype.newbyteorder('<'))
        elif isinstance(value, (bytes, bytearray, memoryview)):
            files[key] = bytes(value)
        else:
            params[key] = _json(key, value)
    return params, arrays, files


def _json(key, value):
    def plain(x):
        if isinstance(x, np.generic) or isinstance(x, np.ndarray) and not x.ndim:
            return x.item()
        raise TypeError(f'{type(x).__name__}; arrays and bytes have to be items of data themselves, not inside a list or dict')

    try:
        return json.loads(json.dumps(value, default=plain, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ValueError(f'data[{key!r}] cannot be sent: {exc}') from None


class Custom:
    """A script with its data. ``meta['params']``: the plain values; the arrays, the files and the
    script are parts of ``payload``, so that each can be sent alone."""

    def __init__(self, object_id, script, data=None, *, name=None, visible=True, clip=True, bounds=None):
        params, arrays, files = split_data(data)
        self._bounds = None if bounds is None else np.asarray(bounds, dtype=np.float64)
        if self._bounds is not None and (self._bounds.shape != (2, 3) or not np.isfinite(self._bounds).all()
                                         or (self._bounds[0] > self._bounds[1]).any()):
            raise ValueError('bounds must be ((x0, y0, z0), (x1, y1, z1)), the lower corner first')
        self.meta = dict(id=object_id, name=str(name or object_id), kind='custom', visible=bool(visible), clip=bool(clip),
                         origin=None, params=params)
        self.layers, self.recent, self.exact = {}, [], None
        self._parts = {'script': self._script(script)}
        self._shapes = {}
        self._store(arrays, files)
        self._pack()

    @staticmethod
    def _script(script):
        return json.dumps(read_script(script), ensure_ascii=False).encode()

    def _store(self, arrays, files):
        for key, array in arrays.items():
            self._parts['data:' + key], self._shapes[key] = array.tobytes(), (array.dtype.str[1:], list(array.shape))
        for key, content in files.items():
            self._parts['data:' + key], self._shapes[key] = content, ('bytes', [len(content)])

    def _pack(self):
        self._spans, at = {}, 0
        for name, content in self._parts.items():
            self._spans[name] = (at, at + len(content))
            at += len(content)
        self.payload = b''.join(self._parts.values())
        # the parts are not kept twice: views of the payload
        view = memoryview(self.payload)
        self._parts = {name: view[a:b] for name, (a, b) in self._spans.items()}
        self.meta.update(nbytes=len(self.payload), script_bytes=self._spans['script'][1],
                         data=[dict(name=key, dtype=dtype, shape=shape, at=self._spans['data:' + key][0],
                                    nbytes=len(self._parts['data:' + key]))
                               for key, (dtype, shape) in self._shapes.items()])

    def update(self, data=None, script=None):
        """Replace some of the data, or the script; returns the names of what changed: 'script', 'data:<name>'
        (arrays, files) and 'param:<name>'. Everything is checked before anything changes."""
        params, arrays, files = split_data(data)
        if script is None and not params and not arrays and not files:
            raise ValueError('give data, a script or both')
        new = None if script is None else self._script(script)
        for key in params:  # it was an array before
            if self._shapes.pop(key, None) is not None:
                del self._parts['data:' + key]
        sent = [*arrays, *files]
        self.meta['params'] = {k: v for k, v in {**self.meta['params'], **params}.items() if k not in sent}
        if new is not None:
            self._parts['script'] = new
        self._store(arrays, files)
        if sent or new is not None or len(self._parts) != len(self._spans):
            self._pack()
        return (['script'] if script is not None else []) + ['data:' + k for k in sent] + ['param:' + k for k in params]

    # ---- as Geometry
    def parts(self):
        return self._spans

    def bounds(self):
        """The box given, None without one: only the script knows what it draws."""
        return None if self._bounds is None else (self._bounds[0], self._bounds[1])

    def move_origin(self, origin):
        """Without a volume positions count from a corner of the scene; the page moves the whole object."""
        self.meta['origin'] = [float(x) for x in origin]

    def keep_version(self, version, payload, parts):
        """As ``Geometry.keep_version``; a change of plain values keeps the payload, which then costs nothing."""
        self.recent.append((version, payload, parts))
        while sum({id(p): len(p) for _, p, _ in self.recent if p is not self.payload}.values()) > RECENT_BYTES:
            del self.recent[0]
        del self.recent[:-50]
