"""Server side of a running viewer: a dataset (shared by its pages) and one page.

* ``Dataset`` (``viewer.dataset(pane)``, ``event.dataset``): the data and display of one
  dataset, owned by the server. Every change is checked and committed on the server,
  pushed to all its open pages and kept, so pages opened later start from it. Returning
  means committed; the pages follow asynchronously (``Page.wait_ready`` waits for one).
  Source arrays are only read.
* ``Page`` (``viewer.page(view_id)``, ``event.page``): one open browser page. Its view
  changes affect that page only and are not kept by the server (like what a user does
  on the page); it also reads state, waits until drawn, captures and picks.
"""

import asyncio
import base64
import dataclasses
import itertools
from contextvars import ContextVar
from dataclasses import dataclass
import json
import logging
from operator import index
from pathlib import Path
import re
from uuid import uuid4

import numpy as np

from .. import colormaps
from ..core import fields, region
from ..core.geometry import Geometry, polylines
from . import scene_file
from .protocol import frame, lut_frames

log = logging.getLogger(__name__)
_pick_context = ContextVar('geovox_pick', default=None)
MAX_UPLOAD = 2 ** 28    # bytes of large data (pictures) a page may have on the way
SCENE_LOG_LIMIT = 200  # update_scene patches kept one by one; older ones are merged


@dataclass(frozen=True)
class PickEvent:
    """A click on a page. ``page``: the page clicked; ``dataset``: its dataset, for writes.
    Writes made by a callback after a newer pick of the same page are skipped (return False)."""
    page: 'Page'
    dataset: 'Dataset'
    hit: dict
    modifiers: dict
    revision: int


@dataclass(frozen=True)
class ChangeEvent:
    """A change of one page's view. source: panel, keyboard, pointer, command, link or
    system; origin: the string a command passed, so a caller can ignore its own echo."""
    page: 'Page'
    revision: int
    source: str
    origin: object
    patch: dict


@dataclass(frozen=True)
class MessageEvent:
    """A message a page sent with ``embedViewer().send(message)``. ``message``: the JSON
    value as sent (untrusted input: anyone who can open the page can send one); ``page``
    and ``dataset`` as for a pick. The callback's return value goes back to the page."""
    page: 'Page'
    dataset: 'Dataset'
    message: object


def _jsonable(value):
    """``value`` as plain JSON (numpy scalars and arrays converted), or TypeError."""
    def default(x):
        if isinstance(x, np.generic):
            return x.item()
        if isinstance(x, np.ndarray):
            return x.tolist()
        raise TypeError(f'cannot send {type(x).__name__} to the page; return JSON values')
    return json.loads(json.dumps(value, default=default, allow_nan=False))


def plane(viewer, axis, position):
    """(axis, index) from 0/1/2 or 'x'/'y'/'z' and an integral index, bounds-checked."""
    if not viewer.layers:
        raise ValueError('no volume, so no slices')
    if isinstance(axis, str) and axis.lower() in ('x', 'y', 'z'):
        axis = 'xyz'.index(axis.lower())
    position = float(position)
    if not position.is_integer():
        raise ValueError(f'slice index must be an integer, got {position}')
    axis, position = index(axis), int(position)
    if axis not in (0, 1, 2) or not 0 <= position < viewer.shape[axis]:
        bounds = ', '.join(f'{"xyz"[a]} 0..{n - 1}' for a, n in enumerate(viewer.shape))
        raise ValueError(f'slice axis or index is out of bounds ({bounds})')
    return axis, position


def new_slice_id(axis, slice_id, taken):
    taken = set(taken)
    if slice_id is None:
        number = 1
        while f'slice-{axis}-{number}' in taken:
            number += 1
        return f'slice-{axis}-{number}'
    if not isinstance(slice_id, str) or not re.fullmatch(r'[\w-]+', slice_id) or slice_id in taken:
        raise ValueError(f'slice_id must be a new id of letters, digits, _ or -; taken: {", ".join(sorted(taken))}')
    return slice_id


def mesh_object(viewer, object_id):
    asset = viewer.geometry.get(object_id)
    if asset is None or asset.meta['kind'] != 'mesh':
        meshes = sorted(k for k, a in viewer.geometry.items() if a.meta['kind'] == 'mesh')
        raise ValueError(f'unknown mesh {object_id!r}; meshes are {", ".join(meshes) or "none"}')
    return asset


def slice_array(viewer, axis, data):
    array = np.array(data, copy=True)
    if array.dtype.kind == 'b':
        array = array.astype(np.uint8)
    shape = tuple(n for i, n in enumerate(viewer.shape) if i != axis)
    if array.shape != shape or array.dtype.kind not in 'iuf':
        raise ValueError(f'slice data must be a numeric array with shape {shape}, got {array.shape}')
    return array


def find_layer(viewer, layer=None):
    """A volume layer by name; None is the base volume."""
    if not viewer.layers:
        raise ValueError('this viewer has no volume')
    if layer is None:
        return viewer.layers[0]
    if not isinstance(layer, str):
        raise ValueError(f'volume layers are referenced by name (None = the base volume), got {layer!r}; '
                         'layers are ' + ', '.join(l.name for l in viewer.layers))
    found = next((l for l in viewer.layers if l.name == layer), None)
    if found is None:
        raise ValueError(f'unknown layer {layer!r}; layers are ' + ', '.join(l.name for l in viewer.layers))
    return found


# ------------------------------------------------------------- scene patches
def _merge_items(key, old, new):
    out = {item[key]: dict(item) for item in old}
    for item in new:
        merged = {**out.get(item[key], {}), **item}
        if key == 'id' and 'layers' in item and 'layers' in out.get(item[key], {}):
            merged['layers'] = _merge_items('name', out[item[key]]['layers'], item['layers'])
        out[item[key]] = merged
    return list(out.values())


def merge_patch(a, b):
    """One patch with the effect of applying (normalized) ``a`` then ``b``."""
    out = dict(a)
    for key, value in b.items():
        if key in ('camera', 'interaction', 'axes', 'clip', 'volume') and isinstance(out.get(key), dict):
            out[key] = {**out[key], **value}
        elif key in ('slices', 'objects'):
            out[key] = _merge_items('id', out.get(key, []), value)
        elif key == 'layers':
            out[key] = _merge_items('name', out.get(key, []), value)
        else:
            out[key] = value
    return out


def kept_patch(viewer):
    """The update_scene patches kept for this dataset, as one."""
    patch = viewer.scene_base[1] if viewer.scene_base else {}
    for _, item in viewer.scene_log:
        patch = merge_patch(patch, item)
    return patch


def checked_patch(viewer, patch, missing='error'):
    """``fields.validate`` for a patch of the dataset; volume rendering that cannot fit is an error."""
    patch, skipped = fields.validate(viewer, patch, missing=missing)
    if (patch.get('volume') or {}).get('enabled'):
        clip = {**viewer.view['clip'], **kept_patch(viewer).get('clip', {}), **patch.get('clip', {})}
        region.check_rendering(region.region_box(clip, viewer.shape))
    return patch, skipped


def current_scene(viewer):
    """What a page opened now shows, as one patch: the settings of the program, then the
    update_scene patches kept. A camera distance of None: the page fits the scene into its
    window (around its middle when no center is given)."""
    v, view = viewer, viewer.view
    camera = {k: x for k, x in view['camera'].items() if x is not None or k == 'distance'}
    colorbar = view['colorbar']
    if colorbar == 'auto':  # as SceneState in the page
        colored = next((a.meta['id'] for a in v.geometry.values() if a.meta['values'] and a.meta['visible']), None)
        colorbar = colored if not v.layers else None if v.layers[0].encoding == 'rgba' else v.layers[0].name
    state = dict(
        camera=dict(camera, fov=view['fov'], axis_scales=view['axis_scales']),
        interaction=dict(probe=view['show_probe'], pick=view['show_pick'], **{k: view[k] for k in (
            'intersection_lines', 'line_color', 'line_width', 'drag_mode', 'full_res_drag', 'selected_axis')}),
        axes=view['axes'], clip=view['clip'], **({'volume': view['volume']} if view['volume'] else {}),
        slices=[dict(id=i, axis=a, index=int(p), visible=view['slice_visible'][a] and i not in v.hidden_slices)
                for i, a, p in zip(v.slice_ids, v.slice_axes, v.pos)],
        layers=[dict(l.meta(), kind='rgba' if l.encoding == 'rgba' else 'mask' if l.overlay else 'volume')
                for l in v.layers],
        objects=[a.meta for a in v.geometry.values()], colorbar=colorbar)
    kept = kept_patch(v)
    here = {'slices': set(v.slice_ids), 'layers': {l.name for l in v.layers}, 'objects': set(v.geometry)}
    for key, names in here.items():
        if key in kept:
            kept = {**kept, key: [i for i in kept[key] if i['name' if key == 'layers' else 'id'] in names]}
    return merge_patch(scene_file.patch_of(state), kept)


def _forget(viewer, rewrite):
    """Apply ``rewrite`` to every kept update_scene patch (a layer or slice was removed)."""
    viewer.scene_log = [(r, p) for r, p in ((r, rewrite(p)) for r, p in viewer.scene_log) if p]
    if viewer.scene_base is not None:
        viewer.scene_base = (viewer.scene_base[0], rewrite(viewer.scene_base[1]))


# ------------------------------------------------------------------- a page
OUTBOX_BYTES, OUTBOX_MESSAGES = 256 << 20, 5000  # changes waiting for a slow page


class Page:
    """One open browser page. Its view lives in the page; its data comes from the dataset."""

    def __init__(self, viewer, ws, view_id, pane, hub=None):
        self.viewer = viewer
        self.hub = viewer if hub is None else hub  # the Viewer that serves the page
        self.view_id = view_id
        self.pane = pane
        self.render_tag = None  # set for headless render_scene pages
        self.ready = False      # first preview shown; commands can be relayed
        self.started = False    # initial state sent; pushes are queued from now on
        self.link = None        # its binary frames, see server._Link
        self._ws = ws
        self._loop = asyncio.get_running_loop()
        self._outbox = asyncio.Queue()
        self._waiting = 0       # bytes in the outbox
        self._held = []         # messages kept back while the serving Viewer is in a batch()
        self._pick_revision = 0
        self.export = None      # (key, HTML) made for this page (Save HTML), until the next one
        self._exporting = False
        self.figure = None      # (key, PDF) made for this page (Save PDF), until the next one
        self.uploads = {}       # id: bytearray, large data the page sends in parts

    @property
    def dataset(self):
        """The dataset this page shows."""
        return Dataset(self.viewer, self.hub)

    # ---- outgoing: one queue per page, so a slow page never holds up the others
    def _post(self, data):
        data = data if isinstance(data, bytes) else json.dumps(data, allow_nan=False)
        if self.hub._server.batch_depth:
            self._held.append(data)  # sent together when the batch ends (Viewer.batch)
        else:
            self._queue(data)

    def _queue(self, data):
        if not self.started:
            return
        self._waiting += len(data)
        self._outbox.put_nowait(data)
        if self._waiting > OUTBOX_BYTES or self._outbox.qsize() > OUTBOX_MESSAGES:
            # far behind: the page connects again and gets the current state instead
            log.warning('geovox: a page cannot keep up with the changes; it reconnects')
            self.started = self.ready = False
            self._closing = asyncio.ensure_future(self._ws.close(1013, 'too far behind'))

    def _release(self):
        """Send the messages kept back during a batch, marked as one batch: the page applies
        them all and redraws once their data has loaded."""
        held, self._held = self._held, []
        if held:
            for data in (json.dumps(dict(type='batch_begin')), *held, json.dumps(dict(type='batch_end'))):
                self._queue(data)

    async def _run_outbox(self, tx):
        """Send queued pushes in order; binary frames go through the page's flow control."""
        while True:
            data = await self._outbox.get()
            self._waiting -= len(data)
            if isinstance(data, bytes):
                await tx(data)
            else:
                await self._ws.send(data)

    # ---- actions on this page
    async def _call(self, method, *args):
        if asyncio.get_running_loop() is self._loop:
            return await method(*args)
        if not self._loop.is_running():
            raise RuntimeError('the viewer server is no longer running')
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(method(*args), self._loop))

    async def _relay(self, action, args, timeout=30):
        if not self.ready:
            raise RuntimeError('the browser page is not connected')
        return await self.hub._server.control._relay(self.view_id, action, args, timeout)

    async def get_state(self):
        """What this page shows now: camera, slices, layers, objects, colorbar, pending loads."""
        return await self._call(self._relay, 'get_state', {})

    async def update_scene(self, patch=None, *, missing='error', origin=None, **fields_):
        """Change this page's view only; not kept by the server (like a user's adjustment).
        Same patch as ``Dataset.update_scene``. Returns when the page has applied it:
        ``{revision, skipped}`` (the page's own revision)."""
        return await self._call(self._update_scene, {**(patch or {}), **fields_}, missing, origin)

    async def _update_scene(self, patch, missing, origin):
        patch, skipped = fields.validate(self.viewer, patch, missing=missing, page=True)
        result = await self._relay('update_scene', dict(patch=patch, missing='skip', origin=origin))
        return dict(result, skipped=sorted(set(skipped) | set(result.get('skipped', []))))

    async def wait_ready(self, timeout=30):
        """Wait until this page shows every change the server has committed so far and has
        loaded what it shows (slices at the requested resolution, objects, previews).
        Returns ``{revision, pending}``; raises on timeout."""
        return await self._call(self._wait_ready, timeout)

    async def _wait_ready(self, timeout):
        if not 0 < timeout <= 600:
            raise ValueError('timeout must be in (0, 600] seconds')
        return await self._relay('wait_ready', dict(revision=self.viewer._revision, timeout=timeout),
                                 timeout + 5)

    async def capture(self, **options):
        """This page's image (after ``wait_ready`` unless ``wait_for_detail=False``);
        options as ``SceneClient.capture``."""
        return await self._call(self._capture, options)

    async def _capture(self, options):
        if options.get('wait_for_detail', True):
            try:
                await self._wait_ready(30)
            except ValueError as exc:
                if 'not ready after' not in str(exc):  # e.g. objects failed to load
                    raise
                log.info('geovox: capturing before ready: %s', exc)  # flagged ready=False
        large = options.get('pixels') is not None or options.get('format') == 'pdf'
        result = await self._relay('capture', dict(options, wait_for_detail=False), 300 if large else 30)
        if 'image_upload' in result:  # too large for one message of the page
            data = self.uploads.pop(result.pop('image_upload'))
            result['image'] = f'data:{result.pop("image_type")};base64,' + base64.b64encode(data).decode()
        return result

    async def pick(self, x, y):
        """Pick at viewport coordinates in [0, 1] (top left = 0, 0) on this page."""
        return await self._call(self._relay, 'pick', dict(x=x, y=y))

    # ---- events from the page
    def pick_callbacks(self):
        """Callbacks of the serving Viewer (all panes) plus those of this pane's Viewer."""
        callbacks = list(self.hub._pick_callbacks)
        if self.viewer is not self.hub:
            callbacks += self.viewer._pick_callbacks
        return callbacks

    def message_callbacks(self):
        callbacks = list(self.hub._message_callbacks)
        if self.viewer is not self.hub:
            callbacks += self.viewer._message_callbacks
        return callbacks

    async def _run_export(self, slices, bits, scene):
        """Save HTML in the page: build the file for this page's view; the page downloads it."""
        if self._exporting:
            return
        self._exporting = True
        try:
            from ..output.export import build_html
            text, report = await asyncio.to_thread(build_html, self.viewer, slices, bits=bits, scene=scene,
                                                   missing='skip')
            self.export = (uuid4().hex, text.encode())
            self._post(dict(type='export_ready', key=self.export[0], bytes=report['bytes']))
        except Exception as exc:
            log.warning('geovox: HTML export failed', exc_info=True)
            self._post(dict(type='export_ready', error=str(exc) or type(exc).__name__))
        finally:
            self._exporting = False

    def _receive_upload(self, upload_id, data):
        """One more part of large data from the page; it is taken by the message that names it."""
        part = base64.b64decode(data, validate=True)
        if sum(map(len, self.uploads.values())) + len(part) > MAX_UPLOAD:
            self.uploads.clear()
            raise ValueError('the page sent too much data')
        self.uploads.setdefault(upload_id, bytearray()).extend(part)

    async def _run_figure(self, upload_id, figure):
        """Save PDF in the page: its picture (uploaded, if there is one) and the lines and text over it as a file."""
        try:
            from ..output.pdf import write_pdf
            picture = self.uploads.pop(upload_id, None)
            if picture is None and any(op['kind'] == 'image' for op in figure['ops']):
                raise ValueError('the picture did not arrive')
            made = await asyncio.to_thread(write_pdf, bytes(picture or b''), figure, self.viewer.name)
            self.figure = (uuid4().hex, made)
            self._post(dict(type='figure_ready', id=upload_id, key=self.figure[0]))
        except Exception as exc:
            log.warning('geovox: PDF failed', exc_info=True)
            self._post(dict(type='figure_ready', id=upload_id, error=str(exc) or type(exc).__name__))

    def _dispatch_message(self, message_id, message):
        return asyncio.create_task(self._run_message(message_id, message))

    async def _run_message(self, message_id, message):
        """Run the message callbacks; the first result that is not None is the reply. The
        reply is queued after the pushes the callbacks made, so the page has them first."""
        try:
            callbacks = self.message_callbacks()
            if not callbacks:
                raise RuntimeError('the server has no on_message callback')
            event = MessageEvent(self, self.dataset, message)
            result = None
            for callback in callbacks:
                result = await callback(event)
                if result is not None:
                    break
            reply = dict(type='message_reply', id=message_id, result=_jsonable(result))
        except Exception as exc:
            log.exception('geovox message callback failed')
            reply = dict(type='message_reply', id=message_id, error=f'{type(exc).__name__}: {exc}')
        self._post(reply)

    def change_callbacks(self):
        callbacks = list(self.hub._change_callbacks)
        if self.viewer is not self.hub:
            callbacks += self.viewer._change_callbacks
        return callbacks

    def _dispatch_pick(self, hit, modifiers):
        callbacks = [callback for kind, callback in self.pick_callbacks()
                     if kind is None or kind == hit.get('kind')]
        if not callbacks:
            return None
        self._pick_revision += 1
        event = PickEvent(self, self.dataset, hit, modifiers, self._pick_revision)
        return asyncio.create_task(self._run_picks(event, callbacks))

    async def _run_picks(self, event, callbacks):
        context = _pick_context.set((self, event.revision))
        try:
            for callback in callbacks:
                if event.revision != self._pick_revision:
                    break
                await callback(event)
        except Exception:
            log.exception('geovox pick callback failed')
        finally:
            _pick_context.reset(context)

    def _dispatch_change(self, message):
        callbacks = self.change_callbacks()
        if not callbacks:
            return None
        event = ChangeEvent(self, int(message.get('revision', 0)), str(message.get('source')),
                            message.get('origin'), message.get('patch') or {})
        return asyncio.create_task(self._run_changes(event, callbacks))

    @staticmethod
    async def _run_changes(event, callbacks):
        for callback in callbacks:
            try:
                await callback(event)
            except Exception:
                log.exception('geovox change callback failed')


# --------------------------------------------------------------- a dataset
_versions = itertools.count(1)
_scales = itertools.count(1)


def _pair(value, name):
    """[lo, hi] as two floats with lo < hi, or None."""
    if value is None:
        return None
    try:
        lo, hi = (float(x) for x in value)
    except (TypeError, ValueError):
        raise ValueError(f'{name} must be [lo, hi], got {value!r}') from None
    if not (np.isfinite(lo) and np.isfinite(hi) and lo < hi):
        raise ValueError(f'{name} must be finite with lo < hi, got {value!r}')
    return (lo, hi)


def _stale():
    """True inside a pick callback that a newer pick of the same page has superseded."""
    context = _pick_context.get()
    return context is not None and context[0]._pick_revision != context[1]


class Dataset:
    """Data and display of one dataset (a comparison pane), owned by the server.

    Every change is checked and committed here, pushed to all open pages of the dataset
    and kept, so pages opened (or reloaded) later start from it. A method returns once the
    change is committed; ``Page.wait_ready`` waits until a page shows it. Methods may be
    awaited from the server's event loop or from any other thread's loop.
    """

    def __init__(self, viewer, hub):
        self.viewer = viewer
        self.hub = hub

    @property
    def pane(self):
        return next((p for p, v in self.hub._panes().items() if v is self.viewer), 'main')

    def pages(self):
        """The open pages of this dataset."""
        return [page for page in list(self.hub._server.pages.values())
                if page.started and page.viewer is self.viewer]

    async def _call(self, method, *args):
        loop = self.hub._server.loop
        if loop is None or not loop.is_running():
            raise RuntimeError('the viewer server is not running')
        if asyncio.get_running_loop() is loop:
            return await method(*args)
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(method(*args), loop))

    def _push(self, message, frames=(), *, frames_first=False, **data):
        """Commit one change: the dataset revision goes up and every page gets the message
        (with that revision) and ``frames``. Synchronous: nothing else runs in between.
        A page counts the revision as shown once it handled the message, so data the message
        depends on comes first (``frames_first``), data it announces after."""
        v = self.viewer
        v._revision += 1
        for page in self.pages():
            if frames_first:
                for f in frames:
                    page._post(f)
            page._post(dict(type=message, revision=v._revision, **data))
            if not frames_first:
                for f in frames:
                    page._post(f)
        return v._revision

    @property
    def _lock(self):
        """Serializes changes of the volume layers (their data, list and written slices)."""
        if self.viewer._layer_lock is None:
            self.viewer._layer_lock = asyncio.Lock()
        return self.viewer._layer_lock

    # ---- view state
    async def get_state(self, view_id=None):
        """What one open page of this dataset shows (``view_id``, else the latest opened)."""
        return await self._call(self._get_state, view_id)

    async def _get_state(self, view_id):
        return await self.hub._server.control.page_state(self.viewer, view_id)

    async def update_scene(self, patch=None, *, missing='error', origin=None, **fields_):
        """Change the display of every page of this dataset, and of pages opened later.

        ``patch`` (or keyword fields) has the shape of the state: title, camera,
        interaction, axes, slices, layers, objects, colorbar; give only what changes. A page keeps
        its own adjustments of the fields not given. An invalid patch changes nothing and
        raises. ``missing='skip'`` leaves out layers, objects or slices this dataset does not
        have (listed in ``skipped``). ``origin`` is passed on to change callbacks.
        Returns ``{revision, skipped, views}`` once committed (``views``: pages it was sent
        to); ``Page.wait_ready`` waits until a page shows it.
        """
        return await self._call(self._update_scene, {**(patch or {}), **fields_}, missing, origin)

    async def _update_scene(self, patch, missing, origin):
        if _stale():
            return False
        v = self.viewer
        patch, skipped = checked_patch(v, patch, missing)
        if not patch:
            return dict(revision=v._revision, skipped=skipped, views=0)
        revision = self._push('scene_update', patch=patch, origin=origin)
        v.scene_log.append((revision, patch))
        if len(v.scene_log) > SCENE_LOG_LIMIT:
            old, v.scene_log = v.scene_log[:SCENE_LOG_LIMIT // 2], v.scene_log[SCENE_LOG_LIMIT // 2:]
            base = v.scene_base[1] if v.scene_base else {}
            for _, item in old:
                base = merge_patch(base, item)
            v.scene_base = (old[-1][0], base)
        return dict(revision=revision, skipped=skipped, views=len(self.pages()))

    # ---- the scene as a file
    async def save_scene(self, path, view_id=None):
        """Save the display as a JSON file, see ``Viewer.save_scene``: what the page
        ``view_id`` shows, else the latest opened page of this dataset."""
        document, left_out = await self._call(self._scene_document, view_id)
        return self._write_scene(path, document, left_out)

    async def load_scene(self, path):
        """Show a scene saved with ``save_scene`` on every page, see ``Viewer.load_scene``."""
        return await self._call(self._set_scene, json.loads(Path(path).read_text(encoding='utf-8')))

    @staticmethod
    def _write_scene(path, document, left_out):
        Path(path).write_text(json.dumps(document, ensure_ascii=False, allow_nan=False), encoding='utf-8')
        return dict(path=str(path), objects=[o['id'] for o in document['objects']], left_out=left_out)

    async def _scene_document(self, view_id=None):
        v, control = self.viewer, self.hub._server.control
        kept = kept_patch(v)
        if view_id is not None or any(page.ready and not page.render_tag for page in self.pages()):
            patch = scene_file.patch_of(await control.page_state(v, view_id), keep_title='title' in kept)
        else:  # no page is open: what the program and update_scene have set
            patch = current_scene(v)
        return scene_file.dump(v, patch)

    async def _set_scene(self, document):
        v = self.viewer
        patch, slices, objects, skipped = scene_file.check(v, document)
        checked, missing = fields.validate(v, {k: x for k, x in patch.items() if k not in ('slices', 'objects')},
                                     missing='skip')  # before anything changes
        for item in slices:
            await self._add_slice(item['axis'], item['index'], item['id'], item.get('visible', True))
        for item in objects:
            object_id, positions, kind, name, style = scene_file.load_object(item)
            await self._upsert(object_id, positions, 'lines' if kind == 'lines' else None, name, style)
        rest = {k: patch[k] for k in ('slices', 'objects') if patch.get(k)}
        result = await self._update_scene({**checked, **rest}, 'skip', None)
        return dict(result, skipped=skipped + missing + result['skipped'], added=[o['id'] for o in objects])

    # ---- geometry
    async def upsert_points(self, object_id, points, *, name=None, **style):
        """Add or replace a point set. style: color, size, opacity, values + cmap/clim, colors,
        attributes, visible."""
        return await self._call(self._upsert, object_id, points, None, name, style)

    async def upsert_lines(self, object_id, lines, *, name=None, **style):
        """Add or replace lines: one polyline (n, 3) or a list of them. style: color, width,
        opacity, values + cmap/clim, colors, attributes (per vertex; a list per line or one
        array for all vertices), visible. ``segments`` (m, 2): pairs of vertex indices, with
        ``lines`` the (n, 3) vertices, as in ``Viewer.add_lines``."""
        return await self._call(self._upsert, object_id, lines, 'lines', name, style)

    async def update_arrays(self, object_id, *, positions=None, faces=None, values=None, colors=None,
                            face_values=None, face_colors=None, attributes=None, uv=None, texture=None):
        """Replace arrays of a points, lines or mesh object in place: ``positions`` (n, 3),
        ``values`` (n,), ``colors`` (n, 3|4), ``attributes`` {name: (n,)} for some of its
        attributes; of a mesh with values or colors per triangle ``face_values`` (m,), ``face_colors``
        (m, 3|4). The style stays, only the given arrays are sent, and pages keep showing the old
        object until the new arrays are there (e.g. one frame of a simulation).

        A mesh may also change its topology: ``faces`` (m, 3), with as many triangles and vertices as
        needed. Arrays that go with a changed number have to be given too, e.g. an isosurface at another
        value: ``update_arrays(id, positions=vertices, faces=faces, values=values)``.

        A textured mesh also takes ``uv`` (n, 2) and ``texture`` of the same size (e.g. an oblique
        section moved: new values, same mesh). Another number of points or line vertices, or another
        texture size, needs an upsert."""
        return await self._call(self._update_arrays, object_id,
                                dict(positions=positions, faces=faces, values=values, colors=colors, face_values=face_values,
                                     face_colors=face_colors, attributes=attributes, uv=uv, texture=texture))

    async def _update_arrays(self, object_id, arrays):
        if _stale():
            return False
        asset = self.viewer.geometry.get(object_id)
        if asset is None:
            raise KeyError(f'no object {object_id!r}')
        if object_id in self.viewer._runtime_pending:
            raise RuntimeError(f'object {object_id!r} is being replaced by an upsert')
        before = asset.meta.get('version'), asset.payload, asset.parts()
        parts = asset.update_arrays(origin=self.viewer._origin, **arrays)
        asset.keep_version(*before)
        asset.meta['version'] = next(_versions)
        self._push('geometry_arrays', object=asset.meta, parts=parts)
        return asset.meta

    async def upsert_mesh(self, object_id, vertices, faces, *, name=None, **style):
        """Add or replace a triangle mesh (vertices in sample indices). style: as ``Viewer.add_mesh``,
        e.g. values + cmap/clim (one per vertex) or face_values (one per triangle)."""
        return await self._call(self._upsert, object_id, vertices, faces, name, style)

    async def _upsert(self, object_id, points, faces, name, style):
        if _stale():
            return False
        if not isinstance(object_id, str) or not re.fullmatch(r'[\w-]+', object_id):
            raise ValueError('object_id must contain only letters, digits, _ or -')
        explicit = set(style) | ({'name'} if name is not None else set())
        view = self.viewer.view
        lighting = style.pop('lighting', view['mesh_lighting'])
        dynamic_light = style.pop('dynamic_light', view['mesh_dynamic_light'])
        mesh = faces is not None and not isinstance(faces, str)
        if not mesh and explicit & {'lighting', 'dynamic_light'}:
            raise ValueError('lighting is only supported for meshes')
        lines = isinstance(faces, str)  # 'lines': points are one polyline or a list of them

        def build():
            if not lines:
                return Geometry.build(object_id, name or object_id, points, faces=faces, **style)
            per_vertex = {k: style.pop(k, None) for k in ('values', 'colors', 'attributes')}
            vertices, segments, per_vertex = polylines(points, style.pop('segments', None), **per_vertex)
            return Geometry.build(object_id, name or object_id, vertices, segments=segments,
                                  **per_vertex, **style)

        version = next(_versions)
        pending = self.viewer._runtime_pending
        pending[object_id] = version
        try:
            asset = await asyncio.to_thread(build)
            if self.viewer._origin is not None:
                await asyncio.to_thread(asset.move_origin, self.viewer._origin)
            asset.exact = None
            if asset.meta['values']:
                colormaps.lut(asset.meta['cmap'])
            if pending.get(object_id) != version:
                raise RuntimeError('superseded by a newer update of the same object')
        finally:
            if pending.get(object_id) == version:
                del pending[object_id]
        if _stale():
            return False
        if mesh:
            asset.meta.update(lighting=bool(lighting), dynamic_light=bool(dynamic_light))
        asset.meta.update(version=version)
        self.viewer.geometry[object_id] = asset
        self._push('geometry_changed', object=asset.meta, explicit=sorted(explicit))
        return asset.meta

    async def remove_object(self, object_id):
        """Remove a points or mesh object; returns whether it existed."""
        return await self._call(self._remove, object_id)

    async def _remove(self, object_id):
        if _stale():
            return False
        existed = self.viewer.geometry.pop(object_id, None) is not None
        self._push('geometry_removed', id=object_id)
        return existed

    async def upsert_mesh_layer(self, object_id, name, values=None, **style):
        """Color a mesh by more values, one per vertex (or ``face_values=``, one per triangle). style: cmap, clim, alpha, visible;
        see ``Viewer.add_mesh_layer``."""
        return await self._call(self._upsert_mesh_layer, object_id, name, values, style)

    async def _upsert_mesh_layer(self, object_id, name, values, style):
        if _stale():
            return False
        asset = mesh_object(self.viewer, object_id)
        meta = await asyncio.to_thread(asset.set_layer, name, values, **style)
        # (set_layer has changed the mesh; a newer pick overwrites it next)
        self._push('mesh_layer_changed', id=object_id, layer=meta, explicit=sorted(style))
        return meta

    async def remove_mesh_layer(self, object_id, name):
        return await self._call(self._remove_mesh_layer, object_id, name)

    async def _remove_mesh_layer(self, object_id, name):
        if _stale():
            return False
        existed = mesh_object(self.viewer, object_id).remove_layer(name)
        self._push('mesh_layer_removed', id=object_id, name=name)
        return existed

    # ---- slices
    async def add_slice(self, axis, index, *, slice_id=None, visible=True):
        """Add a plane at a sample index and return its id."""
        return await self._call(self._add_slice, axis, index, slice_id, visible)

    async def _add_slice(self, axis, position, slice_id, visible):
        if _stale():
            return None
        v = self.viewer
        axis, position = plane(v, axis, position)
        slice_id = new_slice_id(axis, slice_id, v.slice_ids)
        slot = len(v.slice_axes)
        v.slice_axes.append(axis)
        v.pos.append(position)
        v.slice_ids.append(slice_id)
        if not visible:
            v.hidden_slices.add(slice_id)
        self._push('slice_added', axis=axis, index=position, slot=slot, id=slice_id, visible=bool(visible))
        return slice_id

    async def remove_slice(self, slice_id):
        """Remove a slice added with ``add_slice`` (or a second slice of an axis); the first
        slice of each axis can be hidden, not removed."""
        return await self._call(self._remove_slice, slice_id)

    async def _remove_slice(self, slice_id):
        if _stale():
            return False
        v = self.viewer
        if slice_id not in v.slice_ids:
            raise ValueError(f'unknown slice {slice_id!r}; slices are {", ".join(v.slice_ids)}')
        slot = v.slice_ids.index(slice_id)
        if v.slice_axes.index(v.slice_axes[slot]) == slot:
            raise ValueError(f'{slice_id} is the first slice of its axis: hide it with update_scene instead')
        del v.slice_axes[slot], v.pos[slot], v.slice_ids[slot]
        v.hidden_slices.discard(slice_id)
        _forget(v, lambda p: fields.forget_slice(p, slice_id))
        self._push('slice_removed', id=slice_id, slot=slot)
        return True

    async def update_slice(self, axis, index, data, *, layer=None):
        """Show ``data`` (2D) instead of one layer's plane, e.g. a 2D prediction; None restores
        the source. Kept until ``refresh_layer`` refreshes that place (the data owner's data
        wins). ``layer``: a name, None = the base volume. The source array is not modified."""
        return await self._call(self._update_slice, axis, index, data, layer)

    async def _update_slice(self, axis, position, data, layer):
        if _stale():
            return False
        v = self.viewer
        axis, position = plane(v, axis, position)
        async with self._lock:
            if _stale():  # a newer pick while waiting for the lock
                return False
            found = find_layer(v, layer)
            if found.encoding == 'rgba':
                raise ValueError('update_slice replaces scalar layers; RGB(A) layers are not supported')
            key = (found.name, axis, position)
            array = None if data is None else slice_array(v, axis, data)
            v.overrides.pop(key, None)  # kept in the order written: where planes cross, the last one counts
            if array is not None:
                v.overrides[key] = array
            self._push('slice_changed', axis=axis, index=position)
        return True

    # ---- volume layers
    async def refresh_layer(self, layer=None, region=None, data=None, *, value_range=None, clim=None):
        """A layer's data changed: pages update the content, their view stays.

        * data changed in place (e.g. labels written into the array or a memmap): give
          ``region={'x': [start, stop], ...}`` around the change (missing axes = whole
          axis; None = everything), in sample indices of the volume.
        * a new result: ``data`` (array or a .npy/.zarr path the server reads) replaces
          the layer's source; same shape as the data it replaces, and lying the same way on
          the volume (``origin``, ``step``, ``nodata`` of the layer).

        ``layer``: a name, None = the base volume. Planes written by ``update_slice`` in the
        refreshed place are dropped. Value range, clim and quantization stay as when the
        layer was added (see ``value_range``), unless new ``data`` comes with a new
        ``value_range`` [lo, hi] and/or ``clim``: then the layer is scaled again (clim None =
        the new range) and every page drops the clim it had set for the layer (in the old
        units); its other styles stay.
        """
        return await self._call(self._refresh_layer, layer, region, data, value_range, clim)

    async def _refresh_layer(self, layer, region, data, value_range=None, clim=None):
        if _stale():
            return False
        v = self.viewer
        if data is not None and region is not None:
            raise ValueError('give region (data changed in place) or data (new data), not both')
        rescale = value_range is not None or clim is not None
        if rescale:
            if data is None:
                raise ValueError('value_range and clim change with new data (data=...); '
                                 'to change only the display range use update_scene')
            value_range = _pair(value_range, 'value_range')
            clim = _pair(clim, 'clim')
            return await self._rescale_layer(layer, data, value_range, clim)
        box = [[0, n] for n in v.shape]
        for key, bounds in (region or {}).items():
            a = 'xyz'.index(key) if isinstance(key, str) else index(key)
            lo, hi = max(0, int(bounds[0])), min(v.shape[a], int(bounds[1]))
            if lo >= hi:
                return False
            box[a] = [lo, hi]
        async with self._lock:
            if _stale():
                return False
            found = find_layer(v, layer)
            source = None
            if data is not None:
                source, encoding = await asyncio.to_thread(v._new_source, found, data)
                if (encoding == 'rgba') != (found.encoding == 'rgba'):
                    raise ValueError('new data must match the layer: RGB(A) colors or scalar values')
            # reads and checks before it changes the layer: a failure leaves the layer as it was
            patch = await asyncio.to_thread(found.refresh_preview, v._stride, box, source, _stale)
            if patch is False:  # superseded by a newer pick: the layer is unchanged
                return False
            for key in [k for k in v.overrides if k[0] == found.name and box[k[1]][0] <= k[2] < box[k[1]][1]]:
                del v.overrides[key]  # the data owner's new data wins over written planes
            v._previews.drop(found.name)
            frames = () if patch is None else [frame(
                dict(type='preview_patch', layer=found.id, stride=v._stride, start=patch[0],
                     origin=[lo for lo, _ in found._pbox], q=patch[3]),
                [(found.id, patch[1], patch[2])], compress=v.compression == 'auto')]
            self._push('region_changed', frames, frames_first=True, box=box, layer=found.name)
            self.hub._server.finish_previews(v)
        return True

    async def _rescale_layer(self, layer, data, value_range, clim):
        """Replace a layer's data together with its value range / clim (refresh_layer)."""
        v = self.viewer
        async with self._lock:
            if _stale():
                return False
            found = find_layer(v, layer)
            source, encoding = await asyncio.to_thread(v._new_source, found, data)
            if encoding == 'rgba' or found.encoding == 'rgba':
                raise ValueError('RGB(A) layers have no value range or clim')
            kind = np.asarray(source[:1, :1, :1]).dtype.kind
            if kind not in 'biuf':
                raise ValueError(f'layer data must be numeric, got dtype kind {kind!r}')
            # prepare a copy: a failure (or a newer pick) leaves the layer as it was
            new = dataclasses.replace(found, data=source, clim=clim,
                                      value_range=value_range or found.value_range)
            await asyncio.to_thread(new.prepare, v._stride, v._base_box)
            if _stale():
                return False
            for key in ('data', '_pv', '_pbox', 'vrange', 'vrange_source', 'qlo', 'qscale', 'clim', 'value_range',
                        'generation', 'encoding', 'estimated', 'unsettled', '_reading', '_turns', '_own_clim', '_guessed'):
                setattr(found, key, getattr(new, key))
            found.scale = next(_scales)
            v.overrides = {k: d for k, d in v.overrides.items() if k[0] != found.name}
            v._previews.drop(found.name)
            _forget(v, lambda p: fields.forget_layer_clim(p, found.name))  # clim in the old units
            # pages rebuild their layers (view kept, clim of this layer dropped) and fetch the
            # previews again (unchanged ones come from the HTTP cache)
            self._reset_layers()
            self.hub._server.finish_previews(v)
        return True

    def _reset_layers(self):
        v = self.viewer
        frames = [f for l in v.layers for f in lut_frames(v, l)]
        self._push('layers_reset', frames, layers=[l.meta() for l in v.layers])

    def _restyled(self, layer):
        """The estimated range of a layer that is still being read turned out to be another."""
        self.viewer._previews.drop(layer.name)
        self._reset_layers()

    def _preview_ready(self, layer, news):
        if news == 'style':
            self._restyled(layer)
        else:
            self._push('preview_ready', layer=layer.meta())

    async def add_layer(self, data, name=None, kind='mask', **style):
        """Add a volume layer to every page of this dataset, e.g. a new prediction.

        data: array or a .npy/.zarr path the server reads, the base volume's shape; for data of a
        part or a coarser spacing give ``origin`` / ``step`` (see ``Viewer.add_mask``).
        kind 'mask' takes the options of ``Viewer.add_mask``, 'volume' those of a volume
        (cmap gray, alpha 1, linear interpolation). Returns the layer's description.
        """
        return await self._call(self._add_layer, data, name, kind, style)

    async def _add_layer(self, data, name, kind, style):
        if _stale():
            return False
        v = self.viewer
        async with self._lock:
            if _stale():
                return False
            layer = await asyncio.to_thread(v._new_layer, data, name, kind, style)
            if _stale():
                return False
            v._commit_layer(layer)
            # the page adds the layer, takes the colormap, then fetches the layer's preview
            self._push('layer_added', lut_frames(v, layer), layer=layer.meta())
            self.hub._server.finish_previews(v)
        return layer.meta()

    async def remove_layer(self, layer):
        """Remove a volume layer (by name; not the base volume) from every page."""
        return await self._call(self._remove_layer, layer)

    async def _remove_layer(self, layer):
        if _stale():
            return False
        v = self.viewer
        async with self._lock:
            if _stale():
                return False
            found = find_layer(v, layer)
            if found is v.layers[0]:
                raise ValueError('the base volume cannot be removed')
            v.layers.remove(found)
            for i, l in enumerate(v.layers):
                l.id = i  # texture slots; layers are named outside
            v.overrides = {k: d for k, d in v.overrides.items() if k[0] != found.name}
            v._previews.drop(found.name)
            merged = {}
            for p in [*([v.scene_base[1]] if v.scene_base else []), *(p for _, p in v.scene_log)]:
                merged = merge_patch(merged, p)
            rendered = (merged.get('volume') or {}).get('layer') == found.name  # by the volume rendering
            _forget(v, lambda p: fields.forget_layer(p, found.name, volume=rendered))
            # the pages rebuild their layers in place (view kept) and fetch the previews
            # again (unchanged ones come from the HTTP cache)
            self._reset_layers()
        return dict(removed=found.name, layers=[l.name for l in v.layers])
