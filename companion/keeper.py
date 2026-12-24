"""Wake the local model with Afterimage and let it rest when Afterimage closes.

A small helper process does the work and holds one end of a pipe. However the app ends (closed, quit, or crashed),
the pipe closes and the helper undoes what it did. It stops only what it started: a model app that was already
running is left running, and a model that was already loaded stays loaded."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

from .config import validate_loopback_url

WAKE_SECONDS = 60
# The companions this app offers, the most memory first. Three were asked the questions in Letters, about the same invented pages.
# Gemma 4 E4B read most closely, but needs too much for a Mac with 8 GB. Of those that fit, Qwen 3.5 4B says the most about
# a page and Gemma 4 E2B mostly repeats what it was told. Qwen does misread a line now and then.
SUITS = (
    {"model": "gemma4:e4b", "name": "Gemma 4 E4B", "size_gb": 9.6, "needs_gb": 16},
    {"model": "qwen3.5:4b", "name": "Qwen 3.5 4B", "size_gb": 3.4, "needs_gb": 0},
)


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


def suits_this_mac() -> dict[str, Any]:
    memory = round(memory_gb())
    return {**next(s for s in SUITS if memory >= s["needs_gb"]), "memory_gb": memory, "ollama": any(a["id"] == "ollama" for a in installed())}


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


def _call(url: str, body: dict[str, Any] | None = None, timeout: float = 3.0) -> Any:
    from .llm import _open

    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with _open(request, timeout=timeout) as reply:
        return json.loads(reply.read().decode("utf-8", errors="replace") or "{}")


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


def _loaded(kind: str, endpoint: str) -> set[str] | None:
    """Models in memory now, or None when the app won't say."""
    root = endpoint.removesuffix("/v1")
    try:
        if kind == "ollama":
            return {n for m in _call(f"{root}/api/ps").get("models", []) for n in (m.get("name"), m.get("model")) if n}
        return {m["id"] for m in _call(f"{root}/api/v0/models").get("data", []) if m.get("state") == "loaded"}
    except (urllib.error.URLError, OSError, ValueError, KeyError, AttributeError):
        return None


class _Helper:
    """Runs inside the helper process."""

    def __init__(self) -> None:
        self.undo: list[Any] = []
        self.server: subprocess.Popen[bytes] | None = None
        self.lock = threading.Lock()
        self.leaving = False

    def say(self, state: str, **more: Any) -> None:
        try:
            print(json.dumps({"state": state, **more}), flush=True)
        except (BrokenPipeError, ValueError):
            pass

    @staticmethod
    def run(*command: str, timeout: float = 90) -> bool:
        try:
            return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def wake(self, app: dict[str, str], endpoint: str, model: str) -> None:
        with self.lock:
            if not _answers(endpoint):
                self.say("starting", name=app["name"])
                if not self.start(app, endpoint):
                    self.say("failed", name=app["name"])
                    return
            if model and not self.leaving:
                self.say("loading", name=app["name"], model=model)
                self.warm(app, endpoint, model)
            self.say("ready", name=app["name"], model=model)

    def start(self, app: dict[str, str], endpoint: str) -> bool:
        port = str(urlsplit(endpoint).port)
        if app["id"] == "ollama":
            self.server = subprocess.Popen(
                [app["program"], "serve"],
                # One model at a time, and nothing kept for a second conversation: this may be a small computer.
                env={"OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1", "OLLAMA_FLASH_ATTENTION": "1", **os.environ, "OLLAMA_HOST": f"127.0.0.1:{port}"},
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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
        while time.time() < until and not self.leaving:
            if _answers(endpoint):
                return True
            if self.server is not None and self.server.poll() is not None:
                return False
            time.sleep(0.4)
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

    def warm(self, app: dict[str, str], endpoint: str, model: str) -> None:
        """Put the model in memory now, so the first question isn't the slow one."""
        before = _loaded(app["id"], endpoint)
        if before is not None and model in before:
            return
        from .llm import READS

        root = endpoint.removesuffix("/v1")
        if before is not None:  # If the app won't say what was loaded, leave its memory alone at the end.
            if app["id"] == "ollama":
                self.undo.append(lambda: _call(f"{root}/api/generate", {"model": model, "keep_alive": 0}, timeout=10))
            else:
                self.undo.append(lambda: self.run(app["program"], "unload", model, timeout=15))
        try:
            if app["id"] == "ollama":
                _call(f"{root}/api/generate", {"model": model, "keep_alive": "2h", "options": {"num_ctx": READS}}, timeout=180)
            elif not self.run(app["program"], "load", model, "--context-length", str(READS), "--yes", timeout=180):
                _call(f"{endpoint}/chat/completions", {"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "Hello"}]}, timeout=180)
        except (urllib.error.URLError, OSError, ValueError):
            pass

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
        for line in sys.stdin:
            order = json.loads(line)
            if order["do"] == "wake":
                threading.Thread(target=self.wake, args=(order["app"], order["endpoint"], order["model"]), daemon=True).start()
            elif order["do"] == "rest":
                with self.lock:
                    self.rest()
                self.say("resting")
        leave()


class ModelKeeper:
    """The app's side of the pipe."""

    def __init__(self) -> None:
        self.helper: subprocess.Popen[str] | None = None
        self.now: dict[str, Any] = {"state": "idle"}

    def _tell(self, **order: Any) -> None:
        if self.helper is None or self.helper.poll() is not None:
            self.helper = subprocess.Popen(
                [sys.executable, "-m", "companion.keeper"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                start_new_session=True, cwd=str(Path(__file__).resolve().parents[1]),
            )
            threading.Thread(target=self._listen, args=(self.helper,), daemon=True).start()
        assert self.helper.stdin is not None
        self.helper.stdin.write(json.dumps(order) + "\n")
        self.helper.stdin.flush()

    def _listen(self, helper: subprocess.Popen[str]) -> None:
        assert helper.stdout is not None
        for line in helper.stdout:
            try:
                self.now = json.loads(line)
            except ValueError:
                continue

    def wake(self, endpoint: str, model: str = "") -> bool:
        """Start the app behind this address if it is one we know. Returns at once; watch `now`."""
        app = app_for(endpoint)
        if app is None:
            return False
        self.now = {"state": "starting", "name": app["name"]}
        self._tell(do="wake", app=app, endpoint=validate_loopback_url(endpoint), model=model)
        return True

    def rest(self) -> None:
        if self.helper is not None and self.helper.poll() is None:
            self._tell(do="rest")
        self.now = {"state": "idle"}

    def close(self) -> None:
        if self.helper is not None and self.helper.stdin is not None:
            try:
                self.helper.stdin.close()
            except OSError:
                pass


if __name__ == "__main__":
    _Helper().serve()
