// Hearing a page read aloud, by the voices the Mac already has. Nothing leaves it, and the companion stays asleep.
// One sentence at a time: the one being read is lit, a click in the text stops the voice right there so it can be changed,
// and "Carry on" goes on from the cursor.
import { $, showToast } from "./util.js";

const synth = window.speechSynthesis;
const VOICES = "afterimage.voices";
const PACE = "afterimage.pace";
// The Mac also has voices that sing or croak, and some that sound like a telephone from 1990. Nobody means those.
const ODD = /^(Albert|Bad News|Bahh|Bells|Boing|Bubbles|Cellos|Deranged|Good News|Hysterical|Jester|Junior|Kathy|Organ|Pipe Organ|Princess|Ralph|Fred|Bruce|Agnes|Vicki|Victoria|Superstar|Trinoids|Whisper|Wobble|Zarvox)\b/;
const PLAIN = /^(Eddy|Flo|Grandma|Grandpa|Reed|Rocko|Sandy|Shelley)\b/;

let now = null; // what is being read
let run = 0;
let held = null; // the browser forgets a sentence nobody holds on to, and then never says that it is over
let timer = 0;
let quiet = 0; // when the last one was cut short: WebKit loses a sentence that comes straight after

const kept = (key, none) => { try { return JSON.parse(localStorage.getItem(key)) ?? none; } catch { return none; } };
const keep = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage full or off */ } };
export const listening = () => Boolean(now);

/** Every voice on this Mac, the best ones first. Voices that would send the page somewhere are left out. */
function voicesHere() {
  const good = (v) => (/premium/i.test(v.name + v.voiceURI) ? 0 : /enhanced/i.test(v.name + v.voiceURI) ? 1 : PLAIN.test(v.name) ? 4 : v.default ? 2 : 3);
  const mine = navigator.language.slice(0, 2);
  return synth.getVoices().filter((v) => v.localService !== false && !ODD.test(v.name))
    .sort((a, b) => (b.lang.slice(0, 2) === mine) - (a.lang.slice(0, 2) === mine) || good(a) - good(b) || (b.lang === navigator.language) - (a.lang === navigator.language) || a.name.localeCompare(b.name))
    .map((voice) => Object.assign(voice, { rank: good(voice) }));
}

/** The list can still be on its way when it is first asked for. */
const ready = () => new Promise((ok) => {
  if (!synth) return ok([]);
  if (synth.getVoices().length) return ok(voicesHere());
  const done = () => { synth.removeEventListener?.("voiceschanged", done); clearTimeout(late); ok(voicesHere()); };
  const late = setTimeout(done, 1800);
  synth.addEventListener?.("voiceschanged", done);
  return undefined;
});

const SCRIPTS = [["hi", /[\u0900-\u097F]/], ["ur", /[\u0600-\u06FF]/]];
const scriptOf = (text) => SCRIPTS.find(([, there]) => there.test(text))?.[0] || "";

/** Whose voice this is read in: the one chosen for whoever wrote it, or else one for each of them, if there are two as good. */
function voiceFor(who, seat, voices, script = "") {
  const some = voices.filter((v) => (script ? v.lang.startsWith(script) : !SCRIPTS.some(([lang]) => v.lang.startsWith(lang))));
  const chosen = some.find((v) => v.voiceURI === kept(VOICES, {})[script ? `${who}/${script}` : who]);
  if (chosen || !some.length) return chosen || null;
  const alike = some.filter((v) => v.rank === some[0].rank && v.lang.slice(0, 2) === some[0].lang.slice(0, 2));
  const taken = Object.values(kept(VOICES, {}));
  const free = alike.filter((v) => !taken.includes(v.voiceURI));
  return free.length ? free[seat % free.length] : alike[seat % alike.length];
}

/** The page in sentences, and where each one stands. A line break always ends one. */
function sentences(text) {
  const cut = window.Intl?.Segmenter ? new Intl.Segmenter(undefined, { granularity: "sentence" }) : null;
  const out = [];
  let at = 0;
  for (const line of text.split("\n")) {
    const parts = cut ? [...cut.segment(line)].map((s) => [s.index, s.segment]) : [...line.matchAll(/[^.!?…।]+[.!?…।]*["”’)]*\s*/g)].map((m) => [m.index, m[0]]);
    for (const [from, words] of parts) {
      const said = words.trim();
      if (/[\p{L}\p{N}]/u.test(said)) out.push({ start: at + from + words.indexOf(said), end: at + from + words.indexOf(said) + said.length, said: said.replace(/^[-*•–—>#\s]+|^\[[ x]\]\s*/gi, "").replace(/[*_]+/g, "") });
    }
    at += line.length + 1;
  }
  return out;
}

/** Light the sentence, where the page's own measuring twin says it is, and keep it in sight. */
function light(part) {
  const { paper, scroller } = now;
  const holder = paper.area.parentElement;
  const box = (now.light ??= Object.assign(document.createElement("div"), { className: "said-now" }));
  if (box.parentElement !== holder) holder.append(box);
  box.replaceChildren();
  if (!part) return;
  const [p, at] = paper.within(part.start);
  const range = document.createRange();
  range.setStart(p.el.firstChild, Math.min(at, p.text.length));
  range.setEnd(p.el.firstChild, Math.min(at + part.end - part.start, p.text.length));
  const home = holder.getBoundingClientRect();
  const shift = paper.area.getBoundingClientRect().top - paper.twin.getBoundingClientRect().top;
  const rows = [];
  for (const r of range.getClientRects()) {
    const last = rows.at(-1);
    if (last && Math.abs(last.top - r.top) < 4) { last.left = Math.min(last.left, r.left); last.right = Math.max(last.right, r.right); } else rows.push({ top: r.top, bottom: r.bottom, left: r.left, right: r.right });
  }
  for (const r of rows) {
    const row = document.createElement("i");
    row.style.cssText = `left:${r.left - home.left - 4}px;top:${r.top + shift - home.top}px;width:${r.right - r.left + 8}px;height:${r.bottom - r.top}px`;
    box.append(row);
  }
  if (!rows.length) return;
  const top = rows[0].top + shift;
  const bottom = rows.at(-1).bottom + shift;
  if (top > innerHeight * 0.18 && bottom < innerHeight * 0.72) return;
  scroller.scrollTo({ top: scroller.scrollTop + top - innerHeight * 0.36, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

function hush() {
  run++;
  clearTimeout(timer);
  held = null;
  if (synth?.speaking || synth?.pending) { synth.cancel(); quiet = performance.now(); }
}

function say(index) {
  hush();
  const mine = run;
  const part = now.parts[index];
  if (now.paper.area.value !== now.text || !now.paper.area.isConnected) return stopListening({ settle: false }); // another page by now
  if (!part || part.start >= now.until) return stopListening();
  now.at = index;
  now.paused = false;
  draw();
  light(part);
  const speak = () => {
    if (mine !== run) return;
    const one = new SpeechSynthesisUtterance(part.said);
    const script = scriptOf(part.said);
    const voice = voiceFor(now.who, now.seat, now.voices, script) || (script ? null : now.voices[0]);
    if (voice) { one.voice = voice; one.lang = voice.lang; } else if (script) one.lang = script;
    one.rate = kept(PACE, 1);
    let begun = false;
    let over = false;
    const next = () => { if (over || mine !== run) return; over = true; clearTimeout(timer); say(index + 1); };
    one.onstart = () => { begun = true; };
    one.onend = next;
    one.onerror = (e) => { if (mine === run && !["canceled", "interrupted"].includes(e.error)) failed(); };
    held = one;
    synth.speak(one);
    // It doesn't always say that it has finished, or that it never began.
    let still = 0;
    const watch = () => {
      if (mine !== run) return;
      still = synth.speaking || synth.pending ? 0 : still + 1;
      if (still >= 3) { if (begun || now.heard) next(); else failed(); return; }
      if (synth.speaking) now.heard = true;
      timer = setTimeout(watch, 400);
    };
    timer = setTimeout(watch, 1200);
  };
  const wait = 140 - (performance.now() - quiet);
  if (wait > 0) timer = setTimeout(speak, wait); else speak();
  return undefined;
}

function failed() {
  stopListening();
  showToast("That voice didn't answer. Try another one.");
}

/** Stop where it is, without putting it away. `here` is when the writer has put the cursor somewhere and means that. */
function pause(here = false) {
  if (!now) return;
  if (!now.paused) { hush(); now.paused = true; }
  if (here) { now.moved = true; now.until = Infinity; light(null); }
  draw();
}

function carryOn() {
  now.text = now.paper.area.value;
  now.parts = sentences(now.text);
  const from = now.moved ? now.paper.area.selectionStart : now.parts[now.at]?.start ?? 0;
  now.moved = false;
  const at = now.parts.findIndex((p) => p.end > from);
  say(at < 0 ? 0 : at);
}

function step(by) { if (now) say(Math.max(0, Math.min(now.parts.length - 1, now.at + by))); }

function draw() {
  $("listen-play").textContent = now.paused ? "Carry on" : "Pause";
}

function fillVoices() {
  const select = $("listen-voice");
  const script = now.parts.length && now.parts.every((p) => scriptOf(p.said)) ? scriptOf(now.parts[0].said) : "";
  now.script = script;
  const some = now.voices.filter((v) => (script ? v.lang.startsWith(script) : !SCRIPTS.some(([lang]) => v.lang.startsWith(lang))));
  const tongue = (lang) => { try { return new Intl.DisplayNames(undefined, { type: "language" }).of(lang.replace("_", "-")); } catch { return lang; } };
  const groups = new Map();
  for (const v of some) { const name = tongue(v.lang); groups.set(name, [...(groups.get(name) || []), v]); }
  select.replaceChildren(...[...groups].map(([name, list]) => { const g = Object.assign(document.createElement("optgroup"), { label: name }); g.append(...list.map((v) => new Option(v.name, v.voiceURI))); return g; }));
  const mine = voiceFor(now.who, now.seat, now.voices, script);
  if (mine) select.value = mine.voiceURI;
  select.setAttribute("aria-label", now.who ? `The voice for ${now.who}` : "The voice");
  $("listen-who").textContent = now.who ? `${now.who}, read by` : "Read by";
  const pace = String(kept(PACE, 1));
  $("listen-pace").value = [...$("listen-pace").options].some((o) => o.value === pace) ? pace : "1";
}

/** Read a page aloud. `who` wrote it, and `seat` is which of the writers that is, so that each has a voice of their own. With
 *  words selected, only those are read. */
export async function listenTo({ paper, scroller, who = "", seat = 0 }) {
  stopListening({ settle: false });
  const mine = ++run;
  const voices = await ready();
  if (mine !== run) return;
  if (!voices.length) { showToast("There is no voice on this computer to read with. On a Mac, they are in System Settings, under Accessibility."); return; }
  const parts = sentences(paper.area.value);
  if (!parts.length) { showToast("There is nothing on this page to read yet."); return; }
  const { selectionStart: a, selectionEnd: b } = paper.area;
  const some = b - a > 1;
  const area = paper.area;
  now = { paper, scroller, who, seat, voices, parts, text: area.value, at: 0, until: some ? b : Infinity, paused: false, moved: false, heard: false, light: null };
  now.leave = () => { area.removeEventListener("mousedown", touched); area.removeEventListener("input", touched); removeEventListener("resize", moved); };
  area.addEventListener("mousedown", touched);
  area.addEventListener("input", touched);
  addEventListener("resize", moved);
  fillVoices();
  document.body.classList.add("listening");
  document.body.classList.remove("writing");
  $("listen-bar").classList.remove("hidden");
  $("listen-play").focus({ preventScroll: true });
  say(some ? Math.max(0, parts.findIndex((p) => p.end > a)) : 0);
}
const touched = () => pause(true);
const moved = () => now && !now.moved && light(now.parts[now.at]);

/** Put the voice away. The cursor is left at the sentence just heard, since that is usually why somebody stops. */
export function stopListening({ settle = true } = {}) {
  if (!now) { run++; return false; }
  const { paper, parts, at, moved: elsewhere, leave } = now;
  hush();
  leave();
  now.light?.remove();
  const heardAll = at >= parts.length - 1;
  now = null;
  document.body.classList.remove("listening");
  $("listen-bar").classList.add("hidden");
  if (settle && paper.area.isConnected) {
    paper.area.focus({ preventScroll: true });
    if (!elsewhere) { const place = heardAll ? paper.area.value.length : parts[at].start; paper.area.setSelectionRange(place, place); }
  }
  return true;
}

export function initListen() {
  $("listen-play").onclick = () => (now.paused ? carryOn() : pause());
  $("listen-stop").onclick = () => stopListening();
  $("listen-bar").addEventListener("keydown", (e) => {
    if (e.target.tagName === "SELECT") return;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); step(e.key === "ArrowLeft" ? -1 : 1); }
  });
  $("listen-voice").onchange = (e) => {
    keep(VOICES, { ...kept(VOICES, {}), [now.script ? `${now.who}/${now.script}` : now.who]: e.target.value });
    if (!now.paused) say(now.at);
  };
  $("listen-pace").onchange = (e) => { keep(PACE, Number(e.target.value)); if (!now.paused) say(now.at); };
  addEventListener("pagehide", () => synth?.cancel());
}
