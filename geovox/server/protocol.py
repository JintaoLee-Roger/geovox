"""What the server and a page say to each other.

Binary frame layout (server -> client)::

    [uint32 little-endian header_len][header JSON utf-8][pad to 8][payload ...]

header = {"type": "preview" | "slice" | "lut", ..., "parts": [
    {"layer": id, "offset": int, "nbytes": int, "dtype": str, "shape": [...],
     "z": bool  # zlib-compressed (browser: DecompressionStream('deflate'))}]}

The sample encodings (dtype) are described in ``core.layer``.

Slices are progressive: a coarse frame first (stage='coarse'), then the
requested level in row strips (stage='full'). Strips stop as soon as a newer
request for the same axis arrives, so a big slice never blocks the pipe.

Client -> server messages are JSON text:
    {"type": "slice", "axis": 0|1|2, "index": int, "req": int,
     "factor": int,            # decimation wanted (1 = full res), or
     "max_px": int,            # samples needed along the longest in-plane axis
     "f2": [layer ids]}        # u8 layers that need 'q2' precision
    {"type": "ack", "bytes": int}   # sent for every binary frame received (flow control)
    {"type": "ready" | "pick" | "change" | "message" | "scene_reply", ...}
Server -> client JSON messages: ``init``, ``scene_command`` (a request the page answers with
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


def frame(header: dict, arrays, *, compress=True, level=1, gain=0.8) -> bytes:
    """arrays: [(layer_id, array, dtype_tag)]; parts are zlib'd (``level``) when that makes them
    smaller than ``gain`` times their size."""
    parts, chunks, offset = [], [], 0
    for layer_id, arr, dtype in arrays:
        b = arr.tobytes()
        z, filt = False, None
        if compress and len(b) > 4096:
            if dtype == 'u2':  # smooth codes: deltas are small, their high bytes mostly 0
                c = zlib.compress(_delta_split(arr), level)
                filt = 'ds'
            else:
                c = zlib.compress(b, level)
            if len(c) < gain * len(b):
                b, z = c, True
            else:
                filt = None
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
        origin=None if viewer._origin is None else viewer._origin.tolist(), pos=viewer.pos, view=viewer.view,
        slice_axes=viewer.slice_axes, slice_ids=viewer.slice_ids,
        hidden_slices=sorted(viewer.hidden_slices), compression=viewer.compression,
        layers=[l.meta() for l in viewer.layers], cmaps=colormaps.PRESETS,
        view_id=view_id, pane=pane, comparison=bool(hub._comparison), coordinates=viewer.coordinates,
        scene_base=viewer.scene_base, scene_log=viewer.scene_log, revision=viewer._revision,
        instance=viewer._instance, layout=_layout(viewer, hub), patch_fields=fields.PATCH,
        geometry=[a.meta for a in viewer.geometry.values()],
        preview_factors=viewer._preview_factors, preview_box=viewer._base_box if viewer.layers else None,
        preview_target=region.PREVIEW_TARGET)
