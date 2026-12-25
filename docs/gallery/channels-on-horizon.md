# Channels on a horizon

A folded and faulted layer colored by amplitude, with the two channels in it drawn on top as a second layer of the same surface.

```{raw} html
<img class="gv-picture" src="../gallery-files/channels-on-horizon.webp" width="767" height="760" alt="Channels on a horizon">
```

```python
import numpy as np
from geovox import Viewer, colormaps, tools

seismic, channels = np.load("seismic.npy"), np.load("channels.npy")   # 0: none, 1 ... 6
depth = np.load("horizon.npy")   # at each x, y

v = Viewer()
v.add_volume(seismic, "seismic", cmap="gray")
layer = tools.horizon(depth, volume=seismic, cmap="gray")
v.add_mesh("layer", **layer)

number = tools.sample_volume(channels, layer["vertices"], "nearest")
colors = colormaps.discrete([0, 2, 3], ["black", "#ffa500", "#00b4d8"])
v.add_mesh_layer("layer", "channels", number, cmap=colormaps.with_alpha(colors, 0.75, hide="min"), clim=(0, 3))
v.show()
```
