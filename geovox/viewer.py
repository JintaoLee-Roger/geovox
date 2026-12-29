"""The ``Viewer``: what is shown (volumes, objects, display) and the calls to show it."""

import base64
import contextlib
import itertools
import json
import math
import os
import re
import secrets
from collections.abc import Mapping
from functools import partial
from inspect import iscoroutinefunction
from operator import index
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from uuid import uuid4

import numpy as np
from matplotlib.colors import to_hex

from . import colormaps
from .core import fields, region
from .core.grid import OnGrid, check_data
from .core.custom import Custom
from .core.geometry import Geometry, polylines
from .core.layer import MAX_VOLUME_LAYERS, Layer, RGBVolume, class_names
from .core.urls import normalize_base_path
from .readers.sources import open_path
from .server.live import Dataset
from .server.previews import Previews
from .server.server import Server


class Viewer:
    """Browser viewer for one 3D volume plus overlays.

    Arrays are indexed data[x (inline), y (crossline), z (time/depth)].

    ``title`` is the browser tab title; by default the dataset name (shortened) plus
    " · geovox", and for a comparison page the dataset names joined by " vs ". It can
    be changed later with ``viewer.title = ...`` (next page load) or
    ``update_scene(title=...)`` (live).

    While it runs, ``viewer.dataset(pane)`` changes the data and display of a dataset for
    every page, ``viewer.page(view_id)`` acts on one open page (see ``geovox/GUIDE.md``).

    ``remember_view``: a reloaded browser tab restores its own camera, slices and styles
    (per tab; a new tab starts from the server's display). Display changes made by
    ``update_scene`` after the tab saved its view take precedence. When the program was started
    again, an open tab reloads, shows what the new one says and keeps only the camera and slices.

    ``controls=False`` hides Settings and turns off the keys that change the display (z, f, d),
    for showing a scene to others: they can still turn, zoom and move slices. It is a matter of
    the page, not access control.

    ``credit=False`` removes the small "Powered by geovox" link from the corner of the page and of
    exported files. Images never have it.

    ``colorbar``: the volume layer (name) or value-colored object (id) whose colorbar is
    shown; ``'auto'`` = the base volume (none when it is RGB(A)), None = no colorbar.

    ``axes``: True shows the axes (ticks on the outer box edges, axis names, grid lines
    on the back faces, orientation widget); a dict shows them with options and can add a
    box frame, a position badge on each slice and slice outlines, e.g.
    ``axes=dict(labels='index', badges=True, grid=False)``; see ``update_scene(axes=...)``
    and ``fields.AXES``. Default: hidden.

    ``clip``: the first clip, e.g. ``clip=dict(z=[0, 90])`` (sample indices kept; fields as
    ``update_scene(clip=...)``). Its box is also the region that is read: previews and slices
    cover only that part until the clip changes, so a large volume opens fast on a part of it.

    ``volume_rendering``: True also shows the volume as a translucent cloud; a dict does so with
    options, e.g. ``volume_rendering=dict(opacity=[0.6, 1], density=0.2)`` (fields as
    ``update_scene(volume=...)``). It needs every sample of the volume, or of the clip box, on the
    graphics card: an error when they do not fit. Settings has its switch and values once it has been on.

    ``preview=False`` reads no preview of the volumes: only the slices that are looked at (and what
    volume rendering needs, if it is on). For a chunked file without coarser levels a preview means
    reading nearly all of it. A slice shows zeros until its samples come; the value range is an
    estimate from a few traces, so give ``value_range`` or ``clim`` when you know them.

    Set ``base_path='/viewer'`` to mount the viewer beside a host app on the
    same origin. Forward requests under that prefix with the original path
    and Host, including WebSocket upgrades. The empty prefix serves at /.

    ``host_dir``: a directory with your own page (index.html, scripts, styles) that embeds
    the views; served at ``/app/`` on the viewer's origin, and ``/`` opens it. Same origin:
    no second server and no ``embed_origins``. Its files are public to whoever reaches the
    port, like the viewer; with ``on_message`` the page calls back into Python.

    ``allow_scripts=True``: whoever has the control token may also send scripts of custom objects
    (``SceneClient.upsert_custom``, MCP). They run in the browser of everyone who has the page open. This
    program itself can always add them (``add_custom``).
    """

    _server_class = Server

    def __init__(self, host='127.0.0.1', port=8090, axis_scales=(1, 1, 1),
                 fov=30, bg='#ffffff', coordinates=None, control_token=None,
                 mesh_lighting=True, mesh_dynamic_light=True, *, camera=None,
                 slice_visible=(True, True, True), intersection_lines=True,
                 line_color='#ffffff', line_width=1.5,
                 drag_mode=False, full_res_drag=False, lighting=None, antialias=True, panel_open=False, controls=True, credit=True,
                 show_probe=False, show_pick=True, compression='auto', embed_origins=(), colorbar='auto', base_path='',
                 title=None, remember_view=True, host_dir=None, axes=False, clip=None, volume_rendering=False, preview=True,
                 allow_scripts=False):
        self.host, self.port = host, port
        self._host_dir = None
        if host_dir is not None:
            self._host_dir = Path(host_dir).resolve()
            if not (self._host_dir / 'index.html').is_file():
                raise ValueError(f'host_dir needs an index.html: {self._host_dir}')
        self.title = None if title is None else str(title)
        self.base_path = normalize_base_path(base_path)
        self.layers: list[Layer] = []
        self.shape = None
        self.slices: list[region.Slice] = []
        if compression not in ('auto', 'none'):
            raise ValueError("compression must be 'auto' or 'none'")
        self.compression = compression
        self._embed_origins = {self._web_origin(origin) for origin in embed_origins}
        axis_scales = self._vector(axis_scales, 'axis_scales')
        if not all(axis_scales):
            raise ValueError('axis scales must be nonzero')
        fov, line_width = float(fov), float(line_width)
        if not 1 <= fov <= 179 or not math.isfinite(line_width) or line_width <= 0:
            raise ValueError('fov must be in [1, 179] and line_width must be positive')
        slice_visible = list(map(bool, slice_visible))
        if len(slice_visible) != 3:
            raise ValueError('slice_visible must have three entries')
        try:  # normalize to hex: the browser does not know every matplotlib color name
            bg, line_color = to_hex(bg), to_hex(line_color)
        except ValueError as exc:
            raise ValueError(f'invalid color: {exc}') from None
        if colorbar is not None and not isinstance(colorbar, str):
            raise ValueError("colorbar must be 'auto', None, a layer name or a value-colored object id")
        self.allow_scripts = bool(allow_scripts)
        self.view = dict(axis_scales=axis_scales, fov=fov, bg=bg, colorbar=colorbar,
                         camera=self._camera(camera), slice_visible=slice_visible,
                         intersection_lines=bool(intersection_lines), line_color=line_color,
                         line_width=line_width, drag_mode=bool(drag_mode), full_res_drag=bool(full_res_drag),
                         lighting=self._lighting(lighting), antialias=bool(antialias),
                         panel_open=bool(panel_open), controls=bool(controls), credit=bool(credit), show_probe=bool(show_probe),
                         show_pick=bool(show_pick),
                         mesh_lighting=bool(mesh_lighting),
                         mesh_dynamic_light=bool(mesh_dynamic_light), remember_view=bool(remember_view), preview=bool(preview),
                         axes=self._axes(axes), clip=self._clip(clip), volume=self._volume_rendering(volume_rendering))
        self.coordinates = self._coordinates(coordinates)
        self._has_units = coordinates is not None
        self._origin = None       # without a volume: position of the scene's index 0, set by show()
        self.geometry = {}     # registered objects, plus persistent runtime writes
        self.overrides = {}    # (layer name, axis, index) -> 2D array written by update_slice
        self._runtime_pending = {}  # object_id -> version of an upsert in progress
        self._pick_callbacks = []
        self._change_callbacks = []
        self._message_callbacks = []
        self.scene_log = []       # [(revision, patch)] of update_scene, applied by every new page
        self.scene_base = None    # (revision, patch): older patches merged into one
        self._revision = 0        # counts the committed changes of this dataset
        self._instance = uuid4().hex[:12]  # this Viewer object: pages tell a restarted server apart
        self._uids = itertools.count(1)
        self._layer_lock = None   # asyncio.Lock of the layer changes, made in the server loop
        self._previews = Previews(self)
        self._comparison = {}
        self._comparison_options = dict(grid=[2, 2], cache_size=None, mode='grid', linked=True, initial_index=0)
        self._server = self._server_class(self, control_token if control_token is not None
                                          else os.environ.get('GEOVOX_CONTROL_TOKEN'))

    @staticmethod
    def _web_origin(value):
        url = urlsplit(value)
        if (url.scheme not in ('http', 'https') or not url.hostname or url.username
                or url.password or url.path not in ('', '/') or url.query or url.fragment):
            raise ValueError('embed origin must be an HTTP(S) origin')
        host = f'[{url.hostname}]' if ':' in url.hostname else url.hostname
        default_port = 443 if url.scheme == 'https' else 80
        authority = f'{host}:{url.port}' if url.port not in (None, default_port) else host
        return urlunsplit((url.scheme, authority, '', '', ''))

    def embed_url(self, base_url, *, pane='main', parent_origin=None, controls=True):
        """Return an iframe URL from the browser-facing viewer address.

        The same-origin JS bridge needs no parent origin parameter. Supply an
        allowed ``parent_origin`` when the host page is on another origin.
        """
        url = urlsplit(base_url)
        if url.query or url.fragment:
            raise ValueError('the viewer base URL cannot contain a query or fragment')
        origin = self._web_origin(urlunsplit((url.scheme, url.netloc, '', '', '')))
        prefix = normalize_base_path(url.path) or self.base_path
        params = {'pane': pane, 'controls': '1' if controls else '0'}
        if parent_origin is not None:
            parent_origin = self._web_origin(parent_origin)
            if parent_origin != origin and parent_origin not in self._embed_origins:
                raise ValueError('parent origin is not in embed_origins')
            if parent_origin != origin:
                params['parent_origin'] = parent_origin
        return f'{origin}{prefix}/embed.html?{urlencode(params)}'

    def on_pick(self, callback=None, *, kind=None):
        """Register an async callback for clicks on a page, optionally filtered by object kind.

        It receives a ``PickEvent``: ``hit``, ``modifiers``, ``dataset`` (write results there:
        every page shows them) and ``page`` (the page clicked). Callbacks on the Viewer that is
        shown receive picks from every comparison pane (``event.page.pane`` names it);
        callbacks on a compared Viewer receive only that pane's picks.

        Values in ``hit`` are those the page holds (``values_quality`` per layer); read the data at
        ``hit['sample']`` for exact ones. A click takes over from the one before, on purpose: what an older
        callback of the same page still writes to the dataset is ignored, so that a slow model never
        covers the newer result. The callback itself runs to its end.
        """
        if kind not in (None, 'slice', 'mesh', 'points', 'lines'):
            raise ValueError('kind must be slice, mesh, points, lines or None')
        if callback is None:
            return partial(self.on_pick, kind=kind)
        if not iscoroutinefunction(callback):
            raise TypeError('pick callback must be an async function')
        self._pick_callbacks.append((kind, callback))
        return callback

    def on_change(self, callback):
        """Register an async callback for view changes in the pages (panel, keys, mouse,
        commands). It receives a ``ChangeEvent`` (page, revision, source, origin, patch);
        camera and slice drags arrive once per frame. Pages report changes only while a
        callback is registered."""
        if not iscoroutinefunction(callback):
            raise TypeError('change callback must be an async function')
        self._change_callbacks.append(callback)
        return callback

    @contextlib.asynccontextmanager
    async def batch(self):
        """Show several changes at once::

            async with viewer.batch():
                await viewer.dataset('left').refresh_layer(None, data=seismic, value_range=r)
                await viewer.dataset('right').refresh_layer('fault', data=fault)
                await viewer.dataset('right').add_layer(karst, name='karst')

        Each change is still checked and committed when its call returns (errors raise as
        usual), but the pages get them all when the block ends, apply them together and
        keep showing the old picture until the new data has loaded (at most ~10 s): no
        in-between states such as new seismic with old faults. Covers every dataset served
        by this Viewer (the one shown); batches may nest. Changes made meanwhile by other
        callbacks are held too, so pages see everything in order.
        """
        server = self._server
        await server.on_loop(server.begin_batch)
        try:
            yield self
        finally:
            await server.on_loop(server.end_batch)

    def on_message(self, callback):
        """Register an async callback for messages from your page: ``embedViewer().send(msg)``
        in the browser resolves with what the callback returns (JSON values; an exception
        rejects it). It receives a ``MessageEvent``: ``message`` (untrusted input: anyone who
        can open the page can send one), ``page`` and ``dataset``. With several callbacks the
        first result that is not None is the reply."""
        if not iscoroutinefunction(callback):
            raise TypeError('message callback must be an async function')
        self._message_callbacks.append(callback)
        return callback

    def dataset(self, pane=None):
        """A dataset: its data and display, shared by all its pages (``Dataset``).

        Changes (``update_scene``, ``refresh_layer``, ``add_layer``, geometry, slices) are
        committed on the server, pushed to every open page and applied by pages opened later;
        each page keeps its own view for what is not changed. ``pane`` selects a comparison
        dataset (default: this one).
        """
        viewer = self._main() if pane in (None, 'main') else self._panes().get(pane)
        if viewer is None:
            raise ValueError(f'unknown pane {pane!r}; panes are {", ".join(self._panes())}')
        return Dataset(viewer, self)

    def page(self, view_id=None):
        """One open browser page (``Page``): its own view (``update_scene``, not kept by the
        server), ``get_state``, ``wait_ready``, ``capture``, ``pick``. ``view_id`` may be
        omitted while one page is open."""
        if view_id is None:
            pages = [page for page in list(self._server.pages.values()) if page.ready]
            if len(pages) != 1:
                raise ValueError('supply a view_id when there is not exactly one open page')
            return pages[0]
        page = self._server.pages.get(view_id)
        if page is None or not page.ready:
            raise ValueError('unknown or disconnected browser page')
        return page

    def compare_with(self, *others, grid=None, cache_size=None, mode=None, linked=None, initial_index=None):
        """Add viewers on the same sample grid for the comparison page.

        ``mode``: what the page starts with. ``grid`` shows them side by side, ``single`` one
        at a time, ``swipe`` two in the same place, split by a divider to drag."""
        for other in others:
            if not self.layers or not other.layers:
                raise ValueError('comparison requires viewers with a volume')
            if (other is self or self.shape is None or self.shape != other.shape
                    or self.coordinates != other.coordinates):
                raise ValueError('comparison requires viewers on the same data grid')
        options = dict(self._comparison_options)
        if grid is not None:
            grid = list(map(index, grid))
            if len(grid) != 2 or min(grid) < 1:
                raise ValueError('grid must be (rows, columns) with positive dimensions')
            options['grid'] = grid
        if cache_size is not None:
            options['cache_size'] = index(cache_size)
        if options['cache_size'] is not None and options['cache_size'] < math.prod(options['grid']):
            raise ValueError('cache_size must fit one grid page')
        if mode is not None:
            if mode not in ('grid', 'single', 'swipe'):
                raise ValueError("mode must be 'grid', 'single' or 'swipe'")
            options['mode'] = mode
        if linked is not None:
            options['linked'] = bool(linked)
        if initial_index is not None:
            options['initial_index'] = index(initial_index)
        count = max(1, len(self._comparison)) + len(others)
        if not 0 <= options['initial_index'] < count:
            raise ValueError('initial_index must identify a registered view')
        self._comparison_options = options
        if others and not self._comparison:
            self._comparison['left'] = self
        for other in others:
            pane = 'right' if len(self._comparison) == 1 else f'view-{len(self._comparison) + 1}'
            self._comparison[pane] = other
        return self

    @staticmethod
    def _vector(values, name):
        result = list(map(float, values))
        if len(result) != 3 or not all(map(math.isfinite, result)):
            raise ValueError(f'{name} must contain three finite numbers')
        return result

    @classmethod
    def _camera(cls, camera):
        options = dict(azimuth=-50.0, elevation=30.0, center=None, distance=None)
        for name, value in (camera or {}).items():
            if name not in options:
                raise ValueError(f'unknown camera option: {name}')
            if value is None and name in ('center', 'distance'):
                continue
            options[name] = cls._vector(value, 'center') if name == 'center' else float(value)
        if (not math.isfinite(options['azimuth'])
                or not -90 <= options['elevation'] <= 90):
            raise ValueError('azimuth must be finite and elevation must be in [-90, 90]')
        distance = options['distance']
        if distance is not None and not 1e-3 <= distance <= 1e12:
            raise ValueError('distance must be in [0.001, 1e12]')
        return options

    @staticmethod
    def _clip(clip):
        """The first clip (as ``update_scene(clip=...)``); a box in it is also the region read
        first, so a large volume opens fast on a part of it."""
        options = dict(enabled=False, x=None, y=None, z=None, plane=False, point=None, normal=[1.0, 0.0, 0.0],
                       slices=True)
        if clip is None:
            return options
        if not isinstance(clip, Mapping):
            raise ValueError('clip must be a dict of clip options, e.g. dict(z=[0, 90])')
        given = fields.check_object('clip', fields.CLIP, dict(clip))
        return dict(options, enabled=given.pop('enabled', True), **given)

    @staticmethod
    def _volume_rendering(options):
        if isinstance(options, bool):
            return dict(enabled=True) if options else {}
        if not isinstance(options, Mapping):
            raise ValueError('volume_rendering must be True, False or a dict of options, e.g. dict(opacity=[0.6, 1])')
        given = fields.check_object('volume_rendering', fields.VOLUME, dict(options))
        return dict(given, enabled=given.get('enabled', True))

    @staticmethod
    def _axes(axes):
        options = dict(visible=False, labels='coordinate', ticks=True, titles=True, badges=False,
                       outlines=False, frame=False, grid=True, gizmo=True, font_size=12.0, decimals=0, north=None)
        if isinstance(axes, bool):
            return dict(options, visible=axes)
        if not isinstance(axes, Mapping):
            raise ValueError('axes must be True, False or a dict of axes options')
        return {**options, 'visible': True, **fields.check_object('axes', fields.AXES, dict(axes))}

    @classmethod
    def _lighting(cls, lighting):
        # Applied to display colors: color * (ambient + diffuse * cos) + specular * highlight.
        # ambient + diffuse = 1 shows a surface facing the light in its exact color.
        options = dict(ambient=0.3, diffuse=0.7, specular=0.15, shininess=30.0, color='#ffffff',
                       fixed_direction=(-1, -2, 3), headlight_direction=(-0.15, 0.25, 1))
        unknown = (lighting or {}).keys() - options.keys()
        if unknown:
            raise ValueError(f'unknown lighting options: {sorted(unknown)}')
        options.update(lighting or {})
        for name in ('ambient', 'diffuse', 'specular', 'shininess'):
            options[name] = float(options[name])
            if not math.isfinite(options[name]) or options[name] < 0:
                raise ValueError(f'{name} must be finite and nonnegative')
        for name in ('fixed_direction', 'headlight_direction'):
            options[name] = cls._vector(options[name], name)
            if not any(options[name]):
                raise ValueError(f'{name} must be nonzero')
        return options

    def _panes(self):
        """The datasets served: pane -> Viewer."""
        return dict(self._comparison) or {'main': self}

    def _main(self):
        """The dataset meant when no pane is named."""
        return self

    def _route_view(self, request):
        pane = parse_qs(request.query).get('pane', ['main'])[0]
        if pane == 'main':
            return pane, self
        return pane, self._comparison.get(pane)

    @staticmethod
    def _coordinates(axes):
        """Regular axes: physical = origin + step * fractional index."""
        if axes is None:
            axes = [dict(name=name, unit='sample') for name in ('x', 'y', 'z')]
        if len(axes) != 3:
            raise ValueError('coordinates must describe exactly three axes')
        result = []
        for axis in axes:
            origin, step = float(axis.get('origin', 0)), float(axis.get('step', 1))
            if not math.isfinite(origin) or not math.isfinite(step) or step == 0:
                raise ValueError('axis origin and nonzero step must be finite')
            result.append(dict(name=str(axis['name']), unit=str(axis.get('unit', '')),
                               origin=origin, step=step))
        return result

    def add_mesh(self, object_id, vertices, faces, *, name=None, lighting=None,
                 dynamic_light=None, **style):
        """Register an indexed mesh in sample coordinates before starting the viewer.

        Colors: ``color``; ``values`` (cmap / clim) or ``colors``, one per vertex and blended between
        them; ``face_values`` or ``face_colors``, one per triangle and constant over it (cell data,
        rock units; no vertices to duplicate, NaN not drawn); or a texture:
        ``uv`` (n, 2) per vertex with ``texture`` a 2D array of values (cmap / clim; NaN not
        drawn) or an RGB(A) image, ``interp`` 'nearest' (cells stay sharp) or 'linear'. A
        textured quad is the light way to show an oblique or along-well section.
        ``edges=True`` draws the triangle edges over the faces, ``wireframe=True`` only them.
        ``flat_shading=True`` lights every triangle evenly, so that cells and edges look sharp;
        otherwise the light is smooth across the triangles, as on a rounded surface.

        ``attributes``: more values per vertex, ``{name: (n,)}``, see ``add_points``. ``contours``: up to 4
        sets of contour lines whatever the colors, e.g. ``[dict(source='z', interval=50)]``: ``source`` is
        'x', 'y' or 'z' (data coordinates), 'values' or an attribute; ``offset``, ``width`` (pixels), ``color``.
        """
        self._add_geometry(object_id, name, vertices, faces=faces, **style)
        self.geometry[object_id].meta.update(
            lighting=self.view['mesh_lighting'] if lighting is None else bool(lighting),
            dynamic_light=(self.view['mesh_dynamic_light'] if dynamic_light is None
                           else bool(dynamic_light)),
        )
        return self

    def add_mesh_layer(self, object_id, name, values=None, *, face_values=None, cmap=None, clim=None, alpha=None,
                       visible=None, norm=None):
        """Color a registered mesh by more values, one per vertex (or ``face_values``, one per
        triangle), drawn over its own colors.

        E.g. a horizon colored by amplitude, with a channel mask on top::

            surface = tools.horizon(depth, volume=seis, cmap='gray')
            v.add_mesh('h1', **surface)
            mask = tools.sample_volume(channel, surface['vertices'])
            v.add_mesh_layer('h1', 'channel', mask, cmap=cm.with_alpha('jet', 0.7, hide='min'))

        Layers are drawn in the order added; each has its own cmap, clim, norm, alpha and
        visibility, changed later with ``update_scene`` without re-sending the mesh.
        """
        asset = self.geometry.get(object_id)
        if asset is None:
            raise ValueError(f'unknown mesh {object_id!r}; add_mesh first')
        asset.set_layer(name, values, face_values=face_values, cmap=cmap, clim=clim, alpha=alpha, visible=visible, norm=norm)
        return self

    def add_lines(self, object_id, lines, *, segments=None, name=None, values=None, colors=None,
                  segment_values=None, segment_colors=None, attributes=None, **style):
        """Register lines: one polyline ``(n, 3)`` or a list of them (well paths, rays, fibers).

        ``segments``: (m, 2) vertex indices, one pair per piece of line, with ``lines`` the (n, 3)
        vertices, as the faces of ``add_mesh``. For many short lines such as the edges of a grid:
        vertices are shared, and an edge between two cells is there once.

        ``values`` / ``colors`` / ``attributes`` are per vertex: one array for all vertices in
        order, or a list with one array per line. ``segment_values`` / ``segment_colors`` instead: one per
        segment and constant along it, e.g. the lithology between two depths (one less than the vertices
        of a polyline; also a list with one array per line). Style: ``color``, ``width``, ``units``,
        ``opacity``, ``cmap`` / ``clim``, ``visible``. ``units='pixels'`` (default): the width
        stays the same on screen; ``'samples'``: it is in samples of the first axis and grows
        when zooming in, e.g. to compare a well with a section up close. ``labels``: one text
        per line (e.g. well names), drawn at its first vertex once ``show_labels=True`` (also
        a switch in the page). A pick gives ``point``, the index of the
        nearest vertex among all vertices in order, with its ``value`` and ``attributes``.
        """
        vertices, segments, arrays = polylines(lines, segments, values=values, colors=colors, attributes=attributes,
                                               segment_values=segment_values, segment_colors=segment_colors)
        return self._add_geometry(object_id, name, vertices, segments=segments, **arrays, **style)

    def add_points(self, object_id, points, *, name=None, **style):
        """Register points (including well samples) with optional values and attributes.
        ``size`` is in screen pixels, or in samples of the first axis with ``units='samples'``.
        ``labels``: one text per point, drawn beside it once ``show_labels=True``.
        ``size_by``: the name of one of the ``attributes`` that scales the points, e.g.
        ``attributes={'magnitude': m}, size_by='magnitude'``: a point is ``size * m / m.max()``.

        Of points, lines and meshes, ``attributes`` are values per vertex that travel with the object:
        ``color_by`` names the one that gives the colors (``cmap``, ``clim``, ``norm``), ``filter`` says
        what is drawn, e.g. ``{'confidence': [0.7, None]}``. Both are changed later with
        ``update_scene`` without sending the data again. ``clip=False``: the clip box and plane do
        not cut this object."""
        return self._add_geometry(object_id, name, points, **style)

    def add_custom(self, object_id, script, data=None, *, name=None, visible=True, clip=True, bounds=None):
        """Register an object that a script of yours draws with three.js: whatever the viewer has no
        function for. See the page "Your own three.js objects" of the documentation::

            v.add_custom('stress', 'arrows.js', data=dict(pos=xyz.astype('f4'), dir=vectors.astype('f4'), scale=2.0))

            // arrows.js
            export default function ({ THREE, group, data }) { group.add(...); }

        ``script``: a ``.js`` file, also with files it imports by relative paths, or the source itself. It
        exports one function by default, which adds what it makes to ``group``; positions there are sample indices.
        ``data``: a dict. NumPy arrays arrive as typed arrays with a ``shape`` (their type stays: three.js
        draws float32, not float64), ``bytes`` as an ArrayBuffer, everything else as JSON.

        It is shown, hidden and removed like the other objects. ``clip=False``: the clip box and plane do
        not cut it. ``bounds`` ((x0, y0, z0), (x1, y1, z1)): where it is; needed only if the scene
        has no volume and no other object. While serving: ``upsert_custom`` / ``update_custom`` of ``dataset()``."""
        self._check_id(object_id)
        asset = Custom(object_id, script, data, name=name, visible=visible, clip=clip, bounds=bounds)
        if self._origin is not None:
            asset.move_origin(self._origin)
        self.geometry[object_id] = asset
        return self

    def _check_id(self, object_id):
        if (not isinstance(object_id, str) or not re.fullmatch(r'[\w-]+', object_id)
                or object_id in self.geometry):
            raise ValueError('geometry ID must be unique and contain only letters, digits, _ or -')

    def _add_geometry(self, object_id, name, vertices, **kwargs):
        self._check_id(object_id)
        asset = Geometry.build(object_id, name or object_id, vertices, **kwargs)
        if fields.colored(asset.meta):
            colormaps.lut(asset.meta['cmap'])
        if self._origin is not None:
            asset.move_origin(self._origin)
        elif self.layers:
            asset.exact = None  # sample indices: float32 holds them
        self.geometry[object_id] = asset
        return self

    def _frame_geometry(self):
        """Without a volume the scene is the box around the points and meshes. Positions go to the
        page relative to its corner (float32 cannot hold map coordinates); ``coordinates`` is
        moved along, so every coordinate shown or reported is the one given."""
        if self._origin is not None:
            return
        known = [box for box in (a.bounds() for a in self.geometry.values()) if box is not None]
        if not known:
            raise ValueError('nothing says where the scene is: give add_custom bounds=((x0, y0, z0), (x1, y1, z1))')
        low, high = (f(side, axis=0) for f, side in zip((np.min, np.max), zip(*known)))
        size = high - low
        size = np.maximum(size, (size.max() or 1.0) * 1e-3)  # a flat object still has a box
        # scene indices run from -0.5 to n - 0.5 along an axis, as for a volume of n samples
        self._origin = (low + high - size) / 2 + 0.5
        self.shape = tuple(map(float, size))
        if not self._has_units:
            self.coordinates = [dict(axis, unit='') for axis in self.coordinates]
        self.coordinates = [dict(axis, origin=axis['origin'] + float(o) * axis['step'])
                            for axis, o in zip(self.coordinates, self._origin)]
        center = self.view['camera']['center']
        if center is not None:
            self.view['camera']['center'] = [c - float(o) for c, o in zip(center, self._origin)]
        for asset in self.geometry.values():
            asset.move_origin(self._origin)

    @property
    def name(self):
        """The dataset's name: the base volume's, else the title or the first object's name."""
        if self.layers:
            return self.layers[0].name
        return self.title or next((a.meta['name'] for a in self.geometry.values()), 'scene')

    # ------------------------------------------------------------- layers
    def add_volume(self, data, name=None, cmap='gray', clim=None, alpha=1.0,
                   excpt=None, encoding='auto', pos=None, interp='linear', visible=True, *,
                   value_range=None, nodata=None, classes=None, norm='linear', contours=()):
        """Base volume: an array, or the path of a .npy file (memory-mapped), a .zarr array, a
        SEG-Y file or a seisvol layer (``survey.slmdb/rgt/v1``). A path also gives the coordinates
        its file holds, unless ``Viewer(coordinates=...)`` did.

        The data are not copied and not watched: after writing into the array or file while the
        viewer runs, call ``viewer.dataset().refresh_layer(...)``, else pages show old values.

        ``cmap``: a name, a matplotlib Colormap, a color array/list (see
        ``geovox.colormaps``), or ``{'x': ..., 'y': ..., 'z': ...}`` per slice axis.
        To open a large volume on a part of it, give the part as ``Viewer(clip=...)``: only
        that part is read until the clip changes.

        A 4D array ``(nx, ny, nz, 3|4)`` or ``(3|4, nx, ny, nz)`` is an RGB(A) volume
        (uint8 in [0, 255] or floats in [0, 1]): its colors are shown as stored and
        ``cmap`` / ``clim`` / ``excpt`` do not apply.

        ``value_range=(lo, hi)``: the values this layer will hold, for data that changes
        later (``refresh_layer``): encoding, quantization and the default clim follow it
        instead of the current data.

        ``nodata``: the value that means "no value here", e.g. -9999. It is not drawn, and not
        counted in value ranges and statistics. NaN always means that.

        ``classes``: names of class values, see ``add_mask``.

        ``norm='log'``: colors by log(value), for values over decades (resistivity,
        permeability); a clim from 0 or below starts at 1/1000 of its top.

        ``contours``: contour lines of the values on the slices, e.g. ``[dict(interval=100)]``, each
        with ``offset`` (a value that has a line), ``width`` (pixels) and ``color``. They do not
        depend on ``alpha``: a relative geologic time as a mask with ``alpha=0`` shows only its lines.
        """
        if self.layers:
            raise ValueError('base volume already added; use add_mask for overlays')
        if self._origin is not None:
            raise ValueError('shown without a volume already; add the volume before show()')
        coordinates = None
        if isinstance(data, (str, os.PathLike)):
            data = open_path(data)
            coordinates = None if self._has_units else getattr(data, 'coordinates', None)
        check_data(data)
        data, encoding = self._rgb(data, encoding)
        if len(data.shape) != 3:
            raise ValueError(f'expect 3D data or a 4D RGB(A) volume, got shape {data.shape}')
        if nodata is not None:
            data = OnGrid(data, data.shape, nodata=nodata, colors=encoding == 'rgba')
        shape = tuple(int(s) for s in data.shape)
        box = region.region_box(self.view['clip'], shape)
        slices = self._first_slices(pos, shape, box if pos is None else None)
        layer = Layer(0, name or 'volume', data, cmap, clim, alpha, excpt, False, encoding,
                      visible=bool(visible), interp=interp, value_range=value_range, placement=dict(nodata=nodata),
                      classes=classes, norm=norm, contours=contours)
        self._check_layer(layer, shape)
        # everything is checked: after an error above, add_volume can be called again
        self.shape, self.slices = shape, slices
        self._commit_layer(layer)
        if coordinates is not None:
            self.coordinates, self._has_units = self._coordinates(coordinates), True
        for asset in self.geometry.values():
            asset.exact = None
        return self

    @staticmethod
    def _first_slices(pos, shape, box=None):
        """The slices of ``add_volume(pos=...)``: one of each axis first, then the further ones.
        Default: the middle of ``box`` (the first region), else of the volume."""
        box = box or [(0, n) for n in shape]
        defaults = [(lo + hi - 1) // 2 for lo, hi in box]
        if isinstance(pos, Mapping):
            if pos.keys() - {'x', 'y', 'z'}:
                raise ValueError('pos keys must be x, y or z')
            pos = [pos.get(axis, defaults[i]) for i, axis in enumerate('xyz')]
        by_axis = defaults if pos is None else list(pos)
        if len(by_axis) != 3:
            raise ValueError('pos must contain three axis entries')
        first, extras = [], []
        for axis, values in enumerate(by_axis):
            try:
                indices = [index(values)]
            except TypeError:
                indices = list(map(index, values))
            if not indices or any(not 0 <= i < shape[axis] for i in indices):
                raise ValueError(f'pos on axis {"xyz"[axis]} must contain valid sample indices')
            if len(set(indices)) != len(indices):
                raise ValueError(f'duplicate slice positions on axis {"xyz"[axis]}')
            first.append(region.Slice(f'slice-{axis}', axis, indices[0]))
            extras.extend(region.Slice(f'slice-{axis}-{n}', axis, i) for n, i in enumerate(indices[1:], 1))
        return first + extras

    def add_mask(self, data, name=None, cmap='jet', clim=None, alpha=0.5,
                 excpt='auto', encoding='auto', interp='nearest', visible=True, value_range=None, *,
                 origin=None, step=None, nodata=None, classes=None, norm='linear', blend='over', contours=()):
        """Overlay layer: an array or a path, as in ``add_volume``. ``interp='nearest'`` by default: linear interpolation of label-like masks
        would create fake in-between values (and colors) at label boundaries.

        ``excpt='min'``: values up to the lower ``clim`` (the background, e.g. 0) are not drawn;
        None: all are. 'auto': 'min', or None when ``nodata`` says what is not to be drawn.

        ``value_range=(lo, hi)``: the values the mask will hold, for a placeholder filled
        later, e.g. ``add_mask(np.zeros(shape, np.uint8), 'pred', value_range=(0, 1))`` and
        then ``viewer.dataset().refresh_layer('pred', data=prediction)``.

        Data of a part of the volume or of a coarser spacing: ``origin`` is the position of its
        first sample in the volume, ``step`` the volume's samples between two of its samples
        (whole numbers), e.g. ``add_mask(rgt, origin=(2, 54, 355), step=(2, 2, 1))``. ``nodata``:
        the value that means "no value here". Where there is no value nothing is drawn, ``sample``
        gives None and ``stats`` counts it as invalid. Layers are shown at the volume's spacing,
        so the finest data should be the base volume.

        ``classes``: names of class values, e.g. ``{1: 'channel', 2: 'levee'}``. The colorbar then
        shows one box per class, in its color and with its name, instead of a number scale.

        ``norm='log'``: colors by log(value); ``contours``: contour lines; see ``add_volume``. ``blend='add'``: the layer's
        colors are added to those below instead of going over them. An RGB blend of three
        attributes: the volume on black-to-red, two layers on black-to-green and black-to-blue
        with ``alpha=1, excpt=None, blend='add'``, each with its own clim.

        While the viewer runs, ``viewer.dataset().add_layer`` adds a layer to open pages."""
        self._commit_layer(self._new_layer(data, name, 'mask', dict(
            cmap=cmap, clim=clim, alpha=alpha, excpt=excpt, encoding=encoding, interp=interp,
            visible=visible, value_range=value_range, origin=origin, step=step, nodata=nodata,
            classes=classes, norm=norm, blend=blend, contours=contours)))
        return self

    LAYER_DEFAULTS = dict(
        mask=dict(cmap='jet', clim=None, alpha=0.5, excpt='auto', encoding='auto', interp='nearest',
                  visible=True, value_range=None, origin=None, step=None, nodata=None, classes=None,
                  norm='linear', blend='over', contours=()),
        volume=dict(cmap='gray', clim=None, alpha=1.0, excpt=None, encoding='auto', interp='linear',
                    visible=True, value_range=None, origin=None, step=None, nodata=None, classes=None,
                    norm='linear', blend='over', contours=()))

    def _new_layer(self, data, name, kind, style):
        """A checked layer over ``data`` (array or .npy/.zarr path), not yet added."""
        if not self.layers:
            raise ValueError('no base volume; add_volume first (before show())')
        if kind not in self.LAYER_DEFAULTS:
            raise ValueError("kind must be 'mask' or 'volume'")
        unknown = set(style) - self.LAYER_DEFAULTS[kind].keys()
        if unknown:
            raise ValueError(f'unknown layer options {sorted(unknown)}; use {sorted(self.LAYER_DEFAULTS[kind])}')
        o = {**self.LAYER_DEFAULTS[kind], **style}
        if name is None:
            name = next(f'{kind}{i}' for i in itertools.count(1) if all(l.name != f'{kind}{i}' for l in self.layers))
        self._check_slot(name)  # fail before reading the data
        if o['excpt'] == 'auto':
            o['excpt'] = None if o['nodata'] is not None or kind == 'volume' else 'min'
        placement = {k: o[k] for k in ('origin', 'step', 'nodata')}
        data, encoding = self._layer_source(data, o['encoding'], **placement)
        layer = Layer(-1, name, data, o['cmap'], o['clim'], o['alpha'], o['excpt'],
                      kind == 'mask', encoding, visible=bool(o['visible']), interp=o['interp'],
                      value_range=o['value_range'], placement=placement, classes=o['classes'],
                      norm=o['norm'], blend=o['blend'], contours=o['contours'])
        self._check_layer(layer)
        return layer

    def _layer_source(self, data, encoding='auto', origin=None, step=None, nodata=None):
        """(data, encoding) for a layer on this volume's grid: arrays, or a path to a .npy
        file (memory-mapped) or a .zarr array, read by the server."""
        if isinstance(data, (str, os.PathLike)):
            data = open_path(data)
        placed = origin is not None or step is not None
        if not placed and hasattr(data, 'on_grid'):  # a seisvol layer may cover a part of its reference layer
            data = data.on_grid(self.shape)
        check_data(data)
        data, encoding = self._rgb(data, encoding)
        if not placed and tuple(data.shape) != self.shape:
            raise ValueError(f'layer shape {tuple(data.shape)} != volume shape {self.shape}; data of another '
                             'spacing or extent needs origin and/or step (in samples of the volume)')
        if placed or nodata is not None:
            data = OnGrid(data, self.shape, origin, step, nodata, colors=encoding == 'rgba')
        return data, encoding

    def _new_source(self, layer, data):
        """``_layer_source`` of new data for a layer: it lies on the volume as the old data did."""
        source, encoding = self._layer_source(data, **layer.placement)
        if layer.placement.get('origin') is not None or layer.placement.get('step') is not None:
            new, old = source.data.shape, layer.data.grid['shape']
            if list(new) != list(old):
                raise ValueError(f'the layer was placed with data of shape {old}, got {list(new)}; for another '
                                 'grid remove the layer and add it again')
        return source, encoding

    @staticmethod
    def _rgb(data, encoding):
        """4D color data -> (RGBVolume, 'rgba'); anything else unchanged."""
        if len(data.shape) != 4:
            if encoding == 'rgba':
                raise ValueError("encoding 'rgba' needs a 4D (nx, ny, nz, 3|4) RGB(A) volume")
            return data, encoding
        if encoding not in ('auto', 'rgba'):
            raise ValueError('an RGB(A) volume is sent as colors; leave encoding at auto')
        return RGBVolume(data), 'rgba'

    def _check_slot(self, name):
        if len(self.layers) >= MAX_VOLUME_LAYERS:
            raise ValueError(
                f'at most {MAX_VOLUME_LAYERS} volume layers, the base volume included (each takes 3 of the 16 '
                'texture units a browser guarantees). Put masks and classes into one layer: '
                'geovox.tools.merge_labels([(channel, 1), (fault, 2)]). Show continuous data in a second, linked '
                'view (compare_with), or remove a layer first')
        if not isinstance(name, str) or not name:
            raise ValueError('a layer name must be a non-empty string')
        if any(l.name == name for l in self.layers):
            raise ValueError(f'a layer named {name!r} exists; layer names must be unique')

    def _commit_layer(self, layer):
        """Add a checked layer: it takes the next texture slot and a new identity."""
        self._check_slot(layer.name)
        layer.id = len(self.layers)
        layer.uid = f'{layer.name}#{next(self._uids)}'
        self._previews.drop(layer.name)
        self.layers.append(layer)

    def _check_layer(self, layer, shape=None):
        """Validate and prepare a layer (not yet in ``self.layers``). ``shape``: of the volume, for
        the base layer, whose shape the Viewer does not have yet."""
        self._check_slot(layer.name)
        if layer.value_range is not None:
            lo, hi = map(float, layer.value_range)
            if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
                raise ValueError('value_range must be two finite numbers with lo < hi')
            layer.value_range = (lo, hi)
        if layer.encoding not in ('auto', 'u8', 'u16', 'label', 'f2', 'f4', 'rgba'):
            raise ValueError('encoding must be auto, u8, u16, label, f2 or f4')
        if layer.classes is not None and layer.encoding == 'rgba':
            raise ValueError('an RGB(A) volume has no classes: its colors are shown as stored')
        layer.classes = class_names(layer.classes)
        layer.cmap = colormaps.resolve(layer.cmap)  # names; arrays/Colormaps are registered
        if layer.clim is not None:  # numpy scalars are not JSON serializable
            lo, hi = map(float, layer.clim)
            if not (math.isfinite(lo) and math.isfinite(hi) and lo <= hi):
                raise ValueError('clim must be two finite numbers with clim[0] <= clim[1]')
            layer.clim = (lo, hi)
        layer.alpha = float(layer.alpha)
        if not 0 <= layer.alpha <= 1:
            raise ValueError('layer alpha must be in [0, 1]')
        if layer.norm not in ('linear', 'log'):
            raise ValueError("norm must be 'linear' or 'log'")
        if layer.norm == 'log' and layer.clim is not None and layer.clim[1] <= 0:
            raise ValueError('norm log needs a clim with a positive top')
        if layer.norm == 'log' and layer.encoding == 'rgba':
            raise ValueError('an RGB(A) volume has no norm: its colors are shown as stored')
        if layer.blend not in ('over', 'add'):
            raise ValueError("blend must be 'over' or 'add'")
        layer.contours = fields.check_object('layer', fields.LAYER, dict(contours=list(layer.contours or ())))['contours']
        if layer.contours and layer.encoding == 'rgba':
            raise ValueError('an RGB(A) volume has no values, so no contours')
        box = region.region_box(self.view['clip'], self.shape if shape is None else shape)
        layer.previewed = self.view['preview']
        layer.prepare(region.preview_stride(box), box)
        if layer.norm == 'log' and layer.clim[1] <= 0 and not layer.estimated:
            raise ValueError(f'norm log needs positive values; the layer has none above {layer.clim[1]:g} (its clim)')

    @property
    def _base_box(self):
        """Box of the base preview: the first region (``Viewer(clip=...)``), read when a layer is added."""
        return region.region_box(self.view['clip'], self.shape)

    @property
    def _stride(self):
        return region.preview_stride(self._base_box)

    @property
    def _preview_factors(self):
        """coarse-to-fine preview stages, as multiples of the base preview stride."""
        if not self.layers:
            return [1]
        pmax = max(math.ceil((hi - lo) / self._stride) for lo, hi in self._base_box)
        return [2, 1] if pmax >= 96 else [1]

    # ------------------------------------------------------------ server
    def _check_show(self):
        if self.layers:
            return
        if not self.geometry:
            raise ValueError('nothing to show; add_volume, add_mesh or add_points first')
        self._frame_geometry()

    def show(self, block=True):
        """Start serving. ``block=False`` runs in a background thread (notebook) and returns
        once the server accepts connections; it raises when the server cannot start (e.g. the
        port is taken). ``port=0`` picks a free port (read ``viewer.port`` after starting).

        Another Viewer of this process serving the same port is stopped first: running a
        notebook cell again keeps its port."""
        self._check_show()
        if self.layers and self.view['volume'].get('enabled'):
            region.check_rendering(region.region_box(self.view['clip'], self.shape))
        self._server.start(block)
        return self

    def display(self, height=600, *, url=None, pane='main', controls=True):
        """Show the viewer in a Jupyter cell, starting it in the background if needed.

        Each call adds another live page of the same viewer (its own camera and slices);
        ``dataset().update_scene(...)`` from later cells changes all of them. ``url``: the
        address the browser reaches the viewer at, default ``http://<host>:<port>``; give
        it when the notebook runs on another machine (SSH forward or a proxy).
        """
        from IPython.display import IFrame, display
        self.show(block=False)  # no-op when running; returns once it accepts connections
        if url is None:
            url = self._local_url()
        display(IFrame(self.embed_url(url, pane=pane, controls=controls), width='100%', height=height))

    def _local_url(self):
        host = '127.0.0.1' if self.host in ('', '0.0.0.0', '::') else self.host
        return f'http://{host}:{self.port}'

    def save_png(self, path, *, scene=None, width=1280, height=900, pixels=None, transparent=False, trim=False,
                 padding=12, colorbars=None, colorbar_position='right', executable_path=None):
        """Save an image of this dataset's scene, exactly ``width`` x ``height`` pixels (at most
        4096), rendered with the local Chrome/Edge without opening a window.

        ``scene``: a patch as for ``update_scene``, for this image only (camera, slices, clim,
        ...). ``pixels`` (256-8000): the longer side of the image instead, for print; ``width`` x
        ``height`` is then the size of the page it is drawn from, so text keeps its proportion, and
        the slices are read as finely as the image needs. ``transparent``: no background;
        ``trim``: cut the empty margins, keeping ``padding`` pixels; the orientation widget is left
        out. ``colorbars``: names of layers or value-colored objects, drawn beside the image.
        Works before ``show()`` and while serving; open pages are not changed. In a callback
        of the server use ``SceneClient.render_scene``. Returns the path.
        """
        return self._save_image(path, executable_path, scene=scene, width=width, height=height, format='png',
                                max_size=max(width, height), pixels=pixels, transparent=transparent, trim=trim,
                                padding=padding, colorbars=colorbars, colorbar_position=colorbar_position)

    def save_pdf(self, path, *, scene=None, width=1280, height=900, pixels=2560, transparent=True, trim=True,
                 padding=12, colorbar=True, executable_path=None):
        """Save this dataset's scene as a PDF for a paper: the 3D scene is an image ``pixels``
        (256-8000) long on its longer side; axes, text, grid and colorbar are lines and text,
        sharp at any size and editable. The same file as Save PDF in the page.

        ``width`` x ``height``: size of the page it is drawn from; a smaller one gives larger text
        for the same picture. ``colorbar``: with the colorbar the page shows. ``transparent``: no
        background, and dark text. The other options, and what it needs, as for ``save_png``.
        """
        return self._save_image(path, executable_path, scene=scene, width=width, height=height, format='pdf',
                                pixels=pixels, transparent=transparent, dark_text=transparent, trim=trim,
                                padding=padding, colorbar=colorbar)

    def _save_image(self, path, executable_path, **options):
        self._check_show()
        if self._server.listening.is_set():
            return self._render_image(path, executable_path, options)
        kept = self.host, self.port, self._server
        self.host, self.port, self._server = '127.0.0.1', 0, self._server_class(self, self._server.control.token)
        self._server.quiet = True
        try:
            self._server.start(block=False)
            return self._render_image(path, executable_path, options)
        finally:
            self._server.stop()
            self.host, self.port, self._server = kept

    def _render_image(self, path, executable_path, options):
        from .client import SceneClient

        kept = self._server.control.token
        token = self._server.control.token = kept or secrets.token_hex(16)
        try:
            [shot] = self._server.wait(lambda: SceneClient(self._local_url() + self.base_path, token).render_scene(
                executable_path=executable_path, **options))
        finally:
            self._server.control.token = kept
        if not shot['ready']:
            raise RuntimeError('the scene did not finish loading; no image was saved')
        Path(path).write_bytes(base64.b64decode(shot['image'].split(',', 1)[1]))
        return str(path)

    def save_scene(self, path):
        """Save how the scene looks now as a small JSON file: camera, slices, colormaps, clim,
        opacity, visibility, clipping, axes, and the points and lines (up to 100,000 vertices
        each). It is what the latest opened page shows, else what the program has set.

        Volumes, meshes and slices written by ``update_slice`` are not in the file: the program
        that loads it adds them as before. Returns ``{path, objects, left_out}``."""
        self._check_show()
        document, left_out = self._server.wait(Dataset(self, self)._scene_document)
        return Dataset._write_scene(path, document, left_out)

    def load_scene(self, path):
        """Show a scene saved with ``save_scene``, before ``show()`` or while serving. Call it
        after adding the data: a volume of the same shape, layers and meshes of the same names.

        Points and lines this viewer does not have are added; those it has keep their data and
        get the saved style. Returns ``{revision, skipped, views, added}``; ``skipped``: what the
        file names but this viewer does not have."""
        self._check_show()
        document = json.loads(Path(path).read_text(encoding='utf-8'))
        return self._server.wait(lambda: Dataset(self, self)._set_scene(document))

    def export_html(self, path, slices=None, *, scene=None, bits=8, compact=True, data=None):
        """Write this dataset's scene as one HTML file that opens with a double click: no Python,
        server or network. The reader can turn it, change colormaps, clim, opacity and visibility,
        clip, save images and move the slices among the exported positions.

        ``slices``: the positions kept, e.g. ``{'x': [100, 200], 'z': range(50, 550, 50)}`` (sample
        indices, full resolution); every slice of that axis moves among them. The current positions
        are always kept, and are the only ones by default. ``scene``: a patch as for
        ``update_scene``, for the file only (camera, slices, styles, ...). Hidden layers and objects are
        in the file too, and clipping only hides: remove what the reader must not get.

        Size: slices take most of it, about one byte per sample and layer (labels far less).
        ``bits=16`` keeps continuous layers in 16 bits, for a clim much narrower than the value range
        (about twice the size); layers added with another ``encoding`` keep it. ``compact=True`` stores meshes in small integer steps (at most 0.02
        samples and 1/2000 of the clim); False keeps them exact. The rest is lossless.

        ``data``: a folder for the slices, meshes and page code, instead of putting them in the
        file. Pages exported to the same folder share what is equal, and a page loads a slice when
        it is moved there: for a site with many scenes of the same data. Such a page needs a web
        server (it does not open with a double click), with the folder at the same relative place.

        Works before ``show()`` and while serving. Not in the file: volume rendering, callbacks,
        other datasets of a comparison (export each). The values shown can be read from the file.
        Returns ``{path, bytes, slices, sizes}``; ``sizes``: bytes of the slices, of each object
        and of the page code. With ``data``: ``sizes`` is as in one file, ``bytes`` the page alone, and ``data`` has the
        folder's ``path``, the ``files`` and ``bytes`` this page uses, and the bytes ``written``
        (the rest was there already).
        """
        from .output.export import build_html
        from .output.shared import write_html
        text, report = build_html(self, slices, scene=scene, bits=bits, compact=compact)
        return {**report, **write_html(path, text, data)}

    def stop(self, wait=True):
        """Stop serving (open pages lose their connection). ``wait``: return once the port
        is free (from another thread than the server's)."""
        self._server.stop(wait)

    def __repr__(self):
        names = ', '.join(layer.name for layer in self.layers)
        state = f'serving on http://{self.host}:{self.port}' if self._server.listening.is_set() else 'not serving'
        return f'<geovox.Viewer {state}; layers: {names or "none"}>'


def _quick(volume, masks, port, host, cmap, clim, volume_options, view_kw):
    v = Viewer(host=host, port=port, **view_kw)
    v.add_volume(volume, **{**dict(cmap=cmap, clim=clim), **(volume_options or {})})
    for m in masks:
        m = dict(m) if isinstance(m, dict) else dict(data=m)
        v.add_mask(m.pop('data'), **m)
    return v


def show(volume, masks=(), port=8090, host='127.0.0.1', block=True, cmap='gray',
         clim=None, *, volume_options=None, **view_kw):
    """Quick entry: ``geovox.show(vol, masks=[dict(data=fault, cmap='jet')])``."""
    v = _quick(volume, masks, port, host, cmap, clim, volume_options, view_kw)
    return v.show(block=block)


def display(volume, masks=(), port=8090, host='127.0.0.1', height=600, cmap='gray',
            clim=None, *, volume_options=None, url=None, **view_kw):
    """Quick entry for Jupyter: show a volume (and masks) in the cell and return the Viewer.

    ``v = geovox.display(vol, masks=[dict(data=fault, cmap='jet')], port=8095, axes=True)``;
    later cells use ``await v.dataset().update_scene(...)``, ``v.display()`` for another view.
    Running the cell again replaces the earlier viewer on the same port.
    """
    v = _quick(volume, masks, port, host, cmap, clim, volume_options, view_kw)
    v.display(height, url=url)
    return v
