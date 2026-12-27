"""Packages that only some features need: imported when they are used."""

import importlib
from contextlib import contextmanager

_INSTALL = dict(
    cigsegy='pip install "cigsegy>=1.2.1"',
    zarr='pip install zarr',
    lmdb='pip install lmdb numcodecs',
    numcodecs='pip install numcodecs',
    seisvol='pip install "<folder of the seisvol source>[lmdb]"',
    mcp='pip install "mcp>=1.20,<2"',
    scipy='pip install scipy',
    skimage='pip install scikit-image',
)


@contextmanager
def needs(what, then='and open the file again', error=ValueError):
    """Turn a missing package into an ``error`` that says how to install it, and what to do ``then``."""
    importlib.invalidate_caches()  # installed while the server runs: no restart needed
    try:
        yield
    except ModuleNotFoundError as exc:
        name = (exc.name or '').split('.')[0]
        if name not in _INSTALL:
            raise
        raise error(f'{what} need the package {name}, which is not installed. In the environment '
                    f'of geovox run:  {_INSTALL[name]}  {then}.') from None
