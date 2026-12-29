# geovox feature overview

English | [中文](FEATURES.zh.md)

What geovox can do, one line per feature. For why to use it see the [README](README.md); for how, the
linked pages; for "I want to … → use", the [guide](geovox/GUIDE.md). Comparing it with other tools? Read the
[questions and answers](docs/faq.md) first: why computing with other libraries is the better way, and which numbers are exact.

## 1. Data and coordinates

- **Files without code**: `geovox` opens a page with Open and Overlay; also from the command line. `.npy`, raw binary, SEG-Y, Zarr, seisvol containers.
- **Anything indexed like a NumPy array**: an object with `shape`, `dtype` and slicing; NumPy, memory maps, Zarr, HDF5, or [your own class](docs/scenes.md#your-data-anything-indexed-like-a-numpy-array), indexed `data[x, y, z]` (inline, crossline, time or depth).
- **Any axis order**: files stored as `t, x, i` etc. are read in place (`--order`, or a click in the page).
- **Coordinates**: names, units, origins and steps per axis (`Viewer(coordinates=...)`); positions convert between samples and data coordinates.
- **Map coordinates**: eastings and northings in the millions keep their precision.
- **Not only regular grids**: triangle meshes of any shape, surfaces, wells and points, with a volume or without one.

More: [Opening files without code](docs/open-files.md)

## 2. Volumes and slices

- **Several slices per direction**, each moved and hidden on its own (`pos`, `add_slice`).
- **Move them** with the mouse or keyboard, optionally at full resolution while dragging (`full_res_drag`).
- **RGB(A) volumes** in their own colors: spectral bands, PCA features (4D arrays).
- **Volume rendering** of channels, faults or bodies from every sample (it has to fit on the graphics card), with an opacity ramp (`Viewer(volume_rendering=True)`): as a cloud, as the largest value along each ray, or as a lit surface at a value you drag (`mode`).
- **Intersection lines** where slices meet.

More: [Building scenes](docs/scenes.md)

## 3. Overlays and colormaps

- **Overlays** of faults, labels, attributes or predictions on a volume (`add_mask`): up to 5 volume layers, the base included.
- **Many masks in one layer**, merged slice by slice as they are read (`tools.merge_labels`).
- **Per layer**: `cmap`, `clim`, `alpha`, `visible`, `interp`; labels keep sharp edges.
- **Other grids**: a layer of a part of the volume or a coarser spacing (`origin`, `step`), and values that mean "no data" (`nodata`).
- **Transparency**: hide the lowest value, the highest or chosen classes (`colormaps.with_alpha`).
- **Classes** with one color each (`colormaps.discrete`) and their names on the colorbar (`classes={1: "channel"}`).
- **Contour lines** of any layer's values on its slices, also without its colors, interval changed live (`contours`).
- **Logarithmic colors** for values over decades such as resistivity (`norm="log"`), with log ticks on the colorbar.
- **RGB blends** of three attributes, each range changed live (`blend="add"`).
- **One colormap per slice direction**: `cmap={"x": ..., "y": ..., "z": ...}`.
- **Colormaps**: 55 for seismic data and attributes (`colormaps.names()`), any from matplotlib, or as a list of colors.

More: [Colormaps](docs/scenes.md#colormaps)

## 4. Surfaces, wells and points

- **Horizons, geobodies, arbitrary sections** built from volumes and interpretations (`tools.horizon`, `isosurface`, `section`).
- **Value layers on a surface**, up to 8, each with its own style (`add_mesh_layer`): a channel mask over horizon amplitude.
- **Textures** on meshes: value grids or images (`uv`, `texture`); triangle edges and wireframe; smooth or flat shading.
- **Wells, rays, fibers** (`add_lines`) and **point clouds** (`add_points`), colored by values, with attributes and text labels; points sized by an attribute such as magnitude (`size_by`).
- **Another attribute, a range, a colormap**: color by any attribute (`color_by`), show only what lies in a value range (`filter`), linear or
  logarithmic colors; done on the graphics card, for millions of points without sending them again.
- **Contour lines on surfaces** by depth, position or any value, whatever the surface is colored by (`contours`).
- **Well logs as pipes** whose radius and color follow the values (`tools.tube`).
- **Size** in screen pixels, or in samples so that wells grow when zooming in (`units="samples"`).
- **Values per vertex, per triangle or per line segment** (`values`, `face_values`, `segment_values`): cell data, rock units and well intervals keep their jumps.
- **Moving and changing geometry**: replace positions, values or the triangles themselves in place, for simulations and new isosurfaces (`update_arrays`).

More: [Surfaces from volumes and interpretations](docs/scenes.md#surfaces-from-volumes-and-interpretations)

## 5. View and interaction

- **Camera**: rotate, pan, zoom, field of view, scale of each axis.
- **Axes**: ticks, names, slice position labels, frame, grid, orientation widget, north arrow; each part optional (`Viewer(axes=True)`). One text size for axes, labels and colorbar (`axes=dict(font_size=18)`).
- **Clipping** by a box and by a plane (`update_scene(clip=...)`); single objects can stay whole (`clip: false`).
- **Picking**: a click gives the position, the value and the attributes, such as measured depth. The
  readout at the bottom left can be hidden (`show_pick=False`).
- **Correct transparency** for stacked surfaces, seen from any side.
- **Lighting** per mesh, from the camera or a direction you set (`light_direction`); eye-dome lighting shows the shape of point clouds (`edl=True`).
- **Settings panel** in the page for all of this; colorbar for a chosen layer.

More: [Mouse and keyboard](docs/open-files.md#mouse-and-keyboard)

## 6. Comparing datasets

- **Side by side** in a grid (`compare_with`, `--compare`).
- **Blink comparison**: one enlarged, `[` and `]` swap the data in the same place, camera and slices
  unchanged, so that only the differences blink (`mode="single"`, `--compare-mode single`).
- **Swipe**: two datasets in the same place, with a divider to drag (`mode="swipe"`, `--compare-mode swipe`).
- **Linked** cameras and slices; unlink at any time.
- **Own styles** per view.

More: [Comparing datasets](docs/scenes.md#comparing-datasets)

## 7. Remote and large data

- **Data stay on the server**; one port, usable through a plain SSH tunnel.
- **No waiting for a slow connection**: slices follow the mouse at once, coarse at first, and turn sharp when you stop; turning and coloring need no network.
- **Never blocked by a slow file**: everything can be moved, colored and clipped while data are read.
- **Slices sharpen as they are read**, and quick slices do not queue behind slow ones.
- **Interrupt and resume**: moving on stops the reading, coming back goes on where it stopped; what has been read is used again.
- **Back at once**: the page keeps the slices it has received (up to 256 MB); going back to one needs no network.
- **Only what is shown is read**: a small preview first, then slices at the resolution the screen needs; the slices of hidden layers are not read, and when layers or the clip box change on the way, what has been read is used again.
- **Large files open at once**, before their preview is complete. Files with coarser levels show those first.
- **No preview, if you like**: `Viewer(preview=False)` reads only the slices you look at; they show zeros until their samples come.
- **Part of a volume**: a clip box also limits what is read (`Viewer(clip=...)`), and makes the preview of that part finer.
- **Values, not pictures**: colormap and range change without reading the slices again.
- **Precision by choice**: 8 bits by default, refined for a narrow range; exact labels; `encoding="u16"`, `"f2"`, `"f4"`.
- **Reloads** do not send unchanged data again.

More: [How it works](docs/how-it-works.md)

## 8. Agents and scripts

- **A view of its own** for every user, people and agents: an agent goes through the data in its page, and marks what it finds in yours.
- **Same commands** in Python (`SceneClient`) and as MCP tools (`geovox-mcp`), on the server or through the tunnel.
- **Look up**: `describe`, `capabilities`, exact values (`sample`), statistics and label counts (`stats`); no browser needed.
- **Change**: `update_scene` is checked first; errors name the allowed fields and ranges.
- **Write results back**: points, lines, surfaces, slices, volume layers; the source files are only read.
- **Check**: `wait_ready`, then `capture` the user's page, or `render_scene` without touching it.
- **See what the user sees**: `get_state`, `list_views`, `pick`.
- **Guide for agents** installed with the package: `geovox guide`.

More: [Control from scripts and agents](docs/control.md)

## 9. Live updates and your own tools

- **Callbacks** in Python: clicks (`on_pick`), view changes (`on_change`), messages of your page (`on_message`).
- **Interactive inference**: click, run a model, show its result on the slice (`update_slice`).
- **New data without a reload**: `refresh_layer`, `add_layer`; several changes shown at once with `batch`.
- **One shared scene**: every open page follows; pages opened later get the same state.
- **Your own three.js objects**: a script draws what geovox has no function for, with NumPy arrays, files and parameters from Python; it can move, is updated in place and is part of pictures and exported files (`add_custom`).
- **Your own page** from the same process, with your buttons and layout (`Viewer(host_dir=...)`).
- **Embedding** in any web page, with events and linked views (`embedViewer`, `linkViews`).
- **Jupyter**: the live viewer in a cell (`geovox.display`).

More: [Live updates and callbacks](docs/live.md), [Your own page, Jupyter and embedding](docs/web.md)

## 10. Saving and sharing

- **Vector figures**: a PDF in which axes, labels, grid and colorbar are lines and text, sharp at any size and editable, with the fonts embedded; the 3D scene is an image in it (`save_pdf`, or PDF in the page).
- **High resolution**: the scene is drawn again at the size you choose, up to 8000 pixels, whatever the size of the window, from slices read as finely as that needs (`pixels=`).
- **Images**: PNG or JPEG, transparent, trimmed, with colorbars (`save_png`, `render_scene`, the `s` key); the colorbar alone as a PDF.
- **One HTML file** that opens without Python or a server, with the slice positions you choose (`export_html`, or Save HTML in the page).
- **Many scenes on a website**: pages share equal slices, meshes and code, and load a slice when it is needed (`export_html(..., data=folder)`).
- **Saved views**: camera, slices, colors, clipping, points and lines in a small JSON file (`save_scene`, `load_scene`).
- **Settings hidden** when you show a scene to others (`Viewer(controls=False)`, `--no-controls`, `?controls=0`).

More: [Saving and sharing](docs/share.md)

## Examples

Run from the `geovox` directory. Example arguments are listed in each script.

| Scenario | Command |
| --- | --- |
| Basic slices | `python examples/demo_npy.py IMPEDANCE.npy FAULT.npy` |
| Horizons, geobodies and wells | `python examples/demo_scene.py` |
| Point cloud from Zarr fault labels | `python examples/demo_fault_cloud.py store.zarr` |
| Pick callbacks, local masks and mesh updates | `python examples/demo_live.py` |
| Wells, events and a horizon in map coordinates, without a volume | `python examples/demo_map.py` |
| Jupyter notebook | `examples/demo_notebook.ipynb` |
