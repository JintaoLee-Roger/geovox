"""The ``geovox`` command without a volume: a page with an Open and an Overlay button.

``App`` is the served hub. It has no volume of its own: the opened file is a ``Viewer`` under
a pane ``view-N`` (a new N for each file). The page (``page/``) talks to it over the ``/files``
WebSocket. On the user's own machine the buttons show the system's file dialog; else (a
server reached over the network or an SSH forward) the page asks for a path and completes it.
"""

import asyncio
import importlib.util
import ipaddress
import itertools
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import numpy as np

from ..readers import seisvol as seisvol_layer
from ..readers.sources import RAW, SEGY, Ask, Remembered, open_volume
from ..server.live import Dataset
from ..server.server import Server
from ..viewer import Viewer

log = logging.getLogger(__name__)
_DIALOG = """
import sys, tkinter
from tkinter import filedialog
try:
    from ctypes import windll
    windll.shcore.SetProcessDpiAwareness(1)  # else the dialog is blurred on scaled screens
except (ImportError, AttributeError, OSError):
    pass
root = tkinter.Tk()
root.withdraw()
root.attributes('-topmost', True)
path = filedialog.askopenfilename(parent=root, initialdir=sys.argv[1], title=sys.argv[2], filetypes=[
    ('Volumes (in a .zarr, .slmdb, ... folder: its .json)',
     ('*.npy', '*.bin', '*.dat', '*.raw', '*.sgy', '*.segy', '*.SGY', '*.SEGY',
      'zarr.json', '.zarray', 'manifest.json', 'seisvol.json')), ('All files', '*')])
sys.stdout.buffer.write((path or '').encode('utf-8'))
"""
# macOS: AppleScript's own file dialog, through osascript (an NSOpenPanel driven from osascript's
# JavaScript takes no clicks: osascript is no app with an event loop). Tk's filters by extension
# only, which greys out manifest.json; this one has no filter. In a folder format the .json inside it
# is chosen; .zarray (zarr v2) is hidden until Cmd-Shift-. shows hidden files.
_MAC_DIALOG = """
on run argv
	activate
	set chosen to choose file with prompt (item 2 of argv) default location (POSIX file (item 1 of argv))
	return POSIX path of chosen
end run
"""


def _is_loopback(host):
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _can_dialog(host):
    """A file dialog opens on the server's screen: only when that is the user's screen."""
    if not _is_loopback(host) or os.environ.get('SSH_CONNECTION'):
        return False
    if sys.platform not in ('win32', 'darwin') and not (
            os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        return False
    if sys.platform == 'darwin':
        return shutil.which('osascript') is not None
    return importlib.util.find_spec('_tkinter') is not None  # Homebrew's Python has tkinter without it


def _zarr_node(path):
    """'array', 'group' or None (not zarr), from the metadata files."""
    if (path / 'zarr.json').is_file():
        try:
            return json.loads((path / 'zarr.json').read_text(encoding='utf-8')).get('node_type', 'group')
        except (OSError, ValueError, AttributeError):
            return None
    if (path / '.zarray').is_file():
        return 'array'
    return 'group' if (path / '.zgroup').is_file() else None


class _Cancelled(Exception):
    """The user cancelled the loading."""


class _Job:
    """One loading: reports its progress to the page and can be cancelled."""

    def __init__(self, notify=lambda **message: None):
        self._notify = notify
        self._reported = 0.0
        self._cancel = threading.Event()

    def start(self, name):
        self._notify(name=name, done=None)

    def cancel(self):
        self._cancel.set()

    def step(self, done):
        """Called between two blocks, in the reading thread."""
        if self._cancel.is_set():
            raise _Cancelled
        if time.monotonic() - self._reported > 0.1:
            self._reported = time.monotonic()
            self._notify(done=done)

    def stage(self, text):
        """A step of unknown length."""
        self.step(None)
        self._notify(done=None, stage=text)


class _Reader:
    """A volume whose loading ``job`` hears how much has been read, and can stop it. Once loaded
    (``job`` None) it is just the data."""

    wraps = True

    def __init__(self, data, job):
        self.data, self.job = data, job
        self.shape, self.dtype = tuple(data.shape), np.dtype(data.dtype)
        self.kind, self.grid = getattr(data, 'kind', None), getattr(data, 'grid', None)
        self.lods, self.stats = getattr(data, 'lods', ()), getattr(data, 'stats', None)

    def probe(self):
        if self.job is not None:
            self.job.stage('Estimating the value range…')
        return self.data.probe() if hasattr(self.data, 'probe') else None

    def progress(self, share):
        """Called between two blocks of the preview (``Layer.prepare``)."""
        if self.job is not None:
            self.job.step(share)

    def __getitem__(self, key):
        return self.data[key]

    def read(self, key, spacing):
        return self.data.read(key, spacing)


class _FileServer(Server):
    """The server of an ``App``: also the ``/files`` WebSocket of its page."""

    async def process_request(self, connection, request):
        if not self.viewer._trusted_host(request):
            return connection.respond(HTTPStatus.FORBIDDEN, 'Unknown host name; use the IP address or localhost\n')
        if urlsplit(request.path).path == self.viewer.base_path + '/files':
            origin = request.headers.get('Origin')
            if not origin or urlsplit(origin).netloc.lower() != request.headers.get('Host', '').lower():
                return connection.respond(HTTPStatus.FORBIDDEN, 'Cross-origin page\n')
            return None
        return await super().process_request(connection, request)

    async def handler(self, ws):
        if urlsplit(ws.request.path).path != self.viewer.base_path + '/files':
            await super().handler(ws)
            return
        app, queue = self.viewer, asyncio.Queue()
        app._clients.add(queue)
        queue.put_nowait(json.dumps(app._state()))

        async def send():
            while True:
                await ws.send(await queue.get())

        loop = asyncio.get_running_loop()
        jobs = {}  # request id -> _Job

        async def reply(m):
            key = m.get('id')

            def notify(**message):  # from any thread
                loop.call_soon_threadsafe(queue.put_nowait, json.dumps(dict(message, type='progress', id=key)))

            jobs[key] = _Job(notify)
            try:
                result = dict(result=await app._request(m, jobs[key]))
            except _Cancelled:
                result = dict(result=dict(cancelled=True))
            except Exception as exc:  # shown in the page
                if not isinstance(exc, (ValueError, TypeError, OSError)):
                    log.exception('geovox: request failed')
                result = dict(error=str(exc) or type(exc).__name__)
            finally:
                del jobs[key]
            queue.put_nowait(json.dumps(dict(result, type='reply', id=key)))

        sender = asyncio.create_task(send())
        tasks = set()
        try:
            async for raw in ws:
                try:
                    m = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(m, dict) or not isinstance(m.get('id'), int) or m['id'] in jobs:
                    continue
                if m.get('action') == 'cancel':
                    if m.get('request') in jobs:
                        jobs[m['request']].cancel()
                else:
                    task = asyncio.create_task(reply(m))
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)
        finally:
            app._clients.discard(queue)
            for job in jobs.values():  # the page is gone: nobody waits for it
                job.cancel()
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)


class App(Viewer):
    """``App('/data').show()``: open .npy and .zarr volumes from the browser, starting at ``root``.

    Served on a loopback address, any folder can be opened; on another address only what is
    below ``root``. ``view_options`` are passed to the ``Viewer`` of each opened file, ``cmap``
    / ``mask_cmap`` to its layers.
    """

    _server_class = _FileServer

    def __init__(self, root='.', host='127.0.0.1', port=8090, *, cmap='gray', mask_cmap='jet',
                 open_browser=False, view_options=None, **kw):
        super().__init__(host, port, host_dir=Path(__file__).parent / 'page', **kw)
        self.root = Path(os.path.abspath(root))
        if not self.root.is_dir():
            raise ValueError(f'not a directory: {self.root}')
        self.cmap, self.mask_cmap = cmap, mask_cmap
        self.pane, self.current = None, None  # the opened file's Viewer and its pane
        self._path = None
        self._how = None  # shape, order, ... the opened file was read with; None: the file says it
        self._overlays = {}  # path -> dict(name, how)
        self._remembered = Remembered()
        self._folder = self.root  # where the next file is looked for
        self._view_options = dict(view_options or {}, compression=self.compression)
        # pane names are not reused after a restart: tabs keep their view per pane
        self._numbers = itertools.count(int(time.time()))
        self._names = {'localhost', host.lower(), socket.gethostname().lower()}
        self._clients = set()
        self._dialog = _can_dialog(host)
        self._dialog_open = False
        self._open_browser = open_browser

    # ------------------------------------------------------------ datasets
    def _panes(self):
        return {self.pane: self.current} if self.current else {}

    def _main(self):
        if self.current is None:
            raise ValueError('no file is open')
        return self.current

    def _route_view(self, request):
        pane = parse_qs(request.query).get('pane', ['main'])[0]
        return (self.pane, self.current) if pane in ('main', self.pane) else (pane, None)

    def _check_show(self):
        if self._open_browser:
            threading.Thread(target=self._launch, daemon=True).start()

    def _launch(self):
        if self._server.listening.wait(15):
            webbrowser.open(f'http://{self.host}:{self.port}{self.base_path}/')

    # ------------------------------------------------------------ files
    def _resolve(self, path):
        if not isinstance(path, str) or '\0' in path:
            raise ValueError('a path must be a string')
        full = Path(os.path.abspath(self.root / os.path.expanduser(path)))
        # as written: links inside the root may lead out of it (the owner put them there)
        if not _is_loopback(self.host) and not full.is_relative_to(self.root):
            raise ValueError(f'only files below {self.root} can be opened')
        return full

    def _list(self, path):
        """The folders and volumes of a folder: names only, nothing is opened."""
        folder = self._resolve(path)
        found = seisvol_layer.split(folder)
        if found is not None:
            return dict(folders=[], volumes=seisvol_layer.names_below(found[0], found[1] or ''))
        try:
            items = sorted(os.scandir(folder), key=lambda item: item.name.lower())
        except OSError as exc:
            raise ValueError(f'{folder}: {exc.strerror or exc}') from None
        in_zarr = _zarr_node(folder) is not None
        folders, volumes = [], []
        for item in items:
            if item.name.startswith('._'):  # macOS metadata beside each file on FAT/exFAT/SMB disks
                continue
            if item.is_dir() and item.name.lower().endswith(seisvol_layer.SUFFIXES):
                try:
                    (folders if seisvol_layer.is_container(item.path) else volumes).append(item.name)
                except (ValueError, OSError, KeyError):  # not readable, or no seisvol installed
                    volumes.append(item.name)  # opening it tells why
            elif item.is_dir():
                array = (in_zarr or item.name.endswith('.zarr')) and _zarr_node(Path(item.path)) == 'array'
                (volumes if array else folders).append(item.name)
            elif item.name.lower().endswith(('.npy', *RAW, *SEGY)):
                volumes.append(item.name)
        return dict(folders=folders, volumes=volumes)

    @staticmethod
    def _is_container(path):
        return (seisvol_layer.is_container(path) if seisvol_layer.split(path) is not None
                else _zarr_node(path) == 'group')

    def _load(self, full, given, job, like=None):
        """``(data, how)``, see ``sources.open_volume``."""
        if not full.exists():
            raise ValueError(f'{full}: not found')
        if full.suffix.lower() in SEGY:
            job.stage('Scanning the trace headers…')
        raw = full.suffix.lower() in RAW
        try:
            data, how = open_volume(full, given, saved=self._remembered.get(full), like=like,
                                    near=self._remembered.near(full) if raw else None)
        except ValueError as exc:
            if full.suffix.lower() != '.npy' or given:
                raise
            raise ValueError(f'{full.name}: not a readable .npy file') from exc  # numpy suggests unpickling it
        if np.dtype(data.dtype).kind not in 'biuf':
            raise ValueError(f'{full.name}: not numeric ({data.dtype})')
        return data, how

    def _remember(self, full, how):
        if how is not None:
            try:
                self._remembered.put(full, how)
            except OSError as exc:  # only asked again next time
                log.warning('geovox: cannot write %s: %s', self._remembered.path, exc)

    async def _open(self, full, given, job):
        def build():
            data, how = self._load(full, given, job)
            reader = _Reader(data, job)
            view = Viewer(self.host, self.port, coordinates=getattr(data, 'coordinates', None), **self._view_options)
            view.add_volume(reader, name=getattr(data, 'title', full.name), cmap=self.cmap)
            view.layers[0].title_amplitude()
            reader.job = None
            self._remember(full, how)
            return view, how

        job.start(full.name)
        view, how = await asyncio.to_thread(build)
        job.step(None)  # cancelled at the last moment: keep what is shown
        self.current, self.pane = view, f'view-{next(self._numbers)}'
        self._path, self._how, self._overlays = full, how, {}
        self._server.finish_previews(view)

    async def _overlay(self, full, given, job):
        """Show a volume over the current one; chosen again, it is removed, or read again as
        ``given`` says."""
        view = self._main()
        dataset = Dataset(view, self)
        if full in self._overlays and not given:
            await dataset.remove_layer(self._overlays.pop(full)['name'])
            return
        job.start(full.name)
        volume = tuple(view.shape)
        base = self._how or dict(shape=list(volume), order='ixt')
        like = dict(shape=base['shape'], order=base['order'], volume=volume)
        data, how = await asyncio.to_thread(self._load, full, given, job, like)
        if hasattr(data, 'on_grid'):
            data = data.on_grid(view.shape)
        if how and tuple(data.shape) != volume:
            raise ValueError(f'{full.name}: {" × ".join(map(str, data.shape))} does not fit the volume under it, '
                             f'{" × ".join(map(str, volume))} (inline × crossline × time)')
        if full in self._overlays:
            await dataset.remove_layer(self._overlays.pop(full)['name'])
        reader = _Reader(data, job)
        names = {layer.name for layer in view.layers}
        title = getattr(data, 'title', full.name)
        name = next(n for n in itertools.chain([title], (f'{title} ({i})' for i in itertools.count(2)))
                    if n not in names)
        await dataset.add_layer(reader, name=name, cmap=self.mask_cmap)
        reader.job = None
        if view is self.current:
            self._overlays[full] = dict(name=name, how=how)
        await asyncio.to_thread(self._remember, full, how)

    async def _choose(self, title):
        """The path chosen in the system's dialog, or None."""
        if not self._dialog:
            raise ValueError('no file dialog here')
        if self._dialog_open:
            raise ValueError('a file dialog is already open')
        self._dialog_open = True
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
        try:
            command = (['osascript', '-e', _MAC_DIALOG] if sys.platform == 'darwin'
                       else [sys.executable, '-c', _DIALOG])
            done = await asyncio.to_thread(subprocess.run, [*command, str(self._folder), title],
                                           capture_output=True, creationflags=flags)
        finally:
            self._dialog_open = False
        if done.returncode and sys.platform == 'darwin' and b'(-128)' in done.stderr:  # cancelled
            return None
        if done.returncode:
            raise ValueError('the file dialog failed: ' + done.stderr.decode('utf-8', 'replace').strip()[-200:])
        path = done.stdout.decode('utf-8').rstrip('\n')  # osascript ends its answer with a newline
        if not path:
            return None
        path = Path(os.path.abspath(path))
        return path.parent if path.name in ('zarr.json', '.zarray', 'manifest.json', 'seisvol.json') else path

    # ------------------------------------------------------------ page
    def _state(self):
        return dict(type='state', dialog=self._dialog, inside=self._is_container(self._folder), folder=os.path.join(self._folder, ''), sep=os.sep,
                    pane=self.pane, name=self.current.layers[0].name if self.current else None,
                    path=str(self._path) if self.current else None, how=self._how,
                    overlays=[dict(path=str(path), **item) for path, item in self._overlays.items()])

    def _changed(self):
        message = json.dumps(self._state())
        for queue in self._clients:
            queue.put_nowait(message)

    async def _request(self, m, job=None):
        action, job = m.get('action'), job or _Job()
        if action == 'list':
            return await asyncio.to_thread(self._list, m.get('path'))
        if action not in ('open', 'overlay'):
            raise ValueError(f'unknown action {action!r}')
        if m.get('path') is None:
            full = await self._choose('Open a volume' if action == 'open' else 'Overlay a volume of the same shape')
            if full is None:
                return None
        else:
            full = self._resolve(m['path'])
        if await asyncio.to_thread(self._is_container, full):
            return dict(browse=os.path.join(full, ''))  # the page asks which volume in it
        given = m.get('how')
        if given is not None and not isinstance(given, dict):
            raise ValueError('how must be an object')
        try:
            await (self._open if action == 'open' else self._overlay)(full, given, job)
        except Ask as ask:
            return dict(form=dict(ask.form, path=str(full)))  # the page asks how to read it
        self._folder = await asyncio.to_thread(seisvol_layer.folder_of, full)
        self._changed()

    def _trusted_host(self, request):
        """Refuse names that are not this machine's: a web site whose DNS name is pointed at
        this address (DNS rebinding) must not read the files through the user's browser."""
        host = (urlsplit('//' + request.headers.get('Host', '')).hostname or '').lower()
        if host in self._names:
            return True
        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            return any(urlsplit(origin).hostname == host for origin in self._embed_origins)
