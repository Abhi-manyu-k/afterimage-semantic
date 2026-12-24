import { connectModel, refreshModel } from "./talk.js";
import { $, api, attempt, saveFile, send } from "./util.js";
import { useSettings } from "./today.js";

let settings = {};

export function applyType(next) {
  settings = next;
  document.documentElement.dataset.face = next.face;
  document.documentElement.style.setProperty("--page-size", `${next.size}px`);
  document.querySelectorAll(".choice").forEach((group) => {
    group.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(String(next[group.dataset.setting]) === b.value)));
  });
}

function showModel(model) {
  $("model-off").classList.toggle("hidden", !model.enabled);
  $("model-endpoint").value = model.endpoint;
  $("model-with-app").classList.toggle("hidden", !model.enabled);
  $("model-status").textContent = !model.enabled
    ? "Off. Connect a model running on this Mac to ask it about your pages. Your writing never leaves this computer."
    : model.ready
      ? `Reading with ${model.model}, on this Mac.`
      : ["starting", "loading"].includes(model.waking?.state) ? `Waking ${model.waking.name}…`
        : model.reachable ? "Your model app is open, but no model is loaded in it." : "Your model isn't running. Open LM Studio or Ollama to wake it.";
}

const connect = (values) => attempt(async () => {
  showModel(await connectModel(values));
  $("model-found").replaceChildren();
});

async function look() {
  const button = $("model-look");
  button.disabled = true;
  button.textContent = "Looking…";
  const got = await attempt(() => api("/api/companion/discover"));
  button.disabled = false;
  button.textContent = "Look for local models";
  if (!got) return;
  const box = $("model-found");
  box.replaceChildren();
  for (const server of got.servers) {
    const title = document.createElement("p");
    title.textContent = server.models.length ? `In ${server.name}` : `${server.name} is running, but has no chat model yet.`;
    box.append(title);
    for (const model of server.models) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "model-pick";
      b.textContent = model;
      b.onclick = () => connect({ enabled: true, endpoint: server.endpoint, model });
      box.append(b);
    }
  }
  for (const app of got.asleep) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "model-pick";
    b.textContent = `Start ${app.name}`;
    b.onclick = () => wake(app);
    box.append(b);
  }
  suggest(box, got);
}

/** Offer the companion that fits this Mac, unless it is here already. */
function suggest(box, { suits, servers, asleep }) {
  if (servers.some((s) => s.models.includes(suits.model))) return;
  const p = document.createElement("p");
  if (!suits.ollama) {
    const nothing = !servers.length && !asleep.length;
    p.innerHTML = `${nothing ? "There's no model app on this Mac yet." : "Or let Afterimage look after one for you."} Get <a href="https://ollama.com/download" target="_blank" rel="noreferrer">Ollama</a> (it's free), put it in Applications, then look again. Afterimage will offer a companion that fits this Mac, and open and close it for you.`;
    box.append(p);
    return;
  }
  p.textContent = `${suits.name} suits Afterimage: it reads closely, and it fits a Mac with 8 GB of memory${suits.memory_gb < 12 ? ", like this one, if you close other big apps" : ""}. It's a ${suits.size_gb} GB download, once.`;
  const b = Object.assign(document.createElement("button"), { type: "button", className: "button primary", textContent: "Get this companion" });
  b.onclick = () => fetchIt(box, suits, asleep);
  box.append(p, b);
}

let fetching = null;
async function fetchIt(box, suits, asleep) {
  const p = document.createElement("p");
  const bar = Object.assign(document.createElement("progress"), { max: 1, value: 0 });
  const stop = Object.assign(document.createElement("button"), { type: "button", className: "button", textContent: "Stop for now" });
  bar.setAttribute("aria-label", `Downloading ${suits.name}`);
  fetching = new AbortController();
  stop.onclick = () => fetching.abort();
  p.textContent = "Waking Ollama…";
  box.replaceChildren(p, bar, stop);
  try {
    if (asleep.some((a) => a.id === "ollama")) {
      await send("POST", "/api/companion/start", { app: "ollama" });
      for (let i = 0; i < 40; i++) {
        await new Promise((ok) => setTimeout(ok, 700));
        if ((await api("/api/companion/discover")).servers.some((s) => s.name === "Ollama")) break;
      }
    }
    const reply = await fetch("/api/companion/fetch", { method: "POST", signal: fetching.signal });
    const reader = reply.body.pipeThrough(new TextDecoderStream()).getReader();
    let held = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      held += value;
      const steps = held.split("\n");
      held = steps.pop();
      for (const step of steps.filter(Boolean).map((s) => JSON.parse(s))) {
        if (step.error) throw new Error(step.error);
        if (step.ready) return await connect({ enabled: true, endpoint: step.endpoint, model: step.model });
        bar.value = step.done / step.total;
        p.textContent = `${suits.name}: ${(step.done / 1e9).toFixed(1)} of ${(step.total / 1e9).toFixed(1)} GB. You can go on writing.`;
      }
    }
    throw new Error("The download stopped. Try again; it carries on from where it was.");
  } catch (err) {
    stop.remove();
    bar.remove();
    p.textContent = err.name === "AbortError" ? "Stopped. It will carry on from here next time." : err.message;
  } finally { fetching = null; }
}

/** Start a model app that is installed but not running, then list what it has. */
async function wake(app) {
  const box = $("model-found");
  box.innerHTML = `<p>Starting ${app.name}…</p>`;
  if (!await attempt(() => send("POST", "/api/companion/start", { app: app.id }))) return look();
  for (let i = 0; i < 45; i++) {
    await new Promise((ok) => setTimeout(ok, 1500));
    const { model } = await api("/api/settings");
    if (!["starting", "loading"].includes(model.waking?.state)) break;
  }
  await look();
}

export async function openSettings() {
  $("settings").showModal();
  await attempt(async () => {
    const [{ data_dir }, model] = await Promise.all([api("/api/settings"), refreshModel()]);
    $("data-dir").textContent = data_dir;
    showModel(model);
    if (!model.enabled && !fetching) await look();
  });
}

export function initSettings() {
  document.querySelectorAll(".choice button").forEach((b) => {
    b.onclick = () => attempt(async () => {
      const key = b.parentElement.dataset.setting;
      const value = key === "goal" || key === "size" ? Number(b.value) : key === "llm_with_app" ? b.value === "true" : b.value;
      const { settings: next } = await send("PATCH", "/api/settings", { [key]: value });
      applyType(next);
      useSettings(next);
    });
  });
  $("model-look").onclick = look;
  $("model-off").onclick = () => connect({ enabled: false });
  $("model-manual").onsubmit = (e) => {
    e.preventDefault();
    connect({ enabled: true, endpoint: $("model-endpoint").value.trim(), model: $("model-name").value.trim() });
  };
  $("settings-export").onclick = () => saveFile("pages");
  $("settings").addEventListener("mousedown", (e) => { if (e.target === $("settings")) $("settings").close(); });
}
