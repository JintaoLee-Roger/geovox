# Flow on a surface

Oil rises along the top of a layer (synthetic) until it is caught in a high. The lines cover the whole surface: noise, smeared along the flow (line integral convolution). Each color is the area that feeds one trap.

```{raw} html
<img class="gv-picture" src="../gallery-files/flow-on-a-surface.webp" width="1000" height="702" alt="Flow on a surface">
```

```python
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
from scipy.ndimage import map_coordinates
from geovox import Viewer, tools

if not Path("traps.npz").exists():   # 0.2 MB
    urlretrieve("https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/traps.npz", "traps.npz")
data = np.load("traps.npz")
depth, trap = data["depth"], data["trap"]                   # (nx, ny): depth, and the trap each place feeds
nx, ny = depth.shape
at = lambda field, p: map_coordinates(field, p, order=1, mode="nearest")
up = np.stack(np.gradient(-depth))
up /= np.maximum(np.hypot(*up), 1e-6)

# the picture has 5 x 5 points per sample; each is the mean of the noise along its way
start = np.stack(np.meshgrid(np.arange(0, nx - 1, 0.2), np.arange(0, ny - 1, 0.2), indexing="ij"))
noise = np.random.default_rng(12).random(start.shape[1:])
lines = noise.copy()
for sign in (1, -1):
    p = start.copy()
    for _ in range(28):
        p += sign * 0.2 * np.stack([at(axis, p) for axis in up])
        lines += at(noise, p * 5)
lines = (lines - lines.mean()) / lines.std()

areas = data["colors"][trap][start[0].round().astype(int), start[1].round().astype(int)]
picture = areas * (0.8 + 0.22 * lines.clip(-2, 1.4))[..., None]

surface = tools.horizon(depth)
v = Viewer(camera=dict(azimuth=-58, elevation=48))
v.add_mesh("top", surface["vertices"], surface["faces"], texture=(picture.clip(0, 1) * 255).astype(np.uint8),
           uv=surface["vertices"][:, [1, 0]] / [ny - 1, nx - 1])
v.show()
```

Data: [traps.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/traps.npz), computed for this example.
