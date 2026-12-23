# Build locally: pip install -r docs/requirements.txt && sphinx-build docs docs/_build/html
import re
from pathlib import Path

DOCS = Path(__file__).parent
GITHUB = 'https://github.com/JintaoLee-Roger/geovox'

project = 'geovox'
author = 'Jintao Li'
copyright = '2026, Jintao Li'

extensions = ['myst_parser', 'sphinx_copybutton']
source_suffix = {'.md': 'markdown'}
exclude_patterns = ['_build']
myst_heading_anchors = 3
suppress_warnings = ['myst.header']  # an included part of the README may start below level 1

html_theme = 'furo'
html_title = 'geovox'
html_theme_options = {'source_repository': GITHUB, 'source_branch': 'main', 'source_directory': 'docs/'}

# The Markdown files link to each other as files of the repository, which works on GitHub. On the
# site, files that are a page here are linked as that page, the others on GitHub.
PAGES = {'README.md': 'index.md', 'FEATURES.md': 'features.md', 'geovox/GUIDE.md': 'guide.md', 'docs': 'index.md'}


def _link(target, folder):
    url, _, anchor = target.partition('#')
    if url.startswith(f'{GITHUB}/blob/main/'):
        path = url[len(f'{GITHUB}/blob/main/'):]
    elif not url or re.match(r'\w+:', url):
        return target
    else:
        path = (folder / url).resolve().relative_to(DOCS.parent.resolve()).as_posix()
    page = PAGES.get(path) or (path[5:] if path.startswith('docs/') and path.endswith('.md') else None)
    kind = 'tree' if (DOCS.parent / path).is_dir() else 'blob'
    return (page or f'{GITHUB}/{kind}/main/{path}') + (f'#{anchor}' if anchor else '')


def _relink(text, folder):
    return re.sub(r'(?<=\]\()[^)\s]+(?=\))', lambda m: _link(m[0], folder), text)


def setup(app):
    def source(app, docname, content):
        content[0] = _relink(content[0], DOCS)

    def included(app, path, docname, content):
        content[0] = _relink(content[0], (DOCS / path).parent)

    app.connect('source-read', source)
    app.connect('include-read', included)
