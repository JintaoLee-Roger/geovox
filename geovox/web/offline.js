// The page of an exported file (geovox/output/export.py): the page code is the same as the served one;
// here its requests (fetch, WebSocket) are answered from the data in the file, or in the files
// it shares with other pages (geovox/output/shared.py).
(() => {
  const load = window.fetch.bind(window);
  const loading = new Map();  // file -> its request, while it runs
  const file = (name) => {
    if (!loading.has(name)) {
      const url = new URL(document.getElementById('gv:files').textContent + name, document.baseURI);
      loading.set(name, load(url).then(async (response) => {
        if (!response.ok) throw new Error(`${url.pathname}: ${response.status} ${response.statusText}`);
        return new Uint8Array(await response.arrayBuffer());
      }).finally(() => loading.delete(name)));
    }
    return loading.get(name);
  };
  // An entry of the page: base64, or several pieces of it and of files (@name).
  const bytes = async (key) => {
    const e = document.getElementById('gv:' + key);
    if (!e) return null;
    const pieces = await Promise.all(e.textContent.split(' ').map((piece) => (piece[0] === '@' ? file(piece.slice(1))
      : Uint8Array.from(atob(piece), (c) => c.charCodeAt(0)))));
    const out = new Uint8Array(pieces.reduce((n, p) => n + p.length, 0));
    let at = 0;
    for (const p of pieces) {
      out.set(p, at);
      at += p.length;
    }
    return out;
  };
  const notice = document.getElementById('notice');
  let failed = false;
  const fail = (error) => {
    failed = true;
    notice.hidden = false;
    notice.textContent = location.protocol === 'file:' && document.getElementById('gv:files')
      ? 'This page keeps its data in other files: open it from a web server.' : `Cannot show this page: ${error.message}`;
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
    if (/^(data|blob):/.test(input)) return load(input);  // made by the page itself, e.g. an image to save
    const { pathname, searchParams: query } = new URL(input);
    const [, kind, name, offset] = pathname.match(/\/(cmap|geometry)\/([^/]+)(?:\/(\d+))?$/) ?? [];
    if (kind === 'cmap') return reply(await bytes(`cmap/${decodeURIComponent(name)}`));
    if (kind === 'geometry') {
      const packed = await bytes(`geometry/${decodeURIComponent(name)}${query.has('layer') ? `/${query.get('layer')}` : ''}`);
      return reply(packed && unpack(await inflate(packed)).subarray(+offset));
    }
    return reply(pathname.endsWith('/preview') ? await bytes(`preview/${query.get('name')}`) : null);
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
      setTimeout(async () => {
        this.onopen();
        this.onmessage({ data: document.getElementById('gv:init').textContent });
        for (let i = 0, b; (b = await bytes(`lut/${i}`)); i++) this.onmessage({ data: b.buffer });
      });
    }

    send(text) {
      const { type, axis, index, slot = axis, req } = JSON.parse(text);
      if (type !== 'slice') return;
      bytes(`slice/${axis}/${index}`).then((frame) => {
        if (failed) notice.hidden = !(failed = false);  // it works again
        if (frame) this.onmessage({ data: relabel(frame, { slot, req }) });
      }).catch(fail);
    }
  };

  // A page opened from disk cannot import files: its modules are in the file too, as blobs
  // under the names an import map gives them.
  (async () => {
    const code = JSON.parse(new TextDecoder().decode(await inflate(await bytes('code'))));
    const map = document.createElement('script');
    map.type = 'importmap';
    const imports = Object.fromEntries(Object.entries(code).map(([name, source]) =>
      [name, URL.createObjectURL(new Blob([source], { type: 'text/javascript' }))]));
    imports.three = imports['geovox/three.module.js'];  // as scripts of custom objects import it
    map.textContent = JSON.stringify({ imports });
    document.head.append(map);
    await import('geovox/app.js');
  })().catch(fail);
})();
