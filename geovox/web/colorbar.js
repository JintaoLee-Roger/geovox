// The page shows at most one colorbar: a layer or a value-colored object chosen in
// Settings (or by update_scene `colorbar`), none when switched off.
// Layout: a vertical bar on the right, 3/4 of the view height, centered,
// title on top. Ticks: thin outward lines snapped to the pixel grid,
// nice steps with consistent decimals and a typographic minus.
import { cachedLut } from './geometry.js';

const BAR = 18;      // bar width, CSS px
const TICK = 5;      // tick length
const GAP = 4;       // tick to label
const FONT = 12;     // tick labels
const TITLE = 13;    // title
const CLASS = 28;    // height of one class, at most
const FAMILY = 'system-ui, -apple-system, "Segoe UI", sans-serif';

// What the chosen colorbar shows: { name, clim, rgba, classes } or null.
export function colorbarItem(viewer, scene) {
  const choice = scene?.colorbar;
  if (!choice) return null;
  if (choice.kind === 'layer') {
    const k = viewer.layers.findIndex((l) => l.name === choice.name);
    const layer = viewer.layers[k];
    const luts = viewer.lutData?.[k] ?? [];
    const rgba = luts[2] ?? luts[0] ?? luts[1];  // per-axis colormaps: the z one
    return layer?.visible && rgba ? { name: layer.title || layer.name, clim: layer.clim, rgba,
      classes: layer.classes } : null;
  }
  const meta = scene.objects.get(choice.name)?.meta;
  const rgba = meta && cachedLut(meta.cmap);
  return meta?.visible && meta.values && rgba ? { name: meta.name, clim: meta.clim, rgba } : null;
}

// The colormap entry a value is shown with.
function lutEntry({ clim: [lo, hi] }, v) {
  return Math.round(Math.max(0, Math.min(1, (v - lo) / Math.max(hi - lo, 1e-20))) * 255);
}

export function itemKey(item) {
  // named classes: the color of each, else three samples of the colormap
  const at = item?.classes?.map(([v]) => lutEntry(item, v) * 4).flatMap((i) => [i, i + 1, i + 2, i + 3]) ?? [0, 511, 1023];
  return item ? JSON.stringify([item.name, item.clim, item.classes]) + at.map((i) => item.rgba[i]).join(',') : '';
}

function ticks(lo, hi, height) {
  if (!(hi > lo)) return { values: [lo], step: 1 };
  const count = Math.max(4, Math.min(9, Math.round(height / 55)));
  const raw = (hi - lo) / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const unit = raw / power;
  const step = (unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 2.5 ? 2.5 : unit <= 5 ? 5 : 10) * power;
  const values = [];
  for (let i = Math.ceil(lo / step - 1e-9); i * step <= hi + step * 1e-9; i++) values.push(i * step);
  return { values, step };
}

function formatter(step) {
  const decimals = Math.max(0, Math.ceil(-Math.log10(step) - 1e-9));
  return (v) => {
    const s = (Math.abs(v) < step * 1e-6 ? 0 : v).toFixed(decimals);
    return s.startsWith('-') ? '−' + s.slice(1) : s;
  };
}

// Draw `item` into `canvas` for a bar `height` CSS px tall; returns { titleSpace, height } (CSS px
// above the bar; of the bar) so the caller can center the bar itself. With named classes: one box
// per class, the lowest value at the bottom; the bar is shorter when there are few.
export function drawColorbar(canvas, item, { height, dpr = 1, ink = '#222', halo = null }) {
  const ctx = canvas.getContext('2d');
  const { classes, clim: [lo, hi] } = item;
  const maxText = 180;
  const fit = (s) => {
    let out = s;
    while (out.length > 1 && ctx.measureText(out).width > maxText) out = out.slice(0, out.endsWith('…') ? -2 : -1) + '…';
    return out;
  };
  ctx.font = `${FONT}px ${FAMILY}`;
  let labels;  // s: text, at: 0 (bottom of the bar) to 1
  if (classes) {
    height = Math.min(height, classes.length * CLASS);
    const every = Math.ceil((FONT + 2) * classes.length / height);  // more classes than lines of text
    labels = classes.map(([, name], i) => ({ s: fit(name), at: (i + 0.5) / classes.length })).filter((_, i) => i % every === 0);
  } else {
    const { values, step } = ticks(lo, hi, height);
    const fmt = formatter(step);
    labels = values.map((v) => ({ s: fmt(v), at: hi > lo ? (v - lo) / (hi - lo) : 0.5 }));
  }
  const labelWidth = Math.max(...labels.map((l) => ctx.measureText(l.s).width));
  ctx.font = `${TITLE}px ${FAMILY}`;
  const title = fit(item.name);
  const titleWidth = ctx.measureText(title).width;
  const pad = 2;
  const titleSpace = TITLE + 16;
  const width = Math.ceil(Math.max(BAR + TICK + GAP + labelWidth, titleWidth) + 2 * pad);
  const total = Math.ceil(titleSpace + height + FONT / 2 + pad + 1);
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(total * dpr);
  canvas.style.width = width + 'px';
  canvas.style.height = total + 'px';

  // everything in device pixels so lines can be snapped to the pixel grid
  const px = (v) => Math.round(v * dpr);
  const line = Math.max(1, Math.round(dpr));            // ~1 CSS px
  const snap = (v) => Math.round(v) + (line % 2) / 2;    // crisp line centers
  const x0 = px(pad), y0 = px(titleSpace), w = px(BAR), h = px(height);

  const text = (s, x, y) => {
    if (halo) {
      ctx.strokeStyle = halo;
      ctx.lineWidth = 3 * dpr;
      ctx.lineJoin = 'round';
      ctx.strokeText(s, x, y);
    }
    ctx.fillStyle = ink;
    ctx.fillText(s, x, y);
  };

  ctx.font = `${px(TITLE)}px ${FAMILY}`;
  ctx.textBaseline = 'alphabetic';
  ctx.textAlign = 'left';
  text(title, x0, y0 - px(12));

  const rows = classes?.length ?? 256;
  const ramp = new OffscreenCanvas(1, rows);
  const image = ramp.getContext('2d').createImageData(1, rows);
  for (let k = 0; k < rows; k++) {
    const i = classes ? lutEntry(item, classes[rows - 1 - k][0]) : 255 - k;
    image.data.set(item.rgba.subarray(i * 4, i * 4 + 4), k * 4);
  }
  ramp.getContext('2d').putImageData(image, 0, 0);
  ctx.imageSmoothingEnabled = !classes;
  ctx.drawImage(ramp, x0, y0, w, h);

  ctx.strokeStyle = ink;
  ctx.lineWidth = line;
  ctx.strokeRect(snap(x0), snap(y0), w - line, h - line);
  ctx.font = `${px(FONT)}px ${FAMILY}`;
  ctx.textBaseline = 'middle';
  ctx.beginPath();
  if (classes) {  // borders between the classes
    for (let i = 1; i < rows; i++) {
      const y = snap(y0 + i / rows * (h - line));
      ctx.moveTo(x0, y);
      ctx.lineTo(x0 + w, y);
    }
  } else {
    for (const { at } of labels) {
      const y = snap(y0 + (1 - at) * (h - line));
      ctx.moveTo(x0 + w, y);
      ctx.lineTo(x0 + w + px(TICK), y);
    }
  }
  ctx.stroke();
  for (const { s, at } of labels) {
    const y = y0 + (1 - at) * (h - line);
    text(s, x0 + w + px(TICK + GAP), y);
  }
  return { titleSpace, height };
}
