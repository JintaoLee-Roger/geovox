# Two attributes, one color

Intercept and gradient of the amplitudes with offset (synthetic). Rock and brine follow a trend and stay gray; gas leaves it and stands out in orange and blue. The colorbar has two sides: it is the crossplot on the right.

```{raw} html
<img class="gv-picture" src="../gallery-files/crossplot.webp" width="1000" height="591" alt="Two attributes, one color">
```

```python
import numpy as np
from geovox import Viewer

data = np.load("avo.npz")
a, b = data["intercept"], data["gradient"]          # two volumes of the same shape

# a color for each pair of values, 256 x 256
x, y = np.meshgrid(*[np.linspace(-1.6, 1.6, 256)] * 2, indexing="ij")
trend = np.array([0.85, 1]) / np.hypot(0.85, 1)
off, along = x * trend[0] + y * trend[1], x * trend[1] - y * trend[0]
gray = np.clip(0.62 - 0.38 * along, 0.1, 1)[..., None]
color = np.where(off[..., None] < 0, [0.98, 0.55, 0.05], [0.05, 0.45, 0.95])
share = np.clip((np.abs(off) - 0.16) / 0.4, 0, 1)[..., None]
table = (((1 - share) * gray + share * color) * 255).astype(np.uint8)

index = lambda values: np.clip((values + 1.6) / 3.2 * 255, 0, 255).astype(np.uint8)
v = Viewer()
v.add_volume(table[index(a), index(b)], "colors", pos={"x": 40, "y": 215, "z": 104})   # (nx, ny, nz, 3)
v.show()
```
