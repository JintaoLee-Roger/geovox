// Custom objects: a script of the user draws with three.js, geovox brings it its data and keeps
// it like the other objects (core/custom.py packs both).
//
//   export default function ({ THREE, group, data, redraw, animate, scene, camera, renderer }) {
//     group.add(...);                         // what it makes; positions are sample indices
//     return { update(patch) {}, dispose() {}, info: {} };  // all optional
//   }
//
// Every object has a group of its own, so that it can be shown, clipped and removed without knowing
// what is in it. An error stays with its object: the rest of the scene goes on.
import * as THREE from './vendor/three.module.js';
import { readGeometry, reportProgress } from './geometry.js';

const TYPES = { i1: Int8Array, u1: Uint8Array, i2: Int16Array, u2: Uint16Array, i4: Int32Array, u4: Uint32Array,
  f4: Float32Array, f8: Float64Array };
const LINK = 'geovox-module:';

// the bytes of one item of `data` as the script gets it; its own copy, which starts aligned
function item({ dtype, shape }, bytes) {
  const { buffer } = bytes.slice();
  if (dtype === 'bytes') return buffer;
  return Object.assign(new TYPES[dtype](buffer), { shape });
}

function textures(material) {
  const values = [...Object.values(material), ...Object.values(material.uniforms ?? {}).map((u) => u?.value)];
  return values.flat().filter((x) => x?.isTexture);
}

// Release what is in a group on the graphics card.
function release(group) {
  group.traverse((o) => {
    o.geometry?.dispose?.();
    for (const material of [o.material].flat()) {
      if (!material?.isMaterial) continue;
      textures(material).forEach((texture) => texture.dispose());
      material.dispose();
    }
    if (o !== group) o.dispose?.();  // instanced meshes, lights
  });
}

export class CustomLayer {
  constructor(meta, viewer, pane) {
    this.meta = { ...meta };
    this.viewer = viewer;
    this.pane = pane;
    this.object = null;        // the group shown
    this.error = null;
    this.loading = null;
    this.updating = null;
    this.changed = new Set();  // parts to read again (update_custom)
    this.latest = null;        // meta of the latest update
    this.made = null;          // what the script made: { group, hooks, steps, frames }
    this.urls = [];            // of its modules: blob -> name, for messages
  }

  get info() {
    return this.made?.hooks.info;
  }

  // before: something to wait for with what was read, so that objects come in their order
  load(before = null) {
    if (this.object || this.loading) return this.loading;
    const controller = this.controller = new AbortController();
    this.error = null;
    const task = this._load(controller.signal, before).catch((error) => {
      if (!controller.signal.aborted) this._failed(error);
    }).finally(() => {
      if (this.loading === task) this.loading = null;
      reportProgress(this, null);
    });
    this.loading = task;
    return task;
  }

  async _load(signal, before) {
    const { meta } = this, name = meta.name || meta.id;
    const progress = (loaded) => reportProgress(this, { name, loaded, total: meta.nbytes });
    progress(0);
    const bytes = await readGeometry(meta, signal, this.pane, progress);
    await before;
    this.data = { ...meta.params };
    for (const part of meta.data) this.data[part.name] = item(part, bytes.subarray(part.at, part.at + part.nbytes));
    this.run = await this._module(bytes.subarray(0, meta.script_bytes));
    if (!signal.aborted) await this._build(signal);
  }

  // The function that the script exports. Its modules come after those they import; each is a blob.
  async _module(bytes) {
    this.urls.forEach(({ url }) => URL.revokeObjectURL(url));
    this.urls = [];
    for (const { name, source } of JSON.parse(new TextDecoder().decode(bytes))) {
      const text = source.replace(new RegExp(LINK + '(\\d+)', 'g'), (_, k) => this.urls[k].url);
      this.urls.push({ name, url: URL.createObjectURL(new Blob([text], { type: 'text/javascript' })) });
    }
    const module = await import(this.urls.at(-1).url);
    if (typeof module.default !== 'function') throw new Error('the script has to export a function: export default function ({ THREE, group, data }) { ... }');
    return module.default;
  }

  // Run the script into a new group; the one before stays until this has worked.
  async _build(signal) {
    const { viewer } = this;
    const group = new THREE.Group(), made = { group, hooks: {}, steps: [], frames: new Set() };
    group.name = this.meta.id;
    if (this.meta.origin) group.position.set(...this.meta.origin.map((x) => -x));
    try {
      const result = await this.run({
        THREE, group, data: this.data, scene: viewer.scene, camera: viewer.camera, renderer: viewer.renderer,
        redraw: () => { viewer.dirty = true; },
        animate: (step) => this._animate(made, step),
      });
      if (result && typeof result === 'object') made.hooks = result;
      if (made.hooks.info !== undefined) made.hooks.info = JSON.parse(JSON.stringify(made.hooks.info));
      if (signal.aborted) throw new Error('removed while its script ran');
      made.steps.forEach((run) => run(0));  // a picture may be taken before the first frame
      viewer.customGroup.add(group);
      this._tryDrawing(group);
    } catch (error) {
      this._discard(made);
      throw error;
    }
    const before = this.made;
    this.made = made;
    this.object = group;
    this.style();
    if (before) this._discard(before);
  }

  // step(seconds) before every frame, until the object is hidden or removed; an error ends it
  _animate(made, step) {
    let start = null;
    made.steps.push(step);
    const frame = (now) => {
      if (this.made !== made || !this.object?.visible) return;
      start ??= now;
      try {
        step((now - start) / 1000);
      } catch (error) {
        this.viewer.animated.delete(frame);
        this._failed(error);
      }
      this.viewer.dirty = true;
    };
    made.frames.add(frame);
    this.viewer.animated.add(frame);
  }

  // Draw the group once into a single pixel: what three.js cannot draw (an array type that WebGL
  // lacks, a shader that does not compile) is then an error here, not one of every frame.
  _tryDrawing(group) {
    const { renderer, camera } = this.viewer, { debug } = renderer;
    group.traverse((o) => {
      for (const [name, { array }] of Object.entries(o.geometry?.attributes ?? {})) {
        if (array instanceof Float64Array) throw new Error(`the attribute ${name} is float64, which a graphics card cannot draw: send float32`);
      }
    });
    const errors = [], culled = [], before = debug.onShaderError, target = renderer.getRenderTarget();
    debug.onShaderError = (gl, program, vertex, fragment) => {
      for (const [kind, shader] of [['vertex', vertex], ['fragment', fragment]]) {
        const log = gl.getShaderInfoLog(shader)?.replace(/\0/g, '').trim();
        if (!log) continue;
        const line = Number(log.match(/ERROR: \d+:(\d+)/)?.[1]);
        errors.push(`${kind} shader: ${log.split('\n')[0]}`
          + (line ? ` in "${gl.getShaderSource(shader).split('\n')[line - 1]?.trim()}"` : ''));
      }
      if (!errors.length) errors.push(`shader: ${gl.getProgramInfoLog(program)}`);
    };
    group.traverse((o) => {
      if (!o.frustumCulled) return;
      o.frustumCulled = false;  // also what is out of sight now
      culled.push(o);
    });
    this.pixel ??= new THREE.WebGLRenderTarget(1, 1);
    try {
      renderer.setRenderTarget(this.pixel);
      renderer.render(group, camera);
    } finally {
      renderer.setRenderTarget(target);
      debug.onShaderError = before;
      culled.forEach((o) => { o.frustumCulled = true; });
    }
    if (errors.length) throw new Error(errors.join('; '));
  }

  // After an error of a frame: whether this object can still be drawn; if not, it is taken out.
  drawable() {
    if (!this.object) return true;
    try {
      this._tryDrawing(this.object);
      return true;
    } catch (error) {
      this._discard(this.made);
      this.object = this.made = null;
      this._failed(error);
      return false;
    }
  }

  _discard(made) {
    made.frames.forEach((frame) => this.viewer.animated.delete(frame));
    made.group.removeFromParent();
    try {
      made.hooks.dispose?.();
    } catch (error) {
      console.error(error);
    }
    release(made.group);
    this.viewer.dirty = true;
  }

  // The message, with the place in the script if the error has one.
  _failed(error) {
    console.error(error);
    const [, url, line, column] = String(error?.stack).match(/(blob:[^\s)]+?):(\d+):(\d+)/) ?? [];
    const module = this.urls.find((m) => m.url === url);
    const message = String(error?.message ?? error);  // three.js puts whole arrays into some
    this.error = `${message.length > 500 ? message.slice(0, 500) + '…' : message}${module ? ` (${module.name}, line ${line}:${column})` : ''}`;
  }

  // update_custom: read what has changed, then the script's own update, or run it again. One at a
  // time; what comes in the meantime is taken together.
  updateArrays(meta, parts) {
    this.latest = meta;
    parts.forEach((part) => this.changed.add(part));
    this.updating ??= this._readChanges().finally(() => { this.updating = null; });
    return this.updating;
  }

  async _readChanges() {
    const { signal } = this.controller;
    for (let failures = 0; this.changed.size && this.object;) {
      const meta = this.latest, parts = [...this.changed];
      this.changed.clear();
      const binary = parts.filter((part) => !part.startsWith('param:') && (part === 'script' || meta.data.some((d) => 'data:' + d.name === part)));
      let read;
      try {
        read = await Promise.all(binary.map((name) => readGeometry(meta, signal, this.pane, () => {}, null, { name,
          nbytes: name === 'script' ? meta.script_bytes : meta.data.find((d) => 'data:' + d.name === name).nbytes })));
      } catch (error) {
        if (signal.aborted) return;
        parts.forEach((part) => this.changed.add(part));
        if (this.latest === meta) {  // else replaced on the server while it was read
          if (++failures > 3) {
            this._failed(error);
            return;  // still in `changed`: the next update reads them
          }
          await new Promise((resolve) => { setTimeout(resolve, 200 * failures); });
        }
        continue;
      }
      if (signal.aborted) return;
      const { version, params, data, nbytes, script_bytes } = meta, patch = {};
      Object.assign(this.meta, { version, params, data, nbytes, script_bytes });
      for (const part of parts) {
        const name = part.slice(part.indexOf(':') + 1), at = binary.indexOf(part);
        if (part === 'script') continue;
        const now = at >= 0 ? item(data.find((d) => d.name === name), read[at]) : params[name];
        if (now !== undefined) patch[name] = this.data[name] = now;
      }
      try {
        const script = binary.indexOf('script');
        if (script >= 0) this.run = await this._module(read[script]);
        if (script < 0 && this.made?.hooks.update) await this.made.hooks.update(patch);
        else await this._build(signal);
        this.error = null;
      } catch (error) {
        if (!signal.aborted) this._failed(error);
      }
      this.viewer.dirty = true;
    }
    if (!this.object && this.latest) {  // unloaded: loading it again reads the latest version
      const { version, params, data, nbytes, script_bytes } = this.latest;
      Object.assign(this.meta, { version, params, data, nbytes, script_bytes });
      this.changed.clear();
    }
  }

  style(patch = {}) {
    Object.assign(this.meta, patch);
    if (!this.object) return;
    this.object.visible = this.meta.visible;
    this.object.userData.clip = this.meta.clip;
    this.viewer.dirty = true;
  }

  remove() {
    this.controller?.abort();
    this.loading = null;
    if (this.made) this._discard(this.made);
    this.object = this.made = null;
    this.data = this.run = null;
    this.urls.forEach(({ url }) => URL.revokeObjectURL(url));
    this.urls = [];
    this.pixel?.dispose();
    this.pixel = null;
  }
}
