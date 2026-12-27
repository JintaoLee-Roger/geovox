"""Mixed scene: slices, horizons, a geobody and wells, from synthetic data or files."""

import argparse
from pathlib import Path
import sys

import numpy as np
from scipy.ndimage import map_coordinates
from skimage.measure import marching_cubes

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geovox import Viewer, tools
from geovox.cli import _load


def demo_volume(n):
    x, y, z = np.ogrid[:n, :n, :n]
    phase = (z * 0.26 + 2.8 * np.sin(x * 0.038) + 2 * np.cos(y * 0.032)
             + 0.85 * np.sin(x * 0.13 + y * 0.071) * np.cos(z * 0.042))
    fault_at = n * 0.55 + 0.23 * (z - n / 2) + 0.06 * (y - n / 2)
    mask = np.abs(x - fault_at) < 1.5
    volume = (np.sin(phase + (x > fault_at) * 1.45) *
              (0.54 + 0.33 * np.cos(phase * 0.11))
              + 0.12 * np.sin(x * 0.23 - y * 0.16 + z * 0.47)).astype(np.float32)
    return volume, mask.astype(np.uint8)


def horizons(viewer, n, extent):
    amplitude = viewer.layers[0]
    u, v = np.meshgrid(np.linspace(0, 1, n), np.linspace(0, 1, n), indexing='ij')
    corners = np.arange(n**2, dtype=np.uint32).reshape(n, n)
    a = corners[:-1, :-1]
    faces = np.stack([a, a + n, a + 1, a + 1, a + n, a + n + 1], axis=-1)
    for j, height in enumerate((0.33, 0.66), start=1):
        w = (height + 0.055 * np.sin(5 * u) * np.cos(5 * v)
             + 0.028 * (u > 0.54) + 0.013 * np.sin(21 * u + 14 * v))
        coords = np.stack([u, v, w], axis=-1).reshape(-1, 3) * extent
        values = map_coordinates(amplitude._pv, coords.T / viewer._stride, order=1, mode='nearest')
        # Keep a gap in the second layer to exercise indexed mesh picking at holes.
        cells = faces if j == 1 else faces[(u[:-1, :-1] - 0.32)**2 + (v[:-1, :-1] - 0.36)**2 > 0.015]
        viewer.add_mesh(f'horizon-{j}', coords, cells.reshape(-1, 3), name=f'Horizon {j}',
                        values=values, cmap=amplitude.cmap, clim=amplitude.clim)


def body(viewer, n, extent):
    x, y, z = np.ogrid[0:1:complex(n), 0:1:complex(n), 0:1:complex(n)]
    distance = (((x - 0.59 - 0.06 * np.sin(z * 12)) / 0.24)**2 +
                ((y - 0.44) / 0.24)**2 + ((z - 0.34) / 0.21)**2)
    surface = 1 - distance + 0.17 * np.sin(32 * x) * np.sin(30 * y) * np.sin(30 * z)
    verts, faces, _, _ = marching_cubes(surface, level=0)
    viewer.add_mesh('body', verts * (extent / (n - 1)), faces, name='Geobody',
                    color='yellow')


def wells(viewer, extent):
    z = np.linspace(0.08, 0.94, 128)
    for i in range(2):
        x = 0.30 + i * 0.45 + 0.08 * np.sin(z * 5 + i)
        y = 0.34 + i * 0.32 + 0.16 * z**1.4
        gamma = (65 + 21 * np.sin(z * 30 + i) + 9 * np.cos(z * 91)).astype(np.float32)
        viewer.add_points(f'well-{i + 1}', np.c_[x, y, z] * extent, name=f'Well {i + 1}',
                          values=gamma, cmap='viridis', clim=(35, 95), size=6,
                          attributes={'gamma_api': gamma, 'measured_depth_m': z * 2700})


def read_logs(path):
    """The curves of a plain LAS file (one line per depth, separated by spaces): ``{name: values}``."""
    names, null, section = [], None, ''
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            text = line.strip()
            if text.startswith('~'):
                section = text[1:2].upper()
                if section == 'A':  # the rest is numbers
                    break
            elif text and not text.startswith('#'):
                name, _, rest = text.partition('.')
                if section == 'C':
                    names.append(name.strip())
                elif section == 'W' and name.strip() == 'NULL':
                    null = float(rest.split(':')[0].split()[-1])
        samples = np.loadtxt(f, np.float32, ndmin=2)
    if null is not None:
        samples[samples == np.float32(null)] = np.nan
    return dict(zip(names, samples.T))


def co2_scene(viewer, data):
    """CO₂ seismic with two horizons, a body and a well log."""
    co2 = data / 'co2'
    shape = (192, 192, 240)
    volume = np.memmap(co2 / 'sx.dat', '<f4', 'r', shape=shape)
    viewer.add_volume(volume, name='CO₂ seismic', cmap='Petrel',
                      pos=(0, shape[1] - 1, shape[2] - 1))

    clim = (float(volume.min()), float(volume.max()))
    for name in ('mh21', 'mh22'):
        surface = np.fromfile(co2 / f'{name}.dat', '<f4').reshape(shape[:2])
        surface[~((surface >= 0) & (surface <= shape[2] - 1))] = np.nan  # no pick
        viewer.add_mesh(name, name=name.upper(), **tools.horizon(surface, volume=volume, cmap='Petrel', clim=clim))

    body = np.memmap(co2 / 'lx.dat', '<f4', 'c', shape=shape)
    body[[0, -1], :, :] = 0
    body[:, [0, -1], :] = 0
    body[:, :, [0, -1]] = 0
    vertices, faces, _, _ = marching_cubes(body, level=0.5)
    viewer.add_mesh('co2-body', vertices, faces, name='CO₂ body', color='yellow')

    logs = read_logs(data / 'cb23.las')
    # Measured logs on a made-up well path.
    x = np.linspace(50, 100, len(logs['GR']))
    z = np.sin((x - 50) / 100 * np.pi) * 200
    viewer.add_points('cb23', np.c_[x, x, z], name='CB23 · GR', values=logs['GR'],
                      cmap='Petrel', size=5, attributes=logs)
    viewer.add_points('markers', [[70, 50, 158], [20, 100, 80]],
                      name='Example markers', color='red', size=8)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--size', type=int, default=192, help='synthetic volume edge length')
    parser.add_argument('--mesh-grid', type=int, default=144, help='horizon and geobody sampling grid')
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument('--volume', help='optional real .npy or Zarr input')
    inputs.add_argument('--data', type=Path, help='folder containing co2/ and cb23.las')
    parser.add_argument('--mask', help='optional mask for --volume')
    parser.add_argument('--port', type=int, default=8093)
    args = parser.parse_args()
    if args.mesh_grid < 8 or args.size < 8:
        parser.error('--size and --mesh-grid must be at least 8')
    if args.mask and not args.volume:
        parser.error('--mask requires --volume')
    if args.data:
        viewer = Viewer(port=args.port)
        co2_scene(viewer, args.data)
        viewer.show()
        return
    if args.volume:
        volume = _load(args.volume)
        mask = _load(args.mask) if args.mask else None
    else:
        volume, mask = demo_volume(args.size)
    coords = None if args.volume else [
        dict(name='inline', origin=1000, step=2),
        dict(name='crossline', origin=2000, step=1),
        dict(name='time', unit='ms', origin=0, step=4),
    ]
    extent = np.asarray(volume.shape) - 1
    viewer = Viewer(port=args.port, coordinates=coords)
    # The default turntable looks from +x, -y and above the volume.
    viewer.add_volume(volume, name='Amplitude', cmap='Petrel',
                      pos=(0, volume.shape[1] - 1, volume.shape[2] - 1),
                      clim=None if args.volume else (-2.5, 2.5))
    if mask is not None:
        viewer.add_mask(mask, name='Fault', cmap='jet', alpha=0.55)
    horizons(viewer, args.mesh_grid, extent)
    body(viewer, args.mesh_grid, extent)
    wells(viewer, extent)
    viewer.show()


if __name__ == '__main__':
    main()
