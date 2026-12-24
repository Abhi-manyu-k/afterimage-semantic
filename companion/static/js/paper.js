// A plain textarea that grows with its text and knows where every character sits.
// A hidden twin with identical type does the measuring, so the text itself is never touched.

export class Paper {
  constructor(area) {
    this.area = area;
    this.twin = document.createElement("div");
    this.twin.className = `${area.className} paper-twin`;
    this.twin.setAttribute("aria-hidden", "true");
    this.text = document.createTextNode("");
    this.twin.append(this.text);
    area.parentElement.classList.add("paper-holder");
    area.after(this.twin);
    new ResizeObserver(() => this.fit()).observe(area.parentElement);
    document.fonts?.ready.then(() => this.fit());
  }

  fit() {
    this.text.data = `${this.area.value}\n`;
    const height = `${Math.ceil(this.twin.getBoundingClientRect().height)}px`;
    if (this.area.style.height !== height) this.area.style.height = height;
  }

  /** Where the character at `index` is on screen. */
  rectAt(index) {
    const range = document.createRange();
    const end = Math.min(index + 1, this.text.data.length);
    range.setStart(this.text, Math.max(0, end - 1));
    range.setEnd(this.text, end);
    const box = range.getClientRects()[0] || this.twin.getBoundingClientRect();
    const shift = this.area.getBoundingClientRect().top - this.twin.getBoundingClientRect().top;
    return { top: box.top + shift, bottom: box.bottom + shift, left: box.left, right: box.right };
  }

  /** Top of the caret on screen. Browsers disagree about the box of a final line break, so this
      stands an empty marker in the twin instead of asking for one. */
  caretTop(index = this.area.selectionEnd) {
    const all = this.text.data;
    const mark = document.createElement("span");
    this.text.data = all.slice(0, index);
    this.twin.append(mark, all.slice(index));
    const top = mark.getBoundingClientRect().top - this.twin.getBoundingClientRect().top;
    this.text.data = all;
    this.twin.replaceChildren(this.text);
    return top + this.area.getBoundingClientRect().top;
  }

  get selection() {
    const { selectionStart: a, selectionEnd: b, value } = this.area;
    return { start: a, end: b, text: value.slice(a, b) };
  }
}
