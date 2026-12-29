"""A scene as one HTML file: ``Viewer.export_html``.

The file is the viewer page with the data it asks for: what the server sends (first message,
slices, meshes, colormaps) is stored in it, and ``web/offline.js`` answers the page's requests
from there. The page code is the served one, so what is shown is the same. ``shared`` moves the
data to files that several pages use.
"""

import base64
import html
import json
import re
import zlib

import numpy as np

from .. import colormaps
from ..server.scene import checked_patch, current_scene, kept_patch, merge_patch
from ..server.protocol import WEB_DIR, frame, init_message, lut_frames, page_title

# every script of the page, also the ones that others import: one that is missing here works in the
# served page but not in a file
MODULES = ('app.js', 'panel.js', 'viewer.js', 'input.js', 'slicecache.js', 'camera.js', 'shaders.js', 'scene.js', 'volume.js', 'geometry.js', 'custom.js', 'protocol.js',
           'colorbar.js', 'axes.js', 'figure.js',
           'vendor/three.module.js', 'vendor/three.core.js')
POSITION_STEP = 0.02      # largest step of compact mesh positions, in samples
VALUE_STEP = 1 / 2000     # largest step of compact mesh values, as a fraction of the clim


class _Streams:
    """The arrays of a geometry payload as byte planes, which zlib packs far better. Joined and
    unpacked they give the payload the page expects (``unpack`` in ``offline.js``)."""

    def __init__(self):
        self.heads, self.data = [], []

    def raw(self, data):
        self.heads.append(dict(raw=len(data)))
        self.data.append(bytes(data))

    def _planes(self, a, width, delta, **scale):
        if delta:
            a = np.diff(a, axis=0, prepend=np.zeros_like(a[:1]))
        self.heads.append(dict(rows=a.shape[0], cols=a.shape[1], width=width, delta=delta, **scale))
        self.data.append(np.ascontiguousarray(a.T).view('u1').reshape(-1, 4).T[:width].tobytes())

    def integers(self, a):
        self._planes(a.astype('<u4'), 4, True)

    def floats(self, a, tolerance=None):
        """float32 columns: exact, or in even steps of at most ``tolerance``."""
        if tolerance and a.size and np.isfinite(a).all() and not np.array_equal(a, np.rint(a)):
            lo, span = a.min(axis=0).astype(float), np.ptp(a.astype(float), axis=0)
            for width in (2, 3):
                step = span / (2 ** (8 * width) - 1)
                if step.max() <= tolerance:
                    codes = np.rint((a - lo) / np.where(step > 0, step, 1)).astype('<u4')
                    return self._planes(codes, width, True, lo=lo.tolist(), step=step.tolist())
        self._planes(a.view('<u4'), 4, False)

    def pack(self):
        head = json.dumps(self.heads).encode()
        return zlib.compress(b''.join([len(head).to_bytes(4, 'little'), head, *self.data]), 6)


def _value_step(meta):
    """How coarse values may get; exact for colors by log(value), whose lower decades are small."""
    return (meta['clim'][1] - meta['clim'][0]) * VALUE_STEP if meta['clim'] and meta.get('norm') != 'log' else None


def _geometry(asset, compact, position_step, style):
    """``style``: what the scene sets of the object, its colors decide how exact values have to be."""
    meta, payload, out = {**asset.meta, **style}, asset.payload, _Streams()
    if meta['kind'] == 'custom':  # only its script knows what is in there
        out.raw(payload)
        return out.pack()
    compact = compact and meta['kind'] == 'mesh'  # points and lines are small, and picked exactly
    parts = asset.parts()
    at = parts['positions'][1]
    out.floats(np.frombuffer(payload, '<f4', at // 4).reshape(-1, 3), position_step if compact else None)
    count, corners = (meta['triangles'], 3) if meta['triangles'] else (meta.get('segments', 0), 2)
    if count:
        faces = np.frombuffer(payload, '<u4', count * corners, at).reshape(-1, corners)
        at += faces.nbytes
        if compact and not asset.per_face():  # in the order of their vertices: small differences, the same triangles
            faces = np.take_along_axis(faces, (faces.argmin(axis=1)[:, None] + np.arange(3)) % 3, axis=1)
            faces = faces[np.lexsort(faces.T[::-1])]
        out.integers(faces.reshape(-1, 1))
    for name, (start, stop) in parts.items():
        if name in ('positions', 'faces', 'segments'):
            continue
        if start > at:
            out.raw(payload[at:start])  # padding
        image = name == 'texture' and meta['texture']['kind'] == 'image'
        if name == 'colors' or image:
            out.raw(payload[start:stop])
        else:
            values = np.frombuffer(payload[start:stop], '<f4').reshape(-1, 2 if name == 'uv' else 1)
            out.floats(values, _value_step(meta) if compact and name in ('values', 'texture') else None)
        at = stop
    if at < len(payload):
        out.raw(payload[at:])
    return out.pack()


def _mesh_layer(meta, payload, compact):
    out = _Streams()
    out.floats(np.frombuffer(payload, '<f4').reshape(-1, 1), _value_step(meta) if compact else None)
    return out.pack()


def _stops(viewer, slices, shown):
    """Per axis, the sorted positions kept: those asked for and the current ones."""
    stops = [{s['index'] for s in shown if s['axis'] == axis} for axis in range(3)]
    for key, indices in (slices or {}).items():
        axis = 'xyz'.find(key) if isinstance(key, str) and len(key) == 1 else key
        if axis not in (0, 1, 2):
            raise ValueError(f"slices: axes are 'x', 'y', 'z', got {key!r}")
        if not stops[axis]:
            raise ValueError(f"slices: the scene has no {'xyz'[axis]} slice")
        for index in np.atleast_1d(np.asarray(list(indices) if np.iterable(indices) else indices)):
            if index != int(index) or not 0 <= index < viewer.shape[axis]:
                raise ValueError(f"slices: {'xyz'[axis]} indices must be integers in [0, {viewer.shape[axis] - 1}], got {index}")
            stops[axis].add(int(index))
    return [sorted(s) for s in stops]


def _colormap_names(patch):
    """Every colormap a scene patch names."""
    if isinstance(patch, list):
        return set().union(*map(_colormap_names, patch))
    if not isinstance(patch, dict):
        return set()
    cmap = patch.get('cmap')
    own = set(cmap.values()) if isinstance(cmap, dict) else {cmap}
    return own.union(*(_colormap_names(v) for k, v in patch.items() if k != 'cmap'))


def _slice_frame(viewer, layers, axis, index, bits, fine):
    parts, scales = [], []
    for layer in layers:
        codes = layer.codes
        written = viewer.overrides.get((layer.name, axis, index))
        plane = layer.slice(axis, index) if written is None else written
        parts.append((layer.id, *codes.encode(plane, dtype=codes.wire_dtype(plane, f2=bits == 16 or layer.name in fine))))
        scales.append(codes.scale)
    header = dict(type='slice', axis=axis, index=index, stage='full', factor=1, row0=0,
                  rows_total=parts[0][1].shape[0], final=True, window=None, read_ms=0,
                  q=scales)
    return frame(header, parts, level=6, gain=1)


def build_html(viewer, slices=None, *, scene=None, bits=8, compact=True, missing='error'):
    """``(html, report)`` of a dataset, see ``Viewer.export_html``."""
    if bits not in (8, 16):
        raise ValueError('bits must be 8 or 16')
    viewer._check_show()
    patch = dict(kept_patch(viewer))
    if scene:
        patch = merge_patch(patch, checked_patch(viewer, {k: v for k, v in scene.items() if k != 'volume'}, missing)[0])
    patch.pop('volume', None)  # needs every sample: only the slices are in the file
    moved = {s['id']: s['index'] for s in patch.get('slices', ()) if 'index' in s}
    shown = [dict(vars(s), index=int(moved.get(s.id, s.index))) for s in viewer.slices]
    stops = _stops(viewer, slices, shown)
    layers, objects = list(viewer.layers), list(viewer.geometry.values())

    init = init_message(viewer, 'export', 'main', viewer)
    init.update(slices=shown, stops=stops, comparison=False, pick_events=False, change_events=False,
                scene_base=None, scene_log=[(1, patch)] if patch else [], revision=1,
                view=dict(init['view'], remember_view=False, volume={}, preview=True), preview_factors=[1])
    init['layers'] = [dict(layer, preview=True) for layer in init['layers']]

    data = {f'lut/{i}': f for i, f in enumerate(f for layer in layers for f in lut_frames(viewer, layer))}
    for layer in layers:  # one empty sample in place of the preview: slices show once they are read
        empty, dtype = (np.zeros((1, 1, 1, 4), 'u1'), 'c4') if layer.encoding == 'rgba' else (np.zeros((1, 1, 1), 'u1'), 'u1')
        data[f'preview/{layer.name}'] = frame(
            dict(type='preview', stride=max(viewer.shape), origin=[0, 0, 0]), [(0, empty, dtype)])
    names = set(colormaps.PRESETS) | _colormap_names(patch) | {a.meta.get('cmap') for a in objects}
    for layer in layers:
        names.update(layer.cmap.values() if isinstance(layer.cmap, dict) else [layer.cmap])

    sizes = dict(slices=0, objects={}, page=0)
    now = merge_patch(current_scene(viewer), patch)
    # layers whose slices need more than 8 bits: colors by log(value), contour lines
    fine = {item['name'] for item in now['layers'] if item.get('norm') == 'log' or item.get('contours')}
    styles = {item['id']: item for item in now['objects']}
    encoded = lambda b: (len(b) + 2) // 3 * 4  # in base64
    for axis in range(3):
        for index in stops[axis]:
            plane = data[f'slice/{axis}/{index}'] = _slice_frame(viewer, layers, axis, index, bits, fine)
            sizes['slices'] += encoded(plane)
    position_step = POSITION_STEP if layers else max(viewer.shape) / 50_000
    for asset in objects:
        key = f'geometry/{asset.meta["id"]}'
        style = styles[asset.meta['id']]
        packed = {key: _geometry(asset, compact, position_step, style)}
        layer_styles = {item['name']: item for item in style.get('layers', ())}
        for name, (meta, payload) in asset.layers.items():
            packed[f'{key}/{name}'] = _mesh_layer({**meta, **layer_styles.get(name, {})}, payload, compact)
            names.add(meta['cmap'])
        data.update(packed)
        sizes['objects'][asset.meta['id']] = sum(map(encoded, packed.values()))
    data.update({f'cmap/{name}': colormaps.lut(name).tobytes() for name in names - {None}})

    text = _page(patch.get('title') or page_title(viewer, '/index.html', viewer), init, data)
    sizes['page'] = len(text) - sizes['slices'] - sum(sizes['objects'].values())
    return text, dict(bytes=len(text.encode()), slices={'xyz'[a]: s for a, s in enumerate(stops) if s}, sizes=sizes)


def _page(title, init, data):
    code = {}
    for name in MODULES:
        source = (WEB_DIR / name).read_text(encoding='utf-8')
        source = source.replace('import.meta.url', "'http://geovox.invalid/'")  # answered by offline.js
        code['geovox/' + name.split('/')[-1]] = re.sub(r"from '\./(?:vendor/)?([\w.]+)'", r"from 'geovox/\1'", source)
    data = dict(data, code=zlib.compress(json.dumps(code).encode(), 9))
    first = json.dumps(init, allow_nan=False).replace('<', '\\u003c')
    body = [f'<script type="application/json" id="gv:init">{first}</script>']
    body += [f'<script type="text/plain" id="gv:{html.escape(key)}">{base64.b64encode(value).decode()}</script>'
             for key, value in data.items()]
    body.append(f'<script>\n{(WEB_DIR / "offline.js").read_text(encoding="utf-8")}</script>')
    page = (WEB_DIR / 'index.html').read_text(encoding='utf-8')
    head, start, tail = page.partition('<script type="module" src="./app.js"></script>')
    head = re.sub(r'\s*<script type="importmap">.*?</script>', '', head)  # offline.js makes the one of the file
    if not start:
        raise RuntimeError('index.html does not load app.js')
    head = re.sub(r'<title>.*?</title>', lambda _: f'<title>{html.escape(title)}</title>\n'
                  '  <!-- exported by geovox (MIT); contains three.js (MIT, https://threejs.org) -->', head, count=1)
    return head + '\n'.join(body) + tail
