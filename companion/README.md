# Afterimage Companion

A private place to write every morning, with a companion that runs on your own Mac.

- **Today** opens on a dark sky with a line of your own waiting: the page you left in the middle, what you wrote a year ago, a question you left open. As you write, the sun comes up. Finish the page and keep one line from it, and leave yourself a line for tomorrow: it is the first thing you see in the morning, and stays until you have written.
- **World** is who and what is in your book. Names are on the left. In the middle is what puts them together, always as a line of your own: a sentence that has them both, an answer about one that names the other, a letter from one that mentions the other. Click a line to see it where you wrote it. Nothing is joined without a line to show for it. Pages you write in Pieces count by themselves, a letter you began in Notes and finished here counts once, and a new name in one is pointed out once, for you to say what it is. If two people write to each other, they come first, side by side and each in their own hand: how each of them writes, what they say about themselves, what the other says about them, and what one of them never brings up. All of it is copied or counted from your pages, never guessed. **Build on it** asks you one question about that one line, and keeps your answer under it; the × says a line is not a trait after all. One question at a time, often about a line of your own, helps you find out who they are, where they live and what the story is. People who are both in the book and never yet on a page together are listed too, in case that is a scene. **Graph** draws the same connections as a picture: hover over a name to see who it touches, click a line between two names to read the sentences behind it, drag a name to put it where you want it. It holds still, and it looks the same the next time you open it. Your pages can be shown in it too. What you answer comes back under the page whenever you write about them, and your companion is told it too.
- **Pieces** is for a book that doesn't arrive in order. Write a scene, a list, a letter, one good line. A piece is a plain page unless you say otherwise; it can also be a letter, postcard, email, note or playlist, and can change its mind without losing a word. Pieces stay loose until you want to arrange them, by dragging or by answering “which one does the reader open first?”, and then you can read them through from night to sunrise. If two people write to each other in it, name them and each gets a hand of their own. If you are leaving something open on purpose, each piece can lean one way or the other, and the thread shows the balance. What it offers you to write next often comes from your own loose ends: something you put off, changed the subject from, never said, or stopped in the middle of. Follow one, leave it loose, or see them all. They are found by the way you put things, without the companion.
- **Mornings** is your year as strips of sky, one for each morning you wrote. A short page is a dark sky, never a failure, and nothing counts streaks.
- **Book** is the manuscript studio: chapters, letters, notes, playlists, versions, and readings of the whole. A letter is headed by who it is from and to, an email by its subject, and nothing needs a title: a page without one goes by its first sentence. Dates are understood as you write them (03.11.2026, 3 November 2026, November 2026) and put the pages in order of time; day comes before month.
- **What you cut** is at the foot of a page in Today and in Pieces, and in `⌘K` everywhere. Lines you took out are found by themselves, newest first, and go back exactly where they stood with one click. Lines you only moved, reworded or caught half typed are not among them. Below them is how the whole page read before.
- **Listen** reads a page to you with a voice that is already on your Mac, and lights the sentence it is reading. Each person who writes can have a voice of their own. Click into the page to change a word; **Carry on** goes on from there. The space bar pauses, `←` and `→` go a sentence back and on. macOS has better voices than the ones it comes with: System Settings → Accessibility → Spoken Content → System Voice → Manage Voices.
- **The companion** (`⌘J`) asks you things and quotes your own words back. It is told not to write for you, and the model is always one on this computer.

Your pages never leave the Mac. No accounts, no analytics, no web fonts, no hosted models. The app reaches the internet for two things, each only when you ask: downloading a model, and looking a few words up on Wikipedia (below).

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
- Never connects to email, music services, or hosted models. It reads Apple Notes or an Obsidian vault only when you choose **Bring in notes**, keeps only what you pick, and never changes the originals.
- Keeps the repository's existing classification research heads and pipelines completely outside the editorial path.

## Local Engines & Fallbacks

- **Embeddings**: Probes cached `sentence-transformers/all-MiniLM-L6-v2` with `local_files_only=True`. If unavailable, falls back to script-aware multilingual TF-IDF vectors (Unicode word tokens, 3–4 char n-grams, compact cross-script folding).
- **Companion model**: any OpenAI-compatible server on loopback. Off until you connect it. Non-loopback addresses, redirects and system proxies are refused. In Book, a post-generation guard also checks sketched replies against pieces that character could not know.

## Connect your companion

1. Start a local model app: LM Studio (turn on its local server), Ollama, or a llama.cpp or MLX server.
2. In Afterimage press `⌘,` and choose **Look for local models**, then pick one. Ports 1234, 11434 and 8080 are checked; **Use another address** covers the rest.

No model yet? With Ollama installed, **Get this companion** in the same place downloads one that fits the Mac’s memory and connects it.

Afterimage opens on the page, with the cursor in it. Everything else comes in behind it, and keys pressed while the window is still opening are typed into the page.

No model starts when Afterimage opens. The model wakes when you open the companion with `⌘J`, or press something in teal that asks it, and not before. If LM Studio or Ollama isn't running, it is started then; when the app closes, quits or crashes, that is undone. Anything that was already running is left as it was. Turn this off in Settings. For llama.cpp, MLX and other servers, start them yourself.

Loading can take a minute or more the first time. With 8 GB of memory or less, it gives the memory back ten minutes after you stop. Everything else works while it loads. You can ask straight away: the question waits and says how long it has been.

If it can't come, it says why. When the Mac is short of memory, close a browser or another big app and press **Try again**, or choose **Use a lighter one** for a model about half the size, which is quicker but reads less closely. **Copy the details** puts what happened on the clipboard for whoever is helping you: the memory in this Mac, what was tried and the model app's last messages. Nothing you wrote is in it.

Writing, afterimages, echoes, search and every question in World work without a model. With one, World can also ask a question again through your own notes, offer three what-ifs, find names in scripts without capital letters, and think out loud with you about anyone in it.

In Pieces you can ask about one page or about everything at once: what to write next, what keeps coming back, who hasn't been shown yet, which two pages belong together. The companion is shown only what each question needs: the piece, the one it answers, what you have decided in World about whoever is in it, how each of two people writes, and the closest passages from the rest of your pages. How they write is counted from your own words, with the evidence for and against each word that this repository's earlier research used ([ear.py](ear.py)). Anything it puts in quotation marks is checked against your page: a line it misremembers is put right, and one that isn't there loses its marks.

**Looking things up.** When you ask your companion about something in the real world and it isn't sure, it can suggest a few words to look up. You see the exact words, can change them, and nothing is sent until you press the button. Then only those words go to Wikipedia. You can also type “look up” and the words yourself, or turn it all off in Settings.

## The listener

The talking model comes from elsewhere. The listener is this repository's own: the same frozen SmolLM2-135M its experiments are built on, read at one layer and turned by the same partial whitening ([listener.py](listener.py)). It can't talk. It hears which of your passages belong together, so that the companion is shown the right ones, and it needs no training: the more you write, the more it has to go on.

It is a 271 MB download, checked against the hashes in `sources.json`, and it runs in plain numpy on the Mac. The installer fetches it, or **Settings → Let it listen** does. Without it the app matches words instead, and everything still works.

What was measured, on passages from five authors it had never been tuned on: asked for four related passages out of 30, matching words finds the one next door 57% of the time, and words with the listener 65%. It can also tell two real authors apart by sound about nine times in ten. Two people invented by one writer are much harder: on a small made-up set it was right 5 times in 9 and sometimes sure when wrong. So it says nothing about whose voice a letter is in until it has placed nine in ten of your own signed letters correctly.

## Bring in what you have

In **World**, choose **Bring in notes**:

- **Obsidian**: your vaults are found by themselves. Properties, comments and embeds are left out; links become names.
- **Apple Notes**: your Mac asks once whether Afterimage may control Notes. Locked and recently deleted notes are skipped. If you said no, change it in System Settings → Privacy & Security → Automation.
- **Files or a folder**: Markdown and plain text, or drop them on the window.
- **Paste**: put `---` on a line of its own between separate thoughts.

Nothing is ticked for you, and bringing the same scrap in twice keeps one.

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
| `⌘1` … `⌘5` | Today, World, Pieces, Book, Mornings |
| `⌘J` | Companion |
| `Esc` | In World: close what is open, then hide the question |
| `⌘K` | Find any page, piece or command |
| `⌘↩` | Finish the page, keep an answer in World, or fold a piece away |
| `⌘,` | Settings |
| `⌘S` `⌘B` `⌘.` | In Book: save a version, show chapters, focus |

Off a Mac, use `Ctrl`.

## Where your writing lives

Morning pages are in `journal.sqlite3` and each book, with its world, in `projects/`, both inside the data folder above. A copy of the journal and of the open book is made in `backups/` on each day you open the app, and the last 14 of each are kept. Before a new version of Afterimage opens your writing for the first time, everything is also copied to `backups/before-<version>/`. To go back to such a copy, quit Afterimage and put its files where the current ones are. `⌘K` → **Export your world** saves everything in it as one readable document. What you cut, and how a page read before, is under **What you cut**. Exports go to `~/Downloads` and never replace an existing file. The day turns over at 3 am, so a late night still counts as the evening before.

## Tests

```sh
python3 -m unittest discover -s companion/tests -v
```
