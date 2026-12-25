# Earthquakes

A scene without a volume: 14,070 earthquakes at Kilauea, Hawaii, January to April 2018, colored by depth.

```{raw} html
<img class="gv-picture" src="../gallery-files/earthquakes.webp" width="845" height="760" alt="Earthquakes">
```

```python
import numpy as np
from geovox import Viewer

xyz = np.load("earthquakes.npy")   # east, north, depth in km

v = Viewer(axes=True)
v.add_points("quakes", xyz, values=xyz[:, 2], cmap="jet_r", size=3)
v.show()
```
