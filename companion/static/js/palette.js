// ⌘K: every place and action, and every word you have written.
import { $, api, attempt, esc, keyName, longDate, todayDate } from "./util.js";

let commands = [];
let shown = [];
let at = 0;
let ticket = 0;

function draw() {
  $("palette-list").innerHTML = shown
    .map((item, i) => `<div role="option" id="pal-${i}" aria-selected="${i === at}" data-i="${i}"><span class="pal-main">${esc(item.label)}</span>${
      item.detail ? `<span class="pal-detail" dir="auto">${esc(item.detail)}</span>` : ""}${item.keys ? `<kbd>${esc(keyName(item.keys))}</kbd>` : ""}</div>`)
    .join("") || `<p>Nothing by that name, and no page mentions it.</p>`;
  $("palette-input").setAttribute("aria-activedescendant", shown.length ? `pal-${at}` : "");
  $(`pal-${at}`)?.scrollIntoView({ block: "nearest" });
}

async function look() {
  const q = $("palette-input").value.trim().toLowerCase();
  const mine = ++ticket;
  const usable = commands.filter((c) => !c.when || c.when());
  shown = q ? usable.filter((c) => q.split(/\s+/).every((w) => `${c.label} ${c.also || ""}`.toLowerCase().includes(w))) : usable;
  at = 0;
  if (q.length < 2) return draw();
  if (shown.length) draw();
  const found = await api(`/api/search?q=${encodeURIComponent(q)}`);
  if (mine !== ticket) return;
  shown = [
    ...shown,
    ...found.days.slice(0, found.pieces.length ? 6 : 12).map((d) => ({ label: d.date === todayDate() ? "Today" : longDate(d.date, true), detail: d.excerpt, go: ["today", d.date] })),
    ...found.figures.map((f) => ({ label: f.name, detail: "in your world", go: ["world", f.id] })),
    ...found.stars.map((s) => ({ label: "A note in World", detail: s.excerpt, go: ["world", s.id] })),
    ...found.pieces.map((p) => ({ label: p.title, detail: p.excerpt, go: ["book", p.piece_id] })),
  ];
  draw();
}

export function initPalette({ list, goTo }) {
  commands = list;
  const dialog = $("palette");
  const choose = (i) => {
    const item = shown[i];
    if (!item) return;
    dialog.close();
    attempt(async () => (item.go ? goTo(...item.go) : item.run()));
  };
  $("palette-input").addEventListener("input", () => attempt(look));
  $("palette-input").addEventListener("keydown", (e) => {
    if (e.isComposing) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      at = (at + (e.key === "ArrowDown" ? 1 : -1) + shown.length) % Math.max(1, shown.length);
      draw();
    } else if (e.key === "Enter") { e.preventDefault(); choose(at); }
  });
  $("palette-list").addEventListener("mousemove", (e) => {
    const i = Number(e.target.closest("[data-i]")?.dataset.i ?? at);
    if (i !== at) { at = i; draw(); }
  });
  $("palette-list").addEventListener("click", (e) => choose(Number(e.target.closest("[data-i]")?.dataset.i)));
  dialog.addEventListener("mousedown", (e) => { if (e.target === dialog) dialog.close(); });
}

export function openPalette() {
  if ($("palette").open) return $("palette").close();
  $("palette-input").value = "";
  $("palette").showModal();
  attempt(look);
}
