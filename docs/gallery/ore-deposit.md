# Ore deposit

Terrain, the veins, a block model above the cutoff grade, and drill holes that get thicker where the ore is rich.

```{raw} html
<img class="gv-picture" src="../gallery-files/ore-deposit.webp" width="1000" height="571" alt="Ore deposit">
```

```python
import numpy as np
from geovox import Viewer, tools

grade = np.load("grade.npy")        # g/t in blocks (ni, nj, nk) of 2 samples
ground = np.load("ground.npy")      # depth at each x, y
holes = np.load("holes.npz")        # path (h, n, 3) and assay (h, n) of the drill holes

cube = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0], [0, 0, 1], [1, 0, 1], [0, 1, 1], [1, 1, 1]])
sides = [[0, 2, 6, 4], [1, 3, 7, 5], [0, 1, 5, 4], [2, 3, 7, 6], [0, 1, 3, 2], [4, 5, 7, 6]]
blocks = np.argwhere(grade > 1.5)
quads = 2.0 * (blocks[:, None] + cube)[:, sides].reshape(-1, 4, 3)
faces = (np.arange(len(quads))[:, None] * 4 + [0, 1, 2, 0, 2, 3]).reshape(-1, 3)

ore = dict(cmap="YlOrRd", clim=(0.5, 7))
v = Viewer()
v.add_mesh("ground", **tools.horizon(ground, color="#a9b388"), opacity=0.6)
v.add_mesh("blocks", quads.reshape(-1, 3), faces, face_values=np.repeat(grade[grade > 1.5], 12), **ore)
for i, (path, assay) in enumerate(zip(holes["path"], holes["assay"])):
    v.add_mesh(f"hole-{i}", **tools.tube(path, 0.4, color="#5b6472"))
    v.add_mesh(f"assay-{i}", **tools.tube(path, 0.28 * assay, values=assay, **ore))
v.show()
```
