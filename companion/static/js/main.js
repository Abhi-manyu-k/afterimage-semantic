import { bookKey, initBook, listenInBook, saveBook, setCompanionVisible, setFocusMode, showBook, toggleCompanion, versionsInBook } from "./book.js";
import { foldLetter, initLetters, leaveLetters, lettersKey, listenInLetters, noteForTomorrow, pieceOpen, saveLetter, showLetters, talkInLetters, versionsInLetters } from "./letters.js";
import { initListen, stopListening } from "./listen.js";
import { initMornings, showMornings } from "./mornings.js";
import { initPalette, openPalette } from "./palette.js";
import { applyType, initSettings, openSettings } from "./settings.js";
import { LiveSky, setPlace, setSmall } from "./sky.js";
import { refreshModel } from "./talk.js";
import { escapeWorld, initWorld, leaveWorld, saveKnown, seeWorld, showWorld, talkInWorld } from "./world.js";
import { openGather } from "./gather.js";
import { closePage, currentDate, focusPage, initToday, listenToday, openDay, save, setMargin, toggleMargin, useSettings, versionsToday } from "./today.js";
import { $, api, attempt, command, keyName, saveFile, showToast, todayDate } from "./util.js";
import { closeVersions } from "./versions.js";

const sky = new LiveSky($("sky"));
sky.setDate(todayDate());
const dark = matchMedia("(prefers-color-scheme: dark)");
let light = "sunrise";
const room = () => document.body.dataset.room;

/** Mornings and Book follow the chosen light, or the Mac's own appearance. World and Letters are always night. */
function roomLight() {
  if (room() === "world" || room() === "letters") document.body.dataset.light = "night";
  else if (room() !== "today") document.body.dataset.light = light === "sunrise" ? (dark.matches ? "night" : "day") : light;
}

async function goTo(name, id) {
  stopListening({ settle: false });
  if (room() === "today") { await save(); setMargin(false); }
  if (room() === "book") { await saveBook(); setCompanionVisible(false); setFocusMode(false); }
  if (room() === "world" && name !== "world") await leaveWorld();
  if (room() === "letters") await leaveLetters();
  if (room() !== name) { // a room fades in when you walk into it, and never again while you are there
    document.body.classList.add("entering");
    clearTimeout(goTo.entered);
    goTo.entered = setTimeout(() => document.body.classList.remove("entering"), 2600);
  }
  document.body.dataset.room = name;
  document.body.classList.remove("writing", "closing");
  document.querySelectorAll("#rooms a").forEach((a) => (a.dataset.room === name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  history.replaceState(null, "", `#${name}`);
  if (["letters", "book"].includes(name)) localStorage.setItem("afterimage.desk", name); // where "Carry on" goes back to
  sky.show(["today", "world", "letters"].includes(name));
  sky.lookUp(name === "world");
  roomLight();
  if (name === "today") { await openDay(id || (room() === "today" && currentDate()) || todayDate()); focusPage(); }
  if (name === "world") await showWorld(id);
  if (name === "mornings") await showMornings();
  if (name === "letters") await showLetters(id);
  if (name === "book") await showBook(id);
}
const go = (name, id) => attempt(() => goTo(name, id));
const companion = () => (room() === "book" ? toggleCompanion() : room() === "world" ? talkInWorld() : room() === "letters" ? talkInLetters() : room() === "today" ? toggleMargin() : go("today").then(() => setMargin(true)));

/** The page there is to read or go back on, in whichever room it is. */
const page = () => ({
  today: $("page-text").value.trim() && { listen: listenToday, versions: versionsToday },
  letters: pieceOpen() && { listen: listenInLetters, versions: versionsInLetters },
  book: $("piece-body").offsetParent && { listen: listenInBook, versions: versionsInBook },
})[room()] || null;

const commands = [
  { label: "Today", keys: "⌘1", also: "write page", run: () => go("today", todayDate()) },
  { label: "World", keys: "⌘2", also: "characters people places connections worldbuilding ideas", run: () => go("world") },
  { label: "Pieces", keys: "⌘3", also: "letters write emails postcards playlists notes loose order arrange", run: () => go("letters") },
  { label: "Book", keys: "⌘4", also: "manuscript chapters novel", run: () => go("book") },
  { label: "Mornings", keys: "⌘5", also: "calendar year past pages", run: () => go("mornings") },
  { label: "Talk with your companion", keys: "⌘J", also: "ai ask question model", run: companion },
  { label: "Write a loose page", also: "new start piece letter", run: () => go("letters", "new") },
  { label: "Put your pieces in order", also: "arrange sort thread", run: () => go("letters", "order") },
  { label: "Loose ends", also: "unfinished threads follow up put off unsaid questions ideas what next", run: () => go("letters", "ends") },
  { label: "Read your pieces through", also: "book reader preview", run: () => go("letters", "read") },
  { label: "Bring in notes", also: "import obsidian apple notes files paste excerpts", run: () => (room() === "world" ? openGather() : go("world", "gather")) },
  { label: "See your world as a graph", also: "map network connections obsidian", run: () => attempt(() => seeWorld("graph")) },
  { label: "See your world as lines", also: "threads together connections list", run: () => attempt(() => seeWorld("lines")) },
  { label: "Your story so far", also: "plot theme what is it about", run: () => go("world", "story") },
  { label: "Finish the page", keys: "⌘↩", also: "close done", when: () => room() === "today" && $("page-text").value.trim(), run: closePage },
  { label: "Leave a note for tomorrow", also: "remind next time reminder continue thread morning", run: () => attempt(noteForTomorrow) },
  { label: "Listen to this page", also: "read aloud voice speak hear say", when: page, run: () => page()?.listen() },
  { label: "What you cut from this page", also: "earlier versions restore history undo recover deleted lines removed", when: () => page() || room() === "today", run: () => attempt(() => (page()?.versions || versionsToday)()) },
  { label: "Settings", keys: "⌘,", also: "model typeface light goal size", run: () => openSettings() },
  { label: "Export all morning pages", also: "save download markdown", run: () => saveFile("pages") },
  { label: "Export your world", also: "save download markdown characters places", run: () => saveFile("world") },
];

document.addEventListener("keydown", (e) => {
  const typing = document.querySelector("dialog[open]");
  if (command(e) && !e.altKey) {
    const key = e.key.toLowerCase();
    if (key === "k" && !e.shiftKey) { e.preventDefault(); if (!typing || typing.id === "palette") openPalette(); return; }
    if (typing) return;
    const action = { 1: commands[0].run, 2: commands[1].run, 3: commands[2].run, 4: commands[3].run, 5: commands[4].run, j: companion, "\\": companion, ",": openSettings }[key];
    if (action) { e.preventDefault(); action(); return; }
    if (key === "enter" && room() === "today") { e.preventDefault(); closePage(); return; }
    if (key === "enter" && room() === "letters") { e.preventDefault(); foldLetter(); return; }
    if (key === "s" && room() !== "book") { e.preventDefault(); attempt(() => (room() === "letters" ? saveLetter() : save())).then(() => showToast("Saved. It always is.")); return; }
  }
  if (typing) return;
  if (e.key === "Escape" && (closeVersions() || stopListening())) { e.preventDefault(); return; }
  if (room() === "book" && bookKey(e)) { e.preventDefault(); return; }
  if (room() === "letters" && lettersKey(e)) { e.preventDefault(); return; }
  if (e.key === "Escape" && room() === "world") escapeWorld();
  if (e.key === "Escape" && room() === "today") {
    if (document.body.classList.contains("closing")) $("postcard-return").click();
    else if (document.body.classList.contains("margin-open")) setMargin(false);
    else document.body.classList.remove("writing");
  }
});

addEventListener("unhandledrejection", (e) => { e.preventDefault(); showToast(e.reason?.message || "Something went wrong."); });

window.afterimageLeave = () => Promise.allSettled([save(), saveBook(), saveKnown(), saveLetter()]);

document.querySelectorAll("[data-keys]").forEach((el) => (el.textContent = keyName(el.dataset.keys)));
for (const [id, title] of [["btn-companion", "Companion ⌘J"], ["btn-palette", "Find anything ⌘K"], ["btn-settings", "Settings ⌘,"], ["btn-checkpoint", "Save a version ⌘S"], ["btn-focus-mode", "Focus ⌘."], ["btn-toggle-sidebar", "Chapters ⌘B"]]) $(id).title = keyName(title);
document.querySelectorAll("#rooms a").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); go(a.dataset.room, a.dataset.room === "today" ? todayDate() : undefined); }));
$("btn-companion").onclick = companion;
$("btn-palette").onclick = openPalette;
$("btn-close-revisions").onclick = closeVersions;
$("revisions-drawer").addEventListener("mousedown", (e) => { if (e.target === $("revisions-drawer")) closeVersions(); });
$("btn-settings").onclick = () => openSettings();
dark.addEventListener("change", roomLight);

initToday({ sky, openSettings, goTo: go });
initMornings({ goTo: go });
initWorld({ openSettings, goTo: go });
initLetters({ sky, openSettings, goTo: go });
initBook({ openSettings, goTo: go });
initListen();
initSettings();
initPalette({ list: commands, goTo });

await attempt(async () => {
  // Today's page came with everything it needs. Any other way in has to ask.
  const given = room() === "today" && document.body.classList.contains("here") && JSON.parse($("given").textContent);
  const got = given || await api("/api/settings");
  const { settings } = got;
  if (given?.small || got.model?.small) { setSmall(true); sky.setSmall(true); }
  light = settings.light;
  setPlace(settings.horizon);
  applyType(settings);
  useSettings(settings);
  if (given && given.day.date === todayDate()) {
    window.early();
    sky.show(true);
    return openDay(given.day.date, given);
  }
  await goTo(["world", "letters", "mornings", "book"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "today");
});
if (!document.body.classList.contains("here")) await Promise.race([document.fonts?.ready, new Promise((ok) => setTimeout(ok, 500))]); // so that no word changes shape once it's there
document.body.classList.add("ready");
attempt(async () => {
  const model = await refreshModel();
  if (model?.small) { setSmall(true); sky.setSmall(true); }
});
document.querySelector('[data-setting="light"]').addEventListener("click", (e) => {
  if (e.target.value) { light = e.target.value; setTimeout(roomLight, 60); }
});
document.querySelector('[data-setting="horizon"]').addEventListener("click", (e) => {
  if (e.target.value) { setPlace(e.target.value); sky.wake(); }
});
