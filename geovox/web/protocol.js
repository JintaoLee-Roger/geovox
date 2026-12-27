// WebSocket protocol: JSON text from client, JSON or framed binary from server.

const f16 = (() => {
  if (typeof Float16Array !== 'undefined') return null;
  // manual half -> float decode (fallback for browsers without Float16Array)
  const tbl = new Float32Array(65536);
  for (let h = 0; h < 65536; h++) {
    const s = h & 0x8000 ? -1 : 1, e = (h >> 10) & 0x1f, m = h & 0x3ff;
    tbl[h] = e === 0 ? s * 2 ** -14 * (m / 1024)
      : e === 31 ? (m ? NaN : s * Infinity)
        : s * 2 ** (e - 15) * (1 + m / 1024);
  }
  return tbl;
})();

const half = (arr, i) => (f16 ? f16[arr[i]] : new Float16Array(arr.buffer, arr.byteOffset, arr.length)[i]);

// value of element i of a wire array; [qlo, qscale] for u1 / u2 codes (0 = NaN) and q2
// (float16 code space)
export function decodeValue(arr, i, [qlo, qscale], dtype) {
  if (dtype === 'c4') return Array.from(arr.subarray(i * 4, i * 4 + 4));  // [r, g, b, a]
  if (dtype === 'u1' || dtype === 'u2') {
    const c = arr[i];
    return c === 0 ? NaN : qlo + (c - 1) * qscale;
  }
  if (dtype === 'q2') return qlo + half(arr, i) * qscale;
  if (dtype === 'f2') return half(arr, i);
  return arr[i];
}

async function inflate(bytes) {
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate'));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

const wireArrays = {
  u2: Uint16Array,
  f2: Uint16Array,
  q2: Uint16Array,
  f4: Float32Array,
  f8: Float64Array,
  i8: BigInt64Array,
  u8: BigUint64Array,
};

// Bytes sent as differences to the row before (server/protocol.py `_differences`), `both`: those
// as differences along the row.
function undoDifferences(b, width, both) {
  if (both) {
    for (let i = 0; i < b.length; i += width) for (let k = i + 1, end = i + width; k < end; k++) b[k] += b[k - 1];
  }
  for (let i = width; i < b.length; i++) b[i] += b[i - width];
}

// u2 codes sent as differences along the last axis, low bytes then high bytes
function undoDeltaSplit(bytes, shape) {
  const n = bytes.length >> 1;
  const out = new Uint16Array(n);
  const width = shape[shape.length - 1];
  for (let i = 0; i < n; i++) {
    const d = bytes[i] | (bytes[n + i] << 8);
    out[i] = i % width ? out[i - 1] + d : d;  // Uint16Array wraps like the sender
  }
  return out;
}

export async function parseFrame(buf) {
  const dv = new DataView(buf);
  const hlen = dv.getUint32(0, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, hlen)));
  const base = 4 + hlen;
  for (const p of header.parts) {
    let bytes = new Uint8Array(buf, base + p.offset, p.nbytes);
    if (p.z) bytes = await inflate(bytes);
    else if (p.dtype !== 'u1') bytes = bytes.slice(); // own, aligned buffer for typed views
    const ArrayType = wireArrays[p.dtype];
    p.array = ArrayType ? new ArrayType(bytes.buffer, bytes.byteOffset, bytes.byteLength / ArrayType.BYTES_PER_ELEMENT) : bytes;
    if (p.filter === 'ds') p.array = undoDeltaSplit(bytes, p.shape);
    else if (p.filter) undoDifferences(bytes, p.shape[p.shape.length - 1], p.filter === 'dd');
  }
  header.bytes = buf.byteLength;
  return header;
}

// Large things are read in pieces: large ones where they come quickly (the same computer), small ones
// on a slow link, and after the first piece slices that are being read go first, though a piece waits for
// them only briefly.
export const pieces = {
  range: [2 ** 17, 2 ** 24],
  bytes: 2 ** 18,
  busy: () => false,  // whether slices are being read (set by the page)
  async turn() {
    for (let i = 0; i < 15 && this.busy(); i++) await new Promise((resolve) => setTimeout(resolve, 20));
  },
  took(ms, asked, whole) {
    if (ms > 200) this.bytes = Math.max(this.range[0], asked / 4);
    else if (ms < 50 && whole) this.bytes = Math.min(this.range[1], Math.max(this.bytes, asked * 2));
  },
};

// All bytes of `url` (/volume, /preview). size: of the pieces; null: as quick as the connection is.
// The response instead when that is an error.
export async function fetchPieces(url, { signal, size = null } = {}) {
  for (let again = 0; ; again++) {
    let out = null, offset = 0, body = null;
    for (;;) {
      const asked = size ?? pieces.bytes, at = new URL(url);
      at.searchParams.set('bytes', asked);
      if (offset) at.searchParams.set('from', offset);
      if (body && size === null) at.searchParams.set('body', body);
      if (offset) await pieces.turn();
      const since = performance.now(), response = await fetch(at, { signal });
      if (response.status === 410 && again < 3) break;  // the server has dropped it
      if (!response.ok) return response;
      const part = new Uint8Array(await response.arrayBuffer());
      if (size === null) pieces.took(performance.now() - since, asked, part.length === asked);
      const total = +response.headers.get('Geovox-Size');
      if (!total || (part.length === total && !offset)) return part;
      if (body && body !== response.headers.get('Geovox-Body')) break;  // changed meanwhile
      if (!part.length) throw new Error('Incomplete data');
      body = response.headers.get('Geovox-Body');
      out ??= new Uint8Array(total);
      out.set(part, offset);
      offset += part.length;
      if (offset >= total) return out;
    }
  }
}

// One page's connection. When it drops, it reconnects by itself (backoff up to 10 s);
// the server then sends init again and the page catches up without a reload.
export class Connection {
  constructor(handlers, pane = 'main') {
    this.handlers = handlers;
    this.req = 0;
    this.sentAt = new Map();
    this.retry = 0;
    // The module and /ws share a mount, such as /viewer/protocol.js and /viewer/ws.
    const endpoint = new URL('./ws', import.meta.url);
    endpoint.protocol = endpoint.protocol === 'https:' ? 'wss:' : 'ws:';
    const query = new URLSearchParams({ pane });
    const render = new URLSearchParams(location.search).get('render');  // headless render tag
    if (render) query.set('render', render);
    endpoint.search = query.toString();
    this.endpoint = endpoint;
    this._open();
  }

  _open() {
    this.chain = Promise.resolve(); // keep frame order while decoding asynchronously
    this.sentAt.clear();
    const ws = this.ws = new WebSocket(this.endpoint);
    ws.binaryType = 'arraybuffer';
    ws.onopen = () => { this.retry = 0; };
    ws.onmessage = (ev) => {
      if (typeof ev.data !== 'string') this.send({ type: 'ack', bytes: ev.data.byteLength }); // flow control
      this.chain = this.chain.then(() => this._onmessage(ev)).catch((e) => console.error(e));
    };
    ws.onclose = () => {
      if (ws !== this.ws) return;
      this.handlers.onclose?.();
      const delay = Math.min(10000, 500 * 2 ** this.retry++);
      setTimeout(() => this._open(), delay);
    };
  }

  async _onmessage(ev) {
    if (typeof ev.data === 'string') {
      const m = JSON.parse(ev.data);
      this.handlers[m.type]?.(m);
      return;
    }
    const f = await parseFrame(ev.data);
    if (f.type === 'slice') {
      const sent = this.sentAt.get(f.req);
      f.rtt_ms = sent ? performance.now() - sent.t : NaN;
      if (sent) sent.bytes += f.bytes;
      f.total_bytes = sent?.bytes ?? f.bytes;
      if (f.final) for (const [req, { slot }] of this.sentAt) if (req <= f.req && slot === (f.slot ?? f.axis)) this.sentAt.delete(req);
    }
    this.handlers[f.type]?.(f);
  }

  send(obj) {
    if (this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(obj));
  }

  // opts: {factor, f2: [layer ids], window, layers: [uids], live, moved, held}, see viewer.request
  requestSlice(axis, index, opts = {}) {
    const req = ++this.req;
    const slot = opts.slot ?? axis;
    this.sentAt.set(req, { slot, t: performance.now(), bytes: 0 });
    this.send({ type: 'slice', axis, index, req, ...opts });
    return req;
  }
}
