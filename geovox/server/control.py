"""Scene control for agents and scripts: one command per authenticated WebSocket.

The server owns the data and the display set by control; browser pages show it and keep
their own view adjustments. Commands:

* data, answered from the source volumes, no browser needed:
  ``list_views``, ``describe``, ``capabilities``, ``sample``, ``stats``
* display of a dataset (``pane``; ``'all'`` = every comparison dataset): ``update_scene``,
  checked and committed by the server, then pushed to every open page and to pages
  opened later; no browser needed
* writes, kept with the dataset and pushed to its pages: ``upsert_points``, ``upsert_lines``, ``upsert_mesh``,
  ``update_arrays``, ``upsert_custom``, ``update_custom`` (a script only with ``Viewer(allow_scripts=True)``),
  ``remove_object``, ``upsert_mesh_layer``, ``remove_mesh_layer``, ``add_slice``,
  ``remove_slice``, ``update_slice``, ``refresh_layer``, ``add_layer``, ``remove_layer``.
  3D data is passed as a file path the server reads (.npy or .zarr), never sent over the
  connection.
* one real page (``view_id``, optional while one page is open): ``get_state``,
  ``update_page`` (this page's view only, not kept), ``wait_ready``, ``pick`` (enriched
  with exact values), ``convert_coordinates``, ``capture``

A command is ``{"action", "view_id"?, "args"}``. ``update_slice`` and
``upsert_mesh_layer`` and ``update_arrays`` may announce ``"binary": {"dtype", "shape"}`` and send the array
as the next binary message; ``upsert_points``, ``upsert_lines`` and ``upsert_mesh`` announce
``"arrays": [{"path", "dtype", "shape", "sizes"}]``, arguments that follow in one binary message each (``sizes``: a
list of arrays, joined). Replies are ``{"result": ...}`` or ``{"error": "..."}``.
"""

import asyncio
import hmac
import json
import math
from uuid import uuid4

import numpy as np
from websockets.exceptions import ConnectionClosed

from ..core import fields
from ..core.layer import MAX_VOLUME_LAYERS
from ..core.region import nearest
from . import queries
from .live import Dataset, find_layer
from .queries import number, region_of
from .scene import current_scene, merge_items

DATA_ACTIONS = {'list_views', 'describe', 'capabilities', 'sample', 'stats', 'export_html', 'get_scene'}
PAGE_ACTIONS = {'get_state', 'update_page', 'wait_ready', 'pick', 'convert_coordinates', 'capture'}
WRITE_ACTIONS = {'update_scene', 'upsert_points', 'upsert_lines', 'upsert_mesh', 'update_arrays', 'remove_object', 'add_slice',
                 'remove_slice', 'update_slice', 'upsert_mesh_layer', 'remove_mesh_layer',
                 'refresh_layer', 'add_layer', 'remove_layer', 'set_scene', 'upsert_custom', 'update_custom'}
CONTROL_MESSAGE_BYTES = 2 ** 28  # largest control message once authenticated, e.g. a written slice


def _index(value):
    """Sample index from JSON: integral floats such as 120.0 are accepted."""
    value = float(value)
    if not value.is_integer():
        raise ValueError(f'slice index must be an integer, got {value}')
    return int(value)


class SceneControl:
    def __init__(self, token, hub):
        self.token = token
        self.hub = hub        # the Viewer being served
        self.views = {}       # view_id -> (ws, pane), ready browser views
        self.pending = {}

    # ------------------------------------------------------------ plumbing
    def reply(self, view_id, message):
        entry = self.pending.get(message.get('id'))
        if entry is not None and entry[0] == view_id and not entry[1].done():
            entry[1].set_result(message)

    def remove(self, view_id):
        self.views.pop(view_id, None)
        for owner, future in self.pending.values():
            if owner == view_id and not future.done():
                future.set_result(dict(error='browser view disconnected'))

    async def handle(self, ws):
        if not self.token or not hmac.compare_digest(
            ws.request.headers.get('Authorization', '').encode(),
            ('Bearer ' + self.token).encode(),
        ):
            await ws.close(1008, 'scene control requires a valid token')
            return
        ws.protocol.max_message_size = CONTROL_MESSAGE_BYTES  # authenticated: large writes allowed
        try:
            try:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 10))
                if not isinstance(msg, dict) or not isinstance(msg.get('args', {}), dict):
                    raise ValueError('expected {"action": ..., "view_id": ..., "args": {...}}')
                args = dict(msg.get('args') or {})
                if msg.get('binary') is not None:
                    args['data'] = await self._receive_array(ws, msg['binary'])
                for spec in msg.get('arrays') or []:
                    array, (*parents, name) = await self._receive_array(ws, spec), spec['path']
                    inside = args
                    for key in parents:
                        inside = inside.setdefault(key, {})
                    inside[name] = array if spec.get('sizes') is None else np.split(array, np.cumsum(spec['sizes'])[:-1])
                result = await self.dispatch(msg.get('action'), msg.get('view_id'), args)
                reply = dict(result=result)
            except asyncio.TimeoutError:  # distinct from TimeoutError on Python 3.10
                reply = dict(error='scene command timed out')
            except (ValueError, TypeError, KeyError, IndexError, RuntimeError, OSError) as exc:
                reply = dict(error=str(exc) or type(exc).__name__)
            await ws.send(json.dumps(reply, allow_nan=False))
        except ConnectionClosed:
            pass

    @staticmethod
    async def _receive_array(ws, spec):
        data = await asyncio.wait_for(ws.recv(), 30)
        if not isinstance(data, bytes) or not isinstance(spec, dict):
            raise ValueError('binary payload must follow its {"dtype", "shape"} header')
        dtype = np.dtype(str(spec['dtype']))
        shape = tuple(int(n) for n in spec['shape'])
        if dtype.kind not in 'biuf' or len(data) != dtype.itemsize * math.prod(shape):
            raise ValueError('binary payload does not match its dtype and shape')
        return np.frombuffer(data, dtype).reshape(shape)

    async def dispatch(self, action, view_id, args):
        if action in DATA_ACTIONS:
            return await getattr(self, '_' + action)(view_id, **args)
        if action in PAGE_ACTIONS:
            if action == 'get_state':
                return await self.page_state(self._target(view_id, args.get('pane')), view_id)
            page = self.hub._server.pages[self._view_id(view_id)]
            if action == 'update_page':
                patch = args.pop('patch', None)
                return await page._update_scene({**(patch or {}), **args.pop('fields', {})},
                                                args.get('missing', 'error'), args.get('origin'))
            if action == 'wait_ready':
                return await page._wait_ready(float(args.get('timeout', 30)))
            if action == 'capture':
                return await page._capture(args)
            result = await self._relay(page.view_id, action, args)
            if action == 'pick' and isinstance(result, dict):
                await self._add_pick_values(page.view_id, result)
            return result
        if action in WRITE_ACTIONS:
            return await self._write(action, view_id, args)
        known = sorted(DATA_ACTIONS | PAGE_ACTIONS | WRITE_ACTIONS)
        raise ValueError(f'unknown action {action!r}; use one of {", ".join(known)}')

    def _view_list(self):
        views = []
        for key, (_, pane) in self.views.items():
            view = dict(view_id=key, pane=pane, name=self._viewer(pane).name)
            page = self.hub._server.pages.get(key)
            if page is not None and page.render_tag:
                view['render'] = page.render_tag  # headless render_scene view
            views.append(view)
        return views

    def _view_id(self, view_id):
        if view_id is None and len(self.views) == 1:
            return next(iter(self.views))
        if isinstance(view_id, str) and view_id in self.views:
            return view_id
        if not self.views:
            raise ValueError('no browser view is open; open the viewer page first '
                             '(describe, sample and stats work without one)')
        choices = '; '.join(f"{v['view_id']} (pane {v['pane']}, {v['name']})" for v in self._view_list())
        what = 'several browser views are open' if view_id is None else f'unknown view_id {view_id!r}'
        raise ValueError(f'{what}; pass view_id, one of: {choices}')

    async def page_state(self, viewer, view_id=None):
        """State of the page ``view_id`` of ``viewer``, else of its latest opened page."""
        if view_id is None:
            open_ = [self.hub._server.pages.get(key) for key in self.views]
            pages = [page.view_id for page in open_ if page is not None and not page.render_tag and page.viewer is viewer]
            if not pages:
                raise ValueError('no browser page of this dataset is open; describe works without one')
            view_id = pages[-1]
        elif self.hub._server.pages[self._view_id(view_id)].viewer is not viewer:
            raise ValueError(f'view_id {view_id} is a page of another dataset')
        return await self._relay(self._view_id(view_id), 'get_state', {})

    async def _relay(self, view_id, action, args, timeout=30):
        cmd_id = uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.pending[cmd_id] = (view_id, future)
        try:
            ws, _ = self.views[view_id]
            await ws.send(json.dumps(dict(type='scene_command', id=cmd_id, action=action, args=args)))
            reply = await asyncio.wait_for(future, timeout)
        except ConnectionClosed:
            raise RuntimeError('browser view disconnected') from None
        finally:
            self.pending.pop(cmd_id, None)
        if 'error' in reply:
            raise ValueError(reply['error'])
        return reply.get('result')

    # ----------------------------------------------------------- datasets
    def _panes(self):
        return self.hub._panes()

    def _viewer(self, pane):
        if pane in (None, 'main'):
            return self.hub._main()
        viewer = self._panes().get(pane)
        if viewer is None:
            matches = [v for v in self._panes().values() if v.name == pane]
            if len(matches) == 1:
                return matches[0]
            raise ValueError(f'unknown dataset {pane!r}; use a pane or name from describe: '
                             + ', '.join(f'{p} ({v.name})' for p, v in self._panes().items()))
        return viewer

    def _targets(self, view_id, pane):
        """The datasets (Viewers) a command is for: that of the page ``view_id``, ``pane``, or every one
        (``'all'``). The same for reading and writing: with several datasets nothing is guessed, as
        what was read from one is the reason for what is written to another."""
        panes = self._panes()
        if view_id is None:
            if pane == 'all':
                return list(panes.values())
            if pane is None and len(panes) > 1:
                raise ValueError('several datasets are served; pass pane (a pane or dataset name, or "all" where it is '
                                 'supported). Datasets: ' + ', '.join(f'{p} ({v.name})' for p, v in panes.items()))
            return [self._viewer(pane)]
        viewer = self.hub._server.pages[self._view_id(view_id)].viewer
        if pane is not None and (pane == 'all' or self._viewer(pane) is not viewer):
            raise ValueError(f'view_id {view_id} is a page of dataset {self._pane_of(viewer)}, but pane is {pane!r}: '
                             'give one of them')
        return [viewer]

    def _target(self, view_id, pane):
        """As ``_targets``, for what is asked of a single dataset."""
        if pane == 'all':
            raise ValueError('this command takes one dataset; ask for each pane: ' + ', '.join(self._panes()))
        return self._targets(view_id, pane)[0]

    def _pane_of(self, viewer):
        return next((p for p, v in self._panes().items() if v is viewer), 'main')

    async def _list_views(self, view_id=None):
        return dict(views=self._view_list())

    async def _capabilities(self, view_id=None, section=None):
        return {**fields.capabilities(section, max_volume_layers=MAX_VOLUME_LAYERS), 'allow_scripts': self.hub.allow_scripts}

    @staticmethod
    def _range_source(layer, shape):
        if layer.vrange_source is None:  # colors
            return {}
        partial = layer.vrange_source == 'preview' and any(
            (lo, hi) != (0, n) for (lo, hi), n in zip(layer._pbox, shape))
        return dict(range_source=layer.vrange_source, **(dict(range_region=region_of(layer._pbox)) if partial else {}))

    async def _describe(self, view_id=None):
        datasets = []
        for pane, viewer in self._panes().items():
            now = current_scene(viewer)
            style = {l['name']: l for l in now['layers']}
            objects = {o['id']: o for o in now['objects']}
            datasets.append(dict(
                pane=pane, name=viewer.name, shape=list(viewer.shape),
                axes=viewer.coordinates,
                slices=[dict(id=s.id, axis=s.axis, index=shown['index'], visible=shown['visible'])
                        for s, shown in zip(viewer.slices, now['slices'])],
                layers=[dict(name=l.name, kind='rgba' if l.encoding == 'rgba' else 'mask' if l.overlay else 'volume',
                             dtype=str(getattr(l.data, 'dtype', '')), encoding=l.encoding,
                             range=[number(v) for v in l.vrange], **self._range_source(l, viewer.shape),
                             clim=[number(v) for v in style[l.name].get('clim', l.clim)],
                             cmap=style[l.name].get('cmap', l.cmap), visible=style[l.name]['visible'],
                             **({} if l.encoding == 'rgba' else dict(norm=style[l.name].get('norm', l.norm))),
                             blend=style[l.name].get('blend', l.blend),
                             **(dict(contours=lines) if (lines := style[l.name].get('contours', l.contours)) else {}),
                             **(dict(classes=l.classes) if l.classes else {}),
                             **(dict(written_slices=written) if (written := [
                                 ['xyz'[a], i] for name, a, i in viewer.overrides if name == l.name]) else {}),
                             **(dict(grid=l.data.grid) if getattr(l.data, 'grid', None) else {}))
                        for l in viewer.layers],
                geometry=[{**a.meta, **objects[key], **(dict(layers=merge_items(
                    'name', a.meta['layers'], objects[key].get('layers', []))) if a.meta.get('layers') else {})}
                          for key, a in viewer.geometry.items()],
            ))
        notes = ['slices, clim, cmap and visible are what a page opened now shows (the program and update_scene); '
                 'an open page may have its own adjustments: get_state',
                 'indices are 0-based samples; coordinate = origin + index * step',
                 "range_source: 'value_range' (given), 'preview' (decimated samples, only of range_region if there "
                 "is one), 'source' (the file says it, or some full-resolution samples) or 'estimate' (some samples: "
                 'the preview of a large file is still being read, or the program wants none)',
                 'stats counts every sample of a slice or region; its percentiles, suggested_clim and label list are a '
                 'help for choosing colors. Compute results from the original data',
                 'written_slices: slices of the layer that show what update_slice gave instead of the source; sample '
                 'and stats of a region or the volume read the source, stats of such a slice (axis, index) what it shows',
                 'grid (of a layer with its own spacing or extent, or a nodata value): sample i of its data lies at '
                 'origin + i * step; elsewhere it has no value (None in sample, invalid in stats). stats counts '
                 'samples of the volume, so a sample of a coarser layer counts several times']
        if not all(viewer.layers for viewer in self._panes().values()):
            notes.append('a dataset without layers has no volume: indices count from the corner of the box around '
                         'its objects, but points and meshes are added at the positions of their own data')
        return dict(datasets=datasets, views=self._view_list(), notes=notes)

    async def _sample(self, view_id=None, points=None, pane=None, layers=None, space='index'):
        viewer = self._target(view_id, pane)
        return dict(dataset=viewer.name, points=await asyncio.to_thread(
            queries.sample, viewer, points, layers=layers, space=space))

    async def _stats(self, view_id=None, pane=None, layers=None, axis=None, index=None, region=None, exact=False):
        viewer = self._target(view_id, pane)
        selection, found = await asyncio.to_thread(
            queries.stats, viewer, layers=layers, axis=axis, index=index, region=region, exact=exact)
        return dict(dataset=viewer.name, selection=selection, layers=found)

    async def _add_pick_values(self, view_id, hit):
        """The page answers a pick with the values it draws; here come those of the data."""
        index = hit.get('sample') or hit.get('index')
        viewer = self.hub._server.pages[view_id].viewer
        if index is None or not viewer.layers:
            return
        point = nearest(index)
        if not np.all((point >= 0) & (point < np.array(viewer.shape))):
            return
        [row] = await asyncio.to_thread(queries.sample, viewer, point,
                                        shown_on=hit.get('axis') if hit.get('kind') == 'slice' else None)
        hit['values'], hit['values_index'] = row['values'], row['index']
        hit['values_quality'] = {name: 'exact' for name in row['values']}

    async def _export_html(self, view_id=None, pane=None, slices=None, scene=None, bits=8, compact=True):
        """The file itself goes to the client, which writes it on its own machine."""
        from ..output.export import build_html
        text, report = await asyncio.to_thread(build_html, self._target(view_id, pane), slices, scene=scene,
                                               bits=bits, compact=compact)
        return dict(report, html=text)

    async def _get_scene(self, view_id=None, pane=None):
        """The scene file's content (``save_scene``); the client writes the file."""
        document, left_out = await Dataset(self._target(view_id, pane), self.hub)._scene_document(view_id)
        return dict(document=document, left_out=left_out)

    # -------------------------------------------------------------- writes
    async def _write(self, action, view_id, args):
        if args.get('script') is not None and action.endswith('_custom') and not self.hub.allow_scripts:
            raise PermissionError('this viewer takes no scripts over the control connection, as they run in the browser of everyone who '
                                  'has the page open. To allow it, start it with Viewer(allow_scripts=True) or geovox --allow-scripts; '
                                  'the program of the viewer itself can always use add_custom and dataset().upsert_custom')
        targets = [Dataset(v, self.hub) for v in self._targets(view_id, args.pop('pane', None))]
        if len(targets) > 1:  # what one of them cannot take must not change the others
            for target in targets:
                try:
                    target.check(action, args)
                except (ValueError, TypeError, KeyError) as exc:
                    raise ValueError(f'{target.pane}: {exc.args[0] if exc.args else exc}. Nothing was changed') from exc
        results, done = [], []
        for target in targets:
            try:
                result = await getattr(self, '_' + action)(target, **args)
            except Exception as exc:
                if not done:
                    raise
                # the datasets are independent: no way back for those that have it (checked above
                # as far as that is possible without reading the data)
                raise RuntimeError(f'{target.pane}: {exc}. Changed before that: {", ".join(done)}') from exc
            done.append(target.pane)
            results.append(dict(result, dataset=target.viewer.name) if isinstance(result, dict) else result)
        return results[0] if len(results) == 1 else dict(results=results)

    @staticmethod
    async def _update_scene(target, patch=None, missing='error', origin=None, **fields):
        return await target.update_scene({**(patch or {}), **fields}, missing=missing, origin=origin)

    @staticmethod
    async def _set_scene(target, document):
        return await target._set_scene(document)

    @staticmethod
    def _meta(target, object_id, written):
        if written is False:
            raise RuntimeError('superseded by a newer update of the same object')
        return dict(object=target.viewer.geometry[object_id].meta)

    async def _upsert_points(self, target, object_id, points, **style):
        return self._meta(target, object_id, await target.upsert_points(object_id, points, **style))

    async def _upsert_lines(self, target, object_id, lines, **style):
        return self._meta(target, object_id, await target.upsert_lines(object_id, lines, **style))

    async def _upsert_mesh(self, target, object_id, vertices, faces, **style):
        return self._meta(target, object_id, await target.upsert_mesh(object_id, vertices, faces, **style))

    async def _update_arrays(self, target, object_id, arrays=None, data=None, **given):
        """``arrays``: [[name, shape, dtype], ...] of the parts packed in the binary message,
        in order ('positions', 'faces', 'values', 'face_values', ..., 'attribute:<name>'); or
        the arrays as JSON."""
        if data is not None:
            raw, at = data.tobytes(), 0
            if any(dtype not in (('<u4',) if part == 'faces' else ('<f4', '<f8')) for part, _, dtype in arrays or []):
                raise ValueError('arrays are sent as <f4 or <f8, faces as <u4')
            sizes = [math.prod(shape) * np.dtype(dtype).itemsize for _, shape, dtype in arrays or []]
            if sum(sizes) != len(raw):
                raise ValueError(f'the arrays {arrays} need {sum(sizes)} bytes, got {len(raw)}')
            for (part, shape, dtype), size in zip(arrays, sizes):
                chunk = np.frombuffer(raw[at:at + size], dtype).reshape(shape)
                at += size
                if part.startswith('attribute:'):
                    given.setdefault('attributes', {})[part[len('attribute:'):]] = chunk
                else:
                    given[part] = chunk
        meta = await target.update_arrays(object_id, **given)
        if meta is False:
            raise RuntimeError('superseded by a newer pick')
        return dict(object_id=object_id, version=meta['version'])

    @staticmethod
    def _custom_data(data, arrays, files):
        """``data`` of a custom object from its message: arrays came as binary messages, ``files`` names
        those that are bytes."""
        arrays = {k: a.tobytes() if k in files else a for k, a in (arrays or {}).items()}
        return {**(data or {}), **arrays}

    async def _upsert_custom(self, target, object_id, script, data=None, arrays=None, files=(), **options):
        return self._meta(target, object_id, await target.upsert_custom(
            object_id, script, self._custom_data(data, arrays, files), **options))

    async def _update_custom(self, target, object_id, data=None, script=None, arrays=None, files=()):
        meta = await target.update_custom(object_id, self._custom_data(data, arrays, files), script=script)
        if meta is False:
            raise RuntimeError('superseded by a newer pick')
        return dict(object_id=object_id, version=meta['version'])

    @staticmethod
    async def _remove_object(target, object_id):
        return dict(removed=object_id, existed=bool(await target.remove_object(object_id)))

    @staticmethod
    async def _upsert_mesh_layer(target, object_id, name, data=None, per_face=False, **style):
        if data is None:
            raise ValueError('upsert_mesh_layer needs values, one per vertex or triangle')
        meta = await target.upsert_mesh_layer(object_id, name, **{'face_values' if per_face else 'values': data.ravel()}, **style)
        return dict(object_id=object_id, layer=meta)

    @staticmethod
    async def _remove_mesh_layer(target, object_id, name):
        return dict(object_id=object_id, removed=name,
                    existed=bool(await target.remove_mesh_layer(object_id, name)))

    @staticmethod
    async def _add_slice(target, axis, index, slice_id=None, visible=True):
        index = _index(index)
        return dict(slice_id=await target.add_slice(axis, index, slice_id=slice_id, visible=visible),
                    axis=axis, index=index)

    @staticmethod
    async def _remove_slice(target, slice_id):
        return dict(removed=slice_id, existed=bool(await target.remove_slice(slice_id)))

    @staticmethod
    async def _update_slice(target, axis, index, layer=None, data=None):
        found = find_layer(target.viewer, layer)
        index = _index(index)
        await target.update_slice(axis, index, data, layer=found.name)
        return dict(layer=found.name, axis=axis, index=index, restored=data is None)

    @staticmethod
    def _path(path):
        if not isinstance(path, str) or not path:
            raise ValueError('3D data is passed as path: a .npy file or .zarr array the server can read')
        return path

    async def _refresh_layer(self, target, layer=None, region=None, path=None, value_range=None, clim=None):
        found = find_layer(target.viewer, layer)
        await target.refresh_layer(found.name, region=region, data=None if path is None else self._path(path),
                                   value_range=value_range, clim=clim)
        return dict(layer=found.name, region=region, replaced=path is not None,
                    value_range=list(found.vrange), clim=list(found.clim))

    async def _add_layer(self, target, path=None, name=None, kind='mask', **style):
        return dict(layer=await target.add_layer(self._path(path), name, kind, **style))

    @staticmethod
    async def _remove_layer(target, layer):
        return await target.remove_layer(layer)
