"""Light helpers that turn data into what a ``Viewer`` shows. Nothing in the viewer needs them.

* ``horizon``        a surface from a depth grid (n0, n1) or scattered (N, 3) points (needs
                     scipy), colored by a volume, by any per-node values or by depth
* ``isosurface``     the surface of a body in a volume (marching cubes; needs scikit-image)
* ``section``        a vertical section along a polyline
* ``tube``           a pipe along a path, e.g. a well log: radius and color follow values
* ``sample_volume``  values of a volume at any positions
* ``on_grid``        data of another spacing or extent, read as a volume of a given shape
* ``merge_labels``   several masks or label volumes as one label volume, merged slice by slice

They take arrays and positions in sample indices and return arrays; numpy is enough unless noted.
"""

from ..core.grid import on_grid
from .labels import merge_labels
from .sampling import sample_volume
from .surfaces import horizon, isosurface, section, tube

__all__ = ['horizon', 'isosurface', 'section', 'tube', 'sample_volume', 'on_grid', 'merge_labels']
