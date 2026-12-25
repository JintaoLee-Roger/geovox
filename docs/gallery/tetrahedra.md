# Unstructured grid, cut open

45,000 tetrahedra, small around a magma chamber and large far away, with the stress in each. Half of them are left out to look inside.

```{raw} html
<img class="gv-picture" src="../gallery-files/tetrahedra.webp" width="1000" height="710" alt="Unstructured grid, cut open">
```

```python
import numpy as np
from geovox import Viewer

grid = np.load("volcano.npz")
points, cells, stress = grid["points"], grid["cells"], grid["stress"]   # (n, 3), (m, 4), (m,)

half = points[cells].mean(axis=1)[:, 1] > 10
cells, stress = cells[half], stress[half]

# a side of only one tetrahedron is outside
sides = cells[:, [[0, 1, 2], [0, 1, 3], [0, 2, 3], [1, 2, 3]]].reshape(-1, 3)
_, first, count = np.unique(np.sort(sides, axis=1), axis=0, return_index=True, return_counts=True)
outer = first[count == 1]

v = Viewer()
v.add_mesh("grid", points[sides[outer]].reshape(-1, 3), np.arange(3 * len(outer)).reshape(-1, 3),
           face_values=stress[outer // 4], cmap="Spectral_r", edges=True)
v.show()
```
