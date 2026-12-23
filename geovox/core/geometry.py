"""Geometry assets in the same fractional sample coordinates as volume slices."""

import itertools
from dataclasses import dataclass, field

import numpy as np
from matplotlib.colors import to_rgba

from .. import colormaps


_layer_versions = itertools.count(1)
MAX_MESH_LAYERS = 8  # per mesh, as drawn by the browser (one vertex attribute and texture each)


def mesh_layer(count, name, values, *, previous=None, cmap=None, clim=None, alpha=None, visible=None):
    """(meta, payload) of a mesh layer: per-vertex ``values`` colored by ``cmap`` / ``clim``,
    drawn over the mesh's own colors with opacity ``alpha`` times the colormap's alpha
    (e.g. ``colormaps.with_alpha(..., hide='min')``); NaN = not drawn there. Colors are
    looked up per pixel, so a 0/1 mask keeps a sharp edge. Style not given keeps the
    replaced layer's (``previous``), else cmap 'jet', clim = value range, alpha 1."""
    if not isinstance(name, str) or not name:
        raise ValueError('layer name must be a nonempty string')
    values = np.asarray(values, dtype='<f4')
    if values.shape != (count,):
        raise ValueError(f'layer values must have shape ({count},), one per vertex')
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
    meta = dict(name=name, cmap=cmap, clim=clim, range=value_range, alpha=alpha, visible=visible,
                version=next(_layer_versions), nbytes=values.nbytes)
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


def polylines(lines, **per_vertex):
    """``(vertices, segments, per_vertex)`` of one polyline ``(n, 3)`` or a list of them.
    Per-vertex arrays (values, colors, attributes) may be given per line, as a list."""
    single = not isinstance(lines, (list, tuple)) or (len(lines) and np.ndim(lines[0]) == 1)
    parts = [np.asarray(lines)] if single else [np.asarray(part) for part in lines]
    if not parts or any(p.ndim != 2 or p.shape[1:] != (3,) or len(p) < 2 for p in parts):
        raise ValueError('a line is an (n, 3) array of n >= 2 vertices; give one or a list of them')
    sizes = [len(p) for p in parts]
    starts = np.cumsum([0] + sizes[:-1])
    segments = np.concatenate([np.stack([s + np.arange(n - 1), s + np.arange(1, n)], -1)
                               for s, n in zip(starts, sizes)])

    def joined(value):
        if (not single and isinstance(value, (list, tuple)) and len(value) == len(parts)
                and all(np.ndim(v) >= 1 and len(v) == n for v, n in zip(value, sizes))):
            return np.concatenate([np.asarray(v) for v in value])
        return value

    out = {}
    for key, value in per_vertex.items():
        if value is None:
            continue
        out[key] = {k: joined(v) for k, v in value.items()} if key == 'attributes' else joined(value)
    return np.concatenate(parts), segments, out


RECENT_BYTES = 16 << 20  # of older versions kept per object


@dataclass
class Geometry:
    meta: dict
    payload: bytes
    exact: np.ndarray = None  # float64 positions, when float32 cannot hold them (map coordinates)
    recent: list = field(default_factory=list)  # [(version, payload)] before the last update_arrays
    layers: dict = field(default_factory=dict)  # mesh layers: name -> (meta, payload)

    def bounds(self):
        p = self.positions()
        return p.min(axis=0), p.max(axis=0)

    def positions(self):
        if self.exact is not None:
            return self.exact
        return np.frombuffer(self.payload, '<f4', 3 * self.meta['count']).reshape(-1, 3).astype(np.float64)

    def keep_version(self, version, payload):
        """Keep what an update replaced: pages that are still reading it can finish."""
        self.recent.append((version, payload))
        while sum(len(p) for _, p in self.recent) > RECENT_BYTES:
            del self.recent[0]

    def move_origin(self, origin):
        """Store the positions relative to ``origin``: what the page gets is float32."""
        moved = (self.positions() - origin).astype('<f4').tobytes()
        self.payload, self.exact = moved + self.payload[len(moved):], None

    def parts(self):
        """Byte ranges of the arrays in the payload: 'positions', 'colors', 'values',
        'attribute:<name>' (the order of ``build``)."""
        m, n = self.meta, self.meta['count']
        out = {'positions': (0, 12 * n)}
        at = 12 * n + 4 * (3 * m['triangles'] + 2 * m.get('segments', 0))
        size = n * m['channels']
        if size:
            out['colors'] = (at, at + size)
        at += size + (-size) % 4
        texture = m.get('texture')
        if m['values'] and not texture:
            out['values'] = (at, at + 4 * n)
            at += 4 * n
        for key in m['attributes']:
            out['attribute:' + key] = (at, at + 4 * n)
            at += 4 * n
        if texture:
            out['uv'] = (at, at + 8 * n)
            at += 8 * n
            h, w = texture['shape']
            out['texture'] = (at, at + 4 * h * w)  # float32 values or RGBA bytes
        return out

    def update_arrays(self, *, positions=None, values=None, colors=None, attributes=None,
                      uv=None, texture=None, origin=None):
        """Replace arrays of the object in place (same vertex count and topology); returns
        the names of the parts written (see ``parts``). ``origin``: positions are stored
        relative to it (a scene without a volume)."""
        m, n, ranges = self.meta, self.meta['count'], self.parts()
        writes = {}
        if positions is not None:
            p = np.asarray(positions, dtype=np.float64)
            if p.shape != (n, 3) or not np.isfinite(p).all():
                raise ValueError(f'positions must be finite with shape ({n}, 3), the vertex count; '
                                 'a different count needs an upsert')
            writes['positions'] = (p if origin is None else p - origin).astype('<f4')
        if values is not None:
            if m.get('texture'):
                raise ValueError('this mesh is colored by its texture; give texture=')
            if not m['values']:
                raise ValueError('this object is not colored by values; upsert it with values first')
            v = np.asarray(values, dtype='<f4')
            if v.shape != (n,):
                raise ValueError(f'values must have shape ({n},), one per vertex')
            writes['values'] = v
        if colors is not None:
            if not m['channels']:
                raise ValueError('this object has no per-vertex colors; upsert it with colors first')
            c = np.asarray(colors, dtype=np.float32)
            if c.shape != (n, m['channels']) or not np.isfinite(c).all() or c.min() < 0 or c.max() > 1:
                raise ValueError(f'colors must be ({n}, {m["channels"]}) in [0, 1]')
            writes['colors'] = np.rint(c * 255).astype(np.uint8)
        for key, samples in (attributes or {}).items():
            if 'attribute:' + str(key) not in ranges:
                raise ValueError(f'no attribute {key!r}; attributes: {m["attributes"]}')
            a = np.asarray(samples, dtype='<f4')
            if a.shape != (n,):
                raise ValueError(f'attribute {key!r} must have shape ({n},)')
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
            raise ValueError('give positions, values, colors, attributes, uv or texture')
        payload = bytearray(self.payload)
        for part, array in writes.items():
            start, stop = ranges[part]
            payload[start:stop] = array.tobytes()
        self.payload, self.exact = bytes(payload), None
        if 'values' in writes:
            finite = writes['values'][np.isfinite(writes['values'])]
            m['range'] = [float(finite.min()), float(finite.max())] if len(finite) else [0, 1]
        return list(writes)

    def set_layer(self, name, values, **style):
        """Add or replace a mesh layer (see ``mesh_layer``); returns its meta."""
        if self.meta['kind'] != 'mesh':
            raise ValueError('layers are supported for meshes only')
        previous = self.layers.get(name, (None,))[0]
        if previous is None and len(self.layers) >= MAX_MESH_LAYERS:
            raise ValueError(f'a mesh has at most {MAX_MESH_LAYERS} layers')
        meta, payload = mesh_layer(self.meta['count'], name, values, previous=previous, **style)
        self.layers[name] = (meta, payload)
        self.meta['layers'] = [m for m, _ in self.layers.values()]
        return meta

    def remove_layer(self, name):
        existed = self.layers.pop(name, None) is not None
        self.meta['layers'] = [m for m, _ in self.layers.values()]
        return existed

    @classmethod
    def build(cls, object_id, name, vertices, *, faces=None, segments=None, values=None,
              colors=None, color='orange', cmap='viridis', clim=None,
              opacity=1, size=5, width=2, units='pixels', visible=True, attributes=None,
              labels=None, show_labels=False, wireframe=False, edges=False, edge_color='#222222',
              uv=None, texture=None, interp='linear', edl=False):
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
            faces = np.asarray(faces)
            if (faces.ndim != 2 or faces.shape[1] != 3 or not len(faces)
                    or faces.dtype.kind not in 'iu' or faces.min() < 0
                    or faces.max() >= min(n, 2**32)):
                raise ValueError('faces must be (m, 3) valid vertex indices')
            triangles = len(faces)
            payload.append(faces.astype('<u4', copy=False).tobytes())

        if sum(x is not None for x in (values, colors, texture)) > 1:
            raise ValueError('specify one of values, colors and texture')
        rgba = to_rgba(color)
        opacity = float(opacity) * rgba[3]
        size, width = float(size), float(width)
        if not 0 <= opacity <= 1 or not np.isfinite([size, width]).all() or size <= 0 or width <= 0:
            raise ValueError('opacity must be in [0, 1]; size and width must be positive')
        if units not in ('pixels', 'samples'):
            raise ValueError("units must be 'pixels' (fixed on screen) or 'samples' (scale with the view)")
        if colors is not None:
            colors = np.asarray(colors, dtype=np.float32)
            if (colors.shape not in ((n, 3), (n, 4)) or not np.isfinite(colors).all()
                    or colors.min() < 0 or colors.max() > 1):
                raise ValueError('colors must be (n, 3) or (n, 4) in [0, 1]')
            payload.append(np.rint(colors * 255).astype(np.uint8).tobytes())
            payload.append(bytes((-colors.size) % 4))
        value_range = None
        if values is not None:
            values = np.asarray(values, dtype='<f4')
            if values.shape != (n,):
                raise ValueError('values must have shape (n,)')
            finite = values[np.isfinite(values)]
            value_range = [float(finite.min()), float(finite.max())] if len(finite) else [0, 1]
            clim = list(map(float, clim)) if clim is not None else value_range
            if len(clim) != 2 or not np.isfinite(clim).all() or clim[0] > clim[1]:
                raise ValueError('clim must contain two ordered finite values')
            payload.append(values.tobytes())
        attrs = {}
        for key, samples in (attributes or {}).items():
            samples = np.asarray(samples, dtype='<f4')
            if faces is not None or not isinstance(key, str) or not key or samples.shape != (n,):
                raise ValueError('attributes (points and lines) must map names to (n,) values')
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
            if kind_ == 'values':
                clim = list(map(float, clim)) if clim is not None else value_range
                if len(clim) != 2 or not np.isfinite(clim).all() or clim[0] > clim[1]:
                    raise ValueError('clim must contain two ordered finite values')
            texture_meta = dict(kind=kind_, shape=list(np.shape(texture)[:2]), interp=interp)
            payload += [uv.tobytes(), texels]
        meta = dict(id=object_id, name=str(name), kind=kind, count=n,
                    triangles=triangles, channels=0 if colors is None else colors.shape[1],
                        values=values is not None or (texture_meta or {}).get('kind') == 'values',
                        attributes=list(attrs),
                        range=value_range, cmap=cmap, clim=clim, color=list(rgba[:3]),
                    opacity=opacity, size=size, visible=bool(visible), layers=[],
                    nbytes=sum(map(len, payload)))
        if kind == 'lines':
            meta.update(segments=len(segments), width=width)
        if texture_meta is not None:
            meta.update(texture=texture_meta)
        if kind == 'points':
            meta.update(edl=bool(edl))
        elif edl:
            raise ValueError('eye-dome lighting (edl) is for points')
        if kind != 'mesh':
            meta.update(units=units)
            if wireframe or edges:
                raise ValueError('wireframe and edges are for meshes')
        else:
            meta.update(wireframe=bool(wireframe), edges=bool(edges),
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
