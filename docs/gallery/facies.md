# Facies with a colorbar of classes

A discrete overlay: one color for each class, and the class names on the colorbar. Six facies of the Parihaka survey, New Zealand.

```{raw} html
<img class="gv-picture" src="../gallery-files/facies.webp" width="934" height="760" alt="Facies with a colorbar of classes">
```

```python
import numpy as np
from geovox import Viewer, colormaps

seismic = np.load("seismic.npy", mmap_mode="r")
facies = np.load("facies.npy", mmap_mode="r")   # 1 ... 6
names = ["Basement", "Slope mudstone A", "Mass transport", "Slope mudstone B", "Slope valley", "Submarine canyon"]
colors = ["#4b5d9a", "#f4d35e", "#d1495b", "#66a182", "#9b5de5", "#00798c"]

v = Viewer(colorbar="facies")
v.add_volume(seismic, "seismic", cmap="gray")
v.add_mask(facies, "facies", cmap=colormaps.discrete(range(1, 7), colors), clim=(1, 6),
           classes=dict(zip(range(1, 7), names)), alpha=0.6, excpt=None, interp="nearest")
v.show()
```
