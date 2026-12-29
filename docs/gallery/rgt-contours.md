# RGT contours without extracting them

Colors show the age, lines the places of equal age. The usual way to get such lines is to extract them and write them into another volume. Here the RGT volume stays as it is: the lines are drawn while a slice is shown, so they follow every slice you move to and are equally thin everywhere. More or fewer lines is one number, `interval`.

```{raw} html
<img class="gv-picture" src="../gallery-files/rgt-contours.webp" width="871" height="760" alt="RGT contours without extracting them">
```

```python
import numpy as np
from geovox import Viewer

seismic, rgt = np.load("seismic.npy"), np.load("rgt.npy")

v = Viewer()
v.add_volume(seismic, "seismic", cmap="gray")
v.add_mask(rgt, "RGT", cmap="jet", alpha=0.35, excpt=None, interp="linear",
           contours=[dict(interval=0.4, color="black")])
v.show()
```

With `alpha=0` only the lines are left. For many lines, each in a color of its own: [Following horizons across faults](horizons-across-faults.md).
