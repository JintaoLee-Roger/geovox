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
containers (`.slmdb`, `.szarr`, `.snpy`) are recognized; in a folder format pick the `.json` file inside it. A
container with several volumes then asks which one.

A raw file does not say how to read it: the page asks for the shape, the type, the byte order and
the size of a header. Two dimensions are enough, the third follows from the size of the file.
The dimensions of a raw, `.npy` or `.zarr` file may be in another order than inline, crossline,
time: the order is shown next to the name, a click on it changes it. An overlay takes the order
that fits the volume under it. Both are remembered per file in `~/.geovox/files.json`.

SEG-Y needs `cigsegy` (`pip install cigsegy`), `.zarr` needs `zarr`, seisvol containers need
`seisvol`. They are imported when such a file is opened; if one is missing the page says how to
install it. SEG-Y files must be post-stack volumes with inline and crossline numbers in the
headers.

There is no login: everyone who can reach the port can read volumes. On `127.0.0.1` that means
all users of the machine, for any folder; with another `--host`, only the folder given
(`geovox /data/survey --host 0.0.0.0`) can be read.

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

## Mouse and keyboard

| Action | Input |
| --- | --- |
| Rotate / pan / zoom | Left drag / right, middle or Shift+left drag / wheel |
| Reset camera | Space |
| Move a slice | Ctrl+left drag (or `d` for drag mode); ←/→ select axis, ↑/↓ ±1, PgUp/PgDn ±10 |
| Stretch z / change field of view | `z` / `Z`, `f` / `F` |
| Save image | `s` or Ctrl+S |
