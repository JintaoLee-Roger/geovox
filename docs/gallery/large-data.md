# Slices that take long to read

| Format | Coarser copy (LOD) | Size | Opened as | Where |
| --- | --- | --- | --- | --- |
| **SEG-Y** | **No** | 3366 × 12799 × 2500 samples, 259 GB | **memory map**, not loaded into memory | USB hard disk |

The file is opened as it is, without converting it. The video shows a box of it, 950 × 3500 × 1101 samples. The three directions of such a file are not equally quick. This is how long the slices in the video took to read:

| Slice in the video | Samples | Time to read it |
| --- | --- | --- |
| Inline | 3500 × 1101 | 0.3 s |
| Crossline | 950 × 1101 | 4 s |
| Time slice | 950 × 3500 | 3 min 48 s |

A viewer that shows a slice when it has been read would leave you waiting that long, at every step. In the video, the scene is never standing still:

- **There is something to see at once.** A coarse picture follows the mouse, and the real samples replace it part by part.
- **You can go on.** The view turns while the time slice is being read, and an unfinished slice can be moved. The new place is there at once, and the old one holds nothing up.
- **Quick slices do not queue.** The inline is sharp a moment after it was moved, the crossline after a few seconds, and the time slice goes on filling in meanwhile.

geovox does not make the disk faster. It lets you work while the disk is busy. [More about it](../how-it-works.md#large-volumes-on-slow-storage)

Only the box is read, and its coarse picture was loaded before. The clock shows the real time, and waiting is speeded up.

```{raw} html
<video class="gv-picture" src="../gallery-files/large-data.mp4" poster="../gallery-files/large-data.webp" preload="none" controls muted loop playsinline></video>
```

```python
from cigsegy import SegyNP
from geovox import Viewer

v = Viewer(clip=dict(x=[40, 989], y=[4300, 7799], z=[60, 1160]))
v.add_volume(SegyNP("survey.sgy"), "seismic", cmap="gray")
v.show()
```

Anything else that can be indexed like a numpy array works the same way.

Data: 3D survey [Z3FUG2012A](https://www.nlog.nl/nlog-mapviewer/smc3d/1011167363), Dutch North Sea, public at NLOG. The slices had not been read before. Opening the file took about 50 s more, to find the positions of its traces.
