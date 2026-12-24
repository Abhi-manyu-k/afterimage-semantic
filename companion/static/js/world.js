// World: finding out who and what is in the scraps. One question at a time, answered in the writer's own words.
import { openGather, initGather } from "./gather.js";
import { Heavens } from "./heavens.js";
import { Talk, askFor, talks, wakeModel } from "./talk.js";
import { startPiece } from "./letters.js";
import { $, api, askText, attempt, esc, send, showToast, todayDate, unsaved } from "./util.js";

const KIND = { person: "Person", place: "Place", thing: "Thing", law: "Way of this world" };
const SOURCE = { obsidian: "From Obsidian", notes: "From Notes", file: "From a file", paste: "Pasted in", today: "From a morning page", written: "Written here", answer: "Your answer", piece: "From your pieces" };
const ASKS = [["unknown", "What don't I know yet?"], ["clash", "Do my notes disagree?"], ["whatif", "What if…"], ["scene", "Which moment is a scene?"]];

let heavens;
let goTo;
let openSettings;
let talk;
let world = null;
let step = null;
let subject = ""; // the figure whose panel is open
let shownStar = "";
let resting = false; // the guide is put away
let turn = 0; // so a slow answer never lands on a newer question
let reading = false;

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

async function refresh(arriving = []) {
  world = await api("/api/world");
  heavens.setWorld(world, { arriving });
  $("world").classList.toggle("unlit", !world.stars.length && !world.figures.length);
}

// The guide -----------------------------------------------------------

async function nextStep() {
  const mine = ++turn;
  const got = await send("POST", "/api/world/next", { focus: subject, skip: waved() });
  if (mine !== turn || !open()) return;
  // Nothing left to ask about this one: look at the whole sky again.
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
    box.value = localStorage.getItem(draftKey()) || "";
    box.placeholder = tell.hint;
    grow(box);
    if (!resting && open() && !document.querySelector("dialog[open]")) box.focus({ preventScroll: true });
  }
  heavens.mark(step.kind === "loose" ? step.star_id : null);
  if (!subject && !shownStar) heavens.attend(step.kind === "question" || step.kind === "scene" ? step.owner : null);
  guide.classList.remove("arriving");
  void guide.offsetWidth;
  guide.classList.add("arriving");
}

const TELL = {
  gather: () => ({
    ask: "You already have the stars.",
    why: "Every scrap in Notes, in Obsidian, in a drawer is one of them. Bring them in and see who's been living there.",
    actions: [button("Bring in my notes", openGather, "primary"), button("I have nothing written yet", () => show({ kind: "new", key: "new:person", new_kind: "person", question: "Who can you already see?", why: "A name is enough. If there isn't one yet, “the ferryman” or “my aunt, sort of” will do." }))],
  }),
  name: (s) => {
    const kinds = [["person", "A person"], ["place", "A place"], ["thing", "A thing"]].sort((a, b) => (b[0] === s.guess) - (a[0] === s.guess));
    const others = world.names.filter((n) => n.name !== s.name && !waved().includes(`name:${n.name}`)).slice(0, 5);
    const row = document.createElement("span");
    row.className = "guide-others";
    if (others.length) row.append("Also in your notes ", ...others.map((n) => button(n.name, () => { turn++; show({ ...n, kind: "name", guess: n.kind, key: `name:${n.name}` }); }, "plain")));
    return {
      ask: s.name,
      quote: s.line ? `“${s.line}”` : "",
      why: `In ${s.count === 1 ? "one" : s.count} of your scraps. Who or what is this?`,
      actions: [...kinds.map(([kind, label], i) => button(label, () => nameIt(kind, s.name), i ? "" : "primary")), button("Not a name", () => dismissName(s), "plain"), row],
    };
  },
  question: (s) => ({
    ask: s.question, quote: s.quote ? `“${s.quote}”` : "", why: s.why, hint: "In your own words. A fragment is fine.",
    actions: [button("Keep it", keep, "primary keep"), button("Something else", skip, "plain"),
      button("Ask me differently", askDifferently, "plain echo"), button("Three what-ifs", whatIfs, "plain echo")],
  }),
  new: (s) => ({
    ask: s.question, why: s.why, hint: s.new_kind === "law" ? "Say it the way someone there would." : "A name, or what you call them for now.",
    actions: [button("Put it in the sky", keep, "primary keep"), button("Something else", skip, "plain")],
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
      actions: [row, button("Someone new", () => nameSomething(s.star_id), "plain"), button("Leave it drifting", skip, "plain")],
    };
  },
  scene: (s) => ({
    ask: s.question, quote: s.want ? `What they want: ${s.want}` : "",
    why: "You don't need the rest of the book to write one scene. The rest often comes from writing it.",
    actions: [button(world.letters ? "Write it" : "Open a page for it", () => writeScene(s.question), "primary"), button("Not yet", skip, "plain")],
  }),
  rest: (s) => ({
    ask: s.about ? "That's all I'd ask about this one for now." : "That's enough for one night.",
    why: s.about ? "" : "Everything you've said is up there, and it will keep. The next question is waiting in the writing.",
    actions: s.about ? [button("Back to the whole sky", closeSide, "primary")] : [button("Write today's page", () => goTo("today", todayDate()), "primary"), button("Bring in more notes", openGather, "plain"), button("Ask me anyway", () => { localStorage.removeItem(wavedKey()); attempt(nextStep); }, "plain")],
  }),
};

/** A question about one of their own lines means nothing without the line. */
const inFull = (s) => (s.quote ? `“${s.quote}” ${s.question}` : s.question);

function grow(box) { box.style.height = "auto"; box.style.height = `${box.scrollHeight}px`; }

function skip() {
  localStorage.removeItem(draftKey());
  waved(step.key);
  attempt(nextStep);
}

async function keep() {
  const box = $("guide-text");
  const body = box.value.trim();
  if (!body) return box.focus();
  const from = box.getBoundingClientRect();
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
    await refresh();
    if (made.star) heavens.launch(made.star, from.left + Math.min(from.width / 2, 200), from.top);
    if (subject) await fillFigure();
    await new Promise((ok) => setTimeout(ok, made.star ? 1100 : 700));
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
    await refresh();
    // Watch the stars gather before the next question comes.
    if (!subject && !shownStar) heavens.attend(made.figure_id);
    if (shownStar) await openStar(shownStar);
    await new Promise((ok) => setTimeout(ok, 2300));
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
    await refresh();
    heavens.mark(null);
    heavens.attend(figureId);
    await new Promise((ok) => setTimeout(ok, 1400));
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
  if (world.letters) return startPiece({ body }, prompt);
  const made = await attempt(() => send("POST", "/api/world/scene", { title, body }));
  if (!made) return;
  if (prompt) sessionStorage.setItem(`afterimage.prompt.${made.piece_id}`, prompt);
  goTo("book", made.piece_id);
}

export function hideGuide(away = !resting) {
  resting = away;
  $("world").classList.toggle("gazing", resting);
  $("guide").inert = resting;
  if (!resting && !$("guide-field").classList.contains("hidden")) $("guide-text").focus();
}

// The panel -----------------------------------------------------------

const ROOM = () => Math.min(400, innerWidth * 0.92);

function openSide(which) {
  document.body.classList.add("side-open");
  $("world-side").inert = false;
  $("side-figure").classList.toggle("hidden", which !== "figure");
  $("side-star").classList.toggle("hidden", which !== "star");
}

export function closeSide() {
  if (!subject && !shownStar) return false;
  saveKnown();
  talk.stop();
  subject = shownStar = "";
  document.body.classList.remove("side-open");
  $("world-side").inert = true;
  heavens.mark(null);
  heavens.focus(null, 0);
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
  showToast("Removed from the sky.", { label: "Undo", run: () => attempt(async () => { await send("PATCH", `/api/world/stars/${id}`, { gone: false }); await refresh([id]); if (subject) await fillFigure(); }) });
}

function heading(text) { return Object.assign(document.createElement("h3"), { textContent: text }); }

async function fillFigure() {
  const id = subject;
  const d = await api(`/api/world/figures/${id}`);
  if (id !== subject) return;
  const { kind, name, aliases } = d.figure;
  $("world-side").dataset.kind = kind;
  $("side-kind").textContent = kind === "story" ? "Your story" : KIND[kind];
  $("side-name").textContent = kind === "story" ? (world.book === "default" ? "What is this about?" : world.book) : name;
  $("side-aka").textContent = aliases.length ? `Also ${aliases.join(", ")}` : "";
  $("side-more").classList.toggle("hidden", kind === "story");
  $("side-also").classList.toggle("hidden", kind === "law");
  const box = $("side-know");
  const at = box.scrollTop;
  box.replaceChildren();
  for (const a of d.answers) {
    const item = document.createElement("article");
    item.className = "known";
    item.append(Object.assign(document.createElement("p"), { className: "known-ask", textContent: a.question, dir: "auto" }), editable(a.id, a.body, a.question));
    box.append(item);
  }
  if (!d.answers.length) box.append(Object.assign(document.createElement("p"), { className: "known-none", textContent: kind === "story" ? "Each time you work out a little more of the story, the moon grows." : d.stars.length ? "Nothing decided yet. Here is what your notes already say." : "Nothing yet. The question under the stars is a place to begin." }));
  if (d.stars.length) {
    box.append(heading(kind === "story" ? "Around it" : "Where it comes up"));
    const add = (s) => {
      const b = document.createElement("button");
      Object.assign(b, { type: "button", className: "scrap", onclick: () => attempt(() => openStar(s.id)) });
      b.append(Object.assign(document.createElement("span"), { textContent: s.body }));
      b.onmouseenter = b.onfocus = () => heavens.mark(s.id);
      b.onmouseleave = b.onblur = () => heavens.mark(null);
      return b;
    };
    box.append(...d.stars.slice(0, 40).map(add));
    if (d.stars.length > 40) {
      const rest = Object.assign(document.createElement("button"), { type: "button", className: "side-rest", textContent: `Show the other ${(d.stars.length - 40).toLocaleString()}` });
      rest.onclick = () => rest.replaceWith(...d.stars.slice(40).map(add));
      box.append(rest);
    }
  }
  if (d.near.length) {
    const row = document.createElement("p");
    row.className = "side-near";
    for (const n of d.near) {
      const b = Object.assign(document.createElement("button"), { type: "button", textContent: n.name, dir: "auto", onclick: () => attempt(() => openFigure(n.id)) });
      b.dataset.kind = figure(n.id)?.kind;
      row.append(b);
    }
    box.append(heading("Often close by"), row);
  }
  box.scrollTop = at;
}

function tab(name) {
  $("world-side").dataset.tab = name;
  for (const b of $("side-tabs").children) b.setAttribute("aria-selected", String(b.value === name));
  if (name === "talk" && connected()) wakeModel();
  if (name === "talk") attempt(async () => { talk.show((await api(`/api/world/figures/${subject}/talk`)).messages); if (connected()) talk.input.focus(); });
}

export async function openFigure(id) {
  await saveKnown();
  const again = subject === id;
  subject = id;
  shownStar = "";
  heavens.mark(null);
  openSide("figure");
  heavens.focus(id, ROOM());
  if (!again) { $("side-know").scrollTop = 0; tab("know"); }
  await fillFigure();
  if (!again) await nextStep();
}

export async function openStar(id) {
  await saveKnown();
  const star = await api(`/api/world/stars/${id}`);
  if (star.owner) return openFigure(star.owner);
  const page = star.source === "piece"; // a page of the book is read here and changed where it lives
  subject = "";
  shownStar = id;
  openSide("star");
  heavens.focus(star.figures[0] || null, ROOM());
  heavens.mark(id);
  $("world-side").dataset.kind = "haze";
  $("star-source").textContent = SOURCE[star.source] || "";
  $("star-title").textContent = star.title;
  $("star-body").replaceChildren(page ? Object.assign(document.createElement("p"), { className: "star-page", textContent: star.body, dir: "auto" }) : editable(id, star.body, "This scrap"));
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
  $("star-scene").onclick = () => (page ? goTo(world.letters ? "letters" : "book", id) : writeScene("", { title: star.title, body: star.body }));
  $("star-scene").textContent = page ? "Open the page" : world.letters ? "Make it a piece" : "Open as a page in the book";
  $("star-remove").classList.toggle("hidden", page);
  $("star-remove").onclick = () => attempt(() => removeStar(id));
}

async function changeFigure(body) {
  const id = subject;
  await attempt(async () => {
    await send("PATCH", `/api/world/figures/${id}`, body);
    await refresh();
    if (body.gone) {
      const name = $("side-name").textContent;
      closeSide();
      showToast(`${name} is gone. Every scrap is still here.`, { label: "Undo", run: () => attempt(async () => { await send("PATCH", `/api/world/figures/${id}`, { gone: false }); await refresh(); await openFigure(id); }) });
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
  subject = shownStar = "";
  hideGuide(false);
  $("guide").classList.add("leaving");
  await attempt(async () => {
    await refresh(ids);
    heavens.focus(null, 0);
    await new Promise((ok) => setTimeout(ok, heavens.still ? 0 : Math.min(4200, ids.length * 130) + 900));
    await nextStep();
  });
  $("guide").classList.remove("leaving");
  lookForNames();
}

// Coming and going ----------------------------------------------------

export async function showWorld(id) {
  heavens.show(true);
  $("world-tip").classList.add("hidden");
  subject = shownStar = "";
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
  heavens.show(false);
  document.body.classList.remove("side-open");
}

export function talkInWorld() {
  attempt(async () => { if (!subject) await openFigure(step?.owner || "story"); tab($("world-side").dataset.tab === "talk" ? "know" : "talk"); });
}

export function initWorld({ sky, openSettings: settings, goTo: go }) {
  goTo = go;
  openSettings = settings;
  heavens = new Heavens({
    canvas: $("heavens"), labels: $("world-names"), sky,
    onStar: (id) => attempt(() => openStar(id)),
    onFigure: (id) => attempt(() => openFigure(id)),
    onEmpty: () => { if (!closeSide()) heavens.focus(null, 0); },
    onHover: (star) => {
      const tip = $("world-tip");
      tip.classList.toggle("hidden", !star || star.id === shownStar);
      if (!star) return;
      tip.textContent = star.data.excerpt;
      const at = heavens.toScreen(star);
      const half = Math.min(170, innerWidth / 2 - 12);
      tip.style.left = `${Math.max(half + 12, Math.min(innerWidth - half - 12, at.x))}px`;
      tip.style.top = `${at.y + (at.y > innerHeight * 0.4 ? -16 : 18)}px`;
      tip.classList.toggle("above", at.y > innerHeight * 0.4);
    },
  });
  talk = new Talk($("side-talk"), { where: () => `/api/world/figures/${subject}/talk`, before: saveKnown, settings: openSettings, asks: ASKS, hint: "Think out loud" });
  talks.push(talk);
  initGather({ onBrought: arrived });

  const box = $("guide-text");
  box.addEventListener("input", () => { grow(box); if (box.value) localStorage.setItem(draftKey(), box.value); else localStorage.removeItem(draftKey()); });
  box.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.isComposing) return;
    if (e.metaKey || e.ctrlKey || (step.kind === "new" && step.new_kind !== "law" && !e.shiftKey)) { e.preventDefault(); keep(); }
  });
  $("guide-hide").onclick = () => hideGuide(true);
  $("guide-show").onclick = () => hideGuide(false);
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
    const names = await askText("What else do your notes call them?", { value: now, hint: "Separate several with commas. Every scrap that uses one will join them." });
    if (names !== null) changeFigure({ aliases: names.split(",").map((n) => n.trim()).filter(Boolean) });
  };
  $("side-gone").onclick = () => changeFigure({ gone: true });
  for (const b of $("name-kinds").children) b.dataset.kind = b.value;
  $("name-dialog").addEventListener("mousedown", (e) => { if (e.target === $("name-dialog")) $("name-dialog").close(); });
}
