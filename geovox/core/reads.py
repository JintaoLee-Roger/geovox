"""Reading large files in blocks, so that no read holds up another for long.

* ``Turns``: one read at a time from a file, the most urgent first.
* ``Layout``: how a volume lies in its file, and so what a part of it costs to read.
* ``Blocks``: a plane or a decimated volume cut into blocks along the file's layout; how much is
  read at once follows the measured speed.

Data in memory has no turns and is read at once: a fast read is a slow one of a single block.
"""

import asyncio
import logging
import math
import os
import threading
import time
import traceback
import weakref
from bisect import bisect_right
from concurrent.futures import Future

import numpy as np

BLOCK_SECONDS = 0.2   # what a block should take
DISK_SECONDS = 1.0    # what a block from a file may take on a hard disk, whatever was measured:
#                       the system's cache makes parts of a file look fast
SEEK, RATE = 0.008, 150e6  # a hard disk: s to go to another place, bytes/s from there
NEAR = 2 ** 18        # places less than this apart are read through
LOST_TURN = 30.0      # s: a turn given that has not begun a read by then is taken back (see Turns)

log = logging.getLogger(__name__)

# How urgent a read is: the first number of what ``urgency()`` returns, smaller goes first. Slices
# (server.slices) have 0, the first picture of one, and 1, its details.
WAITED_FOR = 3  # a page waits for it: a preview of a region, volume rendering
ASKED = 3       # a program waits for it: sample, stats of a slice or a region
PREVIEW = 4     # the rest of the base preview of a large file
SCAN = 5        # a whole large file read through, which nobody expects at once


# ---------------------------------------------------------------- whose turn it is
class Turns:
    """The reads of one file, one at a time. ``urgency()`` of those waiting is asked when the
    file gets free: the smallest goes first.

    A turn given is used at once: its read ``begin``s. One that has not begun after ``LOST_TURN``
    seconds is taken back when the next one asks, and where it was asked for is logged: else the
    file would wait for it forever. A read that has begun is never taken from, however slow."""

    def __init__(self):
        self._lock = threading.Lock()
        self._busy = False
        self._waiting = []  # (urgency, Future)
        self._given = None  # (turn, time): given, its read not begun yet
        self.pace = {}      # kind of read -> measured time / estimated time
        self.whole = set()  # kinds of read that take the same time for a part and for all of it

    def ask(self, urgency):
        turn = Future()
        turn.asked_by = traceback.extract_stack(limit=12)[:-1]
        with self._lock:
            self._reclaim()
            if self._busy:
                self._waiting.append((urgency, turn))
            else:
                self._give(turn)
        return turn

    def begin(self, turn, urgency):
        """The read of a turn given begins. Too late, taken back: it waits here for another turn."""
        while True:
            with self._lock:
                if not getattr(turn, 'taken_back', False):
                    self._given = None
                    return
            turn = self.ask(urgency)
            turn.result()

    def give_back(self, turn):
        """A turn that is not used, granted already or not."""
        if getattr(turn, 'taken_back', False):  # the file has gone on without it
            return
        if not turn.cancel():
            self._next()

    def run(self, turn, urgency, read):
        """``read()`` when it is one's turn; then the turn of the next."""
        self.begin(turn, urgency)
        try:
            return read()
        finally:
            self._next()

    def _next(self):
        with self._lock:
            self._busy, self._given = False, None
            self._pass_on()

    def _give(self, turn):  # with the lock
        self._busy, self._given = True, (turn, time.monotonic())
        turn.set_result(None)

    def _pass_on(self):  # with the lock, the file free
        while self._waiting:
            first = min(range(len(self._waiting)), key=lambda i: self._waiting[i][0]())
            turn = self._waiting.pop(first)[1]
            if turn.set_running_or_notify_cancel():
                self._give(turn)
                return

    def _reclaim(self):  # with the lock
        if self._given is None or time.monotonic() - self._given[1] < LOST_TURN:
            return
        turn = self._given[0]
        turn.taken_back = True
        log.warning('geovox: a turn to read a file was given %.0f s ago and not used; taken back. It was asked '
                    'for here:\n%s', time.monotonic() - self._given[1], ''.join(traceback.format_list(turn.asked_by)))
        self._busy, self._given = False, None
        self._pass_on()

    def measured(self, kind, estimated, seconds):
        """Slower than thought: believed at once. Faster: at most twice as fast each time."""
        if estimated > 0:
            self.pace[kind] = max(seconds / estimated, 1e-4, self.pace.get(kind, 1.0) / 2)


class Reader:
    """Someone who reads block after block: the next turn is asked for before a block ends, so
    that a less urgent read does not get in between."""

    def __init__(self, turns, urgency):
        self.turns, self.urgency = turns, urgency
        self._lock, self._turn, self._closed = threading.Lock(), None, False

    async def read(self, block, more=False):
        """``block()`` in a thread, when it is one's turn. ``more``: another follows."""
        with self._lock:
            turn, self._turn = self._turn, None
        if turn is None or getattr(turn, 'taken_back', False):
            turn = self.turns.ask(self.urgency)
        try:
            await asyncio.wrap_future(turn)
        except asyncio.CancelledError:
            self.turns.give_back(turn)
            raise

        def run():
            self.turns.begin(turn, self.urgency)
            try:
                return block()
            finally:
                with self._lock:
                    if more and not self._closed:
                        self._turn = self.turns.ask(self.urgency)
                self.turns._next()
        return await asyncio.shield(asyncio.get_running_loop().run_in_executor(None, run))

    def close(self):
        with self._lock:
            self._closed = True
            turn, self._turn = self._turn, None
        if turn is not None:
            self.turns.give_back(turn)


async def in_turn(turns, urgency, read):
    """``read()`` in a thread when it is its turn. Cancelled while waiting: the turn is given
    back; while reading: the thread finishes its block, then the turn passes on."""
    loop = asyncio.get_running_loop()
    if turns is None:
        return await loop.run_in_executor(None, read)
    turn = turns.ask(urgency)
    try:
        await asyncio.wrap_future(turn)
    except asyncio.CancelledError:
        turns.give_back(turn)
        raise
    return await asyncio.shield(loop.run_in_executor(None, turns.run, turn, urgency, read))


def wait_turn(turns, urgency, read):
    """``in_turn`` for a thread, which waits: ``read()`` when it is its turn."""
    if turns is None:
        return read()
    turn = turns.ask(urgency)
    turn.result()
    return turns.run(turn, urgency, read)


_files = weakref.WeakValueDictionary()  # file -> its Turns, shared by all layers and viewers
_files_lock = threading.Lock()


def _file(data):
    """What tells the file of ``data`` from others; None: it is in memory."""
    while getattr(data, 'wraps', False):
        data = data.data
    if isinstance(data, np.ndarray):
        while isinstance(data, np.ndarray):
            if isinstance(data, np.memmap) and getattr(data, 'filename', None):
                return os.path.normcase(str(data.filename))
            data = data.base
        return None if data is None or isinstance(data, (bytes, bytearray, memoryview)) else _mapped(data)
    file = getattr(data, 'file', None)
    file = getattr(file, 'filename', file)  # h5py
    if isinstance(file, (str, os.PathLike)):
        return os.path.normcase(str(file))
    return id(data)


def _mapped(base):
    import mmap
    return id(base) if isinstance(base, mmap.mmap) else None


def turns_of(data):
    """The ``Turns`` of the file behind ``data``, None for data in memory. Keep the result: the
    file is forgotten with the last one who holds it."""
    file = _file(data)
    if file is None:
        return None
    with _files_lock:
        turns = _files.get(file)
        if turns is None:
            turns = _files[file] = Turns()
        return turns


def load(data, key):
    """``data[key]`` as an array that has been read: a memory map is only read when it is used."""
    out = data[key]
    if isinstance(out, np.ndarray) and not out.flags.owndata and _file(out) is not None:
        return np.array(out)
    return np.asarray(out)


# ---------------------------------------------------------------- what a read costs
class Layout:
    """How ``data`` lies in its file, in samples of the volume. ``kind``: 'memory', 'strided'
    (one array, traces), 'chunked' or 'unknown'. ``stride``: of the reads it is for."""

    def __init__(self, data, stride=1):
        self.origin, self.step, axes = [0] * 3, [1] * 3, [0, 1, 2]
        while getattr(data, 'wraps', False):
            if hasattr(data, 'step'):  # OnGrid
                self.origin = [o + s * p for o, s, p in zip(self.origin, self.step, data.origin)]
                self.step = [s * t for s, t in zip(self.step, data.step)]
            elif getattr(data, 'reordered', False):  # its chunks and strides are in our order
                break
            data = data.data
        shape = tuple(data.shape)
        if len(shape) == 4:  # RGB(A): the colors are read together
            axes = [1, 2, 3] if shape[3] not in (3, 4) else axes
        size = np.dtype(getattr(data, 'dtype', None) or np.float32).itemsize
        chunks, strides = getattr(data, 'chunks', None), getattr(data, 'strides', None)
        self.shape = [int(shape[a]) for a in axes]
        self.bytes = size * (int(np.prod(shape, dtype=np.int64)) // max(1, int(np.prod(self.shape, dtype=np.int64))))
        if _file(data) is None:
            self.kind = 'memory'
        elif chunks and all(isinstance(c, (int, np.integer)) for c in chunks):
            samples, stride = math.prod(chunks), max(1, stride // min(self.step))
            if hasattr(data, 'chunks_at'):
                chunks, samples = data.chunks_at(stride)
            else:  # decimated copies: most are stored in chunks of the same size
                level = max((s for s in getattr(data, 'lods', ()) if s <= stride), default=1)
                chunks = [c * level for c in chunks]
            self.kind, self.chunks = 'chunked', [int(chunks[a]) for a in axes]
            self.chunk_seconds = SEEK + 0.25 * samples * size / RATE
        elif strides:
            self.kind, self.strides = 'strided', [abs(int(strides[a])) for a in axes]
        else:
            self.kind = 'unknown'

    @property
    def file(self):
        return self.kind in ('strided', 'chunked')

    def _inside(self, box, stride):
        """``box`` in samples of the data: (first, last, count, spacing) per axis."""
        out = []
        for (lo, hi), o, s, n in zip(box, self.origin, self.step, self.shape):
            first, last = max(0, (lo - o) // s), min(n - 1, (hi - 1 - o) // s)
            if last < first:
                return None
            space = max(1, stride // s)
            out.append((first, last, (last - first) // space + 1, space))
        return out

    def seconds(self, box, stride=1, lines=1):
        """About what every ``stride``-th sample of ``box`` takes from a hard disk. ``lines``: how
        many lines of the area read these are, for data of which nothing else is known."""
        if self.kind == 'memory' or (at := self._inside(box, stride)) is None:
            return 0.0
        if self.kind == 'chunked':
            count = 1
            for (first, last, n, _), c in zip(at, self.chunks):
                count *= min(n, last // c - first // c + 1)
            return count * self.chunk_seconds
        if self.kind == 'unknown':  # careful: 16 rows in the time of a block
            return lines * BLOCK_SECONDS / 16
        places, span = 1, self.bytes
        for a in sorted(range(3), key=lambda a: self.strides[a]):
            _, _, n, space = at[a]
            if n == 1:
                continue
            apart = self.strides[a] * space
            if apart - span < NEAR:
                span += apart * (n - 1)
            else:
                places *= n
        return places * (SEEK + span / RATE)

    def slowest(self, axes):
        """``axes`` with the one first along which the file changes most slowly."""
        if self.kind == 'strided':
            return sorted(axes, key=lambda a: -self.strides[a])
        return list(axes)

    def edges(self, axis, lo, hi, stride=1, whole=False):
        """Where samples lo, lo + stride, … < hi of an axis may be cut: counts from 0 to all."""
        n = -(-(hi - lo) // stride)
        if whole or self.kind == 'memory':
            return [0, n]
        if self.kind != 'chunked':
            return list(range(n + 1))
        o, size = self.origin[axis], self.chunks[axis] * self.step[axis]
        first = o + ((lo - o) // size + 1) * size
        cuts = {-(-(at - lo) // stride) for at in range(first, hi, size)}
        return [0, *sorted(c for c in cuts if 0 < c < n), n]


class Blocks:
    """An area cut along ``major`` (whole lines first) and ``minor``. ``major``, ``minor``: where it
    may be cut, see ``Layout.edges``. ``cost(m0, m1, n0, n1)``: ``(expected seconds, seconds on a
    hard disk)`` of a part."""

    def __init__(self, major, minor, cost):
        self.major, self.minor, self.cost = major, minor, cost
        self.full = 0                # lines read completely
        self.next = self.upto = 0    # and the lines [full, next) up to there

    @property
    def done(self):
        return self.full >= self.major[-1]

    @property
    def read(self):
        """What has been read: ``(full, next, upto)``."""
        return self.full, self.next, self.upto

    def left(self):
        """Expected seconds of what is left."""
        if self.done:
            return 0.0
        return self.cost(self.full, self.major[-1], 0, self.minor[-1])[0]

    def _fits(self, *part):
        expected, disk = self.cost(*part)
        return expected <= BLOCK_SECONDS and disk <= DISK_SECONDS

    @staticmethod
    def _most(edges, at, fits):
        """The largest i > at with fits(edges[i]), at least at + 1."""
        lo, hi = at + 1, len(edges)
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if fits(edges[mid]):
                lo = mid
            else:
                hi = mid
        return lo

    def ahead(self, everything=False, least=False):
        """The next block to read: ``(m0, m1, n0, n1)``. ``least``: as little as can be, to see
        how long it takes."""
        fits = (lambda *part: False) if least else self._fits
        end = self.minor[-1]
        i = bisect_right(self.major, self.full) - 1
        line = self.major[i + 1]
        if everything and not self.upto:
            return self.full, self.major[-1], 0, end
        if not self.upto and (len(self.minor) == 2 or fits(self.full, line, 0, end)):
            top = self._most(self.major, i, lambda m: fits(self.full, m, 0, end))
            return self.full, self.major[top], 0, end
        j = bisect_right(self.minor, self.upto) - 1
        right = self._most(self.minor, j, lambda n: fits(self.full, line, self.upto, n))
        return self.full, line, self.upto, self.minor[right]

    def after(self, block):
        """The first line of what follows ``block``: a list of one part, or empty."""
        m0, m1, _, n1 = block
        if n1 < self.minor[-1]:
            return [(m0, m1, n1, n1 + 1)]
        return [(m1, m1 + 1, 0, self.minor[-1])] if m1 < self.major[-1] else []

    def took(self, block):
        """``block`` has been read."""
        _, m1, _, n1 = block
        if n1 == self.minor[-1]:
            self.full, self.next, self.upto = m1, m1, 0
        else:
            self.next, self.upto = m1, n1


# ---------------------------------------------------------------- a decimated volume
class Volume:
    """Every ``stride``-th sample of ``box``, read in blocks: a preview."""

    def __init__(self, data, box, stride):
        self.data, self.box, self.stride = data, [tuple(b) for b in box], stride
        self.turns, self.layout = turns_of(data), Layout(data, stride)
        self.major, self.minor = self.layout.slowest([0, 1, 2])[:2]
        self.kind = ('volume', stride)
        self.blocks = Blocks(self.layout.edges(self.major, *self.box[self.major], stride),
                             self.layout.edges(self.minor, *self.box[self.minor], stride,
                                               whole=self.layout.kind == 'unknown'), self._cost)
        self.values = None
        self.error = None

    def _part(self, m0, m1, n0, n1):
        box = list(self.box)
        for a, i, j in ((self.major, m0, m1), (self.minor, n0, n1)):
            lo, hi = self.box[a]
            box[a] = (lo + i * self.stride, min(hi, lo + (j - 1) * self.stride + 1))
        return box

    def _cost(self, *part):
        disk = self.layout.seconds(self._part(*part), self.stride, part[1] - part[0])
        pace = self.turns.pace.get(self.kind, 1.0) if self.turns else 0.0
        return disk * pace, disk if self.layout.file else 0.0

    @property
    def done(self):
        return self.blocks.done

    @property
    def share(self):
        """How much has been read, 0 to 1."""
        full, last, upto = self.blocks.read
        return (full + (last - full) * upto / self.blocks.minor[-1]) / self.blocks.major[-1]

    def _next_part(self, everything=False):
        """Read the next block (in one's turn): ``(block, its values)``. ``blocks.took`` it after use."""
        block = self.blocks.ahead(everything=everything)
        started = time.perf_counter()
        part = load(self.data, tuple(slice(lo, hi, self.stride) for lo, hi in self._part(*block)))
        if self.turns is not None:
            self.turns.measured(self.kind, self.layout.seconds(self._part(*block), self.stride, block[1] - block[0]),
                                time.perf_counter() - started)
        return block, part

    def step(self):
        """Read the next block (in one's turn)."""
        block, part = self._next_part(everything=self.turns is None)
        if block == (0, self.blocks.major[-1], 0, self.blocks.minor[-1]):
            self.values = part
        else:
            if self.values is None:
                n = [-(-(hi - lo) // self.stride) for lo, hi in self.box]
                self.values = np.empty((*n, *part.shape[3:]), part.dtype)
            at = [slice(None)] * 3
            at[self.major], at[self.minor] = slice(*block[:2]), slice(*block[2:])
            self.values[tuple(at)] = part
        self.blocks.took(block)

    def seen(self):
        """The values read so far, in whole lines (any order)."""
        full = self.blocks.full
        return None if not full else np.moveaxis(self.values, self.major, 0)[:full]

    def finish(self, urgency=None, until=None):
        """Read on in this thread, to the end or until ``until(self)``."""
        while not self.done and not (until is not None and until(self)):
            wait_turn(self.turns, urgency or (lambda: (SCAN,)), self.step)
        return self.values


class Scan(Volume):
    """Every sample of ``box``, handed out block by block and not kept: for statistics of more than
    fits in memory. No block has more than about ``most`` samples."""

    def __init__(self, data, box, most):
        super().__init__(data, box, 1)
        self.most = most
        if self.layout.kind == 'memory':  # else in one piece
            self.blocks = Blocks(*(list(range(hi - lo + 1)) for lo, hi in (self.box[self.major], self.box[self.minor])),
                                 self._cost)

    def _cost(self, *part):
        if math.prod(hi - lo for lo, hi in self._part(*part)) > self.most:
            return math.inf, math.inf
        return super()._cost(*part)

    def parts(self, urgency):
        """The blocks, each read in its turn in this thread."""
        while not self.done:
            block, part = wait_turn(self.turns, urgency, self._next_part)
            self.blocks.took(block)
            yield part


def columns(data, i, j):
    """The columns (i, j) of a volume that is not in memory, in groups to read at once:
    ``(which, rows, cols, at)`` with ``data[rows, cols, ...][at]`` the columns ``which``. A chunk of
    the file is read once then, not for every column in it."""
    i, j = np.asarray(i), np.asarray(j)
    chunks = getattr(data, 'chunks', None)
    whole = bool(chunks) and len(chunks) >= 2 and all(isinstance(c, (int, np.integer)) for c in chunks[:2])
    a, b = (int(c) for c in chunks[:2]) if whole else (64, 64)
    tile = i // a * (int(j.max(initial=0)) // b + 1) + j // b
    order = np.argsort(tile, kind='stable')
    for which in np.split(order, np.flatnonzero(np.diff(tile[order])) + 1):
        if not which.size:
            continue
        rows, cols = (np.unique(x[which]) for x in (i, j))
        steps = [int(np.gcd.reduce(np.diff(x))) if len(x) > 1 else 1 for x in (rows, cols)]
        size = [(int(x[-1]) - int(x[0])) // s + 1 for x, s in zip((rows, cols), steps)]
        if not whole and size[0] * size[1] > 2 * len(which):  # few of them: only those
            pairs, at = np.unique(np.stack([i[which], j[which]]), axis=1, return_inverse=True)
            at = at.ravel()
            for n, (r, c) in enumerate(pairs.T.tolist()):
                mine = which[at == n]
                yield mine, slice(r, r + 1), slice(c, c + 1), (np.zeros(len(mine), int),) * 2
            continue
        yield (which, *(slice(int(x[0]), int(x[-1]) + 1, s) for x, s in zip((rows, cols), steps)),
               ((i[which] - rows[0]) // steps[0], (j[which] - cols[0]) // steps[1]))


def points(data, i, j, k, urgency=None):
    """``data[i, j, k]`` for three arrays of places inside the volume. ``urgency``: read them in the
    turns of the file, some places at a time (from a thread)."""
    turns = None if urgency is None else turns_of(data)
    if isinstance(data, np.ndarray):  # a memory map as well
        if turns is None:
            return np.asarray(data[i, j, k])
        few = max(1, int(BLOCK_SECONDS / SEEK))  # each may be another place on the disk
        return np.concatenate([wait_turn(turns, urgency, lambda s=slice(at, at + few): np.asarray(data[i[s], j[s], k[s]]))
                               for at in range(0, len(i), few)])
    out = None
    for which, rows, cols, at in columns(data, i, j):
        depth = k[which]
        low = int(depth.min())
        key = rows, cols, slice(low, int(depth.max()) + 1)
        block = wait_turn(turns, urgency, lambda: np.asarray(data[key]))
        if out is None:
            out = np.empty((len(k), *block.shape[3:]), block.dtype)  # colors have one axis more
        out[which] = block[(*at, depth - low)]
    return np.empty(0, data.dtype) if out is None else out


def scattered(data, box):
    """A few whole traces of ``box``, spread over it: values as they are, not averaged."""
    if hasattr(data, 'probe') and (values := data.probe()) is not None:
        return np.asarray(values).ravel()
    layout = Layout(data)
    a, b, c = layout.slowest([0, 1, 2])
    count, size = 5, 1
    if layout.kind == 'chunked':
        count, size = 3, 4  # a chunk is read anyway: some traces of it
    places = [sorted({min(hi - 1, lo + (hi - lo) * (2 * i + 1) // (2 * count)) for i in range(count)})
              for lo, hi in (box[a], box[b])]
    out = []
    for i in places[0]:
        for j in places[1]:
            key = [None] * 3
            key[a], key[b] = slice(i, min(box[a][1], i + size)), slice(j, min(box[b][1], j + size))
            key[c] = slice(*box[c])
            out.append(load(data, tuple(key)).ravel())
    return np.concatenate(out)
