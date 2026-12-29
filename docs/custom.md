# Your own three.js objects

geovox draws slices, volumes, meshes, lines and points. For everything else there is
[three.js](https://threejs.org), the library underneath: with `add_custom`, a script of yours draws into the scene with it,
and geovox brings the script its data.

A complete example, to copy and run:

```python
import numpy as np
from geovox import Viewer

script = """
export default function ({ THREE, group, data, animate }) {
  const material = new THREE.MeshNormalMaterial();
  for (let i = 0; i < data.xyz.shape[0]; i++) {
    const box = new THREE.Mesh(new THREE.BoxGeometry(6, 6, 6), material);
    box.position.fromArray(data.xyz, 3 * i);
    group.add(box);
  }
  animate((seconds) => group.children.forEach((box, i) => { box.rotation.z = seconds + i; }));
}
"""

xyz = np.random.default_rng(0).uniform(0, 100, (60, 3)).astype("float32")
v = Viewer()
v.add_custom("boxes", script, dict(xyz=xyz), bounds=((0, 0, 0), (100, 100, 100)))
v.show()
```

The script can also be a file. This one draws thousands of arrows as one object:

```python
viewer.add_custom("arrows", "arrows.js", dict(position=xyz, direction=vectors, size=2.0))
```

```js
// arrows.js
export default function ({ THREE, group, data }) {
  const count = data.position.shape[0];
  const cone = new THREE.ConeGeometry(0.5, 2, 12).rotateX(Math.PI / 2);     // points along z
  const arrows = new THREE.InstancedMesh(cone, new THREE.MeshNormalMaterial(), count);
  const one = new THREE.Object3D(), way = new THREE.Vector3();
  function place() {
    for (let i = 0; i < count; i++) {
      one.position.fromArray(data.position, 3 * i);
      one.lookAt(way.fromArray(data.direction, 3 * i).add(one.position));
      one.scale.setScalar(data.size);
      one.updateMatrix();
      arrows.setMatrixAt(i, one.matrix);
    }
    arrows.instanceMatrix.needsUpdate = true;
  }
  place();
  group.add(arrows);
  return { update: place };       // optional: see "Changing it"
}
```

A finished example that moves:
[Water on its way to a well](https://geovox.readthedocs.io/en/latest/gallery/moving-water.html).

Use it for moving things, symbols, lights and materials, models from other programs, your own shaders. For large volumes,
surfaces and point clouds the built-in objects are the better choice: they load step by step, have a colorbar and can be clicked.

## What the script gets

| | |
| --- | --- |
| `THREE` | three.js, the same copy that geovox draws with |
| `group` | a `THREE.Group` for what you make. Positions are sample indices, as everywhere in geovox; z points down |
| `data` | your data, see below |
| `animate(step)` | calls `step(seconds)` before every frame while the object is visible |
| `redraw()` | draws the scene again after a change; not needed in `animate` and `update` |
| `scene`, `camera`, `renderer` | those of the page. Changing them affects everything, so prefer `group` |

These names will stay. three.js itself changes with new versions of geovox (now r187).

## Data

`data` is a dict of anything the script understands:

| In Python | In the script |
| --- | --- |
| NumPy array | a typed array (`Float32Array`, …) with its `shape`; sent as binary, type and values unchanged |
| `bytes`, e.g. `Path("rig.glb").read_bytes()` | an `ArrayBuffer` |
| numbers, text, lists, dicts | the same |

Nothing is converted in silence: `int64`, `bool` and `float16` arrays, which a browser cannot take, are errors that name the
conversion. `float64` arrives as it is, but a graphics card draws only `float32`. With map coordinates in the millions,
subtract an origin first, and put it back with `group.children[0].position`.

## Changing it

```python
dataset = viewer.dataset()
await dataset.update_custom("arrows", dict(size=3.0))             # only this is sent
await dataset.update_custom("arrows", dict(direction=vectors))    # and here only this array
await dataset.update_custom("arrows", script="arrows.js")         # the script, after an edit; the data stay
await dataset.upsert_custom("arrows", "arrows.js", dict(...))     # all of it, or a new object
await dataset.remove_object("arrows")
await dataset.update_scene(objects=[{"id": "arrows", "visible": False}])
```

After an update the script runs again with the new `data`, and an animation starts again. If it returns an `update`, that is
called instead, and what the script has made stays. The arrows above are only placed again. All that can be returned:

```js
return {
  update(patch) { ... },                   // data already has the new values; patch holds only those
  dispose() { clearInterval(timer); },     // only for what you started outside the group
  info: { count },                         // anything to read back: get_state shows it
};
```

Geometries, materials and textures in the group are released for you.

## If something is wrong

An error stays with its object. The rest of the scene goes on, and when a new version of a script fails, the one before
stays on the screen. The message has the line in your file, or the line of a shader:

```text
Failed to load: arrows (Cannot read properties of undefined (reading 'shape') (arrows.js, line 3:32))
```

`wait_ready` raises it, and `get_state` has it as `error` of the object, so that a program or an agent can correct its script.

## Other files

A script file may import files beside it (`import { paint } from "./lib/paint.js"`); they are sent along. `three` is
found by name, so the extensions of three.js work, too: put the file next to your script. For a glTF model that is
`GLTFLoader.js` with the files it imports, from `examples/jsm` of three.js r187:

```js
import { GLTFLoader } from "./loaders/GLTFLoader.js";

export default async function ({ THREE, group, data }) {
  const model = await new GLTFLoader().parseAsync(data.model, "");
  group.add(model.scene, new THREE.HemisphereLight("white", "gray", 3));
}
```

## Good to know

- Custom objects are part of pictures, PDFs and exported HTML files, where they also move.
- They bring their own lights: materials that need light are black without one in the group.
- Clipping works with the materials of three.js; your own `ShaderMaterial` needs `clipping: true` and the clipping chunks of
  three.js. `add_custom(..., clip=False)` leaves an object whole.
- Give transparent materials `depthWrite: false`.
- An `InstancedMesh` that moves needs `frustumCulled = false`, or it may vanish at the edge of the view.
- They cannot be clicked, have no colorbar and are not in files of `save_scene`; the script is in your program anyway.
- A scene of custom objects only needs `bounds=((x0, y0, z0), (x1, y1, z1))`, as geovox does not know what a script draws.

## From another process

Scripts of the program that makes the viewer always work. Over the control connection (`SceneClient`, MCP) they are off,
because a script runs in the browser of everyone who has the page open. Turn it on for clients you trust with that:

```python
viewer = geovox.Viewer(control_token="choose-a-secret", allow_scripts=True)    # or: geovox --allow-scripts
```

```python
await client.upsert_custom("arrows", "arrows.js", dict(position=xyz, direction=vectors, size=2.0))
```

The file is read on the client's machine. Data of an existing object can be updated without the switch. People who only
open the page cannot send scripts.
