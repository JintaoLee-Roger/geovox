"""geovox [DIRECTORY] [--port 8090] [--host 127.0.0.1]

Without a volume: open files from the browser, starting in DIRECTORY (default: the current
one).

geovox VOLUME [--mask MASK ...]

VOLUME / MASK:  file.npy  |  raw.dat (.bin, .raw)  |  survey.sgy  |  store.zarr:array_name
                |  survey.slmdb[/layer] (also .szarr, .snpy)
    geovox data.zarr:imp --mask data.zarr:fault
    geovox seis.dat --shape 462 951 651 --order t,x,i

geovox guide

Print the guide for writing applications with geovox (a folder of that name: ./guide).
"""

import argparse
import os
from pathlib import Path

from .app.browse import App, _can_dialog, _is_loopback, _zarr_node
from .readers import seisvol as seisvol_layer
from .core.optional import needs
from .viewer import Viewer
from .readers.sources import Ask, Remembered, open_volume, parse_order


def _load(spec, given=None, like=None):
    """``(data, how)``, see ``sources.open_volume``."""
    store, _, key = spec.partition('.zarr:')
    if key and seisvol_layer.split(spec) is None:
        with needs('.zarr files'):
            import zarr
            return zarr.open_group(store + '.zarr', mode='r')[key], None
    if not os.path.exists(spec) and seisvol_layer.split(spec) is None:
        raise ValueError(f'{spec}: not found')
    full = os.path.abspath(spec)
    try:
        return open_volume(full, given, saved=Remembered().get(full), like=like, ask=False)
    except Ask as ask:
        raise ValueError(f'{spec}: say the shape as it is in the file, slowest dimension first: --shape N N N '
                         f'[--order t,x,i] [--dtype float32] [--offset BYTES] ({ask.form["size"]:,} bytes)') from None


def _name(spec):
    return spec.rstrip('/').replace('\\', '/').split('/')[-1]


def main(argv=None):
    p = argparse.ArgumentParser('geovox', epilog='On a server: run "ssh -L 8090:127.0.0.1:8090 user@server" on your own computer and open '
                                'http://127.0.0.1:8090 there. Writing code or an application with geovox (people and coding '
                                'agents): run "geovox guide" first, it prints how to use the Python and JavaScript APIs.')
    p.add_argument('volume', nargs='?', default='.', metavar='VOLUME | DIRECTORY',
                   help='a volume to show, or the directory to open files from (default: the current one)')
    p.add_argument('--browser', action=argparse.BooleanOptionalAction, default=None,
                   help='open the browser when no volume is given (default: on a local desktop)')
    p.add_argument('--mask', action='append', default=[])
    p.add_argument('--shape', nargs=3, type=int, metavar='N', help='raw files: the shape in the file, slowest dimension first')
    p.add_argument('--order', metavar='i,x,t',
                   help='the dimensions as they are in the file: i inline, x crossline, t time (default: i,x,t)')
    p.add_argument('--dtype', help='raw files: the type (default: float32), with > in front when big-endian')
    p.add_argument('--offset', type=int, help='raw files: bytes before the samples')
    p.add_argument('--compare', action='append', nargs='+', default=[], metavar='DATA',
                   help='additional volume followed by any masks; repeat for each volume')
    p.add_argument('--compare-mask', action='append', default=[], metavar='MASK',
                   help='overlay for the right-hand volume')
    p.add_argument('--grid', nargs=2, type=int, metavar=('ROWS', 'COLS'))
    p.add_argument('--cache-size', type=int, help='number of loaded comparison views to retain')
    p.add_argument('--compare-mode', choices=('grid', 'single', 'swipe'),
                   help='start side by side, one at a time, or two split by a divider to drag')
    p.add_argument('--link', action=argparse.BooleanOptionalAction, default=None,
                   help='start with cameras and slices linked')
    p.add_argument('--initial-index', type=int, help='zero-based starting data set')
    p.add_argument('--cmap', default='gray')
    p.add_argument('--mask-cmap', default='jet')
    p.add_argument('--compression', choices=('auto', 'none'), default='auto',
                   help='binary frame compression, independent of sample encoding')
    p.add_argument('--encoding', choices=('auto', 'u8', 'u16', 'label', 'f2', 'f4'), default='auto',
                   help='base volume sample encoding')
    for axis in 'xyz':
        p.add_argument(f'--{axis}-slices', nargs='+', type=int, metavar='INDEX')
        p.add_argument(f'--{axis}-range', nargs=2, type=int, metavar=('START', 'STOP'),
                       help='open on this part (a clip box), STOP excluded: only it is read until the clip changes')
    p.add_argument('--host', default='127.0.0.1')
    p.add_argument('--base-path', default='', help='mount the viewer under a prefix such as /viewer')
    p.add_argument('--embed-origin', action='append', default=[], help='allow JS control from this host origin')
    p.add_argument('--allow-scripts', action='store_true',
                   help='whoever has the control token may send scripts that run in the page (custom objects)')
    p.add_argument('--port', type=int, default=8090)
    p.add_argument('--controls', action=argparse.BooleanOptionalAction, default=True,
                   help='--no-controls hides Settings, e.g. to show a scene to others')
    p.add_argument('--axes', choices=('coordinate', 'index'), nargs='?', const='coordinate',
                   help='show axes; numbers as data coordinates (default) or sample indices')
    p.add_argument('--preview', action=argparse.BooleanOptionalAction, default=True,
                   help='--no-preview reads only the slices looked at; they show zeros until they are read')
    p.add_argument('--volume-rendering', action='store_true', help='also show the volume as a translucent cloud')
    a = p.parse_args(argv)
    if a.volume == 'guide':
        from . import guide
        return guide()
    if a.compare_mask and len(a.compare) != 1:
        p.error('--compare-mask requires exactly one --compare; for multiple volumes list masks after each volume')
    if not a.compare and any(value is not None for value in (
        a.grid, a.cache_size, a.compare_mode, a.link, a.initial_index,
    )):
        p.error('comparison options require --compare')
    positions = {axis: getattr(a, axis + '_slices') for axis in 'xyz'
                 if getattr(a, axis + '_slices') is not None}
    clip = {axis: [getattr(a, axis + '_range')[0], getattr(a, axis + '_range')[1] - 1] for axis in 'xyz'
            if getattr(a, axis + '_range') is not None}

    if os.path.isdir(a.volume) and seisvol_layer.split(a.volume) is None and _zarr_node(Path(a.volume)) != 'array':
        if a.mask or a.compare or positions or clip or a.encoding != 'auto' or a.shape or a.order or a.dtype or a.offset:
            p.error('masks, comparison, slices, ranges, shape, order and encoding need a VOLUME')
        app = App(a.volume, a.host, a.port, cmap=a.cmap, mask_cmap=a.mask_cmap, compression=a.compression,
                  embed_origins=a.embed_origin, base_path=a.base_path, allow_scripts=a.allow_scripts,
                  open_browser=_can_dialog(a.host) if a.browser is None else a.browser,
                  view_options=dict(axes=dict(labels=a.axes) if a.axes else False, controls=a.controls,
                                    volume_rendering=a.volume_rendering, preview=a.preview))
        if not _is_loopback(a.host):
            print(f'warning: everyone who can reach {a.host}:{a.port} can read the volumes in {app.root}')
        try:
            app.show()
        except OSError as exc:
            p.exit(1, f'geovox: cannot serve on {a.host}:{a.port}: {exc.strerror or exc}; try another --port\n')
        return

    def make_view(volume, masks):
        data, how = _load(volume, {k: v for k, v in given.items() if v is not None})
        v = Viewer(coordinates=getattr(data, 'coordinates', None), host=a.host, port=a.port, compression=a.compression,
                   embed_origins=a.embed_origin, base_path=a.base_path, allow_scripts=a.allow_scripts,
                   axes=dict(labels=a.axes) if a.axes else False, clip=clip or None, controls=a.controls,
                   volume_rendering=a.volume_rendering, preview=a.preview)
        v.add_volume(data, name=getattr(data, 'title', None) or _name(volume), cmap=a.cmap, encoding=a.encoding, pos=positions)
        v.layers[0].title_amplitude()
        base = how or dict(shape=list(v.shape), order='ixt')
        for mask in masks:
            data, _ = _load(mask, like=dict(shape=base['shape'], order=base['order'], volume=v.shape))
            if hasattr(data, 'on_grid'):
                data = data.on_grid(v.shape)
            v.add_mask(data, name=getattr(data, 'title', None) or _name(mask), cmap=a.mask_cmap)
        return v

    try:
        given = dict(shape=a.shape, order=a.order and parse_order(a.order), dtype=a.dtype, offset=a.offset)
        viewer = make_view(a.volume, a.mask)
        others = [make_view(volume, [*masks, *a.compare_mask]) for volume, *masks in a.compare]
    except (ValueError, TypeError, OSError) as exc:
        p.exit(1, f'geovox: {exc}\n')
    if a.compare:
        viewer.compare_with(*others, grid=a.grid, cache_size=a.cache_size, mode=a.compare_mode,
                            linked=a.link, initial_index=a.initial_index)
    viewer.show()


if __name__ == '__main__':
    main()
