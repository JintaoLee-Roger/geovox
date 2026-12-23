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
  A page that reconnects to a server with another layout, base shape, `Viewer(...)`
  arguments or geovox code reloads itself once.

Volume layers are referenced by name (`layer=None` = the base volume); objects and slices
by id. `pane="all"` sends a write or `update_scene` to every dataset of the server;
`missing="skip"` skips layers, objects or slices a dataset lacks (listed in `skipped`).
A layer's value mapping is fixed when it is added; give `value_range=(lo, hi)` when later data
may exceed the first array's range. The server keeps the last 200 `update_scene` patches one
by one and merges older ones, so a page that saved its view long ago may see an older field
come back.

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
| Data | `describe`, `capabilities`, `sample`, `stats`, `list_views` | What is served (`describe`), what this version supports (`capabilities`), exact values; no browser needed. |
| Display of a dataset | `update_scene` | Checked and committed by the server, shown by every page of the dataset and remembered; returns `{revision, skipped, views}`. |
| One page | `get_state`, `update_page`, `wait_ready`, `pick`, `convert_coordinates`, `capture` | `update_page` changes that page only; `wait_ready` waits until it shows every committed change; `capture` waits by itself. |
| Headless | `render_scene` | Renders in a local headless browser; the user's pages are not touched. |
| Files | `export_html`, `save_scene`, `load_scene` | An HTML file to send, or the view to come back to, see [Saving and sharing](share.md). |
| Data writes | `refresh_layer`, `add_layer`, `remove_layer`, `upsert_points`, `upsert_lines`, `upsert_mesh`, `upsert_mesh_layer`, `remove_mesh_layer`, `remove_object`, `add_slice`, `remove_slice`, `update_slice` | Go to a dataset (`pane=`, or `"all"`); every open page updates and reloads keep them. Source arrays are only read. |

Axes may be given as `0/1/2` or `"x"/"y"/"z"`, layers by name. `update_scene` is checked by
the server before anything changes (fields, ranges and read-only fields as listed by
`capabilities()`, then the layers, objects and slices named); errors list the allowed fields,
ranges or names. A slice written by `update_slice` stays until `refresh_layer` refreshes that
place (the data owner's data wins). Where two written slices of a layer cross, `sample` and `stats`
use the one written last.

`stats` looks at every sample of the slice, `region` or whole volume. A whole volume above 256 Mi
samples is only sampled: `complete` is then false, label counts are named `sampled_labels`, and thin features, such as a fault one sample
wide, can be missing from the counts. Before saying that something is absent, pass `exact=True`
(reads all of it; only the percentiles still come from the samples).

`describe` gives the slices, color ranges and visibility that a page opened now shows, after every
`update_scene`. Someone may have changed them in an open page: `get_state` tells what that page shows.

With `pane="all"` every dataset is checked first: if one of them cannot take the change, none is changed.

The state (`get_state`) and the patch share one shape; a patch holds only what changes:

```python
{
  "revision": 12,                      # this page's change counter
  "info": {"view_id": ..., "pane": "main", "shape": [nx, ny, nz], "axes": [...]},   # read-only
  "pending": {"slices": 0, "objects": 0, "data": 0, "total": 0},                      # read-only
  "camera": {"center": [x, y, z], "azimuth": -50, "elevation": 30, "distance": 900,   # None in a patch: fit the scene into the window
             "axis_scales": [1, 1, 1], ...},
  "interaction": {"selected_axis": 2, "drag_mode": False, "intersection_lines": True, "probe": False, "pick": True, ...},
  "axes": {"visible": False, "labels": "coordinate", "ticks": True, "badges": False, "grid": True, ...},
  "slices": [{"id": "slice-2", "axis": 2, "index": 90, "visible": True}, ...],
  "layers": [{"name": "amplitude", "cmap": "gray", "clim": [-1, 1], "alpha": 1,
              "visible": True, "range": [lo, hi], ...}, ...],
  "objects": [{"id": "picks", "kind": "points", "visible": True, "size": 12, ...}, ...],
  "colorbar": "amplitude",
}
```

## MCP

`geovox-mcp` (or `python -m geovox.mcp_server`) exposes the commands above as tools to any
stdio MCP client. Give it the viewer's `GEOVOX_URL` and `GEOVOX_CONTROL_TOKEN`; for remote
data use the forwarded local address. It needs the package `mcp`, which geovox does not install by
default: `pip install "mcp>=1.20,<2"`. Python scripts use `SceneClient` and do not need it.
