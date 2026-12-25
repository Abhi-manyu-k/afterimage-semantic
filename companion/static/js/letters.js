// Pieces: write them loose, in any form and any order. Put them in order later, one easy question at a time.
import { listenTo, stopListening } from "./listen.js";
import { leaveNote, noteOn, readNote } from "./note.js";
import { Paper } from "./paper.js";
import { A_FORM, FORMS, firstWords, glimpse, grain, lattice, sheet, trackRow } from "./sheets.js";
import { Talk, askFor, talks, wakeModel } from "./talk.js";
import { $, api, attempt, countWords, keepPlace, lastPlace, latest, send, showToast, slideOver, todayDate, unsaved, words } from "./util.js";
import { showVersions } from "./versions.js";

const ARRIVED = {
  letter: [["unknown", "Nobody says if it arrived"], ["delivered", "It arrived"], ["delayed", "It came late"], ["lost", "It got lost"], ["unsent_draft", "It was never sent"]],
  note: [["private_only", "Nobody else has read it"], ["delivered", "They've both read it"]],
  playlist: [["shared_playlist", "They've both heard it"], ["unsent_draft", "It was never shared"]],
};
const SILENCE = { "": "then", "same-day": "the same day", days: "days later", weeks: "weeks later", months: "months later", "a-year": "a year later", years: "years later" };
const ASKS = [["unsaid", "What is it not saying?"], ["alive", "Where is it most alive?"], ["voice", "Do they sound like themselves?"], ["reader", "What would the other one notice?"], ["drift", "Is it drifting?"]];

const ASKS_ALL = [["next", "What could I write next?"], ["back", "What keeps coming back?"], ["missing", "Who have I not shown yet?"], ["together", "Which two belong together?"]];

let sky, goTo, openSettings;
let talk, talkAll; // about the page on the desk, and about everything
let room = null; // the letters as the server last told us
let view = "loose";
let from = "loose"; // the view a piece was opened from
let piece = null; // the one being written
let paper = null;
let spark = null;
let turn = 0;
let note = null; // what they left themselves for the next time, and on which piece
const prompts = new Map(); // piece id → what suggested it
const signed = new Map(); // piece id → who it was between, while it is only a page

const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const button = (label, run, className = "") => el("button", { type: "button", textContent: label, onclick: run, className });
const every = () => [...room.placed, ...room.loose];
const find = (id) => every().find((p) => p.id === id);
const other = (name) => room.people.find((p) => p.name !== name)?.name || "";
const connected = () => (document.body.dataset.model || "off") !== "off";
const talking = () => document.body.classList.contains("letter-talking");
const still = () => sky.still.matches;

function adopt(state) {
  room = state;
  $("letters").classList.toggle("fresh", !room.ready);
  $("views-loose").textContent = room.loose.length || "";
  $("views-order").textContent = room.placed.length || "";
}

// Views ---------------------------------------------------------------

const DRAW = { loose: drawLoose, order: drawOrder, read: drawReading, write: () => {}, sort: () => {} };

let textured = false;
function show(next) {
  if (!textured) {
    textured = true;
    const root = $("letters");
    root.style.setProperty("--grain", grain());
    root.style.setProperty("--lattice", lattice());
  }
  const before = view;
  view = next;
  $("letters").dataset.view = room.ready ? view : "begin";
  document.body.classList.remove("reading-on");
  for (const b of $("letters-views").children) b.setAttribute("aria-pressed", String(b.value === view));
  if (!room.ready) { sky.setLight(0.42, { seconds: 1.6 }); return; }
  DRAW[view]();
  if (view !== "read" && view !== "write") sky.setLight(0.42, { seconds: 1.6 });
  if (talking() && (before === "write") !== (view === "write")) attempt(listen);
}

// Loose ---------------------------------------------------------------

const wavedKey = () => `afterimage.sparks.${room.book}`;
function waved(add) {
  let kept = {};
  try { kept = JSON.parse(localStorage.getItem(wavedKey()) || "{}"); } catch { /* start again */ }
  const keys = kept.day === todayDate() ? kept.keys : [];
  if (add) { keys.push(add); localStorage.setItem(wavedKey(), JSON.stringify({ day: todayDate(), keys: keys.slice(-300) })); }
  return keys;
}

async function nextSpark() {
  const mine = ++turn;
  let got = await send("POST", "/api/letters/spark", { skip: waved() });
  if (!got.spark) { localStorage.removeItem(wavedKey()); got = await send("POST", "/api/letters/spark", { skip: [] }); }
  if (mine !== turn) return;
  offer(got.spark);
  $("ends-open").textContent = got.ends > 1 ? `All ${got.ends} loose ends` : got.ends && !spark?.quote ? "One loose end" : "";
}

function offer(next) {
  if (spark && next?.key === spark.key && next.line === spark.line) return;
  const first = !spark;
  spark = next;
  $("spark-quote").replaceChildren(...(spark?.quote ? [`“${spark.quote}”`, el("span", { textContent: spark.where })] : []));
  $("spark-line").textContent = spark?.line || "Start anywhere.";
  $("spark-why").textContent = spark?.why || "";
  $("spark-leave").classList.toggle("hidden", !spark?.quote);
  $("spark-forms").classList.toggle("hidden", Boolean(spark?.carry));
  $("spark-write").textContent = spark?.carry ? "Carry on" : spark?.reply_to ? `Write ${other(find(spark.reply_to)?.from)}'s answer` : spark?.form && spark.form !== "prose" ? `Write it as ${A_FORM[spark.form]}` : "Write it";
  for (const b of $("spark-forms").querySelectorAll("[value]")) b.hidden = b.value === (spark?.form || "prose");
  $("spark").classList.remove("arriving");
  if (first) return;
  void $("spark").offsetWidth;
  $("spark").classList.add("arriving");
}

const caption = (p) => [p.from, p.place, p.when].filter(Boolean).join(" · ") || FORMS[p.form] || "A page";
function small(p) {
  const card = el("button", { type: "button", className: `small ${p.form}`, onclick: () => attempt(() => openPiece(p.id)) }, sheet(p, "mini", room.people), el("span", { className: "small-is", textContent: caption(p), dir: "auto" }));
  card.setAttribute("aria-label", `${FORMS[p.form] || "Page"}, ${caption(p)}: ${firstWords(p) || "empty"}`);
  card.dataset.id = p.id;
  return card;
}

/** Lay out cards for these pieces, keeping every card that would look the same. */
const looks = (p) => JSON.stringify([p.form, p.from, p.to, p.place, p.when, p.title, p.subject, p.arrived, glimpse(p), p.tracks, room.people]);
function layOut(box, list) {
  const had = new Map([...box.children].map((card) => [card.dataset.id, card]));
  const cards = list.map((p) => {
    const look = looks(p), card = had.get(p.id);
    if (card?.look === look) return card;
    return Object.assign(small(p), { look });
  });
  const keep = new Set(cards);
  for (const card of had.values()) if (!keep.has(card)) card.remove();
  cards.forEach((card, i) => { if (box.children[i] !== card) box.insertBefore(card, box.children[i] || null); });
}

const land = (card) => { card.classList.add("landing"); card.addEventListener("animationend", () => card.classList.remove("landing"), { once: true }); };

function drawLoose() {
  layOut($("pile"), room.loose);
  $("pile-more").textContent = room.loose.length > 1 ? "" : room.placed.length && !room.loose.length ? "Everything is in order. The next one starts loose." : "";
  $("pile-sort").classList.toggle("hidden", room.loose.length < (room.placed.length ? 1 : 2));
}

async function begin(e) {
  e.preventDefault();
  await attempt(async () => {
    adopt(await send("POST", "/api/letters/begin", { one: $("begin-one").value, other: $("begin-other").value }));
    show("loose");
    await nextSpark();
  });
}

/** From another room: come here and start a page. What it turns out to be can be changed on the page. */
export async function startPiece(details, prompt) {
  await goTo("letters");
  await write({ form: "prose", ...details }, prompt);
}

/** Start something new, loose. */
export async function write(details = {}, prompt = "") {
  const made = await attempt(() => send("POST", "/api/letters", details));
  if (!made) return;
  if (prompt) prompts.set(made.id, prompt);
  room.loose.unshift(made);
  await openPiece(made.id);
}

/** Write what is being offered, as whatever the writer likes. It is a plain page unless something says otherwise. */
const writeSpark = (as) => {
  if (!spark) return write({ form: as || "prose" });
  const { key, form: offered, line, from: sender, reply_to, place, quote, carry } = spark;
  if (carry) return attempt(() => openPiece(carry));
  const form = as || offered || "prose";
  return write({ form, spark: key, ...(form === "prose" ? {} : { sender }), ...(reply_to ? { reply_to } : {}), ...(place ? { place } : {}) }, quote ? `“${quote}” ${line}` : line);
};

// Loose ends ----------------------------------------------------------
// What the writer put off, turned away from or never said. Found by their own turns of phrase, never by the model.

const whereItIs = (end) => attempt(() => (end.piece || end.page ? openPiece(end.piece || end.page) : goTo("world", end.star)));

async function leaveLoose(key, after) {
  if (!await attempt(() => send("POST", "/api/letters/ends", { key }))) return;
  showToast("Left loose. It won't be asked about again.", { label: "Undo", run: () => attempt(async () => { await send("POST", "/api/letters/ends", { key, on: false }); await after(); }) });
  await after();
}

async function drawEnds() {
  const box = $("letters-ends");
  const { ends } = await api("/api/letters/ends");
  $("ends-list").replaceChildren(...ends.map((e) => {
    const away = (run) => () => { box.close(); run(); };
    const follow = () => (e.kind === "halfway" ? whereItIs(e) : write({ form: "prose", spark: e.key }, `“${e.quote}” ${e.question}`));
    return el("div", { className: "end" },
      el("button", { type: "button", className: "end-line", dir: "auto", textContent: `“${e.quote}”`, title: "Open the page it is on", onclick: away(() => whereItIs(e)) }),
      el("p", { className: "end-from", dir: "auto", textContent: e.where }),
      el("p", { className: "end-ask", textContent: e.question }),
      el("div", { className: "end-do" }, button(e.kind === "halfway" ? "Carry on" : "Follow it", away(follow)), button("Leave it loose", () => leaveLoose(e.key, async () => { if (box.open) await drawEnds(); await nextSpark(); }))));
  }));
  if (!ends.length) $("ends-list").replaceChildren(el("p", { className: "end end-from", textContent: "Nothing is hanging just now. When you put something off, or stop halfway, it will wait here." }));
}

export const showEnds = () => attempt(async () => {
  await drawEnds();
  if (!$("letters-ends").open) $("letters-ends").showModal();
  $("letters-ends").scrollTop = 0;
});

// Writing -------------------------------------------------------------

const pending = new Map(); // piece id → changes not yet on disk
let timer = 0;
let saving = null;
const draftKey = (id) => `afterimage.letter.${id}`;

function changed(patch) {
  Object.assign(piece, patch);
  const { from: sender, ...rest } = patch;
  pending.set(piece.id, { ...pending.get(piece.id), ...rest, ...(sender !== undefined ? { sender } : {}) });
  try { localStorage.setItem(draftKey(piece.id), JSON.stringify(pending.get(piece.id))); } catch { /* storage full or off */ }
  unsaved("letters", true);
  $("letter-state").textContent = "";
  clearTimeout(timer);
  timer = setTimeout(saveLetter, 500);
}

/** Save until nothing is waiting. Never overlaps itself. */
export async function saveLetter() {
  clearTimeout(timer);
  while (saving) await saving.catch(() => {});
  for (const [id, patch] of [...pending]) {
    pending.delete(id);
    try {
      saving = send("PATCH", `/api/letters/${id}`, patch);
      const saved = await saving;
      if (!pending.has(id)) localStorage.removeItem(draftKey(id));
      const here = find(id);
      if (here) Object.assign(here, saved, pending.get(id) || {});
    } catch (err) {
      pending.set(id, { ...patch, ...pending.get(id) });
      $("letter-state").textContent = "Not saved yet, still trying";
      timer = setTimeout(saveLetter, 3000);
    } finally { saving = null; }
  }
  if (!pending.size) $("letter-state").textContent = "";
  unsaved("letters", pending.size > 0);
}

const ruler = document.createElement("canvas").getContext("2d");
function fitField(input) {
  const style = getComputedStyle(input);
  ruler.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
  input.style.width = `${Math.ceil(ruler.measureText(input.value || input.placeholder).width) + 14}px`;
}

function choice(options, value, onchange, label) {
  const s = el("select", { onchange: () => { fitChoice(s); onchange(s.value); } }, ...options.map(([v, t]) => el("option", { value: v, textContent: t })));
  s.value = options.some(([v]) => v === value) ? value : options[0][0];
  s.setAttribute("aria-label", label);
  requestAnimationFrame(() => fitChoice(s));
  return s;
}
function fitChoice(s) {
  const style = getComputedStyle(s);
  ruler.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
  s.style.width = `${Math.ceil(ruler.measureText(s.selectedOptions[0]?.textContent || "").width) + parseFloat(style.paddingLeft) + parseFloat(style.paddingRight) + 5}px`;
}

function field(name, hint, label) {
  const i = el("input", { value: piece[name] || "", placeholder: hint, dir: "auto", autocomplete: "off", spellcheck: false });
  i.setAttribute("aria-label", label);
  i.oninput = () => { fitField(i); changed({ [name]: i.value }); };
  i.onchange = () => { if (["place", "when", "from", "to"].includes(name)) { redraw(); suit(); } };
  requestAnimationFrame(() => fitField(i));
  return i;
}

/** Turning a page into something else keeps every word. Only what doesn't apply any more is put aside. */
function become(form) {
  if (form === "prose") {
    signed.set(piece.id, { from: piece.from, to: piece.to, arrived: piece.arrived });
    return { form, from: "", to: "", arrived: "unknown" };
  }
  const was = signed.get(piece.id) || {};
  const sender = piece.from || was.from || room.people[0]?.name || "";
  if (form === "note") return { form, from: sender, to: "", arrived: "private_only" };
  return { form, from: sender, to: piece.to || was.to || (room.people.length ? other(sender) : ""), arrived: form === "playlist" ? "shared_playlist" : ["private_only", "shared_playlist"].includes(piece.arrived) ? "unknown" : piece.arrived || "unknown" };
}

/** The line above the page: "A page · somewhere · some time", or "A letter from … to … · somewhere · some time". */
function drawLine() {
  const names = room.people.map((p) => [p.name, p.name]);
  const who = piece.from && !names.some(([n]) => n === piece.from) ? [...names, [piece.from, piece.from]] : names;
  const kinds = Object.entries(FORMS).map(([k, v]) => [k, `A ${v.toLowerCase()}`.replace("A email", "An email")]);
  if (!FORMS[piece.form]) kinds.push([piece.form, "A page"]);
  const dot = () => el("i", { textContent: "·" });
  const between = room.people.length === 2;
  const parts = [
    choice(kinds, piece.form, (form) => { changed(become(form)); redraw(true); suit(); }, "Kind"),
  ];
  const page = piece.form === "prose" || !FORMS[piece.form];
  if (!page && between) {
    parts.push(" from ", choice(who, piece.from, (name) => { changed({ from: name, ...(piece.to ? { to: other(name) } : {}) }); redraw(true); suit(); }, "Who writes it"));
    if (piece.to) parts.push(el("span", { textContent: ` to ${piece.to}` }));
  } else if (!page) {
    parts.push(" from ", field("from", "someone", "Who writes it"));
    if (piece.form !== "note") parts.push(" to ", field("to", "someone", "Who it is for"));
  }
  parts.push(dot(), field("place", "somewhere", page ? "Where it happens" : "Where it was written"), dot(), field("when", "some time", page ? "When it happens" : "When it was written"));
  if (!page) parts.push(dot(), choice(ARRIVED[piece.form] || ARRIVED.letter, piece.arrived, (arrived) => { changed({ arrived }); $("letter-sheet").firstElementChild.classList.toggle("unsent", arrived === "unsent_draft"); }, "Did it arrive?"));
  $("letter-line").replaceChildren(...parts);
}

/** What can be done with a page depends on what kind it is, and on whether somebody signed it. */
function suit() {
  const page = ["note", "prose"].includes(piece.form);
  $("letter-answer").textContent = room.people.length && piece.from && other(piece.from) ? `Write ${other(piece.from)}'s answer` : "Answer it";
  $("letter-answer").classList.toggle("hidden", page);
  const known = room.people.some((p) => p.name === piece.from) && piece.form !== "prose";
  const shown = { unsaid: true, alive: !known, voice: known, reader: known && piece.form !== "note", drift: Boolean(room.avoid) };
  for (const [key, on] of Object.entries(shown)) $("letter-talk").querySelector(`[data-ask="${key}"]`).classList.toggle("hidden", !on);
}

/** Put the page on the desk again, after something about its shape has changed. */
function redraw(line = false) {
  const area = $("letter-sheet").querySelector("textarea");
  const at = area && document.activeElement === area ? [area.selectionStart, area.selectionEnd] : null;
  drawSheet();
  if (line) drawLine();
  if (at) { const box = $("letter-sheet").querySelector("textarea"); box.focus({ preventScroll: true }); box.setSelectionRange(...at); }
}

function drawSheet() {
  const page = sheet(piece, "edit", room.people);
  $("letter-sheet").replaceChildren(page);
  for (const f of page.querySelectorAll("[data-field]")) {
    f.value = piece[f.dataset.field] || "";
    f.addEventListener("input", () => { changed({ [f.dataset.field]: f.value }); if (f.dataset.field === "body") { paper.fit(); busy(); } });
  }
  paper = new Paper(page.querySelector("textarea"));
  paper.fit();
  const { id } = piece;
  for (const type of ["input", "keyup", "mouseup"]) paper.area.addEventListener(type, (e) => keepPlace(id, e.target.selectionEnd));
  const list = page.querySelector("ol");
  if (!list) return;
  const keep = () => changed({ tracks: [...list.children].map((li) => ({ ...Object.fromEntries([...li.querySelectorAll("[data-track]")].map((i) => [i.dataset.track, i.value.trim()])), status: li.dataset.status })).filter((t) => t.title) });
  const add = () => { list.insertAdjacentHTML("beforeend", trackRow({}, list.children.length + 1, true)); list.lastElementChild.querySelector("input").focus(); };
  if (!list.children.length) list.insertAdjacentHTML("beforeend", trackRow({}, 1, true));
  list.addEventListener("input", keep);
  list.addEventListener("click", (e) => { if (e.target.closest(".track-out")) { e.target.closest("li").remove(); [...list.children].forEach((li, i) => (li.firstElementChild.textContent = i + 1)); keep(); } });
  list.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.isComposing) return;
    e.preventDefault();
    const here = e.target.closest("li");
    if (here.nextElementSibling) here.nextElementSibling.querySelector("input").focus(); else if (here.querySelector("input").value.trim()) add();
  });
  page.querySelector(".track-add").onclick = add;
}

/** Writing brings the light up and sends everything else away. */
function busy() {
  const n = paper ? paper.words : countWords(piece.body);
  $("letter-count").textContent = n ? words(n) : "";
  sky.setLight(0.42 + 0.6 * Math.min(1, n / 260), { seconds: 2 });
  document.body.classList.add("writing");
  knowSoon();
}
let lastMove = [0, 0];
function rested(e) {
  if (e && Math.hypot(e.clientX - lastMove[0], e.clientY - lastMove[1]) < 6) return;
  if (e) lastMove = [e.clientX, e.clientY];
  document.body.classList.remove("writing", "reading-on");
}

export async function openPiece(id) {
  stopListening({ settle: false });
  await saveLetter();
  piece = find(id);
  if (!piece) { adopt(await latest("/api/letters")); piece = find(id); }
  if (!piece) return show("loose");
  // Words that never reached the disk are still here.
  try {
    const kept = JSON.parse(localStorage.getItem(draftKey(id)) || "null");
    if (kept) { const { sender, ...rest } = kept; changed({ ...rest, ...(sender ? { from: sender } : {}) }); }
  } catch { localStorage.removeItem(draftKey(id)); }
  if (view !== "write") from = view === "sort" ? "loose" : view;
  show("write");
  $("letters-write").scrollTop = 0;
  hideFound();
  drawLine();
  drawSheet();
  const n = countWords(piece.body);
  $("letter-count").textContent = n ? words(n) : "";
  sky.setLight(0.42 + 0.6 * Math.min(1, n / 260), { seconds: 2 });
  $("letter-prompt").textContent = noteOn(note, id) || prompts.get(id) || "";
  const answers = piece.reply_to && find(piece.reply_to);
  $("letter-beside").replaceChildren(...(answers ? [el("p", { textContent: `${answers.from || "They"} wrote:` }), sheet(answers, "mini", room.people)] : []));
  $("letters").classList.toggle("answering", Boolean(answers));
  $("letter-order").textContent = room.placed.includes(piece) ? "Take it out of order" : "Put it in order";
  suit();
  drawDoors();
  $("letter-known").replaceChildren();
  attempt(drawKnown);
  if (talking()) attempt(listen);
  const box = $("letter-sheet").querySelector(piece.form === "playlist" && !piece.title ? ".list-title" : "textarea");
  const at = (box.dataset.field === "body" ? lastPlace(id, box.value.length) : null) ?? box.value.length;
  box.focus({ preventScroll: true });
  box.setSelectionRange(at, at);
  // It opens at the line being written, unless something was left above the page to be read first.
  const down = box.dataset.field === "body" && !noteOn(note, id) ? paper.caretTop() - innerHeight * 0.5 : 0;
  if (down > innerHeight * 0.22) $("letters-write").scrollTop = down;
}

// Hearing it, finding what was cut, and a line for tomorrow ---------------------

const writing = () => view === "write" && piece && paper;
export const pieceOpen = () => Boolean(writing());
export const listenInLetters = () => listenTo({ paper, scroller: $("letters-write"), who: piece.from || "", seat: Math.max(0, room.people.findIndex((p) => p.name === piece.from)) });
export async function versionsInLetters() {
  await saveLetter();
  await showVersions({ path: `/api/pieces/${piece.id}/versions`, paper, scroller: $("letters-write"), piece: (body) => write({ form: "prose", body }) });
}
/** On the piece being written, or for the page in general when none is. */
export async function noteForTomorrow() {
  const on = document.body.dataset.room === "letters" && writing() ? piece : null;
  if (on) await saveLetter();
  if (!await leaveNote(on?.id) || !on || piece !== on) return;
  note = await readNote();
  $("letter-prompt").textContent = noteOn(note, on.id) || prompts.get(on.id) || "";
  paper.area.focus({ preventScroll: true });
}

const hollow = (p) => ![p.body, p.title, p.subject].some((s) => s?.trim()) && !p.tracks?.length;

/** Put the page down. One nothing was written on is quietly thrown away. */
async function putDown() {
  stopListening({ settle: false });
  closeCard();
  rested();
  await saveLetter();
  if (piece && hollow(piece)) await attempt(() => api(`/api/pieces/${piece.id}`, { method: "DELETE" }));
  piece = null;
}

async function fold() {
  await attempt(async () => {
    const id = piece?.id;
    setTalking(false);
    $("letters").classList.add("folding");
    await new Promise((ok) => setTimeout(ok, still() ? 0 : 360));
    await putDown();
    adopt(await latest("/api/letters"));
    $("letters").classList.remove("folding");
    show(from === "write" ? "loose" : from);
    const back = document.querySelector(`.letters-scroll [data-id="${id}"]`);
    if (back) land(back);
    if (view === "loose") await nextSpark(); else back?.scrollIntoView({ block: "center" });
    if (find(id)) await settle(id);
  });
  $("letters").classList.remove("folding");
}

async function letGo() {
  const gone = piece;
  await attempt(async () => {
    await saveLetter();
    await api(`/api/pieces/${gone.id}`, { method: "DELETE" });
    if (hollow(gone)) return fold();
    piece = null;
    setTalking(false);
    adopt(await latest("/api/letters"));
    show(from);
    showToast("Thrown away.", { label: "Undo", run: () => attempt(async () => { await send("POST", `/api/pieces/${gone.id}/restore`); adopt(await latest("/api/letters")); show(view); }) });
    if (view === "loose") await nextSpark();
  });
}

const answer = async (id) => { const p = find(id); await saveLetter(); return write({ form: p.form === "playlist" ? "letter" : p.form, reply_to: id }); };

// What World already knows -----------------------------------------------

const IS = { person: "A person", place: "A place", thing: "A thing" };

/** Under the page: whoever is on it that you've already worked something out about. Press one to be reminded what you said. */
async function drawKnown() {
  if (!piece) return;
  const id = piece.id;
  const { known } = await api(`/api/letters/${id}/known`);
  if (piece?.id !== id) return;
  const box = $("letter-known");
  if (box.dataset.key === JSON.stringify(known) && box.children.length) return;
  box.dataset.key = JSON.stringify(known);
  box.replaceChildren(...(known.length ? [el("span", { textContent: "You already know about" }), ...known.slice(0, 7).map((k) => { const b = button(k.name, () => openCard(k)); b.dataset.kind = k.kind; b.dir = "auto"; return b; })] : []));
}
let knowing = 0;
/** Look again once the writer has paused. */
function knowSoon() { clearTimeout(knowing); knowing = setTimeout(() => drawKnown().catch(() => {}), 4000); }

function openCard({ id, name, kind, said }) {
  const card = $("letter-card");
  if (!card.classList.contains("hidden") && card.dataset.id === id) return closeCard();
  Object.assign(card.dataset, { id, kind });
  const shut = button("Close", closeCard, "card-close");
  card.replaceChildren(el("h2", { textContent: name, dir: "auto" }), ...said.slice(0, 12).flatMap((s) => [el("p", { className: "known-ask", textContent: s.question, dir: "auto" }), el("p", { textContent: s.body, dir: "auto" })]),
    el("footer", {}, button("Open in World", () => goTo("world", id)), shut));
  card.classList.remove("hidden");
  card.scrollTop = 0;
}
function closeCard() {
  const was = !$("letter-card").classList.contains("hidden");
  $("letter-card").classList.add("hidden");
  return was;
}

/** The page has been put down. Its place goes into World by itself; a name World hasn't met is asked about once, quietly. */
async function settle(id) {
  const { placed, new: fresh } = await send("POST", `/api/letters/${id}/settle`);
  const say = (...kids) => { $("letters-found").replaceChildren(...kids); $("letters-found").classList.remove("hidden"); };
  const about = [...fresh];
  const next = () => {
    const one = about.shift();
    if (!one) return hideFound();
    const kinds = Object.entries(IS).sort((a, b) => (b[0] === one.kind) - (a[0] === one.kind));
    return say(el("span", {}, el("b", { textContent: one.name, dir: "auto" }), " is new here."),
      ...kinds.map(([kind, label]) => button(label, () => attempt(async () => { await send("POST", "/api/world/figures", { kind, name: one.name, star_id: "" }); next(); }))),
      button("Not a name", () => attempt(async () => { await send("POST", "/api/world/names/dismiss", { name: one.name }); next(); }), "quiet"),
      button("Later", hideFound, "quiet"));
  };
  if (placed.length) say(el("span", {}, el("b", { textContent: placed.map((p) => p.name).join(", "), dir: "auto" }), " is in your world now."), button("See it", () => goTo("world", placed[0].id)), button(about.length ? "Next" : "Good", next, "quiet"));
  else if (about.length) next();
}
const hideFound = () => $("letters-found").classList.add("hidden");

// Leaving something open -------------------------------------------------

function drawDoors() {
  const { question, one, other: two } = room.open;
  $("letter-doors").classList.toggle("hidden", !question);
  if (!question) return;
  const lean = choice([["", "Not decided"], ["open", "Keeps it open"], ["one", `Leans: ${one || "yes"}`], ["other", `Leans: ${two || "no"}`]], piece.lean, (v) => changed({ lean: v }), "Which way does this one lean?");
  $("doors-ask").replaceChildren(el("span", { textContent: question, dir: "auto" }), lean, button("Read it both ways", bothWays, "echo"));
  $("doors-said").replaceChildren();
}

async function bothWays() {
  if (!connected()) return openSettings();
  await saveLetter();
  const id = piece.id;
  const got = await askFor(`/api/letters/${id}/doors`, {}, $("doors-said"), { again: bothWays, settings: openSettings });
  if (!got || piece?.id !== id) return;
  $("doors-said").replaceChildren(...(got.line ? [el("p", { className: "doors-line", textContent: `“${got.line}”`, dir: "auto" })] : []), ...[["one", room.open.one || "If so"], ["other", room.open.other || "If not"]].map(([k, name]) => el("div", {}, el("h3", { textContent: name, dir: "auto" }), el("p", { textContent: got[k], dir: "auto" }))));
}

// In order ----------------------------------------------------------------

function drawOrder() {
  const rows = [];
  room.placed.forEach((p, i) => {
    if (p.chapter !== room.placed[i - 1]?.chapter && new Set(room.placed.map((x) => x.chapter)).size > 1) rows.push(el("h2", { textContent: p.chapter_title || "Untitled", className: "thread-part", dir: "auto" }));
    if (i) {
      const gap = el("div", { className: "silence" }, choice(Object.entries(SILENCE), p.silence, (silence) => attempt(async () => { Object.assign(p, await send("PATCH", `/api/letters/${p.id}`, { silence })); gap.dataset.long = silence; }), "How much later?"));
      gap.dataset.long = p.silence;
      rows.push(gap);
    }
    const card = small(p);
    const move = (to) => () => attempt(async () => { adopt(await send("POST", `/api/letters/${p.id}/place`, { before: to })); drawOrder(); document.querySelector(`#thread [data-id="${p.id}"]`)?.focus(); });
    const tools = el("span", { className: "turn-tools" });
    if (i) tools.append(button("Earlier", move(room.placed[i - 1].id)));
    if (i < room.placed.length - 1) tools.append(button("Later", move(room.placed[i + 2]?.id || "")));
    tools.append(button("Loosen", () => attempt(async () => { adopt(await send("POST", `/api/letters/${p.id}/loosen`)); drawOrder(); })));
    const row = el("div", { className: `turn ${p.from === room.people[1]?.name ? "other" : p.from === room.people[0]?.name ? "one" : "someone"}` }, card, tools);
    row.dataset.turn = p.id;
    rows.push(row);
  });
  if (!room.placed.length) rows.push(el("div", { className: "thread-none" }, el("h1", { textContent: "Nothing is in order yet." }), el("p", { textContent: "Drag a loose page up here, or answer a few easy questions and let the order find itself." })));
  $("thread").replaceChildren(...rows);
  layOut($("tray"), room.loose);
  $("tray-hint").textContent = room.loose.length ? "Loose. Drag one into place." : "";
  $("tray-sort").classList.toggle("hidden", !room.loose.length || room.loose.length + room.placed.length < 2);
  $("letters-tray").classList.toggle("hidden", !room.loose.length);
  const { question, one, other: two } = room.open;
  const n = (k) => room.placed.filter((p) => p.lean === k).length;
  const leaning = [["open", "keep it open", "keeps it open"], ["one", `lean “${one || "yes"}”`, `leans “${one || "yes"}”`], ["other", `lean “${two || "no"}”`, `leans “${two || "no"}”`]].filter(([k]) => n(k)).map(([k, many, single]) => `${n(k)} ${n(k) === 1 ? single : many}`);
  $("thread-lean").textContent = question && leaning.length ? `${question} So far ${leaning.join(", ")}.` : "";
}

/** Drag by hand, so a page can be lifted out of the pile and set down between two others. */
function dragging(e) {
  const card = e.target.closest(".small");
  if (!card || e.button || view !== "order") return;
  const id = card.dataset.id;
  const start = { x: e.clientX, y: e.clientY };
  let ghost = null, halfW = 0, before = null, raf = 0, last = e;
  const scroller = $("letters-order");
  const aim = () => {
    raf = 0;
    const edge = 90, top = scroller.getBoundingClientRect().top;
    const push = last.clientY < top + edge ? -14 : last.clientY > innerHeight - edge - 110 ? 14 : 0;
    if (push) { scroller.scrollTop += push; raf = requestAnimationFrame(aim); }
    const turns = [...document.querySelectorAll("#thread .turn")].filter((t) => t.dataset.turn !== id);
    const next = turns.find((t) => { const r = t.getBoundingClientRect(); return last.clientY < r.top + r.height / 2; });
    before = $("letters-tray").contains(document.elementFromPoint(last.clientX, last.clientY)) ? null : next?.dataset.turn ?? "";
    document.querySelectorAll(".drop-here").forEach((x) => x.classList.remove("drop-here", "drop-after"));
    if (before === null) return;
    const mark = next || turns.at(-1) || $("thread").firstElementChild;
    mark?.classList.add("drop-here");
    if (!next && turns.length) mark.classList.add("drop-after");
  };
  const move = (m) => {
    last = m;
    if (!ghost) {
      if (Math.hypot(m.clientX - start.x, m.clientY - start.y) < 7) return;
      halfW = card.offsetWidth / 2;
      ghost = card.cloneNode(true);
      const was = card.querySelectorAll("canvas"), now = ghost.querySelectorAll("canvas");
      was.forEach((c, i) => now[i].getContext("2d").drawImage(c, 0, 0));
      ghost.classList.add("ghost");
      ghost.style.width = `${halfW * 2}px`;
      $("letters").append(ghost);
      card.classList.add("lifted");
      document.body.classList.add("dragging");
    }
    ghost.style.transform = `translate(${m.clientX - halfW}px, ${m.clientY - 40}px) rotate(2deg)`;
    if (!raf) raf = requestAnimationFrame(aim);
  };
  const stop = (drop) => {
    removeEventListener("pointermove", move);
    removeEventListener("pointerup", up);
    removeEventListener("pointercancel", cancel);
    cancelAnimationFrame(raf);
    document.body.classList.remove("dragging");
    document.querySelectorAll(".drop-here").forEach((x) => x.classList.remove("drop-here", "drop-after"));
    card.classList.remove("lifted");
    if (!ghost) return;
    ghost.remove();
    // The browser sends a click after this; it was a drag, so nothing should open.
    const hush = (c) => { c.stopPropagation(); c.preventDefault(); };
    addEventListener("click", hush, { capture: true });
    setTimeout(() => removeEventListener("click", hush, { capture: true }), 0);
    if (!drop) return;
    attempt(async () => {
      const inOrder = room.placed.some((p) => p.id === id);
      if (before === null) { if (inOrder) adopt(await send("POST", `/api/letters/${id}/loosen`)); } else adopt(await send("POST", `/api/letters/${id}/place`, { before }));
      drawOrder();
      const put = document.querySelector(`#thread [data-id="${id}"]`);
      if (put) land(put);
    });
  };
  const up = () => { if (ghost) { cancelAnimationFrame(raf); aim(); } stop(true); };
  const cancel = () => stop(false);
  addEventListener("pointermove", move);
  addEventListener("pointerup", up);
  addEventListener("pointercancel", cancel);
}

// Which comes first? -------------------------------------------------------

let queue = [];
async function sortLoose(ids = room.loose.map((p) => p.id).reverse()) {
  queue = ids;
  from = view === "write" ? from : view;
  await nextToPlace();
}

async function nextToPlace(message = "") {
  if (message) showToast(message);
  const id = queue.shift();
  if (!id) { show("order"); return; }
  const p = find(id);
  if (!p) return nextToPlace();
  if (!room.placed.length) {
    adopt(await send("POST", `/api/letters/${id}/place`, {}));
    return nextToPlace();
  }
  // An answer can't come before what it answers.
  let lo = room.placed.findIndex((x) => x.id === p.reply_to) + 1;
  let hi = room.placed.findIndex((x) => x.reply_to === p.id);
  if (hi < 0) hi = room.placed.length;
  if (lo > hi) lo = 0;
  compare(p, lo, hi);
}

function compare(p, lo, hi) {
  const land = () => attempt(async () => {
    const next = room.placed[lo];
    adopt(await send("POST", `/api/letters/${p.id}/place`, { before: next?.id || "" }));
    await nextToPlace(queue.length ? "In it goes." : "");
  });
  if (lo >= hi) return land();
  const mid = (lo + hi) >> 1;
  const there = room.placed[mid];
  show("sort");
  const left = Math.ceil(Math.log2(hi - lo + 1));
  $("sort-left").textContent = left > 1 ? `At most ${left} questions for this one` : "Last question for this one";
  const pick = (q, run) => el("div", { className: "sort-one" }, el("button", { type: "button", className: "sort-page", onclick: run }, sheet(q, "read", room.people)), button("This one", run, "guide-button primary"));
  const first = () => compare(p, lo, mid), second = () => compare(p, mid + 1, hi);
  $("sort-pair").replaceChildren(pick(p, first), pick(there, second));
  $("sort-skip").onclick = () => nextToPlace();
  compare.keys = { ArrowLeft: first, ArrowRight: second };
}

// Reading ------------------------------------------------------------------

let watcher;
function drawReading() {
  const box = $("reading");
  watcher?.disconnect();
  if (!room.placed.length) {
    box.replaceChildren(el("div", { className: "thread-none" }, el("h1", { textContent: "There is nothing to read through yet." }), el("p", { textContent: "Once a few pages are in order, you can read them here the way someone else will." }), button("Put some in order", () => show("order"), "guide-button primary")));
    sky.setLight(0.3, { seconds: 1.5 });
    return;
  }
  const rows = [el("header", { className: "reading-title" }, el("h1", { textContent: room.book === "default" ? (room.people.length ? `${room.people[0].name} and ${room.people[1].name}` : "The book so far") : room.book.replace(/[_-]+/g, " "), dir: "auto" }))];
  for (const p of room.placed) {
    if (p !== room.placed[0]) { const gap = el("p", { className: "hush", textContent: p.silence ? SILENCE[p.silence] : "" }); gap.dataset.long = p.silence; rows.push(gap); }
    const page = sheet(p, "read", room.people);
    page.ondblclick = () => attempt(() => openPiece(p.id));
    rows.push(el("div", { className: `read-one ${page.classList.contains("other") ? "other" : "one"}` }, page));
  }
  rows.push(el("footer", { className: "reading-end" }, el("p", { textContent: "That's as far as it goes, for now." }), button("Write the next one", () => attempt(async () => { show("loose"); await nextSpark(); }), "guide-button primary")));
  box.replaceChildren(...rows);
  watcher = new IntersectionObserver((seen) => seen.forEach((s) => s.isIntersecting && s.target.classList.add("seen")), { root: $("letters-read"), rootMargin: "0px 0px -12% 0px" });
  box.querySelectorAll(".read-one, .hush, .reading-end").forEach((x) => watcher.observe(x));
  $("letters-read").scrollTop = 0;
  dawn();
}

/** It is night on the first page, and the sun comes up as the book goes on. */
function dawn(e) {
  if (view !== "read") return;
  if (e) document.body.classList.add("reading-on");
  const s = $("letters-read");
  sky.setLight(0.08 + 1.12 * Math.min(1, s.scrollTop / Math.max(1, s.scrollHeight - s.clientHeight)), { seconds: 1.4 });
}

// About this book -------------------------------------------------------------

function openAbout() {
  const hands = [["pen", "Pen"], ["quick", "Quick pen"], ["type", "Typewriter"], ["print", "Print"]];
  const people = room.people.length ? room.people : [{ name: "", hand: "pen" }, { name: "", hand: "quick" }];
  $("about-why").classList.toggle("hidden", Boolean(room.people.length));
  $("about-people").replaceChildren(...people.map((p, i) => {
    const name = el("input", { value: p.name, dir: "auto", autocomplete: "off", required: Boolean(room.people.length), placeholder: ["one of them", "the other"][i] });
    name.setAttribute("aria-label", "Name");
    const row = el("div", { className: "about-one" }, name, el("div", { className: "about-hands" }, ...hands.map(([hand, label]) => {
      const b = button("Dear you,", () => { for (const x of b.parentElement.children) x.setAttribute("aria-pressed", String(x === b)); row.dataset.hand = hand; }, `hand-${hand}`);
      b.setAttribute("aria-label", `${label} for ${p.name || "this one"}`);
      b.setAttribute("aria-pressed", String(hand === p.hand));
      return b;
    })));
    row.dataset.hand = p.hand;
    return row;
  }));
  $("about-question").value = room.open.question;
  $("about-one").value = room.open.one;
  $("about-other").value = room.open.other;
  $("about-avoid").value = room.avoid;
  $("letters-about").showModal();
}

async function saveAbout(e) {
  e.preventDefault();
  await saveLetter();
  const people = [...$("about-people").children].map((r) => ({ name: r.querySelector("input").value, hand: r.dataset.hand }));
  await attempt(async () => {
    adopt(await send("PATCH", "/api/letters/about", {
      ...(people.some((p) => p.name.trim()) ? { people } : {}),
      open: { question: $("about-question").value, one: $("about-one").value, other: $("about-other").value }, avoid: $("about-avoid").value,
    }));
    $("letters-about").close();
    if (view === "write" && piece) await openPiece(piece.id); else { show(view); if (view === "loose") await nextSpark(); }
  });
}

// The companion ----------------------------------------------------------------

/** One panel, two conversations: about the page on the desk, or about every piece at once when none is. */
const here = () => (view === "write" && piece ? talk : talkAll);
async function listen() {
  const one = here();
  const id = one === talk ? piece.id : "all";
  $("letter-talk").classList.toggle("hidden", one !== talk);
  $("book-talk").classList.toggle("hidden", one === talk);
  (one === talk ? talkAll : talk).stop();
  if (one.about === id) return;
  one.show([]);
  const { messages } = await api(`/api/letters/${id}/talk`);
  if (here() !== one || (one === talk && piece?.id !== id) || one.running) return;
  one.about = id;
  one.show(messages);
}

/** The panel is there the moment it is asked for. Whatever it needs to fetch comes after. */
function setTalking(on) {
  if (!on) { talk?.stop(); talkAll?.stop(); }
  slideOver(["spark", "pile", "letters-views", "letter-in", "letters-found"], () => document.body.classList.toggle("letter-talking", on));
  $("letter-margin").inert = !on;
  $("btn-companion").setAttribute("aria-expanded", String(on));
  if (!on) return undefined;
  const woken = connected() && wakeModel();
  const ready = attempt(listen);
  if (woken) ready.then(() => { if (talking() && here() === talk && !talk.running) talk.readAhead(woken); });
  if (connected()) here().input.focus({ preventScroll: true });
  return ready;
}
export const talkInLetters = () => setTalking(!talking());

/** "What could I write next?", asked where the answer can be talked about. */
async function askCompanion() {
  await setTalking(true);
  if (connected()) talkAll.ask({ ask: "next", shown: ASKS_ALL[0][1] });
}

// Coming and going ----------------------------------------------------------------

export async function showLetters(id) {
  const [state, left] = await Promise.all([latest("/api/letters"), readNote()]);
  adopt(state);
  note = left;
  if (!room.ready) { show("loose"); return; }
  if (id === "ends") { show("loose"); await nextSpark(); return showEnds(); }
  if (id === "new") { show("loose"); await nextSpark(); return write({ form: "prose" }); }
  if (["order", "read", "loose"].includes(id)) { show(id); if (id === "loose") await nextSpark(); return; }
  if (id && find(id)) return openPiece(id);
  show(["order", "read"].includes(view) ? view : "loose");
  if (view === "loose") await nextSpark();
}

export async function leaveLetters() {
  if (view === "write") { await putDown(); view = from === "write" ? "loose" : from; } else await saveLetter();
  setTalking(false);
  hideFound();
  talk.about = talkAll.about = "";
  document.body.classList.remove("reading-on", "writing");
  watcher?.disconnect();
}

/** Returns true when the key was used. */
export function lettersKey(e) {
  if (view === "sort" && compare.keys?.[e.key]) { compare.keys[e.key](); return true; }
  if (e.key !== "Escape") return false;
  if (closeCard()) return true;
  if (document.body.classList.contains("letter-talking")) setTalking(false);
  else if (view === "write") fold();
  else if (view === "sort") show("order");
  else if (view !== "loose" && room?.ready) { show("loose"); attempt(nextSpark); }
  else return false;
  return true;
}
export const foldLetter = () => { if (view === "write") fold(); };

export function initLetters(deps) {
  ({ sky, goTo, openSettings } = deps);
  talk = new Talk($("letter-talk"), { where: () => `/api/letters/${piece.id}/talk`, before: saveLetter, settings: openSettings, asks: ASKS, hint: "Say something about this one" });
  talkAll = new Talk($("book-talk"), { where: () => "/api/letters/all/talk", before: saveLetter, settings: openSettings, asks: ASKS_ALL, hint: "Ask about everything you've written" });
  talkAll.answered = (ask, text, reply) => {
    if (ask !== "next") return;
    const start = button("Start a page with this", () => { start.remove(); write({ form: "prose" }, text); }, "said-do");
    reply.after(start);
    talkAll.follow();
  };
  talks.push(talk, talkAll);
  $("letters-begin").onsubmit = begin;
  $("begin-file").onclick = () => $("import-file-input").click();
  for (const b of $("letters-views").children) b.onclick = () => attempt(async () => { if (view === "write") await putDown(); show(b.value); if (b.value === "loose") await nextSpark(); });
  $("spark-write").onclick = () => writeSpark();
  $("spark-other").onclick = () => { if (spark && spark.key !== "asked") waved(spark.key); attempt(nextSpark); };
  $("spark-ask").onclick = askCompanion;
  $("spark-leave").onclick = () => leaveLoose(spark.key, nextSpark);
  $("spark-quote").onclick = () => whereItIs(spark);
  $("ends-open").onclick = showEnds;
  $("ends-close").onclick = () => $("letters-ends").close();
  $("letters-ends").addEventListener("mousedown", (e) => { if (e.target === $("letters-ends")) $("letters-ends").close(); });
  $("spark-forms").append(...Object.keys(FORMS).map((form) => Object.assign(button(A_FORM[form], () => writeSpark(form), "guide-button plain"), { value: form })), button("Or a blank page", () => write({ form: "prose" }), "guide-button plain"));
  $("begin-two").onclick = () => { $("letters-begin").classList.add("two"); $("begin-one").focus(); };
  $("pile-sort").onclick = $("tray-sort").onclick = () => attempt(() => sortLoose());
  $("letter-back").onclick = fold;
  $("letter-listen").onclick = listenInLetters;
  $("letter-cut").onclick = () => attempt(versionsInLetters);
  $("letter-note").onclick = () => attempt(noteForTomorrow);
  $("letter-answer").onclick = () => attempt(() => answer(piece.id));
  $("letter-order").onclick = () => attempt(async () => {
    await saveLetter();
    const id = piece.id;
    if (hollow(piece)) return showToast("Write something on it first.");
    if (room.placed.some((p) => p.id === id)) { adopt(await send("POST", `/api/letters/${id}/loosen`)); piece = find(id); $("letter-order").textContent = "Put it in order"; return showToast("It's loose again."); }
    setTalking(false);
    adopt(await latest("/api/letters"));
    piece = null;
    await sortLoose([id]);
    if (view === "write") show("order");
  });
  $("letter-gone").onclick = letGo;
  $("letters-order").addEventListener("pointerdown", dragging);
  $("letters-tray").addEventListener("pointerdown", dragging);
  $("letters-read").addEventListener("scroll", dawn, { passive: true });
  $("letter-card").addEventListener("click", (e) => { if (e.target.closest(".card-close")) closeCard(); });
  $("letters").addEventListener("pointermove", rested);
  $("letters-about-open").onclick = openAbout;
  $("letters-about").querySelector("form").onsubmit = saveAbout;
  $("about-close").onclick = () => $("letters-about").close();
  $("letters-about").addEventListener("mousedown", (e) => { if (e.target === $("letters-about")) $("letters-about").close(); });
  $("letter-margin-close").onclick = () => setTalking(false);
}
