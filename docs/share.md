# Saving and sharing

A file anyone can open, a figure for a paper, or the view to come back to.

## One HTML file

`export_html` writes a scene as a file to send to someone: it opens with a double click, without
Python, a server or a network. The reader can turn it, move the slices among the positions you
chose, change colormaps, clim and opacity, clip, and save images.

```python
report = v.export_html(
    "result.html",
    slices={"x": [100, 200, 300], "z": range(50, 550, 50)},   # positions the slices can stop at
    scene={"camera": {"azimuth": -50}},                       # optional: an update_scene patch for the file
)
print(report["bytes"], report["sizes"])     # total, and by slices / each object / page code
```

Without `slices` the file holds the current positions only. The slices are kept at full
resolution, so the size grows with their number, about one byte per sample and layer:

| Option | Kept in the file |
| --- | --- |
| `bits=8` (default) | Continuous layers in 254 steps over the value range. |
| `bits=16` | The same in float16: for a clim much narrower than the value range. About twice the size. |
| `compact=True` (default) | Meshes in small integer steps, at most 0.02 samples (1/50000 of the scene without a volume) and 1/2000 of the clim. |
| `compact=False` | Mesh positions and values exactly as float32; larger. |

Labels, points, lines and RGB(A) colors are always exact, and so are layers added with
`encoding="u16"`, `"f2"` or `"f4"` (in that encoding). Everything is zlib-compressed, which loses nothing. A
mesh with many triangles can outweigh the slices; simplify it before adding it if the
report says so. Volume rendering and Python callbacks are not part of the file, and a
comparison is exported one dataset at a time. The values shown can be read from the file: share it
like the data itself.

In the page, **Settings → Save → Save HTML** exports what you see: camera, slices, colors, clipping.
Choose how many more slice positions to include; the largest possible size is shown.

From another process: `await client.export_html(path, slices, pane=...)`
(written where the client runs), or the MCP tool of the same name.

## Show it to others

To let people turn, zoom and move slices but not change the display, hide Settings:

```python
Viewer(controls=False)          # every page of this viewer, and the files exported from it
```

or `geovox volume.zarr --no-controls`, or add `?controls=0` to the address of a page, a comparison
page or an exported file. This also turns off the keys that change the display (z, f, d). It keeps
the page tidy; it is not access control.

## Figures

```python
v.save_png("figure.png", width=2400, height=1600, transparent=True, trim=True,
           scene={"camera": {"azimuth": -50, "elevation": 30}},   # for this image only
           colorbars=["amplitude"])                               # drawn beside the image
```

It works before `show()` and while serving, opens no window and changes no open page. Without
`trim` and `colorbars` the image is exactly `width` × `height` pixels (at most 4096). It needs a
local Chrome, Edge or Chromium.

From another process or for several datasets, `client.render_scene` starts a headless local Chrome/Edge, applies a scene and returns the image —
useful for batch figures and for agents:

```python
[shot] = await client.render_scene(
    ["left"],
    scene={"camera": {"azimuth": -50, "elevation": 30}, "slices": [{"axis": 2, "index": 240}]},
    width=3200, height=2400, max_size=3200,
    format="png", transparent=True, trim=True,
    colorbars=["amplitude", "fault"],               # matplotlib colorbars added on the right
)
```

`capture` (an open page) and `render_scene` wait until the slices have their full resolution, and give
PNG or JPEG. `colorbars=[...]` draws colorbars with matplotlib beside the image.

In the browser, **Save PNG** (`s` / `Ctrl+S`) exports a transparent, trimmed image.

## Come back to a view

```python
v.save_scene("fault_check.json")     # how the scene looks now
v.load_scene("fault_check.json")     # later, in another run or by someone else, after adding the data
```

The file holds what the latest opened page shows, or without a page what a new one would show: camera, slices,
colormaps, clim, opacity, visibility, clipping, axes, and the points and lines of up to 100,000
vertices each. Volumes, meshes and slices written by `update_slice` are not in it; `left_out` in
the result names them. Load it over data of the same shape and axis coordinates with the same layer names: what the file
names but the viewer does not have is listed in `skipped`. Points and lines the viewer lacks are
added. From another process: `client.save_scene(path)`, `client.load_scene(path)`, or the MCP tools.
