// One line left for the next time. It waits above the page, and above the piece it was left on, however long that takes.
import { api, askText, attempt, send, showToast, todayDate } from "./util.js";

export const readNote = () => api("/api/note").catch(() => ({ left: { line: "", piece: "" }, waiting: null }));

/** What was left on this piece, if anything was, to be read on opening it. */
export function noteOn(note, piece) {
  if (note?.waiting?.piece === piece) return `${note.waiting.label.split(",")[0]}: ${note.waiting.line}`;
  return note?.left.line && note.left.piece === piece ? `For next time: ${note.left.line}` : "";
}

export const keepNote = (line, piece = "") => send("PUT", `/api/days/${todayDate()}`, { note: line, note_piece: piece });

/** Leave it, or change the one left earlier today. `piece` is what it is about, when it is about one. */
export async function leaveNote(piece = "") {
  const { left } = await readNote();
  const line = await askText("A note for tomorrow", { value: left.line, action: "Leave it", hint: "One line, to pick the thread up again. It will be waiting above your page." });
  if (line === null || line === left.line) return undefined;
  const kept = await attempt(() => keepNote(line, piece || left.piece));
  if (kept) showToast(kept.note ? "It will be here when you come back." : "Taken back.");
  return kept;
}
