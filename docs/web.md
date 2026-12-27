# Your own page, Jupyter and embedding

geovox views inside a page you or an agent write, or a notebook.

## Your own page

A toolbar, your layout and several views, served by the same Python process: put the page in
a directory and pass `host_dir`. It is served at `/app/` on the viewer's origin (`/` opens it),
so no second server and no `embed_origins`. The page calls Python with `send`:

```python
left.compare_with(right)                    # panes "left" and "right"
viewer = Viewer(host_dir="web")             # (the Viewer that is shown)

@viewer.on_message
async def handle(event):                    # event.message: untrusted JSON from the page
    if event.message.get("action") == "sample":
        k = int(event.message["k"])
        seis = load_sample(k)
        await viewer.dataset("left").refresh_layer(None, data=seis, value_range=(seis.min(), seis.max()))
        return {"sample": k}                # resolves send() in the page
```

```js
// web/app.js
import { embedViewer, linkViews } from "/embed.js";
const a = embedViewer(document.getElementById("a"), undefined, { pane: "left" });
const b = embedViewer(document.getElementById("b"), undefined, { pane: "right" });
let unlink = linkViews([a, b]);             // cameras and slices follow each other
await a.send({ action: "sample", k: 3 });   // runs on_message; resolves after the pages have the change
```

## Jupyter

`geovox.display(volume, ...)` shows a volume in a notebook cell (an iframe) and returns
the Viewer; for a Viewer you built, `viewer.display()`. The server runs in the background
of the kernel. Later cells change what it shows; each `display()` call adds another page
with its own camera. The view needs the kernel: when the kernel stops, so does the view.
See [`examples/demo_notebook.ipynb`](../examples/demo_notebook.ipynb).

```python
v = geovox.display(vol, masks=[dict(data=fault, cmap="jet", alpha=0.7)],
                    port=8095, height=600, cmap="Petrel", axes=True)
await v.dataset().update_scene(slices=[{"axis": 2, "index": 120}])   # a later cell
```

Running the cell again stops the earlier viewer of the kernel on that port and starts the
new one there, so the port stays the same. A port used by another process raises at once;
`port=0` picks a free one. When the notebook runs on another machine, forward the viewer
port and pass the address the browser reaches: `display(..., url="http://127.0.0.1:8095")`.

## Embedding

Mount the viewer under a path of your web app (`Viewer(base_path="/viewer")` or
`--base-path /viewer`) and embed it:

```html
<div id="seismic" style="height:540px"></div>
<script type="module">
  import { embedViewer } from "/viewer/embed.js";
  const view = embedViewer(document.getElementById("seismic"), undefined,
                           { sections: ["layers", "slices"], keyboard: false });
  view.onPick(({ hit }) => console.log(hit.sample));
  view.onChange(({ source, origin, patch }) => { if (origin !== "host") console.log(source, patch); });
  view.onConnectionChange(({ connected, view_id }) => console.log(connected, view_id));
  await view.ready;
  await view.updateScene({ slices: [{ axis: 2, index: 90 }] }, { origin: "host" });
  await view.waitReady();
  const state = await view.getState();
  const shot = await view.capture({ format: "png" });
</script>
```

Methods: `getState`, `updateScene(patch, {missing, origin})`, `send(message)` (to
`@viewer.on_message`), `waitReady`, `capture`,
`convertCoordinates(position, {from, to})`, `onChange`, `onPick`, `onConnectionChange`
(the `view_id` changes on a reconnect; `connection` holds the current one), `destroy`.
`updateScene` changes this page only (the server's `update_scene` changes every page).
Options: `pane`, `controls` (false hides Settings and turns off the z keys), `sections` (Settings sections to show:
`layers`, `slices`, `geometry`, `view`, `clip`, `volume`, `colorbar`, `axes`, `export`, `shortcuts`,
`details`; clipping and volume rendering are in the section View), `keyboard`
(false leaves all keys to the host page, Space+drag panning too: right or middle drag still pans), `credit` (false removes the "Powered by geovox" link), `activate` (default true: the view takes the wheel,
drags and keys once clicked, and that click picks nothing, so the page scrolls over it; a click
outside or Esc gives them back; false: at once, for a page that is mostly the view). `Viewer.embed_url(base_url, pane=...)` builds the address
in Python. A plain iframe
(`/embed.html?controls=0&sections=layers&keyboard=0`) also works. Cross-origin hosts must be
allowed with `embed_origins=[...]` / `--embed-origin`. `linkViews([a, b], {camera, slices, from})`
(also from `embed.js`) links the cameras and slice positions of embedded views and returns
`unlink()`.
