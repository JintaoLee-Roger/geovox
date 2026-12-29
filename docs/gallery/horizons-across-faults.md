# Following horizons across faults

Many lines of equal geologic age (RGT), each in a color of its own. With a rainbow colormap neighboring lines look the same, and behind a fault it is hard to say which line goes on. Here two neighbors never look alike, so each line can be picked up again on the other side.

```{raw} html
<img class="gv-picture" src="../gallery-files/horizons-across-faults.webp" width="824" height="760" alt="Following horizons across faults">
```

```python
import matplotlib.pyplot as plt
import numpy as np
from geovox import Viewer, colormaps

seismic, rgt = np.load("seismic.npy"), np.load("rgt.npy")

n = 60   # lines
colors = plt.get_cmap("hsv")(np.arange(n + 2) * 0.618 % 1)   # far from one line to the next

v = Viewer()
v.add_volume(seismic, "seismic", cmap="gray")
v.add_mask(rgt, "RGT", cmap=colormaps.lines(n, colors), alpha=1, excpt=None, interp="linear",
           encoding="f2")   # 16 bits: smooth lines, 8 bits have steps
v.show()
```

The lines are a colormap that is transparent in between, so nothing is computed from the RGT volume and every slice has them.

- **Colors:** any list of colors, for random ones `np.random.default_rng(0).random((n + 2, 3))`.
- **Number of lines:** `n`, up to about 80: a colormap has 256 levels, and there must be some left between the lines.
- **Thickness:** a line is one level, 1/256 of the color range. A smaller range, `clim=(200, 400)`, gives thinner lines, and `n` of them within it. A level smaller than the change of RGT from one sample to the next, or than the precision of the values, breaks the lines.

For lines of one color that are equally thin everywhere: [RGT contours](rgt-contours.md).
