const origin = location.origin;
const $ = (id) => document.getElementById(id);
const link = $('link');
const root = $('views');
const selector = $('dataset');
const params = new URLSearchParams(location.search);
const requestedMode = params.get('mode');
let selectorPage = -1;
let active = null;
let settingsView = null;
let visits = 0;
let visible = [];

// Resolve the catalog and pane iframes within the same viewer mount.
const response = await fetch('./comparison.json?include_settings=1');
if (!response.ok) throw new Error('Cannot load comparison data sets');
const { datasets, grid, mode, linked, initial_index, cache_size } = await response.json();
const pageSize = grid[0] * grid[1];
// default: keep two pages loaded, so flipping back and forth does not reload previews
const cacheSize = cache_size ?? 2 * pageSize;
const modes = ['grid', 'single', 'swipe'];
let shownMode = modes.includes(requestedMode) ? requestedMode : mode;
let single = shownMode === 'single';
let swipe = shownMode === 'swipe';
let index = initial_index;
let pair = [0, initial_index || 1];  // swipe: the data sets left and right of the divider
let split = 50;                      // the divider, percent of the width
let page = Math.floor(index / pageSize);
link.checked = linked;
$('credit').hidden = params.get('credit') === '0' || datasets.some(({ credit }) => credit === false);
root.style.setProperty('--columns', String(grid[1]));
const views = datasets.map(({ pane, name, controls }) => ({ pane, name,
  controls: controls && params.get('controls') !== '0',  // false: no Settings
  state: null, section: null, frame: null, settings: null, ready: false, visited: 0 }));

// Both sides of the divider must show the same place: swipe always links.
const isLinked = () => swipe || link.checked;

function syncSettings(focusView = null) {
  for (const view of visible) {
    const open = settingsView === view;
    view.settings.setAttribute('aria-expanded', String(open));
    if (view.ready) view.frame.contentWindow.postMessage(
      { type: 'geovox:settings', open, focus: focusView === view, overlayHeader: !single,
        side: swipe ? (view === visible[0] ? 'left' : 'right') : null }, origin);
  }
  const button = $('single-settings');
  button.hidden = !single || !views[index].controls;
  button.setAttribute('aria-expanded', String(single && settingsView === views[index]));
}

function toggleSettings(view) {
  settingsView = settingsView === view ? null : view;
  if (swipe && settingsView) {  // uncover the whole panel
    const room = Math.min(100, 100 * 330 / root.clientWidth);
    setSplit(view === visible[0] ? Math.max(split, room) : Math.min(split, 100 - room));
  }
  syncSettings(settingsView);
}

// Panes are driven through the public embed bridge: get_state / update_scene commands
// and change notifications. view.state = {camera, slices: {id: index}} of each pane.
let sequence = 0;
const commands = new Map();

function command(view, action, args = {}) {
  return new Promise((resolve, reject) => {
    const id = String(++sequence);
    commands.set(id, { resolve, reject });
    view.frame.contentWindow.postMessage({ type: 'geovox:embed-command', id, action, args }, origin);
  });
}

function mergeState(view, state) {
  if (!view.state || !state) return;
  if (state.camera) view.state.camera = { ...view.state.camera, ...state.camera };
  for (const [id, position] of Object.entries(state.slices ?? {})) {
    if (Object.hasOwn(view.state.slices, id)) view.state.slices[id] = position;
  }
}

// a change notification's patch -> {camera, slices: {id: index}}
function linkedPart(patch) {
  const state = {};
  if (patch.camera) state.camera = patch.camera;
  const slices = (patch.slices ?? []).filter((s) => s.id !== undefined && s.index !== undefined);
  if (slices.length) state.slices = Object.fromEntries(slices.map((s) => [s.id, s.index]));
  return state;
}

function sendLink(view) {
  if (view.ready) view.frame.contentWindow.postMessage({ type: 'geovox:link', linked: isLinked() }, origin);
}

function applyView(view, state = view.state) {
  if (!view.ready || view.section.hidden || !state) return;
  const patch = {};
  if (state.camera) patch.camera = state.camera;
  if (state.slices) patch.slices = Object.entries(state.slices).map(([id, index]) => ({ id, index }));
  // source 'link': the pane does not report it back, so links do not echo
  command(view, 'update_scene', { patch, missing: 'skip', source: 'link' }).catch((error) => console.warn(error.message));
}

function syncViews(source, state = source.state) {
  for (const view of visible) {
    if (view === source || !view.ready) continue;
    mergeState(view, state);
    applyView(view, state);
  }
}

function setSplit(percent) {
  split = Math.max(0, Math.min(100, percent));
  root.style.setProperty('--split', split + '%');
  $('divider').setAttribute('aria-valuenow', String(Math.round(split)));
}

// Colors on the two sides compare only when the volumes, and the layers both have, use the
// same range and colormap. Styles are per view, so say when they do not match.
let rangeTicket = 0;
async function checkRanges() {
  const ticket = ++rangeTicket;
  const [a, b] = visible;
  if (!swipe || !a.ready || !b.ready) {
    $('ranges').textContent = '';
    return;
  }
  const [left, right] = (await Promise.all([a, b].map((view) => command(view, 'get_state')))).map((s) => s.layers);
  if (ticket !== rangeTicket) return;
  const pairs = [[left[0], right[0]], ...left.slice(1).map((l) => [l, right.slice(1).find((r) => r.name === l.name)])];
  const differs = (key) => pairs.some(([l, r]) => l && r && l.kind !== 'rgba' && r.kind !== 'rgba'
    && JSON.stringify(l[key]) !== JSON.stringify(r[key]));
  const what = [differs('clim') && 'color ranges', differs('cmap') && 'colormaps'].filter(Boolean).join(' and ');
  $('ranges').textContent = what ? `Different ${what}: colors do not compare` : '';
}
const updateRanges = () => checkRanges().catch((error) => console.warn(error.message));

// Swipe: messages take a frame or two, which would tear the picture at the divider while it
// turns. A pane calls this at once instead, and the linked update follows when it rests.
let followed = false;
let restTimer = 0;
window.geovoxCameraMoved = (source, camera) => {
  if (!swipe) return;
  const other = visible.find((view) => view.frame.contentWindow !== source);
  if (!other.ready || !visible.some((view) => view.frame.contentWindow === source)) return;
  other.frame.contentWindow.geovoxFollowCamera?.(camera);
  followed = true;
};

function mount(view) {
  view.section = document.createElement('section');
  const header = document.createElement('header');
  header.className = 'pane-header';
  const title = document.createElement('h2');
  title.textContent = view.name;
  title.title = view.name;
  title.id = view.pane + '-title';
  view.settings = document.createElement('button');
  view.settings.type = 'button';
  view.settings.textContent = 'Settings';
  view.settings.hidden = !view.controls;
  view.settings.setAttribute('aria-label', 'Settings for ' + view.name);
  view.settings.addEventListener('click', () => toggleSettings(view));
  header.append(title, view.settings);
  view.frame = document.createElement('iframe');
  view.frame.id = view.pane;
  view.frame.title = view.name;
  view.frame.src = './?pane=' + encodeURIComponent(view.pane) + (view.controls ? '' : '&controls=0');
  view.section.append(header, view.frame);
  root.append(view.section);
}

function showViews() {
  const first = page * pageSize;
  const group = views.slice(first, first + pageSize);
  visible = swipe ? pair.map((i) => views[i]) : single ? [views[index]] : group;
  const selected = new Set(visible);
  if (!selected.has(settingsView)) settingsView = null;
  const mounted = views.filter((view) => view.frame);
  const keep = mounted.filter((view) => !selected.has(view)).sort((a, b) => b.visited - a.visited);
  for (const view of keep.slice(Math.max(0, cacheSize - visible.length))) {
    view.section.remove();
    view.frame = view.section = view.settings = null;
    view.ready = false;
  }
  for (const view of views) {
    if (view.section && !selected.has(view)) view.section.hidden = true;
  }
  for (const view of visible) {
    const revealing = !view.section || view.section.hidden;
    if (!view.section) mount(view);
    view.section.hidden = false;
    view.visited = ++visits;
    // Moving an iframe in the DOM would reload it. Grid placement keeps its session.
    view.section.style.order = visible.indexOf(view);
    view.section.classList.toggle('left', swipe && view === visible[0]);
    view.section.classList.toggle('right', swipe && view === visible[1]);
    if (view.ready) {
      if (revealing) {
        if (isLinked() && active && active !== view) mergeState(view, active.state);
        applyView(view);
      }
    }
  }
  root.classList.toggle('one', visible.length === 1);
  root.classList.toggle('single', single);
  root.classList.toggle('swipe', swipe);
  for (const button of $('modes').children) button.setAttribute('aria-pressed', String(button.dataset.mode === shownMode));
  $('divider').hidden = $('pair').hidden = !swipe;
  $('link-label').hidden = swipe;
  $('left').value = String(pair[0]);
  $('right').value = String(pair[1]);
  $('navigation').hidden = swipe || (!single && views.length <= pageSize);
  selector.hidden = !single;
  if (single && selectorPage !== page) {
    selector.replaceChildren(...group.map((view, i) => new Option(view.name, String(first + i))));
    selectorPage = page;
  }
  selector.value = String(index);
  $('previous').disabled = single ? index === first : page === 0;
  $('next').disabled = single ? index + 1 >= first + group.length : first + pageSize >= views.length;
  $('position').textContent = single ? `${index - first + 1} / ${group.length}`
    : `${first + 1}–${first + visible.length} / ${views.length}`;
  syncSettings();
  updateRanges();
}

function setMode(next) {
  if (next === shownMode) return;
  const last = views.indexOf(active);
  shownMode = next;
  single = next === 'single';
  swipe = next === 'swipe';
  if (single && visible.includes(active) && Math.floor(last / pageSize) === page) index = last;
  showViews();
  for (const view of visible) sendLink(view);
  if (isLinked() && active) syncViews(active);
}

// Choosing what the other side shows swaps the two.
function choose(side, value) {
  if (value === pair[1 - side]) pair.reverse();
  else pair[side] = value;
  showViews();
}

function step(delta, keyboard = false) {
  if (keyboard) root.focus({ preventScroll: true });
  if (single) {
    const first = page * pageSize;
    const last = Math.min(views.length, first + pageSize) - 1;
    index = Math.max(first, Math.min(last, index + delta));
  } else {
    page = Math.max(0, Math.min(Math.ceil(views.length / pageSize) - 1, page + delta));
    index = page * pageSize;
  }
  showViews();
}

window.addEventListener('message', (event) => {
  if (event.origin !== origin) return;
  const view = views.find(({ frame }) => frame?.contentWindow === event.source);
  if (!view) return;
  const { type, step: delta } = event.data ?? {};
  if (type === 'geovox:embed-result') {
    const entry = commands.get(event.data.id);
    commands.delete(event.data.id);
    if (event.data.error) entry?.reject(new Error(event.data.error));
    else entry?.resolve(event.data.result);
  } else if (type === 'geovox:embed-ready') {
    view.ready = true;
    sendLink(view);
    if (!settingsView && visible[0] === view && view.controls && event.data.panelOpen) settingsView = view;
    syncSettings();
    command(view, 'get_state').then((current) => {
      const remembered = view.state;
      view.state = { camera: current.camera, slices: Object.fromEntries(current.slices.map((s) => [s.id, s.index])) };
      if (remembered) mergeState(view, remembered);
      if (isLinked() && active && active !== view) mergeState(view, active.state);
      if (remembered || (isLinked() && active && active !== view)) applyView(view);
      active ??= view;
      updateRanges();
    }).catch((error) => console.warn(error.message));
  } else if (type === 'geovox:embed-change' && view.ready && view.state) {
    const { source, patch } = event.data.change;
    if (swipe && patch.layers) updateRanges();
    if (source === 'link' || source === 'system') return;
    const state = linkedPart(patch);
    if (!state.camera && !state.slices) return;
    mergeState(view, state);
    active = view;
    if (swipe && followed && state.camera) {
      followed = false;
      clearTimeout(restTimer);
      restTimer = setTimeout(() => { if (swipe) syncViews(active, { camera: active.state.camera }); }, 150);
      delete state.camera;
      if (!state.slices) return;
    }
    if (isLinked()) syncViews(view, state);
  } else if (type === 'geovox:step' && single && !view.section.hidden && (delta === 1 || delta === -1)) {
    step(delta, true);
  } else if (type === 'geovox:set-link' && typeof event.data.linked === 'boolean') {
    if (swipe) {
      sendLink(view);
    } else if (link.checked !== event.data.linked) {
      link.checked = event.data.linked;
      link.dispatchEvent(new Event('change'));
    }
  } else if (type === 'geovox:settings-closed' && settingsView === view) {
    settingsView = null;
    syncSettings();
    (single ? $('single-settings') : view.settings).focus();
  }
});

link.addEventListener('change', () => {
  for (const view of views) if (view.frame) sendLink(view);
  if (link.checked && active) syncViews(active);
});
$('modes').addEventListener('click', (event) => {
  if (event.target.dataset.mode) setMode(event.target.dataset.mode);
});
for (const [side, id] of ['left', 'right'].entries()) {
  $(id).append(...views.map((view, i) => new Option(view.name, String(i))));
  $(id).addEventListener('change', (event) => choose(side, Number(event.target.value)));
}
const divider = $('divider');
divider.addEventListener('pointerdown', (event) => {
  if (event.button === 0) divider.setPointerCapture(event.pointerId);
});
divider.addEventListener('pointermove', (event) => {
  if (!divider.hasPointerCapture(event.pointerId)) return;
  const box = root.getBoundingClientRect();
  setSplit(100 * (event.clientX - box.left) / box.width);
});
divider.addEventListener('keydown', (event) => {
  const delta = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
  if (!delta) return;
  setSplit(split + delta * (event.shiftKey ? 10 : 1));
  event.preventDefault();
});
setSplit(split);
$('previous').addEventListener('click', () => step(-1));
$('next').addEventListener('click', () => step(1));
$('single-settings').addEventListener('click', () => toggleSettings(views[index]));
selector.addEventListener('change', () => step(Number(selector.value) - index));
window.addEventListener('keydown', (event) => {
  if (!single || event.ctrlKey || event.altKey || event.metaKey
      || event.target.closest?.('input, select, textarea, [contenteditable]')) return;
  if (event.key === '[' || event.key === ']') {
    step(event.key === '[' ? -1 : 1, true);
    event.preventDefault();
  }
});
showViews();
