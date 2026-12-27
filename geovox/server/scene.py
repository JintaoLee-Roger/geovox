"""The display of a dataset, kept on the server: the settings of the program (``Viewer.view``), then
the ``update_scene`` patches in the order they came (``Viewer.scene_log``, older ones merged in
``scene_base``). A page opened later starts from both.

``core.fields`` checks a single patch; here is what a patch means for a dataset that has others.
"""

from ..core import fields, region
from . import scene_file

SCENE_LOG_LIMIT = 200  # update_scene patches kept one by one; older ones are merged


def merge_items(key, old, new):
    out = {item[key]: dict(item) for item in old}
    for item in new:
        merged = {**out.get(item[key], {}), **item}
        if key == 'id' and 'layers' in item and 'layers' in out.get(item[key], {}):
            merged['layers'] = merge_items('name', out[item[key]]['layers'], item['layers'])
        out[item[key]] = merged
    return list(out.values())


def merge_patch(a, b):
    """One patch with the effect of applying (normalized) ``a`` then ``b``."""
    out = dict(a)
    for key, value in b.items():
        if key in ('camera', 'interaction', 'axes', 'clip', 'volume') and isinstance(out.get(key), dict):
            out[key] = {**out[key], **value}
        elif key in ('slices', 'objects'):
            out[key] = merge_items('id', out.get(key, []), value)
        elif key == 'layers':
            out[key] = merge_items('name', out.get(key, []), value)
        else:
            out[key] = value
    return out


def kept_patch(viewer):
    """The update_scene patches kept for this dataset, as one."""
    patch = viewer.scene_base[1] if viewer.scene_base else {}
    for _, item in viewer.scene_log:
        patch = merge_patch(patch, item)
    return patch


def keep_patch(viewer, revision, patch):
    """Keep a (normalized) patch for the pages opened later."""
    log = viewer.scene_log
    log.append((revision, patch))
    if len(log) > SCENE_LOG_LIMIT:
        old, viewer.scene_log = log[:SCENE_LOG_LIMIT // 2], log[SCENE_LOG_LIMIT // 2:]
        base = viewer.scene_base[1] if viewer.scene_base else {}
        for _, item in old:
            base = merge_patch(base, item)
        viewer.scene_base = (old[-1][0], base)


def check_log(name, norm, clim, what='layer'):
    """Colors by log(value) need positive values: an error when the clim holds none."""
    if norm == 'log' and clim is not None and clim[1] <= 0:
        raise ValueError(f'{what} {name}: norm log needs a clim with a positive top, not {list(clim)}')


def checked_patch(viewer, patch, missing='error'):
    """``fields.validate`` for a patch of the dataset, and that it fits what is shown already:
    volume rendering has to fit on a graphics card, colors by log(value) need positive values."""
    patch, skipped = fields.validate(viewer, patch, missing=missing)
    colors = {'norm', 'clim'}
    changed = [(what, key, item, item) for what, key in (('layers', 'name'), ('objects', 'id'))
               for item in patch.get(what, ()) if colors & set(item)]
    changed += [('objects', 'id', item, layer) for item in patch.get('objects', ())
                for layer in item.get('layers', ()) if colors & set(layer)]
    if changed:
        now = current_scene(viewer)
        for what, key, item, style in changed:
            before = next(x for x in now[what] if x[key] == item[key])
            if style is not item:
                before = next(x for x in before['layers'] if x['name'] == style['name'])
            after = {**before, **style}
            check_log(style.get('name', item[key]), after.get('norm'), after.get('clim'), 'layer' if 'name' in style else 'object')
    if (patch.get('volume') or {}).get('enabled'):
        clip = {**viewer.view['clip'], **kept_patch(viewer).get('clip', {}), **patch.get('clip', {})}
        region.check_rendering(region.region_box(clip, viewer.shape))
    return patch, skipped


def current_scene(viewer):
    """What a page opened now shows, as one patch: the settings of the program, then the
    update_scene patches kept. A camera distance of None: the page fits the scene into its
    window (around its middle when no center is given)."""
    v, view = viewer, viewer.view
    camera = {k: x for k, x in view['camera'].items() if x is not None or k == 'distance'}
    colorbar = view['colorbar']
    if colorbar == 'auto':  # as SceneState in the page
        colored = next((a.meta['id'] for a in v.geometry.values() if fields.colored(a.meta) and a.meta['visible']), None)
        colorbar = colored if not v.layers else None if v.layers[0].encoding == 'rgba' else v.layers[0].name
    state = dict(
        camera=dict(camera, fov=view['fov'], axis_scales=view['axis_scales']),
        interaction=dict(probe=view['show_probe'], pick=view['show_pick'],
                         light_direction=view['lighting']['fixed_direction'], **{k: view[k] for k in (
            'intersection_lines', 'line_color', 'line_width', 'drag_mode', 'full_res_drag')}),
        axes=view['axes'], clip=view['clip'], **({'volume': view['volume']} if view['volume'] else {}),
        slices=[dict(id=s.id, axis=s.axis, index=s.index, visible=view['slice_visible'][s.axis] and s.visible)
                for s in v.slices],
        layers=[dict(l.meta(), kind='rgba' if l.encoding == 'rgba' else 'mask' if l.overlay else 'volume')
                for l in v.layers],
        objects=[a.meta for a in v.geometry.values()], colorbar=colorbar)
    kept = kept_patch(v)
    here = {'slices': {s.id for s in v.slices}, 'layers': {l.name for l in v.layers}, 'objects': set(v.geometry)}
    for key, names in here.items():
        if key in kept:
            kept = {**kept, key: [i for i in kept[key] if i['name' if key == 'layers' else 'id'] in names]}
    return merge_patch(scene_file.patch_of(state), kept)


# ------------------------------------------- what the patches say of things that are gone
def forget(viewer, rewrite):
    """Apply ``rewrite`` to every kept update_scene patch (a layer or slice was removed)."""
    viewer.scene_log = [(r, p) for r, p in ((r, rewrite(p)) for r, p in viewer.scene_log) if p]
    if viewer.scene_base is not None:
        viewer.scene_base = (viewer.scene_base[0], rewrite(viewer.scene_base[1]))


def forget_layer(patch, name, volume=False):
    """``patch`` without the settings of volume layer ``name`` (removed from the dataset).
    ``volume``: the volume rendering shows this layer, so it is off again."""
    out = dict(patch)
    if 'volume' in out:
        kept = {k: v for k, v in out['volume'].items() if k != 'layer' or v != name}
        if volume or not kept:
            del out['volume']
        else:
            out['volume'] = kept
    if 'layers' in out:
        out['layers'] = [item for item in out['layers'] if item.get('name') != name]
        if not out['layers']:
            del out['layers']
    if out.get('colorbar') == name:
        del out['colorbar']
    return out


def forget_layer_clim(patch, name):
    """``patch`` without the clim of volume layer ``name`` (its value range was replaced)."""
    out = dict(patch)
    if 'layers' in out:
        items = [{k: x for k, x in item.items() if not (item.get('name') == name and k == 'clim')}
                 for item in out['layers']]
        out['layers'] = [item for item in items if set(item) - {'name'}]
        if not out['layers']:
            del out['layers']
    return out


def forget_object(patch, object_id, keep=()):
    """``patch`` without the settings of an object (removed or replaced), except those in ``keep``."""
    out = dict(patch)
    if 'objects' in out:
        items = [{k: x for k, x in item.items() if item['id'] != object_id or k == 'id' or k in keep}
                 for item in out['objects']]
        out['objects'] = [item for item in items if set(item) - {'id'}]
        if not out['objects']:
            del out['objects']
    return out


def forget_slice(patch, slice_id):
    out = dict(patch)
    if 'slices' in out:
        out['slices'] = [item for item in out['slices'] if item.get('id') != slice_id]
        if not out['slices']:
            del out['slices']
    return out
