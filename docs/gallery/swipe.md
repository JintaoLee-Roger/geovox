# Swipe

Two volumes in the same place: drag the divider. Both sides turn and move together. The same synthetic model with a high-frequency wavelet (left), and with a low-frequency wavelet and noise (right).

```{raw} html
<div class="gv-stage"><button type="button" onclick="this.outerHTML='<iframe src=&quot;../gallery-files/swipe.html&quot; title=&quot;Swipe&quot;></iframe>'"><img src="../gallery-files/swipe.webp" width="1000" height="643" alt="Swipe"><span>Open in 3D</span></button></div>
```

```python
import numpy as np
from geovox import Viewer

a, b = np.load("high.npy"), np.load("low.npy")

high = Viewer(title="High frequency").add_volume(a, "seismic", clim=(-2.5, 2.5))
low = Viewer(title="Low frequency + noise").add_volume(b, "seismic", clim=(-2.5, 2.5))
high.compare_with(low, mode="swipe").show()
```
