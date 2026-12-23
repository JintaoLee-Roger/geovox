"""Packages that only some file formats need: imported when such a file is opened."""

import importlib
from contextlib import contextmanager

_INSTALL = dict(
    cigsegy='pip install cigsegy',
    zarr='pip install zarr',
    lmdb='pip install lmdb numcodecs',
    numcodecs='pip install numcodecs',
    seisvol='pip install "<folder of the seisvol source>[lmdb]"',
)


@contextmanager
def needs(what):
    """Turn a missing package into a message that says how to install it."""
    importlib.invalidate_caches()  # installed while the server runs: no restart needed
    try:
        yield
    except ModuleNotFoundError as exc:
        name = (exc.name or '').split('.')[0]
        if name not in _INSTALL:
            raise
        raise ValueError(f'{what} need the package {name}, which is not installed. In the environment '
                         f'of geovox run:  {_INSTALL[name]}  and open the file again.') from None
