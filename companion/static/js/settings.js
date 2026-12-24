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
  if (!got.servers.length && !got.asleep.length) box.innerHTML = "<p>There's no model app on this Mac that Afterimage knows. LM Studio and Ollama are both free: install one, download a model in it, then look again.</p>";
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
    if (!model.enabled) await look();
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
