// The sky. Each date has its own: palette, clouds, and land are all drawn from the date itself,
// so a morning always looks the same when you return to it.
//
// By default an old city stands on the horizon. Other people may prefer the hills and sea that are under it.
//
// Looking up (`tilt` 1) turns the same sky into the plain night behind World.
//
// `light` runs 0 (before dawn) → 1 (first glow, still dark enough for pale text) → 2 (day).

import { buildScaled } from "./city.js";

const linear = (hex) => Float32Array.from([1, 3, 5], (i) => Math.pow(parseInt(hex.slice(i, i + 2), 16) / 255, 2.2));

const PALETTES = [
  // dawn: zenith, middle, low, glow · day: zenith, middle, low · land
  { dawn: ["#121a38", "#3d355f", "#d2705a", "#ffc37c"], day: ["#a9c9e2", "#dfe7e6", "#fde3c0"], land: "#5d7f93" },
  { dawn: ["#171a40", "#48356b", "#cc6684", "#ffb49c"], day: ["#b9c9ea", "#ebe3ec", "#ffdcd2"], land: "#7a7fa3" },
  { dawn: ["#0c2140", "#22506c", "#6f9f9f", "#f7df9e"], day: ["#9fcbe0", "#d6e9e6", "#f8efcb"], land: "#4f8893" },
  { dawn: ["#1a1430", "#54284a", "#cf5131", "#ffa850"], day: ["#b4c6df", "#eadfdc", "#ffd3a6"], land: "#8c6f7c" },
  { dawn: ["#0b2536", "#1c525f", "#5fae9e", "#ffdcab"], day: ["#a5d3d8", "#dcece2", "#fdeccf"], land: "#4c8a86" },
  { dawn: ["#1b1d45", "#4b4785", "#b187bd", "#ffcfc0"], day: ["#bcc8ee", "#e6e2f3", "#fde2da"], land: "#7b84b0" },
  { dawn: ["#181d2e", "#454357", "#b88a5a", "#ffe09c"], day: ["#bccbd6", "#e8e6da", "#fbe6b4"], land: "#808a86" },
  { dawn: ["#131c29", "#30455a", "#7c929e", "#ecd0ab"], day: ["#b2c4cf", "#dbe3e4", "#f3e8d6"], land: "#6a8390" },
].map((p) => ({ ...p, _dawn: p.dawn.map(linear), _day: p.day.map(linear), _land: linear(p.land) }));

const VERTEX = "attribute vec2 p; void main() { gl_Position = vec4(p, 0.0, 1.0); }";

const FRAGMENT = `
precision highp float;
uniform vec2 uSize; uniform vec2 uOrigin; uniform float uSeed, uLight, uTime, uLand, uClouds, uSunX, uDetail, uTilt, uCity;
uniform sampler2D uTown;
uniform vec3 uDawn0, uDawn1, uDawn2, uDawn3, uDay0, uDay1, uDay2, uLandColor;

float hash(vec2 p) { vec3 q = fract(vec3(p.xyx) * 0.1031); q += dot(q, q.yzx + 33.33); return fract((q.x + q.y) * q.z); }
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
}
float fbm(vec2 p) { float v = 0.0, a = 0.5; for (int i = 0; i < 5; i++) { v += a * noise(p); p = p * 2.03 + 17.0; a *= 0.5; } return v; }
float ridge(float x, float n) {
  float s = uSeed * 91.0 + n * 37.0;
  return noise(vec2(x * (1.1 + n * 0.55) + s, s)) * 0.62 + noise(vec2(x * (3.1 + n) + s, 3.0)) * 0.26 + noise(vec2(x * 9.0 + s, 9.0)) * 0.08 + noise(vec2(x * 28.0 + s, 5.0)) * 0.025;
}

// How much of a row of buildings covers this point. size is its height, in screen heights.
vec4 town(float x, float y, float size, float shift) {
  if (y > size) return vec4(0.0);
  return texture2D(uTown, vec2(x / (size * 8.0) + shift, 1.0 - max(y, 0.004) / size));
}

vec3 sky(vec2 uv, float aspect, float horizon, vec2 sun, out float glow) {
  float h = clamp((uv.y - horizon) / (1.0 - horizon), 0.0, 1.0);
  float dawn = smoothstep(0.0, 1.0, uLight), day = smoothstep(1.0, 2.0, uLight);
  vec3 night = mix(vec3(0.0105, 0.0165, 0.040), vec3(0.0030, 0.0050, 0.0150), pow(h, 0.55));
  vec3 rise = mix(uDawn2, uDawn1, smoothstep(0.0, 0.26, h));
  rise = mix(rise, uDawn0, smoothstep(0.12, 0.72, h));
  // Early light stays pressed to the horizon and climbs as the page fills.
  float reach = mix(26.0, 4.2, dawn);
  vec3 c = mix(night, rise, clamp(dawn * (exp(-h * reach) * 1.25 + dawn * dawn * 0.82), 0.0, 1.0));
  vec2 d = (uv - sun) * vec2(aspect, 1.0);
  glow = exp(-length(d * vec2(0.62, 1.5)) * mix(6.5, 3.4, dawn)) * smoothstep(0.02, 0.9, uLight);
  c = mix(c, uDawn3, clamp(glow * 0.95 * dawn, 0.0, 1.0) * (1.0 - smoothstep(0.1, 0.55, h) * 0.85));
  vec3 full = mix(uDay2, uDay1, smoothstep(0.0, 0.34, h));
  full = mix(full, uDay0, smoothstep(0.2, 1.05, h));
  full = mix(full, vec3(1.0, 0.95, 0.84), glow * 0.75);
  return mix(c, full, day);
}

// The Milky Way, faint enough to read over.
vec3 river(vec2 p, out float dense) {
  vec2 along = vec2(0.896, 0.444);
  vec2 q = vec2(dot(p, along), dot(p, vec2(-along.y, along.x)) - 0.02);
  float bend = q.y + 0.05 * sin(q.x * 2.3 + 0.6);
  float cloud = fbm(q * vec2(2.6, 5.2) + 7.3);
  float fine = fbm(q * vec2(8.0, 13.0) + cloud * 2.0);
  float body = exp(-bend * bend / 0.020) * (0.45 + 0.95 * cloud);
  float core = exp(-bend * bend / 0.0040) * exp(-pow(q.x - 0.22, 2.0) / 0.22);
  float lane = smoothstep(0.42, 0.72, fbm(vec2(q.x * 3.4 + 2.0, bend * 15.0) + fine * 0.9)) * exp(-pow(bend + 0.012, 2.0) / 0.0032);
  dense = clamp(body * 1.2 + core, 0.0, 1.4) * (1.0 - lane * 0.85);
  vec3 cool = vec3(0.16, 0.30, 0.74), warm = vec3(1.0, 0.70, 0.42), rose = vec3(0.70, 0.22, 0.50);
  vec3 c = cool * body * (0.25 + fine * 1.1) * 0.125 + warm * core * (0.18 + fine * 1.35) * 0.20;
  c += rose * smoothstep(0.55, 0.85, fbm(q * vec2(5.0, 7.0) + 31.0)) * body * 0.07;
  return c * (1.0 - lane * 0.8);
}

vec3 grains(vec2 p, float size, float amount, float salt) {
  vec2 g = p * size; vec2 cell = floor(g);
  float r = hash(cell + salt);
  float b = pow(hash(cell + salt + 40.0), 4.0);
  vec2 at = vec2(hash(cell + salt + 9.0), hash(cell + salt + 23.0)) * 0.6 + 0.2;
  float d = smoothstep(0.10 + b * 0.16, 0.0, length(fract(g) - at)) * step(1.0 - amount, r);
  float twinkle = 0.82 + 0.18 * sin(uTime * (0.5 + r) + r * 6283.0);
  return mix(vec3(0.70, 0.80, 1.0), vec3(1.0, 0.86, 0.70), hash(cell + salt + 3.0)) * d * twinkle * (0.12 + b);
}

void main() {
  vec2 uv = (gl_FragCoord.xy - uOrigin) / uSize;
  float aspect = uSize.x / uSize.y;
  float x = uv.x * aspect;
  float horizon = mix(0.17, -0.12, uTilt);
  float dawn = smoothstep(0.0, 1.0, uLight), day = smoothstep(1.0, 2.0, uLight);
  vec2 sun = vec2(uSunX, horizon + mix(-0.10, 0.012, dawn) + day * 0.135);
  float glow = 0.0;
  float h = max(0.0, (uv.y - horizon) / (1.0 - horizon));
  vec3 c = vec3(0.0);

  if (uTilt < 0.999) {
    c = sky(uv, aspect, horizon, sun, glow);

    // Stars, gone by first light.
    if (uDetail > 0.5 && uLight < 0.75) {
      vec2 g = gl_FragCoord.xy / 4.0; vec2 cell = floor(g);
      float r = hash(cell + floor(uSeed * 900.0));
      float bright = pow(hash(cell + 71.0), 5.0);
      float point = smoothstep(0.16 + bright * 0.34, 0.0, length(fract(g) - 0.5)) * step(0.9978, r);
      float twinkle = 0.8 + 0.2 * sin(uTime * 0.9 + r * 62830.0);
      // They thin out behind the words.
      float clear = mix(mix(0.28, 1.0, smoothstep(0.24, 0.40, abs(uv.x - 0.5))), 0.0, uTilt);
      c += vec3(0.78, 0.85, 1.0) * point * twinkle * (0.10 + bright * 0.85) * clear * (1.0 - smoothstep(0.05, 0.75, uLight)) * smoothstep(0.03, 0.3, h);
    }

    // Long flat clouds, lit from beneath.
    float band = fbm(vec2(x * 1.15 + uTime * 0.0045 + uSeed * 40.0, uv.y * 6.5 + uSeed * 13.0) + fbm(vec2(x * 1.7, uv.y * 9.0) + uSeed * 7.0) * 0.9);
    float cloud = smoothstep(0.66 - uClouds * 0.2, 1.06 - uClouds * 0.2, band) * smoothstep(0.0, 0.08, h) * (1.0 - smoothstep(0.35, 0.95, h) * 0.75);
    vec3 lit = mix(mix(uDawn1 * 0.5, mix(uDawn2, uDawn3, 0.35), exp(-h * 5.5)), vec3(1.0, 0.975, 0.95), day);
    c = mix(c, lit, cloud * mix(0.05 + 0.55 * dawn * exp(-h * 2.4), 0.62, day));
  }

  if (uTilt > 0.001) {
    vec2 p = (uv - 0.5) * vec2(aspect, 1.0);
    float dense;
    vec3 deep = mix(vec3(0.0100, 0.0135, 0.0360), vec3(0.0036, 0.0050, 0.0165), pow(h, 0.6)) + river(p, dense) * 0.22;
    deep += grains(p, 95.0, 0.040, 0.0) * 0.20 + grains(p + 3.0, 190.0, 0.05, 60.0) * 0.12;
    deep *= smoothstep(-0.02, 0.22, h) * 0.75 + 0.25;
    c = mix(c, deep, uTilt);
  }

  // The sun itself.
  vec2 sd = (uv - sun) * vec2(aspect, 1.0);
  float disc = 1.0 - smoothstep(0.030, 0.0325, length(sd));
  c = mix(c, mix(vec3(1.0, 0.74, 0.42), vec3(1.0, 0.985, 0.93), day), disc * smoothstep(0.55, 1.0, uLight));

  float foot = uv.y - horizon + 0.17;
  float dusk = 1.0 - max(dawn, day);
  if (uCity > 0.5 && uLand < 0.5) {
    if (foot < 0.275) {
      vec3 far = sky(vec2(uv.x, horizon + 0.012), aspect, horizon, sun, glow);
      // Three rows of city. The nearest is the roofs around you.
      vec3 ink = mix(mix(vec3(0.0020, 0.0030, 0.0078), uDawn1 * 0.085, dawn), uLandColor * 0.52, day);
      float a = town(x, foot - 0.120, 0.150, uSeed).r;
      c = mix(c, mix(mix(far, ink, 0.40 + dusk * 0.20), far, smoothstep(0.06, 0.0, foot - 0.120) * 0.45), a);
      a = town(x, foot - 0.060, 0.190, uSeed * 3.7).g;
      c = mix(c, mix(mix(far, ink, 0.62 + dusk * 0.18), far, smoothstep(0.075, 0.0, foot - 0.060) * 0.36), a);
      vec4 roofs = town(x, foot, 0.262, uSeed * 7.3);
      c = mix(c, mix(far, ink, 0.885 + dusk * 0.075), roofs.b);
      // Lamps go out one by one as it gets light.
      float awake = smoothstep(0.0, 0.09, roofs.a - 0.22 - uLight * 0.95);
      if (awake > 0.001 && roofs.b > 0.001) {
        float glowing = town(x, foot + 0.002, 0.262, uSeed * 7.3).a;
        c += vec3(1.0, 0.50, 0.16) * awake * roofs.b * 0.34 * (0.75 + 0.25 * glowing) * (0.94 + 0.06 * sin(uTime * 0.7 + x * 40.0));
      }
    }
  } else if (uLand < 0.5) {
    vec3 far = sky(vec2(uv.x, horizon + 0.012), aspect, horizon, sun, glow);
    // Hills, each nearer ridge holding less of the sky.
    for (int i = 0; i < 4; i++) {
      float n = float(i);
      float top = horizon + 0.075 - n * 0.050 + (ridge(x, n) - 0.5) * (0.15 - n * 0.012);
      vec3 near = mix(mix(vec3(0.0022, 0.0034, 0.0085), uDawn1 * 0.10, dawn), uLandColor * 0.62, day);
      vec3 body = mix(far, near, min(0.93, 0.42 + n * 0.17 + (1.0 - max(dawn, day)) * 0.25));
      body = mix(body, far, smoothstep(0.085, 0.0, uv.y - top + 0.17) * 0.30 * (1.0 - n * 0.2));
      c = mix(c, body, smoothstep(0.0016, -0.0016, uv.y - top));
    }
  } else {
    vec3 far = sky(vec2(uv.x, horizon + 0.012), aspect, horizon, sun, glow);
    // Open water: the sky again, broken by ripples.
    float level = horizon - 0.005;
    if (uv.y < level) {
      float depth = (level - uv.y) / level;
      float ripple = noise(vec2(x * mix(34.0, 7.0, depth) + uSeed * 9.0, (1.0 / (depth + 0.07)) * 9.0 + uTime * 0.22)) - 0.5;
      vec2 mirrored = vec2(uv.x + ripple * 0.022, level + (level - uv.y) * 1.5 + ripple * 0.05);
      float g2;
      vec3 water = sky(mirrored, aspect, horizon, sun, g2);
      float glint = exp(-pow((uv.x - sun.x + ripple * 0.05) * aspect / (0.045 + depth * 0.10), 2.0)) * smoothstep(-0.06, 0.42, ripple);
      water = water * mix(0.55, 0.90, day) + mix(uDawn3, vec3(1.0, 0.97, 0.88), day) * glint * 0.55 * dawn;
      c = mix(water, c, smoothstep(0.002, 0.0, level - uv.y));
    }
    if (uCity > 0.5) {
      // The same city from across the river.
      float a = town(x, uv.y - level, 0.178, uSeed).r;
      vec3 ink = mix(mix(vec3(0.0020, 0.0030, 0.0078), uDawn1 * 0.10, dawn), uLandColor * 0.6, day);
      vec3 stone = mix(mix(far, ink, 0.50 + dusk * 0.2), far, smoothstep(0.045, 0.0, uv.y - level) * 0.4);
      c = mix(c, stone, a * step(level, uv.y));
      if (uv.y < level) {
        float depth = (level - uv.y) / level;
        float sway = (noise(vec2(x * 30.0, depth * 60.0 - uTime * 0.25)) - 0.5) * (0.004 + depth * 0.03);
        c = mix(c, stone * 0.92, town(x + sway, (level - uv.y) * 1.15, 0.178, uSeed).r * 0.42 * (1.0 - depth * 0.7));
      }
    } else {
    // One low headland keeps the horizon from being a ruler line.
    float cape = horizon - 0.005 + max(0.0, ridge(x * 0.7, 1.0) - 0.42) * 0.17;
    vec3 rock = mix(far, mix(mix(vec3(0.002, 0.003, 0.008), uDawn1 * 0.12, dawn), uLandColor * 0.7, day), 0.72);
    c = mix(c, rock, step(level, uv.y) * smoothstep(0.0016, -0.0016, uv.y - cape));
    }
  }

  c = pow(max(c, 0.0), vec3(1.0 / 2.2));
  float grain = hash(gl_FragCoord.xy + fract(uSeed) * 61.0) - 0.5;
  c += grain * mix(0.016, 0.020, day);
  gl_FragColor = vec4(c, 1.0);
}`;

// Small seeded generator: same date, same numbers, on any machine.
function seeded(text) {
  let h = 2166136261;
  for (const ch of text) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
  return () => {
    h = Math.imul(h ^ (h >>> 15), 2246822507);
    h = Math.imul(h ^ (h >>> 13), 3266489909);
    h ^= h >>> 16;
    return (h >>> 0) / 4294967296;
  };
}

export function skyFor(date) {
  // Consecutive days step through the palettes, so neighbours never match.
  const day = Math.floor(Date.parse(`${date}T00:00:00Z`) / 86400000);
  const next = seeded(`afterimage:${date}`);
  next();
  return {
    palette: PALETTES[(((day * 3 + Math.floor(day / 8)) % 8) + 8) % 8],
    seed: next(),
    land: next() < 0.62 ? 0 : 1,
    clouds: 0.15 + next() * 0.85,
    sunX: 0.24 + next() * 0.52,
  };
}

let place = "city";
let smallMode = false;
/** What stands on the horizon: "city", "hills" (and, some mornings, the sea), or "plain" (CSS gradient, zero WebGL). */
export const horizon = () => place;
export function setPlace(name) { place = name === "hills" || name === "plain" ? name : "city"; }
export function setSmall(on) { smallMode = Boolean(on); }

/** Where the camera looks when it isn't looking up. */
const LEVEL = { tilt: 0 };

let drawn;
export class SkyPainter {
  constructor(canvas) {
    this.canvas = canvas;
    const gl = canvas.getContext("webgl", { antialias: false, powerPreference: "low-power" });
    if (!gl) return;
    const program = gl.createProgram();
    for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
        console.warn("Sky unavailable:", gl.getShaderInfoLog(shader));
        return;
      }
      gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const at = gl.getAttribLocation(program, "p");
    gl.enableVertexAttribArray(at);
    gl.vertexAttribPointer(at, 2, gl.FLOAT, false, 0, 0);
    this.at = (name) => (this.cache[name] ??= gl.getUniformLocation(program, name));
    this.cache = {};
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(4));
    this.gl = gl;
  }

  /** The city is only drawn once, and only if someone wants to see it. On 8 GB Macs it is built at half resolution and not retained. */
  raise(half = smallMode) {
    if (this.raised) return;
    this.raised = true;
    const gl = this.gl;
    const built = half ? buildScaled(0.5) : (drawn ??= buildScaled(1));
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, built.width, built.height, 0, gl.RGBA, gl.UNSIGNED_BYTE, built.data);
    gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  }

  /** Paint one sky into a rectangle measured in canvas pixels. */
  paint(sky, light, { x = 0, y = 0, w = this.canvas.width, h = this.canvas.height, time = 0, detail = 1, up = LEVEL, city = place === "city", small: half = smallMode } = {}) {
    const gl = this.gl;
    if (!gl) return false;
    if (city) this.raise(half);
    gl.viewport(x, y, w, h);
    gl.uniform2f(this.at("uSize"), w, h);
    gl.uniform2f(this.at("uOrigin"), x, y);
    gl.uniform1f(this.at("uSeed"), sky.seed);
    gl.uniform1f(this.at("uLight"), light);
    gl.uniform1f(this.at("uTime"), time);
    gl.uniform1f(this.at("uLand"), sky.land);
    gl.uniform1f(this.at("uClouds"), sky.clouds);
    gl.uniform1f(this.at("uSunX"), sky.sunX);
    gl.uniform1f(this.at("uDetail"), detail);
    gl.uniform1f(this.at("uTilt"), up.tilt);
    gl.uniform1f(this.at("uCity"), city ? 1 : 0);
    const p = sky.palette;
    gl.uniform3fv(this.at("uDawn0"), p._dawn ? p._dawn[0] : linear(p.dawn[0]));
    gl.uniform3fv(this.at("uDawn1"), p._dawn ? p._dawn[1] : linear(p.dawn[1]));
    gl.uniform3fv(this.at("uDawn2"), p._dawn ? p._dawn[2] : linear(p.dawn[2]));
    gl.uniform3fv(this.at("uDawn3"), p._dawn ? p._dawn[3] : linear(p.dawn[3]));
    gl.uniform3fv(this.at("uDay0"), p._day ? p._day[0] : linear(p.day[0]));
    gl.uniform3fv(this.at("uDay1"), p._day ? p._day[1] : linear(p.day[1]));
    gl.uniform3fv(this.at("uDay2"), p._day ? p._day[2] : linear(p.day[2]));
    gl.uniform3fv(this.at("uLandColor"), p._land || linear(p.land));
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    return true;
  }
}

const mix = (a, b, t) => `#${[1, 3, 5].map((i) => { const [x, y] = [a, b].map((c) => parseInt(c.slice(i, i + 2), 16)); return Math.round(x + (y - x) * t).toString(16).padStart(2, "0"); }).join("")}`;

/** Without WebGL the sky is a plain gradient, so nothing else has to change. */
export function gradientFor(sky, light) {
  const { dawn, day } = sky.palette;
  if (light >= 1.8) return `linear-gradient(${day[0]}, ${day[1]} 60%, ${day[2]})`;
  if (light > 1.2) { // the sun comes up: the same places in both skies, one passing into the other
    const t = (light - 1.2) / 0.6;
    return `linear-gradient(${mix(dawn[0], day[0], t)}, ${mix(dawn[0], mix(day[0], day[1], 0.75), t)} 45%, ${mix(dawn[1], mix(day[1], day[2], 0.45), t)} 78%, ${mix(dawn[2], day[2], t)})`;
  }
  return light < 0.3 ? "linear-gradient(#080c18, #111830)" : `linear-gradient(${dawn[0]} 45%, ${dawn[1]} 78%, ${dawn[2]})`;
}

// Who holds the brush ------------------------------------------------

/** Paints on the page itself. For a Mac whose web view can't do it apart. */
class Here {
  constructor(canvas, shown) { Object.assign(this, { canvas, shown }); this.mend(); canvas.addEventListener("webglcontextlost", (e) => e.preventDefault()); canvas.addEventListener("webglcontextrestored", () => { this.mend(); if (this.last) this.paint(this.last); }); }
  mend() { this.painter = new SkyPainter(this.canvas); }
  paint(what) {
    this.last = what;
    const { canvas } = this;
    if (canvas.width !== what.w || canvas.height !== what.h) Object.assign(canvas, { width: what.w, height: what.h });
    if (!this.painter.paint(what.sky, what.light, what)) canvas.style.background = gradientFor(what.sky, what.light);
    this.shown();
  }
  sleep() { this.canvas.width = 1; this.canvas.height = 1; }
}

let helperPromise = null;
function getHelper() {
  helperPromise ??= new Promise((ready) => {
    if (typeof document === "undefined" || !window.Worker || !HTMLCanvasElement.prototype.transferControlToOffscreen) return ready(null);
    let worker;
    try { worker = new Worker(new URL("./sky-worker.js", import.meta.url), { type: "module" }); } catch { return ready(null); }
    const waiting = setTimeout(() => { worker.terminate(); ready(null); }, 8000);
    worker.onerror = () => { clearTimeout(waiting); ready(null); };
    worker.onmessage = ({ data }) => { // the first thing it says is whether it can
      worker.onmessage = null;
      clearTimeout(waiting);
      if (!data.able) worker.terminate();
      ready(data.able ? worker : null);
    };
  });
  return helperPromise;
}

/** Paints in the worker, one picture at a time. While it is busy only the newest wish is kept. */
class Away {
  constructor(canvas, worker, shown, failed) {
    const own = canvas.transferControlToOffscreen();
    this.worker = worker;
    worker.addEventListener("error", failed, { once: true });
    worker.addEventListener("message", ({ data }) => {
      if (data.failed) return failed();
      if (!data.painted) return;
      this.busy = false;
      shown();
      if (this.next) { const next = this.next; this.next = null; this.paint(next); }
    });
    worker.postMessage({ canvas: own }, [own]);
  }
  paint(what) {
    if (this.busy) { this.next = what; return; }
    this.busy = true;
    this.worker.postMessage(what);
  }
  sleep() {
    this.next = null;
    this.busy = false;
    this.worker.postMessage({ sleep: true });
  }
}

// Small skies ---------------------------------------------------------

let brush;
function paintSmall(ctx, { sky, light, w, h, detail, city, small: half }, x) {
  brush ??= new SkyPainter(document.createElement("canvas"));
  if (brush.canvas.width !== w || brush.canvas.height !== h) Object.assign(brush.canvas, { width: w, height: h });
  if (brush.paint(sky, light, { w, h, detail, city, small: half })) ctx.drawImage(brush.canvas, x, 0);
  else { ctx.fillStyle = gradientFor(sky, light).match(/#\w{6}/)[0]; ctx.fillRect(x, 0, w, h); }
}

const kept = new Map(); // pictures already made, by what is in them
let keeping = 0; // how many dots they come to
let wishes = [];
/** Draw a small sky at `x`, at once if it has been made before. All those asked for together are made in one go. */
export function smallSky(ctx, wish, x = 0) {
  const what = { detail: 1, city: place === "city", small: smallMode, ...wish };
  if (place === "plain") {
    const { dawn, day } = what.sky.palette;
    const g = ctx.createLinearGradient(x, 0, x, what.h);
    if (what.light > 1.5) { g.addColorStop(0, day[0]); g.addColorStop(0.6, day[1]); g.addColorStop(1, day[2]); }
    else if (what.light < 0.3) { g.addColorStop(0, "#080c18"); g.addColorStop(1, "#111830"); }
    else { g.addColorStop(0, dawn[0]); g.addColorStop(0.45, dawn[0]); g.addColorStop(0.78, dawn[1]); g.addColorStop(1, dawn[2]); }
    ctx.fillStyle = g;
    ctx.fillRect(x, 0, what.w, what.h);
    return;
  }
  const name = JSON.stringify([what.sky.seed, what.light, what.w, what.h, what.detail, what.city, what.small]);
  const had = kept.get(name);
  if (had) { ctx.drawImage(had, x, 0); return; }
  wishes.push({ ctx, what, x, name });
  if (wishes.length > 1) return;
  queueMicrotask(async () => {
    const worker = await getHelper();
    const mine = wishes;
    wishes = [];
    if (!worker) { mine.forEach((m) => paintSmall(m.ctx, m.what, m.x)); return; }
    const id = Math.random();
    worker.addEventListener("message", function made({ data }) {
      if (data.id !== id) return;
      worker.removeEventListener("message", made);
      data.made.forEach((bitmap, i) => {
        const m = mine[i];
        if (!bitmap) return paintSmall(m.ctx, m.what, m.x);
        kept.set(m.name, bitmap);
        keeping += bitmap.width * bitmap.height;
        m.ctx.drawImage(bitmap, m.x, 0);
      });
      const limit = smallMode ? 2e6 : 6e6;
      while (keeping > limit) { const [[oldest, bitmap]] = kept; keeping -= bitmap.width * bitmap.height; bitmap.close(); kept.delete(oldest); }
    });
    worker.postMessage({ id, pictures: mine.map((m) => m.what) });
  });
}

/** A small painted sky for a stamp or a record sleeve. The same words always give the same one. */
export function picture(canvas, words) {
  const number = Math.floor(seeded(words)() * 3000);
  const sky = skyFor(new Date(Date.UTC(2020, 0, 1 + number)).toISOString().slice(0, 10));
  smallSky(canvas.getContext("2d"), { sky: { ...sky, clouds: 0.5 }, light: 0.86 + ((number * 7) % 10) * 0.05, w: canvas.width, h: canvas.height, city: false });
}

// The sky behind everything --------------------------------------------

const DRIFTS = 9000; // how long the clouds move after you arrive somewhere
const VISIBLE = 0.009; // the smallest change of light anyone could see

/** The living backdrop. It drifts for a moment when you arrive, then holds still. While the companion is reading it is
 *  entirely still: a model and a moving sky would be fighting over the same small graphics chip. */
export class LiveSky {
  constructor(canvas) {
    this.canvas = canvas;
    this.small = false;
    this.taking = false;
    this.light = 0;
    this.target = 0;
    this.speed = 1;
    this.sky = null;
    this.shown = true;
    this.still = matchMedia("(prefers-reduced-motion: reduce)");
    this.last = 0;
    this.time = 0;
    this.until = 0;
    this.up = { ...LEVEL };
    this.tiltTo = 0;
    addEventListener("resize", () => this.wake());
    document.addEventListener("visibilitychange", () => this.wake());
  }

  setSmall(on) { this.small = Boolean(on); this.wake(); }

  /** Painting happens apart from the page wherever it can, and on the page where it can't. */
  async takeBrush() {
    if (this.taking || this.easel) return;
    this.taking = true;
    const shown = () => this.canvas.classList.add("up");
    const worker = await getHelper();
    if (worker) {
      this.easel = new Away(this.canvas, worker, shown, () => { // its canvas is spoken for, so it needs another
        if (this.easel instanceof Here) return;
        const fresh = this.canvas.cloneNode();
        this.canvas.replaceWith(fresh);
        this.canvas = fresh;
        this.easel = new Here(fresh, shown);
        this.wake();
      });
    } else this.easel = new Here(this.canvas, shown);
    this.taking = false;
    this.wake();
  }

  setDate(date) { if (this._date === date) return; this._date = date; this.sky = skyFor(date); this.wake(); }

  /** Let the clouds move for a while. */
  drift() { this.until = performance.now() + (this.small ? 3500 : DRIFTS); this.wake(); }

  setLight(value, { seconds = 0 } = {}) {
    if (Math.abs(value - this.target) < 0.0001) return;
    this.target = value;
    // Typing brightens the sky by less than an eye can follow. It is repainted when there is something to see.
    if (Math.abs(value - this.light) < VISIBLE) return;
    if (Math.abs(value - this.light) < 0.03) this.light = value;
    if (!seconds || this.still.matches) this.light = value;
    this.speed = seconds ? Math.max(0.02, Math.abs(value - this.light) / seconds) : 1;
    this.wake();
  }

  /** Raise the camera from the horizon to the stars, or bring it back down. */
  lookUp(on) {
    this.tiltTo = on ? 1 : 0;
    if (this.still.matches || !this.shown) this.up.tilt = this.tiltTo;
    this.wake();
  }

  show(on) { this.shown = on; this.canvas.hidden = !on; if (on) this.drift(); }

  wake() { this.dirty = true; if (!this.frame) this.frame = requestAnimationFrame((t) => this.tick(t)); }

  tick(now) {
    this.frame = 0;
    if (!this.sky || !this.shown || document.hidden) return;
    const plain = place === "plain";
    if (plain) this.up.tilt = this.tiltTo;
    else if (!this.easel) { this.takeBrush(); return; }
    const looking = Math.abs(this.tiltTo - this.up.tilt) > 0.001;
    const moving = looking || Math.abs(this.target - this.light) >= VISIBLE;
    const left = this.until - now;
    const busy = Boolean(document.body?.classList?.contains("asking") || document.body?.dataset?.model === "waking");
    const drifting = !plain && left > 0 && document.hasFocus() && !this.still.matches && !busy;
    const gap = now - this.last;
    const moveGap = this.small ? 45 : 30;
    const driftGap = this.small ? 200 : 120;
    if (this.dirty || gap >= (looking ? 0 : moving ? moveGap : driftGap)) {
      const step = Math.min(gap, 150) / 1000;
      this.up.tilt += (this.tiltTo - this.up.tilt) * (1 - Math.exp(-step * 2.0));
      if (Math.abs(this.tiltTo - this.up.tilt) <= 0.001) this.up.tilt = this.tiltTo;
      this.light += Math.sign(this.target - this.light) * Math.min(Math.abs(this.target - this.light), this.speed * step);
      if (drifting) this.time += step * Math.min(1, left / 3000); // slows to a stop, so nobody sees it end
      this.paint();
      this.last = now;
      this.dirty = false;
    }
    if (moving || drifting) this.frame = requestAnimationFrame((t) => this.tick(t));
  }

  paint() {
    if (place === "plain") {
      this.canvas.style.background = gradientFor(this.sky, this.up.tilt > 0.5 ? 0 : this.light); // up there it is always night
      this.canvas.classList.add("up");
      this.easel?.sleep?.();
      return;
    }
    this.canvas.style.background = "";
    if (!this.easel) { this.takeBrush(); return; }
    // Soft shapes don't need every pixel; this keeps laptops cool.
    const scale = this.small ? Math.min(devicePixelRatio || 1, 1.0) * 0.72 : Math.min(devicePixelRatio || 1, 1.5) * 0.8;
    const [w, h] = [innerWidth, innerHeight].map((n) => Math.max(2, Math.round(n * scale)));
    this.easel.paint({ sky: this.sky, light: this.light, time: this.time, up: { ...this.up }, city: place === "city", small: this.small, w, h });
  }
}
