# Blink comparison

Two volumes side by side turn together, and a slice dragged in one moves in the other. **Single** then shows one of them large, and **Previous** and **Next** (or `[` and `]`) swap the data in the same place: same camera, same slices. What is equal stands still, what differs blinks. Astronomers found Pluto this way, by switching between two photographs of the same sky.

Each view is a scene of its own: here the second also has a horizon. Synthetic data: a high-frequency wavelet, and a low-frequency one with noise.

```{raw} html
<video class="gv-picture" src="../gallery-files/blink-comparison.mp4" poster="../gallery-files/blink-comparison.webp" preload="none" controls muted loop playsinline></video>
```

```python
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
from geovox import Viewer, tools

for name in ("channels.npz", "channels-low.npz"):   # 12 MB each
    if not Path(name).exists():
        urlretrieve("https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/" + name, name)
data = np.load("channels.npz")
high, low = data["seismic"], np.load("channels-low.npz")["seismic"]

a, b = Viewer(), Viewer()
a.add_volume(high, "High frequency", cmap="gray", clim=(49, 207))
b.add_volume(low, "Low frequency + noise", cmap="gray", clim=(49, 207))
b.add_mesh("horizon", **tools.horizon(data["horizon"], values="depth", cmap="jet"))
a.compare_with(b, grid=(1, 2))
a.show()
```

Data: [channels.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/channels.npz) and [channels-low.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/channels-low.npz), made from [cigChannel](https://doi.org/10.5281/zenodo.10791151) (Wang, Wu and Zhang, 2024), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
