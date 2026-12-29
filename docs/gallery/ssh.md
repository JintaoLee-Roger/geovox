# Data on a server

| Format | Coarser copy (LOD) | Size | Opened as | Where | Connection |
| --- | --- | --- | --- | --- | --- |
| **Raw binary**, float32 | **No** | 923 × 1126 × 1168 samples, 4.9 GB | **memory map**, not loaded into memory | on a server, through `ssh` | about **2 MB/s** (16 Mbit/s) |

Your data are on a server, and you look at them as if they were on your computer. geovox runs where the data are, `ssh` forwards one port, and the page opens in your own browser. The server needs no display, and nothing is installed on your side.

At that speed, copying the file would take about 40 minutes. Here the first picture is there after half a second, and all three slices are sharp after 3.4 seconds, with 3.4 MB received. During the whole video, **5.3 MB** came over the network, the page itself included.

- **Nothing is copied first.** Only what you look at travels, at the resolution of your screen.
- **Slices follow the mouse at once**, coarse at first, because the page keeps a small copy of the volume.
- **They sharpen part by part.** What the server has read is sent and shown right away, while it reads the rest.
- **Turning, zooming and coloring need no network.** Your own graphics card draws the scene, so it is as smooth as with a file of your own.
- **You can always go on**, whether the disk or the connection is the slow part.

```{raw} html
<video class="gv-picture" src="../gallery-files/ssh.mp4" poster="../gallery-files/ssh.webp" preload="none" controls muted loop playsinline></video>
```

```bash
# on the server, where the data are
geovox seismic.dat --shape 923 1126 1168

# on your computer; then open http://127.0.0.1:8090
ssh -L 8090:127.0.0.1:8090 user@server
```

## On the disk or in memory?

In the video the file is **opened as a memory map**: the server reads from its disk what a slice needs, and nothing is loaded before. The two ways ask different things of a server:

| | Memory map (the video) | Array loaded into memory |
| --- | --- | --- |
| Memory needed | little; also for files far larger than the memory | the whole volume, here 4.9 GB |
| Before the first picture | nothing to wait for | the whole file has to be read |
| A time slice, the slowest direction | about 3 s, filling in part by part | about 0.5 s |
| In Python | `np.memmap(...)`, `np.load(..., mmap_mode="r")` | `np.fromfile(...)`, `np.load(...)` |

The command `geovox FILE` always uses a memory map. The operating system keeps what has been read in free memory, so a slice that you come back to is as quick as from an array in memory: the 0.5 s were measured that way. To show the slower case, the video had the system forget the file before each time slice. The clock is the real time.

The same with a scene of your own: start it with `Viewer(port=8090)` in a script on the server. An agent can work there as well, next to the data and the GPU, in the scene that you see: [An agent and you in one scene](agent.md).

Data: Parihaka 3D, New Zealand Petroleum & Minerals.

More: [On a server](../open-files.md#on-a-server) · [Designed for ssh](../remote.md)
