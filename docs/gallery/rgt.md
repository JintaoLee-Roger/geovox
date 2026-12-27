# Relative geologic time

A continuous volume as a see-through layer over the seismic. `excpt=None` hides no value.

```{raw} html
<img class="gv-picture" src="../gallery-files/rgt.webp" width="864" height="760" alt="Relative geologic time">
```

```python
import numpy as np
from geovox import Viewer

seismic, rgt = np.load("seismic.npy"), np.load("rgt.npy")

v = Viewer()
v.add_volume(seismic, "seismic", cmap="gray")
v.add_mask(rgt, "RGT", cmap="jet", alpha=0.45, excpt=None, interp="linear")
v.show()
```
