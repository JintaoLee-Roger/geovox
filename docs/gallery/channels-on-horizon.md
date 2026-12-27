# Channels on a horizon

A folded and faulted layer colored by amplitude, with the two channels in it drawn on top as a second layer of the same surface.

```{raw} html
<img class="gv-picture" src="../gallery-files/channels-on-horizon.webp" width="767" height="760" alt="Channels on a horizon">
```

```python
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
from geovox import Viewer, colormaps, tools

if not Path("channels.npz").exists():   # 12 MB
    urlretrieve("https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/channels.npz", "channels.npz")
data = np.load("channels.npz")
seismic, channels = data["seismic"], data["channels"]   # 0: none, then a number for each
depth = data["horizon"]   # at each x, y

v = Viewer(camera=dict(azimuth=-50, elevation=34))
v.add_volume(seismic, "seismic", cmap="gray", clim=(49, 207), pos=dict(x=0, y=255, z=205))
layer = tools.horizon(depth, volume=seismic, cmap="gray", clim=(49, 207))
v.add_mesh("layer", **layer)

number = tools.sample_volume(channels, layer["vertices"], "nearest")
colors = colormaps.discrete([0, 3, 7], ["black", "#ffa500", "#00b4d8"])
v.add_mesh_layer("layer", "channels", number, cmap=colormaps.with_alpha(colors, 0.75, hide="min"), clim=(0, 7))
v.show()
```

Data: [channels.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/channels.npz), made from [cigChannel](https://doi.org/10.5281/zenodo.10791151) (Wang, Wu and Zhang, 2024), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
