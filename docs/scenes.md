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
- `norm="log"` colors by log(value), for values over decades (resistivity, permeability); also for points, lines and meshes. The colorbar
  then has log ticks. A clim from 0 or below starts at 1/1000 of its top. Slices of such a layer are sent in
  float16 instead of 8 bits, and volume rendering packs the logarithms, so low values keep their colors.
- `contours=[dict(interval=20)]` draws contour lines of a layer's values on its slices, e.g. lines of equal age of an RGT
  volume over the seismic: `add_mask(rgt, alpha=0, excpt=None, contours=[dict(interval=20, color="red", width=2)])`. `alpha=0` leaves
  only the lines. Up to four sets, each with `interval`, `offset`, `color` and `width` (screen pixels), changed live.
- `blend="add"` adds a layer's colors to those below instead of laying them over. An RGB blend of three attributes
  (e.g. three frequencies of a spectral decomposition): the volume on a black-to-red colormap, two masks on
  black-to-green and black-to-blue with `alpha=1, excpt=None, blend="add"`, each with its own clim, changed live
  without sending data again:

  ```python
  from matplotlib.colors import LinearSegmentedColormap
  ramp = lambda color: LinearSegmentedColormap.from_list(color, ["black", color])
  v.add_volume(f10, cmap=ramp("red"))
  v.add_mask(f25, "f25", cmap=ramp("lime"), alpha=1, excpt=None, blend="add", interp="linear")
  v.add_mask(f40, "f40", cmap=ramp("blue"), alpha=1, excpt=None, blend="add", interp="linear")
  ```
- A mask hides its smallest value (`excpt="min"`, the background of a label volume). With `nodata` it
  hides only the samples without a value; pass `excpt` to decide it yourself.
- A 4D array `(nx, ny, nz, 3|4)` or `(3|4, nx, ny, nz)` is an RGB(A) volume — e.g. three
  spectral bands or PCA features of a network — shown as stored colors (uint8 in
  [0, 255] or floats in [0, 1]); as a base volume or as an overlay. Where the stored alpha is
  below 1, what lies behind shows through.
- Several slices per axis can be placed with `pos`; each moves and hides independently.
- Lines (`add_lines`) are one polyline `(n, 3)` or a list of them: well paths, rays,
  fibers. `values`, `colors` and `attributes` are per vertex (one array, or one per line);
  a pick gives the nearest vertex. For very many short lines, such as the edges of a grid, give the vertices
  once and pairs of vertex numbers: `add_lines(id, vertices, segments=edges)`, as the faces of a mesh. An edge
  that two cells share is then sent and drawn once.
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
  mesh, point set or line set in place: only those arrays are sent, for simulations and
  deforming models updated every step. A mesh can get new triangles in the same way (`faces=...`), see
  [Results of other libraries](#results-of-other-libraries).
- Meshes can carry a texture: `uv` per vertex and `texture` as a `(h, w)` value grid
  (colored with the mesh `cmap` / `clim`, picked by value) or an `(h, w, 3|4)` image, e.g. a
  section on an oblique plane or a map draped on a horizon. `edges=True` outlines the
  triangles over the faces; `wireframe=True` draws only the lines.
- Meshes are lit smoothly, as rounded surfaces. `flat_shading=True` lights every triangle evenly, so that
  cells, blocks and faults keep their sharp edges. It is also quicker for a mesh that changes all the time.
- `update_scene(clip={...})` cuts the scene to a box of sample ranges and/or one plane
  (slices too, unless `slices=False`); **Settings → View**. The box also limits what is read
  (see the clip box below); the plane only what is drawn.
- Translucent points, lines and meshes blend per pixel by default, so overlapping surfaces
  look right from any side.
- `add_points(..., edl=True)` shades a point cloud by eye-dome lighting, to see its shape
  without normals. `size_by` names one of the `attributes` that scales the points
  (`attributes={"magnitude": m}, size_by="magnitude"`: a point is `size * m / m.max()`,
  and one of 0 or below is not drawn).
- Points, lines and meshes can carry several values (`attributes={"depth": d, "confidence": c}`). `color_by="confidence"` colors by
  one of them, `filter={"confidence": [0.7, None]}` shows only what lies in a range (up to four, all have to be met;
  `"values"` names the object's own values). Both change live, as do `cmap`, `clim` and `norm`, and nothing is sent again:
  5 million points take about 5 ms on a fast graphics card. What a filter leaves out cannot be clicked either. On a mesh and
  along lines the values are interpolated, so a filter cuts through a triangle, not around it.

  ```python
  v.add_points("events", xyz, attributes={"magnitude": m, "confidence": c, "day": t}, color_by="day", size_by="magnitude")
  await v.dataset().update_scene(objects=[{"id": "events", "color_by": "confidence", "filter": {"magnitude": [1, None]}}])
  ```
- `contours=[dict(source="z", interval=50)]` draws contour lines on a mesh, by `x`, `y`, `z` (in the units of the axes), its `values` or an
  attribute, whatever the surface is colored by: depth contours over amplitude. Where lines would run into each other they fade out.
- `segment_values` / `segment_colors` on `add_lines` give one value or color per segment, one less than vertices per line:
  well intervals and rock units keep their sharp ends.
- `clip=False` on an object (live `objects=[{"id": ..., "clip": False}]`) keeps it whole where the scene is clipped: a well through a cut-away volume.
- Volume rendering: `Viewer(volume_rendering=True)`, with options
  `volume_rendering=dict(opacity=[0.6, 1], density=0.2)`, live `update_scene(volume=...)`, CLI `--volume-rendering`:
  ray-marches the base layer (or `layer`) with its colormap and `norm`, from every sample of the volume or of the clip box; opacity ramps over the clim range (`symmetric` for amplitudes, on by default when clim is about centered on zero; `invert` for low
  values); it stops at slices and opaque objects and follows `clip`. All these samples go to the graphics
  card, one byte each: 200 million are read in seconds on the same computer, and over a slow connection the transfer is
  what takes time. They are read once, in blocks that appear as they come, while everything else goes on. A file with
  coarser levels (seisvol) shows one of them first. A card that is too slow for all samples takes longer steps
  while you turn the scene, and all of them again when it rests and in saved pictures.
  `mode` draws it as a translucent cloud (`"blend"`, the default), as the largest value along each ray (`"mip"`, e.g.
  fault or channel probability) or as an opaque lit surface where the opacity ramp starts (`"iso"`, `opacity[0]`;
  drag it to move the surface, without sending data again). Values are kept at 8 bits on the card, so an iso surface
  over a smooth field shows fine terraces.
  A volume that does not fit is an error; clip the scene to a part, or show a thinned volume. Its switch and values are in
  **Settings → View** once it has been on.
- Meshes take up to 8 extra layers of values, per vertex or per triangle (`add_mesh_layer`), drawn in order over the
  mesh colors, each with its own `cmap`, `clim`, `alpha` and visibility — e.g. a channel
  mask over horizon amplitude. Colors are looked up per pixel, so a 0/1 mask keeps a sharp
  edge; NaN values are not drawn. Restyling a layer does not re-send the mesh.
- A large volume can open on a part of it: `Viewer(clip=dict(z=[0, 90]))` (sample indices
  kept, as `update_scene(clip=...)`). The clip box is also what is read: previews and slices
  cover only that part, at a finer preview step, and slices outside it are not read. Change
  it any time (`update_scene(clip=...)` or **Settings → View**); turning the clip off reads
  the whole volume again. `None` on a side means no limit (`z=[90, None]`). The value range is
  estimated from the first part; give `value_range=(lo, hi)` if other parts hold larger values. CLI: `--x-range START STOP` (and y, z).
  A time slice of a 3842 × 6429 × 1626 float32 seisvol volume on a hard disk is complete after about
  20 s the first time; in a box of a quarter per axis after about 1.4 s.
- Meshes are lit in display space (`lighting=dict(ambient=0.3, diffuse=0.7, specular=0.15)`)
  with a camera-following or fixed light (`dynamic_light=False`), which comes from `update_scene(interaction={"light_direction": [1, 0, 0.5]})`:
  x, y, z with z up; a low light brings out small steps of a horizon. Meshes coplanar with slices are drawn on top.
- A colorbar for one layer or value-colored mesh is shown on the right, its name upright beside the numbers; choose it with
  `Viewer(colorbar=...)` or in **Settings → Axes and colorbar**. For a layer with `classes={value: name}` it
  shows one named box per class instead of numbers, in the page and in figures (`colorbars=[...]`).
  Large and small numbers share a power of ten: 1,520,000 is 1.52 under a ×10⁶ on top of the bar.
- Axes (off by default): `Viewer(axes=True)` shows ticks and numbers on three outer edges
  of the volume box (they move to the visible edges as the view turns), the axis names, grid
  lines on the back faces and an orientation widget (bottom left; click an axis to look along
  it). The box frame (`frame`), a position label on each slice (`badges`) and slice outlines in
  the axis colors (`outlines`) are off until asked for. Every part can be turned on or
  off, e.g. `axes=dict(labels="index", badges=True, grid=False)`; `labels` picks
  data coordinates (`coordinates=` of the Viewer) or sample indices, `decimals` how many
  decimals coordinates have at least; `north` adds a north arrow beside the widget (off by default):
  `axes=dict(north=30)` when north points 30° from the x axis toward the y axis. Change them live with
  `update_scene(axes={...})` or in **Settings → Axes and colorbar**; `geovox data.npy --axes [index]`.
  Text is drawn at the screen's pixel density and again at the resolution of a capture.
- Text size: the same number of pixels looks smaller on some systems and screens. `axes=dict(font_size=18)` or, live,
  `update_scene(axes={"font_size": 18})` sets it for the axes, the labels of points and lines and the colorbar together
  (6 to 48, default 12), in the page, images, PDFs and exported HTML. It has no control in Settings; an AI agent can
  set it when asked for larger text. `Viewer(axes=...)` with a dict also shows the axes: add `visible=False` to keep them hidden.
- The browser tab shows the dataset name (shortened; a comparison page joins the names with
  "vs"). `Viewer(title="Survey A")` sets it instead; `update_scene(title=...)` changes it live.

- `add_volume` and `add_mask` take arrays or paths: `.npy`, `.zarr`, SEG-Y, and seisvol layers such as
  `survey.slmdb/rgt/v1`. With a path, `add_volume` also takes the coordinates the file holds, unless
  `Viewer(coordinates=...)` gives them.
- At most 5 volume layers per dataset, the base volume included: see
  [More than five layers](#more-than-five-layers).

## Your data: anything indexed like a NumPy array

A volume or overlay is any object with

- `shape`: three numbers, `(x, y, z)`;
- `dtype`: a NumPy type;
- `data[key]` with whole numbers and slices, such as `data[120, 0:500, 200:300]`, or `data[::8, ::8, ::8]` for the preview. It
  returns the values as an array, as NumPy does.

NumPy arrays, `np.memmap`, Zarr arrays and HDF5 datasets (`h5py`) have this already and are passed as they are:

```python
v.add_volume(zarr.open("survey.zarr")["amplitude"], name="amplitude")
v.add_mask(h5py.File("result.h5")["fault"], name="fault", cmap="jet")
```

Everything else takes a few lines. Here a volume that is stored nowhere; the values are computed for the slice you
look at:

```python
class Layers:
    shape = (2000, 3000, 1500)
    dtype = np.dtype("f4")
    grid = np.broadcast_arrays(*np.ogrid[:2000, :3000, :1500])      # x, y, z of every sample; takes no memory

    def __getitem__(self, key):
        x, y, z = (g[key] for g in self.grid)
        return np.sin(z / 9 + np.sin(x / 200) * 4 + np.cos(y / 300) * 5).astype("f4")

v.add_volume(Layers(), name="layers")
```

In the same way you can wrap another file format, a remote store, a model that predicts one slice at a time, or two copies
of a volume of which one is faster for time slices.

geovox reads slice by slice, from background threads, and never asks for the whole volume at full resolution. How
fast that is depends on the object. Two attributes are optional and help to choose good pieces: `chunks` (as in Zarr and
HDF5) and `strides` (as in NumPy).

For common files a path is enough ([Opening files](open-files.md)). These readers are a convenience on top of the same
interface.

### Coarser copies (levels of detail)

Many large volumes are stored with coarser copies of themselves, for example a Zarr group with the samples in `"0"` and one
value for 4 × 4 × 4 samples in `"2"`. With them the preview needs no pass through the whole volume, and a slice that takes
long to read is [clear at once](gallery/levels.md), before its samples are there. seisvol files bring this along. For every
other store you say where the copies are, because each one arranges them in its own way. This class is all it takes:

```python
import numpy as np
import zarr

class Levels:
    """A volume that is stored at several spacings: {1: all samples, 4: one value for 4 x 4 x 4 samples, ...}"""

    def __init__(self, arrays):
        self.arrays, full = arrays, arrays[1]
        self.shape, self.dtype, self.chunks = full.shape, full.dtype, full.chunks
        self.lods = tuple(s for s in arrays if s > 1)               # the coarser spacings there are

    def level(self, spacing):
        """The coarsest one that is fine enough"""
        return max(s for s in self.arrays if s <= spacing)

    def __getitem__(self, key):
        """The samples; a preview, such as data[::32, ::32, ::32], from a coarser copy"""
        steps = [k.step or 1 for k in key if isinstance(k, slice)]
        return self.read(key, min(steps) if len(steps) == 3 else 1)

    def read(self, key, spacing):
        """data[key], where a copy of this spacing is good enough. The key counts samples of the full volume"""
        s = self.level(spacing)
        if s == 1:
            return self.arrays[1][key]
        places = [np.arange(*k.indices(n)) if isinstance(k, slice) else k for k, n in zip(key, self.shape)]
        return self.arrays[s].oindex[tuple(np.minimum(p // s, n - 1) for p, n in zip(places, self.arrays[s].shape))]

    def probe(self):
        """Some samples as they are, for the range of the values: those of a coarser copy are averaged"""
        return self.arrays[1][self.shape[0] // 2]

store = zarr.open_group("survey.zarr", mode="r")
v.add_volume(Levels({1: store["0"], 4: store["2"]}), name="amplitude")
```

The arrays may come from anywhere: other files, HDF5 (without `oindex`: index one axis after the other), a remote store.
What geovox looks for:

| | | If it is missing |
| --- | --- | --- |
| `lods` | The spacings of the coarser copies, such as `(4, 8)` | No copy is used |
| `read(key, spacing)` | `data[key]`, where a copy of this spacing is good enough. The key counts samples of the full volume, and the result has the shape of `data[key]` | With `lods`: an error when the volume is added |
| `chunks_at(spacing)` | The chunks of that copy, to judge how long it takes to read: `(samples of the full volume that one covers, per axis; number of values in it)` | The copies count as stored in chunks of the same size as `chunks`, which is usual |
| `probe()` | Some samples as they are | The range of the values comes from averaged ones and is too small |

`origin`, `step` and `nodata` of a layer work with such data as well. `data[key]` for a slice has to return the samples themselves: they replace the copy, so what is shown in the end is the data.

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

## More than five layers

A dataset shows at most 5 volume layers, because each takes 3 of the 16 textures every browser offers.

**Masks and classes** fit into one layer:

```python
labels = tools.merge_labels([(channel, 1),               # where channel > 0
                             (fault_probability, 2, 0.5)])   # where the probability > 0.5
v.add_mask(labels, name="labels", alpha=0.8,
           cmap=cm.discrete([0, 1, 2], ["white", "gold", "red"]),
           classes={1: "channel", 2: "fault"})
```

- Parts are arrays or paths. Nothing is copied: each slice is merged when it is read, so the parts may be
  larger than memory.
- Where parts overlap the later one is shown: put the most important last.
- `(facies, None)` keeps the numbers of a volume that already has several classes.
- The classes share one opacity. To hide one, switch to a colormap where it is transparent:
  `cm.with_alpha(cmap, 1, hide=[2], clim=(0, 2))`, with the `clim` of the layer.

**Continuous data** (probabilities, attributes) cannot be merged. Show it in a second linked view,
`left.compare_with(right)`, or let one layer show them in turn with `dataset.refresh_layer`.

## Surfaces from volumes and interpretations

The functions of `geovox.tools` return what `add_mesh` takes: `v.add_mesh("top", **tools.horizon(depth))`.

| Function | Result |
| --- | --- |
| `horizon` | A surface from a depth grid or scattered points (needs scipy), colored by amplitude (`volume=`), by any values, or by depth (`values="depth"`) |
| `isosurface` | A geobody or salt body. `margin` is the value outside the volume, so that bodies are closed at its border; `filter_sigma` smooths first. Needs scikit-image (and scipy for smoothing) |
| `section` | A vertical section along a polyline |
| `tube` | A pipe along a path, e.g. a well log: `radius` (in samples) and `values` may be one per position |
| `sample_volume` | The values of a volume at points, e.g. for `add_mesh_layer`. Integer data takes the nearest sample, floating-point data is interpolated in depth; for labels stored as floats pass `interp="nearest"` |
| `on_grid` | Data of another spacing or extent, read as a volume of a given shape (see [above](#layers-of-another-spacing-or-extent)) |
| `merge_labels` | Several masks or label volumes as one label volume (see [above](#more-than-five-layers)) |

`colormaps.blend` bakes several value sets on one surface into fixed colors; `add_mesh_layer` keeps the
layers adjustable.

## Results of other libraries

geovox does not compute isosurfaces, smooth meshes or cut grids. Every library that does returns vertices and triangles,
and these are what `add_mesh` takes, without a conversion (pictures: [Meshes and grids](gallery/meshes-and-grids.md)):

```python
v.add_mesh("body", vertices, faces, color="orange")                  # (n, 3) and (m, 3)
v.add_mesh("top", vertices, faces, values=depth, cmap="viridis")     # one value per vertex, blended in between
v.add_mesh("units", vertices, faces, face_values=unit, cmap="Set2")  # one value per triangle, constant over it
```

`colors` and `face_colors` take RGB(A) colors instead. Triangles share their vertices in all cases; there is no need to
duplicate them for values that jump from one triangle to the next. NaN is not drawn. `add_mesh_layer` takes `values` or
`face_values` as well. A click on the mesh gives the number of the triangle and its `face_values`. Polygons with more corners
are split into triangles, which mesh libraries do in one call.

**A new result replaces the old one in place**, also when it has other triangles. The style, the camera and everything
else stay, and only the arrays you give are sent:

```python
vertices, faces, *_ = measure.marching_cubes(salt, 0.7)                         # another threshold
await dataset.update_arrays("body", positions=vertices, faces=faces)
await dataset.update_arrays("units", faces=faces[keep], face_values=unit[keep])  # some cells switched off
await dataset.update_arrays("top", values=new_depth)                            # new values, same mesh
```

What goes with a changed number of vertices or triangles has to be given too; a missing array is named in the error.

### Unstructured grids

A grid of tetrahedra, hexahedra or other cells is seen from outside: what is drawn is the surface of the cells you want
to see. A mesh library extracts it, or NumPy does. Here a grid of tetrahedra, cut open, with one porosity per cell:

```python
# points (n, 3); cells (m, 4): the corners of every tetrahedron; porosity (m,)
inside = points[cells].mean(axis=1)[:, 1] > 4_200_000                       # the half that is kept
cells, porosity = cells[inside], porosity[inside]

sides = cells[:, [[0, 1, 2], [0, 1, 3], [0, 2, 3], [1, 2, 3]]].reshape(-1, 3)
_, first, count = np.unique(np.sort(sides, axis=1), axis=0, return_index=True, return_counts=True)
outer = first[count == 1]                                                   # a side of one cell only is outside

v.add_mesh("grid", points, sides[outer], face_values=porosity[outer // 4], cmap="turbo", edges=True)
```

A threshold is the same with another `inside`. For another cut, compute it again and send `faces` and `face_values` with
`update_arrays`.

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

**Grid** shows several datasets side by side ([video](gallery/side-by-side.md)). Cameras and slices are linked by default; unlink them in the
page to adjust one view. Layer styles are per view. The datasets need the same shape and the same
axis coordinates; the grid shows four per page unless `grid=(rows, columns)` says otherwise.

**Single** enlarges one dataset and is made for *blink comparison* ([video](gallery/blink-comparison.md)): `[` and `]` (or **Previous** and
**Next**) swap the data in the same place, with the same camera and the same slices. What is equal
stands still, what differs blinks, so small changes show that are easy to miss side by side: a
shifted event, a fault that ends elsewhere, a weak reflection that is gone. It goes through the
datasets of one grid page, e.g. the versions of a processing flow or the results of several models,
and each may have overlays, horizons and bodies of its own. Turn the scene or move a slice at any
time and go on switching. Give all the same `clim`, or the colors blink too. Start with it by
`mode="single"` or `--compare-mode single`.

**Swipe** ([try it](gallery/swipe.md)) puts two datasets in the same place, split by a divider: drag it (or focus it and use the
arrow keys) to compare a section before and after processing, e.g. what denoising removed and
whether events stay continuous, or the results of two workflows or models. Choose the two
in the toolbar; rotate, zoom and move slices as usual, both sides always follow. Start with it by
`mode="swipe"` or `--compare-mode swipe`. The page says so when the two sides use different color
ranges or colormaps, since their colors then do not compare: give both the same `clim`.
