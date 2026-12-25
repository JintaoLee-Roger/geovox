# Channels, a color for each

Six channels, numbered in a label volume, as bodies in folded and faulted layers. Synthetic data.

```{raw} html
<img class="gv-picture" src="../gallery-files/channels.webp" width="767" height="760" alt="Channels, a color for each">
```

```python
import numpy as np
from geovox import Viewer, tools

seismic, channels = np.load("seismic.npy"), np.load("channels.npy")   # 0: none, 1 ... 6
colors = ["#e6194b", "#ffa500", "#00b4d8", "#2ca02c", "#9b5de5", "#ffd60a"]

v = Viewer()
v.add_volume(seismic, "seismic", cmap="gray")
for number, color in enumerate(colors, 1):
    body = tools.isosurface(channels == number, 0.5, margin=0, color=color)
    v.add_mesh(f"channel-{number}", **body)
v.show()
```
