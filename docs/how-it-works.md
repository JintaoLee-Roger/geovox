# How it works

What travels between the server and the page, and at which precision.

- One port: `websockets` serves the static page over HTTP and the binary data protocol over
  `/ws`.
- A decimated preview volume arrives first (coarse in ~0.2 s, refined when idle) and is
  used while slices are dragged; once a slice settles, it is fetched at the resolution the
  screen needs. With local or in-memory data, `Viewer(full_res_drag=True)` (or **Settings →
  Slices → Full resolution while dragging**, or `update_scene(interaction={"full_res_drag":
  True})`) shows full-resolution slices while dragging: the plane moves when each slice
  arrives, with one request in flight, so slow sources update less often but never queue up.
- Continuous data are quantized to 8 bits (with float16 refinement when the clim narrows);
  integer masks use exact label encoding. `encoding="u16"` sends 16-bit codes evenly over the
  value range (2 bytes, ~65k steps; for RGT and other data that needs precision), `"f2"` float16,
  `"f4"` float32. Data blocks are zlib-compressed only when it pays (u16 codes delta-coded first).
- The browser gets values and colors them itself: changing the colormap or `clim` does not read the
  slices again. A much narrower `clim` may fetch more precise data. Large amplitudes do not overflow
  in this step.
- The probe reads the transferred values and marks those that are quantized, downsampled or from the
  preview. Exact values: `client.sample`.
- `Viewer(compression="none")` turns compression off, e.g. on a fast local network.
- How fast a slice of a chunked source (Zarr) is read depends on its direction, the chunk layout and
  caching: the whole 2D plane is read first, then sent coarse to fine.
- A reload does not send unchanged data again: the browser keeps it (HTTP ETag).

## Where the code is

| In `geovox/` | What |
| --- | --- |
| `viewer.py`, `client.py`, `mcp_server.py`, `cli.py` | `Viewer`, `SceneClient`, the MCP tools, the command |
| `colormaps.py`, `tools/` | Colormaps; optional helpers that turn data into meshes and values. Nothing else needs `tools/` |
| `core/` | Layers and how they lie on the volume, geometry, the clipped region, the fields of a scene |
| `server/` | HTTP and WebSocket, messages, live changes, scene control |
| `output/` | Images, colorbars, HTML files |
| `readers/` | Files: seisvol, SEG-Y, raw, `.npy`, `.zarr` |
| `app/` | The page of the `geovox` command without a volume |
| `web/` | The page itself (JavaScript, three.js) |
