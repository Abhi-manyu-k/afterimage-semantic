# Afterimage Companion

A private place to write every morning, with a companion that runs on your own Mac.

- **Today** opens on a dark sky with a line of your own waiting: what you wrote a year ago, where you stopped yesterday, a question you left open. As you write, the sun comes up. Finish the page and keep one line from it.
- **World** is the same sky, looking up. Every scrap you have already written is a star. Name someone and the stars about them gather into a constellation. One question at a time helps you find out who they are, where they live and what the story is; the moon grows as you work the story out.
- **Letters** is for a book told in what two people send each other: letters, postcards, emails, notes, playlists. Write any of them in any order. They stay loose until you want to arrange them, by dragging or by answering “which one does the reader open first?”, and then you can read them through from night to sunrise. If you are leaving something open on purpose, each piece can lean one way or the other, and the thread shows the balance.
- **Mornings** is your year as strips of sky, one for each morning you wrote. A short page is a dark sky, never a failure, and nothing counts streaks.
- **Book** is the manuscript studio: chapters, letters, notes, playlists, versions, and readings of the whole.
- **The companion** (`⌘J`) asks you things and quotes your own words back. It is told not to write for you, and it only ever talks to a model on this computer.

Everything stays on `127.0.0.1`. No accounts, no analytics, no web fonts, no hosted APIs.

## Install on a Mac

```sh
curl -fsSL https://raw.githubusercontent.com/abhi-manyu-k/afterimage-semantic/main/companion/mac/get.sh | bash
```

This puts Afterimage in Applications and opens it. Run it again to update; quit Afterimage first. If the Mac has no Python 3.10 or newer, a private copy is fetched with [uv](https://docs.astral.sh/uv/) into Afterimage's own folder and nothing else changes. Your writing is never touched.

## Run from this repository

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
- Never connects to email, music services, or hosted APIs. It reads Apple Notes or an Obsidian vault only when you choose **Bring in notes**, keeps only what you pick, and never changes the originals.
- Keeps the repository's existing classification research heads and pipelines completely outside the editorial path.

## Local Engines & Fallbacks

- **Embeddings**: Probes cached `sentence-transformers/all-MiniLM-L6-v2` with `local_files_only=True`. If unavailable, falls back to script-aware multilingual TF-IDF vectors (Unicode word tokens, 3–4 char n-grams, compact cross-script folding).
- **Companion model**: any OpenAI-compatible server on loopback. Off until you connect it. Non-loopback addresses, redirects and system proxies are refused. In Book, a post-generation guard also checks sketched replies against pieces that character could not know.

## Connect your companion

1. Start a local model app: LM Studio (turn on its local server), Ollama, or a llama.cpp or MLX server.
2. In Afterimage press `⌘,` and choose **Look for local models**, then pick one. Ports 1234, 11434 and 8080 are checked; **Use another address** covers the rest.

No model yet? With Ollama installed, **Get this companion** in the same place downloads one that suits Afterimage and connects it.

From then on the model starts and stops with Afterimage. If LM Studio or Ollama isn't running, it is started when the app opens and the model is loaded; when the app closes, quits or crashes, that is undone. Anything that was already running is left as it was. Turn this off in Settings. For llama.cpp, MLX and other servers, start them yourself.

Writing, afterimages, echoes, search and every question in World work without a model. With one, World can also ask a question again through your own notes, offer three what-ifs, find names in scripts without capital letters, and think out loud with you about anyone in the sky.

In Letters the companion is shown only what each question needs: the piece, the one it answers, how each of the two people writes, and the closest passages from the rest of your pages. How they write is counted from your own words, with the evidence for and against each word that this repository's earlier research used ([ear.py](ear.py)); nothing is trained and nothing leaves the Mac. A line it quotes in **Read it both ways** is shown only if it is really on the page.

## Bring in what you have

In **World**, choose **Bring in notes**:

- **Obsidian**: your vaults are found by themselves. Properties, comments and embeds are left out; links become names.
- **Apple Notes**: your Mac asks once whether Afterimage may control Notes. Locked and recently deleted notes are skipped. If you said no, change it in System Settings → Privacy & Security → Automation.
- **Files or a folder**: Markdown and plain text, or drop them on the window.
- **Paste**: put `---` on a line of its own between separate thoughts.

Nothing is ticked for you, and bringing the same scrap in twice makes one star.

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
| `⌘1` … `⌘5` | Today, World, Letters, Book, Mornings |
| `⌘J` | Companion |
| `Esc` | In World: back to the whole sky, then hide the question |
| `⌘K` | Find any page, piece or command |
| `⌘↩` | Finish the page, keep an answer in World, or fold a letter away |
| `⌘,` | Settings |
| `⌘S` `⌘B` `⌘.` | In Book: save a version, show chapters, focus |

Off a Mac, use `Ctrl`.

## Where your writing lives

Morning pages are in `journal.sqlite3` and each book, with its world, in `projects/`, both inside the data folder above. A copy of the journal and of the open book is made in `backups/` on each day you open the app, and the last 14 of each are kept. `⌘K` → **Export your world** saves everything in it as one readable document. Earlier wording of a page is under `⌘K` → **Earlier versions of this page**. Exports go to `~/Downloads` and never replace an existing file. The day turns over at 3 am, so a late night still counts as the evening before.

## Tests

```sh
python3 -m unittest discover -s companion/tests -v
```
