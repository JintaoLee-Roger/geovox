# Faults, a color for each

Three faults numbered 1, 2 and 3 in one label volume. `classes` puts their names on the colorbar. Synthetic data.

```{raw} html
<img class="gv-picture" src="../gallery-files/faults.webp" width="972" height="760" alt="Faults, a color for each">
```

```python
import numpy as np
from geovox import Viewer, colormaps

seismic, faults = np.load("seismic.npy"), np.load("faults.npy")   # 0: no fault

v = Viewer()
v.add_volume(seismic, "seismic", cmap="gray")
v.add_mask(faults, "faults", cmap=colormaps.discrete([0, 1, 2, 3], ["black", "red", "lime", "deepskyblue"]),
           clim=(0, 3), classes={1: "Fault 1", 2: "Fault 2", 3: "Fault 3"}, alpha=1, interp="nearest")
v.show()
```
