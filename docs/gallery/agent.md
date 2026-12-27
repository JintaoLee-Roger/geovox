# An agent and you in one scene

In geovox an agent is not a remote control for your window. It is a second user of the scene, with a seat of its own:

- **It looks around without disturbing you.** Every user has a camera and slices of their own. It can go through hundreds of slices while you go on working, and your view never moves by itself.
- **You see its results where you work.** Markers, surfaces and layers appear in the scene you have open, in 3D, next to your data. Nothing is restarted or loaded again, and you can turn and check them at once.
- **It decides who sees what.** It can try a result in its own view first, and show it to you when it is good.
- **It computes with all of Python.** The work is done in its own process, with any library, a model or a GPU, while your window goes on. Only the result comes into the scene.
- **It knows what it is looking at.** A picture is taken when everything in it has been loaded, and every position leads back to the exact value in your data. It can also ask which slices you are looking at.
- **It can work like you do.** An agent with a browser opens the same page, turns it, clicks and looks. Python and MCP offer the same operations, and you choose the agent.

And it is a conversation: look at what it found, ask about it, and go on from there. The video shows one example, finding channels. It could as well be checking a fault prediction, comparing the results of two models, or following a horizon.

```{raw} html
<video class="gv-picture" src="../gallery-files/agent.mp4" poster="../gallery-files/agent.webp" preload="none" controls muted loop playsinline></video>
```

```python
# The example of the video, in short
import numpy as np
from geovox import SceneClient, tools
from scipy.ndimage import gaussian_filter, label
from scipy.signal import hilbert

client = SceneClient("http://127.0.0.1:8090", token="choose-a-secret")   # the viewer you have open

# A view of its own: it opens the same address in its browser, and looks for the new page
before = {v["view_id"] for v in (await client.list_views())["views"]}
...   # open the page
me = next(v["view_id"] for v in (await client.list_views())["views"] if v["view_id"] not in before)

for index in range(5, 200, 10):
    await client.update_page(view_id=me, slices=[{"id": "slice-2", "index": index}])
    shot = await client.capture(me)     # a picture to look at; client.pick(x, y, view_id=me) gives the position

# What it found, on every page
found = [(143, 165, 15), (89, 186, 35), (160, 134, 55), (151, 101, 75), (186, 90, 105), (141, 114, 125), (47, 106, 190)]
await client.upsert_points("channels", found, color="#ff6a00", size=18,
                           labels=[str(i + 1) for i in range(len(found))], show_labels=True)

# "How far does number 5 go?" The strong amplitudes that are connected to it
seismic = np.load("seismic.npy")
envelope = gaussian_filter(np.abs(hilbert(seismic, axis=2)).astype(np.float32), 1)
bodies, _ = label(envelope > 3.5)
body = bodies == bodies[found[4]]
surface = tools.isosurface(gaussian_filter(body.astype(np.float32), 0.8), 0.5)

await client.upsert_mesh("body", surface["vertices"], surface["faces"], color="#ffb000", visible=False)
await client.update_page(view_id=me, objects=[{"id": "body", "visible": True}])    # in its own view first
await client.update_scene(objects=[{"id": "body", "visible": True}])               # now in yours
```

In the video, the agent (Claude Code) found the channels by looking at the slices, and wrote the code that follows one of them. The time it took to think is left out, and the person is played by a script. Synthetic data.

More: [An agent on its own](../control.md#an-agent-on-its-own) · [Let your agent into the scene you have open](../control.md#a-session-step-by-step) · [What can an agent do here besides MCP?](../faq.md#many-tools-have-an-mcp-server-what-can-an-agent-do-here-besides)
