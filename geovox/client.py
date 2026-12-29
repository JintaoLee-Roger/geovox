"""Python access to a running Viewer: data queries, view control and scene writes.

Every method is one request over ``/control``; it works the same from the
server machine or through an SSH port forward.

The server owns the data and the display set here; browser pages show it, update without
a reload, and keep their own view adjustments (camera, slices, styles) for what is not set.

* data (no browser needed): ``describe`` (what is served now), ``capabilities`` (what
  this version supports), ``sample``, ``stats``, ``list_views``
* display of a dataset: ``update_scene`` is checked and committed by the server and shown
  by every open page of it and pages opened later
* writes, kept with the dataset and pushed to its pages: ``upsert_points``, ``upsert_lines``, ``upsert_mesh``,
  ``upsert_mesh_layer``, ``remove_mesh_layer``, ``remove_object``, ``add_slice``,
  ``remove_slice``, ``update_slice``, ``refresh_layer``, ``add_layer``, ``remove_layer``
* one page (``view_id``, optional while one page is open): ``get_state``, ``update_page``
  (that page's view only, not kept), ``wait_ready``, ``pick``, ``convert_coordinates``,
  ``capture``; ``render_scene`` renders in a headless browser; ``colorbar`` and
  ``capture(..., colorbars=[...])`` add matplotlib colorbars to figures

Volume layers are named (``layer=None`` is the base volume), objects and slices have ids.

``pane`` selects a dataset of a comparison page (a pane or a dataset name; ``'all'`` for
every one); it may be omitted when one dataset is served. 3D data (``add_layer``,
``refresh_layer``) is passed as a path the server reads, never sent over the connection.
"""

import asyncio
import base64
import io
import json
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import numpy as np
from websockets.asyncio.client import connect
from .core.custom import read_script, split_data
from .core.urls import normalize_base_path


MESSAGE_BYTES = 2**28  # the largest message the server takes: ``CONTROL_MESSAGE_BYTES`` there
POSITIONS, INDICES = ('points', 'lines', 'vertices'), ('faces', 'segments')
ARRAYS = POSITIONS + INDICES + ('values', 'colors', 'face_values', 'face_colors', 'uv', 'texture')


def _packed(name, array):
    """The array in the smallest type that gives the server the same object."""
    if array.dtype.kind == 'f':  # map coordinates need float64, everything else is drawn as float32
        dtype = '<f8' if name in POSITIONS and array.dtype.itemsize > 4 else '<f4'
    elif name in INDICES and array.dtype.kind in 'iu' and array.size and array.min() >= 0 and array.max() < 2**32:
        dtype = '<u4'
    else:
        dtype = array.dtype.newbyteorder('<')
    return array.astype(dtype, copy=False)


def _take_arrays(args):
    """``(args, arrays)``: the numeric NumPy arrays of an object taken out of the arguments of its command, as
    ``[path, array, sizes]``; ``sizes`` of the parts, if it was a list of arrays, such as one per line."""
    arrays = []

    def rest(path, name, value):
        parts = value if isinstance(value, (list, tuple)) else [value]
        if (not parts or any(not isinstance(p, np.ndarray) or p.dtype.kind not in 'biuf' or not p.ndim for p in parts)
                or any(p.shape[1:] != parts[0].shape[1:] for p in parts)):
            return True
        whole = value if parts is not value else np.concatenate(parts)
        arrays.append([path, _packed(name, whole), None if parts is not value else [len(p) for p in parts]])
        return False

    plain = {k: v for k, v in args.items() if k not in ARRAYS or rest([k], k, v)}
    if isinstance(args.get('attributes'), dict):
        plain['attributes'] = {k: v if rest(['attributes', k], 'attributes', v) else None  # their order counts
                               for k, v in args['attributes'].items()}
    return plain, arrays


def _plain(value):
    """numpy arrays / scalars -> JSON-friendly Python values."""
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


class SceneClient:
    """Control a running geovox Viewer without installing the MCP adapter."""

    def __init__(self, url=None, token=None):
        url = urlsplit(url if url is not None else os.environ.get('GEOVOX_URL', 'http://127.0.0.1:8090'))
        scheme = {'http': 'ws', 'https': 'wss', 'ws': 'ws', 'wss': 'wss'}.get(url.scheme)
        if not scheme or not url.hostname or url.username or url.password:
            raise ValueError('use a viewer URL such as http://127.0.0.1:8090')
        # Use the public viewer URL for control, colorbars and headless rendering.
        prefix = normalize_base_path(url.path)
        self._endpoint = urlunsplit((scheme, url.netloc, prefix + '/control', '', ''))
        self._base_url = urlunsplit(('https' if scheme == 'wss' else 'http', url.netloc, prefix, '', ''))
        self._token = token if token is not None else os.environ.get('GEOVOX_CONTROL_TOKEN')

    async def _command(self, action, view_id=None, *, binary=None, attached=(), reply_timeout=60, **kwargs):
        if not self._token:
            raise RuntimeError('Set the token used by the viewer server via token or GEOVOX_CONTROL_TOKEN')
        message = dict(action=action, view_id=view_id, args=_plain(kwargs))
        if binary is not None:
            message['binary'] = dict(dtype=binary.dtype.str, shape=list(binary.shape))
        if attached:
            message['arrays'] = [dict(path=path, dtype=a.dtype.str, shape=list(a.shape), sizes=sizes)
                                 for path, a, sizes in attached]
        text = json.dumps(message, allow_nan=False)
        if len(text) > MESSAGE_BYTES:
            raise ValueError(f'{action}: the lists of numbers are too long to send as text; give NumPy arrays')
        for name, a in [('the arrays together', binary)] * (binary is not None) + [(path[-1], a) for path, a, _ in attached]:
            if a.nbytes > MESSAGE_BYTES:
                raise ValueError(f'{action}: {name} take {a.nbytes / 2**20:.0f} MB, and one message can have '
                                 f'{MESSAGE_BYTES >> 20} MB; send several objects, or add it in the program of the viewer')
        async with connect(self._endpoint, additional_headers={'Authorization': 'Bearer ' + self._token},
                           open_timeout=5, close_timeout=2, max_size=2**28) as ws:
            await ws.send(text)
            for a in [binary] * (binary is not None) + [a for _, a, _ in attached]:
                await ws.send(a.tobytes())
            reply = json.loads(await asyncio.wait_for(ws.recv(), reply_timeout))
        if 'error' in reply:
            raise RuntimeError(reply['error'])
        return reply['result']

    async def _upsert(self, action, object_id, pane, **args):
        args, arrays = _take_arrays(args)
        return await self._command(action, attached=arrays, object_id=object_id, pane=pane, **args)

    # ---------------------------------------------------------------- data
    async def list_views(self):
        """Open browser views: view_id, pane and dataset name."""
        return await self._command('list_views')

    async def describe(self):
        """What is served now: datasets (panes), shapes, axes, layers with value ranges,
        objects and open views."""
        return await self._command('describe')

    async def capabilities(self, section=None):
        """What this geovox version supports: the ``update_scene`` fields (type, range,
        read-only) and limits; ``section`` = 'camera', 'layers', ... for one part."""
        return await self._command('capabilities', section=section)

    async def sample(self, points, *, pane=None, view_id=None, layers=None, space='index'):
        """The values in the source data at [x, y, z] points (rounded to samples of the volume). A picture
        that ``update_slice`` put on a slice does not count: ``pick`` tells what a slice shows.
        ``pane`` or ``view_id`` name the dataset; needed when several are served.
        ``space='coordinate'`` takes data coordinates instead of sample indices.
        """
        return await self._command('sample', view_id, points=points, pane=pane, layers=layers, space=space)

    async def stats(self, *, pane=None, view_id=None, layers=None, axis=None, index=None, region=None,
                    exact=False):
        """Statistics, percentiles, a suggested clim and label counts.

        ``axis``/``index`` for one slice, ``region={'x': [start, stop], ...}`` for a
        box (stop excluded), neither for the whole volume. A volume above 256 Mi samples is only sampled then:
        ``complete`` is False, the counts are named ``sampled_labels`` and thin features can be missing. ``exact=True``
        reads all of it (or of a box above 64 Mi samples), which takes a while.

        For orientation; numbers to report are better computed in Python from the original data (see
        ``geovox guide``). Also with ``complete``: percentiles and ``suggested_clim`` of more than 64 Mi samples
        come from a part of them, and ``labels`` lists the 32 most frequent of up to 256 (``label_count``: of how many).
        """
        return await self._command('stats', view_id, reply_timeout=3600 if exact else 60, pane=pane,
                                   layers=layers, axis=axis, index=index, region=region, exact=exact)

    # ---------------------------------------------------------------- view
    async def get_state(self, view_id=None, *, pane=None):
        """View state of a page: camera, slices (with loaded quality), layers, objects, ...

        Without ``view_id``: the latest opened page (of ``pane`` if given).
        """
        return await self._command('get_state', view_id, **({'pane': pane} if pane else {}))

    async def update_scene(self, patch=None, *, pane=None, missing='error', origin=None, **fields):
        """Change the display of a dataset on every open page, and on pages opened later.

        ``patch`` (or keyword fields) has the shape of ``get_state``: title, camera,
        interaction, axes, slices, layers, objects, colorbar; give only what changes, e.g.
        ``update_scene(layers=[{'name': 'fault', 'visible': False}], pane='all',
        missing='skip')`` hides a layer in every dataset that has it. An invalid patch
        changes nothing and raises. Returns ``{revision, skipped, views}`` once committed;
        ``wait_ready`` waits until a page shows it.
        """
        return await self._command('update_scene', None, patch={**(patch or {}), **fields}, pane=pane,
                                   missing=missing, origin=origin)

    async def update_page(self, patch=None, *, view_id=None, missing='error', origin=None, **fields):
        """Change one page's view only (like its user would); not kept by the server.
        Same patch as ``update_scene``. Returns ``{revision, skipped}`` once the page applied it."""
        return await self._command('update_page', view_id, patch={**(patch or {}), **fields},
                                   missing=missing, origin=origin)

    async def wait_ready(self, view_id=None, *, timeout=30):
        """Wait until a page shows every change committed so far, as finely as its view needs now
        (zooming in later asks for finer samples).
        Returns ``{revision, pending}``; raises on timeout."""
        return await self._command('wait_ready', view_id, reply_timeout=timeout + 15, timeout=timeout)

    async def convert_coordinates(self, position, source='index', target='coordinate', *, view_id=None):
        """Convert a point between index, coordinate and world spaces."""
        return await self._command('convert_coordinates', view_id, position=position,
                                   **{'from': source, 'to': target})

    async def pick(self, x, y, *, view_id=None):
        """Pick at normalized screen coordinates (top left = 0, 0). On a slice with the exact values it
        shows there: of the source, or of the picture that ``update_slice`` put on it."""
        return await self._command('pick', view_id, x=x, y=y)

    async def capture(self, view_id=None, *, wait_for_detail=True, max_size=1024,
                      format='jpeg', transparent=False, trim=False, padding=12, colorbars=None,
                      colorbar_position='right', pixels=None, colorbar=False, dark_text=False):
        """Return the rendered image as a data URL, along with its scene state.

        Waits until the page shows every committed change, fully loaded (``wait_for_detail``). Check
        ``ready``: false after a timeout, the image may then lack detail.
        colorbars: layer names or value-colored object ids; matplotlib colorbars in
        the view's colormap and clim are added ``colorbar_position`` ('right' or
        'bottom') of the image (see ``geovox.output.figure``).
        pixels: 256-8000, the longer side of the image whatever the size of the page, with the
        slices read as finely as that needs; ``max_size`` is then not used.
        format 'pdf' (``pixels`` 2560 unless given): the 3D scene as an image, axes, text and
        colorbar as lines and text. colorbar: with the colorbar of the page beside the image.
        dark_text: with ``transparent``, text for a light page whatever the background is here.
        Without it, text (axes and either kind of colorbar) is light on a dark background.
        """
        if format == 'pdf' and colorbars:
            raise ValueError("a PDF has the colorbar of the page: use colorbar=True, not colorbars")
        if type(max_size) is not int or not 64 <= max_size <= 4096:
            raise ValueError('capture max_size must be an integer in [64, 4096]')
        result = await self._command(
            'capture', view_id, reply_timeout=90 if pixels is None and format != 'pdf' else 360,
            wait_for_detail=wait_for_detail, max_size=max_size, format=format, transparent=transparent,
            trim=trim, padding=padding, **({} if pixels is None else dict(pixels=pixels)),
            **(dict(colorbar=True) if colorbar else {}), **(dict(dark_text=True) if dark_text else {}),
        )
        return await self._attach_colorbars(result, colorbars, colorbar_position, dark_text)

    async def render_scene(self, datasets=None, *, scene=None, width=1280, height=900,
                           max_size=1024, wait_for_detail=True, executable_path=None,
                           format='jpeg', transparent=False, trim=False, padding=12, colorbars=None,
                           colorbar_position='right', pixels=None, colorbar=False, dark_text=False):
        """Render datasets in a headless local Chrome/Edge (no user-opened browser needed).

        colorbars / colorbar_position / pixels / colorbar / dark_text: as for ``capture``, for every image.
        """
        from .output.render import render_scenes

        if format == 'pdf' and colorbars:
            raise ValueError("a PDF has the colorbar of the page: use colorbar=True, not colorbars")
        capture = dict(max_size=max_size, wait_for_detail=wait_for_detail, format=format,
                       transparent=transparent, trim=trim, padding=padding, pixels=pixels, colorbar=colorbar, dark_text=dark_text)
        results = await render_scenes(self, self._base_url, datasets, scene=scene, width=width,
                                      height=height, capture=capture, executable_path=executable_path)
        return [await self._attach_colorbars(result, colorbars, colorbar_position, dark_text) for result in results]

    async def export_html(self, path, slices=None, *, scene=None, pane=None, bits=8, compact=True, data=None):
        """Write a dataset's scene as one HTML file on this machine, see ``Viewer.export_html``.
        Returns ``{path, bytes, slices, sizes}``."""
        if slices is not None:
            slices = {'xyz'[k] if k in (0, 1, 2) else k: list(v) if np.iterable(v) else v for k, v in slices.items()}
        result = await self._command('export_html', None, reply_timeout=600, slices=slices, scene=scene,
                                     pane=pane, bits=bits, compact=compact)
        from .output.shared import write_html
        return {**result, **write_html(path, result.pop('html'), data)}

    async def save_scene(self, path, view_id=None, *, pane=None):
        """Save what a page shows as a JSON file on this machine, see ``Viewer.save_scene``.
        Without ``view_id``: the latest opened page of the dataset, else its shared display."""
        result = await self._command('get_scene', view_id, pane=pane)
        document = result['document']
        Path(path).write_text(json.dumps(document, ensure_ascii=False), encoding='utf-8')
        return dict(path=str(path), objects=[o['id'] for o in document['objects']], left_out=result['left_out'])

    async def load_scene(self, path, *, pane=None):
        """Show a scene saved with ``save_scene`` on every page of a dataset, see ``Viewer.load_scene``."""
        document = json.loads(Path(path).read_text(encoding='utf-8'))
        return await self._command('set_scene', None, pane=pane, document=document)

    async def colorbar(self, target, *, view_id=None, pane=None, length=600, orientation='vertical',
                       font_px=14, label=None, dark_text=False):
        """PNG bytes of one colorbar for a layer (name) or a value-colored object (id).

        Uses the view's current colormap and clim when ``view_id`` is given (or one view
        is open), else the dataset's (``pane``). Its text is light when the background of that view
        is dark; ``dark_text=True``: for a light page all the same.
        """
        from .output.figure import INK, LIGHT_INK, colorbar_png

        state = None
        if view_id is not None or pane is None:
            try:
                state = await self.get_state(view_id)
            except RuntimeError:
                if view_id is not None:
                    raise
        if state is None:
            datasets = (await self.describe())['datasets']
            dataset = next((d for d in datasets if pane in (None, d['pane'], d['name'])), None)
            if dataset is None:
                raise ValueError(f"unknown dataset {pane!r}; use a pane from {[d['pane'] for d in datasets]}")
            state = dict(layers=dataset['layers'], objects=dataset.get('geometry', []))
        lut, clim, name, classes, norm = await self._colorbar_spec(state, target)
        return colorbar_png(lut, clim, label=label or name, classes=classes, norm=norm, orientation=orientation, length=length,
                            font_px=font_px, color=LIGHT_INK if state.get('info', {}).get('dark') and not dark_text else INK)

    async def _colorbar_spec(self, state, target):
        """(lut, clim, name, classes, norm) of a layer or value-colored object in a scene state."""
        layers = [l for l in state.get('layers', []) if l.get('encoding') != 'rgba']  # RGB(A): no colormap
        objects = [o for o in state.get('objects', []) if o.get('values') or o.get('color_by')]
        found = next((l for l in layers if l['name'] == target), None)
        found = found or next((o for o in objects if target in (o['id'], o.get('name'))), None)
        if found is None:
            names = [l['name'] for l in layers] + [o['id'] for o in objects]
            raise ValueError(f'no colorbar target {target!r}; use one of {names}')
        cmap = found['cmap']
        if isinstance(cmap, dict):  # per-axis colormap: the z one, else any
            cmap = cmap.get('z') or next(iter(cmap.values()))
        lut = await asyncio.to_thread(self._fetch_lut, cmap)
        return lut, found['clim'], found.get('color_by') or found.get('name') or str(target), found.get('classes'), found.get('norm') or 'linear'

    def _fetch_lut(self, cmap):
        from urllib.parse import quote
        from urllib.request import urlopen

        with urlopen(f'{self._base_url}/cmap/{quote(cmap, safe="")}', timeout=10) as response:
            return np.frombuffer(response.read(), dtype=np.uint8).reshape(256, 4)

    async def _attach_colorbars(self, result, colorbars, position, dark_text=False):
        if not colorbars:
            return result
        from PIL import Image

        from .output.figure import INK, LIGHT_INK, with_colorbars

        if isinstance(colorbars, str):
            colorbars = [colorbars]
        header, data = result['image'].split(',', 1)
        specs = [await self._colorbar_spec(result['state'], target) for target in colorbars]
        joined = with_colorbars(base64.b64decode(data), specs, position=position, format=result['format'],
                                 color=LIGHT_INK if result['state']['info']['dark'] and not dark_text else INK)
        with Image.open(io.BytesIO(joined)) as im:
            result['width'], result['height'] = im.size
        result['image'] = header + ',' + base64.b64encode(joined).decode()
        result['colorbars'] = list(colorbars)
        return result

    # -------------------------------------------------------------- writes
    # Kept with the dataset (pane; 'all' = every comparison dataset), shown by all its
    # pages now and by pages opened later. No browser needed.
    async def upsert_points(self, object_id, points, *, pane=None, **style):
        """Add or replace points (markers, picks, well samples).

        style: color, size, opacity, values + cmap/clim, colors, attributes, name, visible.
        """
        return await self._upsert('upsert_points', object_id, pane, points=points, **style)

    async def upsert_lines(self, object_id, lines, *, pane=None, **style):
        """Add or replace lines (well paths, rays, fibers): one polyline (n, 3) or a list of them.

        style: color, width (pixels), opacity, values + cmap/clim, colors, attributes, name,
        visible; per-vertex arrays as one array for all vertices or a list with one per line;
        segment_values / segment_colors: one per segment, constant along it.
        segments (m, 2): pairs of vertex indices, with ``lines`` the (n, 3) vertices, e.g. grid edges.
        """
        return await self._upsert('upsert_lines', object_id, pane, lines=lines, **style)

    async def upsert_mesh(self, object_id, vertices, faces, *, pane=None, **style):
        """Add or replace a triangle mesh (vertices in sample indices). style: color, opacity, values +
        cmap/clim (one per vertex), face_values (one per triangle), colors, face_colors, edges, ...
        as in ``Viewer.add_mesh``. Give NumPy arrays: they are sent as they are, lists as text."""
        return await self._upsert('upsert_mesh', object_id, pane, vertices=vertices, faces=faces, **style)

    async def update_arrays(self, object_id, *, positions=None, faces=None, values=None, colors=None,
                            face_values=None, face_colors=None, segment_values=None, segment_colors=None,
                            attributes=None, uv=None, texture=None, pane=None):
        """Replace arrays of an object in place, sent as one binary message: positions (n, 3),
        values (n,), colors (n, 3|4), attributes {name: (n,)}; of a mesh also face_values (m,),
        face_colors (m, 3|4), faces (m, 3), uv (n, 2), texture (same size); of lines with values per
        segment segment_values, segment_colors. With new faces a mesh may get
        another number of vertices and triangles; see ``Dataset.update_arrays``."""
        parts, chunks = [], []
        named = dict(positions=positions, faces=faces, values=values, colors=colors, face_values=face_values,
                     face_colors=face_colors, segment_values=segment_values, segment_colors=segment_colors, uv=uv,
                     texture=texture)
        named.update({'attribute:' + k: v for k, v in (attributes or {}).items()})
        for part, array in named.items():
            if array is not None:
                array = np.asarray(array)
                if part == 'texture' and array.dtype == np.uint8:
                    array = array / 255  # images travel as floats in [0, 1]
                # positions in full precision: the server subtracts the origin of map coordinates
                if part == 'faces' and (array.dtype.kind not in 'iu' or array.size and array.min() < 0):
                    raise ValueError('faces must be vertex indices')
                array = np.asarray(array, dtype={'positions': '<f8', 'faces': '<u4'}.get(part, '<f4'))
                parts.append([part, list(array.shape), array.dtype.str])
                chunks.append(np.frombuffer(array.tobytes(), np.uint8))
        if not parts:
            raise ValueError('give positions, faces, values, colors or attributes')
        return await self._command('update_arrays', None, binary=np.concatenate(chunks),
                                   object_id=object_id, arrays=parts, pane=pane)

    async def upsert_custom(self, object_id, script, data=None, *, pane=None, **options):
        """Add or replace an object that a script draws with three.js, see ``Viewer.add_custom``: a ``.js``
        file of this machine (with what it imports beside it) or its source, and a dict of data. options: name,
        visible, clip, bounds. The viewer has to allow it: ``Viewer(allow_scripts=True)``. An error of the
        script comes with ``wait_ready`` and as ``error`` of the object in ``get_state``."""
        return await self._custom('upsert_custom', data, object_id=object_id, script=read_script(script), pane=pane, **options)

    async def update_custom(self, object_id, data=None, *, script=None, pane=None):
        """Change some of the data of a custom object, or its script; only that is sent."""
        return await self._custom('update_custom', data, object_id=object_id,
                                  script=None if script is None else read_script(script), pane=pane)

    async def _custom(self, action, data, **args):
        params, arrays, files = split_data(data)
        attached = [[['arrays', key], a, None] for key, a in arrays.items()]
        attached += [[['arrays', key], np.frombuffer(content, np.uint8), None] for key, content in files.items()]
        return await self._command(action, attached=attached, data=params, files=list(files), **args)

    async def upsert_mesh_layer(self, object_id, name, values=None, *, face_values=None, pane=None, **style):
        """Color a mesh by more values, drawn over its colors: one per vertex, or ``face_values``,
        one per triangle.

        style: cmap, clim, alpha, visible. Replacing a layer keeps the style not given.
        Change style later with ``update_scene(objects=[{'id': ..., 'layers': [...]}])``.
        """
        if (values is None) == (face_values is None):
            raise ValueError('give values, one per vertex, or face_values, one per triangle')
        if values is None:
            values, style['per_face'] = face_values, True
        array = np.ascontiguousarray(values, dtype=np.float32)
        return await self._command('upsert_mesh_layer', None, binary=array, object_id=object_id,
                                   name=name, pane=pane, **style)

    async def remove_mesh_layer(self, object_id, name, *, pane=None):
        return await self._command('remove_mesh_layer', None, object_id=object_id, name=name, pane=pane)

    async def remove_object(self, object_id, *, pane=None):
        return await self._command('remove_object', None, object_id=object_id, pane=pane)

    async def add_slice(self, axis, index, *, pane=None, slice_id=None, visible=True):
        """Add a plane (axis 0/1/2 or 'x'/'y'/'z'); returns its slice_id."""
        return await self._command('add_slice', None, axis=axis, index=index, slice_id=slice_id,
                                   visible=visible, pane=pane)

    async def remove_slice(self, slice_id, *, pane=None):
        """Remove a slice added with ``add_slice`` (the first slice of an axis can only be hidden)."""
        return await self._command('remove_slice', None, slice_id=slice_id, pane=pane)

    async def update_slice(self, axis, index, data, *, layer=None, pane=None):
        """Show a 2D array instead of one layer's plane (e.g. a 2D prediction); None restores
        the source. ``layer``: a name, None = the base volume. Kept until ``refresh_layer``
        refreshes that place. The source data is not modified."""
        array = None if data is None else np.ascontiguousarray(data)
        if array is not None and array.dtype.kind == 'b':
            array = array.astype(np.uint8)
        return await self._command('update_slice', None, binary=array, axis=axis, index=index,
                                   layer=layer, pane=pane)

    async def refresh_layer(self, layer=None, *, region=None, path=None, value_range=None, clim=None, pane=None):
        """A layer's data changed (``layer``: a name, None = the base volume): pages update
        their content, their view stays. Slices written by ``update_slice`` there are dropped.
        Needed after every change of a file that is shown: nobody watches it, and pages keep
        the slices they have received.

        ``region={'x': [start, stop], ...}``: the data was changed in place there (a memmap
        or zarr array the server reads). ``path``: replace the layer's data with this .npy
        or .zarr array (the base volume's shape), read by the server; with ``value_range``
        [lo, hi] and/or ``clim`` the layer takes a new value range (pages drop their clim).
        """
        return await self._command('refresh_layer', None, layer=layer, region=region, path=path,
                                   value_range=value_range, clim=clim, pane=pane)

    async def add_layer(self, path, name=None, *, kind='mask', pane=None, **style):
        """Add a volume layer from a .npy or .zarr path the server reads (e.g. a prediction).

        kind 'mask' takes the options of ``Viewer.add_mask`` (cmap, clim, alpha, excpt,
        interp, visible, value_range), 'volume' those of a volume. At most 5 layers. Data of a
        part or a coarser spacing: ``origin`` / ``step`` in samples of the volume; ``nodata``:
        the value that means "no value"; ``classes``: ``{value: name}`` for the colorbar.
        """
        return await self._command('add_layer', None, path=str(path), name=name, kind=kind, pane=pane, **style)

    async def remove_layer(self, layer, *, pane=None):
        """Remove a volume layer (by name; not the base volume)."""
        return await self._command('remove_layer', None, layer=layer, pane=pane)
