"""geovox: a browser viewer for volumes (anything indexed like a NumPy array), meshes, lines and
points, driven from Python. Read GUIDE.md first (``geovox.guide()`` prints it): the model, which method does what, and what not to do.

* ``Viewer`` builds and serves; ``viewer.dataset(pane)`` -> ``Dataset`` changes the data
  and display shared by all pages; ``viewer.page(view_id)`` -> ``Page`` acts on one page.
* ``SceneClient`` (and the MCP server) does the same from another process.
"""

import sys
from pathlib import Path

from .client import SceneClient
from .server.live import ChangeEvent, Dataset, MessageEvent, Page, PickEvent
from .viewer import Viewer, display, show

__all__ = ['Viewer', 'Dataset', 'Page', 'PickEvent', 'ChangeEvent', 'MessageEvent', 'SceneClient', 'show', 'display', 'guide']


def guide():
    """Print GUIDE.md: how to use geovox (for people and coding agents)."""
    text = Path(__file__).with_name('GUIDE.md').read_text(encoding='utf-8')
    encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
    print(text.encode(encoding, 'replace').decode(encoding))  # a console may lack some characters
