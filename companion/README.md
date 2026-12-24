# Afterimage Companion

A private place to write every morning, with a companion that runs on your own Mac.

- **Today** opens on a dark sky with a line of your own waiting: what you wrote a year ago, where you stopped yesterday, a question you left open. As you write, the sun comes up. Finish the page and keep one line from it.
- **Mornings** is your year as strips of sky, one for each morning you wrote. A short page is a dark sky, never a failure, and nothing counts streaks.
- **Book** is the manuscript studio: chapters, letters, notes, playlists, versions, and readings of the whole.
- **The companion** (`⌘J`) asks you things and quotes your own words back. It is told not to write for you, and it only ever talks to a model on this computer.

Everything stays on `127.0.0.1`. No accounts, no analytics, no web fonts, no hosted APIs.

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
- **Companion model**: any OpenAI-compatible server on loopback. Off until you connect it. Non-loopback addresses, redirects and system proxies are refused. In Book, a post-generation guard also checks sketched replies against pieces that character could not know.

## Connect your companion

1. Start a local model app: LM Studio (turn on its local server), Ollama, or a llama.cpp or MLX server.
2. In Afterimage press `⌘,` and choose **Look for local models**, then pick one. Ports 1234, 11434 and 8080 are checked; **Use another address** covers the rest.

Writing, afterimages, echoes and search all work without a model.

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

### Shortcuts

| Keys | |
|---|---|
| `⌘1` `⌘2` `⌘3` | Today, Mornings, Book |
| `⌘J` | Companion |
| `⌘K` | Find any page, piece or command |
| `⌘↩` | Finish the page |
| `⌘,` | Settings |
| `⌘S` `⌘B` `⌘.` | In Book: save a version, show chapters, focus |

Off a Mac, use `Ctrl`.

## Where your writing lives

Morning pages are in `journal.sqlite3` and each book in `projects/`, both inside the data folder above. A copy of the journal is made in `backups/` on each day you open the app, and the last 14 are kept. Earlier wording of a page is under `⌘K` → **Earlier versions of this page**. Exports go to `~/Downloads` and never replace an existing file. The day turns over at 3 am, so a late night still counts as the evening before.

## Tests

```sh
python3 -m unittest discover -s companion/tests -v
```
