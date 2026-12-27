# Large volumes with a coarser copy

| Format | Coarser copy (LOD) | Size | Opened as | Where |
| --- | --- | --- | --- | --- |
| **Zarr**, compressed in chunks | **Yes**, every 4th sample | 3842 × 6429 × 1626 samples, 40 billion | read from the disk chunk by chunk, not loaded into memory | hard disk |

The larger a volume, the more blurred is its preview, the picture you see until the samples have been read. Some formats keep a coarser copy of the volume beside the samples (levels of detail), and geovox uses it by itself. Then the blurred picture is only there while you drag.

The video shows the whole volume. A time slice of 3842 × 6429 samples gets clearer in three steps:

| | What you see | One value for every |
| --- | --- | --- |
| While you drag it | the usual preview, blurred | 41 samples in each direction |
| 0.1 s after you let go | the coarser copy, all of it clear | 4 samples in each direction |
| From then on, part by part, until 47 s | the samples themselves | sample |

- **You need not wait to see where you are.** For finding a place, the coarser copy is often enough. Move on, and the next place is as clear.
- **It goes on getting better while you work.** Every part is shown as soon as it has been read. In the video, the folds get their fine lines from the front to the back.
- **What is shown in the end is the data.** The coarser copy is only there until the samples have been read.

The slices had not been read before; the preview, which is made from the coarser copy, had been loaded. The clock shows the real time, and waiting is speeded up.

```{raw} html
<video class="gv-picture" src="../gallery-files/levels.mp4" poster="../gallery-files/levels.webp" preload="none" controls muted loop playsinline></video>
```

```python
from geovox import Viewer

v = Viewer()
v.add_volume("survey.slmdb", "seismic", cmap="gray")   # a Zarr store (seisvol) with a coarser copy
v.show()
```

Your own Zarr store with several levels, or any other format, takes a small class: [Coarser copies, with the code](../scenes.md#coarser-copies-levels-of-detail).

A file without a coarser copy works as well, only its first picture is less clear: [Slices that take long to read](large-data.md).
