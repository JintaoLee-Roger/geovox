# Faulted reservoir grid

41,000 cells with their own corners, so layers can be offset at faults. Each has one porosity, and some are switched off to see inside.

```{raw} html
<img class="gv-picture" src="../gallery-files/reservoir-grid.webp" width="1000" height="591" alt="Faulted reservoir grid">
```

```python
import numpy as np
from geovox import Viewer

grid = np.load("reservoir.npz")
corners, porosity = grid["corners"], grid["porosity"]   # (ni, nj, nk, 8, 3) in m, and (ni, nj, nk)
keep = np.ones(porosity.shape, bool)
keep[40:, :20, :8] = False                              # take a corner out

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

v = Viewer(axis_scales=(1, 1, 4.5))
v.add_mesh("grid", sides.reshape(-1, 3), faces, face_values=np.repeat(values, 2), cmap="turbo")
v.add_lines("cells", points, segments=edges, color="black", width=0.7, opacity=0.5)
v.show()
```
