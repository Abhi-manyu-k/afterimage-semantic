// The companion's voice: the same quiet conversation beside a daily page or a piece of the book.
import { api, attempt, esc, send, showToast } from "./util.js";

const ASKS = [
  ["question", "Ask me a question"],
  ["avoiding", "What am I avoiding?"],
  ["alive", "Where is it most alive?"],
  ["mirror", "What is this really about?"],
];

const TROUBLE = {
  no_server: "The local model isn't running. Open LM Studio or Ollama, then ask again.",
  no_model: "The model app is running, but no model is loaded in it yet.",
  failed: "The model couldn't answer. It may still be loading; try again in a moment.",
  interrupted: "The model stopped partway through.",
  empty: "The model returned nothing. Try again, or choose another model in Settings.",
};

export class Talk {
  /** `where()` gives the conversation's address; `before()` makes sure the page is saved first. */
  constructor(root, { where, before, settings, asks = ASKS, hint = "Say something about this page" }) {
    Object.assign(this, { root, where, before, settings });
    root.classList.add("talk");
    root.innerHTML = `
      <div class="talk-log" role="log" aria-live="polite"></div>
      <div class="talk-connect hidden">
        <p class="talk-lead">A reader for your pages, living on this Mac.</p>
        <p>It asks questions and quotes your own words back to you. It never writes for you, and nothing you write leaves this computer.</p>
        <button type="button" class="button primary">Find my local model</button>
      </div>
      <p class="talk-waking hidden" role="status"></p>
      <div class="talk-ask">
        <div class="talk-chips">${asks.map(([key, label]) => `<button type="button" data-ask="${key}">${label}</button>`).join("")}</div>
        <form><textarea rows="1" placeholder="${hint}" aria-label="Message to your companion" dir="auto"></textarea>
          <button type="submit" class="talk-send" aria-label="Send"><svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M8 13V3M3.8 7.2 8 3l4.2 4.2"/></svg></button>
        </form>
        <button type="button" class="talk-forget">Clear this conversation</button>
      </div>`;
    const q = (s) => root.querySelector(s);
    this.log = q(".talk-log");
    this.input = q("form textarea");
    q(".talk-connect button").onclick = () => settings();
    root.querySelectorAll("[data-ask]").forEach((b) => (b.onclick = () => this.ask({ ask: b.dataset.ask, shown: b.textContent })));
    q("form").onsubmit = (e) => { e.preventDefault(); this.submit(); };
    this.input.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); this.submit(); } };
    this.input.oninput = () => this.grow();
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

  setWaking(text) {
    const el = this.root.querySelector(".talk-waking");
    el.textContent = text;
    el.classList.toggle("hidden", !text);
  }

  grow() {
    this.input.style.height = "auto";
    this.input.style.height = `${Math.min(this.input.scrollHeight, 140)}px`;
  }

  show(messages) {
    this.stop();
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
    this.ask({ text });
  }

  stop() {
    this.running?.abort();
    this.running = null;
  }

  async ask({ ask, text = "", shown = "" }) {
    this.stop();
    const run = (this.running = new AbortController());
    this.add("you", shown || text);
    const reply = this.add("it waiting");
    let answer = "";
    let trouble = "";
    try {
      await this.before();
      const res = await fetch(this.where(), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ask, text, shown }),
        signal: run.signal,
      });
      if (!res.ok) throw new Error("failed");
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let pending = "";
      for (;;) {
        const { value, done } = await reader.read();
        pending += decoder.decode(value, { stream: !done });
        const lines = pending.split("\n");
        pending = lines.pop();
        for (const line of lines) {
          const event = JSON.parse(line);
          if (event.error) trouble = event.error;
          if (event.text) {
            answer += event.text;
            reply.classList.remove("waiting");
            reply.textContent = answer;
            this.log.scrollTop = this.log.scrollHeight;
          }
        }
        if (done) break;
      }
    } catch (err) {
      if (run.signal.aborted) return;
      trouble ||= answer ? "interrupted" : "failed";
    }
    if (this.running === run) this.running = null;
    if (!answer) reply.remove();
    if (trouble === "not_connected") this.setConnected(false);
    else if (trouble) this.add("trouble", TROUBLE[trouble] || TROUBLE.failed);
  }
}

/** Keep every open conversation in step with the one model connection. */
export const talks = [];
let watching;

/** The model wakes with the app. Until it is ready, say so quietly wherever it would speak. */
function setModel(model) {
  const waking = model.enabled && ["starting", "loading"].includes(model.waking?.state);
  const text = !waking ? "" : model.waking.state === "starting" ? `Waking ${model.waking.name}…` : "Your companion is waking up. The first time each day takes a moment.";
  talks.forEach((t) => { t.setConnected(model.enabled); t.setWaking(text); });
  document.body.dataset.model = !model.enabled ? "off" : waking ? "waking" : model.ready ? "ready" : "away";
  clearTimeout(watching);
  if (waking) watching = setTimeout(() => refreshModel().catch(() => {}), 1500);
  return model;
}

export async function refreshModel() {
  const { model } = await api("/api/settings");
  return setModel(model);
}

export async function connectModel(values) {
  const { model } = await send("POST", "/api/companion/connect", values);
  setModel(model);
  if (model.enabled && model.ready) showToast(`Your companion is ${model.model}`);
  return model;
}
