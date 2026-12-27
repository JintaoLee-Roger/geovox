# CO2 plume

The plume as a body between two horizons colored by depth.

```{raw} html
<img class="gv-picture" src="../gallery-files/co2.webp" width="648" height="760" alt="CO2 plume">
```

```python
import numpy as np
from geovox import Viewer, tools

seismic, plume = np.load("seismic.npy"), np.load("plume.npy")
horizon = np.load("horizon.npy")   # depth at each x, y

v = Viewer()
v.add_volume(seismic, "seismic", cmap="Petrel")
v.add_mesh("horizon", **tools.horizon(horizon, values="depth", cmap="viridis"))
v.add_mesh("co2", **tools.isosurface(plume, 0.5, margin=0, filter_sigma=1, color="orange"))
v.show()
```
