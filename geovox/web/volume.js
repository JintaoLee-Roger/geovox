// Volume rendering: one layer drawn as a translucent cloud, ray marched. It has every sample of the
// volume, or of the clip box, on the graphics card, as 8-bit codes read for it alone. What does not
// fit is an error; showing a part or a thinned volume instead is up to who runs the scene.
// One texture has a limit of its own, far below the memory of the card: a large box is cut into
// bricks, a texture each, drawn one after the other from the back to the front.

import * as THREE from './vendor/three.module.js';
import { fetchPieces, parseFrame } from './protocol.js';
import { MAX_CLIP, VOLUME_DEFAULTS, VOLUME_FRAGMENT, VOLUME_VERTEX } from './shaders.js';

const AT_ONCE = 3;  // blocks asked for together
const BRICK = 2 ** 28;  // samples in one texture at most
const SLOW = 50, COARSEST = 8;  // ms between frames while the scene moves; how much longer the steps may get then

const ADVICE = 'Clip the scene to a part, or show a thinned volume';

const covers = (outer, inner) => inner.every(([lo, hi], a) => outer[a][0] <= lo && hi <= outer[a][1]);
const overlap = (a, b) => a.every(([lo, hi], i) => lo < b[i][1] && b[i][0] < hi);
const sizeOf = (box) => box.map(([lo, hi]) => hi - lo);

// The box cut into bricks: `box` is what a brick draws, `kept` what its texture has, one sample more
// where another brick follows (to interpolate across), `at` its place among the bricks.
function bricks(box, most) {
  const size = sizeOf(box), count = size.map((n) => n <= most ? 1 : Math.ceil(n / (most - 2)));
  const part = () => size.map((n, a) => Math.ceil(n / count[a]) + (count[a] > 1 ? 2 : 0));
  for (let p = part(); p[0] * p[1] * p[2] > BRICK; p = part()) count[p.indexOf(Math.max(...p))]++;
  const cut = (a, i) => box[a][0] + Math.round(size[a] * i / count[a]);
  const out = [];
  for (let i = 0; i < count[0]; i++) for (let j = 0; j < count[1]; j++) for (let k = 0; k < count[2]; k++) {
    const at = [i, j, k], own = at.map((n, a) => [cut(a, n), cut(a, n + 1)]);
    out.push({ at, box: own, kept: own.map(([lo, hi], a) => [Math.max(lo - 1, box[a][0]), Math.min(hi + 1, box[a][1])]) });
  }
  return out;
}

export class VolumeRendering {
  constructor(viewer, options, pane, viewId) {
    this.viewer = viewer;
    this.pane = pane;
    this.viewId = viewId;  // the server knows how fast this page's connection is
    this.options = { ...VOLUME_DEFAULTS, ...options };
    this.data = null;   // what is on the card, see _start
    this.error = null;  // {key, message}: why what is wanted cannot be drawn
    this.mesh = null;
    this.onChange = () => {};  // progress or error
    this.moving = { since: 0, slow: 0, steps: 1 };  // see pace
    this.coarser = 1;  // steps this many times longer
    viewer.canvas.addEventListener('webglcontextlost', () => {
      if (!this.data) return;
      this.data.abort.abort();
      this.data = null;  // its textures are gone
      this.error = { key: this._wanted()?.key, message: `Volume rendering: the graphics card gave up, most likely out of memory. ${ADVICE}` };
      this.onChange();
    });
  }

  // For every frame of the page: whether the scene moves (`drawing` one frame after the other) and
  // how long the last one took. A card that is too slow for all steps gets longer ones until the
  // scene rests. Pictures that are saved always have all steps.
  pace(now, drawing) {
    const m = this.moving, took = now - (m.last ?? now), before = m.drawing;
    Object.assign(m, { last: now, drawing });
    if (!this.mesh?.visible) return;
    if (drawing && m.resting) m.resting = false;
    else if (drawing) {
      if (!m.since) Object.assign(m, { since: now, slow: 0, steps: Math.max(1, m.steps / 2) });  // perhaps faster now
      else if (before) m.slow = took > SLOW ? m.slow + 1 : 0;
      if (m.slow >= 2 && m.steps < COARSEST) Object.assign(m, { slow: 0, steps: m.steps * 2 });
      m.drawn = now;
    } else if (m.since && now - m.drawn > 200) {
      m.since = 0;
      if (m.steps > 1) this.viewer.dirty = m.resting = true;  // once more, with all steps
    }
    this.coarser = m.since ? m.steps : 1;
  }

  // patch: VOLUME_DEFAULTS fields
  set(patch) {
    Object.assign(this.options, patch);
    if (patch.enabled) this.error = null;  // try again
    this.viewer.dirty = true;
    this.update();
  }

  // The index of the layer drawn (null: the base); -1: it does not exist, so nothing is drawn.
  layer() {
    const { layer: name } = this.options, { layers } = this.viewer;
    return name == null ? layers.length ? 0 : -1 : layers.findIndex((l) => l.name === name);
  }

  // symmetric null: on when clim is about centered on zero, as for seismic amplitudes
  get symmetric() {
    const { symmetric } = this.options;
    if (symmetric != null) return symmetric;
    const [lo, hi] = this.viewer.layers[this.layer()]?.clim ?? [0, 1];
    return lo < 0 && hi > 0 && Math.min(-lo, hi) >= 0.5 * Math.max(-lo, hi);
  }

  // {layer, box, key} to have on the card now; null: switched off
  _wanted() {
    const layer = this.options.enabled ? this.viewer.layers[this.layer()] : null;
    if (!layer) return null;
    const box = this.viewer.regionBox();
    const log = layer.norm === 'log';  // then the codes are of log(value), or the lower decades would share one
    return { layer, box, log, key: `${layer.uid}|${layer.generation}|${box}|${log}` };
  }

  // Something is still to come (wait_ready waits for it).
  get loading() {
    const want = this._wanted();
    return !!want && !this.error && !(this._has(want) && this.progress === 1);
  }

  get progress() {
    const d = this.data;
    return d?.blocks ? 1 - (d.todo.size + d.running) / d.blocks.length : 0;
  }

  _has({ layer, box, log }) {
    return this.data?.uid === layer.uid && this.data.log === log && covers(this.data.box, box);
  }

  // Read what is wanted and not there yet. Call it when the clip box or the layers have changed.
  // What was read stays while the rendering is off, and is read on when it is on again.
  update() {
    const d = this.data, want = this._wanted();
    if (d) {
      const layer = this.viewer.layers.find((l) => l.uid === d.uid);
      if (!layer || (d.generation !== null && layer.generation > d.generation)) this.drop();
    }
    if (this.error && this.error.key !== want?.key) {
      this.error = null;
      this.onChange();
    }
    if (!want || this.error || (want.layer.preview === false && this.viewer.view.preview !== false)) return;  // its value range is not known yet
    if (!this._has(want)) this._start(want);
    this._read(this.data);
  }

  // Samples inside `box` have changed: these blocks again.
  changed(uid, box) {
    const d = this.data;
    if (d?.uid !== uid) return;
    if (!d.blocks) d.again = true;
    else d.blocks.forEach((b, i) => overlap(b, box) && this._again(d, i));
    this._dropFirst(d);
    this.update();
  }

  _again(d, i) {
    d.turn[i] = (d.turn[i] ?? 0) + 1;  // an answer on its way is not used
    d.todo.add(i);
  }

  _start({ layer, box, log }) {
    this.drop();
    this.data = { uid: layer.uid, name: layer.name, box, log, blocks: null, todo: new Set([null]), turn: [], running: 0,
      again: false, generation: null, q: null, holes: false, bricks: [], first: null, abort: new AbortController() };
  }

  // Forget what was read (it is of another server, or not wanted any more).
  drop() {
    const d = this.data;
    if (!d) return;
    d.abort.abort();
    this._dropFirst(d);
    this._gl((gl) => d.bricks.forEach((b) => gl.deleteTexture(b.texture)));
    this.data = null;
    this.viewer.dirty = true;
  }

  _dropFirst(d) {
    if (d.first) this._gl((gl) => gl.deleteTexture(d.first.texture));
    d.first = null;
    this.viewer.dirty = true;
  }

  _read(d) {
    while (this.data === d && this.options.enabled && d.todo.size && d.running < (d.blocks ? AT_ONCE : 1)) {
      const [i] = d.todo;
      d.todo.delete(i);
      d.running++;
      this._block(d, i).then(() => d.running--, (error) => {
        d.running--;
        if (this.data !== d) return;  // given up
        this.drop();
        this.error = { key: this._wanted()?.key, message: `Volume rendering: ${error.message}` };
      }).then(() => {
        if (this.data === d && d.blocks && !d.todo.size && !d.running) this._dropFirst(d);
        this.onChange();
        if (this.data) this.update();
      });
    }
  }

  // Block i; null: the list of the blocks, with a coarse picture of all of it if the file has one.
  async _block(d, i) {
    const turn = d.turn[i];
    const url = new URL('./volume', import.meta.url);
    url.search = new URLSearchParams({ pane: this.pane, view_id: this.viewId, name: d.name, box: d.box.flat().join(','), ...(d.log && { log: 1 }), ...(i !== null && { block: i }) }).toString();
    const body = await fetchPieces(url, { signal: d.abort.signal });
    if (body instanceof Response) throw new Error((await body.text()).trim() || 'the volume cannot be read');
    const frame = await parseFrame(body.buffer);
    if (this.data !== d) return;
    if (d.q && String(d.q) !== String(frame.q)) {  // the codes stand for other values now
      this._start(this._wanted() ?? { layer: this.viewer.layers.find((l) => l.uid === d.uid), box: d.box, log: d.log });
      return;
    }
    if (!d.blocks) {
      await this._allocate(d);
      if (this.data !== d) return;
      d.q = frame.q;
      d.generation = frame.generation;
      d.blocks = frame.boxes;
      d.todo = new Set(d.blocks.keys());
      if (frame.first && !d.again) this._takeFirst(d, frame.first, frame.parts[0]);
      return;
    }
    d.generation = Math.max(d.generation, frame.generation);
    if (d.turn[i] !== turn) return;
    const { array, shape } = frame.parts[0], box = d.blocks[i], { state } = this.viewer.renderer;
    d.holes ||= array.includes(0);
    this._gl((gl) => {
      state.pixelStorei(gl.UNPACK_ROW_LENGTH, shape[2]);
      state.pixelStorei(gl.UNPACK_IMAGE_HEIGHT, shape[1]);
      for (const { kept, texture } of d.bricks) {
        if (!overlap(kept, box)) continue;
        const part = kept.map(([lo, hi], a) => [Math.max(lo, box[a][0]), Math.min(hi, box[a][1])]);
        const [nx, ny, nz] = sizeOf(part), [x, y, z] = part.map(([lo], a) => lo - kept[a][0]);
        [gl.UNPACK_SKIP_IMAGES, gl.UNPACK_SKIP_ROWS, gl.UNPACK_SKIP_PIXELS].forEach((name, a) => state.pixelStorei(name, part[a][0] - box[a][0]));
        state.bindTexture(gl.TEXTURE_3D, texture);
        gl.texSubImage3D(gl.TEXTURE_3D, 0, z, y, x, nz, ny, nx, gl.RED, gl.UNSIGNED_BYTE, array);
      }
    });
    this.viewer.dirty = true;
  }

  // Every `step`-th sample, seen where the samples themselves are still to come.
  _takeFirst(d, step, { array, shape }) {
    const linear = !array.includes(0);
    d.first = { step, shape, texture: null };
    try {
      this._gl((gl) => {
        d.first.texture = this._texture(gl, shape, linear);
        gl.texSubImage3D(gl.TEXTURE_3D, 0, 0, 0, 0, shape[2], shape[1], shape[0], gl.RED, gl.UNSIGNED_BYTE, array);
      });
    } catch {
      this._dropFirst(d);  // it can do without
    }
    this.viewer.dirty = true;
  }

  // All the bricks, before anything is read for them; empty (code 0: no value). Only a write takes
  // the memory, so without one the card would be full halfway. The page goes on in between.
  async _allocate(d) {
    const most = this.viewer.renderer.getContext().getParameter(WebGL2RenderingContext.MAX_3D_TEXTURE_SIZE);
    for (const brick of bricks(d.box, most)) {
      if (this.data !== d) return;
      this._gl((gl) => {
        d.bricks.push(brick);
        brick.texture = this._texture(gl, sizeOf(brick.kept));
        gl.texSubImage3D(gl.TEXTURE_3D, 0, 0, 0, 0, 1, 1, 1, gl.RED, gl.UNSIGNED_BYTE, new Uint8Array(1));
        this._check(gl, `${sizeOf(d.box).join(' × ')} samples are more than this graphics card takes. ${ADVICE}`);
      });
      await new Promise((resolve) => setTimeout(resolve));
    }
    d.linear = null;
  }

  _texture(gl, shape, linear = false) {
    const texture = gl.createTexture();
    this.viewer.renderer.state.bindTexture(gl.TEXTURE_3D, texture);
    for (const side of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T, gl.TEXTURE_WRAP_R]) gl.texParameteri(gl.TEXTURE_3D, side, gl.CLAMP_TO_EDGE);
    this._filter(gl, linear);
    gl.texStorage3D(gl.TEXTURE_3D, 1, gl.R8, shape[2], shape[1], shape[0]);
    return texture;
  }

  // of the texture that is bound
  _filter(gl, linear) {
    for (const name of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_3D, name, linear ? gl.LINEAR : gl.NEAREST);
  }

  // Direct calls beside three.js, which would keep a copy of the volume in the memory of the page.
  _gl(work) {
    const { state } = this.viewer.renderer, gl = this.viewer.renderer.getContext();
    const plain = () => {
      for (const name of [gl.UNPACK_ROW_LENGTH, gl.UNPACK_IMAGE_HEIGHT, gl.UNPACK_SKIP_PIXELS, gl.UNPACK_SKIP_ROWS, gl.UNPACK_SKIP_IMAGES]) state.pixelStorei(name, 0);
      state.unbindTexture();
    };
    for (let i = 0; i < 8 && gl.getError(); i++);  // not ours
    state.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    for (const name of [gl.UNPACK_FLIP_Y_WEBGL, gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL]) state.pixelStorei(name, false);
    plain();
    try {
      work(gl);
    } finally {
      plain();
    }
    this._check(gl);
  }

  // `refused`: the error when the card does not take it (its memory, or the size of one texture).
  _check(gl, refused = null) {
    const error = gl.getError();
    if (error && error !== gl.CONTEXT_LOST_WEBGL) throw new Error(refused ?? (error === gl.OUT_OF_MEMORY ? `the memory of the graphics card is full. ${ADVICE}` : `the graphics card reports error ${error}`));
  }

  // The box drawn (layer 3, in a pass of its own), if there is something to draw; null else.
  visible() {
    const want = this._wanted();
    const on = !!want && !!this.data?.blocks && this._has(want);
    if (this.mesh) this.mesh.visible = on;
    if (!on) return null;
    if (!this.mesh) {
      const { shape: [nx, ny, nz], group } = this.viewer;
      const texture = this.texture = new THREE.Data3DTexture();  // stands for that of a brick
      const first = this.first = new THREE.Data3DTexture();      // and for d.first
      const material = new THREE.ShaderMaterial({
        glslVersion: THREE.GLSL3, vertexShader: VOLUME_VERTEX, fragmentShader: VOLUME_FRAGMENT,
        side: THREE.BackSide, transparent: true, depthTest: false, depthWrite: false,
        uniforms: {
          uVol: { value: texture }, uFirst: { value: first }, uFirstSize: { value: new THREE.Vector3() }, uHoles: { value: false }, uQ: { value: new THREE.Vector2() }, uClim: { value: new THREE.Vector2() },
          uRamp: { value: new THREE.Vector2() }, uLut: { value: null },
          uOrigin: { value: new THREE.Vector3() }, uSize: { value: new THREE.Vector3() }, uCam: { value: new THREE.Vector3() },
          uBrickLo: { value: new THREE.Vector3() }, uBrickHi: { value: new THREE.Vector3() },
          uKeptOrigin: { value: new THREE.Vector3() }, uKeptSize: { value: new THREE.Vector3() },
          uStep: { value: 1 }, uDensity: { value: 0.1 }, uSym: { value: false }, uInvert: { value: false },
          uLog: { value: false }, uLogCodes: { value: false }, uMode: { value: 0 }, uNormal: { value: new THREE.Matrix3() },
          uDepth: { value: null }, uViewport: { value: new THREE.Vector2() }, uLocalToView: { value: new THREE.Matrix4() },
          uNear: { value: 1 }, uFar: { value: 100 },
          uClip: { value: Array.from({ length: MAX_CLIP }, () => new THREE.Vector4()) }, uClipCount: { value: 0 },
        },
      });
      const geometry = new THREE.BoxGeometry(nx, ny, nz).translate((nx - 1) / 2, (ny - 1) / 2, (nz - 1) / 2);
      this.mesh = new THREE.Mesh(geometry, material);
      this.mesh.frustumCulled = false;
      this.mesh.layers.set(3);
      group.add(this.mesh);
    }
    return this.mesh;
  }

  // Whether the largest value along a ray has to be found among several bricks. Each finds its
  // own; drawn into a target with depth, where the largest is the nearest (gl_FragDepth).
  get byDepth() {
    return this.options.mode === 'mip' && this.data.bricks.length > 1;
  }

  // Into the current target, in front of `depth` (what else is drawn).
  render(depth) {
    const v = this.viewer, { renderer: r, camera } = v, o = this.options, d = this.data, k = this.layer();
    const linear = v.layers[k].interp === 'linear';
    if (linear !== d.linear) {
      this._gl((gl) => {
        for (const { texture } of d.bricks) {
          r.state.bindTexture(gl.TEXTURE_3D, texture);
          this._filter(gl, linear);
        }
      });
      d.linear = linear;
    }
    const u = this.mesh.material.uniforms;
    u.uOrigin.value.set(...d.box.map(([lo]) => lo));
    u.uSize.value.set(...sizeOf(d.box));
    u.uHoles.value = linear && (d.holes || !!d.first);
    u.uFirstSize.value.set(...(d.first ? d.first.shape.map((n) => n * d.first.step) : [0, 0, 0]));
    u.uQ.value.set(...d.q);
    u.uClim.value.copy(v.shared[`uClim${k}`].value);
    u.uLut.value = v.lutOf(k);
    u.uRamp.value.set(...o.opacity);
    u.uSym.value = this.symmetric;
    u.uInvert.value = o.invert;
    u.uLog.value = v.layers[k].norm === 'log';
    u.uLogCodes.value = d.log;
    u.uMode.value = ['blend', 'mip', 'iso'].indexOf(o.mode);
    u.uDensity.value = o.density;
    u.uStep.value = this.coarser / o.steps;
    v.group.updateMatrixWorld();
    u.uCam.value.copy(v.group.worldToLocal(camera.position.clone()));
    u.uLocalToView.value.multiplyMatrices(camera.matrixWorldInverse, v.group.matrixWorld);
    u.uNormal.value.getNormalMatrix(u.uLocalToView.value);
    u.uDepth.value = depth;
    r.getDrawingBufferSize(u.uViewport.value);
    u.uNear.value = camera.near;
    u.uFar.value = camera.far;
    u.uClipCount.value = Math.min(v.clipLocal.length, MAX_CLIP);
    v.clipLocal.slice(0, MAX_CLIP).forEach(({ normal, constant }, i) => u.uClip.value[i].set(...normal, constant));
    const { material } = this.mesh, byDepth = this.byDepth;
    material.depthTest = material.depthWrite = byDepth;
    material.blending = byDepth ? THREE.NoBlending : THREE.NormalBlending;
    camera.layers.set(3);
    r.properties.get(this.first).__webglTexture = (d.first ?? d.bricks[0]).texture;
    // the brick with the camera last: the others lie behind it, each step away along an axis farther
    const home = u.uCam.value.toArray().map((c, a) => d.bricks.reduce((n, b) => c >= b.box[a][0] - 0.5 ? Math.max(n, b.at[a]) : n, 0));
    const away = (b) => b.at.reduce((sum, n, a) => sum + Math.abs(n - home[a]), 0);
    for (const b of [...d.bricks].sort((p, q) => away(q) - away(p))) {
      r.properties.get(this.texture).__webglTexture = b.texture;
      u.uBrickLo.value.set(...b.box.map(([lo]) => lo - 0.5));
      u.uBrickHi.value.set(...b.box.map(([, hi]) => hi - 0.5));
      u.uKeptOrigin.value.set(...b.kept.map(([lo]) => lo - 0.5));
      u.uKeptSize.value.set(...sizeOf(b.kept));
      r.render(v.scene, camera);
    }
  }
}
