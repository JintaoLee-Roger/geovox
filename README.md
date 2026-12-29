# geovox

**Work with your AI agent in the same live 3D scene.**

*Built for agents. Made for scientists.*

geovox is a Python library that shows large 3D data in the browser: volumes such as seismic data, inversion results,
property models and predictions, and meshes, surfaces, wells and points, together or alone. It is a complete viewer by
itself: `geovox.show(array)` opens your data, and a click opens a file. And when you work with an AI agent, you are both in
the scene, each with a view of your own:

> Go through the time slices and mark the channels you find. I will keep working here.

It opens a page of its own, goes through the slices, and its markers appear on your page. Your view has not moved. Then
you ask: *"How far does number 5 go?"* It computes the body with whatever Python library fits, looks at the result in its
own view, and puts it into yours.

[![Two pages of one scene side by side: the user's, and the agent's with a view of its own](https://geovox.readthedocs.io/en/latest/gallery-files/agent-loop.webp)](https://geovox.readthedocs.io/en/latest/gallery/agent.html)

[See it slower, as a video](https://geovox.readthedocs.io/en/latest/gallery/agent.html)

Everything geovox shows works just as well without an agent, with a few lines of Python:

| [![Salt, horizons and wells](https://geovox.readthedocs.io/en/latest/gallery-files/f3-small.webp)](https://geovox.readthedocs.io/en/latest/gallery/f3.html) | [![Channels](https://geovox.readthedocs.io/en/latest/gallery-files/channels-small.webp)](https://geovox.readthedocs.io/en/latest/gallery/channels.html) | [![Facies](https://geovox.readthedocs.io/en/latest/gallery-files/facies-small.webp)](https://geovox.readthedocs.io/en/latest/gallery/facies.html) | [![Volume rendering](https://geovox.readthedocs.io/en/latest/gallery-files/amplitudes-small.webp)](https://geovox.readthedocs.io/en/latest/gallery/amplitudes.html) |
| :---: | :---: | :---: | :---: |
| [Salt, horizons and wells](https://geovox.readthedocs.io/en/latest/gallery/f3.html) | [Channels](https://geovox.readthedocs.io/en/latest/gallery/channels.html) | [Facies](https://geovox.readthedocs.io/en/latest/gallery/facies.html) | [Volume rendering](https://geovox.readthedocs.io/en/latest/gallery/amplitudes.html) |
| [![Reservoir grid](https://geovox.readthedocs.io/en/latest/gallery-files/reservoir-grid-small.webp)](https://geovox.readthedocs.io/en/latest/gallery/reservoir-grid.html) | [![Rock units](https://geovox.readthedocs.io/en/latest/gallery-files/rock-units-small.webp)](https://geovox.readthedocs.io/en/latest/gallery/rock-units.html) | [![Flow lines](https://geovox.readthedocs.io/en/latest/gallery-files/flow-lines-small.webp)](https://geovox.readthedocs.io/en/latest/gallery/flow-lines.html) | [![Earthquakes](https://geovox.readthedocs.io/en/latest/gallery-files/earthquakes-small.webp)](https://geovox.readthedocs.io/en/latest/gallery/earthquakes.html) |
| [Reservoir grid](https://geovox.readthedocs.io/en/latest/gallery/reservoir-grid.html) | [Rock units](https://geovox.readthedocs.io/en/latest/gallery/rock-units.html) | [Flow lines](https://geovox.readthedocs.io/en/latest/gallery/flow-lines.html) | [Earthquakes](https://geovox.readthedocs.io/en/latest/gallery/earthquakes.html) |

[All examples in the Gallery, with their code](https://geovox.readthedocs.io/en/latest/gallery/index.html); 18 of them run as they are, data included

**Try it with your own data:**

```bash
pip install geovox
```

```python
import geovox

geovox.show(array)      # any 3D array; the page opens at http://127.0.0.1:8090
```

Or without code: run `geovox` and click **Open** (`.npy`, raw binary, SEG-Y, Zarr).
[Quick start](#quick-start) · [Installation options](#installation) · [Is geovox for you?](https://geovox.readthedocs.io/en/latest/use-cases.html) · [Documentation](#documentation)

## What makes geovox different

### 1. Your agent has a seat of its own in the scene

Connecting an agent to a viewer, through MCP or a script, usually gives it a remote control for your window. In geovox it is
a second user of the scene:

| Usually, the agent can | In geovox, it can also |
| --- | --- |
| see and change your window | look around in **a view of its own**; yours stays where it is |
| show you a result | choose **who sees it**: its page, your page, or every page |
| run code in the viewer | compute **in its own process**, on any machine; your window goes on |
| take a screenshot | know that the picture is **complete**, and read the exact values behind it |
| work through its tools | open the page in a browser and **use it like you**, without any tools |

The last row works because geovox runs in a browser. Many agent apps are built on Electron, which is Chromium inside, so
the agent opens the scene, turns it, clicks, looks, and draws its own conclusions. Python and MCP offer the same
operations. No model is built in: you choose the agent.
[Video](https://geovox.readthedocs.io/en/latest/gallery/agent.html) · [How an agent works in a scene](https://geovox.readthedocs.io/en/latest/control.html#an-agent-on-its-own) ·
[Why a browser?](https://geovox.readthedocs.io/en/latest/faq.html#why-does-geovox-run-in-a-browser)

### 2. SSH friendly: the data stay on the server

Start geovox where the data are, forward one port, and open the page in the browser on your own computer. Nothing is copied
first, and the server needs no display. Turning, zooming and recoloring run on your graphics card and do not wait for the
network. A slow connection is no reason to wait either: a slice follows your mouse at once, coarse at first, and turns sharp
when you stop. Only what you look at travels. Your agent can work on the server, next to the data and the GPU, in the same scene.
[Video: a raw file of 4.9 GB on a server, 5.3 MB sent](https://geovox.readthedocs.io/en/latest/gallery/ssh.html) · [Data on a server](https://geovox.readthedocs.io/en/latest/open-files.html#on-a-server) ·
[How it is designed](https://geovox.readthedocs.io/en/latest/remote.html)

### 3. Large volumes on slow storage: a slice may be late, you never wait

Hundreds of gigabytes do not fit into memory, so slices are read from the disk while you work. Some take a moment, others
minutes. No viewer can change that, but it decides what you can do meanwhile. In geovox:

- **You can always go on.** Turn, zoom, recolor, clip and move slices while data are being read, without converting the file first.
- **Slices sharpen as they are read.** A coarse picture at once, then the real samples, part by part.
- **Quick slices do not queue behind slow ones.** An inline appears while a time slice is still filling in.
- **Moving on interrupts, coming back resumes.** Places you only passed do not pile up as work; what has been read is used again.

[![A SEG-Y file of 259 GB on a USB hard disk: slices fill in while others are moved](https://geovox.readthedocs.io/en/latest/gallery-files/large-data-loop.webp)](https://geovox.readthedocs.io/en/latest/gallery/large-data.html)

Videos: [a SEG-Y file of 259 GB, without LOD](https://geovox.readthedocs.io/en/latest/gallery/large-data.html) ·
[a Zarr volume with LOD, a coarser copy inside](https://geovox.readthedocs.io/en/latest/gallery/levels.html).
[What you see, and why](https://geovox.readthedocs.io/en/latest/how-it-works.html#large-volumes-on-slow-storage)

### 4. Compare in the way that shows the difference

Raw and processed, two inversions, the results of several models: open them in one page, where turning the scene or
moving a slice in one does the same in all. Then look at them in three ways:

- **[Side by side](https://geovox.readthedocs.io/en/latest/gallery/side-by-side.html)**: every dataset in a view of its own, for the overall picture.
- **[Blink comparison](https://geovox.readthedocs.io/en/latest/gallery/blink-comparison.html)**: the data swap in the same place, with the same camera and slices. What is equal stands still,
  what differs blinks, so you see a small shift or a lost reflection that is easy to miss side by side.
- **[Swipe](https://geovox.readthedocs.io/en/latest/gallery/swipe.html)**: two datasets in the same place, with a divider to drag across a fault or an event.

[![Two datasets side by side, then blinking in the same place, then with a divider to swipe](https://geovox.readthedocs.io/en/latest/gallery-files/compare-loop.webp)](https://geovox.readthedocs.io/en/latest/gallery/blink-comparison.html)

Each dataset keeps its own overlays, horizons and bodies.
[Comparing datasets](https://geovox.readthedocs.io/en/latest/scenes.html#comparing-datasets)

### 5. PDF figures with vector axes, text and colorbar

They stay sharp at any size and can be edited; the 3D scene in them is drawn again at up to 8000 pixels. Or export one
HTML file that anyone can open, turn and slice, without Python.
[A figure for a paper](https://geovox.readthedocs.io/en/latest/gallery/paper-figure.html) · [an exported scene to turn](https://geovox.readthedocs.io/en/latest/gallery/f3.html) ·
[Saving and sharing](https://geovox.readthedocs.io/en/latest/share.html)

## By design

### Anything you can index like a NumPy array

`data.shape`, `data.dtype` and `data[i, a:b, c:d]` are all geovox asks for: NumPy arrays, memory maps, Zarr, HDF5, or a
class of your own over any format, database or formula. There is no format of its own to convert to. It
reads only what is looked at, so hundreds of gigabytes open like that, without being loaded into memory.
[A SEG-Y file read like this](https://geovox.readthedocs.io/en/latest/gallery/large-data.html) ·
[The interface, with an example](https://geovox.readthedocs.io/en/latest/scenes.html#your-data-anything-indexed-like-a-numpy-array)

### Algorithms stay outside, their results are shown as they are

Filtering a volume, extracting an isosurface, smoothing or cutting a mesh, running a model: these are computations, and
none of them needs a viewer. The libraries made for them do them best, and agents know these libraries well. What comes out
is always the same: arrays, triangles, lines or points. So the question for a viewer is another one:

> The result is right. Can it be shown faithfully, efficiently and interactively?

That is what geovox does. Every triangle is drawn where you put it, with one value per vertex or per triangle, millions of
them; a new result replaces the old one in the open scene. You keep code you can read, check and publish, and an install
with three dependencies.
Examples: [CO2 plume](https://geovox.readthedocs.io/en/latest/gallery/co2.html) · [stress around a tunnel](https://geovox.readthedocs.io/en/latest/gallery/stress-tensors.html) ·
[two attributes, one color](https://geovox.readthedocs.io/en/latest/gallery/crossplot.html) · [RGT contours without extracting them](https://geovox.readthedocs.io/en/latest/gallery/rgt-contours.html).

### three.js is open to you

The scene is drawn with [three.js](https://threejs.org). When geovox has no function for what you have in mind, moving
particles, symbols, a model from another program or your own shader, a short script draws it into the same scene, with your
NumPy arrays as they are. Agents write such scripts well, and get the error with its line when one fails.
[Water on its way to a well](https://geovox.readthedocs.io/en/latest/gallery/moving-water.html) ·
[How to write one](https://geovox.readthedocs.io/en/latest/custom.html)
[Why this is better](https://geovox.readthedocs.io/en/latest/faq.html#why-does-geovox-have-no-algorithms-of-its-own)

### Not only grids: meshes, surfaces, wells and points

Triangle meshes of any shape, horizons, geobodies, lines and point clouds are drawn as they are, in map coordinates
if you like, with a volume or without one. An unstructured simulation grid is a few lines of NumPy away, with the value
of every cell. Only a volume itself is a regular grid.
Examples: [meshes and grids](https://geovox.readthedocs.io/en/latest/gallery/meshes-and-grids.html) · [surfaces, bodies and wells](https://geovox.readthedocs.io/en/latest/gallery/surfaces-bodies-and-wells.html) ·
[volume rendering and points](https://geovox.readthedocs.io/en/latest/gallery/volume-rendering-and-points.html).
[Building scenes](https://geovox.readthedocs.io/en/latest/scenes.html)

### From one line of Python to your own application

`geovox.show(array)` is a complete viewer, without a server to set up. The same viewer goes into Jupyter or your
own web page, and a click in it can run your model: enough for a labeling or quality-control tool.
[A simulation, live](https://geovox.readthedocs.io/en/latest/gallery/live-mesh.html) ·
[Live updates](https://geovox.readthedocs.io/en/latest/live.html) ·
[Embedding](https://geovox.readthedocs.io/en/latest/web.html)

## geovox and cigvis

[cigvis](https://github.com/JintaoLee-Roger/cigvis) is an earlier library by the author of geovox. Its 3D viewer is a desktop
window that a script opens; geovox is a scene in the browser that stays open and that several users share. What that adds:

| | cigvis | geovox |
| --- | --- | --- |
| **AI agents** | write the script; you look at the window | work in the scene with you, in a view of their own |
| **Data on a server** | remote support is very weak | the same page as on your computer, through one forwarded port |
| **Slices that are slow to read** | the window waits for each one | everything goes on; the slice fills in |
| **Comparing** | views side by side, cameras linked | cameras and slices linked, blink comparison, swipe |
| **Figures** | PNG of the window | PDF with vector axes, text and colorbar, 3D scene up to 8000 pixels; HTML to turn and slice |

[The same scene in both, function by function](https://geovox.readthedocs.io/en/latest/faq.html#i-know-cigvis-what-is-different-here)

## Easy to assume, but not so

| It is easy to think | In fact |
| --- | --- |
| It is a viewer with an MCP server added | The scene is built for several users, people and agents; MCP is one of the ways in |
| It shows regular grids only | Only a volume is a grid. Irregular geometry is shown as meshes, lines and points, with or without a volume |
| It cannot filter volumes or process meshes, so it can do less | Those are computations, not display. Any library does them, and the triangles or arrays that come out are shown as they are |
| 8-bit display means the data are changed | Only the picture is coded, and it can use 16 bits or float. Numbers for a conclusion are computed from your data in Python |
| A slice that is slow to read means waiting | Only that slice is late; everything else goes on |

More in [Questions and answers](https://geovox.readthedocs.io/en/latest/faq.html).

<!-- getting-started -->

## Installation

Requires Python ≥ 3.10.

```bash
pip install geovox               # core: numpy, websockets, matplotlib
pip install "geovox[segy]"       # optional: SEG-Y files
pip install "geovox[mcp]"        # optional: MCP server
pip install "geovox[tools]"      # optional: isosurfaces, horizons from scattered points
```

three.js is bundled, so the viewer works offline. Rendering images from Python uses a locally
installed Chrome, Edge or Chromium; no extra Python packages are needed.

## Quick start

This runs as it is, with made-up data:

```python
import numpy as np
import geovox

# folded layers with a fault; use your own 3D array instead
x, y, z = np.meshgrid(np.arange(240), np.arange(200), np.arange(180), indexing="ij")
side = x - 0.4 * z - 90
depth = z + 14 * np.sin(x / 38) + 9 * np.cos(y / 30) + 12 * (side > 0)
layers = np.convolve(np.random.default_rng(3).normal(size=300), [-0.5, -0.4, 1, 1.6, 1, -0.4, -0.5], "same")
seismic = np.interp(depth, np.arange(300) - 40, layers).astype("float32")

geovox.show(seismic)       # open http://127.0.0.1:8090. Runs until Ctrl+C
```

Arrays are indexed `data[x (inline), y (crossline), z (time/depth)]`; any object indexed like a
NumPy array will do. With an overlay and more control, instead of the last line:

```python
fault = np.abs(side) < 1.5

v = geovox.Viewer(port=8090)
v.add_volume(seismic, name="amplitude", cmap="gray")
v.add_mask(fault, name="fault", cmap="jet", alpha=0.6)
v.show()                                 # also add_mesh, add_lines, add_points; a volume is not needed
```

More to run, with small data to download: [Gallery](https://geovox.readthedocs.io/en/latest/gallery/index.html).

Common files also open without code:

```bash
geovox                                 # then click Open
geovox volume.npy --mask fault.npy
```

In a notebook, `geovox.display(seismic)` shows the viewer in the cell.

**Data on a server.** Start geovox there and forward the port:

```bash
ssh -L 8090:127.0.0.1:8090 user@server     # then open http://127.0.0.1:8090 locally
```

In the page: drag to rotate, wheel to zoom, Space+drag to pan, Ctrl+drag (⌘+drag on a Mac) to move a slice, `s` to save a PNG;
**Settings → Save** saves a PDF.

## Work with an AI agent

Copy this line into the instructions file of your project (e.g. `AGENTS.md`):

```text
Before writing code with geovox or controlling it, run `python -c "import geovox; geovox.guide()"` and read all of it.
```

Then say what you want to know. The agent can open the viewer in its own browser and work there. To let it join one that you start, set
`GEOVOX_CONTROL_TOKEN` to the same secret for both **before starting the viewer**; it then uses `SceneClient` or the
MCP server `geovox-mcp`. [A session step by step](https://geovox.readthedocs.io/en/latest/control.html#a-session-step-by-step).

> Open this volume with geovox, go through the time slices, and tell me where you see channels. Take an image of each.

> Which inline am I looking at? Load the new fault prediction in its place, keep my view, and check one
> value against the file.

> Build a labeling page with geovox: when I click on a slice, run `predict()` from model.py
> with that point and show the result as an overlay without reloading. Add undo and save buttons.

## Save and share

```python
v.export_html("result.html", slices={"x": [100, 200, 300], "z": range(50, 550, 50)})
v.save_pdf("figure.pdf")          # for a paper: vector axes, text and colorbar; v.save_png for an image
v.save_scene("view.json")         # come back to this view later: v.load_scene("view.json")
```

The HTML file opens with a double click and contains the data it shows. See
[Saving and sharing](https://geovox.readthedocs.io/en/latest/share.html).

## Documentation

| | |
| --- | --- |
| [Gallery](https://geovox.readthedocs.io/en/latest/gallery/index.html) | Pictures, videos and scenes to turn, with their code |
| [Is geovox for you?](https://geovox.readthedocs.io/en/latest/use-cases.html) | Situations in which it helps, and when another tool is better |
| [Opening files without code](https://geovox.readthedocs.io/en/latest/open-files.html) | The page, the command line, raw files, mouse and keyboard |
| [Building scenes](https://geovox.readthedocs.io/en/latest/scenes.html) | Overlays, colormaps, horizons, bodies, wells, sections, axes, clipping, comparison |
| [Saving and sharing](https://geovox.readthedocs.io/en/latest/share.html) | HTML files, figures, saved views |
| [Control from scripts and agents](https://geovox.readthedocs.io/en/latest/control.html) | `SceneClient`, MCP, the scene state |
| [Live updates and callbacks](https://geovox.readthedocs.io/en/latest/live.html) | Clicks, model results, changing data |
| [Your own page, Jupyter and embedding](https://geovox.readthedocs.io/en/latest/web.html) | `embedViewer`, `linkViews`, calling Python from a page |
| [Questions and answers](https://geovox.readthedocs.io/en/latest/faq.html) | Agents, data, precision, computing with other libraries |
| [How it works](https://geovox.readthedocs.io/en/latest/how-it-works.html) | Transfer, previews, precision |
| [How fast is it?](https://geovox.readthedocs.io/en/latest/performance.html) | Measured beside desktop programs |
| [Guide for agents](https://geovox.readthedocs.io/en/latest/guide.html) | What to use for what; also `geovox guide` |
| [Feature overview](https://geovox.readthedocs.io/en/latest/features.html) ([中文](https://github.com/JintaoLee-Roger/geovox/blob/main/FEATURES.zh.md)) | Everything in one list |

## Citation

If you use geovox in your research, please cite:

```bibtex
@software{li_geovox_2026,
  author  = {Li, Jintao},
  title   = {geovox: Interactive browser-based visualization of large geoscience volumes},
  year    = {2026},
  version = {0.0.5},
  url     = {https://github.com/JintaoLee-Roger/geovox}
}
```

## Development

geovox is designed and directed by Jintao Li. AI coding tools (Claude Code and Codex) were used for
the implementation, under the author's supervision.

## Author

**Jintao Li** — [github.com/JintaoLee-Roger](https://github.com/JintaoLee-Roger)
