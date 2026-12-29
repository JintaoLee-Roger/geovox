# Designed for ssh

The data are on a server, and you sit somewhere else. geovox is made for this case from the start, not adapted to it. This page
tells what it does about the connection, and why. How to set it up: [On a server](open-files.md#on-a-server).

## The connection is the bottleneck

A server reads and computes quickly, and your own graphics card draws quickly. Between the two there is often a line
of a few megabytes per second, and every question to the server takes a round trip. So the work is divided: the server knows how
to get at the data, the page knows how to show them.

```text
      Server                                  Your browser
┌──────────────────┐                     ┌──────────────────┐
│ your files       │  what is missing    │ preview          │
│                  │ <────────────────── │ slices kept      │
│ read             │                     │                  │
│ choose the order │     ssh tunnel      │ color, blend     │
│ round, compress  │                     │ draw             │
│                  │ ──────────────────> │ mouse, keyboard  │
└──────────────────┘   values, in steps  └──────────────────┘
```

These are the rules, the most important first:

1. **The connection never blocks you.** Whatever is on its way, you can turn, zoom, recolor and move on.
2. **What need not be sent is not sent.** Everything that can be done in the page is done there, and what has arrived is kept.
3. **What has to be sent is made small.** Values instead of pictures, no finer than your screen shows, in few bits. This is
   the default, not a limit: [full resolution and full precision](#full-resolution-and-full-precision) can be sent as well.
4. **What takes time arrives step by step**, the most useful part first, and stops when you no longer need it.

## Not sent: everything the page can do itself

The other way would be to draw on the server and send pictures. Then every turn of the scene and every change of color needs new
ones, and each of them comes a round trip late. geovox sends the **values** of a slice, once. The page keeps them on your graphics card and
colors and draws them there:

| You do | What is sent |
| --- | --- |
| Turn, pan, stretch, zoom out | Nothing |
| Zoom in | Nothing for the zoom itself. If the slice was sent coarser than the screen now shows, finer samples follow |
| Change the colormap | The table of its colors, 1 KB. The data are not sent again |
| Change opacity or interpolation, hide a layer | Nothing |
| Show a layer | Nothing if its slices are kept, else this layer |
| Change `clim` | Nothing. If it becomes narrower than about half of the value range, the slice is sent once more with more precision |
| Color, filter or restyle points, lines and meshes | Not the data again: a few numbers, at most a colormap |
| Drag a slice | Nothing while it moves: the preview, which the page has, follows the mouse. The slice is sent when you stop, or pause for 0.15 s |
| Go back to a slice you have seen | Nothing, as long as [it is kept](#kept-what-has-arrived) and fine enough for what the screen shows now |
| Reload the page | The slices; the preview and the page itself only if they have changed |

## Kept: what has arrived

Interpreting is going back and forth, so the same slices are looked at again and again. Three things are kept, each where it saves most:

| What | Where | How long |
| --- | --- | --- |
| Slices that arrived completely | In the page, up to 256 MB (64 MB for each dataset when several stand side by side) | Until the page is reloaded. When it is full, those not used for the longest time go first |
| A slow slice you left before it was complete | On the server, the samples read so far: the last one of each slice plane, up to 256 MB | Come back to it, and the reading goes on where it stopped |
| The preview, points, meshes and the page itself | In the cache of the browser | After a reload the browser asks whether they have changed, and gets them again only then |

256 MB are about 780 inlines of F3 at 8 bits, or 195 with `encoding="f4"` (a single slice above 64 MB is not kept). Nothing has to be set. The rules:

- **Looks do not matter, contents do.** Other colors, or a layer hidden and shown again: the slices kept still serve. A layer added or removed,
  or a value range that turns out to be wider: the page starts afresh. Slices are also kept only for the clip box they were sent with.
- **A finer slice serves for a coarser one**, not the other way round: zoom out, and nothing is sent; zoom in, and what is missing is.
- **Only the layers that are missing are sent.** Show a hidden layer, or refresh a prediction again and again over the same amplitudes:
  of an inline of F3 that is about 3 KB for a mask instead of 287 KB for both. A slice that is read block by block, from a slow file,
  is sent with all its layers.
- **Changes that geovox knows of are never missed.** `update_slice` drops the slice it changes, and `refresh_layer` those of the region that
  changed, of this layer only; the rest stays. After a lost connection everything is asked for again, since the data may have changed meanwhile.
- **You have to tell geovox about a change.** It does not watch arrays or files. If your program writes into the array it has passed, or another one into
  the open file, call `refresh_layer`. Without it, a slice you come back to is the one from before.

## Sent small

One slice of the F3 survey, step by step:

| | Inline, 951 × 362 | Time slice, 591 × 951 |
| --- | --- | --- |
| As it is in the file, 32 bits | 1377 KB | 2248 KB |
| Rounded to 8 bits | 344 KB | 562 KB |
| Compressed as well | 284 KB | 457 KB |
| Only every second sample, when the slice is small on the screen | 76 KB | 120 KB |

The large step is the rounding. To look at amplitudes, 8 bits are usually enough: 254 steps over the value range. When you narrow `clim` to see
small differences, fewer of these steps are left, and geovox sends 16 bits by itself. The data themselves are not changed: `sample` and
`stats` read the original values (`stats` of a whole volume above 268 million samples takes those of the preview, and says so, unless you pass
`exact=True`). Labels are always sent exactly. Compression loses nothing and adds little for noisy data, so it is used only where it makes the picture arrive sooner. geovox measures the speed of
the connection for that; there is nothing to set, and `ssh -C` is not needed.

### Full resolution and full precision

Small is what geovox chooses when you say nothing. It does not mean that you get less than your data hold:

- **Resolution: every sample, as soon as the screen can show it.** Samples are left out only while two or more of them would fall on one
  pixel. Zoom in, and the rest follows by itself, until every sample of the file is there. Nothing has to be set.
- **Precision: you choose it for each layer**, up to the original values:

| `encoding=` | What the page gets | F3 inline, as sent |
| --- | --- | --- |
| `"u8"`, the default for amplitudes | 8 bits; 16 bits by itself when `clim` is narrower than about half of the value range | 284 KB |
| `"u16"` | 16 bits, about 65,000 even steps over the value range | 688 KB |
| `"f2"` | 16-bit floating point | 688 KB |
| `"f4"` | 32-bit floating point: exactly the values of a float32 file | 1377 KB |

```python
viewer.add_volume(data, encoding="f4")
```

or `geovox FILE --encoding f4`. At 2 MB/s, this inline then takes about 0.7 s instead of 0.15 s. It does not block you either: it arrives step by step, as below.

## Sent step by step

- **A preview first.** Once, when the page opens, a small copy of the whole volume is sent (F3: 1 MB instead of 814 MB). From then on
  a slice has a picture at every place, before anything is sent for it. (It can be left out: `Viewer(preview=False)`.)
- **Coarse, then fine.** A large slice is sent as a coarse picture, then in pieces that sharpen it one after the other. If the
  server is still reading, the pieces are sent as they are read.
- **The newest wish first.** When you move on, the rest of the old slice is not sent, unless it is nearly complete.
- **Little is under way at any time**, about 256 KB. What is in the tunnel already cannot be called back, and a new slice queues behind it: at 2 MB/s
  that is 0.13 s, where 5 MB would be 2.5 s.
- **Slices before bulk.** Volume rendering and meshes are sent in pieces, small ones on a slow connection, and let the slices pass.

At 2 MB/s, the inline above takes about 0.15 s, the time slice about 0.25 s. [A video](gallery/ssh.md) shows a file of 4.9 GB at that speed.

## What it costs

- **Volume rendering needs every sample of the volume** or of the clip box, one byte each, compressed. For the amplitudes of F3 that is
  168 MB, about 84 s at 2 MB/s: set a clip box first. Labels and bodies compress far better: the salt body of F3, of the same size, is 1.4 MB.
- **A mesh or a point cloud is sent whole**, once. After that it turns and changes color without the connection.
- **Full resolution while dragging** sends slices all the way. Leave it off on a slow connection.
- **By default the page holds rounded values**, sometimes coarser ones, and the readout under the pointer says so. For exact values ask the
  server (`sample`), or send them all with `encoding="f4"`.
- **The drawing is done on your side**, so your computer needs a graphics card that can do it. The server needs none.

A slow disk is another matter than a slow connection, though both can happen at once:
[Large volumes on slow storage](how-it-works.md#large-volumes-on-slow-storage).
