"""Geometry assets in the same fractional sample coordinates as volume slices."""

import itertools
from dataclasses import dataclass, field

import numpy as np
from matplotlib.colors import to_rgba

from .. import colormaps
from . import fields


_layer_versions = itertools.count(1)
MAX_MESH_LAYERS = 8  # per mesh, as drawn by the browser (one vertex attribute and texture each)


def mesh_layer(count, name, values, *, per_face=False, previous=None, cmap=None, clim=None, alpha=None, visible=None,
               norm=None):
    """(meta, payload) of a mesh layer: ``values``, one for each of the ``count`` vertices (or
    triangles: ``per_face``), colored by ``cmap`` / ``clim``, drawn over the mesh's own colors with opacity ``alpha`` times the colormap's alpha
    (e.g. ``colormaps.with_alpha(..., hide='min')``); NaN = not drawn there. Colors are
    looked up per pixel, so a 0/1 mask keeps a sharp edge. Style not given keeps the
    replaced layer's (``previous``), else cmap 'jet', clim = value range, alpha 1, norm 'linear'."""
    if not isinstance(name, str) or not name:
        raise ValueError('layer name must be a nonempty string')
    values = np.asarray(values, dtype='<f4')
    if values.shape != (count,):
        raise ValueError(f'layer values must have shape ({count},), one per {"triangle" if per_face else "vertex"}')
    finite = values[np.isfinite(values)]
    value_range = [float(finite.min()), float(finite.max())] if len(finite) else [0.0, 1.0]
    previous = previous or {}
    cmap = colormaps.register(cmap if cmap is not None else previous.get('cmap', 'jet'))
    colormaps.lut(cmap)
    clim = clim if clim is not None else previous.get('clim', value_range)
    clim = list(map(float, clim))
    if len(clim) != 2 or not np.isfinite(clim).all() or clim[0] > clim[1]:
        raise ValueError('clim must contain two ordered finite values')
    alpha = float(alpha if alpha is not None else previous.get('alpha', 1.0))
    if not 0 <= alpha <= 1:
        raise ValueError('alpha must be in [0, 1]')
    visible = bool(visible if visible is not None else previous.get('visible', True))
    norm = norm if norm is not None else previous.get('norm', 'linear')
    if norm not in ('linear', 'log') or norm == 'log' and clim[1] <= 0:
        raise ValueError("norm must be 'linear', or 'log' with a clim that has a positive top")
    meta = dict(name=name, cmap=cmap, clim=clim, range=value_range, alpha=alpha, visible=visible, norm=norm,
                per_face=bool(per_face), version=next(_layer_versions), nbytes=values.nbytes)
    return meta, values.tobytes()


def texture_bytes(texture):
    """(bytes, kind, value range) of a mesh texture: a 2D array of values ('values', float32,
    NaN = not drawn) or an RGB(A) image (h, w, 3|4), uint8 or floats in [0, 1] ('image',
    RGBA uint8). Row 0 is v = 0, column 0 is u = 0."""
    t = np.asarray(texture)
    if t.ndim == 2 and t.size:
        t = t.astype('<f4')
        finite = t[np.isfinite(t)]
        return t.tobytes(), 'values', [float(finite.min()), float(finite.max())] if len(finite) else [0.0, 1.0]
    if t.ndim == 3 and t.shape[2] in (3, 4) and t.size:
        if t.dtype != np.uint8:
            t = t.astype(np.float32)
            if not np.isfinite(t).all() or t.min() < 0 or t.max() > 1:
                raise ValueError('an image texture is uint8 or floats in [0, 1]')
            t = np.rint(t * 255).astype(np.uint8)
        if t.shape[2] == 3:
            t = np.concatenate([t, np.full(t.shape[:2] + (1,), 255, np.uint8)], axis=2)
        return np.ascontiguousarray(t).tobytes(), 'image', None
    raise ValueError('texture must be a 2D array of values or an (h, w, 3|4) image')


# arrays of ``polylines`` besides the positions
LINE_ARRAYS = ('values', 'colors', 'segment_values', 'segment_colors', 'attributes')


def _range(values):
    finite = values[np.isfinite(values)]
    return [float(finite.min()), float(finite.max())] if len(finite) else [0.0, 1.0]


def polylines(lines, segments=None, **per_vertex):
    """``(vertices, segments, per_vertex)`` of one polyline ``(n, 3)`` or a list of them.
    Arrays per vertex (values, colors, attributes) or per segment (segment_values, segment_colors:
    one less than the vertices of a line) may be given per line, as a list.
    With ``segments`` (m, 2), ``lines`` are the vertices they join."""
    if segments is not None:
        if isinstance(lines, (list, tuple)) and len(lines) and np.ndim(lines[0]) != 1:
            raise ValueError('with segments, give one (n, 3) array of vertices, not a list of lines')
        return np.asarray(lines), segments, {k: v for k, v in per_vertex.items() if v is not None}
    single = not isinstance(lines, (list, tuple)) or (len(lines) and np.ndim(lines[0]) == 1)
    parts = [np.asarray(lines)] if single else [np.asarray(part) for part in lines]
    if not parts or any(p.ndim != 2 or p.shape[1:] != (3,) or len(p) < 2 for p in parts):
        raise ValueError('a line is an (n, 3) array of n >= 2 vertices; give one or a list of them')
    sizes = [len(p) for p in parts]
    ends = np.cumsum(sizes)
    start = np.delete(np.arange(ends[-1]), ends - 1)  # every vertex but the last of each line
    segments = np.stack([start, start + 1], -1)

    def joined(value, less=0):
        if (not single and isinstance(value, (list, tuple)) and len(value) == len(parts)
                and all(np.ndim(v) >= 1 and len(v) == n - less for v, n in zip(value, sizes))):
            return np.concatenate([np.asarray(v) for v in value])
        return value

    out = {}
    for key, value in per_vertex.items():
        if value is None:
            continue
        out[key] = {k: joined(v) for k, v in value.items()} if key == 'attributes' \
            else joined(value, key.startswith('segment_'))
    return np.concatenate(parts), segments, out


def _faces(faces, n):
    faces = np.asarray(faces)
    if (faces.ndim != 2 or faces.shape[1] != 3 or not len(faces) or faces.dtype.kind not in 'iu'
            or faces.min() < 0 or faces.max() >= min(n, 2**32)):
        raise ValueError(f'faces must be (m, 3) indices of the {n} vertices')
    return faces.astype('<u4', copy=False)


RECENT_BYTES = 16 << 20  # of older versions kept per object


@dataclass
class Geometry:
    meta: dict
    payload: bytes
    exact: np.ndarray = None  # float64 positions, when float32 cannot hold them (map coordinates)
    recent: list = field(default_factory=list)  # [(version, payload, parts)] before the last update_arrays
    layers: dict = field(default_factory=dict)  # mesh layers: name -> (meta, payload)

    def per_face(self):
        """Whether something of a mesh is given per triangle, so that their order counts."""
        return bool(self.meta.get('per_face')) or any(m['per_face'] for m, _ in self.layers.values())

    def bounds(self):
        p = self.positions()
        return p.min(axis=0), p.max(axis=0)

    def positions(self):
        if self.exact is not None:
            return self.exact
        return np.frombuffer(self.payload, '<f4', 3 * self.meta['count']).reshape(-1, 3).astype(np.float64)

    def keep_version(self, version, payload, parts):
        """Keep what an update replaced: pages that are still reading it can finish."""
        self.recent.append((version, payload, parts))
        while sum(len(p) for _, p, _ in self.recent) > RECENT_BYTES:
            del self.recent[0]

    def move_origin(self, origin):
        """Store the positions relative to ``origin``: what the page gets is float32."""
        moved = (self.positions() - origin).astype('<f4').tobytes()
        self.payload, self.exact = moved + self.payload[len(moved):], None

    def parts(self):
        """Byte ranges of the arrays in the payload: 'positions', 'faces' or 'segments', 'colors', 'values',
        'attribute:<name>' (the order of ``build``). Colors and values are per vertex, or per
        triangle or segment (``_colored``)."""
        m, n = self.meta, self.meta['count']
        out = {'positions': (0, 12 * n)}
        at = 12 * n + 4 * (3 * m['triangles'] + 2 * m.get('segments', 0))
        if at > 12 * n:
            out['faces' if m['triangles'] else 'segments'] = (12 * n, at)
        k, _ = self._colored(n, m['triangles'])
        size = k * m['channels']
        if size:
            out['colors'] = (at, at + size)
        at += size + (-size) % 4
        texture = m.get('texture')
        if m['values'] and not texture:
            out['values'] = (at, at + 4 * k)
            at += 4 * k
        for key in m['attributes']:
            out['attribute:' + key] = (at, at + 4 * n)
            at += 4 * n
        if texture:
            out['uv'] = (at, at + 8 * n)
            at += 8 * n
            h, w = texture['shape']
            out['texture'] = (at, at + 4 * h * w)  # float32 values or RGBA bytes
        return out

    def _colored(self, n, triangles):
        """What has the values or colors: how many, and what one is called."""
        if self.meta.get('per_face'):
            return triangles, 'triangle'
        if self.meta.get('per_segment'):
            return self.meta['segments'], 'segment'
        return n, 'vertex'

    def update_arrays(self, *, positions=None, faces=None, values=None, colors=None, face_values=None,
                      face_colors=None, segment_values=None, segment_colors=None, attributes=None, uv=None,
                      texture=None, origin=None):
        """Replace arrays of the object in place; returns the names of the parts written (see
        ``parts``). Vertex count and topology stay, unless a mesh gets new ``faces``: then its
        numbers of triangles and vertices may change, and arrays that go with a changed number have
        to be given as well. ``origin``: positions are stored relative to it (a scene without a volume)."""
        m, n, ranges = self.meta, self.meta['count'], self.parts()
        writes, new_ranges = {}, {}
        if positions is not None:
            p = np.asarray(positions)
            if p.dtype.kind not in 'fiu':
                p = p.astype(np.float64)
            if p.ndim != 2 or p.shape[1] != 3 or not len(p) or not np.isfinite(p).all():
                raise ValueError('positions must be finite with shape (n, 3)')
            if len(p) != n and faces is None:
                raise ValueError(f'positions must have shape ({n}, 3), the vertex count; another count needs '
                                 + ('the new faces as well' if m['kind'] == 'mesh' else 'an upsert'))
            n = len(p)
            # subtracted in float64, which map coordinates need, but without a float64 copy of all
            writes['positions'] = p.astype('<f4') if origin is None else np.subtract(
                p, origin, out=np.empty(p.shape, '<f4'), dtype=np.float64, casting='same_kind')
        triangles = m['triangles']
        if faces is not None:
            if m['kind'] != 'mesh':
                raise ValueError('faces are for meshes')
            writes['faces'] = _faces(faces, n)
            triangles = len(writes['faces'])
        k, one = self._colored(n, triangles)
        given = dict(vertex=(values, colors), triangle=(face_values, face_colors), segment=(segment_values, segment_colors))
        other = [key for key, pair in given.items() if key != one and any(a is not None for a in pair)]
        if other:
            names = dict(vertex='values or colors', triangle='face_values or face_colors',
                         segment='segment_values or segment_colors')
            raise ValueError(f'this object has its values or colors per {one}: give {names[one]}, not {names[other[0]]}; '
                             'the other way needs an upsert')
        values, colors = given[one]
        self._check_counts(n, triangles, dict(values=values, colors=colors, uv=uv, attributes=attributes))
        if values is not None:
            if m.get('texture'):
                raise ValueError('this mesh is colored by its texture; give texture=')
            if not m['values']:
                raise ValueError('this object is not colored by values; upsert it with values first')
            v = np.asarray(values, dtype='<f4')
            if v.shape != (k,):
                raise ValueError(f'values must have shape ({k},), one per {one}')
            writes['values'] = v
        if colors is not None:
            if not m['channels']:
                raise ValueError('this object has no colors per vertex or triangle; upsert it with them first')
            c = np.asarray(colors, dtype=np.float32)
            if c.shape != (k, m['channels']) or not np.isfinite(c).all() or c.min() < 0 or c.max() > 1:
                raise ValueError(f'colors must be ({k}, {m["channels"]}) in [0, 1]')
            writes['colors'] = np.rint(c * 255).astype(np.uint8)
        for key, samples in (attributes or {}).items():
            if 'attribute:' + str(key) not in ranges:
                raise ValueError(f'no attribute {key!r}; attributes: {m["attributes"]}')
            a = np.asarray(samples, dtype='<f4')
            if a.shape != (n,):
                raise ValueError(f'attribute {key!r} must have shape ({n},)')
            new_ranges[key] = _range(a)
            writes['attribute:' + key] = a
        if uv is not None or texture is not None:
            if not m.get('texture'):
                raise ValueError('this object has no texture; upsert a mesh with uv and texture first')
            if uv is not None:
                u = np.asarray(uv, dtype='<f4')
                if u.shape != (n, 2) or not np.isfinite(u).all():
                    raise ValueError(f'uv must be finite with shape ({n}, 2)')
                writes['uv'] = u
            if texture is not None:
                if list(np.shape(texture)[:2]) != m['texture']['shape']:
                    raise ValueError(f'texture must keep its size {m["texture"]["shape"]}; '
                                     'another size needs an upsert')
                texels, kind, value_range = texture_bytes(texture)
                if kind != m['texture']['kind']:
                    raise ValueError(f'the texture holds {m["texture"]["kind"]}, got {kind}')
                writes['texture'] = np.frombuffer(texels, np.uint8)
                if value_range is not None:
                    m['range'] = value_range
        if not writes:
            raise ValueError('give positions, faces, values, colors, attributes, uv or texture')
        out = []
        for part, (start, stop) in ranges.items():
            out.append(self.payload[start:stop] if part not in writes else writes[part].tobytes())
            if part == 'colors':
                out.append(bytes(-len(out[-1]) % 4))
        m.update(count=n, triangles=triangles, ranges={**m['ranges'], **new_ranges})
        self.payload, self.exact = b''.join(out), None
        m['nbytes'] = len(self.payload)
        if 'values' in writes:
            m['range'] = _range(writes['values'])
        return list(writes)

    def _check_counts(self, n, triangles, given):
        """Everything that goes with a number that changes has to be given again."""
        m = self.meta
        changed = {False: n != m['count'], True: triangles != m['triangles']}  # per face or not
        needed = [('face_' if m.get('per_face') else '') + key for key, has in (('values', m['values']), ('colors', m['channels']))
                  if has and not m.get('texture') and changed[bool(m.get('per_face'))] and given[key] is None]
        if changed[False]:
            needed += [f'attribute {key!r}' for key in m['attributes'] if key not in (given['attributes'] or {})]
        if m.get('texture') and changed[False] and given['uv'] is None:
            needed.append('uv')
        if needed:
            raise ValueError(f'the mesh gets {n} vertices and {triangles} triangles instead of {m["count"]} and '
                             f'{m["triangles"]}: give its {" and ".join(needed)} as well')
        layers = [meta['name'] for meta, _ in self.layers.values() if changed[bool(meta['per_face'])]]
        if layers:
            raise ValueError(f'the values of mesh layers {layers} do not fit the new mesh: remove these layers '
                             'first and add them again after it')

    def set_layer(self, name, values=None, *, face_values=None, **style):
        """Add or replace a mesh layer (see ``mesh_layer``); returns its meta."""
        if (values is None) == (face_values is None):
            raise ValueError('give values, one per vertex, or face_values, one per triangle')
        per_face = face_values is not None
        values = np.asarray(face_values if per_face else values)
        count = self.check_layer(name, values.size, per_face)
        meta, payload = mesh_layer(count, name, values, per_face=per_face, previous=self.layers.get(name, (None,))[0],
                                   **style)
        self.layers[name] = (meta, payload)
        self.meta['layers'] = [m for m, _ in self.layers.values()]
        return meta

    def check_layer(self, name, size, per_face):
        """An error when a mesh layer of ``size`` values does not fit; returns the number of values."""
        if self.meta['kind'] != 'mesh':
            raise ValueError('layers are supported for meshes only')
        if name not in self.layers and len(self.layers) >= MAX_MESH_LAYERS:
            raise ValueError(f'a mesh has at most {MAX_MESH_LAYERS} layers')
        count = self.meta['triangles' if per_face else 'count']
        if size != count:
            raise ValueError(f'layer values must be {count}, one per {"triangle" if per_face else "vertex"}, not {size}')
        return count

    def remove_layer(self, name):
        existed = self.layers.pop(name, None) is not None
        self.meta['layers'] = [m for m, _ in self.layers.values()]
        return existed

    @classmethod
    def build(cls, object_id, name, vertices, *, faces=None, segments=None, values=None,
              colors=None, face_values=None, face_colors=None, segment_values=None, segment_colors=None,
              color='orange', cmap='viridis', clim=None, norm='linear', color_by=None, filter=None, contours=(), clip=True,
              opacity=1, size=5, width=2, units='pixels', visible=True, attributes=None,
              labels=None, show_labels=False, wireframe=False, edges=False, edge_color='#222222',
              flat_shading=False, uv=None, texture=None, interp='linear', edl=False, size_by=None):
        cmap = colormaps.register(cmap)  # arrays / Colormap objects get a name
        given = np.asarray(vertices)
        positions = given.astype('<f4')
        if positions.ndim != 2 or positions.shape[1] != 3 or not len(positions):
            raise ValueError('vertices must have shape (n, 3) with n > 0')
        if not np.isfinite(positions).all():
            raise ValueError('vertices must be finite')
        exact = given.astype(np.float64)
        exact = None if np.array_equal(exact, positions) else exact
        payload = [positions.tobytes()]
        n = len(positions)
        kind = 'mesh' if faces is not None else 'lines' if segments is not None else 'points'
        triangles = 0
        if segments is not None:
            segments = np.asarray(segments)
            if (faces is not None or segments.ndim != 2 or segments.shape[1] != 2 or not len(segments)
                    or segments.dtype.kind not in 'iu' or segments.min() < 0 or segments.max() >= n):
                raise ValueError('segments must be (m, 2) valid vertex indices')
            payload.append(segments.astype('<u4', copy=False).tobytes())
        if faces is not None:
            faces = _faces(faces, n)
            triangles = len(faces)
            payload.append(faces.tobytes())

        if sum(x is not None for x in (values, colors, face_values, face_colors, segment_values, segment_colors, texture)) > 1:
            raise ValueError('specify one of values, colors, face_values, face_colors, segment_values, segment_colors and texture')
        per_face = face_values is not None or face_colors is not None
        if per_face and faces is None:
            raise ValueError('face_values and face_colors are for meshes')
        per_segment = segment_values is not None or segment_colors is not None
        if per_segment and segments is None:
            raise ValueError('segment_values and segment_colors are for lines')
        values = next((x for x in (values, face_values, segment_values) if x is not None), None)
        colors = next((x for x in (colors, face_colors, segment_colors) if x is not None), None)
        k, one = (triangles, 'triangle') if per_face else (len(segments), 'segment') if per_segment else (n, 'vertex')
        rgba = to_rgba(color)
        opacity = float(opacity) * rgba[3]
        size, width = float(size), float(width)
        if not 0 <= opacity <= 1 or not np.isfinite([size, width]).all() or size <= 0 or width <= 0:
            raise ValueError('opacity must be in [0, 1]; size and width must be positive')
        if units not in ('pixels', 'samples'):
            raise ValueError("units must be 'pixels' (fixed on screen) or 'samples' (scale with the view)")
        if colors is not None:
            colors = np.asarray(colors, dtype=np.float32)
            if (colors.shape not in ((k, 3), (k, 4)) or not np.isfinite(colors).all()
                    or colors.min() < 0 or colors.max() > 1):
                raise ValueError(f'colors must be ({k}, 3) or ({k}, 4) in [0, 1], one per {one}')
            payload.append(np.rint(colors * 255).astype(np.uint8).tobytes())
            payload.append(bytes((-colors.size) % 4))
        value_range = None
        if values is not None:
            values = np.asarray(values, dtype='<f4')
            if values.shape != (k,):
                raise ValueError(f'values must have shape ({k},), one per {one}')
            value_range = _range(values)
            payload.append(values.tobytes())
        attrs = {}
        for key, samples in (attributes or {}).items():
            samples = np.asarray(samples, dtype='<f4')
            if not isinstance(key, str) or not key or samples.shape != (n,):
                raise ValueError(f'attributes must map names to ({n},) values, one per vertex')
            if key in ('values', 'x', 'y', 'z'):
                raise ValueError(f'an attribute cannot be named {key!r}: contours and filter mean something else by it')
            attrs[key] = samples
            payload.append(samples.tobytes())
        texture_meta = None
        if texture is not None or uv is not None:
            if faces is None or texture is None or uv is None:
                raise ValueError('a texture needs a mesh with uv, one (u, v) per vertex, and a texture')
            uv = np.asarray(uv, dtype='<f4')
            if uv.shape != (n, 2) or not np.isfinite(uv).all():
                raise ValueError('uv must be finite with shape (n, 2)')
            if interp not in ('nearest', 'linear'):
                raise ValueError("interp must be 'nearest' or 'linear'")
            texels, kind_, value_range = texture_bytes(texture)
            texture_meta = dict(kind=kind_, shape=list(np.shape(texture)[:2]), interp=interp)
            payload += [uv.tobytes(), texels]
        meta = dict(id=object_id, name=str(name), kind=kind, count=n,
                    triangles=triangles, channels=0 if colors is None else colors.shape[1],
                        values=values is not None or (texture_meta or {}).get('kind') == 'values',
                        per_face=per_face, attributes=list(attrs),
                        range=value_range, ranges={k: _range(a) for k, a in attrs.items()}, cmap=cmap, color=list(rgba[:3]),
                    opacity=opacity, size=size, visible=bool(visible), layers=[],
                    nbytes=sum(map(len, payload)))
        if kind == 'lines':
            meta.update(segments=len(segments), width=width, per_segment=per_segment)
        if texture_meta is not None:
            meta.update(texture=texture_meta)
        # the fields that update_scene changes later, checked by the same rules
        style = dict(norm=norm, color_by=color_by, filter=filter, contours=list(contours or ()), clip=bool(clip), size_by=size_by)
        if clim is not None:
            style['clim'] = list(map(float, clim))
        style = fields.check_object('object', fields.OBJECT, style)
        if contours and kind != 'mesh':
            raise ValueError('contours are for meshes')
        if color_by is not None and texture is not None:
            raise ValueError('a textured mesh has the colors of its texture: no color_by')
        fields.check_style('object', style, meta)
        style.setdefault('clim', value_range)
        if norm == 'log' and style['clim'] is not None and style['clim'][1] <= 0:
            raise ValueError(f'norm log needs a clim with a positive top, not {style["clim"]}')
        del style['size_by']
        meta.update(style)
        if kind == 'points':
            meta.update(edl=bool(edl), size_by=size_by)
        elif edl or size_by is not None:
            raise ValueError('eye-dome lighting (edl) and size_by are for points')
        if kind != 'mesh':
            meta.update(units=units)
            if wireframe or edges or flat_shading:
                raise ValueError('wireframe, edges and flat_shading are for meshes')
        else:
            meta.update(flat_shading=bool(flat_shading), wireframe=bool(wireframe), edges=bool(edges),
                        edge_color=list(to_rgba(edge_color)[:3]))
        if labels is not None:
            if kind == 'mesh':
                raise ValueError('labels are for points and lines')
            if kind == 'points':
                anchors = np.arange(n)
            else:  # the first vertex of each polyline
                anchors = segments[np.r_[True, segments[1:, 0] != segments[:-1, 1]], 0]
            labels = [str(text) for text in labels]
            if len(labels) != len(anchors):
                raise ValueError(f'labels: one per {"point" if kind == "points" else "line"} '
                                 f'({len(anchors)}), got {len(labels)}')
            meta.update(labels=labels, label_anchors=anchors.tolist(), show_labels=bool(show_labels))
        return cls(meta, b''.join(payload), exact)
