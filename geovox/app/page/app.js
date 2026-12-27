// The page of the `geovox` command: Open, Overlay, and the embedded view.
import { embedViewer } from '../embed.js';

const $ = (selector) => document.querySelector(selector);
const SHOWN = 300;  // rows of the list; typing narrows it

let state = {};
let embed = null;
let shown = null;  // pane in the view
let socket = null;
let sequence = 0;
let loading = null;  // {id, name, done, since} of the volume being loaded
const replies = new Map();

// --------------------------------------------------------------- server
function connect() {
  const url = new URL('../files', location.href);
  url.protocol = url.protocol.replace('http', 'ws');
  socket = new WebSocket(url);
  socket.onopen = () => setStatus('');
  socket.onmessage = (event) => {
    const m = JSON.parse(event.data);
    if (m.type === 'state') {
      state = m;
      render();
      return;
    }
    if (m.type === 'progress') {
      if (!replies.has(m.id)) return;  // cancelled
      if (m.name) loading = { id: m.id, name: m.name, since: performance.now() };
      loading.done = m.done;
      loading.stage = m.stage;
      renderLoading();
      return;
    }
    const entry = replies.get(m.id);
    replies.delete(m.id);
    if (m.error) entry?.reject(new Error(m.error));
    else entry?.resolve(m.result);
  };
  socket.onclose = () => {
    for (const entry of replies.values()) entry.reject(new Error('Connection lost'));
    replies.clear();
    setStatus('Disconnected; reconnecting…');
    setTimeout(connect, 2000);
  };
}

function request(action, args = {}) {
  if (socket?.readyState !== WebSocket.OPEN) return Promise.reject(new Error('Not connected'));
  const id = ++sequence;
  return new Promise((resolve, reject) => {
    replies.set(id, { resolve, reject });
    socket.send(JSON.stringify({ ...args, action, id }));
  });
}

function setStatus(text) {
  $('#status-text').textContent = text;
  $('#status').hidden = !text;
}

async function run(action, args) {
  setStatus('');
  try {
    const result = await request(action, args);
    if (result?.browse) ask(action, result.browse);  // holds several volumes: choose one
    if (result?.form) askHow(action, result.form);    // does not say its shape
  } catch (error) {
    setStatus(error.message);  // until closed or the next action: it may hold a command to copy
  }
  // the new view shows itself soon; until then the loading box stays
  if (loading && !replies.has(loading.id)) Object.assign(loading, { done: null, stage: 'Preparing the view…', ready: true });
  renderLoading();
  if (embed && action === 'open') await Promise.race([embed.ready, new Promise((r) => setTimeout(r, 10000))]).catch(() => {});
  if (!replies.has(loading?.id)) {
    loading = null;
    renderLoading();
  }
}

// --------------------------------------------------------------- display
const el = (tag, props, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
};
const ICONS = {
  folder: 'M2 4.3c0-.5.4-.8.8-.8h3l1.5 1.6h5.9c.5 0 .8.4.8.8v6c0 .5-.3.8-.8.8H2.8c-.4 0-.8-.3-.8-.8z',
  volume: 'M8 1.8 13.5 4.8v6.4L8 14.2l-5.5-3V4.8zM2.5 4.8 8 7.8l5.5-3M8 7.8v6.4',
  close: 'm4 4 8 8m0-8-8 8',
};
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.append(document.createElementNS(ns, 'path'));
  svg.firstChild.setAttribute('d', ICONS[name]);
  return svg;
}

// the order of the dimensions in the file, next to its name; a click changes it
const spaced = (order) => [...order].join(', ');
function orderButton(kind, path, how) {
  if (!how) return '';
  const button = el('button', { className: 'order', title: 'Order of the dimensions in the file: i inline, x crossline, t time. Click to change',
    disabled: Boolean(loading) }, spaced(how.order));
  button.onclick = () => ($('#menu').hidden ? openMenu(button, kind, path, how) : closeMenu());
  return button;
}

function render() {
  document.title = state.name ? `${state.name} · geovox` : 'geovox';
  $('#empty').hidden = Boolean(state.pane);
  $('#names').replaceChildren(...(state.pane ? [
    el('strong', { className: 'clip', title: state.path }, state.name),
    orderButton('open', state.path, state.how),
    ...state.overlays.map(({ path, name, how }) => el('span', { className: 'chip', title: path }, el('span', { className: 'clip' }, name),
      orderButton('overlay', path, how),
      el('button', { title: `Remove ${name}`, ariaLabel: `Remove ${name}`, onclick: () => run('overlay', { path }) }, icon('close')))),
  ] : []));
  closeMenu();
  renderLoading();
  if (shown === state.pane) return;
  embed?.destroy();
  shown = state.pane;
  embed = shown ? embedViewer($('#mount'), undefined, { pane: shown, activate: false }) : null;
}

function renderLoading() {
  $('#open').disabled = !state.sep || Boolean(loading);
  $('#overlay').disabled = !state.pane || Boolean(loading);
  for (const button of document.querySelectorAll('#names button')) button.disabled = Boolean(loading);
  const wait = loading ? 200 - (performance.now() - loading.since) : 0;
  $('#loading').hidden = !loading || wait > 0;  // quick ones do not flash
  $('#empty').style.color = $('#loading').hidden ? '' : 'transparent';
  if (!loading) return;
  if (wait > 0) setTimeout(renderLoading, wait + 5);
  const known = typeof loading.done === 'number';
  $('#loading').classList.toggle('unknown', !known);
  $('#loading-name').textContent = `Loading ${loading.name}`;
  $('#loading-done').textContent = known ? `Reading ${Math.round(loading.done * 100)} %` : loading.stage ?? 'Opening…';
  $('#cancel').style.visibility = loading.ready ? 'hidden' : '';
  $('#loading .track div').style.width = known ? `${loading.done * 100}%` : '';
}

$('#cancel').onclick = () => {
  if (!loading) return;
  const entry = replies.get(loading.id);
  replies.delete(loading.id);  // free the page now; the server stops after the block it reads
  socket.send(JSON.stringify({ action: 'cancel', request: loading.id, id: ++sequence }));
  loading = null;
  renderLoading();
  entry?.resolve(null);
};

// --------------------------------------------------------------- how to read a file
const ORDERS = ['ixt', 'xit', 'itx', 'xti', 'tix', 'txi'];
const volumeShape = (shape, order) => [...'ixt'].map((axis) => shape[order.indexOf(axis)] || '?').join(' × ');

function openMenu(button, kind, path, how) {
  const again = (change) => {
    closeMenu();
    run(kind, { path, how: { ...how, ...change } });
  };
  $('#menu').replaceChildren(
    el('p', {}, `${how.shape.join(' × ')} in the file`),
    ...ORDERS.map((order) => el('button', { className: order === how.order ? 'row on' : 'row', type: 'button',
      onclick: () => (order === how.order ? closeMenu() : again({ order })) },
    el('span', {}, spaced(order)), el('em', {}, volumeShape(how.shape, order)))),
    ...(how.dtype ? [el('button', { className: 'row', type: 'button', onclick: () => {
      closeMenu();
      askHow(kind, { ...how, path, name: path.split(/[\\/]/).pop(), raw: true, orders: ORDERS });
    } }, 'Shape and type…')] : []));
  $('#menu').hidden = false;
  const box = button.getBoundingClientRect();
  $('#menu').style.left = `${Math.max(12, Math.min(box.left - 10, innerWidth - $('#menu').offsetWidth - 12))}px`;
}

function closeMenu() {
  $('#menu').hidden = true;
}
addEventListener('pointerdown', (event) => {
  if (!event.target.closest('#menu, .order')) closeMenu();
});
addEventListener('blur', closeMenu);  // a click into the view
addEventListener('keydown', (event) => {
  if (event.key !== 'Escape') return;
  closeMenu();
  $('#how').hidden = true;
});

const WIDTH = { float64: 8, float32: 4, float16: 2, int32: 4, int16: 2, int8: 1, uint32: 4, uint16: 2, uint8: 1 };
let asked = null;  // {action, form}

function askHow(kind, form) {
  asked = { action: kind, form };
  $('#how-name').textContent = form.name;
  $('#how-note').textContent = form.raw ? `${form.size.toLocaleString('en')} bytes; the file does not say how to read them`
    : `${form.shape.join(' × ')}; more than one order fits the volume under it`;
  $('#how-raw').hidden = !form.raw;
  if (form.raw) {
    [...$('#how-shape').querySelectorAll('input')].forEach((input, k) => { input.value = form.shape[k] ?? ''; });
    $('#how-type').value = form.dtype.replace(/^[<>]/, '');
    $('#how-bytes').value = form.dtype.startsWith('>') ? '>' : '<';
    $('#how-offset').value = form.offset;
  }
  $('#how-order').replaceChildren(...form.orders.map((order) => el('option', { value: order }, spaced(order))));
  $('#how-order').value = form.order;
  $('#how').hidden = false;
  checkHow();
  ($('#how-shape').querySelector('input:placeholder-shown') ?? $('#how-open')).focus();
}

// what the form says, or null when it does not account for every byte
function checkHow() {
  const { form } = asked;
  const inputs = [...$('#how-shape').querySelectorAll('input')];
  const how = { order: $('#how-order').value };
  let shape = form.shape;
  let note = '';
  let fits = true;
  if (form.raw) {
    const type = $('#how-type').value;
    how.dtype = ($('#how-bytes').value === '>' && WIDTH[type] > 1 ? '>' : '') + type;
    how.offset = Number($('#how-offset').value || 0);
    const samples = (form.size - how.offset) / WIDTH[type];
    shape = inputs.map((input) => Number(input.value));
    inputs.forEach((input) => { input.placeholder = ' '; });
    const open = shape.findIndex((n) => !n);
    if (shape.filter((n) => n > 0).length === 2) {  // the third follows from the size
      const rest = samples / shape.reduce((a, n) => a * (n || 1), 1);
      if (Number.isInteger(rest) && rest > 0) {
        shape[open] = rest;
        inputs[open].placeholder = rest;
      }
    }
    const need = shape.reduce((a, n) => a * n, 1);
    if (!shape.every((n) => Number.isInteger(n) && n > 0)) {
      fits = false;
      note = shape.filter((n) => n > 0).length === 2 ? 'No third dimension fits the size of the file'
        : `${samples.toLocaleString('en')} samples; give two dimensions and the third follows`;
    } else if (need !== samples) {
      fits = false;
      const off = need * WIDTH[type] + how.offset - form.size;
      note = `${Math.abs(off).toLocaleString('en')} bytes ${off > 0 ? 'more than the file has' : 'of the file left over'}`;
    }
    how.shape = shape;
  } else Object.assign(how, form.keep);
  $('#how-check').className = fits ? '' : 'bad';
  $('#how-check').textContent = fits ? `${volumeShape(shape, how.order)}  (inline × crossline × time)` : note;
  $('#how-open').disabled = !fits;
  return fits ? how : null;
}
$('#how').oninput = checkHow;
$('#how').onsubmit = (event) => {
  event.preventDefault();
  const how = checkHow();
  if (!how) return;
  $('#how').hidden = true;
  run(asked.action, { path: asked.form.path, how });
};
$('#how-cancel').onclick = () => { $('#how').hidden = true; };
$('#status-close').onclick = () => setStatus('');

// --------------------------------------------------------------- path box
let action = 'open';
let folder = null;   // the one listed, ending in a separator
let listing = null;  // promise of its entries
let rows = [];       // [{name, folder}] as shown
let active = 0;

function pick(kind) {
  $('#how').hidden = true;
  // on the user's own machine the system's file dialog, but it cannot look into a container
  if (state.dialog && !(kind === 'overlay' && state.inside)) run(kind);
  else ask(kind, state.folder);
}

function ask(kind, path) {
  action = kind;
  folder = null;
  $('#path').value = path;
  $('#path').placeholder = kind === 'open' ? 'Open a volume' : 'Overlay a volume of the same shape';
  $('#picker').hidden = false;
  $('#path').focus();
  refresh();
}

const close = () => {
  $('#picker').hidden = true;
};

const slashes = (path) => path.replace(/[\\/]+/g, '/');
const above = (path) => path.replace(/[^\\/]+[\\/]+$/, '');

// "<folder><sep><start of a name>"; Windows accepts both separators
function split() {
  const path = $('#path').value.trim().replace(/^"|"$/g, '');
  const at = Math.max(path.lastIndexOf(state.sep), path.lastIndexOf('/')) + 1;
  return [path.slice(0, at), path.slice(at)];
}

async function refresh() {
  const [dir, name] = split();
  if (dir !== folder) {
    folder = dir;
    listing = request('list', { path: dir });
  }
  let entries;
  let error = null;
  try {
    entries = await listing;
  } catch (reason) {
    entries = { folders: [], volumes: [] };
    error = reason.message;
  }
  if (split().join('') !== dir + name) return;  // typed on meanwhile
  const typed = name.toLowerCase();
  const matches = (entry) => entry.toLowerCase().includes(typed) && (!entry.startsWith('.') || typed.startsWith('.'));
  const starts = (entry) => Number(!entry.name.toLowerCase().startsWith(typed));
  rows = [...entries.folders.filter(matches).map((n) => ({ name: n, folder: true })),
    ...entries.volumes.filter(matches).map((n) => ({ name: n }))].sort((a, b) => starts(a) - starts(b));
  if (!typed && above(dir) && above(dir) !== dir) rows.unshift({ name: '..', folder: true });
  const more = rows.length - SHOWN;
  rows = rows.slice(0, SHOWN);
  active = 0;
  $('#list').replaceChildren(...rows.map((entry, k) => {
    const node = el('div', { className: entry.folder ? 'row' : 'row volume' }, icon(entry.folder ? 'folder' : 'volume'),
      el('span', { className: 'clip' }, entry.name));
    if (action === 'overlay' && state.overlays.some(({ path }) => slashes(path) === slashes(folder + entry.name))) {
      node.append(el('em', {}, 'shown; choose to remove'));
    }
    node.onmousedown = (event) => event.preventDefault();  // the input keeps the focus
    node.onclick = () => choose(entry);
    return node;
  }));
  const note = error ?? (more > 0 ? `${more} more; type to narrow` : rows.length ? '' : 'Nothing here');
  if (note) $('#list').append(Object.assign(document.createElement('p'), { textContent: note }));
  mark(rows[0]?.name === '..' && rows.length > 1 ? 1 : 0);
}

function mark(k) {
  const nodes = $('#list').querySelectorAll('.row');
  if (!nodes.length) return;
  nodes[active]?.classList.remove('on');
  active = (k + nodes.length) % nodes.length;
  nodes[active].classList.add('on');
  nodes[active].scrollIntoView({ block: 'nearest' });
}

function choose(entry) {
  if (!entry) return;
  if (!entry.folder) {
    close();
    run(action, { path: folder + entry.name });
    return;
  }
  $('#path').value = entry.name !== '..' ? folder + entry.name + state.sep
    : above(folder);
  refresh();
}

$('#open').onclick = () => pick('open');
$('#overlay').onclick = () => pick('overlay');
$('#path').oninput = refresh;
$('#path').onblur = close;
$('#path').onkeydown = (event) => {
  if (event.key === 'ArrowDown') mark(active + 1);
  else if (event.key === 'ArrowUp') mark(active - 1);
  else if (event.key === 'Escape') close();
  else if (event.key === 'Tab' && rows[active]?.folder) choose(rows[active]);
  else return;
  event.preventDefault();
};
$('#picker').onsubmit = async (event) => {
  event.preventDefault();
  const before = active;
  await refresh();  // a path pasted just before Enter
  choose(rows[Math.min(before, rows.length - 1)]);
};

connect();
