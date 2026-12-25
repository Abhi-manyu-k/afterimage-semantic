// World as a graph: the same names and the same connections as the lines, seen from further away. A line between two names is
// one the writer wrote. It is worked out once, stays where it is put, and nothing moves unless it is moved.

const SVG = "http://www.w3.org/2000/svg";
const PAGES = 250; // more than this is a fog
const el = (tag, props = {}, ...inside) => { const e = document.createElementNS(SVG, tag); for (const [k, v] of Object.entries(props)) e.setAttribute(k, v); e.append(...inside); return e; };
const chance = (text) => { let h = 2166136261; for (const c of text) h = Math.imul(h ^ c.charCodeAt(0), 16777619); return ((h ^ (h >>> 13)) >>> 0) / 4294967296; };
const shorten = (text, most) => (text.length > most ? `${text.slice(0, most).replace(/\s+\S*$/, "")}…` : text);
const ruler = document.createElement("canvas").getContext("2d");
const LABEL = 20; // how tall a name is

/** Push names apart, pull what belongs together closer, and let it come to rest. Those already placed (`held`) stay put.
    There is no chance in it: the same world always settles the same way. */
export function settle(nodes, links, rounds = 320) {
  const at = new Map(nodes.map((n, i) => [n.id, i]));
  const ends = links.map((l) => [nodes[at.get(l.a)], nodes[at.get(l.b)], l]).filter(([a, b]) => a && b);
  for (const n of nodes) { n.vx = n.vy = 0; n.ties = 0; }
  for (const [a, b] of ends) { a.ties++; b.ties++; }
  for (let round = 0; round < rounds; round++) {
    const heat = (1 - round / rounds) ** 1.6;
    for (const [a, b, l] of ends) {
      if (a.held && b.held) continue;
      const dx = b.x + b.vx - a.x - a.vx || 0.1, dy = b.y + b.vy - a.y - a.vy || 0.1;
      const far = Math.hypot(dx, dy);
      const pull = ((far - (l.page ? 58 : 150)) / far) * heat * (l.page ? 0.5 : 0.7) / Math.min(a.ties, b.ties);
      const share = a.ties / (a.ties + b.ties);
      if (!b.held) { b.vx -= dx * pull * share; b.vy -= dy * pull * share; }
      if (!a.held) { a.vx += dx * pull * (1 - share); a.vy += dy * pull * (1 - share); }
    }
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      if (!a.held) {
        a.vx -= a.x * 0.035 * heat;
        a.vy -= a.y * 0.075 * heat; // windows are wider than they are tall
      }
      for (let j = i + 1; j < nodes.length; j++) {
        const b = nodes[j];
        if (a.held && b.held) continue;
        const dx = b.x - a.x || (chance(a.id + b.id) - 0.5), dy = b.y - a.y || (chance(b.id + a.id) - 0.5);
        const near = Math.max(dx * dx + dy * dy, 120);
        if (near > 360000) continue;
        const push = heat / near;
        if (!a.held) { a.vx -= dx * push * b.weight; a.vy -= dy * push * b.weight; }
        if (!b.held) { b.vx += dx * push * a.weight; b.vy += dy * push * a.weight; }
      }
    }
    for (const n of nodes) {
      if (n.held) { n.vx = n.vy = 0; continue; }
      n.x += n.vx *= 0.58;
      n.y += n.vy *= 0.58;
    }
    if (round % 4 === 0 || round > rounds - 30) apart(nodes);
  }
}

/** No name sits on another name, or on a page. */
function apart(nodes) {
  const middle = (n) => (n.page ? n.y : n.y + LABEL / 2 + 2);
  for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
    const a = nodes[i], b = nodes[j];
    if (a.held && b.held) continue;
    const dx = b.x - a.x, dy = middle(b) - middle(a);
    const wide = (a.wide + b.wide) / 2 + 10 - Math.abs(dx), tall = (a.tall + b.tall) / 2 + 8 - Math.abs(dy);
    if (wide <= 0 || tall <= 0) continue;
    const sideways = wide < tall;
    const step = (sideways ? wide * (dx < 0 ? -1 : 1) : tall * (dy < 0 ? -1 : 1)) * 0.5;
    const key = sideways ? "x" : "y";
    if (a.held) b[key] += step * 2; else if (b.held) a[key] -= step * 2; else { a[key] -= step; b[key] += step; }
  }
}

export class Graph {
  /** `chosen` is told what was clicked: ({ name }) or ({ page }) or ({ tie, over }) or null for nothing. */
  constructor(root, { chosen }) {
    this.root = root;
    this.chosen = chosen;
    this.lines = el("g");
    this.dots = el("g");
    this.svg = el("svg", { role: "group", "aria-label": "Everyone and everything in your world, and what connects them" }, this.lines, this.dots);
    this.tip = Object.assign(document.createElement("p"), { className: "graph-tip", hidden: true, dir: "auto" });
    root.prepend(this.svg, this.tip); // under the buttons that belong to it
    this.nodes = [];
    this.links = [];
    this.view = this.aim = { x: 0, y: 0, k: 1 };
    this.picked = "";
    this.still = matchMedia("(prefers-reduced-motion: reduce)");
    this.hands();
    new ResizeObserver(() => { if (!root.clientWidth) return; if (this.touched) this.place(); else this.fit(); }).observe(root);
  }

  // What is in it ----------------------------------------------------

  /** `world` is what /api/world says. `pages` shows the pages and notes that hold the names together. */
  show(world, { pages }) {
    this.key = `afterimage.graph.${world.book}`;
    let kept = {};
    try { kept = JSON.parse(localStorage.getItem(this.key) || "{}"); } catch { /* laid out again */ }
    if (this.nodes.length && this.book === world.book) for (const n of this.nodes) kept[n.id] = [n.x, n.y];
    const fresh = this.book !== world.book || !this.nodes.length;
    this.book = world.book;

    const names = world.figures.filter((f) => f.kind !== "story" || world.threads.some((t) => t.a === f.id || t.b === f.id));
    const there = new Set(names.map((f) => f.id));
    const times = new Map();
    for (const t of world.threads) for (const id of [t.a, t.b]) times.set(id, (times.get(id) || 0) + t.count);
    ruler.font = `400 16px ${getComputedStyle(this.root).getPropertyValue("--serif")}`;
    this.nodes = names.map((f) => {
      const r = 5 + Math.min(9, Math.sqrt(times.get(f.id) || 0) * 2.2);
      const label = f.kind === "story" ? "Your story" : shorten(f.name, 30);
      return { id: f.id, kind: f.kind, name: f.name, label, r, wide: Math.max(r * 2, ruler.measureText(label).width), tall: r * 2 + LABEL, weight: 1150 };
    });
    this.links = world.threads.filter((t) => there.has(t.a) && there.has(t.b)).map((t) => ({ a: t.a, b: t.b, tie: t, wide: Math.min(5, 1 + Math.log2(t.count)) }));
    if (pages) {
      const sheets = world.stars.filter((s) => !s.owner && s.figures.some((id) => there.has(id))).slice(0, PAGES);
      for (const s of sheets) {
        this.nodes.push({ id: s.id, page: true, name: s.called || s.excerpt, r: 4, wide: 9, tall: 11, weight: 190 });
        for (const id of s.figures) if (there.has(id)) this.links.push({ a: id, b: s.id, page: true });
      }
    }
    this.beside = new Map(this.nodes.map((n) => [n.id, new Set([n.id])]));
    this.byId = new Map(this.nodes.map((n) => [n.id, n]));
    for (const l of this.links) {
      l.na = this.byId.get(l.a);
      l.nb = this.byId.get(l.b);
      this.beside.get(l.a).add(l.b);
      this.beside.get(l.b).add(l.a);
    }
    this.nameNodes = this.nodes.filter((m) => !m.page).sort((a, b) => b.r - a.r || chance(a.id) - chance(b.id));

    this.lay(kept);
    this.draw();
    if (fresh) this.touched = false;
    if (this.touched) this.place(); else { if (!fresh) this.place(); this.fit(!fresh); }
    this.pick(this.picked);
  }

  /** Those who have a place keep it. Someone new is put near whoever they belong with. The names are settled first, and the
      pages around them, so that showing the pages moves nobody. */
  lay(kept) {
    const by = this.byId || new Map(this.nodes.map((n) => [n.id, n]));
    for (const n of this.nodes) if (kept[n.id]) { [n.x, n.y] = kept[n.id]; n.held = true; }
    const names = this.nodes.filter((n) => !n.page), sheets = this.nodes.filter((n) => n.page);
    const newcomers = names.filter((n) => !n.held).length;
    if (!newcomers && sheets.every((n) => n.held)) return;
    if (newcomers * 2 > names.length) for (const n of this.nodes) n.held = false; // mostly new: start over
    for (const [some, among, rounds] of [[names, names, 320], [sheets, this.nodes, 140]]) {
      const lost = some.filter((n) => !n.held).sort((a, b) => this.beside.get(b.id).size - this.beside.get(a.id).size || chance(a.id) - chance(b.id));
      if (!lost.length) continue;
      lost.forEach((n, i) => {
        const near = [...this.beside.get(n.id)].map((id) => by.get(id)).filter((m) => m !== n && !m.page && m.x !== undefined);
        const mean = (key) => (near.length ? near.reduce((sum, m) => sum + m[key], 0) / near.length : 0);
        const turn = n.page ? chance(n.id) * Math.PI * 2 : i * 2.39996;
        const out = n.page ? 50 : near.length ? 120 : 60 * Math.sqrt(i + 0.6);
        n.x = mean("x") + Math.cos(turn) * out;
        n.y = mean("y") + Math.sin(turn) * out * 0.7;
      });
      settle(among, this.links, rounds);
      for (const n of some) { n.x = Math.round(n.x); n.y = Math.round(n.y); n.held = true; } // as it will be remembered
    }
    this.keep();
  }

  keep() {
    try { localStorage.setItem(this.key, JSON.stringify(Object.fromEntries(this.nodes.map((n) => [n.id, [Math.round(n.x), Math.round(n.y)]])))); } catch { /* storage full or off */ }
  }

  /** Forget where everything was put, and lay it out afresh. */
  tidy() {
    for (const n of this.nodes) { n.held = false; n.x = n.y = undefined; }
    this.lay({});
    this.touched = false;
    this.fit(true);
  }

  // Drawing ----------------------------------------------------------

  draw() {
    this.lines.replaceChildren(...[...this.links].sort((a, b) => Boolean(b.page) - Boolean(a.page)).map((l) => {
      l.line = el("line", { class: l.page ? "to-page" : "tie", "stroke-width": l.page ? 1 : l.wide });
      if (l.page) return l.line;
      l.reach = el("line", { class: "reach" }); // easier to point at than the line itself
      l.g = el("g", { class: "tied" }, l.line, l.reach);
      l.g.link = l;
      return l.g;
    }));
    this.dots.replaceChildren(...[...this.nodes].sort((a, b) => Boolean(b.page) - Boolean(a.page)).map((n) => {
      n.g = n.page
        ? el("g", { class: "sheetlet" }, el("rect", { x: -9, y: -10, width: 18, height: 20, class: "reach" }), el("rect", { x: -3.5, y: -4.5, width: 7, height: 9, rx: 1.2, class: "leaf" }))
        : el("g", { class: "name", "data-kind": n.kind, tabindex: 0, role: "button", "aria-label": this.tells(n) },
          el("circle", { r: Math.max(16, n.r + 7), class: "reach" }), el("circle", { r: n.r, class: "dot" }), el("text", { y: n.r + 16 }));
      if (!n.page) { n.text = n.g.lastChild; n.text.textContent = n.label; if (n.label !== n.name) n.g.append(Object.assign(el("title"), { textContent: n.name })); }
      n.g.node = n;
      return n.g;
    }));
  }

  tells(n) {
    const names = [];
    const neighbors = this.beside?.get(n.id);
    if (neighbors) {
      for (const id of neighbors) {
        if (id === n.id) continue;
        const m = this.byId?.get(id);
        if (m && !m.page) names.push(m.label);
      }
    }
    return names.length ? `${n.label}, with ${names.join(", ")}` : n.label;
  }

  /** Put everything where the view says. Names keep their size however far away they are, and the lesser of two that would overlap is left out. */
  place() {
    const { x, y, k } = this.view;
    const size = Math.min(1.25, Math.max(0.72, k));
    const scaleStr = size.toFixed(2);
    for (const n of this.nodes) {
      n.sx = n.x * k + x;
      n.sy = n.y * k + y;
      n.sxStr = n.sx.toFixed(1);
      n.syStr = n.sy.toFixed(1);
      n.g.setAttribute("transform", n.page ? `translate(${n.sxStr} ${n.syStr}) scale(${scaleStr})` : `translate(${n.sxStr} ${n.syStr})`);
    }
    for (const l of this.links) {
      const a = l.na, b = l.nb;
      l.line.setAttribute("x1", a.sxStr); l.line.setAttribute("y1", a.syStr);
      l.line.setAttribute("x2", b.sxStr); l.line.setAttribute("y2", b.syStr);
      if (!l.page) {
        l.reach.setAttribute("x1", a.sxStr); l.reach.setAttribute("y1", a.syStr);
        l.reach.setAttribute("x2", b.sxStr); l.reach.setAttribute("y2", b.syStr);
      }
    }
    const said = [];
    const pickedNode = this.picked ? this.byId?.get(this.picked) : null;
    const placeLabel = (n) => {
      const box = [n.sx - n.wide / 2 - 3, n.sy + n.r + 3, n.sx + n.wide / 2 + 3, n.sy + n.r + LABEL];
      const hidden = said.some((o) => box[0] < o[2] && box[2] > o[0] && box[1] < o[3] && box[3] > o[1]);
      n.g.classList.toggle("unsaid", hidden);
      if (!hidden) said.push(box);
    };
    if (pickedNode && !pickedNode.page) placeLabel(pickedNode);
    for (const n of this.nameNodes || []) {
      if (n !== pickedNode) placeLabel(n);
    }
  }

  /** The part of the window there is to draw in, or the part of it that the open panel leaves. */
  room(beside = false) {
    const { clientWidth: w, clientHeight: h } = this.root;
    const cover = beside && document.body.classList.contains("side-open") ? document.getElementById("world-side").offsetWidth : 0;
    return { left: 26, top: 70, right: Math.max(160, w - cover - 26), bottom: h - 70 };
  }

  /** How much room some of them take. Names stay the same size at any distance. */
  span(nodes, k) {
    const box = [Infinity, Infinity, -Infinity, -Infinity];
    for (const n of nodes) {
      const half = n.wide / 2, x = n.x * k, y = n.y * k;
      box[0] = Math.min(box[0], x - half); box[1] = Math.min(box[1], y - n.r); box[2] = Math.max(box[2], x + half); box[3] = Math.max(box[3], y + n.r + (n.page ? 0 : LABEL));
    }
    return box;
  }

  /** The nearest that all of `nodes` can be seen from, and no nearer than `k`. */
  closest(nodes, { left, top, right, bottom }, k) {
    let box = this.span(nodes, k);
    while (k > 0.2 && (box[2] - box[0] > right - left || box[3] - box[1] > bottom - top)) box = this.span(nodes, k *= 0.97);
    return { k, box };
  }

  fit(gently = false) {
    if (!this.nodes.length || !this.root.clientWidth) return;
    const room = this.room(), { k, box } = this.closest(this.nodes, room, 1.3);
    this.go({ k, x: (room.left + room.right - box[0] - box[2]) / 2, y: (room.top + room.bottom - box[1] - box[3]) / 2 }, gently);
  }

  go(to, gently = false) {
    cancelAnimationFrame(this.moving);
    this.aim = to;
    const from = { ...this.view }, start = performance.now();
    if (!gently || this.still.matches || (from.k === to.k && Math.hypot(to.x - from.x, to.y - from.y) < 1)) { this.view = to; this.place(); return; }
    const step = (now) => {
      const t = Math.min(1, Math.max(0, now - start) / 260), e = 1 - (1 - t) ** 3;
      this.view = t < 1 ? { x: from.x + (to.x - from.x) * e, y: from.y + (to.y - from.y) * e, k: from.k + (to.k - from.k) * e } : to;
      this.place();
      if (t < 1) this.moving = requestAnimationFrame(step);
    };
    this.moving = requestAnimationFrame(step);
  }

  zoom(by, sx, sy) {
    const k = Math.min(3.2, Math.max(0.2, this.view.k * by));
    const real = k / this.view.k;
    this.touched = true;
    this.go({ k, x: sx - (sx - this.view.x) * real, y: sy - (sy - this.view.y) * real });
  }

  // Looking closer ---------------------------------------------------

  /** Bring out one name or page and whatever it is tied to. */
  light(id = "", tie = null) {
    const near = tie ? new Set([tie.a, tie.b]) : this.beside?.get(id);
    this.svg.classList.toggle("looking", Boolean(near));
    for (const n of this.nodes) n.g.classList.toggle("near", Boolean(near?.has(n.id)));
    for (const l of this.links) (l.g || l.line).classList.toggle("near", tie ? l.tie === tie : Boolean(near) && (l.a === id || l.b === id));
  }

  /** `id` is open in the panel beside the graph. It stays lit, and the graph moves over just enough for it and whatever it is
      tied to to be seen. */
  pick(id = "") {
    const before = this.picked;
    this.picked = this.nodes.some((n) => n.id === id) ? id : "";
    for (const n of this.nodes) n.g.classList.toggle("picked", n.id === this.picked);
    this.light(this.picked);
    if (!this.picked) { if (before && !this.touched) this.fit(true); return; }
    if (!this.root.clientWidth) return;
    const room = this.room(true), near = this.nodes.filter((n) => this.beside.get(id).has(n.id)), n = near.find((m) => m.id === id);
    const { k, box } = this.closest(near, room, this.aim.k);
    let x = this.aim.x + n.x * (this.aim.k - k), y = this.aim.y + n.y * (this.aim.k - k);
    x += Math.max(0, room.left - box[0] - x) || Math.min(0, room.right - box[2] - x);
    y += Math.max(0, room.top - box[1] - y) || Math.min(0, room.bottom - box[3] - y);
    if (k !== this.aim.k || Math.hypot(x - this.aim.x, y - this.aim.y) > 1) this.go({ k, x, y }, true); else this.place();
  }

  point(target) {
    const n = target?.closest?.(".name, .sheetlet")?.node, l = target?.closest?.(".tied")?.link;
    if (n === this.over && l === this.overTie) return;
    this.over = n; this.overTie = l;
    this.tip.hidden = !n?.page;
    if (n?.page) {
      this.tip.textContent = n.name;
      this.tip.style.left = `${Math.max(90, Math.min(this.root.clientWidth - 90, n.sx))}px`;
      this.tip.style.top = `${n.sy}px`;
    }
    if (n) this.light(n.id); else if (l) this.light("", l.tie); else this.light(this.picked);
    this.chosen(l ? { tie: l.tie, over: true } : { over: true });
  }

  // Hands ------------------------------------------------------------

  hands() {
    const { svg } = this;
    const here = (e) => { const r = svg.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
    let held = null, dragRaf = 0, dragDx = 0, dragDy = 0;
    const applyDrag = () => {
      dragRaf = 0;
      if (!held || !held.moved) return;
      if (held.n) { for (const [m, mx, my] of held.from) { m.x = mx + dragDx / this.view.k; m.y = my + dragDy / this.view.k; } this.place(); }
      else this.go({ ...held.view, x: held.view.x + dragDx, y: held.view.y + dragDy });
    };
    svg.addEventListener("pointerdown", (e) => {
      if (e.button) return;
      const n = e.target.closest(".name, .sheetlet")?.node;
      const [x, y] = here(e);
      // The pages that are only about this name come along with it.
      const along = n ? this.nodes.filter((m) => m.page && !n.page && this.beside.get(m.id).size === 2 && this.beside.get(m.id).has(n.id)) : [];
      held = { x, y, n, target: e.target, moved: false, view: { ...this.view }, from: [n, ...along].filter(Boolean).map((m) => [m, m.x, m.y]) };
      svg.setPointerCapture(e.pointerId);
    });
    svg.addEventListener("pointermove", (e) => {
      if (!held) return this.point(e.target);
      const [x, y] = here(e), dx = x - held.x, dy = y - held.y;
      if (!held.moved && Math.hypot(dx, dy) < 5) return undefined;
      if (!held.moved) { held.moved = true; this.point(null); svg.classList.add("holding"); }
      this.touched = true;
      dragDx = dx; dragDy = dy;
      if (!dragRaf) dragRaf = requestAnimationFrame(applyDrag);
      return undefined;
    });
    const drop = (e) => {
      if (!held) return;
      if (dragRaf) { cancelAnimationFrame(dragRaf); dragRaf = 0; if (held.moved) applyDrag(); }
      const { moved, n, target } = held;
      held = null;
      svg.classList.remove("holding");
      if (moved) { if (n) this.keep(); return; }
      if (e.type === "pointercancel") return;
      const l = target.closest(".tied")?.link;
      this.chosen(n ? (n.page ? { page: n.id } : { name: n.id }) : l ? { tie: l.tie } : null);
    };
    svg.addEventListener("pointerup", drop);
    svg.addEventListener("pointercancel", drop);
    svg.addEventListener("pointerleave", () => { if (!held) this.point(null); });
    svg.addEventListener("dblclick", (e) => { if (!e.target.closest(".name, .sheetlet, .tied")) { this.touched = false; this.fit(true); } });
    svg.addEventListener("wheel", (e) => {
      e.preventDefault();
      const turn = e.deltaY * (e.deltaMode ? 24 : 1) * (e.ctrlKey ? 5 : 1);
      this.zoom(Math.exp(-Math.max(-90, Math.min(90, turn)) * 0.0022), ...here(e));
    }, { passive: false });
    // Pinching, the way a Mac's own web view tells of it.
    let pinch = 1;
    svg.addEventListener("gesturestart", (e) => { e.preventDefault(); pinch = 1; });
    svg.addEventListener("gesturechange", (e) => { e.preventDefault(); this.zoom(e.scale / pinch, ...here(e)); pinch = e.scale; });
    svg.addEventListener("keydown", (e) => {
      const n = e.target.closest?.(".name")?.node;
      if (n && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); this.chosen({ name: n.id }); }
    });
    svg.addEventListener("focusin", (e) => { const n = e.target.closest?.(".name")?.node; if (n && e.target.matches(":focus-visible")) this.light(n.id); });
    svg.addEventListener("focusout", () => this.light(this.picked));
  }
}
