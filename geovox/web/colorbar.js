// The page shows at most one colorbar: a layer or a value-colored object chosen in
// Settings (or by update_scene `colorbar`), none when switched off.
// Layout: a vertical bar on the right, 3/4 of the view height, centered. Its title runs upward
// beside the labels, so a long name does not push the bar into the view. Text as large as that
// of the axes (axes.font_size). Ticks: thin outward lines snapped to the pixel grid,
// nice steps with consistent decimals and a typographic minus.
import { cachedLut } from './geometry.js';

const BAR = 18;      // bar width, CSS px
const TICK = 5;      // tick length
const GAP = 4;       // tick to label
const PAD = 2;       // around everything
const POWER = 4;     // from the ×10^k down to the height of the highest label
const end = (font) => font / 2 + PAD + 1;           // beyond each end of the bar: half a tick label
export const colorbarExtra = (font) => 2 * end(font);  // height of the canvas beyond the bar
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
      classes: layer.classes, log: layer.norm === 'log' } : null;
  }
  const meta = scene.objects.get(choice.name)?.meta;
  const rgba = meta && cachedLut(meta.cmap);
  return meta?.visible && (meta.values || meta.color_by) && rgba
    ? { name: meta.color_by ?? meta.name, clim: meta.clim, rgba, log: meta.norm === 'log' } : null;
}

// The bottom of a log colorbar: clim from 0 or below starts at 1/1000 of its top (colorAt in shaders.js).
const logLow = ([lo, hi]) => lo > 0 ? lo : hi * 1e-3;

// Where a value lies on the bar, 0 (bottom) to 1, as the slices show it.
function position({ clim, log }, v) {
  const [lo, hi] = clim;
  if (log) {
    const low = logLow(clim);
    return hi > low ? Math.max(0, Math.min(1, Math.log(Math.max(v, low) / low) / Math.log(hi / low))) : 0;
  }
  return Math.max(0, Math.min(1, (v - lo) / Math.max(hi - lo, 1e-20)));
}

// The colormap entry a value is shown with.
function lutEntry(item, v) {
  return Math.round(position(item, v) * 255);
}

export function itemKey(item) {
  // every entry of the colormap: two maps may agree in a few samples (gray and seismic start alike)
  if (!item) return '';
  let hash = 2166136261;
  for (const byte of item.rgba) hash = Math.imul(hash ^ byte, 16777619);
  return JSON.stringify([item.name, item.clim, item.classes, !!item.log]) + (hash >>> 0);
}

// How many ticks a bar takes: 4 to 9, fewer when the text is large and the bar short.
function tickCount(height, font) {
  const room = Math.max(1, Math.floor(height / (1.6 * font)));
  return Math.min(room, Math.max(4, Math.min(9, Math.round(height / Math.max(55, 2.5 * font)))));
}

function ticks(lo, hi, height, font) {
  if (!(hi > lo)) return { values: [lo], step: 1 };
  const count = tickCount(height, font);
  const raw = (hi - lo) / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const unit = raw / power;
  const step = (unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 2.5 ? 2.5 : unit <= 5 ? 5 : 10) * power;
  const values = [];
  for (let i = Math.ceil(lo / step - 1e-9); i * step <= hi + step * 1e-9; i++) values.push(i * step);
  return { values, step };
}

// Ticks of a log bar: powers of ten, and 2 and 5 times them when there are few decades.
function logTicks(lo, hi, height, font) {
  const count = tickCount(height, font);
  const first = Math.floor(Math.log10(lo)), last = Math.ceil(Math.log10(hi));
  const every = Math.max(1, Math.ceil((last - first) / count));
  const steps = last - first <= count / 3 ? [1, 2, 5] : [1];
  const values = [];
  for (let p = first; p <= last; p += every) {
    for (const m of steps) {
      const v = m * 10 ** p;
      if (v >= lo * (1 - 1e-9) && v <= hi * (1 + 1e-9)) values.push(v);
    }
  }
  return values;
}

function logLabel(v) {
  const s = Math.abs(Math.log10(v)) >= 4 ? v.toExponential(0).replace('e+', 'e') : String(+v.toPrecision(3));
  return s.replace('-', '−');
}

function formatter(step) {
  let decimals = Math.max(0, Math.ceil(-Math.log10(step) - 1e-9));
  if (Math.abs(+step.toFixed(decimals) - step) > step * 1e-6) decimals++;  // a step of 2.5, 0.25, …
  return (v) => {
    const s = (Math.abs(v) < step * 1e-6 ? 0 : v).toFixed(decimals);
    return s.startsWith('-') ? '−' + s.slice(1) : s;
  };
}

// Labels of evenly spaced ticks, and the power of ten taken out of them: from 100000 up and below
// 0.001 they are written as 1.5 with ×10^k above the bar, unless that makes them no shorter (1520001,
// 1520002, …). The step decides the decimals, so neighbors never round to the same text.
function numbers(values, step) {
  const digits = (texts) => Math.max(...texts.map((s) => s.replace(/\D/g, '').length));
  const plain = values.map(formatter(step));
  const power = Math.floor(Math.log10(Math.max(...values.map(Math.abs), step)) + 1e-9);
  if (power < 5 && power > -4) return { texts: plain, power: 0 };
  const short = values.map((v) => v / 10 ** power).map(formatter(step / 10 ** power));
  return digits(short) < digits(plain) ? { texts: short, power } : { texts: plain, power: 0 };
}

// "×10" and the raised exponent, left aligned at x on the baseline y. draw(text, x, y); font(size) sets the font.
function drawPower(ctx, power, size, x, y, font, draw) {
  font(size);
  draw('×10', x, y);
  const width = ctx.measureText('×10').width;
  font(0.75 * size);
  draw(String(power).replace('-', '−'), x + width + 0.05 * size, y - 0.42 * size);
}

// Where everything of the colorbar goes, in CSS px, for a bar `height` tall with tick labels of
// `font` px; ctx measures the text.
// With named classes: one box per class, the lowest value at the bottom; the bar is shorter when
// there are few. labels: { s: text, at: 0 (bottom of the bar) to 1 }; top: the bar's upper end;
// titleX: the baseline of the title, which is centered on the bar; power: k of the ×10^k above it, or 0.
function layout(ctx, item, height, font, family) {
  const { classes, clim: [lo, hi] } = item;
  const wanted = height;
  const fit = (s, maxText = 15 * font) => {
    let out = s;
    while (out.length > 1 && ctx.measureText(out).width > maxText) out = out.slice(0, out.endsWith('…') ? -2 : -1) + '…';
    return out;
  };
  ctx.font = `${font}px ${family}`;
  let labels, power = 0;
  if (classes) {
    height = Math.min(height, classes.length * Math.max(28, 1.6 * font));
    const every = Math.ceil((font + 2) * classes.length / height);  // more classes than lines of text
    labels = classes.map(([, name], i) => ({ s: fit(name), at: (i + 0.5) / classes.length })).filter((_, i) => i % every === 0);
  } else if (item.log && hi > logLow(item.clim) && logTicks(logLow(item.clim), hi, height, font).length >= 2) {
    labels = logTicks(logLow(item.clim), hi, height, font).map((v) => ({ s: logLabel(v), at: position(item, v) }));
  } else {
    const { values, step } = ticks(lo, hi, height, font);
    const written = hi > lo ? numbers(values, step) : { texts: [String(+lo.toPrecision(6)).replace('-', '−')], power: 0 };
    power = written.power;
    labels = values.map((v, i) => ({ s: written.texts[i], at: hi > lo ? position(item, v) : 0.5 }));
  }
  const labelWidth = Math.max(...labels.map((l) => ctx.measureText(l.s).width));
  ctx.font = `${font + 1}px ${family}`;
  const title = fit(item.name, wanted);  // the bar of a few classes can be shorter than its title
  const top = Math.ceil(Math.max(end(font), (ctx.measureText(title).width - height) / 2 + PAD, power ? 1.9 * font + POWER : 0));
  const titleX = PAD + BAR + TICK + GAP + labelWidth + 0.6 * font + font + 1;
  return { labels, power, title, titleX, top, height, width: Math.ceil(Math.max(titleX + (title ? 0.3 * font : 0), power ? 3.4 * font : 0) + PAD), total: Math.ceil(height + 2 * top) };
}

// Draw `item` into `canvas` for a bar `height` CSS px tall, with text of `font` CSS px. The bar is
// in the middle of the canvas.
export function drawColorbar(canvas, item, { height: wanted, font, dpr = 1, ink = '#222', halo = null }) {
  const ctx = canvas.getContext('2d');
  const { classes } = item;
  const { labels, power, title, titleX, top, height, width, total } = layout(ctx, item, wanted, font, FAMILY);
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(total * dpr);
  canvas.style.width = width + 'px';
  canvas.style.height = total + 'px';

  // everything in device pixels so lines can be snapped to the pixel grid
  const px = (v) => Math.round(v * dpr);
  const line = Math.max(1, Math.round(dpr));            // ~1 CSS px
  const snap = (v) => Math.round(v) + (line % 2) / 2;    // crisp line centers
  const x0 = px(PAD), y0 = px(top), w = px(BAR), h = px(height);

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

  ctx.font = `${px(font + 1)}px ${FAMILY}`;
  ctx.textBaseline = 'alphabetic';
  ctx.textAlign = 'center';
  ctx.save();
  ctx.translate(px(titleX), y0 + Math.round(h / 2));
  ctx.rotate(-Math.PI / 2);
  text(title, 0, 0);
  ctx.restore();
  ctx.textAlign = 'left';
  if (power) {
    drawPower(ctx, power, font * dpr, x0, y0 - px(font / 2 + POWER), (size) => { ctx.font = `${size}px ${FAMILY}`; }, text);
  }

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
  ctx.font = `${px(font)}px ${FAMILY}`;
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
}

// The colorbar written into a Recorder (figure.js), for a PDF. place({width, height}): its top
// left corner, in CSS px. Returns its size.
export function recordColorbar(ctx, item, { height: wanted, font, ink = '#222222' }, place) {
  const { classes, rgba } = item;
  const { labels, power, title, titleX, top, height, width, total } = layout(ctx, item, wanted, font, 'Arial');
  const size = { width, height: total }, corner = place(size);
  const x = corner.x + PAD, y = corner.y + top;
  Object.assign(ctx, { fillStyle: ink, strokeStyle: ink, lineWidth: 1, globalAlpha: 1, textAlign: 'left', textBaseline: 'alphabetic' });
  const color = (i) => [...rgba.subarray(i * 4, i * 4 + 4)];
  ctx.ramp(x, y, BAR, height, classes ? classes.map(([v]) => color(lutEntry(item, v))).reverse()
    : Array.from({ length: 256 }, (_, i) => color(255 - i)));
  ctx.beginPath();
  ctx.rect(x, y, BAR, height);
  if (classes) {
    for (let i = 1; i < classes.length; i++) {
      ctx.moveTo(x, y + i / classes.length * height);
      ctx.lineTo(x + BAR, y + i / classes.length * height);
    }
  } else {
    for (const { at } of labels) {
      ctx.moveTo(x + BAR, y + (1 - at) * height);
      ctx.lineTo(x + BAR + TICK, y + (1 - at) * height);
    }
  }
  ctx.stroke();
  ctx.font = `${font + 1}px Arial`;
  ctx.save();
  ctx.translate(corner.x + titleX, y + height / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.textAlign = 'center';
  ctx.fillText(title, 0, 0);
  ctx.restore();
  if (power) {
    drawPower(ctx, power, font, x, y - font / 2 - POWER, (size) => { ctx.font = `${size}px Arial`; }, (s, a, b) => ctx.fillText(s, a, b));
  }
  ctx.font = `${font}px Arial`;
  for (const { s, at } of labels) ctx.fillText(s, x + BAR + TICK + GAP, y + (1 - at) * height + 0.36 * font);
  return size;
}
