// An old city on the horizon, seen from a rooftop: domes, pavilions, a tall tower, and the flat roofs people live on.
// Drawn once into a texture the sky reads from. Red, green and blue are the far, middle and near rows of
// buildings; alpha holds the lamps, which are brighter the later they are put out.

export const WIDE = 4096;
export const HIGH = 512;

/** Same numbers every time, so the city never moves. */
function dice(seed) {
  let s = seed;
  return (from = 0, to = 1) => { s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return from + (s / 4294967296) * (to - from); };
}

/** Heights run up from the bottom of the canvas. Everything wraps round at the edges. */
class Row {
  constructor(seed, scale = 1) {
    this.scale = scale;
    this.w = Math.max(1, Math.round(WIDE * scale));
    this.h = Math.max(1, Math.round(HIGH * scale));
    const canvas = typeof document === "undefined" ? new OffscreenCanvas(this.w, this.h) : Object.assign(document.createElement("canvas"), { width: this.w, height: this.h });
    this.canvas = canvas;
    this.x = canvas.getContext("2d", { willReadFrequently: true });
    this.x.fillStyle = this.x.strokeStyle = "#fff";
    this.r = dice(seed);
  }
  /** Draw at x, and again on the other side when it hangs over the edge. */
  at(cx, half, draw) {
    for (const shift of [0, -WIDE, WIDE]) {
      if (cx + shift + half < 0 || cx + shift - half > WIDE) continue;
      this.x.save(); this.x.setTransform(this.scale, 0, 0, -this.scale, (cx + shift) * this.scale, this.h); draw(this.x); this.x.restore();
    }
  }
  alpha() { return this.x.getImageData(0, 0, this.w, this.h).data; }
}

const box = (c, x, y, w, h) => c.fillRect(x, y, w, h);
const cut = (c, draw) => { c.save(); c.globalCompositeOperation = "destination-out"; draw(); c.restore(); };
function shape(c, points) { c.beginPath(); points.forEach(([x, y], i) => (i ? c.lineTo(x, y) : c.moveTo(x, y))); c.closePath(); c.fill(); }
const ball = (c, x, y, r) => { c.beginPath(); c.arc(x, y, r, 0, 7); c.fill(); };

function finial(c, x, y, h) {
  box(c, x - h * 0.035 - 0.4, y - 1, h * 0.07 + 0.8, h);
  ball(c, x, y + h * 0.22, h * 0.13); ball(c, x, y + h * 0.5, h * 0.085);
}

/** A swelling dome that draws in at the neck. */
function onion(c, x, y, r) {
  box(c, x - r * 0.84, y - r * 0.32, r * 1.68, r * 0.36);
  c.beginPath(); c.moveTo(x - r * 0.84, y);
  c.bezierCurveTo(x - r * 1.22, y + r * 0.46, x - r * 1.0, y + r * 1.02, x - r * 0.34, y + r * 1.36);
  c.quadraticCurveTo(x - r * 0.06, y + r * 1.5, x, y + r * 1.72);
  c.quadraticCurveTo(x + r * 0.06, y + r * 1.5, x + r * 0.34, y + r * 1.36);
  c.bezierCurveTo(x + r * 1.0, y + r * 1.02, x + r * 1.22, y + r * 0.46, x + r * 0.84, y);
  c.fill();
  finial(c, x, y + r * 1.58, r * 0.62);
}

/** An older, heavier dome: almost a half circle, with a small flower on top. */
function round(c, x, y, r) {
  box(c, x - r, y - r * 0.3, r * 2, r * 0.32);
  c.beginPath(); c.moveTo(x - r, y);
  c.bezierCurveTo(x - r * 1.03, y + r * 0.62, x - r * 0.6, y + r * 1.0, x, y + r * 1.09);
  c.bezierCurveTo(x + r * 0.6, y + r * 1.0, x + r * 1.03, y + r * 0.62, x + r, y);
  c.fill();
  shape(c, [[x - r * 0.17, y + r * 1.18], [x - r * 0.07, y + r * 1.02], [x + r * 0.07, y + r * 1.02], [x + r * 0.17, y + r * 1.18]]);
  finial(c, x, y + r * 1.12, r * 0.34);
}

/** A small open pavilion: thin pillars, a deep eave, a little dome. */
function chhatri(c, x, y, w) {
  const h = w * 0.62;
  box(c, x - w * 0.52, y, w * 1.04, w * 0.08);
  for (const at of [-0.44, -0.15, 0.15, 0.44]) box(c, x + at * w - w * 0.034, y, w * 0.068, h);
  shape(c, [[x - w * 0.68, y + h * 0.94], [x - w * 0.5, y + h * 1.12], [x + w * 0.5, y + h * 1.12], [x + w * 0.68, y + h * 0.94]]);
  round(c, x, y + h * 1.18, w * 0.36);
}

function arch(c, x, y, w, h) {
  c.beginPath(); c.moveTo(x - w / 2, y); c.lineTo(x - w / 2, y + h * 0.56);
  c.quadraticCurveTo(x - w * 0.46, y + h * 0.86, x, y + h);
  c.quadraticCurveTo(x + w * 0.46, y + h * 0.86, x + w / 2, y + h * 0.56);
  c.lineTo(x + w / 2, y); c.closePath(); c.fill();
}

const teeth = (c, x, y, w, size) => { for (let i = 0; i + size * 0.6 <= w; i += size) { box(c, x + i, y, size * 0.62, size * 0.5); ball(c, x + i + size * 0.31, y + size * 0.5, size * 0.31); } };

/** A great tomb on its terrace. */
function tomb(c, s) {
  box(c, -190 * s, 0, 380 * s, 46 * s);
  cut(c, () => { for (let i = -8; i <= 8; i++) if (Math.abs(i) > 1) arch(c, i * 21 * s, 6 * s, 12 * s, 28 * s); });
  box(c, -104 * s, 44 * s, 208 * s, 76 * s);
  box(c, -34 * s, 44 * s, 68 * s, 96 * s);
  teeth(c, -104 * s, 119 * s, 208 * s, 9 * s);
  for (const side of [-1, 1]) {
    chhatri(c, side * 84 * s, 122 * s, 24 * s); chhatri(c, side * 48 * s, 126 * s, 17 * s);
    box(c, side * 104 * s - 3 * s, 44 * s, 6 * s, 92 * s); ball(c, side * 104 * s, 138 * s, 4 * s);
  }
  onion(c, 0, 150 * s, 47 * s);
}

/** Eight-sided and squat, with pavilions round its shoulders. */
function octagon(c, s) {
  box(c, -92 * s, 0, 184 * s, 12 * s);
  shape(c, [[-84 * s, 0], [-78 * s, 66 * s], [78 * s, 66 * s], [84 * s, 0]]);
  shape(c, [[-92 * s, 62 * s], [-82 * s, 71 * s], [82 * s, 71 * s], [92 * s, 62 * s]]);
  cut(c, () => { for (const x of [-50, 0, 50]) arch(c, x * s, 8 * s, (x ? 19 : 25) * s, 42 * s); });
  teeth(c, -80 * s, 70 * s, 160 * s, 8 * s);
  box(c, -52 * s, 70 * s, 104 * s, 22 * s);
  teeth(c, -52 * s, 91 * s, 104 * s, 7 * s);
  for (const x of [-68, 68]) chhatri(c, x * s, 74 * s, 20 * s);
  round(c, 0, 106 * s, 48 * s);
}

/** Three domes between two slim towers. */
function mosque(c, s) {
  box(c, -150 * s, 0, 300 * s, 70 * s);
  box(c, -30 * s, 0, 60 * s, 98 * s);
  cut(c, () => { arch(c, 0, 8 * s, 34 * s, 74 * s); for (const x of [-120, -92, -64, 64, 92, 120]) arch(c, x * s, 8 * s, 17 * s, 40 * s); });
  teeth(c, -150 * s, 69 * s, 300 * s, 9 * s);
  onion(c, -78 * s, 90 * s, 30 * s); onion(c, 78 * s, 90 * s, 30 * s); onion(c, 0, 114 * s, 41 * s);
  for (const side of [-1, 1]) {
    const x = side * 158 * s;
    shape(c, [[x - 8 * s, 0], [x - 5 * s, 186 * s], [x + 5 * s, 186 * s], [x + 8 * s, 0]]);
    for (const y of [70, 128, 184]) shape(c, [[x - 7 * s, y * s], [x - 11 * s, (y + 6) * s], [x + 11 * s, (y + 6) * s], [x + 7 * s, y * s]]);
    chhatri(c, x, 190 * s, 15 * s);
  }
}

/** The tall tower, five storeys, each narrower than the last. */
function tower(c, s) {
  const floors = [[0, 118, 27, 21], [118, 186, 20, 16.5], [186, 238, 15.5, 13], [238, 282, 12, 10], [282, 318, 9, 7]];
  for (const [y0, y1, w0, w1] of floors) {
    shape(c, [[-w0 * s, y0 * s], [-w1 * s, y1 * s], [w1 * s, y1 * s], [w0 * s, y0 * s]]);
    shape(c, [[-w1 * s, (y1 - 7) * s], [-(w1 + 5.5) * s, y1 * s], [-(w1 + 5.5) * s, (y1 + 5) * s], [(w1 + 5.5) * s, (y1 + 5) * s], [(w1 + 5.5) * s, y1 * s], [w1 * s, (y1 - 7) * s]]);
  }
  shape(c, [[-6 * s, 322 * s], [-3 * s, 333 * s], [3 * s, 333 * s], [6 * s, 322 * s]]);
  // Broken arches of the old court at its foot.
  box(c, 62 * s, 0, 15 * s, 74 * s); box(c, 116 * s, 0, 15 * s, 92 * s); box(c, 170 * s, 0, 13 * s, 48 * s);
  c.beginPath(); c.moveTo(62 * s, 60 * s); c.quadraticCurveTo(70 * s, 104 * s, 97 * s, 112 * s); c.quadraticCurveTo(124 * s, 104 * s, 131 * s, 60 * s); c.lineTo(116 * s, 58 * s); c.quadraticCurveTo(112 * s, 88 * s, 97 * s, 96 * s); c.quadraticCurveTo(81 * s, 88 * s, 77 * s, 58 * s); c.closePath(); c.fill();
}

/** One great arch over a road. */
function gateway(c, s) {
  box(c, -62 * s, 0, 124 * s, 128 * s);
  cut(c, () => { c.beginPath(); c.rect(-25 * s, 0, 50 * s, 74 * s); c.arc(0, 74 * s, 25 * s, 0, 7); c.fill(); });
  for (const [w, y, h] of [[69, 40, 4], [68, 124, 7], [54, 131, 11], [45, 142, 8], [30, 150, 7]]) box(c, -w * s, y * s, 2 * w * s, h * s);
  shape(c, [[-15 * s, 157 * s], [-19 * s, 164 * s], [19 * s, 164 * s], [15 * s, 157 * s]]);
}

/** A long wall with a gate in it. */
function fort(c, s) {
  box(c, -330 * s, 0, 660 * s, 60 * s);
  teeth(c, -330 * s, 59 * s, 660 * s, 11 * s);
  for (const x of [-250, -160, 160, 250]) { shape(c, [[(x - 20) * s, 0], [(x - 17) * s, 74 * s], [(x + 17) * s, 74 * s], [(x + 20) * s, 0]]); chhatri(c, x * s, 76 * s, 25 * s); }
  for (const side of [-1, 1]) { const x = side * 52; shape(c, [[(x - 24) * s, 0], [(x - 20) * s, 116 * s], [(x + 20) * s, 116 * s], [(x + 24) * s, 0]]); chhatri(c, x * s, 118 * s, 33 * s); }
  box(c, -40 * s, 0, 80 * s, 98 * s);
  for (let i = -3; i <= 3; i++) { box(c, (i * 9 - 1) * s, 96 * s, 2 * s, 13 * s); ball(c, i * 9 * s, 112 * s, 4.6 * s); }
  box(c, -33 * s, 107 * s, 66 * s, 3 * s);
}

function tree(c, r, x, size) {
  box(c, x - size * 0.05, 0, size * 0.1, size * 0.7);
  // Boughs first, then leaves all round them, so the edge is ragged and lets some light in.
  for (let i = 0; i < 9; i++) {
    const a = r(0, 6.283), d = Math.sqrt(r()) * size * 0.42, bx = x + Math.cos(a) * d * 1.2, by = size * 0.74 + Math.sin(a) * d * 0.62, b = size * r(0.09, 0.17);
    ball(c, bx, by, b * 0.86);
    for (let k = 0; k < 22; k++) { const t = r(0, 6.283); ball(c, bx + Math.cos(t) * b * r(0.72, 1.24), by + Math.sin(t) * b * r(0.72, 1.16), b * r(0.07, 0.24)); }
  }
}

function palm(c, x, h) {
  c.lineWidth = h * 0.028;
  c.beginPath(); c.moveTo(x, 0); c.quadraticCurveTo(x + h * 0.03, h * 0.6, x + h * 0.08, h); c.stroke();
  c.lineWidth = h * 0.02;
  for (let i = 0; i < 11; i++) { const a = (i / 10) * 3.9 - 0.4, l = h * 0.27; c.beginPath(); c.moveTo(x + h * 0.08, h); c.quadraticCurveTo(x + h * 0.08 + Math.cos(a) * l * 0.7, h + Math.sin(a) * l * 0.75 + l * 0.16, x + h * 0.08 + Math.cos(a) * l, h + Math.sin(a) * l * 0.5 - l * 0.12); c.stroke(); }
}

/** Trees and low houses, so the big things stand in a city and not on a shelf. */
function ground(row, low, high, step) {
  const { r } = row;
  for (let x = 0; x < WIDE; x += r(step * 0.5, step)) {
    const h = r(low, high), w = r(step * 0.6, step * 1.5), leafy = r() < 0.5;
    row.at(x, w * 2, (c) => (leafy ? tree(c, r, 0, h * 1.25) : (box(c, -w / 2, 0, w, h), r() < 0.4 && box(c, -w / 4, h, w / 3, h * 0.22))));
  }
  row.at(WIDE / 2, WIDE / 2, (c) => box(c, -WIDE / 2, 0, WIDE, low * 0.8));
}

/** Terraces: parapets with pierced stone, water tanks, wires, washing, a stair to the roof. */
function roofs(row, lamps) {
  const { r } = row;
  let x = 0;
  while (x < WIDE) {
    const w = Math.min(r(110, 290), WIDE - x), h = r(150, 292), left = x, kind = r();
    row.at(left + w / 2, w, (c) => {
      const from = -w / 2;
      box(c, from, 0, w + 1, h);
      box(c, from - 4, h - 7, w + 8, 7);
      if (kind < 0.55) {
        // A pierced parapet: the sky shows through it.
        box(c, from, h, w, 25);
        cut(c, () => { for (let i = 9; i < w - 8; i += 12) for (const [dx, y] of [[0, 7.5], [6, 17]]) { if (i + dx > w - 7) continue; c.beginPath(); for (let k = 0; k < 6; k++) c.lineTo(from + i + dx + Math.cos(k * 1.0472 + 0.5236) * 4.6, h + y + Math.sin(k * 1.0472 + 0.5236) * 4.6); c.fill(); } });
        for (let i = 0; i <= w; i += w / Math.max(1, Math.round(w / 74))) box(c, from + i - 3.4, h, 6.8, 31);
      } else box(c, from, h, w, 12);
      const roof = h + (kind < 0.55 ? 0 : 10);
      const stair = r(0.12, 0.7) * w;
      if (r() < 0.62) { box(c, from + stair, h, 48, 62); box(c, from + stair - 4, h + 60, 56, 5); if (r() < 0.6) { box(c, from + stair + 9, h + 64, 3, 12); box(c, from + stair + 34, h + 64, 3, 12); c.beginPath(); c.roundRect(from + stair + 5, h + 74, 36, 28, 5); c.fill(); box(c, from + stair + 15, h + 100, 16, 5); } }
      if (r() < 0.3) chhatri(c, from + w * r(0.22, 0.8), roof, r(38, 54));
      if (r() < 0.5) {
        const a = from + r(0.1, 0.9) * w, top = roof + r(72, 118);
        c.lineWidth = 1.7; c.beginPath(); c.moveTo(a, roof); c.lineTo(a, top);
        for (let i = 0; i < 4; i++) { c.moveTo(a - 13 + i * 2, top - 7 - i * 8); c.lineTo(a + 13 - i * 2, top - 5 - i * 8); } c.stroke();
      }
      if (r() < 0.36 && w > 150) {
        // Washing, on a line that sags.
        const a = from + 22, b = from + w - 26, y = roof + 62;
        box(c, a - 1.5, roof, 3, 64); box(c, b - 1.5, roof, 3, 64);
        c.lineWidth = 1.3; c.beginPath(); c.moveTo(a, y); c.quadraticCurveTo((a + b) / 2, y - 18, b, y); c.stroke();
        for (let i = 0.14; i < 0.86; i += r(0.12, 0.24)) { const sag = y - 36 * i * (1 - i), cw = r(9, 20); shape(c, [[a + (b - a) * i, sag], [a + (b - a) * i + cw, sag - 1], [a + (b - a) * i + cw + 2, sag - r(17, 32)], [a + (b - a) * i + 1, sag - r(17, 32)]]); }
      }
    });
    // Whoever is still up. Alpha says how late.
    for (let i = 0; i < 5; i++) if (r() < 0.34) {
      const lx = left + r(0.12, 0.86) * w, ly = r(60, h - 46), late = r(0.3, 1);
      lamps.at(lx, 20, (c) => { c.globalAlpha = late; c.beginPath(); c.moveTo(-5, ly); c.lineTo(-5, ly + 11); c.quadraticCurveTo(-4, ly + 16, 0, ly + 18); c.quadraticCurveTo(4, ly + 16, 5, ly + 11); c.lineTo(5, ly); c.fill(); });
    }
    x += w;
  }
  row.at(WIDE / 2, WIDE / 2, (c) => box(c, -WIDE / 2, 0, WIDE, 116));
  for (const at of [560, 2050, 3300]) row.at(at, 220, (c) => tree(c, r, 0, r(228, 262)));
  // One kite, up over somebody's roof.
  row.at(2760, 200, (c) => { c.lineWidth = 1.1; c.globalAlpha = 0.7; c.beginPath(); c.moveTo(-96, 262); c.quadraticCurveTo(-20, 330, 22, 458); c.stroke(); c.globalAlpha = 1; shape(c, [[22, 482], [39, 462], [24, 441], [6, 461]]); shape(c, [[24, 443], [30, 431], [19, 432]]); });
}

/** The whole city as RGBA bytes, scaled from WIDE × HIGH. */
export function buildScaled(scale = 1) {
  const far = new Row(11, scale), mid = new Row(29, scale), near = new Row(47, scale), lamps = new Row(5, scale);
  const w = far.w, h = far.h;
  const stand = (row, x, half, draw, s) => row.at(x, half, (c) => draw(c, s));
  ground(far, 34, 78, 74);
  stand(far, 430, 420, tomb, 1.42); stand(far, 1190, 330, tower, 1.36); stand(far, 1930, 360, mosque, 1.36); stand(far, 2700, 200, gateway, 1.62); stand(far, 3470, 560, fort, 1.24);
  for (const x of [830, 1610, 2350, 2990, 4010]) far.at(x, 90, (c) => palm(c, 0, 132 + (x % 37)));
  ground(mid, 52, 112, 96);
  stand(mid, 260, 300, octagon, 1.5); stand(mid, 1260, 300, mosque, 0.98); stand(mid, 1980, 300, octagon, 1.12); stand(mid, 2520, 420, fort, 0.86); stand(mid, 3420, 300, tomb, 1.04);
  for (const x of [760, 1660, 2960, 3010, 3900]) mid.at(x, 130, (c) => palm(c, 0, 196 + (x % 41)));
  roofs(near, lamps);
  const rows = [far, mid, near, lamps];
  const a0 = rows[0].alpha();
  const a1 = rows[1].alpha();
  const a2 = rows[2].alpha();
  const a3 = rows[3].alpha();
  for (const l of rows) {
    if (l.canvas) l.canvas.width = l.canvas.height = 0;
  }
  const out = new Uint8Array(w * h * 4);
  for (let i = 0; i < out.length; i += 4) {
    const a = i + 3;
    out[i] = a0[a];
    out[i + 1] = a1[a];
    out[i + 2] = a2[a];
    out[i + 3] = a3[a];
  }
  return { data: out, width: w, height: h };
}

/** The whole city as RGBA bytes, WIDE × HIGH. */
export function build() { return buildScaled(1).data; }
