# Fault surfaces

Faults of F3, Dutch North Sea, as one mesh of 1.8 million triangles colored by likelihood.

```{raw} html
<img class="gv-picture" src="../gallery-files/fault-surfaces.webp" width="782" height="760" alt="Fault surfaces">
```

```python
import numpy as np
from geovox import Viewer

seismic = np.load("seismic.npy", mmap_mode="r")
mesh = np.load("faults.npz")   # vertices (n, 3), faces (m, 3), likelihood (n,)

v = Viewer()
v.add_volume(seismic, "F3 seismic", cmap="gray")
v.add_mesh("faults", mesh["vertices"], mesh["faces"], values=mesh["likelihood"], cmap="jet")
v.show()
```
