# Side by side

Every dataset has a view of its own, and all of them turn and move together: drag a slice in one, and it moves in the others. Here a seismic volume, the same with noise, its faults, and its relative geologic time. Synthetic data.

Each view is a scene of its own, with its own overlays and colors. Untick **Link cameras and slices** to look somewhere else in one of them.

```{raw} html
<video class="gv-picture" src="../gallery-files/side-by-side.mp4" poster="../gallery-files/side-by-side.webp" preload="none" controls muted loop playsinline></video>
```

```python
import numpy as np
from geovox import Viewer

seismic = np.load("seismic.npy")

volumes = {"Seismic": seismic, "With noise": np.load("noisy.npy"), "Faults": seismic, "Relative geologic time": seismic}
views = [Viewer().add_volume(volume, name, cmap="gray", clim=(-3, 3)) for name, volume in volumes.items()]
views[2].add_mask(np.load("faults.npy"), "faults", cmap="jet", alpha=1, interp="nearest")
views[3].add_mask(np.load("age.npy"), "age", cmap="jet", alpha=0.55)

views[0].compare_with(*views[1:], grid=(2, 2)).show()
```

To see small differences between two of them, change to **Single** or **Swipe** at the top: [Blink comparison](blink-comparison.md), [Swipe](swipe.md).
