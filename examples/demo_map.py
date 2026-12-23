"""Points, lines and meshes in map coordinates, without a volume (synthetic data).

Run: python examples/demo_map.py  then open http://127.0.0.1:8090
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import geovox  # noqa: E402

X0, Y0 = 612000.0, 3412000.0  # map coordinates as they are: no shifting or scaling needed

# a horizon: elevation on a 50 m grid
g = np.arange(0, 4001, 50.0)
gx, gy = np.meshgrid(g, g, indexing='ij')
gz = -2000 + 200 * np.sin(gx / 700) * np.cos(gy / 900)
horizon = np.c_[gx.ravel() + X0, gy.ravel() + Y0, gz.ravel()]
# two triangles per grid cell, as vertex indices
k = np.arange(len(g) * len(g)).reshape(len(g), len(g))
a, b, c, d = k[:-1, :-1].ravel(), k[1:, :-1].ravel(), k[:-1, 1:].ravel(), k[1:, 1:].ravel()
faces = np.concatenate([np.c_[a, b, c], np.c_[c, b, d]])

# three deviated wells, colored by measured depth (one array per well)
t = np.linspace(0, 1, 300)[:, None]
wells = [np.hstack([X0 + x + dx * t ** 2, Y0 + y + dy * t ** 2, -2600 * t])
         for x, y, dx, dy in [(1000, 1000, 800, 200), (3000, 1500, -300, 900), (2000, 3200, 0, 0)]]
md = [np.r_[0, np.cumsum(np.linalg.norm(np.diff(w, axis=0), axis=1))] for w in wells]

# microseismic events along a plane through the second well, colored by magnitude
rng = np.random.default_rng(0)
n = 2000
events = np.c_[X0 + 2800 + rng.normal(0, 60, n) + rng.uniform(-400, 400, n),
               Y0 + 2000 + rng.normal(0, 60, n) + rng.uniform(-300, 300, n),
               -2300 + rng.normal(0, 80, n)]
magnitude = rng.gumbel(-1.5, 0.3, n)

v = geovox.Viewer(port=8090, axes=True, axis_scales=(1, 1, -1),  # -1: elevation points up
                   coordinates=[dict(name='Easting', unit='m'), dict(name='Northing', unit='m'),
                                dict(name='Elevation', unit='m')])
v.add_mesh('top', horizon, faces, name='Top reservoir',
           values=horizon[:, 2], cmap='viridis', opacity=0.85)
v.add_lines('wells', wells, values=md, attributes=dict(md=md), cmap='turbo', width=4)
v.add_points('events', events, values=magnitude, cmap='plasma', size=4)
v.show()
