/**
 * Mount a geovox iframe using the public viewer URL. If a host imports
 * /viewer/embed.js, omitting url mounts /viewer/embed.html on the same origin.
 *
 * The page shows the server's data and keeps its own view. The returned object drives
 * this page only (the server's update_scene drives every page of a dataset):
 *   ready                            resolves with {view_id, pane} when first shown (once;
 *                                    reconnects are reported by onConnectionChange). If the
 *                                    server is not up yet the page is retried until it is;
 *                                    commands sent before wait for it (up to 30 s each)
 *   getState()                       the view state (camera, slices, layers, objects, pending, ...)
 *   updateScene(patch, {missing, origin})  change it; same patch shape as the state, only
 *                                    what changes; {missing: 'skip'} skips layers / objects /
 *                                    slices this dataset lacks; returns {revision, skipped}
 *   waitReady({timeout})             resolves when what this view needs has loaded; to wait for a change made in
 *                                    Python, use page.wait_ready() there
 *   capture({max_size, pixels, format, transparent, trim, padding, colorbar, dark_text})  {image: data URL
 *                                    (jpeg unless format 'png' or 'pdf'), format, width, height, ready, state};
 *                                    colorbar: true puts the one shown in the page beside it,
 *                                    'only' gives it alone; pixels: the longer side, 256-8000, whatever
 *                                    the size of the page; dark_text: for a transparent image
 *                                    on a light page, whatever the background here
 *   convertCoordinates(position, {from, to})  between 'index', 'coordinate' and 'world'
 *   onChange(cb)                     every change {revision, source, origin, patch}; source is
 *                                    panel, keyboard, pointer, command, link or system, origin
 *                                    the one your updateScene passed (to ignore your own echo)
 *   send(message, {timeout})         a JSON message to the server's @viewer.on_message callback;
 *                                    resolves with its return value (after the changes it made
 *                                    reached this page), rejects with its error
 *   onPick(cb)                       clicks {hit, modifiers}; hit.values are those the page holds (hit.values_quality)
 *   onConnectionChange(cb)           {connected, view_id}; the view_id changes on a reconnect
 *   connection                       the current {connected, view_id}
 *   destroy()
 * Each on...() returns an unsubscribe function. linkViews([a, b]) (below) links views.
 * A page served by the viewer itself (Viewer(host_dir=...)) imports '/embed.js' and calls
 * embedViewer(el, undefined, {pane}): same origin, no embed_origins needed.
 *
 * Options: pane; controls (false hides Settings); sections (Settings sections to show:
 * layers, slices, geometry, view, clip, volume, colorbar, axes, export, shortcuts, details); keyboard (false leaves
 * all keys to the host page); credit (false removes the "Powered by geovox" link); activate
(default true: the view takes the wheel, drags and keys once clicked, so that the page scrolls
over it; false: at once, for a page that is mostly this view).
 */
export function embedViewer(container, url = new URL('.', import.meta.url),
  { pane = 'main', controls = true, sections = null, keyboard = true, credit = true, activate = true } = {}) {
  const base = new URL(url, location.href);
  // Treat an explicit /viewer URL as a directory when resolving embed.html.
  if (!base.pathname.endsWith('/')) base.pathname += '/';
  const src = new URL('embed.html', base);
  if (src.origin !== location.origin) src.searchParams.set('parent_origin', location.origin);
  src.searchParams.set('pane', pane);
  src.searchParams.set('controls', controls ? '1' : '0');
  if (sections) src.searchParams.set('sections', [...sections].join(','));
  if (!keyboard) src.searchParams.set('keyboard', '0');
  if (!credit) src.searchParams.set('credit', '0');
  if (!activate) src.searchParams.set('activate', '0');
  const newFrame = () => {
    const frame = document.createElement('iframe');
    frame.title = 'geovox viewer';
    Object.assign(frame.style, { width: '100%', height: '100%', border: '0', display: 'block' });
    frame.src = src.href;
    return frame;
  };
  let iframe = newFrame();
  const events = new EventTarget();
  const pending = new Map();
  let sequence = 0;
  let destroyed = false;
  let started = false;
  const connection = { connected: false, view_id: null };
  let completeReady, failReady;
  const ready = new Promise((resolve, reject) => {
    completeReady = resolve;
    failReady = reject;
  });
  ready.catch(() => {});  // rejected only by destroy()

  // Until the page loads (the server may be down or still starting), load it again with a
  // growing delay. Once loaded, the page reconnects by itself.
  let loaded = false;
  let retryDelay = 2000;
  let waited = 0;
  let retryTimer = setTimeout(function retry() {
    if (loaded || destroyed) return;
    waited += retryDelay;
    if (waited >= 30000 && waited - retryDelay < 30000) {
      console.warn(`geovox: no viewer at ${src.origin} yet; retrying. Check the URL, that the server `
        + `runs, and that ${location.origin} is in the server's embed_origins.`);
    }
    // a new frame: browsers may refuse to reload a frame that shows an error page
    const next = newFrame();
    iframe.replaceWith(next);
    iframe = next;
    retryDelay = Math.min(retryDelay * 2, 30000);
    retryTimer = setTimeout(retry, retryDelay);
  }, retryDelay);

  function disconnect(message) {
    destroyed = true;
    clearTimeout(retryTimer);
    const error = new Error(message);
    failReady(error);
    for (const entry of pending.values()) {
      clearTimeout(entry.timer);
      entry.reject(error);
    }
    pending.clear();
  }

  function receive(event) {
    if (event.origin !== src.origin || event.source !== iframe.contentWindow) return;
    const data = event.data ?? {};
    if (data.type === 'geovox:embed-loaded') {
      loaded = true;
      clearTimeout(retryTimer);
    } else if (data.type === 'geovox:embed-ready') {
      loaded = started = true;
      clearTimeout(retryTimer);
      completeReady({ view_id: data.view_id, pane: data.pane });
    } else if (data.type === 'geovox:embed-connection') {
      Object.assign(connection, { connected: !!data.connected, view_id: data.view_id ?? connection.view_id });
      events.dispatchEvent(new CustomEvent('connection', { detail: { ...connection } }));
    } else if (data.type === 'geovox:embed-result') {
      const entry = pending.get(data.id);
      if (!entry) return;
      clearTimeout(entry.timer);
      pending.delete(data.id);
      if (data.error) entry.reject(new Error(data.error));
      else entry.resolve(data.result);
    } else if (data.type === 'geovox:embed-pick') {
      events.dispatchEvent(new CustomEvent('pick', { detail: { hit: data.hit, modifiers: data.modifiers } }));
    } else if (data.type === 'geovox:embed-change') {
      events.dispatchEvent(new CustomEvent('change', { detail: data.change }));
    }
  }

  window.addEventListener('message', receive);
  container.append(iframe);

  const listen = (type) => (callback) => {
    const listener = (event) => callback(event.detail);
    events.addEventListener(type, listener);
    return () => events.removeEventListener(type, listener);
  };
  const isPatch = (x) => x && typeof x === 'object' && !Array.isArray(x);

  return {
    get iframe() {
      return iframe;
    },
    ready,
    get connection() {
      return { ...connection };
    },
    /** Low-level request to the page (internal; use the named methods). */
    async command(action, args = {}) {
      if (!started) {
        let timer;
        await Promise.race([ready, new Promise((_, reject) => {
          timer = setTimeout(() => reject(new Error(
            'Viewer not started yet; check the URL, that the server runs, and embed_origins')), 30000);
        })]).finally(() => clearTimeout(timer));
      }
      if (destroyed) throw new Error('Viewer removed');
      const id = String(++sequence);
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => {
          pending.delete(id);
          reject(new Error('Viewer command timed out'));
        }, (['wait_ready', 'send'].includes(action) ? args.timeout + 5 : args.pixels || args.format === 'pdf' ? 300 : 30) * 1000);
        pending.set(id, { resolve, reject, timer });
        iframe.contentWindow.postMessage({ type: 'geovox:embed-command', id, action, args }, src.origin);
      });
    },
    getState() {
      return this.command('get_state');
    },
    updateScene(patch, { missing = 'error', origin = null, ...rest } = {}) {
      if (!isPatch(patch)) throw new Error('updateScene(patch, {missing, origin}): patch must be an object');
      if (Object.keys(rest).length) throw new Error(`updateScene options are missing and origin, not ${Object.keys(rest).join(', ')}`);
      return this.command('update_scene', { patch, missing, origin });
    },
    waitReady({ timeout = 30 } = {}) {
      return this.command('wait_ready', { timeout });
    },
    capture(options = {}) {
      return this.command('capture', { wait_for_detail: true, ...options });
    },
    send(message, { timeout = 60 } = {}) {
      if (!(timeout > 0 && timeout <= 3600)) throw new Error('send(message, {timeout}): timeout in (0, 3600] seconds');
      return this.command('send', { message, timeout });
    },
    convertCoordinates(position, { from = 'index', to = 'coordinate' } = {}) {
      return this.command('convert_coordinates', { position, from, to });
    },
    onPick: listen('pick'),
    onChange: listen('change'),
    onConnectionChange: listen('connection'),
    destroy() {
      window.removeEventListener('message', receive);
      disconnect('Viewer removed');
      iframe.remove();
    },
  };
}

/**
 * Link the cameras and/or slice positions of embedded views: moving one moves the others.
 * views: two or more embedViewer() objects (of datasets with the same grid). Slices are
 * matched by id. On linking, the others take the view of `from` (default: the first).
 * Returns unlink(). Changes made through links are not reported back (no echo), and
 * fast drags only send the latest position, with full-resolution slices after it settles.
 */
export function linkViews(views, { camera = true, slices = true, from = views[0] } = {}) {
  if (!Array.isArray(views) || views.length < 2) throw new Error('linkViews(views): give two or more views');
  if (!camera && !slices) throw new Error('linkViews: link the camera, the slices or both');
  const part = (patch) => {
    const out = {};
    if (camera && patch.camera) out.camera = patch.camera;
    const moved = slices ? (patch.slices ?? []).filter((s) => s.id !== undefined && s.index !== undefined) : [];
    if (moved.length) out.slices = moved.map(({ id, index }) => ({ id, index }));
    return out;
  };
  // per target: the latest change not sent yet, and one request in flight
  const queued = new Map();
  const busy = new Set();
  const merge = (a, b) => {
    const out = { ...a, ...b };
    if (a?.camera && b.camera) out.camera = { ...a.camera, ...b.camera };
    if (a?.slices && b.slices) {
      const byId = new Map(a.slices.map((s) => [s.id, s]));
      for (const s of b.slices) byId.set(s.id, s);
      out.slices = [...byId.values()];
    }
    return out;
  };
  async function send(view, patch) {
    queued.set(view, merge(queued.get(view), patch));
    if (busy.has(view)) return;
    busy.add(view);
    try {
      while (queued.has(view)) {
        const next = queued.get(view);
        queued.delete(view);
        // source 'link': applied with the slice settle delay and not reported back
        await view.command('update_scene', { patch: next, missing: 'skip', source: 'link' })
          .catch((error) => console.warn('geovox link:', error.message));
      }
    } finally {
      busy.delete(view);
    }
  }
  let active = true;
  const off = views.map((view) => view.onChange(({ source, patch }) => {
    if (!active || source === 'link' || source === 'system') return;
    const change = part(patch ?? {});
    if (!change.camera && !change.slices) return;
    for (const other of views) if (other !== view) send(other, change);
  }));
  // start from one view; reconnected views take it again
  const syncFrom = async (source) => {
    const state = await source.getState();
    const change = part({ camera: state.camera, slices: state.slices });
    for (const other of views) if (other !== source && active) send(other, change);
  };
  from.ready.then(() => active && syncFrom(from)).catch(() => {});
  const offConnection = views.map((view) => view.onConnectionChange(({ connected }) => {
    const other = views.find((v) => v !== view && v.connection.connected);
    if (connected && active && other) syncFrom(other).catch(() => {});
  }));
  return () => {
    active = false;
    for (const f of [...off, ...offConnection]) f();
  };
}
