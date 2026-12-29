// A drawing written down instead of painted: the part of the 2D canvas API that the axes, the
// labels and the colorbar use. The server makes a PDF of the list (geovox/output/pdf.py), in
// which lines stay lines and text stays text. Everything is kept in pixels of the picture:
//   { kind: 'path', d: [['M', x, y], ['L', x, y], ['C', x1, y1, x2, y2, x, y], ['Z']],
//     fill | stroke: '#rrggbb', width, alpha }
//   { kind: 'text', text, x, y (left end, center or right end of the baseline: align), size, bold, align, angle, color }
//   { kind: 'ramp', x, y, width, height, colors: [[r, g, b, a], ...] from top to bottom, 0-255 }
//   { kind: 'image', x, y, width, height }: where the picture of the 3D scene goes
const FAMILY = 'Arial, Helvetica, sans-serif';  // the font the server looks for first
const ROUND = 0.5522847498;  // control points of a quarter circle
const STYLE = ['fillStyle', 'strokeStyle', 'lineWidth', 'globalAlpha', 'textAlign', 'textBaseline', 'font', 'matrix'];
const near = (v) => +v.toFixed(3);

export class Recorder {
  constructor() {
    this.ops = [];
    this.saved = [];
    this.path = [];
    this.matrix = [1, 0, 0, 1, 0, 0];
    this.measure = document.createElement('canvas').getContext('2d');
    Object.assign(this, { fillStyle: '#000000', strokeStyle: '#000000', lineWidth: 1, globalAlpha: 1,
      textAlign: 'left', textBaseline: 'alphabetic', font: '12px sans-serif' });
  }

  set font(value) {
    const [, weight, size] = /^(?:(\d+) +)?([\d.]+)px/.exec(value);
    this.weight = +(weight ?? 400);
    this.size = +size;
  }

  get font() {
    return `${this.weight} ${this.size}px ${FAMILY}`;
  }

  save() { this.saved.push(STYLE.map((key) => this[key])); }
  restore() { this.saved.pop().forEach((value, i) => { this[STYLE[i]] = value; }); }

  setTransform(...m) { this.matrix = m; }
  transform(a, b, c, d, e, f) {
    const [A, B, C, D, E, F] = this.matrix;
    this.matrix = [A * a + C * b, B * a + D * b, A * c + C * d, B * c + D * d, A * e + C * f + E, B * e + D * f + F];
  }
  translate(x, y) { this.transform(1, 0, 0, 1, x, y); }
  scale(x, y) { this.transform(x, 0, 0, y, 0, 0); }
  rotate(angle) { this.transform(Math.cos(angle), Math.sin(angle), -Math.sin(angle), Math.cos(angle), 0, 0); }
  at(x, y) {
    const [a, b, c, d, e, f] = this.matrix;
    return [near(a * x + c * y + e), near(b * x + d * y + f)];
  }
  get zoom() { return Math.hypot(this.matrix[0], this.matrix[1]); }

  beginPath() { this.path = []; }
  moveTo(x, y) { this.path.push(['M', ...this.at(x, y)]); }
  lineTo(x, y) { this.path.push(['L', ...this.at(x, y)]); }
  curve(x1, y1, x2, y2, x, y) { this.path.push(['C', ...this.at(x1, y1), ...this.at(x2, y2), ...this.at(x, y)]); }
  closePath() { this.path.push(['Z']); }
  rect(x, y, w, h) {
    this.moveTo(x, y);
    this.lineTo(x + w, y);
    this.lineTo(x + w, y + h);
    this.lineTo(x, y + h);
    this.closePath();
  }
  arc(x, y, r) { this.roundRect(x - r, y - r, 2 * r, 2 * r, r); }  // whole circles only
  roundRect(x, y, w, h, r) {
    const k = r * (1 - ROUND), X = x + w, Y = y + h;
    this.moveTo(x + r, y);
    this.lineTo(X - r, y);
    this.curve(X - k, y, X, y + k, X, y + r);
    this.lineTo(X, Y - r);
    this.curve(X, Y - k, X - k, Y, X - r, Y);
    this.lineTo(x + r, Y);
    this.curve(x + k, Y, x, Y - k, x, Y - r);
    this.lineTo(x, y + r);
    this.curve(x, y + k, x + k, y, x + r, y);
    this.closePath();
  }
  stroke() { this._add({ stroke: this.strokeStyle, width: near(this.lineWidth * this.zoom) }); }
  fill() { this._add({ fill: this.fillStyle }); }
  _add(style) {
    if (this.path.length) this.ops.push({ kind: 'path', d: this.path, alpha: this.globalAlpha, ...style });
  }

  measureText(text) {
    Object.assign(this.measure, { font: this.font, textAlign: this.textAlign, textBaseline: this.textBaseline });
    return this.measure.measureText(text);
  }
  strokeText() { /* the outline that sets text off from a picture: text on a page needs none */ }
  fillText(text, x, y) {
    const above = this.measureText(text).actualBoundingBoxAscent;  // from y to the top of the text
    this.measure.textBaseline = 'alphabetic';
    const baseline = y - above + this.measure.measureText(text).actualBoundingBoxAscent;
    const [X, Y] = this.at(x, baseline);
    this.ops.push({ kind: 'text', text, x: X, y: Y, size: near(this.size * this.zoom), bold: this.weight >= 600,
      align: this.textAlign, angle: near(Math.atan2(this.matrix[1], this.matrix[0]) * 180 / Math.PI), color: this.fillStyle });
  }

  ramp(x, y, width, height, colors) {
    const [X, Y] = this.at(x, y);
    this.ops.push({ kind: 'ramp', x: X, y: Y, width: near(width * this.zoom), height: near(height * this.zoom), colors });
  }
  image(x, y, width, height) { this.ops.push({ kind: 'image', x, y, width, height }); }
}
