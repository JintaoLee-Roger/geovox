"""Single-port server: the web page over HTTP and the data protocol over WebSocket.

``Server`` serves one ``Viewer`` (with the datasets compared in it): what is shown belongs to the
Viewer, the open pages, the event loop and the port to the Server. Messages: see ``protocol``.
"""

import asyncio
import concurrent.futures
import hashlib
import html
import json
import logging
import math
import mimetypes
import re
import threading
import time
from functools import partial
from http import HTTPStatus
from urllib.parse import parse_qs, unquote, urlsplit, urlunsplit
from uuid import uuid4

from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Response

from .. import colormaps
from ..core.layer import WIRE_ITEMSIZE
from .control import SceneControl
from .live import Page
from .protocol import WEB_DIR, frame, init_message, lut_frames, page_title

log = logging.getLogger(__name__)
COARSE_PX = 192       # coarse slice size (longest axis)
STRIP_BYTES = 128 * 1024  # strip / slab size
# flow control: max bytes sent but not yet acked by the client. Without it, ssh
# tunnels and socket buffers swallow megabytes and a new request queues behind them.
WINDOW_BYTES = 256 * 1024  # ~100 ms at 20 Mbps; still >10 MB/s throughput at 20 ms RTT
PAGE_MESSAGE_BYTES = 2 ** 24      # largest message from a browser page
_SERVING = {}  # port -> Server on it in this process (a notebook cell run again replaces it)


class _QuietHandshake(logging.Filter):
    """websockets logs a long traceback for each non-GET request (HEAD health checks, probes;
    rejected while parsing, before process_request runs) and for each connection the browser
    drops before the response (unused preconnects, a closed or reloaded page). Keep one line."""

    def filter(self, record):
        exc = record.exc_info[1] if record.exc_info else None
        cause = getattr(exc, '__cause__', None)
        if record.msg == 'opening handshake failed' and (
                'unsupported HTTP method' in str(cause) or isinstance(cause, EOFError)
                or isinstance(exc, ConnectionClosed)):
            log.debug('geovox: rejected or dropped request: %s', cause or exc)
            return False
        return True


# a child of 'websockets.server', so its level and handlers still apply
_ws_log = logging.getLogger('websockets.server.geovox')
_ws_log.addFilter(_QuietHandshake())


class Server:
    """The network side of a ``Viewer``. An application with its own routes subclasses it
    (``process_request``, ``handler``) and names the class in ``Viewer._server_class``."""

    def __init__(self, viewer, token=None):
        self.viewer = viewer      # the Viewer that is shown
        self.pages = {}           # view_id -> Page, every open page of every pane
        self.control = SceneControl(token, viewer)
        self.batch_depth = 0      # > 0: pages' messages are kept back (Viewer.batch)
        self.quiet = False        # serving only for save_png: nothing to open
        self.loop = None
        self.listening = threading.Event()  # set while the server accepts connections
        self._thread = None
        self._stop = None

    # ------------------------------------------------------- start and stop
    def start(self, block=True):
        """See ``Viewer.show``."""
        hub = self.viewer
        old = _SERVING.get(hub.port) if hub.port else None
        if old is not None and old is not self:
            old.stop()
            print(f'geovox: stopped the earlier viewer on port {hub.port}', flush=True)
        if block:
            try:
                asyncio.run(self._serve())
            except KeyboardInterrupt:
                pass
            return
        if self._thread is not None and self._thread.is_alive():
            return
        failed = []

        def run():
            self.loop = asyncio.new_event_loop()
            try:
                self.loop.run_until_complete(self._serve())
            except BaseException as exc:  # reported by show() when it happens at start
                failed.append(exc)

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 30
        while not self.listening.wait(0.05):
            alive = self._thread.is_alive()  # read before failed: a failed thread has set it
            if failed:
                exc = failed[0]
                if isinstance(exc, OSError):
                    raise OSError(exc.errno, f'cannot serve on {hub.host}:{hub.port}: {exc.strerror or exc}; '
                                  'the port is probably used by another viewer (stop it, restart the '
                                  'kernel, or use port=0 for a free port)') from None
                raise exc
            if not alive or time.monotonic() > deadline:
                raise RuntimeError(f'the viewer did not start on port {hub.port}')

    async def _serve(self):
        hub = self.viewer
        self.loop = asyncio.get_running_loop()
        self._stop = self.loop.create_future()
        async with serve(self.handler, hub.host, hub.port,
                         process_request=self.process_request,
                         max_size=PAGE_MESSAGE_BYTES, compression=None, logger=_ws_log) as server:
            if not hub.port:  # port=0: the system chose a free port
                hub.port = next(iter(server.sockets)).getsockname()[1]
            path = hub.base_path + ('/app/' if hub._host_dir is not None else '/' if hub.base_path else '')
            if not self.quiet:
                print(f'geovox serving on http://{hub.host}:{hub.port}{path}', flush=True)
            port = hub.port
            _SERVING[port] = self
            self.listening.set()
            try:
                await self._stop
            finally:
                self.listening.clear()
                if _SERVING.get(port) is self:
                    del _SERVING[port]

    def stop(self, wait=True):
        """See ``Viewer.stop``."""
        if not (self.loop and self._stop) or self.loop.is_closed():
            return
        stop = self._stop
        try:
            self.loop.call_soon_threadsafe(lambda: stop.done() or stop.set_result(None))
        except RuntimeError:  # the loop has just closed
            return
        thread = self._thread
        if wait and thread is not None and thread is not threading.current_thread():
            thread.join(10)

    # ------------------------------------------------------ calls into the loop
    def wait(self, make):
        """Run a coroutine from ordinary code and return its result, also in a notebook (whose
        loop is running): in the server's loop while serving, else in a loop of its own."""
        serving = self.listening.is_set()
        try:
            here = asyncio.get_running_loop()
        except RuntimeError:
            here = None
        if serving and here is self.loop:
            raise RuntimeError('called from the server itself (e.g. an on_pick callback): use the methods of '
                               'the dataset (await event.dataset....) or a SceneClient')
        if serving:
            return asyncio.run_coroutine_threadsafe(make(), self.loop).result()
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            return pool.submit(lambda: asyncio.run(make())).result()

    async def on_loop(self, fn):
        """Run ``fn()`` on the server's event loop (from it or from any other loop)."""
        loop = self.loop
        if loop is None or not loop.is_running():
            raise RuntimeError('the viewer server is not running (call this on the Viewer that is shown)')
        if asyncio.get_running_loop() is loop:
            return fn()

        async def run():
            return fn()
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(run(), loop))

    def begin_batch(self):
        self.batch_depth += 1

    def end_batch(self):
        self.batch_depth -= 1
        if not self.batch_depth:
            for page in list(self.pages.values()):
                page._release()

    # ------------------------------------------------------------------- HTTP
    async def process_request(self, connection, request):
        hub = self.viewer
        parsed = urlsplit(request.path)
        path = parsed.path
        if hub.base_path:
            # A trailing slash lets relative links stay inside the viewer mount.
            if path == hub.base_path:
                response = connection.respond(HTTPStatus.PERMANENT_REDIRECT, 'Viewer URL moved\n')
                response.headers['Location'] = urlunsplit(('', '', path + '/', parsed.query, ''))
                return response
            if not path.startswith(hub.base_path + '/'):
                return connection.respond(HTTPStatus.NOT_FOUND, 'Not Found\n')
            path = path[len(hub.base_path):]  # dispatch using the same routes as the root deployment
        if hub._host_dir is not None:
            if (path == '/' and not parsed.query) or path == '/app':
                response = connection.respond(HTTPStatus.FOUND, 'Host page\n')
                response.headers['Location'] = hub.base_path + '/app/'
                return response
            if path.startswith('/app/'):
                return self._host_file(connection, request, unquote(path[len('/app/'):]))
        pane, view = hub._route_view(parsed)
        if path == '/ws':
            if view is None:
                return connection.respond(HTTPStatus.NOT_FOUND, 'Unknown view\n')
            origin = request.headers.get('Origin')
            if origin and urlsplit(origin).netloc.lower() != request.headers.get('Host', '').lower():
                return connection.respond(HTTPStatus.FORBIDDEN, 'Cross-origin browser view\n')
            return None
        if path == '/control':
            return None
        if path.startswith('/geometry/'):
            _, _, key, *rest = path.split('/')
            key = unquote(key)
            query = parse_qs(parsed.query)
            asset = view.geometry.get(key) if view is not None else None
            version = asset.meta.get('version') if asset is not None else None
            payload = None if asset is None else asset.payload
            if version is not None and query.get('version') != [str(version)]:
                # updated while the browser was loading it (update_arrays), or replaced
                payload = next((p for old, p in asset.recent if query.get('version') == [str(old)]), None)
                asset = None if payload is None else asset
            if 'layer' in query:  # one mesh layer's values, at the version the browser asked for
                found = asset.layers.get(query['layer'][0]) if asset is not None else None
                if found is not None and query.get('layer_version') != [str(found[0]['version'])]:
                    found = None
                payload = None if found is None else found[1]
            elif 'part' in query:  # one array of the object (update_arrays)
                span = asset.parts().get(query['part'][0]) if asset is not None else None
                payload = None if span is None else payload[span[0]:span[1]]
            if payload is None or len(rest) != 1 or not rest[0].isascii() or not rest[0].isdigit():
                return connection.respond(HTTPStatus.NOT_FOUND, 'Unknown geometry chunk\n')
            start = int(rest[0])
            if start >= len(payload):
                return connection.respond(HTTPStatus.NOT_FOUND, 'Unknown geometry chunk\n')
            return self._response(payload[start:start + 512 * 1024], 'application/octet-stream', request)
        if path.startswith('/export/'):  # a file made by Save HTML in a page
            made = next((p.export[1] for p in self.pages.values() if p.export and p.export[0] == path[8:]), None)
            if made is None:
                return connection.respond(HTTPStatus.NOT_FOUND, 'Unknown export\n')
            return self._response(made, 'text/html; charset=utf-8', request)
        if path == '/preview':
            if view is None:
                return connection.respond(HTTPStatus.NOT_FOUND, 'Unknown view\n')
            query = parse_qs(parsed.query)
            try:  # by name: a layer keeps its URL (and cached copy) when another one is removed
                layer = next(l for l in view.layers if l.name == query['name'][0])
                factor = int(query.get('factor', ['1'])[0])
                if factor not in view._preview_factors:
                    raise ValueError(factor)
                box = None
                if 'box' in query:  # x0,x1,y0,y1,z0,z1: a region of the volume
                    v = [int(s) for s in query['box'][0].split(',')]
                    box = [(v[0], v[1]), (v[2], v[3]), (v[4], v[5])]
                    if len(v) != 6 or not all(0 <= lo < hi <= n for (lo, hi), n in zip(box, view.shape)):
                        raise ValueError(box)
            except (KeyError, ValueError, StopIteration, IndexError):
                return connection.respond(HTTPStatus.NOT_FOUND, 'Unknown preview\n')
            body, etag = await view._previews.body(layer, factor, box)
            return self._response(body, 'application/octet-stream', request, etag)
        if path.startswith('/cmap/'):
            try:
                lut = colormaps.lut(unquote(path[len('/cmap/'):]))
            except KeyError:
                return connection.respond(HTTPStatus.NOT_FOUND, 'Unknown colormap\n')
            return self._response(lut.tobytes(), 'application/octet-stream', request)
        if path == '/embed.html':
            if view is None:
                return connection.respond(HTTPStatus.NOT_FOUND, 'Unknown view\n')
            origins = parse_qs(parsed.query).get('parent_origin', ())
            if origins and (len(origins) != 1 or origins[0] not in hub._embed_origins):
                return connection.respond(HTTPStatus.FORBIDDEN, 'Parent origin is not allowed\n')
            path = '/index.html'
        if path == '/':
            path = '/compare.html' if hub._comparison and 'pane' not in parse_qs(parsed.query) else '/index.html'
        if path in ('/compare.html', '/comparison.json') and not hub._comparison:
            return connection.respond(HTTPStatus.NOT_FOUND, 'No comparison configured\n')
        if path == '/comparison.json':
            entries = [dict(pane=pane, name=view.name, controls=view.view['controls'])
                       for pane, view in hub._comparison.items()]
            document = entries
            if parse_qs(parsed.query).get('include_settings') == ['1']:
                document = {**hub._comparison_options, 'datasets': entries}
            return self._response(json.dumps(document).encode(), 'application/json', request)
        f = (WEB_DIR / path.lstrip('/')).resolve()
        if WEB_DIR.resolve() not in f.parents or not f.is_file():
            return connection.respond(HTTPStatus.NOT_FOUND, 'Not Found\n')
        ctype = mimetypes.guess_type(f.name)[0] or 'application/octet-stream'
        if f.suffix == '.js':
            ctype = 'text/javascript'
        body = f.read_bytes()
        if path in ('/index.html', '/compare.html'):
            title = page_title(hub, path, view)
            body = re.sub(rb'<title>.*?</title>', f'<title>{html.escape(title)}</title>'.encode(),
                          body, count=1)
        response = self._response(body, ctype, request)
        if path == '/embed.js':
            # The module can be imported by the host page. Data remains on the viewer origin.
            response.headers['Access-Control-Allow-Origin'] = '*'
        return response

    def _host_file(self, connection, request, rel):
        """A file of ``host_dir`` (the host page), never outside it."""
        if rel == '' or rel.endswith('/'):
            rel += 'index.html'
        f = (self.viewer._host_dir / rel).resolve()
        if self.viewer._host_dir not in f.parents or not f.is_file():
            return connection.respond(HTTPStatus.NOT_FOUND, 'Not Found\n')
        ctype = mimetypes.guess_type(f.name)[0] or 'application/octet-stream'
        if f.suffix in ('.js', '.mjs'):
            ctype = 'text/javascript'
        return self._response(f.read_bytes(), ctype, request)

    @staticmethod
    def _response(body, ctype, request=None, etag=None):
        """200 with an ETag (content hash), or 304 when the browser's cached copy matches:
        a reload, or the same data after a server restart, is not transferred again."""
        etag = etag or '"' + hashlib.sha1(body).hexdigest()[:24] + '"'
        if request is not None and request.headers.get('If-None-Match') == etag:
            return Response(304, 'Not Modified', Headers([('ETag', etag), ('Cache-Control', 'no-cache')]), b'')
        headers = Headers([('Content-Type', ctype), ('Content-Length', str(len(body))),
                           ('Cache-Control', 'no-cache'), ('ETag', etag)])
        return Response(200, 'OK', headers, body)

    # -------------------------------------------------------------- WebSocket
    async def handler(self, ws):
        hub = self.viewer
        parsed = urlsplit(ws.request.path)
        if parsed.path == hub.base_path + '/control':
            await self.control.handle(ws)
            return
        pane, view = hub._route_view(parsed)
        view_id = uuid4().hex
        page = Page(view, ws, view_id, pane, hub)
        render = parse_qs(parsed.query).get('render', [''])[0]
        page.render_tag = render if re.fullmatch(r'[0-9a-f]{32}', render) else None  # render_scene's view
        self.pages[view_id] = page
        try:
            await self._serve_page(ws, page)
        except ConnectionClosed:
            pass  # the page went away without a goodbye (a closed or killed browser)
        finally:
            page.ready = False
            self.pages.pop(view_id, None)
            self.control.remove(view_id)

    async def _serve_page(self, ws, page):
        """One page from its first message until it closes."""
        v, control, view_id, pane = page.viewer, self.control, page.view_id, page.pane
        pack = partial(frame, compress=v.compression == 'auto')
        # The snapshot and the start of the pushes happen together (no await in between):
        # every change is either in the snapshot or pushed after it.
        page.started = True
        init = json.dumps(dict(init_message(v, view_id, pane, self.viewer), pick_events=bool(page.pick_callbacks()),
                               change_events=bool(page.change_callbacks())), allow_nan=False)
        luts = [f for layer in v.layers for f in lut_frames(v, layer)]
        await ws.send(init)
        for f in luts:
            await ws.send(f)
        # previews are fetched over HTTP (cached by the browser); queued pushes go out now

        inflight = [0]
        acked = asyncio.Condition()

        async def tx(frame: bytes):
            async with acked:
                await acked.wait_for(lambda: inflight[0] < WINDOW_BYTES)
                inflight[0] += len(frame)
            await ws.send(frame)

        tasks = {asyncio.create_task(page._run_outbox(tx))}
        latest = {}
        read_locks = [asyncio.Lock() for _ in range(3)]  # one read at a time per axis

        async def send_slice(slot, axis, index, req, max_px, factor, f2, window):
            async with read_locks[axis]:
                if latest.get(slot) != req:  # superseded while queued: skip the read
                    return
                t0 = time.perf_counter()
                layers = list(v.layers)  # one consistent layer list, even if layers change meanwhile
                overrides = [v.overrides.get((layer.name, axis, index)) for layer in layers]
                part = (slice(None), slice(None)) if window is None else tuple(slice(lo, hi) for lo, hi in window)
                raw = await asyncio.to_thread(lambda: [
                    (layer, data[part] if data is not None else layer.slice(axis, index, window))
                    for layer, data in zip(layers, overrides)
                ])
                read_ms = (time.perf_counter() - t0) * 1000
            if latest.get(slot) != req:  # superseded while reading
                return
            h, w = raw[0][1].shape[:2]  # RGBA layers have a trailing channel axis
            final_f = factor or max(1, math.ceil(max(h, w) / max(1, max_px)))
            coarse_f = max(final_f, math.ceil(max(h, w) / COARSE_PX))
            base = dict(type='slice', axis=axis, slot=slot, index=index, req=req, read_ms=round(read_ms, 1),
                        window=None if window is None else [list(w) for w in window])
            dtypes = await asyncio.to_thread(lambda: [l.wire_dtype(a, f2=l.id in f2) for l, a in raw])
            if latest.get(slot) != req:
                return

            def enc(f, rows=slice(None)):
                return [(l.id, *l.encode(a[::f, ::f][rows], dtype=dtype))
                        for (l, a), dtype in zip(raw, dtypes)]

            if coarse_f > final_f:
                await tx(pack(dict(base, stage='coarse', factor=coarse_f, row0=0,
                                          final=False), enc(coarse_f)))
            # requested level, in row strips; abort when superseded
            fh = -(-h // final_f)
            row_bytes = -(-w // final_f) * sum(WIRE_ITEMSIZE[dtype] for dtype in dtypes)
            step = max(1, STRIP_BYTES // row_bytes)
            for r0 in range(0, fh, step):
                if latest.get(slot) != req:
                    return
                r1 = min(fh, r0 + step)
                await tx(pack(dict(base, stage='full', factor=final_f, row0=r0,
                                          rows_total=fh, final=r1 >= fh),
                                     enc(final_f, slice(r0, r1))))

        def spawn(task):
            if task is not None:
                tasks.add(task)
                task.add_done_callback(tasks.discard)

        async def handle(m):
            if not isinstance(m, dict):
                raise TypeError('expected a JSON object')
            kind = m['type']
            if kind == 'ready':
                page.ready = True
                control.views[view_id] = (ws, pane)
            elif kind == 'pick' and page.ready:
                if isinstance(m.get('hit'), dict) and isinstance(m.get('modifiers'), dict):
                    spawn(page._dispatch_pick(m['hit'], m['modifiers']))
            elif kind == 'change' and page.ready:
                spawn(page._dispatch_change(m))
            elif kind == 'export_html' and page.ready:
                spawn(asyncio.create_task(page._run_export(m.get('slices'), m.get('bits', 8), m.get('scene'))))
            elif kind == 'message' and page.ready:
                if isinstance(m.get('id'), str):
                    spawn(page._dispatch_message(m['id'], m.get('message')))
            elif kind == 'scene_reply':
                control.reply(view_id, m)
            elif kind == 'ack':
                async with acked:
                    inflight[0] = max(0, inflight[0] - int(m['bytes']))
                    acked.notify_all()
            elif kind == 'slice':
                axis = int(m['axis'])
                slot = int(m.get('slot', axis))
                if not 0 <= slot < len(v.slice_axes) or v.slice_axes[slot] != axis:
                    return
                index = min(max(int(m['index']), 0), v.shape[axis] - 1)
                req = int(m['req'])
                max_px, factor = int(m.get('max_px', 1 << 20)), max(0, int(m.get('factor', 0)))
                f2 = {int(i) for i in m.get('f2', [])}
                window = None
                if m.get('window') is not None:  # [[r0, r1], [c0, c1]]: a part of the plane (the region)
                    sizes = [n for a, n in enumerate(v.shape) if a != axis]
                    window = [(min(max(int(lo), 0), n - 1), min(max(int(hi), int(lo) + 1), n))
                              for (lo, hi), n in zip(m['window'], sizes)]
                latest[slot] = req
                spawn(asyncio.create_task(send_slice(slot, axis, index, req, max_px, factor, f2, window)))
            else:
                raise ValueError(f'unknown message type {kind!r}')

        try:
            async for msg in ws:
                if isinstance(msg, bytes):
                    continue
                try:
                    await handle(json.loads(msg))
                except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
                    # a malformed message must not close the browser's connection
                    log.warning('geovox: ignored malformed message (%s: %s)', type(exc).__name__, exc)
        finally:
            page.ready = page.started = False
            remaining = list(tasks)
            for task in remaining:
                task.cancel()
            await asyncio.gather(*remaining, return_exceptions=True)
