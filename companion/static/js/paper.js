// A plain textarea that grows with its text and knows where every character sits.
// A hidden twin with identical type does the measuring, so the text itself is never touched. The twin keeps each paragraph
// apart, so a key pressed on a long page only has one paragraph to measure again.
import { countWords } from "./util.js";

export class Paper {
  constructor(area) {
    this.area = area;
    this.twin = document.createElement("div");
    this.twin.className = `${area.className} paper-twin`;
    this.twin.setAttribute("aria-hidden", "true");
    this.parts = []; // one for each paragraph: its element, its text, and how many words it has
    this._words = 0;
    this._range = null;
    this._mark = null;
    area.parentElement.classList.add("paper-holder");
    area.after(this.twin);
    new ResizeObserver(() => this.fit()).observe(area.parentElement);
    document.fonts?.ready.then(() => this.fit());
  }

  fit() {
    this.follow();
    const height = `${Math.ceil(this.twin.getBoundingClientRect().height)}px`;
    if (this.area.style.height !== height) this.area.style.height = height;
  }

  /** Bring the twin up to date, leaving alone every paragraph that is the same. */
  follow() {
    const now = this.area.value.split("\n");
    const { parts } = this;
    let first = 0;
    while (first < now.length && first < parts.length && parts[first].text === now[first]) first++;
    let last = 0; // counted from the end
    while (last < now.length - first && last < parts.length - first && parts.at(-1 - last).text === now.at(-1 - last)) last++;
    const fresh = now.slice(first, now.length - last);
    const old = parts.slice(first, parts.length - last);
    if (!fresh.length && !old.length) return;
    const next = parts[parts.length - last]?.el ?? null;
    let delta = 0;
    for (const p of old) delta -= p.words;
    const made = fresh.map((text, i) => {
      const el = old[i]?.el ?? this.twin.insertBefore(document.createElement("div"), next);
      if (!el.firstChild) el.append("");
      el.firstChild.data = `${text}\n`;
      const words = countWords(text);
      delta += words;
      return { el, text, words };
    });
    old.slice(fresh.length).forEach((p) => p.el.remove());
    parts.splice(first, old.length, ...made);
    this._words += delta;
  }

  /** How many words there are, without reading the whole page again. */
  get words() { return this._words; }

  /** The paragraph a place in the text belongs to, and how far into it that is. */
  within(index) {
    let left = index;
    for (const p of this.parts) {
      if (left <= p.text.length) return [p, left];
      left -= p.text.length + 1;
    }
    const p = this.parts.at(-1);
    return [p, p.text.length];
  }

  /** Where the character at `index` is on screen. */
  rectAt(index) {
    const [part, at] = this.within(index);
    const range = (this._range ??= document.createRange());
    range.setStart(part.el.firstChild, at);
    range.setEnd(part.el.firstChild, at + 1);
    const box = range.getClientRects()[0] || part.el.getBoundingClientRect();
    const shift = this.area.getBoundingClientRect().top - this.twin.getBoundingClientRect().top;
    return { top: box.top + shift, bottom: box.bottom + shift, left: box.left, right: box.right };
  }

  /** Top of the caret on screen. Uses a Range without mutating DOM when possible; falls back
      to a reused empty marker where browsers disagree about a final line break. */
  caretTop(index = this.area.selectionEnd) {
    const [part, at] = this.within(index);
    const text = part.el.firstChild;
    if (at < part.text.length) {
      const range = (this._range ??= document.createRange());
      range.setStart(text, at);
      range.setEnd(text, at + 1);
      const box = range.getClientRects()[0];
      if (box && box.height > 0) {
        return box.top - this.twin.getBoundingClientRect().top + this.area.getBoundingClientRect().top;
      }
    }
    const mark = (this._mark ??= document.createElement("span"));
    text.data = part.text.slice(0, at);
    part.el.append(mark, `${part.text.slice(at)}\n`);
    const top = mark.getBoundingClientRect().top - this.twin.getBoundingClientRect().top;
    text.data = `${part.text}\n`;
    part.el.replaceChildren(text);
    return top + this.area.getBoundingClientRect().top;
  }

  get selection() {
    const { selectionStart: a, selectionEnd: b, value } = this.area;
    return { start: a, end: b, text: value.slice(a, b) };
  }
}
