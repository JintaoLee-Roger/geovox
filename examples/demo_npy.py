"""Run: python examples/demo_npy.py IMPEDANCE.npy FAULT.npy  then open http://127.0.0.1:8090

Both files hold (time, crossline, inline) arrays of the same shape.

Remote server: start it there, then on your machine
    ssh -L 8090:127.0.0.1:8090 user@server
and open http://127.0.0.1:8090 locally.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import geovox  # noqa: E402

if len(sys.argv) != 3:
    sys.exit(__doc__)
# stored time-first (t, y, x) -> view as (x, y, t); transpose is a no-copy view
imp = np.load(sys.argv[1], mmap_mode='r').transpose(2, 1, 0)
fault = np.load(sys.argv[2], mmap_mode='r').transpose(2, 1, 0)

# axes: ticks, axis names, grid lines on the back faces and the orientation widget;
# labels='index' shows array indices instead (also Settings -> Axes in the page).
# The coordinates are made up for the demo: inline / crossline numbers and time in seconds.
v = geovox.Viewer(port=8090, axes=dict(labels='coordinate'),
                  coordinates=[dict(name='inline', origin=1000, step=1),
                               dict(name='crossline', origin=2000, step=1),
                               dict(name='time', unit='s', origin=0, step=0.002)])
v.add_volume(imp, name='imp', cmap='Petrel')
v.add_mask(fault, name='fault', cmap='jet', alpha=0.7, excpt='min')
v.show()
