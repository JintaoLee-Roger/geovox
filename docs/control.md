# Control from scripts and agents

The same commands in Python (`SceneClient`) and as MCP tools, from any process that reaches the viewer.

## How it fits together

**Writing an application or an agent against geovox? Read [`GUIDE.md`](../geovox/GUIDE.md)
first** (it is installed with the package: `geovox guide`, or `geovox.guide()` in Python): the
model, which method does what, and what not to do.

Using a coding agent? Copy this line into the instructions file of your project (e.g. `AGENTS.md`):

```text
Before writing code with geovox or controlling it, run `python -c "import geovox; geovox.guide()"` and read all of it.
```

- **The server** holds the data and the shared display. A **dataset** (`viewer.dataset(pane)`)
  is changed there: `update_scene` for the display, `refresh_layer` / `add_layer` /
  `remove_layer` / geometry / slices for data. Each change is checked and committed by the
  server, pushed to every open page and kept for pages opened later.
- **A page** (`viewer.page(view_id)`, an embedded viewer) shows the data and keeps its own
  view: what a user does there, or `page.update_scene`, affects that page only.
  `page.wait_ready()` waits until it shows everything committed; `capture` does so by itself.
- No reload is needed for any of this. A reload is always safe: unchanged data comes from
  the browser cache and the tab restores its own view, then applies newer server changes.
- When your program is started again, an open page reloads itself and shows the new data and styles. It
  keeps the camera and the slices, so you go on looking at the same place (if the volume has the same shape).

Volume layers are referenced by name (`layer=None` = the base volume); objects and slices
by id. `pane="all"` sends a write or `update_scene` to every dataset of the server;
`missing="skip"` skips layers, objects or slices a dataset lacks (listed in `skipped`).
A layer's value mapping is fixed when it is added; give `value_range=(lo, hi)` when later data
may exceed the first array's range. The server keeps the last 200 `update_scene` patches one
by one and merges older ones, so a page that saved its view long ago may see an older field
come back.

## An agent on its own

An agent does not need a scene that somebody prepared. It starts the viewer, opens the page in its own browser, and
works there like anybody else:

```python
import geovox

v = geovox.Viewer(port=8090, control_token="choose-a-secret")
v.add_volume(data, name="amplitude")       # anything indexed like a NumPy array, or a path
v.show()
```

- **By hand, in the page**: drag to turn, wheel to zoom, click to read a position. **Settings** holds everything else,
  with named controls. If your browser tool does not pass on the key of Ctrl+drag (⌘+drag on a Mac), type the slice number there.
- **By code, in the same page**: `update_page(slices=[...])` to go to a slice, `capture` for an image, `sample` and `stats`
  for numbers. Usually faster for going through many slices.

You can open the same address and look on; your page has its own camera.

### Looking around while the user works

The same holds when the scene is already open: the agent opens the address in its own browser and gets a page of its own.
What it does there does not move anybody else's view.

[A video of it](gallery/agent.md): the user turns the scene in one page, the agent goes through the slices in the other, and
its markers appear in both.

```python
before = {v["view_id"] for v in (await client.list_views())["views"]}
# now open the address of the viewer in your own browser, and let it load
views = (await client.list_views())["views"]
mine = next(v["view_id"] for v in views if v["view_id"] not in before)

for index in range(20, 920, 30):
    await client.update_page(view_id=mine, slices=[{"id": "slice-2", "index": index}])
    shot = await client.capture(mine)            # complete when shot["ready"]
    # look at shot["image"], read values with client.sample(...)

await client.upsert_points("findings", [[200, 200, 300]], color="red", size=8)      # on every page
```

With a survey of 451 × 469 × 951 samples these 30 slices took 2 seconds, and the user's camera and slices did not change.
Without a browser, `render_scene` returns pictures of any view and touches no page.

A new result can be tried in the same way before anybody else sees it: add it hidden, and show it on your own page only.

```python
await client.add_layer("/data/trial.npy", name="trial", visible=False)                 # hidden on every page
await client.update_page(view_id=mine, layers=[{"name": "trial", "visible": True}])    # shown on yours
# ... look, compare, correct ...
await client.update_scene(layers=[{"name": "trial", "visible": True}])                 # now for everybody
```

Points, lines and meshes take `visible=False` too (`objects=[{"id": ..., "visible": True}]` shows them).

## A session step by step

Here the scene belongs to you and the agent joins it, for example when you say *"replace the fault prediction on the
page I have open, and keep my view"*.

**1. Set a token, then start the viewer.** Control from outside needs the same secret on both sides, and the viewer
reads it when it starts:

```bash
export GEOVOX_CONTROL_TOKEN=choose-a-secret
# PowerShell: $env:GEOVOX_CONTROL_TOKEN = "choose-a-secret"
```

```python
import geovox

v = geovox.Viewer(port=8090)
v.add_volume("seismic.npy", name="amplitude")
v.add_mask("fault_a.npy", name="fault", clim=(0, 1), value_range=(0, 1), alpha=0.6)
v.show()
```

Open `http://127.0.0.1:8090`, turn the scene, and move a slice with Ctrl+drag (⌘+drag on a Mac).

**2. Find the page and see what its user sees.** In another terminal with the same token:

```python
import asyncio
import numpy as np
from geovox import SceneClient

async def main():
    client = SceneClient("http://127.0.0.1:8090")
    views = (await client.list_views())["views"]      # the open pages
    if len(views) != 1:
        raise SystemExit(f"Which page is meant? {views}")
    me, pane = views[0]["view_id"], views[0]["pane"]  # pane: the dataset this page shows
    state = await client.get_state(me)
    print([(s["id"], s["index"], s["coordinate"]) for s in state["slices"]])
```

**3. Change only what was asked for.** The camera and the slices are not in the calls, so they stay:

```python
    # data: every page of the dataset
    await client.refresh_layer("fault", path="/data/fault_b.npy", pane=pane)
    # style: this page only
    await client.update_page(view_id=me, layers=[{"name": "fault", "alpha": 0.4}])
```

`view_id` and `pane` say which page and which dataset. With one dataset they may be left out; with several, a call
that names none of them is an error that lists them, and so is a `pane` that is not that of the `view_id`. The path is read by the viewer, so it has to exist on the viewer's machine. The new array has the shape of the old one.

**4. Check the picture and a value.**

```python
    shot = await client.capture(me, format="png")     # waits until the page shows the change
    assert shot["ready"], "not fully loaded yet"
    print([s["index"] for s in shot["state"]["slices"]])
    got = await client.sample([[72, 60, 50]], view_id=me)
    new = np.load("/data/fault_b.npy", mmap_mode="r")
    print(got["points"][0]["values"]["fault"] == new[72, 60, 50])

asyncio.run(main())
```

**5. Leave.** The script ends; the page and the viewer stay. When you have moved on and ask again, the next script
starts at step 2 and finds your new position.

Which call reaches what:

| You want to change | Call | Who sees it | Kept for pages opened later |
| --- | --- | --- | --- |
| how one page looks | `update_page` | that page | no |
| how the dataset looks | `update_scene` | every page of the dataset | yes |
| the result on one slice | `update_slice` | every page of the dataset | yes, until removed or refreshed |
| a whole layer | `refresh_layer`, `add_layer`, `remove_layer` | every page of the dataset | yes |
| points, lines, surfaces | `upsert_…`, `remove_object` | every page of the dataset | yes |
| nothing, only a picture | `render_scene` | nobody | – |

To try something without touching what others see, use `render_scene`, or add it hidden and show it on your page only
([example](#looking-around-while-the-user-works)).

A client can also draw with its own [three.js script](custom.md#from-another-process), if the viewer was started with `allow_scripts=True`.

On a remote machine, start the viewer there with the token, forward the port (`ssh -L 8090:127.0.0.1:8090 user@server`),
and use the same address and token on your side. Do not put the token into prompts, URLs or files you share.

## Python client

Set the same `GEOVOX_CONTROL_TOKEN` for the viewer and the client. The client works
identically on the server or through an SSH port forward.

```python
from geovox import SceneClient

client = SceneClient("http://127.0.0.1:8090")
info = await client.describe()                       # datasets, shapes, axes, layer ranges, open views
st = await client.stats(axis="z", index=90)          # statistics, suggested_clim, label counts
vals = await client.sample([[120, 80, 90]])          # exact source values
await client.update_scene(layers=[{"name": "amplitude", "clim": st["layers"][0]["suggested_clim"]}],
                          slices=[{"axis": "z", "index": 90}])
await client.upsert_points("picks", [[120, 80, 90]], color="red", size=12)
await client.update_slice("z", 90, prediction_2d, layer="fault")
image = await client.capture(format="png", transparent=True, trim=True)
```

| Group | Commands | Notes |
| --- | --- | --- |
| Data | `describe`, `capabilities`, `sample`, `stats`, `list_views` | What is served (`describe`), what this version supports (`capabilities`), single values and a summary; no browser needed. |
| Display of a dataset | `update_scene` | Checked and committed by the server, shown by every page of the dataset and remembered; returns `{revision, skipped, views}`. |
| One page | `get_state`, `update_page`, `wait_ready`, `pick`, `convert_coordinates`, `capture` | `update_page` changes that page only; `wait_ready` waits until it shows every committed change; `capture` waits by itself. |
| Headless | `render_scene` | Renders in a local headless browser; the user's pages are not touched. |
| Files | `export_html`, `save_scene`, `load_scene` | An HTML file to send, or the view to come back to, see [Saving and sharing](share.md). |
| Data writes | `refresh_layer`, `add_layer`, `remove_layer`, `upsert_points`, `upsert_lines`, `upsert_mesh`, `upsert_custom`, `update_custom`, `upsert_mesh_layer`, `remove_mesh_layer`, `remove_object`, `add_slice`, `remove_slice`, `update_slice` | Go to a dataset (`pane=`, or `"all"`); every open page updates and reloads keep them. Source arrays are only read. |

Axes may be given as `0/1/2` or `"x"/"y"/"z"`, layers by name. `update_scene` is checked by
the server before anything changes (fields, ranges and read-only fields as listed by
`capabilities()`, then the layers, objects and slices named); errors list the allowed fields,
ranges or names. A slice written by `update_slice` stays until `refresh_layer` refreshes that
place. It is a picture shown there for now, not data: `sample` and `stats` of a region read the source,
while `pick` and `stats` of that one slice (`axis`, `index`) tell what it shows.

Give points, lines and meshes as NumPy arrays: they are sent in binary form, a million triangles in about a tenth of a
second. Python lists are sent as text, which is fine for a few points.

`stats` looks at every sample of the slice, `region` or whole volume. A whole volume above 256 Mi
samples is only sampled: `complete` is then false, label counts are named `sampled_labels`, and thin features, such as a fault one sample
wide, can be missing from the counts. `exact=True` reads all of it (only the percentiles still come from the samples).

### Conclusions come from the data

What the viewer tells, `stats` included, is for looking: to choose a color range, to find a place, to see whether a result
arrived. A number for a report, a count, or "there is no fault in this region" is computed in Python from the original
data. That works for any size, block by block:

```python
data = np.load("fault.npy", mmap_mode="r")                # the source itself, or Zarr, HDF5, your reader
part = data[200:400]                                      # the region the statement is about
found = 0
for i in range(0, part.shape[0], 32):
    found += int(np.count_nonzero(np.asarray(part[i:i + 32]) > 0.5))
print(f"{found} of {np.prod(part.shape)} samples above 0.5 in inlines 200-399")
```

Say with the conclusion what was read (file and region), how many samples out of how many, and the criterion. If only MCP
is at hand, `stats` with a `region`, or with `exact=True`, reads every sample; check that `complete` is true, and say that the
numbers come from there.

`describe` gives the slices, color ranges and visibility that a page opened now shows, after every
`update_scene`. Someone may have changed them in an open page: `get_state` tells what that page shows.

With `pane="all"` every dataset is checked first: if one of them cannot take the change, none is changed. Should one fail
while it is written (a full disk, a file that cannot be read), the error names those that have changed already.

The state (`get_state`) and the patch share one shape; a patch holds only what changes:

```python
{
  "revision": 12,                      # this page's change counter
  "info": {"view_id": ..., "pane": "main", "shape": [nx, ny, nz], "axes": [...],           # read-only
           "dark": False},                                                              # a dark background: text is light
  "pending": {"slices": 0, "objects": 0, "data": 0, "total": 0},                      # read-only
  "camera": {"center": [x, y, z], "azimuth": -50, "elevation": 30, "distance": 900,   # None in a patch: fit the scene into the window
             "axis_scales": [1, 1, 1], ...},
  "interaction": {"drag_mode": False, "intersection_lines": True, "probe": False, "pick": True, ...},
  "axes": {"visible": False, "labels": "coordinate", "ticks": True, "badges": False, "grid": True, ...},
  "slices": [{"id": "slice-2", "axis": 2, "index": 90, "visible": True}, ...],
  "layers": [{"name": "amplitude", "cmap": "gray", "clim": [-1, 1], "alpha": 1,
              "visible": True, "range": [lo, hi], ...}, ...],
  "objects": [{"id": "picks", "kind": "points", "visible": True, "size": 12, ...}, ...],
  "colorbar": "amplitude",
}
```

`camera.fov` is the vertical field of view in degrees (default 30). There is no orthographic camera: `fov=1` comes
close to one (parallel lines stay parallel, sizes do not change with depth), e.g. for a map view from above or a
section seen straight on: `update_scene(camera={"fov": 1, "distance": None})`, which also fits the scene again.

## MCP

`geovox-mcp` (or `python -m geovox.mcp_server`) exposes the commands above as tools to any
stdio MCP client. Give it the viewer's `GEOVOX_URL` and `GEOVOX_CONTROL_TOKEN`; for remote
data use the forwarded local address. `capture` and `render_scene` give JPEG or
PNG there; a PDF or an image of more pixels ([Figures](share.md#figures)) needs Python. MCP needs the package `mcp`, which geovox does not install by
default: `pip install "mcp>=1.20,<2"`. Python scripts use `SceneClient` and do not need it.
