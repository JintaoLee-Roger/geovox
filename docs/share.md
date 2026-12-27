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
| `bits=8` (default) | Continuous layers in 254 steps over the value range; layers colored by log(value) in float16. |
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

## Many scenes on a website

A page of documentation with ten scenes of one volume does not need ten copies of it. With `data`,
the slices, meshes and page code go to a folder, and pages exported to the same folder share
whatever is equal:

```python
fault.export_html("demos/fault.html", slices=slices, data="demos/data")
horizon.export_html("demos/horizon.html", slices=slices, data="demos/data")   # the same seismic: stored once
```

- Each layer of a slice is a file of its own, so a mask or another colormap does not store the seismic again.
- A page loads a slice when it is moved there, not all of them at the start.
- Files are named after their content: exporting again writes only what changed. Files that no page
  uses any more stay; to clear them, delete the folder and export all pages again.
- Keep the folder at the same place relative to the pages. They need a web server (GitHub Pages is
  enough) and do not open with a double click: to send a scene to someone, leave `data` out.

`report["data"]` tells how many bytes the page uses there and how many were new. Put such a page in
another one with an iframe; `loading="lazy"` waits until the reader scrolls to it:

```html
<iframe src="https://example.org/demos/fault.html" loading="lazy" width="100%" height="500"></iframe>
```

## Show it to others

To let people turn, zoom and move slices but not change the display, hide Settings:

```python
Viewer(controls=False)          # every page of this viewer, and the files exported from it
```

or `geovox volume.zarr --no-controls`, or add `?controls=0` to the address of a page, a comparison
page or an exported file. This also turns off the keys that change the display (z, f, d). It keeps
the page tidy; it is not access control.

Pages and exported files have a small "Powered by geovox" link in the corner; images do not.
`Viewer(credit=False)` or `?credit=0` removes it.

## Figures

For a paper, save a PDF:

```python
v.save_pdf("figure.pdf")                 # 2560 pixels on the longer side
v.save_pdf("figure.pdf", pixels=3840, scene={"camera": {"azimuth": -50, "elevation": 30}})
```

- **Vector**: axis lines, numbers, names, labels, the grid and the colorbar are lines and text, sharp at
  any size and editable in Illustrator or Inkscape. Fonts are embedded.
- **High resolution**: the 3D scene is an image in it, drawn again at the size you ask for from slices
  read as finely as that needs. The size of a window does not matter.

`pixels` (256–8000) counts the longer side of the scene; the colorbar comes on top. Printed 18 cm long,
2560 are 360 dpi; smaller panels of a figure need fewer. `width` and `height` are the size of the page
the figure is drawn from: a smaller page gives larger text for the same picture. Trimming cuts empty
margins only: what the camera leaves outside the page is not in the figure, so zoom out if something is
cut off. In a scene with wireframe meshes their lines stay one pixel wide, so save those with fewer pixels.

An image:

```python
v.save_png("figure.png", width=2400, height=1600, transparent=True, trim=True,
           scene={"camera": {"azimuth": -50, "elevation": 30}},   # for this image only
           colorbars=["amplitude"])                               # drawn beside the image
```

It works before `show()` and while serving, opens no window and changes no open page. Without
`trim` and `colorbars` the image is exactly `width` × `height` pixels (at most 4096). With `pixels=2560`
its longer side has that many instead, with the proportions of a `width` × `height` page. Both need a
local Chrome, Edge or Chromium. A trimmed image leaves out the orientation widget of the axes.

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

`capture` (an open page) and `render_scene` wait until the slices have the resolution the page needs, and
give PNG, JPEG or PDF. These options are for both:

| Option | |
| --- | --- |
| `format="pdf"` | As `save_pdf` |
| `pixels=2560` | The longer side, whatever the size of the page (`max_size` is then not used) |
| `colorbar=True` | The colorbar the page shows, beside the image; also in a PDF |
| `colorbars=[...]` | Colorbars of the layers named, drawn with matplotlib; not in a PDF |
| `dark_text=True` | With `transparent=True`: text for a light page, whatever the background is here |

The MCP tools give JPEG and PNG without `pixels`: for a figure, an agent runs `save_pdf` or `client.capture`
in Python.

In the browser, **Settings → Save** gives a **PDF** or a **PNG** (also `s`): transparent,
trimmed, with the colorbar shown in the page on its right (none when it is switched off). Choose the
resolution there: 640 to 7680 pixels on the longer side, whatever the size of the window. Text is
dark, for a light page, whatever the background here; there are options to keep it in the color shown and
to leave the colorbar out. **Colorbar** saves the colorbar alone, as a PDF too, to place it yourself.
The server makes the PDF, so an exported page saves PNG only.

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
