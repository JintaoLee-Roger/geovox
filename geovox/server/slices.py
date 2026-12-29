"""The slices of a page: read block by block and sent as they come (``SliceFeed``).

There is one way for all data: a plane that is read at once is a plane of one block. The page
says where a slice is; what was being read for another place gives way, unless it is nearly done.
"""

import asyncio
import itertools
import logging
import math
import threading
import time

import numpy as np
from websockets.exceptions import ConnectionClosed

from ..core import reads
from ..core.layer import WIRE_ITEMSIZE

log = logging.getLogger(__name__)
COARSE_PX = 192           # coarse slice size (longest axis)
STRIP_BYTES = 128 * 1024  # size of a frame
AT_ONCE = 0.1             # s: a plane read within this is shown as a whole; blocks are shown this far apart
SLOW = 0.3                # s: a plane that takes longer first shows its decimated copy
FINISH_READ = 0.1         # s of reading and of sending that are left: finished although the slice has
FINISH_SEND = 1.0         # moved on. While it is dragged, some pictures have to arrive.
KEEP_BYTES = 2 ** 28      # a slice that was left is kept up to this size
_WIDER = dict(u1=0, f4=1, f8=2, i8=2, u8=2)


class Request:
    """Where a slice is and how the page wants it."""

    def __init__(self, m, viewer):
        self.axis = int(m['axis'])
        self.slot = int(m.get('slot', self.axis))
        if not 0 <= self.slot < len(viewer.slices) or viewer.slices[self.slot].axis != self.axis:
            raise LookupError('no such slice')  # removed meanwhile
        self.index = min(max(int(m['index']), 0), viewer.shape[self.axis] - 1)
        self.req = int(m['req'])
        self.max_px, self.factor = int(m.get('max_px', 1 << 20)), max(0, int(m.get('factor', 0)))
        self.f2 = {int(i) for i in m.get('f2', [])}
        self.window = None
        if m.get('window') is not None:  # [[r0, r1], [c0, c1]]: a part of the plane (the region)
            sizes = [n for a, n in enumerate(viewer.shape) if a != self.axis]
            self.window = [(min(max(int(lo), 0), n - 1), min(max(int(hi), int(lo) + 1), n))
                           for (lo, hi), n in zip(m['window'], sizes)]
        wanted = m.get('layers')  # uids of the layers that are shown; the others are not read
        self.layers = [l for l in viewer.layers if wanted is None or l.uid in wanted]
        if not self.layers:
            raise LookupError('no such layers')
        self.live = bool(m.get('live'))    # while it is dragged: other places follow
        self.moved = bool(m.get('moved'))  # by the user: before slices that only wait
        self.held = m.get('held')          # epoch of the parts that the page has of this place
        self.have = set(m.get('have') or ())  # uids of layers that the page has kept of this place
        self.time = time.monotonic()

    def urgency(self):
        """Among slices that take about as long: the one moved last, else in their order."""
        return (0, -self.time) if self.live or self.moved else (1, self.slot)


def _without(rect, other):
    """What is left of ``rect`` (r0, r1, c0, c1) without ``other``, as rectangles."""
    r0, r1, c0, c1 = rect
    a, b, c, d = max(r0, other[0]), min(r1, other[1]), max(c0, other[2]), min(c1, other[3])
    if a >= b or c >= d:
        return [rect]
    parts = (r0, a, c0, c1), (b, r1, c0, c1), (a, b, c0, c), (a, b, d, c1)
    return [p for p in parts if p[0] < p[1] and p[2] < p[3]]


class _Samples:
    """What has been read of one layer on a plane. Whatever happens to the slice, it is not read
    again as long as the data are the same (``version``)."""

    def __init__(self, version):
        self.version = version
        self.values = None  # of the whole plane, as far as ``known``
        self.known = []     # rectangles (r0, r1, c0, c1)
        self.lod = None     # (spacing, _Samples of a decimated copy)
        self._lock = threading.Lock()

    @property
    def count(self):
        return sum((r1 - r0) * (c1 - c0) for r0, r1, c0, c1 in self.known)

    def missing(self, rect):
        """The parts of ``rect`` that have not been read."""
        rects = [rect]
        for known in self.known:
            rects = [part for r in rects for part in _without(r, known)]
        return rects

    def put(self, rect, part, size):
        """``part`` has been read. In any thread: ``known`` says so once the samples are there."""
        with self._lock:
            r0, r1, c0, c1 = rect
            if rect == (0, size[0], 0, size[1]):
                self.values = part
            else:
                if self.values is None:
                    self.values = np.empty((*size, *part.shape[2:]), part.dtype)
                self.values[r0:r1, c0:c1] = part
            known, joined = list(self.known), True
            while joined:  # with a neighbor of the same width or height
                joined = False
                for other in known:
                    a, b, c, d = other
                    if ((a, b) == (r0, r1) and c <= c1 and c0 <= d) or ((c, d) == (c0, c1) and a <= r1 and r0 <= b):
                        r0, r1, c0, c1 = min(a, r0), max(b, r1), min(c, c0), max(d, c1)
                        known.remove(other)
                        joined = True
                        break
            self.known = [k for k in known if _without(k, (r0, r1, c0, c1))] + [(r0, r1, c0, c1)]


class _Plan:
    """In which order the samples of some layers are read: ``blocks``, cut as the layer lies that
    takes longest. What is known already takes no time."""

    def __init__(self, plane, layers):
        self.plane, self.uids = plane, [l.uid for l in layers]
        self.samples = plane.samples
        self.quick = [l for l in layers if l._turns is None or plane.written(l) is not None]
        self.slow = [l for l in layers if l not in self.quick]
        self.ready = False   # what is in memory is there
        self.judged = False  # whether it is slow enough for a decimated copy
        self.lod = None      # (spacing, {uid: samples})
        self.layouts = {l.uid: reads.Layout(l.data) for l in self.slow}
        self.rows, edges = True, [[0, n] for n in plane.size]
        if self.slow:
            a, b = (x for x in range(3) if x != plane.axis)
            first = max(self.layouts.values(), key=lambda y: (y.kind == 'unknown', y.seconds(plane.box())))
            self.rows = first.slowest([a, b])[0] == a  # blocks are whole rows (else whole columns)
            edges = [first.edges(x, *w, whole=first.kind == 'unknown' and x == b)
                     for x, w in zip((a, b), plane.window)]
        self.blocks = reads.Blocks(*(edges if self.rows else edges[::-1]), self._cost)
        # what is read at first is for a picture of all of it
        self.first = bool(self.slow) and all(getattr(l.data, 'lods', ()) for l in self.slow)

    @property
    def done(self):
        return self.ready and self.blocks.done

    def keep(self, uids):
        """The other layers are not wanted any more."""
        self.uids = [u for u in self.uids if u in uids]
        self.quick, self.slow = ([l for l in layers if l.uid in uids] for layers in (self.quick, self.slow))

    def part(self, block):
        """((row, row), (column, column)) of a block."""
        m0, m1, n0, n1 = block
        return ((m0, m1), (n0, n1)) if self.rows else ((n0, n1), (m0, m1))

    def reads(self, layer, block):
        """What has to be read of a layer for a block, as rectangles."""
        rows, cols = self.part(block)
        rects = self.samples[layer.uid].missing((*rows, *cols))
        if len(rects) > 1 and self.layouts[layer.uid].kind == 'unknown':  # it may take as long for each
            r0, r1, c0, c1 = zip(*rects)
            return [(min(r0), max(r1), min(c0), max(c1))]
        return rects

    def lines(self, rect):
        return rect[1] - rect[0] if self.rows else rect[3] - rect[2]

    def seconds(self, layer, rects):
        layout = self.layouts[layer.uid]
        return sum(layout.seconds(self.plane.box(r), lines=self.lines(r)) for r in rects)

    def _cost(self, *block):
        expected = disk = 0.0
        for layer in self.slow:
            seconds = self.seconds(layer, self.reads(layer, block))
            expected += seconds * layer._turns.pace.get(self.plane.kind, 1.0)
            disk += seconds if self.layouts[layer.uid].file else 0.0
        return expected, disk


class Plane:
    """The samples of the volume on one plane, or a window of it, as far as they are read. The
    layers that are wanted may change (``aim``) and reading may pause (``stop``): only what is
    missing is read."""

    def __init__(self, viewer, request, changed, restyled, before=()):
        self.viewer, self.changed, self.restyled = viewer, changed, restyled
        self.axis, self.index = request.axis, request.index
        axes = [a for a in range(3) if a != self.axis]
        self.window = request.window or [(0, viewer.shape[a]) for a in axes]
        self.size = tuple(hi - lo for lo, hi in self.window)
        self.kind = ('plane', self.axis)
        self.samples = {}      # layer uid -> _Samples; replaced, not changed
        self.plan = None
        self.error = None
        self.seconds = 0.0     # spent reading
        self._before = []      # planes of the same place with another window, to take over from
        self._reading = set()  # reads that are going on in a thread, also after stop()
        self._seconds_read = 0.0       # what it took to read what was taken over
        self._task = None      # None: paused or done
        self._reader = None    # of one file at a time: nobody waits for a file while holding another
        self._took = {}        # uid -> (seconds, lines) of the read before
        self._loop = asyncio.get_running_loop()
        self.aim(request, before)

    # ---------------------------------------------------------------- what is wanted
    def written(self, layer):
        """The plane that ``update_slice`` put in the place of the data; None: there is none."""
        return self.viewer.overrides.get((layer.name, self.axis, self.index))

    def _version(self, layer):
        return layer.generation, id(layer.data), id(self.written(layer))

    def at(self, request):
        return (request.axis, request.index) == (self.axis, self.index)

    def covers(self, request):
        return self.at(request) and (request.window or [(0, self.viewer.shape[a]) for a in range(3)
                                                        if a != self.axis]) == self.window

    def aim(self, request, before=()):
        """Read what is missing for ``request``, which lies on this plane. ``before``: planes of the
        same place with another window; what they have read is taken over."""
        self.request, self.error = request, None
        samples = {}
        for layer in self.viewer.layers:  # those that are hidden for now are kept as well
            version, known = self._version(layer), self.samples.get(layer.uid)
            if known is not None and known.version == version:
                samples[layer.uid] = known
            elif layer in request.layers:
                samples[layer.uid] = _Samples(version)
        more = []
        for plane in [p for b in before for p in (b, *b._before)]:
            if plane not in more and (plane._reading or any(self._reusable(samples, plane))):
                more.append(plane)
        plan, uids = self.plan, {l.uid for l in request.layers}
        if more:
            self._before = more
        if more or plan is None or not uids <= set(plan.uids) or any(plan.samples[u] is not samples[u] for u in uids):
            self.samples = samples
            self.plan = _Plan(self, request.layers)
        elif uids < set(plan.uids) and not plan.done:
            plan.keep(uids)
        if self.complete:
            self._let_go()
        elif self._task is None:
            self._task = asyncio.create_task(self._run())

    def _let_go(self):
        """Keep nothing of layers that were removed: as long as something holds a file, Windows
        does not delete it. Only when all is read: a thread may still need them."""
        uids = {l.uid for l in (*self.viewer.layers, *self.request.layers)}
        if uids >= set(self.samples):
            return
        plan = self.plan
        plan.keep(uids)
        self.samples = plan.samples = {u: s for u, s in self.samples.items() if u in uids}
        if plan.lod is not None:
            plan.lod = plan.lod[0], {u: a for u, a in plan.lod[1].items() if u in uids}

    @property
    def complete(self):
        return self.plan.done

    @property
    def read(self):
        return self.plan.blocks.read if self.plan.ready else (0, 0, 0)

    @property
    def seconds_read(self):
        """The seconds of reading that would be lost with this plane."""
        return self._seconds_read + self.seconds

    @property
    def count(self):
        """How many samples have been read."""
        return sum(s.count for s in self.samples.values())

    def left(self):
        """Expected seconds until it is complete."""
        return self.plan.blocks.left() if self.plan.ready else math.inf

    def urgency(self):
        """Which slice of a file is read next: first pictures from decimated copies, which take
        little; then the one that needs the least time until it is complete, so that a quick slice
        never waits for a slow one, whichever was moved last."""
        plan = self.plan
        if plan.first:
            return 0, 0, self.request.urgency()
        return 1, round(math.log2(max(plan.blocks.left(), 0.2))), self.request.urgency()

    def stop(self):
        """Read no further. The block being read is kept too."""
        if self._task is not None:
            self._task.cancel()
            self._task = None
        self._close_reader()

    # ---------------------------------------------------------------- reading
    def box(self, rect=None):
        """A rectangle of the plane in samples of the volume."""
        r0, r1, c0, c1 = rect or (0, self.size[0], 0, self.size[1])
        box = [(lo + p, lo + q) for (lo, _), (p, q) in zip(self.window, ((r0, r1), (c0, c1)))]
        box.insert(self.axis, (self.index, self.index + 1))
        return box

    def _window(self, rect):
        return [w for a, w in enumerate(self.box(rect)) if a != self.axis]

    async def _run(self):
        task = asyncio.current_task()
        try:
            while not self.complete:
                plan = self.plan
                if not plan.ready:
                    await self._prepare(plan)
                await self._blocks(plan)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # reported to the page; the next slice may work
            log.warning('geovox: reading %s=%d failed (%s: %s)', 'xyz'[self.axis], self.index,
                        type(exc).__name__, exc)
            self.error = exc
        finally:
            if self._task is task:
                self._task = None
                self._close_reader()
        if self.complete:
            self._before = []
            self._let_go()
        self.changed()

    def _close_reader(self):
        if self._reader is not None:
            self._reader.close()
            self._reader = None

    async def _read(self, layer, read, more):
        """``read()`` in a thread, when it is our turn in the file of ``layer``. ``more``: the next
        read is of the same file. Its turn is asked for at once then; never that of a file while
        another one is waited for, or two slices might wait for each other."""
        if self._reader is None or self._reader.turns is not layer._turns:
            self._close_reader()
            self._reader = reads.Reader(layer._turns, self.urgency)

        def run():
            token = object()
            self._reading.add(token)
            try:
                read()
            finally:
                self._reading.discard(token)

        await self._reader.read(run, more)

    async def _prepare(self, plan):
        """What takes no reading from a file: layers in memory, and what another window has."""
        written = {l.uid: self.written(l) for l in plan.quick}
        whole = 0, self.size[0], 0, self.size[1]

        def read():
            self._take_over(plan.samples)
            for layer in plan.quick:
                samples, values = plan.samples[layer.uid], written[layer.uid]
                if samples.missing(whole):
                    window = self._window(whole)
                    samples.put(whole, layer.slice(self.axis, self.index, window) if values is None
                                else values[tuple(slice(*w) for w in window)], self.size)

        started = time.perf_counter()
        if self._before or plan.quick:
            await reads.in_turn(None, None, read)
        self.seconds += time.perf_counter() - started
        plan.ready = True

    def _reusable(self, ours, other):
        """What a plane with another window has read and we have not: ``(samples, their samples,
        rectangle of ours, its place in theirs)``."""
        down, right = (b[0] - a[0] for a, b in zip(self.window, other.window))
        for uid, samples in ours.items():
            theirs = other.samples.get(uid)
            if theirs is None or theirs.version != samples.version:
                continue
            for r0, r1, c0, c1 in theirs.known:
                rect = (max(0, r0 + down), min(self.size[0], r1 + down),
                        max(0, c0 + right), min(self.size[1], c1 + right))
                if rect[0] < rect[1] and rect[2] < rect[3]:
                    for a, b, c, d in samples.missing(rect):
                        yield samples, theirs, (a, b, c, d), np.s_[a - down:b - down, c - right:d - right]

    def _take_over(self, ours):
        """What the planes before this one have read. Those that read no more are forgotten."""
        before = self._before
        for plane in list(before):
            reading = bool(plane._reading)  # then a block will follow
            for samples, theirs, rect, place in self._reusable(ours, plane):
                samples.put(rect, theirs.values[place], self.size)
                self._seconds_read = max(self._seconds_read, plane.seconds_read)
            if not reading:
                before.remove(plane)

    async def _blocks(self, plan):
        """Block after block, until all is read or something else is wanted."""
        blocks, kind = plan.blocks, self.kind
        while self.plan is plan and not blocks.done:
            if not plan.judged and all(kind in l._turns.pace for l in plan.slow):
                plan.judged = True
                slow = blocks.left() > SLOW
                if slow:
                    await self._read_lod(plan)
                plan.first = False
                if slow:
                    continue
            whole = bool(plan.slow) and all(kind in l._turns.whole for l in plan.slow)
            block = blocks.ahead(everything=whole)
            order = list(plan.slow)
            for i, layer in enumerate(order):
                if self.plan is not plan:
                    break
                if layer in plan.slow and plan.reads(layer, block):
                    after = [(l, block) for l in order[i + 1:]] + [(l, n) for n in blocks.after(block) for l in order]
                    follows = next((l for l, part in after if plan.reads(l, part)), None)
                    await self._read_block(plan, layer, block, follows is not None and follows._turns is layer._turns)
            if self.plan is not plan:
                break
            blocks.took(block)
            self.changed()
        self._close_reader()  # it may hold a turn that is not used now

    async def _read_block(self, plan, layer, block, more):
        samples, turns = plan.samples[layer.uid], layer._turns

        def read():
            if self._before:  # it is our turn: the block that was being read is there
                self._take_over(plan.samples)
            for rect in plan.reads(layer, block):  # as it is now: a block that was given up may have ended
                started = time.perf_counter()
                part = layer.slice(self.axis, self.index, self._window(rect))
                took, lines = time.perf_counter() - started, plan.lines(rect)
                turns.measured(self.kind, plan.seconds(layer, [rect]), took)
                self.seconds += took
                samples.put(rect, part, self.size)
                if plan.layouts[layer.uid].kind == 'unknown':
                    # a source may work as long for a few rows as for all of them
                    before = self._took.get(layer.uid)
                    if before and min(took, before[0]) > SLOW and max(lines, before[1]) >= 2 * min(lines, before[1]) \
                            and min(took, before[0]) > 0.7 * max(took, before[0]):
                        turns.whole.add(self.kind)
                    self._took[layer.uid] = took, lines
                if layer.estimated and layer.learn(part) == 'style':
                    self._loop.call_soon_threadsafe(self.restyled, layer)

        await self._read(layer, read, more)

    async def _read_lod(self, plan):
        """The plane from decimated copies, when all the layers that are slow have one: a picture
        of all of it until the samples themselves are there. In blocks as well; not at all when it
        would take nearly as long as the samples."""
        slow = list(plan.slow)
        if not slow or not all(getattr(l.data, 'lods', ()) for l in slow):
            return
        for spacing in sorted({s for l in slow for s in l.data.lods}):  # the finest that is quick
            parts = [_LodPart(self, plan, l, spacing) for l in slow]
            expected = sum(p.blocks.left() for p in parts)
            if expected <= 2 * SLOW:
                break
        for i, part in enumerate(parts):
            follows = i + 1 < len(parts) and slow[i + 1]._turns is part.layer._turns
            while self.plan is plan and part.layer in plan.slow and not part.blocks.done:
                if sum(p.blocks.left() for p in parts) > plan.blocks.left() / 3:  # also when it turns out so
                    return
                block = part.blocks.ahead(least=part.kind not in part.layer._turns.pace)
                if part.missing(*block):
                    await self._read(part.layer, lambda: part.read(block), follows or bool(part.blocks.after(block)))
                part.blocks.took(block)
        if self.plan is plan:
            lods = {p.layer.uid: p.samples.values for p in parts}
            plan.lod = spacing, {u: lods[u] if u in lods else plan.samples[u].values[::spacing, ::spacing]
                                 for u in plan.uids}
            self.changed()


class _LodPart:
    """The plane of one layer from its decimated copy, read in ``blocks``."""

    def __init__(self, plane, plan, layer, spacing):
        self.plane, self.layer, self.spacing = plane, layer, spacing
        known = plan.samples[layer.uid]
        if known.lod is None or known.lod[0] != spacing:
            lod = _Samples(known.version)
        else:
            lod = known.lod[1]
        self.known, self.samples = known, lod
        self.size = tuple(-(-n // spacing) for n in plane.size)
        self.kind = 'lod', plane.axis, spacing  # its pace is not that of the samples
        self.layout = reads.Layout(layer.data, spacing)
        self.rows, edges = plan.rows, [
            # of a source that says nothing of its layout whole lines: each read may take as long
            self.layout.edges(a, *w, stride=spacing, whole=self.layout.kind == 'unknown' and rows != plan.rows)
            for a, w, rows in zip((a for a in range(3) if a != plane.axis), plane.window, (True, False))]
        self.blocks = reads.Blocks(*(edges if self.rows else edges[::-1]), self._cost)

    def missing(self, m0, m1, n0, n1):
        return self.samples.missing((m0, m1, n0, n1) if self.rows else (n0, n1, m0, m1))

    def _window(self, rect):
        """A rectangle of the decimated plane in samples of the volume."""
        s = self.spacing
        return [(lo + a * s, min(hi, lo + b * s)) for (lo, hi), (a, b) in
                zip(self.plane.window, (rect[:2], rect[2:]))]

    def _seconds(self, rect):
        box = self._window(rect)
        box.insert(self.plane.axis, (self.plane.index, self.plane.index + 1))
        return self.layout.seconds(box, self.spacing, rect[1] - rect[0] if self.rows else rect[3] - rect[2])

    def _cost(self, *block):
        seconds = sum(self._seconds(r) for r in self.missing(*block))
        pace = self.layer._turns.pace
        return (seconds * pace.get(self.kind, pace.get(self.plane.kind, 1.0)),
                seconds if self.layout.file else 0.0)

    def read(self, block):
        self.known.lod = self.spacing, self.samples
        for rect in self.missing(*block):
            started = time.perf_counter()
            part = self.layer.coarse_slice(self.plane.axis, self.plane.index, self._window(rect), self.spacing)
            took = time.perf_counter() - started
            self.layer._turns.measured(self.kind, self._seconds(rect), took)
            self.plane.seconds += took
            self.samples.put(rect, part, self.size)


class _Job:
    """One request being answered."""

    def __init__(self, request, plane):
        self.request, self.plane, self.plan, self.time = request, plane, plane.plan, request.time
        self.sent = False       # everything
        self.epoch = None       # number of the picture that the parts belong to
        self.parts = None       # what was sent in parts, as Blocks.read; None: nothing
        self.lod = False
        self.codes, self.dtypes = {}, {}  # uid -> as the parts were sent
        self.bytes_left = 0

    def values(self, layer):
        return self.plan.samples[layer.uid].values


_epochs = itertools.count(1)


class SliceFeed:
    """One slice of one page. ``want`` says what the page asks for now; ``run`` sends it."""

    def __init__(self, viewer, pack, link, restyled):
        self.viewer, self._pack, self._link, self._restyled = viewer, pack, link, restyled
        self.job = self.next = None
        self._left = None  # the plane that was left last of those that took long to read
        self._wake = asyncio.Event()

    def want(self, request):
        self.next = request
        self._changed()

    def drop(self):
        """The slice is hidden, or somewhere else, and does not say yet what it needs there."""
        self.next = None
        if self.job is not None and not self.job.plane.complete:
            self._leave(self.job.plane)
            self.job = None

    def layers_removed(self):
        self._let_go()
        self._wake.set()

    def _let_go(self):
        """Forget layers that were removed. The page asks again for the slices it shows, but not
        for hidden ones, nor for one that was on its way when the layer went."""
        uids = {l.uid for l in self.viewer.layers}
        if self._left is not None and not uids >= set(self._left.samples):
            self._left = None
        job = self.job
        if job is not None and job.sent:
            job.request.layers = [l for l in job.request.layers if l.uid in uids]
            if job.plane.complete:
                job.plane._let_go()

    def close(self):
        if self.job is not None:
            self.job.plane.stop()

    def _leave(self, plane):
        """Read no further, but keep what took long: the slice may come back."""
        plane.stop()
        size = sum(s.values.nbytes for s in plane.samples.values() if s.values is not None)
        left = self._left
        if left is not None and left is not plane and left.at(plane.request) and left.count > plane.count:
            return  # another window of the same place, with more in it
        if plane.seconds_read > SLOW and size <= KEEP_BYTES:
            self._left = plane

    def _changed(self):
        self._promote()
        self._wake.set()

    def _promote(self):
        """Answer the latest request, once the one before is done with or not worth finishing."""
        request, job = self.next, self.job
        if request is None:
            return
        plane = job.plane if job is not None else None
        if plane is not None and not plane.at(request) and request.live and not job.sent \
                and plane.error is None and plane.left() <= FINISH_READ \
                and self._link.seconds(job.bytes_left) <= FINISH_SEND:
            return
        self.next = None
        near = [p for p in (plane, self._left) if p is not None and p.at(request)]
        found = next((p for p in near if p.covers(request)), None)
        if plane is not None and plane is not found:
            self._leave(plane)
        if found is None:
            found = Plane(self.viewer, request, self._changed, self._restyled, near)
        else:
            plan = found.plan
            found.aim(request, [p for p in near if p is not found])
            if job is not None and plane is found and found.plan is plan and self._can_continue(job, request):
                job.request = request
                return
        if self._left is found:
            self._left = None
        self.job = _Job(request, found)

    @staticmethod
    def _can_continue(job, request):
        """Whether the page can use the parts that were sent before: some layers were hidden."""
        before = job.request
        return (request.held is not None and request.held == job.epoch and not job.sent and job.parts is not None
                and request.factor == before.factor and request.max_px == before.max_px and request.f2 <= before.f2
                and {l.uid for l in request.layers} <= {l.uid for l in before.layers})

    async def run(self):
        while True:
            job = self.job
            wait = None
            if job is not None and not job.sent:
                try:
                    wait = await self._step(job)
                except ConnectionClosed:
                    raise
                except Exception as exc:  # e.g. values that cannot be encoded
                    if job is self.job:
                        job.plane.error = exc
                if job.plane.error is not None and job is self.job:
                    job.sent = True
                    await self._link.say(dict(type='slice_failed', slot=job.request.slot, req=job.request.req,
                                              error=str(job.plane.error) or type(job.plane.error).__name__))
                if wait == 0:
                    continue
            self._let_go()
            if self.next is not None:
                self._promote()
                if self.job is not job:
                    continue
            try:
                await asyncio.wait_for(self._wake.wait(), wait)
            except asyncio.TimeoutError:  # distinct from TimeoutError on Python 3.10
                pass
            self._wake.clear()

    async def _step(self, job):
        """Send what there is to send. Returns how long to wait for more: None until something
        changes, 0 not at all."""
        plane, plan, now = job.plane, job.plan, time.monotonic()
        if plane.error is not None:
            return None
        if job.parts is None and not job.lod:
            if plane.complete:
                await self._send_whole(job)
                return 0
            if now - job.time < AT_ONCE:
                return AT_ONCE - (now - job.time)
        if plan.lod is not None and not job.lod and not plane.complete:
            await self._send_lod(job)
            return 0
        if plane.read != (job.parts or (0, 0, 0)):
            started = time.monotonic()
            await self._send_parts(job)
            if job.sent:
                return 0
            return max(0.001, AT_ONCE - (time.monotonic() - started))
        return None

    # ---------------------------------------------------------------- sending
    def _base(self, job, layers, scales, **header):
        r = job.request
        return dict(type='slice', axis=r.axis, slot=r.slot, index=r.index, req=r.req,
                    read_ms=round(job.plane.seconds * 1000, 1), uids=[l.uid for l in layers], q=scales,
                    window=None if r.window is None else [list(w) for w in r.window], **header)

    @staticmethod
    def _factor(request, size):
        return request.factor or max(1, math.ceil(max(size) / max(1, request.max_px)))

    def _superseded(self, job):
        """Whether ``job`` gave way; looked at between two frames."""
        self._promote()
        return self.job is not job

    async def _send_whole(self, job):
        """A coarse picture first, then the requested resolution in strips of rows. Layers that the
        page has already are left out, and named; there is no coarse picture then, which would
        hide them for a moment."""
        request = job.request
        layers = [l for l in request.layers if l.uid not in request.have] or list(request.layers)
        sent = {l.uid for l in layers}
        kept = [l.uid for l in request.layers if l.uid not in sent]
        raw = [(l, job.values(l)) for l in layers]
        h, w = job.plane.size
        final_f = self._factor(request, (h, w))
        coarse_f = max(final_f, math.ceil(max(h, w) / COARSE_PX))

        def look():
            codes = [l.codes for l in layers]  # the same for all frames, whatever is learned meanwhile
            return codes, [c.wire_dtype(a, f2=l.id in request.f2) for c, (l, a) in zip(codes, raw)]

        codes, dtypes = await asyncio.to_thread(look)
        base = self._base(job, layers, [c.scale for c in codes], kept=kept)
        fh = -(-h // final_f)
        row_bytes = -(-w // final_f) * sum(WIRE_ITEMSIZE[dtype] for dtype in dtypes)
        job.bytes_left = fh * row_bytes
        if self._superseded(job):
            return

        def enc(f, rows=slice(None)):
            return [(l.id, *c.encode(a[::f, ::f][rows], dtype=dtype)) for (l, a), c, dtype in zip(raw, codes, dtypes)]

        if coarse_f > final_f and not kept:
            await self._link.send(self._pack(dict(base, stage='coarse', factor=coarse_f, row0=0, final=False),
                                             enc(coarse_f)))
        step = max(1, STRIP_BYTES // row_bytes)
        for r0 in range(0, fh, step):
            job.bytes_left = (fh - r0) * row_bytes
            if self._superseded(job):
                return
            r1 = min(fh, r0 + step)
            await self._link.send(self._pack(
                dict(base, stage='full', factor=final_f, row0=r0, rows_total=fh, final=r1 >= fh),
                enc(final_f, slice(r0, r1))))
        job.sent = True

    @staticmethod
    def _start_parts(job, dtypes, codes):
        job.epoch = next(_epochs)
        job.parts, job.lod = (0, 0, 0), False
        job.dtypes, job.codes = dtypes, codes

    def _fitting(self, job, layers, arrays):
        """The types and codes that ``arrays`` are sent with, the types no narrower than those of
        the parts sent before. False: what was sent has to be sent again, encoded another way."""
        codes = {l.uid: l.codes for l in layers}
        dtypes = {l.uid: codes[l.uid].wire_dtype(a, f2=l.id in job.request.f2)
                  if a.size or codes[l.uid].encoding != 'label' else 'u1' for l, a in zip(layers, arrays)}
        if not job.dtypes:
            return dtypes, codes, False
        for uid, new in dtypes.items():
            old = job.dtypes[uid]
            dtypes[uid] = new if _WIDER.get(new, 0) > _WIDER.get(old, 0) else old
        return dtypes, codes, all(dtypes[u] == job.dtypes[u] and codes[u] == job.codes[u] for u in dtypes)

    async def _send_lod(self, job):
        spacing, parts = job.plan.lod
        layers = list(job.request.layers)
        arrays = [parts[l.uid] for l in layers]
        dtypes, codes, same = await asyncio.to_thread(self._fitting, job, layers, arrays)
        if job.parts is None or not same:
            self._start_parts(job, dtypes, codes)
        job.lod = True
        f = self._factor(job.request, job.plane.size)
        skip = max(1, f // spacing)
        await self._send(job, layers, 'lod', f, [(0, 0, arrays, skip)], spacing=spacing * skip)

    async def _send_parts(self, job):
        """The samples read since the last time."""
        plan, f = job.plan, self._factor(job.request, job.plane.size)
        layers = list(job.request.layers)
        read = plan.blocks.read

        def pieces(before):
            full, last, upto = before
            full1, last1, upto1 = read
            end = plan.blocks.minor[-1]
            if full1 == full:
                out = [(full, last1, upto, upto1)]
            else:  # the rest of the lines read in part, whole lines, lines read in part
                start = last if upto else full
                out = [(full, last, upto, end)] if upto else []
                out += [(start, full1, 0, end), (full1, last1, 0, upto1)]
            return [plan.part(p) for p in out if p[1] > p[0] and p[3] > p[2]]

        def cut(parts):
            """Per piece its first row and column in the decimated plane, and the samples."""
            out = []
            for (r0, r1), (c0, c1) in parts:
                i, j = -(-r0 // f), -(-c0 // f)
                arrays = [job.values(l)[i * f:r1:f, j * f:c1:f] for l in layers]
                if arrays[0].size:
                    out.append((i, j, arrays, 1))
            return out

        def prepare():
            new = cut(pieces(job.parts or (0, 0, 0)))
            joined = [np.concatenate([p[2][k].reshape(-1, *p[2][k].shape[2:]) for p in new]) if new else np.empty(0)
                      for k in range(len(layers))]
            return new, self._fitting(job, layers, joined)

        new, (dtypes, codes, same) = await asyncio.to_thread(prepare)
        if job.parts is None or not same:  # everything (again)
            lod = job.lod
            self._start_parts(job, dtypes, codes)
            if lod and plan.lod is not None and not plan.done:
                await self._send_lod(job)
            new = await asyncio.to_thread(cut, pieces((0, 0, 0)))
        if await self._send(job, layers, 'part', f, new, read=read):
            job.parts = read
            job.sent = plan.done and read == plan.blocks.read

    async def _send(self, job, layers, stage, f, pieces, read=None, **header):
        """Pieces in frames; the last one says ``show``. False: superseded meanwhile."""
        plan = job.plan
        dtypes, codes = ([d[l.uid] for l in layers] for d in (job.dtypes, job.codes))
        h, w = (-(-n // f) for n in job.plane.size)
        if read is not None:  # in lines of the decimated plane; the last line counts when it is read
            header['read'] = [-(-n // f) for n in read]
            header['rows'] = plan.rows
            header['final'] = read[0] >= plan.blocks.major[-1]
        base = self._base(job, layers, [c.scale for c in codes], stage=stage, epoch=job.epoch, factor=f, rows_total=h,
                          cols_total=w, **header)
        frames = []
        for i, j, arrays, skip in pieces:
            arrays = [a[::skip, ::skip] for a in arrays]
            rows, cols = arrays[0].shape[:2]
            row_bytes = max(1, cols * sum(WIRE_ITEMSIZE[d] for d in dtypes))
            step = max(1, STRIP_BYTES // row_bytes) if stage == 'part' else rows
            frames += [(i + r, j, arrays, slice(r, min(rows, r + step)), rows * row_bytes) for r in range(0, rows, step)]
        for n, (i, j, arrays, rows, size) in enumerate(frames or [(0, 0, None, None, 0)]):
            job.bytes_left = size
            if self._superseded(job):
                return False
            parts = [] if arrays is None else await asyncio.to_thread(
                lambda: [(l.id, *c.encode(a[rows], dtype=d)) for l, c, a, d in zip(layers, codes, arrays, dtypes)])
            await self._link.send(self._pack(dict(base, row0=i, col0=j, show=n >= len(frames) - 1), parts))
        return True
