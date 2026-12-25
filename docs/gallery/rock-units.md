# Rock units, pulled apart

Folded and faulted units as closed bodies. Moving one only changes its vertices.

```{raw} html
<img class="gv-picture" src="../gallery-files/rock-units.webp" width="932" height="760" alt="Rock units, pulled apart">
```

```python
import numpy as np
from geovox import Viewer

units = {"sandstone": "#e9c46a", "shale": "#6c8a6b", "limestone": "#8ecae6",
         "marl": "#b5838d", "dolomite": "#e07a3f", "basement": "#7d5a50"}

v = Viewer()
for i, (name, color) in enumerate(units.items()):
    body = np.load(f"{name}.npz")   # vertices (n, 3), faces (m, 3), from any modeling program
    v.add_mesh(name, body["vertices"] + [0, 0, 15 * i], body["faces"], color=color)
v.show()
```
