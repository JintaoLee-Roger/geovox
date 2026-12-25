# RGT contours without extracting them

The usual way is to extract the contours and write them into another volume. Here the RGT volume stays as it is: the colormap is transparent except for thin lines, so the contours follow every slice you move to. More or fewer lines is one number. On horizontal slices a line widens where the layers are flat.

```{raw} html
<img class="gv-picture" src="../gallery-files/rgt-contours.webp" width="871" height="760" alt="RGT contours without extracting them">
```

```python
import numpy as np
from geovox import Viewer, colormaps

seismic, rgt = np.load("seismic.npy"), np.load("rgt.npy")

v = Viewer()
v.add_volume(seismic, "seismic", cmap="gray")
v.add_mask(rgt, "RGT", cmap=colormaps.lines(24, width=1), alpha=1, excpt=None, interp="linear")
v.show()
```
