export const $ = (id) => document.getElementById(id);
export const onMac = /Mac/.test(navigator.platform);

/** ⌘ on a Mac, Ctrl elsewhere. Ctrl stays free on a Mac, where it moves the text cursor. */
export const command = (e) => (onMac ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey);
export const keyName = (keys) => (onMac ? keys : keys.replace("⌘", "Ctrl ").replace("⇧", "Shift ").replace("↩", "Enter"));

export const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

export async function api(path, opts = {}) {
  let res;
  try {
    res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  } catch (err) {
    if (err?.name === "AbortError") throw err;
    throw new Error("Afterimage has stopped running. Reopen the app; this page is kept on your Mac.");
  }
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    throw new Error(typeof data?.detail === "string" ? data.detail : "That didn't work. Please try again.");
  }
  return (res.headers.get("content-type") || "").includes("json") ? res.json() : res.text();
}

/** Something long that a room is drawn from. When nothing has changed since it was last asked for, this gives back the very
    same object, so the room can see at a glance that there is nothing to draw again. */
const had = new Map();
export async function latest(path) {
  const last = had.get(path);
  const res = await fetch(path, { cache: "no-store", headers: last ? { "If-None-Match": last.tag } : {} }).catch(() => null);
  if (res?.status === 304) return last.value;
  if (!res?.ok) return api(path); // which knows how to say what is wrong
  const value = await res.json();
  had.set(path, { tag: res.headers.get("etag"), value });
  return value;
}

export const send = (method, path, body) => api(path, { method, body: JSON.stringify(body ?? {}) });

let toastTimer;
export function showToast(message, action) {
  const el = $("toast");
  el.textContent = message;
  if (action) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = action.label;
    button.onclick = () => { el.classList.add("hidden"); action.run(); };
    el.append(button);
  }
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), action ? 7000 : 3200);
}

/** Where the cursor was left on each page, so that a page opens there again. Kept on this Mac, for the last few hundred pages. */
const PLACES = "afterimage.places";
let places = null;
let placing = 0;
const placesKept = () => { if (!places) try { places = new Map(JSON.parse(localStorage.getItem(PLACES) || "[]")); } catch { places = new Map(); } return places; };
function writePlaces() { clearTimeout(placing); placing = 0; try { localStorage.setItem(PLACES, JSON.stringify([...placesKept()].slice(-300))); } catch { /* storage full or off */ } }
export function keepPlace(id, at) {
  placesKept().delete(id);
  places.set(id, at);
  if (!placing) placing = setTimeout(writePlaces, 800);
}
/** null when this page hasn't been written on here. */
export const lastPlace = (id, length) => (placesKept().has(id) ? Math.min(length, places.get(id)) : null);
addEventListener("pagehide", () => placing && writePlaces());

/** Tell the Mac window which rooms still hold words that are not on disk, so quitting can wait for them. */
const waiting = new Set();
export function unsaved(name, value) {
  const before = waiting.size > 0;
  if (value) waiting.add(name); else waiting.delete(name);
  if (before !== waiting.size > 0) window.pywebview?.api?.unsaved?.(!before);
}
addEventListener("pywebviewready", () => waiting.size && window.pywebview.api.unsaved(true)); // the window may have come late

/** Make a change that moves things sideways, and let them glide there. Only the finished picture slides, so nothing is laid
    out or drawn again on the way. */
export function slideOver(ids, change) {
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const middle = (el) => { const r = el.getBoundingClientRect(); return r.width ? r.left + r.width / 2 : null; };
  const from = still ? [] : ids.map($).filter(Boolean).map((el) => [el, middle(el)]);
  for (const [el] of from) for (const a of el.getAnimations()) if (a.id === "slide") a.cancel();
  change();
  for (const [el, was] of from) {
    const now = middle(el);
    if (was === null || now === null || Math.abs(was - now) < 1) continue;
    el.animate([{ translate: `${was - now}px 0` }, { translate: "0px 0" }], { id: "slide", duration: 260, easing: "cubic-bezier(0.22, 0.7, 0.2, 1)" });
  }
}

/** Run something the user asked for, and say so if it fails. */
export async function attempt(work) {
  try { return await work(); } catch (err) { showToast(err.message); return undefined; }
}

export async function saveFile(kind) {
  const saved = await attempt(() => send("POST", "/api/save", { kind }));
  if (saved) showToast(`Saved “${saved.name}” in ${saved.folder}`);
}

/** Ask for one short line of text. Resolves to null if dismissed. */
export function askText(title, { value = "", action = "Save", hint = "" } = {}) {
  const dialog = $("ask-dialog");
  $("ask-title").textContent = title;
  $("ask-hint").textContent = hint;
  $("ask-action").textContent = action;
  $("ask-input").value = value;
  dialog.returnValue = "";
  dialog.showModal();
  $("ask-input").select();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok" ? $("ask-input").value.trim() : null), { once: true });
  });
}

const pad = (n) => String(n).padStart(2, "0");
export const isoDate = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

/** Until 3 am, it is still the day you haven't gone to bed from. */
export const todayDate = () => isoDate(new Date(Date.now() - 3 * 3600 * 1000));
export const asDate = (iso) => new Date(`${iso}T12:00:00`);
export const longDate = (iso, year = false) =>
  asDate(iso).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", ...(year ? { year: "numeric" } : {}) });
export const countWords = (text) => (text.trim() ? text.trim().split(/\s+/).length : 0);
export const words = (n) => `${n.toLocaleString()} ${n === 1 ? "word" : "words"}`;
