# A figure for a paper

Axes, numbers and the colorbar are lines and text, sharp at any size and editable; the 3D scene is an image 2560 pixels long.

```{raw} html
<img class="gv-picture" src="../gallery-files/paper-figure.webp" width="1000" height="742" alt="A figure for a paper"><p><a href="../gallery-files/paper-figure.pdf">Open the PDF</a> (2.9 MB)</p>
```

```python
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
from geovox import Viewer, tools

if not Path("f3.npz").exists():   # 12 MB
    urlretrieve("https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/f3.npz", "f3.npz")
data = np.load("f3.npz")
path, velocity = data["wells"][0], data["velocity"][0]   # (n, 3) and (n,)

v = Viewer(axes=True, colorbar="well", axis_scales=(1, 1, 1.13), camera=dict(azimuth=-215, elevation=24), coordinates=[
    dict(name="Inline", step=3), dict(name="Crossline", step=3), dict(name="Sample", step=2)])
v.add_volume(data["seismic"], "F3 seismic", cmap="gray", clim=(26, 204), pos=dict(x=195, y=8, z=179))
v.add_mesh("salt", **tools.isosurface(data["salt"], 128, color="cyan"))
v.add_mesh("well", **tools.tube(path, 2, values=velocity, cmap="jet"), name="Velocity")
v.save_pdf("figure.pdf", pixels=2560)
```

Data: [f3.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/f3.npz), from the [F3 demo](https://terranubis.com/datainfo/F3-Demo-2023) of dGB Earth Sciences, [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/).
