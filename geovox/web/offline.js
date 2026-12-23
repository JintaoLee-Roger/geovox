// The page of an exported file (geovox/export.py): the page code is the same as the served one;
// here its requests (fetch, WebSocket) are answered from the data in the file.
(() => {
  const bytes = (key) => {
    const e = document.getElementById('gv:' + key);
    return e && Uint8Array.from(atob(e.textContent), (c) => c.charCodeAt(0));
  };
  const inflate = async (b) => new Uint8Array(await new Response(
    new Blob([b]).stream().pipeThrough(new DecompressionStream('deflate'))).arrayBuffer());

  // The arrays of a geometry payload, see export.py `_Streams`: byte planes (lowest first) of the
  // columns, either plain or as differences between rows; steps are scaled back to float32.
  function unpack(b) {
    const at0 = 4 + new DataView(b.buffer).getUint32(0, true);
    const streams = JSON.parse(new TextDecoder().decode(b.subarray(4, at0)));
    const out = new Uint8Array(streams.reduce((n, s) => n + (s.raw ?? s.rows * s.cols * 4), 0));
    let from = at0, to = 0;
    for (const { raw, rows, cols, width, lo, step, delta } of streams) {
      if (raw !== undefined) {
        out.set(b.subarray(from, from + raw), to);
        from += raw;
        to += raw;
        continue;
      }
      const count = rows * cols, mask = width === 4 ? -1 : 2 ** (8 * width) - 1;
      const ints = new Uint32Array(count), floats = step && new Float32Array(ints.buffer);
      for (let c = 0, i = from; c < cols; c++) {
        for (let r = 0, v = 0; r < rows; r++, i++) {
          let d = 0;
          for (let w = width - 1; w >= 0; w--) d = (d << 8) | b[i + w * count];
          v = delta ? (v + d) & mask : d;
          if (floats) floats[r * cols + c] = lo[c] + v * step[c];
          else ints[r * cols + c] = v;
        }
      }
      out.set(new Uint8Array(ints.buffer), to);
      from += count * width;
      to += count * 4;
    }
    return out;
  }

  const reply = (b) => (b ? new Response(b) : new Response('', { status: 404 }));
  window.fetch = async (input) => {
    const { pathname, searchParams: query } = new URL(input);
    const [, kind, name, offset] = pathname.match(/\/(cmap|geometry)\/([^/]+)(?:\/(\d+))?$/) ?? [];
    if (kind === 'cmap') return reply(bytes(`cmap/${decodeURIComponent(name)}`));
    if (kind === 'geometry') {
      const packed = bytes(`geometry/${decodeURIComponent(name)}${query.has('layer') ? `/${query.get('layer')}` : ''}`);
      return reply(packed && unpack(await inflate(packed)).subarray(+offset));
    }
    return reply(pathname.endsWith('/preview') ? bytes(`preview/${query.get('name')}`) : null);
  };

  // a binary frame with some fields of its header set
  function relabel(b, fields) {
    const n = new DataView(b.buffer).getUint32(0, true);
    const head = new TextEncoder().encode(JSON.stringify(
      { ...JSON.parse(new TextDecoder().decode(b.subarray(4, 4 + n))), ...fields }));
    const size = Math.ceil((4 + head.length) / 8) * 8;
    const out = new Uint8Array(size + b.length - 4 - n).fill(32);
    new DataView(out.buffer).setUint32(0, size - 4, true);
    out.set(head, 4);
    out.set(b.subarray(4 + n), size);
    return out.buffer;
  }

  window.WebSocket = class {
    static OPEN = 1;
    readyState = 1;
    constructor() {
      setTimeout(() => {
        this.onopen();
        this.onmessage({ data: document.getElementById('gv:init').textContent });
        for (let i = 0, b; (b = bytes(`lut/${i}`)); i++) this.onmessage({ data: b.buffer });
      });
    }

    send(text) {
      const { type, axis, index, slot = axis, req } = JSON.parse(text);
      const frame = type === 'slice' && bytes(`slice/${axis}/${index}`);
      if (frame) setTimeout(() => this.onmessage({ data: relabel(frame, { slot, req }) }));
    }
  };

  // A page opened from disk cannot import files: its modules are in the file too, as blobs
  // under the names an import map gives them.
  (async () => {
    const code = JSON.parse(new TextDecoder().decode(await inflate(bytes('code'))));
    const map = document.createElement('script');
    map.type = 'importmap';
    map.textContent = JSON.stringify({ imports: Object.fromEntries(Object.entries(code).map(([name, source]) =>
      [name, URL.createObjectURL(new Blob([source], { type: 'text/javascript' }))])) });
    document.head.append(map);
    await import('geovox/app.js');
  })().catch((error) => { document.getElementById('notice').textContent = `Cannot show this file: ${error.message}`; });
})();
