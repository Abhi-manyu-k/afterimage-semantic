"""Runtime paths, loopback security guards, and bounded capacity constants."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlparse

APP_NAME = "Afterimage Companion"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_LLM_ENDPOINT = "http://127.0.0.1:1234/v1"
WORDS_ONLY = "afterimage-words-only/"  # how Ollama lists what keeper.words_only() makes
MAX_ACTIVE_CANDIDATES = 24
MAX_PREFERENCE_RULES = 50
MAX_EXAMPLES_PER_RULE = 20
MAX_CONTEXT_CHARS = 8000
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DATA_SUBDIRS = ("projects", "backups", "logs", "demo", "reports")
DEFAULT_PROJECT_NAME = "default"
SCHEMA_VERSION = "1.0"


def _default_data_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "afterimage-companion"


def get_data_dir(override: Path | str | None = None) -> Path:
    """Resolve and create the private data directory outside the git repo."""
    if override is not None:
        root = Path(override).expanduser().resolve()
    elif env_dir := os.environ.get("AFTERIMAGE_COMPANION_DATA_DIR"):
        root = Path(env_dir).expanduser().resolve()
    else:
        root = _default_data_dir().expanduser().resolve()

    root.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass

    for name in DATA_SUBDIRS:
        sub = root / name
        sub.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(sub, 0o700)
        except OSError:
            pass
    return root


def validate_loopback_url(url: str) -> str:
    """Reject any non-loopback endpoint so manuscript data never leaves this machine."""
    raw = (url or "").strip()
    if not raw:
        raise ValueError("Endpoint URL must not be empty.")
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"Unsupported URL scheme {parsed.scheme!r}; only http/https on loopback are allowed.")
    host = (parsed.hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        raise ValueError(
            f"Refusing non-loopback host {host!r}. Only local loopback hosts (127.0.0.1, localhost, ::1) are allowed."
        )
    return raw.rstrip("/")


def sanitize_project_name(name: str) -> str:
    """Validate project identifiers used for SQLite filenames."""
    cleaned = (name or "").strip()
    if not cleaned:
        raise ValueError("Project name cannot be empty.")
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
    if any(ch not in allowed for ch in cleaned) or len(cleaned) > 64:
        raise ValueError("Project name must be 1-64 characters using letters, digits, hyphens, or underscores.")
    return cleaned
