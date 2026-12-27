# Depth contours over amplitude

One surface, two things at once: the color is the amplitude, which shows the channels, and the lines are the depth, which shows the folds and faults. The lines are drawn by the graphics card, so another interval or color is a small change to the open page, and nothing is computed or sent again. Synthetic data.

```{raw} html
<img class="gv-picture" src="../gallery-files/depth-contours.webp" width="734" height="760" alt="Depth contours over amplitude">
```

```python
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
from geovox import Viewer, tools

if not Path("channels.npz").exists():   # 12 MB
    urlretrieve("https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/channels.npz", "channels.npz")
data = np.load("channels.npz")
seismic, depth = data["seismic"], data["horizon"]   # depth at each x, y

v = Viewer(camera=dict(azimuth=-50, elevation=52))
v.add_volume(seismic, "seismic", cmap="gray", clim=(49, 207), pos=dict(x=0, y=255, z=205))
v.add_mesh("layer", **tools.horizon(depth, volume=seismic, cmap="gray", clim=(85, 170)), contours=[
    dict(source="z", interval=5, color="gold"),
    dict(source="z", interval=25, color="orangered", width=2.5)])
v.show()
```

While it is open, change `show()` to `show(block=False)` and try, for example in Jupyter:

```python
await v.dataset().update_scene(objects=[dict(id="layer", contours=[dict(source="z", interval=2)])])
```

A contour can also follow the values or any attribute of a mesh, and on slices the values of a layer: [RGT contours](rgt-contours.md).

Data: [channels.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/channels.npz), made from [cigChannel](https://doi.org/10.5281/zenodo.10791151) (Wang, Wu and Zhang, 2024), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
