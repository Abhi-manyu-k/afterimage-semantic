// The night over World. Every scrap is a star. Scraps nobody has claimed drift in the Milky Way;
// name someone, and the stars about them gather into a constellation.
//
// Units: the height of the window is 1, the middle is (0, 0), up is positive.
import { seeded } from "./sky.js";

const COLOR = { person: [255, 205, 138], place: [146, 226, 190], thing: [255, 164, 150], law: [194, 176, 255], story: [228, 233, 246], haze: [205, 218, 255] };
const RIVER = { x: 0.896, y: 0.444, off: 0.02 };
const LINES = 14;
const GUIDE = 262; // pixels at the bottom that belong to the question
const REST = { x: 0, y: 0, z: 1 };
const SHINES = 8000; // how long the stars twinkle after the last thing you did

function sprite([r, g, b], spikes = false) {
  const size = 192;
  const c = Object.assign(document.createElement("canvas"), { width: size, height: size });
  const x = c.getContext("2d");
  const m = size / 2;
  const glow = x.createRadialGradient(m, m, 0, m, m, m);
  glow.addColorStop(0, "rgba(255,255,255,1)");
  glow.addColorStop(0.035, "rgba(255,255,255,1)");
  glow.addColorStop(0.07, `rgba(${r},${g},${b},0.75)`);
  glow.addColorStop(0.18, `rgba(${r},${g},${b},0.20)`);
  glow.addColorStop(0.45, `rgba(${r},${g},${b},0.05)`);
  glow.addColorStop(1, `rgba(${r},${g},${b},0)`);
  x.fillStyle = glow;
  x.fillRect(0, 0, size, size);
  if (spikes) {
    x.globalCompositeOperation = "lighter";
    for (const turn of [0, Math.PI / 2]) {
      x.save();
      x.translate(m, m);
      x.rotate(turn);
      const ray = x.createLinearGradient(-m, 0, m, 0);
      ray.addColorStop(0, `rgba(${r},${g},${b},0)`);
      ray.addColorStop(0.5, "rgba(255,255,255,0.85)");
      ray.addColorStop(1, `rgba(${r},${g},${b},0)`);
      x.fillStyle = ray;
      x.beginPath();
      x.moveTo(-m, 0); x.quadraticCurveTo(0, -1.6, m, 0); x.quadraticCurveTo(0, 1.6, -m, 0);
      x.fill();
      x.restore();
    }
  }
  return c;
}

const ease = (t) => 1 - Math.pow(1 - Math.min(1, Math.max(0, t)), 3);
const gap = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);

/** The shortest set of lines that joins every star: what a constellation is. */
function join(points) {
  const edges = [];
  const left = points.slice(1).map((p) => ({ p, from: points[0], d: Infinity }));
  let last = points[0];
  while (left.length) {
    for (const l of left) { const d = Math.hypot(last.tx - l.p.tx, last.ty - l.p.ty); if (d < l.d) Object.assign(l, { d, from: last }); }
    left.sort((a, b) => b.d - a.d);
    const next = left.pop();
    edges.push([next.from, next.p]);
    last = next.p;
  }
  return edges;
}

export class Heavens {
  constructor({ canvas, labels, sky, onStar, onFigure, onEmpty, onHover }) {
    Object.assign(this, { canvas, labels, sky, onStar, onFigure, onEmpty, onHover });
    this.x = canvas.getContext("2d");
    this.sprites = Object.fromEntries(Object.entries(COLOR).map(([k, c]) => [k, sprite(c)]));
    this.bright = Object.fromEntries(Object.entries(COLOR).map(([k, c]) => [k, sprite(c, true)]));
    this.stars = new Map();
    this.figures = new Map();
    this.cam = { ...REST };
    this.camTo = { ...REST };
    this.lean = { x: 0, y: 0, tx: 0, ty: 0 };
    this.focused = null;
    this.marked = null;
    this.about = null;
    this.hovered = null;
    this.room = 0;
    this.shown = false;
    this.meteors = [];
    this.lively = 0;
    addEventListener("resize", () => { if (this.shown) { this.arrange(); this.aim(); } });
    canvas.addEventListener("pointermove", (e) => { this.point(e); this.wake(); });
    canvas.addEventListener("pointerleave", () => this.hover(null));
    canvas.addEventListener("pointerdown", (e) => { this.wake(); this.drag = { x: e.clientX, y: e.clientY, cx: this.camTo.x, cy: this.camTo.y, far: false }; canvas.setPointerCapture(e.pointerId); });
    canvas.addEventListener("pointerup", (e) => this.release(e));
    canvas.addEventListener("wheel", (e) => { e.preventDefault(); this.zoom(e); this.wake(); }, { passive: false });
    document.addEventListener("visibilitychange", () => this.wake());
    new MutationObserver(() => this.wake()).observe(document.body, { attributes: true, attributeFilter: ["class"] });
  }

  /** Draw for a little while longer. Nothing is drawn for a sky that nobody is touching. */
  wake(ms = SHINES) {
    this.awake = Math.max(this.awake || 0, performance.now() + ms);
    if (this.shown && !this.frame) { this.last = Math.min(this.last ?? 0, performance.now() - 16); this.frame = requestAnimationFrame((t) => this.tick(t)); }
  }

  get still() { return this.sky.still.matches; }
  get size() { return { w: innerWidth, h: innerHeight, a: innerWidth / innerHeight }; }
  /** The lowest a constellation may hang, clear of the question. */
  get floor() { return Math.min(-0.04, GUIDE / this.size.h - 0.5); }
  get moon() { return { x: -0.35 * this.size.a, y: 0.24 }; }

  show(on) {
    this.shown = on;
    if (on) { this.last = performance.now(); this.wake(); }
    else { cancelAnimationFrame(this.frame); this.frame = 0; Object.assign(this.cam, REST); Object.assign(this.camTo, REST); this.focused = null; this.sky.follow(0, 0, 1, 0.15, 0.74); }
  }

  // Where everything belongs ---------------------------------------------

  setWorld(world, { arriving = [] } = {}) {
    this.world = world;
    const fresh = new Set(arriving);
    const now = performance.now();
    this.lively = now + 6000;
    this.wake(6000 + SHINES);
    const seen = new Set();
    const falling = [];
    world.stars.forEach((s) => {
      seen.add(s.id);
      const star = this.stars.get(s.id) || { id: s.id, x: null, y: null, born: null };
      Object.assign(star, { data: s, words: s.words });
      if (star.born === null) star.born = fresh.has(s.id) ? now + 500 + (arriving.indexOf(s.id) / Math.max(1, arriving.length)) * Math.min(4200, arriving.length * 130) : now - 1e6;
      if (fresh.has(s.id)) falling.push(star);
      this.stars.set(s.id, star);
    });
    for (const id of this.stars.keys()) if (!seen.has(id)) this.stars.delete(id);
    const kept = new Map();
    world.figures.forEach((f) => kept.set(f.id, Object.assign(this.figures.get(f.id) || { id: f.id, core: { id: f.id, x: null, y: null, born: now }, drawn: now + (this.figures.size || !this.arranged ? 700 : 0) }, { data: f })));
    this.figures = kept;
    this.arrange();
    this.arranged = true;
    // What was just brought in falls out of the dark, one after another.
    if (!this.still) for (const star of falling.slice(0, 160)) {
      const slant = 0.25 + (star.phase / 6.28) * 0.35;
      this.meteors.push({ star, from: { x: star.tx + slant, y: star.ty + 0.55 + slant * 0.4 }, start: star.born, long: 900 + star.phase * 90, straight: true });
    }
    this.name();
    this.sky.setMoon(world.story.answered / world.story.questions);
  }

  arrange() {
    const { a } = this.size;
    const members = new Map([...this.figures.keys()].map((id) => [id, []]));
    for (const star of this.stars.values()) star.data.figures.forEach((id) => members.get(id)?.push(star));
    const crowd = Math.min(1, Math.sqrt(9 / Math.max(1, this.figures.size)));
    const placed = [];
    // A few scraps are lamps. A thousand are a galaxy: smaller, and fainter, except where the lines run.
    this.grain = Math.max(0.3, Math.min(1, Math.sqrt(70 / Math.max(1, this.stars.size))));
    let ties = 0;
    for (const star of this.stars.values()) ties += star.data.figures.length > 1;
    const spread = Math.min(0.42, 0.09 * Math.max(1, Math.sqrt(ties / 14)));
    for (const f of this.figures.values()) {
      const n = members.get(f.id).length;
      f.r = Math.min(0.15, 0.046 + 0.018 * Math.sqrt(n)) * crowd;
      const next = seeded(`where:${f.id}`);
      let best = null;
      for (let i = 0; i < 160; i++) {
        const c = { x: (next() - 0.5) * (a - 0.36), y: this.floor + 0.06 + next() * (0.36 - this.floor) };
        const across = -c.x * RIVER.y + c.y * RIVER.x - RIVER.off;
        const room = Math.min(
          gap(c, this.moon) - 0.12 - f.r, 0.34,
          ...placed.map((o) => gap(c, o.at) - o.r - f.r - 0.05),
          (a / 2 - Math.abs(c.x)) - f.r - 0.02, (0.42 - c.y) - f.r, (c.y - this.floor) - f.r,
        );
        const score = room - Math.exp(-(across * across) / 0.006) * 0.10 - Math.abs(c.x) * 0.05 + next() * 0.02;
        if (!best || score > best.score) best = { ...c, score };
      }
      f.at = { x: best.x, y: best.y };
      placed.push(f);
      Object.assign(f.core, { tx: f.at.x, ty: f.at.y });
      if (f.core.x === null) Object.assign(f.core, { x: f.at.x, y: f.at.y });
    }
    for (const f of this.figures.values()) {
      const next = seeded(`shape:${f.id}`);
      const turn = next() * Math.PI;
      const narrow = 0.55 + next() * 0.4;
      const taken = [{ x: 0, y: 0 }];
      for (const star of [...members.get(f.id)].sort((p, q) => q.words - p.words)) {
        if (star.data.figures.filter((id) => this.figures.has(id)).length > 1) continue;
        const own = seeded(`star:${star.id}`);
        let best = null;
        for (let i = 0; i < 26; i++) {
          const angle = own() * Math.PI * 2;
          const reach = Math.sqrt(0.08 + own() * 0.92);
          const c = { x: Math.cos(angle) * reach, y: Math.sin(angle) * reach * narrow };
          let d = Infinity;
          for (const t of taken.slice(0, 40)) d = Math.min(d, gap(t, c));
          if (!best || d > best.d) best = { ...c, d };
        }
        taken.push(best);
        star.tx = f.at.x + (best.x * Math.cos(turn) - best.y * Math.sin(turn)) * f.r;
        star.ty = f.at.y + (best.x * Math.sin(turn) + best.y * Math.cos(turn)) * f.r;
      }
    }
    for (const star of this.stars.values()) {
      const about = star.data.figures.filter((id) => this.figures.has(id));
      const next = seeded(`star:${star.id}`);
      star.bold = false;
      star.kind = about.length ? this.figures.get(about[0]).data.kind : star.data.owner === "story" ? "story" : "haze";
      star.phase = next() * 6.28;
      star.pace = 0.5 + next() * 0.9;
      star.big = Math.min(1, 0.32 + Math.log1p(star.words) / 9 + (star.data.owner ? 0.16 : 0));
      if (about.length > 1) {
        // A scrap about two people hangs between them, and ties them together.
        const mid = about.reduce((m, id) => ({ x: m.x + this.figures.get(id).at.x / about.length, y: m.y + this.figures.get(id).at.y / about.length }), { x: 0, y: 0 });
        star.tx = mid.x + (next() + next() - 1) * spread;
        star.ty = Math.max(this.floor, mid.y + (next() + next() - 1) * spread * 0.6);
      } else if (star.kind === "story") {
        const angle = next() * 6.28;
        star.tx = this.moon.x + Math.cos(angle) * (0.085 + next() * 0.03);
        star.ty = this.moon.y + Math.sin(angle) * (0.085 + next() * 0.03);
      } else if (!about.length) {
        do {
          const along = (next() - 0.5) * a * 0.98;
          const across = (next() + next() + next() - 1.5) * 0.15 + RIVER.off;
          star.tx = along * RIVER.x - across * RIVER.y;
          star.ty = along * RIVER.y + across * RIVER.x;
        } while (star.ty < this.floor - 0.03);
      }
      if (star.x === null) Object.assign(star, { x: star.tx, y: star.ty });
    }
    for (const f of this.figures.values()) {
      // Lines join the fullest scraps. Any more than this and a figure becomes a scribble.
      const bold = [...members.get(f.id)].sort((p, q) => q.big - p.big).slice(0, LINES);
      bold.forEach((s) => (s.bold = true));
      const edges = join([f.core, ...bold]);
      const key = edges.map(([p, q]) => p.id + q.id).join();
      if (f.key !== undefined && key !== f.key) f.drawn = Math.max(f.drawn, performance.now() + 500);
      Object.assign(f, { edges, key, members: members.get(f.id) });
    }
  }

  // Looking --------------------------------------------------------------

  /** `room`: how many pixels on the right are covered by a panel. */
  focus(id, room = 0) {
    this.wake();
    this.focused = id;
    this.room = room;
    this.aim();
    this.name();
  }

  aim() {
    const { h, w } = this.size;
    const at = this.focused === "story" ? this.moon : this.figures.get(this.focused)?.at;
    const right = Math.min(this.room, w * 0.6) / 2;
    if (!at) this.camTo = { x: right / h * 0.8, y: 0, z: 1 };
    else {
      const z = this.focused === "story" ? 1.5 : Math.max(1.35, Math.min(2.1, 0.19 / (this.figures.get(this.focused).r + 0.02)));
      this.camTo = { x: at.x + right / (z * h), y: at.y - (GUIDE - 52) / 2 / h / z, z };
    }
  }

  /** Brighten the one a question is about, without moving the camera. */
  attend(id) { this.wake(); this.about = id; if (this.focused) this.focus(null, 0); else this.name(); }

  mark(id) { this.marked = id; this.wake(); }

  /** Light a new star at a point on the screen and let it fly home. */
  launch(id, fromX, fromY) {
    const star = this.stars.get(id);
    if (!star || this.still) return;
    const from = this.toSky(fromX, fromY);
    this.meteors.push({ star, from, start: performance.now(), long: 1500 });
    this.wake();
  }

  toScreen(p) {
    const { w, h } = this.size;
    const c = this.view || this.cam;
    return { x: w / 2 + (p.x - c.x) * c.z * h, y: h / 2 - (p.y - c.y) * c.z * h };
  }

  toSky(x, y) {
    const { w, h } = this.size;
    const c = this.view || this.cam;
    return { x: (x - w / 2) / (c.z * h) + c.x, y: (h / 2 - y) / (c.z * h) + c.y };
  }

  // Pointing -------------------------------------------------------------

  nearest(px, py) {
    let best = null;
    const near = (p, id, type, reach) => {
      const s = this.toScreen(p);
      const d = Math.hypot(s.x - px, s.y - py);
      if (d < reach && (!best || d < best.d)) best = { d, id, type };
    };
    for (const s of this.stars.values()) if (s.born < performance.now()) near(s, s.id, "star", 15);
    for (const f of this.figures.values()) near(f.core, f.id, "figure", 20);
    if (!best) near(this.moon, "story", "figure", 0.055 * this.size.h * this.cam.z);
    return best;
  }

  point(e) {
    const { w, h } = this.size;
    this.lean.tx = (e.clientX / w - 0.5) * 0.018;
    this.lean.ty = (0.5 - e.clientY / h) * 0.012;
    if (this.drag) {
      const dx = e.clientX - this.drag.x, dy = e.clientY - this.drag.y;
      if (Math.hypot(dx, dy) > 5) this.drag.far = true;
      if (this.drag.far) {
        this.camTo.x = Math.max(-0.8, Math.min(0.8, this.drag.cx - dx / (h * this.cam.z)));
        this.camTo.y = Math.max(-0.4, Math.min(0.4, this.drag.cy + dy / (h * this.cam.z)));
        return this.hover(null);
      }
    }
    this.hover(this.nearest(e.clientX, e.clientY));
  }

  hover(found) {
    this.canvas.style.cursor = found ? "pointer" : this.drag?.far ? "grabbing" : "default";
    if (found?.id === this.hovered) return;
    this.hovered = found?.id || null;
    this.onHover(found?.type === "star" ? this.stars.get(found.id) : null);
    this.name();
  }

  release(e) {
    const far = this.drag?.far;
    this.drag = null;
    if (far) return;
    const found = this.nearest(e.clientX, e.clientY);
    if (!found) this.onEmpty();
    else if (found.type === "star") this.onStar(found.id);
    else this.onFigure(found.id);
  }

  zoom(e) {
    if (!e.ctrlKey && Math.abs(e.deltaX) > Math.abs(e.deltaY)) { this.camTo.x = Math.max(-0.8, Math.min(0.8, this.camTo.x + e.deltaX / this.size.h / this.cam.z)); return; }
    const before = this.toSky(e.clientX, e.clientY);
    const z = Math.max(0.85, Math.min(3.2, this.camTo.z * Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0022))));
    const { w, h } = this.size;
    this.camTo = { z, x: before.x - (e.clientX - w / 2) / (z * h), y: before.y - (h / 2 - e.clientY) / (z * h) };
    if (z <= 0.86) this.camTo = { ...REST };
  }

  // Names, as real buttons so they can be reached without a mouse --------

  name() {
    const wanted = [...this.figures.values()].map((f) => ({ id: f.id, name: f.data.name, kind: f.data.kind }));
    wanted.push({ id: "story", name: "Your story", kind: "story" });
    for (const label of [...this.labels.children]) if (!wanted.some((w) => w.id === label.dataset.id)) label.remove();
    for (const w of wanted) {
      let label = this.labels.querySelector(`[data-id="${w.id}"]`);
      if (!label) {
        label = document.createElement("button");
        label.type = "button";
        label.dataset.id = w.id;
        label.dir = "auto";
        label.onclick = () => this.onFigure(w.id);
        this.labels.append(label);
      }
      label.dataset.kind = w.kind;
      if (label.textContent !== w.name) label.textContent = w.name;
      label.classList.toggle("away", Boolean(this.focused && this.focused !== w.id));
      label.classList.toggle("near", [this.hovered, this.focused, this.focused ? null : this.about].includes(w.id));
    }
  }

  // Drawing --------------------------------------------------------------

  tick(now) {
    this.frame = 0;
    if (document.hidden || !this.world || !this.shown) return;
    const step = Math.min(now - this.last, 100) / 1000;
    // Twinkling needs few frames. Only movement gets all of them.
    const pause = !document.hasFocus() ? 200 : this.meteors.length || now < this.lively ? 0 : 30;
    if (now - this.last < pause) return this.again(now);
    this.last = now;
    const pull = this.still ? 1 : 1 - Math.exp(-step * 3.1);
    const before = { ...this.cam };
    if (this.drag || Math.abs(this.camTo.x - this.cam.x) + Math.abs(this.camTo.y - this.cam.y) + Math.abs(this.camTo.z - this.cam.z) > 0.0005) this.lively = now + 300;
    for (const k of ["x", "y", "z"]) this.cam[k] += (this.camTo[k] - this.cam[k]) * pull;
    this.lean.x += (this.lean.tx - this.lean.x) * pull * 0.6;
    this.lean.y += (this.lean.ty - this.lean.y) * pull * 0.6;
    const { a } = this.size;
    if (Math.abs(before.x - this.cam.x) + Math.abs(before.y - this.cam.y) + Math.abs(before.z - this.cam.z) > 0.00002 || !this.followed) {
      this.followed = true;
      this.sky.follow(this.cam.x, this.cam.y, this.cam.z, 0.5 + ((this.moon.x - this.cam.x) * this.cam.z) / a, 0.5 + (this.moon.y - this.cam.y) * this.cam.z);
    }
    // The near stars lean a little with the pointer. The far sky does not, and so there is depth.
    this.view = this.still ? this.cam : { x: this.cam.x + this.lean.x, y: this.cam.y + this.lean.y, z: this.cam.z };
    this.draw(now, step);
    this.again(now);
  }

  /** One more frame, if there is anything to see in it. While the companion is reading the graphics chip is busy, so the
   *  stars stop twinkling and only a real movement is drawn. */
  again(now) {
    const reading = document.body.classList.contains("asking");
    if (now < (reading ? this.lively : this.awake) || this.meteors.length || this.drag) this.frame = requestAnimationFrame((t) => this.tick(t));
  }

  draw(now, step) {
    const { w, h } = this.size;
    const dpr = Math.min(devicePixelRatio || 1, 2);
    if (this.canvas.width !== Math.round(w * dpr) || this.canvas.height !== Math.round(h * dpr)) Object.assign(this.canvas, { width: Math.round(w * dpr), height: Math.round(h * dpr) });
    const x = this.x;
    x.setTransform(dpr, 0, 0, dpr, 0, 0);
    x.clearRect(0, 0, w, h);
    x.globalCompositeOperation = "lighter";
    const drift = this.still ? 1 : 1 - Math.exp(-step * 1.5);
    const flying = new Set(this.meteors.map((m) => m.star));
    const settle = (p) => { p.x += (p.tx - p.x) * drift; p.y += (p.ty - p.y) * drift; };
    for (const s of this.stars.values()) if (!flying.has(s)) settle(s);
    for (const f of this.figures.values()) settle(f.core);

    const lit = (ids) => !this.focused || ids.includes(this.focused);
    const chosen = this.focused || this.about;
    for (const f of this.figures.values()) {
      const near = this.hovered === f.id || chosen === f.id || (this.hovered && f.members.some((m) => m.id === this.hovered));
      const alpha = (lit([f.id]) ? (near ? 0.66 : 0.34) : 0.17);
      const [r, g, b] = COLOR[f.data.kind];
      x.strokeStyle = `rgb(${r},${g},${b})`;
      x.lineWidth = near ? 1.25 : 1;
      f.edges.forEach(([p, q], i) => {
        const t = this.still ? 1 : ease((now - f.drawn - i * 130) / 900);
        if (t <= 0) return;
        const from = this.toScreen(p), to = this.toScreen(q);
        const long = Math.hypot(to.x - from.x, to.y - from.y);
        const clear = 8;
        if (long <= clear * 2.2) return;
        const ux = (to.x - from.x) / long, uy = (to.y - from.y) / long;
        x.globalAlpha = alpha * Math.min(1, 160 / long + 0.35);
        x.beginPath();
        x.moveTo(from.x + ux * clear, from.y + uy * clear);
        x.lineTo(from.x + ux * (clear + (long - clear * 2) * t), from.y + uy * (clear + (long - clear * 2) * t));
        x.stroke();
      });
    }

    const zoom = Math.sqrt(this.cam.z);
    for (const s of this.stars.values()) {
      if (flying.has(s)) continue;
      const age = (now - s.born) / 1000;
      if (age < 0) continue;
      const flare = age < 1.6 ? 1 + 2.6 * Math.exp(-age * 3.2) : 1;
      const breath = this.still ? 1 : 0.86 + 0.14 * Math.sin(now / 1000 * s.pace + s.phase);
      const picked = this.hovered === s.id || this.marked === s.id;
      const dim = this.focused && !lit(s.data.figures.concat(s.data.owner)) ? 0.4 : 1;
      const grain = s.bold || picked ? Math.sqrt(this.grain) : this.grain;
      this.star(s, s.kind, grain * (s.kind === "haze" ? 21 + 30 * s.big : 15 + 25 * s.big) * zoom * flare * (picked ? 1.5 : 1), Math.min(1, age * 2.2) * breath * dim * (s.bold || picked ? 1 : 0.45 + 0.55 * this.grain), picked || (s.big > (s.kind === "haze" ? 0.72 : 0.86) && (s.bold || this.grain > 0.8)));
      if (this.marked === s.id) this.ring(s, now);
    }
    for (const f of this.figures.values()) {
      const near = this.hovered === f.id || chosen === f.id;
      const known = f.data.answered / f.data.questions;
      const age = (now - f.core.born) / 1000;
      this.star(f.core, f.data.kind, (44 + 30 * known) * zoom * (near ? 1.2 : 1) * (1 + 2 * Math.exp(-Math.max(0, age) * 2.4)), (lit([f.id]) ? 1 : 0.45) * (this.still ? 1 : 0.92 + 0.08 * Math.sin(now / 900 + f.r * 99)), true);
    }
    this.meteors = this.meteors.filter((m) => this.fly(m, now));
    x.globalAlpha = 1;
    this.place();
  }

  star(p, kind, size, alpha, spikes) {
    const s = this.toScreen(p);
    if (s.x < -60 || s.y < -60 || s.x > innerWidth + 60 || s.y > innerHeight + 60) return;
    this.x.globalAlpha = alpha;
    this.x.drawImage((spikes ? this.bright : this.sprites)[kind], s.x - size / 2, s.y - size / 2, size, size);
  }

  ring(p, now) {
    const s = this.toScreen(p);
    const x = this.x;
    for (const shift of [0, 0.5]) {
      const t = this.still ? 0.4 : (now / 2600 + shift) % 1;
      x.globalAlpha = (1 - t) * 0.6;
      x.strokeStyle = "#cfe0ff";
      x.lineWidth = 1;
      x.beginPath();
      x.arc(s.x, s.y, 9 + t * 26, 0, 6.2832);
      x.stroke();
    }
  }

  fly(m, now) {
    if (now < m.start) return true;
    const t = Math.min(1, (now - m.start) / m.long);
    const at = (k) => {
      const e = m.straight ? 1 - Math.pow(1 - k, 2.2) : k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2;
      const lift = m.straight ? 0 : Math.sin(e * Math.PI) * 0.09;
      return { x: m.from.x + (m.star.tx - m.from.x) * e + lift * 0.6, y: m.from.y + (m.star.ty - m.from.y) * e + lift };
    };
    const x = this.x;
    const [r, g, b] = COLOR[m.star.kind];
    x.strokeStyle = `rgb(${r},${g},${b})`;
    x.lineCap = "butt";
    let from = this.toScreen(at(Math.max(0, t - 0.24)));
    for (let i = 1; i <= 24; i++) {
      const to = this.toScreen(at(Math.max(0, t - 0.24 + i * 0.01)));
      x.globalAlpha = Math.pow(i / 24, 2) * 0.75;
      x.lineWidth = 0.4 + (i / 24) * 1.8;
      x.beginPath();
      x.moveTo(from.x, from.y);
      x.lineTo(to.x, to.y);
      x.stroke();
      from = to;
    }
    this.star(at(t), m.star.kind, 58, 1, true);
    Object.assign(m.star, at(t));
    if (t < 1) return true;
    m.star.born = now;
    return false;
  }

  place() {
    for (const label of this.labels.children) {
      const f = this.figures.get(label.dataset.id);
      const moon = label.dataset.id === "story";
      if (!f && !moon) continue;
      let p;
      if (moon) p = { x: this.moon.x, y: this.moon.y - 0.062 };
      else {
        const low = Math.min(f.core.y, ...f.members.filter((m) => m.bold && m.data.figures.length === 1).map((m) => m.y));
        p = { x: f.core.x, y: Math.max(low, Math.min(f.core.y, this.floor)) };
      }
      const s = this.toScreen(p);
      // A name that would sit behind the question steps aside for it.
      label.classList.toggle("under", s.y > this.size.h - GUIDE - 24 && !label.classList.contains("near"));
      label.style.transform = `translate(${s.x.toFixed(1)}px, ${(s.y + (moon ? 6 : 15)).toFixed(1)}px) translateX(-50%)`;
    }
  }
}
