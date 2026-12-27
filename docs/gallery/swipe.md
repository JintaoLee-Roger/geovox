# Swipe

Two volumes in the same place: drag the divider. Both sides turn and move together. The same synthetic model with a high-frequency wavelet (left), and with a low-frequency wavelet and noise (right).

```{raw} html
<div class="gv-stage"><button type="button" onclick="this.outerHTML='<iframe src=&quot;../gallery-files/swipe.html&quot; title=&quot;Swipe&quot;></iframe>'"><img src="../gallery-files/swipe.webp" width="1000" height="643" alt="Swipe"><span>Open in 3D</span></button></div>
```

```python
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
from geovox import Viewer

for name in ("channels.npz", "channels-low.npz"):   # 12 MB each
    if not Path(name).exists():
        urlretrieve("https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/" + name, name)
a, b = np.load("channels.npz")["seismic"], np.load("channels-low.npz")["seismic"]

high = Viewer(camera=dict(azimuth=-50, elevation=34))
high.add_volume(a, "High frequency", clim=(49, 207), pos=dict(x=20, y=180, z=140))
low = Viewer(camera=dict(azimuth=-50, elevation=34))
low.add_volume(b, "Low frequency + noise", clim=(49, 207), pos=dict(x=20, y=180, z=140))
high.compare_with(low, mode="swipe").show()
```

Data: [channels.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/channels.npz) and [channels-low.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/channels-low.npz), made from [cigChannel](https://doi.org/10.5281/zenodo.10791151) (Wang, Wu and Zhang, 2024), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
