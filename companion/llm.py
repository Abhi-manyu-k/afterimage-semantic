"""Loopback-only OpenAI-compatible local LLM connector with honest fallback reporting."""

from __future__ import annotations

import http.client
import json
import queue
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import urlsplit

from . import hardware
from .config import DEFAULT_LLM_ENDPOINT, WORDS_ONLY, validate_loopback_url


# Local servers that speak the OpenAI-compatible protocol on their default ports.
KNOWN_SERVERS = (
    ("LM Studio", "http://127.0.0.1:1234/v1"),
    ("Ollama", "http://127.0.0.1:11434/v1"),
    ("llama.cpp or MLX", "http://127.0.0.1:8080/v1"),
)
READS = 8192  # how much a model may hold in mind at once: enough for a letter and all that belongs with it
READS_SMALL = 4096  # the same on a small computer, where the memory is needed for everything else
SILENCE = 240  # seconds a model that is awake may take over its next word before we stop believing in it
_THINK_RE = re.compile(r"<think>.*?(?:</think>|\Z)\s*", re.DOTALL)


def loading(reads: int, small: bool) -> dict[str, Any]:
    """What Ollama settles when it loads a model. Asked with anything else, it throws the model out and loads it again, so
    waking the model and asking it something both use exactly these."""
    options: dict[str, Any] = {"num_ctx": reads}
    if small:
        options["num_batch"] = 256
        if hardware.is_apple_silicon():
            options["num_thread"] = hardware.perf_core_count()
    return options


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


# Ignore system proxies and refuse redirects: either could carry private writing off this machine.
_open = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect).open


def chat_models(models: list[str]) -> list[str]:
    """Servers list embedding models beside chat models; only the latter can hold a conversation."""
    return [m for m in models if not re.search(r"embed|rerank|bge-|minilm", m, re.IGNORECASE)]


def discover_servers() -> list[dict[str, Any]]:
    """Look for running local model servers without sending any writing."""

    def probe(item: tuple[str, str]) -> dict[str, Any] | None:
        status = LocalLLMClient(item[1]).probe_status(timeout=0.8)
        if not status["server_reachable"]:
            return None
        return {"name": item[0], "endpoint": item[1], "models": chat_models(status["models"])}

    with ThreadPoolExecutor(len(KNOWN_SERVERS)) as pool:
        return [found for found in pool.map(probe, KNOWN_SERVERS) if found]


class ModelSaid(Exception):
    """The model app answered, and the answer was no."""

    def __init__(self, status: int, detail: str = ""):
        super().__init__(detail or f"HTTP {status}")
        self.status, self.detail = status, detail


def why(detail: str) -> str:
    """Sort what a model app says went wrong into something that can be acted on."""
    said = detail.casefold()
    if re.search(r"more system memory|resource limitation|out of memory|insufficient memory|unable to allocate|failed to allocate|cannot allocate|not enough memory", said):
        return "memory"
    if re.search(r"model.{0,60}not found|no models? loaded|try pulling", said):
        return "no_model"
    return "failed"


def reason(raw: bytes) -> str:
    """The sentence inside a model app's error, whichever way it wraps it."""
    text = raw.decode("utf-8", errors="replace").strip()
    try:
        said = json.loads(text)["error"]
        return str(said.get("message") or said if isinstance(said, dict) else said)[:300]
    except (ValueError, KeyError, TypeError):
        return re.sub(r"<[^>]+>", " ", text)[:300].strip()


class _Call:
    """One question on its way to the model. It can be hung up on from anywhere, so that the computer stops working on
    an answer nobody is waiting for. It goes straight to this machine: no proxy, and no following redirects."""

    def __init__(self, url: str, timeout: float):
        at = urlsplit(url)
        kind = http.client.HTTPSConnection if at.scheme == "https" else http.client.HTTPConnection
        self.path = at.path
        self.line = kind(at.hostname or "127.0.0.1", at.port, timeout=timeout)
        self.sock: Any = None
        self.over = False

    def ask(self, body: dict[str, Any]) -> http.client.HTTPResponse:
        self.line.close()
        self.line.connect()
        self.sock = self.line.sock
        if self.over:
            raise OSError("hung up")
        self.line.request("POST", self.path, json.dumps(body).encode("utf-8"), {"Content-Type": "application/json"})
        reply = self.line.getresponse()
        if reply.status != 200:
            raise ModelSaid(reply.status, reason(reply.read(4000)))
        return reply

    def hang_up(self) -> None:
        self.over = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except (AttributeError, OSError):
            pass


def weigh(text: str) -> float:
    """About how many tokens a text takes. Scripts other than Latin cost a model far more per letter."""
    if text.isascii():
        return len(text) * 0.29
    plain = len(text.encode("ascii", "ignore"))
    return plain * 0.29 + (len(text) - plain) * 0.85


def fit(messages: list[dict[str, str]], room: float) -> list[dict[str, str]]:
    """Make a conversation small enough to be read whole. What the writer just asked, how to behave, and the end of the
    page (where the piece being asked about is) are kept; older talk goes first, then the middle of the page."""
    out = [dict(m) for m in messages]
    weights = [weigh(m["content"]) for m in out]
    total = sum(weights)
    while len(out) > 3 and total > room:
        total -= weights[1] + weights[2]
        del out[1:3]
        del weights[1:3]
    over = total - room
    if over > 0 and out:
        system = out[0]["content"]
        head, rest = system[:1900], system[1900:]
        while rest and over > -10:
            cut = 400  # always in the same places, so that a page that grew a little begins as it did before
            over -= weigh(rest[:cut])
            rest = rest[cut:]
        out[0]["content"] = f"{head}\n[…]\n{rest}"
    return out


class ThinkFilter:
    """Drop a reasoning model's <think> block from a stream, even when its tags arrive in pieces."""

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self.held = ""
        self.inside = False
        self.started = False

    def feed(self, text: str) -> str:
        self.held += text
        out = ""
        while self.held:
            tag = self.CLOSE if self.inside else self.OPEN
            at = self.held.find(tag)
            if at >= 0:
                if not self.inside:
                    out += self.held[:at]
                self.held = self.held[at + len(tag):]
                self.inside = not self.inside
                continue
            keep = next((n for n in range(len(tag) - 1, 0, -1) if self.held.endswith(tag[:n])), 0)
            ready = self.held[: len(self.held) - keep]
            self.held = self.held[len(self.held) - keep:]
            if not self.inside:
                out += ready
            break
        if not self.started:
            out = out.lstrip()
            self.started = bool(out)
        return out

    def finish(self) -> str:
        rest = "" if self.inside else self.held
        self.held = ""
        return rest


class LocalLLMClient:
    """Connect strictly to loopback local inference servers (e.g., LM Studio)."""

    def __init__(self, endpoint: str = DEFAULT_LLM_ENDPOINT, model: str = ""):
        self.endpoint = validate_loopback_url(endpoint)
        self.preferred_model = (model or "").strip()
        self.hold = False  # keep the model in memory between questions, because Afterimage will put it away itself
        self.keep = "2h"  # and for how long
        self.reads = READS
        self.small = False
        self.on_activity: Callable[[], None] | None = None
        self.before: Callable[[], Iterator[dict[str, Any]]] | None = None  # wakes the model, saying how that is going
        self.asked: deque[dict[str, Any]] = deque(maxlen=12)  # how long the last few answers took. Never what was said
        self.name_of: Callable[[str], str] | None = None  # what the model is called where it is loaded, if not that
        self._ollama: dict[str, bool] = {}
        self._plain: set[str] = set()
        self._probe_cache: tuple[float, dict[str, Any]] | None = None
        self._turn = threading.Lock()
        self._now: _Call | None = None
        self._waiting = 0  # how many answers somebody is waiting for or being given

    def set_endpoint(self, endpoint: str, model: str = "") -> None:
        self.endpoint = validate_loopback_url(endpoint)
        self.preferred_model = (model or "").strip()
        self._probe_cache = None

    def _lms_cli_present(self) -> bool:
        return (Path.home() / ".lmstudio" / "bin" / "lms").exists()

    def probe_status(self, timeout: float = 1.5, max_age: float = 0.0) -> dict[str, Any]:
        """Probe loopback /models without sending any manuscript content."""
        if max_age > 0 and self._probe_cache is not None:
            ts, cached = self._probe_cache
            if (time.monotonic() - ts) < max_age and cached.get("available"):
                return dict(cached)
        safe_endpoint = validate_loopback_url(self.endpoint)
        lms_found = self._lms_cli_present()
        url = f"{safe_endpoint}/models"
        req = urllib.request.Request(url, method="GET", headers={"Accept": "application/json"})
        try:
            with _open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            payload = json.loads(raw) if raw else {}
            data = payload.get("data", []) if isinstance(payload, dict) else []
            models = [item["id"] for item in data if isinstance(item, dict) and item.get("id") and not str(item["id"]).startswith(WORDS_ONLY)]
            # Ollama lists "name" as "name:latest". Without this, asking for one model could quietly get another.
            wanted = {self.preferred_model, f"{self.preferred_model}:latest"}
            selected = next((m for m in models if m in wanted), None) or next(iter(chat_models(models)), None)
            if selected:
                reason = f"Connected to local model server on loopback ({selected})."
                res = {
                    "available": True,
                    "server_reachable": True,
                    "endpoint": safe_endpoint,
                    "models": models,
                    "selected_model": selected,
                    "preferred_model": self.preferred_model,
                    "lms_cli_found": lms_found,
                    "reason": reason,
                }
                self._probe_cache = (time.monotonic(), dict(res))
                return res
            self._probe_cache = None
            reason = "Local server responded on loopback, but no model is currently loaded."
            return {
                "available": False,
                "server_reachable": True,
                "endpoint": safe_endpoint,
                "models": models,
                "selected_model": None,
                "preferred_model": self.preferred_model,
                "lms_cli_found": lms_found,
                "reason": reason,
            }
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, json.JSONDecodeError) as exc:
            self._probe_cache = None
            return {
                "available": False,
                "server_reachable": False,
                "endpoint": safe_endpoint,
                "models": [],
                "selected_model": None,
                "preferred_model": self.preferred_model,
                "lms_cli_found": lms_found,
                "reason": f"No local inference server reachable at {safe_endpoint} ({exc.__class__.__name__}). Using deterministic fallback.",
            }

    def _is_ollama(self) -> bool:
        """Ollama's own protocol can say how much to read and whether to think. Its OpenAI-style one can't."""
        if self.endpoint not in self._ollama:
            try:
                with _open(f"{self.endpoint.removesuffix('/v1')}/api/version", timeout=1.5) as resp:
                    self._ollama[self.endpoint] = "version" in json.loads(resp.read().decode("utf-8", errors="replace"))
            except urllib.error.HTTPError as no:
                # "No such address" is another app speaking, and stays true. Any other trouble may be Ollama still starting.
                if 400 <= no.code < 500 and no.code not in (408, 429):
                    self._ollama[self.endpoint] = False
                return False
            except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError, TypeError):
                return False
        return self._ollama[self.endpoint]

    def _body(self, model: str, messages: list[dict[str, str]], max_tokens: int, temperature: float) -> tuple[str, dict[str, Any], dict[str, Any]]:
        """Where to send a question, the question, and settings some servers refuse. No long private think first: on a
        small computer that would use up the whole reply."""
        base = validate_loopback_url(self.endpoint)
        if self._is_ollama():
            body = {"model": self.name_of(model) if self.name_of else model, "messages": messages, "stream": True, "think": False,
                    "options": {"num_predict": max_tokens, "temperature": temperature, **loading(self.reads, self.small)}, **({"keep_alive": self.keep} if self.hold else {})}
            return f"{base.removesuffix('/v1')}/api/chat", body, {}
        extra = {} if base in self._plain else {"reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}}
        return f"{base}/chat/completions", {"model": model, "messages": messages, "stream": True, "max_tokens": max_tokens, "temperature": temperature}, extra

    def busy(self) -> bool:
        """Whether an answer is being waited for or given. It counts from the asking, also while the model is still waking.
        Reading ahead doesn't count: nobody asked for that."""
        return self._waiting > 0

    def hang_up(self) -> None:
        """Stop whatever the model is answering now."""
        call = self._now
        if call:
            call.hang_up()

    def _fetch(self, model: str, messages: list[dict[str, str]], max_tokens: int, temperature: float, mail: "queue.SimpleQueue[Any]", call: _Call, body: dict[str, Any], extra: dict[str, Any]) -> None:
        """Runs beside the answer, so that the answer can say it is still waiting."""
        try:
            try:
                reply = call.ask({**body, **extra})
            except ModelSaid as no:
                # Some servers refuse settings they don't know. Ask again without them, and remember.
                if not extra or no.status not in (400, 422):
                    raise
                self._plain.add(validate_loopback_url(self.endpoint))
                reply = call.ask(body)
            for raw in reply:
                mail.put(raw)
            mail.put(None)
        except Exception as exc:  # whatever happened, the one waiting has to hear of it
            mail.put(exc)
        finally:
            call.line.close()

    def stream(
        self,
        messages: list[dict[str, str]],
        max_tokens: int | None = None,
        temperature: float = 0.7,
        timeout: float = SILENCE,
        polite: bool = False,
        _skip_before: bool = False,
        _selected_model: str | None = None,
        _ahead: bool = False,
    ) -> Iterator[dict[str, Any]]:
        """Yield {"model"}, {"text"} pieces, then {"done"} or {"error"}. While there is nothing to say yet, {"waiting"} comes
        every second with what is being waited for, so nobody has to guess and no connection goes quiet.

        There is one model and one writer, so there is one question at a time: a new one ends the one before. A `polite`
        one, which nobody is waiting for, never does that."""
        with self._turn:
            self._waiting += not _ahead
        try:
            yield from self._stream(messages, max_tokens, temperature, timeout, polite, _skip_before, _selected_model, _ahead)
        finally:
            with self._turn:
                self._waiting -= not _ahead

    def _stream(
        self, messages: list[dict[str, str]], max_tokens: int | None, temperature: float, timeout: float, polite: bool,
        _skip_before: bool, _selected_model: str | None, _ahead: bool,
    ) -> Iterator[dict[str, Any]]:
        if polite and self._now:
            yield {"error": "busy"}
            return
        if self.on_activity:
            self.on_activity()
        effective_max = (320 if self.small else 500) if max_tokens is None else max_tokens
        if not _skip_before:
            for step in self.before() if self.before else ():
                yield step
                if "error" in step:
                    return
        if _selected_model:
            model = _selected_model
        else:
            status = self.probe_status(timeout=2.0, max_age=5.0)
            if not status["server_reachable"]:
                # A computer that is short of memory can be slow to say hello. One that isn't there says so at once.
                status = self.probe_status(timeout=9.0)
            if not status["available"]:
                yield {"error": "no_model" if status["server_reachable"] else "no_server"}
                return
            model = status["selected_model"]
        yield {"model": model}
        url, body, extra = self._body(model, fit(messages, self.reads - effective_max - 160), 1 if _ahead else effective_max, temperature)
        call = _Call(url, timeout)
        with self._turn:
            earlier = self._now
            if not (polite and earlier):  # a question may have come while the model was waking
                self._now = call
        if polite and earlier:
            yield {"error": "busy"}
            return
        if earlier:
            earlier.hang_up()
        mail: "queue.SimpleQueue[Any]" = queue.SimpleQueue()
        threading.Thread(target=self._fetch, args=(model, messages, effective_max, temperature, mail, call, body, extra), daemon=True).start()
        thinking = ThinkFilter()
        began, first = time.monotonic(), 0.0
        finished = False
        note: dict[str, Any] = {"model": model, "ended": "left"}
        try:
            while True:
                try:
                    raw = mail.get(timeout=1.0)
                except queue.Empty:
                    waited = time.monotonic() - began
                    if not first and waited > timeout:
                        note["ended"] = "slow"
                        yield {"error": "slow"}
                        return
                    if not first:
                        yield {"waiting": "reading", "seconds": round(waited)}
                    continue
                if isinstance(raw, Exception):
                    raise raw
                if raw is None:
                    if call.over:
                        raise OSError("hung up")
                    if "/api/chat" in url and not finished:  # Ollama always says when it is done
                        raise http.client.IncompleteRead(b"")
                    break
                data = raw.decode("utf-8", errors="replace").strip()
                if data.startswith("data:"):
                    data = data[5:].strip()
                elif not data.startswith("{"):
                    continue
                if data == "[DONE]":
                    break
                payload = json.loads(data)
                finished = finished or bool(payload.get("done"))
                if payload.get("error"):
                    raise ModelSaid(200, reason(data.encode()))
                choices = payload.get("choices") or [{}]
                piece = payload.get("message") or choices[0].get("delta") or choices[0].get("message") or {}
                if payload.get("prompt_eval_count"):
                    note.update(read=payload["prompt_eval_count"], said=payload.get("eval_count", 0))
                text = thinking.feed(piece.get("content") or "")
                if text:
                    first = first or time.monotonic() - began
                    yield {"text": text}
            rest = thinking.finish()
            if rest:
                first = first or time.monotonic() - began
                yield {"text": rest}
            note["ended"] = "read ahead" if _ahead else "done" if first else "empty"
            yield {"done": True} if first or _ahead else {"error": "empty"}
        except ModelSaid as no:
            self._probe_cache = None
            note.update(ended=why(no.detail), detail=no.detail)
            yield {"error": "interrupted" if first else why(no.detail), "detail": no.detail}
        except (http.client.HTTPException, OSError, ValueError) as exc:
            self._probe_cache = None
            if call.over:
                note["ended"] = "replaced"
                yield {"error": "replaced"}
                return
            slow = isinstance(exc, TimeoutError) and not first
            note.update(ended="slow" if slow else "broke off", detail=exc.__class__.__name__)
            yield {"error": "interrupted" if first else "slow" if slow else "failed"}
        finally:
            call.hang_up()
            with self._turn:
                if self._now is call:
                    self._now = None
            if self.on_activity:
                self.on_activity()
            self.asked.append({**note, "first": round(first, 1), "took": round(time.monotonic() - began, 1), "at": time.strftime("%H:%M:%S")})

    def read_ahead(self, messages: list[dict[str, str]]) -> Iterator[dict[str, Any]]:
        """Have the model read before anything has been asked, so that the answer can start sooner. What it would say is
        thrown away. A real question ends this at once, and what had been read by then doesn't have to be read again.

        Only when Afterimage looks after the model. Otherwise opening the companion must not bring one in."""
        if self.hold:
            for step in self.stream(messages, polite=True, _ahead=True):
                if "text" not in step:
                    yield step

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 320,
        temperature: float = 0.5,
        timeout: float = 30.0,
        polite: bool = False,
        _skip_before: bool = False,
        _selected_model: str | None = None,
    ) -> dict[str, Any]:
        """The whole answer at once, or an honest account of why there isn't one. Waking the model counts towards `timeout`."""

        def without(reason: str, trouble: str = "") -> dict[str, Any]:
            return {"used_llm": False, "engine_mode": "fallback_deterministic", "model_id": None, "fallback_reason": reason, "text": None, "trouble": trouble}

        until = time.monotonic() + timeout
        said, model = "", None
        answer = self.stream(
            [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            max_tokens,
            temperature,
            timeout,
            polite,
            _skip_before=_skip_before,
            _selected_model=_selected_model,
        )
        try:
            for step in answer:
                said += step.get("text", "")
                model = step.get("model", model)
                if step.get("error") == "no_server":
                    return without(f"No local inference server reachable at {self.endpoint}. Using deterministic fallback.", "no_server")
                if step.get("error") == "no_model":
                    return without("Local server responded on loopback, but no model is currently loaded.", "no_model")
                if step.get("error") == "empty":
                    return without("Local model returned an empty completion; using deterministic fallback.", "empty")
                if step.get("error"):
                    return without(f"Local generation failed ({step['error']}); using deterministic fallback.", step["error"])
                if time.monotonic() > until and not said:
                    return without("The local model is still waking; using deterministic fallback.", "slow")
        finally:
            answer.close()
        text = _THINK_RE.sub("", said).strip()
        if not text:
            return without("Local model returned an empty completion; using deterministic fallback.", "empty")
        return {"used_llm": True, "engine_mode": "local_llm", "model_id": model, "fallback_reason": None, "text": text, "trouble": ""}
