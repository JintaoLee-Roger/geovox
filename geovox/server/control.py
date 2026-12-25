"""Scene control for agents and scripts: one command per authenticated WebSocket.

The server owns the data and the display set by control; browser pages show it and keep
their own view adjustments. Commands:

* data, answered from the source volumes, no browser needed:
  ``list_views``, ``describe``, ``capabilities``, ``sample``, ``stats``
* display of a dataset (``pane``; ``'all'`` = every comparison dataset): ``update_scene``,
  checked and committed by the server, then pushed to every open page and to pages
  opened later; no browser needed
* writes, kept with the dataset and pushed to its pages: ``upsert_points``, ``upsert_lines``, ``upsert_mesh``,
  ``update_arrays``,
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

from ..core import fields, reads
from ..core.layer import MAX_VOLUME_LAYERS
from .live import Dataset, _merge_items, checked_patch, current_scene, find_layer, mesh_object

MAX_SAMPLE_POINTS = 4096
MAX_STATS_SAMPLES = 64 * 2**20         # read at once
MAX_WHOLE_STATS_SAMPLES = 256 * 2**20  # a whole volume read without being asked (exact)
PERCENTILES = (0.5, 1, 5, 25, 50, 75, 95, 99, 99.5)

DATA_ACTIONS = {'list_views', 'describe', 'capabilities', 'sample', 'stats', 'export_html', 'get_scene'}
PAGE_ACTIONS = {'get_state', 'update_page', 'wait_ready', 'pick', 'convert_coordinates', 'capture'}
WRITE_ACTIONS = {'update_scene', 'upsert_points', 'upsert_lines', 'upsert_mesh', 'update_arrays', 'remove_object', 'add_slice',
                 'remove_slice', 'update_slice', 'upsert_mesh_layer', 'remove_mesh_layer',
                 'refresh_layer', 'add_layer', 'remove_layer', 'set_scene'}
CONTROL_MESSAGE_BYTES = 2 ** 28  # largest control message once authenticated, e.g. a written slice


def _region(box):
    return {axis: [int(lo), int(hi)] for axis, (lo, hi) in zip('xyz', box)}


def _number(value):
    """JSON-safe scalar: ints stay ints, NaN/inf become None."""
    if isinstance(value, (np.integer, int, bool, np.bool_)):
        return int(value)
    value = float(value)
    if not math.isfinite(value):
        return None
    return int(value) if value.is_integer() and abs(value) < 2**53 else value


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
            if action == 'get_state' and view_id is None:
                return await self.page_state(self._viewer(args.get('pane')) if args.get('pane') else None, None)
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

    async def page_state(self, viewer, view_id):
        """State of page ``view_id``, else of the latest opened page of ``viewer``
        (any dataset when None)."""
        if view_id is None:
            open_ = [self.hub._server.pages.get(key) for key in self.views]
            pages = [page.view_id for page in open_ if page is not None and not page.render_tag
                     and (viewer is None or page.viewer is viewer)]
            if not pages:
                raise ValueError('no browser page of this dataset is open; describe works without one')
            view_id = pages[-1]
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

    def _target(self, view_id, pane):
        """The dataset (Viewer) of a page, else of ``pane``."""
        if view_id is not None:
            return self.hub._server.pages[self._view_id(view_id)].viewer
        return self._viewer(pane)

    @staticmethod
    def _layers(viewer, layers):
        """Volume layers by name (None: all of them)."""
        if not viewer.layers:
            raise ValueError(f'{viewer.name} has no volume, only points and meshes')
        if layers is None:
            return list(viewer.layers)
        if isinstance(layers, str):
            layers = [layers]
        if not isinstance(layers, list) or not all(isinstance(k, str) for k in layers):
            raise ValueError('layers are referenced by name; layers are ' + ', '.join(l.name for l in viewer.layers))
        return [find_layer(viewer, key) for key in layers]

    @staticmethod
    def _bounds(viewer):
        return ', '.join(f'{c["name"]} 0..{n - 1}' for c, n in zip(viewer.coordinates, viewer.shape))

    async def _list_views(self, view_id=None):
        return dict(views=self._view_list())

    async def _capabilities(self, view_id=None, section=None):
        return fields.capabilities(section, max_volume_layers=MAX_VOLUME_LAYERS)

    @staticmethod
    def _range_source(layer, shape):
        if layer.vrange_source is None:  # colors
            return {}
        partial = layer.vrange_source == 'preview' and any(
            (lo, hi) != (0, n) for (lo, hi), n in zip(layer._pbox, shape))
        return dict(range_source=layer.vrange_source, **(dict(range_region=_region(layer._pbox)) if partial else {}))

    async def _describe(self, view_id=None):
        datasets = []
        for pane, viewer in self._panes().items():
            now = current_scene(viewer)
            style = {l['name']: l for l in now['layers']}
            objects = {o['id']: o for o in now['objects']}
            datasets.append(dict(
                pane=pane, name=viewer.name, shape=list(viewer.shape),
                axes=viewer.coordinates,
                slices=[dict(id=s['id'], axis=a, index=s['index'], visible=s['visible'])
                        for a, s in zip(viewer.slice_axes, now['slices'])],
                layers=[dict(name=l.name, kind='rgba' if l.encoding == 'rgba' else 'mask' if l.overlay else 'volume',
                             dtype=str(getattr(l.data, 'dtype', '')), encoding=l.encoding,
                             range=[_number(v) for v in l.vrange], **self._range_source(l, viewer.shape),
                             clim=[_number(v) for v in style[l.name].get('clim', l.clim)],
                             cmap=style[l.name].get('cmap', l.cmap), visible=style[l.name]['visible'],
                             **(dict(classes=l.classes) if l.classes else {}),
                             **(dict(grid=l.data.grid) if getattr(l.data, 'grid', None) else {}))
                        for l in viewer.layers],
                geometry=[{**a.meta, **objects[key], **(dict(layers=_merge_items(
                    'name', a.meta['layers'], objects[key].get('layers', []))) if a.meta.get('layers') else {})}
                          for key, a in viewer.geometry.items()],
            ))
        notes = ['slices, clim, cmap and visible are what a page opened now shows (the program and update_scene); '
                 'an open page may have its own adjustments: get_state',
                 'indices are 0-based samples; coordinate = origin + index * step',
                 "range_source: 'value_range' (given), 'preview' (decimated samples, only of range_region if there "
                 "is one), 'source' (the file says it, or some full-resolution samples) or 'estimate' (some samples: "
                 'the preview of a large file is still being read); stats of a slice or region is exact',
                 'grid (of a layer with its own spacing or extent, or a nodata value): sample i of its data lies at '
                 'origin + i * step; elsewhere it has no value (None in sample, invalid in stats). stats counts '
                 'samples of the volume, so a sample of a coarser layer counts several times']
        if not all(viewer.layers for viewer in self._panes().values()):
            notes.append('a dataset without layers has no volume: indices count from the corner of the box around '
                         'its objects, but points and meshes are added at the positions of their own data')
        return dict(datasets=datasets, views=self._view_list(), notes=notes)

    async def _sample(self, view_id=None, points=None, pane=None, layers=None, space='index'):
        viewer = self._target(view_id, pane)
        pts = np.asarray(points, dtype=np.float64)
        if pts.ndim == 1:
            pts = pts[None]
        if pts.ndim != 2 or pts.shape[1] != 3 or not len(pts) or len(pts) > MAX_SAMPLE_POINTS:
            raise ValueError(f'points must be 1–{MAX_SAMPLE_POINTS} positions of [x, y, z]')
        if space == 'coordinate':
            pts = np.array([[(p - c['origin']) / c['step'] for p, c in zip(row, viewer.coordinates)]
                            for row in pts])
        elif space != 'index':
            raise ValueError("space must be 'index' or 'coordinate'")
        idx = np.rint(pts).astype(np.int64)
        chosen = self._layers(viewer, layers)
        outside = ~np.all((idx >= 0) & (idx < np.array(viewer.shape)), axis=1)
        if outside.any():
            raise ValueError(f'point {pts[np.argmax(outside)].tolist()} is outside the volume '
                             f'({self._bounds(viewer)})')
        overrides = dict(viewer.overrides)
        written = {key: n for n, key in enumerate(overrides)}  # in the order written

        def read():
            rows = []
            samples = {layer.name: reads.points(layer.data, *idx.T) for layer in chosen}
            for n, p in enumerate(idx):
                values = {}
                for layer in chosen:
                    keys = [key for axis in range(3) if (key := (layer.name, axis, int(p[axis]))) in written]
                    if keys:  # where written planes cross, the last one counts
                        key = max(keys, key=written.get)
                        value = overrides[key][tuple(int(p[a]) for a in range(3) if a != key[1])]
                    else:
                        value = samples[layer.name][n]
                    values[layer.name] = ([int(c) for c in np.ravel(value)] if layer.encoding == 'rgba'
                                          else _number(value))  # RGBA layers: [r, g, b, a]
                rows.append(dict(index=p.tolist(), coordinate=[
                    c['origin'] + int(i) * c['step'] for i, c in zip(p, viewer.coordinates)], values=values))
            return rows

        return dict(dataset=viewer.name, points=await asyncio.to_thread(read))

    async def _stats(self, view_id=None, pane=None, layers=None, axis=None, index=None, region=None,
                     exact=False):
        """Statistics of a slice, a box or (without either) the whole volume, from every sample.
        A whole volume above ``MAX_WHOLE_STATS_SAMPLES`` is summarized from the base preview, marked
        ``complete=False``: ``region`` and ``stride`` of each layer say what it covers.
        ``exact``: read everything, whatever the size, block by block."""
        viewer = self._target(view_id, pane)
        chosen = self._layers(viewer, layers)
        box = [slice(0, n) for n in viewer.shape]
        if axis is not None:
            axis = 'xyz'.index(axis) if isinstance(axis, str) else int(axis)
            if axis not in (0, 1, 2) or index is None or not 0 <= int(index) < viewer.shape[axis]:
                raise ValueError(f'axis must be 0–2 (or x/y/z) with an index inside ({self._bounds(viewer)})')
            box[axis] = int(index)
        if region is not None:
            if axis is not None:
                raise ValueError('give either axis/index or region')
            for key, bounds in region.items():
                a = 'xyz'.index(key) if isinstance(key, str) else int(key)
                lo, hi = int(bounds[0]), int(bounds[1])
                if not 0 <= lo < hi <= viewer.shape[a]:
                    raise ValueError(f'region bounds are [start, stop) inside ({self._bounds(viewer)})')
                box[a] = slice(lo, hi)
        box = [slice(b, b + 1) if isinstance(b, int) else b for b in box]
        size = math.prod(b.stop - b.start for b in box)
        everything = axis is None and region is None
        whole = everything and size > MAX_WHOLE_STATS_SAMPLES and not exact
        overrides = dict(viewer.overrides)

        def compute():
            out = []
            for layer in chosen:
                if whole:  # the decimated preview already in memory (Viewer(clip=...): of that region)
                    summary = self._summary(layer, layer.preview_values(),
                                            f'preview, every {viewer._stride} samples')
                    # counts of the looked at samples only: not under the names of real counts
                    summary.update({f'sampled_{k}': summary.pop(k) for k in ('labels', 'label_count')
                                    if k in summary})
                    out.append(dict(summary, region=_region(layer._pbox), stride=viewer._stride, complete=False,
                                    note=f'{size} samples: only one in {viewer._stride} along each axis was '
                                    'looked at, so thin or rare features (a fault one sample wide) can be missing. '
                                    'Do not conclude from this that something is absent: use exact=true '
                                    '(reads the whole layer), a region or a slice'))
                    continue
                if size > MAX_STATS_SAMPLES:
                    if not exact and not everything:
                        raise ValueError(f'region has {size} samples; above {MAX_STATS_SAMPLES} pass exact=true '
                                         '(reads all of them, block by block)')
                    out.append(self._blockwise(layer, box, overrides, viewer))
                    continue
                arr, written = self._read_box(layer, box, overrides)
                summary = dict(self._summary(layer, arr, 'exact'), complete=True)
                if written:  # same data as sample: planes written by update_slice replace the source
                    summary['source'] = 'exact, with written slices'
                    summary['written_slices'] = written
                out.append(summary)
            return out

        return dict(dataset=viewer.name, selection=dict(
            axis=axis, index=None if index is None else int(index),
            region=None if region is None else {k: list(v) for k, v in region.items()}),
            layers=await asyncio.to_thread(compute))

    @staticmethod
    def _read_box(layer, box, overrides):
        """Source values in a box of three slices, with every plane written by update_slice
        that crosses it put in place, the last written on top; returns (array, written planes as [axis, index])."""
        arr = np.asarray(layer.data[tuple(box)])
        written = []
        for (name, a, i), plane in overrides.items():
            if name != layer.name or not box[a].start <= i < box[a].stop:
                continue
            part = np.asarray(plane)[tuple(box[o] for o in range(3) if o != a)]
            if not written:
                arr = np.array(arr, dtype=np.result_type(arr, part))  # writable, wide enough
            elif arr.dtype != np.result_type(arr, part):
                arr = arr.astype(np.result_type(arr, part))
            target = [slice(None)] * 3
            target[a] = i - box[a].start
            arr[tuple(target)] = part
            written.append(['xyz'[a], int(i)])
        return arr, written

    def _blockwise(self, layer, box, overrides, viewer):
        """``_summary`` of a box too large to hold: read in blocks along x. Everything is
        exact but the percentiles, which come from the base preview."""
        x, sections = box[0], (box[1].stop - box[1].start) * (box[2].stop - box[2].start)
        step = max(1, MAX_STATS_SAMPLES // 4 // sections)
        rgba = layer.encoding == 'rgba'
        count = invalid = 0
        low, high, total, squares, labels, written = [], [], 0.0, 0.0, {}, []
        for start in range(x.start, x.stop, step):
            arr, planes = self._read_box(layer, [slice(start, min(start + step, x.stop)), *box[1:]], overrides)
            written += [p for p in planes if p not in written]
            flat = np.asarray(arr).reshape(-1, 4) if rgba else np.asarray(arr).ravel()
            count += len(flat)
            finite = flat[np.isfinite(flat)] if flat.dtype.kind == 'f' else flat
            invalid += len(flat) - len(finite)
            if not len(finite):
                continue
            low.append(finite.min(axis=0))
            high.append(finite.max(axis=0))
            total = total + finite.sum(axis=0, dtype=np.float64)
            squares = squares + np.square(finite, dtype=np.float64).sum(axis=0)
            if labels is not None and not rgba:
                labels = self._count_labels(finite, labels)
        result = dict(layer=layer.name, source='exact', count=count, complete=True)
        if rgba:
            low, high, mean = np.min(low, axis=0), np.max(high, axis=0), total / count
            return dict(result, kind='rgba', channels={
                c: dict(min=int(low[i]), max=int(high[i]), mean=float(mean[i])) for i, c in enumerate('rgba')})
        result['invalid'] = invalid
        if written:
            result.update(source='exact, with written slices', written_slices=written)
        if count == invalid:
            return result
        mean = total / (count - invalid)
        preview = self._summary(layer, layer.preview_values(), '') if layer.has_preview else {}
        result.update(min=_number(min(low)), max=_number(max(high)), mean=_number(mean),
                      std=_number(max(squares / (count - invalid) - mean ** 2, 0) ** 0.5))
        if preview:
            result['percentiles_source'] = f'preview, every {viewer._stride} samples'
        result.update({k: preview[k] for k in ('percentiles', 'suggested_clim') if k in preview})
        if labels is not None:
            order = sorted(labels, key=labels.get, reverse=True)
            result['labels'] = [dict(value=_number(v), count=labels[v]) for v in order[:32]]
            result['label_count'] = len(labels)
        return result

    @staticmethod
    def _count_labels(values, labels):
        """Add the counts of integer values to ``labels``; None once they are no labels (not
        integers, or more than 256 of them)."""
        if values.dtype.kind == 'b':
            values = values.view(np.uint8)
        if values.dtype.kind == 'f':
            if not np.array_equal(values, np.rint(values)):
                return None
        low, high = values.min().item(), values.max().item()
        if high - low < 2 ** 16:  # far faster than sorting
            offsets = values - low if values.dtype.kind == 'u' else values.astype(np.int64) - int(low)
            counts = np.bincount(offsets.astype(np.intp))
            found = np.flatnonzero(counts)
            new = {low + int(k): int(counts[k]) for k in found}
        else:
            found, counts = np.unique(values, return_counts=True)
            new = {v.item(): int(n) for v, n in zip(found[:257], counts)}
        labels = {k: labels.get(k, 0) + new.get(k, 0) for k in labels.keys() | new.keys()}
        return labels if len(labels) <= 256 else None

    @staticmethod
    def _summary(layer, arr, where):
        if layer.encoding == 'rgba':  # colors: per-channel ranges, no clim or labels
            px = np.asarray(arr).reshape(-1, 4)
            return dict(layer=layer.name, source=where, count=int(len(px)), kind='rgba', channels={
                c: dict(min=int(px[:, i].min()), max=int(px[:, i].max()), mean=float(px[:, i].mean()))
                for i, c in enumerate('rgba')} if len(px) else {})
        flat = np.asarray(arr).ravel()
        finite = flat[np.isfinite(flat)] if flat.dtype.kind == 'f' else flat
        result = dict(layer=layer.name, source=where, count=int(flat.size),
                      invalid=int(flat.size - finite.size))
        if not finite.size:
            return result
        f64 = finite.astype(np.float64)
        pct = np.percentile(f64, PERCENTILES)
        exact = finite if finite.dtype.kind in 'biu' else f64  # large integers keep their value
        result.update(min=_number(exact.min()), max=_number(exact.max()), mean=_number(f64.mean()),
                      std=_number(f64.std()),
                      percentiles={str(p): _number(v) for p, v in zip(PERCENTILES, pct)},
                      suggested_clim=[_number(pct[1]), _number(pct[-2])])
        if flat.dtype.kind in 'biu' or np.all(f64 == np.rint(f64)):
            # integers are counted as themselves: float64 would merge labels above 2**53
            values, counts = np.unique(finite if finite.dtype.kind in 'biu' else f64, return_counts=True)
            if len(values) <= 256:
                order = np.argsort(-counts)[:32]
                result['labels'] = [dict(value=_number(values[i]), count=int(counts[i])) for i in order]
                result['label_count'] = int(len(values))
        return result

    async def _add_pick_values(self, view_id, hit):
        index = hit.get('sample') or hit.get('index')
        if index is None:
            return
        viewer = self.hub._server.pages[view_id].viewer
        if not viewer.layers:
            return
        point = np.rint(np.asarray(index, dtype=np.float64))
        if not np.all((point >= 0) & (point < np.array(viewer.shape))):
            return
        sampled = await self._sample(view_id, points=[point.tolist()])
        hit['values'] = sampled['points'][0]['values']
        hit['values_quality'] = {name: 'exact' for name in hit['values']}  # read from the source
        hit['values_index'] = sampled['points'][0]['index']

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
    def _write_targets(self, view_id, pane):
        """Datasets to change: the dataset of ``view_id``, ``pane``, or every one (``'all'``)."""
        if pane == 'all':
            return [Dataset(v, self.hub) for v in self._panes().values()]
        if view_id is not None:
            return [Dataset(self.hub._server.pages[self._view_id(view_id)].viewer, self.hub)]
        if pane is None and len(self._panes()) > 1:
            raise ValueError('several datasets are served; pass pane (a pane or dataset name, or "all"). '
                             'Datasets: ' + ', '.join(f'{p} ({v.name})' for p, v in self._panes().items()))
        return [Dataset(self._viewer(pane), self.hub)]

    async def _write(self, action, view_id, args):
        targets = self._write_targets(view_id, args.pop('pane', None))
        if len(targets) > 1:  # what one of them cannot take must not change the others
            for target in targets:
                self._precheck(action, target.viewer, args)
        results = []
        for target in targets:
            result = await getattr(self, '_' + action)(target, **args)
            dataset = target.viewer.name
            results.append(dict(result, dataset=dataset) if isinstance(result, dict) else result)
        return results[0] if len(results) == 1 else dict(results=results)

    @staticmethod
    def _precheck(action, viewer, args):
        if action == 'update_scene':
            rest = {k: v for k, v in args.items() if k not in ('patch', 'missing', 'origin')}
            checked_patch(viewer, {**(args.get('patch') or {}), **rest}, args.get('missing', 'error'))
        elif action in ('refresh_layer', 'remove_layer', 'update_slice'):
            found = find_layer(viewer, args.get('layer'))
            if action == 'remove_layer' and found is viewer.layers[0]:
                raise ValueError('the base volume cannot be removed')
        elif action == 'add_layer' and args.get('name') is not None:
            viewer._check_slot(args['name'])
        elif action in ('upsert_mesh_layer', 'remove_mesh_layer'):
            mesh_object(viewer, args.get('object_id'))
        elif action == 'update_arrays' and args.get('object_id') not in viewer.geometry:
            raise KeyError(f'no object {args.get("object_id")!r} in {viewer.name}')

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
