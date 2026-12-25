# Several slices in one direction

Give a list of positions. Each slice moves on its own.

```{raw} html
<img class="gv-picture" src="../gallery-files/several-slices.webp" width="614" height="760" alt="Several slices in one direction">
```

```python
import numpy as np
from geovox import Viewer

seismic = np.load("seismic.npy")

v = Viewer()
v.add_volume(seismic, "seismic", cmap="Petrel", pos=dict(x=[20, 75, 130, 185], z=[239]))
v.show()
```
