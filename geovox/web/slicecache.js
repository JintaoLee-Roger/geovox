// The slices this page has received, kept to show them again without asking the server.
// Nothing here can tell that data have changed: whoever changes them says so (refresh_layer,
// update_slice on the Python side), and `forget` is called for it.

const BYTES = 256 * 2 ** 20;

// One entry per layer and place: {array, dtype, q, shape}. The place is the slice, its decimation
// `factor` and the part of the plane (`window`); all layers of a slice on screen share these.
export class SliceCache {
  constructor(limit = BYTES) {
    this.limit = limit;
    this.bytes = 0;
    this.entries = new Map();  // key -> entry, the one used last at the end
    this.floor = 0;            // answers to requests before it may hold data that have changed since
  }

  _key(uid, axis, index, factor, window) {
    return JSON.stringify([uid, axis, index, factor, window ?? null]);
  }

  // parts: [{uid, array, dtype, q, shape}] of a complete slice, the answer to request `req`
  put(req, { axis, index, factor, window }, parts) {
    if (req < this.floor) return;
    for (const { uid, array, dtype, q, shape } of parts) {
      if (array.byteLength > this.limit / 4) continue;  // a few of them would push out all others
      const key = this._key(uid, axis, index, factor, window);
      this._drop(key);
      this.entries.set(key, { uid, axis, index, array, dtype, q, shape });
      this.bytes += array.byteLength;
    }
    for (const key of this.entries.keys()) {
      if (this.bytes <= this.limit) break;
      this._drop(key);
    }
  }

  // The slice for all of `uids`, at `factor` or finer: {factor, parts}, in their order; null: not all
  // there. fine: the uids whose one-byte codes are not precise enough.
  get({ axis, index, factor, window }, uids, fine) {
    for (let f = factor; f >= 1; f /= 2) {
      const keys = uids.map((uid) => this._key(uid, axis, index, f, window));
      const parts = keys.map((key) => this.entries.get(key));
      if (!parts.every((p) => p && !(p.dtype === 'u1' && fine.includes(p.uid)))) continue;
      keys.forEach((key, i) => {
        this.entries.delete(key);
        this.entries.set(key, parts[i]);
      });
      return { factor: f, parts };
    }
    return null;
  }

  // Which of `uids` are there at just this `factor` (`fine`: see get). They count as used.
  some({ axis, index, factor, window }, uids, fine) {
    return uids.filter((uid) => this.get({ axis, index, factor, window }, [uid], fine)?.factor === factor);
  }

  // Data have changed: forget the entries for which `stale` says so. next: the number of the next
  // request; the answers to those before it are not kept.
  forget(next, stale = () => true) {
    this.floor = next;
    for (const [key, entry] of this.entries) if (stale(entry)) this._drop(key);
  }

  _drop(key) {
    const entry = this.entries.get(key);
    if (!entry) return;
    this.bytes -= entry.array.byteLength;
    this.entries.delete(key);
  }
}
