# Stress around a tunnel

A tensor at every place, drawn as an ellipsoid: its axes are the directions and sizes of the three principal stresses. Beside the tunnel the rock carries more than twice the overburden; above and below it the load is taken away, and far from it the stress is as it was before.

```{raw} html
<img class="gv-picture" src="../gallery-files/stress-tensors.webp" width="775" height="760" alt="Stress around a tunnel">
```

```python
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
from geovox import Viewer

if not Path("tunnel.npz").exists():   # 15 KB
    urlretrieve("https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/tunnel.npz", "tunnel.npz")
data = np.load("tunnel.npz")
centers, stress = data["centers"], data["stress"]           # (n, 3) and (n, 3, 3), in MPa
size, axes = np.linalg.eigh(stress)

# a ball: points and triangles
u, w = np.meshgrid(np.linspace(0, np.pi, 17), np.linspace(0, 2 * np.pi, 33), indexing="ij")
ball = np.stack([np.sin(u) * np.cos(w), np.sin(u) * np.sin(w), np.cos(u)], -1).reshape(-1, 3)
i = (np.arange(16)[:, None] * 33 + np.arange(32)).ravel()
faces = np.concatenate([np.c_[i, i + 33, i + 1], np.c_[i + 1, i + 33, i + 34]])

# all ellipsoids as one mesh
points = centers[:, None] + np.einsum("gij,gj,nj->gni", axes, 0.031 * size, ball)
faces = faces + len(ball) * np.arange(len(centers))[:, None, None]

v = Viewer(camera=dict(azimuth=-66, elevation=14))
v.add_mesh("stress", points.reshape(-1, 3), faces.reshape(-1, 3),
           values=np.repeat(size[:, 2] / 30, len(ball)), cmap="turbo", clim=(0.6, 2.4))
v.add_mesh("tunnel", data["wall"], data["wall_faces"], color="#b9bcc2")
v.show()
```

Data: [tunnel.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/tunnel.npz), computed for this example.
