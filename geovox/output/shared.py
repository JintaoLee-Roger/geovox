"""Exported pages that share their data: ``export_html(path, data=folder)``.

The large entries of the page (its code, slices, meshes) become files of ``folder``, named after
their content, so pages that hold the same data use the same files. ``web/offline.js`` fetches a
file when the page asks for the entry it belongs to.
"""

import base64
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import quote

INLINE = 4096  # bytes: smaller pieces stay in the page, a request each would cost more
_ENTRY = re.compile(r'(<script type="text/plain" id="gv:([^"]+)">)([^<]*)(</script>)')


def _pieces(key, value):
    """An entry as the pieces to share: a slice by layer, so that the same seismic under another
    mask is the same file."""
    if not key.startswith('slice/'):
        return [value]
    start = 4 + int.from_bytes(value[:4], 'little')
    at = [start + part['offset'] for part in json.loads(value[4:start])['parts']]
    return [value[:start], *(value[a:b] for a, b in zip(at, [*at[1:], len(value)]))]


def write_html(path, text, data=None):
    """Write an exported page; with ``data``, its large entries to that folder. Returns what
    this adds to the report."""
    path = Path(path)
    if data is None:
        path.write_text(text, encoding='utf-8', newline='\n')
        return dict(path=str(path))
    folder = Path(data)
    try:
        link = Path(os.path.relpath(folder.resolve(), path.resolve().parent)).as_posix()
    except ValueError:
        raise ValueError(f'data: {folder} must be on the same drive as {path}') from None
    folder.mkdir(parents=True, exist_ok=True)
    used, written = {}, 0

    def share(match):
        nonlocal written
        tokens = []
        for piece in _pieces(match[2], base64.b64decode(match[3])):
            if len(piece) < INLINE:
                tokens.append(base64.b64encode(piece).decode())
                continue
            name = hashlib.sha256(piece).hexdigest()[:24] + '.bin'
            file = folder / name
            if not file.exists():
                part = file.with_suffix('.part')
                part.write_bytes(piece)
                part.replace(file)  # never half a file under its final name
                written += len(piece)
            used[name] = len(piece)
            tokens.append('@' + name)
        return match[1] + ' '.join(tokens) + match[4]

    text = _ENTRY.sub(share, text)
    first = '<script type="text/plain" id="gv:'
    text = text.replace(first, f'{first}files">{quote(link)}/</script>\n{first}', 1)
    path.write_text(text, encoding='utf-8', newline='\n')
    return dict(path=str(path), bytes=len(text.encode()),
                data=dict(path=str(folder), files=len(used), bytes=sum(used.values()), written=written))
