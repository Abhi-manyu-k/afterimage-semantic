import { adoptModel, connectModel, copy, refreshModel, restModel } from "./talk.js";
import { $, api, attempt, saveFile, send } from "./util.js";
import { useSettings } from "./today.js";

let settings = {};

export function applyType(next) {
  settings = next;
  document.documentElement.dataset.face = next.face;
  document.body.dataset.lookups = next.lookups;
  document.documentElement.style.setProperty("--page-size", `${next.size}px`);
  document.querySelectorAll(".choice").forEach((group) => {
    group.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(String(next[group.dataset.setting]) === b.value)));
  });
}

function showModel(model) {
  $("model-off").classList.toggle("hidden", !model.enabled);
  $("model-rest").classList.toggle("hidden", !model.enabled || !model.ready || settings.llm_with_app === false); // only what Afterimage woke can it put to rest
  $("model-endpoint").value = model.endpoint;
  $("model-with-app").classList.toggle("hidden", !model.enabled);
  const failed = model.waking?.state === "failed";
  let text = !model.enabled
    ? "Off. Connect a model running on this Mac to ask it about your pages. Your writing never leaves this computer."
    : failed && model.waking.why === "memory" ? `${model.model} needs more memory than this Mac has free. Close a big app and try again, or use a lighter companion.`
    : model.ready
      ? `Reading with ${model.model}, on this Mac.${model.small ? " It loads when you open it, and gives the memory back ten minutes after you stop, or sooner if this Mac runs out." : ""}`
      : ["starting", "loading"].includes(model.waking?.state) ? `Waking ${model.waking.name}…`
        : settings.llm_with_app !== false ? `Resting. ${model.model || "Your model"} wakes when you open your companion, and not before.`
          : model.reachable ? "Your model app is open, but no model is loaded in it." : "Your model isn't running. Open LM Studio or Ollama to wake it.";
  if (model.small && model.pressure >= 2 && model.enabled) {
    text += " This Mac is short of memory right now — resting the companion or using Plain sky helps.";
  }
  $("model-status").textContent = text;
}

const connect = (values) => attempt(async () => {
  showModel(await connectModel(values));
  $("model-found").replaceChildren();
});

/** Something smaller, for a Mac where the usual companion is too slow or won't fit. */
async function lighter() {
  const box = $("model-found");
  const got = await attempt(() => api("/api/companion/discover"));
  if (!got) return;
  const { lighter: small, ollama } = got.suits;
  const here = got.servers.find((s) => s.models.includes(small.model));
  if (here) return connect({ enabled: true, endpoint: here.endpoint, model: small.model });
  if (!ollama) return look();
  const p = document.createElement("p");
  p.textContent = `${small.name} is about half the size. It wakes and answers much faster and leaves more memory for everything else. It also reads less closely, so expect it to miss more. It's a ${small.size_gb} GB download, once, and you can change back whenever you like.`;
  const b = Object.assign(document.createElement("button"), { type: "button", className: "button primary", textContent: "Get the lighter companion" });
  b.onclick = () => fetchIt(box, small, got.asleep, true);
  box.replaceChildren(p, b);
}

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
  p.textContent = `${suits.name} suits Afterimage: ${suits.memory_gb < 16 ? `it's the best reader I found that fits a Mac with ${suits.memory_gb} GB of memory, if you close other big apps. It will misread a line now and then` : `it read most closely of the ones I tried, and this Mac has room for it`}. It's a ${suits.size_gb} GB download, once.`;
  const b = Object.assign(document.createElement("button"), { type: "button", className: "button primary", textContent: "Get this companion" });
  b.onclick = () => fetchIt(box, suits, asleep);
  box.append(p, b);
}

/** Follow a download the app is doing, to its end. */
async function download(url, onstep, signal) {
  const reply = await fetch(url, { method: "POST", signal });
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
      if (step.ready) return step;
      onstep(step);
    }
  }
  throw new Error("The download stopped. Try again; it carries on from where it was.");
}

/** The listener: this project's own small model. It can't talk, so it is offered apart from the companion. */
function showListener({ ready, possible, size_mb }) {
  $("listener-get").classList.toggle("hidden", ready || !possible);
  $("listener-status").textContent = ready
    ? "Listening. A second, much smaller model learns how your pages sound, so your companion is shown the right ones. It stays on this Mac."
    : possible ? `A second, much smaller model can learn how your pages sound and find the ones that belong together, for your companion to read. It's a ${size_mb} MB download, once, and it stays on this Mac.`
      : "This copy of Afterimage was installed without the listener. Everything else works.";
}

async function getListener() {
  $("listener-get").disabled = true;
  $("listener-get").classList.add("hidden");
  $("listener-bar").classList.remove("hidden");
  try {
    await download("/api/listener/fetch", (step) => { $("listener-bar").value = step.done / step.total; });
    showListener((await api("/api/settings")).listener);
  } catch (err) { $("listener-status").textContent = err.message; $("listener-get").classList.remove("hidden"); }
  $("listener-bar").classList.add("hidden");
  $("listener-get").disabled = false;
}

let fetching = null;
async function fetchIt(box, suits, asleep, light = false) {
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
    const got = await download(`/api/companion/fetch${light ? "?lighter=true" : ""}`, (step) => {
      bar.value = step.done / step.total;
      p.textContent = `${suits.name}: ${(step.done / 1e9).toFixed(1)} of ${(step.total / 1e9).toFixed(1)} GB. You can go on writing.`;
    }, fetching.signal);
    await connect({ enabled: true, endpoint: got.endpoint, model: got.model });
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
    const { model } = await api("/api/companion").catch(() => ({ model: { waking: { state: "starting" } } }));
    if (!["starting", "loading"].includes(model.waking?.state)) break;
  }
  await look();
}

export async function openSettings({ lighter: wanted = false } = {}) {
  if (!$("settings").open) $("settings").showModal();
  await attempt(async () => {
    const { data_dir, listener, model: rawModel } = await api("/api/settings");
    const model = adoptModel(rawModel);
    $("data-dir").textContent = data_dir;
    if (!$("listener-get").disabled) showListener(listener);
    showModel(model);
    $("model-lighter").classList.toggle("hidden", !model.enabled || !model.small || model.model === model.lighter.model);
    if (wanted && !fetching) await lighter();
    else if (!model.enabled && !fetching) await look();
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
      if (key === "llm_with_app") showModel(await refreshModel());
    });
  });
  $("model-look").onclick = look;
  $("model-lighter").onclick = lighter;
  $("model-rest").onclick = () => attempt(async () => { showModel(await restModel()); });
  $("model-details").onclick = () => attempt(async () => copy((await api("/api/companion/details")).text));
  $("listener-get").onclick = getListener;
  $("model-off").onclick = () => connect({ enabled: false });
  $("model-manual").onsubmit = (e) => {
    e.preventDefault();
    connect({ enabled: true, endpoint: $("model-endpoint").value.trim(), model: $("model-name").value.trim() });
  };
  $("settings-export").onclick = () => saveFile("pages");
  $("settings").addEventListener("mousedown", (e) => { if (e.target === $("settings")) $("settings").close(); });
}
