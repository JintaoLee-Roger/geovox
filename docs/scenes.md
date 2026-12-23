# Building scenes

Everything that can be shown: volumes, overlays, surfaces, wells, points, and how they look.

```python
from geovox import Viewer, colormaps as cm, tools

v = Viewer(
    camera=dict(azimuth=-35, elevation=20),
    coordinates=[dict(name="inline", origin=100, step=1),
                 dict(name="crossline", origin=300, step=1),
                 dict(name="time", unit="ms", origin=0, step=4)],
)
v.add_volume(seis, cmap="gray", pos={"x": [120, 200], "y": 160, "z": 80})
v.add_mask(fault, cmap={"x": "Reds", "y": "Greens", "z": "Blues"}, alpha=1)        # per-axis colors
v.add_mask(rgt, cmap=cm.with_alpha("jet", 0.5, hide="max"), clim=(rgt.min(), 120),
           excpt=None)                                                            # hide values > 120
v.add_mask(facies, cmap=cm.discrete([0, 2, 3, 4], ["red", "green", "yellow", "blue"]),
           clim=(0, 4), excpt=None,                                               # discrete classes
           classes={0: "shale", 2: "sand", 3: "levee", 4: "channel"})             # names on the colorbar
surface = tools.horizon(depth, volume=seis, cmap="Petrel")
v.add_mesh("horizon", **surface)                                                  # amplitude on a horizon
v.add_mesh_layer("horizon", "channel", tools.sample_volume(channel, surface["vertices"]),
                 cmap=cm.with_alpha("jet", hide="min"), alpha=0.6)                # label drawn on top
v.add_mesh("salt", **tools.isosurface(salt, 0.5, step=3, margin=0))            # closed geobody
v.add_mesh("line", **tools.section(seis, [[0, 0], [90, 190], [190, 50]]))      # arbitrary section
v.add_points("well-1", well_xyz, values=gamma, cmap="viridis", size=6)
v.add_lines("paths", [path_1, path_2], color="black", width=3)                # well paths
v.show()
```

- `add_volume` / `add_mask` take `name`, `cmap`, `clim`, `alpha`, `visible`, `interp`
  (`linear` / `nearest`), `excpt` (transparency rule) and `encoding`.
- A mask hides its smallest value (`excpt="min"`, the background of a label volume). With `nodata` it
  hides only the samples without a value; pass `excpt` to decide it yourself.
- A 4D array `(nx, ny, nz, 3|4)` or `(3|4, nx, ny, nz)` is an RGB(A) volume — e.g. three
  spectral bands or PCA features of a network — shown as stored colors (uint8 in
  [0, 255] or floats in [0, 1]); as a base volume or as an overlay. Where the stored alpha is
  below 1, what lies behind shows through.
- Several slices per axis can be placed with `pos`; each moves and hides independently.
- Lines (`add_lines`) are one polyline `(n, 3)` or a list of them: well paths, rays,
  fibers. `values`, `colors` and `attributes` are per vertex (one array, or one per line);
  a pick gives the nearest vertex.
- Line `width` and point `size` are screen pixels by default, the same at any distance.
  With `units="samples"` they are in samples of the first axis and grow when zooming in,
  e.g. a well drawn 3 traces wide to compare with a section up close.
- The first camera takes in the objects too: once they have loaded, the view is fitted again
  to the volume and every visible object reaching beyond it (whole wells beside a cut of the
  survey), unless the camera was moved, restored or given a `distance` before.
- Text labels: `labels=[...]` on `add_lines` (one per line, at its first vertex, e.g. well
  names at the heads) or `add_points` (one per point). Hidden until `show_labels=True` or
  the "labels" switch in the page; a label that would overlap another is left out.
- `dataset.update_arrays(id, positions=..., values=...)` replaces arrays of an existing
  mesh, point set or line set in place (same vertex count): only those arrays are sent and
  patched on the GPU, for simulations and deforming models updated every step.
- Meshes can carry a texture: `uv` per vertex and `texture` as a `(h, w)` value grid
  (colored with the mesh `cmap` / `clim`, picked by value) or an `(h, w, 3|4)` image, e.g. a
  section on an oblique plane or a map draped on a horizon. `edges=True` outlines the
  triangles over the faces; `wireframe=True` draws only the lines.
- `update_scene(clip={...})` cuts the scene to a box of sample ranges and/or one plane
  (slices too, unless `slices=False`); **Settings → Clip**. The box also limits what is read
  (see the clip box below); the plane only what is drawn.
- Translucent points, lines and meshes blend per pixel by default, so overlapping surfaces
  look right from any side.
- `add_points(..., edl=True)` shades a point cloud by eye-dome lighting, to see its shape
  without normals.
- Volume rendering: `update_scene(volume=dict(enabled=True, opacity=[0.6, 1], density=0.2))`
  ray-marches the base layer (from the preview, up to 160 samples per axis) with its
  colormap; opacity ramps over the clim range (`symmetric` for amplitudes, `invert` for low
  values); it stops at slices and opaque objects and follows `clip`. **Settings → Volume
  rendering**.
- Meshes take up to 8 extra per-vertex layers (`add_mesh_layer`), drawn in order over the
  mesh colors, each with its own `cmap`, `clim`, `alpha` and visibility — e.g. a channel
  mask over horizon amplitude. Colors are looked up per pixel, so a 0/1 mask keeps a sharp
  edge; NaN values are not drawn. Restyling a layer does not re-send the mesh.
- A large volume can open on a part of it: `Viewer(clip=dict(z=[0, 90]))` (sample indices
  kept, as `update_scene(clip=...)`). The clip box is also what is read: previews and slices
  cover only that part, at a finer preview step, and slices outside it are not read. Change
  it any time (`update_scene(clip=...)` or **Settings → Clip**); turning the clip off reads
  the whole volume again. `None` on a side means no limit (`z=[90, None]`). The value range is
  estimated from the first part; give `value_range=(lo, hi)` if other parts hold larger values. CLI: `--x-range START STOP` (and y, z). On a 3842 × 6429 × 1626
  float32 seisvol volume a quarter box per axis opens in 0.6 s (the whole volume: 8 s), and moving a
  time slice takes 1.4 s (whole volume: 52 s).
- Meshes are lit in display space (`lighting=dict(ambient=0.3, diffuse=0.7, specular=0.15)`)
  with a camera-following or fixed light; meshes coplanar with slices are drawn on top.
- A colorbar for one layer or value-colored mesh is shown on the right; choose it with
  `Viewer(colorbar=...)` or in **Settings → Colorbar**. For a layer with `classes={value: name}` it
  shows one named box per class instead of numbers, in the page and in figures (`colorbars=[...]`).
- Axes (off by default): `Viewer(axes=True)` shows ticks and numbers on three outer edges
  of the volume box (they move to the visible edges as the view turns), the axis names, grid
  lines on the back faces, the box frame and an orientation widget (bottom left; click an
  axis to look along it). A position label on each slice (`badges`) and slice outlines in
  the axis colors (`outlines`) are off until asked for. Every part can be turned on or
  off, e.g. `axes=dict(labels="index", badges=True, grid=False)`; `labels` picks
  data coordinates (`coordinates=` of the Viewer) or sample indices, `decimals` how many
  decimals coordinates have at least. Change them live with
  `update_scene(axes={...})` or in **Settings → Axes**; `geovox data.npy --axes [index]`.
  Text is drawn at the screen's pixel density and again at the resolution of a capture.
- The browser tab shows the dataset name (shortened; a comparison page joins the names with
  "vs"). `Viewer(title="Survey A")` sets it instead; `update_scene(title=...)` changes it live.

- At most 5 volume layers per dataset, the base volume included. Put classes into one label volume
  shown with `colormaps.discrete`; to hide a class, switch to a colormap where it is transparent.

## Colormaps

`cmap` is a name, a matplotlib `Colormap`, an array of colors or a list of colors; its alpha channel
is used by overlays and meshes. Besides every matplotlib name there are colormaps for seismic data and
attributes, such as `Petrel`, `od_seismic1` or `Porosity`: `colormaps.names()` lists them. `cmap={"x": ..., "y": ..., "z": ...}` gives the slices of each
direction their own. Helpers in `geovox.colormaps`:

| Helper | Use |
| --- | --- |
| `discrete(values, colors)` | One color per class |
| `with_alpha(cmap, alpha, hide="min" \| "max" \| [values])` | Overall opacity; hide the lowest or highest value, or some classes |
| `lines(n)` | Contour lines of a continuous volume, such as RGT |

## Layers of another spacing or extent

A layer may cover a part of the volume, or have fewer samples:

```python
v.add_volume(seismic)                                                  # 3842 x 6429 x 1626
v.add_mask(rgt, name="rgt", origin=(2, 54, 355), step=(2, 2, 1),       # 1918 x 3147 x 1121
           nodata=-9999)
```

- `origin`: the position of the layer's first sample, in samples of the volume. `step`: how many samples
  of the volume lie between two samples of the layer. Both are whole numbers, one per axis; each position
  shows the nearest sample.
- `nodata`: the value that means "no value here". It also works alone, and in `add_volume`. NaN always
  means that.
- Where a layer has no value nothing is drawn, and the layers above it stay visible; `sample` gives `None` and `stats` counts it as `invalid`.
  It is not mistaken for class 0. `stats` counts samples of the volume, so a sample of a coarser layer
  counts several times.
- 64-bit integers beyond 2^53 are refused in such a layer: number them anew.
- `dataset.add_layer(...)`, `client.add_layer(...)` and the MCP tool take the same options. New data for
  the layer (`refresh_layer`) must have the shape of the old and lies in the same place.
- Layers are shown at the spacing of the volume: use the finest data as the base volume.
- seisvol layers say where they lie, so they need none of this.

A rotated grid, or a spacing that is not a whole multiple, has to be resampled first.

## Surfaces from volumes and interpretations

The functions of `geovox.tools` return what `add_mesh` takes: `v.add_mesh("top", **tools.horizon(depth))`.

| Function | Result |
| --- | --- |
| `horizon` | A surface from a depth grid or scattered points (needs scipy), colored by amplitude (`volume=`), by any values, or by depth (`values="depth"`) |
| `isosurface` | A geobody or salt body. `margin` is the value outside the volume, so that bodies are closed at its border; `filter_sigma` smooths first. Needs scikit-image (and scipy for smoothing) |
| `section` | A vertical section along a polyline |
| `tube` | A pipe along a path, e.g. a well log: `radius` (in samples) and `values` may be one per position |
| `sample_volume` | The values of a volume at points, e.g. for `add_mesh_layer`. Integer data takes the nearest sample, floating-point data is interpolated in depth; for labels stored as floats pass `interp="nearest"` |
| `on_grid` | Data of another spacing or extent, read as a volume of a given shape (see [below](#layers-of-another-spacing-or-extent)) |

`colormaps.blend` bakes several value sets on one surface into fixed colors; `add_mesh_layer` keeps the
layers adjustable.

## Points and meshes without a volume

```python
v = Viewer(axes=True, axis_scales=(1, 1, -1),          # -1: the third axis points up
           coordinates=[dict(name="Easting", unit="m"), dict(name="Northing", unit="m"),
                        dict(name="Elevation", unit="m")])
v.add_mesh("top", vertices, faces, values=vertices[:, 2])
v.add_lines("well-1", well_xyz, values=md, cmap="turbo", width=4)
v.show()
```

The scene is the box around the objects at `show()`. Positions are used as they are: map
coordinates need no shifting or scaling. Objects added later at positions outside the box
are drawn too; the box stays. Everything that needs a volume (slices, overlays, `sample`,
`stats`, comparison pages) raises an error.

## Comparing datasets

```python
left = Viewer().add_volume(imp_a, cmap="Petrel")
right = Viewer().add_volume(imp_b, cmap="Petrel")
left.compare_with(right, grid=(1, 2), mode="grid", linked=True).show()
```

```bash
geovox a.zarr:imp --mask a.zarr:fault --compare b.zarr:imp b.zarr:fault --compare c.zarr:imp c.zarr:fault
```

**Grid** shows several datasets at once; **Single** enlarges one and steps through them with
`[` / `]`. Cameras and slices are linked by default; unlink them in the page to adjust one
view. Layer styles are per view. The datasets need the same shape and the same axis coordinates; the
grid shows four per page unless `grid=(rows, columns)` says otherwise.

**Swipe** puts two datasets in the same place, split by a divider: drag it (or focus it and use the
arrow keys) to compare a section before and after processing, e.g. what denoising removed and
whether events stay continuous, or the results of two workflows or models. Choose the two
in the toolbar; rotate, zoom and move slices as usual, both sides always follow. Start with it by
`mode="swipe"` or `--compare-mode swipe`. The page says so when the two sides use different color
ranges or colormaps, since their colors then do not compare: give both the same `clim`.
