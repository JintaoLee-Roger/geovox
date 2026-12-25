import * as THREE from './vendor/three.module.js';
import { pieces } from './protocol.js';

const luts = new Map();

// LUT and geometry requests resolve against this module to retain the viewer prefix.
export async function fetchLut(cmap) {
  if (!luts.has(cmap)) {
    const response = await fetch(new URL('./cmap/' + encodeURIComponent(cmap), import.meta.url));
    if (!response.ok) throw new Error('Unknown colormap: ' + cmap);
    luts.set(cmap, new Uint8Array(await response.arrayBuffer()));
  }
  return luts.get(cmap);
}

export const cachedLut = (cmap) => luts.get(cmap) ?? null;

// Download progress of geometry objects, shown by the page while meshes stream in:
// set geometryProgress.onChange = (items) => ..., items = [{ name, loaded, total }].
export const geometryProgress = { items: new Map(), onChange: null };

function reportProgress(key, entry) {
  if (entry) geometryProgress.items.set(key, entry);
  else geometryProgress.items.delete(key);
  geometryProgress.onChange?.([...geometryProgress.items.values()]);
}

async function readGeometry(meta, signal, pane, onBytes, layer = null, part = null) {
  const nbytes = part?.nbytes ?? layer?.nbytes ?? meta.nbytes;
  const payload = new Uint8Array(nbytes);
  const query = new URLSearchParams({ pane });
  if (part) query.set('part', part.name);  // one array (update_arrays)
  if (meta.view_id) query.set('view_id', meta.view_id);
  if (meta.version !== undefined) query.set('version', meta.version);  // runtime objects can be replaced
  if (layer) {  // one mesh layer's values
    query.set('layer', layer.name);
    query.set('layer_version', layer.version);
    if (layer.view_id) query.set('layer_view', layer.view_id);
  }
  for (let offset = 0; offset < nbytes;) {
    if (offset) await pieces.turn();
    const asked = pieces.bytes, since = performance.now();
    query.set('bytes', asked);
    const url = new URL(`./geometry/${encodeURIComponent(meta.id)}/${offset}?${query}`, import.meta.url);
    // an array of an update is out of date with the next one: not worth storing in the browser's cache
    const response = await fetch(url, { signal, ...(part && { cache: 'no-store' }) });
    if (!response.ok) throw new Error('Cannot load ' + meta.name);
    const start = offset;
    const reader = response.body.getReader();  // stream so progress moves within a chunk
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (offset + value.length > payload.length) throw new Error('Invalid geometry chunk');
      payload.set(value, offset);
      offset += value.length;
      onBytes(offset);
    }
    if (offset === start) throw new Error('Invalid geometry chunk');
    pieces.took(performance.now() - since, asked, offset - start === asked);
  }
  return payload;
}

// sRGB bytes as the linear numbers three.js draws with
const LINEAR = Float32Array.from({ length: 256 }, (_, i) =>
  new THREE.Color().setRGB(i / 255, 0, 0, THREE.SRGBColorSpace).r);

// Smooth vertex normals of indexed triangles: as three.js computes them, several times faster.
function vertexNormals(p, index) {
  const n = new Float32Array(p.length);
  for (let i = 0; i < index.length; i += 3) {
    const a = 3 * index[i], b = 3 * index[i + 1], c = 3 * index[i + 2];
    const cx = p[c] - p[b], cy = p[c + 1] - p[b + 1], cz = p[c + 2] - p[b + 2];
    const ax = p[a] - p[b], ay = p[a + 1] - p[b + 1], az = p[a + 2] - p[b + 2];
    const x = cy * az - cz * ay, y = cz * ax - cx * az, z = cx * ay - cy * ax;
    n[a] += x; n[a + 1] += y; n[a + 2] += z;
    n[b] += x; n[b + 1] += y; n[b + 2] += z;
    n[c] += x; n[c + 1] += y; n[c + 2] += z;
  }
  for (let i = 0; i < n.length; i += 3) {
    const s = 1 / (Math.sqrt(n[i] * n[i] + n[i + 1] * n[i + 1] + n[i + 2] * n[i + 2]) || 1);
    n[i] *= s; n[i + 1] *= s; n[i + 2] *= s;
  }
  return n;
}

// Every edge of indexed triangles once, as pairs of vertex numbers (n: the number of vertices).
function triangleEdges(index, n) {
  const from = new Uint32Array(n + 1), far = new Uint32Array(index.length);  // edges by their lower vertex
  const other = (i) => index[i % 3 === 2 ? i - 2 : i + 1];
  for (let i = 0; i < index.length; i++) from[Math.min(index[i], other(i)) + 1]++;
  for (let v = 0; v < n; v++) from[v + 1] += from[v];
  const at = from.slice();
  for (let i = 0; i < index.length; i++) {
    const a = index[i], b = other(i);
    far[at[Math.min(a, b)]++] = Math.max(a, b);
  }
  const edges = new Uint32Array(2 * index.length), seen = new Uint32Array(n);
  let k = 0;
  for (let v = 0; v < n; v++) {
    for (let i = from[v]; i < from[v + 1]; i++) {
      const w = far[i];
      if (seen[w] === v + 1) continue;
      seen[w] = v + 1;
      edges[k++] = v;
      edges[k++] = w;
    }
  }
  return edges.slice(0, k);
}

const finiteValue = (value) => Number.isFinite(value) ? value : null;
const linearColor = (rgb) => new THREE.Color().setRGB(...rgb, THREE.SRGBColorSpace);

// Two-sided Blinn-Phong on the final display color (after Three's sRGB encoding),
// ambient + diffuse = 1 keeps a lit-facing surface at its
// exact (colormap) color. Specular is off for value/RGBA-colored meshes.
const LIGHT_VARYINGS = (flat) => (flat ? '' : 'varying vec3 vSeisNormal;\n') + 'varying vec3 vSeisView;\n';
const LIGHT_FRAGMENT = `
uniform float seisAmbient, seisDiffuse, seisSpecular, seisShininess, seisSpecularOn;
uniform vec3 seisLightColor, seisHeadlight, seisFixedLight;
`;
// Mesh layers: per-vertex values looked up in their colormap per pixel (a 0/1 mask keeps
// a sharp edge) and drawn over the mesh color in order. NaN values arrive as NO_VALUE.
export const MAX_MESH_LAYERS = 8;
const NO_VALUE = -3e38;
const layerVertex = (n) => Array.from({ length: n }, (_, k) =>
  `attribute float seisLayer${k};\nvarying float vSeisLayer${k};\n`).join('');
const layerVertexMain = (n) => Array.from({ length: n }, (_, k) => `vSeisLayer${k} = seisLayer${k};\n`).join('');
const layerFragment = (n) => Array.from({ length: n }, (_, k) =>
  `varying float vSeisLayer${k};\nuniform sampler2D seisLut${k};\nuniform vec4 seisStyle${k};\n`).join('');
// seisStyle = (clim0, clim1, alpha * visible, unused); over-compositing of straight alpha.
const layerApply = (n) => Array.from({ length: n }, (_, k) => `{
  float value = vSeisLayer${k};
  if (seisStyle${k}.z > 0.0 && value > -1e38) {
    float t = clamp((value - seisStyle${k}.x) / max(seisStyle${k}.y - seisStyle${k}.x, 1e-20), 0.0, 1.0);
    vec4 c = texture2D(seisLut${k}, vec2((floor(t * 255.0 + 0.5) + 0.5) / 256.0, 0.5));
    float a = c.a * seisStyle${k}.z;
    float outA = a + diffuseColor.a * (1.0 - a);
    if (outA > 0.0) diffuseColor.rgb = (c.rgb * a + diffuseColor.rgb * diffuseColor.a * (1.0 - a)) / outA;
    diffuseColor.a = outA;
  }
}
`).join('');

// A values texture: the scaled value (-1: none) back to data units, then the cmap.
const TEXTURE_VALUES = `{
  float scaled = texture2D(map, vMapUv).r;
  if (scaled < -0.5) discard;
  float value = seisTexRange.x + scaled * (seisTexRange.y - seisTexRange.x);
  float t = clamp((value - seisTexClim.x) / max(seisTexClim.y - seisTexClim.x, 1e-20), 0.0, 1.0);
  diffuseColor *= texture2D(seisTexLut, vec2((floor(t * 255.0 + 0.5) + 0.5) / 256.0, 0.5));
}`;

// flat: the normal of the triangle itself, from how the position changes between pixels
const lightApply = (direction, flat) => `{
  vec3 n = normalize(${flat ? 'cross(dFdx(vSeisView), dFdy(vSeisView))' : 'vSeisNormal'});
  vec3 v = normalize(vSeisView);
  if (dot(n, v) < 0.0) n = -n;  // two-sided: the visible side faces the viewer
  vec3 l = normalize(${direction});
  float d = max(dot(n, l), 0.0);
  float s = d > 0.0 ? pow(max(dot(n, normalize(l + v)), 0.0), seisShininess) : 0.0;
  gl_FragColor.rgb = seisLightColor * (gl_FragColor.rgb * (seisAmbient + seisDiffuse * d)
                                       + seisSpecular * seisSpecularOn * s);
}`;

// Lines: each segment is a screen-aligned quad `width` pixels wide. At the ends of a polyline
// it is extended by half the width and cut round by the fragment shader; inside a polyline
// segments simply meet (round joins there would overlap the neighbors of short segments and
// show as beads). Segments behind the camera are trimmed in view space first.
const LINE_VERTEX = `
attribute vec2 corner;  // x: 0 start, 1 end; y: -1 / 1 side
attribute vec3 lineStart, lineEnd;
attribute vec4 colorStart, colorEnd;
attribute vec2 caps;      // 1: this end is an end of the polyline (round cap)
uniform vec2 resolution;  // drawing buffer pixels
uniform float lineWidth;  // drawing buffer pixels
uniform float sceneWidth; // > 0: the width in scene units instead (scales with the view)
varying vec4 vColorStart, vColorEnd;
varying vec4 vLine;       // (along, across, length) * w and w: screen-linear after division
varying float vHalf;      // half width in pixels * w
#include <common>
#include <logdepthbuf_pars_vertex>
#include <clipping_planes_pars_vertex>
void trim(inout vec4 start, inout vec4 end) {
  float near = -0.5 * projectionMatrix[3][2] / projectionMatrix[2][2];
  float a = (near - start.z) / (end.z - start.z);
  end.xyz = mix(start.xyz, end.xyz, a);
}
void main() {
  vColorStart = colorStart;
  vColorEnd = colorEnd;
  vec4 start = modelViewMatrix * vec4(lineStart, 1.0);
  vec4 end = modelViewMatrix * vec4(lineEnd, 1.0);
  if (projectionMatrix[2][3] == -1.0) {  // perspective
    if (start.z < 0.0 && end.z >= 0.0) trim(start, end);
    else if (end.z < 0.0 && start.z >= 0.0) trim(end, start);
  }
  vec4 clipStart = projectionMatrix * start, clipEnd = projectionMatrix * end;
  vec2 screenStart = clipStart.xy / clipStart.w * resolution * 0.5;
  vec2 screenEnd = clipEnd.xy / clipEnd.w * resolution * 0.5;
  vec2 d = screenEnd - screenStart;
  float len = length(d);
  vec2 dir = len > 1e-6 ? d / len : vec2(1.0, 0.0);
  vec2 normal = vec2(-dir.y, dir.x);
  // the projected width at this end: scene width * (pixels per scene unit at its depth)
  vec4 here = corner.x < 0.5 ? clipStart : clipEnd;
  float half_ = sceneWidth > 0.0 ? max(0.5, sceneWidth * projectionMatrix[1][1] * resolution.y * 0.25 / here.w)
                                 : lineWidth * 0.5;
  float extend = half_ * (corner.x < 0.5 ? caps.x : caps.y);
  float along = corner.x < 0.5 ? -extend : len + extend;
  vec2 offset = normal * corner.y * half_ + dir * (corner.x < 0.5 ? -extend : extend);
  vec4 clip = corner.x < 0.5 ? clipStart : clipEnd;
  clip.xy += offset / (resolution * 0.5) * clip.w;
  gl_Position = clip;
  vLine = vec4(vec3(along, corner.y * half_, len) * clip.w, clip.w);
  vHalf = half_ * clip.w;
  vec4 mvPosition = corner.x < 0.5 ? start : end;
  #include <clipping_planes_vertex>
  #include <logdepthbuf_vertex>
}`;
const LINE_FRAGMENT = `
uniform vec3 diffuse;
uniform float opacity, useColors;
varying vec4 vColorStart, vColorEnd;
varying vec4 vLine;
varying float vHalf;
#include <common>
#include <logdepthbuf_pars_fragment>
#include <clipping_planes_pars_fragment>
void main() {
  #include <logdepthbuf_fragment>
  #include <clipping_planes_fragment>
  vec3 line = vLine.xyz / vLine.w;
  float along = line.x, len = line.z, half_ = vHalf / vLine.w;
  float d = along < 0.0 ? length(vec2(along, line.y)) : along > len ? length(vec2(along - len, line.y)) : abs(line.y);
  if (d > half_) discard;
  vec4 color = useColors > 0.5 ? mix(vColorStart, vColorEnd, clamp(along / max(len, 1e-6), 0.0, 1.0))
                               : vec4(diffuse, 1.0);
  if (color.a <= 0.001) discard;
  gl_FragColor = vec4(color.rgb, color.a * opacity);
  #include <colorspace_fragment>
}`;

// Weighted blended order-independent transparency (McGuire & Bavoil 2013), see
// GeovoxViewer._renderBlended: with SEIS_OIT defined, a translucent fragment adds its weighted
// premultiplied color to attachment 0 (rgb; alpha keeps the product of 1 - alpha) and its
// weight to attachment 1.
const OIT_DECLARE = '#ifdef SEIS_OIT\nlayout(location = 1) out highp vec4 seisOitWeight;\n#endif\n';
const OIT_TAIL = `
#ifdef SEIS_OIT
  {
    float a = gl_FragColor.a;
    float w = clamp(a * max(1e-2, 3e3 * pow(1.0 - gl_FragCoord.z, 3.0)), 1e-2, 3e3);
    gl_FragColor = vec4(gl_FragColor.rgb * a * w, a);
    seisOitWeight = vec4(a * w, 0.0, 0.0, a);
  }
#endif
`;

// Make a material able to draw into the blended-transparency targets (SEIS_OIT).
export function oitReady(material) {
  if (material.userData.oit) return;
  material.userData.oit = true;
  const previous = material.onBeforeCompile;
  material.onBeforeCompile = (shader, renderer) => {
    previous?.call(material, shader, renderer);
    shader.fragmentShader = OIT_DECLARE + shader.fragmentShader.replace(/}\s*$/, OIT_TAIL + '}\n');
  };
  const key = material.customProgramCacheKey.bind(material);
  material.customProgramCacheKey = () => key() + '-oit';
  material.needsUpdate = true;
}

// Scene units per sample of the first axis (the axis scales of the view).
const scaleVector = new THREE.Vector3();
const sceneScale = (object) => scaleVector.setFromMatrixScale(object.matrixWorld).x;

// The size of a point or the width of a line on screen, in CSS pixels, at `world` (a point
// of the scene): fixed, or scaled with the view (units 'samples').
export function markPixels(object, world, camera, height) {
  const { units, width, size } = object.userData;
  const value = object.isLines ? width : size;
  if (units !== 'samples') return value;
  const depth = -world.clone().applyMatrix4(camera.matrixWorldInverse).z;
  return value * sceneScale(object) * camera.projectionMatrix.elements[5] * height / 2 / Math.max(depth, 1e-9);
}

export function lineObject(positions, segments) {
  const geometry = new THREE.InstancedBufferGeometry();
  geometry.setAttribute('corner', new THREE.Float32BufferAttribute([0, -1, 1, -1, 1, 1, 0, 1], 2));
  geometry.setIndex([0, 1, 2, 0, 2, 3]);
  const m = segments.length / 2;
  const start = new Float32Array(m * 3), end = new Float32Array(m * 3);
  for (let s = 0; s < m; s++) {
    start.set(positions.subarray(segments[2 * s] * 3, segments[2 * s] * 3 + 3), s * 3);
    end.set(positions.subarray(segments[2 * s + 1] * 3, segments[2 * s + 1] * 3 + 3), s * 3);
  }
  geometry.setAttribute('lineStart', new THREE.InstancedBufferAttribute(start, 3));
  geometry.setAttribute('lineEnd', new THREE.InstancedBufferAttribute(end, 3));
  const caps = new Float32Array(m * 2);
  for (let s = 0; s < m; s++) {
    caps[2 * s] = s === 0 || segments[2 * s] !== segments[2 * s - 1] ? 1 : 0;
    caps[2 * s + 1] = s === m - 1 || segments[2 * s + 1] !== segments[2 * s + 2] ? 1 : 0;
  }
  geometry.setAttribute('caps', new THREE.InstancedBufferAttribute(caps, 2));
  geometry.setAttribute('colorStart', new THREE.InstancedBufferAttribute(new Float32Array(m * 4), 4));
  geometry.setAttribute('colorEnd', new THREE.InstancedBufferAttribute(new Float32Array(m * 4), 4));
  geometry.instanceCount = m;
  // the vertices, for picking and the camera fit
  geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  geometry.boundingSphere = new THREE.Sphere();
  new THREE.Box3().setFromBufferAttribute(geometry.attributes.position).getBoundingSphere(geometry.boundingSphere);
  const material = new THREE.ShaderMaterial({
    vertexShader: LINE_VERTEX, fragmentShader: LINE_FRAGMENT,
    side: THREE.DoubleSide,  // quads face the screen; a mirrored scene (z down) flips their winding
    clipping: true,
    uniforms: { diffuse: { value: new THREE.Color() }, opacity: { value: 1 }, useColors: { value: 0 },
      lineWidth: { value: 2 }, sceneWidth: { value: 0 }, resolution: { value: new THREE.Vector2(1, 1) } },
  });
  // three's Material-like fields used by style() and the page
  Object.defineProperty(material, 'color', { get: () => material.uniforms.diffuse.value });
  const object = new THREE.Mesh(geometry, material);
  object.isLines = true;
  object.frustumCulled = false;
  object.raycast = () => {};  // picked in screen space (GeovoxViewer.pickAt)
  object.userData.segments = segments;
  object.onBeforeRender = (renderer) => {
    renderer.getDrawingBufferSize(material.uniforms.resolution.value);
    material.uniforms.lineWidth.value = object.userData.width * renderer.getPixelRatio();
    material.uniforms.sceneWidth.value = object.userData.units === 'samples' ? object.userData.width * sceneScale(object) : 0;
  };
  return object;
}

export class GeometryLayer {
  constructor(meta, group, light, pane) {
    this.meta = { ...meta };
    this.group = group;
    this.light = light;
    this.specularOn = { value: 1 };
    this.pane = pane;
    this.mesh = null;  // a mesh's own arrays: { positions, index, uv }
    this.layers = new Map();  // name -> { meta, values, lut: DataTexture, style: { value: Vector4 } }
    this.object = null;
    this.controller = null;
    this.error = null;
    this.loading = null;
    this.changed = new Map();  // arrays to read again (update_arrays): part -> version
    this.latest = null;        // meta of the latest update
    this.updating = null;
  }

  // before: something to wait for with what was read, so that objects come in their order
  load(before = null) {
    if (this.object || this.loading) return this.loading;
    const controller = this.controller = new AbortController();
    this.error = null;
    const task = this._load(controller.signal, before).catch((error) => {
      if (!controller.signal.aborted) this.error = error.message;
    }).finally(() => {
      if (this.loading === task) this.loading = null;
      reportProgress(this, null);
    });
    this.loading = task;
    return task;
  }

  // Meshes keep the arrays as they came: positions, triangles, uv. Values or colors per triangle
  // need corners of their own: then every triangle gets three vertices (`corners`).
  _onCorners(array, width, perFace = false) {
    if (!this.corners) return array;
    const { index } = this.mesh;
    const out = new array.constructor(index.length * width);
    for (let k = 0; k < width; k++) {
      if (perFace) {
        for (let c = k, i = k; c < out.length; i += width, c += 3 * width) {
          out[c] = out[c + width] = out[c + 2 * width] = array[i];
        }
      } else for (let i = 0, c = k; i < index.length; i++, c += width) out[c] = array[index[i] * width + k];
    }
    return out;
  }

  _meshGeometry() {
    this.corners = !!this.meta.per_face || [...this.layers.values()].some((layer) => layer.meta.per_face);
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.BufferAttribute(this._onCorners(this.mesh.positions, 3), 3));
    if (!this.corners) geometry.setIndex(new THREE.BufferAttribute(this.mesh.index, 1));
    if (this.mesh.uv) geometry.setAttribute('uv', new THREE.BufferAttribute(this._onCorners(this.mesh.uv, 2), 2));
    return geometry;
  }

  // smooth over shared vertices, also where every triangle has its own
  _normals(geometry) {
    const normals = this._onCorners(vertexNormals(this.mesh.positions, this.mesh.index), 3);
    const { normal } = geometry.attributes;
    if (!normal) geometry.setAttribute('normal', new THREE.BufferAttribute(normals, 3));
    else {
      normal.array.set(normals);
      normal.needsUpdate = true;
    }
  }

  // New triangles, or values per triangle for the first time: the same object with another geometry.
  // The material stays, as another one would be compiled again, unless the layers changed (newMaterial).
  _rebuildMesh(lut = null, newMaterial = false) {
    const { geometry, material } = this.object;
    this.object.geometry = this._meshGeometry();
    geometry.dispose();
    if (newMaterial) {
      this.object.material = this._meshMaterial(this.object.geometry);
      material.dispose();
    } else this._shadingArrays(this.object.geometry);
    if (this.edgeLines) this._edges(true);
    this.style({}, lut);
  }

  async _load(signal, before) {
    const meta = this.meta;
    const name = meta.name || meta.id;
    reportProgress(this, { name, loaded: 0, total: meta.nbytes });
    const bytes = await readGeometry(meta, signal, this.pane,
      (loaded) => reportProgress(this, { name, loaded, total: meta.nbytes }));
    const lut = meta.values ? await fetchLut(meta.cmap) : null;
    const layers = await Promise.all((meta.layers ?? []).map((m) => this._readLayer(m, signal)));
    await before;
    if (signal.aborted) return;
    const { count, triangles, channels } = meta;
    const colored = meta.per_face ? triangles : count;  // as many colors or values
    const positions = new Float32Array(bytes.buffer, 0, count * 3);
    const indices = new Uint32Array(bytes.buffer, positions.byteLength, triangles * 3 + (meta.segments ?? 0) * 2);
    let offset = positions.byteLength + indices.byteLength;
    this.colors = new Uint8Array(bytes.buffer, offset, colored * channels);
    offset += Math.ceil(this.colors.byteLength / 4) * 4;
    this.values = meta.values && !meta.texture ? new Float32Array(bytes.buffer, offset, colored) : null;
    offset += this.values?.byteLength ?? 0;
    this.attributes = Object.fromEntries(meta.attributes.map((key) => {
      const values = new Float32Array(bytes.buffer, offset, count);
      offset += values.byteLength;
      return [key, values];
    }));

    if (triangles) this.mesh = { positions, index: indices, uv: null };
    if (meta.texture) {
      this.mesh.uv = new Float32Array(bytes.buffer, offset, count * 2);
      offset += count * 8;
      const [h, w] = meta.texture.shape;
      this._setTexture(bytes.slice(offset, offset + 4 * h * w));
      if (lut) this._textureLut(lut);
    }
    for (const layer of layers) this.layers.set(layer.meta.name, layer);
    if (meta.kind === 'lines') {
      this.object = lineObject(positions, indices);
    } else if (triangles) {
      const geometry = this._meshGeometry();
      this.object = new THREE.Mesh(geometry, this._meshMaterial(geometry));
    } else {
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
      this.object = new THREE.Points(geometry, new THREE.PointsMaterial({ sizeAttenuation: false }));
    }
    this.object.userData.geometryId = meta.id;
    this.style({}, lut);
    this.group.add(this.object);
  }

  // Mesh texture (meta.texture): values as half floats scaled to their range (filterable
  // everywhere; NaN = -1, not drawn), colored per pixel by the cmap; or an RGBA image.
  _setTexture(bytes) {
    const { kind, shape: [h, w], interp } = this.meta.texture;
    let texture = this.texture;
    if (kind === 'values') {
      const values = this.textureValues = new Float32Array(bytes.buffer, bytes.byteOffset, h * w);
      const [lo, hi] = this.meta.range ?? [0, 1];
      const half = texture?.image.data ?? new Uint16Array(h * w);
      const span = Math.max(hi - lo, 1e-30);
      for (let i = 0; i < half.length; i++) {
        half[i] = THREE.DataUtils.toHalfFloat(Number.isFinite(values[i]) ? (values[i] - lo) / span : -1);
      }
      texture ??= new THREE.DataTexture(half, w, h, THREE.RedFormat, THREE.HalfFloatType);
      this.textureUniforms ??= { seisTexRange: { value: new THREE.Vector2() }, seisTexClim: { value: new THREE.Vector2() },
        seisTexLut: { value: new THREE.DataTexture(new Uint8Array(1024), 256, 1, THREE.RGBAFormat, THREE.UnsignedByteType) } };
      this.textureUniforms.seisTexLut.value.colorSpace = THREE.SRGBColorSpace;
      this.textureUniforms.seisTexRange.value.set(lo, hi);
    } else if (texture) {
      texture.image.data.set(bytes);
    } else {
      texture = new THREE.DataTexture(bytes, w, h, THREE.RGBAFormat, THREE.UnsignedByteType);
      texture.colorSpace = THREE.SRGBColorSpace;
    }
    texture.magFilter = texture.minFilter = interp === 'nearest' ? THREE.NearestFilter : THREE.LinearFilter;
    texture.generateMipmaps = false;
    texture.needsUpdate = true;
    this.texture = texture;
  }

  _textureLut(table) {
    const lut = this.textureUniforms?.seisTexLut.value;
    if (!lut) return;
    lut.image.data.set(table);
    lut.needsUpdate = true;
  }

  // The value of a values texture at a (u, v) of the mesh (nearest texel).
  textureValue(uv) {
    if (!this.textureValues || !uv) return null;
    const [h, w] = this.meta.texture.shape;
    const x = Math.min(w - 1, Math.max(0, Math.floor(uv.x * w))), y = Math.min(h - 1, Math.max(0, Math.floor(uv.y * h)));
    return finiteValue(this.textureValues[y * w + x]);
  }

  // what a mesh material reads besides positions, uv and colors: layer values and normals
  _shadingArrays(geometry) {
    for (let k = 0; k < MAX_MESH_LAYERS; k++) geometry.deleteAttribute('seisLayer' + k);
    [...this.layers.values()].forEach((layer, k) => geometry.setAttribute('seisLayer' + k, new THREE.BufferAttribute(
      this._onCorners(layer.values, 1, layer.meta.per_face), 1)));
    if (this._shading() !== 'smooth') geometry.deleteAttribute('normal');
    else if (!geometry.hasAttribute('normal')) this._normals(geometry);
  }

  // Lines have no area to take a normal from: a wireframe is always lit smoothly.
  _shading() {
    const { lighting, flat_shading, wireframe } = this.meta;
    return !lighting ? 'none' : flat_shading && !wireframe ? 'flat' : 'smooth';
  }

  _meshMaterial(geometry) {
    // Pulled slightly forward by a constant (no slope factor: steep meshes like faults
    // would poke through slices): a mesh lying in a slice plane also covers the slice
    // intersection lines there instead of z-fighting with them.
    const material = new THREE.MeshBasicMaterial({
      side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 0, polygonOffsetUnits: -4 });
    this._shadingArrays(geometry);
    const layers = [...this.layers.values()];
    const n = layers.length;
    const lit = this.meta.lighting, flat = this._shading() === 'flat';
    const textured = this.meta.texture?.kind;
    if (this.texture) material.map = this.texture;
    if (!lit && !n && textured !== 'values') return material;
    const direction = this.meta.dynamic_light ? 'seisHeadlight' : 'seisFixedLight';
    material.onBeforeCompile = (shader) => {
      if (lit) Object.assign(shader.uniforms, this.light, { seisSpecularOn: this.specularOn });
      layers.forEach((layer, k) => {
        shader.uniforms['seisLut' + k] = { value: layer.lut };
        shader.uniforms['seisStyle' + k] = layer.style;
      });
      if (textured === 'values') Object.assign(shader.uniforms, this.textureUniforms);
      let vertex = shader.vertexShader
        .replace('#include <common>', '#include <common>\n' + (lit ? LIGHT_VARYINGS(flat) : '') + layerVertex(n))
        .replace('#include <project_vertex>', '#include <project_vertex>\n' + layerVertexMain(n)
          + (lit ? (flat ? '' : 'vSeisNormal = normalMatrix * normal;\n') + 'vSeisView = -mvPosition.xyz;' : ''));
      let fragment = shader.fragmentShader
        .replace('#include <common>', '#include <common>\n' + (lit ? LIGHT_VARYINGS(flat) + LIGHT_FRAGMENT : '') + layerFragment(n)
          + (textured === 'values' ? 'uniform vec2 seisTexRange, seisTexClim;\nuniform sampler2D seisTexLut;\n' : ''))
        .replace('#include <map_fragment>', textured === 'values' ? TEXTURE_VALUES : '#include <map_fragment>')
        .replace('#include <color_fragment>', '#include <color_fragment>\n' + layerApply(n));
      if (lit) fragment = fragment.replace('#include <colorspace_fragment>',
        '#include <colorspace_fragment>\n' + lightApply(direction, flat));
      shader.vertexShader = vertex;
      shader.fragmentShader = fragment;
    };
    material.customProgramCacheKey = () => `seis-${lit ? direction : 'unlit'}-${flat ? 'flat-' : ''}${n}-${textured}`;
    return material;
  }

  style(patch, lut) {
    const { dynamic_light } = this.meta, shading = this._shading();
    const { interp, ...rest } = patch;
    Object.assign(this.meta, rest);
    if (interp && this.meta.texture) this.meta.texture = { ...this.meta.texture, interp };
    if (!this.object) return;
    if (this.object.isMesh && (shading !== this._shading()
        || (this.meta.lighting && dynamic_light !== this.meta.dynamic_light))) {
      this.object.material.dispose();
      this.object.material = this._meshMaterial(this.object.geometry);
    }
    const { material, geometry } = this.object;
    const { color, opacity, size, visible, channels, clim } = this.meta;
    const count = this.meta.per_face ? this.meta.triangles : this.meta.count;
    this.object.visible = visible;
    material.opacity = opacity;
    Object.assign(this.object.userData, { units: this.meta.units, size, width: this.meta.width,
      labels: this.meta.labels, labelAnchors: this.meta.label_anchors, showLabels: this.meta.show_labels,
      edl: !!this.meta.edl });
    if (this.object.isPoints) {
      material.size = size;
      // three draws attenuated points size * (drawing height / 2) / depth pixels: a size in
      // scene units needs the projection's focal factor as well
      material.sizeAttenuation = this.meta.units === 'samples';
      this.object.onBeforeRender = (renderer, scene, camera) => {
        material.size = material.sizeAttenuation
          ? size * sceneScale(this.object) * camera.projectionMatrix.elements[5] : size;
      };
    }
    if (this.object.isLines) material.uniforms.opacity.value = opacity;
    if (this.object.isMesh && !this.object.isLines) {
      material.wireframe = !!this.meta.wireframe;
      this._edges();
    }
    const vertexValues = this.meta.values && !this.meta.texture;
    const colored = !!(channels || this.meta.values || this.meta.texture);
    material.color.copy(colored ? new THREE.Color(0xffffff) : linearColor(color));
    if (!this.object.isLines) material.vertexColors = !!(channels || vertexValues);  // lines: segment attributes
    this.specularOn.value = colored ? 0 : 1;  // highlights would wash out data colors
    if (this.texture) {
      if (lut) this._textureLut(lut);
      this.textureUniforms?.seisTexClim.value.set(...clim);
      const filter = this.meta.texture.interp === 'nearest' ? THREE.NearestFilter : THREE.LinearFilter;
      if (this.texture.magFilter !== filter) {
        this.texture.magFilter = this.texture.minFilter = filter;
        this.texture.needsUpdate = true;
      }
    }
    if ((lut && vertexValues) || (channels && !geometry.hasAttribute('color'))) {
      const width = lut ? 4 : channels;
      let data = new Float32Array(count * width);
      const source = lut ?? this.colors, { values } = this;
      const low = clim?.[0], span = lut ? Math.max(clim[1] - low, 1e-20) : 1;
      let translucent = false;
      for (let i = 0, at = 0; i < count; i++, at += width) {
        let j = i * channels, seen = true;
        if (lut) {
          const value = values[i];
          if (Number.isNaN(value)) continue;  // not drawn
          j = Math.round(Math.min(1, Math.max(0, (value - low) / span)) * 255) * 4;
          seen = Number.isFinite(value);
        }
        data[at] = LINEAR[source[j]];
        data[at + 1] = LINEAR[source[j + 1]];
        data[at + 2] = LINEAR[source[j + 2]];
        if (width === 4) {
          const alpha = seen ? source[j + 3] : 0;
          data[at + 3] = alpha / 255;
          translucent ||= alpha > 0 && alpha < 255;
        }
      }
      this.hasTranslucentColors = translucent;
      if (this.object.isLines) this._lineColors(data, width);
      else if (this.mesh) data = this._onCorners(data, width, this.meta.per_face);
      const previous = geometry.getAttribute('color');
      if (this.object.isLines) {
        // per-vertex colors live in the segment attributes
      } else if (previous) {
        previous.array.set(data);
        previous.needsUpdate = true;
      } else {
        geometry.setAttribute('color', new THREE.BufferAttribute(data, width));
      }
    }
    if (this.object.isLines) material.uniforms.useColors.value = colored ? 1 : 0;
    material.transparent = opacity < 1 || this.hasTranslucentColors === true;
    material.depthWrite = !material.transparent;
    material.alphaTest = 0.001;
    material.needsUpdate = true;
  }

  // Line colors: the vertex colors at both ends of each segment (RGBA).
  _lineColors(data, width) {
    const { segments } = this.object.userData;
    const geometry = this.object.geometry;
    const a = geometry.getAttribute('colorStart'), b = geometry.getAttribute('colorEnd');
    for (let s = 0; s < segments.length / 2; s++) {
      for (const [attribute, vertex] of [[a, segments[2 * s]], [b, segments[2 * s + 1]]]) {
        for (let c = 0; c < 4; c++) attribute.array[s * 4 + c] = c < width ? data[vertex * width + c] : 1;
      }
    }
    a.needsUpdate = b.needsUpdate = true;
  }

  async _readLayer(meta, signal) {
    const [bytes, table] = await Promise.all([
      readGeometry(this.meta, signal, this.pane, () => {}, meta), fetchLut(meta.cmap)]);
    const values = new Float32Array(bytes.buffer, 0, bytes.length / 4);
    for (let i = 0; i < values.length; i++) if (!Number.isFinite(values[i])) values[i] = NO_VALUE;
    const lut = new THREE.DataTexture(table.slice(), 256, 1, THREE.RGBAFormat, THREE.UnsignedByteType);
    lut.colorSpace = THREE.SRGBColorSpace;
    lut.needsUpdate = true;
    const layer = { meta: { ...meta }, values, lut, style: { value: new THREE.Vector4() } };
    this._styleLayer(layer);
    return layer;
  }

  _styleLayer(layer, patch = {}, table = null) {
    Object.assign(layer.meta, patch);
    const { clim, alpha, visible } = layer.meta;
    layer.style.value.set(clim[0], clim[1], visible ? alpha : 0, 0);
    if (table) {
      layer.lut.image.data.set(table);
      layer.lut.needsUpdate = true;
    }
  }

  // Layer set changed: a new material binds the layer attributes, textures and uniforms
  // (three caches the program by its key, so this does not recompile for the same count).
  _syncLayerMeta() {
    this.meta.layers = [...this.layers.values()].map((layer) => layer.meta);
    if (this.object?.isMesh && this.mesh && this.corners !== (!!this.meta.per_face || this.meta.layers.some((m) => m.per_face))) {
      this._rebuildMesh(this.meta.values ? cachedLut(this.meta.cmap) : null, true);
    } else if (this.object?.isMesh) {
      this.object.material.dispose();
      this.object.material = this._meshMaterial(this.object.geometry);
      this.style({});
    }
  }

  // Add or replace a layer (values from the server); style the browser changed is kept
  // unless given explicitly.
  async setLayer(meta, explicit = []) {
    const previous = this.layers.get(meta.name)?.meta;
    if (previous) {
      for (const key of ['cmap', 'clim', 'alpha', 'visible']) {
        if (!explicit.includes(key)) meta[key] = previous[key];
      }
    }
    if (!this.object) {  // not loaded: the layer is read with the object
      this.meta.layers = [...(this.meta.layers ?? []).filter((m) => m.name !== meta.name), meta];
      return;
    }
    if (!previous && this.layers.size >= MAX_MESH_LAYERS) {
      throw new Error(`a mesh has at most ${MAX_MESH_LAYERS} layers`);
    }
    const layer = await this._readLayer(meta, this.controller?.signal);
    if (!this.object) return;
    this.layers.get(meta.name)?.lut.dispose();
    this.layers.set(meta.name, layer);  // a replaced layer keeps its place in the order
    this._syncLayerMeta();
  }

  removeLayer(name) {
    if (!this.object) {
      this.meta.layers = (this.meta.layers ?? []).filter((m) => m.name !== name);
      return;
    }
    const layer = this.layers.get(name);
    if (!layer) return;
    layer.lut.dispose();
    this.layers.delete(name);
    this._syncLayerMeta();
  }

  // Restyle a loaded layer: { name, cmap, clim, alpha, visible }; table = the new cmap's LUT.
  styleLayer({ name, ...patch }, table) {
    const layer = this.layers.get(name);
    if (layer) this._styleLayer(layer, patch, table);
    else {
      const meta = (this.meta.layers ?? []).find((m) => m.name === name);
      if (meta) Object.assign(meta, patch);
    }
    this.meta.layers = this.object ? [...this.layers.values()].map((l) => l.meta) : this.meta.layers;
  }

  // update_arrays: replace arrays of the loaded object in place (meta: the new version). One
  // read at a time; versions that come in the meantime are read together, so frames may be
  // skipped, but every changed array ends up at its latest version.
  updateArrays(meta, parts) {
    this.latest = meta;
    for (const part of parts) this.changed.set(part, meta.version);
    this.updating ??= this._readChanges().finally(() => { this.updating = null; });
    return this.updating;
  }

  async _readChanges() {
    for (let failures = 0; this.changed.size;) {
      const meta = this.latest, parts = [...this.changed.keys()];
      try {
        await this._replaceArrays(meta, parts);
      } catch (error) {
        if (this.object) {
          if (this.latest === meta) {  // else replaced on the server while it was read
            if (++failures > 3) throw error;  // still in `changed`: the next update reads them
            await new Promise((resolve) => { setTimeout(resolve, 200 * failures); });
          }
          continue;
        }
      }
      if (!this.object) {  // unloaded: loading it again reads the latest version
        this._changed(this.latest);
        this.changed.clear();
      }
      for (const [part, version] of this.changed) if (version <= meta.version) this.changed.delete(part);
    }
  }

  // what an update of arrays may change of the meta; the style is this page's own
  _changed({ version, range, count, triangles, nbytes }) {
    Object.assign(this.meta, { version, range, count, triangles, nbytes });
  }

  async _replaceArrays(meta, parts) {
    const { count, channels, triangles } = meta;
    const colored = meta.per_face ? triangles : count;
    const nbytes = (part) => ({ positions: 12 * count, faces: 12 * triangles, colors: channels * colored,
      values: 4 * colored, uv: 8 * count, texture: 4 * (meta.texture?.shape[0] * meta.texture?.shape[1]) }[part] ?? 4 * count);
    const read = await Promise.all(parts.map((name) =>
      readGeometry(meta, this.controller?.signal, this.pane, () => {}, null, { name, nbytes: nbytes(name) })));
    if (!this.object) return;
    this._changed(meta);
    const lut = this.meta.values ? cachedLut(this.meta.cmap) ?? await fetchLut(this.meta.cmap) : null;
    if (!this.object) return;
    if (this.mesh && (parts.includes('faces') || (this.corners && (parts.includes('positions') || parts.includes('uv'))))) {
      parts.forEach((name, k) => {
        const { buffer } = read[k];
        if (name === 'positions') this.mesh.positions = new Float32Array(buffer);
        else if (name === 'faces') this.mesh.index = new Uint32Array(buffer);
        else if (name === 'uv') this.mesh.uv = new Float32Array(buffer);
        else if (name === 'values') this.values = new Float32Array(buffer);
        else if (name === 'colors') this.colors = read[k];
        else if (name === 'texture') this._setTexture(read[k]);
      });
      this._rebuildMesh(lut);
      return;
    }
    const geometry = this.object.geometry;
    parts.forEach((name, k) => {
      const bytes = read[k];
      if (name === 'positions') {
        const positions = geometry.attributes.position;
        positions.array.set(new Float32Array(bytes.buffer, 0, count * 3));
        positions.needsUpdate = true;
        if (this.object.isLines) this._lineEnds();
        if (geometry.hasAttribute('normal')) this._normals(geometry);
        geometry.boundingBox = null;
        if (this.object.isLines) {
          new THREE.Box3().setFromBufferAttribute(positions).getBoundingSphere(geometry.boundingSphere);
        } else {
          geometry.computeBoundingSphere();
        }
      } else if (name === 'values') {
        this.values = new Float32Array(bytes.buffer);
      } else if (name === 'uv') {
        geometry.attributes.uv.array.set(new Float32Array(bytes.buffer, 0, count * 2));
        geometry.attributes.uv.needsUpdate = true;
      } else if (name === 'texture') {
        this._setTexture(bytes);
      } else if (name === 'colors') {
        this.colors.set(bytes);
        if (!this.object.isLines) geometry.deleteAttribute('color');  // style() builds it again
      } else {
        this.attributes[name.slice('attribute:'.length)]?.set(new Float32Array(bytes.buffer, 0, count));
      }
    });
    if (parts.includes('values') || parts.includes('colors')) {
      this.style({}, lut);
    }
  }

  // Mesh edges over the faces (meta.edges): line segments drawn a little toward the camera,
  // so the faces (pulled forward themselves, see _meshMaterial) do not hide them.
  _edges(rebuild = false) {
    const want = this.meta.edges && !this.meta.wireframe;
    if (this.edgeLines && !want) {
      this.object.remove(this.edgeLines);
      this.edgeLines.geometry.dispose();
      this.edgeLines.material.dispose();
      this.edgeLines = null;
    }
    if (!want) return;
    if (!this.edgeLines || rebuild) {
      const { positions, index } = this.mesh;
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute('position', this.corners ? new THREE.BufferAttribute(positions, 3)
        : this.object.geometry.attributes.position);
      geometry.setIndex(new THREE.BufferAttribute(triangleEdges(index, positions.length / 3), 1));
      if (this.edgeLines) {
        this.edgeLines.geometry.dispose();
        this.edgeLines.geometry = geometry;
      } else {
        const material = new THREE.LineBasicMaterial();
        material.onBeforeCompile = (shader) => {
          shader.vertexShader = shader.vertexShader.replace('#include <project_vertex>',
            '#include <project_vertex>\ngl_Position.z -= 2e-5 * gl_Position.w;');
        };
        this.edgeLines = new THREE.LineSegments(geometry, material);
        this.edgeLines.raycast = () => {};
        this.object.add(this.edgeLines);
      }
    }
    const material = this.edgeLines.material;
    material.color.copy(linearColor(this.meta.edge_color ?? [0.13, 0.13, 0.13]));
    material.opacity = this.meta.opacity;
    material.transparent = this.meta.opacity < 1;
  }

  // Lines: segment end points from the vertex positions.
  _lineEnds() {
    const { segments } = this.object.userData;
    const geometry = this.object.geometry, positions = geometry.attributes.position.array;
    const start = geometry.getAttribute('lineStart'), end = geometry.getAttribute('lineEnd');
    for (let s = 0; s < segments.length / 2; s++) {
      for (let c = 0; c < 3; c++) {
        start.array[3 * s + c] = positions[3 * segments[2 * s] + c];
        end.array[3 * s + c] = positions[3 * segments[2 * s + 1] + c];
      }
    }
    start.needsUpdate = end.needsUpdate = true;
  }

  pickPoint(index) {
    return Object.fromEntries(Object.entries(this.attributes)
      .map(([name, values]) => [name, finiteValue(values[index])]));
  }

  remove() {
    this.controller?.abort();
    this.loading = null;
    if (!this.object) return;
    this.group.remove(this.object);
    this.object.geometry.dispose();
    this.object.material.dispose();
    this.object = null;
    for (const layer of this.layers.values()) layer.lut.dispose();
    this.layers.clear();
    this.texture?.dispose();
    this.textureUniforms?.seisTexLut.value.dispose();
    this.texture = this.textureUniforms = this.textureValues = null;
    this.values = this.colors = this.attributes = this.mesh = null;
  }
}
