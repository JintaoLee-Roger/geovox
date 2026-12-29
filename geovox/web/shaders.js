// GLSL of the slices, the volume rendering and the screen passes.

export const VERT = /* glsl */ `
uniform int uAxis;
uniform float uIndex;
out vec3 vData;
#include <clipping_planes_pars_vertex>
void main() {
  vData = position;
  if (uAxis == 0) vData.x = uIndex; else if (uAxis == 1) vData.y = uIndex; else vData.z = uIndex;
  vec4 mvPosition = modelViewMatrix * vec4(position, 1.0);
  #include <clipping_planes_vertex>
  gl_Position = projectionMatrix * mvPosition;
}`;

// Composite of the blended translucent objects (see GeovoxViewer._renderBlended).
export const OIT_FRAGMENT = `uniform sampler2D tAccum, tWeight;
varying vec2 vUv;
void main() {
  vec4 accum = texture2D(tAccum, vUv);
  float reveal = accum.a;  // product of (1 - alpha)
  if (reveal > 0.9999) discard;
  vec3 color = accum.rgb / max(texture2D(tWeight, vUv).r, 1e-5);
  gl_FragColor = vec4(color, 1.0 - reveal);
  #include <colorspace_fragment>
}`;

// Eye-dome lighting of points (see GeovoxViewer._renderEdl): log depth differences to 8
// neighbors at a radius of ~1.4 pixels.
export const EDL_FRAGMENT = `uniform sampler2D tColor, tDepth;
uniform vec2 texel;
uniform float near, far, strength, radius;
varying vec2 vUv;
float logDepth(float d) { return log2(near * far / (far - d * (far - near))); }
void main() {
  vec4 color = texture2D(tColor, vUv);
  if (color.a < 0.5) discard;
  float d = logDepth(texture2D(tDepth, vUv).r);
  float sum = 0.0;
  for (int i = 0; i < 8; i++) {
    float angle = float(i) * 0.785398;
    float n = texture2D(tDepth, vUv + vec2(cos(angle), sin(angle)) * radius * texel).r;
    if (n < 1.0) sum += max(0.0, d - logDepth(n));
  }
  gl_FragColor = vec4(color.rgb * exp(-sum / 8.0 * 300.0 * strength), 1.0);
  #include <colorspace_fragment>
}`;

// Codes of u1 textures: 0 = no value. Interpolated with its neighbors it would make a value up,
// so next to a sample without one the nearest sample counts.
const HOLES = /* glsl */ `
float nearest2(highp sampler2D t, vec2 uv) {
  ivec2 n = textureSize(t, 0);
  return texelFetch(t, clamp(ivec2(floor(uv * vec2(n))), ivec2(0), n - 1), 0).r;
}
float nearest3(highp sampler3D t, vec3 p) {
  ivec3 n = textureSize(t, 0);
  return texelFetch(t, clamp(ivec3(floor(p * vec3(n))), ivec3(0), n - 1), 0).r;
}
bool hole2(highp sampler2D t, vec2 uv) {
  ivec2 n = textureSize(t, 0), at = ivec2(floor(uv * vec2(n) - 0.5));
  for (int i = 0; i < 4; i++) {
    if (texelFetch(t, clamp(at + ivec2(i & 1, i >> 1), ivec2(0), n - 1), 0).r == 0.0) return true;
  }
  return false;
}
bool hole3(highp sampler3D t, vec3 p) {
  ivec3 n = textureSize(t, 0), at = ivec3(floor(p * vec3(n) - 0.5));
  for (int i = 0; i < 8; i++) {
    if (texelFetch(t, clamp(at + ivec3(i & 1, (i >> 1) & 1, i >> 2), ivec3(0), n - 1), 0).r == 0.0) return true;
  }
  return false;
}`;

// Volume rendering (update_scene volume): rays through the box of the volume, in sample
// indices, sample the texture of the layer (volume.js); its cmap colors them and a ramp over the clim
// range gives the opacity. Front to back, stopped by the depth of what is drawn before (slices,
// opaque objects) and by the clip planes.
export const VOLUME_DEFAULTS = { enabled: false, layer: null, mode: 'blend', opacity: [0.5, 1], symmetric: null,
  invert: false, density: 0.1, steps: 1 };
export const MAX_CLIP = 7;
export const VOLUME_VERTEX = `
out vec3 vLocal;
void main() {
  vLocal = position;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}`;
// Where a value lies in clim, 0..1, as the colormap shows it. log: by log(value); a clim that
// starts at or below 0 starts at 1/1000 of its top (colorbar.js logLow says the same).
export const COLOR_AT = `
float colorAt(vec2 clim, float v, bool lg) {
  if (lg) {
    float lo = clim.x > 0.0 ? clim.x : clim.y * 1e-3;
    if (clim.y <= 0.0 || clim.y <= lo) return 0.0;
    return clamp(log(max(v, lo) / lo) / log(clim.y / lo), 0.0, 1.0);
  }
  return clamp((v - clim.x) / max(clim.y - clim.x, 1e-20), 0.0, 1.0);
}`;

export const MAX_CONTOURS = 4;  // sets of contour lines of a layer or mesh (fields.MAX_CONTOURS)
// How much a pixel belongs to a contour line, 0 to 1. phase: a whole number on a line; w: how much it
// changes per pixel (fwidth); width: of the line, in pixels. Where nothing changes there is no line,
// and where the lines are closer than a few pixels they fade instead of covering everything.
export const CONTOUR_AT = `
float contourAt(float phase, float w, float width) {
  if (!(w > 1e-7)) return 0.0;
  float px = abs(fract(phase - 0.5) - 0.5) / w;
  return (1.0 - smoothstep(width * 0.5 - 0.5, width * 0.5 + 0.5, px)) * (1.0 - smoothstep(0.25, 0.7, w));
}`;

export const VOLUME_FRAGMENT = `
precision highp float;
precision highp sampler3D;
uniform highp sampler3D uVol, uFirst;
uniform vec2 uQ, uClim, uRamp;
uniform sampler2D uLut;
uniform vec3 uOrigin, uSize, uCam;  // the box that is read
uniform vec3 uBrickLo, uBrickHi, uKeptOrigin, uKeptSize;  // what this brick draws, and what uVol has
uniform vec3 uFirstSize;  // samples covered by uFirst, a coarse picture for what is not read yet; 0: none
uniform float uStep, uDensity;
uniform bool uSym, uInvert, uHoles, uLog;
uniform bool uLogCodes;  // the codes are of log(value)
uniform int uMode;      // 0 blend, 1 mip (the largest along the ray), 2 iso (the first that reaches the ramp)
uniform mat3 uNormal;   // directions of the local samples to the view's
uniform sampler2D uDepth;
uniform vec2 uViewport;
uniform mat4 uLocalToView;
uniform float uNear, uFar;
uniform vec4 uClip[${MAX_CLIP}];
uniform int uClipCount;
in vec3 vLocal;
out vec4 fragColor;
${HOLES}
${COLOR_AT}
// what the ramp sees of a value: its place in clim, folded (symmetric) and turned (invert)
float rampOf(float t) {
  float u = uSym ? abs(2.0 * t - 1.0) : t;
  return uInvert ? 1.0 - u : u;
}
float valueOf(float code) {
  float v = uQ.x + (code - 1.0) * uQ.y;
  return uLogCodes ? exp(v) : v;
}
float rampAt(vec3 q) {  // at a point of this brick (local samples); no value: 0
  float code = texture(uVol, ((q - uKeptOrigin) / uKeptSize).zyx).r * 255.0;
  return code < 0.5 ? 0.0 : rampOf(colorAt(uClim, valueOf(code), uLog));
}
vec3 colorOf(float t) { return texture(uLut, vec2((floor(t * 255.0 + 0.5) + 0.5) / 256.0, 0.5)).rgb; }
void main() {
  vec3 dir = normalize(vLocal - uCam);
  vec3 lo = uOrigin - 0.5, hi = lo + uSize;
  vec3 inv = 1.0 / dir;
  vec3 ta = (lo - uCam) * inv, tb = (hi - uCam) * inv;
  vec3 tmin = min(ta, tb), tmax = max(ta, tb);
  float t0 = max(max(max(tmin.x, tmin.y), tmin.z), 0.0);
  float t1 = min(min(tmax.x, tmax.y), tmax.z);
  // what is drawn before: its view depth along the ray (view z is linear in t)
  float d = texture(uDepth, gl_FragCoord.xy / uViewport).r;
  if (d < 1.0) {
    float zOpaque = uNear * uFar / (uFar - d * (uFar - uNear));
    float z0 = -(uLocalToView * vec4(uCam, 1.0)).z, dz = -(uLocalToView * vec4(dir, 0.0)).z;
    if (dz > 1e-9) t1 = min(t1, (zOpaque - z0) / dz);
  }
  if (t1 <= t0) discard;
  float scale = length((uLocalToView * vec4(dir, 0.0)).xyz);  // view units per sample along the ray
  vec4 acc = vec4(0.0);
  float dt = max(uStep, (t1 - t0) / 16383.0);
  int n = max(1, int((t1 - t0) / dt + 0.5));  // steps with their middle inside
  // those of them in this brick; two bricks agree on the plane between them, so each step is in one
  ta = (uBrickLo - uCam) * inv;
  tb = (uBrickHi - uCam) * inv;
  tmin = min(ta, tb);
  tmax = max(ta, tb);
  float b0 = max(max(tmin.x, tmin.y), tmin.z), b1 = min(min(tmax.x, tmax.y), tmax.z);
  if (b1 <= max(b0, 0.0)) discard;
  int first = b0 <= t0 ? 0 : int(ceil((b0 - t0) / dt - 0.5));
  int last = b1 >= t1 ? n : min(n, int(ceil((b1 - t0) / dt - 0.5)));
  float most = -1.0, mostT = 0.0;  // mip
  float before = -1.0;             // iso: the ramp at the step before, -1: none
  for (int i = first; i < last; i++) {
    if (acc.a > 0.98) break;
    vec3 p = uCam + dir * (t0 + (float(i) + 0.5) * dt);
    bool kept = true;
    for (int c = 0; c < ${MAX_CLIP}; c++) {
      if (c >= uClipCount) break;
      if (dot(uClip[c].xyz, p) + uClip[c].w < 0.0) kept = false;
    }
    if (!kept) {
      before = -1.0;
      continue;
    }
    vec3 at = ((p - uKeptOrigin) / uKeptSize).zyx;
    float r = texture(uVol, at).r;
    if (uHoles && hole3(uVol, at)) r = nearest3(uVol, at);
    float code = r * 255.0;
    if (code < 0.5 && uFirstSize.x > 0.0) code = texture(uFirst, ((p - lo) / uFirstSize).zyx).r * 255.0;
    if (code < 0.5) {  // no value
      before = -1.0;
      continue;
    }
    float t = colorAt(uClim, valueOf(code), uLog);
    float u = rampOf(t);
    if (uMode == 1) {
      if (u > most) {
        most = u;
        mostT = t;
      }
      continue;
    }
    if (uMode == 2) {
      if (u < uRamp.x) {
        before = u;
        continue;
      }
      // the surface between this step and the one before; lit from the eye by the ramp's gradient
      float f = before < 0.0 ? 0.0 : clamp((uRamp.x - before) / max(u - before, 1e-6), 0.0, 1.0);
      vec3 q = p - dir * dt * (1.0 - f);
      vec3 g = vec3(rampAt(q + vec3(1, 0, 0)) - rampAt(q - vec3(1, 0, 0)), rampAt(q + vec3(0, 1, 0)) - rampAt(q - vec3(0, 1, 0)),
                    rampAt(q + vec3(0, 0, 1)) - rampAt(q - vec3(0, 0, 1)));
      vec3 eye = normalize((uLocalToView * vec4(dir, 0.0)).xyz);
      float lit = length(g) > 1e-6 ? abs(dot(normalize(uNormal * g), eye)) : 1.0;
      acc = vec4(colorOf(t) * (0.35 + 0.65 * lit) + 0.12 * pow(lit, 30.0), 1.0);
      break;
    }
    float a = smoothstep(uRamp.x, max(uRamp.y, uRamp.x + 1e-4), u) * uDensity;
    a = 1.0 - pow(1.0 - clamp(a, 0.0, 0.999), dt);  // density per sample, for this step
    if (a <= 0.0) continue;
    vec3 c = colorOf(t);
    acc.rgb += (1.0 - acc.a) * a * c;
    acc.a += (1.0 - acc.a) * a;
  }
  if (uMode == 1 && most >= 0.0) acc = vec4(colorOf(mostT), smoothstep(uRamp.x, max(uRamp.y, uRamp.x + 1e-4), most));
  if (acc.a < 0.002) discard;
  gl_FragDepth = uMode == 1 ? 1.0 - most : 0.0;  // among several bricks the largest is in front (volume.js byDepth)
  fragColor = vec4(acc.rgb / acc.a, acc.a);
}`;

// A target drawn before, over the canvas.
export const OVER_FRAGMENT = `
uniform sampler2D tColor;
varying vec2 vUv;
void main() {
  gl_FragColor = texture2D(tColor, vUv);
}`;

// Clipping (update_scene clip): a box of sample ranges and/or one plane; what lies outside
// is not drawn, slices (unless slices: false), points, lines and meshes alike.
export const CLIP_DEFAULTS = { enabled: false, x: null, y: null, z: null, plane: false, point: null,
  normal: [1, 0, 0], slices: true };

// layers: their metas; RGBA layers (encoding 'rgba') show stored colors, no colormap
export function fragShader(layers, sliceAxes) {
  let decl = '', body = '', funcs = '';
  // Contour lines of a layer's values, drawn whatever its alpha. s: its sample here. A line needs values
  // on both sides (fwidth of the valid flag), and the derivatives are taken in every pixel.
  const contours = (k, s) => `
    if (uVis${k} && uContour${k}[0].w > 0.5) {
      float v = smooth${k}(uv, pc, ${s}.x), changes = fwidth(v), gap = fwidth(${s}.y);
      if (${s}.y > 0.5 && gap == 0.0 && !(uExcpt${k} && atMin(${s}.x, uClim${k}.x, ${s}.z))) {
        for (int i = 0; i < ${MAX_CONTOURS}; i++) {
          vec4 line = uContour${k}[i];
          if (line.w < 0.5) break;
          float m = contourAt(v * line.x + line.y, changes * line.x, line.z * uPixels);
          col = mix(col, uContourColor${k}[i], m);
          alpha = mix(alpha, 1.0, m);
        }
      }
    }`;
  for (let k = 0; k < layers.length; k++) {
    const rgba = layers[k].encoding === 'rgba';
    decl += `
uniform highp sampler3D uPrev${k};
uniform highp sampler2D uFull${k};
uniform sampler2D uLut${k};
uniform vec2 uPrevQ${k}, uFullQ${k};  // what a code stands for: qlo, qscale
uniform bool uPrevOn${k}, uFullOn${k};  // there is one of this layer
uniform vec4 uFullRead${k};  // of a slice still being read: whole lines, the lines up to y are there up to z; w: 0 all, 1 rows, 2 columns
uniform int uPrevMode${k};  // 0 raw, 1 u1 codes, 2 code space (q2 float16, u2 as float32)
uniform int uFullMode${k};
uniform bool uPrevHoles${k}, uFullHoles${k};  // u1 codes: some samples have no value
uniform vec2 uClim${k};
uniform float uAlpha${k};
uniform bool uExcpt${k};
uniform bool uAdd${k};  // added to those below (blend 'add') instead of over them
uniform bool uLog${k};  // colors by log(value) (norm 'log')
uniform bool uVis${k};
uniform vec4 uContour${k}[${MAX_CONTOURS}];  // 1 / interval, phase of 0, width (CSS px), 1: there is one
uniform vec3 uContourColor${k}[${MAX_CONTOURS}];`;
    // (value, valid, quantization step): codes are dequantized, u1 code 0 / NaN = invalid
    funcs += `
bool use${k}() { return useFull && uFullOn${k} && isRead(uFullRead${k}); }
vec3 samp${k}(vec2 uv, vec3 pc) {
  bool useFull = use${k}();
  vec2 q = useFull ? uFullQ${k} : uPrevQ${k};
  vec3 s = vec3(0.0, 0.0, q.y);
  if (!useFull && !(uPrevOn${k} && inPreview)) return vec3(0.0, float(uZero), q.y);
  float r = useFull ? texture(uFull${k}, uv).r : texture(uPrev${k}, pc).r;
  int mode = useFull ? uFullMode${k} : uPrevMode${k};
  if (mode == 1) {
    if (useFull ? uFullHoles${k} && hole2(uFull${k}, uv) : uPrevHoles${k} && hole3(uPrev${k}, pc)) {
      r = useFull ? nearest2(uFull${k}, uv) : nearest3(uPrev${k}, pc);
    }
    float c = r * 255.0;
    if (c >= 0.5) s.xy = vec2(q.x + (c - 1.0) * q.y, 1.0);
  } else {
    if (nanBits(r)) r = useFull ? nearest2(uFull${k}, uv) : nearest3(uPrev${k}, pc);  // a neighbor has no value
    if (!nanBits(r)) s.xy = vec2(mode == 2 ? q.x + r * q.y : r, 1.0);
  }
  return s;
}
// for contour lines: linear between the samples of the slice, also in a layer shown sample by sample
float smooth${k}(vec2 uv, vec3 pc, float here) {
  if (!use${k}()) return here;
  vec2 g = clamp(uv * uFullN - 0.5, vec2(0.0), uFullN - 1.0), t = fract(g);
  vec2 p = (floor(g) + 0.5) / uFullN, q = (min(floor(g) + 1.0, uFullN - 1.0) + 0.5) / uFullN;
  vec3 a = samp${k}(p, pc), b = samp${k}(vec2(q.x, p.y), pc), c = samp${k}(vec2(p.x, q.y), pc), d = samp${k}(q, pc);
  return min(min(a.y, b.y), min(c.y, d.y)) < 0.5 ? here : mix(mix(a.x, b.x, t.x), mix(c.x, d.x, t.x), t.y);
}
vec4 color${k}(vec2 uv, vec3 pc) {
  vec4 c = vec4(0.0);
  if (use${k}()) c = texture(uFull${k}, uv);
  else if (uPrevOn${k} && inPreview) c = texture(uPrev${k}, pc);
  return c;
}`;
    if (rgba && k === 0) {
      body += `
  vec4 c0 = color0(uv, pc);
  float alpha = uVis0 ? c0.a * uAlpha0 : 0.0;${layers[0].translucent ? '' : `
  hole = uVis0 && uAlpha0 >= 1.0 && alpha < 1.0;`}
  vec3 col = c0.rgb * alpha;`;
    } else if (rgba) {
      body += `
  if (uVis${k}) {
    vec4 c = color${k}(uv, pc);
    float a = c.a * uAlpha${k};
    col = uAdd${k} ? col + c.rgb * a : mix(col, c.rgb, a);
    alpha = mix(alpha, 1.0, a);
  }`;
    } else if (k === 0) {
      body += `
  vec3 s0 = samp0(uv, pc);
  hole = uVis0 && uAlpha0 >= 1.0 && !uExcpt0 && s0.y < 0.5;
  float alpha = uVis0 && s0.y > 0.5 && !(uExcpt0 && atMin(s0.x, uClim0.x, s0.z)) ? uAlpha0 : 0.0;
  vec3 col = lut(uLut0, uClim0, s0.x, uLog0).rgb * alpha;
${contours(0, 's0')}`;
    } else {
      body += `
  if (uVis${k}) {
    vec3 s = samp${k}(uv, pc);
    if (s.y > 0.5 && !(uExcpt${k} && atMin(s.x, uClim${k}.x, s.z))) {
      vec4 c = lut(uLut${k}, uClim${k}, s.x, uLog${k});
      float a = c.a * uAlpha${k};
      col = uAdd${k} ? col + c.rgb * a : mix(col, c.rgb, a);
      alpha = mix(alpha, 1.0, a);
    }
${contours(k, 's')}
  }`;
    }
  }
  return /* glsl */ `
precision highp float;
precision highp sampler3D;
uniform int uAxis;
uniform vec3 uShape;
uniform vec3 uPShape;
uniform vec3 uPOrigin;  // sample of the preview's first texel (its region)
uniform float uStride;
uniform float uSliceIdx[${sliceAxes.length}];
uniform float uSliceVisible[${sliceAxes.length}];
uniform bool uUseFull;
bool useFull;          // here: inside the slice that was read (the clip box may have grown)
vec2 cell;             // here: (column, row) of the loaded slice
bool inPreview;        // the preview has data here (it may be one of another region)
uniform bool uShowLines;
uniform float uLineWidth;
uniform float uPixels;  // drawing buffer pixels per CSS pixel
uniform vec3 uLineColor;
uniform bool uHighlight;
uniform bool uZero;     // shown without previews: 0 where nothing was read yet
uniform bool uWaiting;  // no preview of the base yet: an empty plane shows where it is
uniform float uFullF;  // decimation factor of the loaded 2D slice
uniform vec2 uFullN;   // its (cols, rows)
uniform vec3 uBg;      // background (display color)
uniform vec2 uFullO;   // full-resolution (col, row) of its first sample (a window of the plane)
in vec3 vData;
out vec4 fragColor;
#include <clipping_planes_pars_fragment>
${decl}
${HOLES}

// bit test: D3D (ANGLE on Windows) may optimize isnan() away
bool nanBits(float v) { return (floatBitsToUint(v) & 0x7fffffffu) > 0x7f800000u; }

// "value <= clim min" with a tolerance of 1/1000 quantization step: dequantized
// codes carry ~1e-6 relative GPU error, which would make label 0 vs clim 0 flicker
bool atMin(float v, float lo, float step) { return v <= lo + 1e-3 * step; }

// whether a slice that is still being read has a value here
${COLOR_AT}
${CONTOUR_AT}

bool isRead(vec4 read) {
  vec2 line = read.w < 1.5 ? cell.yx : cell;
  return read.w < 0.5 || line.x < read.x - 0.5 || (line.x < read.y - 0.5 && line.y < read.z - 0.5);
}

vec4 lut(sampler2D l, vec2 clim, float v, bool lg) {
  return texture(l, vec2((colorAt(clim, v, lg) * 255.0 + 0.5) / 256.0, 0.5));
}
${funcs}

float lineAt(float c, float w, float idx) {
  float hw = uLineWidth * 0.5;
  w = max(w, 1e-6);
  return 1.0 - smoothstep(max(0.0, hw - 0.5) * w, (hw + 0.5) * w, abs(c - idx));
}

float lineMask(vec3 fw) {
  float m = 0.0;
  ${sliceAxes.map((axis, slot) => {
    const c = 'xyz'[axis];
    return `if (uAxis != ${axis} && uSliceVisible[${slot}] > 0.5) m = max(m, lineAt(vData.${c}, fw.${c}, uSliceIdx[${slot}]));`;
  }).join('\n  ')}
  return m;
}

bool edgeMask(vec3 fw) {
  for (int b = 0; b < 3; b++) {
    if (b == uAxis) continue;
    float c = b == 0 ? vData.x : (b == 1 ? vData.y : vData.z);
    float n = b == 0 ? uShape.x : (b == 1 ? uShape.y : uShape.z);
    float w = b == 0 ? fw.x : (b == 1 ? fw.y : fw.z);
    if (min(abs(c + 0.5), abs(c - (n - 0.5))) < 1.5 * w) return true;
  }
  return false;
}

// thick border shown on the slice under the cursor in drag mode
float highlightMask(vec3 fw) {
  float m = 0.0;
  for (int b = 0; b < 3; b++) {
    if (b == uAxis) continue;
    float c = b == 0 ? vData.x : (b == 1 ? vData.y : vData.z);
    float n = b == 0 ? uShape.x : (b == 1 ? uShape.y : uShape.z);
    float w = b == 0 ? fw.x : (b == 1 ? fw.y : fw.z);
    float d = min(abs(c + 0.5), abs(c - (n - 0.5)));
    m = max(m, 1.0 - smoothstep(3.0 * w, 4.0 * w, d));
  }
  return max(m, 0.12);
}

void main() {
  vec3 fw = fwidth(vData);  // derivatives in uniform control flow
  #include <clipping_planes_fragment>
  vec2 ij;  // (col, row) in full-resolution index space
  if (uAxis == 0) ij = vec2(vData.z, vData.y);
  else if (uAxis == 1) ij = vec2(vData.z, vData.x);
  else ij = vec2(vData.y, vData.x);
  cell = (ij - uFullO) / uFullF;
  useFull = uUseFull && all(greaterThan(cell, vec2(-0.51))) && all(lessThan(cell, uFullN));
  vec2 uv = (cell + 0.5) / uFullN;
  vec3 at = (vData - uPOrigin) / uStride;
  inPreview = all(greaterThanEqual(at, vec3(-0.51))) && all(lessThanEqual(at, uPShape));
  vec3 pc = ((at + 0.5) / uPShape).zyx;
  bool hole = false;  // an opaque base without a value (or an opaque color) here
${body}
  if (alpha <= 0.0) {  // nothing to show here
    if (uWaiting && edgeMask(fw)) fragColor = vec4(0.5, 0.5, 0.5, 1.0);
    else discard;
    return;
  }
  if (hole) {  // drawn in the opaque pass: a translucent overlay goes over the background
    col = mix(uBg, col / alpha, alpha);
    alpha = 1.0;
  }
  col /= alpha;
  if (uShowLines) col = mix(col, uLineColor, lineMask(fw));
  if (uHighlight) col = mix(col, vec3(1.0, 0.85, 0.1), highlightMask(fw));
  fragColor = vec4(col, alpha);
}`;
}
