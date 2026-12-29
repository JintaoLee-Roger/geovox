"""Single-port server: the web page over HTTP and the data protocol over WebSocket.

``Server`` serves one ``Viewer`` (with the datasets compared in it): what is shown belongs to the
Viewer, the open pages, the event loop and the port to the Server. Messages: see ``protocol``.
"""

import asyncio
import concurrent.futures
import functools
import gzip
import hashlib
import html
import json
import logging
import math
import mimetypes
import re
import threading
import time
from collections import deque
from http import HTTPStatus
from urllib.parse import parse_qs, unquote, urlsplit, urlunsplit
from uuid import uuid4

from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Response

from .. import colormaps
from ..core import reads
from . import rendering
from .control import SceneControl
from .live import Dataset, Page
from .protocol import WEB_DIR, frame, init_message, lut_frames, page_title
from .slices import Request, SliceFeed

log = logging.getLogger(__name__)
# flow control: max bytes sent but not yet acked by the client. Without it, ssh
# tunnels and socket buffers swallow megabytes and a new request queues behind them.
WINDOW_BYTES = 256 * 1024  # ~100 ms at 20 Mbps; still >10 MB/s throughput at 20 ms RTT
FAST = 20e6  # bytes/s: above it, compressing takes longer than sending what it saves
CHUNKS = 2 ** 17, 2 ** 24  # bytes of one read of something large: few on a slow link, where slices wait behind them
KEPT_BYTES = 128 * 2 ** 20  # of what is being read that way
PAGE_MESSAGE_BYTES = 2 ** 24      # largest message from a browser page
RUN = uuid4().hex[:12]  # versions of objects count from 1 in every process
_SERVING = {}  # port -> Server on it in this process (a notebook cell run again replaces it)


@functools.lru_cache(maxsize=64)
def _packed(path, _changed):
    """A script of the page compressed: about a fifth, which counts over a remote connection."""
    return gzip.compress(path.read_bytes(), 6, mtime=0)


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


def _count(query, name, default):
    """A number in a query."""
    text = query.get(name, [''])[0]
    return int(text) if text.isascii() and text.isdigit() and len(text) < 16 else default


class _Link:
    """The binary frames of one page, with flow control and a measured speed."""

    def __init__(self, ws):
        self._ws, self._acked = ws, asyncio.Condition()
        self._inflight = 0
        self._sent = deque()     # when the frames on their way were sent
        self._last = 0.0         # when the last one arrived
        self._took = [0.0, 0.0]  # bytes and seconds of the latest ones
        self._speed = math.inf   # bytes/s

    async def send(self, frame):
        async with self._acked:
            await self._acked.wait_for(lambda: self._inflight < WINDOW_BYTES)
            self._sent.append(time.perf_counter())
            self._inflight += len(frame)
        await self._ws.send(frame)

    async def say(self, message):
        await self._ws.send(json.dumps(message))

    async def acknowledged(self, size):
        async with self._acked:
            self._inflight = max(0, self._inflight - size)
            if self._sent:  # only the time on the way: not that of making the frames
                now = time.perf_counter()
                busy, self._last = now - max(self._last, self._sent.popleft()), now
                self._took = [0.85 * a + b for a, b in zip(self._took, (size, busy))]
                if self._took[0] >= 64 * 1024:
                    self._speed = self._took[0] / max(1e-5, self._took[1])
            self._acked.notify_all()

    @property
    def fast(self):
        """The same computer, or a network as quick: no use in compressing. Measured, since a page
        behind an ssh tunnel looks like one on this computer too."""
        return FAST < self._speed < math.inf

    def seconds(self, size):
        """How long ``size`` more bytes would take."""
        return (self._inflight + size) / self._speed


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
        self._bodies = {}         # key -> blocks for volume rendering that pages are reading
        self._previewing = {}     # id(layer) -> task that finishes its preview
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
                if hub.host in ('127.0.0.1', 'localhost'):   # always: whether this is a server cannot be known for sure
                    print('  On a server? Run this on your own computer, then open the address there:  '
                          f'ssh -L {hub.port}:127.0.0.1:{hub.port} user@server', flush=True)
            port = hub.port
            _SERVING[port] = self
            self.listening.set()
            for view in hub._panes().values():
                self.finish_previews(view)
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

    def finish_previews(self, view):
        """Read the previews that were put off (they take long) while the pages are open."""
        for layer in view.layers:
            if layer._reading is not None and id(layer) not in self._previewing:
                task = self._previewing[id(layer)] = asyncio.create_task(self._finish_preview(view, layer))
                task.add_done_callback(lambda _, key=id(layer): self._previewing.pop(key, None))

    async def _finish_preview(self, view, layer):
        def wanted():
            return any(l is layer for l in view.layers) and any(v is view for v in self.viewer._panes().values())

        try:
            while layer._reading is not None and wanted():
                news = await layer.finish_preview(lambda: (reads.PREVIEW, layer.id), wanted)
                if news:
                    Dataset(view, self.viewer)._preview_ready(layer, news)
        except Exception as exc:  # the slices may be readable, or say what is wrong
            log.warning('geovox: reading the preview of layer %r failed (%s: %s)', layer.name,
                        type(exc).__name__, exc)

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
            payload, spans = (None, {}) if asset is None else (asset.payload, asset.parts())
            if version is not None and query.get('version') != [str(version)]:
                # updated while the browser was loading it (update_arrays), or replaced
                payload, spans = next(((p, s) for old, p, s in asset.recent if query.get('version') == [str(old)]), (None, {}))
                asset = None if payload is None else asset
            if 'layer' in query:  # one mesh layer's values, at the version the browser asked for
                found = asset.layers.get(query['layer'][0]) if asset is not None else None
                if found is not None and query.get('layer_version') != [str(found[0]['version'])]:
                    found = None
                payload = None if found is None else found[1]
            elif 'part' in query:  # one array of the object (update_arrays)
                span = spans.get(query['part'][0])
                payload = None if span is None else payload[span[0]:span[1]]
            if payload is None or len(rest) != 1 or not rest[0].isascii() or not rest[0].isdigit():
                return connection.respond(HTTPStatus.NOT_FOUND, 'Unknown geometry chunk\n')
            start = int(rest[0])
            size = _count(query, 'bytes', CHUNKS[0])  # what the page finds quick on its connection
            size = min(max(size, CHUNKS[0]), CHUNKS[1])
            if start >= len(payload):
                return connection.respond(HTTPStatus.NOT_FOUND, 'Unknown geometry chunk\n')
            etag = None
            if version is not None and 'layer' not in query:  # the path has the version: no need to hash the data
                etag = f'"{RUN}-{hashlib.sha1(request.path.encode()).hexdigest()[:24]}"'
            return self._response(payload[start:start + size], 'application/octet-stream', request, etag)
        if path.startswith('/export/'):  # a file made by Save HTML or Save PDF in a page
            for page in list(self.pages.values()):
                for made, kind in (page.export, 'text/html; charset=utf-8'), (page.figure, 'application/pdf'):
                    if made and made[0] == path[8:]:
                        return self._response(made[1], kind, request)
            return connection.respond(HTTPStatus.NOT_FOUND, 'Unknown export\n')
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
            try:
                body, etag = await view._previews.body(layer, factor, box)
            except LookupError as exc:
                return connection.respond(HTTPStatus.NOT_FOUND, f'{exc}\n')
            start, size = _count(query, 'from', 0), _count(query, 'bytes', len(body))
            piece = '' if size >= len(body) else f'-{start}-{size}'
            response = self._response(body[start:start + size], 'application/octet-stream', request, etag[:-1] + piece + '"')
            if piece:
                response.headers['Geovox-Size'], response.headers['Geovox-Body'] = str(len(body)), etag.strip('"')
            return response
        if path == '/volume':  # for volume rendering
            query = parse_qs(parsed.query)
            start, size = _count(query, 'from', 0), _count(query, 'bytes', 0)
            if 'body' in query:  # more of a block
                body = self._bodies.get(query['body'][0])
                if body is None:
                    return connection.respond(HTTPStatus.GONE, 'read it again\n')
                return self._piece(query['body'][0], body, start, size)
            layer = view and next((l for l in view.layers if [l.name] == query.get('name')), None)
            try:
                if layer is None:
                    raise LookupError('no such layer')
                v = [int(s) for s in query['box'][0].split(',')]
                box = list(zip(v[::2], v[1::2]))
                if len(v) != 6 or not all(0 <= lo < hi <= n for (lo, hi), n in zip(box, view.shape)):
                    raise ValueError('box: x0,x1,y0,y1,z0,z1 inside the volume')
                page = self.pages.get(query.get('view_id', [None])[0])
                compress = view.compression == 'auto' and not (page and page.link and page.link.fast)
                body = await rendering.body(layer, box, int(query['block'][0]) if 'block' in query else None, compress,
                                            log=query.get('log') == ['1'])
            except LookupError as exc:
                return connection.respond(HTTPStatus.NOT_FOUND, f'{exc}\n')
            except ValueError as exc:
                return connection.respond(HTTPStatus.BAD_REQUEST, f'{exc}\n')
            except Exception as exc:  # the file cannot be read
                log.warning('geovox: reading layer %r failed (%s: %s)', layer.name, type(exc).__name__, exc)
                return connection.respond(HTTPStatus.INTERNAL_SERVER_ERROR, f'{type(exc).__name__}: {exc}\n')
            key = uuid4().hex
            if 0 < size < len(body):
                self._bodies[key] = body
                while sum(map(len, self._bodies.values())) > KEPT_BYTES:
                    del self._bodies[next(iter(self._bodies))]  # the oldest: nobody reads it any more
            return self._piece(key, body, 0, size or len(body))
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
            entries = [dict(pane=pane, name=view.name, controls=view.view['controls'], credit=view.view['credit'])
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
        packed = f.suffix == '.js' and 'gzip' in request.headers.get('Accept-Encoding', '')
        body = _packed(f, f.stat().st_mtime_ns) if packed else f.read_bytes()
        if path in ('/index.html', '/compare.html'):
            title = page_title(hub, path, view)
            body = re.sub(rb'<title>.*?</title>', f'<title>{html.escape(title)}</title>'.encode(),
                          body, count=1)
        response = self._response(body, ctype, request)
        if packed:
            response.headers['Content-Encoding'] = 'gzip'
            response.headers['Vary'] = 'Accept-Encoding'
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

    def _piece(self, key, body, start, size):
        """Some bytes of a block, the first or more of it (``_bodies``)."""
        if start + size >= len(body):
            self._bodies.pop(key, None)
        part = body[start:start + size]
        return Response(200, 'OK', Headers([
            ('Content-Type', 'application/octet-stream'), ('Content-Length', str(len(part))), ('Cache-Control', 'no-store'),
            ('Geovox-Size', str(len(body))), ('Geovox-Body', key)]), part)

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

        # The snapshot and the start of the pushes happen together (no await in between):
        # every change is either in the snapshot or pushed after it.
        def snapshot():
            init = dict(init_message(v, view_id, pane, self.viewer), pick_events=bool(page.pick_callbacks()),
                        change_events=bool(page.change_callbacks()))
            return json.dumps(init, allow_nan=False), [f for layer in v.layers for f in lut_frames(v, layer)]

        page.started = True
        init, luts = snapshot()
        await ws.send(init)
        link = page.link = _Link(ws)
        for f in luts:
            await link.send(f)
        # previews are fetched over HTTP (cached by the browser); queued pushes go out now

        def pack(header, arrays):  # v.compression may change while the page is open
            return frame(header, arrays, compress=v.compression == 'auto' and not link.fast)

        tasks = {asyncio.create_task(page._run_outbox(link.send))}
        feeds = page.feeds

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
            elif kind == 'state':  # a change could not be shown: the page starts over from what is there now
                init, luts = snapshot()
                for data in (init, *luts):
                    page._queue(data)
            elif kind == 'pick' and page.ready:
                if isinstance(m.get('hit'), dict) and isinstance(m.get('modifiers'), dict):
                    spawn(page._dispatch_pick(m['hit'], m['modifiers']))
            elif kind == 'change' and page.ready:
                spawn(page._dispatch_change(m))
            elif kind == 'export_html' and page.ready:
                spawn(asyncio.create_task(page._run_export(m.get('slices'), m.get('bits', 8), m.get('scene'))))
            elif kind == 'upload' and page.ready:
                page._receive_upload(str(m['id']), m['data'])
            elif kind == 'figure' and page.ready:
                spawn(asyncio.create_task(page._run_figure(str(m['id']), m['figure'])))
            elif kind == 'message' and page.ready:
                if isinstance(m.get('id'), str):
                    spawn(page._dispatch_message(m['id'], m.get('message')))
            elif kind == 'scene_reply':
                control.reply(view_id, m)
            elif kind == 'ack':
                await link.acknowledged(int(m['bytes']))
            elif kind == 'slice':
                try:
                    request = Request(m, v)
                except LookupError:  # the slice or the layers were removed meanwhile
                    return
                feed = feeds.get(request.slot)
                if feed is None:
                    feed = feeds[request.slot] = SliceFeed(v, pack, link, page.dataset._restyled)
                    spawn(asyncio.create_task(feed.run()))
                feed.want(request)
            elif kind == 'slice_moved':  # away from where it was read; the next request says where
                feed = feeds.get(int(m['slot']))
                if feed is not None:
                    feed.drop()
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
            for feed in feeds.values():
                feed.close()
            remaining = list(tasks)
            for task in remaining:
                task.cancel()
            await asyncio.gather(*remaining, return_exceptions=True)
