# geovox guide (read before writing code against geovox)

**Model.** A Python server owns the data and the shared display; browser pages show it and
update without a reload. Each page also keeps its own view (camera, slices, styles) for what
the server does not set. Everything below exists already: use it, do not rebuild it.

| Concept | Get it | What it is |
| --- | --- | --- |
| viewer | `Viewer(...)`, `add_volume`, `add_mask`, `show()` | builds and serves |
| dataset | `viewer.dataset(pane=None)`, `event.dataset` | data + display shared by every page of one dataset; kept by the server |
| page | `viewer.page(view_id=None)`, `event.page` | one open browser page: its own view, state, image |
| client | `SceneClient(url, token)`, MCP server `geovox-mcp` | the same from another process |

Data: a volume or overlay is any object with `shape`, `dtype` and NumPy indexing (ints and slices); wrap anything else in a
small class instead of converting it. Coarser copies in the store (levels of detail) are used when the class also has `lods`,
`read(key, spacing)` and `probe()`: section "Coarser copies" in docs/scenes.md has the class. Compute with the best library for the task (SciPy, scikit-image, a mesh library,
PyTorch, your own code) and pass on the result: arrays, triangles, lines, points. Do not look for filters or mesh processing
here, and do not take that for something geovox cannot show: whatever a library returns as triangles is drawn as it is. Not only grids: meshes of any shape,
lines and points, with or without a volume.
Names: volume layers by **name** (`layer=None` = base volume), objects and slices by **id**.
Dataset methods return once the server committed the change; the pages follow.

## First: is there a viewer already?

The person may have a scene open and be looking at something. Join it; do not start another one.

1. **Connect**: `client = SceneClient()` with `GEOVOX_URL` and `GEOVOX_CONTROL_TOKEN` (MCP: the same variables). If that
   fails, say so and ask: a viewer that was started without a token cannot be controlled from outside.
2. **Find the page**: `list_views()`. With several, ask which one is meant; the latest is not always the one in use. Keep
   its `view_id` and `pane` for the whole task and pass them on: with several datasets, a call that names none of them is an error.
3. **Look**: `get_state(view_id)` tells what the person sees now. Do it again before every step: they go on moving things.
   `describe()` tells what is loaded, `capabilities()` what can be set.
4. **Change only what was asked for**, with only the fields that change. One page: `update_page`. All pages: `update_scene`.
   Data: `refresh_layer`, `update_slice`, objects by id. Leave the camera, the slices and other layers alone.
   To look around yourself, open the same address in your own browser and use that page (`list_views` shows its new
   `view_id`), or `render_scene`. Never move the person's camera or slices to look at something. To try a result first, add it with
   `visible=False` and show it on your page with `update_page`; `update_scene` then shows it to everybody.
   Always pass your `view_id` or theirs: without it, calls take the page opened last, which may be yours.
5. **Check**: `capture(view_id)` for the picture (`ready` must be true), `sample` for single values. Never read values off
   colors. What you then state as a finding is computed from the data, see the next section.
6. **Leave it running** when you are done.

In the script or notebook that made the viewer, `viewer.dataset()` and `viewer.page()` do the same without a token.
Nothing open? Start one, open it in your browser and use it like a person: turn, click, read, draw your own conclusions.
All controls in Settings have names; if Ctrl+drag (⌘+drag on a Mac) does not reach the page, set the slice number there or use `update_page`.
When you start a viewer yourself, set the token first (`Viewer(control_token=...)` or the variable), so that you can join
it later, and tell the person the address.

## Conclusions come from the data, not from the viewer

Pictures, the pointer readout and `stats` are a **reference**: for finding a place, choosing a color range, seeing that a result
arrived. The display may be coarser than the data, and `stats` of a large volume looks at a part of the samples only
(`complete` is then false). In a label volume of 650³ samples with one positive sample, `stats()` looked at 2.2 of 275
million and found a maximum of 0.

So compute every number you report, every count, and every "there is" or "there is no" **yourself in Python, from the original
data** (the array, file or reader that was given to the viewer; if you do not know it, ask):

```python
part = data[200:400]                                  # the region you make a statement about
found = sum(int(np.count_nonzero(np.asarray(part[i:i + 32]) > 0.5)) for i in range(0, part.shape[0], 32))
```

With the conclusion, say what was read (file, region), how many samples of how many, and the criterion. Do not say
"none" where you only looked at a sample: say "none seen in ...". With MCP only, use `stats` with a `region` or `exact=true`,
check `complete`, and say that this is the source.

## Do not

- state a number, or that something is present or absent, from a picture or from `stats` with `complete: false`;

- restart the Viewer or reload pages to show new data or styles: use the methods below;
- `sleep` to wait for the display: use `wait_ready`;
- send `command()` messages, use the WebSocket protocol, or touch `_`-prefixed attributes;
- edit geovox's files (`viewer.js`, `server/`, ...) for application logic;
- run your own HTTP server to pass images, arrays or commands: 3D data goes as arrays
  (in-process) or `.npy`/`.zarr` paths the server reads (client/MCP), commands from your page
  through `send` / `on_message`, your page itself through `host_dir`;
- refer to layers by number.

If something seems missing, check `capabilities()` and `describe()`. If it is really not
there, stop and ask the person instead of changing geovox.

## I want to … → use

| I want to | Use |
| --- | --- |
| change what every page shows (cmap, clim, visibility, camera, slices, colorbar) | `dataset.update_scene(patch)` / `client.update_scene` |
| open a raw binary file | in Python `np.memmap(path, dtype, "r", shape=...)`, transposed to (inline, crossline, time); a path is enough for `.npy`, `.zarr`, SEG-Y: `add_volume('seismic.sgy')` |
| show only points / lines / meshes, no volume | `Viewer()`, `add_points` / `add_lines` / `add_mesh`, `show()`; give positions as they are, also map coordinates (z up: `axis_scales=(1, 1, -1)`) |
| open a seisvol layer | path `survey.slmdb/rgt/v1` wherever a path is taken (`add_volume`, `add_mask`, `add_layer`, `refresh_layer`, CLI); `add_volume` takes the coordinates from the file unless `Viewer(coordinates=...)` gives them |
| several masks or classes in one layer (at most 5 layers) | `add_mask(tools.merge_labels([(channel, 1), (fault_prob, 2, 0.5)]), cmap=colormaps.discrete([0, 1, 2], colors), classes={1: 'channel', 2: 'fault'})`: merged slice by slice as it is read, also from paths |
| axes: ticks, axis names, slice position labels, grid, orientation widget, north arrow | `Viewer(axes=True)` or `axes=dict(labels='index', badges=True, north=30, ...)` (north: degrees from the x axis toward y); live: `update_scene(axes={...})` |
| text too small or too large (it differs between systems and screens): axes, labels of objects, colorbar | `update_scene(axes={'font_size': 18})` (6-48 CSS pixels, default 12; also with the axes hidden), or `Viewer(axes=dict(font_size=18))`; images and PDFs follow |
| change one page only, not kept | `page.update_scene(patch)` / `client.update_page` / embed `updateScene` |
| wait until a page shows the change (before reading or capturing) | `page.wait_ready()` / `client.wait_ready` / embed `waitReady()` |
| an image of a page | `page.capture()` / `client.capture` (waits by itself) |
| images without touching the user's pages, batch figures | `client.render_scene(datasets, scene=patch)` |
| a file to send to someone who has no Python (report, colleague) | `viewer.export_html(path, slices={'x': [100, 200], 'z': range(50, 550, 50)})` / `client.export_html` / MCP: slices move among these positions only; look at `bytes` and `sizes` in the result; `bits=16` finer values, `compact=False` exact meshes; no volume rendering, no callbacks. The user can also do it: Settings → Save → Save HTML exports the view on screen |
| several scenes of the same data on a website | `viewer.export_html(path, slices=..., data='demos/data')` for each, with the same `data` folder: equal slices, meshes and code are stored once and loaded when needed. These pages need a web server; for a file to send, leave `data` out |
| data of a layer changed in place (array, memmap, zarr) | `dataset.refresh_layer(name, region={'x': [a, b]})`, **every time**: geovox does not notice it by itself |
| a new full 3D result for an existing layer | `dataset.refresh_layer(name, data=array_or_path)` |
| switch to another sample with another value range (same layers) | `dataset.refresh_layer(name, data=..., value_range=[lo, hi], clim=None)` |
| several changes shown at once (switch sample: refresh, add/remove layers, titles, both datasets) | `async with viewer.batch(): ...` (on the Viewer that is shown) |
| data of a part of the volume, a coarser spacing, or with a "no value" number | `add_mask(data, origin=(2, 54, 355), step=(2, 2, 1), nodata=-9999)` (in samples of the volume; also `add_layer`, and `nodata` in `add_volume`). The finest data is the base volume. No value: not drawn, `None` in `sample`, `invalid` in `stats` |
| a horizon, geobody or section as a mesh; values at points | `geovox.tools`: `add_mesh(id, **tools.horizon(depth, volume=vol))`, `isosurface`, `section`, `sample_volume` |
| a new 3D result as another layer | `dataset.add_layer(data, name, kind='mask')`; `remove_layer(name)` |
| a 2D result on one slice | `dataset.update_slice(axis, index, array, layer=name)` (None restores) |
| values over decades (resistivity, permeability) | `norm='log'` at `add_*`, for layers, points, lines and meshes; live: `update_scene(layers=[{name, norm: 'log'}])` or `objects=[{id, norm: 'log'}]`. Needs a clim with a positive top; one from 0 or below starts at 1/1000 of its top |
| RGB blend of three attributes | the volume on black-to-red, two masks on black-to-green and black-to-blue with `alpha=1, excpt=None, blend='add'`; each clim live |
| points sized by a value (magnitude, grade) | `size_by='magnitude'`, one of the `attributes`: a point is `size * value / largest`, one of 0 or below or without a value is not drawn; live: `update_scene(objects=[{id, size_by}])`, null = all alike |
| color points, lines or a mesh by another of their values | give all of them once: `attributes={'depth': d, 'confidence': c}`; then `color_by='confidence'`, live `update_scene(objects=[{id, color_by, clim}])` (null: the `values` again; without `clim`: the range of that attribute). Nothing is sent again |
| show only the points, segments or parts of a surface with values in a range | `filter={'confidence': [0.7, None], 'values': [0, 5]}` (up to 4, all have to be met; `values` = the object's own), live `update_scene(objects=[{id, filter}])`, null = everything. Do not send a smaller object for it. What is left out cannot be picked |
| contour lines on a horizon or another mesh | `contours=[dict(source='z', interval=50), dict(source='amplitude', interval=0.1, color='red', width=2)]`: along x, y, z (in data coordinates: with `step=4` the interval 50 is 12.5 samples), `values` or an attribute, whatever the surface is colored by; live. On a slice, e.g. lines of equal age: the same on a layer, `add_mask(rgt, contours=[dict(interval=20)], alpha=0)` |
| one value or color per line segment (well intervals, fractures) | `add_lines(id, lines, segment_values=...)` or `segment_colors=`: one less than vertices per line |
| light a surface from another side; keep one object whole while the rest is clipped | `update_scene(interaction={'light_direction': [1, 0, 0.5]})` with `dynamic_light` off for the mesh (a fixed light; x, y, z with z up); `update_scene(objects=[{id, clip: false}])` |
| points, wells, picks / surfaces | `dataset.upsert_points(id, xyz, ...)` / `upsert_mesh(id, vertices, faces)`; `remove_object(id)` |
| well paths, rays, fibers | `add_lines(id, xyz_or_list, width=3)` / `dataset.upsert_lines`; per-vertex `values` as one array or one per line. Grid edges: `add_lines(id, vertices, segments=pairs)` |
| lines / points that grow when zooming in (well vs section up close) | `units='samples'`: `width` / `size` in samples of the first axis; live: `update_scene(objects=[{id, units}])` |
| well names / point names | `labels=[...]` (one per line at its first vertex, or one per point); shown with `show_labels=True` or `update_scene(objects=[{id, show_labels: true}])`; state gives the label count |
| a well log as a pipe | `add_mesh(id, **tools.tube(xyz, radius, values=log, cmap='jet'))`; radius in samples, one number or one per position |
| class names on the colorbar (facies, lithology) | `add_mask(..., classes={1: 'channel', 2: 'levee'})`, also `add_volume`, `add_layer` |
| a colormap by name | `geovox.colormaps.names()` and every matplotlib name |
| values on a surface | `dataset.upsert_mesh_layer(mesh_id, name, values)` |
| a mesh / points / lines that move or change values every step (simulation, deformation) | `dataset.update_arrays(id, positions=..., values=..., colors=..., attributes={...}, uv=..., texture=...)`: only the given arrays are sent; client `update_arrays`, MCP `update_arrays` |
| another isosurface, cut or cell selection in place of a mesh | `dataset.update_arrays(id, positions=vertices, faces=faces, values=...)`: other numbers of vertices and triangles are fine for a mesh; give everything that goes with them; style and view stay |
| one value or color per triangle (cell data, rock units, jumps) | `add_mesh(id, vertices, faces, face_values=(m,), cmap=...)` or `face_colors=(m, 3)`; also `add_mesh_layer(..., face_values=...)`, `update_arrays(face_values=...)`; do not duplicate vertices |
| an unstructured grid (tetrahedra, hexahedra) | the surface of the cells to show, as triangles, with `face_values`: a mesh library, or NumPy (docs/scenes.md, "Unstructured grids") |
| an image or a value grid on a surface (oblique section, map on a horizon) | `add_mesh(id, vertices, faces, uv=(n, 2), texture=(h, w) values or (h, w, 3/4) colors, interp='linear')`; values use the mesh `cmap` / `clim` |
| mesh grid lines | `add_mesh(..., edges=True, edge_color='#222')` (outline over the faces) or `wireframe=True` (lines only); live via `update_scene(objects=[{id, edges, wireframe}])` |
| sharp cells and blocks | `add_mesh(..., flat_shading=True)`: every triangle lit evenly instead of smoothly across edges; live via `update_scene(objects=[{id, flat_shading}])` |
| open a large volume on a part of it; read only what is looked at | `Viewer(clip=dict(x=[a, b], z=[c, d]))` (indices kept, `b`/`d` included); the clip box is what previews and slices read, change it live with `update_scene(clip=...)`; clip off = the whole volume (CLI `--x-range START STOP`). Value range, clim and quantization are estimated from that first region and stay: values outside the range saturate in `u8`/`u16` elsewhere, so give `value_range=(lo, hi)` when it is known (`describe` tells `range_source`, `range_region`) |
| a chunked file without coarser levels, slow or shared storage: do not read a preview | `Viewer(preview=False)` (CLI `--no-preview`): only the slices looked at are read; they show zeros until their samples come. The range is an estimate from a few traces: give `value_range=` or `clim=`. `stats` of a whole large volume needs `exact=True` |
| something geovox has no function for (moving particles, symbols, lights, a .glb model, an own shader) | `add_custom(id, 'draw.js' or source, dict(xyz=array, size=2.0, model=bytes))`: your script draws with three.js, see "Own three.js scripts" below. First look whether a mesh, lines or points do: those load step by step and can be clicked |
| cut away part of the scene (look inside, half a model) | `update_scene(clip={'enabled': True, 'x': [lo, hi], 'z': [lo, None]})` box in samples (None: no limit on that side), and/or `plane: True, point, normal`; `slices: False` keeps slices whole |
| point cloud without normals that looks flat | `add_points(..., edl=True)` (eye-dome lighting, opaque points); strength `update_scene(interaction={'edl_strength': 2})` |
| volume rendering (channels, faults, bodies as a cloud) | `Viewer(volume_rendering=True)` or `volume_rendering=dict(opacity=[0.6, 1], density=0.2)`; live: `update_scene(volume={'enabled': True, ...})`: base layer (or `layer`) cmap and clim, `mode` `'blend'` (a cloud), `'mip'` (the largest value along each ray) or `'iso'` (an opaque surface where the ramp starts, `opacity[0]`), opacity ramp over the clim range, `symmetric` for amplitude (default: on when clim is about centered on zero), `invert`; clipped by `clip` and hidden behind slices. Every sample of the volume (or clip box) goes to the graphics card, so this is for what fits into its memory, at one byte per sample. Too much is an error, from `update_scene` or `wait_ready`: then choose a part (`clip`) or show `data[::2, ::2, ::2]`, and say so. Over a slow link the transfer takes long; `wait_ready(timeout=...)` |
| another slice plane | `dataset.add_slice(axis, index)` → id; `remove_slice(id)` |
| react to clicks (SAM-like prompts, picking) | `@viewer.on_pick` → `async def f(event)`: `event.hit`, write via `event.dataset` |
| react to view changes | `@viewer.on_change` → `event.page`, `event.source`, `event.patch` |
| your page calls Python (switch sample, run a model, toggles) | browser `await view.send(msg)` ↔ `@viewer.on_message` → `async def f(event)`: `event.message`, write via `event.dataset`, return a JSON reply |
| your own page (toolbar, layout) without a second server | `Viewer(host_dir='web/')`: serves `web/index.html` at `/app/` on the viewer's origin |
| single values / a summary for orientation (not for conclusions, see above) | `client.sample(points)`, `client.stats(...)` (`suggested_clim`, label counts): of the source data, from every sample of the `region` or the whole volume; `stats(axis, index)` and `pick` tell what that slice shows, also a picture put there by `update_slice`. Check `complete` in each layer: false means a whole volume above 256 Mi samples was only sampled (label counts are then named `sampled_labels`), and thin or rare features can be missing; pass `exact=True` (reads all of it) before saying that something is absent |
| a figure for a paper (PDF: axes, text, colorbar as vectors) | `viewer.save_pdf(path, scene=patch, pixels=2560)`; of an open page `client.capture(format='pdf', transparent=True, trim=True, colorbar=True, dark_text=True)`. Python only: the MCP tools have neither PDF nor `pixels`, so with MCP run a Python script for it |
| save an image from a script | `viewer.save_png(path, scene=patch, width=..., height=..., pixels=, transparent=, trim=, colorbars=[...])` (also without `show()`; not inside a callback of the server: use `client.render_scene`) |
| keep a view to come back to, or hand it to someone | `viewer.save_scene(path)` / `load_scene(path)` (also `await dataset....`, `client`, MCP): display, points and lines; add the volumes and meshes first, then load; read `left_out` and `skipped` |
| show a scene without Settings | `Viewer(controls=False)`, CLI `--no-controls`, or `?controls=0` on any page or exported file |
| remove the "Powered by geovox" link | `Viewer(credit=False)`, `embedViewer(..., {credit: false})`, or `?credit=0` |
| embed in a web page | `embedViewer(div, url, options)` from `/embed.js`: `getState`, `updateScene`, `onChange`, `onPick`, `send`, `waitReady`, `capture`, `convertCoordinates`, `onConnectionChange` |
| link the cameras / slices of embedded views | `linkViews([a, b], {camera, slices, from})` from `/embed.js` → `unlink()` |
| what this version supports (fields, ranges, limits) | `client.capabilities(section)` |
| what is served now (datasets, layers, objects, pages) and how a new page shows it | `client.describe()`; what an open page shows: `client.get_state()` |

A patch has the shape of `get_state()` and holds only what changes, e.g.
`{'layers': [{'name': 'fault', 'cmap': 'jet', 'clim': [0, 1]}], 'slices': [{'axis': 'z', 'index': 120}]}`.
An invalid patch raises and changes nothing; `missing='skip'` skips layers/objects/slices a
dataset lacks. Call dataset/page methods with `await` from the viewer's loop (callbacks) or from
any other asyncio loop; `show(block=False)` runs the server in a thread (notebooks).
`show(block=False)` returns once the server accepts connections and raises if it cannot
start (port taken by another process); a Viewer of the same process on that port is stopped
first (a notebook cell run again keeps its port); `Viewer(port=0)` picks a free port
(`viewer.port`). In Jupyter, `v = geovox.display(vol, port=..., **viewer_options)` or
`viewer.display(height=600)` starts it that way and shows the live viewer in the cell; later
cells use `await v.dataset().update_scene(...)` (top-level `await`); `v.stop()` stops it.

## Own three.js scripts

`add_custom(object_id, script, data, name=, visible=, clip=, bounds=)`; live `dataset.upsert_custom`, `update_custom(id, data, script=)`,
`remove_object`. From outside (`SceneClient`, MCP) only if the viewer runs with `allow_scripts=True` / `--allow-scripts`
(`client.capabilities()` has `allow_scripts`); do not look for another way when it is off, ask the user to start it that way.

```js
export default function ({ THREE, group, data, animate, redraw, scene, camera, renderer }) {
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(data.xyz, 3));   // typed array, data.xyz.shape is [n, 3]
  group.add(new THREE.Points(g, new THREE.PointsMaterial({ size: 3, color: data.color })));
  animate((seconds) => { group.children[0].material.opacity = 1; });    // only if it moves
  return { update(patch) {}, dispose() {}, info: { n: data.xyz.shape[0] } };   // all optional
}
```

- Positions are sample indices, z points down. Put everything into `group`; do not change `scene`, `camera`, `renderer`.
- Send `float32`, `int32`, `uint32` or smaller. `int64`, `bool`, `float16` raise; `float64` cannot be drawn.
- Lights are not there: add them to `group`, or use `MeshBasicMaterial` / `MeshNormalMaterial`.
- Transparent: `depthWrite: false`. Moving `InstancedMesh`: `frustumCulled = false`. Own `ShaderMaterial`: `clipping: true`, or `clip=False`.
- Without `update`, the script runs again with the new data after `update_custom`; arrays that did not change are not sent again.
- Then `wait_ready()`: it raises the error of the script with its line (also of shaders). Correct it with
  `update_custom(id, script=...)`; the data stay. `info` is in `get_state()['objects']`. Look at the result with `capture`.
- Not pickable, no colorbar, not in `save_scene`; in pictures and exported HTML they are.

## Details that are easy to miss

- **Clicks**: a short left click on a slice/object calls `on_pick`, with the keys held. Ctrl+drag
  (⌘+drag on a Mac) moves slices and Space+drag pans, so use **Shift** or **Alt** as the modifier
  for "add another prompt". A view inside another page (Jupyter, `embedViewer`) takes the pointer
  once clicked: that first click picks nothing (`embedViewer(..., {activate: false})`: at once).
  `event.hit`: `kind` ('slice' | 'points' | 'lines' | 'mesh'), `id`, `index` ([x, y, z], fractional),
  `coordinate`; slices add `axis`, `sample` (integer [x, y, z]), `values`; points add `point`, `value`; meshes add `face`, and `value` if they have `face_values`; lines add `point` (nearest vertex, counted over all lines in order),
  `value`, `attributes`.
- **Without a volume** the scene is the box around the objects at `show()`. `index` in `pick`, `get_state`
  and the camera `center` of `update_scene` counts from the corner of that box; `coordinate` is the position
  you gave. Points and meshes added later are given like the first ones, not as box indices.
- **Which numbers a filter, `color_by` or `contours` uses**: the values that were sent (float32), interpolated between the
  vertices; no value (NaN): not drawn. On a slice, contour lines follow the samples on screen, so they get finer as the slice does.
- **Replacing an object** (`upsert_*` with the id of one that is there) keeps what `update_scene` had set for it, unless the
  call says otherwise; `size_by`, `color_by`, `filter` and `contours` belong to the data and start anew. `update_arrays` keeps all.
- **Images**: `capture(...)` returns `{image: 'data:image/jpeg;base64,...', format, width, height,
  ready, state}` (JPEG unless `format='png'`); decode `image` to save it. It waits until the page
  shows everything; `ready=False` means it timed out and the image may be incomplete. If an
  object failed to load (or a change could not be shown), `wait_ready` and `capture` raise and name it.
- **Several datasets on one server**: `a.compare_with(b, c)` serves panes `left`, `right`,
  `view-3`, ... (`main` = the first); `viewer.dataset(pane)`, `embedViewer(el, url, {pane})`.
  `mode="swipe"` puts two in one place with a divider to drag; `mode="single"` is for blink comparison:
  `[` / `]` swap the data in one place, only differences blink. Give all the same `clim`.
- **Say when data change**: geovox does not watch arrays or files. Pages keep the slices they have received and show
  them again without asking, so after `volume[...] = x` or a write to an open file, call `refresh_layer` (with `region=` if only
  a part changed). Without it a slice shows old values, with no error. `refresh_layer(data=...)`, `update_slice`, `add_layer`
  and `remove_layer` need nothing more.
- **New value range**: `refresh_layer(name, data=...)` keeps the layer's value range, clim and
  quantization (set at `add_*`, or fix it with `value_range=`). Add `value_range=[lo, hi]` and/or
  `clim=` to scale the layer again: clim becomes the given one (default: the new range) and
  every page drops the clim it had set for that layer (old units); other styles stay. Only with
  `data=`; to change only the display range use `update_scene`.
- **Precise continuous data (RGT, horizons' time, velocity)**: `encoding='u16'` sends 65534 even
  steps over the value range (2 bytes, error <= range/131068 anywhere), drawn as exactly as f4.
  `f2` loses precision away from 0 (step 4 at 5000-8000) and `u8` has 254 steps. Values outside
  the range saturate: set `value_range=` when later data (`refresh_layer`) may exceed it.
- **Switching samples without flicker**: put all changes of one switch in
  `async with viewer.batch():`. Each call still commits and raises as usual, but pages get
  them together and keep the old picture until the new data has loaded (at most ~10 s), so no
  in-between states (new seismic with old faults, coarse then fine). It covers every dataset of
  the server; with linked views both switch together. Keep slow work (model inference, reading
  files) before the block: the pages wait for its end.
- **Your page in one process**: `Viewer(host_dir='web/')` serves your page at `/app/` (and `/`
  opens it). In it: `import { embedViewer, linkViews } from '/embed.js'`,
  `embedViewer(div, undefined, {pane: 'left'})`; same origin, so no `embed_origins`.
  `view.send({action: 'sample', k: 3})` runs `@viewer.on_message`; its return value resolves
  the promise once the changes it made have reached that page (an exception rejects it).
  Messages are untrusted input (anyone who can open the page can send them): check them, never
  use them as code or file paths. Keep them small (control, not data: the server reads data).
- **Embedding in a page served elsewhere**: import `embed.js` from the viewer (`<viewer url>/embed.js`).
  Your page may come from any static server, or put the viewer under `base_path` behind your
  app. A host on another origin must be listed in `Viewer(embed_origins=[...])`
  (`localhost` and `127.0.0.1` are different origins). `ready` resolves once, on the first
  connection (if the server is not up yet the page keeps retrying); later reconnects (new
  `view_id`) come through `onConnectionChange`. Importing `embed.js` from the viewer needs the
  viewer to be up; bundle a copy with your page if it must load first.
- **Linking embedded views**: `const unlink = linkViews([a, b])` (no echo, only the latest
  drag position is sent, full-resolution slices after it settles); `linkViews([a, b], {from: a})`
  again to relink starting from `a`. Slices are matched by id, so link datasets of the same grid.
- **Display limits**: translucent slices are sorted as a whole, not blended per pixel with
  translucent objects; text labels are drawn over everything (not hidden behind surfaces);
  volume rendering has to fit on the graphics card and uses 8-bit values;
  `update_arrays` keeps the number of points and line vertices (send a new object to change it; meshes may change).
- **At most 5 volume layers per dataset** (each takes 3 of the 16 texture units WebGL2
  guarantees). Put classes into one label volume instead of one layer each, with
  `tools.merge_labels`, shown with `colormaps.discrete(values, colors)`: where classes overlap (a
  fault through a channel) only the later part survives, so list them in priority order, the most
  important last; they share one opacity. Continuous data cannot be merged: show it in a second
  linked view (`compare_with`), or replace what a layer shows (`refresh_layer`). To hide one class,
  send a colormap where that class is transparent (`colormaps.with_alpha(cmap, 1, hide=[value],
  clim=clim)`, the layer's `clim`) with `update_scene` instead of splitting the volume.
