# geovox

**Interactive 3D geoscience visualization for AI agents and humans.**

*Built for agents. Made for scientists.*

- **Made for agents** — an agent can look up what is loaded, read exact values, change the scene
  and check the rendered result, through Python or MCP. You share one live scene: its changes
  appear on your page, and it can see what you are looking at.
- **One view, everywhere** — the same renderer on your desktop, on a remote server, in Jupyter, in
  your own web page, in figures and in exported files.
- **Remote feels local** — data stay on the server; only the slices you look at travel, over a
  plain SSH tunnel. They arrive as values, not pictures, so colormaps and ranges change at once.
- **Build your own tools** — labeling, model comparison, quality control: geovox does the
  rendering, the data access and the linking of views; you or an agent write the rest in Python and
  JavaScript. A click can run your model and show its result in place.
- **Rich geoscience scenes** — volumes with fault, label and attribute overlays, horizons,
  geobodies, wells, arbitrary sections, volume rendering, map coordinates, linked side-by-side views.
- **A scene in one file** — export an HTML file that anyone can open, turn and slice, with nothing
  to install.
- **Publication figures** — transparent, trimmed images at the size you ask for, from one line of
  Python or a key in the page.

geovox (geo + voxel) shows data on a regular 3D grid, such as seismic volumes, inversion results,
property models and predictions, together with wells, points and surfaces, in any WebGL2 browser. A
Python process serves the data, on your workstation or on a remote server. Seismic data has the
deepest support.

## Installation

Requires Python ≥ 3.10.

```bash
git clone https://github.com/JintaoLee-Roger/geovox.git
cd geovox
pip install -e .                 # core: numpy, websockets, matplotlib
pip install -e ".[mcp]"          # optional: MCP server
pip install -e ".[tools]"        # optional: isosurfaces, horizons from scattered points
```

three.js is bundled, so the viewer works offline. Rendering images from Python uses a locally
installed Chrome, Edge or Chromium; no extra Python packages are needed.

## Quick start

From Python; arrays are indexed `data[x (inline), y (crossline), z (time/depth)]`, and NumPy arrays,
memory maps and lazy arrays such as Zarr are all accepted:

```python
import geovox

v = geovox.Viewer(port=8090)
v.add_volume(seismic, name="amplitude", cmap="gray")
v.add_mask(fault, name="fault", cmap="jet", alpha=0.6)
v.show()                          # open http://127.0.0.1:8090
```

Without code (`.npy`, raw binary, SEG-Y, Zarr, seisvol):

```bash
geovox                                 # then click Open
geovox volume.npy --mask fault.npy
```

In a notebook, `geovox.display(seismic)` shows the viewer in the cell.

**Data on a server.** Start geovox there and forward the port:

```bash
ssh -L 8090:127.0.0.1:8090 user@server     # then open http://127.0.0.1:8090 locally
```

There is no login: everyone who can reach the port can see the data. Keep the default host
`127.0.0.1` unless you mean to share it.

In the page: drag to rotate, wheel to zoom, Ctrl+drag to move a slice, `s` to save an image.

## Save and share

```python
v.export_html("result.html", slices={"x": [100, 200, 300], "z": range(50, 550, 50)})
v.save_png("figure.png", width=2400, height=1600, transparent=True, trim=True)
v.save_scene("view.json")         # come back to this view later: v.load_scene("view.json")
```

The HTML file opens with a double click and contains the data it shows. See
[Saving and sharing](https://github.com/JintaoLee-Roger/geovox/blob/main/docs/share.md).

## Work with an AI agent

Copy this line into the instructions file of your project (e.g. `AGENTS.md`):

```text
Before writing code with geovox or controlling it, run `python -c "import geovox; geovox.guide()"` and read all of it.
```

Then say what you want to see, for example:

> Show seismic.npy and prediction.npy with geovox in two linked views: the amplitude alone on the
> left, the prediction over it on the right, with zeros hidden. Render both views and check them before
> you tell me the port.

> Compare the prediction with label.npy, find the five places where they differ most, and mark them
> as points in the viewer I have open. Then export the scene as one HTML file with slices through them.

> Build a labeling page with geovox: when I click on a slice, run `predict()` from model.py
> with that point and show the result as an overlay without reloading. Add undo and save buttons.

To let an agent control a viewer that is running, set the same `GEOVOX_CONTROL_TOKEN` for both, and use
`SceneClient` or the MCP server `geovox-mcp`: [Control from scripts and agents](https://github.com/JintaoLee-Roger/geovox/blob/main/docs/control.md).

## Documentation

| | |
| --- | --- |
| [Opening files without code](https://github.com/JintaoLee-Roger/geovox/blob/main/docs/open-files.md) | The page, the command line, raw files, mouse and keyboard |
| [Building scenes](https://github.com/JintaoLee-Roger/geovox/blob/main/docs/scenes.md) | Overlays, colormaps, horizons, bodies, wells, sections, axes, clipping, comparison |
| [Saving and sharing](https://github.com/JintaoLee-Roger/geovox/blob/main/docs/share.md) | HTML files, figures, saved views |
| [Control from scripts and agents](https://github.com/JintaoLee-Roger/geovox/blob/main/docs/control.md) | `SceneClient`, MCP, the scene state |
| [Live updates and callbacks](https://github.com/JintaoLee-Roger/geovox/blob/main/docs/live.md) | Clicks, model results, changing data |
| [Your own page, Jupyter and embedding](https://github.com/JintaoLee-Roger/geovox/blob/main/docs/web.md) | `embedViewer`, `linkViews`, calling Python from a page |
| [How it works](https://github.com/JintaoLee-Roger/geovox/blob/main/docs/how-it-works.md) | Transfer, previews, precision |
| [Guide for agents](https://github.com/JintaoLee-Roger/geovox/blob/main/geovox/GUIDE.md) | What to use for what; also `geovox guide` |
| [Feature overview](https://github.com/JintaoLee-Roger/geovox/blob/main/FEATURES.md) ([中文](https://github.com/JintaoLee-Roger/geovox/blob/main/FEATURES.zh.md)) | Everything in one list |

## Citation

If you use geovox in your research, please cite:

```bibtex
@software{li_geovox_2026,
  author  = {Li, Jintao},
  title   = {geovox: Interactive browser-based visualization of large geoscience volumes},
  year    = {2026},
  version = {0.0.1},
  url     = {https://github.com/JintaoLee-Roger/geovox}
}
```

## Development

geovox is designed and directed by Jintao Li. AI coding tools (Claude Code and Codex) were used for
the implementation, under the author's supervision.

## Author

**Jintao Li** — [github.com/JintaoLee-Roger](https://github.com/JintaoLee-Roger)
