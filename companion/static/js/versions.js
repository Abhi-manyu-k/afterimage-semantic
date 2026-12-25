// What was cut from a page, and how the page read before. Everything here was already kept; this is where it is looked for.
import { $, api, attempt, showToast, words } from "./util.js";

const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const KIND = { manual_checkpoint: "you saved this one", import: "as it was brought in", restore: "you went back to this one", accepted_edit: "after an edit" };
const day = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();

/** "9:14", "yesterday, 9:14", "3 March, 9:14" */
function when(stamp) {
  const at = new Date(stamp);
  const ago = Math.round((day(new Date()) - day(at)) / 86400000);
  const time = at.toLocaleTimeString(undefined, { timeStyle: "short" });
  if (ago < 1) return `Today, ${time}`;
  return `${ago === 1 ? "Yesterday" : at.toLocaleDateString(undefined, { day: "numeric", month: "long", ...(at.getFullYear() === new Date().getFullYear() ? {} : { year: "numeric" }) })}, ${time}`;
}

/** Put words where these are, as if they had been typed, so that ⌘Z takes them out again like anything else. */
function type(area, from, to, text) {
  area.focus({ preventScroll: true });
  area.setSelectionRange(from, to);
  if (document.execCommand(text ? "insertText" : "delete", false, text)) return;
  area.setRangeText(text, from, to, "end");
  area.dispatchEvent(new Event("input", { bubbles: true }));
}

let back = null; // where the cursor was
export function closeVersions() {
  if ($("revisions-drawer").classList.contains("hidden")) return false;
  $("revisions-drawer").classList.add("hidden");
  $("revisions-list").replaceChildren();
  back?.focus({ preventScroll: true });
  back = null;
  return true;
}

/** `path` is where they are kept, and `paper` the page, already saved, in what scrolls it. `piece` starts a page of its own with a
 *  passage, where there is such a thing. `restore` goes back to a version in another way than by writing it on the page. */
export async function showVersions({ path, paper, scroller, restore, piece }) {
  const { cut, snapshots } = await api(path);
  const { area } = paper;
  const see = (at) => scroller.scrollBy({ top: paper.rectAt(at).top - innerHeight * 0.36 });
  const putBack = (c) => attempt(async () => {
    closeVersions();
    type(area, c.at, c.at, c.put);
    const start = c.at + c.put.indexOf(c.text);
    area.setSelectionRange(start, start + c.text.length);
    see(start);
    showToast("Back where it was.", { label: "Undo", run: () => {
      if (area.value.slice(c.at, c.at + c.put.length) !== c.put) return; // it has been written on since
      type(area, c.at, c.at + c.put.length, "");
    } });
  });
  restore ??= (s) => {
    const before = area.value;
    type(area, 0, before.length, s.body);
    showToast("As it was then.", { label: "Undo", run: () => area.isConnected && type(area, 0, area.value.length, before) });
  };
  const button = (label, run) => el("button", { type: "button", className: "micro-btn", textContent: label, onclick: run });
  const cutRow = (c) => el("div", { className: "rev-row cut-row" },
    el("p", { className: "cut-text", dir: "auto", textContent: c.text }),
    el("div", { className: "rev-head" }, el("span", { textContent: `Still there ${when(c.when).replace(/^[TY]/, (x) => x.toLowerCase())}` }),
      el("span", { className: "rev-do" }, button("Put it back", () => putBack(c)), ...(piece ? [button("Make it a piece", () => { closeVersions(); piece(c.text); })] : []))));
  const oldRow = (s) => el("div", { className: "rev-row" },
    el("div", { className: "rev-head" }, el("span", { textContent: [when(s.created_at), words(s.words), KIND[s.kind]].filter(Boolean).join(" · ") }), button("Go back to this", () => attempt(async () => { closeVersions(); await restore(s); }))),
    el("div", { className: "rev-excerpt", dir: "auto", textContent: s.body }));
  const some = (list, row, first, label) => {
    const rows = list.slice(0, first).map(row);
    if (list.length > first) {
      const more = button(label(list.length - first), () => more.replaceWith(...list.slice(first).map(row)));
      more.classList.add("rev-more");
      rows.push(more);
    }
    return rows;
  };
  $("revisions-list").replaceChildren(
    ...(cut.length ? some(cut, cutRow, 12, (n) => `Show ${n} more`) : [el("p", { className: "rev-none", textContent: "Nothing yet. Cut whatever you like: a line you take out waits here, in case it belongs somewhere after all." })]),
    ...(snapshots.length ? [el("h4", { textContent: "How the page read before" }), ...some(snapshots, oldRow, 6, (n) => `Show ${n} earlier`)] : []));
  if ($("revisions-drawer").classList.contains("hidden")) back = document.activeElement;
  $("revisions-drawer").classList.remove("hidden");
  $("revisions-list").scrollTop = 0;
  $("btn-close-revisions").focus();
}
