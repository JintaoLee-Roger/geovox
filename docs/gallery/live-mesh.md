# A simulation, live

Salt rises through heavier rock. After every step the new surface replaces the old one in the open page, with another number of triangles each time. You can turn the scene while it runs.

```{raw} html
<video class="gv-picture" src="../gallery-files/live-mesh.mp4" poster="../gallery-files/live-mesh.webp" preload="none" controls muted loop playsinline></video>
```

```python
import asyncio
from skimage.measure import marching_cubes
from geovox import Viewer
from simulation import Salt        # your own: step() goes on, salt is a 3D array from 0 to 1

def surface(salt):
    vertices, faces, *_ = marching_cubes(salt, 0.5)
    return vertices, faces

model = Salt()
vertices, faces = surface(model.salt)

v = Viewer()
v.add_mesh("salt", vertices, faces, values=vertices[:, 2], cmap="YlOrRd", clim=(0, model.salt.shape[2]))
v.show(block=False)

async def run():
    while True:
        model.step()
        vertices, faces = surface(model.salt)
        await v.dataset().update_arrays("salt", positions=vertices, faces=faces, values=vertices[:, 2])

asyncio.run(run())
```
