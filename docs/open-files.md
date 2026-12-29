# Opening files without code

`geovox` alone opens a page where you pick files; with file names it shows them.

## From the page

```bash
geovox                 # then click Open
```

**Open** shows a volume, **Overlay** adds one over it. Loading shows its
progress and can be cancelled. On your own
machine they bring up the system's file dialog. On a server (start it there and forward the
port as below) they ask for a path and complete it as you type: ↑ ↓ to choose, Enter to open.
`.npy`, raw binary (`.bin`, `.dat`, `.raw`), SEG-Y (`.sgy`, `.segy`), `.zarr` and seisvol
containers (`.slmdb`, `.szarr`, `.snpy`) are recognized; in a folder format pick the `.json` file inside it (zarr v2: `.zarray`, a hidden file; on a Mac ⌘⇧. shows hidden files). A
container with several volumes then asks which one.

A raw file does not say how to read it: the page asks for the shape, the type, the byte order and
the size of a header. Two dimensions are enough, the third follows from the size of the file.
The dimensions of a raw, `.npy` or `.zarr` file may be in another order than inline, crossline,
time: the order is shown next to the name, a click on it changes it. An overlay takes the order
that fits the volume under it. Both are remembered per file in `~/.geovox/files.json`.

SEG-Y needs `cigsegy` (`pip install "geovox[segy]"`), `.zarr` needs `zarr`, seisvol containers need
`seisvol`. They are imported when such a file is opened; if one is missing the page says how to
install it. SEG-Y files must be post-stack volumes with inline and crossline numbers in the
trace headers; missing traces are shown as 0. Where the numbers are is found automatically. If that fails, give the
bytes in Python:

```python
from cigsegy import SegyNP

v.add_volume(SegyNP("survey.sgy", keylocs=dict(iline=9, xline=21)), name="amplitude")
```

By default the page opens on this computer only. `geovox /data/survey --host 0.0.0.0` lets other computers open it,
with the files of that folder.

In seisvol containers a layer is a path (`survey.slmdb/rgt/v1`). Values are decoded, the axes are named
inline, crossline and time, previews read the stored coarser levels, and a layer on a subvolume or a
coarser grid is placed on the volume its `reference` names (nearest sample).

A slice across the fastest dimension of a raw file is slow, because it touches the whole file.
Choosing another order does not rewrite the file.

## From the command line

Show given files from the command line (`.npy`, raw, SEG-Y, `array.zarr`, `store.zarr:name`, or a
seisvol layer such as `survey.slmdb/rgt/v1`):

```bash
geovox volume.npy --mask fault.npy
geovox seis.dat --shape 462 951 651 --order t,x,i   # shape as in the file, slowest dimension first
geovox store.zarr:imp --mask store.zarr:fault --cmap Petrel
geovox survey.slmdb --mask survey.slmdb/rgt/v1 --axes
```

## On a server

Start geovox on the server and forward the port:

```bash
ssh -L 8090:127.0.0.1:8090 user@server     # then open http://127.0.0.1:8090 locally
```

The data stay on the server, and the page draws on your own graphics card. So a slow connection does not slow you down
([video](gallery/ssh.md)):

- **Turning, zooming and changing colors** need nothing from the server.
- **Slices follow the mouse at once**, coarse at first, from a small copy of the volume that the page keeps. When you stop, the
  samples at the resolution of your screen arrive and take its place.
- **You do not wait for a transfer.** Move on, and what is no longer needed is not sent. Slices go before
  large things such as volume rendering, which arrive piece by piece in between.
- **Only what is on screen is sent**, compressed when the connection is slow.

An example: a volume of 1182 × 1902 × 724 samples (6.5 GB) on a server, seen through ssh at 1 to 2.4 MB/s. The first picture
was there after 1.1 s. While a slice was dragged, a frame took 5 ms; about 0.6 s after it stopped, it was sharp. Raw binary, SEG-Y and Zarr
gave about the same. Keep **Full resolution while dragging** off on such a connection: then only a slice or two arrive on the way.

What geovox does about a slow connection, and why: [Designed for ssh](remote.md).

Is the disk of the server slow as well? See [Large volumes on slow storage](how-it-works.md#large-volumes-on-slow-storage).

## Mouse and keyboard

| Action | Input |
| --- | --- |
| Rotate / pan / zoom | Left drag / right or middle drag, or Space + left drag / wheel (trackpad: two fingers, pinch) |
| Touch screen | One finger rotates; two fingers pinch to zoom and move to pan |
| Move a slice | Ctrl + left drag (⌘ + left drag on a Mac); or **Settings → Slices**: a plain drag, or the slice number (↑ ↓ in the field step it) |
| Reset camera and stretch | `r` (the slices stay) |
| Stretch z | `z` / `Z` |
| Save a PNG | `s` (a PDF: **Settings → Save**) |

A click without moving goes to `on_pick` with the keys held (Shift, Alt, ...). A view inside
another page (Jupyter, `embedViewer`, an exported file in an iframe) takes the wheel, drags and
keys once clicked, so the page scrolls over it; a click outside or Esc gives them back.
