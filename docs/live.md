# Live updates and callbacks

A running viewer is changed in place: no restart, no reload.

Applications can react to clicks and update the scene, e.g. for interactive model
inference:

```python
viewer = Viewer()
viewer.add_volume(volume)
viewer.add_mask(np.zeros(volume.shape, np.uint8), name="prediction", encoding="label", clim=(0, 1))

@viewer.on_pick(kind="slice")
async def on_point(event):
    x, y, z = event.hit["sample"]
    await event.dataset.upsert_points("prompt", [(x, y, z)], color="red", size=8)
    await event.dataset.update_slice("z", z, predict(volume[:, :, z], (x, y)), layer="prediction")

@viewer.on_change
async def on_change(event):            # every view change of every page
    print(event.source, event.patch)  # source: panel, keyboard, pointer, command, link, system

viewer.show()
```

`event.dataset` (and `viewer.dataset(pane)`) is the dataset the pick came from: its
writes reach every page of it. On a comparison page, callbacks
of the shown Viewer get the picks of every dataset. `event.page` is the page itself, for page actions
(`get_state`, `update_scene` of that page only, `wait_ready`, `capture`, `pick`). A slow pick callback whose page changed in the meantime gets
`False` from its writes instead of writing stale results.

When the data owner changes a layer — edits the array in place (e.g. labels in a memory map),
or has a new prediction — tell the pages:

```python
dataset = viewer.dataset()
await dataset.refresh_layer("labels", region={"x": [x0, x1], "y": [y0, y1], "z": [z0, z1]})
await dataset.refresh_layer("prediction", data=new_prediction)      # array, .npy or .zarr path
await dataset.refresh_layer(None, data=next_sample, value_range=(lo, hi))  # new range: clim reset
async with viewer.batch():            # several changes, shown together once loaded (no flicker)
    await viewer.dataset("left").refresh_layer(None, data=seismic)
    await viewer.dataset("right").refresh_layer("fault", data=fault)
await dataset.add_layer(prob, name="probability", kind="volume", cmap="hot", value_range=(0, 1))
await dataset.remove_layer("probability")
await dataset.update_scene(layers=[{"name": "prediction", "alpha": 0.6}])
page = viewer.page()                                                # the one open page
await page.wait_ready()                                             # shows all of the above
image = await page.capture()
```

```{important}
geovox does not watch your arrays and files. A page keeps the slices it has received and shows them again without asking, so
after `volume[...] = x`, or after another program has written to an open file, call `refresh_layer`. Without it you may see
the old values, and no error tells you. Changes made through `refresh_layer`, `update_slice` and `add_layer` are shown by themselves.
```
