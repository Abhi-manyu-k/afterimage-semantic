// Today: a page before dawn. Writing raises the sun.
import { startPiece } from "./letters.js";
import { listenTo } from "./listen.js";
import { keepNote, readNote } from "./note.js";
import { Paper } from "./paper.js";
import { gradientFor, skyFor } from "./sky.js";
import { Talk, talks, wakeModel } from "./talk.js";
import { $, api, attempt, longDate, send, showToast, slideOver, todayDate, words, unsaved } from "./util.js";
import { showVersions } from "./versions.js";

let sky, openSettings, goTo;
let settings = { goal: 250, light: "sunrise" };
let day = null; // the page on screen, as last saved
let lines = []; // earlier lines of the writer's own
let lineAt = 0;
let more = false; // some are still being looked for
let letters = false; // the book is being written in pieces
let openingSkip = 0;
let paper, talk;
let saving = null;
let timer = 0;
let closing = 0;

const area = () => $("page-text");
const draftKey = (date) => `afterimage_draft_${date}`;
export const currentDate = () => day?.date;

// Light ---------------------------------------------------------------

function applyLight({ seconds = 0 } = {}) {
  const progress = Math.min(1, paper.words / settings.goal);
  const risen = day.risen;
  let light = risen ? 2 : Math.pow(progress, 0.75) * 0.98;
  if (settings.light === "day") light = 2;
  if (settings.light === "night") light = Math.min(light, 1);
  sky.setLight(light, { seconds });
  noteSky(light);
  const turn = () => { if (document.body.dataset.room === "today") document.body.dataset.light = light > 1.4 ? "day" : "night"; };
  clearTimeout(applyLight.turn);
  // Text changes colour as the sky passes through the middle, not before it.
  if (seconds && light > 1.4 && document.body.dataset.light !== "day" && !sky.still.matches) applyLight.turn = setTimeout(turn, seconds * 430);
  else turn();
}

let daySky = null;
let daySkyDate = "";
const getDaySky = (date) => {
  if (daySkyDate !== date) { daySkyDate = date; daySky = skyFor(date); }
  return daySky;
};

/** Something like today's sky, to stand in for it for a moment the next time the app opens. */
let noted = "";
function noteSky(light) {
  if (day.date !== todayDate()) return;
  const like = JSON.stringify([day.date, gradientFor(getDaySky(day.date), light)]);
  if (like !== noted) try { localStorage.setItem("afterimage.before", (noted = like)); } catch { /* storage full or off */ }
}

function riseIfReady() {
  if (day.risen || paper.words < settings.goal) return;
  day.risen = true;
  applyLight({ seconds: 6 });
}

// Saving --------------------------------------------------------------

let drafting = 0;
/** Every key is kept at once, before anything is sent anywhere. On a longer page, a few times a second. */
function noteDraft(now = true) {
  if (!now && area().value.length > 6000) { drafting ||= setTimeout(noteDraft, 150); return; }
  clearTimeout(drafting);
  drafting = 0;
  if (!day || (!now && area().value === day.body)) return;
  try { localStorage.setItem(draftKey(day.date), JSON.stringify({ body: area().value, at: Date.now() })); } catch { /* storage full or off */ }
}

function changed() {
  noteDraft(false);
  unsaved("today", true);
  $("page-state").textContent = "";
  clearTimeout(timer);
  timer = setTimeout(() => save(), 500);
}

/** Save until the server holds exactly what is on the page. Never overlaps itself. */
export async function save(extra) {
  clearTimeout(timer);
  while (saving) await saving.catch(() => {});
  if (!day) return;
  const date = day.date;
  const body = area().value;
  if (body === day.body && !extra) return unsaved("today", false);
  saving = send("PUT", `/api/days/${date}`, { body, ...extra });
  try {
    const saved = await saving;
    if (day.date !== date) return;
    day = { ...saved, risen: saved.risen || day.risen };
    if (area().value === body) {
      unsaved("today", false);
      clearTimeout(drafting);
      drafting = 0;
      try { localStorage.removeItem(draftKey(date)); } catch { /* nothing kept */ }
    }
    $("page-state").textContent = "";
  } catch (err) {
    $("page-state").textContent = "Not saved yet, still trying";
    timer = setTimeout(() => save(extra), 3000);
    if (extra) throw err;
  } finally {
    saving = null;
  }
}

function saveOnLeaving() {
  if (!day || area().value === day.body) return;
  const body = JSON.stringify({ body: area().value });
  noteDraft();
  // Browsers cap what may outlive a page at 64 KB; the local draft covers anything longer.
  if (body.length < 60000) fetch(`/api/days/${day.date}`, { method: "PUT", body, keepalive: true, headers: { "Content-Type": "application/json" } }).catch(() => {});
}

/** Lines that were taken out, and earlier wording of this page, for the morning you delete the good part. */
export async function versionsToday() {
  await save();
  await showVersions({ path: `/api/days/${day.date}/snapshots`, paper, scroller: $("page-scroll"), piece: letters && ((body) => startPiece({ body })) });
}

export const listenToday = () => listenTo({ paper, scroller: $("page-scroll") });

// The page ------------------------------------------------------------

function showCount() {
  const n = paper.words;
  $("page-count").textContent = n ? words(n) + (day.risen || settings.light !== "sunrise" ? "" : ` · sunrise at ${settings.goal}`) : "";
  for (const id of ["page-done", "page-listen", "page-cut"]) $(id).classList.toggle("hidden", !n);
  $("today").classList.toggle("begun", n > 0);
  $("today").style.setProperty("--begun", Math.min(1, n / 25));
}

/** Hold the line being written near the middle of the window. */
// Keeps the line being written at eye level. The browser reveals the caret by itself on every
// key, which cancels its own smooth scrolling, so the glide is driven here frame by frame.
let glideTo = null;
function glide() {
  if (glideTo === null) return;
  const box = $("page-scroll");
  const left = glideTo - box.scrollTop;
  if (Math.abs(left) < 1.5) { box.scrollTop = glideTo; glideTo = null; return; }
  const before = box.scrollTop;
  box.scrollTop = before + (Math.abs(left) < 8 ? Math.sign(left) : left * 0.14);
  if (box.scrollTop === before) { glideTo = null; return; }
  requestAnimationFrame(glide);
}

let followRaf = 0;
function applyFollowCaret(smooth) {
  const box = $("page-scroll");
  const top = paper.caretTop();
  const rest = innerHeight * 0.44;
  if (top <= rest + 2 && top >= innerHeight * 0.16) return;
  const target = Math.round(Math.max(0, Math.min(box.scrollHeight - box.clientHeight, box.scrollTop + top - rest)));
  if (!smooth || sky.still.matches) { glideTo = null; box.scrollTop = target; return; }
  const moving = glideTo !== null;
  glideTo = target;
  if (!moving) requestAnimationFrame(glide);
}

function followCaret(smooth = true) {
  if (!smooth) {
    if (followRaf) { cancelAnimationFrame(followRaf); followRaf = 0; }
    applyFollowCaret(false);
    return;
  }
  if (followRaf) return;
  followRaf = requestAnimationFrame(() => {
    followRaf = 0;
    applyFollowCaret(true);
  });
}

function showLine({ fresh = true } = {}) {
  const line = lines[lineAt];
  const el = $("afterimage-line");
  el.textContent = line.line;
  $("afterimage-source").textContent = line.label;
  $("afterimage-source").disabled = !line.date && !line.owner && !["letter", "page"].includes(line.kind) || (line.kind === "note" && !line.piece);
  $("afterimage-another").classList.toggle("hidden", lines.length < 2 && !more);
  if (fresh) {
    el.classList.remove("appearing");
    void el.offsetWidth;
    el.classList.add("appearing");
  }
}

async function askOpening() {
  const button = $("afterimage-ask");
  button.disabled = true;
  const date = day.date;
  const got = await attempt(() => send("POST", `/api/days/${date}/opening`, { skip: ++openingSkip }));
  button.disabled = false;
  if (!got || day.date !== date) return;
  lines.push({ line: got.line, label: got.from_model ? "Your companion asks" : "A place to start", date: "" });
  lineAt = lines.length - 1;
  showLine();
  area().focus();
}

/** `given` is what came with the page itself. Then its words are already here, perhaps with new ones typed after them. */
export async function openDay(date, given) {
  if (day) await save();
  const got = given || await api(`/api/today/${date}`);
  settings = got.settings;
  day = got.day;
  let body = given ? area().value : day.body;
  if (!given) try {
    const draft = JSON.parse(localStorage.getItem(draftKey(date)) || "null");
    if (draft && draft.body !== body && draft.at > Date.parse(day.updated_at || 0)) body = draft.body;
  } catch { /* no draft */ }

  const isToday = date === todayDate();
  $("page-date").textContent = longDate(date, !isToday && date.slice(0, 4) !== todayDate().slice(0, 4));
  $("page-back").classList.toggle("hidden", isToday);
  lines = got.afterimages.length ? got.afterimages : [{ line: got.opening, label: "A place to start", date: "" }];
  lineAt = 0;
  more = Boolean(got.more);
  openingSkip = 0;
  $("afterimage-bring").classList.toggle("hidden", !got.first_time);
  letters = got.letters;
  $("select-book").textContent = letters ? "Make it a piece" : "Copy to book";
  $("afterimage").classList.toggle("hidden", !isToday && Boolean(body.trim()));
  showLine({ fresh: document.body.classList.contains("ready") }); // as the app opens, it simply comes with the page
  sky.setDate(date);
  if (!given) area().value = body;
  paper.fit();
  talk.show(got.messages);
  hideBar();
  hidePostcard();
  if (body !== day.body) changed();
  applyLight();
  showCount();
  if (more) moreLines(date);
  if (given) return;
  $("page-scroll").scrollTop = 0;
  area().setSelectionRange(body.length, body.length);
  // A page that fits is shown from its top. Only a long one opens at the line being written.
  if (body.trim() && paper.caretTop() > innerHeight * 0.62) followCaret(false);
}

/** The other things that could stand above the page take longer to find. The one already there stays. */
async function moreLines(date) {
  const got = await api(`/api/today/${date}`).catch(() => null);
  if (day.date !== date) return;
  more = false;
  lines.push(...(got?.afterimages || []).filter((l) => !lines.some((had) => had.line === l.line)));
  $("afterimage-another").classList.toggle("hidden", lines.length < 2);
}

export function focusPage() { area().focus({ preventScroll: true }); }

// Selecting a line ----------------------------------------------------

function hideBar() { $("select-bar").classList.add("hidden"); }

function placeBar() {
  const { start, end, text } = paper.selection;
  if (document.activeElement !== area() || text.trim().length < 2) return hideBar();
  const a = paper.rectAt(start);
  const b = paper.rectAt(end - 1);
  const bar = $("select-bar");
  bar.classList.remove("hidden");
  const middle = Math.abs(a.top - b.top) < 4 ? (a.left + b.right) / 2 : a.left + 120;
  const half = bar.offsetWidth / 2;
  bar.style.left = `${Math.max(half + 12, Math.min(innerWidth - half - 12, middle))}px`;
  bar.style.top = `${Math.max(64, a.top - 48)}px`;
}

async function keepSelection() {
  const line = paper.selection.text.trim().replace(/\s+/g, " ");
  hideBar();
  if (await attempt(() => save({ kept_line: line }).then(() => true))) showToast("Kept. It will find you again some morning.");
}

async function selectionToStar() {
  const { text } = paper.selection;
  hideBar();
  const made = await attempt(() => send("POST", "/api/world/stars", { body: text.trim(), source: "today" }));
  if (made) showToast(made.already ? "That one is already in World." : "In World now.", made.star_id && { label: "See it", run: () => goTo("world", made.star_id) });
}

async function selectionToBook() {
  const { text } = paper.selection;
  hideBar();
  if (letters) return startPiece({ body: text.trim() });
  const sent = await attempt(() => send("POST", `/api/days/${day.date}/to-book`, { text }));
  if (sent) showToast(`Copied to ${sent.chapter}`, { label: "Open", run: () => goTo("book", sent.piece_id) });
}

function askAboutSelection() {
  const { text } = paper.selection;
  hideBar();
  setMargin(true);
  if (document.body.dataset.model === "off") return;
  talk.ask({ text: `About this passage on my page:\n“${text.trim()}”\n\nAsk me one question about it.`, shown: `“${text.trim().slice(0, 300)}”` });
}

// Companion -----------------------------------------------------------

export function setMargin(open) {
  slideOver(["page"], () => document.body.classList.toggle("margin-open", open));
  $("margin").inert = !open;
  $("btn-companion").setAttribute("aria-expanded", String(open));
  if (open && document.body.dataset.model !== "off") { talk.input.focus({ preventScroll: true }); talk.readAhead(wakeModel()); }
  else if (!open) { talk?.stop(); focusPage(); }
}
export const toggleMargin = () => setMargin(!document.body.classList.contains("margin-open"));

// Closing the page ----------------------------------------------------

function hidePostcard() {
  $("postcard").classList.add("hidden");
  document.body.classList.remove("closing");
}

export async function closePage() {
  if (!area().value.trim()) return;
  const run = ++closing;
  hideBar();
  setMargin(false);
  area().blur();
  // Any page counts. However short it was, finishing it brings the morning.
  day.risen = true;
  document.body.classList.add("closing");
  applyLight({ seconds: 4 });
  $("postcard-date").textContent = longDate(day.date);
  $("postcard-words").textContent = words(paper.words);
  $("postcard-line").textContent = "";
  $("postcard-echo").classList.add("hidden");
  $("postcard-note").value = "";
  $("postcard").classList.remove("hidden");
  const date = day.date;
  const here = () => run === closing && day.date === date;
  readNote().then(({ left }) => { if (here() && !$("postcard-note").value) $("postcard-note").value = left.line; });
  await attempt(async () => {
    await save({ risen: true });
    let skip = 0;
    const suggest = async () => {
      const { line } = await send("POST", `/api/days/${date}/line`, { skip });
      if (here()) $("postcard-line").textContent = line;
    };
    const setKept = (kept) => {
      $("postcard-keep").textContent = kept ? "Kept" : "Keep this line";
      $("postcard-keep").disabled = kept;
    };
    setKept(Boolean(day.kept_line));
    $("postcard-another").onclick = () => { skip += 1; setKept(false); attempt(suggest); };
    $("postcard-keep").onclick = () => attempt(async () => {
      await save({ kept_line: $("postcard-line").textContent });
      setKept(true);
    });
    if (day.kept_line) $("postcard-line").textContent = day.kept_line;
    else await suggest();
    const { echo } = await send("POST", `/api/days/${date}/echo`);
    if (!echo || !here()) return;
    $("postcard-echo-label").textContent = `This page has an echo. You wrote ${echo.label}:`;
    $("postcard-echo-line").textContent = echo.line;
    $("postcard-echo").onclick = () => goTo("today", echo.date);
    $("postcard-echo").classList.remove("hidden");
  });
  if (here() && document.activeElement !== $("postcard-note")) $("postcard-save").focus({ preventScroll: true });
}

/** One line for the next time, kept as it is typed. */
let noting = 0;
async function noteTyped(now) {
  clearTimeout(noting);
  noting = 0;
  if (!now) { unsaved("note", true); noting = setTimeout(() => noteTyped(true), 500); return; }
  if (await attempt(() => keepNote($("postcard-note").value))) unsaved("note", false);
}

function wrap(ctx, text, width) {
  const out = [""];
  for (const word of text.split(/\s+/)) {
    const next = out[out.length - 1] ? `${out[out.length - 1]} ${word}` : word;
    if (ctx.measureText(next).width > width && out[out.length - 1]) out.push(word);
    else out[out.length - 1] = next;
  }
  return out;
}

/** Draw the morning as a picture: its sky, its date, the line kept from it. */
async function savePicture() {
  const { SkyPainter } = await import("./sky.js");
  const [w, h] = [2400, 1600];
  const paint = document.createElement("canvas");
  const out = document.createElement("canvas");
  for (const c of [paint, out]) Object.assign(c, { width: w, height: h });
  new SkyPainter(paint).paint(getDaySky(day.date), 2);
  const ctx = out.getContext("2d");
  ctx.drawImage(paint, 0, 0);
  ctx.fillStyle = "#1a2233";
  ctx.textAlign = "center";
  const face = '"Newsreader", "Tiro Devanagari Hindi", "Noto Nastaliq Urdu", serif';
  const text = $("postcard-line").textContent;
  let size = 104;
  let rows;
  do {
    size -= 6;
    ctx.font = `400 ${size}px ${face}`;
    rows = wrap(ctx, text, w * 0.7);
  } while (rows.length * size * 1.25 > h * 0.44 && size > 40);
  const top = h * 0.36 - (rows.length * size * 1.25) / 2;
  rows.forEach((row, i) => ctx.fillText(row, w / 2, top + (i + 0.8) * size * 1.25));
  ctx.font = `400 40px ${face}`;
  ctx.globalAlpha = 0.72;
  ctx.fillText(longDate(day.date, true), w / 2, h * 0.1);
  const blob = await new Promise((r) => out.toBlob(r, "image/png"));
  const res = await fetch(`/api/save/picture/${day.date}`, { method: "POST", body: blob });
  if (!res.ok) throw new Error("The picture couldn't be saved.");
  const saved = await res.json();
  showToast(`Saved “${saved.name}” in ${saved.folder}`);
}

// Wiring --------------------------------------------------------------

export function useSettings(next) {
  settings = next;
  if (day) { riseIfReady(); applyLight({ seconds: 1.5 }); showCount(); paper.fit(); }
}

/** A new day arrives while the app is open: move to it, unless someone is mid-sentence. */
function checkNewDay() {
  if (!day || $("page-back").classList.contains("hidden") === false) return;
  if (day.date !== todayDate() && document.body.dataset.room === "today" && !document.body.classList.contains("writing")) attempt(() => openDay(todayDate()));
}

export function initToday(deps) {
  ({ sky, openSettings, goTo } = deps);
  paper = new Paper(area());
  talk = new Talk($("margin-talk"), { where: () => `/api/days/${day.date}/talk`, before: () => save(), settings: openSettings });
  talks.push(talk);
  $("margin").inert = true;

  area().addEventListener("input", () => {
    const prevWords = paper.words;
    paper.fit();
    if (paper.words !== prevWords) {
      showCount();
      riseIfReady();
      if (!day.risen) applyLight({ seconds: 2 });
    }
    changed();
    hideBar();
    followCaret();
    document.body.classList.add("writing");
  });
  for (const type of ["mouseup", "keyup"]) area().addEventListener(type, () => setTimeout(placeBar));
  area().addEventListener("blur", () => { if (drafting) noteDraft(); save(); setTimeout(() => { if (!$("select-bar").contains(document.activeElement)) hideBar(); }, 120); });
  area().addEventListener("keyup", (e) => { if (/^(Arrow|Page|Home|End)/.test(e.key) && !e.shiftKey) followCaret(); });
  $("page-scroll").addEventListener("scroll", hideBar);
  for (const type of ["wheel", "touchstart"]) $("page-scroll").addEventListener(type, () => (glideTo = null), { passive: true });
  // The whole page is the page: a click below the text starts writing at its end.
  $("page-scroll").addEventListener("mousedown", (e) => {
    if (e.target.closest("button, textarea")) return;
    if (getSelection().toString()) return;
    e.preventDefault();
    focusPage();
  });
  $("select-bar").addEventListener("mousedown", (e) => e.preventDefault());
  $("select-keep").onclick = keepSelection;
  $("select-ask").onclick = askAboutSelection;
  $("select-star").onclick = selectionToStar;
  $("select-book").onclick = selectionToBook;
  $("afterimage-another").onclick = () => { lineAt = (lineAt + 1) % lines.length; showLine(); focusPage(); };
  $("afterimage-ask").onclick = askOpening;
  $("afterimage-source").onclick = () => {
    const line = lines[lineAt];
    if (line.piece) return goTo(letters && localStorage.getItem("afterimage.desk") !== "book" ? "letters" : "book", line.piece);
    return line.kind === "letter" ? goTo("letters", "loose") : line.owner ? goTo("world", line.owner) : goTo("today", line.date);
  };
  $("afterimage-bring").onclick = () => goTo("world", "gather");
  $("page-back").onclick = () => goTo("today", todayDate());
  $("margin-close").onclick = () => setMargin(false);
  $("page-done").onclick = closePage;
  $("page-listen").onclick = listenToday;
  $("page-cut").onclick = () => attempt(versionsToday);
  $("postcard-note").oninput = () => noteTyped(false);
  $("postcard-note").onblur = () => noting && noteTyped(true);
  $("postcard-note").onkeydown = (e) => {
    if (e.key !== "Enter" || e.isComposing) return;
    e.preventDefault();
    noteTyped(true);
    $("postcard-save").focus({ preventScroll: true });
    if (e.target.value.trim()) showToast("It will be here when you come back.");
  };
  $("postcard-return").onclick = () => { closing++; hidePostcard(); focusPage(); };
  $("postcard-mornings").onclick = () => { hidePostcard(); goTo("mornings"); };
  $("postcard-save").onclick = () => attempt(savePicture);

  let last = [0, 0];
  addEventListener("mousemove", (e) => {
    if (Math.hypot(e.clientX - last[0], e.clientY - last[1]) > 6) document.body.classList.remove("writing");
    last = [e.clientX, e.clientY];
  });
  addEventListener("pagehide", saveOnLeaving);
  document.addEventListener("visibilitychange", () => { if (document.hidden) save(); else checkNewDay(); });
  addEventListener("focus", checkNewDay);
  setInterval(checkNewDay, 60000);
}
