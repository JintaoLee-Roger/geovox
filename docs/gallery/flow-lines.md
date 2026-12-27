# Flow lines and arrows

Groundwater runs around two clay lenses to a well. SciPy solved the flow; the lines are tubes colored by speed, and an arrow is a tube that ends in a point.

```{raw} html
<img class="gv-picture" src="../gallery-files/flow-lines.webp" width="1000" height="611" alt="Flow lines and arrows">
```

```python
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
from scipy.ndimage import map_coordinates
from geovox import Viewer, tools

if not Path("flow.npz").exists():   # 2 MB
    urlretrieve("https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/flow.npz", "flow.npz")
data = np.load("flow.npz")
velocity = data["velocity"].astype("float32")  # (3, nx, ny, nz)
speed = np.linalg.norm(velocity, axis=0)
at = lambda field, points: map_coordinates(field, points.T, order=1, mode="nearest")

points = np.array([(1.0, y, z) for y in range(5, 75, 5) for z in range(5, 40, 6)])
path = [points]
for _ in range(400):                           # half a sample along the flow
    flow = np.stack([at(axis, path[-1]) for axis in velocity], axis=1)
    path.append(path[-1] + 0.5 * flow / np.maximum(np.linalg.norm(flow, axis=1, keepdims=True), 1e-9))

style = dict(cmap="turbo", clim=(0, np.percentile(speed, 98)))
v = Viewer(camera=dict(azimuth=-64, elevation=24))
v.add_mesh("clay", **tools.isosurface(data["clay"].astype("float32"), 0, color="#8d6e63"))
for i, line in enumerate(np.stack(path, axis=1)):
    v.add_mesh(f"line-{i}", **tools.tube(line, 0.2, values=at(speed, line), sides=10, **style))
    for k in (20, 70, 120):
        way = line[k + 1] - line[k]
        tip = line[k] + np.outer([0, 0.04, 5], way)
        v.add_mesh(f"arrow-{i}-{k}", **tools.tube(tip, [0, 0.75, 0], values=np.repeat(at(speed, tip[:1]), 3), **style))
v.add_mesh("well", **tools.tube([[88, 40, -8], [88, 40, 36]], 0.9, color="#e8e8e8"))
v.show()
```

Data: [flow.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/flow.npz), computed for this example.
