# Ore deposit

Terrain, the veins, a block model above the cutoff grade, and drill holes that get thicker where the ore is rich.

```{raw} html
<img class="gv-picture" src="../gallery-files/ore-deposit.webp" width="1000" height="571" alt="Ore deposit">
```

```python
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
from geovox import Viewer, tools

if not Path("ore.npz").exists():   # 0.6 MB
    urlretrieve("https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/ore.npz", "ore.npz")
data = np.load("ore.npz")
grade, ground = data["grade"], data["ground"]   # g/t in blocks (ni, nj, nk) of 2 samples; depth at each x, y

cube = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0], [0, 0, 1], [1, 0, 1], [0, 1, 1], [1, 1, 1]])
sides = [[0, 2, 6, 4], [1, 3, 7, 5], [0, 1, 5, 4], [2, 3, 7, 6], [0, 1, 3, 2], [4, 5, 7, 6]]
blocks = np.argwhere(grade > 1.5)
blocks = blocks[blocks[:, 1] > 30]              # only the back half, to see the drill holes in front
quads = 2.0 * (blocks[:, None] + cube)[:, sides].reshape(-1, 4, 3)
faces = (np.arange(len(quads))[:, None] * 4 + [0, 1, 2, 0, 2, 3]).reshape(-1, 3)

ore = dict(cmap="YlOrRd", clim=(0.5, 7))
v = Viewer(camera=dict(azimuth=-48, elevation=14))
v.add_mesh("ground", **tools.horizon(ground, color="#a9b388"), opacity=0.6)
veins = tools.isosurface(grade[:, :32], 1.2, color="#e9b44c")
veins["vertices"] = 2 * veins["vertices"] + 1   # from blocks to samples
v.add_mesh("veins", **veins, opacity=0.22)
v.add_mesh("blocks", quads.reshape(-1, 3), faces, face_values=np.repeat(grade[tuple(blocks.T)], 12), **ore)
for i, (path, assay) in enumerate(zip(data["path"], data["assay"])):   # (n, 3) and (n,) of each hole
    v.add_mesh(f"hole-{i}", **tools.tube(path, 0.4, color="#5b6472"))
    v.add_mesh(f"assay-{i}", **tools.tube(path, 0.28 * assay, values=assay, **ore))
v.show()
```

Data: [ore.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/ore.npz), computed for this example.
