"""A scene as a JSON file: ``Viewer.save_scene`` / ``load_scene``.

It holds the display (what ``update_scene`` can set) and the points and lines, not the volumes
and meshes: those come from the program that builds the scene, and the file is loaded over it.
"""

import numpy as np

from .. import colormaps
from ..core import fields

FORMAT = 'geovox-scene'
MAX_VERTICES = 100_000  # larger point sets are data, not annotations
STYLE = dict(points=('size', 'size_by', 'edl'), lines=('width',))
COLORS = ('cmap', 'clim', 'norm', 'color_by', 'filter')


def _numbers(array, digits=9):
    """float32 values with the digits they have; None for NaN (JSON has none)."""
    if array.ndim > 1:
        return [_numbers(row, digits) for row in array]
    return [float(f'{x:.{digits}g}') if np.isfinite(x) else None for x in array.tolist()]


def _dump_object(asset, origin):
    meta, payload, parts = asset.meta, asset.payload, asset.parts()
    kind, n = meta['kind'], meta['count']
    part = lambda name, dtype: np.frombuffer(payload[slice(*parts[name])], dtype)
    positions = _numbers(asset.positions() + (0 if origin is None else origin), 9 if origin is None else 13)
    out = {k: meta[k] for k in ('id', 'name', 'kind', 'color', 'opacity', 'units', 'visible', 'clip', *STYLE[kind])}
    if kind == 'lines':
        segments = part('segments', '<u4').reshape(-1, 2)
        cuts = [*segments[np.r_[True, segments[1:, 0] != segments[:-1, 1]], 0].tolist(), n]
        joined = np.delete(np.arange(n), np.array(cuts[1:]) - 1)
        if np.array_equal(segments, np.stack([joined, joined + 1], -1)):  # polylines: one list of vertices each
            positions = [positions[a:b] for a, b in zip(cuts, cuts[1:])]
        else:
            out['segments'] = segments.tolist()
    out['positions'] = positions
    per = 'segment_' if meta.get('per_segment') else ''
    if meta['values']:
        out[per + 'values'] = _numbers(part('values', '<f4'))
    if meta['channels']:
        out[per + 'colors'] = part('colors', 'u1').reshape(-1, meta['channels']).tolist()
    if meta['values'] or meta['attributes']:
        out.update({k: meta[k] for k in COLORS})
    if meta['attributes']:
        out['attributes'] = {k: _numbers(part('attribute:' + k, '<f4')) for k in meta['attributes']}
    if meta.get('labels'):
        out.update(labels=meta['labels'], show_labels=meta['show_labels'])
    return out


def load_object(item):
    """``(id, positions, kind, name, style)`` of a saved object, as ``Dataset._set_scene`` takes them."""
    style = dict(item)
    object_id, kind, name, positions = (style.pop(k) for k in ('id', 'kind', 'name', 'positions'))
    array = lambda values: np.array(values, dtype=np.float32)  # None -> NaN
    if kind == 'points' or 'segments' in style:
        positions = np.array(positions, dtype=np.float64)
    else:
        positions = [np.array(line, dtype=np.float64) for line in positions]
    for key in ('values', 'segment_values'):
        if key in style:
            style[key] = array(style[key])
    for key in ('colors', 'segment_colors'):
        if key in style:
            style[key] = np.array(style[key], dtype=np.float32) / 255  # stored as 0 to 255
    if 'attributes' in style:
        style['attributes'] = {k: array(v) for k, v in style['attributes'].items()}
    return object_id, positions, kind, name, style


def _axes(viewer):
    """[origin, step] of each axis for the positions given to the viewer."""
    shift = (0, 0, 0) if viewer._origin is None else viewer._origin
    return [[c['origin'] - float(s) * c['step'], c['step']] for c, s in zip(viewer.coordinates, shift)]


def dump(viewer, patch):
    """The file's content; ``left_out`` names what of the scene is not in it."""
    objects, left_out = [], []
    for asset in viewer.geometry.values():
        if asset.meta['kind'] in ('points', 'lines') and asset.meta['count'] <= MAX_VERTICES:
            objects.append(_dump_object(asset, viewer._origin))
        else:
            left_out.append(f'object {asset.meta["id"]!r}')
    left_out += [f'written slice {"xyz"[a]} {i} of {name!r}' for name, a, i in viewer.overrides]
    return dict(format=FORMAT, version=1, dataset=dict(
        name=viewer.name, shape=list(viewer.shape), axes=_axes(viewer), layers=[l.name for l in viewer.layers],
        origin=None if viewer._origin is None else viewer._origin.tolist()),
                scene=patch, objects=objects), left_out


def _move(patch, shift):
    """Without a volume, positions count from the box around the objects, which another set of
    objects changes: express those of the patch in the box of this viewer."""
    camera, clip = patch.get('camera', {}), patch.get('clip', {})
    for node, key in ((camera, 'center'), (clip, 'point')):
        if node.get(key) is not None:
            node[key] = [p + s for p, s in zip(node[key], shift)]
    for key, s in zip('xyz', shift):
        if clip.get(key) is not None:
            clip[key] = [None if side is None else side + s for side in clip[key]]


def check(viewer, doc):
    """``(scene patch, slices to add, objects to add, skipped)`` for a viewer that has its data."""
    if not isinstance(doc, dict) or doc.get('format') != FORMAT or doc.get('version') != 1:
        raise ValueError('not a geovox scene file')
    shape, origin = doc['dataset']['shape'], doc['dataset']['origin']
    if (origin is None) != (viewer._origin is None):
        raise ValueError('the scene was saved ' + ('with a volume, this viewer has none' if origin is None
                                                   else 'without a volume, this viewer has one'))
    if origin is None and list(viewer.shape) != shape:
        raise ValueError(f'the scene was saved for data of shape {shape}, this dataset has {list(viewer.shape)}')
    saved, here = doc['dataset'].get('axes'), _axes(viewer)
    if saved is not None and not all(  # to a hundredth of a sample, over the whole axis
            abs(o1 - o2) <= 0.01 * abs(s2) and abs(s1 - s2) * max(n, 1) <= 0.01 * abs(s2)
            for (o1, s1), (o2, s2), n in zip(saved, here, viewer.shape)):
        raise ValueError('the scene was saved for data with other coordinates: (origin, step) of x, y, z are '
                         f'{saved} in the file and {here} here, so its positions would lie elsewhere')
    skipped = []

    def known_colormaps(node, where):
        if isinstance(node, list):
            return [known_colormaps(item, where) for item in node]
        if not isinstance(node, dict):
            return node
        where = node.get('name') or node.get('id') or where
        out = {k: known_colormaps(v, where) for k, v in node.items() if k != 'cmap'}
        if 'cmap' in node:
            try:
                colormaps.lut(node['cmap'])
                out['cmap'] = node['cmap']
            except (KeyError, ValueError):  # e.g. one made by a program that did not run here
                skipped.append(f'colormap {node["cmap"]!r} of {where!r}')
        return out

    patch = known_colormaps(doc['scene'], None)
    if origin is not None:
        _move(patch, np.subtract(origin, viewer._origin).tolist())
    slices = [s for s in patch.get('slices', ()) if all(s['id'] != have.id for have in viewer.slices)]
    # objects the program has made itself are kept as they are; the patch styles them
    objects = [known_colormaps(o, None) for o in doc['objects'] if o['id'] not in viewer.geometry]
    return patch, slices, objects, skipped


def patch_of(state, keep_title=False):
    """The part of a page's ``get_state()`` that ``update_scene`` can set again."""
    def keep(node, specs, meta):
        out = {}
        for key, value in node.items():
            spec = specs.get(key)
            if (spec is None or spec.get('readonly') or spec.get('page_only') or key == 'coordinate'
                    or not fields.applies(spec, meta)):
                continue
            if value is None and not spec.get('nullable') and None not in spec.get('values', ()):
                continue
            if spec['type'] == 'object':
                value = keep(value, spec['fields'], meta)
            elif spec['type'] == 'list':
                value = [keep(item, spec['items'], {**meta, **item}) for item in value]
            elif spec['type'] == 'colormap' and not isinstance(value, str):
                continue  # one per axis: set by the program
            out[key] = value
        return out

    patch = keep(state, fields.PATCH, {})
    for item, meta in zip(patch.get('objects', ()), state['objects']):
        if meta.get('texture'):
            item['interp'] = meta['texture'].get('interp', 'nearest')
    if not keep_title:
        patch.pop('title', None)
    if not patch.get('layers'):
        patch.pop('volume', None)
    for item, layer in zip(patch.get('layers', ()), state.get('layers', ())):
        if layer['kind'] == 'rgba':  # stored colors
            for key in ('cmap', 'clim', 'excpt', 'norm', 'contours'):
                item.pop(key, None)
    return patch
