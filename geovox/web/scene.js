import * as THREE from './vendor/three.module.js';
import { darkBackground } from './axes.js';
import { colorbarExtra, colorbarItem, drawColorbar, recordColorbar } from './colorbar.js';
import { Recorder } from './figure.js';
import { GeometryLayer, fetchLut } from './geometry.js';
import { CustomLayer } from './custom.js';

const finite = (x) => typeof x === 'number' && Number.isFinite(x);
const between = (x, a, b) => finite(x) && x >= a && x <= b;
const vector = (x, n = 3) => Array.isArray(x) && x.length === n && x.every(finite);
// [min, max]; spec.open: null on a side for no limit
function rangeOk(x, { open, min = -Infinity, max = Infinity }) {
  if (!Array.isArray(x) || x.length !== 2) return false;
  const given = open ? x.filter((n) => n !== null) : x;
  return given.every((n) => finite(n) && n >= min && n <= max) && (given.length < 2 || x[0] <= x[1]);
}
const flag = (x) => typeof x === 'boolean';
// colors three.js can parse: #rgb / #rrggbb, CSS names, rgb()/hsl()
const color = (x) => typeof x === 'string' && (/^#([0-9a-f]{3}|[0-9a-f]{6})$/i.test(x)
  || Object.hasOwn(THREE.Color.NAMES, x.toLowerCase())
  || (/^(rgb|hsl)a?\(/i.test(x) && CSS.supports('color', x)));

function contentBounds(context, width, height, padding) {
  const pixels = context.getImageData(0, 0, width, height).data;
  let left = width, top = height, right = -1, bottom = -1;
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      if (!pixels[(y * width + x) * 4 + 3]) continue;
      left = Math.min(left, x);
      top = Math.min(top, y);
      right = Math.max(right, x);
      bottom = Math.max(bottom, y);
    }
  }
  if (right < 0) throw new Error('No visible content to crop');
  const x = Math.max(0, left - padding), y = Math.max(0, top - padding);
  return {
    x, y, width: Math.min(width, right + 1 + padding) - x,
    height: Math.min(height, bottom + 1 + padding) - y,
    touches_frame: left === 0 || right === width - 1 || top === 0 || bottom === height - 1,
  };
}

// ------------------------------------------------------------ patch fields
// The fields of a patch come from the server (geovox/core/fields.py, sent in init): types,
// ranges and read-only fields are checked the same way on both sides. This file adds what
// only the page knows: which layers, objects and slices it has, and what it can draw.
const AXIS_NAMES = { x: 0, y: 1, z: 2 };
const axisOf = (axis) => (typeof axis === 'string' ? AXIS_NAMES[axis.toLowerCase()] ?? axis : axis);

function expected(spec) {
  const { type, min, max, gt } = spec;
  if (type === 'number') {
    if (min !== undefined && max !== undefined) return `a number in [${min}, ${max}]`;
    return gt !== undefined ? `a number > ${gt}` : 'a number';
  }
  return {
    ranges: 'a range [min, max] per name, null on a side for no limit',
    boolean: 'true or false', integer: 'an integer', string: 'a string', colormap: 'a colormap name',
    color: 'a color such as "#ff8800" or "red"', axis: '0, 1, 2 or "x", "y", "z"',
    range: `[min, max] with min <= max${spec.open ? ', null on a side for no limit' : ''}`, enum: (spec.values ?? []).map((x) => JSON.stringify(x)).join(' or '),
    vector: `${spec.length ?? 3} numbers${max === 1 ? ' in [0, 1]' : ''}${spec.nonzero ? ', none zero' : ''}${spec.nonzero_any ? ', not all zero' : ''}`,
  }[type] ?? type;
}

function scalar(where, spec, value) {
  if (value === null && spec.nullable) return null;
  const { type } = spec;
  let ok = true;
  if (type === 'boolean') ok = flag(value);
  else if (type === 'number') {
    ok = finite(value) && (spec.min === undefined || value >= spec.min)
      && (spec.max === undefined || value <= spec.max) && (spec.gt === undefined || value > spec.gt);
  } else if (type === 'integer') {
    ok = Number.isInteger(value) && (spec.min === undefined || value >= spec.min) && (spec.max === undefined || value <= spec.max);
  }
  else if (type === 'string' || type === 'colormap') ok = typeof value === 'string' && value.length > 0;
  else if (type === 'color') ok = color(value);
  else if (type === 'axis') {
    value = axisOf(value);
    ok = [0, 1, 2].includes(value);
  } else if (type === 'enum') ok = spec.values.includes(value);
  else if (type === 'range') ok = rangeOk(value, spec);
  else if (type === 'ranges') {
    ok = value && typeof value === 'object' && !Array.isArray(value) && Object.keys(value).length <= spec.max
      && Object.values(value).every((range) => rangeOk(range, { open: true }));
    if (ok && !Object.keys(value).length) return null;
  }
  else if (type === 'vector') {
    ok = vector(value, spec.length ?? 3) && (!spec.nonzero || value.every((n) => n !== 0))
      && (!spec.nonzero_any || value.some((n) => n !== 0))
      && (spec.min === undefined || value.every((n) => n >= spec.min))
      && (spec.max === undefined || value.every((n) => n <= spec.max));
  }
  if (!ok) throw new Error(`Invalid ${where}: expected ${expected(spec)}, got ${JSON.stringify(value)}`);
  return value;
}

// A checked copy of `obj` (fields of `specs`); throws on unknown, read-only or invalid fields.
function checkFields(where, specs, obj) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) throw new Error(`${where} must be an object`);
  const out = {};
  for (const [key, value] of Object.entries(obj)) {
    const name = where === 'patch' ? key : `${where}.${key}`;
    const spec = specs[key];
    if (!spec) {
      const allowed = Object.entries(specs).filter(([, s]) => !s.readonly).map(([k]) => k);
      throw new Error(`Unknown field ${name}; allowed: ${allowed.join(', ')}`);
    }
    if (spec.readonly) throw new Error(`${name} is read-only`);
    if (spec.type === 'object') out[key] = checkFields(name, spec.fields, value);
    else if (spec.type === 'list') {
      if (!Array.isArray(value)) throw new Error(`${name} must be a list`);
      if (value.length > (spec.max ?? Infinity)) throw new Error(`${name}: at most ${spec.max}, got ${value.length}`);
      out[key] = value.map((item, i) => checkFields(`${key}[${i}]`, spec.items, item));
    } else out[key] = scalar(name, spec, value);
  }
  for (const [key, spec] of Object.entries(specs)) {
    if (spec.required && !(key in out)) throw new Error(`${where} needs ${key}: ${expected(spec)}`);
    if (spec.default !== undefined) out[key] ??= spec.default;
  }
  return out;
}

// whether an object supports a field limited to some kinds (spec.only)
function supports(spec, meta) {
  if (meta.kind === 'custom') return !spec.only;  // its script decides how it looks
  return {
    undefined: true, styled: true, points: meta.kind === 'points', lines: meta.kind === 'lines', mesh: meta.kind === 'mesh',
    marks: meta.kind === 'points' || meta.kind === 'lines', labeled: Boolean(meta.labels?.length),
    texture: Boolean(meta.texture),
    values: Boolean(meta.values || meta.attributes?.length), attributes: Boolean(meta.attributes?.length),
    plain: !meta.values && !meta.channels,
  }[spec.only];
}

// The style of an object may name only what it has (as fields.check_style on the server). Another
// source of the colors without a clim: its own value range.
function checkStyle(id, change, meta) {
  const attributes = meta.attributes ?? [];
  const known = (key, name, names) => {
    if (!names.includes(name)) {
      throw new Error(`object ${id}.${key} names ${JSON.stringify(name)}; it can name ${names.join(', ') || 'nothing'}`);
    }
  };
  if (change.size_by != null) known('size_by', change.size_by, attributes);
  if (change.color_by != null) known('color_by', change.color_by, meta.texture ? [] : attributes);
  const own = meta.values && !meta.texture ? ['values'] : [];
  for (const name of Object.keys(change.filter ?? {})) known('filter', name, [...own, ...attributes]);
  for (const { source } of change.contours ?? []) {
    known('contours', source, ['x', 'y', 'z', ...attributes, ...(meta.per_face ? [] : own)]);
  }
  if (change.color_by !== undefined && !change.clim) {
    const range = change.color_by === null ? meta.range : meta.ranges[change.color_by];
    if (range) change.clim = [...range];
  }
}

// Colors by log(value) need a clim with a positive top. style: what is shown now ({norm, clim, range});
// returns `change` as it can be shown. shared: from the server, which has checked it against its own
// clim; where this page has another one that does not do, it falls back to the value range.
function checkLog(what, style, change, shared) {
  const { norm, clim } = { ...style, ...change };
  if (norm !== 'log' || !clim || clim[1] > 0 || !('norm' in change || 'clim' in change)) return change;
  if (!shared) throw new Error(`${what}: norm log needs a clim with a positive top, not [${clim.join(', ')}]`);
  return style.range?.[1] > 0 ? { ...change, clim: [...style.range] } : { ...change, norm: 'linear' };
}

// Merge two patches (later wins), as one change notification of several input events.
function mergePatch(a, b) {
  const out = { ...a };
  for (const [key, value] of Object.entries(b)) {
    if ((key === 'camera' || key === 'interaction' || key === 'axes') && out[key]) out[key] = { ...out[key], ...value };
    else if (key === 'slices' && out[key]) {
      const byId = new Map(out[key].map((s) => [s.id, s]));
      for (const s of value) byId.set(s.id, { ...byId.get(s.id), ...s });
      out[key] = [...byId.values()];
    } else out[key] = value;
  }
  return out;
}

// the patch minus the entries missing='skip' left out
function withoutSkipped(patch, skipped) {
  const out = { ...patch };
  if (skipped.has('colorbar')) delete out.colorbar;
  if (skipped.has('volume')) delete out.volume;
  for (const key of ['slices', 'layers', 'objects']) {
    if (!out[key]) continue;
    out[key] = out[key].filter((item) => !skipped.has(item)).map((item) => (key === 'objects' && item.layers
      ? { ...item, layers: item.layers.filter((entry) => !skipped.has(entry)) } : item));
    if (!out[key].length) delete out[key];
  }
  return out;
}

/**
 * The view state of this page. Every change goes through apply() (panel, embed and
 * control commands, comparison linking) or is reported by the viewer's own input
 * handling (keyboard, pointer); each one bumps `revision` and notifies subscribers
 * with {revision, source, origin, patch}.
 */
export class SceneState {
  constructor(viewer, init, onChange, onSelect, onPick) {
    this.viewer = viewer;
    this.fields = init.patch_fields;  // the patch fields, as the server defines them
    this.id = init.view_id;
    this.pane = init.pane;
    this.compression = init.compression ?? 'auto';
    this.axes = init.coordinates;
    this.objects = new Map(init.geometry.map((meta) => [
      meta.id, this._layer(meta),
    ]));
    // a custom object that three.js cannot draw any more is taken out; whether there was one
    viewer.onRenderError = () => [...this.objects.values(), ...this.pendingGeometry.values()]
      .filter((layer) => layer.meta.kind === 'custom' && !layer.drawable()).length > 0;
    this.pendingGeometry = new Map();
    this.onChange = onChange;     // the panel: something it shows may have changed
    this.onSelect = onSelect;
    this.selection = null;
    this.started = false;
    this.revision = 0;            // counts the changes of this page, its own camera moves too
    this.serverRevision = 0;      // the dataset revision this page has handled, also where showing it failed (set by the app)
    this.failedPushes = [];       // dataset changes this page could not show: [{revision, error}]
    this.recovering = false;      // it connects again to get them (set by the app)
    this.loadingData = 0;         // data loads in progress besides slices and objects (previews)
    this.listeners = new Set();
    this.pendingReport = null;    // input events of this frame, reported together
    this.applying = false;
    this.linked = null;           // set by the comparison page
    this.setLinked = () => {};    // provided by the app inside a comparison page
    // the one colorbar shown in the page: { kind: 'layer' | 'object', name } or null
    try {
      const wanted = init.view.colorbar === undefined ? 'auto' : init.view.colorbar;
      // 'auto': the base volume, none when it is RGB(A); without a volume the first object
      // colored by values
      const first = viewer.layers.length ? { kind: 'layer', name: viewer.layers[0].name }
        : this.colorbarOptions().map(({ kind, name }) => ({ kind, name }))
          .find(({ name }) => this.objects.get(name).meta.visible) ?? null;
      this.colorbar = wanted !== 'auto' ? this.resolveColorbar(wanted)
        : viewer.layers[0]?.encoding === 'rgba' ? null : first;
    } catch (error) {
      console.warn(error.message);
      this.colorbar = null;
    }
    viewer.onSelect = (x, y, modifiers) => {
      const hit = this.pick(x, y);
      if (hit) onPick?.(hit, modifiers);
    };
    // the viewer's own input: camera moves, slice moves, keyboard toggles
    viewer.controls.onChange = () => {
      const camera = viewer.getCameraState();
      this.report({ camera });
      if (!this.applying) this.onCameraMove?.(camera);  // at once, not per frame as reports are
    };
    viewer.onSliceMove = (slot, index) => this.report({ slices: [{ id: viewer.slices[slot].id, index }] });
    viewer.onModeChange = () => {
      this.onChange();
      this.report({ interaction: { drag_mode: viewer.dragMode } });
    };
  }

  _layer(meta) {
    const v = this.viewer;
    return meta.kind === 'custom' ? new CustomLayer(meta, v, this.pane)
      : new GeometryLayer(meta, v.geometryGroup, v.meshLight, this.pane, this.axes);
  }

  // Candidates: every volume layer (by name), and objects colored by values (by id).
  colorbarOptions() {
    return [
      ...this.viewer.layers.filter((l) => l.encoding !== 'rgba')  // RGB(A) volumes have no colormap
        .map((l) => ({ kind: 'layer', name: l.name, label: l.name })),
      ...[...this.objects.values()].filter((o) => o.meta.values || o.meta.color_by)
        .map((o) => ({ kind: 'object', name: o.meta.id, label: `${o.meta.name} (${o.meta.kind})` })),
    ];
  }

  // null / 'none' -> no colorbar; a volume layer name; a value-colored object id.
  resolveColorbar(value) {
    if (value === null || value === 'none') return null;
    const found = this.colorbarOptions().find((o) => o.name === value);
    if (found) return { kind: found.kind, name: found.name };
    const names = this.colorbarOptions().map((o) => o.name);
    throw new Error(`Unknown colorbar ${JSON.stringify(value)}; use null or one of ${names.join(', ')}`);
  }

  get meshLayers() {
    return [...this.objects.values()].filter((layer) => layer.meta.kind === 'mesh');
  }

  // the panel's "All meshes" toggles: true / false when every mesh agrees, else null
  meshOption(key) {
    const layers = this.meshLayers;
    const value = layers[0]?.meta[key];
    return layers.every((layer) => layer.meta[key] === value) ? value : null;
  }

  /** Subscribe to change notifications; returns an unsubscribe function. */
  subscribe(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  _emit(source, origin, patch) {
    const change = { revision: ++this.revision, source, origin: origin ?? null, patch };
    for (const listener of this.listeners) {
      try {
        listener(change);
      } catch (error) {
        console.error(error);
      }
    }
    return change;
  }

  // A change made by the viewer's input handling, merged per animation frame.
  report(patch) {
    if (this.applying) return;  // apply() notifies its own changes
    const source = this.viewer.inputSource ?? 'pointer';
    if (this.pendingReport && this.pendingReport.source !== source) this._flushReport();
    this.pendingReport = { source, patch: mergePatch(this.pendingReport?.patch ?? {}, patch) };
    this.pendingFrame ??= requestAnimationFrame(() => this._flushReport());
  }

  _flushReport() {
    if (this.pendingFrame) cancelAnimationFrame(this.pendingFrame);
    this.pendingFrame = null;
    const pending = this.pendingReport;
    this.pendingReport = null;
    if (!pending) return;
    const scales = pending.patch.camera?.axis_scales;
    const rescaled = scales && String(scales) !== String(this.reportedScales);
    if (scales) this.reportedScales = scales;
    if (pending.patch.slices || pending.patch.interaction || rescaled) this.onChange(pending.patch);
    this._emit(pending.source, null, pending.patch);
  }

  async start() {
    this.started = true;
    // small objects some at a time, as each is a round trip; a large one gets the connection alone
    const loading = [];
    let previous = null, bytes = 0;
    const oldest = async () => {
      const { task, size } = loading.shift();
      await task;
      bytes -= size;
    };
    for (const layer of [...this.objects.values()]) {
      const size = layer.meta.nbytes ?? 0;
      while (loading.length && (loading.length >= 4 || bytes + size > 2 ** 20)) await oldest();
      if (!layer.meta.visible) continue;  // hidden meanwhile
      previous = this.load(layer, previous);
      loading.push({ task: previous, size });
      bytes += size;
    }
    while (loading.length) await oldest();
    this.viewer.fitObjects();
  }

  async load(layer, before = null) {
    const loading = layer.load(before);
    this._objectChanged();
    await loading;
    this.viewer.dirty = true;
    this._objectChanged();
  }

  // the panel lists every object: once for many of them
  _objectChanged() {
    this.objectTimer ??= setTimeout(() => {
      this.objectTimer = null;
      this.onChange();
    }, 100);
  }

  // An object is added, or replaced by another. keep: the style fields it takes over from the one shown now.
  async upsertGeometry(meta, keep = []) {
    const { id } = meta;
    this.pendingGeometry.get(id)?.remove();
    const previous = this.objects.get(id);
    const source = this.target(id)?.meta;
    // colored by something else on this page, and not after this: its clim and norm are not for these values
    const colored = keep.includes('color_by') || (source?.color_by ?? null) === (meta.color_by ?? null);
    for (const key of source ? keep : []) {
      if (colored || !['clim', 'norm'].includes(key)) meta[key] = source[key];
    }
    const v = this.viewer;
    const next = this._layer(meta);
    this.pendingGeometry.set(id, next);
    // Keep the old object visible until its replacement has been loaded.
    if (next.meta.visible) await next.load();
    if (this.pendingGeometry.get(id) !== next) return;
    this.pendingGeometry.delete(id);
    if (next.error && previous) {
      previous.error = next.error;
    } else {
      previous?.remove();
      this.objects.set(id, next);
      if (this.selection?.id === id) {
        this.selection = null;
        this.onSelect(null);
      }
    }
    if (this.started && !this.pendingGeometry.size) v.fitObjects();  // when a fit waits for them
    v.dirty = true;
  }

  // update_arrays: patch the loaded object; one not loaded (or loading) reads the new version.
  // The same object with other arrays, read anew: it keeps the style it has on this page.
  reloadGeometry(meta) {
    const { objects } = this.fields, layerStyle = Object.keys(objects.items.layers.items).filter((key) => key !== 'name');
    const before = this.target(meta.id)?.meta;
    for (const layer of meta.layers ?? []) {
      const shown = before?.layers?.find((l) => l.name === layer.name);
      for (const key of shown ? layerStyle : []) layer[key] = shown[key];
    }
    return this.upsertGeometry(meta, Object.keys(objects.items)
      .filter((key) => key in meta && !objects.items[key].readonly && !['id', 'layers'].includes(key)));
  }

  async updateArrays(meta, parts) {
    const layer = this.objects.get(meta.id);
    if (layer?.object && !this.pendingGeometry.has(meta.id)) {
      await layer.updateArrays(meta, parts);
      this.viewer.dirty = true;
    } else {
      await this.reloadGeometry(meta);
    }
  }

  // What changes of an object go to: its replacement while that is loading.
  target(id) {
    return this.pendingGeometry.get(id) ?? this.objects.get(id);
  }

  async setMeshLayer(id, meta, explicit) {
    await this.target(id)?.setLayer(meta, explicit);
    this.viewer.dirty = true;
  }

  removeMeshLayer(id, name) {
    this.target(id)?.removeLayer(name);
    this.viewer.dirty = true;
  }

  removeGeometry(id) {
    this.pendingGeometry.get(id)?.remove();
    this.pendingGeometry.delete(id);
    this.objects.get(id)?.remove();
    this.objects.delete(id);
    if (this.selection?.id === id) {
      this.selection = null;
      this.onSelect(null);
    }
    this.viewer.dirty = true;
  }

  coordinates(position, from = 'index', to = 'coordinate') {
    if (!vector(position)) throw new Error('Position must contain three finite numbers');
    const group = this.viewer.group;
    const scale = group.scale.toArray();
    const index = this.axes.map(({ origin, step }, i) => {
      if (from === 'index') return position[i];
      if (from === 'coordinate') return (position[i] - origin) / step;
      if (from === 'world') return position[i] / scale[i];
      throw new Error('Unknown source coordinate space');
    });
    if (to === 'index') return index;
    if (to === 'coordinate') return this.axes.map(({ origin, step }, i) => origin + index[i] * step);
    if (to === 'world') return index.map((x, i) => x * scale[i]);
    throw new Error('Unknown target coordinate space');
  }

  // A dataset change (push) this page could not show; the page stays behind until reloaded.
  pushFailed(revision, error) {
    console.error(error);
    this.failedPushes.push({ revision, error: error.message ?? String(error) });
  }

  // Visible objects and slices whose data failed to load: [{name, error}].
  failed() {
    const v = this.viewer;
    return [...[...this.objects.values()].filter((l) => l.meta.visible && l.error)
      .map((l) => ({ name: l.meta.name ?? l.meta.id, error: String(l.error) })),
    ...(v.volume.error ? [{ name: 'volume rendering', error: v.volume.error.message }] : []),
    ...v.slices.map(({ id }, slot) => ({ name: id, error: v.sliceError(slot) })).filter((s) => s.error)];
  }

  // What is still loading: slices not at the requested resolution, objects, other data.
  pending() {
    const v = this.viewer;
    const slices = v.slices.filter((_, slot) => v.sliceLoading(slot)).length;
    const objects = [...this.objects.values()].filter((l) => l.updating || (l.meta.visible && !l.object && !l.error)).length
      + this.pendingGeometry.size;
    const data = this.loadingData + (this.recovering ? 1 : 0) + (v.regionTimer ? 1 : 0) + v.layers.filter((l, k) => !v.preview[k] && !v.previews.base?.parts[k]
      && l.preview !== false).length + (v.volume.loading ? 1 : 0);  // of a large file it comes later
    return { slices, objects, data, total: slices + objects + data };
  }

  /**
   * Wait until this page shows the dataset revision `revision` (default: the one it knows)
   * and nothing is loading. Returns {revision, pending}; throws after `timeout` seconds,
   * or once everything else is loaded and a visible object failed to load (names it).
   */
  async waitReady({ revision = 0, timeout = 30 } = {}) {
    if (!Number.isInteger(revision) || !between(timeout, 0.01, 600)) {
      throw new Error('waitReady takes {revision: integer, timeout: seconds in (0, 600]}');
    }
    const since = performance.now(), deadline = since + timeout * 1000;
    for (;;) {
      const pending = this.pending();
      if (this.serverRevision >= revision && !pending.total) {
        const failed = this.failed();
        if (failed.length) {
          throw new Error('Failed to load: ' + failed.map((f) => `${f.name} (${f.error})`).join(', '));
        }
        if (this.failedPushes.length) {
          throw new Error('Dataset changes not shown on this page: '
            + this.failedPushes.map((f) => `revision ${f.revision} (${f.error})`).join(', ') + '; reload the page');
        }
        return { revision: this.serverRevision, pending };
      }
      if (performance.now() > deadline) {
        throw new Error(`Page not ready after ${timeout} s: revision ${this.serverRevision} of ${revision}, `
          + `loading ${pending.slices} slices, ${pending.objects} objects, ${pending.data} other`);
      }
      // often at first: most changes are there within a few ms, and a program waits after each
      await new Promise((resolve) => setTimeout(resolve, Math.min(50, 2 + (performance.now() - since) / 5)));
    }
  }

  state() {
    const v = this.viewer;
    return {
      revision: this.revision,
      info: { view_id: this.id, pane: this.pane, shape: v.shape, axes: this.axes, compression: this.compression,
        server_revision: this.serverRevision, dark: darkBackground(v) },
      title: document.title,
      camera: v.getCameraState(),
      interaction: {
        intersection_lines: v.shared.uShowLines.value,
        line_color: '#' + v.shared.uLineColor.value.getHexString(),
        line_width: v.shared.uLineWidth.value,
        drag_mode: v.dragMode,
        full_res_drag: v.fullResDrag,
        edl_strength: v.edlStrength,
        light_direction: v.fixedLightWorld.toArray(),
        probe: v.probeEnabled,
        pick: v.showPick,
      },
      axes: v.axes.state(),
      clip: v.clipState(),
      volume: { ...v.volume.options },
      slices: v.slices.map(({ id, axis, index, visible, shown }, slot) => {
        const there = shown.index === index;
        return {
          id, axis, index, coordinate: this.axes[axis].origin + index * this.axes[axis].step, visible,
          factor: there ? shown.factor : v.stride,
          quality: there && !v._needsRequest(slot) ? 'requested' : 'preview',
        };
      }),
      layers: v.layers.map(({ name, visible, cmap, clim, alpha, interp, excpt, norm, blend, contours, range, encoding, overlay, classes }) =>
        ({ name, kind: encoding === 'rgba' ? 'rgba' : overlay ? 'mask' : 'volume', visible, cmap, clim, range,
          encoding, alpha, interp, excpt, norm, blend, contours, classes })),
      colorbar: this.colorbar?.name ?? null,
      objects: [...this.objects.values()].map(({ meta: { labels, label_anchors, ...meta }, object, loading, error, info }) => ({
        ...meta, ...(info === undefined ? {} : { info }), ...(labels ? { labels: labels.length } : {}), loaded: !!object, loading: !!loading, error,
      })),
      linked: this.linked,  // null outside a comparison page
      selection: this.selection,
      pending: this.pending(),
    };
  }

  // This page's own view as a patch: what a reloaded tab restores.
  localPatch() {
    const st = this.state();
    return {
      camera: st.camera,
      interaction: st.interaction,
      axes: st.axes,
      clip: st.clip,
      volume: st.volume,
      slices: st.slices.map(({ id, index, visible }) => ({ id, index, visible })),
      layers: st.layers.map(({ name, visible, cmap, clim, alpha, interp, excpt, norm, blend, contours, encoding }) => (
        encoding === 'rgba' ? { name, visible, alpha, interp, blend }
          : { name, visible, ...(typeof cmap === 'string' ? { cmap } : {}), clim, alpha, interp, excpt, norm, blend, contours })),
      objects: st.objects.map((o) => {
        const item = { id: o.id };
        for (const [key, spec] of Object.entries(this.fields.objects.items)) {
          if (spec.readonly || key === 'unload' || !supports(spec, o)) continue;
          const value = key === 'interp' ? o.texture.interp : o[key];
          if (value !== undefined && (value !== null || spec.nullable)) item[key] = value;
        }
        if (o.layers?.length) item.layers = o.layers.map(({ name, visible, alpha, cmap, clim, norm }) => ({ name, visible, alpha, cmap, clim, norm }));
        else delete item.layers;
        return item;
      }),
      colorbar: st.colorbar,
    };
  }

  /**
   * Apply a patch (the shape of state(), only what changes). Everything is checked first:
   * an invalid patch changes nothing and throws. missing: 'error' | 'skip' (layers, objects
   * or slices not on this page are skipped and listed). source: who asked (panel, command,
   * link, system); origin: echoed in the change notification. shared: a change of the dataset, which the
   * server has checked and every page shows. Returns {revision, skipped}.
   */
  async apply(patch = {}, { source = 'command', origin = null, missing = 'error', settle = 0, shared = false } = {}) {
    return this._commit(await this._prepare(patch, missing, shared), { source, origin, settle });
  }

  // Everything that can go wrong: the checks, and loading the colormaps. Changes nothing.
  async _prepare(patch, missing, shared) {
    if (!['error', 'skip'].includes(missing)) throw new Error("missing must be 'error' or 'skip'");
    patch = checkFields('patch', this.fields, patch);  // a checked copy
    const skipped = [];
    const skippedItems = new Set();  // patch entries left out of the change notification
    const absent = (text, item) => {
      if (missing === 'skip') {
        skipped.push(text);
        skippedItems.add(item);
        return true;
      }
      return false;
    };
    const { slices = [], layers = [], objects = [], linked } = patch;
    const v = this.viewer;
    let colorbar;
    if ('colorbar' in patch) {
      try {
        colorbar = this.resolveColorbar(patch.colorbar);
      } catch (error) {
        if (!absent(`colorbar ${JSON.stringify(patch.colorbar)}`, 'colorbar')) throw error;
      }
    }
    let volume = patch.volume;
    if (volume?.layer != null && !v.layers.some((l) => l.name === volume.layer && l.encoding !== 'rgba')) {
      if (!absent(`volume layer ${JSON.stringify(volume.layer)}`, 'volume')) {
        throw new Error(`Unknown volume layer ${JSON.stringify(volume.layer)}; use one of `
          + v.layers.filter((l) => l.encoding !== 'rgba').map((l) => l.name).join(', '));
      }
      volume = undefined;
    }
    if (linked !== undefined && this.linked === null) throw new Error('linked: this view is not in a comparison page');
    const sliceList = () => v.slices.map((s) => `${s.id} (axis ${'xyz'[s.axis]})`).join(', ');
    const sliceChanges = slices.map((item) => {
      const { axis, id, ...change } = item;
      if (id === undefined && axis === undefined) throw new Error('A slice needs an id (or an axis)');
      const slice = v.slices.find((s) => (id === undefined ? s.axis === axis : s.id === id));
      if (!slice || (axis !== undefined && axis !== slice.axis)) {
        if (absent(`slice ${JSON.stringify(id ?? axis)}`, item)) return null;
        throw new Error(`Unknown slice ${JSON.stringify(id ?? axis)}; slices are ${sliceList()}`);
      }
      const n = v.shape[slice.axis] - 1;
      const { origin: o, step } = this.axes[slice.axis];
      let { index } = change;
      if (change.coordinate !== undefined) {
        if (index !== undefined) throw new Error('Give a slice index or a coordinate, not both');
        index = Math.round((change.coordinate - o) / step);
      }
      if (index !== undefined && !between(index, 0, n)) {
        throw new Error(`Invalid slice ${slice.id}: index must be in [0, ${n}] `
          + `(coordinate ${o} to ${o + n * step}), got ${index}`);
      }
      return { id: slice.id, visible: change.visible, index };
    }).filter(Boolean);
    const layerNames = () => v.layers.map((l) => l.name).join(', ');
    const volumeChanges = (await Promise.all(layers.map(async (item) => {
      const { name, ...change } = item;
      if (name === undefined) throw new Error(`Volume layers are referenced by name; layers are ${layerNames()}`);
      const slot = v.layers.findIndex((l) => l.name === name);
      if (slot < 0) {
        if (absent(`layer ${JSON.stringify(name)}`, item)) return null;
        throw new Error(`Unknown layer ${JSON.stringify(name)}; layers are ${layerNames()}`);
      }
      const bad = v.layers[slot].encoding === 'rgba' ? ['cmap', 'clim', 'excpt', 'norm', 'contours'].filter((k) => k in change) : [];
      if (bad.length) throw new Error(`Layer ${name} is RGB(A): ${bad.join(', ')} do not apply`);
      // the slot is found again when applying: a layer may be removed while colormaps load
      const { uid } = v.layers[slot];
      return { uid, name, patch: checkLog(`Layer ${name}`, v.layers[slot], change, shared), lut: change.cmap === undefined ? null : await fetchLut(change.cmap) };
    }))).filter(Boolean);
    const objectFields = this.fields.objects.items;
    const geometryChanges = (await Promise.all(objects.map(async (item) => {
      const { id, ...change } = item;
      const layer = this.target(id);
      if (!layer) {
        if (absent(`object ${JSON.stringify(id)}`, item)) return null;
        throw new Error(`Unknown object ${JSON.stringify(id)}; objects are ${[...this.objects.keys()].join(', ') || 'none'}`);
      }
      for (const key of Object.keys(change)) {
        if (!supports(objectFields[key], layer.meta)) {
          throw new Error(`object ${id}.${key} is not supported by this ${layer.meta.kind}`
            + (objectFields[key].only === 'attributes' ? ' (it has no attributes)' : layer.meta.values ? ' (colored by values)' : ''));
        }
      }
      checkStyle(id, change, layer.meta);
      const meshLayers = (await Promise.all((change.layers ?? []).map(async (entry) => {
        const { name, ...style } = entry;
        const names = (layer.meta.layers ?? []).map((m) => m.name);
        if (!names.includes(name)) {
          if (absent(`layer ${JSON.stringify(name)} of object ${id}`, entry)) return null;
          throw new Error(`Unknown layer ${JSON.stringify(name)} of object ${id}; layers are ${names.join(', ') || 'none'}`);
        }
        const now = layer.meta.layers.find((m) => m.name === name);
        return { style: { name, ...checkLog(`Layer ${name} of object ${id}`, now, style, shared) }, lut: style.cmap === undefined ? null : await fetchLut(style.cmap) };
      }))).filter(Boolean);
      const { layers: _, ...style } = change;
      const by = 'color_by' in style ? style.color_by : layer.meta.color_by;
      const now = { ...layer.meta, range: by ? layer.meta.ranges[by] : layer.meta.range };
      return { layer, patch: checkLog(`Object ${id}`, now, style, shared), meshLayers,
        lut: style.cmap === undefined ? null : await fetchLut(style.cmap) };
    }))).filter(Boolean);
    return { patch, colorbar, volume, linked, sliceChanges, volumeChanges, geometryChanges, skipped, skippedItems };
  }

  // Show what _prepare has checked, all at once. (Layers and slices are found again: they may have gone
  // while colormaps loaded.)
  _commit({ patch, colorbar, volume, linked, sliceChanges, volumeChanges, geometryChanges, skipped, skippedItems },
    { source, origin, settle }) {
    const v = this.viewer, { camera = {}, interaction = {} } = patch;
    const gone = [
      ...volumeChanges.filter((c) => !v.layers.some((l) => l.uid === c.uid)).map((c) => `layer ${c.name}`),
      ...sliceChanges.filter((c) => !v.slices.some((s) => s.id === c.id)).map((c) => `slice ${c.id}`),
      ...geometryChanges.filter((c) => this.target(c.layer.meta.id) !== c.layer).map((c) => `object ${c.layer.meta.id}`),
    ];
    if (gone.length) throw new Error(`Removed while the change was prepared: ${gone.join(', ')}`);
    this.applying = true;
    try {
      if (patch.title !== undefined) document.title = patch.title;
      if (linked !== undefined) this.setLinked(linked);
      if (colorbar !== undefined) this.colorbar = colorbar;
      if (Object.keys(camera).length) v.setCameraState(camera, false);
      if (patch.axes) v.axes.set(patch.axes);
      if (patch.clip) v.setClip(patch.clip);
      if (volume) v.volume.set(volume);
      if (interaction.intersection_lines !== undefined) v.setLines(interaction.intersection_lines);
      if (interaction.line_color !== undefined) v.shared.uLineColor.value.set(interaction.line_color);
      if (interaction.line_width !== undefined) v.shared.uLineWidth.value = interaction.line_width;
      if (interaction.full_res_drag !== undefined) v.setFullResDrag(interaction.full_res_drag);
      if (interaction.edl_strength !== undefined) {
        v.edlStrength = interaction.edl_strength;
        v.dirty = true;
      }
      if (interaction.light_direction) v.fixedLightWorld.set(...interaction.light_direction).normalize();
      if (interaction.probe !== undefined) v.setProbe(interaction.probe);
      if (interaction.pick !== undefined) v.showPick = interaction.pick;
      if (interaction.drag_mode !== undefined) {
        v.dragMode = interaction.drag_mode;
        v.onModeChange();
      }
      for (const { id, index, visible } of sliceChanges) {
        const slot = v.slices.findIndex((s) => s.id === id);
        if (index !== undefined) v.setPos(slot, index, settle, false);
        if (visible !== undefined) v.setSliceVisible(slot, visible);
      }
      for (const { uid, patch: change, lut } of volumeChanges) {
        const slot = v.layers.findIndex((l) => l.uid === uid);
        if (lut) {
          v.setLut(slot, lut);
          v.layers[slot].cmap = change.cmap;
        }
        if (change.clim) v.setClim(slot, ...change.clim);
        if (change.visible !== undefined) v.setLayerVisible(slot, change.visible);
        if (change.alpha !== undefined) v.setAlpha(slot, change.alpha);
        if (change.interp) v.setInterp(slot, change.interp);
        if (change.excpt !== undefined) v.setExcpt(slot, change.excpt === 'min');
        if (change.norm !== undefined) v.setNorm(slot, change.norm);
        if (change.blend !== undefined) v.setBlend(slot, change.blend);
        if (change.contours !== undefined) v.setContours(slot, change.contours);
      }
      for (const { layer, patch: { unload, ...style }, meshLayers, lut } of geometryChanges) {
        for (const item of meshLayers) layer.styleLayer(item.style, item.lut);
        if (unload) {
          layer.remove();
          style.visible = false;
        }
        layer.style(style, lut);
        if (!layer.meta.visible && this.selection?.id === layer.meta.id) {
          this.selection = null;
          this.onSelect(null);
        }
        if (this.started && layer.meta.visible && !layer.object && !layer.loading) this.load(layer);
      }
      if (camera.distance === null) {  // last: the other changes decide what has to fit
        v.fitView(camera.center !== undefined, this.objects.size > 0);
        if (this.started && !this.pendingGeometry.size) v.fitObjects();
      }
    } finally {
      this.applying = false;
    }
    v.dirty = true;
    const applied = skippedItems.size ? withoutSkipped(patch, skippedItems) : patch;
    if (!Object.keys(applied).length) return { revision: this.revision, skipped };  // nothing here
    this.onChange(applied, source);
    const { revision } = this._emit(source, origin, applied);
    return { revision, skipped };
  }

  pick(x, y) {
    if (!between(x, 0, 1) || !between(y, 0, 1)) throw new Error('Viewport coordinates must be in [0, 1]');
    const v = this.viewer;
    const objects = [...v.slices.map((s) => s.mesh), ...[...this.objects.values()].map((layer) => (layer.meta.kind === 'custom' ? null : layer.object))]
      .filter((object) => object?.visible && object.material.opacity > 0);
    const hit = v.pickAt(x, y, objects);
    let result = null;
    if (hit) {
      const { axis, slot, geometryId } = hit.object.userData;
      const layer = this.objects.get(geometryId);
      const point = layer?.meta.kind === 'points'
        ? hit.object.localToWorld(new THREE.Vector3().fromBufferAttribute(hit.object.geometry.attributes.position, hit.index))
        : hit.point;
      const index = v.group.worldToLocal(point.clone()).toArray();
      result = {
        id: geometryId ?? v.slices[slot].id, kind: layer?.meta.kind ?? 'slice',
        index, coordinate: this.coordinates(index), world: point.toArray(),
        ...(layer?.meta.kind === 'points' || layer?.meta.kind === 'lines'
          ? { point: hit.index, value: layer.valueAt(hit.index, hit.segment), attributes: layer.pickPoint(hit.index) }
          : layer ? { face: hit.faceIndex, ...(layer.textureValues ? { value: layer.textureValue(hit.uv) }
            : layer.meta.per_face && layer.values ? { value: layer.valueAt(null, hit.faceIndex) } : {}) }
            : (() => {
              const probe = v._probe(hit);
              // displayed values; the control server replaces them with exact source values
              return { axis, sample: probe.idx, values: Object.fromEntries(probe.values.map((p) =>
                [p.name, Number.isFinite(p.value) ? p.value : null])),
              values_quality: Object.fromEntries(probe.values.map((p) => [p.name, p.quality])) };
            })()),
      };
    }
    this.selection = result;
    this.onSelect(result);
    return result;
  }

  async capture({ wait_for_detail = false, max_size = 1024, format = 'jpeg',
                  transparent = false, trim = false, padding = 12, colorbar = false,
                  dark_text = false, pixels = null } = {}) {
    if (!Number.isInteger(max_size) || !between(max_size, 64, 4096)) throw new Error('max_size must be 64–4096');
    if (!['jpeg', 'png', 'pdf'].includes(format)) throw new Error('format must be jpeg, png or pdf');
    if (format === 'pdf') {
      pixels ??= 2560;
      if (!this.makePdf) throw new Error('A PDF is made by the server, which this page does not have; save a PNG');
    }
    if (pixels !== null && (!Number.isInteger(pixels) || !between(pixels, 256, 8000))) throw new Error('pixels must be 256–8000');
    if (transparent && format === 'jpeg') throw new Error('Transparent backgrounds require PNG');
    if (!Number.isInteger(padding) || !between(padding, 0, 256)) throw new Error('padding must be 0–256');
    if (![true, false, 'only'].includes(colorbar)) throw new Error("colorbar must be true, false or 'only'");
    if (dark_text && !transparent) throw new Error('dark_text is for transparent images');
    const v = this.viewer;
    if (wait_for_detail) {
      await this.waitReady({ timeout: 10 }).catch((error) => {
        if (!error.message.startsWith('Page not ready')) throw error;  // else capture what is there
      });
    }
    if (this.failedPushes.length) {
      throw new Error('Dataset changes not shown on this page: '
        + this.failedPushes.map((f) => `revision ${f.revision} (${f.error})`).join(', ') + '; reload the page');
    }
    const failed = this.failed();
    if (failed.length) {  // an image without them would look complete
      throw new Error('Failed to load: ' + failed.map((f) => `${f.name} (${f.error})`).join(', ')
        + '; hide or remove them to capture without them');
    }
    if (pixels !== null) return this._picture({ pixels, format, transparent, trim, padding, colorbar, dark_text });
    const state = this.state();
    const ready = !state.pending.total && !this.failed().length;
    const source = document.createElement('canvas');
    const scale = Math.min(1, max_size / Math.max(v.canvas.width, v.canvas.height));
    const width = source.width = Math.max(1, Math.round(v.canvas.width * scale));
    const height = source.height = Math.max(1, Math.round(v.canvas.height * scale));
    const context = source.getContext('2d', { willReadFrequently: trim });
    const clearAlpha = v.renderer.getClearAlpha();
    let bar = null;
    try {
      v.darkText = dark_text;
      if (transparent || trim) v.renderer.setClearAlpha(0);
      v.render();
      context.drawImage(v.canvas, 0, 0, width, height);
      // the orientation widget is in a corner: trimming would stop at it
      v.axes.drawTo(context, v.canvas.clientWidth, v.canvas.clientHeight, width / v.canvas.clientWidth,
        { transparent, gizmo: !trim });
      v.axes.drawLabels(context, v.canvas.clientWidth, v.canvas.clientHeight, width / v.canvas.clientWidth,
        { transparent });
      const item = colorbar && colorbarItem(v, this);
      if (item) bar = { item, ink: darkBackground(v) ? '#e6e9ef' : '#222222' };
    } finally {
      v.darkText = false;
      v.renderer.setClearAlpha(clearAlpha);
      v.dirty = true;
    }
    const crop = trim ? contentBounds(context, width, height, padding) : null;
    let dest = source;
    if (crop) {
      dest = document.createElement('canvas');
      dest.width = crop.width;
      dest.height = crop.height;
      const output = dest.getContext('2d');
      if (!transparent) {
        output.fillStyle = '#' + v.renderer.getClearColor(new THREE.Color()).getHexString();
        output.fillRect(0, 0, dest.width, dest.height);
      }
      output.drawImage(source, crop.x, crop.y, crop.width, crop.height, 0, 0, dest.width, dest.height);
    }
    if (colorbar === 'only' && !bar) throw new Error('No colorbar is shown');
    if (bar) dest = this._withColorbar(colorbar === 'only' ? null : dest, dest.height, bar, width / v.canvas.clientWidth, transparent);
    return {
      image: dest.toDataURL('image/' + format, 0.85), format, width: dest.width,
      height: dest.height, transparent, crop, ready, state,
    };
  }

  // An image `pixels` long on its longer side (the colorbar comes on top), whatever the size of
  // the page: the slices are read as finely as it needs, then the scene is drawn again at that size.
  // As a PDF, the 3D scene is an image in it; axes, text, grid and colorbar are lines and text.
  async _picture({ pixels, format, transparent, trim, padding, colorbar, dark_text }) {
    const v = this.viewer, W = v.canvas.clientWidth, H = v.canvas.clientHeight;
    const options = { transparent, gizmo: !trim };
    // the part of the view to show, in CSS px, from the frame the page draws now
    const part = () => {
      const clearAlpha = v.renderer.getClearAlpha();
      try {
        v.darkText = dark_text;
        if (trim) v.renderer.setClearAlpha(0);
        v.render();
      } finally {
        v.darkText = false;
        v.renderer.setClearAlpha(clearAlpha);
        v.dirty = true;
      }
      if (!trim) return { x: 0, y: 0, width: W, height: H };
      const probe = document.createElement('canvas');
      probe.width = W;
      probe.height = H;
      const context = probe.getContext('2d', { willReadFrequently: true });
      context.drawImage(v.canvas, 0, 0, W, H);
      v.axes.drawTo(context, W, H, 1, options);
      v.axes.drawLabels(context, W, H, 1, options);
      return contentBounds(context, W, H, padding);
    };
    const scaleOf = (box) => pixels / Math.max(box.width, box.height);
    const alone = colorbar === 'only';
    if (alone && !colorbarItem(v, this)) throw new Error('No colorbar is shown');
    let ready = true;
    if (!alone) try {
      v.pictureScale = 4 * scaleOf(part());  // the scene is drawn up to 4 times larger, then reduced
      v.scheduleRefine(0);
      await this.waitReady({ timeout: 120 }).catch((error) => {
        if (!error.message.startsWith('Page not ready')) throw error;
        ready = false;  // with the slices as they are
      });
    } finally {
      v.pictureScale = null;
    }
    const state = this.state();
    const crop = part(), s = scaleOf(crop), bg = '#' + v.renderer.getClearColor(new THREE.Color()).getHexString();
    let image, bar = null, figure = null, dest = null;
    try {
      v.darkText = dark_text;
      // the colorbar alone is as tall as beside the picture, which is then not drawn
      image = alone ? { width: 0, height: Math.round(crop.height * s) } : v.picture(crop, s);
      const item = colorbar && colorbarItem(v, this);
      if (item) bar = { item, ink: darkBackground(v) ? '#e6e9ef' : '#222222' };
      const at = { ...options, origin: crop };
      const paint = (context, picture) => {
        v.axes.drawGrid(context, W, H, s, at);
        picture();
        v.axes.drawTo(context, W, H, s, at);
        v.axes.drawLabels(context, W, H, s, at);
      };
      if (format === 'pdf') figure = this._figure(alone ? null : paint, image, bar, s, transparent ? null : bg);
      else if (alone) dest = this._withColorbar(null, image.height, bar, s, transparent);
      else {
        dest = document.createElement('canvas');
        dest.width = image.width;
        dest.height = image.height;
        const context = dest.getContext('2d');
        if (!transparent) {
          context.fillStyle = bg;
          context.fillRect(0, 0, dest.width, dest.height);
        }
        paint(context, () => context.drawImage(image, 0, 0));
        if (bar) dest = this._withColorbar(dest, dest.height, bar, s, transparent);
      }
    } finally {
      v.darkText = false;
      v.render();
    }
    const encode = (canvas, type) => new Promise((resolve, reject) => {
      canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('The browser could not make an image this large'))), type, 0.92);
    });
    const blob = figure ? await this.makePdf(alone ? null : await encode(image, 'image/png'), figure) : await encode(dest, 'image/' + format);
    const url = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(blob);
    });
    const { width, height } = figure ?? dest;
    return { image: url, format, width, height, transparent, crop: trim ? crop : null, ready, state };
  }

  // What a PDF holds besides the picture (see figure.js), and where the picture goes. In pixels of
  // the picture; scale: of them per CSS px. Without `paint` the colorbar alone.
  _figure(paint, image, bar, scale, background) {
    const record = new Recorder();
    paint?.(record, () => record.image(0, 0, image.width, image.height));
    let { width, height } = image;
    if (bar) {
      record.setTransform(scale, 0, 0, scale, 0, 0);
      recordColorbar(record, bar.item, { height: this._barHeight(height, scale), font: this.viewer.axes.options.font_size, ink: bar.ink }, (size) => {
        const margin = 12, left = width / scale + margin;
        width += (size.width + 2 * margin) * scale;
        if (!paint) height = Math.round((size.height + 2 * margin) * scale);
        return { x: left, y: (height / scale - size.height) / 2 };
      });
    }
    return { width: Math.round(width), height, scale, background, ops: record.ops };
  }

  // The bar beside an image `height` pixels tall, in CSS px: with the text at its ends 90 % of the image.
  _barHeight(height, scale) {
    return Math.max(120, 0.9 * height / scale - colorbarExtra(this.viewer.axes.options.font_size));
  }

  // The colorbar of the page on the right of an image, or alone (image null) as tall as beside one
  // of that `height`. scale: image pixels per CSS pixel, so its text is as large as that of the axes.
  _withColorbar(image, height, { item, ink }, scale, transparent) {
    const bar = document.createElement('canvas'), margin = Math.round(12 * scale);
    const bg = '#' + this.viewer.renderer.getClearColor(new THREE.Color()).getHexString();
    drawColorbar(bar, item, { height: this._barHeight(height, scale), font: this.viewer.axes.options.font_size, dpr: scale, ink,
      halo: transparent ? null : bg });
    const left = image ? image.width : 0, out = document.createElement('canvas');
    out.width = left + bar.width + 2 * margin;
    out.height = Math.max(image ? height : 0, bar.height + 2 * margin);
    const context = out.getContext('2d');
    if (!transparent) {
      context.fillStyle = bg;
      context.fillRect(0, 0, out.width, out.height);
    }
    if (image) context.drawImage(image, 0, Math.round((out.height - height) / 2));
    context.drawImage(bar, left + margin, Math.round((out.height - bar.height) / 2));
    return out;
  }

  // Requests of the embed bridge, the comparison page and the server (for one page).
  // Arguments are checked strictly: a wrong shape is an error, never a silent no-op.
  command(action, args = {}) {
    const take = (allowed, hint) => {
      if (!args || typeof args !== 'object' || Array.isArray(args)) throw new Error(`${action}: arguments must be an object`);
      const extra = Object.keys(args).filter((key) => !allowed.includes(key));
      if (extra.length) throw new Error(`${action}: unknown argument ${extra.join(', ')}; ${hint}`);
      return args;
    };
    switch (action) {
      case 'get_state':
        take([], 'getState() takes no arguments');
        return this.state();
      case 'update_scene': {
        const { patch, missing = 'error', origin = null, source = 'command' } = take(
          ['patch', 'missing', 'origin', 'source'], 'use updateScene(patch, {missing, origin})');
        if (!patch || typeof patch !== 'object' || Array.isArray(patch)) {
          throw new Error('update_scene needs {patch: {...}}: use updateScene(patch, {missing, origin})');
        }
        if (!['command', 'link'].includes(source)) throw new Error('source must be command or link');
        return this.apply(patch, { source, origin, missing, settle: source === 'link' ? 150 : 0 });
      }
      case 'wait_ready': {
        const { revision = 0, timeout = 30 } = take(['revision', 'timeout'], 'use waitReady({timeout})');
        return this.waitReady({ revision, timeout });
      }
      case 'convert_coordinates': {
        const { position, from = 'index', to = 'coordinate' } = take(['position', 'from', 'to'],
          'use convertCoordinates(position, {from, to})');
        return this.coordinates(position, from, to);
      }
      case 'pick': {
        const { x, y } = take(['x', 'y'], 'pick takes {x, y} in [0, 1]');
        return this.pick(x, y);
      }
      case 'capture':
        return this.capture(take(['wait_for_detail', 'max_size', 'format', 'transparent', 'trim', 'padding', 'colorbar', 'dark_text', 'pixels'],
          'use capture({max_size, pixels, format, transparent, trim, padding, colorbar, dark_text})'));
      default: throw new Error('Unknown command: ' + action);
    }
  }
}
