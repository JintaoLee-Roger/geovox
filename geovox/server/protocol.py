"""What the server and a page say to each other.

Binary frame layout (server -> client)::

    [uint32 little-endian header_len][header JSON utf-8][pad to 8][payload ...]

header = {"type": "preview" | "slice" | "lut", ..., "parts": [
    {"layer": id, "offset": int, "nbytes": int, "dtype": str, "shape": [...],
     "z": bool,  # zlib-compressed (browser: DecompressionStream('deflate'))
     "filter": "ds" | "d" | "dd"  # compressed as differences, see _delta_split and _differences}]}

The sample encodings (dtype) are described in ``core.layer``.

A slice that is read quickly is sent as a coarse frame (stage='coarse'), then as strips of rows of
the requested level (stage='full', the last one 'final'). One that takes longer comes as it is read:
a decimated copy if there is one (stage='lod', 'spacing' its step), then blocks (stage='part', at
'row0', 'col0'; 'show' ends a batch; 'read': how far it is read by then, see ``core.reads.Blocks``).
A new 'epoch' of a slice replaces what was sent of it before. 'uids' and 'q' name, per part, the
layer and its quantization [qlo, qscale]. A newer request for the same slice
replaces the older one, so a big slice never blocks the pipe. On purpose one that is nearly complete is still
finished: during a drag the user sees full detail now and then instead of never (``slices.SliceFeed``); the
page drops what comes too late.

Client -> server messages are JSON text:
    {"type": "slice", "axis": 0|1|2, "slot": int, "index": int, "req": int,
     "factor": int,            # decimation wanted (1 = full res), or
     "max_px": int,            # samples needed along the longest in-plane axis
     "f2": [layer ids],        # u8 layers that need 'q2' precision
     "layers": [uids],         # the layers that are shown; others are not read
     "live": bool, "moved": bool,  # being dragged; moved by the user
     "held": int}              # 'epoch' of the parts that the page has of this place already
    {"type": "slice_moved", "slot": int}  # it has left its place, or is hidden: stop reading
    {"type": "ack", "bytes": int}   # sent for every binary frame received (flow control)
    {"type": "ready" | "pick" | "change" | "message" | "scene_reply", ...}
Server -> client JSON messages: ``init``, ``slice_failed`` (it could not be read), ``preview_ready``
(of a large file, read while the page was open), ``scene_command`` (a request the page answers with
``scene_reply``) and dataset pushes (``scene_update``, ``layer_added``, ...), each with the
dataset ``revision`` it commits; see ``live.Dataset``. These are internal: applications use
``Dataset`` / ``Page``, ``SceneClient`` or the embed API.
Colormap changes are fetched over HTTP (/cmap/<name>). Malformed messages are
logged and ignored; they never close the connection.
"""

import functools
import hashlib
import json
import struct
import zlib
from pathlib import Path

import numpy as np

from .. import colormaps
from ..core import fields, region

WEB_DIR = Path(__file__).parents[1] / 'web'


def _delta_split(codes):
    """uint16 codes -> differences along the last axis (mod 2**16), low bytes then high bytes."""
    c = np.ascontiguousarray(codes, dtype='<u2')
    d = np.empty_like(c)
    d[..., 0] = c[..., 0]
    np.subtract(c[..., 1:], c[..., :-1], out=d[..., 1:])  # wraps around
    return d.view(np.uint8).reshape(-1, 2).T.tobytes()


def _huffman(b, _level):
    z = zlib.compressobj(1, zlib.DEFLATED, 15, 9, zlib.Z_HUFFMAN_ONLY)
    return z.compress(b) + z.flush()


def _differences(codes):
    """Bytes as differences to the row (trace) before, and those as differences along the rows too
    (both mod 256): of seismic data they are small, so they take a fifth to a third less."""
    rows = np.ascontiguousarray(codes).reshape(-1, codes.shape[-1])
    across = np.empty_like(rows)
    across[:1] = rows[:1]
    np.subtract(rows[1:], rows[:-1], out=across[1:])
    both = np.empty_like(rows)
    both[:, :1] = across[:, :1]
    np.subtract(across[:, 1:], across[:, :-1], out=both[:, 1:])
    return across, both


def _pack(arr, dtype, b, level, gain):
    """(filter, compressed bytes) of an array, ``b`` its bytes; (None, None) when that is not worth it.
    A few pieces tell how to compress and whether: noisy samples hardly get smaller."""
    ways = [(None, b, zlib.compress)]
    if dtype == 'u2':  # smooth codes: deltas are small, their high bytes mostly 0
        ways = [('ds', _delta_split(arr), zlib.compress)]
    elif dtype == 'u1' and arr.ndim > 1 and arr.shape[-1] > 1:
        across, both = _differences(arr)
        ways += [('d', across.tobytes(), _huffman), ('dd', both.tobytes(), _huffman)]
    if len(b) >= 2 ** 16:
        step = len(b) // 8

        def tried(way):
            some = b''.join(way[1][i * step:i * step + 2048] for i in range(8))
            return len(way[2](some, 1)) / len(some)

        best = min(ways, key=tried)
        if tried(best) > gain + 0.05:
            return None, None
        ways = [best]
    filt, c = min(((filt, press(data, level)) for filt, data, press in ways), key=lambda x: len(x[1]))
    return (filt, c) if len(c) < gain * len(b) else (None, None)


def frame(header: dict, arrays, *, compress=True, level=1, gain=0.9) -> bytes:
    """arrays: [(layer_id, array, dtype_tag)]; parts are zlib'd (``level``) when that makes them
    smaller than ``gain`` times their size."""
    parts, chunks, offset = [], [], 0
    for layer_id, arr, dtype in arrays:
        b = arr.tobytes()
        filt, c = _pack(arr, dtype, b, level, gain) if compress and len(b) > 4096 else (None, None)
        z, b = c is not None, b if c is None else c
        part = dict(layer=layer_id, offset=offset, nbytes=len(b), dtype=dtype, shape=list(arr.shape), z=z)
        if filt:
            part['filter'] = filt
        parts.append(part)
        chunks.append(b)
        pad = (-len(b)) % 8
        if pad:
            chunks.append(b'\0' * pad)
        offset += len(b) + pad
    header = dict(header, parts=parts)
    hb = json.dumps(header).encode()
    pad = (-(4 + len(hb))) % 8
    return struct.pack('<I', len(hb) + pad) + hb + b' ' * pad + b''.join(chunks)


@functools.lru_cache(maxsize=1)
def _code_version():
    """Hash of the page code: a page served by other code reloads when it reconnects."""
    h = hashlib.sha1()
    for f in sorted(WEB_DIR.rglob('*')):
        if f.is_file():
            h.update(f.name.encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:12]


def _short(text, limit):
    """One line of at most ``limit`` characters, ending in an ellipsis when cut."""
    text = ' '.join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def page_title(hub, path, view):
    """Tab title: the Viewer's ``title``, else its dataset name(s), shortened."""
    if path == '/compare.html':
        if hub.title:
            return hub.title
        names = [_short(v.name, 30) for v in hub._comparison.values()]
        return _short(' vs '.join(names), 60) + ' · geovox' if names else 'geovox · Compare'
    if view is None:
        return hub.title or 'geovox'
    if view.title:
        return view.title
    return _short(view.name, 40) + ' · geovox' if view.layers or view.geometry else 'geovox'


def lut_frames(viewer, layer):
    per_axis = layer.cmap.items() if isinstance(layer.cmap, dict) else [(None, layer.cmap)]
    return [frame(dict(type='lut', layer=layer.id, cmap=name, axis=None if axis is None else 'xyz'.index(axis)),
                   [(layer.id, colormaps.lut(name), 'u1')], compress=viewer.compression == 'auto')
            for axis, name in per_axis]  # axis None: every slice; 'x'/'y'/'z': that orientation


def _layout(viewer, hub):
    """What a page cannot follow in place: the comparison layout, the volume's grid, the
    Viewer's settings and the geovox code. A page that reconnects to another layout reloads."""
    key = json.dumps([_code_version(), list(hub._comparison), viewer.shape,
                      viewer.view, viewer.coordinates], sort_keys=True, default=str)
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def init_message(viewer, view_id, pane, hub):
    """What a page starts from (see also ``export``, which writes it into a file)."""
    return dict(
        type='init', name=viewer.name, shape=viewer.shape,
        origin=None if viewer._origin is None else viewer._origin.tolist(), view=viewer.view,
        slices=[vars(s) for s in viewer.slices], compression=viewer.compression,
        layers=[l.meta() for l in viewer.layers], cmaps=colormaps.PRESETS,
        view_id=view_id, pane=pane, comparison=bool(hub._comparison), coordinates=viewer.coordinates,
        scene_base=viewer.scene_base, scene_log=viewer.scene_log, revision=viewer._revision,
        instance=viewer._instance, layout=_layout(viewer, hub), patch_fields=fields.PATCH,
        geometry=[a.meta for a in viewer.geometry.values()],
        preview_factors=viewer._preview_factors, preview_box=viewer._base_box if viewer.layers else None,
        preview_target=region.PREVIEW_TARGET)
