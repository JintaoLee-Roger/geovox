# Faulted reservoir grid

41,000 cells with their own corners, so layers can be offset at faults. Each has one porosity, and some are switched off to see inside.

```{raw} html
<img class="gv-picture" src="../gallery-files/reservoir-grid.webp" width="1000" height="611" alt="Faulted reservoir grid">
```

```python
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
from geovox import Viewer, tools

if not Path("reservoir.npz").exists():   # 0.7 MB
    urlretrieve("https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/reservoir.npz", "reservoir.npz")
grid = np.load("reservoir.npz")
corners, porosity = grid["corners"], grid["porosity"]   # (ni, nj, nk, 8, 3) in m, and (ni, nj, nk)
keep = np.ones(porosity.shape, bool)
keep[40:, :20, :8] = keep[52:, :11] = keep[:14, :9, :5] = False   # take corners out

# the six sides of every cell; corner number = di + 2 dj + 4 dk
sides = corners[keep][:, [[0, 2, 6, 4], [1, 3, 7, 5], [0, 1, 5, 4], [2, 3, 7, 6], [0, 1, 3, 2], [4, 5, 7, 6]]]
values = np.repeat(porosity[keep], 6)
sides = sides.reshape(-1, 4, 3)

# a side that two cells share is inside; at a fault nothing is shared, so both sides stay
_, first, count = np.unique(sides.mean(1).round(2), axis=0, return_index=True, return_counts=True)
outer = first[count == 1]
sides, values = sides[outer], values[outer]
faces = (np.arange(len(sides))[:, None] * 4 + [0, 1, 2, 0, 2, 3]).reshape(-1, 3)

# the edges, each once: vertices and pairs of vertex numbers
points, index = np.unique(sides.reshape(-1, 3).round(2), axis=0, return_inverse=True)
edges = index.reshape(-1, 4)[:, [[0, 1], [1, 2], [2, 3], [3, 0]]].reshape(-1, 2)
edges = np.unique(np.sort(edges, axis=1), axis=0)

v = Viewer(axis_scales=(1, 1, 4.5), camera=dict(azimuth=-58, elevation=30))
v.add_mesh("grid", sides.reshape(-1, 3), faces, face_values=np.repeat(values, 2), cmap="turbo")
v.add_lines("cells", points, segments=edges, color="black", width=0.7, opacity=0.5)
for n, (x, y) in enumerate([(1850, 3050), (3750, 3450), (6250, 3350)]):
    v.add_mesh(f"well-{n}", **tools.tube([[x, y, 1880], [x, y, 2420]], 28, color="#e8e8e8"))
v.show()
```

Data: [reservoir.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/reservoir.npz), computed for this example.
