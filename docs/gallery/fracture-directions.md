# Directions of fractures

300 fractures at each site on a fold (synthetic). A flower reaches far where many of their normals point: one set follows the crest as it bends, and near the fault (yellow) another one comes in. The color is the direction itself.

```{raw} html
<img class="gv-picture" src="../gallery-files/fracture-directions.webp" width="995" height="760" alt="Directions of fractures">
```

```python
import numpy as np
from geovox import Viewer, tools

data = np.load("fractures.npz")
sites, normals = data["sites"], data["normals"]             # (n, 3) and (n, 300, 3)

u, w = np.meshgrid(np.linspace(0, np.pi, 37), np.linspace(0, 2 * np.pi, 73), indexing="ij")
ball = np.stack([np.sin(u) * np.cos(w), np.sin(u) * np.sin(w), np.cos(u)], -1).reshape(-1, 3)
i = (np.arange(36)[:, None] * 73 + np.arange(72)).ravel()
faces = np.concatenate([np.c_[i, i + 73, i + 1], np.c_[i + 1, i + 73, i + 74]])

# how many normals point each way: the radius of the flower
density = np.exp(9 * ((normals @ ball.T) ** 2 - 1)).mean(axis=1)
radius = 15 * density / density.max(axis=1, keepdims=True)
points = sites[:, None] + radius[..., None] * ball
faces = faces + len(ball) * np.arange(len(sites))[:, None, None]

v = Viewer()
v.add_mesh("directions", points.reshape(-1, 3), faces.reshape(-1, 3),
           colors=np.tile(np.abs(ball) ** 0.6, (len(sites), 1)))
v.add_mesh("layer", **tools.horizon(data["layer"], color="#8f959c"))
v.add_lines("fault", data["fault"], color="#ffd23f", width=6)
v.show()
```
