"""Wake the local model when the writer turns to their companion, and let it rest when Afterimage closes. Opening
Afterimage to write wakes nothing.

A small helper process does the work and holds one end of a pipe. However the app ends (closed, quit, or crashed),
the pipe closes and the helper undoes what it did. It stops only what it started: a model app that was already
running is left running, and a model that was already loaded stays loaded."""

from __future__ import annotations

import http.client
import json
import os
import platform
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

from .config import WORDS_ONLY, validate_loopback_url

WAKE_SECONDS = 60
# A model that nearly fills the computer can take minutes to come in from disk. Giving up on it early means it never comes
# in at all: the model app drops what it has read so far, and the next question starts again from nothing.
LOAD_SECONDS = 900
SMALL_GB = 12  # below this, the model shares very little room with everything else that is open
# The companions this app offers, the most memory first. Three were asked the questions in Letters, about the same invented pages.
# Gemma 4 E4B read most closely, but needs too much for a Mac with 8 GB. Of those that fit, Qwen 3.5 4B says the most about
# a page and Gemma 4 E2B mostly repeats what it was told. Qwen does misread a line now and then.
SUITS = (
    {"model": "gemma4:e4b", "name": "Gemma 4 E4B", "size_gb": 9.6, "needs_gb": 16},
    {"model": "qwen3.5:4b", "name": "Qwen 3.5 4B", "size_gb": 3.4, "needs_gb": 0},
)
# Half the size, and quicker to wake and to answer. It reads less closely, so it is offered only when the other is too much.
LIGHTER = {"model": "qwen3.5:2b-q4_K_M", "name": "Qwen 3.5 2B", "size_gb": 1.9}
# Left alone, Ollama keeps what it made of every conversation it has seen. Its first engine holds up to 8 GB of them in memory,
# and up to 32 places to go back to in the one it is having. Its newer one, for Macs, also writes them to a folder of its own.
# None of it changes what the companion says. So nothing the writer wrote is left lying about on any computer, and a small one
# gets the memory back. (What it has read could be noted down in half the space with OLLAMA_KV_CACHE_TYPE. That does change
# what it says, and gains 0.06 GB with Qwen 3.5 4B, so it is left alone.)
UNKEPT = {"OLLAMA_KV_CACHE_DISK_SIZE": "0"}
FRUGAL = {"LLAMA_ARG_CACHE_RAM": "0", "LLAMA_ARG_CTX_CHECKPOINTS": "6", "OLLAMA_KV_CACHE_POLICY": "lean", "OLLAMA_MAX_QUEUE": "2"}


def _first(*paths: str) -> str:
    for path in paths:
        full = str(Path(path).expanduser())
        if os.path.isfile(full) and os.access(full, os.X_OK):
            return full
    return ""


def installed() -> list[dict[str, str]]:
    """Model apps on this computer that Afterimage knows how to start."""
    lms = _first("~/.lmstudio/bin/lms", "~/.cache/lm-studio/bin/lms") or shutil.which("lms") or ""
    ollama = shutil.which("ollama") or _first(
        "/opt/homebrew/bin/ollama", "/usr/local/bin/ollama",
        "/Applications/Ollama.app/Contents/Resources/ollama", "~/Applications/Ollama.app/Contents/Resources/ollama",
    )
    found = []
    if lms:
        found.append({"id": "lmstudio", "name": "LM Studio", "program": lms, "endpoint": "http://127.0.0.1:1234/v1"})
    if ollama:
        found.append({"id": "ollama", "name": "Ollama", "program": ollama, "endpoint": "http://127.0.0.1:11434/v1"})
    return found


def memory_gb() -> float:
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    except (ValueError, OSError, AttributeError):
        return 8.0


def small() -> bool:
    return memory_gb() < SMALL_GB


def suits_this_mac() -> dict[str, Any]:
    memory = round(memory_gb())
    return {**next(s for s in SUITS if memory >= s["needs_gb"]), "memory_gb": memory, "ollama": any(a["id"] == "ollama" for a in installed()), "lighter": LIGHTER}


def fetch(model: str) -> Iterator[dict[str, Any]]:
    """Have Ollama download a model, saying how far it has got. Stopping part-way is fine: it carries on from there next time."""
    from .llm import _open

    app = next((a for a in installed() if a["id"] == "ollama"), None)
    root = (app or {"endpoint": "http://127.0.0.1:11434/v1"})["endpoint"].removesuffix("/v1")
    sizes: dict[str, tuple[int, int]] = {}
    request = urllib.request.Request(f"{root}/api/pull", data=json.dumps({"model": model}).encode(), headers={"Content-Type": "application/json"})
    try:
        with _open(request, timeout=120) as reply:
            for raw in reply:
                now = json.loads(raw)
                if now.get("error"):
                    yield {"error": str(now["error"])[:300]}
                    return
                if now.get("digest") and now.get("total"):
                    sizes[now["digest"]] = (int(now.get("completed") or 0), int(now["total"]))
                    yield {"done": sum(d for d, _ in sizes.values()), "total": sum(t for _, t in sizes.values())}
        yield {"ready": True, "endpoint": f"{root}/v1", "model": model}
    except (urllib.error.URLError, OSError, ValueError):
        yield {"error": "The download stopped. Check your connection and try again; it carries on from where it was."}


def app_for(endpoint: str) -> dict[str, str] | None:
    port = urlsplit(validate_loopback_url(endpoint)).port
    return next((a for a in installed() if urlsplit(a["endpoint"]).port == port), None)


def _call(url: str, body: dict[str, Any] | None = None, timeout: float = 3.0, method: str | None = None) -> Any:
    from .llm import _open

    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method=method)
    try:
        with _open(request, timeout=timeout) as reply:
            return json.loads(reply.read().decode("utf-8", errors="replace") or "{}")
    except http.client.HTTPException as exc:  # it was closed in the middle of a sentence
        raise ConnectionError(str(exc)) from exc


def _answers(endpoint: str) -> bool:
    try:
        _call(f"{endpoint}/models", timeout=1.5)
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _running(name: str) -> set[int]:
    """Process ids of an app, by its exact name."""
    try:
        got = subprocess.run(["pgrep", "-x", name], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return set()
    return {int(pid) for pid in got.stdout.split() if pid.isdigit()}


def _same(one: str, other: str) -> bool:
    """Ollama lists "name" as "name:latest"."""
    return one.removesuffix(":latest") == other.removesuffix(":latest")


def _loaded(kind: str, endpoint: str) -> set[str] | None:
    """Models in memory now, or None when the app won't say."""
    root = endpoint.removesuffix("/v1")
    try:
        if kind == "ollama":
            return {n for m in _call(f"{root}/api/ps").get("models", []) for n in (m.get("name"), m.get("model")) if n}
        return {m["id"] for m in _call(f"{root}/api/v0/models").get("data", []) if m.get("state") == "loaded"}
    except (urllib.error.URLError, OSError, ValueError, KeyError, AttributeError):
        return None


def _twin(model: str) -> str:
    return WORDS_ONLY + model.removesuffix(":latest").replace("/", "-")


def _held(names: set[str], model: str) -> str:
    """What a model is called where it is in memory: by its own name, or by its twin's. Nothing when it isn't there."""
    return next((n for one in (model, _twin(model)) for n in names if _same(one, n)), "")


def words_only(root: str, model: str) -> str:
    """The name to load a model by, so that it takes no more memory than it needs.

    Many models have a second file that looks at pictures. It is held in memory (0.7 GB for Qwen 3.5 4B) whether or not there
    are any, and Afterimage only ever sends words. So Ollama is asked for a twin: another entry for the first file, which is
    already here. Nothing is downloaded or copied, and the writer's own model stays as it was. The twin is only used when it
    is the same in everything that decides what it says. In any doubt, and with any other model app, this is the model itself."""
    twin = _twin(model)

    def look(name: str) -> dict[str, Any]:
        return _call(f"{root}/api/show", {"model": name}, timeout=10)

    def files(it: dict[str, Any]) -> list[str]:
        return re.findall(r"^FROM .*sha256-([0-9a-f]{64})\s*$", it["modelfile"], re.MULTILINE)

    def ways(it: dict[str, Any]) -> list[Any]:
        return [*(it.get(k) or "" for k in ("template", "system", "renderer", "parser")), sorted(line.split(None, 1) for line in (it.get("parameters") or "").splitlines())]

    try:
        listed = {m["name"] for m in _call(f"{root}/api/tags", timeout=10)["models"]}
        for old in listed:  # a twin whose model was taken away would keep that file on the disk
            if old.startswith(WORDS_ONLY) and not any(_same(old, _twin(m)) for m in listed if not m.startswith(WORDS_ONLY)):
                _call(f"{root}/api/delete", {"model": old}, timeout=10, method="DELETE")
        whole = look(model)
        more = whole.get("messages") or re.search(r"^(?:ADAPTER|DRAFT) ", whole["modelfile"], re.MULTILINE)
        if more or not whole.get("projector_info") or len(files(whole)) != 2:
            return model

        def alike() -> bool:
            if not any(_same(twin, name) for name in listed):
                return False
            it = look(twin)
            return files(it) == files(whole)[:1] and ways(it) == ways(whole)

        if alike():
            return twin
        settings: dict[str, Any] = {}
        for line in (whole.get("parameters") or "").splitlines():
            name, value = line.split(None, 1)
            try:
                value = json.loads(value)
            except ValueError:
                pass  # a word without quotes
            settings[name] = [*settings.get(name, []), value] if name == "stop" else value
        asked = {
            "model": twin, "files": {"words.gguf": f"sha256:{files(whole)[0]}"}, "parameters": settings, "stream": False,
            # A template that comes with the file comes with the twin as well.
            "template": "" if whole.get("template_source") == "gguf_chat_template" else whole.get("template"),
            **{k: whole.get(k) for k in ("system", "renderer", "parser")},
        }
        _call(f"{root}/api/create", {k: v for k, v in asked.items() if v not in (None, "", {})}, timeout=60)
        listed.add(twin)
        if alike():
            return twin
        _call(f"{root}/api/delete", {"model": twin}, timeout=10, method="DELETE")
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return model


class _Helper:
    """Runs inside the helper process. Orders are carried out one at a time, in the order they came."""

    def __init__(self) -> None:
        self.undo: list[Any] = []
        self.server: subprocess.Popen[bytes] | None = None
        self.lock = threading.Lock()
        self.leaving = False
        self.order = 0
        self.called = ""  # what the model was loaded as
        self.log: Any = subprocess.DEVNULL

    def say(self, state: str, **more: Any) -> None:
        try:
            print(json.dumps({"state": state, "order": self.order, **more}), flush=True)
        except (BrokenPipeError, ValueError):
            pass

    @staticmethod
    def run(*command: str, timeout: float = 90) -> bool:
        try:
            return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def wake(self, app: dict[str, str], endpoint: str, model: str, reads: int = 0, keep: str = "2h", small_mem: bool = False) -> None:
        with self.lock:
            name, self.called = app["name"], ""
            if not _answers(endpoint):
                self.say("starting", name=name)
                if not self.start(app, endpoint, reads=reads, small_mem=small_mem):
                    self.say("failed", name=name, why="no_server", detail=f"{name} didn't start.")
                    return
            if model and not self.leaving:
                self.say("loading", name=name, model=model)
                trouble = self.warm(app, endpoint, model, reads, keep, small_mem)
                if trouble:
                    self.say("failed", name=name, model=model, **trouble)
                    return
            self.say("ready", name=name, model=model, called=self.called or model)

    def start(self, app: dict[str, str], endpoint: str, reads: int = 0, small_mem: bool = False) -> bool:
        port = str(urlsplit(endpoint).port)
        if app["id"] == "ollama":
            from .llm import READS

            env = {
                # One model at a time, and nothing kept for a second conversation: this may be a small computer.
                "OLLAMA_NUM_PARALLEL": "1",
                "OLLAMA_MAX_LOADED_MODELS": "1",
                "OLLAMA_FLASH_ATTENTION": "1",
                "OLLAMA_CONTEXT_LENGTH": str(reads or READS),
                "OLLAMA_LOAD_TIMEOUT": f"{LOAD_SECONDS}s",
                **UNKEPT,
                **(FRUGAL if small_mem else {}),
                **os.environ,
                "OLLAMA_HOST": f"127.0.0.1:{port}",
            }
            self.server = subprocess.Popen(
                [app["program"], "serve"],
                env=env,
                stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log,
            )
            self.undo.append(self.stop_server)
        else:
            program = app["program"]
            if not _running(app["name"]):
                # Starting its server opens LM Studio itself. It was closed before, so it is closed again after.
                self.undo.append(lambda: self.quit(app["name"]))
            self.undo.append(lambda: self.run(program, "server", "stop", timeout=15))
            self.run(program, "server", "start", "--port", port)
        until = time.time() + WAKE_SECONDS
        waits = (0.05, 0.1, 0.2, 0.4)
        step = 0
        while time.time() < until and not self.leaving:
            if _answers(endpoint):
                return True
            if self.server is not None and self.server.poll() is not None:
                return False
            time.sleep(waits[min(step, len(waits) - 1)])
            step += 1
        return False

    @staticmethod
    def quit(name: str) -> None:
        for pid in _running(name):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass

    def stop_server(self) -> None:
        if self.server is None or self.server.poll() is not None:
            return
        self.server.terminate()
        try:
            self.server.wait(timeout=8)
        except subprocess.TimeoutExpired:
            self.server.kill()

    def warm(self, app: dict[str, str], endpoint: str, model: str, reads: int = 0, keep: str = "2h", small_mem: bool = False) -> dict[str, str]:
        """Put the model in memory now, so the first question isn't the slow one. Returns what went wrong, if anything did."""
        before = _loaded(app["id"], endpoint)
        self.called = _held(before or set(), model)
        if self.called:
            return {}
        from .llm import READS, loading, reason, why

        reads = reads or READS
        root = endpoint.removesuffix("/v1")
        self.called = words_only(root, model) if small_mem and app["id"] == "ollama" else model
        called = self.called
        if before is not None:  # If the app won't say what was loaded, leave its memory alone at the end.
            if app["id"] == "ollama":
                self.undo.append(lambda: _call(f"{root}/api/generate", {"model": called, "keep_alive": 0}, timeout=10))
            else:
                self.undo.append(lambda: self.run(app["program"], "unload", model, timeout=15))
        try:
            if app["id"] == "ollama":
                _call(f"{root}/api/generate", {"model": called, "keep_alive": keep, "options": loading(reads, small_mem)}, timeout=LOAD_SECONDS)
            elif not self.run(app["program"], "load", model, "--context-length", str(reads), "--yes", timeout=LOAD_SECONDS):
                _call(f"{endpoint}/chat/completions", {"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "Hello"}]}, timeout=LOAD_SECONDS)
        except urllib.error.HTTPError as exc:
            detail = reason(exc.read(4000))
            return {"why": why(detail), "detail": detail}
        except TimeoutError:
            return {"why": "slow", "detail": f"It was still loading after {LOAD_SECONDS // 60} minutes."}
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return {"why": "failed", "detail": f"{app['name']} stopped while the model was loading ({exc.__class__.__name__})."}
        return {}

    def rest(self) -> None:
        while self.undo:
            try:
                self.undo.pop()()
            except (urllib.error.URLError, OSError, ValueError):
                pass

    def serve(self) -> None:
        def leave(*_: object) -> None:
            self.leaving = True
            # Let a start that is under way finish, so there is something to stop, but don't wait for a slow load.
            self.lock.acquire(timeout=6)
            self.rest()
            os._exit(0)

        signal.signal(signal.SIGTERM, leave)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        waiting: "queue.SimpleQueue[dict[str, Any]]" = queue.SimpleQueue()

        def work() -> None:
            while True:
                order = waiting.get()
                self.order = order.get("order", 0)
                if order["do"] == "wake":
                    self.wake(order["app"], order["endpoint"], order["model"], order.get("reads", 0), order.get("keep", "2h"), order.get("small_mem", False))
                elif order["do"] == "rest":
                    with self.lock:
                        self.rest()
                    self.say("idle")

        threading.Thread(target=work, daemon=True).start()
        for line in sys.stdin:
            order = json.loads(line)
            if order["do"] == "log":
                try:
                    self.log = open(order["path"], "ab")
                except OSError:
                    pass
            else:
                waiting.put(order)
        leave()


class ModelKeeper:
    """The app's side of the pipe. `now` is always the truth as far as it is known: a helper that died is a failure, not a wait."""

    def __init__(self, folder: Path | None = None) -> None:
        self.helper: subprocess.Popen[str] | None = None
        self.now: dict[str, Any] = {"state": "idle"}
        self.log = folder / "model.log" if folder else None
        self.reads, self.keep = 0, "2h"
        self.called: dict[str, str] = {}  # what each model was loaded as, where that isn't its own name
        self.small = small()
        self.last_used = 0.0
        self.story: deque[str] = deque(maxlen=40)  # what happened and when, for when something has to be found out
        self.order = 0
        self.wanted: tuple[str, str] | None = None
        self.lock = threading.RLock()
        self._changed = threading.Condition(self.lock)

    def touch(self) -> None:
        self.last_used = time.monotonic()

    def _became(self, now: dict[str, Any]) -> None:
        with self.lock:
            changed = now["state"] != self.now["state"]
            now["since"] = time.time() if changed else self.now.get("since", time.time())
            self.now = now
            self._changed.notify_all()
        if changed:
            self.story.append(f"{time.strftime('%H:%M:%S')} {now['state']} {now.get('called') or now.get('model') or now.get('name', '')} {now.get('detail', '')}".rstrip())

    def busy(self) -> bool:
        return self.now["state"] in ("starting", "loading")

    def _tell(self, **order: Any) -> None:
        if self.helper is None or self.helper.poll() is not None:
            self.helper = subprocess.Popen(
                [sys.executable, "-m", "companion.keeper"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                start_new_session=True, cwd=str(Path(__file__).resolve().parents[1]),
            )
            threading.Thread(target=self._listen, args=(self.helper,), daemon=True).start()
            if self.log is not None:
                try:
                    if self.log.exists() and self.log.stat().st_size > 2_000_000:
                        self.log.unlink()  # it holds the model app's own notes, and nothing anybody wrote
                    self._write({"do": "log", "path": str(self.log)})
                except OSError:
                    pass
        self._write(order)

    def _write(self, order: dict[str, Any]) -> None:
        assert self.helper is not None and self.helper.stdin is not None
        self.helper.stdin.write(json.dumps(order) + "\n")
        self.helper.stdin.flush()

    def _listen(self, helper: subprocess.Popen[str]) -> None:
        assert helper.stdout is not None
        for line in helper.stdout:
            try:
                now = json.loads(line)
            except ValueError:
                continue
            if now.get("called") and now.get("model"):
                self.called[now["model"]] = now["called"]
            if now.get("order") == self.order:  # what an overtaken order did is old news
                self._became(now)
        if helper is self.helper and self.busy():
            self._became({**self.now, "state": "failed", "why": "failed", "detail": "The part of Afterimage that wakes the model stopped."})

    def wake(self, endpoint: str, model: str = "") -> bool:
        """Start the app behind this address if it is one we know, and bring the model in. Returns at once;
        watch `now`. Asking again while it is on its way changes nothing."""
        app = app_for(endpoint)
        if app is None:
            return False
        with self.lock:
            self.last_used = time.monotonic()
            if self.busy() and self.wanted == (endpoint, model):
                return True
            self.wanted = (endpoint, model)
            self.order += 1
            self._became({"state": "starting", "name": app["name"], "model": model})
            try:
                self._tell(do="wake", order=self.order, app=app, endpoint=validate_loopback_url(endpoint), model=model, reads=self.reads, keep=self.keep, small_mem=self.small)
            except OSError as exc:
                self._became({"state": "failed", "name": app["name"], "why": "failed", "detail": f"Afterimage couldn't start its helper ({exc.__class__.__name__})."})
        return True

    def awake(self, endpoint: str, model: str) -> bool:
        """Whether the model is in memory now. It may have been let go since it was last asked anything."""
        app = app_for(endpoint)
        held = _loaded(app["id"], endpoint) if app and self.now["state"] == "ready" else None
        return held is not None and (not model or bool(_held(held, model)))

    def name_of(self, model: str) -> str:
        """What to call a model when asking it something."""
        return self.called.get(model) or self.called.get(model.removesuffix(":latest")) or model

    def until_ready(self, endpoint: str, model: str) -> Iterator[dict[str, Any]]:
        """Wake the model if it is asleep, and say every second how that is going. Ends when it can be asked something."""
        app = app_for(endpoint)
        if app is None:
            return
        held = _loaded(app["id"], endpoint)
        if held is not None and (not model or _held(held, model)):
            if model:
                self.called[model] = _held(held, model)
            if not self.busy():
                self._became({"state": "ready", "name": app["name"], "model": model})
            return
        self.wake(endpoint, model)
        told = 0.0
        while True:
            with self._changed:
                if not self.busy():
                    break
                now = time.time()
                if now - told >= 1:
                    told = now
                    msg: dict[str, Any] | None = {"waiting": self.now["state"], "seconds": round(told - self.now["since"])}
                    wait_for = 1.0
                else:
                    msg = None
                    wait_for = max(0.05, 1.0 - (now - told))
            if msg is not None:
                yield msg
            with self._changed:
                if self.busy():
                    self._changed.wait(timeout=wait_for)
        if self.now["state"] == "failed":
            yield {"error": self.now.get("why", "failed"), "detail": self.now.get("detail", "")}

    def rest(self) -> None:
        with self.lock:
            self.order += 1
            self.wanted = None
            if self.helper is not None and self.helper.poll() is None:
                self._tell(do="rest", order=self.order)
            self._became({"state": "idle"})

    def close(self) -> None:
        if self.helper is not None and self.helper.stdin is not None:
            try:
                self.helper.stdin.close()
            except OSError:
                pass

    def details(self) -> list[str]:
        """What to look at when the companion won't come: this computer, what was tried, and the model app's last notes.
        Nothing the writer wrote is in here, and neither is their name."""
        lines = [f"Memory: {memory_gb():.0f} GB. {platform.system()} {platform.mac_ver()[0] or platform.release()}, {platform.machine()}"]
        if sys.platform == "darwin":
            for name in ("machdep.cpu.brand_string", "vm.swapusage", "kern.memorystatus_vm_pressure_level"):
                try:
                    lines.append(f"{name}: {subprocess.run(['sysctl', '-n', name], capture_output=True, text=True, timeout=3).stdout.strip()}")
                except (OSError, subprocess.TimeoutExpired):
                    pass
        lines += ["", "What happened:", *self.story]
        try:
            tail = self.log.read_bytes()[-14_000:].decode("utf-8", errors="replace").splitlines()[-45:] if self.log else []
        except OSError:
            tail = []
        if tail:
            lines += ["", "From the model app:", *(line[:260] for line in tail)]
        return [re.sub(r"/(?:Users|home)/[^/\s\"']+", "~", line) for line in lines]


if __name__ == "__main__":
    _Helper().serve()
