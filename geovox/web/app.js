import { Connection, fetchPieces, parseFrame, pieces } from './protocol.js';
import { GeovoxViewer, SLICE_KEY } from './viewer.js';
import { SceneState } from './scene.js';
import { geometryProgress } from './geometry.js';
import { colorbarItem, itemKey, drawColorbar } from './colorbar.js';
import { darkBackground } from './axes.js';

// The page is a display of the server's data: it shows what the server pushes and keeps
// its own view (camera, slices, styles). Every view change goes through scene.apply()
// or is reported by the viewer's input handling; the panel only shows the state.

const $ = (sel) => document.querySelector(sel);
const AXES = ['x', 'y', 'z'];
const fmt = (v) => (Number.isFinite(v)
  ? v.toLocaleString('en-US', { maximumSignificantDigits: 6, useGrouping: false })
  : String(v));

let viewer = null;
let init = null;
let scene = null;
let commandQueue = Promise.resolve();  // requests: panel, embed, server commands for this page
let pushQueue = Promise.resolve();     // the dataset's pushes, handled in order
let firstPreview = false;
let connected = false;  // as last told to an embedding page
let statusText = 'Connecting…';
let performanceText = '';
const openSections = { layers: true, slices: true };
const pending = [];   // frames that arrive before the viewer is built
const stats = { slices: 0 };
const params = new URLSearchParams(location.search);
const requestedPane = params.get('pane');
const pane = /^(left|right|view-[1-9]\d*)$/.test(requestedPane) ? requestedPane : 'main';
const embedded = location.pathname.endsWith('/embed.html');
const inComparison = !embedded && pane !== 'main' && window.parent !== window;
// Cross-origin hosts must pass parent_origin for the server to check against its allowlist.
// A comparison page drives its panes through the same bridge.
const embedOrigin = embedded && window.parent !== window ? params.get('parent_origin') ?? location.origin
  : inComparison ? location.origin : null;
let controls = params.get('controls') !== '0';  // Settings and the keys that change the display; also Viewer(controls=False)
// embed options: which Settings sections to show, and whether the viewer takes keys
// sections: layers, slices, geometry, view, clip, volume, colorbar, axes, export, shortcuts, details
const sections = params.get('sections') === null ? null : new Set(params.get('sections').split(',').filter(Boolean));
let volumeUsed = Boolean(sections?.has('volume'));  // its settings appear once it has been switched on
const keyboard = params.get('keyboard') !== '0';
const rendering = Boolean(params.get('render'));  // headless render_scene page
// A page inside another page (Jupyter, embedViewer, an exported file in an iframe) takes the
// pointer once clicked, so that the page around scrolls over it; ?activate=0: at once.
const clickToActivate = !rendering && !inComparison && window.parent !== window && params.get('activate') !== '0';
const storeKey = `geovox:view:${location.pathname}:${pane}`;

function postEmbed(message) {
  if (embedOrigin) window.parent.postMessage(message, embedOrigin);
}

const embedCommands = new Set(['get_state', 'update_scene', 'wait_ready', 'pick', 'convert_coordinates', 'capture']);
if (embedOrigin) {
  window.addEventListener('message', (event) => {
    if (event.origin !== embedOrigin || event.source !== window.parent) return;
    const { type, id, action, args } = event.data ?? {};
    if (type !== 'geovox:embed-command' || typeof id !== 'string') return;
    if (action === 'send') {  // to the server's on_message callbacks; not queued behind commands
      sendMessage(args?.message).then((result) => postEmbed({ type: 'geovox:embed-result', id, result }),
        (error) => postEmbed({ type: 'geovox:embed-result', id, error: error.message }));
      return;
    }
    // a large picture may wait for its slices: the commands after it do not
    const last = commandQueue, large = action === 'capture' && (args?.pixels || args?.format === 'pdf');
    const run = last.then(async () => {
      try {
        if (!firstPreview) throw new Error('Viewer is not ready');
        if (!embedCommands.has(action)) throw new Error(`Unknown embed command ${action}; use the methods of embedViewer()`);
        const result = await scene.command(action, args ?? {});
        postEmbed({ type: 'geovox:embed-result', id, result });
      } catch (error) {
        postEmbed({ type: 'geovox:embed-result', id, error: error.message });
      }
    });
    if (!large) commandQueue = run;
  });
}

// Messages to the server's on_message callbacks. The reply comes after the pushes the
// callback made, and is handled in the push queue: when send() resolves, the page has them.
const messageReplies = new Map();
let messageCount = 0;
function sendMessage(message) {
  return new Promise((resolve, reject) => {
    if (!firstPreview || !connected) throw new Error('Viewer is not connected');
    const id = String(++messageCount);
    messageReplies.set(id, { resolve, reject });
    conn.send({ type: 'message', id, message: message ?? null });
  });
}
function messageReply(m) {
  const entry = messageReplies.get(m.id);
  if (!entry) return;
  messageReplies.delete(m.id);
  if (m.error) entry.reject(new Error(m.error));
  else entry.resolve(m.result);
}

// tells the embedding page that this page loaded (else it retries: the server may be down)
postEmbed({ type: 'geovox:embed-loaded' });

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k in e) e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...children);
  return e;
}

function gpuName() {
  const gl = viewer.renderer.getContext();
  const ext = gl.getExtension('WEBGL_debug_renderer_info');
  const name = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
  return name.replace(/^ANGLE \(|\)$/g, '').replace(/\s*\(0x[0-9A-Fa-f]+\)/, '').split(' Direct3D')[0];
}

function section(id, name, content) {
  const details = el('details', { id, className: 'section', open: openSections[id] ?? false },
    el('summary', {}, name), content);
  if (!content.classList.contains('section-content')) content.classList.add('section-content');
  return details;
}

let geometryStale = false;  // the list of objects changed while the panel was closed
function setPanelOpen(open, { focus = false, announce = false } = {}) {
  const panel = $('#panel');
  const toggle = $('#settings-toggle');
  panel.hidden = !open || !controls;
  if (geometryStale) syncGeometryPanel();
  toggle.hidden = inComparison || open || !controls;
  toggle.setAttribute('aria-expanded', String(open));
  if (focus && open) $('#settings-close').focus();
  if (focus && !open && !inComparison) toggle.focus();
  if (announce && inComparison) {
    window.parent.postMessage({ type: 'geovox:settings-closed' }, location.origin);
  }
}

// Meshes can take a while on a slow link: say what is downloading and how far it is.
let loadingFrame = 0;
geometryProgress.onChange = () => {
  if (loadingFrame) return;
  loadingFrame = requestAnimationFrame(() => {
    loadingFrame = 0;
    const box = $('#loading');
    const current = [...geometryProgress.items.values()];
    // objects of this page that should show: loaded, loading or still queued
    const wanted = scene ? [...scene.objects.values()].filter((l) => l.meta.visible && !l.error) : [];
    const queued = wanted.filter((l) => !l.object);
    box.hidden = !current.length && !queued.length;
    if (box.hidden) return;
    const mb = (n) => (n / 2 ** 20).toFixed(1);
    const total = wanted.reduce((s, l) => s + (l.meta.nbytes ?? 0), 0);
    const loaded = wanted.filter((l) => l.object).reduce((s, l) => s + (l.meta.nbytes ?? 0), 0)
      + current.reduce((s, i) => s + i.loaded, 0);
    const now = current.map((i) => `${i.name} ${mb(i.loaded)} / ${mb(i.total)} MB`).join(', ');
    box.replaceChildren(
      `Loading geometry ${Math.min(wanted.length - queued.length + 1, wanted.length)}/${wanted.length}${now ? ': ' + now : ''}`
      + ` · total ${mb(loaded)} / ${mb(total)} MB`,
      el('progress', { max: total || 1, value: loaded }));
  });
};

// The colorbar: right side, 3/4 of the view height with the bar itself centered.
// Hidden in grid panes (CSS) and when none is chosen; redrawn only when it changes.
let colorbarKey = '';
function updateColorbar() {
  const canvas = $('#colorbar');
  const item = colorbarItem(viewer, scene);
  const dpr = window.devicePixelRatio || 1;
  const height = Math.round(0.75 * window.innerHeight);
  const ink = darkBackground(viewer) ? '#e6e9ef' : '#222222';
  const key = itemKey(item) + `|${dpr}|${height}|${ink}`;
  if (key === colorbarKey) return;
  colorbarKey = key;
  canvas.hidden = !item;
  if (!item) return;
  const bg = init.view.bg ?? '#ffffff';
  const bar = drawColorbar(canvas, item, { height, dpr, ink, halo: bg });
  canvas.style.top = Math.round((window.innerHeight - bar.height) / 2 - bar.titleSpace) + 'px';
}

// Save the view as a figure: PNG, transparent background, cropped to the content.
// Read again for every image: a page around this one can change them too.
// theme: text for the page's background, else dark; pixels: of the longer side
const IMAGE_PIXELS = [[640, '480p'], [960, '540p'], [1280, '720p'], [1920, '1080p'], [2560, '2K'], [3840, '4K'], [7680, '8K']];
const imageOptions = { colorbar: true, theme: false, pixels: 2560 };
function readImageOptions() {
  try { Object.assign(imageOptions, JSON.parse(localStorage['geovox:image'] ?? '{}')); } catch { /* no storage */ }
  if (!IMAGE_PIXELS.some(([n]) => n === imageOptions.pixels)) imageOptions.pixels = 2560;
}
readImageOptions();
function keepImageOptions() {
  try { localStorage['geovox:image'] = JSON.stringify(imageOptions); } catch { /* no storage */ }
}

// format: 'pdf' or 'png'; alone: the colorbar without the scene
let savingImage = false;
async function saveImage(format, alone = false) {
  if (!scene || savingImage) return;
  readImageOptions();
  const buttons = [...document.querySelectorAll('#panel .save-image')];
  const button = buttons.find((b) => b.dataset.format === (alone ? 'colorbar' : format)), label = button?.textContent;
  savingImage = true;
  buttons.forEach((b) => { b.disabled = true; });
  if (button) button.textContent = 'Saving…';
  try {
    const shot = await scene.capture({ wait_for_detail: true, format, transparent: true, trim: true, padding: 12,
      colorbar: alone ? 'only' : imageOptions.colorbar, dark_text: !imageOptions.theme,
      pixels: imageOptions.pixels });
    const url = URL.createObjectURL(await (await fetch(shot.image)).blob());
    el('a', { href: url, download: `${fileStem()}${alone ? '-colorbar' : ''}.${format}` }).click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    if (!shot.ready) setStatus('Saved, but not every slice had loaded in full resolution', true);
  } catch (error) {
    setStatus(`Image not saved: ${error.message}`, true);
  } finally {
    savingImage = false;
    buttons.forEach((b) => { b.disabled = false; });
    if (button) button.textContent = label;
    syncColorbarPanel();
  }
}

// ---- Large data to the server, in parts (one message is limited), under a name of its own
let uploads = 0;
async function upload(blob) {
  const id = `u${++uploads}`, part = 6 * 2 ** 20;
  for (let at = 0; at < blob.size; at += part) {
    const url = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(blob.slice(at, at + part));
    });
    conn.send({ type: 'upload', id, data: url.slice(url.indexOf(',') + 1) });
  }
  return id;
}

// The server makes the PDF of a picture (null: none) and what is drawn over it; the page fetches the file.
const figureReplies = new Map();
async function makePdf(picture, figure) {
  if (!connected) throw new Error('not connected to the server');
  const id = picture ? await upload(picture) : `u${++uploads}`;
  const reply = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('the server did not answer')), 120000);
    figureReplies.set(id, (m) => {
      clearTimeout(timer);
      if (m.error) reject(new Error(m.error));
      else resolve(m);
    });
    conn.send({ type: 'figure', id, figure });
  }).finally(() => figureReplies.delete(id));
  const response = await fetch(`./export/${reply.key}`);
  if (!response.ok) throw new Error('the PDF could not be fetched from the server');
  return response.blob();
}

function fileStem() {
  const now = new Date();  // in local time
  const stamp = new Date(now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 19).replace(/[-:T]/g, '');
  return `${String(init.name || 'geovox').replace(/[^\w.-]+/g, '_')}-${stamp}`;
}

// ---- Save HTML: the server builds the file for this page's view, the browser downloads it
const EXPORT_BYTES = { u8: 1, label: 1, u16: 2, f2: 2, f4: 4, rgba: 4 };  // per sample
const exportOptions = { count: 1, bits: 8 };
let exporting = false;

// the current positions, plus `count` spread evenly along each axis that shows a slice
function exportStops(count) {
  const stops = {};
  viewer.sliceAxes.forEach((axis, slot) => {
    const at = stops[AXES[axis]] ??= new Set();
    at.add(viewer.pos[slot]);
    if (count > 1 && viewer.meshes[slot].visible) {
      for (let i = 0; i < count; i++) at.add(Math.round((i + 0.5) / count * init.shape[axis] - 0.5));
    }
  });
  return Object.fromEntries(Object.entries(stops).map(([axis, at]) => [axis, [...at].sort((a, b) => a - b)]));
}

function syncExport() {
  const button = $('#save-html');
  if (!button) return;
  button.disabled = exporting;
  button.textContent = exporting ? 'Preparing…' : 'Save HTML';
  const perSample = viewer.layers.reduce((n, l) => n + (l.encoding === 'u8' ? exportOptions.bits / 8 : EXPORT_BYTES[l.encoding] ?? 4), 0);
  const samples = Object.entries(exportStops(exportOptions.count)).reduce((n, [axis, at]) =>
    n + at.length * init.shape.reduce((p, size, a) => (a === AXES.indexOf(axis) ? p : p * size), 1), 0);
  const meshes = [...scene.objects.values()].reduce((n, o) => n + (o.meta.nbytes ?? 0), 0);
  const size = 0.7 + (samples * perSample + meshes) * 4 / 3 / 1e6;  // before compression
  $('#export-size').textContent = `At most about ${size < 10 ? size.toFixed(1) : Math.round(size)} MB`;
}

function saveHtml() {
  if (exporting) return;
  if (!connected) {
    setStatus('Not connected to the server', true);
    return;
  }
  exporting = true;
  syncExport();
  conn.send({ type: 'export_html', slices: exportStops(exportOptions.count), bits: exportOptions.bits, scene: scene.localPatch() });
}

function exportReady(m) {
  exporting = false;
  syncExport();
  if (m.error) setStatus(`HTML not saved: ${m.error}`, true);
  else el('a', { href: `./export/${m.key}`, download: `${fileStem()}.html` }).click();
}

window.addEventListener('keydown', (event) => {
  if (!keyboard || event.target.closest?.('input, select, textarea, [contenteditable]')) return;
  // Ctrl/⌘+S stays the browser's (and a host's own saving)
  if (event.key === 's' && !event.ctrlKey && !event.metaKey && !event.altKey && viewer?.active !== false) {
    event.preventDefault();
    saveImage('png');
  }
});

$('#settings-toggle').addEventListener('click', () => setPanelOpen(true, { focus: true }));
$('#drag-off').addEventListener('click', () => runUpdate({ interaction: { drag_mode: false } }));
$('#settings-close').addEventListener('click', () => setPanelOpen(false, { focus: true, announce: true }));
window.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && !$('#panel').hidden) {
    event.preventDefault();
    setPanelOpen(false, { focus: true, announce: true });
  } else if (event.key === 'Escape' && clickToActivate && viewer?.active) {
    viewer.setActive(false);
  }
});

// ------------------------------------------------------------------ panel
// Built when what it lists changes (layers, slices, objects); otherwise syncPanel only
// updates the values of its controls from the state.
const shown = (name) => !sections || sections.has(name);

function buildPanel() {
  const panel = $('#panel-content');
  for (const details of panel.querySelectorAll('details')) openSections[details.id] = details.open;
  const focused = panelFocus(panel);
  panel.replaceChildren();

  const volume = viewer.layers.length > 0;  // else only points and meshes
  // most used first; what an option that is off would set stays out of sight
  if (shown('layers') && volume) {
    const layers = el('div');
    viewer.layers.forEach((layer) => {
      const k = layer.id;
      const update = (change) => runUpdate({ layers: [{ name: layer.name, ...change }] });
      const s = el('div', { className: 'layer' });
      s.append(el('label', { className: 'head row' },
        el('input', { type: 'checkbox', id: `layer-visible-${k}`, onchange: (e) => update({ visible: e.target.checked }) }),
        el('span', {}, layer.name), el('span', { className: 'muted' }, ` ${layer.encoding}`)));
      const colors = layer.encoding === 'rgba';  // RGB(A) volume: stored colors, no cmap / clim
      if (!colors) {
        s.append(el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'cmap'),
          el('select', { id: `layer-cmap-${k}`, 'aria-label': `${layer.name} colormap`, onchange: (e) => update({ cmap: e.target.value }) })));
        const lo = el('input', { type: 'number', step: 'any', id: `layer-lo-${k}`, 'aria-label': `${layer.name} color minimum` });
        const hi = el('input', { type: 'number', step: 'any', id: `layer-hi-${k}`, 'aria-label': `${layer.name} color maximum` });
        const apply = () => {
          if (lo.value !== '' && hi.value !== '' && +lo.value <= +hi.value) update({ clim: [+lo.value, +hi.value] });
        };
        lo.addEventListener('input', apply);
        hi.addEventListener('input', apply);
        // drag on the "clim" label: horizontal = shift window, vertical = widen/narrow
        const lbl = el('span', { className: 'lbl drag', title: 'drag: ←→ shift, ↑↓ contrast' }, 'clim');
        lbl.addEventListener('pointerdown', (ev) => {
          lbl.setPointerCapture(ev.pointerId);
          const x0 = ev.clientX, y0 = ev.clientY, [a, b] = viewer.layers[k].clim;
          const span = Math.max(layer.range[1] - layer.range[0], 1e-12);
          const move = (e) => {
            const shift = (e.clientX - x0) / 300 * span;
            const grow = Math.exp((e.clientY - y0) / 150);
            const c = (a + b) / 2 + shift, h = (b - a) / 2 * grow;
            update({ clim: [c - h, c + h] });
          };
          const up = () => { lbl.removeEventListener('pointermove', move); lbl.removeEventListener('pointerup', up); };
          lbl.addEventListener('pointermove', move);
          lbl.addEventListener('pointerup', up);
        });
        s.append(el('div', { className: 'row' }, lbl, lo, hi));
      }
      s.append(el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'interp'),
        el('select', { id: `layer-interp-${k}`, 'aria-label': `${layer.name} interpolation`, onchange: (e) => update({ interp: e.target.value }) },
          ...['linear', 'nearest'].map((m) => el('option', { value: m }, m)))));
      if (!colors) s.append(el('div', { className: 'muted' }, `range [${fmt(layer.range[0])}, ${fmt(layer.range[1])}]`));
      s.append(el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'alpha'),
        el('input', { type: 'range', min: 0, max: 1, step: 0.01, id: `layer-alpha-${k}`,
          'aria-label': `${layer.name} opacity`, oninput: (e) => update({ alpha: +e.target.value }) })));
      if (!colors) s.append(el('label', { className: 'row' },
        el('input', { type: 'checkbox', id: `layer-excpt-${k}`, onchange: (e) => update({ excpt: e.target.checked ? 'min' : null }) }),
        el('span', {}, 'Transparent ≤ clim min')));
      layers.append(s);
    });
    panel.append(section('layers', 'Layers', layers));
  }
  if (shown('slices') && volume) {
    const sec = el('div');
    const counts = [0, 0, 0];
    const ordinals = [0, 0, 0];
    for (const axis of viewer.sliceAxes) counts[axis]++;
    viewer.sliceAxes.forEach((axis, slot) => {
      const ordinal = ++ordinals[axis];
      const name = scene.axes[axis].name + (counts[axis] > 1 ? ` ${ordinal}` : '');
      const max = init.shape[axis] - 1;
      const id = viewer.sliceIds[slot];
      const move = (e) => runUpdate({ slices: [{ id, index: Math.min(Math.max(Math.round(+e.target.value), 0), max) }] });
      const label = { id: `pos-${slot}`, 'aria-label': `${name} slice position`, onchange: move };
      const num = init.stops  // an exported page: the positions it holds
        ? el('select', { ...label, disabled: init.stops[axis].length < 2 }, ...init.stops[axis].map((k) => el('option', { value: k }, k)))
        : el('input', { type: 'number', min: 0, max, ...label });
      const vis = el('input', { type: 'checkbox', id: `vis-${slot}`, 'aria-label': `Show ${name} slice`,
        onchange: (e) => runUpdate({ slices: [{ id, visible: e.target.checked }] }) });
      sec.append(el('div', { className: 'row' }, vis, el('span', { className: 'lbl axis-name', title: name }, name), num,
        el('span', { className: 'muted' }, `/ ${max}`)));
    });
    sec.append(el('label', { className: 'row' },
      el('input', { type: 'checkbox', id: 'drag-mode', onchange: (e) => runUpdate({ interaction: { drag_mode: e.target.checked } }) }),
      `Move slices with a plain drag (else ${SLICE_KEY.label} + drag)`));
    sec.append(el('label', { className: 'row' },
      el('input', { type: 'checkbox', id: 'lines', onchange: (e) => runUpdate({ interaction: { intersection_lines: e.target.checked } }) }),
      'Intersection lines'));
    if (!init.stops) sec.append(el('label', { className: 'row' },
      el('input', { type: 'checkbox', id: 'full-res-drag',
        title: 'While dragging, wait for each full-resolution slice instead of showing the preview (fast with local or in-memory data)',
        onchange: (e) => runUpdate({ interaction: { full_res_drag: e.target.checked } }) }),
      'Full resolution while dragging'));
    sec.append(el('label', { className: 'row' },
      el('input', { type: 'checkbox', id: 'probe', onchange: (e) => runUpdate({ interaction: { probe: e.target.checked } }) }),
      'Show values under the pointer'));
    sec.append(el('label', { className: 'row' },
      el('input', { type: 'checkbox', id: 'pick', onchange: (e) => runUpdate({ interaction: { pick: e.target.checked } }) }),
      'Show the clicked position'));
    panel.append(section('slices', 'Slices', sec));
  }
  if (shown('geometry') && scene.objects.size) panel.append(section('geometry', 'Geometry', el('div', { id: 'geometry-panel' })));
  const view = [], axesBar = [], help = [];
  if (shown('view')) {
    const scale = (a) => el('input', { type: 'number', step: 'any', id: `scale-${a}`, 'aria-label': `Stretch ${AXES[a]}`,
      title: 'display stretch of this axis; negative flips it',
      onchange: (e) => {
        const s = viewer.axisScales.slice();
        if (+e.target.value) s[a] = +e.target.value;
        runUpdate({ camera: { axis_scales: s } });
      } });
    view.push(
      el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'stretch'),
        ...[0, 1, 2].flatMap((a) => [el('span', { className: 'muted' }, AXES[a]), scale(a)])),
      el('button', { type: 'button', onclick: () => viewer.resetView() }, 'Reset view'));
  }
  if (shown('clip')) {
    // a box of sample ranges; an empty field: no limit on that side
    const range = (name) => {
      const read = () => {
        const lo = $(`#clip-${name}-lo`).value, hi = $(`#clip-${name}-hi`).value;
        if (lo === '' && hi === '') return null;
        return [lo === '' ? null : +lo, hi === '' ? null : +hi];
      };
      const input = (side) => el('input', { type: 'number', step: 'any', id: `clip-${name}-${side}`, placeholder: side === 'lo' ? 'min' : 'max',
        'aria-label': `Clip ${name} ${side === 'lo' ? 'minimum' : 'maximum'}`,
        onchange: () => runUpdate({ clip: { [name]: read() } }) });
      return el('div', { className: 'row' }, el('span', { className: 'lbl' }, name), input('lo'), input('hi'));
    };
    view.push(
      el('label', { className: 'row' }, el('input', { type: 'checkbox', id: 'clip-enabled',
        onchange: (e) => runUpdate({ clip: { enabled: e.target.checked } }) }), 'Clip the scene to a box'),
      el('div', { className: 'sub', id: 'clip-options' }, range('x'), range('y'), range('z'),
        el('label', { className: 'row' }, el('input', { type: 'checkbox', id: 'clip-slices',
          onchange: (e) => runUpdate({ clip: { slices: e.target.checked } }) }), 'Clip the slices too')));
  }
  if (shown('volume') && volume && !init.stops) {  // needs every sample: not in an exported page
    const num = (id, label, min, max, step, read) => el('label', { className: 'row' }, el('span', { className: 'lbl' }, label),
      el('input', { type: 'number', id, min, max, step, 'aria-label': `Volume rendering ${label}`,
        onchange: () => runUpdate({ volume: read() }) }));
    const ramp = () => ({ opacity: [+$('#volume-lo').value, +$('#volume-hi').value] });
    view.push(
      el('div', { id: 'volume-box' },
        el('label', { className: 'row' }, el('input', { type: 'checkbox', id: 'volume-enabled',
          onchange: (e) => runUpdate({ volume: { enabled: e.target.checked } }) }), 'Render the volume'),
        el('div', { className: 'sub', id: 'volume-options' },
          el('div', { className: 'row', title: 'opacity rises from the first to the second fraction of the clim range' },
            el('span', { className: 'lbl' }, 'ramp'),
            ...['lo', 'hi'].map((side) => el('input', { type: 'number', id: `volume-${side}`, min: 0, max: 1, step: 0.05,
              'aria-label': `Volume rendering opacity ramp ${side === 'lo' ? 'start' : 'end'}`, onchange: () => runUpdate({ volume: ramp() }) }))),
          num('volume-density', 'density', 0.01, 100, 0.05, () => ({ density: +$('#volume-density').value })),
          el('label', { className: 'row' }, el('input', { type: 'checkbox', id: 'volume-symmetric',
            onchange: (e) => runUpdate({ volume: { symmetric: e.target.checked } }) }), 'Symmetric (by |amplitude|)'),
          el('label', { className: 'row' }, el('input', { type: 'checkbox', id: 'volume-invert',
            onchange: (e) => runUpdate({ volume: { invert: e.target.checked } }) }), 'Low values opaque'))));
  }
  if (view.length) panel.append(section('view', 'View', el('div', {}, ...view)));
  if (shown('colorbar')) {
    axesBar.push(el('div', { className: 'row', id: 'colorbar-panel' }));
  }
  if (shown('axes')) {
    const axes = (change) => runUpdate({ axes: change });
    const toggle = (id, key, text) => el('label', { className: 'row' },
      el('input', { type: 'checkbox', id, onchange: (e) => axes({ [key]: e.target.checked }) }), text);
    axesBar.push(
      toggle('axes-visible', 'visible', 'Show axes'),
      el('div', { className: 'sub', id: 'axes-options' },
        el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'numbers'),
          el('select', { id: 'axes-labels', 'aria-label': 'Axis numbers', onchange: (e) => axes({ labels: e.target.value }) },
            el('option', { value: 'coordinate' }, 'coordinates'), el('option', { value: 'index' }, 'sample indices'))),
        volume ? toggle('axes-badges', 'badges', 'Slice position labels') : '',
        toggle('axes-ticks', 'ticks', 'Ticks and axis names'),
        volume ? toggle('axes-outlines', 'outlines', 'Slice outlines') : '',
        toggle('axes-frame', 'frame', 'Box frame'),
        toggle('axes-grid', 'grid', 'Grid on back faces'),
        toggle('axes-gizmo', 'gizmo', 'Orientation widget')));
  }
  if (axesBar.length) {
    panel.append(section('axes', !shown('axes') ? 'Colorbar' : !shown('colorbar') ? 'Axes' : 'Axes and colorbar', el('div', {}, ...axesBar)));
  }
  if (shown('export')) {
    const option = (key, label, choices) => el('label', { className: 'row' }, el('span', {}, label),
      el('select', { onchange: (e) => {
        exportOptions[key] = +e.target.value;
        syncExport();
      } }, ...choices.map(([value, text]) => el('option', { value, selected: value === exportOptions[key] }, text))));
    const image = (key, label, title = '') => el('label', { className: 'row', title }, el('input', { type: 'checkbox', id: `image-${key}`,
      checked: imageOptions[key], onchange: (e) => {
        imageOptions[key] = e.target.checked;
        keepImageOptions();
      } }), label);
    const save = (format, label, extra) => el('button', { type: 'button', className: 'save-image', 'data-format': format, onclick: () => saveImage(format), ...extra }, label);
    panel.append(section('export', init.stops ? 'Save image' : 'Save', el('div', {},
      el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'image'),
        init.stops ? '' : save('pdf', 'PDF', { title: 'Save as a PDF. Axes, text and colorbar stay sharp at any size and can be edited; the 3D scene is an image' }),
        save('png', 'PNG', { title: 'Save as a PNG. Shortcut: s or Ctrl+S' }),
        save('colorbar', 'Colorbar', { id: 'save-colorbar', onclick: () => saveImage(init.stops ? 'png' : 'pdf', true),
          title: init.stops ? 'The colorbar alone, as a PNG' : 'The colorbar alone, as a PDF: sharp at any size, with text that can be edited' })),
      el('div', { className: 'muted' }, 'Transparent background, empty margins trimmed.'),
      el('label', { className: 'row', title: 'Pixels of the longer side; the slices are read as finely as that needs' }, el('span', {}, 'resolution'),
        el('select', { id: 'image-pixels', onchange: (e) => {
          imageOptions.pixels = +e.target.value;
          keepImageOptions();
        } }, ...IMAGE_PIXELS.map(([n, name]) => el('option', { value: n, selected: n === imageOptions.pixels }, `${n} px (${name})`)))),
      image('colorbar', 'With the colorbar'), image('theme', 'Text color as shown here', 'Off: dark text, for a light page'),
      ...(init.stops ? [] : [
        el('div', { className: 'row' }, el('button', { type: 'button', id: 'save-html', onclick: () => saveHtml() }, 'Save HTML'),
          el('span', { className: 'muted', id: 'export-size' })),
        el('div', { className: 'muted' }, 'This view as one file that opens without Python or a server. It contains the data shown.'),
        volume ? option('count', 'slices', [[1, 'current positions'], ...[5, 10, 20, 40].map((n) => [n, `+ ${n} along each axis`])]) : '',
        viewer.layers.some((l) => l.encoding === 'u8') ? option('bits', 'values', [[8, '8 bit'], [16, '16 bit (larger)']]) : '',
      ]))));
  }
  if (shown('shortcuts') && keyboard) {
    help.push(el('div', { className: 'muted' },
      'Left drag: rotate · Right / middle drag, Space + drag: pan · Wheel: zoom'
        + (volume ? ` · ${SLICE_KEY.label} + drag: move slice` : '') + ' · r: reset view · z/Z: stretch z · s: save PNG'));
  }
  if (shown('details')) {
    help.push(
      el('div', { className: 'muted' }, init.shape.map(fmt).join(' × ')),
      el('div', { className: 'muted' }, gpuName()),
      init.stops ? '' : el('div', { className: 'muted', id: 'status' }, statusText),
      el('div', { className: 'muted', id: 'perf' }, performanceText));
  }
  if (help.length) panel.append(section('help', 'Help', el('div', {}, ...help)));
  syncPanel();
  restorePanelFocus(panel, focused);
}

// After a rebuild, give the keyboard focus back to the same control (by id or aria-label).
function panelFocus(panel) {
  const a = document.activeElement;
  if (!a || !panel.contains(a)) return null;
  const selector = a.id ? `#${CSS.escape(a.id)}`
    : a.getAttribute('aria-label') ? `[aria-label="${CSS.escape(a.getAttribute('aria-label'))}"]` : null;
  return selector && { selector };
}

function restorePanelFocus(panel, focused) {
  const e = focused && panel.querySelector(focused.selector);
  if (e) e.focus({ preventScroll: true });
}

// Show the state in the panel. A control the user is editing (focused, change from the
// panel) is left alone.
function syncPanel(patch = null, source = null) {
  if (!viewer) return;
  const set = (id, prop, value) => {
    const e = document.getElementById(id);
    if (!e || (source === 'panel' && e === document.activeElement) || e[prop] === value) return;
    e[prop] = value;
  };
  syncExport();
  viewer.sliceAxes.forEach((axis, slot) => {
    set(`pos-${slot}`, 'value', String(viewer.pos[slot]));
    set(`vis-${slot}`, 'checked', viewer.meshes[slot].visible);
  });
  set('lines', 'checked', viewer.shared.uShowLines.value);
  set('full-res-drag', 'checked', viewer.fullResDrag);
  viewer.axisScales.forEach((s, a) => set(`scale-${a}`, 'value', String(s)));
  set('probe', 'checked', viewer.probeEnabled);
  set('pick', 'checked', viewer.showPick);
  syncReadout();
  const axes = viewer.axes.options;
  for (const key of ['visible', 'badges', 'ticks', 'outlines', 'frame', 'grid', 'gizmo']) set(`axes-${key}`, 'checked', axes[key]);
  set('axes-labels', 'value', axes.labels);
  const clip = viewer.clip;
  set('clip-enabled', 'checked', clip.enabled);
  set('clip-slices', 'checked', clip.slices);
  ['x', 'y', 'z'].forEach((name) => {
    set(`clip-${name}-lo`, 'value', String(clip[name]?.[0] ?? ''));
    set(`clip-${name}-hi`, 'value', String(clip[name]?.[1] ?? ''));
  });
  const vr = viewer.volume.options;
  set('volume-enabled', 'checked', vr.enabled);
  set('volume-lo', 'value', String(vr.opacity[0]));
  set('volume-hi', 'value', String(vr.opacity[1]));
  set('volume-density', 'value', String(vr.density));
  set('volume-symmetric', 'checked', vr.symmetric);
  set('volume-invert', 'checked', vr.invert);
  set('axes-options', 'hidden', !axes.visible);
  set('clip-options', 'hidden', !clip.enabled);
  volumeUsed ||= vr.enabled;
  set('volume-box', 'hidden', !volumeUsed);
  set('volume-options', 'hidden', !vr.enabled);
  viewer.layers.forEach((layer, k) => {
    set(`layer-visible-${k}`, 'checked', layer.visible);
    const select = document.getElementById(`layer-cmap-${k}`);
    if (select) {
      const current = typeof layer.cmap === 'object' ? 'per axis' : layer.cmap;
      if (![...select.options].some((o) => o.value === current)) {
        select.replaceChildren(...[...new Set([current, ...init.cmaps])].map((c) =>
          el('option', { value: c, disabled: c === 'per axis' }, c)));
      }
      set(`layer-cmap-${k}`, 'value', current);
      set(`layer-lo-${k}`, 'value', fmt(layer.clim[0]));
      set(`layer-hi-${k}`, 'value', fmt(layer.clim[1]));
      set(`layer-excpt-${k}`, 'checked', layer.excpt === 'min');
    }
    set(`layer-interp-${k}`, 'value', layer.interp);
    set(`layer-alpha-${k}`, 'value', String(layer.alpha));
  });
  updateMode();
  if (!patch || patch.objects || 'colorbar' in patch) {
    syncColorbarPanel();
    syncGeometryPanel();
  }
}

function syncColorbarPanel() {
  const saved = $('#save-colorbar');
  if (saved) saved.disabled = !scene.colorbar;
  const box = $('#colorbar-panel');
  if (!box) return;
  const current = scene.colorbar ? `${scene.colorbar.kind}:${scene.colorbar.name}` : 'none';
  const options = [el('option', { value: 'none', selected: current === 'none' }, 'None'),
    ...scene.colorbarOptions().map((o) => el('option', { value: `${o.kind}:${o.name}`, selected: current === `${o.kind}:${o.name}` },
      o.label))];
  box.replaceChildren(el('span', { className: 'lbl' }, 'colorbar'), el('select', {
    'aria-label': 'Colorbar',
    onchange: (e) => {
      const [kind, ...rest] = e.target.value.split(':');
      runUpdate({ colorbar: kind === 'none' ? null : rest.join(':') });
    },
  }, ...options));
}

function syncGeometryPanel() {
  const box = $('#geometry-panel');
  if (!box) return;
  geometryStale = $('#panel').hidden;  // many objects take a while: only when it can be seen
  if (geometryStale) return;
  const focused = panelFocus(box);
  box.replaceChildren();
  const meshes = scene.meshLayers;
  if (meshes.length) {
    const all = (key) => (on) => runUpdate({ objects: meshes.map((l) => ({ id: l.meta.id, [key]: on })) });
    box.append(lightingToggle('All meshes: lighting', scene.meshOption('lighting'), all('lighting')),
      lightingToggle('All meshes: light follows the camera', scene.meshOption('dynamic_light'), all('dynamic_light')));
  }
  for (const layer of scene.objects.values()) {
    const { id, name, visible, kind, values, cmap, clim, opacity, size } = layer.meta;
    const info = layer.error ? 'error' : layer.loading ? 'loading…' : kind;
    box.append(el('div', { className: 'row', title: layer.error ?? '' },
      el('input', { type: 'checkbox', checked: visible, 'aria-label': `Show ${name}`,
        onchange: (e) => runUpdate({ objects: [{ id, visible: e.target.checked }] }) }),
      el('span', {}, name), el('span', { className: 'muted' }, info)));
    if (!visible || !layer.object) continue;
    if (kind === 'mesh') {
      box.append(el('div', { className: 'row', role: 'group', 'aria-label': name },
        lightingToggle('Lighting', layer.meta.lighting,
          (on) => runUpdate({ objects: [{ id, lighting: on }] })),
        ...(layer.meta.lighting ? [lightingToggle('Flat', layer.meta.flat_shading,
          (on) => runUpdate({ objects: [{ id, flat_shading: on }] }))] : []),
        lightingToggle('Edges', layer.meta.edges,
          (on) => runUpdate({ objects: [{ id, edges: on }] })),
        lightingToggle('Wireframe', layer.meta.wireframe,
          (on) => runUpdate({ objects: [{ id, wireframe: on }] }))));
    }
    if (values) {
      const options = [...new Set([cmap, ...init.cmaps])].map((c) => el('option', { value: c, selected: c === cmap }, c));
      const lo = el('input', { type: 'number', step: 'any', value: fmt(clim[0]), 'aria-label': `${name} color minimum` });
      const hi = el('input', { type: 'number', step: 'any', value: fmt(clim[1]), 'aria-label': `${name} color maximum` });
      lo.onchange = hi.onchange = () => runUpdate({ objects: [{ id, clim: [+lo.value, +hi.value] }] });
      box.append(el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'cmap'), el('select', {
        'aria-label': `${name} colormap`, onchange: (e) => runUpdate({ objects: [{ id, cmap: e.target.value }] }),
      }, ...options)), el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'clim'), lo, hi));
    }
    for (const m of layer.meta.layers ?? []) {
      const update = (style) => runUpdate({ objects: [{ id, layers: [{ name: m.name, ...style }] }] });
      const options = [...new Set([m.cmap, ...init.cmaps])].map((c) => el('option', { value: c, selected: c === m.cmap }, c));
      const label = `${name} layer ${m.name}`;
      const lo = el('input', { type: 'number', step: 'any', value: fmt(m.clim[0]), 'aria-label': `${label} color minimum` });
      const hi = el('input', { type: 'number', step: 'any', value: fmt(m.clim[1]), 'aria-label': `${label} color maximum` });
      lo.onchange = hi.onchange = () => update({ clim: [+lo.value, +hi.value] });
      box.append(el('label', { className: 'row' },
        el('input', { type: 'checkbox', checked: m.visible, 'aria-label': `Show ${label}`, onchange: (e) => update({ visible: e.target.checked }) }),
        el('span', {}, 'layer: ' + m.name)));
      if (m.visible) {
        box.append(el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'alpha'),
          el('input', { type: 'range', min: 0, max: 1, step: 0.05, value: m.alpha, 'aria-label': `${label} opacity`,
            onchange: (e) => update({ alpha: +e.target.value }) })),
        el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'cmap'), el('select', {
          'aria-label': `${label} colormap`, onchange: (e) => update({ cmap: e.target.value }) }, ...options)),
        el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'clim'), lo, hi));
      }
    }
    box.append(el('div', { className: 'row' }, el('span', {}, 'opacity'),
      el('input', { type: 'range', min: 0, max: 1, step: 0.05, value: opacity, 'aria-label': `${name} opacity`,
        onchange: (e) => runUpdate({ objects: [{ id, opacity: +e.target.value }] }) })));
    if (kind === 'points') box.append(el('div', { className: 'row' }, el('span', {}, 'size'),
      el('input', { type: 'number', min: 1, step: 1, value: size, 'aria-label': `${name} point size`,
        onchange: (e) => runUpdate({ objects: [{ id, size: +e.target.value }] }) })));
    if (kind === 'lines') box.append(el('div', { className: 'row' }, el('span', {}, 'width'),
      el('input', { type: 'number', min: 0.5, step: 0.5, value: layer.meta.width, 'aria-label': `${name} line width`,
        onchange: (e) => runUpdate({ objects: [{ id, width: +e.target.value }] }) })));
    if (kind === 'points' || kind === 'lines') box.append(el('label', { className: 'row', title: 'in samples of the first axis: grows when zooming in' },
      el('input', { type: 'checkbox', checked: layer.meta.units === 'samples', 'aria-label': `${name} scales with the view`,
        onchange: (e) => runUpdate({ objects: [{ id, units: e.target.checked ? 'samples' : 'pixels' }] }) }),
      kind === 'lines' ? 'Width in samples' : 'Size in samples'));
    if (kind === 'points') box.append(el('label', { className: 'row' },
      el('input', { type: 'checkbox', checked: !!layer.meta.edl, 'aria-label': `${name} eye-dome lighting`,
        onchange: (e) => runUpdate({ objects: [{ id, edl: e.target.checked }] }) }),
      'Eye-dome lighting'));
    if (layer.meta.labels) box.append(el('label', { className: 'row' },
      el('input', { type: 'checkbox', checked: !!layer.meta.show_labels, 'aria-label': `${name} labels`,
        onchange: (e) => runUpdate({ objects: [{ id, show_labels: e.target.checked }] }) }),
      'Labels'));
  }
  restorePanelFocus(box, focused);
}

function lightingToggle(label, value, onChange) {
  return el('label', { className: 'row' }, el('input', {
    type: 'checkbox', checked: value === true, indeterminate: value === null,
    onchange: (event) => onChange(event.target.checked),
  }), label);
}

function runUpdate(patch) {
  commandQueue = commandQueue.then(() => scene.apply(patch, { source: 'panel' }))
    .catch((error) => setStatus(error.message, true));
}

function updateMode() {
  const box = $('#drag-mode');
  if (box) box.checked = viewer.dragMode;
  $('#drag-badge').hidden = !viewer.dragMode || rendering;
}

// One readout, bottom left: the position under the pointer when "Show values under the
// pointer" is on, else the last click when "Show the clicked position" is; the same form
// for both: the position in coordinates (one decimal), then the values there.
let probeText = '';
let pickText = '';

const QUALITY = { exact: '', quantized: ' (quantized)', decimated: (f) => (f ? ` (1/${f})` : ' (decimated)'),
  lod: (f) => (f ? ` (mean, 1/${f})` : ' (mean)'), preview: ' (preview)', unavailable: ' (loading)' };

function readoutText(index, values, prefix = '') {
  const position = scene.coordinates(index).map((v, a) => `${scene.axes[a].name} ${v.toFixed(1)}`).join('  ');
  const vals = values.map(({ name, value, quality, factor, label }) => {
    const shown = Array.isArray(value) ? `rgba(${value.join(', ')})`
      : value == null || Number.isNaN(value) ? '–' : label ? String(value) : fmt(value);
    const note = typeof QUALITY[quality] === 'function' ? QUALITY[quality](factor) : QUALITY[quality] ?? '';
    return `${name}: ${shown}${note}`;
  }).join('  ·  ');
  return `${prefix}${position}${vals ? `   |   ${vals}` : ''}`;
}

function onProbe(p) {
  probeText = p && viewer.probeEnabled ? readoutText(p.index, p.values) + (p.moving ? '  (moving)' : '') : '';
  syncReadout();
}

function onPicked(p) {
  if (!p) pickText = '';
  else if (p.kind === 'slice') {
    // the values the probe would show there
    pickText = readoutText(p.index, Object.entries(p.values).map(([name, value]) => {
      const layer = viewer.layers.find((l) => l.name === name);
      return { name, value: value ?? NaN, quality: p.values_quality?.[name], label: layer?.encoding === 'label' };
    }));
  } else {
    pickText = readoutText(p.index, p.value != null ? [{ name: 'value', value: p.value }] : [], `${p.id} · `);
  }
  syncReadout();
}

function syncReadout() {
  const box = $('#readout');
  box.textContent = viewer.probeEnabled ? probeText : viewer.showPick ? pickText : '';
  box.hidden = !box.textContent;
}

function setStatus(text, notice = false) {
  statusText = text;
  const status = $('#status');
  if (status) status.textContent = text;
  if (notice) {
    const badge = $('#notice');
    badge.textContent = text;
    badge.hidden = false;
  }
}

// ------------------------------------------------------- comparison page
// The comparison page links panes through the embed bridge (state, update_scene and change
// notifications); these messages are its own page chrome: link toggle, settings, paging.
let linkState = null;

function connectComparison() {
  if (!inComparison) return;
  const origin = location.origin;
  window.addEventListener('message', (event) => {
    if (event.origin !== origin || event.source !== window.parent) return;
    if (event.data?.type === 'geovox:link') {
      linkState = !!event.data.linked;
      if (scene) scene.linked = linkState;
    } else if (event.data?.type === 'geovox:settings') {
      document.body.classList.toggle('pane-overlay', event.data.overlayHeader);
      document.body.classList.toggle('swipe-left', event.data.side === 'left');
      document.body.classList.toggle('swipe-right', event.data.side === 'right');
      setPanelOpen(event.data.open, { focus: event.data.focus });
    }
  });
  window.addEventListener('keydown', (event) => {
    if (event.ctrlKey || event.altKey || event.metaKey
        || event.target.closest?.('input, select, textarea, button, [contenteditable]')) return;
    const step = event.key === '[' ? -1 : event.key === ']' ? 1 : 0;
    if (step) {
      window.parent.postMessage({ type: 'geovox:step', step }, origin);
      event.preventDefault();
    }
  });
}

// ---------------------------------------------------------------- previews
// Fetched over HTTP by layer name: the browser cache revalidates them (ETag), so a reload,
// a reconnect or a layer change transfers only what changed.
let previewFactor = null;            // stage of the base preview (multiple of its stride)
const patchCount = new Map();        // layer name -> data changes received (staleness check)
const changed = (name) => patchCount.set(name, (patchCount.get(name) ?? 0) + 1);
// The base preview is always kept; besides it there may be a finer one of a region, a box
// ([[lo, hi)] x 3). The viewer uses that where it has all that is drawn.
let previewRegion = null;            // the one wanted (loading or loaded)
let shownRegion = null;              // the one loaded
let baseTicket = 0;                  // the latest loads of all layers
let regionTicket = 0;

async function fetchPreview(name, factor, box) {
  const url = new URL('./preview', location.href);
  url.search = new URLSearchParams({ pane, name, factor, ...(box ? { box: box.flat().join(',') } : {}) }).toString();
  const body = await fetchPieces(url, { size: 2 ** 19 });  // always the same pieces: the browser keeps them
  if (!(body instanceof Response)) return parseFrame(body.buffer);
  if (body.status === 404) return null;  // no such layer: removed, the page is told soon
  throw new Error(`preview of ${name}: ${body.status}`);
}

// The previews of the layers `names`, as one frame for viewer.setPreview; null: no such layers.
async function fetchPreviews(names, factor, box) {
  scene.loadingData++;  // wait_ready waits for it
  let frames;
  try {
    frames = await Promise.all(names.map((name) => fetchPreview(name, factor, box)));
  } finally {
    scene.loadingData--;
  }
  const parts = [];
  frames.forEach((frame, i) => {
    if (!frame) return;
    const k = viewer.layers.findIndex((l) => l.name === names[i]);  // ids may have shifted meanwhile
    if (k >= 0) parts.push({ ...frame.parts[0], layer: k, q: frame.q });
  });
  if (!parts.length) return null;
  const { stride, origin = [0, 0, 0] } = frames.find(Boolean);
  return { stride, origin, parts };
}

const shownLayers = () => viewer.previewLayers().map((k) => viewer.layers[k].name);
const withPreview = () => viewer.layers.filter((l) => l.preview !== false).map((l) => l.name);  // else: still being read
const sameGrid = (frame, shown) => shown && frame.stride === shown.stride && String(frame.origin) === String(shown.origin);
// Call before fetching; then: the layers whose data changed since (what was fetched may miss it).
function watchChanges(names) {
  const seen = names.map((name) => patchCount.get(name) ?? 0);
  return () => names.filter((name, i) => (patchCount.get(name) ?? 0) !== seen[i] && viewer.layers.some((l) => l.name === name));
}

// Load the base preview of `names` (default: all layers) at `factor` and show it.
async function loadBase(factor, names = null) {
  const list = names ?? withPreview();
  const stale = watchChanges(list);
  const ticket = names ? baseTicket : ++baseTicket;
  if (!list.length) {
    previewFactor = factor;
    return true;
  }
  const frame = await fetchPreviews(list, factor, null);
  if (!frame || (!names && ticket !== baseTicket)) return false;  // a newer load wins
  if (names && viewer.previews.base && !sameGrid(frame, viewer.previews.base)) return loadBase(previewFactor);  // another stage: load all alike
  viewer.setPreview(frame);
  previewFactor = factor;
  if (stale().length) await loadBase(factor, stale());
  return true;
}

// The layers that are shown without their preview of the region: hidden ones are not read.
const withoutRegion = () => viewer.previewLayers().filter((k) => !viewer.previews.region?.parts[k]).map((k) => viewer.layers[k].name);

// Load the finer preview of a region `box` for `names` (default: the layers that are shown); box
// null: none.
async function loadRegion(box, names = null) {
  const ticket = names ? regionTicket : ++regionTicket;
  if (!names) previewRegion = box;
  if (!box) {
    shownRegion = null;
    viewer.setPreview(null, 'region');
    return true;
  }
  const list = names ?? shownLayers();
  if (!list.length) {  // read when one is shown
    previewRegion = shownRegion;
    return false;
  }
  const stale = watchChanges(list);
  let frame;
  try {
    frame = await fetchPreviews(list, 1, box);
  } catch (error) {
    if (!names && ticket === regionTicket) previewRegion = shownRegion;
    throw error;
  }
  if (!frame || ticket !== regionTicket) return false;  // another region is wanted by now
  if (names && !sameGrid(frame, viewer.previews.region)) return loadRegion(previewRegion);
  viewer.setPreview(frame, 'region');
  shownRegion = box;
  // changed or shown meanwhile
  const rest = new Set([...stale(), ...withoutRegion().filter((name) => !list.includes(name))]);
  if (rest.size) await loadRegion(box, [...rest]);
  return true;
}

// Volume rendering reads its own data (volume.js).
let volumeNotice = null;

function volumeStatus() {
  const { error, progress } = viewer.volume;
  if (volumeNotice && volumeNotice !== error?.message && $('#notice').textContent === volumeNotice) $('#notice').hidden = true;
  volumeNotice = error?.message ?? null;
  if (error) setStatus(error.message, true);
  else if (progress) setStatus(progress < 1 ? `Volume ${Math.round(progress * 100)} % read` : 'Volume read');
}

// Everything again: the layers or the connection are new.
async function reloadPreviews() {
  viewer.volume.update();
  await loadBase(previewFactor ?? init.preview_factors[0]);
  if (previewRegion) await loadRegion(previewRegion);
  regionPreview();
}

// What is shown changed (the clip box): load a preview of it, if the base preview does not
// cover it or is much coarser than it could be.
function regionPreview() {
  if (!viewer.layers.length || previewFactor === null) return;
  const strideOf = (b) => Math.max(1, Math.ceil(Math.max(...b.map(([lo, hi]) => hi - lo)) / init.preview_target));
  const inBase = (b) => b.every(([lo, hi], a) => init.preview_box[a][0] <= lo && hi <= init.preview_box[a][1]);
  const shown = viewer.shownBox();  // slices the clip leaves whole need more than the region
  let want = inBase(shown) ? viewer.regionBox() : shown;
  const enough = strideOf(want) * 1.5;
  const current = viewer.previews.region;
  if (inBase(want) && strideOf(init.preview_box) <= enough) want = null;
  else if (current && viewer.previewCovers(current, want) && current.stride <= enough) want = shownRegion;
  if (String(want) === String(previewRegion)) {
    if (want && want === shownRegion && withoutRegion().length) {  // a layer is shown again
      loadRegion(want, withoutRegion()).catch((error) => setStatus(error.message, true));
    }
    return;
  }
  if (want && want === shownRegion) {  // instead of the region being loaded
    ++regionTicket;
    previewRegion = shownRegion;
    return;
  }
  loadRegion(want).then((ok) => ok && setStatus(`preview 1/${viewer.stride} loaded`)).catch((error) => setStatus(error.message, true));
}

async function startPreviews() {
  const factors = init.preview_factors;
  try {
    await loadBase(factors[0]);
  } catch (error) {
    setStatus(error.message, true);
    return;
  }
  viewer.volume.update();
  regionPreview();  // a clip restored or pushed before there was a preview
  setStatus(viewer.previews.base ? `preview 1/${viewer.stride} loaded` : 'Connected');
  if (!firstPreview) {
    firstPreview = true;
    $('#notice').hidden = true;
    if (init.stops) showHint();
    conn.send({ type: 'ready' });
    $('#canvas').dataset.viewId = init.view_id;
    postEmbed({ type: 'geovox:embed-ready', view_id: init.view_id, pane, panelOpen: init.view.panel_open ?? false });
    postEmbed({ type: 'geovox:embed-connection', connected: true, view_id: init.view_id });
    connected = true;
    // objects load after the first frames; a hidden page (background tab) draws no frames
    const start = () => { if (!scene.started) scene.start(); };
    requestAnimationFrame(() => requestAnimationFrame(start));
    setTimeout(start, 300);
  }
  if (factors.length > 1) {
    // the finer stage after the first slices, so they come first on a slow link
    setTimeout(() => loadBase(factors[factors.length - 1])
      .then(() => viewer.previews.base && setStatus(`preview 1/${viewer.stride} loaded`))
      .catch((error) => setStatus(error.message, true)), 800);
  }
}

// An embedded page: inactive until clicked (the viewer starts it), inactive again when the
// focus leaves the page or on Esc. Hovering or scrolling over it says how to start.
function setupActivation() {
  const box = $('#activate');
  box.hidden = false;
  const coarse = matchMedia('(pointer: coarse)').matches;  // a touch screen has no hover
  let hideTimer = null;
  viewer.onActiveChange = (active, hint) => {
    box.classList.toggle('on', active);
    clearTimeout(hideTimer);
    box.classList.toggle('hint', !active && (hint || coarse));
    if (!active && hint) hideTimer = setTimeout(() => box.classList.remove('hint'), 1500);
  };
  viewer.setActive(false);
  window.addEventListener('blur', () => viewer.setActive(false));
  // a click on Settings or another control of the page also starts it
  document.addEventListener('pointerdown', (ev) => {
    if (ev.target !== viewer.canvas) viewer.setActive(true);
  });
}

// An exported page: say how to move the slices, until one has moved.
function showHint() {
  if (!keyboard || !viewer.sliceAxes.some((axis, slot) => viewer.meshes[slot].visible && viewer.stops[axis].length > 1)) return;
  const badge = $('#notice');
  badge.textContent = matchMedia('(pointer: coarse)').matches ? 'Settings → Slices: move the slices'
    : `Drag to rotate · ${SLICE_KEY.label} + drag a slice to move it`;
  badge.hidden = false;
  const hint = badge.textContent;
  const from = String(viewer.pos);
  const timer = setInterval(() => {
    if (String(viewer.pos) === from) return;
    if (badge.textContent === hint) badge.hidden = true;  // not a message that came since
    clearInterval(timer);
  }, 500);
}

// ------------------------------------------------- server display changes
// The dataset's committed changes carry its revision. update_scene patches are kept by the
// server (init: scene_base + scene_log); the ones after `after` are applied here.
function serverPatches(after) {
  const out = [];
  if (init.scene_base && init.scene_base[0] > after) out.push(init.scene_base);
  for (const entry of init.scene_log ?? []) if (entry[0] > after) out.push(entry);
  return out;
}

async function applyServerPatches(entries, source = 'system') {
  for (const [revision, patch, origin] of entries) {
    try {
      await scene.apply(patch, { source, origin, missing: 'skip' });
    } catch (error) {
      scene.pushFailed(revision, error);
      setStatus(`Dataset change ${revision} not shown: ${error.message}; reload the page`, true);
    }
  }
}

function queuePush(handler) {
  pushQueue = pushQueue.then(handler).catch((error) => setStatus(error.message, true));
}

// This tab's own view, restored on reload (sessionStorage: per tab). Kept with the server
// instance it was saved under (revisions of another instance mean nothing) and the identity
// of each layer (a removed and re-added layer of the same name does not take the old style).
const remember = () => (init.view.remember_view ?? true) && !rendering;
const layerUids = () => Object.fromEntries(viewer.layers.map((l) => [l.name, l.uid]));
const layerScales = () => Object.fromEntries(viewer.layers.map((l) => [l.name, l.scale]));
let saveTimer = null;
function scheduleSave() {
  if (!remember()) return;
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    try {
      sessionStorage.setItem(storeKey, JSON.stringify({ instance: init.instance, revision: scene.serverRevision,
        uids: layerUids(), scales: layerScales(), patch: scene.localPatch() }));
    } catch (error) {
      console.warn('view not saved:', error.message);
    }
  }, 400);
}

function savedView() {
  if (!remember()) return null;
  let saved;
  try {
    saved = JSON.parse(sessionStorage.getItem(storeKey) ?? 'null');
  } catch {
    return null;
  }
  if (!saved?.patch) return null;
  const uids = layerUids();
  const patch = { ...saved.patch };
  const scales = layerScales();
  if (patch.layers) {
    patch.layers = patch.layers.filter((l) => saved.uids?.[l.name] === uids[l.name])
      .map(({ clim, ...l }) => (saved.scales?.[l.name] === scales[l.name] ? { ...l, clim } : l));
  }
  const layer = viewer.layers.find((l) => l.name === patch.colorbar);
  if (layer && saved.uids?.[layer.name] !== layer.uid) delete patch.colorbar;
  const rendered = patch.volume?.layer;
  if (rendered != null && (!uids[rendered] || saved.uids?.[rendered] !== uids[rendered])) delete patch.volume;
  return { patch, revision: saved.instance === init.instance ? saved.revision : 0 };
}

async function restoreView() {
  const saved = savedView();
  if (saved) {
    try {
      await scene.apply(saved.patch, { source: 'system', missing: 'skip' });
    } catch (error) {
      console.warn('saved view not restored:', error.message);
    }
  }
  // server display changes made after the tab saved its view take precedence
  await applyServerPatches(serverPatches(saved?.revision ?? 0));
  scene.serverRevision = init.revision;
}

// A reconnect to a server that cannot be followed in place (other layout, grid, Viewer
// settings or geovox code): reload once; if that does not help, say so.
function reloadOnce(m) {
  const key = `geovox:reloaded:${m.instance}:${m.layout}`;
  if (sessionStorage.getItem(key)) {
    setStatus('The server changed; reload the page', true);
    return;
  }
  sessionStorage.setItem(key, '1');
  location.reload();
}

// --------------------------------------------------------------- startup
function build(m) {
  init = m;
  if (init.view.controls === false) controls = false;
  // a comparison page shows it once, for all its panes
  $('#credit').hidden = init.view.credit === false || params.get('credit') === '0' || inComparison || rendering;
  const size = params.has('render') && params.get('size')?.match(/^(\d+)x(\d+)$/);  // an image of render_scene
  if (size) Object.assign($('#canvas').style, { width: `${size[1]}px`, height: `${size[2]}px` });
  viewer = new GeovoxViewer($('#canvas'), init, {
    keyboard, displayKeys: controls,
    // a slice the region leaves out is not drawn: not read either
    onSliceSettle: (slot, index, opts) => !viewer.sliceOutside(slot) && conn.requestSlice(viewer.sliceAxes[slot], index, { ...opts, slot }),
    onSliceLeave: (slot) => conn.send({ type: 'slice_moved', slot }),
    onRegionChange: () => {
      regionPreview();
      viewer.volume.update();
    },
    onProbe,
    onPosChange: (slot, index) => {
      const inp = $(`#pos-${slot}`);
      if (inp && inp !== document.activeElement) inp.value = index;
    },
  });
  viewer.volume.onChange = volumeStatus;
  pieces.busy = () => viewer.sliceAxes.some((_, slot) => viewer.sliceLoading(slot));
  window.geovoxviewer = viewer; // debugging handle
  scene = new SceneState(viewer, init, syncPanel, onPicked, (hit, modifiers) => {
    if (init.pick_events) conn.send({ type: 'pick', hit, modifiers });
    postEmbed({ type: 'geovox:embed-pick', hit, modifiers });
  });
  scene.subscribe((change) => {
    postEmbed({ type: 'geovox:embed-change', change });
    if (init.change_events && change.source !== 'system') conn.send({ type: 'change', ...change });
    scheduleSave();
  });
  viewer.capture = (options) => scene.capture(options);
  if (!init.stops) scene.makePdf = makePdf;
  viewer.onRender = updateColorbar;
  if (inComparison) {
    // swipe view: the other side draws a camera move in the same frame
    scene.onCameraMove = (camera) => window.parent.geovoxCameraMoved?.(window, camera);
    window.geovoxFollowCamera = (camera) => viewer.setCameraState(camera, false, false);
    scene.linked = linkState;
    scene.setLinked = (on) => {
      scene.linked = on;
      window.parent.postMessage({ type: 'geovox:set-link', linked: on }, location.origin);
    };
  }
  viewer.onPerf = ({ fps, cpuMs }) => {
    performanceText = fps > 0 ? `${fps.toFixed(0)} fps · render ${cpuMs.toFixed(2)} ms` : 'Idle';
    const perf = $('#perf');
    if (perf) perf.textContent = performanceText;
  };
  if (clickToActivate) setupActivation();
  checkLayerCapacity();
  buildPanel();
  $('#comparison-links').hidden = !init.comparison || inComparison || embedded;
  setPanelOpen(!inComparison && (init.view.panel_open ?? false));
  for (const f of pending.splice(0)) handleFrame(f);
  queuePush(restoreView);
  pushQueue.then(() => {
    // initial slices, at the resolution the current view needs
    viewer.sliceAxes.forEach((_, slot) => viewer.request(slot));
    return startPreviews();
  });
}

// After a reconnect: catch up with what changed on the server, keep this page's view.
async function catchUp(m) {
  if (m.layout !== init.layout || m.shape.join() !== init.shape.join()) {
    reloadOnce(m);
    return;
  }
  const old = viewer.layers;
  const restarted = m.instance !== init.instance;  // revisions start again
  init = m;
  scene.id = viewer.volume.viewId = m.view_id;
  const same = m.layers.length === old.length
    && m.layers.every((l, k) => l.uid === old[k].uid && l.encoding === old[k].encoding && l.scale === old[k].scale);
  if (!same) await resetLayers(m.layers);
  for (let slot = viewer.sliceIds.length - 1; slot >= 0; slot--) {
    if (!m.slice_ids.includes(viewer.sliceIds[slot])) viewer.removeSlice(slot);
  }
  for (let slot = viewer.sliceIds.length; slot < m.slice_ids.length; slot++) {
    viewer.addSlice({ axis: m.slice_axes[slot], index: m.pos[slot], slot, id: m.slice_ids[slot],
      visible: !m.hidden_slices.includes(m.slice_ids[slot]) });
  }
  const ids = new Set(m.geometry.map((g) => g.id));
  for (const id of [...scene.objects.keys()]) if (!ids.has(id)) scene.removeGeometry(id);
  const versions = (meta) => JSON.stringify([meta.version, (meta.layers ?? []).map((l) => [l.name, l.version])]);
  for (const meta of m.geometry) {
    const current = scene.objects.get(meta.id);
    if (!current || versions(current.meta) !== versions(meta)) {
      scene.upsertGeometry(meta, []).then(() => buildPanel()).catch((error) => setStatus(error.message, true));
    }
  }
  await applyServerPatches(serverPatches(restarted ? 0 : scene.serverRevision));
  scene.serverRevision = m.revision;
  viewer._refetchSlices();
  if (restarted) viewer.volume.drop();
  viewer.volume.error = null;  // try again
  buildPanel();
  conn.send({ type: 'ready' });
  postEmbed({ type: 'geovox:embed-connection', connected: true, view_id: m.view_id });
  connected = true;
  setStatus('Reconnected');
  $('#notice').hidden = true;
  await reloadPreviews();
}

function checkLayerCapacity() {
  if (viewer.layers.length > viewer.maxLayers) {
    setStatus(`This browser draws at most ${viewer.maxLayers} volume layers; ${viewer.layers.length} are served`, true);
  }
}

// The layer list changed (a layer removed, or another one after a reconnect): rebuild it;
// the layers that stay keep the style this page shows (its own and the server's changes).
async function resetLayers(metas) {
  const uids = new Set(metas.map((m) => m.uid));
  // a layer scaled again (new value range): its clim was in the old units
  const rescaled = new Set(metas.filter((m) => viewer.layers.some((l) => l.uid === m.uid && l.scale !== m.scale))
    .map((m) => m.uid));
  const kept = scene.localPatch().layers
    .filter((style, k) => uids.has(viewer.layers[k].uid))
    .map((style) => {
      const layer = viewer.layers.find((l) => l.name === style.name);
      if (!rescaled.has(layer.uid)) return style;
      const { clim, ...rest } = style;
      return rest;
    });
  const uid = scene.colorbar?.kind === 'layer' ? viewer.layers.find((l) => l.name === scene.colorbar.name)?.uid : undefined;
  const rendered = viewer.volume.options.layer;
  const renderedUid = viewer.layers.find((l) => l.name === rendered)?.uid;
  viewer.resetLayers(metas);  // without their previews
  shownRegion = null;
  // the layer of the volume rendering was removed: off, not another layer in its place
  if (rendered != null && !uids.has(renderedUid)) viewer.volume.set({ enabled: false, layer: null });
  if (uid !== undefined && !viewer.layers.some((l) => l.uid === uid)) scene.colorbar = null;
  checkLayerCapacity();
  if (kept.length) await scene.apply({ layers: kept }, { source: 'system', missing: 'skip' });
}

// Pushes of the dataset, each with the revision it commits, are handled in order (after a
// reconnect's catch-up); the page then shows that revision.
function push(handler) {
  return (m) => queuePush(async () => {
    try {
      await handler(m);
    } catch (error) {
      scene.pushFailed(m.revision, error);  // reported by waitReady / capture
      setStatus(`Dataset change ${m.revision} not shown: ${error.message}; reload the page`, true);
    }
    if (Number.isInteger(m.revision)) scene.serverRevision = Math.max(scene.serverRevision, m.revision);
  });
}

const conn = new Connection({
  init(m) {
    if (!viewer) build(m);
    else queuePush(() => catchUp(m));
  },
  lut: (f) => queuePush(() => handleFrame(f)),
  slice: (f) => handleFrame(f),
  slice_failed: (m) => {
    viewer.sliceFailed(m.slot, m.req, m.error);
    setStatus(`${viewer.sliceIds[m.slot]} could not be read: ${m.error}`, true);
  },
  scene_update: push((m) => applyServerPatches([[m.revision, m.patch, m.origin]], 'command')),
  slice_added: push((m) => {
    if (m.slot !== viewer.sliceAxes.length) return;
    viewer.addSlice(m);
    buildPanel();
  }),
  slice_removed: push((m) => {
    const slot = viewer.sliceIds.indexOf(m.id);
    if (slot < 0) return;
    viewer.removeSlice(slot);
    buildPanel();
  }),
  slice_changed: push((m) => viewer.refreshPlane(m.axis, m.index)),
  preview_patch: (f) => queuePush(() => handleFrame(f)),
  // the base preview got its patch (preview_patch, just before); a region's is read again
  region_changed: push(async (m) => {
    viewer.refreshBox(m.box);
    changed(m.layer);
    const k = viewer.layers.findIndex((l) => l.name === m.layer);
    viewer.volume.changed(viewer.layers[k]?.uid, m.box);
    if (previewRegion && viewer.previewLayers().includes(k)) await loadRegion(previewRegion, [m.layer]);
    else viewer.dropRegionPart(k);
  }),
  layer_added: push((m) => {
    viewer.addLayer(m.layer);
    checkLayerCapacity();
    buildPanel();
    if (previewFactor === null) return;
    Promise.all([loadBase(previewFactor, [m.layer.name]), previewRegion && shownLayers().includes(m.layer.name) && loadRegion(previewRegion, [m.layer.name])])
      .catch((error) => setStatus(error.message, true));
  }),
  // the preview of a large file, read while the page was open already
  preview_ready: push((m) => {
    const layer = viewer.layers.find((l) => l.uid === m.layer.uid);
    if (!layer) return;
    Object.assign(layer, { preview: true, translucent: m.layer.translucent, range: m.layer.range });
    viewer._updateSliceTransparency();
    viewer.volume.update();
    if (previewFactor !== null) loadBase(previewFactor, [layer.name]).catch((error) => setStatus(error.message, true));
  }),
  layers_reset: push(async (m) => {
    await resetLayers(m.layers);
    buildPanel();
    scheduleSave();
    reloadPreviews().catch((error) => setStatus(error.message, true));
  }),
  geometry_changed: push((m) => {
    scene.upsertGeometry(m.object, m.explicit).then(buildPanel)
      .catch((error) => setStatus(error.message, true));
  }),
  geometry_removed: push((m) => {
    scene.removeGeometry(m.id);
    buildPanel();
  }),
  geometry_arrays: push((m) => scene.updateArrays(m.object, m.parts)
    .catch((error) => setStatus(error.message, true))),
  mesh_layer_changed: push((m) => {
    scene.setMeshLayer(m.id, m.layer, m.explicit).then(buildPanel)
      .catch((error) => setStatus(error.message, true));
  }),
  mesh_layer_removed: push((m) => {
    scene.removeMeshLayer(m.id, m.name);
    buildPanel();
  }),
  export_ready: (m) => exportReady(m),
  figure_ready: (m) => figureReplies.get(m.id)?.(m),
  message_reply: (m) => queuePush(() => messageReply(m)),
  // Viewer.batch(): the changes between these markers are shown together, once their data loaded
  batch_begin: () => queuePush(() => {
    viewer.holdFrames = true;
  }),
  batch_end: () => queuePush(async () => {
    try {
      await scene.waitReady({ timeout: 10 });
    } catch {
      // not all loaded in time (or an object failed): show what is there
    } finally {
      viewer.holdFrames = false;
      viewer.dirty = true;
    }
  }),
  scene_command(m) {
    commandQueue = commandQueue.then(async () => {
      try {
        const result = await scene.command(m.action, m.args);
        if (result?.image?.length > 8e6) {  // too large for one message
          const [, type] = /^data:([^;,]+)/.exec(result.image);
          Object.assign(result, { image: null, image_type: type, image_upload: await upload(await (await fetch(result.image)).blob()) });
        }
        conn.send({ type: 'scene_reply', id: m.id, result });
      } catch (error) {
        conn.send({ type: 'scene_reply', id: m.id, error: error.message });
      }
    });
  },
  onclose() {
    setStatus('Disconnected; reconnecting…', true);
    exporting = false;
    if (firstPreview && connected) postEmbed({ type: 'geovox:embed-connection', connected: false, view_id: scene.id });
    connected = false;
    if (viewer) {  // a batch cut off by the disconnect: the reconnect brings its state
      viewer.holdFrames = false;
      viewer.dirty = true;
    }
    for (const entry of messageReplies.values()) entry.reject(new Error('Connection lost before the reply'));
    messageReplies.clear();
  },
}, pane);
connectComparison();

function handleFrame(f) {
  if (!viewer) {
    pending.push(f);
    return;
  }
  if (f.type === 'preview_patch') {
    const name = viewer.layers[f.layer]?.name;
    if (name === undefined) return;
    changed(name);
    // cannot be applied (no preview yet, other wire dtype): fetch the layer again
    if (!viewer.applyPreviewPatch(f) && previewFactor !== null) {
      loadBase(previewFactor, [name]).catch((error) => setStatus(error.message, true));
    }
  } else if (f.type === 'lut') {
    // a colormap this page has changed since is not overwritten (restored view)
    const layer = viewer.layers[f.layer];
    if (layer && (typeof layer.cmap !== 'string' || layer.cmap === f.cmap)) {
      viewer.setLut(f.layer, f.parts[0].array, f.axis ?? null);
    }
  } else if (f.type === 'slice') {
    if (viewer.setSliceFrame(f)) {
      stats.slices++;
      const lvl = f.factor === 1 ? 'full' : `1/${f.factor}`;
      setStatus(`${AXES[f.axis]}=${f.index} ${f.stage === 'coarse' ? 'coarse' : f.stage === 'lod' ? 'decimated' : f.final ? 'final' : 'reading'} ${lvl} · ${(f.total_bytes / 1e3).toFixed(0)} KB · ${f.rtt_ms.toFixed(0)} ms (read ${f.read_ms.toFixed(0)})`);
    }
  }
}
