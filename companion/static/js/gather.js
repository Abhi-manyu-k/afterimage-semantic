// Bringing in what is already written. The originals are only ever read.
import { $, api, attempt, esc, send, showToast, words } from "./util.js";

const SHOWN = 300;
let brought = () => {};
let source = null; // { source, vault, name }
let notes = [];
let chosen = new Set();
let ticket = 0;

const TEXT_FILE = /\.(md|markdown|txt|text)$/i;

function say(html, className = "gather-say") { $("gather-body").innerHTML = `<div class="${className}">${html}</div>`; $("gather-foot").classList.add("hidden"); }

function count() {
  const n = source?.source === "paste" ? ($("gather-paste")?.value.trim() ? 1 : 0) : chosen.size;
  $("gather-bring").disabled = !n;
  $("gather-bring").textContent = source?.source === "paste" ? "Bring it in" : n ? `Bring in ${n.toLocaleString()} ${n === 1 ? "note" : "notes"}` : "Choose some notes";
}

const found = () => {
  const q = $("gather-search").value.trim().toLowerCase();
  const folder = $("gather-folder").value;
  return notes.filter((n) => (!folder || n.folder === folder || n.folder.startsWith(`${folder}/`)) && (!q || `${n.title} ${n.excerpt}`.toLowerCase().includes(q)));
};

function draw() {
  const some = found();
  $("gather-list").innerHTML = some.slice(0, SHOWN).map((n) => `
    <label class="gather-note${n.here ? " here" : ""}">
      <input type="checkbox" value="${esc(n.ref)}" ${chosen.has(n.ref) ? "checked" : ""} />
      <span><b dir="auto">${esc(n.title || "Untitled")}</b><em dir="auto">${esc(n.excerpt)}</em></span>
      <small>${n.here ? "already a star" : words(n.words)}</small>
    </label>`).join("") + (some.length > SHOWN ? `<p>And ${(some.length - SHOWN).toLocaleString()} more. Search or pick a folder to narrow them down.</p>` : "") || "<p>Nothing matches.</p>";
  const open = some.filter((n) => !n.here);
  $("gather-all").textContent = open.length && open.every((n) => chosen.has(n.ref)) ? "Choose none" : `Choose all ${open.length.toLocaleString()}`;
  $("gather-all").disabled = !open.length;
  count();
}

function list(got) {
  notes = got;
  chosen = new Set();
  if (!notes.length) return say("<h3>Nothing to bring in here yet.</h3><p>There are no notes with words in them.</p>");
  const folders = [...new Set(notes.map((n) => n.folder).filter(Boolean))].sort((a, b) => a.localeCompare(b));
  $("gather-body").innerHTML = `
    <div class="gather-tools">
      <input id="gather-search" type="search" placeholder="Search ${notes.length.toLocaleString()} notes" aria-label="Search these notes" />
      <select id="gather-folder" aria-label="Folder" class="${folders.length ? "" : "hidden"}"><option value="">Every folder</option>${folders.map((f) => `<option>${esc(f)}</option>`).join("")}</select>
      <button id="gather-all" type="button" class="button"></button>
    </div>
    <div id="gather-list"></div>`;
  $("gather-search").oninput = draw;
  $("gather-folder").onchange = draw;
  $("gather-all").onclick = () => {
    const open = found().filter((n) => !n.here);
    const none = open.every((n) => chosen.has(n.ref));
    open.forEach((n) => (none ? chosen.delete(n.ref) : chosen.add(n.ref)));
    draw();
  };
  $("gather-list").onchange = (e) => { if (e.target.checked) chosen.add(e.target.value); else chosen.delete(e.target.value); draw(); };
  $("gather-foot").classList.remove("hidden");
  draw();
}

function paste() {
  $("gather-body").innerHTML = `<textarea id="gather-paste" dir="auto" placeholder="Paste anything: one line, or a hundred. Put --- on a line of its own between separate thoughts." aria-label="Paste your writing"></textarea>`;
  $("gather-paste").oninput = count;
  $("gather-foot").classList.remove("hidden");
  $("gather-paste").focus();
  count();
}

function files() {
  say(`<h3>Drop files or a whole folder here.</h3><p>Text and Markdown files. An Obsidian vault is just a folder, so it works too.</p>
    <div class="gather-pick"><button type="button" class="button primary" id="gather-files">Choose files…</button></div><input type="file" id="gather-input" multiple accept=".md,.markdown,.txt,.text,text/plain,text/markdown" hidden />`, "gather-say gather-drop");
  $("gather-files").onclick = () => $("gather-input").click();
  $("gather-input").onchange = (e) => take([...e.target.files].map((file) => ({ file, folder: "" })));
}

async function take(items) {
  const read = await Promise.all(items.filter(({ file }) => TEXT_FILE.test(file.name) && file.size < 1e6).slice(0, 6000).map(async ({ file, folder }, i) => {
    const body = await file.text();
    const flat = body.replace(/^---\n[\s\S]*?\n---\n/, "").replace(/^\s*(#{1,6}\s+|>\s?|[-*+]\s+|-{3,}\s*$)/gm, "").replace(/\s+/g, " ").trim();
    return { ref: `${folder}/${file.name}#${i}`, title: file.name.replace(TEXT_FILE, ""), folder, body, excerpt: flat.slice(0, 200), words: flat ? flat.split(" ").length : 0, modified: file.lastModified };
  }));
  pick({ source: "file", name: "Files" }, false);
  list(read.filter((n) => n.words).sort((a, b) => b.modified - a.modified));
}

/** Walk whatever was dropped, folders included. */
async function dropped(transfer) {
  const out = [];
  const walk = async (entry, folder) => {
    if (entry.name.startsWith(".")) return;
    if (entry.isFile) out.push({ folder, file: await new Promise((ok, no) => entry.file(ok, no)) });
    else {
      const reader = entry.createReader();
      for (;;) {
        const some = await new Promise((ok, no) => reader.readEntries(ok, no));
        if (!some.length) break;
        for (const inner of some) await walk(inner, folder ? `${folder}/${entry.name}` : entry.name);
      }
    }
  };
  for (const entry of [...transfer.items].map((i) => i.webkitGetAsEntry?.()).filter(Boolean)) await walk(entry, "");
  return out;
}

function pick(next, load = true) {
  source = next;
  $("gather").classList.remove("choosing");
  document.querySelectorAll("#gather-sources button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.name === next.name)));
  if (!load) return;
  if (next.source === "paste") return paste();
  if (next.source === "file") return files();
  const mine = ++ticket;
  say(next.source === "notes"
    ? "<h3>Reading Notes…</h3><p>Your Mac may ask whether Afterimage can control Notes. It only reads, and nothing is kept until you choose it.</p>"
    : `<h3>Reading ${esc(next.vaultName)}…</h3>`);
  api("/api/gather/list", { method: "POST", body: JSON.stringify({ source: next.source, vault: next.vault || "" }) })
    .then((got) => { if (mine === ticket) list(got.notes); })
    .catch((err) => { if (mine === ticket) say(`<h3>That didn't open.</h3><p>${esc(err.message)}</p>`); });
}

async function bring() {
  const cut = $("gather-split").checked;
  const body = { source: source.source, vault: source.vault || "", split: cut };
  if (source.source === "paste") body.items = [{ title: "", body: $("gather-paste").value }];
  else if (source.source === "file") body.items = notes.filter((n) => chosen.has(n.ref)).map(({ title, body: text }) => ({ title, body: text }));
  else body.refs = [...chosen];
  $("gather-bring").disabled = true;
  const got = await attempt(() => send("POST", "/api/gather/bring", body));
  if (!got) return count();
  $("gather").close();
  showToast(got.added ? `${got.added.toLocaleString()} new ${got.added === 1 ? "star" : "stars"}${got.already ? `, ${got.already} already here` : ""}` : "Those were all here already.");
  if (got.added) brought(got.ids);
}

export async function openGather() {
  const found = await attempt(() => api("/api/gather/sources"));
  if (!found) return;
  const options = [
    ...found.obsidian.map((v) => ({ source: "obsidian", vault: v.id, vaultName: v.name, name: `Obsidian: ${v.name}` })),
    ...(found.notes ? [{ source: "notes", name: "Apple Notes" }] : []),
    { source: "file", name: "Files or a folder" },
    { source: "paste", name: "Paste" },
  ];
  $("gather-sources").replaceChildren(...options.map((o) => {
    const b = Object.assign(document.createElement("button"), { type: "button", textContent: o.name, onclick: () => pick(o) });
    b.dataset.name = o.name;
    return b;
  }));
  if (!$("gather").open) $("gather").showModal();
  source = null;
  $("gather").classList.add("choosing");
  document.querySelectorAll("#gather-sources button").forEach((b) => b.setAttribute("aria-pressed", "false"));
  say("<h3>Where do you keep them?</h3><p>Half-sentences count. So do the ones you're embarrassed by. Your originals stay exactly where they are.</p>");
}

export function initGather({ onBrought }) {
  brought = onBrought;
  $("gather-bring").onclick = bring;
  $("gather-close").onclick = () => $("gather").close();
  const dialog = $("gather");
  dialog.addEventListener("mousedown", (e) => { if (e.target === dialog) dialog.close(); });
  dialog.addEventListener("dragover", (e) => { e.preventDefault(); dialog.classList.add("over"); });
  dialog.addEventListener("dragleave", () => dialog.classList.remove("over"));
  dialog.addEventListener("drop", (e) => {
    e.preventDefault();
    dialog.classList.remove("over");
    attempt(async () => {
      const items = await dropped(e.dataTransfer);
      if (items.some(({ file }) => TEXT_FILE.test(file.name))) await take(items);
      else showToast("Only text and Markdown files can come in for now.");
    });
  });
}
