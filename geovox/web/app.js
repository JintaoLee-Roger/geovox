import { Connection, fetchPieces, parseFrame, pieces } from './protocol.js';
import { GeovoxViewer } from './viewer.js';
import { SLICE_KEY } from './input.js';
import { createPanel, el, exportOptions, fmt, imageOptions, readImageOptions } from './panel.js';
import { SceneState } from './scene.js';
import { geometryProgress } from './geometry.js';
import { colorbarItem, itemKey, drawColorbar } from './colorbar.js';
import { darkBackground } from './axes.js';

// The page is a display of the server's data: it shows what the server pushes and keeps
// its own view (camera, slices, styles). Every view change goes through scene.apply()
// or is reported by the viewer's input handling; the panel only shows the state.

const $ = (sel) => document.querySelector(sel);

let viewer = null;
let init = null;       // the server's first message, or that of the last reconnect
let statusText = 'Connecting…';
let scene = null;
let panel = null;     // Settings
// Two queues on purpose: a command may wait for a revision of the dataset (waitReady), and the push that
// brings it has to get through meanwhile.
let commandQueue = Promise.resolve();  // requests: panel, embed, server commands for this page
let pushQueue = Promise.resolve();     // the dataset's pushes, handled in order
let firstPreview = false;
let connected = false;  // as last told to an embedding page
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
  const font = viewer.axes.options.font_size;
  const key = itemKey(item) + `|${dpr}|${height}|${font}|${ink}`;
  if (key === colorbarKey) return;
  colorbarKey = key;
  canvas.hidden = !item;
  if (!item) return;
  const bg = init.view.bg ?? '#ffffff';
  drawColorbar(canvas, item, { height, font, dpr, ink, halo: bg });
  canvas.style.top = Math.round((window.innerHeight - canvas.offsetHeight) / 2) + 'px';
}

// Save the view as a figure: PNG, transparent background, cropped to the content.
// Read again for every image: a page around this one can change them too.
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
    panel.syncColorbar();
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
let exporting = false;

function saveHtml() {
  if (exporting) return;
  if (!connected) {
    setStatus('Not connected to the server', true);
    return;
  }
  exporting = true;
  panel.syncExport();
  conn.send({ type: 'export_html', slices: panel.exportStops(exportOptions.count), bits: exportOptions.bits, scene: scene.localPatch() });
}

function exportReady(m) {
  exporting = false;
  panel.syncExport();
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

$('#settings-toggle').addEventListener('click', () => panel?.setOpen(true, { focus: true }));
$('#drag-off').addEventListener('click', () => runUpdate({ interaction: { drag_mode: false } }));
$('#settings-close').addEventListener('click', () => panel?.setOpen(false, { focus: true, announce: true }));
window.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && !$('#panel').hidden) {
    event.preventDefault();
    panel?.setOpen(false, { focus: true, announce: true });
  } else if (event.key === 'Escape' && clickToActivate && viewer?.active) {
    viewer.setActive(false);
  }
});

function runUpdate(patch) {
  commandQueue = commandQueue.then(() => scene.apply(patch, { source: 'panel' }))
    .catch((error) => setStatus(error.message, true));
}

// something the page shows may have changed (scene.js); see panel.sync
function onSceneChange(patch, source) {
  panel?.sync(patch, source);
  $('#drag-badge').hidden = !viewer.dragMode || rendering;
  syncReadout();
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
  panel?.showStatus(text);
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
      panel?.setOpen(event.data.open, { focus: event.data.focus });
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
  if (!viewer.layers.length || previewFactor === null || init.view.preview === false) return;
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
  if (!keyboard || !viewer.slices.some(({ axis, visible }) => visible && viewer.stops[axis].length > 1)) return;
  const badge = $('#notice');
  badge.textContent = matchMedia('(pointer: coarse)').matches ? 'Settings → Slices: move the slices'
    : `Drag to rotate · ${SLICE_KEY.label} + drag a slice to move it`;
  badge.hidden = false;
  const hint = badge.textContent;
  const places = () => String(viewer.slices.map((s) => s.index)), from = places();
  const timer = setInterval(() => {
    if (places() === from) return;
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
      await scene.apply(patch, { source, origin, missing: 'skip', shared: true });
    } catch (error) {
      changeNotShown(revision, error);
    }
  }
}

// A change of the dataset failed to show, e.g. its colormap could not be read. The page asks for the
// present state (init), which brings it up to date (catchUp); after three times in a row it says that
// it is behind.
let recoveries = 0;
function changeNotShown(revision, error) {
  scene.pushFailed(revision, error);
  if (scene.recovering) return;
  const again = recoveries < 3 && !viewer.stops;  // an exported page has no server
  setStatus(`Dataset change ${revision} not shown: ${error.message}; ${again ? 'trying again' : 'reload the page'}`, true);
  if (!again) return;
  scene.recovering = true;
  setTimeout(() => conn.send({ type: 'state' }), 500 * 4 ** recoveries++);  // without a connection it comes with the next one
}

function queuePush(handler) {
  pushQueue = pushQueue.then(handler).catch((error) => setStatus(error.message, true));
}

// This tab's own view, restored on reload (sessionStorage: per tab). Kept with the server
// instance it was saved under and the identity of each layer (a removed and re-added layer of the
// same name does not take the old style). A program that was started again may have other data and
// other styles under the same names: of the view before, only the place looked at is restored.
const remember = () => (init.view.remember_view ?? true) && !rendering;
const layerUids = () => Object.fromEntries(viewer.layers.map((l) => [l.name, l.uid]));
const layerScales = () => Object.fromEntries(viewer.layers.map((l) => [l.name, l.scale]));
let saveTimer = null;
function scheduleSave() {
  if (!remember()) return;
  clearTimeout(saveTimer);
  saveTimer = setTimeout(saveView, 400);
}

function saveView() {
  if (!remember()) return;
  try {
    sessionStorage.setItem(storeKey, JSON.stringify({ instance: init.instance, revision: scene.serverRevision,
      shape: init.shape, uids: layerUids(), scales: layerScales(), patch: scene.localPatch() }));
  } catch (error) {
    console.warn('view not saved:', error.message);
  }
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
  if (saved.instance !== init.instance) {
    if (String(saved.shape) !== String(init.shape)) return null;
    return { patch: { camera: saved.patch.camera, slices: saved.patch.slices }, revision: 0 };
  }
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
  return { patch, revision: saved.revision };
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
  saveView();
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
    onSliceSettle: (slot, index, opts) => !viewer.sliceOutside(slot) && conn.requestSlice(viewer.slices[slot].axis, index, { ...opts, slot }),
    onSliceLeave: (slot) => conn.send({ type: 'slice_moved', slot }),
    onSliceKept: (slot, factor) => {
      const { axis, index } = viewer.slices[slot];
      setStatus(`${'xyz'[axis]}=${index} from memory ${factor === 1 ? 'full' : `1/${factor}`}`);
    },
    cacheBytes: inComparison ? 2 ** 26 : undefined,  // several of these pages are open at once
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
  pieces.busy = () => viewer.slices.some((_, slot) => viewer.sliceLoading(slot));
  window.geovoxviewer = viewer; // debugging handle
  scene = new SceneState(viewer, init, onSceneChange, onPicked, (hit, modifiers) => {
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
    panel.showPerformance(fps > 0 ? `${fps.toFixed(0)} fps · render ${cpuMs.toFixed(2)} ms` : 'Idle');
  };
  if (clickToActivate) setupActivation();
  checkLayerCapacity();
  panel = createPanel({ viewer, scene, sections, keyboard, inComparison, controls, update: runUpdate, saveImage, saveHtml,
    get init() { return init; }, get exporting() { return exporting; }, get status() { return statusText; } });
  panel.build();
  onSceneChange();
  $('#comparison-links').hidden = !init.comparison || inComparison || embedded;
  panel?.setOpen(!inComparison && (init.view.panel_open ?? false));
  for (const f of pending.splice(0)) handleFrame(f);
  queuePush(restoreView);
  pushQueue.then(() => {
    // initial slices, at the resolution the current view needs
    viewer.slices.forEach((_, slot) => viewer.request(slot));
    return startPreviews();
  });
}

// After a reconnect: catch up with what changed on the server, keep this page's view.
async function catchUp(m) {
  // Another instance: a program that was started again. Nothing that is here can be trusted to be its own.
  if (m.instance !== init.instance || m.layout !== init.layout || m.shape.join() !== init.shape.join()) {
    reloadOnce(m);
    return;
  }
  const old = viewer.layers;
  init = m;
  scene.id = viewer.volume.viewId = m.view_id;
  const same = m.layers.length === old.length
    && m.layers.every((l, k) => l.uid === old[k].uid && l.encoding === old[k].encoding && l.scale === old[k].scale);
  if (!same) await resetLayers(m.layers);
  for (let slot = viewer.slices.length - 1; slot >= 0; slot--) {
    if (!m.slices.some((s) => s.id === viewer.slices[slot].id)) viewer.removeSlice(slot);
  }
  for (let slot = viewer.slices.length; slot < m.slices.length; slot++) viewer.addSlice({ slot, ...m.slices[slot] });
  const ids = new Set(m.geometry.map((g) => g.id));
  for (const id of [...scene.objects.keys()]) if (!ids.has(id)) scene.removeGeometry(id);
  const replaced = new Set();
  const versions = (meta) => JSON.stringify([meta.version, (meta.layers ?? []).map((l) => [l.name, l.version])]);
  for (const meta of m.geometry) {
    const current = scene.objects.get(meta.id);
    if (!current || versions(current.meta) !== versions(meta)) {
      const same = current && current.meta.made === meta.made;  // only its arrays or mesh layers changed
      (same ? scene.reloadGeometry(meta) : scene.upsertGeometry(meta))
        .then(() => panel.build()).catch((error) => setStatus(error.message, true));
      if (!same) replaced.add(meta.id);
    }
  }
  // objects that came anew show what the server says of them, the rest of the page what has changed since
  for (const [, patch] of replaced.size ? serverPatches(0) : []) {
    const objects = (patch.objects ?? []).filter((item) => replaced.has(item.id));
    if (objects.length) await scene.apply({ objects }, { source: 'system', missing: 'skip', shared: true });
  }
  const behind = scene.failedPushes.splice(0).map((f) => f.revision - 1);
  scene.recovering = false;
  await applyServerPatches(serverPatches(Math.min(scene.serverRevision, ...behind)));
  if (!scene.recovering) recoveries = 0;
  scene.serverRevision = m.revision;
  viewer.forgetSlices();  // the data may have changed meanwhile
  viewer._refetchSlices();
  viewer.volume.error = null;  // try again
  panel.build();
  conn.send({ type: 'ready' });
  postEmbed({ type: 'geovox:embed-connection', connected: true, view_id: m.view_id });
  connected = true;
  setStatus(behind.length ? 'Up to date' : 'Reconnected');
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
  if (kept.length) await scene.apply({ layers: kept }, { source: 'system', missing: 'skip', shared: true });
}

// Pushes of the dataset, each with the revision it commits, are handled in order (after a
// reconnect's catch-up); the page then shows that revision.
function push(handler) {
  return (m) => queuePush(async () => {
    try {
      await handler(m);
    } catch (error) {
      changeNotShown(m.revision, error);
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
    setStatus(`${viewer.slices[m.slot].id} could not be read: ${m.error}`, true);
  },
  scene_update: push((m) => applyServerPatches([[m.revision, m.patch, m.origin]], 'command')),
  slice_added: push((m) => {
    if (m.slot !== viewer.slices.length) return;
    viewer.addSlice(m);
    panel.build();
  }),
  slice_removed: push((m) => {
    const slot = viewer.slices.findIndex((s) => s.id === m.id);
    if (slot < 0) return;
    viewer.removeSlice(slot);
    panel.build();
  }),
  slice_changed: push((m) => viewer.refreshPlane(m.axis, m.index, viewer.layers.findIndex((l) => l.name === m.layer))),
  preview_patch: (f) => queuePush(() => handleFrame(f)),
  // the base preview got its patch (preview_patch, just before); a region's is read again
  region_changed: push(async (m) => {
    const k = viewer.layers.findIndex((l) => l.name === m.layer);
    viewer.refreshBox(m.box, k);
    changed(m.layer);
    viewer.volume.changed(viewer.layers[k]?.uid, m.box);
    if (previewRegion && viewer.previewLayers().includes(k)) await loadRegion(previewRegion, [m.layer]);
    else viewer.dropRegionPart(k);
  }),
  layer_added: push((m) => {
    viewer.addLayer(m.layer);
    checkLayerCapacity();
    panel.build();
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
    panel.build();
    scheduleSave();
    reloadPreviews().catch((error) => setStatus(error.message, true));
  }),
  geometry_changed: push((m) => {
    scene.upsertGeometry(m.object, m.keep).then(() => panel.build())
      .catch((error) => setStatus(error.message, true));
  }),
  geometry_removed: push((m) => {
    scene.removeGeometry(m.id);
    panel.build();
  }),
  geometry_arrays: push((m) => scene.updateArrays(m.object, m.parts)
    .catch((error) => setStatus(error.message, true))),
  mesh_layer_changed: push((m) => {
    scene.setMeshLayer(m.id, m.layer, m.explicit).then(() => panel.build())
      .catch((error) => setStatus(error.message, true));
  }),
  mesh_layer_removed: push((m) => {
    scene.removeMeshLayer(m.id, m.name);
    panel.build();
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
      setStatus(`${'xyz'[f.axis]}=${f.index} ${f.stage === 'coarse' ? 'coarse' : f.stage === 'lod' ? 'decimated' : f.final ? 'final' : 'reading'} ${lvl} · ${(f.total_bytes / 1e3).toFixed(0)} KB · ${f.rtt_ms.toFixed(0)} ms (read ${f.read_ms.toFixed(0)})`);
    }
  }
}
