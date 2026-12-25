# A figure for a paper

Axes, numbers and the colorbar are lines and text, sharp at any size and editable; the 3D scene is an image 2560 pixels long.

```{raw} html
<img class="gv-picture" src="../gallery-files/paper-figure.webp" width="1000" height="709" alt="A figure for a paper"><p><a href="../gallery-files/paper-figure.pdf">Open the PDF</a> (3.0 MB)</p>
```

```python
import numpy as np
from geovox import Viewer, tools

seismic, salt = np.load("seismic.npy", mmap_mode="r"), np.load("salt.npy")
path, velocity = np.load("well_path.npy"), np.load("well_velocity.npy")

v = Viewer(axes=True, colorbar="well", coordinates=[
    dict(name="Inline", step=2), dict(name="Crossline", step=2), dict(name="Sample")])
v.add_volume(seismic, "F3 seismic", cmap="gray", clim=(-2, 1.5))
v.add_mesh("salt", **tools.isosurface(salt, 0.0, color="cyan"))
v.add_mesh("well", **tools.tube(path, 2, values=velocity, cmap="jet"))
v.save_pdf("figure.pdf", pixels=2560)
```
