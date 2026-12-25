# Faults, a color for each direction

The same label volume with one colormap for each slice direction: red on x slices, green on y slices, blue on z slices.

```{raw} html
<img class="gv-picture" src="../gallery-files/faults-by-direction.webp" width="972" height="760" alt="Faults, a color for each direction">
```

```python
import numpy as np
from geovox import Viewer, colormaps

seismic, faults = np.load("seismic.npy"), np.load("faults.npy")   # 0: no fault

v = Viewer()
v.add_volume(seismic, "seismic", cmap="gray")
v.add_mask(faults, "faults", clim=(0, 1), alpha=1, interp="nearest", cmap=dict(
    x=colormaps.discrete([0, 1], ["black", "red"]),
    y=colormaps.discrete([0, 1], ["black", "lime"]),
    z=colormaps.discrete([0, 1], ["black", "deepskyblue"])))
v.show()
```
