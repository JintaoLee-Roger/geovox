# Rock units, pulled apart

Folded and faulted units as closed bodies. Moving one only changes its vertices.

```{raw} html
<img class="gv-picture" src="../gallery-files/rock-units.webp" width="932" height="760" alt="Rock units, pulled apart">
```

```python
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
from geovox import Viewer

units = {"sandstone": "#e9c46a", "shale": "#6c8a6b", "limestone": "#8ecae6",
         "marl": "#b5838d", "dolomite": "#e07a3f", "basement": "#7d5a50"}

if not Path("rocks.npz").exists():   # 7.5 MB
    urlretrieve("https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/rocks.npz", "rocks.npz")
bodies = np.load("rocks.npz")   # vertices (n, 3) and faces (m, 3) of each, from any modeling program

v = Viewer(camera=dict(azimuth=-62, elevation=20))
for i, (name, color) in enumerate(units.items()):
    vertices, faces = bodies[name + "_vertices"], bodies[name + "_faces"]
    v.add_mesh(name, vertices + [0, 0, 15 * i], faces, color=color)
v.show()
```

Data: [rocks.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/rocks.npz), computed for this example.
