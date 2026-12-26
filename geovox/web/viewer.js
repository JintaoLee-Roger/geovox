// Volume slice viewer: raw-data textures + shader colormap, turntable camera,
// direct slice dragging in 3D.
//
// Data index space (i, j, k) = (x/inline, y/crossline, z/time).
// World = group.scale * (i, j, k) with z flipped, so time/depth points downward.

import * as THREE from './vendor/three.module.js';
import { decodeValue } from './protocol.js';
import { Axes } from './axes.js';
import { Turntable } from './camera.js';
import {
  CLIP_DEFAULTS, EDL_FRAGMENT, MAX_CLIP, OIT_FRAGMENT, VERT, fragShader,
} from './shaders.js';
import { VolumeRendering } from './volume.js';
import { lineObject, markPixels, oitReady } from './geometry.js';

const otherAxes = (axis) => [0, 1, 2].filter((a) => a !== axis);

// -------------------------------------------------------------- textures
function dataType(dtype) {
  if (dtype === 'u1' || dtype === 'c4') return THREE.UnsignedByteType;
  if (dtype === 'f2' || dtype === 'q2') return THREE.HalfFloatType;
  return THREE.FloatType;
}

// one wire sample as the GPU holds it: u2 codes as float32 code space (code 0 = NaN),
// f8/i8/u8 as float32, the rest unchanged
function texel(dtype) {
  if (dtype === 'u2') return (c) => (c === 0 ? NaN : c - 1);
  return dataType(dtype) === THREE.FloatType && dtype !== 'f4' ? Number : null;
}

function textureValues(part) {
  const convert = texel(part.dtype);
  return convert ? Float32Array.from(part.array, convert) : part.array;
}

// how the shader reads a texture: 0 raw, 1 u1 codes, 2 code space (q2, u2): qlo + r * qscale
const textureMode = (dtype) => (dtype === 'u1' ? 1 : dtype === 'q2' || dtype === 'u2' ? 2 : 0);

// whether samples without a value (code 0) are among u1 codes; in the other dtypes they are NaN
const hasHoles = (part) => part.dtype === 'u1' && part.array.includes(0);

// samples per element: 4 for RGBA colors ('c4'), else 1
const channels = (dtype) => (dtype === 'c4' ? 4 : 1);

function configure(tex, linear, dtype) {
  tex.format = channels(dtype) === 4 ? THREE.RGBAFormat : THREE.RedFormat;
  tex.magFilter = linear ? THREE.LinearFilter : THREE.NearestFilter;
  tex.minFilter = linear ? THREE.LinearFilter : THREE.NearestFilter;
  tex.generateMipmaps = false;
  tex.unpackAlignment = 1;
  tex.needsUpdate = true;
  return tex;
}

// separate 2D / 3D placeholders: a texture may only ever be bound to one target
const PLACEHOLDER = (() => {
  const t = new THREE.DataTexture(new Uint8Array(4), 1, 1);
  t.needsUpdate = true;
  return t;
})();
const PLACEHOLDER_3D = (() => {
  const t = new THREE.Data3DTexture(new Uint8Array(1), 1, 1, 1);
  configure(t, false);
  return t;
})();
const isPlaceholder = (t) => t === PLACEHOLDER || t === PLACEHOLDER_3D;

// what a texture holds where nothing was read yet: no value
function blank(dtype, array) {
  if (dtype === 'f2' || dtype === 'q2') array.fill(0x7e00);
  else if (dataType(dtype) === THREE.FloatType) array.fill(NaN);
  return array;
}

// Enlarge a decimated plane to `rows` x `cols`: the nearest of its samples, `ratio` of the
// samples wanted for one of those there are.
function enlarge(from, [h, w], to, rows, cols, ratio, ch) {
  const at = Int32Array.from({ length: cols }, (_, c) => Math.min(w - 1, Math.round(c / ratio)) * ch);
  let last = -1;
  for (let r = 0; r < rows; r++) {
    const row = Math.min(h - 1, Math.round(r / ratio)), start = r * cols * ch;
    if (row === last) {
      to.copyWithin(start, start - cols * ch, start);
      continue;
    }
    last = row;
    const base = row * w * ch;
    if (ch === 1) for (let c = 0; c < cols; c++) to[start + c] = from[base + at[c]];
    else for (let c = 0; c < cols; c++) for (let i = 0; i < ch; i++) to[start + c * ch + i] = from[base + at[c] + i];
  }
}

// How many samples of a slice of [rows, cols] are there; read: [whole lines, next, upto, 1 rows / 2 columns]
const amount = ([full, next, upto, by], [rows, cols]) => full * (by === 1 ? cols : rows) + (next - full) * upto;

// ms between the slices requested by a full-resolution drag: at most 30 per second, however
// many events the mouse sends and however fast the server answers
const LIVE_INTERVAL = 1000 / 30;
// ms that a plane dragged in full resolution keeps its last complete slice while the one of its
// place is on the way (twice the time between two slices, within these); then the preview shows
const STAND_IN = [200, 500];
// the key held to move slices: ⌘ on a Mac, Ctrl elsewhere
const MAC = /mac|iphone|ipad/i.test(navigator.userAgentData?.platform ?? navigator.platform ?? '');
export const SLICE_KEY = MAC ? { key: 'Meta', label: '⌘', held: (ev) => ev.metaKey } : { key: 'Control', label: 'Ctrl', held: (ev) => ev.ctrlKey };

// ------------------------------------------------------------ the viewer
export class GeovoxViewer {
  constructor(canvas, init, { onSliceSettle, onSliceLeave, onProbe, onPosChange, onRegionChange, keyboard = true, displayKeys = true } = {}) {
    this.canvas = canvas;
    this.shape = init.shape;
    this.previews = { base: null, region: null };  // {stride, origin, shape, parts} each, see setPreview
    // those of the preview the slices use
    this.pshape = [1, 1, 1];
    this.stride = 1;
    this.porigin = [0, 0, 0];  // sample of the preview's first value: the preview covers a region
    this.layers = init.layers.map((l) => ({ ...l }));
    this.stops = init.stops ?? null;  // an exported page: per axis, the slice positions it holds
    this.pos = init.pos.slice();
    this.sliceAxes = init.slice_axes ?? [0, 1, 2];
    this.sliceIds = init.slice_ids.slice();
    this.hiddenSlices = new Set(init.hidden_slices ?? []);
    this.view = init.view;
    this.probeEnabled = this.view.show_probe ?? false;
    this.showPick = this.view.show_pick ?? true;
    this.onSliceSettle = onSliceSettle ?? (() => {});  // read a slice: returns the number of the request
    this.onSliceLeave = onSliceLeave ?? (() => {});    // stop reading it: the plane has left
    this.onProbe = onProbe ?? (() => {});
    this.onPosChange = onPosChange ?? (() => {});  // any plane move (panel display)
    this.onRegionChange = onRegionChange;  // the clip box changed what is read (previews)
    this.onSliceMove = () => {};   // a plane moved by this viewer's own input (keys, drag)
    this.onModeChange = () => {};  // drag mode changed
    this.displayKeys = displayKeys;  // false: z does nothing
    // An embedded page waits for a click before it takes the pointer (setActive): until then
    // the wheel, drags and touch go to the page around it. onActiveChange(active, hint).
    this.active = true;
    this.onActiveChange = () => {};
    this.keyboard = keyboard;      // false: keys are left to the host page
    this.inputSource = 'pointer';  // 'keyboard' | 'pointer': the input being handled
    this.dragMode = this.view.drag_mode ?? false;
    this.axisScales = (init.view.axis_scales ?? [1, 1, 1]).slice();
    this.homeScales = this.axisScales.slice();  // r goes back to them
    this.dirty = true;
    this.preview = [];                      // per layer: {array, dtype, q}
    this.lastRequest = 0;
    this.full = this.sliceAxes.map(() => ({}));
    this.loads = this.sliceAxes.map(() => this._newLoad());
    this.refineTimer = null;
    this.settleTimers = this.sliceAxes.map(() => null);
    this.fullResDrag = this.view.full_res_drag ?? false;
    // an exported page: a plane moves once its slice has arrived, with one request per slice in
    // flight (liveWait) toward the latest position (liveTarget)
    this.liveWait = this.sliceAxes.map(() => null);
    this.liveTarget = this.sliceAxes.map(() => null);

    const r = (this.renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: this.view.antialias ?? true }));
    r.setPixelRatio(window.devicePixelRatio);
    r.setClearColor(new THREE.Color(this.view.bg ?? '#ffffff'), 1);
    r.localClippingEnabled = true;
    this.clip = { ...CLIP_DEFAULTS };
    this.volume = new VolumeRendering(this, this.view.volume, init.pane, init.view_id);
    this.edlStrength = this.view.interaction?.edl_strength ?? 1;
    this.clipLocal = [];   // the clip planes in sample indices
    this.clipPlanes = [];  // the same in world space, set before each frame
    this.setClip(this.view.clip ?? {});  // Viewer(clip=...): also the region read first
    this.floatLinear = r.extensions.has('OES_texture_float_linear');

    this.scene = new THREE.Scene();
    this.group = new THREE.Group();
    const [sx, sy, sz] = this.view.axis_scales ?? [1, 1, 1];
    this.group.scale.set(sx, sy, -sz);
    this.scene.add(this.group);
    this.geometryGroup = new THREE.Group();
    this.group.add(this.geometryGroup);

    this.camera = new THREE.PerspectiveCamera(this.view.fov ?? 30, 1, 0.1, 1000);
    this.scene.add(this.camera);
    // Mesh lighting, applied to display (sRGB) colors in geometry.js:
    // color * (ambient + diffuse * cos) + specular, so a lit-facing surface shows its
    // exact color and shading only darkens. Directions point toward the light.
    const lighting = this.view.lighting ?? {};
    this.meshLight = {
      seisAmbient: { value: lighting.ambient ?? 0.3 },
      seisDiffuse: { value: lighting.diffuse ?? 0.7 },
      seisSpecular: { value: lighting.specular ?? 0.15 },
      seisShininess: { value: lighting.shininess ?? 30 },
      seisLightColor: { value: new THREE.Color().setStyle(lighting.color ?? '#ffffff', THREE.LinearSRGBColorSpace) },
      // headlight: camera space, slightly up-left of the view direction
      seisHeadlight: { value: new THREE.Vector3(...(lighting.headlight_direction ?? [-0.15, 0.25, 1])).normalize() },
      seisFixedLight: { value: new THREE.Vector3() },  // world-fixed light, updated per render
    };
    this.fixedLightWorld = new THREE.Vector3(...(lighting.fixed_direction ?? [-1, -2, 3])).normalize();

    this.controls = new Turntable(this.camera, canvas);

    this._buildMaterials();
    this._buildMeshes();
    this._bindEvents();
    this._resize();
    new ResizeObserver(() => this._resize()).observe(canvas);

    this.group.updateMatrixWorld(true);
    this._sceneBox().getCenter(this.controls.center);
    const camera = Object.fromEntries(Object.entries(this.view.camera ?? {}).filter(([, value]) => value != null));
    if (Object.keys(camera).length) this.setCameraState(camera, false, false);
    if (camera.distance === undefined) this.fitView(camera.center !== undefined, init.geometry.length > 0);
    this.controls.saveHome();
    const coordinates = init.coordinates ?? ['x', 'y', 'z'].map((name) => ({ name, unit: 'sample', origin: 0, step: 1 }));
    this.axes = new Axes(this, this.view.axes, coordinates,
      ['x', 'y', 'z'].map((name, a) => init.origin?.[a] ?? 0));
    this.axes.resize();
    // perf: rendered frames/s and render-call cost, reported once per second
    const perf = { frames: 0, cpu: 0, t: performance.now() };
    const loop = (now) => {
      const drawing = this.dirty && !this.holdFrames;  // held: the old picture stays until a batch has loaded
      this.volume.pace(now, drawing);
      if (drawing) {
        const t0 = performance.now();
        this.render();
        this.volume.coarser = 1;  // for a picture that is saved between frames
        perf.cpu += performance.now() - t0;
        perf.frames++;
        this.dirty = false;
      }
      if (now - perf.t >= 1000) {
        this.onPerf?.({ fps: perf.frames * 1000 / (now - perf.t), cpuMs: perf.frames ? perf.cpu / perf.frames : 0 });
        Object.assign(perf, { frames: 0, cpu: 0, t: now });
      }
      requestAnimationFrame(loop);
    };
    loop();
  }

  // patch: CLIP_DEFAULTS fields
  setClip(patch) {
    Object.assign(this.clip, patch);
    const c = this.clip, local = [];
    if (c.enabled) {
      ['x', 'y', 'z'].forEach((name, a) => {
        if (!c[name]) return;
        const e = new THREE.Vector3().setComponent(a, 1), [lo, hi] = c[name];  // null: no limit
        if (lo != null) local.push(new THREE.Plane(e.clone(), -lo));
        if (hi != null) local.push(new THREE.Plane(e.clone().negate(), hi));
      });
      if (c.plane) {
        const n = new THREE.Vector3(...c.normal).normalize();
        const p = new THREE.Vector3(...(c.point ?? this.shape.map((s) => (s - 1) / 2)));
        local.push(new THREE.Plane(n, -n.dot(p)));
      }
    }
    if (local.length !== this.clipLocal.length) this.clipPlanes = local.map(() => new THREE.Plane());
    this.clipLocal = local;
    this.dirty = true;
    this._choosePreview();
    this._checkRegion();
  }

  // The part that is shown changed: slices whose window changed and the preview are read
  // again once it settles.
  _checkRegion() {
    const key = `${this.regionBox()}|${this.shownBox()}|${this._slicesInRegion()}`;
    if (this.regionKey === undefined) this.regionKey = key;  // the first clip: read from the start
    else if (this.layers.length && key !== this.regionKey) {
      this.regionKey = key;
      clearTimeout(this.regionTimer);
      this.regionTimer = setTimeout(() => {
        this.regionTimer = null;
        this.scheduleRefine(0);
        this.onRegionChange?.();
      }, 300);
    }
  }

  clipState() {
    return { ...this.clip };
  }

  // whether a point of the scene (world) is clipped away
  clipped(world) {
    return this.clipPlanes.some((plane) => plane.distanceToPoint(world) < 0);
  }

  _applyClip() {
    this.group.updateMatrixWorld();
    const m = this.group.matrixWorld;
    this.clipLocal.forEach((plane, i) => this.clipPlanes[i].copy(plane).applyMatrix4(m));
    const planes = this.clipPlanes.length ? this.clipPlanes : null;
    const assign = (material, value) => {
      if (!material || material.clippingPlanes === value) return;
      if ((material.clippingPlanes?.length ?? 0) !== (value?.length ?? 0)) material.needsUpdate = true;
      material.clippingPlanes = value;
    };
    for (const mesh of this.meshes) assign(mesh.material, this.clip.slices ? planes : null);
    for (const material of this.axes?.outlineMaterials ?? []) assign(material, this.clip.slices ? planes : null);
    this.geometryGroup.traverse((object) => assign(object.material, planes));
  }

  render() {
    this.camera.updateMatrixWorld();
    this._applyClip();
    this.meshLight.seisFixedLight.value.copy(this.fixedLightWorld).transformDirection(this.camera.matrixWorldInverse);
    this.axes?.update();
    this._renderScene();
    this.axes?.draw();
    this.onRender?.();
  }

  _renderScene() {
    // translucent points, lines and meshes blend per pixel (sorted as whole objects only where
    // the browser cannot render to float targets)
    const translucent = this._oitSupported() ? this._translucent() : [];
    const edl = this._edlPoints();
    const volume = this.volume.visible();
    if (!translucent.length && !edl.length && !volume) this.renderer.render(this.scene, this.camera);
    else {
      // translucent objects on layer 1, eye-dome-lit points on layer 2: drawn in passes of their own
      translucent.forEach((o) => o.layers.set(1));
      edl.forEach((o) => o.layers.set(2));
      this.renderer.render(this.scene, this.camera);  // the rest, on the canvas
      const autoClear = this.renderer.autoClear;
      this.renderer.autoClear = false;
      try {
        if (edl.length) this._renderEdl();
        if (volume) this._renderVolume();
        if (translucent.length) this._renderBlended();
      } finally {
        this.renderer.autoClear = autoClear;
        this.renderer.setRenderTarget(null);
        this.camera.layers.set(0);
        for (const o of [...translucent, ...edl]) o.layers.set(0);
      }
    }
  }

  // The 3D scene as it is now, without text and without the grid of the axes, on a transparent
  // canvas: `crop` ({x, y, width, height} in CSS px of the view) at `scale` pixels per CSS px,
  // whatever the size of the page. Call it after render(): it uses that frame's axes and clip.
  // Drawn in tiles, larger than asked for where the slices have more samples than pixels.
  picture(crop, scale) {
    const r = this.renderer, W = this.canvas.clientWidth, H = this.canvas.clientHeight;
    const out = document.createElement('canvas');
    out.width = Math.round(crop.width * scale);
    out.height = Math.round(crop.height * scale);
    const context = out.getContext('2d');
    context.imageSmoothingQuality = 'high';
    const smooth = this._oversampling(scale, out.width * out.height), k = scale * smooth;
    // points are drawn only where their center is in the tile: tiles overlap by half a point
    let margin = 4;
    this.geometryGroup.traverseVisible((o) => { if (o.isPoints) margin = o.material.sizeAttenuation ? 256 : Math.max(margin, o.userData.size * k); });
    margin = Math.min(256, Math.ceil(margin / smooth)) * smooth;
    const inner = Math.floor((Math.min(2048, r.capabilities.maxTextureSize) - 2 * margin) / smooth);  // in pixels of `out`
    const size = inner * smooth + 2 * margin;
    const grid = this.axes?.grid, gridShown = grid?.visible, alpha = r.getClearAlpha(), ratio = r.getPixelRatio();
    const lineWidth = this.shared.uLineWidth.value;
    const thick = this._thickLines();
    try {
      if (grid) grid.visible = false;
      r.setClearAlpha(0);
      r.setDrawingBufferSize((size + 0.01) / k, (size + 0.01) / k, k);
      this.shared.uLineWidth.value = lineWidth * k / ratio;
      for (let y = 0; y < out.height; y += inner) {
        for (let x = 0; x < out.width; x += inner) {
          this.camera.setViewOffset(W * k, H * k, crop.x * k + x * smooth - margin, crop.y * k + y * smooth - margin, size, size);
          this._renderScene();
          context.drawImage(this.canvas, margin, margin, inner * smooth, inner * smooth, x, y, inner, inner);
        }
      }
    } finally {
      thick.forEach(({ line, thin }) => {
        thin.visible = true;
        thin.parent.remove(line);
        line.geometry.dispose();
        line.material.dispose();
      });
      if (grid) grid.visible = gridShown;
      this.shared.uLineWidth.value = lineWidth;
      this.camera.clearViewOffset();
      this.camera.aspect = W / H;
      this.camera.updateProjectionMatrix();
      r.setClearAlpha(alpha);
      r.setPixelRatio(ratio);
      r.setSize(W, H, false);
      this.render();  // the page's own frame again
      this.dirty = false;
    }
    return out;
  }

  // GL lines are one pixel wide at any size: too thin in a large picture. The box frame, the
  // slice outlines and the mesh edges as lines one CSS pixel wide instead.
  _thickLines() {
    const found = [];
    this.scene.traverseVisible((o) => {
      if ((o.isLineSegments || o.isLineLoop) && o !== this.axes?.grid && (o.geometry.index ?? o.geometry.attributes.position).count < 4e6) found.push(o);
    });
    return found.map((thin) => {
      const n = thin.geometry.attributes.position.count;
      const segments = thin.geometry.index?.array ?? new Uint32Array(thin.isLineLoop ? 2 * n : n);
      if (!thin.geometry.index) for (let i = 0; i < segments.length; i++) segments[i] = thin.isLineLoop ? ((i + 1) >> 1) % n : i;
      const line = lineObject(new Float32Array(thin.geometry.attributes.position.array), segments);
      const { transparent, opacity, depthWrite, clippingPlanes } = thin.material;
      Object.assign(line.material, { transparent, depthWrite, clippingPlanes });
      if (thin.parent !== this.axes?.root) Object.assign(line.material, { polygonOffset: true, polygonOffsetUnits: -200 });
      line.material.color.copy(thin.material.color);
      line.material.uniforms.opacity.value = opacity;
      line.userData.width = 1;
      line.renderOrder = thin.renderOrder;
      thin.parent.add(line);
      thin.visible = false;
      return { line, thin };
    });
  }

  // How many times larger to draw a picture before reducing it: slices with more samples than
  // pixels would show broken reflectors, since only one sample per pixel is looked up.
  _oversampling(scale, pixels) {
    if (this.volume.visible()) return 1;  // costly to draw
    let wire = false;  // its lines are one pixel wide at any size: reducing would fade them
    this.geometryGroup.traverseVisible((o) => { wire ||= !!o.material?.wireframe; });
    if (wire) return 1;
    let most = 1;
    this.meshes.forEach((mesh, slot) => {
      if (!mesh.visible || this.sliceOutside(slot)) return;
      const samples = this._samplesPerPixel(slot);
      most = Math.max(most, samples ? Math.max(...samples) / scale / (this.full[slot].factor || 1) : 2);
    });
    return Math.max(1, Math.min(4, Math.ceil(most), Math.floor(Math.sqrt(3e8 / pixels))));
  }

  _oitSupported() {
    this.oitSupport ??= this.renderer.extensions.has('EXT_color_buffer_float')
      || this.renderer.extensions.has('EXT_color_buffer_half_float');
    return this.oitSupport;
  }

  // the visible translucent points, lines and meshes (and mesh edges)
  _translucent() {
    const out = [];
    this.geometryGroup.traverseVisible((object) => {
      if (object !== this.geometryGroup && object.material?.transparent) out.push(object);
    });
    return out;
  }

  // Volume rendering over the canvas: the depth of what is drawn (layers 0, 2) first.
  _renderVolume() {
    const target = this._target('volumeTarget', { type: THREE.UnsignedByteType, format: THREE.RGBAFormat });
    this.renderer.setRenderTarget(target);
    this._depthOf([0, 2], 0x000000, 0);
    this.renderer.setRenderTarget(null);
    this.volume.render(target.depthTexture);
  }

  // the visible opaque point sets with eye-dome lighting (meta.edl)
  _edlPoints() {
    return this.geometryGroup.children.filter((o) => o.visible && o.isPoints && o.userData.edl && !o.material.transparent);
  }

  // an offscreen target of the drawing buffer size (kept while the size stays)
  _target(key, options) {
    const size = this.renderer.getDrawingBufferSize(new THREE.Vector2());
    let target = this[key];
    if (!target || target.width !== size.x || target.height !== size.y) {
      target?.dispose();
      target = this[key] = new THREE.WebGLRenderTarget(size.x, size.y,
        { ...options, depthTexture: new THREE.DepthTexture(size.x, size.y) });
    }
    return target;
  }

  // Into the current target: clear it (clearColor, alpha), then the depth of the given
  // camera layers, without color.
  _depthOf(layers, clearColor, clearAlpha) {
    const r = this.renderer, clear = r.getClearColor(new THREE.Color()), alpha = r.getClearAlpha();
    r.setClearColor(clearColor, clearAlpha);
    r.clear(true, true, true);
    r.setClearColor(clear, alpha);
    const masked = [];
    this.scene.traverseVisible((o) => {
      if (o.material && o.material.colorWrite) {
        o.material.colorWrite = false;
        masked.push(o.material);
      }
    });
    this.camera.layers.disableAll();
    layers.forEach((layer) => this.camera.layers.enable(layer));
    r.render(this.scene, this.camera);
    masked.forEach((m) => { m.colorWrite = true; });
  }

  // Eye-dome lighting (Boucheny 2009): points darken where their
  // neighbors on screen are closer, which shows the shape of a point cloud without normals.
  _renderEdl() {
    const r = this.renderer;
    const target = this._target('edlTarget', { type: THREE.HalfFloatType, format: THREE.RGBAFormat });
    r.setRenderTarget(target);
    this._depthOf([0], 0x000000, 0);
    this.camera.layers.set(2);
    r.render(this.scene, this.camera);
    r.setRenderTarget(null);
    this.edlComposite ??= this._screenQuad(EDL_FRAGMENT,
      { tColor: { value: null }, tDepth: { value: null }, texel: { value: new THREE.Vector2() },
        near: { value: 1 }, far: { value: 100 }, strength: { value: 1 }, radius: { value: 1.4 } }, false);
    const u = this.edlComposite.material.uniforms;
    u.tColor.value = target.texture;
    u.tDepth.value = target.depthTexture;
    u.texel.value.set(1 / target.width, 1 / target.height);
    u.near.value = this.camera.near;
    u.far.value = this.camera.far;
    u.strength.value = this.edlStrength ?? 1;
    u.radius.value = 1.4 * r.getPixelRatio();
    r.render(this.edlComposite.scene, this.edlComposite.camera);
  }

  // Translucent objects (layer 1) blended per pixel: the depth of the rest and their weighted
  // colors into an offscreen target, then that composited over the canvas. Translucent slices
  // stay in the usual (sorted) pass.
  _renderBlended() {
    const r = this.renderer;
    const target = this._target('oitTarget', { count: 2, type: THREE.HalfFloatType, format: THREE.RGBAFormat,
      samples: this.view.antialias === false ? 0 : 4 });
    r.setRenderTarget(target);
    this._depthOf([0, 2], 0x000000, 1);
    const translucent = [];
    this.geometryGroup.traverseVisible((o) => { if (o.layers.isEnabled(1) && o.material) translucent.push(o); });
    // the translucent objects alone, blended into the two attachments
    const camera = this.camera;
    const saved = translucent.map((o) => {
      const m = o.material;
      oitReady(m);
      const state = [m, m.blending, m.blendSrc, m.blendDst, m.blendSrcAlpha, m.blendDstAlpha, m.depthWrite, m.defines];
      Object.assign(m, { blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneFactor,
        blendSrcAlpha: THREE.ZeroFactor, blendDstAlpha: THREE.OneMinusSrcAlphaFactor, depthWrite: false,
        defines: { ...(m.defines ?? {}), SEIS_OIT: '' } });
      m.needsUpdate = true;
      return state;
    });
    camera.layers.set(1);
    r.render(this.scene, camera);
    for (const [m, blending, blendSrc, blendDst, blendSrcAlpha, blendDstAlpha, depthWrite, defines] of saved) {
      Object.assign(m, { blending, blendSrc, blendDst, blendSrcAlpha, blendDstAlpha, depthWrite, defines });
      m.needsUpdate = true;
    }
    r.setRenderTarget(null);
    this.oitComposite ??= this._screenQuad(OIT_FRAGMENT, { tAccum: { value: null }, tWeight: { value: null } }, true);
    const u = this.oitComposite.material.uniforms;
    u.tAccum.value = target.textures[0];
    u.tWeight.value = target.textures[1];
    r.render(this.oitComposite.scene, this.oitComposite.camera);
  }

  // a full-screen pass drawn over the canvas
  _screenQuad(fragmentShader, uniforms, transparent) {
    const material = new THREE.ShaderMaterial({
      uniforms, fragmentShader,
      vertexShader: 'varying vec2 vUv;\nvoid main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }',
      transparent, depthTest: false, depthWrite: false,
    });
    const scene = new THREE.Scene();
    const quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), material);
    quad.frustumCulled = false;
    scene.add(quad);
    return { scene, camera: new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1), material };
  }

  _pose() {
    const { center, azimuth, elevation, distance } = this.controls;
    return [...center.toArray(), azimuth, elevation, distance];
  }

  // Once the first objects have loaded: fit the camera to the volume and the visible objects
  // together (wells or a horizon may reach beyond a cut of the survey). Only while the
  // camera is the automatic one: not moved, restored or set since; not with a given distance.
  fitObjects() {
    const auto = this.autoFit;
    this.autoFit = null;
    if (!auto) return;
    const pose = this._pose();
    if (pose.some((x, i) => Math.abs(x - auto.pose[i]) > 1e-9 * Math.max(1, Math.abs(x)))) return;
    const box = auto.box.clone(), part = new THREE.Box3();
    let grown = false;
    this.geometryGroup.updateMatrixWorld(true);
    for (const object of this.geometryGroup.children) {
      if (!object.visible) continue;
      const geometry = object.geometry;
      if (!geometry.boundingBox) geometry.computeBoundingBox();
      part.copy(geometry.boundingBox).applyMatrix4(object.matrixWorld);
      if (part.isEmpty() || box.containsBox(part)) continue;
      box.union(part);
      grown = true;
    }
    if (!grown) return;
    if (!auto.keepCenter) box.getCenter(this.controls.center);
    this.controls.fit(this._fitPoints(box, true), this._fitMargin());
    this.controls.saveHome();
    this.dirty = true;
  }

  // the region (clip box) or the volume, in the world; no volume: the box around the objects
  _sceneBox() {
    this.group.updateMatrixWorld(true);
    const region = this.shownBox();
    return new THREE.Box3(new THREE.Vector3(...region.map(([lo]) => lo - 0.5)),
      new THREE.Vector3(...region.map(([, hi]) => hi - 0.5))).applyMatrix4(this.group.matrixWorld);
  }

  // axes shown: leave room for their numbers and names
  _fitMargin() {
    return (this.axes ? this.axes.options.visible : this.view.axes?.visible) ? 0.7 : 0.9;
  }

  // Set the distance so that the scene fills the window, seen from the direction set.
  fitView(keepCenter, hasObjects) {
    const box = this._sceneBox();
    if (!keepCenter) box.getCenter(this.controls.center);
    this.controls.fit(this._fitPoints(box, hasObjects), this._fitMargin());
    this.controls.saveHome();
    // objects load later: fitObjects() takes them in while the camera is still this one
    this.autoFit = { box, keepCenter, pose: this._pose() };
    this.dirty = true;
  }

  _fitPoints(box, hasGeometry) {
    const points = [];
    const cut = this.clip.enabled && this.clip.slices;  // only the part of the slices in the box shows
    if (!hasGeometry) {
      for (const mesh of this.meshes) {
        if (!mesh.visible) continue;
        const position = mesh.geometry.attributes.position;
        for (let i = 0; i < position.count; i++) {
          const point = mesh.localToWorld(new THREE.Vector3().fromBufferAttribute(position, i));
          points.push(cut ? point.clamp(box.min, box.max) : point);
        }
      }
    }
    if (points.length) return points;
    for (const x of [box.min.x, box.max.x]) {
      for (const y of [box.min.y, box.max.y]) {
        for (const z of [box.min.z, box.max.z]) points.push(new THREE.Vector3(x, y, z));
      }
    }
    return points;
  }

  getCameraState() {
    const { center, azimuth, elevation, distance, fov } = this.controls;
    return { center: this.group.worldToLocal(center.clone()).toArray(),
      azimuth, elevation, distance, fov, axis_scales: this.axisScales.slice() };
  }

  setCameraState({ center, axis_scales, azimuth, elevation, distance, fov }, notify = true, refine = true) {
    if (axis_scales?.some((value, i) => value !== this.axisScales[i])) {
      this.setAxisScales(axis_scales, false);
    }
    const controls = this.controls;
    if (center) this.group.localToWorld(controls.center.fromArray(center));
    if (azimuth !== undefined) controls.azimuth = azimuth;
    if (elevation !== undefined) controls.elevation = elevation;
    if (distance != null) controls.distance = distance;  // null: see fitView
    if (fov !== undefined) controls.fov = fov;
    controls.update(notify);
    this.dirty = true;
    if (refine) this.scheduleRefine();
  }

  // ---------------------------------------------------------- building
  _buildMaterials() {
    const n = this.layers.length;
    this.shared = {
      uShape: { value: new THREE.Vector3(...this.shape) },
      uPShape: { value: new THREE.Vector3(1, 1, 1) },
      uPOrigin: { value: new THREE.Vector3() },
      uStride: { value: 1 },
      uSliceIdx: { value: Float32Array.from(this.pos) },
      uSliceVisible: { value: Float32Array.from(this.sliceAxes, (axis, slot) =>
        this.view.slice_visible?.[axis] === false || this.hiddenSlices.has(this.sliceIds[slot]) ? 0 : 1) },
      uShowLines: { value: this.view.intersection_lines ?? true },
      uWaiting: { value: false },
      uLineWidth: { value: this.view.line_width ?? 1.5 },
      uLineColor: { value: new THREE.Color(this.view.line_color ?? '#ffffff') },
      uBg: { value: new THREE.Vector3(...new THREE.Color(this.view.bg ?? '#ffffff').convertLinearToSRGB().toArray()) },
    };
    this.layers.forEach((l, k) => this._layerUniforms(l, k));
    this.lutTex = this.layers.map(() => [PLACEHOLDER, PLACEHOLDER, PLACEHOLDER]);  // per slice axis
    this.lutData = this.layers.map(() => [null, null, null]);  // CPU copies, for the colorbar
    const frag = fragShader(this.layers, this.sliceAxes);
    this.materials = this.sliceAxes.map((_, slot) => this._sliceMaterial(slot, frag));
    this._choosePreview();
  }

  _layerUniforms(l, k) {
    Object.assign(this.shared, {
      [`uPrev${k}`]: { value: PLACEHOLDER_3D },
      [`uPrevOn${k}`]: { value: false },
      [`uPrevQ${k}`]: { value: new THREE.Vector2(l.qlo, l.qscale) },
      [`uPrevMode${k}`]: { value: 0 },
      [`uPrevHoles${k}`]: { value: false },
      [`uClim${k}`]: { value: new THREE.Vector2(...l.clim) },
      [`uAlpha${k}`]: { value: l.alpha },
      [`uExcpt${k}`]: { value: l.excpt === 'min' },
      [`uVis${k}`]: { value: l.visible },
    });
  }

  // Volume layers this browser can draw: 3 texture units each (preview, slice, colormap).
  get maxLayers() {
    return Math.floor(this.renderer.getContext().getParameter(WebGL2RenderingContext.MAX_TEXTURE_IMAGE_UNITS) / 3);
  }

  // A layer added while the page is open: the shader is rebuilt, the view stays. Its
  // colormap and preview arrive next; slices are fetched again with the new layer.
  addLayer(meta) {
    const k = this.layers.length;
    if (meta.id !== k) throw new Error('Out-of-order layer addition');
    this.layers.push({ ...meta });
    this._layerUniforms(meta, k);
    this.lutTex.push([PLACEHOLDER, PLACEHOLDER, PLACEHOLDER]);
    this.lutData.push([null, null, null]);
    const shader = fragShader(this.layers, this.sliceAxes);
    this.materials.forEach((m, slot) => {
      for (const key of Object.keys(this.shared)) m.uniforms[key] ??= this.shared[key];
      Object.assign(m.uniforms, this._fullUniforms(k));
      m.uniforms[`uLut${k}`] = { value: this.lutTex[k][this.sliceAxes[slot]] };
      m.fragmentShader = shader;
      m.needsUpdate = true;
    });
    this._choosePreview();
    for (const slot of this.meshes.keys()) this._requestMissing(slot);
    this.dirty = true;
  }

  // The layer list changed in another way (a layer removed): layers are rebuilt in place,
  // keeping the camera and slices. Previews and colormaps arrive again.
  resetLayers(metas) {
    for (const k of this.layers.keys()) {
      for (const key of ['uPrev', 'uPrevOn', 'uPrevQ', 'uPrevMode', 'uPrevHoles', 'uClim', 'uAlpha', 'uExcpt', 'uVis']) delete this.shared[key + k];
    }
    for (const textures of this.lutTex) for (const t of new Set(textures)) if (t !== PLACEHOLDER) t.dispose();
    this.layers = metas.map((l) => ({ ...l }));
    this.layers.forEach((l, k) => this._layerUniforms(l, k));
    this.lutTex = this.layers.map(() => [PLACEHOLDER, PLACEHOLDER, PLACEHOLDER]);
    this.lutData = this.layers.map(() => [null, null, null]);
    this._dropPreview('base');
    this._dropPreview('region');
    this.preview = [];
    this._choosePreview();
    const frag = fragShader(this.layers, this.sliceAxes);
    const old = this.materials;
    this.materials = this.sliceAxes.map((_, slot) => this._sliceMaterial(slot, frag));
    this.meshes.forEach((mesh, slot) => { mesh.material = this.materials[slot]; });
    for (const m of old) {
      for (const [key, u] of Object.entries(m.uniforms)) {
        if (key.startsWith('uFull') && u.value?.isTexture && !isPlaceholder(u.value)) u.value.dispose();
      }
      m.dispose();
    }
    this._refetchSlices();
  }

  // everything again: what was asked for before does not count any more
  _refetchSlices() {
    this.sliceAxes.forEach((axis, slot) => this._refetch(slot));
    this.dirty = true;
  }

  _refetch(slot) {
    this.full[slot] = {};
    const { timer } = this.loads[slot];
    clearTimeout(timer);
    this.loads[slot] = this._newLoad();
    this.materials[slot].uniforms.uUseFull.value = false;
    this.request(slot);
  }

  // The loading of one slice. asked: {req, index, key, done, error} of the last request; floor:
  // answers to requests before it are dropped; part: a slice arriving block by block; picture: a
  // coarse one that is shown after the stand-in; until: when the stand-in ends (a complete slice
  // of another place, see STAND_IN); arrived, interval: of complete slices.
  _newLoad() {
    return { asked: null, floor: this.lastRequest + 1, strips: null, part: null, picture: null, until: 0, timer: null,
      moved: 0, arrived: 0, interval: STAND_IN[0] / 2, sent: -Infinity };
  }

  // Ask for what the slice needs where it is now. live, moved: it is being dragged, was moved by hand.
  request(slot, index = this.pos[slot], flags = {}) {
    if (!this.meshes[slot].visible) return;
    const opts = this.sliceOpts(slot);
    if (!opts.layers.length) return;
    const held = this._held(slot, index, opts);
    const req = this.onSliceSettle(slot, index, { ...opts, ...flags, ...(held && { held }) });
    if (!req) return;  // outside the region: not drawn
    this.lastRequest = Math.max(this.lastRequest, req);
    this.loads[slot].asked = { req, index, key: JSON.stringify(opts), done: false, error: null };
  }

  // The number of the parts of a slice being read that can still be used: some layers were hidden.
  _held(slot, index, opts) {
    const { part, asked } = this.loads[slot];
    if (!part?.data || part.index !== index || !asked || asked.done) return null;
    const { layers, ...rest } = opts, { layers: before, ...same } = JSON.parse(asked.key);
    return JSON.stringify(rest) === JSON.stringify(same) && layers.every((uid) => before.includes(uid)) ? part.epoch : null;
  }

  // request, unless what is shown is enough or the same is on its way
  _requestMissing(slot, flags) {
    if (!this.meshes[slot].visible || !this._needsRequest(slot)) return;
    const { asked } = this.loads[slot];
    if (asked && !asked.done && !asked.error && asked.index === this.pos[slot]
        && asked.key === JSON.stringify(this.sliceOpts(slot))) return;
    this.request(slot, this.pos[slot], flags);
  }

  // the server could not read a slice
  sliceFailed(slot, req, error) {
    const asked = this.loads[slot]?.asked;
    if (asked?.req === req) asked.error = error;
  }

  _fullUniforms(k) {
    return {
      [`uFull${k}`]: { value: PLACEHOLDER },
      [`uFullOn${k}`]: { value: false },
      [`uFullRead${k}`]: { value: new THREE.Vector4() },
      [`uFullQ${k}`]: { value: new THREE.Vector2(0, 1) },
      [`uFullMode${k}`]: { value: 0 },
      [`uFullHoles${k}`]: { value: false },
    };
  }

  _sliceMaterial(slot, frag) {
    const own = {
      uAxis: { value: this.sliceAxes[slot] },
      uIndex: { value: this.pos[slot] },
      uUseFull: { value: false },
      uHighlight: { value: false },
      uFullF: { value: 1 },
      uFullN: { value: new THREE.Vector2(1, 1) },
      uFullO: { value: new THREE.Vector2() },
    };
    this.layers.forEach((_, k) => {
      Object.assign(own, this._fullUniforms(k));
      own[`uLut${k}`] = { value: this.lutTex[k][this.sliceAxes[slot]] };
    });
    return new THREE.ShaderMaterial({
      glslVersion: THREE.GLSL3,
      vertexShader: VERT,
      fragmentShader: frag,
      uniforms: { ...this.shared, ...own },
      side: THREE.DoubleSide,
      clipping: true,
      transparent: this._transparentBase(),
      depthWrite: !this._transparentBase(),
      // Push slices slightly back in depth: a mesh lying in a slice plane (e.g. a
      // body cap or a horizon patch) then wins consistently instead of z-fighting.
      polygonOffset: true,
      polygonOffsetFactor: 1,
      polygonOffsetUnits: 4,
    });
  }

  _buildMeshes() {
    this.meshes = this.sliceAxes.map((_, slot) => this._sliceMesh(slot));
  }

  _sliceMesh(slot) {
    const axis = this.sliceAxes[slot];
    const [a, b] = otherAxes(axis);
    const pos = [];
    for (const ua of [-0.5, this.shape[a] - 0.5]) {
      for (const ub of [-0.5, this.shape[b] - 0.5]) {
        const p = [0, 0, 0];
        p[a] = ua;
        p[b] = ub;
        pos.push(...p);
      }
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    g.setIndex([0, 1, 2, 2, 1, 3]);
    g.computeBoundingSphere();
    const m = new THREE.Mesh(g, this.materials[slot]);
    m.position.setComponent(axis, this.pos[slot]);
    Object.assign(m.userData, { axis, slot });
    m.visible = Boolean(this.shared.uSliceVisible.value[slot]);
    this.group.add(m);
    return m;
  }

  addSlice({ axis, index, slot, id, visible }) {
    if (slot !== this.sliceAxes.length) throw new Error('Out-of-order slice addition');
    this.sliceAxes.push(axis);
    this.pos.push(index);
    this.sliceIds.push(id);
    this.full.push({});
    this.loads.push(this._newLoad());
    this.settleTimers.push(null);
    this.liveWait.push(null);
    this.liveTarget.push(null);
    this.shared.uSliceIdx.value = Float32Array.from(this.pos);
    this.shared.uSliceVisible.value = Float32Array.from([...this.shared.uSliceVisible.value, Number(visible)]);
    const shader = fragShader(this.layers, this.sliceAxes);
    for (const material of this.materials) {
      material.fragmentShader = shader;
      material.needsUpdate = true;
    }
    this.materials.push(this._sliceMaterial(slot, shader));
    this.meshes.push(this._sliceMesh(slot));
    this._choosePreview();
    this._checkRegion();
    this.request(slot);
    this.dirty = true;
  }

  // A slice removed by the server: the planes after it move down one slot; the slice
  // materials are rebuilt and the slices fetched again.
  removeSlice(slot) {
    const mesh = this.meshes[slot];
    this.group.remove(mesh);
    mesh.geometry.dispose();
    clearTimeout(this.settleTimers[slot]);
    this.loads.forEach((load) => clearTimeout(load.timer));  // they know a slice by its slot
    for (const list of [this.sliceAxes, this.pos, this.sliceIds, this.full, this.loads, this.settleTimers,
      this.liveWait, this.liveTarget, this.meshes]) list.splice(slot, 1);
    const visible = [...this.shared.uSliceVisible.value];
    visible.splice(slot, 1);
    this.shared.uSliceVisible.value = Float32Array.from(visible);
    this.shared.uSliceIdx.value = Float32Array.from(this.pos);
    const frag = fragShader(this.layers, this.sliceAxes);
    const old = this.materials;
    this.materials = this.sliceAxes.map((_, s) => this._sliceMaterial(s, frag));
    this.meshes.forEach((m, s) => {
      m.material = this.materials[s];
      m.userData.slot = s;
    });
    for (const m of old) {
      for (const [key, u] of Object.entries(m.uniforms)) {
        if (key.startsWith('uFull') && u.value?.isTexture && !isPlaceholder(u.value)) u.value.dispose();
      }
      m.dispose();
    }
    this._refetchSlices();
  }

  refreshPlane(axis, index) {
    this.sliceAxes.forEach((currentAxis, slot) => {
      if (currentAxis !== axis || this.pos[slot] !== index) return;
      this._refetch(slot);
      this.dirty = true;
    });
  }

  // ------------------------------------------------------ data updates
  // A block of new base-preview samples for one layer (refresh_layer on the server), put
  // into the preview being shown. false: cannot be applied (no preview yet, other wire dtype):
  // the caller asks for a complete preview instead.
  applyPreviewPatch(frame) {
    const p = frame.parts[0];
    const base = this.previews.base, cur = base?.parts[frame.layer];
    if (!cur || cur.dtype !== p.dtype || String(frame.origin ?? [0, 0, 0]) !== String(base.origin)
      || String(frame.q) !== String(cur.q)) return false;
    const { tex } = cur;
    const targets = [{ arrays: [cur.array, tex.image.data], stride: base.stride, shape: base.shape }];
    const [d, h, w] = p.shape;
    const ch = channels(p.dtype);
    const [z0, y0, x0] = frame.start;
    for (const { arrays, stride, shape: [D, H, W] } of targets) {
      const k = stride / frame.stride;
      if (!Number.isInteger(k)) return false;
      const outs = [...new Set(arrays)];
      const fn = texel(p.dtype) ?? ((x) => x);
      const convert = outs.map((a) => a.constructor !== p.array.constructor);  // the texture holds float32
      for (let i = 0; i < d; i++) {
        if ((z0 + i) % k) continue;
        const ti = (z0 + i) / k;
        if (ti >= D) break;
        for (let j = 0; j < h; j++) {
          if ((y0 + j) % k) continue;
          const tj = (y0 + j) / k;
          if (tj >= H) break;
          for (let l = 0; l < w; l++) {
            if ((x0 + l) % k) continue;
            const tl = (x0 + l) / k;
            if (tl >= W) break;
            for (let c = 0; c < ch; c++) {
              const value = p.array[((i * h + j) * w + l) * ch + c];
              const at = ((ti * H + tj) * W + tl) * ch + c;
              outs.forEach((a, n) => { a[at] = convert[n] ? fn(value) : value; });
            }
          }
        }
      }
    }
    tex.needsUpdate = true;
    cur.holes ||= hasHoles(p);
    this._choosePreview();
    return true;
  }

  // slices crossing a changed box ([[start, stop]] x 3) fetch their data again
  refreshBox(box) {
    this.sliceAxes.forEach((axis, slot) => {
      const index = this.pos[slot];
      if (box[axis][0] <= index && index < box[axis][1]) this.refreshPlane(axis, index);
    });
  }

  // kind 'base': the volume (or the part of it the viewer was opened on), always kept;
  // 'region': a finer one of the clip box, null: none
  setPreview(frame, kind = 'base') {
    if (!frame) this._dropPreview(kind);
    else {
      const shape = frame.parts[0].shape.slice(0, 3), origin = frame.origin ?? [0, 0, 0];
      let p = this.previews[kind];
      if (!p || String([p.stride, p.origin, p.shape]) !== String([frame.stride, origin, shape])) {
        this._dropPreview(kind);
        p = this.previews[kind] = { stride: frame.stride, origin, shape, parts: [] };
      }
      const [d, h, w] = shape;
      for (const { layer, array, dtype, q } of frame.parts) {
        const { qlo, qscale } = this.layers[layer];
        const tex = configure(new THREE.Data3DTexture(textureValues({ array, dtype }), w, h, d), this._linear(layer, dtype), dtype);
        tex.type = dataType(dtype);
        tex.userData.dtype = dtype;
        p.parts[layer]?.tex.dispose();
        p.parts[layer] = { array, dtype, tex, q: q ?? [qlo, qscale], holes: hasHoles({ array, dtype }) };
      }
    }
    this._choosePreview();
  }

  _dropPreview(kind) {
    for (const part of this.previews[kind]?.parts ?? []) part?.tex.dispose();
    this.previews[kind] = null;
  }

  // The preview to draw `box` from: the region's if it has all of it, else the base preview.
  _previewFor(box) {
    const p = this.previews.region;
    return p && this.previewLayers().every((k) => p.parts[k]) && this.previewCovers(p, box) ? p : this.previews.base;
  }

  // The layers whose previews are drawn. The base preview has all; the region's is not read for others.
  previewLayers() {
    return [...this.layers.keys()].filter((k) => this.layers[k].visible);
  }

  // The samples of a layer have changed: its preview of the region is not right any more.
  dropRegionPart(layer) {
    const parts = this.previews.region?.parts;
    if (!parts?.[layer]) return;
    parts[layer].tex.dispose();
    delete parts[layer];
    this._choosePreview();
  }

  previewCovers({ origin, shape, stride }, box) {
    return box.every(([lo, hi], a) => origin[a] <= lo && hi <= origin[a] + shape[a] * stride);
  }

  // what the slices show while they move; at once when the clip box changes
  _choosePreview() {
    if (!this.shared) return;  // the first clip
    const p = this._previewFor(this.shownBox());
    // a large file is shown before its preview is read
    this.shared.uWaiting.value = this.layers.length > 0 && this.layers[0].preview === false && !p?.parts[0];
    if (!p) return;
    this.preview = p.parts;
    this.pshape = p.shape;
    this.stride = p.stride;
    this.porigin = p.origin;
    this.shared.uPShape.value.set(...p.shape);
    this.shared.uPOrigin.value.set(...p.origin);
    this.shared.uStride.value = p.stride;
    this.layers.forEach((_, k) => {
      const part = p.parts[k];
      this.shared[`uPrev${k}`].value = part?.tex ?? PLACEHOLDER_3D;
      this.shared[`uPrevOn${k}`].value = !!part;
      if (part) this.shared[`uPrevQ${k}`].value.set(...part.q);
      this.shared[`uPrevMode${k}`].value = part ? textureMode(part.dtype) : 0;
      this.shared[`uPrevHoles${k}`].value = part?.holes ?? false;
    });
    this.dirty = true;
  }

  // the colormap of a layer that is not drawn as a slice
  lutOf(layer) {
    const textures = this.lutTex[layer];
    return textures.find((t) => !isPlaceholder(t)) ?? textures[0];
  }

  // axis: null for every slice orientation, or 0/1/2 for a per-axis colormap
  setLut(layer, rgba, axis = null) {
    const t = new THREE.DataTexture(rgba, 256, 1, THREE.RGBAFormat, THREE.UnsignedByteType);
    t.magFilter = THREE.LinearFilter;
    t.minFilter = THREE.LinearFilter;
    t.needsUpdate = true;
    const textures = this.lutTex[layer];
    if (!textures) return;  // a colormap for a layer list that has changed since
    const old = new Set(textures);
    for (const a of axis === null || axis === undefined ? [0, 1, 2] : [axis]) {
      textures[a] = t;
      this.lutData[layer][a] = rgba;
    }
    this.materials.forEach((m, slot) => { m.uniforms[`uLut${layer}`].value = textures[this.sliceAxes[slot]]; });
    for (const tex of old) if (tex !== PLACEHOLDER && !textures.includes(tex)) tex.dispose();
    this.dirty = true;
  }

  // Slice frames. Of a slice that is read quickly: 'coarse' (one frame), then 'full' (strips of
  // rows, the last one final). Of one that takes longer: 'lod' (all of it, decimated), then 'part'
  // (blocks as they are read; `show` ends a batch). Returns whether something new is shown.
  setSliceFrame(f) {
    const { axis, slot = axis } = f, load = this.loads[slot];
    if (this.sliceAxes[slot] !== axis || f.req < load.floor) return false;
    const parts = f.parts.map((p, i) => {
      const k = f.uids ? this.layers.findIndex((l) => l.uid === f.uids[i]) : p.layer;
      const { qlo, qscale } = this.layers[k] ?? {};
      return { ...p, layer: k, q: f.q?.[i] ?? [qlo, qscale] };
    });
    if (parts.some((p) => !this.layers[p.layer])) return false;  // read before the layers changed
    const place = { req: f.req, index: f.index, factor: f.factor, window: f.window ?? null };
    if (f.stage === 'coarse') return this._showPicture(slot, { ...place, parts, complete: true });
    if (f.stage === 'lod') {
      if (load.part?.epoch !== f.epoch) load.part = { ...place, epoch: f.epoch };
      load.part.lod = { factor: f.spacing, parts };
      if (load.part.data) {  // the first block was here before it
        for (const p of load.part.data) if (!p.whole) this._underlay(load.part, p, [load.part.read, p.had]);
        const { shape: [rows, cols] } = load.part.data[0];
        load.part.dirty = [0, rows, 0, cols];
        return load.part.read && load.part.index === this.pos[slot] && !this._standing(slot) && this._showPart(slot);
      }
      return this._showPicture(slot, { ...place, factor: f.spacing, parts, complete: false, quality: 'lod' });
    }
    if (f.stage === 'part') return this._partFrame(slot, f, place, parts);
    let st = load.strips;
    if (!st || st.req !== f.req) {
      const cols = parts[0].shape[1];
      st = load.strips = { req: f.req, parts: parts.map((p) => ({ layer: p.layer, dtype: p.dtype, q: p.q,
        shape: [f.rows_total, cols], array: new p.array.constructor(f.rows_total * cols * channels(p.dtype)) })) };
    }
    parts.forEach((p, i) => st.parts[i].array.set(p.array, f.row0 * p.shape[1] * channels(p.dtype)));
    if (!f.final) return false;
    load.strips = null;
    return this._arrived(slot, place, () => this._applySlice(slot, { ...place, parts: st.parts, complete: true }));
  }

  // A complete slice: show it, if it is of the place where the plane is, or a better stand-in.
  _arrived(slot, { req, index }, show) {
    const load = this.loads[slot], now = performance.now();
    if (load.asked?.req === req) load.asked.done = true;
    if (this.stops) return this._arrivedStop(slot, index, show);
    if (now - load.arrived < 1000) load.interval = now - load.arrived;
    load.arrived = now;
    if (index !== this.pos[slot]) {  // dragged on since
      const late = now > load.until && now - load.moved > STAND_IN[0];  // the plane stands still by now
      if (!load.until || late || this.full[slot].index === this.pos[slot]) return false;
      this._standIn(slot);
    }
    show();
    return true;
  }

  // Keep showing a complete slice of another place for a while.
  _standIn(slot) {
    const load = this.loads[slot], wait = Math.min(STAND_IN[1], Math.max(STAND_IN[0], 2 * load.interval));
    load.until = performance.now() + wait;
    clearTimeout(load.timer);
    load.timer = setTimeout(() => this._standInOver(slot), wait);
  }

  // It took too long: what there is of the right place, else the preview.
  _standInOver(slot) {
    const load = this.loads[slot], { picture, part } = load;
    load.timer = null;
    if (this.full[slot].index !== this.pos[slot]) {
      this.materials[slot].uniforms.uUseFull.value = false;
      this.dirty = true;
      if (part?.data && part.index === this.pos[slot]) this._showPart(slot);
      else if (picture?.index === this.pos[slot]) this._applySlice(slot, picture);
    }
    load.picture = null;
  }

  // whether the plane shows a slice of another place, which only a complete one replaces
  _standing(slot) {
    return !!this.loads[slot].timer && this.full[slot].index !== this.pos[slot];
  }

  // a slice that is coarser than asked for
  _showPicture(slot, picture) {
    if (picture.index !== this.pos[slot]) return false;
    if (this._standing(slot)) {
      this.loads[slot].picture = picture;
      return false;
    }
    const cur = this.full[slot];
    if (cur.index === picture.index && String(cur.window) === String(picture.window)
        && (cur.read || (cur.complete && (!picture.complete || cur.factor <= picture.factor)))) return false;  // already better
    this._applySlice(slot, picture);
    return true;
  }

  // Blocks of a slice that is being read, put together in arrays of the whole slice.
  _partFrame(slot, f, place, parts) {
    const load = this.loads[slot], rows = f.rows_total, cols = f.cols_total;
    let st = load.part;
    if (!st || st.epoch !== f.epoch) st = load.part = { ...place, epoch: f.epoch };
    if (st.data?.length > f.uids.length) this._forget(slot, st, f.uids);
    if (parts.length) {
      st.data ??= this._partArrays(slot, st, rows, cols, parts);
      const [h, w] = parts[0].shape;
      parts.forEach((p) => {
        const { array, values } = st.data.find((d) => d.layer === p.layer), ch = channels(p.dtype);
        const from = values === array ? null : textureValues(p);
        for (let r = 0; r < h; r++) {
          const at = ((f.row0 + r) * cols + f.col0) * ch, line = [r * w * ch, (r + 1) * w * ch];
          array.set(p.array.subarray(...line), at);
          if (from) values.set(from.subarray(...line), at);
        }
      });
      const d = st.dirty ?? [rows, 0, cols, 0];
      st.dirty = [Math.min(d[0], f.row0), Math.max(d[1], f.row0 + h), Math.min(d[2], f.col0), Math.max(d[3], f.col0 + w)];
    }
    if (!f.show || !st.data) return false;
    st.read = [...f.read, f.rows ? 1 : 2];
    if (f.final) {
      load.part = null;
      return this._arrived(slot, place, () => this._showPart(slot, st, true));
    }
    if (st.index !== this.pos[slot] || this._standing(slot)) return false;
    return this._showPart(slot, st);
  }

  // Layers that were hidden while the slice is read: their samples do not come any more.
  _forget(slot, st, uids) {
    const u = this.materials[slot].uniforms, cur = this.full[slot];
    for (const { layer } of st.data.filter((p) => !uids.includes(this.layers[p.layer].uid))) {
      if (cur.st !== st) continue;
      u[`uFullOn${layer}`].value = false;
      delete cur.parts[layer];
    }
    st.data = st.data.filter((p) => uids.includes(this.layers[p.layer].uid));
  }

  // Put the decimated picture of a slice in the array of a layer, except where it has been read:
  // `reads`, [whole lines, next, upto, 1 rows / 2 columns] each.
  _underlay(st, p, reads) {
    const lod = st.lod?.parts.find((q) => q.layer === p.layer && q.dtype === p.dtype && String(q.q) === String(p.q));
    if (!lod) return;
    const [rows, cols] = p.shape, ch = channels(p.dtype), read = p.array.slice();
    enlarge(lod.array, lod.shape, p.array, rows, cols, st.lod.factor / st.factor, ch);
    for (const region of reads) {
      if (!region) continue;
      const [full, next, upto, by] = region;
      for (let r = 0; r < rows; r++) {
        const to = by === 1 ? (r < full ? cols : r < next ? upto : 0) : r < upto ? next : full;
        p.array.set(read.subarray(r * cols * ch, (r * cols + to) * ch), r * cols * ch);
      }
    }
    if (p.values !== p.array) p.values.set(textureValues(p));
    Object.assign(p, { whole: true, had: null, base: { quality: 'lod', factor: st.lod.factor } });
  }

  // Arrays for a slice that arrives in blocks: until a place is read they hold what is shown of
  // it now, or its decimated picture. `whole`: they have a value everywhere; else `had`: where.
  _partArrays(slot, st, rows, cols, parts) {
    const cur = this.full[slot];
    const same = cur.index === st.index && String(cur.window) === String(st.window);
    return parts.map((p) => {
      const ch = channels(p.dtype), array = new p.array.constructor(rows * cols * ch);
      const values = texel(p.dtype) ? new Float32Array(rows * cols * ch) : array;
      const shown = same && (cur.complete || cur.read) ? cur.parts[p.layer] : null;
      if (shown?.read && cur.factor === st.factor && cur.rows === rows && cur.cols === cols
          && shown.dtype === p.dtype && String(shown.q) === String(p.q)) {  // read in part before a layer was added
        array.set(shown.array);
        if (values !== array) values.set(textureValues({ array, dtype: p.dtype }));
        const part = { layer: p.layer, dtype: p.dtype, q: p.q, shape: [rows, cols], array, values, whole: false, had: shown.read };
        this._underlay(st, part, [shown.read]);
        return part;
      }
      const from = [shown && !shown.read && { ...shown, shape: [cur.rows, cur.cols], factor: cur.factor,
        base: shown.base ?? { quality: cur.quality ?? 'decimated', factor: cur.factor } },
        ...(st.lod?.parts ?? []).filter((q) => q.layer === p.layer)
          .map((q) => ({ ...q, factor: st.lod.factor, base: { quality: 'lod', factor: st.lod.factor } }))]
        .find((q) => q && q.dtype === p.dtype && String(q.q) === String(p.q));
      if (from) {
        enlarge(from.array, from.shape, array, rows, cols, from.factor / st.factor, ch);
        if (values !== array) values.set(textureValues({ array, dtype: p.dtype }));
      } else blank(p.dtype, values);
      return { layer: p.layer, dtype: p.dtype, q: p.q, shape: [rows, cols], array, values, whole: !!from, base: from?.base };
    });
  }

  // Show what has been read of a slice; the textures get only what is new.
  _showPart(slot, st = this.loads[slot].part, complete = false) {
    const cur = this.full[slot], u = this.materials[slot].uniforms;
    if (cur.st !== st) {
      // what is shown now is complete and cannot be kept where nothing is read yet: wait for all
      if (!complete && cur.complete && cur.index === st.index && cur.factor <= 2 * st.factor
          && st.data.some((p) => !p.whole && cur.parts[p.layer])) return false;
      this._applySlice(slot, { ...st, parts: st.data, complete });
      this.full[slot].st = st;
    } else {
      const [r0, r1, c0, c1] = st.dirty ?? [0, 0, 0, 0];
      if (r1 > r0) for (const p of st.data) this._uploadPart(u[`uFull${p.layer}`].value, r0, r1, c0, c1);
    }
    st.dirty = null;
    const entry = this.full[slot];
    entry.read = complete ? null : st.read;
    entry.complete = complete;
    for (const p of st.data) {
      const more = p.had && amount(p.had, p.shape) > amount(st.read, p.shape) ? p.had : st.read;
      const read = complete || p.whole ? null : more;
      u[`uFullRead${p.layer}`].value.set(...(read ?? [0, 0, 0, 0]));
      entry.parts[p.layer].read = read;
      entry.parts[p.layer].base = complete ? null : p.base;
      u[`uFullHoles${p.layer}`].value = complete ? hasHoles(p) : p.dtype === 'u1';
    }
    this.dirty = true;
    return true;
  }

  // Send rows [r0, r1), columns [c0, c1) of a texture's array to the GPU.
  _uploadPart(tex, r0, r1, c0, c1) {
    const r = this.renderer, gl = r.getContext(), state = r.state;
    if (r.properties.get(tex).__webglTexture === undefined || r.properties.get(tex).__version !== tex.version) {
      r.initTexture(tex);  // all of it
      return;
    }
    state.bindTexture(gl.TEXTURE_2D, r.properties.get(tex).__webglTexture);
    const set = (values) => Object.entries(values).forEach(([name, value]) => state.pixelStorei(gl[name], value));
    set({ UNPACK_FLIP_Y_WEBGL: false, UNPACK_PREMULTIPLY_ALPHA_WEBGL: false, UNPACK_ALIGNMENT: 1,
      UNPACK_ROW_LENGTH: tex.image.width, UNPACK_SKIP_ROWS: r0, UNPACK_SKIP_PIXELS: c0 });
    const type = { [THREE.UnsignedByteType]: gl.UNSIGNED_BYTE, [THREE.HalfFloatType]: gl.HALF_FLOAT, [THREE.FloatType]: gl.FLOAT }[tex.type];
    state.texSubImage2D(gl.TEXTURE_2D, 0, c0, r0, c1 - c0, r1 - r0, tex.format === THREE.RGBAFormat ? gl.RGBA : gl.RED, type, tex.image.data);
    set({ UNPACK_ROW_LENGTH: 0, UNPACK_SKIP_ROWS: 0, UNPACK_SKIP_PIXELS: 0 });
    state.unbindTexture();
  }

  // Show a slice: {index, factor, window, parts: [{layer, array, dtype, shape, q}], complete}.
  // window: [[r0, r1], [c0, c1]] of the plane these samples cover; null: all of it. quality: 'lod' when
  // it is from a decimated copy; base: what a part has where it was not read yet, {quality, factor}
  _applySlice(slot, { index, factor, window, parts, complete, quality = null }) {
    const u = this.materials[slot].uniforms;
    const [h, w] = parts[0].shape;
    const entry = { index, factor, cols: w, rows: h, window, complete, quality, read: null, st: null, f2: new Set(), parts: {} };
    for (const p of parts) {
      const k = p.layer;
      let tex = u[`uFull${k}`].value;
      const values = p.values ?? textureValues(p);
      if (tex === PLACEHOLDER || tex.image.width !== w || tex.image.height !== h || tex.userData.dtype !== p.dtype) {
        if (tex !== PLACEHOLDER) tex.dispose();
        tex = new THREE.DataTexture(values, w, h);
        tex.type = dataType(p.dtype);
        tex.userData.dtype = p.dtype;
        configure(tex, this._linear(k, p.dtype), p.dtype);
        u[`uFull${k}`].value = tex;
      } else {
        tex.image.data = values;
        tex.needsUpdate = true;
      }
      u[`uFullOn${k}`].value = true;
      u[`uFullRead${k}`].value.set(0, 0, 0, 0);
      u[`uFullQ${k}`].value.set(...p.q);
      u[`uFullMode${k}`].value = textureMode(p.dtype);
      u[`uFullHoles${k}`].value = hasHoles(p);
      if (p.dtype === 'q2') entry.f2.add(k);
      entry.parts[k] = { array: p.array, dtype: p.dtype, q: p.q, base: p.base };
    }
    for (const k of this.layers.keys()) {  // layers that were not read (hidden ones)
      if (entry.parts[k]) continue;
      if (u[`uFull${k}`].value !== PLACEHOLDER) u[`uFull${k}`].value.dispose();
      u[`uFull${k}`].value = PLACEHOLDER;
      u[`uFullOn${k}`].value = false;
    }
    u.uFullF.value = factor;
    u.uFullN.value.set(w, h);
    u.uFullO.value.set(window ? window[1][0] : 0, window ? window[0][0] : 0);
    u.uUseFull.value = true;
    this.full[slot] = entry;
    this.dirty = true;
  }

  // ---------------------------------------- what to request for a slice
  // decimation so that ~1 data sample maps to >= 1 screen pixel (power of 2)
  _neededFactor(slot) {
    // a picture being saved needs more than the screen does
    const dpr = this.pictureScale ?? (window.devicePixelRatio || 1);
    const samples = this._samplesPerPixel(slot);
    if (!samples) return 1;
    const ratio = Math.min(...samples) / dpr;
    return ratio < 2 ? 1 : Math.min(32, 2 ** Math.floor(Math.log2(ratio)));
  }

  // samples per CSS pixel along the two axes of a slice, on average; null: partly behind the camera
  _samplesPerPixel(slot) {
    const mesh = this.meshes[slot];
    const pos = mesh.geometry.attributes.position;
    const corner = (i) => mesh.localToWorld(new THREE.Vector3().fromBufferAttribute(pos, i));
    const p0 = corner(0), p1 = corner(1), p2 = corner(2);
    const inFront = [p0, p1, p2].every((p) => p.clone().applyMatrix4(this.camera.matrixWorldInverse).z < 0);
    if (!inFront) return null;
    const s0 = this._toScreen(p0);
    const lb = this._toScreen(p1).distanceTo(s0);  // along in-plane axis b
    const la = this._toScreen(p2).distanceTo(s0);  // along in-plane axis a
    const [a, b] = otherAxes(this.sliceAxes[slot]);
    return [this.shape[a] / Math.max(la, 1), this.shape[b] / Math.max(lb, 1)];
  }

  // u8 layers whose quantization step is coarse relative to the current clim
  _f2Layers() {
    if (this.stops) return [];  // the precision is that of the file
    return this.layers.filter((l) => l.visible && l.encoding === 'u8' && (l.clim[1] - l.clim[0]) < 127.5 * l.qscale).map((l) => l.id);
  }

  sliceOpts(slot) {
    return { factor: this._neededFactor(slot), f2: this._f2Layers(), window: this.sliceWindow(slot),
      layers: this.layers.filter((l) => l.visible).map((l) => l.uid) };
  }

  // ---------------------------------------- the region (clip box): what is read
  // [[start, stop)] x 3 kept by the clip box (as the server's region.region_box); the whole
  // volume when the clip is off
  regionBox() {
    const c = this.clip;
    return this.shape.map((n, a) => {
      const kept = c.enabled ? c['xyz'[a]] : null;
      if (!kept) return [0, n];
      const lo = Math.min(Math.max(Math.ceil(kept[0] ?? 0), 0), n - 1);
      return [lo, Math.max(Math.min(Math.floor(kept[1] ?? n - 1) + 1, n), lo + 1)];
    });
  }

  // the box the scene fills, for the axes and the camera: the region, or the whole volume
  // while the clip leaves the slices alone
  shownBox() {
    const whole = this.clip.enabled && !this.clip.slices && (this.shared?.uSliceVisible.value.some(Boolean) ?? true);
    return whole ? this.shape.map((n) => [0, n]) : this.regionBox();
  }

  // whether the region limits what the slices show (they are clipped too); an exported page
  // holds whole slices, there the clip planes do it
  _slicesInRegion() {
    return !this.stops && this.clip.enabled && this.clip.slices;
  }

  // the part of a slice to read: [[r0, r1], [c0, c1]] of its plane, or null for all of it
  sliceWindow(slot) {
    if (!this._slicesInRegion()) return null;
    const box = this.regionBox();
    const axes = otherAxes(this.sliceAxes[slot]);  // rows, columns of the plane
    return axes.every((a) => box[a][0] === 0 && box[a][1] === this.shape[a]) ? null : axes.map((a) => box[a]);
  }

  // a slice the region leaves out entirely (it is not drawn, so not read)
  sliceOutside(slot) {
    if (!this._slicesInRegion()) return false;
    const [lo, hi] = this.regionBox()[this.sliceAxes[slot]];
    return this.pos[slot] < lo || this.pos[slot] >= hi;
  }

  // whether a slice that is drawn still waits for its data
  sliceLoading(slot) {
    return this.meshes[slot].visible && this._needsRequest(slot) && !this.loads[slot].asked?.error;
  }

  // the error of a slice that could not be read; null: none
  sliceError(slot) {
    const { asked } = this.loads[slot];
    return this.meshes[slot].visible && asked?.index === this.pos[slot] && this._needsRequest(slot) ? asked.error : null;
  }

  // whether what is shown is not (yet) what the slice needs where it is
  _needsRequest(slot) {
    const cur = this.full[slot];
    if (this.sliceOutside(slot) || !this.layers.some((l) => l.visible)) return false;
    if (cur.index !== this.pos[slot] || !cur.complete) return true;
    if (String(cur.window ?? null) !== String(this.sliceWindow(slot))) return true;
    if (cur.factor > this._neededFactor(slot)) return true;
    if (this.layers.some((l, k) => l.visible && !cur.parts[k])) return true;
    return this._f2Layers().some((id) => !cur.f2.has(id));
  }

  // re-check resolution/precision after zoom or clim changes
  scheduleRefine(delay = 250) {
    clearTimeout(this.refineTimer);
    this.refineTimer = setTimeout(() => {
      for (const slot of this.meshes.keys()) this._requestMissing(slot);
    }, delay);
  }

  _linear(layer, dtype) {
    // float32 textures are only filterable with OES_texture_float_linear
    return this.layers[layer].interp === 'linear' && (dataType(dtype) !== THREE.FloatType || this.floatLinear);
  }

  setInterp(layer, mode) {
    this.layers[layer].interp = mode;
    const texs = [...Object.values(this.previews).map((p) => p?.parts[layer]?.tex ?? PLACEHOLDER_3D), ...this.materials.map((m) => m.uniforms[`uFull${layer}`].value)];
    for (const t of texs) {
      if (isPlaceholder(t)) continue;
      configure(t, this._linear(layer, t.userData.dtype), t.userData.dtype);
    }
    this.dirty = true;
  }

  setClim(layer, lo, hi) {
    this.shared[`uClim${layer}`].value.set(lo, hi);
    this.layers[layer].clim = [lo, hi];
    this.dirty = true;
    this.scheduleRefine(400);
  }

  setAlpha(layer, a) {
    this.shared[`uAlpha${layer}`].value = a;
    this.layers[layer].alpha = a;
    if (layer === 0) this._updateSliceTransparency();
    this.dirty = true;
  }

  setExcpt(layer, on) {
    this.shared[`uExcpt${layer}`].value = on;
    this.layers[layer].excpt = on ? 'min' : null;
    if (layer === 0) this._updateSliceTransparency();
    this.dirty = true;
  }

  setLayerVisible(layer, on) {
    this.shared[`uVis${layer}`].value = on;
    this.layers[layer].visible = on;
    this._choosePreview();
    if (on) this.onRegionChange?.();  // its preview of the region may be missing
    if (layer === 0) this._updateSliceTransparency();
    if (on) this.scheduleRefine(0);  // hidden layers are not read
    else for (const [slot, { asked }] of this.loads.entries()) {  // nor read on
      if (!asked || asked.done || asked.error || !this.meshes[slot].visible) continue;
      if (this.layers.some((l) => l.visible)) this._requestMissing(slot);
      else this._left(slot);
    }
    this.dirty = true;
  }

  _transparentBase() {
    const base = this.layers[0];
    return !base || !base.visible || base.alpha < 1 || base.excpt === 'min' || base.translucent;
  }

  _updateSliceTransparency() {
    const transparent = this._transparentBase();
    for (const material of this.materials) {
      material.transparent = transparent;
      material.depthWrite = !transparent;
    }
  }

  setSliceVisible(slot, on) {
    this.meshes[slot].visible = on;
    this.shared.uSliceVisible.value[slot] = Number(on);
    this._choosePreview();
    this._checkRegion();
    if (on) this.scheduleRefine(0);
    else this._left(slot);
    this.dirty = true;
  }

  setLines(on) {
    this.shared.uShowLines.value = on;
    this.dirty = true;
  }

  setProbe(on) {
    this.probeEnabled = on;
    if (!on) this.onProbe(null);
  }

  // live: an interactive move (drag, arrow keys), which uses full-resolution dragging if on
  setPos(slot, index, settleDelay = 0, notify = true, live = false) {
    const axis = this.sliceAxes[slot];
    index = this._stop(axis, THREE.MathUtils.clamp(Math.round(index), 0, this.shape[axis] - 1));
    if (live && this.stops && this.meshes[slot].visible) {
      this._liveRequest(slot, index);
      return;
    }
    this.liveTarget[slot] = null;
    this.liveWait[slot] = null;
    const full = live && this.fullResDrag && this.meshes[slot].visible;
    if (!this._movePlane(slot, index, notify, full)) return;
    if (full) {
      clearTimeout(this.settleTimers[slot]);
      this._liveSettle(slot);
    } else {
      if (settleDelay) this._left(slot);
      this._scheduleSettle(slot, settleDelay, live);
    }
  }

  // a slice that is still being read for a place the plane has left gives way to others
  _left(slot) {
    const { asked } = this.loads[slot];
    if (!asked || asked.done || asked.error) return;
    asked.done = true;
    this.onSliceLeave(slot);
  }

  // dragged in full resolution: ask for where the plane is now, but not too often
  _liveSettle(slot) {
    const load = this.loads[slot], early = load.sent + LIVE_INTERVAL - performance.now();
    if (early <= 0) {
      load.sent = performance.now();
      this._requestMissing(slot, { live: true, moved: true });
    } else {
      this.settleTimers[slot] = setTimeout(() => this._liveSettle(slot), early);
    }
  }

  // the nearest position a slice can stop at: any, or one of those in an exported page
  _stop(axis, index) {
    const stops = this.stops?.[axis];
    return stops ? stops.reduce((a, b) => (Math.abs(b - index) < Math.abs(a - index) ? b : a)) : index;
  }

  // An exported page: the plane moves once its slice has arrived.
  _liveRequest(slot, index) {
    this.liveTarget[slot] = index;
    const wait = this.liveWait[slot];
    // a slice that could not be loaded must not block forever
    if (wait && performance.now() - wait.t < 2000) return;
    if (index === this.pos[slot] && !this._needsRequest(slot)) {
      this.liveWait[slot] = null;
      return;
    }
    this.liveWait[slot] = { index, t: performance.now() };
    this.request(slot, index);
  }

  _arrivedStop(slot, index, show) {
    const live = this.liveWait[slot]?.index === index;
    if (index !== this.pos[slot] && !live) return false;
    if (live) {
      this.liveWait[slot] = null;
      this._movePlane(slot, index, true);
    }
    show();
    if (live && this.liveTarget[slot] !== null && this.liveTarget[slot] !== index) this._liveRequest(slot, this.liveTarget[slot]);
    return true;
  }

  setFullResDrag(on) {
    this.fullResDrag = !!on;
  }

  // full: dragged in full resolution, the slice shown stays until the one of the new place is there
  _movePlane(slot, index, notify, full = false) {
    const axis = this.sliceAxes[slot], load = this.loads[slot], cur = this.full[slot];
    if (index === this.pos[slot]) return false;
    const complete = cur.complete && cur.index === this.pos[slot];
    this.pos[slot] = index;
    this.meshes[slot].position.setComponent(axis, index);
    this.materials[slot].uniforms.uIndex.value = index;
    Object.assign(load, { picture: null, moved: performance.now() });
    if (!full) {
      clearTimeout(load.timer);
      Object.assign(load, { timer: null, until: 0 });
    } else if (complete) this._standIn(slot);
    else load.until ||= performance.now();  // nothing to keep, but the next complete slice will be
    this.materials[slot].uniforms.uUseFull.value = cur.index === index || !!load.timer;
    this.shared.uSliceIdx.value[slot] = index;
    this.dirty = true;
    this.onPosChange(slot, index);
    if (notify) this.onSliceMove(slot, index);
    return true;
  }

  _scheduleSettle(slot, delay, moved = false) {
    clearTimeout(this.settleTimers[slot]);
    this.settleTimers[slot] = setTimeout(() => this._requestMissing(slot, moved ? { moved } : {}), delay);
  }

  // ------------------------------------------------------------ events
  _resize() {
    const w = this.canvas.clientWidth, h = this.canvas.clientHeight;
    if (!w || !h || (w === this.viewportWidth && h === this.viewportHeight)) return;
    const resized = this.viewportWidth !== undefined;
    this.viewportWidth = w;
    this.viewportHeight = h;
    this.renderer.setSize(w, h, false);
    this.axes?.resize();
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.dirty = true;
    if (resized) {
      this.render();  // setSize cleared the canvas: draw now, or an empty frame shows
      this.dirty = false;
      this.scheduleRefine();
    }
  }

  _pick(ev) {
    const rect = this.canvas.getBoundingClientRect();
    return this.pickAt((ev.clientX - rect.left) / rect.width, (ev.clientY - rect.top) / rect.height);
  }

  pickAt(x, y, objects = this.meshes.filter((m) => m.visible)) {
    const ndc = new THREE.Vector2(x * 2 - 1, 1 - y * 2);
    const ray = new THREE.Raycaster();
    ray.params.Points.threshold = 12 * this.controls.distance *
      Math.tan(THREE.MathUtils.degToRad(this.controls.fov / 2)) / Math.max(1, this.canvas.clientHeight);
    ray.setFromCamera(ndc, this.camera);
    this.scene.updateMatrixWorld();
    const hits = ray.intersectObjects(objects, false);
    const mouse = new THREE.Vector2(x * this.canvas.clientWidth, y * this.canvas.clientHeight);
    const hit = hits.find((hit) => {
      if (!hit.object.isPoints) return true;
      const p = new THREE.Vector3().fromBufferAttribute(hit.object.geometry.attributes.position, hit.index);
      const world = hit.object.localToWorld(p);
      return this._toScreen(world).distanceTo(mouse)
        <= markPixels(hit.object, world, this.camera, this.canvas.clientHeight) / 2 + 2;
    }) ?? null;
    const line = objects.filter((o) => o.isLines).map((o) => this._pickLine(o, mouse))
      .reduce((a, b) => (!a || (b && b.distance < a.distance) ? b : a), null);
    return line && (!hit || line.distance < hit.distance) ? line : hit;
  }

  // The nearest segment of a line object within half its width (+2 px) of the mouse:
  // {object, point (world), index (nearest vertex), distance (from the camera)}.
  _pickLine(object, mouse) {
    const { segments } = object.userData;
    const position = object.geometry.attributes.position;
    const count = position.count, p = position.array;
    const width = this.canvas.clientWidth / 2, height = this.canvas.clientHeight / 2;
    const screen = new Float32Array(count * 3);  // x, y, ndc z
    object.updateMatrixWorld();
    const m = new THREE.Matrix4().multiplyMatrices(this.camera.projectionMatrix, this.camera.matrixWorldInverse)
      .multiply(object.matrixWorld).elements;
    for (let i = 0; i < 3 * count; i += 3) {
      const x = p[i], y = p[i + 1], z = p[i + 2];
      const w = 1 / (m[3] * x + m[7] * y + m[11] * z + m[15]);
      screen[i] = ((m[0] * x + m[4] * y + m[8] * z + m[12]) * w + 1) * width;
      screen[i + 1] = (1 - (m[1] * x + m[5] * y + m[9] * z + m[13]) * w) * height;
      screen[i + 2] = (m[2] * x + m[6] * y + m[10] * z + m[14]) * w;
    }
    // how far a segment may be; in scene units that depends on its depth, see below
    const reach = object.userData.units === 'samples' ? Infinity : Math.max(2, object.userData.width / 2 + 2);
    let best = null;
    for (let s = 0; s < segments.length / 2; s++) {
      const i = segments[2 * s], j = segments[2 * s + 1];
      const zi = screen[3 * i + 2], zj = screen[3 * j + 2];
      if (zi < -1 || zi > 1 || zj < -1 || zj > 1) continue;  // (partly) outside the depth range
      const ax = screen[3 * i], ay = screen[3 * i + 1], dx = screen[3 * j] - ax, dy = screen[3 * j + 1] - ay;
      const t = Math.min(1, Math.max(0, ((mouse.x - ax) * dx + (mouse.y - ay) * dy) / Math.max(dx * dx + dy * dy, 1e-12)));
      const ox = ax + t * dx - mouse.x, oy = ay + t * dy - mouse.y;
      if (ox * ox + oy * oy > reach * reach) continue;
      const off = Math.hypot(ox, oy);
      const a = new THREE.Vector3().fromBufferAttribute(position, i), b = new THREE.Vector3().fromBufferAttribute(position, j);
      const point = object.localToWorld(a.clone().lerp(b, t));
      if (off > markPixels(object, point, this.camera, this.canvas.clientHeight) / 2 + 2) continue;
      const distance = point.distanceTo(this.camera.position);
      if (!best || distance < best.distance) best = { object, point, index: t < 0.5 ? i : j, distance };
    }
    return best;
  }

  _toScreen(world) {
    const p = world.clone().project(this.camera);
    return new THREE.Vector2((p.x + 1) / 2 * this.canvas.clientWidth, (1 - p.y) / 2 * this.canvas.clientHeight);
  }

  // Interaction:
  //   left drag: rotate · right / middle drag, Space + left drag: pan · wheel: zoom
  //   two fingers: pinch to zoom, move to pan
  //   hold ⌘ (Mac) / Ctrl (or the drag mode of Settings): hovered slice is highlighted, left drag moves it
  //   a click without moving: onSelect, with the modifiers held (Shift, Alt, ...)
  //   r: reset camera and stretch · z/Z: stretch z
  _bindEvents() {
    const c = this.canvas;
    let drag = null;
    let held = false;   // the slice key
    let space = false;  // Space held: a left drag pans
    let last = null;    // last pointer event, to re-pick when the slice key is pressed without moving
    const touches = new Map();  // pointerId -> {x, y} of the fingers down
    let pinch = null;           // two fingers: {dist, x, y}
    const dragActive = () => held || this.dragMode;
    const hover = () => {
      const hit = last && dragActive() && this.active ? this._pick(last) : null;
      this._setHighlight(hit ? hit.object.userData.slot : -1);
      c.style.cursor = drag?.mode === 'slice' ? 'grabbing' : drag?.mode === 'pan' ? 'grabbing'
        : space && this.active ? 'grab' : hit ? 'grab' : 'default';
    };
    const twoFingers = () => {
      const [p, q] = [...touches.values()];
      return { dist: Math.hypot(p.x - q.x, p.y - q.y), x: (p.x + q.x) / 2, y: (p.y + q.y) / 2 };
    };
    const finish = () => {
      if (drag?.mode === 'slice') this._scheduleSettle(drag.slot, 0, true);
      else if (drag) this.scheduleRefine();
      drag = null;
    };
    // not active yet (an embedded page): a touch is the page's, to scroll it, until a tap
    const touchAction = () => { c.style.touchAction = this.active ? 'none' : 'pan-x pan-y pinch-zoom'; };
    this._touchAction = touchAction;

    c.addEventListener('contextmenu', (e) => e.preventDefault());
    c.addEventListener('pointerdown', (ev) => {
      this.inputSource = 'pointer';
      if (!this.active && ev.pointerType === 'touch') return;  // a tap activates (pointerup)
      // the press that activates the page moves it as any other, but its click picks nothing
      const activating = !this.active;
      if (activating) this.setActive(true);
      if (ev.pointerType === 'touch') {
        touches.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
        if (touches.size === 2) {
          // a second finger: the one-finger drag ends, a pinch starts
          finish();
          pinch = twoFingers();
          c.setPointerCapture(ev.pointerId);
          return;
        }
        if (touches.size > 2) return;
      }
      if (ev.button === 0) {
        const rect = c.getBoundingClientRect();
        if (this.axes.click(ev.clientX - rect.left, ev.clientY - rect.top)) return;
      }
      c.setPointerCapture(ev.pointerId);
      held = SLICE_KEY.held(ev);
      const start = { x: ev.clientX, y: ev.clientY, lx: ev.clientX, ly: ev.clientY, activating };
      if (ev.button === 2 || ev.button === 1 || (ev.button === 0 && space)) {
        drag = { mode: 'pan', ...start };
        hover();
      } else if (ev.button === 0) {
        const hit = dragActive() ? this._pick(ev) : null;
        if (hit) {
          const { axis, slot } = hit.object.userData;
          // screen-space direction of "+1 index along the slice normal"
          const local = this.group.worldToLocal(hit.point.clone());
          const p1 = this.group.localToWorld(local.add(new THREE.Vector3().setComponent(axis, 1)));
          const dir = this._toScreen(p1).sub(this._toScreen(hit.point));
          drag = { mode: 'slice', slot, dir, startIndex: this.pos[slot], ...start };
          c.style.cursor = 'grabbing';
        } else {
          drag = { mode: 'rotate', ...start };
        }
      }
    });
    c.addEventListener('pointermove', (ev) => {
      this.inputSource = 'pointer';
      last = ev;
      if (!this.active) {
        if (ev.pointerType !== 'touch') this.onActiveChange(false, true);  // say how to start
        return;
      }
      if (touches.has(ev.pointerId)) {
        touches.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
        if (pinch && touches.size === 2) {
          const now = twoFingers();
          if (now.dist > 0 && pinch.dist > 0) this.controls.zoom(pinch.dist / now.dist);
          this.controls.pan(now.x - pinch.x, now.y - pinch.y);
          pinch = now;
          this.dirty = true;
          return;
        }
      }
      held = SLICE_KEY.held(ev);
      if (!drag) {
        hover();
        if (this.probeEnabled) {
          const hit = this._pick(ev);
          this.onProbe(hit ? this._probe(hit) : null);
        }
        return;
      }
      const dx = ev.clientX - drag.lx, dy = ev.clientY - drag.ly;
      drag.lx = ev.clientX;
      drag.ly = ev.clientY;
      if (drag.mode === 'rotate') this.controls.rotate(dx, dy);
      else if (drag.mode === 'pan') this.controls.pan(dx, dy);
      else if (drag.mode === 'slice') {
        const d2 = drag.dir.lengthSq();
        if (d2 > 1e-6) {
          const tot = new THREE.Vector2(ev.clientX - drag.x, ev.clientY - drag.y);
          this.setPos(drag.slot, drag.startIndex + tot.dot(drag.dir) / d2, 150, true, true);
        }
      }
      this.dirty = true;
    });
    const end = (ev) => {
      if (ev.pointerType === 'touch') {
        const tap = !this.active && ev.type === 'pointerup';
        touches.delete(ev.pointerId);
        if (tap) {
          this.setActive(true);
          return;
        }
        if (pinch) {
          // one finger left of two: the gesture ends; no rotation picks up where it was
          if (touches.size < 2) {
            pinch = null;
            this.scheduleRefine();
          }
          if (c.hasPointerCapture(ev.pointerId)) c.releasePointerCapture(ev.pointerId);
          drag = null;
          return;
        }
      }
      if (ev.type === 'pointerup' && ev.button === 0 && drag?.mode === 'rotate' && !drag.activating
          && Math.hypot(ev.clientX - drag.x, ev.clientY - drag.y) < 4) {
        const rect = c.getBoundingClientRect();
        this.onSelect?.((ev.clientX - rect.left) / rect.width, (ev.clientY - rect.top) / rect.height,
          { alt: ev.altKey, shift: ev.shiftKey, ctrl: ev.ctrlKey, meta: ev.metaKey });
      }
      finish();
      if (c.hasPointerCapture(ev.pointerId)) c.releasePointerCapture(ev.pointerId);
      hover();
    };
    c.addEventListener('pointerup', end);
    c.addEventListener('pointercancel', end);
    c.addEventListener('pointerleave', () => {
      if (!drag) this._setHighlight(-1);
      if (!this.active) this.onActiveChange(false, false);
    });
    c.addEventListener('wheel', (ev) => {
      if (!this.active) {
        // the page around scrolls (and a pinch zooms it); say how to start
        this.onActiveChange(false, true);
        return;
      }
      ev.preventDefault();  // also blocks Ctrl+wheel page zoom
      this.inputSource = 'pointer';
      this.controls.zoom(Math.exp(ev.deltaY * 0.001));
      this.dirty = true;
      this.scheduleRefine();
    }, { passive: false });

    window.addEventListener('blur', () => {
      // a key released in another window (⌘-Tab) is never seen here
      held = space = false;
      hover();
    });
    window.addEventListener('keyup', (ev) => {
      if (ev.key === SLICE_KEY.key) {
        held = false;
        if (drag?.mode !== 'slice') hover();
      } else if (ev.key === ' ') {
        space = false;
        hover();
      }
    });
    window.addEventListener('keydown', (ev) => {
      if (!this.keyboard || !this.active) return;
      if (ev.target.closest?.('input, select, textarea, button, [contenteditable]')) return;
      this.inputSource = 'keyboard';
      if (ev.key === SLICE_KEY.key) {
        held = true;
        hover();
        return;
      }
      if (ev.ctrlKey || ev.altKey || ev.metaKey) return;  // keep browser shortcuts
      if (ev.key === ' ') {
        ev.preventDefault();  // no page scroll
        if (!space) {
          space = true;
          hover();
        }
        return;
      }
      if (!this.displayKeys && (ev.key === 'z' || ev.key === 'Z')) return;
      if (ev.key === 'r') this.resetView();
      else if (ev.key === 'z' || ev.key === 'Z') {
        // stretch |z| by 0.2, keeping its sign (negative: the axis points the other way)
        const s = this.axisScales.slice();
        s[2] = Math.sign(s[2]) * Math.max(0.2, Math.abs(s[2]) + (ev.key === 'z' ? 0.2 : -0.2));
        this.setAxisScales(s);
      } else return;
      ev.preventDefault();
      this.dirty = true;
    });
  }

  // An embedded page: active once clicked, until it loses the focus or Esc.
  setActive(active) {
    if (this.active === active) return;
    this.active = active;
    this._touchAction?.();
    if (!active) this._setHighlight(-1);
    this.onActiveChange(active, false);
  }

  _setHighlight(slot) {
    let changed = false;
    this.materials.forEach((m, a) => {
      const on = a === slot;
      if (m.uniforms.uHighlight.value !== on) {
        m.uniforms.uHighlight.value = on;
        changed = true;
      }
    });
    if (changed) this.dirty = true;
  }

  // back to the first camera and stretch (r); the slices stay where they are
  resetView() {
    if (String(this.axisScales) !== String(this.homeScales)) this.setAxisScales(this.homeScales, false);
    this.controls.reset();
    this.scheduleRefine();
    this.dirty = true;
  }

  setAxisScales(scales, updateCamera = true) {
    const home = this.controls.home;
    const homeIndex = home ? this.group.worldToLocal(home.center.clone()) : null;
    this.axisScales = scales.slice();
    this.group.scale.set(scales[0], scales[1], -scales[2]);
    this.group.updateMatrixWorld();
    const center = new THREE.Vector3(...this.shape.map((n) => (n - 1) / 2));
    this.group.localToWorld(center);
    this.controls.center.copy(center);
    if (home) home.center.copy(this.group.localToWorld(homeIndex));
    if (updateCamera) this.controls.update();
    this.dirty = true;
  }

  _probe(hit) {
    const { axis, slot } = hit.object.userData;
    const l = this.group.worldToLocal(hit.point.clone());
    const idx = [Math.round(l.x), Math.round(l.y), Math.round(l.z)];
    idx[axis] = this.pos[slot];
    for (let a = 0; a < 3; a++) idx[a] = THREE.MathUtils.clamp(idx[a], 0, this.shape[a] - 1);
    const full = this.full[slot];
    const [ra, ca] = axis === 0 ? [1, 2] : axis === 1 ? [0, 2] : [0, 1];  // row/col axes of the 2D slice
    // quality: 'exact' | 'quantized' (u1 / q2 codes, or rounded to f2 / f4) | 'decimated' (1/factor slice)
    // | 'lod' (mean of about factor x factor samples) | 'preview' | 'unavailable' (nothing there yet)
    const quantized = (dtype, label) => dtype === 'q2' || dtype === 'u2' || (dtype === 'u1' && !label);
    const values = this.layers.map((layer) => {
      const label = layer.encoding === 'label';
      const [r0, c0] = full.window ? [full.window[0][0], full.window[1][0]] : [0, 0];
      const r = Math.round((idx[ra] - r0) / full.factor), c = Math.round((idx[ca] - c0) / full.factor);
      const inWindow = r >= 0 && c >= 0 && r < full.rows + 1 && c < full.cols + 1;
      const fp = full.index === this.pos[slot] && this.materials[slot].uniforms.uUseFull.value && inWindow ? full.parts?.[layer.id] : null;
      let read = full.complete;
      if (fp && full.read) {
        const [whole, next, upto, by] = fp.read ?? full.read, [m, n] = by === 1 ? [r, c] : [c, r];
        read = m < whole || (m < next && n < upto);
      }
      // else what is drawn there until it is read: its decimated copy or the coarser slice before
      const base = !fp || read ? null : full.read ? fp.base : { quality: full.quality ?? 'decimated', factor: full.factor };
      if (fp && (read || base)) {
        const quality = full.factor > 1 ? 'decimated' : quantized(fp.dtype, label) || layer.rounded ? 'quantized' : 'exact';
        const at = Math.min(r, full.rows - 1) * full.cols + Math.min(c, full.cols - 1);
        return { name: layer.name, value: decodeValue(fp.array, at, fp.q, fp.dtype),
          quality: base?.quality ?? quality, factor: base?.factor ?? full.factor, label };
      }
      const pv = this.preview[layer.id];
      if (!pv) return { name: layer.name, value: NaN, quality: 'unavailable', label };
      const [, p1, p2] = this.pshape;
      if (!this.previewCovers({ origin: this.porigin, shape: this.pshape, stride: this.stride }, idx.map((v) => [v, v + 1]))) {
        return { name: layer.name, value: NaN, quality: 'unavailable', label };  // not drawn there
      }
      const q = idx.map((v, a) => THREE.MathUtils.clamp(Math.round((v - this.porigin[a]) / this.stride), 0, this.pshape[a] - 1));
      return { name: layer.name, value: decodeValue(pv.array, (q[0] * p1 + q[1]) * p2 + q[2], pv.q, pv.dtype),
        quality: 'preview', label };
    });
    // where the pointer is, not rounded: the readout shows it with one decimal
    const index = [l.x, l.y, l.z].map((v, a) => THREE.MathUtils.clamp(v, 0, this.shape[a] - 1));
    index[axis] = this.pos[slot];
    return { axis, id: this.sliceIds[slot], idx, index, values, moving: this._standing(slot) };
  }
}
