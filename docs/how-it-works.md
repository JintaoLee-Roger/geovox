# How it works

What you see while data are read, what travels between the server and the page, and at which precision.

## Large volumes on slow storage

A volume of hundreds of gigabytes does not fit into memory, so its slices have to be read from the disk while you work. Some
come at once. Others touch every part of the file and take seconds or minutes: which ones depends on how the data are
stored, and no viewer can change that. The question is what happens to *you* in the meantime. Often the answer is: the
window stands still, or the data must be converted first.

In geovox a slow slice is late, and nothing else is.

[A video of it](gallery/large-data.md): a SEG-Y file of 259 GB, and a time slice that takes almost 4 minutes to read.

### You can always go on

Turning, zooming, changing colors, clipping, moving slices, opening another layer: none of this waits for the disk. A slice you
move is at its new place at once, however long its samples will take. A file can be opened before it has been looked
through, without converting it and without a second copy.

### Slices sharpen as they are read

A slow slice does not stay empty until it is complete. First you see a coarse picture of the new place, then the real samples
replace it part by part. Often you know long before the end whether this is the place you were looking for, and
move on. Zooming in brings the finer samples of what you look at.

### Quick slices do not queue behind slow ones

Move a time slice that takes minutes, then an inline: the inline is there after a moment, and the time slice goes on
filling in behind it. This holds for any number of slices and layers of the same file. What can be finished soon is finished
first, and the slow ones use the rest of the time.

### Nothing is read for nothing, and nothing twice without need

- **Moving on interrupts.** Drag a slice across many places, and those you only passed do not pile up as work to be done.
- **Coming back resumes.** Go back to the slow slice you left unfinished, and it goes on where it stopped.
- **What is there is used again.** Hiding and showing a layer, adding one, or changing the clip box reads only what is missing. When a
  part of the data changes, only that part is read again.

### An example: 259 GB on a USB hard disk

A SEG-Y file, 3366 × 12799 × 2500 samples, read as it is; nothing was prepared, and it had not been read before. The inline was
moved while the two slower slices were being read:

| | Complete after |
| --- | --- |
| Inline | about 1 s |
| Crossline | 19 s |
| Time slice | much longer: it touches the whole file. It went on filling in; we did not wait for its end |

While they were read, the page answered within 25 ms, and the process needed about 2 GB of memory.

This does **not** mean that 259 GB are read in a second: reading all of it takes about half an hour. An inline is one part in
3366 of the file, 77 MB, and that is all that has to be read to see it. (Opening the file took its reader 49 s before that, to
find the positions of the traces.) Other disks and files give other times. Measured in December 2026 on Windows 11.

### What it cannot do

It does not make the storage faster: the last part of a slice comes when it has been read. If a direction is too slow for your
work, a chunked format (Zarr, HDF5, seisvol) helps a lot. For a quick look at a part, set a clip box: only what is
inside is read. And [volume rendering](faq.md#why-does-volume-rendering-refuse-my-volume) needs all samples at once, so it is for
volumes, or parts, that fit on the graphics card.

What is done about a slow *connection* has a page of its own: [Designed for ssh](remote.md).

## In detail

How this is done, for those who want to know.

- One port: `websockets` serves the static page over HTTP and the binary data protocol over
  `/ws`.
- A decimated preview volume (coarse at first, in ~0.2 s with data in memory and longer from a slow disk, refined when idle) is shown while slices are dragged;
  once a slice settles, it is fetched at the resolution the screen needs. `Viewer(full_res_drag=True)`
  (or **Settings → Slices → Full resolution while dragging**, or
  `update_scene(interaction={"full_res_drag": True})`) asks for
  full-resolution slices while dragging; where reading cannot keep up, the preview is shown until they come.
- The page never waits for a slow file. A slice follows the mouse at once and keeps its last picture for a
  moment (up to half a second), then shows the preview until its own samples come. A page asks for at
  most 30 slices per second.
- A slice is read in blocks of 0.1 to 0.3 s and shown block by block. A file does one thing at a time,
  and after every block it is decided what is read next: first pictures from coarser levels, if the file
  has them; then the slice that needs the least time until it is complete, as measured, so that a quick
  slice never waits for a slow one; among slices that take about as long, the one moved last; then previews. When a slice moves on, what was being read for the old place is given up,
  unless it is nearly done. A slice that is read within 0.1 s is shown as a whole.
- A slow slice of a file with coarser levels (seisvol) shows one of them first, read in blocks as well;
  the samples then replace it everywhere.
- The slices of hidden layers are not read, nor the finer preview of a clip box; showing a layer reads
  them. Its preview of the whole volume is read when nothing else is waiting.
- What has been read is used again: every layer remembers which parts of the slice are there. Adding, showing or hiding a layer, changing the clip box or trying again after an error reads
  what is missing (of a source that does not say how its data lie, the smallest box around it). A slow slice that was left or hidden is kept (one per slice, up to 256 MB) and
  goes on where it stopped when it comes back. New data of a layer are read again, the others are not.
- A page keeps the slices it has received, up to 256 MB: going back to one shows it at once, with nothing sent or
  read, which counts over a remote connection. Of data that have changed (`refresh_layer`, `update_slice`) they are
  asked for again, only the layer that changed. geovox does not watch arrays or files: a change without `refresh_layer` goes unnoticed. The memory is that of the browser tab: it is empty after a reload.
- `Viewer(preview=False)` (`geovox FILE --no-preview`) reads no preview. A preview takes few traces of a SEG-Y file,
  but of a chunked file without coarser levels it touches nearly every chunk, so nearly the whole file is read
  while the page is open. Without it only the slices you look at are read, and what volume rendering needs, if it is on.
  A slice shows zeros until its samples come, and the value range is an estimate from a few traces: give `clim` or
  `value_range` if you know them. `stats` of a whole large volume then needs `exact=True`.
- The readout of the pointer tells what is drawn there: nothing after the value: exact; `(quantized)`;
  `(1/4)` of a slice that shows every 4th sample; `(mean, 1/4)` from a coarser level of the file;
  `(preview)`; `(loading)` when there is nothing yet; `(moving)` at the end while the picture is still that
  of the place before.
- When the preview takes long to read, the file opens before it is there: the slices are read first, the
  preview in the background, and volume rendering waits for the value range. Until then the value range comes from the
  file or from a few samples. The default `clim` is taken from it and stays; larger values that turn up
  later extend the quantization, so nothing is cut off. `describe` tells `range_source: "estimate"`.
- Continuous data are quantized to 8 bits (with float16 refinement when the clim narrows, colors are by log(value) or contour lines are drawn);
  integer masks use exact label encoding. `encoding="u16"` sends 16-bit codes evenly over the
  value range (2 bytes, ~65k steps; for RGT and other data that needs precision), `"f2"` float16,
  `"f4"` float32. Data blocks are zlib-compressed (as differences between
  neighboring traces or samples when that is smaller) where
  that gets a picture to the page sooner: not when a few pieces show that a block hardly gets smaller, and not
  while the connection is faster than compressing, as on the same computer. The speed is measured
  all the time, so a page behind an ssh tunnel gets compressed data.
- The browser gets values and colors them itself: changing the colormap or `clim` does not read the
  slices again. A much narrower `clim` or a change to `norm="log"` may fetch more precise data. Large amplitudes do not overflow
  in this step.
- The probe reads the transferred values and marks those that are quantized, downsampled, or from the
  preview or a coarser level. Exact values: `client.sample`.
- Large data (volume rendering, meshes, previews) come in pieces, as small as the connection is slow, and
  the slices being read go first: moving a slice does not wait for them.
- `Viewer(compression="none")` turns compression off altogether. It can change while
  pages are open: `viewer.compression = "none"`, or `"auto"`.
- A saved figure is not a screenshot: the scene is drawn again in tiles at the size asked for, from slices
  read as finely as that needs. In a PDF the page sends that picture and a list of the lines and
  text over it, and the server writes both into the file.
- How fast a slice is read depends on its direction, the layout of the file and caching. Blocks follow
  that layout as far as the object tells it: whole chunks (`chunks`) or whole lines (`strides`).
- A reload does not send unchanged data again: the browser keeps it (HTTP ETag).

## What is left out, and why

geovox draws what other libraries compute, and reads only what is looked at. What would work against one of the two is left out:

| Not in geovox | Why, and what to do instead |
| --- | --- |
| Slices at any angle, thick slices, values of a volume along a horizon, computed on the graphics card | The card would need the whole volume. Compute the section or the values in Python from the data: `tools.section`, `tools.sample_volume`, then show them as a mesh |
| Filters, smoothing, statistics of the picture | A page holds rounded, sometimes coarser values. Compute with the original data, then show the result |
| A list of classes to show and hide | A colormap in which a class is transparent does it (`colormaps.with_alpha`), or `filter` for points, lines and meshes; no data are sent again |
| Arrows, boxes, layers with side walls | They are triangles: make them with NumPy or a mesh library and pass on one mesh, thousands of them at a time. Or draw them with [your own script](custom.md) |
| Opacity as a freely drawn curve in volume rendering | A ramp over the clim range is quick to set and enough to find a body |
| Shadows and realistic materials | They change colors, and here colors are values. For a model or a machine in the scene, [your own script](custom.md) can use them |
| A Python function for everything three.js can do | A copy of it would always be behind. [Your own script](custom.md) uses three.js directly |
| A parallel projection | A narrow field of view looks almost the same: `update_scene(camera={"fov": 1})` |
| More than 5 volume layers | Every browser guarantees textures for 5. Classes can be merged into one layer; datasets can stand side by side |

### Decisions that look like mistakes

For those who read the code. Each has its reason next to the code, too:

- **A slice the mouse has left is still finished when it is nearly complete.** Otherwise a steady drag would never show full detail.
- **A page handles what the server pushes and what it is asked to do in two queues.** A request may wait for a push.
- **The answer to an older click is dropped** when a newer one came: a slow model must not cover the newer result.
- **`stats` of a slice counts a picture put there by `update_slice`, `stats` of a region does not.** The first tells what is on the screen, the
  second what is in the data.
- **The readout under the mouse may be rounded, and says so.** It must not wait for a disk.
- **`pane="all"` can stop half way** when a dataset fails while it is written (what can be checked is checked before). The error names those that have changed.

## Where the code is

| In `geovox/` | What |
| --- | --- |
| `viewer.py`, `client.py`, `mcp_server.py`, `cli.py` | `Viewer`, `SceneClient`, the MCP tools, the command |
| `colormaps.py`, `tools/` | Colormaps; optional helpers that turn data into meshes and values. Nothing else needs `tools/` |
| `core/` | Layers and how they lie on the volume, geometry, the clipped region, the fields of a scene |
| `server/` | HTTP and WebSocket, messages, live changes, scene control |
| `output/` | Images, PDF figures, colorbars, HTML files |
| `readers/` | Files: seisvol, SEG-Y, raw, `.npy`, `.zarr` |
| `app/` | The page of the `geovox` command without a volume |
| `web/` | The page itself (JavaScript, three.js) |
