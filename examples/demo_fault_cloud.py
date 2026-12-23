"""Show labeled fault voxels as a point cloud over the seismic volume in a Zarr group."""

import argparse
from pathlib import Path
import sys

from matplotlib import colormaps
import numpy as np
import zarr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geovox import Viewer


def fault_points(fault, step, labels):
    """Read one slab at a time and sample each matching voxel with probability 1/step."""
    rng = np.random.default_rng(0)
    points, samples = [], []
    slab = fault.chunks[0] if fault.chunks else 16
    for start in range(0, fault.shape[0], slab):
        block = np.asarray(fault[start:start + slab])
        selected = np.isin(block, labels) if labels else np.isfinite(block) & (block > 0)
        positions = np.argwhere(selected)
        if step > 1:
            positions = positions[rng.integers(step, size=len(positions)) == 0]
        samples.append(block[tuple(positions.T)])
        positions[:, 0] += start
        points.append(positions)
    return np.concatenate(points), np.concatenate(samples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('store', help='Zarr group with imp and fault arrays')
    parser.add_argument('--port', type=int, default=8094)
    parser.add_argument('--point-step', type=int, default=16, help='keep about 1 in N fault voxels')
    parser.add_argument('--label', type=int, action='append', help='show only selected fault labels')
    args = parser.parse_args()
    if args.point_step < 1:
        parser.error('--point-step must be positive')
    if args.label and min(args.label) < 1:
        parser.error('--label must be positive')

    data = zarr.open_group(args.store, mode='r')
    volume, fault = data['imp'], data['fault']
    if len(volume.shape) != 3 or volume.shape != fault.shape:
        parser.error('imp and fault must be 3D and have the same shape')
    positions, labels = fault_points(fault, args.point_step, args.label)
    if len(positions) == 0:
        parser.error('no points selected, try --point-step 1 or choose another label')
    palette = np.asarray(colormaps['tab20'].colors)
    colors = palette[(labels.astype(int) - 1) % len(palette)]
    viewer = Viewer(port=args.port)
    viewer.add_volume(volume, name='Impedance', cmap='Petrel',
                      pos=(0, volume.shape[1] - 1, volume.shape[2] - 1))
    viewer.add_points('fault-cloud', positions, name='Fault point cloud', colors=colors,
                      size=2.5, attributes={'fault_label': labels})
    print(f'{len(positions):,} points from {len(np.unique(labels))} fault labels', flush=True)
    viewer.show()


if __name__ == '__main__':
    main()
