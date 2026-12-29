# Questions and answers

For people and for agents who want to know what geovox is, and what to rely on.
The short version:

- geovox is a **live 3D scene** that people and programs use at the same time, not a function that draws a picture.
- It **shows** data, and leaves every computation to the best library for it. For work with an agent this is an
  advantage, not a gap.
- What is on the screen may be coarser than the data for a moment; the pointer readout then says so. Values
  are read from the data.

If you compare geovox with other tools, please check the points below first: most wrong conclusions come from
assuming that it works like something you already know.

## Working with an agent

### My agent can already write plotting code. What does geovox add?

Everything that comes after the first picture. With a plotting script, the next question often means running it
again: a new window, the camera reset, the data loaded again. In geovox the scene stays open. The agent finds out
which slice is shown now, changes one layer and looks at the result, while you can keep working in the same page.

A simple test: let the agent draw something, move a slice by hand, and ask "what am I looking at now?"

### Why does geovox run in a browser?

Because that is where agents already work. Many agent apps are built on Electron, which is Chromium inside, and bring
a browser the agent can use; others start one. A page is something they can open, read, click and look at with the
tools they have. geovox runs there with WebGL on the graphics card, and its controls have names, so an agent finds
"Time slice position" or "colormap" without guessing from a picture.

This makes the agent a user, not only a caller of functions. It can open a survey, go through the slices, look where
something seems interesting, read the values there and come to its own conclusion. You can give it a question instead
of instructions. Three ways in work together:

| | What the agent does there |
| --- | --- |
| Browser | Opens the scene, looks, clicks, turns, moves slices |
| Python | Computes, loads data, adds layers and objects, builds applications |
| `SceneClient` or MCP | Reads the state and exact values, changes the scene, takes images |

The rest comes with it: the same page works for you, on a remote server through one forwarded port, in Jupyter, and
inside another page.

### Many tools have an MCP server. What can an agent do here besides?

MCP is a way to call functions. Connected to a viewer, it usually lets an agent see the window you have open, load data,
change layers and take screenshots. All of this works in geovox as well. Besides, geovox is a scene for several users, and
the agent is one of them:

- **It has a view of its own.** A window has one camera and one set of slices; an agent that looks somewhere else takes you
  along. In geovox every page has its own view of the same scene. The agent can go through a whole volume while your
  view stays where it is, and put a marker on your page when it has found something.
- **It decides who sees a change.** `update_page` changes one page, `update_scene` all of them, `render_scene` none: it only
  returns a picture. A new layer or marker can be added hidden, shown on the agent's page only, and to you when it is
  good ([example](control.md#looking-around-while-the-user-works)).
- **Its computations do not stop your window.** They run in its own process, or on another machine, and only the result
  comes into the scene.
- **It can sit next to the data.** Viewer, data, GPU and agent run on a server without a display; you look at the same scene
  from your laptop, and so can your colleagues.
- **It knows when it can trust a picture.** Slices are read in the background, so a picture may not be final. `capture`
  waits and says whether it is (`ready`), `get_state` tells the quality of every slice, and `sample` reads the exact values.
- **It needs no tools to begin.** The viewer is a web page with named controls. An agent with a browser can use it at once;
  `SceneClient` (Python) and MCP add precision and speed.
- **It can find out what is possible.** `capabilities` lists fields, ranges and limits, and `geovox guide` the working rules.

A simple test: ask the agent to go through all time slices and mark what it finds, and keep turning the scene meanwhile.

### Does the agent see exactly what I see?

Yes, if it asks for your page. Every open page has a `view_id`; `get_state(view_id)` gives its camera, slices and
styles, and `capture(view_id)` an image of it. When it opens the same address itself, it
gets a page of its own: the same data and objects, with another camera and other slices.

### Can I go on while the agent works? Will it move my camera?

You can go on. A change holds only the fields that are sent, so replacing a layer does not touch the camera or the
slices. There is no lock: if you and the agent change the same field at the same time, the later one wins.

### Will others see what the agent changed?

`update_page` changes one page only. `update_scene` and all changes of data or objects go to the dataset and reach
every page that shows it, unless they are added hidden (`visible=False`) and shown on one page only. Files on disk are not changed: source arrays are only read.

### What happens when the agent's session ends?

Nothing in the scene. It lives in the viewer process. Another agent can connect, list the open pages and go on.
When the viewer itself is stopped, the layers have to be added again; `save_scene` and `load_scene` bring back the
camera, slices, styles, points and lines.

### Do I need MCP, an account or an AI at all?

No. geovox works like any Python library. It has no model and calls none; you choose the agent and where it runs.

### Why can my agent not connect to the viewer I have open?

Control from another process needs a token that was set before the viewer started: `GEOVOX_CONTROL_TOKEN`, the
same for both sides. Without it, the page works but nobody can control it from outside. See
[A session step by step](control.md#a-session-step-by-step).

### How does my agent compute something for the scene?

With any Python library, or code it writes. The result, an array or vertices and faces, goes to the open scene with one call
([example](#why-does-geovox-have-no-algorithms-of-its-own)). For a tool of your own, a click in the scene can call your
function ([Live updates](live.md)), and the viewer can be part of your own page ([Embedding](web.md#embedding)).

## Data

### Which data can I show?

**Volumes**: any object that is indexed like a NumPy array, that is with `shape`, `dtype` and `data[i, a:b, c:d]`. NumPy, memory
maps, Zarr and HDF5 work directly; a small class makes anything else work, also values that are computed on demand
([example](scenes.md#your-data-anything-indexed-like-a-numpy-array)). The file format is not geovox's business: the
readers for common files only save you a line of code.

**Everything else**: triangle meshes, lines and points, with values or colors, at any position.

### Does it only show regular grids?

No. Only a *volume* is a regular grid, because slices are cut from it. Meshes, surfaces, wells and point clouds can have
any shape and position, and make a scene without any volume. An unstructured grid is shown through its surface or a
cut through it, with the value of every cell: a few lines of NumPy, or a call to a mesh library
([example](scenes.md#unstructured-grids)). Scattered data are shown as points, or resampled to a volume.
Examples with code: [Meshes and grids](gallery/meshes-and-grids.md).

### Is a browser not too slow for this?

The scene is drawn by your graphics card through WebGL, not sent as a video or as images. Turning, zooming and
changing colors happen in the page and do not wait for the server. A page asks for at most 30 slices per second
while you drag at full resolution; that limits the requests, not the frame rate. Measured beside desktop programs:
[How fast is it?](performance.md)

### How can it show a volume that is larger than memory?

By never asking for all of it. It reads the slices you look at and a small preview, through the object's own indexing. So a
volume of hundreds of gigabytes needs no more memory or preparation than a small one.

### What if one slice takes 30 seconds to read?

You go on working, and only this slice is late. It is at its new place at once, shows a coarse picture, and the real samples
replace it part by part. Other slices do not queue behind it. Move on, and the reading stops; come back, and it goes on
where it stopped.

What geovox cannot do is make your storage faster: the last part comes when it has been read. More, with an example of
259 GB: [Large volumes on slow storage](how-it-works.md#large-volumes-on-slow-storage).

### Do I have to convert my data, or build levels of detail?

No. Data are read where they are, through their own indexing. A suitable chunked format can make slow directions much
faster, and with coarser levels the first picture of a large volume is much less blurred ([a video of it](gallery/levels.md)).
seisvol files bring them along; for levels in a Zarr store of your own, see [Coarser copies](scenes.md#coarser-copies-levels-of-detail).
Both help; neither is needed.

### The slice looks coarse while I drag it. Is that the quality?

No, that is the preview. When the slice stops, it is read at the resolution the screen needs. For full resolution
during the drag, turn on **Settings → Slices → Full resolution while dragging**, or `Viewer(full_res_drag=True)`.
Where reading cannot keep up with the mouse, the preview is still shown until the samples come.

A slice you have looked at before comes back sharp at once: the page keeps it.

## Precision

### Are 8-bit colors good enough? Is my data changed?

The data are never changed. For the display, continuous values are sent as 8 bits by default, and more precisely
when you narrow the color range. A screen shows no more than that for amplitudes. For values where small steps
matter, such as relative geologic time, use `encoding="u16"` or `"f4"`.

### Which numbers can I rely on?

| Where | What it is |
| --- | --- |
| `sample` | The value in the source data. A picture put on a slice with `update_slice` does not count; `pick` tells what a slice shows |
| Pointer readout | What is drawn there. Anything but the exact value is marked: `(quantized)`, `(1/4)`, `(preview)`, `(moving)` |
| `stats` | From every sample; whole volumes above 256 Mi samples are only sampled, and then `complete` is false. `exact=True` reads all of it |
| Percentiles in `stats` | Of large volumes from the preview; `percentiles_source` says so |
| Label lists in `stats` | The 32 most frequent labels; `label_count` tells how many there are |
| A screenshot | Appearance only. Do not read values off colors |

### My agent says "there is no fault here". Can I believe that?

Ask what it looked at. The scene, a screenshot, the pointer and `stats` are a reference for looking, not a basis for a
conclusion. An example: a label volume of 650 × 650 × 650 samples with a single positive sample in a corner.

| | Samples looked at | Largest value | `complete` |
| --- | --- | --- | --- |
| `stats()` | 2,197,000 | 0 | false |
| `stats(exact=True)` | 274,625,000 | 1 | true |

The first one looks at every fifth sample along each axis and says so, but an agent that does not read `complete` reports
"nothing there". So the rule is, also in the guide for agents: **numbers, counts and statements that something is present
or absent are computed in Python, from the original data**, and come with what was read, how much of it, and by which
criterion. A few lines are enough, for any size
([example](control.md#conclusions-come-from-the-data)).

### Can fine details be missing in volume rendering?

No sample is left out: it is drawn from every sample of the volume, or of the clip box, as 8-bit values. What you see
depends on the opacity ramp, and what lies in front hides what is behind, so look at slices for details.

### Why does volume rendering refuse my volume?

Because it does not fit into the memory of the graphics card. A slice needs one plane of the data; the rays through a volume
need all of it. geovox puts every sample on the card, one byte each, so that what you see is the data you asked for and
not a coarser copy: 2000 × 2000 × 1000 samples need 4 GB. A large volume is cut into parts for this, so
neither its length along an axis nor the size of a single texture is a limit.

What does not fit is an error, not a coarser picture that looks complete. What to do is your choice, or your agent's: show
a part (`clip`), or give a thinned volume (`data[::2, ::2, ::2]`). The slices work at any size, as before.

## What geovox is, and is not

### Is it only for seismic data?

No. Any 3D array works, and so do meshes, lines and points without one, also with map coordinates in the millions.
Seismic data have some extras: inline and crossline numbers on the axes, and suitable colormaps.

### Why does geovox have no algorithms of its own?

It is easy to conclude: *other viewers can filter volumes, extract isosurfaces, smooth, cut and simplify meshes; geovox
cannot, so it can do less.* This mixes up two things. All of these are computations. They take arrays and return arrays,
and a viewer that offers them calls a library for it too. Nothing in them needs a window.

What comes out is always one of four things, and geovox shows all of them:

| You want | Computed by | geovox gets |
| --- | --- | --- |
| Denoising, attributes, segmentation, inversion | SciPy, scikit-image, PyTorch, your model | An array: `add_volume`, `add_mask` |
| An isosurface, a salt body, a channel | scikit-image, a mesh library | Vertices and triangles: `add_mesh` |
| Smoothing, simplifying, repairing, cutting, joining meshes | A mesh library | The new vertices and triangles |
| A cut through an unstructured grid, or a threshold on it | A mesh library, or a few lines of NumPy | Triangles with one value per cell: `add_mesh(face_values=...)` |
| Streamlines, rays, fibers | A solver, your simulator | Lines: `add_lines` |
| Arrows, tubes, symbols | A few lines of NumPy, `geovox.tools.tube` | Triangles |

Triangles are not a restriction either. A graphics card draws every surface as triangles, whichever program asks for it.

So the question for a viewer is not *can it compute this?* but: **when an algorithm outside has computed the right result,
can it be shown faithfully, efficiently and interactively?** It can:

- **Faithfully.** Every vertex is drawn where you put it, also with map coordinates in the millions. Values belong to vertices
  or to triangles, and a value per triangle is constant over it, as cell data should be. Nothing is smoothed, thinned out or
  resampled on the way.
- **Efficiently.** Arrays travel in binary form and are drawn by the graphics card. A mesh of 4.5 million triangles was
  on the screen after about a second, and turning it does not slow down. New triangles replace the old ones in place: with
  320,000 triangles about 30 times a second (viewer and page on one computer with a fast graphics card).
- **Interactively.** You turn, clip, recolor, hide and click it (a click tells the triangle and its value), together with
  slices, wells and other results. When the algorithm has something new, it appears in the scene you have open.

Keeping the algorithms outside is better for them as well:

- **Specialized libraries go deeper** than a menu in a viewer: more methods, more options, GPU versions, and people who
  work on nothing else.
- **You are not limited to a menu.** A method from a new paper or your own model is used in the same way as a Gaussian
  filter. Nobody has to add it to geovox first.
- **Agents are good at exactly this.** They know the scientific Python libraries well and connect them in a few lines. A
  viewer's own processing system would be one more thing to learn.
- **The result can be checked.** The computation is ordinary code: it can be read, tested, repeated and published, instead
  of being hidden in the state of a window.
- **Nothing to convert, little to install.** Arrays go in, arrays come out, without a data model of the viewer in between.
  geovox needs NumPy, websockets and matplotlib, so it fits into the environment your model already runs in.

What you do not get is a menu of ready filters to click through. To try another threshold you run the line again, ask
your agent, or connect a control of your own page to it ([Live updates](live.md)); the view stays where it was.

For example, the largest channel body of a noisy prediction, found with SciPy, turned into a surface with scikit-image, and
put into the scene that is open:

```python
import numpy as np
from scipy import ndimage
from skimage import measure

smooth = ndimage.gaussian_filter(channel.astype("f4"), 2)
labels, n = ndimage.label(smooth > 0.4)
if n == 0:
    raise SystemExit("no channel above the threshold")
largest = np.bincount(labels.ravel())[1:].argmax() + 1
smooth[(labels != 0) & (labels != largest)] = 0            # drop the smaller bodies
vertices, faces, *_ = measure.marching_cubes(smooth, 0.4)

await client.upsert_mesh("channel", vertices, faces, color="orange")
```

Each line can be exchanged for something better, and the view stays where it was. More of this kind, also with
unstructured grids: [Results of other libraries](scenes.md#results-of-other-libraries). What geovox does itself is the part that is
hard to put together quickly: reading the right piece of a large volume at the right time, keeping the scene responsive,
and letting people and programs share it. A few small helpers for common steps (horizons, isosurfaces, sections) are in
`geovox.tools`.

### I know cigvis. What is different here?

[cigvis](https://github.com/JintaoLee-Roger/cigvis) is an earlier library by the author of geovox. This compares
version 0.3.2 with geovox.

The main difference is what you get when the script has run. In cigvis it is a window: the script describes everything,
opens it, and a new result usually means running the script again. In geovox it is a scene that stays open: you, your
script and your agent change it while it is shown, from the same or another process, and each may have a view of its own.
The other differences follow from that, and from running in the browser:

- **Agents.** With cigvis an agent can write the script. With geovox it is in the scene: it looks around, reads values,
  replaces one layer, and marks what it found, while you go on working.
- **Remote data.** Remote support in cigvis is very weak: its window needs a display where the data are. geovox is made for
  it: start it on the server, forward one port, and work in the same page as with data on your own computer. Turning,
  zooming and coloring run on your own graphics card ([Data on a server](open-files.md#on-a-server)).
- **Large data.** Both read slices from a memory map or another array on disk, without loading the volume. In cigvis the
  window waits until a slice has been read, which is fine on a fast disk. In geovox reading runs beside the display: a
  coarse picture first, then the real samples, and everything else goes on.
- **Comparing.** cigvis puts views side by side and links their cameras. geovox also links the slices, and adds blink
  comparison and swipe ([Comparing datasets](scenes.md#comparing-datasets)).
- **Figures.** cigvis saves a PNG of the window, in the size of the window. geovox draws the scene again in the size you
  ask for and writes a PDF whose axes, text and colorbar are vector graphics; or one HTML file to turn and slice.
- **Also new**: volume rendering, clipping, map coordinates, and embedding in a page of your own.

cigvis remains the choice for a desktop window without a browser, and for scripts that already do what you need.

The same scene in both:

```python
# cigvis
import cigvis

nodes = cigvis.create_slices(seismic, cmap="gray")
nodes = cigvis.add_mask(nodes, fault, cmap="jet", alpha=0.5, excpt="min")
nodes += cigvis.create_surfaces([depth], volume=seismic, value_type="amp", cmap="Petrel")
cigvis.plot3D(nodes)
```

```python
# geovox
from geovox import Viewer, tools

v = Viewer()
v.add_volume(seismic, "seismic", cmap="gray")
v.add_mask(fault, "fault", cmap="jet", alpha=0.5, excpt="min")
v.add_mesh("horizon", **tools.horizon(depth, volume=seismic, cmap="Petrel"))
v.show()
```

| cigvis | geovox |
| --- | --- |
| `create_slices` | `add_volume` |
| `add_mask` | `add_mask` |
| `create_surfaces` | `add_mesh(id, **tools.horizon(...))` |
| `create_bodies` | `add_mesh(id, **tools.isosurface(...))` |
| `create_well_logs`, `create_line_logs` | `add_mesh(id, **tools.tube(...))`, `add_lines` |
| `create_points`, `create_point_cloud` | `add_points` |
| `create_arbitrary_line` | `add_mesh(id, **tools.section(...))` |
| `create_fault_skin` | `add_mesh` with the vertices and triangles |
| `plot3D(nodes)` | `v.show()` |
| `plot3D` with `grid` and `share` | `a.compare_with(b, grid=...)` |
| `plot3D` with `save` | `save_png`, `save_pdf`, `export_html` |

The colormaps made for cigvis are in geovox under the same names.

### When is another tool the better choice?

For interpretation projects with well ties, velocity models and structural modeling, where you want the finished work
environment; for rendering on a cluster; and for 1D and 2D figures.

### What are the limits?

- Up to 5 volume layers per dataset, the base included. Masks can be merged into one layer
  ([More than five layers](scenes.md#more-than-five-layers)); datasets can stand side by side.
- Only volumes have to be regular grids. Meshes, lines and points can have any shape and position, with or without a
  volume; show irregular data that way, or resample them.
- From another process (`SceneClient`), one array can have 256 MB. That is a mesh of about 20 million triangles; what is
  larger can be sent as several objects. In the program of the viewer there is no such limit.
- Some things are left out on purpose, with another way to do them: [What is left out, and why](how-it-works.md#what-is-left-out-and-why).

## Sharing

### Do I have to run a server for others?

For a live scene, the viewer process has to run somewhere; on your own computer that is the script itself. To send
something, export one HTML file: it opens without Python or a network, and contains the slices you chose and the
objects. Callbacks, volume rendering and other slices need the live viewer.

### Is the PDF fully vector?

The axes, tick labels, text and colorbar are, and can be edited. The 3D scene is an image in it, drawn again at the
size you ask for, up to 8000 pixels.
