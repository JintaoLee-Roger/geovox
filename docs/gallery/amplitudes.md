# Strong amplitudes

Volume rendering of the strongest positive and negative amplitudes of the CO2 survey.

```{raw} html
<img class="gv-picture" src="../gallery-files/amplitudes.webp" width="647" height="760" alt="Strong amplitudes">
```

```python
import numpy as np
from geovox import Viewer

seismic = np.load("seismic.npy")
top = np.percentile(np.abs(seismic), 99.7)

v = Viewer(volume_rendering=dict(symmetric=True, opacity=[0.5, 1], density=0.12))
v.add_volume(seismic, "seismic", cmap="seismic", clim=(-top, top))
v.show()
```
