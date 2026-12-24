"""Loopback-only OpenAI-compatible local LLM connector with honest fallback reporting."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .config import DEFAULT_LLM_ENDPOINT, validate_loopback_url


class LocalLLMClient:
    """Connect strictly to loopback local inference servers (e.g., LM Studio)."""

    def __init__(self, endpoint: str = DEFAULT_LLM_ENDPOINT, model: str = ""):
        self.endpoint = validate_loopback_url(endpoint)
        self.preferred_model = (model or "").strip()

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
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            payload = json.loads(raw) if raw else {}
            data = payload.get("data", []) if isinstance(payload, dict) else []
            models = [item.get("id", "") for item in data if isinstance(item, dict) and item.get("id")]
            selected = self.preferred_model if self.preferred_model in models else (models[0] if models else None)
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

        safe_endpoint = validate_loopback_url(self.endpoint)
        body = json.dumps(
            {
                "model": status["selected_model"],
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "max_tokens": max_tokens,
                "temperature": temperature,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{safe_endpoint}/chat/completions",
            data=body,
            method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            choices = payload.get("choices") or []
            if choices:
                text = (choices[0].get("message") or {}).get("content", "")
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
