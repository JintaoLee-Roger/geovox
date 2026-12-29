"""The fields of a view state and of an ``update_scene`` patch: one definition for every side.

The same definition checks patches on the server (``validate``), is sent to the browser
pages (their field checks read it), describes the MCP tool parameters and is what
``capabilities()`` returns. A patch has the shape of the state and holds only what changes.

Checks run in three steps; the result is a normalized patch that can be applied and logged:

1. fields: known names, types, ranges, read-only fields refused;
2. targets: the slices, layers, objects and colorbar named exist in the dataset
   (``missing='skip'`` leaves out the ones that do not and lists them);
3. meaning: slice indices inside the volume, options the object kind supports, known
   colormaps; slices are named by id, colors written as hex.
"""

import copy
import math

from matplotlib.colors import to_hex

from .. import colormaps
from .region import nearest

BOOL = dict(type='boolean')
UNIT = dict(type='number', min=0, max=1)
CLIM = dict(type='range', doc='[min, max] with min <= max')
CMAP = dict(type='colormap', doc='see capabilities()["colormaps"]')
LOG_DOC = ('"log": colors by log(value), for values over decades (resistivity, permeability); a clim from 0 or '
           'below starts at 1/1000 of its top')
NORM = dict(type='enum', values=['linear', 'log'], doc=LOG_DOC)
# lines where a value is offset, offset + interval, offset + 2 interval, ...
CONTOUR = dict(
    interval=dict(type='number', gt=0, required=True, doc='between two lines'),
    offset=dict(type='number', default=0.0, doc='a value that has a line'),
    width=dict(type='number', gt=0, max=20, default=1.0, doc='pixels'),
    color=dict(type='color', default='#000000'),
)
MAX_CONTOURS, MAX_FILTERS = 4, 4  # per object or layer, as the page's shaders have them


def readonly(type_, doc=''):
    return dict(type=type_, readonly=True, doc=doc)


CAMERA = dict(
    center=dict(type='vector', length=3, doc='[x, y, z] the camera looks at, in sample indices'),
    azimuth=dict(type='number', doc='degrees'),
    elevation=dict(type='number', min=-90, max=90, doc='degrees'),
    distance=dict(type='number', min=1e-3, max=1e12, nullable=True,
                  doc='from the center, in rendered units; null: so that the scene fits into the window '
                      '(around the middle of it, unless a center is given too)'),
    fov=dict(type='number', min=1, max=179, doc='vertical field of view, degrees'),
    axis_scales=dict(type='vector', length=3, nonzero=True, doc='display stretch of x, y, z'),
)

INTERACTION = dict(
    intersection_lines=BOOL,
    line_color=dict(type='color', doc='a color name or #rrggbb'),
    line_width=dict(type='number', gt=0, doc='pixels'),
    drag_mode=dict(type='boolean', doc='a plain left drag moves the slice under the pointer (else Ctrl, ⌘ on a Mac, + drag)'),
    full_res_drag=dict(type='boolean', doc='wait for full-resolution slices while dragging'),
    probe=dict(type='boolean', doc='hover probe readout'),
    pick=dict(type='boolean', doc='readout of the last click, bottom left, while probe is off (picking itself stays on)'),
    edl_strength=dict(type='number', min=0, max=100, doc='eye-dome lighting strength (default 1)'),
    light_direction=dict(type='vector', length=3, nonzero_any=True, doc='where the light of meshes with dynamic_light '
                         'false comes from: x, y, z with z up, e.g. [-1, 0, 0.5] low from small x'),
)

AXES = dict(
    visible=dict(type='boolean', doc='show the axes, with the parts below that are on'),
    labels=dict(type='enum', values=['coordinate', 'index'],
                doc='numbers of ticks and slice badges: data coordinates or sample indices'),
    ticks=dict(type='boolean', doc='ticks and numbers on three outer edges of the volume box'),
    titles=dict(type='boolean', doc='axis names beside the ticks'),
    badges=dict(type='boolean', doc='a position label on each visible slice (off by default)'),
    outlines=dict(type='boolean', doc='slice borders in the axis colors (off by default)'),
    frame=dict(type='boolean', doc='the volume bounding box'),
    grid=dict(type='boolean', doc='grid lines on the back faces of the box, at the ticks'),
    gizmo=dict(type='boolean', doc='orientation widget, bottom left; click an axis to look along it'),
    north=dict(type='number', nullable=True, min=-360, max=360,
               doc='a north arrow beside the orientation widget: north points this many degrees from the x '
                   'axis toward the y axis (in samples, e.g. 90: along +y); null (default): none'),
    font_size=dict(type='number', min=6, max=48, doc='size of all text in the view, in CSS pixels (default 12): axes, '
                                                      'labels of objects and the colorbar, also with the axes hidden'),
    decimals=dict(type='integer', min=0, max=6, doc='decimals of coordinates at least (default 0: as many '
                                                    'as needed); sample numbers have none'),
)

SLICE = dict(
    id=dict(type='string', key=True, doc='slice id from the state, e.g. "slice-2"'),
    axis=dict(type='axis', key=True, doc='names the first slice of that axis when no id is given'),
    index=dict(type='integer', doc='sample index'),
    coordinate=dict(type='number', doc='data coordinate, instead of index'),
    visible=BOOL,
    quality=readonly('string', '"requested" when the slice is shown at the resolution asked for'),
    factor=readonly('integer', 'decimation of the slice shown'),
)

LAYER = dict(
    name=dict(type='string', key=True, doc='volume layers are named; names are unique'),
    visible=BOOL, alpha=UNIT, cmap=CMAP, clim=CLIM,
    interp=dict(type='enum', values=['nearest', 'linear']),
    excpt=dict(type='enum', values=[None, 'min'], doc='"min": values <= clim min are transparent'),
    norm=NORM,
    contours=dict(type='list', items=CONTOUR, max=MAX_CONTOURS, doc='contour lines of the layer\'s values on its '
                  'slices, e.g. [{"interval": 100}]; []: none'),
    blend=dict(type='enum', values=['over', 'add'], doc='how the layer goes onto those below it: "over" (default) or '
               '"add", its colors added: three layers on black-to-red, -green and -blue colormaps make an RGB blend'),
    kind=readonly('string', 'volume, mask or rgba'),
    range=readonly('range', 'value range of the layer'),
    encoding=readonly('string'),
    classes=readonly('any', '[[value, name], ...] of the classes the colorbar shows, or null'),
)

MESH_LAYER = dict(
    name=dict(type='string', key=True),
    visible=BOOL, alpha=UNIT, cmap=CMAP, clim=CLIM, norm=NORM,
)

OBJECT = dict(
    id=dict(type='string', key=True),
    visible=dict(type='boolean', doc='a visible object is loaded if needed'),
    unload=dict(type='boolean', doc='release the loaded object (hides it)'),
    opacity=dict(UNIT, only='styled'),
    size=dict(type='number', gt=0, only='points', doc='point size (in units)'),
    width=dict(type='number', gt=0, only='lines', doc='line width (in units)'),
    units=dict(type='enum', values=['pixels', 'samples'], only='marks',
               doc='size / width in screen pixels (fixed on screen) or in samples of the first '
                   'axis (scale with the view, e.g. to compare a well with a section up close)'),
    size_by=dict(type='string', nullable=True, only='points',
                 doc='an attribute of the points that scales their size: a point is size * value / '
                     'the largest value (no value or <= 0: not drawn); null: all of one size'),
    edl=dict(type='boolean', only='points',
             doc='eye-dome lighting: shade the points by depth differences to their neighbors on '
                 'screen, to see the shape of a point cloud (opaque points)'),
    show_labels=dict(type='boolean', only='labeled',
                     doc='draw the labels given with the points / lines (at each point, or the '
                         'first vertex of each line)'),
    color=dict(type='vector', length=3, min=0, max=1, only='plain', doc='[r, g, b] in [0, 1]'),
    cmap=dict(CMAP, only='values'),
    clim=dict(CLIM, only='values'),
    norm=dict(NORM, only='values'),
    color_by=dict(type='string', nullable=True, only='attributes',
                  doc='an attribute that gives the colors, through cmap and clim; clim becomes its range unless '
                      'given too; null: the values, colors or color of the object'),
    filter=dict(type='ranges', nullable=True, max=MAX_FILTERS, only='values',
                doc='what is drawn: a range [min, max], null on a side for no limit, for each attribute named, or '
                    '"values" (the object\'s own); all have to be met, e.g. {"confidence": [0.7, null]}; null: everything'),
    contours=dict(type='list', items=dict(source=dict(type='string', default='z', doc='"x", "y" or "z" (data coordinates), '
                                                      '"values" or an attribute, one per vertex'), **CONTOUR),
                  max=MAX_CONTOURS, only='mesh', doc='contour lines on a surface, whatever its colors, e.g. '
                  '[{"source": "z", "interval": 50}]; []: none'),
    clip=dict(type='boolean', doc='false: the clip box and plane do not cut this object (default true)'),
    lighting=dict(type='boolean', only='mesh'),
    flat_shading=dict(type='boolean', only='mesh', doc='light every triangle evenly, not smoothly across their edges'),
    wireframe=dict(type='boolean', only='mesh', doc='draw only the triangle edges'),
    edges=dict(type='boolean', only='mesh', doc='triangle edges over the faces (show_edges)'),
    edge_color=dict(type='vector', length=3, min=0, max=1, only='mesh', doc='[r, g, b] of the edges'),
    interp=dict(type='enum', values=['nearest', 'linear'], only='texture',
                doc='texture sampling: nearest keeps cells sharp'),
    dynamic_light=dict(type='boolean', only='mesh', doc='light follows the camera'),
    layers=dict(type='list', items=MESH_LAYER, only='mesh', doc='mesh value layers, by name'),
    labels=readonly('integer', 'number of labels'),
    **{k: readonly('any') for k in ('kind', 'name', 'count', 'triangles', 'per_face', 'per_segment', 'values', 'channels', 'loaded',
                                    'loading', 'error', 'nbytes', 'version', 'bounds')},
)

CLIP = dict(
    enabled=dict(type='boolean', doc='clip the scene: only what is inside the box and the plane is drawn'),
    x=dict(type='range', nullable=True, open=True, doc='[min, max] sample indices kept along x, null on a side: no limit there; null: no limit'),
    y=dict(type='range', nullable=True, open=True, doc='along y'),
    z=dict(type='range', nullable=True, open=True, doc='along z'),
    plane=dict(type='boolean', doc='also clip by a plane (point, normal)'),
    point=dict(type='vector', length=3, nullable=True, doc='a point of the plane, sample indices; null: the center'),
    normal=dict(type='vector', length=3, nonzero_any=True, doc='the side kept: where the normal points'),
    slices=dict(type='boolean', doc='clip the slices too (default true); objects are clipped unless their own clip is false'),
)

VOLUME = dict(
    enabled=dict(type='boolean', doc='volume rendering: the layer drawn as a translucent cloud, ray marched, from '
                 'every sample of the volume or of the clip box; an error when they do not fit on the graphics card'),
    layer=dict(type='string', nullable=True, doc='the volume layer rendered (its cmap and clim); null: the base'),
    mode=dict(type='enum', values=['blend', 'mip', 'iso'], doc='"blend" (default): a translucent cloud; "mip": the '
              'largest value along each ray (maximum intensity projection), its opacity by the ramp; "iso": an '
              'opaque lit surface where the ramp starts (opacity[0]), e.g. salt or a fault probability'),
    opacity=dict(type='range', min=0, max=1, doc='[t0, t1]: opacity ramps up from t0 to t1 of the clim range '
                 '(0 = clim min, 1 = clim max), e.g. [0.7, 1] shows only high values'),
    symmetric=dict(type='boolean', nullable=True, doc='ramp on |value| around the middle of clim (seismic amplitude); '
                   'null (default): on when clim is about centered on zero'),
    invert=dict(type='boolean', doc='low values opaque instead of high'),
    density=dict(type='number', gt=0, max=100, doc='opacity per sample at the top of the ramp (default 0.1)'),
    steps=dict(type='number', min=0.25, max=8, doc='steps per sample along a ray (quality, default 1)'),
)

PATCH = dict(
    title=dict(type='string', doc='browser tab title'),
    camera=dict(type='object', fields=CAMERA),
    interaction=dict(type='object', fields=INTERACTION),
    axes=dict(type='object', fields=AXES),
    clip=dict(type='object', fields=CLIP),
    volume=dict(type='object', fields=VOLUME),
    slices=dict(type='list', items=SLICE),
    layers=dict(type='list', items=LAYER),
    objects=dict(type='list', items=OBJECT),
    colorbar=dict(type='string', nullable=True,
                  doc='a volume layer name or a value-colored object id; null or "none": no colorbar'),
    linked=dict(type='boolean', page_only=True,
                doc='comparison page: link cameras and slices (one page only)'),
    revision=readonly('integer', 'counts the changes of this page'),
    info=readonly('object', 'view_id, pane, shape, axes, server revision'),
    selection=readonly('object', 'the last pick'),
    pending=readonly('object', 'what is still loading'),
)

SECTIONS = ('camera', 'interaction', 'axes', 'clip', 'volume', 'slices', 'layers', 'objects', 'colorbar', 'title', 'linked')


def capabilities(section=None, *, max_volume_layers):
    """What this version supports: the patch fields (type, range, read-only) and limits."""
    out = dict(
        patch=copy.deepcopy(PATCH),
        limits=dict(max_volume_layers=max_volume_layers, object_kinds=['points', 'lines', 'mesh', 'custom'],
                    layer_kinds=['volume', 'mask', 'rgba']),
        colormaps=dict(bundled=colormaps.names(), also='every matplotlib name, e.g. gray, seismic, jet, viridis'),
        notes=['give only what changes; the state from get_state has the same shape',
               'volume layers are referenced by name, objects by id, slices by id (or axis)',
               'read-only fields are refused; unknown names fail unless missing="skip"'],
    )
    if section is None:
        return out
    if section not in PATCH:
        raise ValueError(f'unknown section {section!r}; use one of {", ".join(SECTIONS)}')
    return {section: out['patch'][section], 'limits': out['limits']}


# ------------------------------------------------------------- step 1: fields
def _finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _expected(spec):
    t = spec['type']
    if t == 'number':
        lo, hi, gt = spec.get('min'), spec.get('max'), spec.get('gt')
        if lo is not None and hi is not None:
            return f'a number in [{lo:g}, {hi:g}]'
        return f'a number > {gt:g}' if gt is not None else 'a number'
    return dict(
        boolean='true or false', integer='an integer', string='a string',
        color='a color such as "#ff8800" or "red"', axis='0, 1, 2 or "x", "y", "z"',
        ranges='a range [min, max] per name, null on a side for no limit',
        colormap='a colormap (name, list of colors or (n, 3|4) array)', range='[min, max] with min <= max' + (', null on a side for no limit' if spec.get('open') else ''),
        enum=' or '.join(map(repr, spec.get('values', []))),
        vector=f"{spec.get('length', 3)} numbers" + (' in [0, 1]' if spec.get('max') == 1 else '')
        + (', none zero' if spec.get('nonzero') else '') + (', not all zero' if spec.get('nonzero_any') else ''),
    ).get(t, t)


def _scalar(where, spec, value):
    """A checked (and normalized) scalar value, else ValueError."""
    t, ok = spec['type'], True
    if value is None and spec.get('nullable'):
        return None
    if t == 'boolean':
        ok = isinstance(value, bool)
    elif t == 'number':
        ok = _finite(value) and (spec.get('min') is None or value >= spec['min']) \
            and (spec.get('max') is None or value <= spec['max']) \
            and (spec.get('gt') is None or value > spec['gt'])
    elif t == 'integer':
        ok = _finite(value) and float(value).is_integer() \
            and spec.get('min', value) <= value <= spec.get('max', value)
        value = int(value) if ok else value
    elif t == 'string':
        ok = isinstance(value, str) and bool(value)
    elif t == 'colormap':  # a name, or any colormap (array, Colormap, colors): registered by name
        if not isinstance(value, str):
            try:
                value = colormaps.register(value)
            except (ValueError, TypeError):
                ok = False
        ok = ok and isinstance(value, str) and bool(value)
    elif t == 'color':
        try:
            value = to_hex(value)
        except (ValueError, TypeError):
            ok = False
    elif t == 'axis':
        if isinstance(value, str) and value.lower() in ('x', 'y', 'z'):
            value = 'xyz'.index(value.lower())
        ok = value in (0, 1, 2) and not isinstance(value, bool)
    elif t == 'enum':
        ok = value in spec['values']
    elif t == 'range':
        given = [v for v in value if v is not None or not spec.get('open')] if isinstance(value, (list, tuple)) else []
        ok = isinstance(value, (list, tuple)) and len(value) == 2 and all(map(_finite, given)) \
            and (len(given) < 2 or value[0] <= value[1]) \
            and (spec.get('min') is None or value[0] >= spec['min']) \
            and (spec.get('max') is None or value[1] <= spec['max'])
        value = [None if v is None else float(v) for v in value] if ok else value
    elif t == 'ranges':
        ok = isinstance(value, dict) and len(value) <= spec['max'] and all(isinstance(k, str) for k in value)
        if ok:
            one = dict(type='range', open=True)
            value = {k: _scalar(f'{where}[{k!r}]', one, v) for k, v in value.items()} or None
    elif t == 'vector':
        ok = isinstance(value, (list, tuple)) and len(value) == spec.get('length', 3) \
            and all(map(_finite, value)) \
            and (not spec.get('nonzero') or all(value)) \
            and (not spec.get('nonzero_any') or any(value)) \
            and (spec.get('min') is None or all(v >= spec['min'] for v in value)) \
            and (spec.get('max') is None or all(v <= spec['max'] for v in value))
        value = [float(v) for v in value] if ok else value
    if not ok:
        raise ValueError(f'invalid {where}: expected {_expected(spec)}, got {value!r}')
    return value


def _fields(where, specs, obj, page):
    if not isinstance(obj, dict):
        raise ValueError(f'{where} must be an object')
    out = {}
    for key, value in obj.items():
        name = key if where == 'patch' else f'{where}.{key}'
        spec = specs.get(key)
        if spec is None or (spec.get('page_only') and not page):
            allowed = [k for k, s in specs.items() if not s.get('readonly') and (page or not s.get('page_only'))]
            raise ValueError(f'unknown field {name}; allowed: {", ".join(allowed)}')
        if spec.get('readonly'):
            raise ValueError(f'{name} is read-only')
        if spec['type'] == 'object':
            out[key] = _fields(name, spec['fields'], value, page)
        elif spec['type'] == 'list':
            if not isinstance(value, list):
                raise ValueError(f'{name} must be a list')
            if len(value) > spec.get('max', len(value)):
                raise ValueError(f'{name}: at most {spec["max"]}, got {len(value)}')
            out[key] = [_fields(f'{key}[{i}]', spec['items'], item, page) for i, item in enumerate(value)]
        else:
            out[key] = _scalar(name, spec, value)
    for key, spec in specs.items():
        if spec.get('required') and key not in out:
            raise ValueError(f'{where} needs {key}: {_expected(spec)}')
        if 'default' in spec:
            out.setdefault(key, spec['default'])
    return out


def check_object(where, specs, obj):
    """An object of plain fields (such as ``AXES``), checked and normalized."""
    return _fields(where, specs, obj, page=False)


# ------------------------------------------------- steps 2 and 3: targets, meaning
def _slice_list(v):
    return ', '.join(f'{s.id} (axis {"xyz"[s.axis]})' for s in v.slices) or 'none'


def _cmap(where, name):
    try:
        colormaps.lut(name)
    except (KeyError, ValueError):
        raise ValueError(f'invalid {where}: unknown colormap {name!r}; '
                         f'known: {", ".join(colormaps.names())} and every matplotlib name') from None


def applies(spec, meta):
    """Whether an object of this kind has the field."""
    need = spec.get('only')
    if need is None:
        return True
    kind = meta.get('kind')
    if kind == 'custom':  # its script decides how it looks
        return False
    return dict(styled=True, points=kind == 'points', lines=kind == 'lines', mesh=kind == 'mesh',
                marks=kind in ('points', 'lines'), labeled=bool(meta.get('labels')),
                texture=bool(meta.get('texture')),
                values=bool(meta.get('values') or meta.get('attributes')), attributes=bool(meta.get('attributes')),
                plain=not meta.get('values') and not meta.get('channels'))[need]


def colored(meta):
    """Whether an object is colored by values now: it has a clim and can have the colorbar."""
    return bool(meta.get('values') or meta.get('color_by'))


def kept_style(old, new, explicit):
    """What an object that replaces another keeps of the style set meanwhile (``update_scene``, a page's
    panel): the names of its fields. Not kept is what was given with the new one (``explicit``) and what
    names data of the old one; ``clim`` and ``norm`` only while the colors come from the same values."""
    keep = {'name', 'visible', 'opacity', 'clip'}
    if old['kind'] == new['kind']:
        keep |= {'size', 'width', 'units', 'edl', 'lighting', 'flat_shading', 'dynamic_light', 'wireframe',
                 'edges', 'edge_color', 'show_labels', 'color', 'cmap', 'norm', 'clim'}
    fits = lambda key: all(applies(OBJECT[key], meta) for meta in (old, new))
    return sorted(key for key in keep if key not in explicit and (key == 'name' or fits(key))
                  and (key not in ('clim', 'norm') or colored(old) == colored(new) and old.get('color_by') == new.get('color_by')))


def check_style(where, item, meta):
    """Style of an object, its fields checked already: what it names has to exist. ``color_by``
    without a clim gets that of the attribute, here and in the page."""
    attributes = meta.get('attributes') or []
    for key in ('size_by', 'color_by'):
        if item.get(key) is not None and item[key] not in attributes:
            raise ValueError(f'{where}.{key} must name one of its attributes ({", ".join(attributes) or "none"}), '
                             f'got {item[key]!r}')
    if item.get('color_by') is not None and meta.get('texture'):
        raise ValueError(f'{where} has the colors of its texture: no color_by')
    own = ['values'] if meta.get('values') and not meta.get('texture') else []
    for name in item.get('filter') or ():
        if name not in own + attributes:
            raise ValueError(f'{where}.filter names {name!r}; it can name {", ".join(own + attributes) or "nothing"}')
    smooth = ['x', 'y', 'z'] + attributes + ([] if meta.get('per_face') else own)
    for line in item.get('contours') or ():
        if line['source'] not in smooth:
            raise ValueError(f'{where}.contours: source {line["source"]!r} must be one of {", ".join(smooth)}'
                             + (' (values per triangle have no contours)' if line['source'] == 'values' and own else ''))
    if 'color_by' in item and 'clim' not in item:
        found = meta['range'] if item['color_by'] is None else meta['ranges'][item['color_by']]
        if found is not None:
            item['clim'] = list(found)


def _only(where, spec, meta):
    if not applies(spec, meta):
        raise ValueError(f'{where} is not supported by this {meta.get("kind")}'
                         + (' (colored by values)' if meta.get('values') else '')
                         + (' (it has no attributes)' if spec.get('only') == 'attributes' else ''))


def _can_color(meta):
    """Whether an object can have the colorbar: colored by values, or by an attribute at will."""
    return bool(meta.get('values') or meta.get('attributes'))


def validate(viewer, patch, *, missing='error', page=False):
    """Check a patch against a dataset (a ``Viewer``). Returns ``(patch, skipped)``: the
    normalized patch to apply and log, and the names left out with ``missing='skip'``.
    ``page``: the patch is for one page (allows page-only fields such as ``linked``)."""
    if missing not in ('error', 'skip'):
        raise ValueError("missing must be 'error' or 'skip'")
    patch = _fields('patch', PATCH, patch, page)
    v, skipped = viewer, []

    def absent(text, error):
        if missing == 'skip':
            skipped.append(text)
            return True
        raise ValueError(error)

    if 'slices' in patch:
        items = []
        for item in patch['slices']:
            sid, axis = item.pop('id', None), item.pop('axis', None)
            if sid is None and axis is None:
                raise ValueError('a slice needs an id (or an axis)')
            found = next((s for s in v.slices if (s.id == sid if sid is not None else s.axis == axis)), None)
            if found is None or (axis is not None and found.axis != axis):
                if absent(f'slice {sid if sid is not None else "xyz"[axis]!r}',
                          f'unknown slice {sid if sid is not None else "xyz"[axis]!r}; slices are {_slice_list(v)}'):
                    continue
            axis, sid = found.axis, found.id
            n, c = v.shape[axis], v.coordinates[axis]
            if 'coordinate' in item:
                if 'index' in item:
                    raise ValueError(f'slice {sid}: give an index or a coordinate, not both')
                item['index'] = nearest((item.pop('coordinate') - c['origin']) / c['step'])
            if 'index' in item and not 0 <= item['index'] < n:
                lo, hi = c['origin'], c['origin'] + (n - 1) * c['step']
                raise ValueError(f'invalid slice {sid}: index must be in [0, {n - 1}] '
                                 f'(coordinate {lo:g} to {hi:g}), got {item["index"]}')
            items.append(dict(id=sid, **item))
        patch['slices'] = items

    if 'layers' in patch:
        items = []
        names = [l.name for l in v.layers]
        for item in patch['layers']:
            if 'name' not in item:
                raise ValueError('volume layers are referenced by name; layers are ' + (', '.join(names) or 'none'))
            layer = next((l for l in v.layers if l.name == item['name']), None)
            if layer is None:
                if absent(f'layer {item["name"]!r}', f'unknown layer {item["name"]!r}; layers are {", ".join(names) or "none"}'):
                    continue
            if layer.encoding == 'rgba':
                bad = set(item) & {'cmap', 'clim', 'excpt', 'norm', 'contours'}
                if bad:
                    raise ValueError(f'layer {layer.name} is RGB(A): {", ".join(sorted(bad))} do not apply')
            if 'cmap' in item:
                _cmap(f'layer {layer.name}.cmap', item['cmap'])
            items.append(item)
        patch['layers'] = items

    if 'objects' in patch:
        items = []
        for item in patch['objects']:
            oid = item.get('id')
            asset = v.geometry.get(oid)
            if asset is None:
                if absent(f'object {oid!r}', f'unknown object {oid!r}; objects are '
                          + (', '.join(v.geometry) or 'none')):
                    continue
            meta = asset.meta
            for key in item:
                _only(f'object {oid}.{key}', OBJECT[key], meta)
            if 'cmap' in item:
                _cmap(f'object {oid}.cmap', item['cmap'])
            check_style(f'object {oid}', item, meta)
            if 'layers' in item:
                known = [m['name'] for m in meta.get('layers') or []]
                kept = []
                for entry in item['layers']:
                    if entry.get('name') not in known:
                        if absent(f'layer {entry.get("name")!r} of object {oid}',
                                  f'unknown layer {entry.get("name")!r} of object {oid}; layers are '
                                  + (', '.join(known) or 'none')):
                            continue
                    if 'cmap' in entry:
                        _cmap(f'layer {entry["name"]} of object {oid}.cmap', entry['cmap'])
                    kept.append(entry)
                item['layers'] = kept
            items.append(item)
        patch['objects'] = items

    if 'colorbar' in patch:
        target = patch['colorbar']
        if target in (None, 'none'):
            patch['colorbar'] = None
        else:
            layer = next((l for l in v.layers if l.name == target), None)
            asset = v.geometry.get(target)
            if layer is not None and layer.encoding == 'rgba':
                raise ValueError(f'layer {target} is RGB(A): it has no colorbar')
            if layer is None and not (asset is not None and _can_color(asset.meta)):
                options = [l.name for l in v.layers if l.encoding != 'rgba'] + [
                    k for k, a in v.geometry.items() if _can_color(a.meta)]
                if absent(f'colorbar {target!r}', f'unknown colorbar {target!r}; use null or one of '
                          + ', '.join(options)):
                    del patch['colorbar']

    if (patch.get('volume') or {}).get('layer') is not None:
        name = patch['volume']['layer']
        layer = next((l for l in v.layers if l.name == name), None)
        if layer is None or layer.encoding == 'rgba':
            if absent(f'volume layer {name!r}', f'unknown volume layer {name!r}; use one of '
                      + (', '.join(l.name for l in v.layers if l.encoding != 'rgba') or 'none')):
                del patch['volume']  # not another layer in its place
    if 'volume' in patch and not v.layers:
        raise ValueError('no volume, so no volume rendering')

    for key in ('slices', 'layers', 'objects'):
        if key in patch and not patch[key]:
            del patch[key]
    return patch, skipped


def describe_patch():
    """The patch fields as short text, for tool descriptions (MCP)."""
    def spec_text(spec):
        if spec['type'] in ('object', 'list'):
            sub = spec['fields'] if spec['type'] == 'object' else spec['items']
            inner = '; '.join(f'{k}: {spec_text(s)}' for k, s in sub.items() if not s.get('readonly'))
            return ('{' if spec['type'] == 'object' else '[{') + inner + ('}' if spec['type'] == 'object' else '}]')
        text = _expected(spec)
        if spec.get('only'):
            text += f' ({spec["only"]} only)'
        if spec.get('key'):
            text += ' (names the item)'
        doc = spec.get('doc')
        return text + (f' - {doc}' if doc and doc != _expected(spec) else '')

    return '\n'.join(f'{k}: {spec_text(s)}' for k, s in PATCH.items()
                     if not s.get('readonly') and not s.get('page_only'))
