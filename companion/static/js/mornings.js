// Mornings: a year as bands of sky, one sliver for each day written.
import { horizon, skyFor, smallSky } from "./sky.js";
import { $, api, asDate, latest, isoDate, longDate, saveFile, todayDate, words } from "./util.js";

let goTo;
let days = new Map();
const TILE = { w: 40, h: 128 };

function paintTile(ctx, date, light, x) {
  smallSky(ctx, { sky: { ...skyFor(date), sunX: 0.5 }, light, ...TILE, detail: 0 }, x);
}

let shown = []; // what the year on screen was drawn from
const REST = "Move across a morning to read the line it left.";

function describe(date) {
  const d = days.get(date);
  $("mornings-date").textContent = d ? `${longDate(date, true)} · ${words(d.words)}` : "";
  $("mornings-line").textContent = d ? d.kept_line || d.first_line : REST;
  $("mornings-line").classList.toggle("resting", !d);
}

function monthBand(key) {
  const [year, month] = key.split("-").map(Number);
  const count = new Date(year, month, 0).getDate();
  const row = document.createElement("section");
  row.className = "month";
  const name = asDate(`${key}-01`).toLocaleDateString(undefined, { month: "long" });
  row.innerHTML = `<h3>${name}</h3><div class="band"></div>`;
  const band = row.lastElementChild;
  const canvas = Object.assign(document.createElement("canvas"), { width: count * TILE.w, height: TILE.h });
  canvas.setAttribute("aria-hidden", "true");
  band.style.setProperty("--days", count);
  band.append(canvas);
  const ctx = canvas.getContext("2d");
  for (let n = 1; n <= count; n++) {
    const date = isoDate(new Date(year, month - 1, n, 12));
    const d = days.get(date);
    const cell = document.createElement("button");
    cell.type = "button";
    if (d) {
      // Unfinished pages keep the dark they were left in.
      paintTile(ctx, date, d.risen ? 1.02 + ((n * 7) % 5) * 0.03 : d.light * 0.9, (n - 1) * TILE.w);
      cell.setAttribute("aria-label", `${longDate(date)}, ${words(d.words)}`);
      cell.onmouseenter = cell.onfocus = () => describe(date);
    } else {
      cell.className = date === todayDate() ? "today" : "blank";
      cell.tabIndex = date === todayDate() ? 0 : -1;
      cell.disabled = date > todayDate();
      cell.setAttribute("aria-label", `${longDate(date)}, no page`);
      cell.title = date > todayDate() ? "" : date === todayDate() ? "Today, still unwritten" : asDate(date).toLocaleDateString(undefined, { day: "numeric", month: "long" });
      cell.onmouseenter = () => describe("");
    }
    cell.onclick = () => goTo("today", date);
    band.append(cell);
  }
  return row;
}

export async function showMornings() {
  const got = await latest("/api/days");
  if (shown[0] === got && shown[1] === todayDate() && shown[2] === horizon()) return runSearch(); // the same year as last time
  shown = [got, todayDate(), horizon()];
  days = new Map(got.days.map((d) => [d.date, d]));
  const now = todayDate();
  const months = [...new Set([...days.keys(), now].map((d) => d.slice(0, 7)))].sort().reverse();
  const thisYear = got.days.filter((d) => d.date.startsWith(now.slice(0, 4))).length;
  $("mornings-count").textContent = !got.days.length
    ? "Each day you write leaves its sky here."
    : `${thisYear} ${thisYear === 1 ? "morning" : "mornings"} this year, ${words(got.days.reduce((n, d) => n + d.words, 0))} in all.`;
  const root = $("mornings-year");
  root.replaceChildren();
  let year = now.slice(0, 4);
  for (const key of months) {
    if (key.slice(0, 4) !== year) {
      year = key.slice(0, 4);
      root.append(Object.assign(document.createElement("h2"), { textContent: year }));
    }
    root.append(monthBand(key));
  }
  describe(got.days.at(-1)?.date);
  if (!got.days.length) $("mornings-line").textContent = "";
  runSearch();
}

let searchTimer = 0;
let searchAbort = null;

function runSearch(immediate = true) {
  clearTimeout(searchTimer);
  searchTimer = 0;
  if (searchAbort) { searchAbort.abort(); searchAbort = null; }
  const q = $("mornings-search").value.trim();
  $("mornings-found").classList.toggle("hidden", !q);
  $("mornings-year").classList.toggle("hidden", Boolean(q));
  $("mornings-reading").classList.toggle("hidden", Boolean(q));
  if (!q) return;
  const go = async () => {
    searchAbort = new AbortController();
    let found;
    try {
      found = await api(`/api/search?q=${encodeURIComponent(q)}`, { signal: searchAbort.signal });
    } catch (err) {
      if (err?.name === "AbortError") return;
      throw err;
    }
    if ($("mornings-search").value.trim() !== q) return;
    $("mornings-found").replaceChildren(
      ...found.days.map((d) => {
        const b = document.createElement("button");
        b.type = "button";
        b.innerHTML = "<span></span><p dir=auto></p>";
        b.firstChild.textContent = longDate(d.date, true);
        b.lastChild.textContent = d.excerpt;
        b.onclick = () => goTo("today", d.date);
        return b;
      }),
    );
    if (!found.days.length) $("mornings-found").textContent = `No page mentions “${q}”.`;
  };
  if (immediate) return go();
  searchTimer = setTimeout(() => { searchTimer = 0; go(); }, 120);
}

export function initMornings(deps) {
  ({ goTo } = deps);
  $("mornings-search").addEventListener("input", () => runSearch(false));
  $("mornings-export").onclick = () => saveFile("pages");
}
