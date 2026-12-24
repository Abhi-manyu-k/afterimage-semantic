"""Loopback-only OpenAI-compatible local LLM connector with honest fallback reporting."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterator

from .config import DEFAULT_LLM_ENDPOINT, validate_loopback_url


# Local servers that speak the OpenAI-compatible protocol on their default ports.
KNOWN_SERVERS = (
    ("LM Studio", "http://127.0.0.1:1234/v1"),
    ("Ollama", "http://127.0.0.1:11434/v1"),
    ("llama.cpp or MLX", "http://127.0.0.1:8080/v1"),
)
READS = 8192  # how much a model may hold in mind at once: enough for a letter and all that belongs with it
_THINK_RE = re.compile(r"<think>.*?(?:</think>|\Z)\s*", re.DOTALL)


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
        self._ollama: dict[str, bool] = {}
        self._plain: set[str] = set()

    def set_endpoint(self, endpoint: str, model: str = "") -> None:
        self.endpoint = validate_loopback_url(endpoint)
        self.preferred_model = (model or "").strip()

    def _lms_cli_present(self) -> bool:
        return (Path.home() / ".lmstudio" / "bin" / "lms").exists()

    def probe_status(self, timeout: float = 1.5) -> dict[str, Any]:
        """Probe loopback /models without sending any manuscript content."""
        safe_endpoint = validate_loopback_url(self.endpoint)
        lms_found = self._lms_cli_present()
        url = f"{safe_endpoint}/models"
        req = urllib.request.Request(url, method="GET", headers={"Accept": "application/json"})
        try:
            with _open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            payload = json.loads(raw) if raw else {}
            data = payload.get("data", []) if isinstance(payload, dict) else []
            models = [item.get("id", "") for item in data if isinstance(item, dict) and item.get("id")]
            # Ollama lists "name" as "name:latest". Without this, asking for one model could quietly get another.
            wanted = {self.preferred_model, f"{self.preferred_model}:latest"}
            selected = next((m for m in models if m in wanted), None) or next(iter(chat_models(models)), None)
            if selected:
                reason = f"Connected to local model server on loopback ({selected})."
                return {
                    "available": True,
                    "server_reachable": True,
                    "endpoint": safe_endpoint,
                    "models": models,
                    "selected_model": selected,
                    "preferred_model": self.preferred_model,
                    "lms_cli_found": lms_found,
                    "reason": reason,
                }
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
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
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
            except (urllib.error.URLError, OSError, ValueError, TypeError):
                return False
        return self._ollama[self.endpoint]

    def _send(self, model: str, messages: list[dict[str, str]], max_tokens: int, temperature: float, stream: bool, timeout: float) -> Any:
        """Ask for an answer without a long private think first: on a small computer that would use up the whole reply."""
        base = validate_loopback_url(self.endpoint)
        if self._is_ollama():
            url = f"{base.removesuffix('/v1')}/api/chat"
            body = {"model": model, "messages": messages, "stream": stream, "think": False,
                    "options": {"num_predict": max_tokens, "temperature": temperature, "num_ctx": READS}, **({"keep_alive": "2h"} if self.hold else {})}
            extra: dict[str, Any] = {}
        else:
            url = f"{base}/chat/completions"
            body = {"model": model, "messages": messages, "stream": stream, "max_tokens": max_tokens, "temperature": temperature}
            extra = {} if base in self._plain else {"reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}}

        def post(payload: dict[str, Any]) -> Any:
            return _open(urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                                headers={"Content-Type": "application/json", "Accept": "text/event-stream" if stream else "application/json"}), timeout=timeout)

        try:
            return post({**body, **extra})
        except urllib.error.HTTPError as exc:
            # Some servers refuse settings they don't know. Ask again without them, and remember.
            if not extra or exc.code not in (400, 422):
                raise
            self._plain.add(base)
            return post(body)

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 320,
        temperature: float = 0.5,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Attempt loopback chat completion; return explicit fallback metadata if unavailable."""
        status = self.probe_status(timeout=1.2)
        if not status["available"] or not status["selected_model"]:
            return {
                "used_llm": False,
                "engine_mode": "fallback_deterministic",
                "model_id": None,
                "fallback_reason": status["reason"],
                "text": None,
            }

        messages = [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}]
        try:
            with self._send(status["selected_model"], messages, max_tokens, temperature, False, timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            choices = [payload] if "message" in payload else payload.get("choices") or []
            if choices:
                text = (choices[0].get("message") or {}).get("content") or ""
                text = _THINK_RE.sub("", text).strip()
                if text:
                    return {
                        "used_llm": True,
                        "engine_mode": "local_llm",
                        "model_id": status["selected_model"],
                        "fallback_reason": None,
                        "text": text,
                    }
            return {
                "used_llm": False,
                "engine_mode": "fallback_deterministic",
                "model_id": None,
                "fallback_reason": "Local model returned an empty completion; using deterministic fallback.",
                "text": None,
            }
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            return {
                "used_llm": False,
                "engine_mode": "fallback_deterministic",
                "model_id": None,
                "fallback_reason": f"Local generation failed ({exc.__class__.__name__}); using deterministic fallback.",
                "text": None,
            }

    def stream(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 1200,
        temperature: float = 0.7,
        timeout: float = 180.0,
    ) -> Iterator[dict[str, Any]]:
        """Yield {"model"}, {"text"} pieces, then {"done"} or {"error"}. The first token may wait for a model to load."""
        status = self.probe_status(timeout=2.0)
        if not status["available"]:
            yield {"error": "no_model" if status["server_reachable"] else "no_server"}
            return
        yield {"model": status["selected_model"]}
        thinking = ThinkFilter()
        spoke = False
        try:
            with self._send(status["selected_model"], messages, max_tokens, temperature, True, timeout) as resp:
                for raw in resp:
                    data = raw.decode("utf-8", errors="replace").strip()
                    if data.startswith("data:"):
                        data = data[5:].strip()
                    elif not data.startswith("{"):
                        continue
                    if data == "[DONE]":
                        break
                    payload = json.loads(data)
                    if payload.get("error"):
                        yield {"error": "failed"}
                        return
                    choices = payload.get("choices") or [{}]
                    piece = payload.get("message") or choices[0].get("delta") or {}
                    text = thinking.feed(piece.get("content") or "")
                    if text:
                        spoke = True
                        yield {"text": text}
            rest = thinking.finish()
            if rest:
                spoke = True
                yield {"text": rest}
        except (urllib.error.URLError, OSError, ValueError):
            yield {"error": "interrupted" if spoke else "failed"}
            return
        yield {"done": True} if spoke else {"error": "empty"}
