# Build locally: pip install -r docs/requirements.txt && sphinx-build docs docs/_build/html
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

DOCS = Path(__file__).parent
GITHUB = 'https://github.com/JintaoLee-Roger/geovox'
SITE = 'https://geovox.readthedocs.io/en/latest/'

project = 'geovox'
author = 'Jintao Li'
copyright = '2026, Jintao Li'

extensions = ['myst_parser', 'sphinx_copybutton']
source_suffix = {'.md': 'markdown'}
exclude_patterns = ['_build', '_gallery']
myst_heading_anchors = 3
suppress_warnings = ['myst.header']  # an included part of the README may start below level 1

html_theme = 'furo'
html_title = 'geovox'
html_baseurl = os.environ.get('READTHEDOCS_CANONICAL_URL', '')
html_theme_options = {'source_repository': GITHUB, 'source_branch': 'main', 'source_directory': 'docs/'}

html_static_path = ['_css']
html_css_files = ['gallery.css']

# The pages in gallery/ are text. Their pictures, exported scenes and data are kept in the folder
# geovox of another repository, and fetched here once; without them the pages are built all the same.
IMAGES = 'https://github.com/JintaoLee-Roger/images.git'
html_extra_path = ['_gallery']


def _fetch_gallery():
    files = DOCS / '_gallery/gallery-files'
    if files.is_dir():
        return
    files.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        try:
            subprocess.run(['git', 'clone', '-q', '--depth', '1', '--filter=blob:none', '--sparse', IMAGES, folder], check=True)
            subprocess.run(['git', '-C', folder, 'sparse-checkout', 'set', 'geovox'], check=True)
            shutil.copytree(Path(folder) / 'geovox', files)
        except (OSError, subprocess.CalledProcessError) as error:
            print(f'The gallery is built without its pictures: {error}')


_fetch_gallery()

# The Markdown files link to each other as files of the repository, which works on GitHub, and the
# README links to the site, for PyPI. Here, files that are a page are linked as that page, the others on GitHub.
PAGES = {'README.md': 'index.md', 'FEATURES.md': 'features.md', 'geovox/GUIDE.md': 'guide.md', 'docs': 'index.md'}


def _link(target, folder, page_folder):
    url, _, anchor = target.partition('#')
    if url.startswith(f'{SITE}gallery-files/'):  # the pictures of the README
        return target
    if url.startswith(SITE):
        path = 'docs/' + url[len(SITE):].replace('.html', '.md')
    elif url.startswith(f'{GITHUB}/blob/main/'):
        path = url[len(f'{GITHUB}/blob/main/'):]
    elif not url or re.match(r'\w+:', url):
        return target
    else:
        path = (folder / url).resolve().relative_to(DOCS.parent.resolve()).as_posix()
    page = PAGES.get(path) or (path[5:] if path.startswith('docs/') and path.endswith('.md') else None)
    page = page and posixpath.relpath(page, page_folder)
    kind = 'tree' if (DOCS.parent / path).is_dir() else 'blob'
    return (page or f'{GITHUB}/{kind}/main/{path}') + (f'#{anchor}' if anchor else '')


def _relink(text, folder, docname):
    page_folder = posixpath.dirname(docname) or '.'
    return re.sub(r'(?<=\]\()[^)\s]+(?=\))', lambda m: _link(m[0], folder, page_folder), text)


def setup(app):
    def source(app, docname, content):
        content[0] = _relink(content[0], (DOCS / docname).parent, docname)

    def included(app, path, docname, content):
        content[0] = _relink(content[0], (DOCS / path).parent, docname)
        if docname == 'index':  # these sections of the README are on another page of the site
            content[0] = content[0].replace('](#documentation)', '](features.md)')
            content[0] = re.sub(r'\]\(#(quick-start|installation)\)', r'](getting-started.md#\1)', content[0])

    app.connect('source-read', source)
    app.connect('include-read', included)
