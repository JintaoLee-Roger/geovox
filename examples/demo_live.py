"""Exercise runtime scene updates with a browser click and a synthetic volume."""

import argparse
import asyncio
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geovox import Viewer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8096)
    args = parser.parse_args()

    shape = (112, 104, 88)
    x, y, z = np.ogrid[:shape[0], :shape[1], :shape[2]]
    volume = np.sin(z * .55 + 2 * np.sin(x * .12) + 2 * np.cos(y * .09))
    viewer = Viewer(
        port=args.port, camera={'elevation': 50},
        slice_visible=(False, False, True), intersection_lines=False,
    )
    viewer.add_volume(volume, name='Amplitude', cmap='gray', clim=(-1.6, 1.6))
    viewer.add_mask(np.broadcast_to(np.uint8(0), shape), name='Prediction',
                    cmap='spring', clim=(0, 1), encoding='label', alpha=.7)

    @viewer.on_pick(kind='slice')
    async def update(event):
        point = np.asarray(event.hit['sample'])
        axis = event.hit['axis']
        await event.dataset.upsert_points('prompt', [point - [0, 0, .6]], color='red', size=10)
        if event.modifiers['alt']:
            await event.dataset.add_slice('x', point[0])
            center = point - [0, 0, 5]
            vertices = center + 4 * np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0],
                                              [0, -1, 0], [0, 0, 1], [0, 0, -1]])
            faces = [[0, 2, 4], [2, 1, 4], [1, 3, 4], [3, 0, 4],
                     [2, 0, 5], [1, 2, 5], [3, 1, 5], [0, 3, 5]]
            await event.dataset.upsert_mesh('result-mesh', vertices, faces, color='deepskyblue')
        await asyncio.sleep(.35)
        a, b = (dim for dim in range(3) if dim != axis)
        i, j = np.ogrid[:shape[a], :shape[b]]
        mask = (i - point[a])**2 + (j - point[b])**2 <= 10**2
        await event.dataset.update_slice(axis, point[axis], mask, layer='Prediction')

    viewer.show()


if __name__ == '__main__':
    main()
