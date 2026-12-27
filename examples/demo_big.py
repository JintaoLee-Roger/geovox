"""Stress test for big slices: a zarr volume virtually upsampled k times (nearest),
read lazily per request (nothing is written).

    python examples/demo_big.py STORE.zarr --k 3 --port 28766
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import zarr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import geovox  # noqa: E402


class Upsampled:
    """array-like: shape * k, nearest-neighbour, supports ints and slices.

    ``noise`` (fraction of the value range) breaks the k x k repetition so the
    data compresses like real data instead of unrealistically well.
    """

    def __init__(self, arr, k, noise=0.0):
        self.a, self.k = arr, k
        self.noise = noise
        if noise:
            pv = np.asarray(arr[::8, ::8, ::8], dtype=np.float32)
            self.sigma = noise * float(np.nanmax(pv) - np.nanmin(pv))
        self.shape = tuple(s * k for s in arr.shape)
        self.dtype = arr.dtype

    def __getitem__(self, key):
        key = key if isinstance(key, tuple) else (key,)
        key = key + (slice(None),) * (3 - len(key))
        src, inv = [], []
        for sl, n in zip(key, self.shape):
            if isinstance(sl, (int, np.integer)):
                src.append(int(sl) // self.k)
                inv.append(None)
            else:
                idx = np.arange(*sl.indices(n)) // self.k
                u, iv = np.unique(idx, return_inverse=True)
                lo, hi = int(u[0]), int(u[-1]) + 1
                src.append(slice(lo, hi))  # contiguous block read, then gather
                inv.append(u - lo)
                inv[-1] = (inv[-1], iv)
        block = np.asarray(self.a[tuple(src)])
        ax = 0
        for i in inv:
            if i is None:
                continue
            u, iv = i
            block = np.take(np.take(block, u, axis=ax), iv, axis=ax)
            ax += 1
        if self.noise:
            block = block.astype(np.float32) + np.random.default_rng().normal(0, self.sigma, block.shape).astype(np.float32)
        return block


p = argparse.ArgumentParser()
p.add_argument('store')
p.add_argument('--k', type=int, default=3)
p.add_argument('--port', type=int, default=28766)
a = p.parse_args()
g = zarr.open_group(a.store, mode='r')
v = geovox.Viewer(port=a.port)
v.add_volume(Upsampled(g['imp'], a.k, noise=0.02), name=f'imp x{a.k}', cmap='Petrel')
v.add_mask(Upsampled(g['fault'], a.k), name=f'fault x{a.k}', cmap='jet', alpha=0.6)
v.show()
