# Blink comparison

Two volumes side by side turn together, and a slice dragged in one moves in the other. **Single** then shows one of them large, and **Previous** and **Next** (or `[` and `]`) swap the data in the same place: same camera, same slices. What is equal stands still, what differs blinks. Astronomers found Pluto this way, by switching between two photographs of the same sky.

Each view is a scene of its own: here the second also has a horizon. Synthetic data: a high-frequency wavelet, and a low-frequency one with noise.

```{raw} html
<video class="gv-picture" src="../gallery-files/blink-comparison.mp4" poster="../gallery-files/blink-comparison.webp" preload="none" controls muted loop playsinline></video>
```

```python
import numpy as np
from geovox import Viewer, tools

high, low = np.load("high.npy"), np.load("low.npy")

a, b = Viewer(), Viewer()
a.add_volume(high, "High frequency", cmap="gray", clim=(-2.5, 2.5))
b.add_volume(low, "Low frequency + noise", cmap="gray", clim=(-2.5, 2.5))
b.add_mesh("horizon", **tools.horizon(np.load("horizon.npy"), values="depth", cmap="jet"))
a.compare_with(b, grid=(1, 2))
a.show()
```
