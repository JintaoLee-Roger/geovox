# Faults, a color for each

Two faults numbered 1 and 2 in one label volume. `classes` puts their names on the colorbar. Synthetic data.

```{raw} html
<img class="gv-picture" src="../gallery-files/faults.webp" width="920" height="760" alt="Faults, a color for each">
```

```python
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
from geovox import Viewer, colormaps

if not Path("channels.npz").exists():   # 12 MB
    urlretrieve("https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/channels.npz", "channels.npz")
data = np.load("channels.npz")
seismic, faults = data["seismic"], data["faults"]   # 0: no fault

v = Viewer(camera=dict(azimuth=-52, elevation=26))
v.add_volume(seismic, "seismic", cmap="gray", clim=(49, 207), pos=dict(x=40, y=215, z=150))
v.add_mask(faults, "faults", cmap=colormaps.discrete([0, 1, 2], ["black", "red", "deepskyblue"]),
           clim=(0, 2), classes={1: "Fault 1", 2: "Fault 2"}, alpha=1, interp="nearest")
v.show()
```

Data: [channels.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/channels.npz), made from [cigChannel](https://doi.org/10.5281/zenodo.10791151) (Wang, Wu and Zhang, 2024), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
