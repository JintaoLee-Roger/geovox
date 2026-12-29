// Axes of the volume view: ticks and numbers on three outer box edges, axis names, a
// position badge on each slice, slice outlines, the box frame, a grid on the back faces
// and an orientation widget. Lines that belong to the volume (frame, grid, outlines) are
// 3D lines; all text is drawn on a 2D canvas over the WebGL canvas at the device pixel
// ratio, so it stays sharp; a capture draws it again at the capture resolution.
import * as THREE from './vendor/three.module.js';

export const AXES_DEFAULTS = {
  visible: false, labels: 'coordinate', ticks: true, titles: true, badges: false,
  outlines: false, frame: false, grid: true, gizmo: true, font_size: 12, decimals: 0, north: null,
};

const FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';
const THEMES = {
  light: {
    text: '#24292f', tick: '#57606a', line: '#6e7781', box: '#24292f', frameAlpha: 0.16, gridAlpha: 0.1,
    axis: ['#E5532D', '#0E9F7E', '#6E56CF'], badgeText: '#ffffff', disc: 0.05,
  },
  dark: {
    text: '#e6e9ef', tick: '#a7b0bd', line: '#8b95a3', box: '#e6e9ef', frameAlpha: 0.18, gridAlpha: 0.11,
    axis: ['#FF7A50', '#2EC4A0', '#9B87F5'], badgeText: '#0f1115', disc: 0.07,
  },
};
const SHORT = { inline: 'IL', iline: 'IL', il: 'IL', crossline: 'XL', xline: 'XL', xl: 'XL',
  time: 'T', twt: 'T', depth: 'Z', z: 'Z' };
const GIZMO = { size: 96, margin: 16, radius: 33 };
const NORTH = { size: 64, radius: 22 };

const shortName = (name) => SHORT[name.toLowerCase()] ?? (name.length <= 3 ? name.toUpperCase() : name[0].toUpperCase());
const hasUnit = (unit) => unit && unit !== 'sample';

// decimals needed to print multiples of x exactly (0.004 -> 3, 2.5 -> 1)
function decimals(x) {
  x = Math.abs(x);
  for (let d = 0; d < 7; d++) {
    const s = x * 10 ** d;
    if (Math.abs(s - Math.round(s)) < 1e-6 * Math.max(1, s)) return d;
  }
  return 6;
}

function niceStep(x, integer) {
  const e = 10 ** Math.floor(Math.log10(x));
  for (const m of integer ? [1, 2, 5, 10] : [1, 2, 2.5, 5, 10]) if (m * e >= x * (1 - 1e-9)) return Math.max(m * e, integer ? 1 : 0);
  return 10 * e;
}

function overlaps(r, list) {
  return list.some((q) => r.x < q.x + q.w && q.x < r.x + r.w && r.y < q.y + q.h && q.y < r.y + r.h);
}

function luminance(color) {
  const c = color.clone().convertLinearToSRGB();
  return 0.2126 * c.r + 0.7152 * c.g + 0.0722 * c.b;
}

/** Whether the viewer's background is dark: text and lines over it are then light. */
export function darkBackground(viewer) {
  if (viewer.darkText) return false;  // an image for a light page, whatever this one shows
  return luminance(viewer.renderer.getClearColor(new THREE.Color())) <= 0.5;
}

export class Axes {
  // viewer: the GeovoxViewer; options: AXES_DEFAULTS fields; coordinates: [{name, unit,
  // origin, step}] per axis; offsets: source index of sample 0 per axis
  constructor(viewer, options, coordinates, offsets) {
    this.viewer = viewer;
    this.options = { ...AXES_DEFAULTS, ...(options ?? {}) };
    this.coordinates = coordinates;
    this.offsets = offsets;
    this.gizmoHits = [];
    this.layout = null;
    this.gridKey = '';
    this.frameKey = '';
    const canvas = (this.canvas = document.createElement('canvas'));
    canvas.className = 'geovox-axes';
    Object.assign(canvas.style, { position: 'absolute', pointerEvents: 'none', left: '0', top: '0' });
    viewer.canvas.after(canvas);
    this.root = new THREE.Group();
    this.root.renderOrder = -1;
    viewer.group.add(this.root);
    this.frameMaterial = new THREE.LineBasicMaterial({ transparent: true, depthWrite: false });
    this.gridMaterial = new THREE.LineBasicMaterial({ transparent: true, depthWrite: false });
    this.outlineMaterials = [0, 1, 2].map(() => new THREE.LineBasicMaterial());
    this.frame = null;
    this.grid = null;
  }

  set(patch) {
    Object.assign(this.options, patch);
    this.viewer.dirty = true;
  }

  state() {
    return { ...this.options };
  }

  resize() {
    const v = this.viewer.canvas, dpr = window.devicePixelRatio || 1;
    Object.assign(this.canvas.style, {
      left: `${v.offsetLeft}px`, top: `${v.offsetTop}px`, width: `${v.clientWidth}px`, height: `${v.clientHeight}px`,
    });
    this.canvas.width = Math.max(1, Math.round(v.clientWidth * dpr));
    this.canvas.height = Math.max(1, Math.round(v.clientHeight * dpr));
  }

  theme() {
    const bg = this.viewer.renderer.getClearColor(new THREE.Color());
    return { ...(darkBackground(this.viewer) ? THEMES.dark : THEMES.light), halo: '#' + bg.getHexString() };
  }

  // per axis: value of sample index i is base + delta * i
  // least: decimals its numbers have at least
  scale(axis) {
    const c = this.coordinates[axis];
    if (this.options.labels === 'index') {
      return { base: this.offsets[axis], delta: 1, unit: '', integer: Number.isInteger(this.offsets[axis]), name: c.name, least: 0 };
    }
    const integer = Number.isInteger(c.origin) && Number.isInteger(c.step);
    return { base: c.origin, delta: c.step, unit: hasUnit(c.unit) ? c.unit : '', integer, name: c.name, least: c.unit === 'sample' ? 0 : this.options.decimals };
  }

  // ------------------------------------------------------------ 3D parts (before render)
  update() {
    const o = this.options, v = this.viewer, theme = this.theme();
    this.root.visible = o.visible;
    for (const { mesh } of v.slices) this._outline(mesh, o.visible && o.outlines, theme);
    if (!o.visible) {
      this.layout = null;
      return;
    }
    v.camera.updateMatrixWorld();
    v.group.updateMatrixWorld();
    const W = v.canvas.clientWidth, H = v.canvas.clientHeight;
    this.layout = W && H ? this._layout(W, H) : null;

    const frameKey = `${v.shownBox()}`;
    if (frameKey !== this.frameKey) {
      this.frameKey = frameKey;
      if (this.frame) this.root.remove(this.frame), this.frame.geometry.dispose();
      this.frame = new THREE.LineSegments(this._boxEdges(), this.frameMaterial);
      this.root.add(this.frame);
    }
    this.frame.visible = o.frame;
    this.frameMaterial.color.set(theme.box);
    this.frameMaterial.opacity = theme.frameAlpha;

    const back = [];
    for (let a = 0; a < 3; a++) for (const side of [0, 1]) if (!this._front(a, side)) back.push([a, side]);
    const steps = this.layout?.steps ?? [];
    const gridKey = o.grid ? `${v.shownBox()}|${o.labels}|${back}|${steps}` : '';
    if (gridKey !== this.gridKey) {
      this.gridKey = gridKey;
      if (this.grid) this.root.remove(this.grid), this.grid.geometry.dispose(), (this.grid = null);
      if (o.grid) {
        this.grid = new THREE.LineSegments(this._gridLines(back, steps), this.gridMaterial);
        this.root.add(this.grid);
      }
    }
    this.gridMaterial.color.set(theme.box);
    this.gridMaterial.opacity = theme.gridAlpha;
  }

  _outline(mesh, show, theme) {
    let line = mesh.userData.outline;
    if (!show) {
      if (line) line.visible = false;
      return;
    }
    if (!line || line.userData.geometry !== mesh.geometry) {
      if (line) mesh.remove(line), line.geometry.dispose();
      const p = mesh.geometry.attributes.position;
      const corner = (i) => new THREE.Vector3().fromBufferAttribute(p, i);
      line = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints([0, 1, 3, 2].map(corner)),
        this.outlineMaterials[mesh.userData.axis]);
      line.userData.geometry = mesh.geometry;
      line.raycast = () => {};
      mesh.add(line);
      mesh.userData.outline = line;
    }
    line.visible = true;
    line.material = this.outlineMaterials[mesh.userData.axis];
    line.material.color.set(theme.axis[mesh.userData.axis]);
  }

  // the box drawn: the region (clip box) when the clip is on, else the volume
  _bounds() {
    const box = this.viewer.shownBox();
    return { lo: box.map(([lo]) => lo - 0.5), hi: box.map(([, hi]) => hi - 0.5) };
  }

  _boxEdges() {
    const { lo, hi } = this._bounds();
    const points = [];
    for (let a = 0; a < 3; a++) {
      const [b, c] = [0, 1, 2].filter((x) => x !== a);
      for (const vb of [lo[b], hi[b]]) for (const vc of [lo[c], hi[c]]) {
        const p0 = new THREE.Vector3(), p1 = new THREE.Vector3();
        p0.setComponent(a, lo[a]).setComponent(b, vb).setComponent(c, vc);
        p1.setComponent(a, hi[a]).setComponent(b, vb).setComponent(c, vc);
        points.push(p0, p1);
      }
    }
    return new THREE.BufferGeometry().setFromPoints(points);
  }

  // grid on the back faces, at the tick values of the two axes of each face
  _gridLines(back, steps) {
    const { lo, hi } = this._bounds();
    const points = [];
    for (const [a, side] of back) {
      const at = side ? hi[a] : lo[a];
      for (const u of [0, 1, 2].filter((x) => x !== a)) {
        const w = 3 - a - u;
        if (!steps[u]) continue;
        for (const i of this._tickIndices(u, steps[u])) {
          const p0 = new THREE.Vector3(), p1 = new THREE.Vector3();
          p0.setComponent(a, at).setComponent(u, i).setComponent(w, lo[w]);
          p1.setComponent(a, at).setComponent(u, i).setComponent(w, hi[w]);
          points.push(p0, p1);
        }
      }
    }
    return new THREE.BufferGeometry().setFromPoints(points);
  }

  // sample indices (fractional) of the tick values of axis a
  _tickIndices(a, step) {
    const { base, delta } = this.scale(a);
    const [first, stop] = this.viewer.shownBox()[a];
    const edge = this.viewer.layers.length ? 0 : 0.5;  // without samples: to the faces of the box
    const v0 = base + delta * (first - edge), v1 = base + delta * (stop - 1 + edge);
    const lo = Math.min(v0, v1), hi = Math.max(v0, v1);
    const out = [];
    for (let k = Math.ceil(lo / step - 1e-9); k * step <= hi + 1e-9 * Math.abs(step); k++) {
      out.push({ value: k * step, index: (k * step - base) / delta });
    }
    return out.map((t) => t.index);
  }

  // is the box face (axis a, side lo/hi) facing the camera
  _front(a, side) {
    const v = this.viewer;
    const eye = v.group.worldToLocal(v.camera.position.clone());
    const { lo, hi } = this._bounds();
    return side ? eye.getComponent(a) > hi[a] : eye.getComponent(a) < lo[a];
  }

  _project(local, W, H) {
    const p = this.viewer.group.localToWorld(local.clone()).project(this.viewer.camera);
    return { x: (p.x + 1) / 2 * W, y: (1 - p.y) / 2 * H, z: p.z };
  }

  // the edge of each axis that carries its ticks, and the tick step
  _layout(W, H) {
    const { lo, hi } = this._bounds();
    const ctx = this.canvas.getContext('2d');
    const center = this._project(new THREE.Vector3(...lo.map((l, i) => (l + hi[i]) / 2)), W, H);
    const edges = [null, null, null], steps = [null, null, null];
    ctx.font = `400 ${this.options.font_size - 1}px ${FONT}`;
    for (let a = 0; a < 3; a++) {
      const [b, c] = [0, 1, 2].filter((x) => x !== a);
      const candidates = [];
      for (const sb of [0, 1]) for (const sc of [0, 1]) {
        if (this._front(b, sb) === this._front(c, sc)) continue;  // not on the silhouette
        const p0 = new THREE.Vector3(), p1 = new THREE.Vector3();
        p0.setComponent(a, lo[a]).setComponent(b, sb ? hi[b] : lo[b]).setComponent(c, sc ? hi[c] : lo[c]);
        p1.copy(p0).setComponent(a, hi[a]);
        const s0 = this._project(p0, W, H), s1 = this._project(p1, W, H);
        if (s0.z > 1 || s1.z > 1 || s0.z < -1 || s1.z < -1) continue;  // behind the camera
        candidates.push({ p0, p1, s0, s1 });
      }
      if (!candidates.length) continue;
      // the vertical axis (z) on the leftmost edge, the horizontal ones on the lowest
      const key = (q) => (a === 2 ? -(q.s0.x + q.s1.x) : q.s0.y + q.s1.y);
      const best = candidates.reduce((x, y) => (key(y) > key(x) ? y : x));
      const dx = best.s1.x - best.s0.x, dy = best.s1.y - best.s0.y, L = Math.hypot(dx, dy);
      if (L < 40) continue;  // seen end-on
      const ux = dx / L, uy = dy / L;
      let nx = -uy, ny = ux;
      const mx = (best.s0.x + best.s1.x) / 2, my = (best.s0.y + best.s1.y) / 2;
      if (nx * (mx - center.x) + ny * (my - center.y) < 0) { nx = -nx; ny = -ny; }
      const { base, delta, integer, least } = this.scale(a);
      const [first, stop] = this.viewer.shownBox()[a];
      const n = stop - first;
      const sample = (base + delta * (stop - 1)).toFixed(Math.max(Math.min(decimals(delta), 3), least));
      const spacing = Math.abs(ux) > Math.abs(uy) ? ctx.measureText(sample).width + 24 : this.options.font_size * 3;
      const perValue = L / (n * Math.abs(delta));
      steps[a] = niceStep(spacing / perValue, integer);
      edges[a] = { ...best, ux, uy, nx, ny, L };
    }
    return { edges, steps, center };
  }

  // ------------------------------------------------------------ 2D parts
  draw() {
    const ctx = this.canvas.getContext('2d');
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    const W = this.viewer.canvas.clientWidth, H = this.viewer.canvas.clientHeight;
    if (!this.options.visible || !this.layout) this.gizmoHits = [];
    else this.drawTo(ctx, W, H, this.canvas.width / W);
    if (W && H) this.drawLabels(ctx, W, H, this.canvas.width / W);
  }

  // labels of points and lines (show_labels), with or without the axes: above the scene,
  // a label that would overlap one already drawn is left out
  drawLabels(ctx, W, H, s, { transparent = false, origin = { x: 0, y: 0 } } = {}) {
    const objects = (this.viewer.geometryGroup?.children ?? []).filter((o) =>
      o.visible && o.userData.showLabels && o.userData.labels?.length);
    if (!objects.length) return;
    const theme = this.theme(), fs = this.options.font_size, camera = this.viewer.camera;
    ctx.save();
    ctx.setTransform(s, 0, 0, s, -origin.x * s, -origin.y * s);
    ctx.font = `600 ${fs}px ${FONT}`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'bottom';
    ctx.lineJoin = 'round';
    const placed = [], p = new THREE.Vector3();
    for (const object of objects) {
      const { labels, labelAnchors, drawn, clip } = object.userData, position = object.geometry.attributes.position;
      labels.forEach((text, i) => {
        object.localToWorld(p.fromBufferAttribute(position, labelAnchors[i]));
        if (clip !== false && this.viewer.clipped(p)) return;
        if (object.isPoints && drawn && !drawn([[labelAnchors[i], 1]])) return;  // left out by the filter
        p.project(camera);
        if (p.z < -1 || p.z > 1) return;
        const x = (p.x + 1) / 2 * W, y = (1 - p.y) / 2 * H - 5;
        const w = ctx.measureText(text).width;
        const r = { x: x - w / 2 - 2, y: y - fs - 2, w: w + 4, h: fs + 4 };
        if (r.x + r.w < 0 || r.x > W || r.y + r.h < 0 || r.y > H || overlaps(r, placed)) return;
        placed.push(r);
        if (!transparent) {
          ctx.strokeStyle = theme.halo;
          ctx.lineWidth = 3;
          ctx.strokeText(text, x, y);
        }
        ctx.fillStyle = theme.text;
        ctx.fillText(text, x, y);
      });
    }
    ctx.restore();
  }

  // The grid on the back faces, drawn below a picture of the scene (on the page it is part of the
  // 3D scene). Behind everything in the box, so nothing has to be hidden from it.
  drawGrid(ctx, W, H, s, { origin = { x: 0, y: 0 } } = {}) {
    if (!this.options.visible || !this.grid?.visible) return;
    const { camera, group } = this.viewer, position = this.grid.geometry.attributes.position;
    const near = -1.001 * camera.near;
    const ends = [new THREE.Vector3(), new THREE.Vector3()];
    ctx.save();
    ctx.setTransform(s, 0, 0, s, -origin.x * s, -origin.y * s);
    ctx.strokeStyle = '#' + this.gridMaterial.color.getHexString();
    ctx.globalAlpha = this.gridMaterial.opacity;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let i = 0; i < position.count; i += 2) {
      ends.forEach((p, j) => group.localToWorld(p.fromBufferAttribute(position, i + j)).applyMatrix4(camera.matrixWorldInverse));
      const [p, q] = ends;
      if (p.z > near && q.z > near) continue;  // behind the camera
      if (p.z > near) p.lerp(q, (near - p.z) / (q.z - p.z));
      else if (q.z > near) q.lerp(p, (near - q.z) / (p.z - q.z));
      ends.forEach((v, j) => {
        v.applyMatrix4(camera.projectionMatrix);
        ctx[j ? 'lineTo' : 'moveTo']((v.x + 1) / 2 * W, (1 - v.y) / 2 * H);
      });
    }
    ctx.stroke();
    ctx.restore();
  }

  // draw the text layer on ctx at s device pixels per CSS pixel (a capture: its own scale);
  // transparent: no background to outline the text with; gizmo false: leave out the
  // orientation widget, whatever the option says; origin: the point of the view (CSS px) at the
  // top left of ctx, for a picture of a part of it
  drawTo(ctx, W, H, s, { transparent = false, gizmo: withGizmo = true, origin = { x: 0, y: 0 } } = {}) {
    const o = { ...this.options, gizmo: this.options.gizmo && withGizmo }, theme = this.theme(), layout = this.layout;
    if (!o.visible || !layout) return;
    const px = (v) => Math.round(v * s) / s;
    const fs = o.font_size;
    const halo = (text, x, y, color) => {
      ctx.fillStyle = color;
      if (transparent) return ctx.fillText(text, x, y);
      ctx.lineJoin = 'round';
      ctx.strokeStyle = theme.halo;
      ctx.lineWidth = 3;
      ctx.strokeText(text, x, y);
      ctx.fillStyle = color;
      ctx.fillText(text, x, y);
    };
    const textRect = (text, x, y) => {
      const m = ctx.measureText(text);
      const w = m.width, h = m.actualBoundingBoxAscent + m.actualBoundingBoxDescent;
      const ax = ctx.textAlign === 'left' ? 0 : ctx.textAlign === 'right' ? -w : -w / 2;
      const ay = ctx.textBaseline === 'top' ? 0 : ctx.textBaseline === 'bottom' ? -h : -h / 2;
      return { x: x + ax - 3, y: y + ay - 3, w: w + 6, h: h + 6 };
    };
    ctx.save();
    ctx.setTransform(s, 0, 0, s, -origin.x * s, -origin.y * s);
    const occupied = [];
    const grow = Math.max(1, fs / 12);  // the widgets grow with the text in them
    const gsize = GIZMO.size * grow, nsize = NORTH.size * grow;
    const gizmo = { x: GIZMO.margin, y: H - GIZMO.margin - gsize, w: gsize, h: gsize };
    if (o.gizmo) occupied.push(gizmo);
    const north = { x: GIZMO.margin + (o.gizmo ? gsize + 4 : 0), y: H - GIZMO.margin - nsize, w: nsize, h: nsize };
    if (o.north != null) occupied.push(north);

    // bands along the tick edges: slice badges keep off them
    const reserved = [];
    if (o.ticks) {
      for (const q of layout.edges) {
        if (!q) continue;
        for (let f = 0.04; f <= 0.96; f += 0.08) {
          const x = q.s0.x + (q.s1.x - q.s0.x) * f + q.nx * 22, y = q.s0.y + (q.s1.y - q.s0.y) * f + q.ny * 22;
          reserved.push({ x: x - 22, y: y - 14, w: 44, h: 28 });
        }
      }
    }

    if (o.badges) this._badges(ctx, W, H, theme, px, occupied, reserved);

    if (o.ticks) {
      for (let a = 0; a < 3; a++) {
        const q = layout.edges[a];
        if (!q) continue;
        const step = layout.steps[a];
        const { base, delta, unit, name, least } = this.scale(a);
        const dec = Math.max(decimals(step), least);
        ctx.font = `400 ${fs - 1}px ${FONT}`;
        ctx.strokeStyle = theme.line;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(px(q.s0.x), px(q.s0.y));
        ctx.lineTo(px(q.s1.x), px(q.s1.y));
        ctx.stroke();
        ctx.textAlign = q.nx > 0.45 ? 'left' : q.nx < -0.45 ? 'right' : 'center';
        ctx.textBaseline = q.ny > 0.45 ? 'top' : q.ny < -0.45 ? 'bottom' : 'middle';
        let extent = 0;
        for (const index of this._tickIndices(a, step)) {
          const p = this._project(q.p0.clone().setComponent(a, index), W, H);
          const x0 = px(p.x), y0 = px(p.y);
          ctx.strokeStyle = theme.line;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(x0, y0);
          ctx.lineTo(x0 + q.nx * 5, y0 + q.ny * 5);
          ctx.stroke();
          const value = base + delta * index;
          const text = (Math.abs(value) < step * 1e-6 ? 0 : value).toFixed(dec);
          const lx = px(p.x + q.nx * 9), ly = px(p.y + q.ny * 9);
          const r = textRect(text, lx, ly);
          if (overlaps(r, occupied)) continue;
          halo(text, lx, ly, theme.tick);
          occupied.push(r);
          extent = Math.max(extent, Math.abs(q.nx) * r.w + Math.abs(q.ny) * r.h);
        }
        if (!o.titles) continue;
        let angle = Math.atan2(q.uy, q.ux);
        if (angle > Math.PI / 2) angle -= Math.PI;
        if (angle < -Math.PI / 2) angle += Math.PI;
        const mid = { x: (q.s0.x + q.s1.x) / 2, y: (q.s0.y + q.s1.y) / 2 };
        const off = 9 + extent + 8;
        ctx.save();
        ctx.translate(px(mid.x + q.nx * off), px(mid.y + q.ny * off));
        ctx.rotate(angle);
        ctx.font = `600 ${fs}px ${FONT}`;
        ctx.textAlign = 'center';
        ctx.textBaseline = -Math.sin(angle) * q.nx + Math.cos(angle) * q.ny >= 0 ? 'top' : 'bottom';
        const label = name === name.toLowerCase() ? name[0].toUpperCase() + name.slice(1) : name;
        const title = o.labels === 'index' ? `${label} (index)` : unit ? `${label} (${unit})` : label;
        halo(title, 0, 0, theme.axis[a]);
        ctx.restore();
      }
    }

    const widget = (box, size, draw) => {
      ctx.save();
      ctx.translate(box.x, box.y);
      ctx.scale(grow, grow);
      draw({ x: 0, y: 0, w: size, h: size }, fs / grow);
      ctx.restore();
    };
    this.gizmoHits = [];
    if (o.gizmo) {
      widget(gizmo, GIZMO.size, (box, size) => this._gizmo(ctx, box, theme, size));
      this.gizmoHits = this.gizmoHits.map((h) => ({ ...h, x: gizmo.x + h.x * grow, y: gizmo.y + h.y * grow, r: h.r * grow }));
    }
    if (o.north != null) widget(north, NORTH.size, (box, size) => this._north(ctx, box, theme, size, o.north));
    ctx.restore();
  }

  _badges(ctx, W, H, theme, px, occupied, reserved) {
    const v = this.viewer, fs = this.options.font_size, c = this.layout.center;
    ctx.font = `600 ${fs}px ${FONT}`;
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'center';
    const clipped = v.clip.enabled && v.clip.slices;  // slices cut to the region box
    const { lo, hi } = this._bounds();
    v.slices.forEach(({ axis, index, visible, mesh }, slot) => {
      if (!visible || (clipped && v.sliceOutside(slot))) return;
      const p = mesh.geometry.attributes.position;
      const corners = [0, 1, 3, 2].map((i) => {
        const local = new THREE.Vector3().fromBufferAttribute(p, i).setComponent(axis, index);
        if (clipped) for (let a = 0; a < 3; a++) if (a !== axis) local.setComponent(a, THREE.MathUtils.clamp(local.getComponent(a), lo[a], hi[a]));
        return this._project(local, W, H);
      });
      if (corners.some((q) => q.z > 1 || q.z < -1)) return;
      let candidates;
      if (axis === 2) {  // horizontal slice: edge midpoints, rightmost first, badge to the right
        candidates = corners.map((q, i) => ({ x: (q.x + corners[(i + 1) % 4].x) / 2, y: (q.y + corners[(i + 1) % 4].y) / 2 }))
          .sort((m, n) => n.x - m.x).map((m) => ({ a: m, dir: { x: 1, y: 0 } }));
      } else {  // vertical slice: on its top edge, the outer end first, badge above
        const top = [0, 1, 2, 3].filter((i) => {
          const local = new THREE.Vector3().fromBufferAttribute(p, [0, 1, 3, 2][i]);
          return local.getComponent(2) < 0;
        }).map((i) => corners[i]);
        const [p0, p1] = top.length === 2 ? top : [corners[0], corners[1]];
        const along = [0.92, 0.08, 0.5, 0.75, 0.25].map((f) => ({ x: p0.x + (p1.x - p0.x) * f, y: p0.y + (p1.y - p0.y) * f }));
        const far = (q) => -Math.hypot(q.x - c.x, q.y - c.y);
        candidates = [...along.slice(0, 2).sort((m, n) => far(m) - far(n)), ...along.slice(2)]
          .map((m) => ({ a: m, dir: { x: 0, y: -1 } }));
      }
      const { base, delta, unit, least } = this.scale(axis);
      const value = base + delta * index;
      const label = `${shortName(this.coordinates[axis].name)} ${value.toFixed(Math.min(6, Math.max(decimals(delta), decimals(base), least)))}${unit ? ' ' + unit : ''}`;
      const bw = ctx.measureText(label).width + 16, bh = Math.round(fs * 1.65);
      const place = (q) => ({ bx: px(q.a.x + q.dir.x * (16 + bw / 2)), by: px(q.a.y + q.dir.y * (16 + bh / 2)) });
      const rect = ({ bx, by }) => ({ x: bx - bw / 2 - 2, y: by - bh / 2 - 2, w: bw + 4, h: bh + 4 });
      const pick = candidates.find((q) => !overlaps(rect(place(q)), [...occupied, ...reserved])) ?? candidates[0];
      const { bx, by } = place(pick);
      const color = theme.axis[axis];
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(pick.a.x, pick.a.y);
      ctx.lineTo(bx - pick.dir.x * bw / 2, by - pick.dir.y * bh / 2);
      ctx.stroke();
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(pick.a.x, pick.a.y, 2.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.beginPath();
      ctx.roundRect(bx - bw / 2, by - bh / 2, bw, bh, bh / 2);
      ctx.fill();
      ctx.fillStyle = theme.badgeText;
      ctx.fillText(label, bx, by + 0.5);
      occupied.push(rect({ bx, by }));
    });
  }

  // screen directions of the index axes, in camera space
  _axisDirections() {
    const v = this.viewer;
    const inv = v.camera.quaternion.clone().invert();
    const s = v.group.scale;
    return [0, 1, 2].map((a) => {
      const d = new THREE.Vector3().setComponent(a, [s.x, s.y, s.z][a]).normalize().applyQuaternion(inv);
      return { a, x: d.x, y: -d.y, z: d.z };
    });
  }

  // North arrow: north points `azimuth` degrees from the x axis toward the y axis (in samples).
  // Seen along it (from the side), its arrow shrinks and fades.
  _north(ctx, box, theme, fs, azimuth) {
    const v = this.viewer, s = v.group.scale, a = THREE.MathUtils.degToRad(azimuth);
    const d = new THREE.Vector3(Math.cos(a) * s.x, Math.sin(a) * s.y, 0).normalize()
      .applyQuaternion(v.camera.quaternion.clone().invert());
    const length = Math.hypot(d.x, d.y), c = { x: box.x + box.w / 2, y: box.y + box.h / 2 };
    const ux = length > 1e-6 ? d.x / length : 0, uy = length > 1e-6 ? -d.y / length : -1;
    const R = NORTH.radius * Math.max(0.35, length), wing = 6;
    ctx.globalAlpha = theme.disc;
    ctx.fillStyle = theme.text;
    ctx.beginPath();
    ctx.arc(c.x, c.y, box.w / 2 - 2, 0, Math.PI * 2);
    ctx.fill();
    ctx.globalAlpha = 0.35 + 0.65 * Math.min(1, length * 1.5);
    const tip = { x: c.x + ux * R, y: c.y + uy * R }, tail = { x: c.x - ux * R * 0.7, y: c.y - uy * R * 0.7 };
    const left = { x: c.x - uy * wing, y: c.y + ux * wing }, right = { x: c.x + uy * wing, y: c.y - ux * wing };
    ctx.fillStyle = theme.axis[0];
    ctx.beginPath();
    ctx.moveTo(tip.x, tip.y);
    ctx.lineTo(left.x, left.y);
    ctx.lineTo(right.x, right.y);
    ctx.closePath();
    ctx.fill();
    ctx.strokeStyle = theme.text;
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.moveTo(left.x, left.y);
    ctx.lineTo(tail.x, tail.y);
    ctx.lineTo(right.x, right.y);
    ctx.stroke();
    ctx.font = `700 ${Math.max(8, fs - 1)}px ${FONT}`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = theme.text;
    ctx.fillText('N', c.x + ux * (R + 9), c.y + uy * (R + 9));
    ctx.globalAlpha = 1;
  }

  _gizmo(ctx, box, theme, fs) {
    const c = { x: box.x + box.w / 2, y: box.y + box.h / 2 }, R = GIZMO.radius;
    const items = this._axisDirections().sort((p, q) => p.z - q.z);
    ctx.globalAlpha = theme.disc;
    ctx.fillStyle = theme.text;
    ctx.beginPath();
    ctx.arc(c.x, c.y, box.w / 2 - 2, 0, Math.PI * 2);
    ctx.fill();
    const hits = [];
    for (const it of items) {  // negative ends: hollow, faint
      const x = c.x - it.x * R, y = c.y - it.y * R;
      ctx.globalAlpha = 0.45;
      ctx.strokeStyle = theme.axis[it.a];
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.arc(x, y, 4, 0, Math.PI * 2);
      ctx.stroke();
      hits.push({ a: it.a, sign: -1, x, y, r: 7 });
    }
    ctx.font = `700 ${Math.max(8, fs - 2.5)}px ${FONT}`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    for (const it of items) {
      const x = c.x + it.x * R, y = c.y + it.y * R;
      ctx.globalAlpha = it.z > 0.3 ? 0.55 : 1;  // pointing away from the viewer: dimmed
      ctx.strokeStyle = theme.axis[it.a];
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(c.x, c.y);
      ctx.lineTo(x, y);
      ctx.stroke();
      ctx.fillStyle = theme.axis[it.a];
      ctx.beginPath();
      ctx.arc(x, y, 9, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = theme.badgeText;
      ctx.fillText(shortName(this.coordinates[it.a].name), x, y + 0.5);
      hits.push({ a: it.a, sign: 1, x, y, r: 11 });
    }
    ctx.globalAlpha = 1;
    this.gizmoHits = hits.reverse();  // the ones drawn last are on top
  }

  // A click at CSS pixel (x, y) of the canvas on the orientation widget: look along that
  // axis (a filled end: toward +, a hollow end: toward −). Returns whether it was hit.
  click(x, y) {
    if (!this.options.visible || !this.options.gizmo) return false;
    const hit = this.gizmoHits.find((h) => Math.hypot(h.x - x, h.y - y) <= h.r);
    if (!hit) return false;
    const v = this.viewer, s = v.group.scale;
    // the camera sits on the far side: it looks along the axis direction
    const d = new THREE.Vector3().setComponent(hit.a, [s.x, s.y, s.z][hit.a] * -hit.sign).normalize();
    const controls = v.controls;
    const elevation = THREE.MathUtils.radToDeg(Math.asin(THREE.MathUtils.clamp(d.z, -1, 1)));
    const azimuth = Math.abs(d.z) > 0.999 ? Math.round(controls.azimuth / 90) * 90
      : THREE.MathUtils.radToDeg(Math.atan2(d.y, d.x));
    v.setCameraState({ azimuth, elevation }, true);
    return true;
  }
}
