// The companion's voice: the same quiet conversation beside a daily page or a piece of the book.
import { api, attempt, esc, send, showToast } from "./util.js";

const ASKS = [
  ["question", "Ask me a question"],
  ["avoiding", "What am I avoiding?"],
  ["alive", "Where is it most alive?"],
  ["mirror", "What is this really about?"],
];

/** What went wrong, in words that say what to do about it. */
const TROUBLE = {
  memory: "There isn't enough free memory for your companion right now. Close a big app or two (a browser is often the biggest), then try again.",
  slow: "It read for a long time without getting to a word. That nearly always means the Mac is short of memory. Closing a big app or two helps.",
  no_server: "The app your companion lives in isn't answering.",
  no_model: "The model app is open, but your companion isn't in it any more. Choose one in Settings.",
  failed: "Something went wrong inside the model app. Try again. If it keeps happening, copy the details and send them to whoever is helping you.",
  interrupted: "It stopped partway through.",
  empty: "Nothing came back this time. Try again, or put it another way.",
  replaced: "This one was left, because you asked something else.",
};

/** How long it has been, said plainly. The words stay put; only the number changes. */
export function waitingFor({ waiting, seconds = 0 }) {
  if (waiting === "reading") return seconds < 45 ? `Reading… ${seconds} s` : `Still reading… ${seconds} s. It's slower when the Mac is short of memory.`;
  return seconds < 25 ? `Waking up… ${seconds} s` : `Still waking up… ${seconds} s. The first time after a break is the slow one.`;
}

/** Follow an answer that arrives in steps, one line of JSON each. */
export async function* steps(url, body, signal) {
  const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}), signal });
  if (!res.ok) {
    const said = await res.json().catch(() => null);
    throw new Error(typeof said?.detail === "string" ? said.detail : "");
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let held = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      held += decoder.decode(value, { stream: !done });
      const lines = held.split("\n");
      held = lines.pop();
      for (const line of lines) if (line.trim()) yield JSON.parse(line);
      if (done) return;
    }
  } finally { reader.cancel().catch(() => {}); }
}

/** One question at a time, wherever it was asked: the model can only read one thing. */
let speaking = null;
function speak(who) {
  if (speaking !== who) speaking?.stop();
  speaking = who;
  document.body.classList.toggle("asking", Boolean(who));
}
function silent(who) { if (speaking === who) speak(null); }

/** Ask for one finished thing. `box` shows what is being waited for, and what went wrong. Resolves to the answer, or null. */
export async function askFor(url, body, box, { again, settings } = {}) {
  const run = new AbortController();
  const me = { stop: () => run.abort() };
  speak(me);
  const said = document.createElement("span");
  const stop = Object.assign(document.createElement("button"), { type: "button", textContent: "Stop", onclick: me.stop });
  const line = document.createElement("p");
  line.className = "waiting-line";
  line.append(said, stop);
  said.textContent = waitingFor({ waiting: "reading" });
  box.replaceChildren(line);
  let trouble = "failed";
  try {
    for await (const step of steps(url, body, run.signal)) {
      if (step.waiting) said.textContent = waitingFor(step);
      if (step.error) trouble = step.error;
      if (step.done) { box.replaceChildren(); silent(me); return step; }
    }
  } catch (err) { trouble = run.signal.aborted ? "" : inWords(err); }
  silent(me);
  if (!line.isConnected) return null;
  box.replaceChildren(...(trouble ? [troubled(trouble, () => again?.(), settings)] : []));
  return null;
}

const inWords = (err) => (err instanceof TypeError ? "failed" : err.message || "failed");

let details = "";
/** A failure, with what can be done about it. `again` tries the same thing once more. */
function troubled(kind, again, settings) {
  const p = document.createElement("div");
  p.className = "said trouble";
  p.append(Object.assign(document.createElement("p"), { textContent: TROUBLE[kind] || kind || TROUBLE.failed }));
  const row = document.createElement("div");
  const add = (label, run) => row.append(Object.assign(document.createElement("button"), { type: "button", textContent: label, onclick: run }));
  if (settings) {
    if (kind !== "no_model") add("Try again", () => { p.remove(); again(); });
    if (["memory", "slow"].includes(kind) && known.small && known.lighter && known.model !== known.lighter.model) add("Use a lighter one", () => settings({ lighter: true }));
    if (["no_model", "no_server"].includes(kind)) add("Open Settings", () => settings());
    if (["memory", "slow", "failed", "no_server"].includes(kind)) {
      // Fetched now, so that the click itself can copy it.
      api("/api/companion/details").then((got) => (details = got.text)).catch(() => {});
      add("Copy the details", () => copy(details || `Afterimage: ${kind}`));
    }
  }
  if (row.children.length) p.append(row);
  return p;
}

export function copy(text) {
  const box = Object.assign(document.createElement("textarea"), { value: text });
  box.style.cssText = "position:fixed;opacity:0;pointer-events:none";
  document.body.append(box);
  box.select();
  const done = document.execCommand("copy");
  box.remove();
  showToast(done ? "Copied. None of your writing is in it." : "It couldn't be copied.");
}

export class Talk {
  /** `where()` gives the conversation's address; `before()` makes sure the page is saved first. */
  constructor(root, { where, before, settings, asks = ASKS, hint = "Say something about this page" }) {
    Object.assign(this, { root, where, before, settings });
    root.classList.add("talk");
    root.innerHTML = `
      <div class="talk-log" role="log" aria-live="polite"></div>
      <div class="talk-connect hidden">
        <p class="talk-lead">A reader for your pages, living on this Mac.</p>
        <p>It asks questions and quotes your own words back to you. It never writes for you, and your pages never leave this computer.</p>
        <button type="button" class="button primary">Find my local model</button>
      </div>
      <div class="talk-state hidden" role="status"></div>
      <div class="talk-ask">
        <div class="talk-chips">${asks.map(([key, label]) => `<button type="button" data-ask="${key}">${label}</button>`).join("")}<button type="button" data-look>Look something up</button></div>
        <form><textarea rows="1" placeholder="${hint}" aria-label="Message to your companion" dir="auto"></textarea>
          <button type="submit" class="talk-send" aria-label="Send"><svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path class="send" d="M8 13V3M3.8 7.2 8 3l4.2 4.2"/><rect class="stop" x="4" y="4" width="8" height="8" rx="1.6" fill="currentColor" stroke="none"/></svg></button>
        </form>
        <button type="button" class="talk-forget">Clear this conversation</button>
      </div>`;
    const q = (s) => root.querySelector(s);
    this.log = q(".talk-log");
    this.input = q("form textarea");
    q(".talk-connect button").onclick = () => settings();
    root.querySelectorAll("[data-ask]").forEach((b) => (b.onclick = () => this.ask({ ask: b.dataset.ask, shown: b.textContent })));
    q("[data-look]").onclick = () => this.offerLookup("");
    this.send = q(".talk-send");
    this.state = q(".talk-state");
    q(".talk-ask form").onsubmit = (e) => { e.preventDefault(); if (this.running && !this.input.value.trim()) this.stop(); else this.submit(); };
    this.input.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); this.submit(); } };
    this.input.oninput = () => { this.grow(); typing(); };
    q(".talk-forget").onclick = () => attempt(async () => {
      this.stop();
      await api(this.where(), { method: "DELETE" });
      this.show([]);
    });
    this.show([]);
  }

  setConnected(on) {
    this.root.querySelector(".talk-connect").classList.toggle("hidden", on);
    this.root.querySelector(".talk-ask").classList.toggle("hidden", !on);
  }

  /** What the companion is doing, when it isn't already saying so under a question. */
  setState(model) {
    const { state, seconds, why } = model.waking || {};
    const waking = model.enabled && ["starting", "loading"].includes(state) && !this.running;
    const failed = model.enabled && state === "failed" && !this.running && !this.log.querySelector(".trouble:last-child");
    this.state.classList.toggle("hidden", !waking && !failed);
    if (waking) {
      const text = `${waitingFor({ waiting: state, seconds })}${seconds < 25 ? ". You can ask now, and it will answer as soon as it's up." : ""}`;
      if (this.state.dataset.kind !== "waking") { this.state.dataset.kind = "waking"; this.state.replaceChildren(document.createElement("p")); }
      if (this.state.firstChild.textContent !== text) this.state.firstChild.textContent = text;
    } else if (failed) {
      if (this.state.dataset.kind !== `failed ${why}`) { this.state.dataset.kind = `failed ${why}`; this.state.replaceChildren(troubled(why, () => wakeModel(), this.settings)); }
    } else { this.state.dataset.kind = ""; this.state.replaceChildren(); }
  }

  busy(on) {
    this.root.classList.toggle("busy", on);
    this.send.setAttribute("aria-label", on ? "Stop" : "Send");
    this.setState(known);
  }

  grow() {
    this.input.style.height = "auto";
    this.input.style.height = `${Math.min(this.input.scrollHeight, 140)}px`;
  }

  show(messages) {
    this.stop();
    this.shown = messages.length;
    this.log.innerHTML = messages.map((m) => `<p class="said ${m.role === "user" ? "you" : "it"}" dir="auto">${esc(m.content)}</p>`).join("");
    this.root.classList.toggle("empty", !messages.length);
    this.log.scrollTop = this.log.scrollHeight;
  }

  add(kind, text = "") {
    const p = document.createElement("p");
    p.className = `said ${kind}`;
    p.dir = "auto";
    p.textContent = text;
    this.log.append(p);
    this.root.classList.remove("empty");
    this.log.scrollTop = this.log.scrollHeight;
    return p;
  }

  submit() {
    const text = this.input.value.trim();
    if (!text) return;
    this.input.value = "";
    this.grow();
    const look = document.body.dataset.lookups !== "off" && text.match(/^look\s*up:?\s+([^?]{2,80})$/i);
    if (look && look[1].split(/\s+/).length <= 7) this.offerLookup(look[1]);
    else this.ask({ text });
  }

  /** Words that could be looked up. Nothing is sent until the writer presses the button, and then only what the box says. */
  offerLookup(words) {
    if (document.body.dataset.lookups === "off") return;
    this.log.querySelector(".look.open")?.remove();
    const box = document.createElement("form");
    box.className = "look open";
    box.innerHTML = `<label>Look this up on Wikipedia?<input type="text" maxlength="80" dir="auto" autocomplete="off" spellcheck="false" /></label><div><button type="submit">Look it up</button><button type="button">No</button></div><small>Only these words leave your Mac.</small>`;
    const input = box.querySelector("input");
    input.value = words;
    box.querySelector('[type="button"]').onclick = () => { box.remove(); this.root.classList.toggle("empty", !this.log.children.length); };
    box.onsubmit = (e) => { e.preventDefault(); if (input.value.trim()) this.lookUp(box, input.value.trim()); };
    this.log.append(box);
    this.root.classList.remove("empty");
    this.log.scrollTop = this.log.scrollHeight;
    if (!words) input.focus();
  }

  async lookUp(box, words) {
    box.querySelectorAll("input, button").forEach((x) => (x.disabled = true));
    const got = await attempt(() => send("POST", "/api/lookup", { words }));
    if (!box.isConnected) return;
    if (!got) { box.querySelectorAll("input, button").forEach((x) => (x.disabled = false)); return; }
    const card = document.createElement("div");
    card.className = "look";
    card.dir = "auto";
    card.innerHTML = got.title
      ? `<b>${esc(got.title)}</b><p>${esc(got.text)}</p><a href="${esc(got.url)}" target="_blank" rel="noreferrer">Read it on Wikipedia</a>`
      : `<p>Wikipedia has nothing for “${esc(got.words)}”.</p>`;
    box.replaceWith(card);
    if (!got.title) return;
    await this.ask({ shown: `I looked up “${got.words}”.`, text: `I looked up “${got.words}”. Wikipedia's article “${got.title}” begins like this: “${got.text}” Going only by that and by my page, tell me in one or two sentences what it changes about what I wrote. If it doesn't help, say so.` });
    card.scrollIntoView({ block: "nearest" });
  }

  stop() {
    this.ahead?.abort();
    this.running?.abort();
    this.running = null;
  }

  /** The model reads the page while the writer thinks of what to say, so that the answer starts sooner. `woken` is the model
   *  on its way. Asking something, turning to another page or closing the companion ends it. Nobody asked for this, so
   *  nobody has to hear about it when it goes wrong. */
  async readAhead(woken) {
    this.ahead?.abort();
    const { signal } = (this.ahead = new AbortController());
    try {
      await woken;
      await this.before();
      if (signal.aborted || this.running || !known.enabled || known.waking?.state === "failed") return;
      for await (const step of steps(this.where(), { ahead: true }, signal)) if (step.error) return;
    } catch { /* see above */ }
  }

  /** Follow the answer down, unless the writer has scrolled up to read something. */
  follow() { if (this.log.scrollHeight - this.log.scrollTop - this.log.clientHeight < 90) this.log.scrollTop = this.log.scrollHeight; }

  async ask({ ask, text = "", shown = "" }, again = false) {
    this.stop();
    speak(this);
    const run = (this.running = new AbortController());
    if (!again) this.add("you", shown || text);
    const reply = this.add("it waiting");
    reply.setAttribute("aria-live", "off");
    reply.textContent = waitingFor({ waiting: ["starting", "loading"].includes(known.waking?.state) ? known.waking.state : "reading", seconds: known.waking?.seconds || 0 });
    this.log.scrollTop = this.log.scrollHeight;
    this.busy(true);
    let answer = "", trouble = "", wanted = "", drawn = 0;
    const draw = () => { drawn = performance.now(); reply.textContent = answer; this.follow(); };
    try {
      await this.before();
      for await (const step of steps(this.where(), { ask, text, shown }, run.signal)) {
        if (step.error) trouble = step.error;
        if (step.lookup) wanted = step.lookup;
        if (step.waiting && !answer) reply.textContent = waitingFor(step);
        if (step.text) {
          if (!answer) { reply.classList.remove("waiting"); reply.removeAttribute("aria-live"); }
          answer += step.text;
          if (performance.now() - drawn > 90) draw();
        }
      }
    } catch (err) {
      if (!run.signal.aborted) trouble ||= answer ? "interrupted" : inWords(err);
    }
    if (answer) draw(); else reply.remove();
    const left = run.signal.aborted;
    if (this.running === run || left) { if (this.running === run) this.running = null; if (!this.running) { this.busy(false); silent(this); } }
    if (left) { this.root.classList.toggle("empty", !this.log.children.length); return; }
    if (trouble === "not_connected") this.setConnected(false);
    else if (trouble && !wanted) {
      this.log.append(troubled(trouble, () => this.ask({ ask, text, shown }, true), this.settings));
      this.log.scrollTop = this.log.scrollHeight;
    } else if (answer) this.answered?.(ask, answer, reply);
    if (wanted) this.offerLookup(wanted);
    refreshModel().catch(() => {});
  }
}

/** Keep every open conversation in step with the one model connection. */
export const talks = [];
let known = {};
let watching = 0;
let woke = 0;

const isWaking = () => known.enabled && ["starting", "loading"].includes(known.waking?.state);

function setModel(model) {
  known = model;
  if (isWaking()) woke = Date.now() - (model.waking.seconds || 0) * 1000;
  talks.forEach((t) => { t.setConnected(model.enabled); t.setState(model); });
  const state = !model.enabled ? "off" : isWaking() ? "waking" : model.waking?.state === "failed" ? "failed" : model.ready ? "ready" : "away";
  if (document.body.dataset.model !== state) document.body.dataset.model = state;
  if (isWaking() && !watching && !document.hidden) watching = setTimeout(watch, 1000);
  return model;
}

/** While it wakes, the seconds are counted here and the truth is fetched every third one. A missed check is only a missed
 *  check: this never stops until it hears how things ended. */
let beat = 0;
async function watch() {
  watching = 0;
  if (!isWaking() || document.hidden) return;
  if (++beat % 3) known.waking.seconds = Math.round((Date.now() - woke) / 1000);
  else await refreshModel().catch(() => {});
  talks.forEach((t) => t.setState(known));
  if (isWaking() && !watching && !document.hidden) watching = setTimeout(watch, 1000);
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    if (watching) { clearTimeout(watching); watching = 0; }
  } else if (isWaking() && !watching) watching = setTimeout(watch, 1000);
});

async function tellModel(path, opts = {}) {
  const run = new AbortController();
  const late = setTimeout(() => run.abort(), 8000);
  try { return setModel((await api(path, { ...opts, signal: run.signal })).model); } finally { clearTimeout(late); }
}
export const adoptModel = (model) => setModel(model);
export const refreshModel = () => tellModel("/api/companion");

/** Somebody has opened the companion: bring the model in now, while they think of what to say. */
export const wakeModel = () => tellModel("/api/companion/wake", { method: "POST" }).catch(() => {});

/** On a small computer the model is put away when it isn't used for a while. Typing to it is using it, so it is told now and
 *  then, and comes back if it had just gone. */
let typed = 0;
function typing() {
  if (!known.small || !known.enabled || isWaking() || Date.now() - typed < 20_000) return;
  typed = Date.now();
  wakeModel();
}

/** Free the local model and listener memory immediately. */
export const restModel = () => tellModel("/api/companion/rest", { method: "POST" });

export async function connectModel(values) {
  const { model } = await send("POST", "/api/companion/connect", values);
  setModel(model);
  if (model.enabled && model.ready) showToast(`Your companion is ${model.model}`);
  return model;
}
