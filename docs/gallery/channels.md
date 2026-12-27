# Channels, a color for each

Channels, numbered in a label volume, as bodies in folded and faulted layers. Synthetic data.

```{raw} html
<img class="gv-picture" src="../gallery-files/channels.webp" width="767" height="760" alt="Channels, a color for each">
```

```python
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
from geovox import Viewer, tools

if not Path("channels.npz").exists():   # 12 MB
    urlretrieve("https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/channels.npz", "channels.npz")
data = np.load("channels.npz")
seismic, channels = data["seismic"], data["channels"]   # 0: none, then a number for each
colors = {2: "#e6194b", 3: "#ffa500", 7: "#00b4d8", 4: "#2ca02c", 5: "#9b5de5", 6: "#ffd60a"}

v = Viewer(camera=dict(azimuth=-50, elevation=34))
v.add_volume(seismic, "seismic", cmap="gray", clim=(49, 207), pos=dict(x=0, y=255, z=205))
for number, color in colors.items():
    body = tools.isosurface(channels == number, 0.5, margin=0, color=color)
    v.add_mesh(f"channel-{number}", **body)
v.show()
```

Data: [channels.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/channels.npz), made from [cigChannel](https://doi.org/10.5281/zenodo.10791151) (Wang, Wu and Zhang, 2024), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
