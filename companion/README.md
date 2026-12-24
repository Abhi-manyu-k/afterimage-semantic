# Afterimage Companion

A private, loopback-only writing companion built inside `companion/` with isolated dependencies and zero external network access.

## Start

```sh
./companion/run.sh
```

Or run directly with Python:

```sh
python3 -m companion --port 8765
```

- Listens strictly on `127.0.0.1`.
- Stores all manuscripts, databases, backups, logs, and reports outside this repository:
  - macOS: `~/Library/Application Support/Afterimage Companion/`
  - Linux: `${XDG_DATA_HOME:-~/.local/share}/afterimage-companion/`
  - Override: `AFTERIMAGE_COMPANION_DATA_DIR=/path/to/private/dir`
- New projects start blank (`default`).
- Never connects to email, notes, music services, or hosted APIs.
- Keeps the repository's existing classification research heads and pipelines completely outside the editorial path.

## Local Engines & Fallbacks

- **Embeddings**: Probes cached `sentence-transformers/all-MiniLM-L6-v2` with `local_files_only=True`. If unavailable, falls back to script-aware multilingual TF-IDF vectors (Unicode word tokens, 3–4 char n-grams, compact cross-script folding).
- **Generation**: Probes an OpenAI-compatible loopback server (default `http://127.0.0.1:1234/v1`, e.g. LM Studio). Non-loopback URLs are rejected. Local generation is **off by default** (`llm_enabled: false`) so offline search works independently; when enabled, a post-generation epistemic guard checks replies against shielded/future pieces.

## macOS App Quick Start

Build a double-clickable `Afterimage.app` into `~/Applications/`:

```sh
python3 -m venv companion/.venv
companion/.venv/bin/pip install -r companion/requirements.txt
# Optional: native Cocoa WebKit window (otherwise opens a chromeless browser window):
companion/.venv/bin/pip install pywebview
# Optional: offline cached embeddings (independent of local LLM):
# companion/.venv/bin/pip install sentence-transformers
./companion/mac/build_mac_app.sh
open ~/Applications/Afterimage.app
```

To use an alternate offline-cached multilingual embedding model without editing code:

```sh
AFTERIMAGE_EMBEDDING_MODEL="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2" ./companion/run.sh
```

To connect LM Studio on loopback, start `lms server start --port 1234`, open **Companion → Learning → Local Companion Model**, click **Test & Save**, and opt in via the checkbox.

### Shortcuts
- `⌘.` (or `Ctrl+.`) — Focus / Paper mode (`Esc` to exit)
- `⌘\` (or `Ctrl+\`) — Toggle Companion drawer
- `⌘B` (or `Ctrl+B`) — Toggle manuscript outline
- `⌘⇧S` (or `Ctrl+Shift+S`) — Save deliberate revision checkpoint

## Tests

```sh
python3 -m unittest discover -s companion/tests -v
```
