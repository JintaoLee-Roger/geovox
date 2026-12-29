# Water on its way to a well

What geovox has no function for, a script of your own can draw with [three.js](https://threejs.org), the library underneath. Here 3,000 drops move with the groundwater, pass around two clay lenses and speed up toward the well. The script gets NumPy arrays as they are; the clay and the well next to it are ordinary geovox objects.

```{raw} html
<div class="gv-stage"><button type="button" onclick="this.outerHTML='<iframe src=&quot;../gallery-files/moving-water.html&quot; title=&quot;Water on its way to a well&quot;></iframe>'"><img src="../gallery-files/moving-water.webp" width="1000" height="686" alt="Water on its way to a well"><span>Open in 3D (2.6 MB)</span></button></div>
```

```python
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
from scipy.ndimage import map_coordinates
from geovox import Viewer, tools

if not Path("flow.npz").exists():   # 2 MB
    urlretrieve("https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/flow.npz", "flow.npz")
data = np.load("flow.npz")
velocity = data["velocity"].astype("float32")  # (3, nx, ny, nz)

# where a drop is after each step of time, for 500 places to start from
points = np.random.default_rng(1).uniform([1, 2, 2], [40, 78, 42], (500, 3))
paths = [points]
for _ in range(300):
    x, y, z = points = paths[-1].T
    flow = np.stack([map_coordinates(axis, points, order=1, mode="nearest") for axis in velocity], axis=1)
    flow[np.hypot(x - 88, y - 40) < 2.5] = 0        # it has reached the well
    paths.append(paths[-1] + 3 * flow)
paths = np.stack(paths, axis=1).astype("float32")   # (500, 301, 3)

drops = """
export default function ({ THREE, group, data, animate }) {
  const [lines, steps] = data.paths.shape, count = 6 * lines;       // six drops on each line
  const drops = new THREE.InstancedMesh(new THREE.SphereGeometry(0.36, 10, 8),
    new THREE.MeshStandardMaterial({ roughness: 0.25 }), count);
  const sun = new THREE.DirectionalLight("white", 3);
  sun.position.set(-1, -1, -2);                                     // z points down
  drops.frustumCulled = false;                                      // they move: always draw them
  group.add(drops, sun, new THREE.AmbientLight("white", 1.5));

  const drop = new THREE.Object3D(), next = new THREE.Vector3(), color = new THREE.Color();
  let now = 0, last = 0;
  animate((seconds) => {
    now += (seconds - last) * data.speed;                            // goes on from here when the speed changes
    last = seconds;
    for (let i = 0; i < count; i++) {
      const time = (now + (i / count) * steps) % (steps - 1);
      const at = 3 * ((i % lines) * steps + Math.floor(time));
      drop.position.fromArray(data.paths, at);
      next.fromArray(data.paths, at + 3);
      const way = next.distanceTo(drop.position);                   // in one step: how fast it is
      drop.lookAt(next);
      drop.position.lerp(next, time % 1);
      drop.scale.set(1, 1, 1 + 4 * way).multiplyScalar(way > 0 ? 1 : 0);  // not those in the well
      drop.updateMatrix();
      drops.setMatrixAt(i, drop.matrix);
      drops.setColorAt(i, color.setHSL(0.6 - 0.6 * Math.min(way, 1), 0.9, 0.5));
    }
    drops.instanceMatrix.needsUpdate = drops.instanceColor.needsUpdate = true;
  });
  return { update() {} };                                            // every frame reads data anyway
}
"""

v = Viewer(camera=dict(azimuth=-64, elevation=24))
v.add_mesh("clay", **tools.isosurface(data["clay"].astype("float32"), 0, color="#8d6e63"))
v.add_mesh("well", **tools.tube([[88, 40, -8], [88, 40, 36]], 0.9, color="#e8e8e8"))
v.add_custom("drops", drops, dict(paths=paths, speed=12))
v.show()
```

`await v.dataset().update_custom("drops", dict(speed=30))` makes them faster while the page is open: they go on from where they are, and the paths are not sent again. How such a script is written: [Your own three.js objects](../custom.md).

Data: [flow.npz](https://github.com/JintaoLee-Roger/geovox-data/releases/download/v1/flow.npz), computed for this example.
