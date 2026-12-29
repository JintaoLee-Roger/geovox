# How fast is it?

Close to desktop programs, although it runs in a browser. It is not the fastest viewer: the data go from Python to the page
before they are drawn, which costs a few milliseconds. In everyday use, such as turning a scene or moving slices, you do not notice them. The exception
is a mesh of several million triangles that has to change many times per second, which is rare
in work with the subsurface.

**This is a simple test, and we do not promise that it is completely fair.** It ran on one computer with a fast graphics card
and with one kind of data, and the programs do not do exactly the same work: other shading, other camera angles, other ways to
store a slice. Take the numbers as rough sizes. [The script](https://github.com/JintaoLee-Roger/geovox/blob/main/docs/performance.py)
is there to run it on your computer, and to correct us.

## What you notice

A film has 24 pictures per second, one every 42 ms, and looks fluent. With that in mind, most differences in the tables below are there
to measure, but not to see:

| What you do | geovox | How it feels |
| --- | --- | --- |
| Turn, zoom, move the scene | about 1 ms or less, also with five million triangles | Fluent, as in a desktop program |
| Drag a slice | 0.3 ms, a little coarser until you let go | Fluent, as in a desktop program |
| Let go, and see all samples | 3 to 13 ms | At once |
| Drag with all samples (`full_res_drag=True`) | up to 30 new slices per second | More than in a film. The hand is more sensitive than the eye, so with quick movements you may notice it |
| A mesh of 100,000 triangles that changes all the time | 5 to 8 ms | Fluent |
| Change the colors, the attribute or the filter of 5 million points | about 5 ms | At once |
| One million triangles that change all the time | 24 to 31 steps per second | Fluent, as a film. VTK has 64 with flat shading and 11 with smooth shading |
| Five million triangles that change all the time | 6 to 9 steps per second | **Not fluent in either program.** VTK has 14 with flat shading and 2 with smooth shading |

"Changes all the time" means one step after the other without a pause, as fast as the program can. Simulations
of the subsurface are seldom shown like that: many have some dozens of steps in all, and you want to look at each of them. At one step per second,
five million triangles are quick enough as well, with a sixth of a second for each step.

A mesh that you load and look at, or replace now and then,
feels about the same as in a desktop program, also with several million triangles: turning it takes about 1 ms.
All of this is for data in memory. With a slow disk or a server, other things decide how it feels, see
[below](#what-the-tables-do-not-show).

## Moving a slice

From moving the slice to the finished picture, in milliseconds. Data in memory, float32.

600 × 950 × 360 samples, 0.8 GB:

| | geovox, while dragging | geovox, all samples | cigvis | VTK, image slices | VTK, textures | PyVista, `slice` | PyVista, slice widget |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Inline | 0.3 | 2.7 | 2.0 | 3.2 | 1.3 | 31 | 72 |
| Crossline | 0.3 | 2.5 | 1.5 | 3.0 | 0.8 | 20 | 68 |
| Time slice | 0.3 | 5.4 | 4.2 | 4.0 | 3.9 | 52 | 138 |

1000 × 1500 × 1200 samples, 7.2 GB:

| | geovox, while dragging | geovox, all samples | cigvis | VTK, image slices | VTK, textures | PyVista, `slice` | PyVista, slice widget |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Inline | 0.3 | 6.2 | 5.0 | 4.4 | 5.6 | 152 | 439 |
| Crossline | 0.2 | 5.2 | 3.6 | 4.0 | 4.0 | 103 | 403 |
| Time slice | 0.2 | 13 | 12 | 5.8 | 11 | 137 | 562 |

- **geovox has two columns, because it does two things.** While you drag, the slice comes from a small preview that the page
  already holds. That is quick for every size, but coarser than the data. All samples follow when the slice rests, or
  during the drag with `Viewer(full_res_drag=True)`; then a page asks for at most 30 slices per second.
- **VTK is written in the two ways that are made for this.** *Image slices* is its own class (`vtkImageSliceMapper`).
  *Textures* puts the samples of a slice, prepared with NumPy, on a rectangle. Both also work in a PyVista plotter.
- **PyVista is measured with its faster settings.** The slice widget (`add_mesh_slice`) has `generate_triangles=True`, without which it
  is much slower. `grid.slice` is left at its default, which is the fast one for regular grids. Both cut the volume as a mesh. That is more general
  than a slice along the samples needs; if you use PyVista for this, take one of the two VTK ways.
- **Why not `grid.slice_index`?** It takes a slice out of the volume much faster than `grid.slice`: 0.2 to 6 ms instead of 8 to 22 for
  0.8 GB. But shown with `add_mesh`, the finished picture takes a quarter to a half longer, so the table has `grid.slice`. The script measures both.
  Its result is an image. To gain from its speed, show the samples as a texture, as in the column *VTK, textures*.

## Turning the scene

One picture from another angle, in milliseconds. PyVista draws with VTK, so they share a column:

| | geovox | cigvis | VTK, PyVista |
| --- | --- | --- | --- |
| Three slices, 0.8 GB | 0.3 | 1.4 | 0.1 |
| Three slices, 7.2 GB | 0.3 | 1.5 | 0.1 |
| Mesh, 100,000 triangles | 0.3 | 0.6 | 0.1 |
| Mesh, 1 million | 0.4 | 1.0 | 0.1 |
| Mesh, 5 million | 0.5 | 1.1 | 0.3 |

Nothing is sent from Python here, so the browser costs almost nothing, also with five million triangles.

## A mesh that changes

New positions and values for every vertex, from the call in Python to the picture, in milliseconds:

| | geovox, smooth shading | VTK, PyVista, smooth shading | geovox, flat shading | VTK, PyVista, flat shading |
| --- | --- | --- | --- | --- |
| 100,000 triangles | 6.1 | 8.7 | 5.5 | 1.6 |
| 1 million | 42 | 94 | 32 | 16 |
| 5 million | 165 | 451 | 114 | 73 |

Smooth shading needs new normals for every step, flat shading (`flat_shading=True` in geovox) does without them. For 100,000 triangles
the times of geovox went from 5 to 8 ms between the rounds, so its two kinds of shading are equally fast there.

With one million triangles and flat shading, geovox shows about 31 steps per second and VTK
64; with smooth shading it is 24 and 11. With five million triangles it is 9 and 14, or 6 and 2. If a step of your
simulation takes longer than that to compute, it makes no difference. For an animation of several million triangles, a desktop program with
flat shading is better.

## Where the difference comes from

**The browser is a program of its own.** cigvis, PyVista and VTK run inside your Python program: they take an array where it lies in
memory and hand it to the graphics card. A page in a browser cannot look into the memory of Python. So geovox has to pack the
data, send them to the page, and unpack them there, also when both are on the same computer. This way is what costs the time, not
the drawing: once the data are in the page, your graphics card draws them, as in a desktop program. That is why turning the scene is about as quick.

| | On the way to the page | Other work | Can it go away? |
| --- | --- | --- | --- |
| Inline or crossline | 1 to 4 ms: turn the samples into bytes and send them | about 1 ms: draw | Not the sending |
| Time slice, 7.2 GB | 3 ms | 7 ms: pick the samples from memory, where they lie far apart; 2 ms: draw | Not the sending |
| Mesh, 1 million triangles, flat | 10 ms: check and pack the arrays in Python; 11 ms: send 8 MB | about 10 ms: put them on the graphics card and draw | Packing in part, not the sending |

With smooth shading, about 10 ms for the normals of the mesh come on top.

**The same separation is what the rest of geovox is built on.** Because the page needs nothing but a connection, Python can run on a server
and the picture on your laptop, several people or an agent can have a page of the same scene, and a scene can be saved as an HTML file that
works without Python. The time on the way to the page is the price for that.

## What the tables do not show

They are for data in memory on your own computer, where desktop programs are at their best. geovox is also made for other cases:

- **A slow disk.** When a slice takes a second to read, or minutes, a few milliseconds do not matter. What matters is whether the
  window stands still meanwhile. In geovox it does not: [a video with a file of 259 GB](gallery/large-data.md).
- **Data on a server.** The scene is drawn on your side, so turning it does not wait for the connection:
  [a video through ssh](gallery/ssh.md).

Volume rendering is not compared: its time depends on how finely the volume is sampled, and every program chooses that in its own way.

## How it was measured

- AMD Ryzen 9 9950X, 96 GB of memory, NVIDIA GeForce RTX 5090, Windows 11; Python 3.13, Chrome 159, cigvis 0.3.1 with VisPy 0.16.1,
  VTK 9.7.3, PyVista 0.49.3.
- 1280 × 720 pixels, no antialiasing. The time ends when the graphics card has finished the picture. Waiting for the monitor,
  and finding out what the mouse points at, are not in it.
- Every number is the median of 40 steps (20 for the changing mesh, 10 for the slice widget of PyVista), and then of three rounds. The programs ran one after the other.
- With a weaker graphics card, drawing takes longer everywhere, and the differences may be others.

```bash
python docs/performance.py geovox      # or cigvis, vtk, pyvista
```
