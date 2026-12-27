"""URL paths shared by the viewer and its Python client."""

import re


def normalize_base_path(path):
    if path in ('', '/'):
        return ''
    if not re.fullmatch(r'(?:/[A-Za-z0-9._~-]+)+/?', path):
        raise ValueError('use an absolute URL path prefix such as /viewer')
    prefix = path.rstrip('/')
    if any(segment in ('.', '..') for segment in prefix.split('/')):
        raise ValueError('the URL path prefix cannot contain dot segments')
    return prefix
