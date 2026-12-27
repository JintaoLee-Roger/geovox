# A simulation, live

Salt rises through heavier rock. After every step the new surface replaces the old one in the open page, with another number of triangles each time. You can turn the scene while it runs.

The class is a small simulation, to have something that changes. The part for geovox is below it.

```{raw} html
<video class="gv-picture" src="../gallery-files/live-mesh.mp4" poster="../gallery-files/live-mesh.webp" preload="none" controls muted loop playsinline></video>
```

```python
import asyncio

import numpy as np
from scipy.ndimage import gaussian_filter, map_coordinates
from skimage.measure import marching_cubes
from geovox import Viewer


class Salt:
    """Light salt under heavier rock: slow viscous flow, solved with Fourier series. salt: 0 ... 1"""

    def __init__(self, n=128, depth=56):
        self.grid = np.meshgrid(np.arange(n), np.arange(n), np.arange(depth), indexing="ij")
        bumps = gaussian_filter(np.random.default_rng(11).normal(size=(n, n)), 7, mode="wrap")
        top = depth - 12 - 1.6 * bumps / bumps.std()
        self.salt = np.clip((self.grid[2] - top[..., None]) / 1.5 + 0.5, 0, 1)
        self.amount = self.salt.sum()
        k = 2 * np.pi * np.fft.fftfreq(n)
        self.k = k[:, None, None], k[None, :, None], 2 * np.pi * np.fft.rfftfreq(2 * depth)
        self.k2 = sum(a ** 2 for a in self.k)
        self.k2[0, 0, 0] = 1

    def step(self):
        n, _, depth = self.salt.shape
        kx, ky, kz = self.k
        light = self.salt.mean((0, 1)) - self.salt
        f = np.fft.rfftn(np.concatenate([light, -light[..., ::-1]], -1)) / self.k2 ** 2
        velocity = [np.fft.irfftn(q, (n, n, 2 * depth), (0, 1, 2))[..., :depth]
                    for q in (-f * kx * kz, -f * ky * kz, f * (kx ** 2 + ky ** 2))]
        dt = 0.8 / max(np.abs(q).max() for q in velocity)
        x, y, z = (g - dt * q for g, q in zip(self.grid, velocity))   # where each sample comes from
        wide = np.pad(self.salt, ((4, 4), (4, 4), (0, 0)), "wrap")
        salt = map_coordinates(wide, [x % n + 4, y % n + 4, z.clip(0, depth - 1)], order=2, mode="nearest")
        edge = (salt > 0) & (salt < 1)      # keep the boundary sharp and the amount of salt
        self.salt = np.clip(0.5 + (salt - 0.5 + (self.amount - salt.sum()) / edge.sum()) * 1.03, 0, 1)


def surface(salt):
    vertices, faces, *_ = marching_cubes(np.pad(gaussian_filter(salt, 0.6)[..., :-1], 1), 0.5)
    return vertices - 1, faces


model = Salt()
vertices, faces = surface(model.salt)

v = Viewer(camera=dict(azimuth=-55, elevation=24))
v.add_mesh("salt", vertices, faces, values=vertices[:, 2], cmap="YlOrRd", clim=(-8, 56))
v.show(block=False)


async def run():
    for _ in range(240):
        model.step()
        vertices, faces = surface(model.salt)
        await v.dataset().update_arrays("salt", positions=vertices, faces=faces, values=vertices[:, 2])

asyncio.run(run())
input("Done. Enter ends it.")
```
