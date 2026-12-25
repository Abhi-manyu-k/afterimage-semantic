// World: finding out who and what is in the scraps. One question at a time, answered in the writer's own words.
import { openGather, initGather } from "./gather.js";
import { Graph } from "./graph.js";
import { Talk, askFor, talks, wakeModel } from "./talk.js";
import { startPiece } from "./letters.js";
import { $, api, askText, attempt, latest, send, showToast, slideOver, todayDate, unsaved } from "./util.js";

const KIND = { person: "Person", place: "Place", thing: "Thing", law: "Way of this world" };
const GROUPS = [["person", "People"], ["place", "Places"], ["thing", "Things"], ["law", "Ways of this world"]];
const SOURCE = { obsidian: "From Obsidian", notes: "From Notes", file: "From a file", paste: "Pasted in", today: "From a morning page", written: "Written here", answer: "Your answer", piece: "From your pieces" };
const ASKS = [["unknown", "What don't I know yet?"], ["clash", "Do my notes disagree?"], ["whatif", "What if…"], ["scene", "Which moment is a scene?"]];

let goTo;
let openSettings;
let talk;
let world = null;
let step = null;
let subject = ""; // the figure whose panel is open
let shownStar = "";
let behind = ""; // the figure to go back to when that scrap is closed
let loose = false; // looking at the notes that are about nobody yet
let resting = false; // the guide is put away
let turn = 0; // so a slow answer never lands on a newer question
let reading = false;
let view = localStorage.getItem("afterimage.world.view") === "graph" ? "graph" : "lines";
let graph;
let tied = null; // the connection whose words are being shown under the graph

const open = () => document.body.dataset.room === "world";
const connected = () => (document.body.dataset.model || "off") !== "off";
const figure = (id) => world.figures.find((f) => f.id === id);

// What was waved away stays away until tomorrow.
const wavedKey = () => `afterimage.waved.${world?.book || ""}`;
function waved(add) {
  let kept = {};
  try { kept = JSON.parse(localStorage.getItem(wavedKey()) || "{}"); } catch { /* start again */ }
  const keys = kept.day === todayDate() ? kept.keys : [];
  if (add) { keys.push(add); localStorage.setItem(wavedKey(), JSON.stringify({ day: todayDate(), keys: keys.slice(-300) })); }
  return keys;
}
const draftKey = () => `afterimage.answer.${world.book}.${step.key}`;

async function refresh(fresh = "") {
  world = await latest("/api/world");
  $("world").classList.toggle("bare", !world.figures.length);
  $("world").classList.toggle("unlit", !world.stars.length && !world.figures.length);
  draw(fresh);
}

// What the writer has put together ------------------------------------

const make = (tag, props = {}, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
const said = (id) => (id === "story" ? "Your story" : figure(id)?.said || "");
const portrait = (id) => (world.two || []).find((p) => p.id === id);
const drifting = () => world.stars.filter((s) => !s.figures.length && !s.owner && !s.page && s.source !== "piece");

function nameButton(id, label = figure(id).name) {
  const b = make("button", { type: "button", textContent: label, dir: "auto", onclick: () => attempt(() => (subject === id ? closeSide() : openFigure(id))) });
  b.dataset.kind = id === "story" ? "story" : figure(id).kind;
  return b;
}

/** Everything in the middle and on the left. `fresh` is a scrap or a name that has just been kept, so it can be seen landing. */
let drawn = [];
function draw(fresh = "") {
  const about = subject || behind;
  const like = [world, about, shownStar, loose, view, withPages()];
  if (!fresh && like.every((x, i) => x === drawn[i])) return undefined; // it is all still there
  drawn = like;
  const list = $("index-list");
  const at = list.scrollTop;
  const entry = (id, label) => {
    const b = nameButton(id, label);
    if (about === id) b.setAttribute("aria-current", "true");
    if (portrait(id)) b.classList.add("lead", `hand-${portrait(id).hand}`);
    if (fresh && (id === fresh || world.stars.some((s) => s.id === fresh && s.owner === id))) b.classList.add("fresh");
    return b;
  };
  list.replaceChildren(entry("story", "Your story"));
  for (const [kind, title] of GROUPS) {
    let some = world.figures.filter((f) => f.kind === kind);
    if (!some.length) continue;
    // The two who write to each other come first, each in their own hand.
    if (kind === "person") some = [...(world.two || []).map((p) => figure(p.id)), ...some.filter((f) => !portrait(f.id))];
    const head = make("h2", { textContent: title });
    head.dataset.kind = kind;
    list.append(head, ...some.map((f) => entry(f.id)));
  }
  const others = world.names.slice(0, 6);
  if (others.length) {
    list.append(make("h2", { textContent: "Also in your pages" }), ...others.map((n) => make("button", { type: "button", className: "unplaced", textContent: n.name, dir: "auto", onclick: () => { turn++; setView("lines", false); hideGuide(false); show({ ...n, kind: "name", guess: n.kind, key: `name:${n.name}` }); } })));
  }
  if (drifting().length) {
    const b = make("button", { type: "button", className: "unplaced", textContent: "Notes about no one yet", onclick: () => { const now = !loose; setView("lines", false); loose = now; closeSide(); draw(); } });
    if (loose) b.setAttribute("aria-current", "true");
    list.append(make("h2"), b);
  }
  list.scrollTop = at;

  const seen = view === "graph" && world.figures.length > 0;
  $("world").classList.toggle("graph", seen);
  for (const b of $("world-view").children) b.setAttribute("aria-pressed", String((b.value === "graph") === seen));
  if (seen) return drawGraph(about);
  $("world").classList.toggle("two", Boolean(world.two?.length));
  const box = $("world-threads");
  const same = box.dataset.about === `${about}${loose}`;
  const was = box.scrollTop;
  box.dataset.about = `${about}${loose}`;
  if (loose && !about) box.replaceChildren(make("h2", { textContent: "Notes about no one yet" }), ...drifting().map((s) => make("button", { type: "button", className: "thread-line", textContent: s.excerpt, dir: "auto", onclick: () => attempt(() => openStar(s.id)) })));
  else box.replaceChildren(...together(about, fresh));
  box.scrollTop = same ? was : 0;
  box.querySelector(".fresh")?.scrollIntoView({ block: "nearest" });
  return undefined;
}

/** Lines or graph. Going to the lines to answer something is not a change of mind, so only a choice is remembered. */
function setView(to, chosen = true) {
  view = to;
  if (chosen) localStorage.setItem("afterimage.world.view", to);
  loose = false;
  showTie(null);
  draw();
}
export const seeWorld = async (to) => { if (!open()) await goTo("world"); setView(to); };

const withPages = () => localStorage.getItem("afterimage.world.pages") === "yes"; // names alone are simpler, until asked for more

function drawGraph(about) {
  $("graph-pages").setAttribute("aria-pressed", String(withPages()));
  $("graph-none").classList.toggle("hidden", world.threads.length > 0 || world.figures.length < 2);
  graph.show(world, { pages: withPages() });
  graph.pick(shownStar || about);
}

/** What the writer wrote that ties these two together. Pointing shows it, clicking keeps it there. */
function showTie(tie, stay = false) {
  tied = tie && stay ? tie : null;
  $("graph-line").classList.toggle("hidden", !tie);
  $("graph-line").classList.toggle("stays", stay);
  if (tie) $("graph-line").replaceChildren(thread(tie, tie.lines, "", ""));
}

function fromGraph(what) {
  if (what?.over) { if (!tied) showTie(what.tie || null); return; }
  if (what?.tie) { showTie(what.tie, true); return; }
  const had = tied;
  showTie(null);
  if (what?.name) attempt(() => (subject === what.name ? closeSide() : openFigure(what.name)));
  else if (what?.page) attempt(() => (shownStar === what.page ? closeSide() : openStar(what.page)));
  else if (!had) closeSide();
}

function together(about, fresh) {
  const here = world.threads.filter((t) => !about || t.a === about || t.b === about);
  const shown = new Set();
  const rows = [];
  if (about) {
    // One line can tie this name to several others. It is one thing that was said, so it is shown once, under all of them.
    const said = new Map();
    for (const t of here) for (const e of t.lines) {
      if (!said.has(e.line)) said.set(e.line, { t, e, who: [] });
      said.get(e.line).who.push(t.a === about ? t.b : t.a);
    }
    const alike = {};
    for (const s of said.values()) (alike[s.who.join()] ??= []).push(s);
    for (const some of Object.values(alike)) rows.push(thread(some[0].t, some.map((s) => s.e), about, fresh, some[0].who));
  }
  for (const t of about ? [] : here) {
    // One line can hold several names. It is shown once, for the pair it says most about.
    const lines = [...t.lines].sort((x, y) => shown.has(x.line) - shown.has(y.line));
    if (shown.has(lines[0].line)) continue;
    shown.add(lines[0].line);
    rows.push(thread(t, lines, about, fresh));
  }
  const title = about && about !== "story" ? make("h2", { dir: "auto", textContent: `${said(about).replace(/^./u, (c) => c.toUpperCase())} and…` }) : make("h2", { textContent: "Together, in your own words" });
  const two = about || !world.two?.length ? [] : [make("div", { className: "portraits" }, ...world.two.map((p) => cover(p, fresh)))];
  if (!rows.length && !two.length) {
    return about === "story" || !world.figures.length ? [] : [title, make("p", { className: "no-lines", textContent: about ? "Nobody and nothing else shares a line with this one yet." : "When two of these names share a line, in a page or in an answer, the line will be here." })];
  }
  const out = [...two, ...(rows.length ? [title, ...rows] : [])];
  if (!about && world.apart.length) {
    out.push(make("h2", { textContent: "Not on a page together yet" }), make("p", { className: "thread-apart" }, ...world.apart.map(([a, b]) => make("button", {
      type: "button", textContent: `${figure(a).name} and ${said(b)}`, dir: "auto", title: "Write a page with both of them", onclick: () => writeScene(`Put ${said(a)} and ${said(b)} in one room.`),
    }))));
  }
  return out;
}

function thread(t, lines, about, fresh, names = [t.a, t.b]) {
  const one = (e) => [
    make("button", { type: "button", className: "thread-line", textContent: `“${e.line}”`, dir: "auto", onclick: () => attempt(() => (e.star ? openStar(e.star, e.line) : openFigure(figure(t.a).kind === "law" ? t.a : t.b))) }),
    make("p", { className: "thread-from", textContent: e.label, dir: "auto" }),
  ];
  // A way of this world is its own line, so it is not written out twice.
  const who = names.filter((id) => id !== about && figure(id).name !== lines[0].line);
  const row = make("article", { className: "thread" }, ...one(lines[0]));
  if (who.length) row.prepend(make("p", { className: "thread-names" }, ...who.flatMap((id, i) => (i ? [i === who.length - 1 ? " and " : ", ", nameButton(id)] : [nameButton(id)]))));
  if (fresh && lines.some((e) => e.star === fresh)) row.classList.add("fresh");
  if (lines.length > 1) {
    const more = make("button", { type: "button", className: "thread-more", textContent: lines.length === 2 ? "One more line" : `${lines.length - 1} more lines` });
    more.onclick = () => more.replaceWith(...lines.slice(1).flatMap(one));
    row.append(more);
  }
  return row;
}

// The two who write to each other -------------------------------------
// How each of them writes, what they say about themselves, and what the other says about them. Counted and copied, never guessed.

/** What can be counted about how somebody writes. */
const counted = (p) => [...p.says, ...(p.words.length ? [`Comes back to ${p.words.join(", ")}.`] : [])].join(" ");

/** One line that says something about them, where it stands, and what the writer has built on it so far. */
function trait(p, l, fresh = "") {
  const row = make("article", { className: "trait" },
    l.who === "silent" ? make("p", { className: "trait-line plain", textContent: l.line, dir: "auto" })
      : make("button", { type: "button", className: "trait-line", textContent: `“${l.line}”`, dir: "auto", title: "Open the page it is on", onclick: () => attempt(() => openStar(l.star, l.line)) }));
  const foot = make("p", { className: "trait-from", dir: "auto" }, make("span", { textContent: l.label }));
  if (l.answered) row.append(foot, make("button", { type: "button", className: `trait-built${fresh && fresh === l.answered ? " fresh" : ""}`, textContent: l.answer, dir: "auto", title: "Change it", onclick: () => build(p, l) }));
  else {
    foot.append(make("button", { type: "button", className: "trait-build", textContent: "Build on it", onclick: () => build(p, l) }),
      make("button", { type: "button", className: "trait-not", textContent: "×", title: `Not a trait of ${p.name}`, ariaLabel: `Not a trait of ${p.name}`, onclick: () => setAside(p, l) }));
    row.append(foot);
  }
  return row;
}

/** What is seen of them at a glance: a line of their own, one about them, and one more. */
function cover(p, fresh) {
  const box = make("section", { className: "portrait" }, make("h2", { className: `portrait-name hand-${p.hand}`, dir: "auto" }, make("button", { type: "button", textContent: p.name, onclick: () => attempt(() => openFigure(p.id)) })));
  if (counted(p)) box.append(make("p", { className: "portrait-writes", textContent: counted(p) }));
  // What was built on last stays in sight, and there is always something left to build on.
  const newest = (a, b) => (b.answered === fresh) - (a.answered === fresh) || (a.since < b.since ? 1 : -1);
  const built = p.lines.filter((l) => l.answered).sort(newest).slice(0, 2);
  const first = [...built, ...p.lines.filter((l) => !l.answered).slice(0, 3 - built.length)];
  box.append(...first.map((l) => trait(p, l, fresh)));
  if (!p.lines.length) box.append(make("p", { className: "portrait-writes", textContent: `What ${p.name} says about themselves, and what ${p.other} says about them, is gathered here from your pages.` }));
  if (p.lines.length > first.length) box.append(make("button", { type: "button", className: "portrait-more", textContent: `More about ${p.name}`, onclick: () => attempt(() => openFigure(p.id)) }));
  return box;
}

/** All of it, at the top of what is known about them. What has been built on already is among the answers. */
function wholePortrait(p) {
  const some = (title, who) => { const lines = p.lines.filter((l) => l.who === who && !l.answered); return lines.length ? [heading(title), ...lines.map((l) => trait(p, l))] : []; };
  return [...(counted(p) ? [make("p", { className: "portrait-writes", textContent: counted(p) })] : []),
    ...some("In their own words", "own"), ...some(`What ${p.other} says`, "told"), ...some("Never brought up", "silent"), ...some("On your pages", "page")];
}

/** Ask something about that one line. The answer is kept with everything else that is known about them. */
function build(p, l, at = 0) {
  const [question, why] = l.asks[at % l.asks.length];
  if (innerWidth <= 760 && (subject || shownStar)) closeSide(); // there the question is underneath
  turn++;
  setView("lines", false);
  hideGuide(false);
  show({ kind: "question", key: `${p.id}:${l.key}`, owner: p.id, about: p.name, owner_kind: "person", question_key: l.key, question, why, quote: l.who === "silent" ? "" : l.line, was: l.answer, another: l.asks.length > 1 ? () => build(p, l, at + 1) : null });
}

async function setAside(p, l) {
  const put = async (aside) => { await send("POST", `/api/world/figures/${p.id}/lines`, { key: l.key, aside }); await refresh(); if (subject) await fillFigure(); };
  if (await attempt(() => put(true).then(() => true))) showToast("It won't be shown as one.", { label: "Undo", run: () => attempt(() => put(false)) });
}

// The guide -----------------------------------------------------------

async function nextStep() {
  const mine = ++turn;
  const got = await send("POST", "/api/world/next", { focus: subject, skip: waved() });
  if (mine !== turn || !open()) return;
  // Nothing left to ask about this one.
  if (got.step.kind === "rest" && subject) got.step = { kind: "rest", key: "rest", about: subject };
  show(got.step);
}

const button = (label, run, className = "") => Object.assign(document.createElement("button"), { type: "button", textContent: label, onclick: run, className: `guide-button ${className}` });

function show(next) {
  step = next;
  const guide = $("guide");
  const writes = ["question", "new"].includes(step.kind);
  const tell = { name: "", ask: "", quote: "", why: "", hint: "", ...TELL[step.kind](step) };
  $("guide-ask").textContent = tell.ask;
  $("guide-ask").classList.toggle("is-name", step.kind === "name");
  $("guide-quote").textContent = tell.quote;
  $("guide-why").textContent = tell.why;
  $("guide-ideas").replaceChildren();
  $("guide-field").classList.toggle("hidden", !writes);
  $("guide-actions").replaceChildren(...tell.actions);
  if (writes) {
    const box = $("guide-text");
    box.value = localStorage.getItem(draftKey()) || step.was || "";
    box.placeholder = tell.hint;
    grow(box);
    const talking = subject && $("world-side").dataset.tab === "talk"; // the cursor is in the conversation
    if (!resting && open() && !talking && !document.querySelector("dialog[open]")) box.focus({ preventScroll: true });
  }
  guide.classList.remove("arriving");
  void guide.offsetWidth;
  guide.classList.add("arriving");
}

const TELL = {
  gather: () => ({
    ask: "Who and what is in this book?",
    why: "Bring in what you have, from Notes or Obsidian or a drawer. The names in it come up here, each with the lines they are in.",
    actions: [button("Bring in my notes", openGather, "primary"), button("I have nothing written yet", () => show({ kind: "new", key: "new:person", new_kind: "person", question: "Who can you already see?", why: "A name is enough. If there isn't one yet, “the ferryman” or “my aunt, sort of” will do." }))],
  }),
  name: (s) => {
    const kinds = [["person", "A person"], ["place", "A place"], ["thing", "A thing"]].sort((a, b) => (b[0] === s.guess) - (a[0] === s.guess));
    const others = world.names.filter((n) => n.name !== s.name && !waved().includes(`name:${n.name}`)).slice(0, 5);
    const row = document.createElement("span");
    row.className = "guide-others";
    if (others.length) row.append("Also in your pages ", ...others.map((n) => button(n.name, () => { turn++; show({ ...n, kind: "name", guess: n.kind, key: `name:${n.name}` }); }, "plain")));
    return {
      ask: s.name,
      quote: s.line ? `“${s.line}”` : "",
      why: `In ${s.count === 1 ? "one" : s.count} of your pages and notes. Who or what is this?`,
      actions: [...kinds.map(([kind, label], i) => button(label, () => nameIt(kind, s.name), i ? "" : "primary")), button("Not a name", () => dismissName(s), "plain"), row],
    };
  },
  question: (s) => ({
    ask: s.question, quote: s.quote ? `“${s.quote}”` : "", why: s.why, hint: "In your own words. A fragment is fine.",
    actions: [button("Keep it", keep, "primary keep"), ...(s.another ? [button("Another question", s.another, "plain")] : []),
      s.was === undefined ? button("Something else", skip, "plain") : button("Not now", () => attempt(nextStep), "plain"),
      button("Ask me differently", askDifferently, "plain echo"), button("Three what-ifs", whatIfs, "plain echo")],
  }),
  new: (s) => ({
    ask: s.question, why: s.why, hint: s.new_kind === "law" ? "Say it the way someone there would." : "A name, or what you call them for now.",
    actions: [button("Add it", keep, "primary keep"), button("Something else", skip, "plain")],
  }),
  loose: (s) => {
    const row = document.createElement("span");
    row.className = "guide-chips";
    row.append(...world.figures.slice(0, 9).map((f) => {
      const b = button(f.name, () => tie(s.star_id, f.id));
      b.dataset.kind = f.kind;
      b.dir = "auto";
      return b;
    }));
    return {
      ask: "Who is this one about?", quote: s.body, why: "",
      actions: [row, button("Someone new", () => nameSomething(s.star_id), "plain"), button("Leave it for now", skip, "plain")],
    };
  },
  scene: (s) => ({
    ask: s.question, quote: s.want ? `What they want: ${s.want}` : "",
    why: "You don't need the rest of the book to write one scene. The rest often comes from writing it.",
    actions: [button(world.letters ? "Write it" : "Open a page for it", () => writeScene(s.question), "primary"), button("Not yet", skip, "plain")],
  }),
  rest: (s) => ({
    ask: s.about ? "That's all I'd ask about this one for now." : "That's enough for one night.",
    why: s.about ? "" : "What you've said comes back under a page whenever you write about it. The next question is waiting in the writing.",
    actions: s.about ? [button("Back to everyone", closeSide, "primary")] : [button("Write today's page", () => goTo("today", todayDate()), "primary"), button("Bring in more notes", openGather, "plain"), button("Ask me anyway", () => { localStorage.removeItem(wavedKey()); attempt(nextStep); }, "plain")],
  }),
};

/** A question about one of their own lines means nothing without the line. */
const inFull = (s) => (s.quote ? `“${s.quote}” ${s.question}` : s.question);

/** A box is as tall as what is in it. It is measured again whenever its width or its look changes, so one that was measured
 *  before its styles had come, or while it was out of sight, puts itself right. */
function grow(box) {
  box.style.height = "auto";
  if (box.offsetParent) box.style.height = `${box.scrollHeight + box.offsetHeight - box.clientHeight}px`;
  if (!fitted.has(box)) { fitted.set(box, 0); fits.observe(box); }
}
const fitted = new WeakMap(); // box → how wide it was when last measured
const fits = new ResizeObserver((seen) => {
  for (const { target, contentRect } of seen) if (fitted.get(target) !== contentRect.width) { fitted.set(target, contentRect.width); grow(target); }
});

function skip() {
  localStorage.removeItem(draftKey());
  waved(step.key);
  attempt(nextStep);
}

async function keep() {
  const box = $("guide-text");
  const body = box.value.trim();
  if (!body) return box.focus();
  const asked = step;
  const key = draftKey();
  $("guide-actions").querySelectorAll("button").forEach((b) => (b.disabled = true));
  const made = await attempt(async () => (asked.kind === "new"
    ? { figure: (await send("POST", "/api/world/figures", { kind: asked.new_kind, name: body })).figure_id }
    : { star: (await send("POST", "/api/world/answers", { owner: asked.owner, key: asked.question_key, question: inFull(asked), body })).star_id }));
  if (!made) return $("guide-actions").querySelectorAll("button").forEach((b) => (b.disabled = false));
  localStorage.removeItem(key);
  box.value = "";
  $("guide").classList.add("leaving");
  await attempt(async () => {
    await refresh(made.star || made.figure);
    if (subject) await fillFigure();
    await nextStep();
  });
  $("guide").classList.remove("leaving");
}

async function askDifferently() {
  const mine = ++turn;
  const usual = step;
  const got = await askFor("/api/world/ask", { owner: usual.owner, question: inFull(usual) }, $("guide-ideas"), { again: askDifferently, settings: openSettings });
  if (!got || mine !== turn || step !== usual) return;
  step = { ...usual, question: got.question, quote: "" };
  $("guide-ask").textContent = got.question;
  $("guide-quote").textContent = "";
  $("guide-why").textContent = "Asked by your companion, from your own notes.";
  $("guide-text").focus();
}

async function whatIfs() {
  const mine = ++turn;
  const usual = step;
  const box = $("guide-ideas");
  const got = await askFor("/api/world/whatif", { owner: usual.owner, question: inFull(usual) }, box, { again: whatIfs, settings: openSettings });
  if (!got || mine !== turn || step !== usual) return;
  // Choosing one makes it the question. The answer is still the writer's.
  box.replaceChildren(...got.ideas.map((idea) => button(idea, () => {
    step = { ...usual, question: idea, quote: "" };
    $("guide-ask").textContent = idea;
    $("guide-quote").textContent = "";
    $("guide-why").textContent = "So, what then?";
    box.replaceChildren();
    $("guide-text").focus();
  }, "idea")));
}

async function nameIt(kind, name, starId = "") {
  const made = await attempt(() => send("POST", "/api/world/figures", { kind, name, star_id: starId }));
  if (!made) return;
  $("guide").classList.add("leaving");
  await attempt(async () => {
    await refresh(made.figure_id);
    if (shownStar) await openStar(shownStar);
    await nextStep();
  });
  $("guide").classList.remove("leaving");
}

async function dismissName(s) {
  await attempt(async () => {
    await send("POST", "/api/world/names/dismiss", { name: s.name });
    await refresh();
    await nextStep();
  });
}

async function tie(starId, figureId) {
  await attempt(async () => {
    await send("POST", `/api/world/stars/${starId}/link`, { figure_id: figureId, on: true });
    await refresh(figureId);
    await nextStep();
  });
}

/** Ask for a name and what kind of thing it is. */
function nameSomething(starId = "") {
  const dialog = $("name-dialog");
  $("name-input").value = "";
  dialog.returnValue = "";
  dialog.showModal();
  dialog.addEventListener("close", () => {
    const name = $("name-input").value.trim();
    if (dialog.returnValue && name) nameIt(dialog.returnValue, name, starId);
  }, { once: true });
}

async function writeScene(prompt = "", { title = "", body = "" } = {}) {
  // Notes calls a letter "Dear Idris,". That is its first line, and it goes along with the rest.
  if (world.letters) return startPiece(/[,،:]$/.test(title.trim()) ? { body: `${title.trim()}\n\n${body}` } : { title, body }, prompt);
  const made = await attempt(() => send("POST", "/api/world/scene", { title, body }));
  if (!made) return;
  if (prompt) sessionStorage.setItem(`afterimage.prompt.${made.piece_id}`, prompt);
  goTo("book", made.piece_id);
}

function hideGuide(away = !resting) {
  resting = away;
  $("world").classList.toggle("gazing", resting);
  $("guide").inert = resting;
  $("guide-toggle").textContent = resting ? "Ask me something" : "Hide the question";
  if (!resting && !$("guide-field").classList.contains("hidden")) $("guide-text").focus();
}

// The panel -----------------------------------------------------------

function openSide(which) {
  slideOver(["world-threads", "guide"], () => document.body.classList.add("side-open"));
  $("world-side").inert = false;
  $("side-figure").classList.toggle("hidden", which !== "figure");
  $("side-star").classList.toggle("hidden", which !== "star");
}

function closeSide() {
  if (!subject && !shownStar) return false;
  saveKnown();
  talk.stop();
  const back = shownStar && behind;
  subject = shownStar = behind = "";
  if (back && figure(back)) { attempt(() => openFigure(back)); return true; }
  slideOver(["world-threads", "guide"], () => document.body.classList.remove("side-open"));
  $("world-side").inert = true;
  draw();
  attempt(nextStep);
  return true;
}

const editors = new Map(); // star id → words waiting to be saved
let editTimer;
export async function saveKnown() {
  clearTimeout(editTimer);
  const waiting = [...editors];
  for (const [id, body] of waiting) {
    const ok = await attempt(() => (body.trim() ? send("PATCH", `/api/world/stars/${id}`, { body }) : removeStar(id)).then(() => true));
    if (ok && editors.get(id) === body) editors.delete(id);
  }
  unsaved("world", editors.size > 0);
}

function editable(id, body, label) {
  const box = document.createElement("textarea");
  Object.assign(box, { className: "known-text", value: body, dir: "auto", rows: 1, spellcheck: false });
  box.setAttribute("aria-label", label);
  box.oninput = () => {
    grow(box);
    editors.set(id, box.value);
    unsaved("world", true);
    clearTimeout(editTimer);
    editTimer = setTimeout(saveKnown, 900);
  };
  box.onblur = saveKnown;
  requestAnimationFrame(() => grow(box));
  return box;
}

async function removeStar(id) {
  await send("PATCH", `/api/world/stars/${id}`, { gone: true });
  await refresh();
  if (shownStar === id) closeSide(); else if (subject) await fillFigure();
  showToast("Removed.", { label: "Undo", run: () => attempt(async () => { await send("PATCH", `/api/world/stars/${id}`, { gone: false }); await refresh(id); if (subject) await fillFigure(); }) });
}

function heading(text) { return Object.assign(document.createElement("h3"), { textContent: text }); }

async function fillFigure() {
  const id = subject;
  const d = await api(`/api/world/figures/${id}`);
  if (id !== subject) return;
  const { kind, name, aliases } = d.figure;
  $("world-side").dataset.kind = kind;
  $("side-kind").textContent = kind === "story" ? "Your story" : KIND[kind];
  $("side-name").className = portrait(id) ? `hand-${portrait(id).hand}` : "";
  $("side-name").textContent = kind === "story" ? (world.book === "default" ? "What is this about?" : world.book) : name;
  $("side-aka").textContent = aliases.length ? `Also ${aliases.join(", ")}` : "";
  $("side-more").classList.toggle("hidden", kind === "story");
  $("side-also").classList.toggle("hidden", kind === "law");
  const box = $("side-know");
  const at = box.scrollTop;
  box.replaceChildren();
  const two = portrait(id);
  if (two) box.append(...wholePortrait(two), ...(d.answers.length ? [heading("What you've decided")] : []));
  for (const a of d.answers) {
    const item = document.createElement("article");
    item.className = "known";
    item.append(Object.assign(document.createElement("p"), { className: "known-ask", textContent: a.question, dir: "auto" }), editable(a.id, a.body, a.question));
    box.append(item);
  }
  if (!d.answers.length && !box.children.length) box.append(Object.assign(document.createElement("p"), { className: "known-none", textContent: kind === "story" ? "What you work out about the story is kept here." : d.stars.length ? "Nothing decided yet. Here is what your pages already say." : "Nothing yet. The question beside this is a place to begin." }));
  if (d.stars.length) {
    box.append(heading(kind === "story" ? "Around it" : "Where it comes up"));
    const add = (s) => {
      const b = document.createElement("button");
      Object.assign(b, { type: "button", className: "scrap", onclick: () => attempt(() => openStar(s.id, s.lines[0])) });
      b.append(make("small", { textContent: s.label, dir: "auto" }), ...s.lines.slice(0, 3).map((line) => make("span", { textContent: line, dir: "auto" })));
      if (s.lines.length > 3) b.append(make("small", { textContent: s.lines.length === 4 ? "and one more line" : `and ${s.lines.length - 3} more lines` }));
      return b;
    };
    box.append(...d.stars.slice(0, 40).map(add));
    if (d.stars.length > 40) {
      const rest = Object.assign(document.createElement("button"), { type: "button", className: "side-rest", textContent: `Show the other ${(d.stars.length - 40).toLocaleString()}` });
      rest.onclick = () => rest.replaceWith(...d.stars.slice(40).map(add));
      box.append(rest);
    }
  }
  box.scrollTop = at;
}

function tab(name) {
  $("world-side").dataset.tab = name;
  for (const b of $("side-tabs").children) b.setAttribute("aria-selected", String(b.value === name));
  const woken = name === "talk" && connected() && wakeModel();
  const id = subject;
  if (name === "talk" && id) attempt(async () => {
    const { messages } = await api(`/api/world/figures/${id}/talk`);
    if (subject !== id) return; // closed, or someone else by now
    talk.show(messages);
    if (connected()) talk.input.focus();
    if (woken && !talk.running && $("world-side").dataset.tab === "talk") talk.readAhead(woken);
  });
}

export async function openFigure(id, view = "know") {
  await saveKnown();
  const again = subject === id;
  subject = id;
  shownStar = behind = "";
  loose = false;
  openSide("figure");
  draw();
  if (!again) { $("side-know").scrollTop = 0; tab(view); }
  await fillFigure();
  if (!again) await nextStep();
}

/** One page or note, with the line that brought the writer here. */
export async function openStar(id, line = "") {
  await saveKnown();
  const star = await api(`/api/world/stars/${id}`);
  if (star.owner) return openFigure(star.owner);
  const page = star.source === "piece"; // a page of the book is read here and changed where it lives
  if (subject) behind = subject;
  subject = "";
  shownStar = id;
  openSide("star");
  if ($("world").classList.contains("graph")) graph.pick(id);
  $("world-side").dataset.kind = "haze";
  $("star-source").textContent = (SOURCE[star.source] || "") + (star.page ? ", and a page of its own now" : "");
  $("star-title").textContent = star.title;
  $("star-body").replaceChildren(page ? make("p", { className: "star-page", dir: "auto" }, ...withLine(star.body, line)) : editable(id, star.body, "This note"));
  $("star-scroll").scrollTop = 0;
  $("star-body").querySelector("mark")?.scrollIntoView({ block: "center" });
  $("star-about").replaceChildren(...world.figures.filter((f) => f.kind !== "story").map((f) => {
    const b = Object.assign(document.createElement("button"), { type: "button", textContent: f.name, dir: "auto" });
    b.dataset.kind = f.kind;
    b.setAttribute("aria-pressed", String(star.figures.includes(f.id)));
    b.onclick = () => attempt(async () => {
      const on = b.getAttribute("aria-pressed") !== "true";
      await send("POST", `/api/world/stars/${id}/link`, { figure_id: f.id, on });
      b.setAttribute("aria-pressed", String(on));
      await refresh();
    });
    return b;
  }), Object.assign(document.createElement("button"), { type: "button", className: "add", textContent: "Someone new…", onclick: () => nameSomething(id) }));
  $("star-scene").onclick = () => (page || star.page ? goTo(world.letters ? "letters" : "book", star.page || id) : writeScene("", { title: star.title, body: star.body }));
  $("star-scene").textContent = page || star.page ? "Open the page" : world.letters ? "Make it a piece" : "Open as a page in the book";
  $("star-remove").classList.toggle("hidden", page);
  $("star-remove").onclick = () => attempt(() => removeStar(id));
}

/** The page, with the line marked where it stands. */
function withLine(body, line) {
  const words = line.replace(/…$/, "").trim().split(/\s+/).filter(Boolean).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const found = words.length ? body.match(new RegExp(words.join("\\s+"))) : null;
  return found ? [body.slice(0, found.index), make("mark", { textContent: found[0] }), body.slice(found.index + found[0].length)] : [body];
}

async function changeFigure(body) {
  const id = subject;
  await attempt(async () => {
    await send("PATCH", `/api/world/figures/${id}`, body);
    await refresh();
    if (body.gone) {
      const name = $("side-name").textContent;
      closeSide();
      showToast(`${name} is gone. Every page and note is still here.`, { label: "Undo", run: () => attempt(async () => { await send("PATCH", `/api/world/figures/${id}`, { gone: false }); await refresh(); await openFigure(id); }) });
    } else await fillFigure();
  });
}

// Bringing notes in ---------------------------------------------------

/** The companion reads new scraps for names a computer can't spot by capital letters. */
async function lookForNames() {
  if (reading || !connected()) return;
  reading = true;
  const says = $("world-reading");
  says.textContent = "Your companion is reading for names…";
  try {
    const res = await fetch("/api/world/look", { method: "POST" });
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let pending = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      pending += decoder.decode(value, { stream: true });
      const lines = pending.split("\n");
      pending = lines.pop();
      const last = lines.length ? JSON.parse(lines.at(-1)) : {};
      if (last.of > 1) says.textContent = `Your companion is reading for names… ${last.read} of ${last.of}`;
    }
    if (open()) { await refresh(); if (step?.kind === "rest" || step?.kind === "new") await nextStep(); }
  } catch { /* the capital letters already found what they could */ }
  says.textContent = "";
  reading = false;
}

async function arrived(ids) {
  if (!open()) await goTo("world");
  if (subject || shownStar) { behind = ""; closeSide(); }
  view = "lines"; // there is something to ask about what has just come in
  hideGuide(false);
  await attempt(async () => { await refresh(ids.at(-1)); await nextStep(); });
  lookForNames();
}

// Coming and going ----------------------------------------------------

export async function showWorld(id) {
  subject = shownStar = behind = "";
  loose = false;
  document.body.classList.remove("side-open");
  $("world-side").inert = true;
  await refresh();
  if (id === "gather") { await nextStep(); await openGather(); }
  else if (id && (id === "story" || figure(id))) await openFigure(id);
  else if (id && world.stars.some((s) => s.id === id)) { await openStar(id); await nextStep(); }
  else await nextStep();
}

export async function leaveWorld() {
  await saveKnown();
  talk.stop();
  turn++;
  document.body.classList.remove("side-open");
}

/** Esc puts away whatever is on top. */
export function escapeWorld() {
  if (tied) return showTie(null);
  if (closeSide() || $("world").classList.contains("graph")) return undefined;
  return hideGuide();
}

export function talkInWorld() {
  if (subject) return tab($("world-side").dataset.tab === "talk" ? "know" : "talk");
  attempt(() => openFigure(step?.owner || "story", "talk"));
}

export function initWorld({ openSettings: settings, goTo: go }) {
  goTo = go;
  openSettings = settings;
  talk = new Talk($("side-talk"), { where: () => `/api/world/figures/${subject}/talk`, before: saveKnown, settings: openSettings, asks: ASKS, hint: "Think out loud" });
  talks.push(talk);
  initGather({ onBrought: arrived });

  const box = $("guide-text");
  box.addEventListener("input", () => { grow(box); if (box.value) localStorage.setItem(draftKey(), box.value); else localStorage.removeItem(draftKey()); });
  box.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.isComposing) return;
    if (e.metaKey || e.ctrlKey || (step.kind === "new" && step.new_kind !== "law" && !e.shiftKey)) { e.preventDefault(); keep(); }
  });
  graph = new Graph($("world-graph"), { chosen: fromGraph });
  for (const b of $("world-view").children) b.onclick = () => setView(b.value);
  $("graph-pages").onclick = () => { localStorage.setItem("afterimage.world.pages", withPages() ? "no" : "yes"); draw(); };
  $("graph-tidy").onclick = () => graph.tidy();
  $("guide-toggle").onclick = () => hideGuide();
  $("world-bring").onclick = openGather;
  $("world-name").onclick = () => nameSomething(shownStar);
  $("side-close").onclick = closeSide;
  for (const b of $("side-tabs").children) b.onclick = () => tab(b.value);
  $("side-scene").onclick = () => {
    const name = $("side-name").textContent;
    writeScene({
      person: `Put ${name} somewhere, and let something go wrong.`,
      place: `Bring someone to ${name} who shouldn't be there.`,
      thing: `Put ${name} in the wrong hands.`,
      law: `Let someone break it. ${name}`,
    }[$("world-side").dataset.kind]);
  };
  $("side-rename").onclick = async () => { const name = await askText("What are they called now?", { value: $("side-name").textContent }); if (name) changeFigure({ name }); };
  $("side-also").onclick = async () => {
    const now = $("side-aka").textContent.replace(/^Also /, "");
    const names = await askText("What else do your pages call them?", { value: now, hint: "Separate several with commas. Every page that uses one will count." });
    if (names !== null) changeFigure({ aliases: names.split(",").map((n) => n.trim()).filter(Boolean) });
  };
  $("side-gone").onclick = () => changeFigure({ gone: true });
  for (const b of $("name-kinds").children) b.dataset.kind = b.value;
  $("name-dialog").addEventListener("mousedown", (e) => { if (e.target === $("name-dialog")) $("name-dialog").close(); });
}
