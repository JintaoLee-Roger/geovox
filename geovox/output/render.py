"""Render views without a user-opened browser, using a locally installed Chrome/Edge.

The browser runs headless with a throwaway profile, opens one dataset (pane) per
process, registers as an ordinary view, and is driven through the control API
(``update_page`` + ``wait_ready`` + ``capture``) like any other page. No extra Python packages.

Browser lookup: ``executable_path``, else ``GEOVOX_BROWSER``, else common Chrome /
Edge / Chromium install locations and names on PATH.
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen
from uuid import uuid4

_CANDIDATES = {
    'win32': [
        r'%ProgramFiles%\Google\Chrome\Application\chrome.exe',
        r'%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe',
        r'%LocalAppData%\Google\Chrome\Application\chrome.exe',
        r'%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe',
        r'%ProgramFiles%\Microsoft\Edge\Application\msedge.exe',
    ],
    'darwin': [
        '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
        '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
        '/Applications/Chromium.app/Contents/MacOS/Chromium',
        '~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
        '~/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
        '~/Applications/Chromium.app/Contents/MacOS/Chromium',
    ],
}
_NAMES = ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'microsoft-edge', 'chrome',
          'msedge']


# Chrome refuses to start as root with its sandbox (Docker, CI); a plain user keeps it.
_SANDBOX = ['--no-sandbox'] if getattr(os, 'geteuid', lambda: 1)() == 0 else []


def find_browser(executable_path=None):
    """Path of a Chrome-family browser, or a clear error saying how to provide one."""
    explicit = executable_path or os.environ.get('GEOVOX_BROWSER')
    if explicit:
        if not Path(explicit).is_file():
            raise RuntimeError(f'browser not found: {explicit}')
        return explicit
    for candidate in _CANDIDATES.get(sys.platform, []):
        path = Path(os.path.expandvars(candidate)).expanduser()
        if path.is_file():
            return str(path)
    for name in _NAMES:
        if found := shutil.which(name):
            return found
    raise RuntimeError('no Chrome/Edge/Chromium found; install one or set GEOVOX_BROWSER to its executable')


async def _resolve_datasets(origin, datasets):
    if all(name == 'main' for name in datasets):
        return ['main'] * len(datasets)

    def fetch():
        try:
            with urlopen(origin + '/comparison.json', timeout=10) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code == 404:
                raise ValueError("this viewer has no comparison datasets; use 'main'") from exc
            raise RuntimeError(f'could not load comparison datasets (HTTP {exc.code})') from exc

    catalog = await asyncio.to_thread(fetch)
    panes = {entry['pane'] for entry in catalog} | {'main'}
    resolved = []
    for name in datasets:
        if name in panes:
            resolved.append(name)
            continue
        matches = [entry['pane'] for entry in catalog if entry['name'] == name]
        if len(matches) != 1:
            raise ValueError(f'unknown or ambiguous dataset {name!r}; use a pane from {sorted(panes)}')
        resolved.append(matches[0])
    return resolved


async def _render_one(client, browser, origin, pane, *, scene, width, height, capture):
    # A random tag in the page URL identifies this browser's view, so concurrent renders
    # (other tasks, other processes) never pick up each other's views.
    tag = uuid4().hex  # (size: the picture is that large whatever the window's frame takes)
    profile = tempfile.mkdtemp(prefix='geovox-render-')
    process = subprocess.Popen(
        [browser, '--headless=new', f'--window-size={width},{height}', f'--user-data-dir={profile}',
         '--force-device-scale-factor=1', '--no-first-run', '--no-default-browser-check', '--hide-scrollbars', '--mute-audio',
         '--enable-unsafe-swiftshader', *_SANDBOX, origin + '/?' + urlencode(dict(pane=pane, render=tag, size=f'{width}x{height}'))],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        view = None
        for _ in range(300):  # the page connects and registers as a view (<= 30 s)
            if process.poll() is not None:
                raise RuntimeError(f'browser exited early (code {process.returncode}): {browser}')
            view = next((v for v in (await client.list_views())['views'] if v.get('render') == tag), None)
            if view is not None:
                break
            await asyncio.sleep(0.1)
        view_id = view and view['view_id']
        if view_id is None:
            raise RuntimeError(f'headless view for {pane!r} did not connect within 30 s')
        if scene:  # this headless page only; the display of the dataset is not changed
            await client.update_page(scene, view_id=view_id)
        if capture.get('wait_for_detail', True):
            await client.wait_ready(view_id, timeout=300)  # large meshes on a slow link
        result = await client.capture(view_id, **capture)
        result['dataset'] = dict(pane=view['pane'], name=view['name'])  # what was actually captured
        return result
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
        shutil.rmtree(profile, ignore_errors=True)


async def render_scenes(client, origin, datasets, *, scene, width, height, capture, executable_path):
    for name, value in (('width', width), ('height', height), ('max_size', capture['max_size'])):
        if type(value) is not int or not 64 <= value <= 4096:
            raise ValueError(f'{name} must be an integer in [64, 4096]')
    datasets = ['main'] if datasets is None else [datasets] if isinstance(datasets, str) else list(datasets)
    if not datasets or not all(isinstance(name, str) and name for name in datasets):
        raise ValueError('datasets must contain at least one nonempty name')
    await client.list_views()  # validate the endpoint and token before starting a browser
    browser = find_browser(executable_path)
    panes = await _resolve_datasets(origin, datasets)
    return [await _render_one(client, browser, origin, pane, scene=scene, width=width, height=height,
                              capture=capture)
            for pane in panes]
