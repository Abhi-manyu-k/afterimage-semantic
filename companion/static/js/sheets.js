// Every kind of page, drawn as itself: plain pages, letters, postcards, emails, notes, playlists.
// Every size is in em, so the same sheet is a page to write on, something to read, or a small thing in a pile.
import { picture } from "./sky.js";
import { esc } from "./util.js";

export const FORMS = { prose: "Page", letter: "Letter", postcard: "Postcard", email: "Email", note: "Note", playlist: "Playlist" };
export const A_FORM = { prose: "a page", letter: "a letter", postcard: "a postcard", email: "an email", note: "a note", playlist: "a playlist" };

const TILT = (id) => { let h = 7; for (const c of id) h = (h * 31 + c.charCodeAt(0)) >>> 0; return h; };
export const firstWords = (p, most = 64) => {
  const said = (p.title || p.subject || p.body?.replace(/^\s*\S+(\s\S+){0,2}[,:!]\s*\n(?=[\s\S]*\S)/, "") || p.tracks?.[0]?.title || "").replace(/\s+/g, " ").trim();
  return said.length > most ? `${said.slice(0, most).replace(/\s\S*$/, "")}…` : said;
};

/** As much of the text as a small sheet has room for. A pile would be slow if every card carried its whole page. */
export const glimpse = (p) => (p.body || "").slice(0, 800);

const body = (p, mode, hint) => (mode === "edit"
  ? `<div><textarea class="sheet-body" data-field="body" rows="1" placeholder="${esc(hint)}" aria-label="The ${esc(p.form)}" spellcheck="false" autocomplete="off" dir="auto"></textarea></div>`
  : `<div class="sheet-body" dir="auto">${((text) => (p.form === "note" ? lines(text) : esc(text)))(mode === "mini" ? glimpse(p) : p.body)}</div>`);
const line = (p, mode, field, hint, cls = "") => (mode === "edit"
  ? `<input class="${cls}" data-field="${field}" placeholder="${esc(hint)}" aria-label="${esc(hint)}" dir="auto" autocomplete="off" spellcheck="false" />`
  : p[field] ? `<p class="${cls}" dir="auto">${esc(p[field])}</p>` : "");

/** In a note, "- milk" is an item and "x milk" is one that's done. Shown as circles, kept as typed. */
function lines(text) {
  return text.split("\n").map((l) => {
    const item = l.match(/^\s*(?:[-•*]\s*(\[[ xX]?\])?|\[([ xX]?)\])\s+(.*)$/) || (/^x\s+\S/i.test(l) && [l, "[x]", "x", l.slice(2)]);
    if (!item) return `<span class="note-line">${esc(l) || "&nbsp;"}</span>`;
    const done = /x/i.test(`${item[1] || ""}${item[2] || ""}`);
    return `<span class="note-line item${done ? " done" : ""}">${esc(item[3])}</span>`;
  }).join("");
}

const postmark = (p) => `<svg class="postmark" viewBox="0 0 120 120" aria-hidden="true"><defs><path id="pm-${p.id}" d="M60 60m-40 0a40 40 0 1 1 80 0a40 40 0 1 1-80 0"/></defs>
  <g fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="60" cy="60" r="52"/><circle cx="60" cy="60" r="31"/></g>
  <text fill="currentColor"><textPath href="#pm-${p.id}" startOffset="25%" text-anchor="middle">${esc((p.place || "").toUpperCase().slice(0, 22))}</textPath></text>
  <text x="60" y="63" text-anchor="middle" fill="currentColor" class="pm-when">${esc((p.when || "").slice(0, 14))}</text>
  <path d="M112 44c14-7 20 7 34 0s20 7 34 0M114 60c14-7 20 7 34 0s20 7 34 0M112 76c14-7 20 7 34 0s20 7 34 0" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>`;

export function trackRow(t = {}, n = 1, edit = false) {
  const gone = t.status === "missing_gap";
  if (!edit) return `<li class="${gone ? "gone" : ""}"><b>${n}</b><span><i dir="auto">${esc(t.title)}</i><em dir="auto">${esc(t.artist)}</em>${t.annotation ? `<small dir="auto">${esc(t.annotation)}</small>` : ""}</span></li>`;
  const field = (name, hint, value) => `<input data-track="${name}" value="${esc(value)}" placeholder="${hint}" aria-label="${hint}, track ${n}" dir="auto" autocomplete="off" spellcheck="false" />`;
  return `<li data-status="${esc(t.status || "present")}"><b>${n}</b><span>${field("title", "Song", t.title)}${field("artist", "Who by", t.artist)}${field("annotation", "Why this one? They may never say.", t.annotation)}</span><button type="button" class="track-out" aria-label="Take out track ${n}">×</button></li>`;
}

const INSIDE = {
  letter: (p, mode, to) => `${mode === "edit" ? "" : `<p class="sheet-where" dir="auto">${esc([p.place, p.when].filter(Boolean).join(", "))}</p>`}${body(p, mode, to ? `Dear ${to},` : "Dear…")}`,
  postcard: (p, mode, to) => `<div class="card-said">${body(p, mode, "There isn't much room.")}</div><div class="card-to"><canvas class="stamp" width="150" height="186"></canvas>${postmark(p)}<p dir="auto">${esc(to)}</p><hr /><hr /></div>`,
  email: (p, mode, to) => `<header><p><span>From</span><b dir="auto">${esc(p.from)}</b></p><p><span>To</span><b dir="auto">${esc(to)}</b></p><div class="subject"><span>Subject</span>${mode === "edit" ? line(p, mode, "subject", "(no subject)") : `<b dir="auto">${esc(p.subject) || "(no subject)"}</b>`}</div></header>${body(p, mode, "Hey,")}`,
  note: (p, mode) => `<p class="note-when">${esc([p.when, p.place].filter(Boolean).join(" · ")) || "&nbsp;"}</p>${line(p, mode, "title", "Title", "note-title")}${body(p, mode, "- a thing\n- another\nx one that's done")}`,
  playlist: (p, mode, to) => `<header><canvas class="cover" width="300" height="300"></canvas><div>${line(p, mode, "title", "Name this playlist", "list-title")}<p dir="auto">${esc([p.from && `by ${p.from}`, to && `for ${to}`].filter(Boolean).join(", "))}</p></div></header>
    <ol>${(p.tracks || []).map((t, i) => trackRow(t, i + 1, mode === "edit")).join("")}</ol>${mode === "edit" ? `<button type="button" class="track-add">Add a song</button>` : ""}${mode === "edit" || p.body ? body(p, mode, "Something to go with it, or nothing.") : ""}`,
  prose: (p, mode) => `${line(p, mode, "title", "A title, or nothing", "note-title")}${body(p, mode, "Start anywhere.")}`,
};

/** mode: "edit", "read" or "mini". */
export function sheet(p, mode, people) {
  const el = document.createElement("div");
  const at = p.form === "prose" ? -1 : people.findIndex((x) => x.name === p.from);
  const other = p.to || (!["note", "prose"].includes(p.form) && people.length === 2 ? people[at === 0 ? 1 : 0].name : "");
  el.className = `sheet ${p.form} ${mode} ${at === 1 ? "other" : at === 0 ? "one" : "someone"} hand-${people[at]?.hand || (["letter", "postcard"].includes(p.form) ? "pen" : "print")}${p.arrived === "unsent_draft" ? " unsent" : ""}`;
  el.dataset.id = p.id;
  el.style.setProperty("--turn", `${((TILT(p.id) % 100) / 100 - 0.5) * 5}deg`);
  el.innerHTML = (INSIDE[p.form] || INSIDE.prose)(p, mode, other);
  const art = el.querySelector("canvas");
  if (art) picture(art, p.form === "postcard" && p.place ? p.place.toLowerCase() : p.id);
  return el;
}

/** The faint grain of paper, made once. */
export function grain() {
  const c = Object.assign(document.createElement("canvas"), { width: 160, height: 160 });
  const x = c.getContext("2d");
  const dots = x.createImageData(160, 160);
  const d = dots.data;
  for (let i = 0; i < d.length; i += 4) {
    d[i] = 70;
    d[i + 1] = 55;
    d[i + 2] = 40;
    d[i + 3] = Math.random() < 0.5 ? Math.random() * 13 : 0;
  }
  x.putImageData(dots, 0, 0);
  x.strokeStyle = "rgba(90,70,50,0.05)";
  for (let i = 0; i < 26; i++) { x.beginPath(); const a = Math.random() * 160, b = Math.random() * 160; x.moveTo(a, b); x.quadraticCurveTo(a + 8, b + Math.random() * 10 - 5, a + 14, b + Math.random() * 8 - 4); x.stroke(); }
  return `url(${c.toDataURL()})`;
}

/** Light through a stone lattice, to fall across the corner of a letter. Also made once. */
export function lattice() {
  const c = Object.assign(document.createElement("canvas"), { width: 144, height: 249 });
  const x = c.getContext("2d");
  x.scale(3, 3);
  x.fillStyle = "#594a5e";
  x.fillRect(0, 0, 48, 83.14);
  x.globalCompositeOperation = "destination-out";
  const hole = (cx, cy, r, sides, turn) => { x.beginPath(); for (let i = 0; i < sides; i++) x.lineTo(cx + r * Math.cos(turn + (i * 2 * Math.PI) / sides), cy + r * Math.sin(turn + (i * 2 * Math.PI) / sides)); x.fill(); };
  // Six-sided openings in a honeycomb, each with a star of stone left standing in it.
  for (const [cx, cy] of [[24, 27.7], [0, 69.3], [48, 69.3], [0, -13.85], [48, -13.85]]) {
    hole(cx, cy, 24.4, 6, Math.PI / 6);
    x.globalCompositeOperation = "source-over";
    hole(cx, cy, 9, 6, 0); hole(cx, cy, 13, 3, Math.PI / 2); hole(cx, cy, 13, 3, -Math.PI / 2);
    x.globalCompositeOperation = "destination-out";
    hole(cx, cy, 5.4, 6, Math.PI / 6);
  }
  return `url(${c.toDataURL()})`;
}
