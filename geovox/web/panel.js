// Settings: the panel that shows the state of the page and changes it, through scene.apply().

import { SLICE_KEY } from './input.js';

const $ = (sel) => document.querySelector(sel);
const AXES = ['x', 'y', 'z'];
// numbers as the panel and the readout show them
export const fmt = (v) => (Number.isFinite(v)
  ? v.toLocaleString('en-US', { maximumSignificantDigits: 6, useGrouping: false })
  : String(v));

// Saving an image. theme: text for the page's background, else dark; pixels: of the longer side
const IMAGE_PIXELS = [[640, '480p'], [960, '540p'], [1280, '720p'], [1920, '1080p'], [2560, '2K'], [3840, '4K'], [7680, '8K']];
export const imageOptions = { colorbar: true, theme: false, pixels: 2560 };
export function readImageOptions() {
  try { Object.assign(imageOptions, JSON.parse(localStorage['geovox:image'] ?? '{}')); } catch { /* no storage */ }
  if (!IMAGE_PIXELS.some(([n]) => n === imageOptions.pixels)) imageOptions.pixels = 2560;
}
readImageOptions();
function keepImageOptions() {
  try { localStorage['geovox:image'] = JSON.stringify(imageOptions); } catch { /* no storage */ }
}

const EXPORT_BYTES = { u8: 1, label: 1, u16: 2, f2: 2, f4: 4, rgba: 4 };  // per sample
// Saving the view as HTML: how many positions of each slice, bits per value
export const exportOptions = { count: 1, bits: 8 };

export function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k in e) e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...children);
  return e;
}

function gpuName(viewer) {
  const gl = viewer.renderer.getContext();
  const ext = gl.getExtension('WEBGL_debug_renderer_info');
  const name = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
  return name.replace(/^ANGLE \(|\)$/g, '').replace(/\s*\(0x[0-9A-Fa-f]+\)/, '').split(' Direct3D')[0];
}

// app: {viewer, scene, init (of the server, the latest), update(patch), saveImage(format, alone),
// saveHtml(), exporting, controls: false for a page without Settings, inComparison, keyboard,
// sections: a Set of those to show, null for all}
export function createPanel(app) {
  const { viewer, scene, sections, keyboard } = app;
  const openSections = { layers: true, slices: true };
  let volumeUsed = Boolean(sections?.has('volume'));  // its settings appear once it has been switched on
  let performanceText = '';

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
    panel.hidden = !open || !app.controls;
    if (geometryStale) syncGeometryPanel();
    toggle.hidden = app.inComparison || open || !app.controls;
    toggle.setAttribute('aria-expanded', String(open));
    if (focus && open) $('#settings-close').focus();
    if (focus && !open && !app.inComparison) toggle.focus();
    if (announce && app.inComparison) {
      window.parent.postMessage({ type: 'geovox:settings-closed' }, location.origin);
    }
  }

  // the current positions, plus `count` spread evenly along each axis that shows a slice
  function exportStops(count) {
    const stops = {};
    viewer.slices.forEach(({ axis, index, visible }) => {
      const at = stops[AXES[axis]] ??= new Set();
      at.add(index);
      if (count > 1 && visible) {
        for (let i = 0; i < count; i++) at.add(Math.round((i + 0.5) / count * app.init.shape[axis] - 0.5));
      }
    });
    return Object.fromEntries(Object.entries(stops).map(([axis, at]) => [axis, [...at].sort((a, b) => a - b)]));
  }

  function syncExport() {
    const button = $('#save-html');
    if (!button) return;
    button.disabled = app.exporting;
    button.textContent = app.exporting ? 'Preparing…' : 'Save HTML';
    const perSample = viewer.layers.reduce((n, l) => n + (l.encoding === 'u8' ? exportOptions.bits / 8 : EXPORT_BYTES[l.encoding] ?? 4), 0);
    const samples = Object.entries(exportStops(exportOptions.count)).reduce((n, [axis, at]) =>
      n + at.length * app.init.shape.reduce((p, size, a) => (a === AXES.indexOf(axis) ? p : p * size), 1), 0);
    const meshes = [...scene.objects.values()].reduce((n, o) => n + (o.meta.nbytes ?? 0), 0);
    const size = 0.7 + (samples * perSample + meshes) * 4 / 3 / 1e6;  // before compression
    $('#export-size').textContent = `At most about ${size < 10 ? size.toFixed(1) : Math.round(size)} MB`;
  }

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
        const update = (change) => app.update({ layers: [{ name: layer.name, ...change }] });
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
            const up = () => {
              lbl.removeEventListener('pointermove', move);
              lbl.removeEventListener('lostpointercapture', up);
            };
            lbl.addEventListener('pointermove', move);
            lbl.addEventListener('lostpointercapture', up);  // also when the gesture is cancelled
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
        if (!colors) s.append(el('label', { className: 'row', title: 'colors by log(value), for values over decades' },
          el('input', { type: 'checkbox', id: `layer-log-${k}`, onchange: (e) => update({ norm: e.target.checked ? 'log' : 'linear' }) }),
          el('span', {}, 'Log scale')));
        if (k > 0) s.append(el('div', { className: 'row', title: 'add: colors added to the layers below (an RGB blend)' },
          el('span', { className: 'lbl' }, 'blend'),
          el('select', { id: `layer-blend-${k}`, 'aria-label': `${layer.name} blending`, onchange: (e) => update({ blend: e.target.value }) },
            ...['over', 'add'].map((m) => el('option', { value: m }, m)))));
        layers.append(s);
      });
      panel.append(section('layers', 'Layers', layers));
    }
    if (shown('slices') && volume) {
      const sec = el('div');
      const counts = [0, 0, 0];
      const ordinals = [0, 0, 0];
      for (const { axis } of viewer.slices) counts[axis]++;
      viewer.slices.forEach(({ id, axis }, slot) => {
        const ordinal = ++ordinals[axis];
        const name = scene.axes[axis].name + (counts[axis] > 1 ? ` ${ordinal}` : '');
        const max = app.init.shape[axis] - 1;
        const move = (e) => app.update({ slices: [{ id, index: Math.min(Math.max(Math.round(+e.target.value), 0), max) }] });
        const label = { id: `pos-${slot}`, 'aria-label': `${name} slice position`, onchange: move };
        const num = app.init.stops  // an exported page: the positions it holds
          ? el('select', { ...label, disabled: app.init.stops[axis].length < 2 }, ...app.init.stops[axis].map((k) => el('option', { value: k }, k)))
          : el('input', { type: 'number', min: 0, max, ...label });
        const vis = el('input', { type: 'checkbox', id: `vis-${slot}`, 'aria-label': `Show ${name} slice`,
          onchange: (e) => app.update({ slices: [{ id, visible: e.target.checked }] }) });
        sec.append(el('div', { className: 'row' }, vis, el('span', { className: 'lbl axis-name', title: name }, name), num,
          el('span', { className: 'muted' }, `/ ${max}`)));
      });
      sec.append(el('label', { className: 'row' },
        el('input', { type: 'checkbox', id: 'drag-mode', onchange: (e) => app.update({ interaction: { drag_mode: e.target.checked } }) }),
        `Move slices with a plain drag (else ${SLICE_KEY.label} + drag)`));
      sec.append(el('label', { className: 'row' },
        el('input', { type: 'checkbox', id: 'lines', onchange: (e) => app.update({ interaction: { intersection_lines: e.target.checked } }) }),
        'Intersection lines'));
      if (!app.init.stops) sec.append(el('label', { className: 'row' },
        el('input', { type: 'checkbox', id: 'full-res-drag',
          title: 'While dragging, wait for each full-resolution slice instead of showing the preview (fast with local or in-memory data)',
          onchange: (e) => app.update({ interaction: { full_res_drag: e.target.checked } }) }),
        'Full resolution while dragging'));
      sec.append(el('label', { className: 'row' },
        el('input', { type: 'checkbox', id: 'probe', onchange: (e) => app.update({ interaction: { probe: e.target.checked } }) }),
        'Show values under the pointer'));
      sec.append(el('label', { className: 'row' },
        el('input', { type: 'checkbox', id: 'pick', onchange: (e) => app.update({ interaction: { pick: e.target.checked } }) }),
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
          app.update({ camera: { axis_scales: s } });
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
          onchange: () => app.update({ clip: { [name]: read() } }) });
        return el('div', { className: 'row' }, el('span', { className: 'lbl' }, name), input('lo'), input('hi'));
      };
      view.push(
        el('label', { className: 'row' }, el('input', { type: 'checkbox', id: 'clip-enabled',
          onchange: (e) => app.update({ clip: { enabled: e.target.checked } }) }), 'Clip the scene to a box'),
        el('div', { className: 'sub', id: 'clip-options' }, range('x'), range('y'), range('z'),
          el('label', { className: 'row' }, el('input', { type: 'checkbox', id: 'clip-slices',
            onchange: (e) => app.update({ clip: { slices: e.target.checked } }) }), 'Clip the slices too')));
    }
    if (shown('volume') && volume && !app.init.stops) {  // needs every sample: not in an exported page
      const num = (id, label, min, max, step, read, title) => el('label', { className: 'row', title }, el('span', { className: 'lbl' }, label),
        el('input', { type: 'number', id, min, max, step, 'aria-label': `Volume rendering ${label}`,
          onchange: () => app.update({ volume: read() }) }));
      const ramp = () => ({ opacity: [+$('#volume-lo').value, +$('#volume-hi').value] });
      view.push(
        el('div', { id: 'volume-box' },
          el('label', { className: 'row' }, el('input', { type: 'checkbox', id: 'volume-enabled',
            onchange: (e) => app.update({ volume: { enabled: e.target.checked } }) }), 'Render the volume'),
          el('div', { className: 'sub', id: 'volume-options' },
            el('div', { className: 'row', title: 'blend: a translucent cloud; mip: the largest value along each ray; iso: a surface where the ramp starts' },
              el('span', { className: 'lbl' }, 'mode'),
              el('select', { id: 'volume-mode', 'aria-label': 'Volume rendering mode', onchange: (e) => app.update({ volume: { mode: e.target.value } }) },
                ...['blend', 'mip', 'iso'].map((m) => el('option', { value: m }, m)))),
            el('div', { className: 'row', title: 'opacity rises from the first to the second fraction of the clim range' },
              el('span', { className: 'lbl' }, 'ramp'),
              ...['lo', 'hi'].map((side) => el('input', { type: 'number', id: `volume-${side}`, min: 0, max: 1, step: 0.05,
                'aria-label': `Volume rendering opacity ramp ${side === 'lo' ? 'start' : 'end'}`, onchange: () => app.update({ volume: ramp() }) }))),
            num('volume-density', 'density', 0.01, 100, 0.05, () => ({ density: +$('#volume-density').value })),
            num('volume-steps', 'steps', 0.25, 8, 0.25, () => ({ steps: +$('#volume-steps').value }),
              'Steps per sample along a ray: more is finer and slower'),
            el('label', { className: 'row' }, el('input', { type: 'checkbox', id: 'volume-symmetric',
              onchange: (e) => app.update({ volume: { symmetric: e.target.checked } }) }), 'Symmetric (by |amplitude|)'),
            el('label', { className: 'row' }, el('input', { type: 'checkbox', id: 'volume-invert',
              onchange: (e) => app.update({ volume: { invert: e.target.checked } }) }), 'Low values opaque'))));
    }
    if (view.length) panel.append(section('view', 'View', el('div', {}, ...view)));
    if (shown('colorbar')) {
      axesBar.push(el('div', { className: 'row', id: 'colorbar-panel' }));
    }
    if (shown('axes')) {
      const axes = (change) => app.update({ axes: change });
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
      const save = (format, label, extra) => el('button', { type: 'button', className: 'save-image', 'data-format': format, onclick: () => app.saveImage(format), ...extra }, label);
      panel.append(section('export', app.init.stops ? 'Save image' : 'Save', el('div', {},
        el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'image'),
          app.init.stops ? '' : save('pdf', 'PDF', { title: 'Save as a PDF. Axes, text and colorbar stay sharp at any size and can be edited; the 3D scene is an image' }),
          save('png', 'PNG', { title: 'Save as a PNG. Shortcut: s or Ctrl+S' }),
          save('colorbar', 'Colorbar', { id: 'save-colorbar', onclick: () => app.saveImage(app.init.stops ? 'png' : 'pdf', true),
            title: app.init.stops ? 'The colorbar alone, as a PNG' : 'The colorbar alone, as a PDF: sharp at any size, with text that can be edited' })),
        el('div', { className: 'muted' }, 'Transparent background, empty margins trimmed.'),
        el('label', { className: 'row', title: 'Pixels of the longer side; the slices are read as finely as that needs' }, el('span', {}, 'resolution'),
          el('select', { id: 'image-pixels', onchange: (e) => {
            imageOptions.pixels = +e.target.value;
            keepImageOptions();
          } }, ...IMAGE_PIXELS.map(([n, name]) => el('option', { value: n, selected: n === imageOptions.pixels }, `${n} px (${name})`)))),
        image('colorbar', 'With the colorbar'), image('theme', 'Text color as shown here', 'Off: dark text, for a light page'),
        ...(app.init.stops ? [] : [
          el('div', { className: 'row' }, el('button', { type: 'button', id: 'save-html', onclick: () => app.saveHtml() }, 'Save HTML'),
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
        el('div', { className: 'muted' }, app.init.shape.map(fmt).join(' × ')),
        el('div', { className: 'muted' }, gpuName(viewer)),
        app.init.stops ? '' : el('div', { className: 'muted', id: 'status' }, app.status),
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
    const set = (id, prop, value) => {
      const e = document.getElementById(id);
      if (!e || (source === 'panel' && e === document.activeElement) || e[prop] === value) return;
      e[prop] = value;
    };
    syncExport();
    viewer.slices.forEach(({ index, visible }, slot) => {
      set(`pos-${slot}`, 'value', String(index));
      set(`vis-${slot}`, 'checked', visible);
    });
    set('lines', 'checked', viewer.shared.uShowLines.value);
    set('full-res-drag', 'checked', viewer.fullResDrag);
    viewer.axisScales.forEach((s, a) => set(`scale-${a}`, 'value', String(s)));
    set('probe', 'checked', viewer.probeEnabled);
    set('pick', 'checked', viewer.showPick);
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
    set('volume-mode', 'value', vr.mode);
    set('volume-lo', 'value', String(vr.opacity[0]));
    set('volume-hi', 'value', String(vr.opacity[1]));
    set('volume-density', 'value', String(vr.density));
    set('volume-steps', 'value', String(vr.steps));
    set('volume-symmetric', 'checked', viewer.volume.symmetric);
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
          select.replaceChildren(...[...new Set([current, ...app.init.cmaps])].map((c) =>
            el('option', { value: c, disabled: c === 'per axis' }, c)));
        }
        set(`layer-cmap-${k}`, 'value', current);
        set(`layer-lo-${k}`, 'value', fmt(layer.clim[0]));
        set(`layer-hi-${k}`, 'value', fmt(layer.clim[1]));
        set(`layer-excpt-${k}`, 'checked', layer.excpt === 'min');
        set(`layer-log-${k}`, 'checked', layer.norm === 'log');
      }
      set(`layer-blend-${k}`, 'value', layer.blend ?? 'over');
      set(`layer-interp-${k}`, 'value', layer.interp);
      set(`layer-alpha-${k}`, 'value', String(layer.alpha));
    });
    set('drag-mode', 'checked', viewer.dragMode);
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
        app.update({ colorbar: kind === 'none' ? null : rest.join(':') });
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
      const all = (key) => (on) => app.update({ objects: meshes.map((l) => ({ id: l.meta.id, [key]: on })) });
      box.append(lightingToggle('All meshes: lighting', scene.meshOption('lighting'), all('lighting')),
        lightingToggle('All meshes: light follows the camera', scene.meshOption('dynamic_light'), all('dynamic_light')));
    }
    for (const layer of scene.objects.values()) {
      const { id, name, visible, kind, values, color_by, attributes, cmap, clim, opacity, size } = layer.meta;
      const info = layer.error ? 'error' : layer.loading ? 'loading…' : kind;
      box.append(el('div', { className: 'row', title: layer.error ?? '' },
        el('input', { type: 'checkbox', checked: visible, 'aria-label': `Show ${name}`,
          onchange: (e) => app.update({ objects: [{ id, visible: e.target.checked }] }) }),
        el('span', {}, name), el('span', { className: 'muted' }, info)));
      if (!visible || !layer.object || kind === 'custom') continue;
      if (kind === 'mesh') {
        box.append(el('div', { className: 'row', role: 'group', 'aria-label': name },
          lightingToggle('Lighting', layer.meta.lighting,
            (on) => app.update({ objects: [{ id, lighting: on }] })),
          ...(layer.meta.lighting ? [lightingToggle('Flat', layer.meta.flat_shading,
            (on) => app.update({ objects: [{ id, flat_shading: on }] }))] : []),
          lightingToggle('Edges', layer.meta.edges,
            (on) => app.update({ objects: [{ id, edges: on }] })),
          lightingToggle('Wireframe', layer.meta.wireframe,
            (on) => app.update({ objects: [{ id, wireframe: on }] }))));
      }
      if (attributes?.length && !layer.meta.texture) {
        // one row: what gives the colors
        const own = values ? 'its values' : layer.meta.channels ? 'its colors' : 'one color';
        box.append(el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'color'), el('select', {
          'aria-label': `${name} colored by`,
          onchange: (e) => app.update({ objects: [{ id, color_by: e.target.selectedIndex ? e.target.value : null }] }),
        }, el('option', { selected: !color_by }, own),
        ...attributes.map((a) => el('option', { value: a, selected: a === color_by }, a)))));
      }
      if (values || color_by) {
        const options = [...new Set([cmap, ...app.init.cmaps])].map((c) => el('option', { value: c, selected: c === cmap }, c));
        const lo = el('input', { type: 'number', step: 'any', value: fmt(clim[0]), 'aria-label': `${name} color minimum` });
        const hi = el('input', { type: 'number', step: 'any', value: fmt(clim[1]), 'aria-label': `${name} color maximum` });
        lo.onchange = hi.onchange = () => app.update({ objects: [{ id, clim: [+lo.value, +hi.value] }] });
        box.append(el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'cmap'), el('select', {
          'aria-label': `${name} colormap`, onchange: (e) => app.update({ objects: [{ id, cmap: e.target.value }] }),
        }, ...options)), el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'clim'), lo, hi),
        el('label', { className: 'row' }, el('input', { type: 'checkbox', checked: layer.meta.norm === 'log', 'aria-label': `${name} log scale`,
          onchange: (e) => app.update({ objects: [{ id, norm: e.target.checked ? 'log' : 'linear' }] }) }), 'Log scale'));
      }
      if (values || attributes?.length) box.append(...filterRows(layer));
      for (const m of layer.meta.layers ?? []) {
        const update = (style) => app.update({ objects: [{ id, layers: [{ name: m.name, ...style }] }] });
        const options = [...new Set([m.cmap, ...app.init.cmaps])].map((c) => el('option', { value: c, selected: c === m.cmap }, c));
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
          onchange: (e) => app.update({ objects: [{ id, opacity: +e.target.value }] }) })));
      if (kind === 'points') box.append(el('div', { className: 'row' }, el('span', {}, 'size'),
        el('input', { type: 'number', min: 1, step: 1, value: size, 'aria-label': `${name} point size`,
          onchange: (e) => app.update({ objects: [{ id, size: +e.target.value }] }) })));
      if (kind === 'lines') box.append(el('div', { className: 'row' }, el('span', {}, 'width'),
        el('input', { type: 'number', min: 0.5, step: 0.5, value: layer.meta.width, 'aria-label': `${name} line width`,
          onchange: (e) => app.update({ objects: [{ id, width: +e.target.value }] }) })));
      if (kind === 'points' || kind === 'lines') box.append(el('label', { className: 'row', title: 'in samples of the first axis: grows when zooming in' },
        el('input', { type: 'checkbox', checked: layer.meta.units === 'samples', 'aria-label': `${name} scales with the view`,
          onchange: (e) => app.update({ objects: [{ id, units: e.target.checked ? 'samples' : 'pixels' }] }) }),
        kind === 'lines' ? 'Width in samples' : 'Size in samples'));
      if (kind === 'points') box.append(el('label', { className: 'row' },
        el('input', { type: 'checkbox', checked: !!layer.meta.edl, 'aria-label': `${name} eye-dome lighting`,
          onchange: (e) => app.update({ objects: [{ id, edl: e.target.checked }] }) }),
        'Eye-dome lighting'));
      if (layer.meta.labels) box.append(el('label', { className: 'row' },
        el('input', { type: 'checkbox', checked: !!layer.meta.show_labels, 'aria-label': `${name} labels`,
          onchange: (e) => app.update({ objects: [{ id, show_labels: e.target.checked }] }) }),
        'Labels'));
    }
    restorePanelFocus(box, focused);
  }

  // The filter of an object: limits per attribute, an empty field for none.
  function filterRows(layer) {
    const { id, name, values, texture, attributes } = layer.meta;
    const filter = layer.meta.filter ?? {}, names = [...(values && !texture ? ['values'] : []), ...(attributes ?? [])];
    const set = (key, range) => {
      const next = { ...filter };
      if (range) next[key] = range;
      else delete next[key];
      app.update({ objects: [{ id, filter: next }] });
    };
    const rows = Object.entries(filter).map(([key, range]) => {
      const inputs = range.map((limit, k) => el('input', { type: 'number', step: 'any', value: limit === null ? '' : fmt(limit),
        placeholder: 'any', 'aria-label': `${name} ${key} ${k ? 'at most' : 'at least'}` }));
      const change = () => set(key, inputs.map((i) => (i.value === '' ? null : +i.value)));
      for (const input of inputs) input.onchange = change;
      return el('div', { className: 'row' }, el('span', { className: 'lbl', title: `only where ${key} is in this range` }, key), ...inputs,
        el('button', { type: 'button', title: 'No limits', 'aria-label': `${name}: no limits for ${key}`, onclick: () => set(key, null) }, '×'));
    });
    const more = names.filter((key) => !(key in filter));
    if (more.length && rows.length < app.init.patch_fields.objects.items.filter.max) {
      rows.push(el('div', { className: 'row' }, el('span', { className: 'lbl' }, 'only where'), el('select', { 'aria-label': `${name} filter by`,
        onchange: (e) => { if (e.target.selectedIndex) set(e.target.value, [null, null]); } },
      el('option', {}, 'add a limit…'), ...more.map((key) => el('option', { value: key }, key)))));
    }
    return rows;
  }

  function lightingToggle(label, value, onChange) {
    return el('label', { className: 'row' }, el('input', {
      type: 'checkbox', checked: value === true, indeterminate: value === null,
      onchange: (event) => onChange(event.target.checked),
    }), label);
  }

  function showStatus(text) {
    const status = $('#status');
    if (status) status.textContent = text;
  }

  function showPerformance(text) {
    performanceText = text;
    const perf = $('#perf');
    if (perf) perf.textContent = text;
  }

  return { build: buildPanel, sync: syncPanel, syncColorbar: syncColorbarPanel, syncExport, exportStops, setOpen: setPanelOpen,
    showStatus, showPerformance };
}
