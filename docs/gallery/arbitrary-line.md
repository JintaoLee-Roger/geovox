# Arbitrary line

A vertical section along a line with corners, e.g. through several wells.

```{raw} html
<img class="gv-picture" src="../gallery-files/arbitrary-line.webp" width="648" height="760" alt="Arbitrary line">
```

```python
import numpy as np
from geovox import Viewer, tools

seismic = np.load("seismic.npy", mmap_mode="r")
clim = (-1, 1)

v = Viewer()
v.add_volume(seismic, "seismic", cmap="Petrel", clim=clim)
v.add_mesh("line", **tools.section(seismic, [[5, 5], [15, 30], [30, 20], [38, 38]], cmap="Petrel", clim=clim))
v.show()
```
