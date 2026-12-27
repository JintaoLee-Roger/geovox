# One cloud, several attributes

200,000 microseismic events along a well (made up). Each has a stage, a time and a magnitude. They are sent once; after that the page can color them by another attribute, or show only a range of one, by changing a few numbers. So a filter can run like a film: here the cloud grows hour by hour.

```{raw} html
<video class="gv-picture" src="../gallery-files/microseismic.mp4" poster="../gallery-files/microseismic.webp" preload="none" controls muted loop playsinline></video>
```

```python
import asyncio

import numpy as np
from geovox import Viewer, tools

# eight stages along a well: events spread from it along the fractures, farther with time
rng = np.random.default_rng(7)
stage = np.repeat(np.arange(8), 25_000)
hour = rng.uniform(0, 3, stage.size)          # since the start of the stage
along, across, up = rng.normal(size=(3, stage.size)) * [[75], [7], [24]] * np.sqrt(hour / 3)
xyz = np.stack([120 + 90 * stage + across + 0.35 * along, 250 + along, 190 + up - 12 * np.sqrt(hour)], axis=1)
magnitude = rng.exponential(0.3, stage.size) - 2

v = Viewer(camera=dict(azimuth=-60, elevation=26))
v.add_mesh("well", **tools.tube([[0, 250, -60], [0, 250, 120], [20, 250, 170], [70, 250, 190], [800, 250, 190]], 4, color="#8a93a3"))
v.add_points("events", xyz, size=2.5, cmap="turbo", color_by="stage",
             attributes=dict(stage=stage, hour=3 * stage + hour, magnitude=magnitude))
v.show(block=False)


async def run():
    async def events(pause=2, **style):
        await v.dataset().update_scene(objects=[dict(id="events", **style)])
        await asyncio.sleep(pause)

    await events()
    await events(color_by="magnitude", cmap="plasma", clim=[-2, -0.8])
    await events(filter=dict(magnitude=[-1.2, None]))
    await events(color_by="hour", cmap="turbo", filter=dict(hour=[None, 0]))
    for end in np.arange(0, 24.1, 0.25):
        await events(0.05, filter=dict(hour=[None, float(end)]))

asyncio.run(run())
input("Done. Enter ends it.")
```

In the page, the same choices are under **Settings → Geometry**: the attribute for the colors, and limits for each attribute.
