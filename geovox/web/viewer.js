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
  CLIP_DEFAULTS, EDL_FRAGMENT, MAX_CLIP, OIT_FRAGMENT, VERT, VOLUME_DEFAULTS, VOLUME_FRAGMENT, VOLUME_VERTEX, fragShader,
} from './shaders.js';
import { markPixels, oitReady } from './geometry.js';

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

// ------------------------------------------------------------ the viewer
export class GeovoxViewer {
  constructor(canvas, init, { onSliceSettle, onProbe, onPosChange, onRegionChange, keyboard = true, displayKeys = true } = {}) {
    this.canvas = canvas;
    this.shape = init.shape;
    this.pshape = [1, 1, 1];  // set by preview frames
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
    this.onSliceSettle = onSliceSettle ?? (() => {});
    this.onProbe = onProbe ?? (() => {});
    this.onPosChange = onPosChange ?? (() => {});  // any plane move (panel display)
    this.onRegionChange = onRegionChange;  // the clip box changed what is read (previews)
    this.onSliceMove = () => {};   // a plane moved by this viewer's own input (keys, drag)
    this.onModeChange = () => {};  // drag mode / selected axis changed
    this.displayKeys = displayKeys;  // false: d, z and f do nothing
    this.keyboard = keyboard;      // false: keys are left to the host page
    this.inputSource = 'pointer';  // 'keyboard' | 'pointer': the input being handled
    this.dragMode = this.view.drag_mode ?? false;
    this.axisScales = (init.view.axis_scales ?? [1, 1, 1]).slice();
    this.dirty = true;
    this.preview = [];                      // per layer: {array, dtype}
    this.full = this.sliceAxes.map(() => ({}));
    this.staging = this.sliceAxes.map(() => null);
    this.refineTimer = null;
    this.settleTimers = this.sliceAxes.map(() => null);
    // full-resolution dragging: the plane moves only when its full slice has arrived,
    // with one request per slice in flight (liveWait) toward the latest position (liveTarget)
    this.fullResDrag = this.view.full_res_drag ?? false;
    this.liveWait = this.sliceAxes.map(() => null);
    this.liveTarget = this.sliceAxes.map(() => null);
    this.selectedAxis = this.view.selected_axis ?? 2;
    this.selectedSlice = this.sliceAxes.indexOf(this.selectedAxis);

    const r = (this.renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: this.view.antialias ?? true }));
    r.setPixelRatio(window.devicePixelRatio);
    r.setClearColor(new THREE.Color(this.view.bg ?? '#ffffff'), 1);
    r.localClippingEnabled = true;
    this.clip = { ...CLIP_DEFAULTS };
    this.volumeRender = { ...VOLUME_DEFAULTS };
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
      if (this.dirty && !this.holdFrames) {  // held: the old picture stays until a batch has loaded
        const t0 = performance.now();
        this.render();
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
    const key = `${this.regionBox()}|${this._slicesInRegion()}`;
    if (this.regionKey === undefined) this.regionKey = key;  // the first clip: read from the start
    else if (this.layers.length && key !== this.regionKey) {
      this.regionKey = key;
      // slices whose window changed and the preview are read again once the region settles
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
    // translucent points, lines and meshes blend per pixel (sorted as whole objects only where
    // the browser cannot render to float targets)
    const translucent = this._oitSupported() ? this._translucent() : [];
    const edl = this._edlPoints();
    const volume = this._volumeMesh();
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
        if (volume) this._renderVolume(volume);
        if (translucent.length) this._renderBlended();
      } finally {
        this.renderer.autoClear = autoClear;
        this.renderer.setRenderTarget(null);
        this.camera.layers.set(0);
        for (const o of [...translucent, ...edl]) o.layers.set(0);
      }
    }
    this.axes?.draw();
    this.onRender?.();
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

  // patch: VOLUME_DEFAULTS fields
  setVolumeRender(patch) {
    Object.assign(this.volumeRender, patch);
    this.dirty = true;
  }

  // the layer rendered (null: the base); -1: it does not exist, so nothing is drawn
  _volumeLayer() {
    const name = this.volumeRender.layer;
    return name == null ? 0 : this.layers.findIndex((l) => l.name === name);
  }

  // The volume rendering box (layer 3, drawn in a pass of its own), if it is on; null else.
  _volumeMesh() {
    const o = this.volumeRender;
    const k = this._volumeLayer();
    if (!o.enabled || k < 0 || !this.layers.length || isPlaceholder(this.shared[`uPrev${k}`]?.value)) {
      if (this.volumeBox) this.volumeBox.visible = false;
      return null;
    }
    if (!this.volumeBox) {
      const material = new THREE.ShaderMaterial({
        glslVersion: THREE.GLSL3, vertexShader: VOLUME_VERTEX, fragmentShader: VOLUME_FRAGMENT,
        side: THREE.BackSide, transparent: true, depthTest: false, depthWrite: false,
        uniforms: {
          uVol: { value: null }, uMode: { value: 0 }, uHoles: { value: false }, uQ: { value: new THREE.Vector2() }, uClim: { value: new THREE.Vector2() },
          uRamp: { value: new THREE.Vector2() }, uLut: { value: null }, uShape: { value: new THREE.Vector3(...this.shape) },
          uPShape: this.shared.uPShape, uPOrigin: this.shared.uPOrigin, uStride: this.shared.uStride,
          uCam: { value: new THREE.Vector3() },
          uStep: { value: 1 }, uDensity: { value: 0.1 }, uSym: { value: false }, uInvert: { value: false },
          uDepth: { value: null }, uViewport: { value: new THREE.Vector2() }, uLocalToView: { value: new THREE.Matrix4() },
          uNear: { value: 1 }, uFar: { value: 100 },
          uClip: { value: Array.from({ length: MAX_CLIP }, () => new THREE.Vector4()) }, uClipCount: { value: 0 },
        },
      });
      const [nx, ny, nz] = this.shape;
      const geometry = new THREE.BoxGeometry(nx, ny, nz).translate((nx - 1) / 2, (ny - 1) / 2, (nz - 1) / 2);
      this.volumeBox = new THREE.Mesh(geometry, material);
      this.volumeBox.frustumCulled = false;
      this.volumeBox.layers.set(3);
      this.group.add(this.volumeBox);
    }
    this.volumeBox.visible = true;
    return this.volumeBox;
  }

  // Volume rendering over the canvas: the depth of what is drawn (layers 0, 2) first.
  _renderVolume(box) {
    const r = this.renderer, o = this.volumeRender;
    const k = this._volumeLayer();
    const target = this._target('volumeTarget', { type: THREE.UnsignedByteType, format: THREE.RGBAFormat });
    r.setRenderTarget(target);
    this._depthOf([0, 2], 0x000000, 0);
    r.setRenderTarget(null);
    const u = box.material.uniforms, s = this.shared;
    u.uVol.value = s[`uPrev${k}`].value;
    u.uMode.value = s[`uPrevMode${k}`].value;
    u.uHoles.value = s[`uPrevHoles${k}`].value;
    u.uQ.value.copy(s[`uQ${k}`].value);
    u.uClim.value.copy(s[`uClim${k}`].value);
    u.uLut.value = this.lutTex[k].find((t) => !isPlaceholder(t)) ?? this.lutTex[k][0];
    u.uRamp.value.set(...o.opacity);
    u.uSym.value = o.symmetric;
    u.uInvert.value = o.invert;
    u.uDensity.value = o.density;
    u.uStep.value = this.shared.uStride.value / o.steps;
    this.group.updateMatrixWorld();
    u.uCam.value.copy(this.group.worldToLocal(this.camera.position.clone()));
    u.uLocalToView.value.multiplyMatrices(this.camera.matrixWorldInverse, this.group.matrixWorld);
    u.uDepth.value = target.depthTexture;
    r.getDrawingBufferSize(u.uViewport.value);
    u.uNear.value = this.camera.near;
    u.uFar.value = this.camera.far;
    u.uClipCount.value = Math.min(this.clipLocal.length, MAX_CLIP);
    this.clipLocal.slice(0, MAX_CLIP).forEach((plane, i) => u.uClip.value[i].set(plane.normal.x, plane.normal.y, plane.normal.z, plane.constant));
    this.camera.layers.set(3);
    r.render(this.scene, this.camera);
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
      uLineWidth: { value: this.view.line_width ?? 1.5 },
      uLineColor: { value: new THREE.Color(this.view.line_color ?? '#ffffff') },
      uBg: { value: new THREE.Vector3(...new THREE.Color(this.view.bg ?? '#ffffff').convertLinearToSRGB().toArray()) },
    };
    this.layers.forEach((l, k) => this._layerUniforms(l, k));
    this.lutTex = this.layers.map(() => [PLACEHOLDER, PLACEHOLDER, PLACEHOLDER]);  // per slice axis
    this.lutData = this.layers.map(() => [null, null, null]);  // CPU copies, for the colorbar
    const frag = fragShader(this.layers, this.sliceAxes);
    this.materials = this.sliceAxes.map((_, slot) => this._sliceMaterial(slot, frag));
  }

  _layerUniforms(l, k) {
    Object.assign(this.shared, {
      [`uPrev${k}`]: { value: PLACEHOLDER_3D },
      [`uQ${k}`]: { value: new THREE.Vector2(l.qlo, l.qscale) },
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
      m.uniforms[`uFull${k}`] = { value: PLACEHOLDER };
      m.uniforms[`uFullMode${k}`] = { value: 0 };
      m.uniforms[`uFullHoles${k}`] = { value: false };
      m.uniforms[`uLut${k}`] = { value: this.lutTex[k][this.sliceAxes[slot]] };
      m.fragmentShader = shader;
      m.needsUpdate = true;
    });
    this._refetchSlices();
  }

  // The layer list changed in another way (a layer removed): layers are rebuilt in place,
  // keeping the camera and slices. Previews and colormaps arrive again.
  resetLayers(metas) {
    for (const k of this.layers.keys()) {
      const prev = this.shared[`uPrev${k}`]?.value;
      if (prev && !isPlaceholder(prev)) prev.dispose();
      for (const key of ['uPrev', 'uQ', 'uPrevMode', 'uPrevHoles', 'uClim', 'uAlpha', 'uExcpt', 'uVis']) delete this.shared[key + k];
    }
    for (const textures of this.lutTex) for (const t of new Set(textures)) if (t !== PLACEHOLDER) t.dispose();
    this.layers = metas.map((l) => ({ ...l }));
    this.layers.forEach((l, k) => this._layerUniforms(l, k));
    this.lutTex = this.layers.map(() => [PLACEHOLDER, PLACEHOLDER, PLACEHOLDER]);
    this.lutData = this.layers.map(() => [null, null, null]);
    this.preview = [];
    this.previewStaging = null;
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

  _refetchSlices() {
    this.sliceAxes.forEach((axis, slot) => {
      this.full[slot] = {};
      this.staging[slot] = null;
      this.materials[slot].uniforms.uUseFull.value = false;
      if (this.meshes[slot].visible) this.onSliceSettle(slot, this.pos[slot], this.sliceOpts(slot));
    });
    this.dirty = true;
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
      own[`uFull${k}`] = { value: PLACEHOLDER };
      own[`uFullMode${k}`] = { value: 0 };
      own[`uFullHoles${k}`] = { value: false };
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
    this.staging.push(null);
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
    if (visible) this.onSliceSettle(slot, index, this.sliceOpts(slot));
    this.dirty = true;
  }

  // A slice removed by the server: the planes after it move down one slot; the slice
  // materials are rebuilt and the slices fetched again.
  removeSlice(slot) {
    const mesh = this.meshes[slot];
    this.group.remove(mesh);
    mesh.geometry.dispose();
    clearTimeout(this.settleTimers[slot]);
    for (const list of [this.sliceAxes, this.pos, this.sliceIds, this.full, this.staging, this.settleTimers,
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
    if (this.selectedSlice >= slot) this._selectSlice(Math.max(0, this.sliceAxes.indexOf(this.selectedAxis)));
    this._refetchSlices();
  }

  refreshPlane(axis, index) {
    this.sliceAxes.forEach((currentAxis, slot) => {
      if (currentAxis !== axis || this.pos[slot] !== index) return;
      this.full[slot] = {};
      this.staging[slot] = null;
      this.materials[slot].uniforms.uUseFull.value = false;
      if (this.meshes[slot].visible) this.onSliceSettle(slot, index, this.sliceOpts(slot));
      this.dirty = true;
    });
  }

  // ------------------------------------------------------ data updates
  // preview frames: a whole volume (final, no z0) or slabs along axis 0 (z0, depth_total)
  setPreviewFrame(frame) {
    if (frame.z0 === undefined) {
      this.setPreview(frame);
      return true;
    }
    let st = this.previewStaging;
    if (!st || st.stride !== frame.stride) {
      const [, h, w] = frame.parts[0].shape;
      st = this.previewStaging = { stride: frame.stride, d: frame.depth_total, h, w, parts: {} };
      for (const p of frame.parts) {
        st.parts[p.layer] = { array: new p.array.constructor(st.d * h * w * channels(p.dtype)), dtype: p.dtype };
      }
    }
    for (const p of frame.parts) st.parts[p.layer].array.set(p.array, frame.z0 * st.h * st.w * channels(p.dtype));
    if (!frame.final) return false;
    this.previewStaging = null;
    this.setPreview({
      stride: st.stride,
      parts: Object.entries(st.parts).map(([layer, q]) => ({ layer: +layer, array: q.array, dtype: q.dtype, shape: [st.d, st.h, st.w] })),
    });
    return true;
  }

  // A block of new base-preview samples for one layer (refresh_layer on the server), put
  // into the preview being shown and the one being streamed. false: cannot be applied
  // (no preview yet, other wire dtype): the caller asks for a complete preview instead.
  applyPreviewPatch(frame) {
    const p = frame.parts[0];
    const cur = this.preview[frame.layer];
    if (!cur || cur.dtype !== p.dtype || String(frame.origin ?? [0, 0, 0]) !== String(this.porigin)) return false;
    const tex = this.shared[`uPrev${frame.layer}`].value;
    const targets = [{ arrays: [cur.array, tex.image.data], stride: this.stride, shape: this.pshape }];
    const st = this.previewStaging;
    const staged = st?.parts[frame.layer];
    if (staged && staged.dtype === p.dtype) targets.push({ arrays: [staged.array], stride: st.stride, shape: [st.d, st.h, st.w] });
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
    this.shared[`uPrevHoles${frame.layer}`].value ||= hasHoles(p);
    this.dirty = true;
    return true;
  }

  // slices crossing a changed box ([[start, stop]] x 3) fetch their data again
  refreshBox(box) {
    this.sliceAxes.forEach((axis, slot) => {
      const index = this.pos[slot];
      if (box[axis][0] <= index && index < box[axis][1]) this.refreshPlane(axis, index);
    });
  }

  setPreview(frame) {
    const [d, h, w] = frame.parts[0].shape;
    this.pshape = [d, h, w];
    this.stride = frame.stride;
    this.porigin = frame.origin ?? [0, 0, 0];
    this.shared.uPShape.value.set(d, h, w);
    this.shared.uPOrigin.value.set(...this.porigin);
    this.shared.uStride.value = frame.stride;
    for (const p of frame.parts) {
      const tex = configure(new THREE.Data3DTexture(textureValues(p), w, h, d), this._linear(p.layer, p.dtype), p.dtype);
      tex.type = dataType(p.dtype);
      tex.userData.dtype = p.dtype;
      const old = this.shared[`uPrev${p.layer}`].value;
      this.shared[`uPrev${p.layer}`].value = tex;
      if (!isPlaceholder(old)) old.dispose();
      this.shared[`uPrevMode${p.layer}`].value = textureMode(p.dtype);
      this.shared[`uPrevHoles${p.layer}`].value = hasHoles(p);
      this.preview[p.layer] = { array: p.array, dtype: p.dtype };
    }
    this.dirty = true;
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

  // slice frames: stage 'coarse' (one frame) or 'full' (row strips, last one final)
  setSliceFrame(f) {
    const { axis, index, slot = axis } = f;
    if (f.parts.length !== this.layers.length) return false;  // read before the layers changed
    const live = this.liveWait[slot]?.index === index;
    if (this.sliceAxes[slot] !== axis || (index !== this.pos[slot] && !live)) return false;
    if (f.stage === 'coarse') {
      if (index !== this.pos[slot]) return false;  // full-resolution drag waits for the final frame
      const cur = this.full[slot];
      if (cur.index === index && cur.factor <= f.factor && String(cur.window) === String(f.window ?? null)) return false; // already better
      this._applySlice(slot, index, f.factor, f.parts, f.window ?? null);
      return true;
    }
    let st = this.staging[slot];
    if (!st || st.req !== f.req) {
      const cols = f.parts[0].shape[1];
      st = this.staging[slot] = { req: f.req, rows: f.rows_total, cols, parts: {} };
      for (const p of f.parts) {
        st.parts[p.layer] = { array: new p.array.constructor(f.rows_total * cols * channels(p.dtype)), dtype: p.dtype };
      }
    }
    for (const p of f.parts) st.parts[p.layer].array.set(p.array, f.row0 * st.cols * channels(p.dtype));
    if (!f.final) return false;
    this.staging[slot] = null;
    const parts = Object.entries(st.parts).map(([layer, q]) => ({ layer: +layer, array: q.array, dtype: q.dtype, shape: [st.rows, st.cols] }));
    if (live) {
      this.liveWait[slot] = null;
      this._movePlane(slot, index, true);
    }
    this._applySlice(slot, index, f.factor, parts, f.window ?? null);
    if (live && this.liveTarget[slot] !== null && this.liveTarget[slot] !== index) {
      this._liveRequest(slot, this.liveTarget[slot]);
    }
    return true;
  }

  // window: [[r0, r1], [c0, c1]] of the plane these samples cover; null: all of it
  _applySlice(slot, index, factor, parts, window = null) {
    const mat = this.materials[slot];
    const [h, w] = parts[0].shape;
    const entry = { index, factor, cols: w, rows: h, window, f2: new Set(), parts: {} };
    for (const p of parts) {
      const key = `uFull${p.layer}`;
      let tex = mat.uniforms[key].value;
      if (tex === PLACEHOLDER || tex.image.width !== w || tex.image.height !== h || tex.userData.dtype !== p.dtype) {
        if (tex !== PLACEHOLDER) tex.dispose();
        tex = new THREE.DataTexture(textureValues(p), w, h);
        tex.type = dataType(p.dtype);
        tex.userData.dtype = p.dtype;
        configure(tex, this._linear(p.layer, p.dtype), p.dtype);
        mat.uniforms[key].value = tex;
      } else {
        tex.image.data = textureValues(p);
        tex.needsUpdate = true;
      }
      mat.uniforms[`uFullMode${p.layer}`].value = textureMode(p.dtype);
      mat.uniforms[`uFullHoles${p.layer}`].value = hasHoles(p);
      if (p.dtype === 'q2') entry.f2.add(p.layer);
      entry.parts[p.layer] = { array: p.array, dtype: p.dtype };
    }
    mat.uniforms.uFullF.value = factor;
    mat.uniforms.uFullN.value.set(w, h);
    mat.uniforms.uFullO.value.set(window ? window[1][0] : 0, window ? window[0][0] : 0);
    mat.uniforms.uUseFull.value = true;
    this.full[slot] = entry;
    this.dirty = true;
  }

  // ---------------------------------------- what to request for a slice
  // decimation so that ~1 data sample maps to >= 1 screen pixel (power of 2)
  _neededFactor(slot) {
    const mesh = this.meshes[slot];
    const pos = mesh.geometry.attributes.position;
    const corner = (i) => mesh.localToWorld(new THREE.Vector3().fromBufferAttribute(pos, i));
    const p0 = corner(0), p1 = corner(1), p2 = corner(2);
    const inFront = [p0, p1, p2].every((p) => p.clone().applyMatrix4(this.camera.matrixWorldInverse).z < 0);
    if (!inFront) return 1;
    const dpr = window.devicePixelRatio || 1;
    const s0 = this._toScreen(p0);
    const lb = this._toScreen(p1).distanceTo(s0) * dpr;  // along in-plane axis b
    const la = this._toScreen(p2).distanceTo(s0) * dpr;  // along in-plane axis a
    const [a, b] = otherAxes(this.sliceAxes[slot]);
    const ratio = Math.min(this.shape[a] / Math.max(la, 1), this.shape[b] / Math.max(lb, 1));
    return ratio < 2 ? 1 : Math.min(32, 2 ** Math.floor(Math.log2(ratio)));
  }

  // u8 layers whose quantization step is coarse relative to the current clim
  _f2Layers() {
    if (this.stops) return [];  // the precision is that of the file
    return this.layers.filter((l) => l.encoding === 'u8' && (l.clim[1] - l.clim[0]) < 127.5 * l.qscale).map((l) => l.id);
  }

  sliceOpts(slot) {
    return { factor: this._neededFactor(slot), f2: this._f2Layers(), window: this.sliceWindow(slot) };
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
    const whole = this.clip.enabled && !this.clip.slices && this.shared.uSliceVisible.value.some(Boolean);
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
    return this.meshes[slot].visible && !this.sliceOutside(slot) && (this._needsRequest(slot) || !!this.staging[slot]);
  }

  _needsRequest(slot) {
    const cur = this.full[slot];
    if (this.sliceOutside(slot)) return false;
    if (cur.index !== this.pos[slot]) return true;
    if (String(cur.window ?? null) !== String(this.sliceWindow(slot))) return true;
    if (cur.factor > this._neededFactor(slot)) return true;
    return this._f2Layers().some((id) => !cur.f2.has(id));
  }

  // re-check resolution/precision after zoom or clim changes
  scheduleRefine(delay = 250) {
    clearTimeout(this.refineTimer);
    this.refineTimer = setTimeout(() => {
      for (let slot = 0; slot < this.meshes.length; slot++) {
        if (this.meshes[slot].visible && this._needsRequest(slot)) {
          this.onSliceSettle(slot, this.pos[slot], this.sliceOpts(slot));
        }
      }
    }, delay);
  }

  _linear(layer, dtype) {
    // float32 textures are only filterable with OES_texture_float_linear
    return this.layers[layer].interp === 'linear' && (dataType(dtype) !== THREE.FloatType || this.floatLinear);
  }

  setInterp(layer, mode) {
    this.layers[layer].interp = mode;
    const texs = [this.shared[`uPrev${layer}`].value, ...this.materials.map((m) => m.uniforms[`uFull${layer}`].value)];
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
    if (layer === 0) this._updateSliceTransparency();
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
    if (on) this.scheduleRefine(0);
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
    if (live && (this.fullResDrag || this.stops) && this.meshes[slot].visible) {
      this._liveRequest(slot, index);
      return;
    }
    this.liveTarget[slot] = null;
    this.liveWait[slot] = null;
    if (this._movePlane(slot, index, notify)) this._scheduleSettle(slot, settleDelay);
  }

  // the nearest position a slice can stop at: any, or one of those in an exported page
  _stop(axis, index) {
    const stops = this.stops?.[axis];
    return stops ? stops.reduce((a, b) => (Math.abs(b - index) < Math.abs(a - index) ? b : a)) : index;
  }

  // the position `n` steps from where the slice is (or is moving to)
  _step(slot, n) {
    const axis = this.sliceAxes[slot], at = this.liveTarget[slot] ?? this.pos[slot], stops = this.stops?.[axis];
    return stops ? stops[THREE.MathUtils.clamp(stops.indexOf(this._stop(axis, at)) + n, 0, stops.length - 1)] : at + n;
  }

  _liveRequest(slot, index) {
    this.liveTarget[slot] = index;
    const wait = this.liveWait[slot];
    // a dropped request (superseded by another request of this slice) must not block forever
    if (wait && performance.now() - wait.t < 2000) return;
    if (index === this.pos[slot] && !this._needsRequest(slot)) {
      this.liveWait[slot] = null;
      return;
    }
    this.liveWait[slot] = { index, t: performance.now() };
    this.onSliceSettle(slot, index, this.sliceOpts(slot));
  }

  setFullResDrag(on) {
    this.fullResDrag = !!on;
    // finish a pending move with the regular path
    this.liveTarget.forEach((target, slot) => {
      if (target !== null && !this.fullResDrag) this.setPos(slot, target);
    });
  }

  _movePlane(slot, index, notify) {
    const axis = this.sliceAxes[slot];
    if (index === this.pos[slot]) return false;
    this.pos[slot] = index;
    this.staging[slot] = null;
    this.meshes[slot].position.setComponent(axis, index);
    this.materials[slot].uniforms.uIndex.value = index;
    this.materials[slot].uniforms.uUseFull.value = this.full[slot].index === index;
    this.shared.uSliceIdx.value[slot] = index;
    this.dirty = true;
    this.onPosChange(slot, index);
    if (notify) this.onSliceMove(slot, index);
    return true;
  }

  _scheduleSettle(slot, delay) {
    clearTimeout(this.settleTimers[slot]);
    this.settleTimers[slot] = setTimeout(() => {
      if (this.meshes[slot].visible && this._needsRequest(slot)) {
        this.onSliceSettle(slot, this.pos[slot], this.sliceOpts(slot));
      }
    }, delay);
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
    const count = position.count;
    const world = new THREE.Vector3();
    const screen = new Float32Array(count * 3);  // x, y, ndc z
    object.updateMatrixWorld();
    for (let i = 0; i < count; i++) {
      object.localToWorld(world.fromBufferAttribute(position, i)).project(this.camera);
      screen[3 * i] = (world.x + 1) / 2 * this.canvas.clientWidth;
      screen[3 * i + 1] = (1 - world.y) / 2 * this.canvas.clientHeight;
      screen[3 * i + 2] = world.z;
    }
    let best = null;
    for (let s = 0; s < segments.length / 2; s++) {
      const i = segments[2 * s], j = segments[2 * s + 1];
      const zi = screen[3 * i + 2], zj = screen[3 * j + 2];
      if (zi < -1 || zi > 1 || zj < -1 || zj > 1) continue;  // (partly) outside the depth range
      const ax = screen[3 * i], ay = screen[3 * i + 1], dx = screen[3 * j] - ax, dy = screen[3 * j + 1] - ay;
      const t = Math.min(1, Math.max(0, ((mouse.x - ax) * dx + (mouse.y - ay) * dy) / Math.max(dx * dx + dy * dy, 1e-12)));
      const off = Math.hypot(ax + t * dx - mouse.x, ay + t * dy - mouse.y);
      if (off > 2 && object.userData.units !== 'samples' && off > object.userData.width / 2 + 2) continue;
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
  //   left drag: rotate · right / middle / Shift+left drag: pan · wheel: zoom
  //   hold Ctrl (or toggle with d): hovered slice is highlighted, left drag moves it
  //   Space: reset · ←/→: select axis · ↑/↓: ±1 · PgUp/PgDn: ±10 · z/Z: z scale · f/F: fov
  _bindEvents() {
    const c = this.canvas;
    let drag = null;
    let ctrl = false;
    let last = null;  // last pointer event, to re-pick when Ctrl is pressed without moving
    const dragActive = () => ctrl || this.dragMode;
    const hover = () => {
      const hit = last && dragActive() ? this._pick(last) : null;
      this._setHighlight(hit ? hit.object.userData.slot : -1);
      c.style.cursor = drag?.mode === 'slice' ? 'grabbing' : hit ? 'grab' : 'default';
    };

    c.addEventListener('contextmenu', (e) => e.preventDefault());
    c.addEventListener('pointerdown', (ev) => {
      this.inputSource = 'pointer';
      if (ev.button === 0) {
        const rect = c.getBoundingClientRect();
        if (this.axes.click(ev.clientX - rect.left, ev.clientY - rect.top)) return;
      }
      c.setPointerCapture(ev.pointerId);
      ctrl = ev.ctrlKey;
      const start = { x: ev.clientX, y: ev.clientY, lx: ev.clientX, ly: ev.clientY };
      if (ev.button === 2 || ev.button === 1 || (ev.button === 0 && ev.shiftKey)) {
        drag = { mode: 'pan', ...start };
      } else if (ev.button === 0) {
        const hit = dragActive() ? this._pick(ev) : null;
        if (hit) {
          const { axis, slot } = hit.object.userData;
          this._selectSlice(slot);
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
      ctrl = ev.ctrlKey;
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
      if (ev.type === 'pointerup' && ev.button === 0 && drag?.mode === 'rotate'
          && Math.hypot(ev.clientX - drag.x, ev.clientY - drag.y) < 4) {
        const rect = c.getBoundingClientRect();
        this.onSelect?.((ev.clientX - rect.left) / rect.width, (ev.clientY - rect.top) / rect.height,
          { alt: ev.altKey, shift: ev.shiftKey, ctrl: ev.ctrlKey, meta: ev.metaKey });
      }
      if (drag?.mode === 'slice') this._scheduleSettle(drag.slot, 0);
      else if (drag) this.scheduleRefine();
      drag = null;
      if (c.hasPointerCapture(ev.pointerId)) c.releasePointerCapture(ev.pointerId);
      hover();
    };
    c.addEventListener('pointerup', end);
    c.addEventListener('pointercancel', end);
    c.addEventListener('pointerleave', () => {
      if (!drag) this._setHighlight(-1);
    });
    c.addEventListener('wheel', (ev) => {
      ev.preventDefault();  // also blocks Ctrl+wheel page zoom
      this.inputSource = 'pointer';
      this.controls.zoom(Math.exp(ev.deltaY * 0.001));
      this.dirty = true;
      this.scheduleRefine();
    }, { passive: false });

    window.addEventListener('blur', () => {
      ctrl = false;
      hover();
    });
    window.addEventListener('keyup', (ev) => {
      if (ev.key === 'Control') {
        ctrl = false;
        if (drag?.mode !== 'slice') hover();
      }
    });
    window.addEventListener('keydown', (ev) => {
      if (!this.keyboard) return;
      if (ev.target instanceof HTMLInputElement || ev.target instanceof HTMLSelectElement) return;
      this.inputSource = 'keyboard';
      if (ev.key === 'Control') {
        ctrl = true;
        hover();
        return;
      }
      if (ev.ctrlKey || ev.altKey || ev.metaKey) return;  // keep browser shortcuts
      if (!this.displayKeys && 'dzZfF'.includes(ev.key)) return;
      const a = this.selectedSlice;
      const n = this.meshes.length;
      const steps = { ArrowUp: 1, ArrowDown: -1, PageUp: 10, PageDown: -10 };
      if (!n && (ev.key in steps || ev.key === 'd' || ev.key === 'ArrowLeft' || ev.key === 'ArrowRight')) return;  // no slices
      if (ev.key in steps) this.setPos(a, this._step(a, steps[ev.key]), 120, true, true);
      else if (ev.key === 'ArrowLeft') this._selectSlice((a + n - 1) % n);
      else if (ev.key === 'ArrowRight') this._selectSlice((a + 1) % n);
      else if (ev.key === ' ') this.resetView();
      else if (ev.key === 'd') {
        this.dragMode = !this.dragMode;
        hover();
        this.onModeChange();
      } else if (ev.key === 'z' || ev.key === 'Z') {
        // stretch |z| by 0.2, keeping its sign (negative: the axis points the other way)
        const s = this.axisScales.slice();
        s[2] = Math.sign(s[2]) * Math.max(0.2, Math.abs(s[2]) + (ev.key === 'z' ? 0.2 : -0.2));
        this.setAxisScales(s);
      } else if (ev.key === 'f' || ev.key === 'F') {
        this.controls.fov = THREE.MathUtils.clamp(this.controls.fov + (ev.key === 'f' ? 5 : -5), 5, 120);
        this.controls.update();
        this.scheduleRefine();
      } else return;
      ev.preventDefault();
      this.dirty = true;
    });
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

  _selectAxis(axis) {
    this._selectSlice(this.sliceAxes.indexOf(axis));
  }

  _selectSlice(slot) {
    this.selectedSlice = slot;
    this.selectedAxis = this.sliceAxes[slot];
    this.onModeChange();
  }

  // back to the first camera (Space)
  resetView() {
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
    // quality: 'exact' | 'quantized' (u1 / q2 codes, or rounded to f2 / f4) | 'decimated' (1/factor slice) | 'preview'
    const quantized = (dtype, label) => dtype === 'q2' || dtype === 'u2' || (dtype === 'u1' && !label);
    const values = this.layers.map((layer) => {
      const label = layer.encoding === 'label';
      const [r0, c0] = full.window ? [full.window[0][0], full.window[1][0]] : [0, 0];
      const r = Math.round((idx[ra] - r0) / full.factor), c = Math.round((idx[ca] - c0) / full.factor);
      const inWindow = r >= 0 && c >= 0 && r < full.rows + 1 && c < full.cols + 1;
      const fp = full.index === this.pos[slot] && inWindow ? full.parts?.[layer.id] : null;
      if (fp) {
        const quality = full.factor > 1 ? 'decimated' : quantized(fp.dtype, label) || layer.rounded ? 'quantized' : 'exact';
        const at = Math.min(r, full.rows - 1) * full.cols + Math.min(c, full.cols - 1);
        return { name: layer.name, value: decodeValue(fp.array, at, layer, fp.dtype),
          quality, factor: full.factor, label };
      }
      const pv = this.preview[layer.id];
      if (!pv) return { name: layer.name, value: NaN, quality: 'preview', label };
      const [, p1, p2] = this.pshape;
      const q = idx.map((v, a) => THREE.MathUtils.clamp(Math.round((v - this.porigin[a]) / this.stride), 0, this.pshape[a] - 1));
      return { name: layer.name, value: decodeValue(pv.array, (q[0] * p1 + q[1]) * p2 + q[2], layer, pv.dtype),
        quality: 'preview', label };
    });
    return { axis, id: this.sliceIds[slot], idx, values };
  }
}
