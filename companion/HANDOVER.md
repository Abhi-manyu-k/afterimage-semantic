# Afterimage Companion (v0.14.0) — UI & Engineering Handover

A private, loopback-only writing companion built inside `companion/` with isolated dependencies, a zero-build frontend, and a standalone macOS `.app` launcher.

---

## 1. Scope & Privacy Boundary

- **What lives in this public repo (`companion/`):** Generic application code, zero-build UI (`companion/static/`), macOS launcher & one-click installer scripts (`companion/mac/`), documentation, and synthetic premise-free unit tests (`companion/tests/test_companion.py`).
- **What stays strictly outside Git:** Manuscripts, SQLite databases, backups, logs, embeddings caches, evaluation corpora, blind rating sheets, and screenshots.
  - macOS default data dir: `~/Library/Application Support/Afterimage Companion/`
  - Linux default data dir: `${XDG_DATA_HOME:-~/.local/share}/afterimage-companion/`
  - Override any platform: `AFTERIMAGE_COMPANION_DATA_DIR=/path/to/private/dir`
- **Root research repo isolation:** Files at the repository root (`4d3f8a0`) are untouched. The old research classification modules and heads are **never imported** by `companion/`. `listener.py` and `ear.py` carry over the method, rewritten without torch.
- **What leaves the computer:** nothing by itself. `lookup.py` sends the words in the box to Wikipedia when the button is pressed; `listener.py` and Ollama download a model when asked (the installer asks for the listener).
- **Default project:** Every fresh data dir opens on a blank `default` project (`0` chapters, `0` pieces).

---

## 2. UI Refinement Guide (Zero-Build Frontend)

No bundler, Node toolchain, or build step is required. Edit files in `companion/static/` and refresh the browser (or restart `Afterimage.app`).

### Fast Edit-and-Refresh Loop
```sh
./companion/run.sh --port 8765
# Open http://127.0.0.1:8765, edit companion/static/*, refresh.
# When finished, rebuild your local Mac app bundle:
./companion/mac/build_mac_app.sh
```

### Frontend File Map
| File | Responsibility |
|---|---|
| `static/index.html` | The shell (`#sky`, `#chrome`), five rooms (`#today`, `#world`, `#letters`, `#book`, `#mornings`), `#margin` (the companion beside a page) and the dialogs. |
| `static/app.css` | Palette, type, shell, Today, Mornings, dialogs. Two lights: `body[data-light="night"\|"day"]`. |
| `static/book.css` | The Book room. Its older token names are mapped onto the palette at the top of the file. |
| `static/world.css` | The World room, its panel, and the dialogs for naming and bringing notes in. |
| `static/letters.css` | The Pieces room (`letters` everywhere in the code), and every kind of paper in it. Papers are sized in `em`, so one drawing serves the page being written and the small ones in the pile. |
| `static/js/main.js` | Rooms, shortcuts, the `⌘K` command list, startup. |
| `static/js/today.js` | The daily page: saving, drafts, sunrise, caret following, selection bar, finishing, versions. |
| `static/js/sky.js` | The sky as one WebGL shader. The date seeds its colours, so a day always looks like itself. Also draws the Mornings strips and the saved picture. `up.tilt` turns it into the plain night behind World. |
| `static/js/sky-worker.js` | Where the sky is really painted: a worker with the canvas handed over to it, so no key waits for a cloud. `sky.js` paints on the page itself where a web view can't do that (`Here` and `Away`). |
| `static/js/city.js` | Draws the old city on the horizon once, as three rows of roofs plus lamps, and hands it to `sky.js` as a texture. On 8 GB it is drawn at half the size. The hills, and a plain sky that needs no graphics chip at all, are the other choices in Settings. |
| `static/js/letters.js`, `sheets.js` | The Pieces room, and how each form (page, letter, postcard, email, note, playlist) looks. |
| `static/js/world.js` | World: the names (left), the lines that put them together (middle), the guide with one question at a time, and the side panel. |
| `static/js/graph.js` | World as a graph, in plain SVG. `settle()` places the names the same way every time from the same start, then stops: nothing is drawn unless something is moved. Where each name ended up, or was dragged to, is kept in `localStorage` for each book. Names settle before pages, so showing the pages moves nobody. |
| `static/js/gather.js` | Bringing notes in. |
| `static/js/note.js` | The line left for the next time: asked for, kept, and shown on its own piece. |
| `static/js/versions.js` | “What you cut”, shared by Today, Pieces and Book. A line goes back in as if typed, so `⌘Z` takes it out again. |
| `static/js/listen.js` | A page read aloud with the Mac's own voices (`speechSynthesis`, only those marked local). One sentence at a time, because WebKit loses the end of long ones and forgets to say when it is done: a watch moves on by itself. |
| `static/js/paper.js` | A plain textarea plus a hidden twin that measures where characters sit. |
| `static/js/talk.js` | The conversation with the local model, shared by every room, the box for looking things up, and the state of the model as it wakes. `TROUBLE` holds what is said for each way it can fail; `askFor` shows any single answer (an opening, a what-if) with the same waiting, Stop and Try again. |
| `static/js/mornings.js`, `palette.js`, `settings.js`, `util.js` | As named. |
| `static/js/book.js` | The manuscript studio. |
| `static/fonts/` | Newsreader, Tiro Devanagari Hindi, and for Pieces La Belle Aurore, Nothing You Could Do, Courier Prime and Kalam (Devanagari only), all under the SIL Open Font License (texts included). |

### Ideas the design rests on
- **The sun belongs to the writer, the companion is its complement.** Amber (`--sun`) marks the writer's light; blue-green (`--echo`) marks anything the past or the companion says. Keep them apart.
- **The page is never judged.** No streaks, no red, no scores. A short morning is a dark sky.
- **Writing clears the room.** `body.writing` fades everything but the words until the pointer moves.
- **The companion does not write the page.** Its replies are never inserted into the text. Choosing a what-if makes it the question; the answer is still the writer's.
- **No form is the right one.** A piece starts as a plain page. Prompts mostly name no form, never come from the same sort twice running, and step back from whatever the last few pieces were (`next_spark`).
- **Loose pieces are ordinary pieces.** They live in the open book with a few extra details in `letter_notes`, so everything in Book works on them. Loose ones sit in a last chapter that is left out of the reading order.
- **The city says nothing.** It has no labels, nothing to click and nothing that moves except lamps. It is there to look at and forget.
- **World asks, and shows its evidence.** One question is on screen, always with a way to pass. Two names are joined only by a line of the writer's own, and the line is what is shown (`World.threads`). Up to 0.9.0 this was a sky of stars and constellations; it was pretty and said nothing. The graph in 0.10.0 is the same threads in another shape: every line in it opens the sentences behind it.
- **The two are described by their own lines.** What stands first in World about two correspondents is copied from the pages or counted in them (`portrait.py`). There are no adjectives of ours, no model, and nothing is a trait that the writer says isn't.
- **Nothing cut is gone.** An earlier version is kept whenever a line's worth of words went, by what went and not by the length (`pages.lost`), so writing over a passage keeps it too.
- **A page is called what it says.** Nothing asks for a title. `pages.called()` gives a page its title, its subject or its first sentence, and every list uses it. A letter is headed by its two people.
- **The app opens as a page, not as a model.** Nothing of the companion starts before `⌘J` or a button that asks it something.

### Rules worth keeping
- Never wait on the network before keeping words: `today.js` puts a draft in `localStorage` on every keystroke, then saves after 500 ms.
- The first page is typeable before any module has run: the script at the end of `#today` in `index.html` fills it in from `#given`, puts the cursor there and keeps drafts. `main.js` takes over through `window.early()`. Nothing that makes the page wait belongs before that script.
- A room is asked for with `latest(path)`, which gives back the very same object when nothing has changed, and a room redraws only when it is given another one. Whatever is drawn twice should look at that first.
- Saving never re-reads the book. `touch()` marks a piece, and whoever needs its facets or vectors works them out then.
- In `book.js`, `flushAutosave` reads the piece id and its text together, and runs before any change of piece. Splitting those loses words.
- The browser reveals the caret by itself on each key, which cancels native smooth scrolling. `followCaret` drives its own.
- In World, every name and every line is a real button, so it works without a mouse.
- Dialogs used by more than one room live outside `<main>`.
- The sky and the stars rest a few seconds after the last movement and stay still while the companion is loading or answering (`body.asking`). Nothing on the page animates forever, and nothing uses `backdrop-filter`: both made the whole window redraw, and on a small Mac the model needs the same graphics chip.
- The rooms are shown once, all together, when the first one is ready and its fonts are in. Showing parts as they arrive is what made the start jarring.
- `⌘J` only slides the panel. It must not rebuild the page beneath it.
- The watch on the model's state never ends on a failed check. In 0.8 one lost reply left “waking up” there for good.
- Keep `"Afterimage Companion"` in `<meta name="description">`, and load nothing from another host. Tests check both.

### How it opens
`launch_mac.py` starts listening, then opens the window and the books side by side. `door.py` answers for the page and the static files by itself, with nothing but the standard library, the journal and the open book; FastAPI and the rest are brought in once the page says it is there (`POST /api/awake`), and any other request waits for them. The names of static files carry a stamp of their contents (`/static/~stamp/…`), so the web view keeps them for good and an update is never mixed with the version before. Keys pressed before the page is there are held (`_Keys`) and typed into it in order; ⌘ keys go through. If the start fails, the window says why.

`kept.py` is why the rooms are quick: a result is kept until SQLite's `data_version` says that anything was written, by this process or another. There is nothing to invalidate by hand.

### The Mac window
`mac/launch_mac.py` lets the page run behind the traffic lights and then adds `native-mac` to `<html>`, which pads Book's bar and turns on the drag areas (`.pywebview-drag-region`). If that fails, the ordinary title bar stays. The page reports unsaved words through `pywebview.api.unsaved()`, and closing waits up to two seconds for them.

A Mac's Python is an app of its own, so Stage Manager showed its rocket even though the Dock had been given our picture. `build_mac_app.sh` puts a link to that Python inside the bundle and opens the app through it, which makes it Afterimage to the Mac. The link is only kept if the Mac itself confirms the name. WebKit's storage and the window's size are filed under the app's name, so they are copied across once. The launcher leaves a mark (`.opening`) that `_page_is_up()` takes away; a mark that is still there next time means that way never reached a page, and the app opens as plain Python until the next install. **Tested with stand-ins and against CPython's own path rules, not yet on a real Mac.**

---

## 3. Backend Module Map

| File | Role |
|---|---|
| `companion/__init__.py` | Package version (`__version__ = "0.14.0"`). |
| `companion/__main__.py` | CLI server entrypoint (`python3 -m companion --port 8765`). |
| `companion/config.py` | OS-specific private data dir, project name sanitization, `MAX_ACTIVE_CANDIDATES = 24`, strict `validate_loopback_url()`. |
| `companion/db.py` | SQLite WAL schema (`chapters`, `pieces`, `piece_revisions`, `playlist_tracks`, `extracted_claims`, `structural_facets`, `embeddings`, `connections_log`, `reply_drafts`, `learning_evidence`, `preference_rules`, `project_settings`), blank `default` init, `llm_enabled: False` default, undo stack, chronology builder. |
| `companion/door.py` | The front door: the first page with today's words in it, static files, and the wait for the rest. |
| `companion/lent.py` | Open connections to a book or the journal, lent for one call at a time and taken back. A save in progress always finishes, even while the book is being closed. |
| `companion/kept.py` | Results kept until the database changes, and answers of "nothing new" (304) to a page that has the last one. |
| `companion/journal.py` | Morning pages, earlier wording, conversations, app settings and daily backups in `journal.sqlite3`, apart from every book. |
| `companion/safety.py` | Copies every database to `backups/before-<version>/`, reads each copy back, and only then lets a new version open them. |
| `companion/pages.py` | What a page is called when it has no title, and how a date written in words or numbers is read (`read_when`: day before month, and nothing guessed when there is no year). |
| `companion/muse.py` | Afterimages, openings, echoes, the line to keep, and the companion's instructions. |
| `companion/daily_api.py` | Routes for all of the above, search, model discovery, and writing exports to disk. |
| `companion/world.py` | One book's world: scraps, figures, links and answers (`world_*` tables in the book's database), names found in the text, and `next_step()`, which picks the one thing to ask now. The questions are in `QUESTIONS`, with those about the writer's own sentences in `OWN_LINE`. `threads()` finds the lines that put two names together, and `TOGETHER` holds what is asked about them. Pages from Pieces are read where they are and never copied (`pieces()`, `on_page()`, `settle()`). `Again` finds notes that became a page: they share enough runs of three words, however much was rewritten since. The page counts, and the note only for whoever is no longer on it; nothing is deleted, and without the page the note counts again. |
| `companion/world_api.py` | Routes for World and import, and what the model is asked there. Names from the model are kept only when they are verbatim in the notes. |
| `companion/letters.py` | The Pieces room: every piece, two people if there are any, what is loose and what is placed, what to write next (`next_spark`), and what the companion is shown (`as_text`). |
| `companion/portrait.py` | The two who write to each other: how each writes, and the lines that say what they are like, found by turns of phrase. A line keeps its key while its words stay the same; the key is the one the guide uses, so nothing is asked twice. |
| `companion/cuts.py` | The lines that are no longer on a page, from the versions kept of it, and the exact place each goes back to. Reworded, moved and half-typed lines are left out. |
| `companion/ends.py` | Loose ends: what the writer put off, turned away from, never said or stopped halfway, found by turns of phrase and never by a model. `of()` reads a text once and keeps the answer; `ASKS` holds the questions. `World.loose_ends()` collects them, `Letters.loose_ends()` leaves out what was followed (a piece with that `spark`) or left alone (`let_be`). World's guide, Pieces, the list behind “All … loose ends” and the blank morning page all use them. |
| `companion/letters_api.py` | Routes for Pieces and the questions asked of the model there. Each question names the parts of the book it needs: small models mix things up when shown more. The id `all` is a conversation about every piece. |
| `companion/ear.py` | How each person writes, by evidence for and against every word they use (the scoring from the root `memory.py`, in plain Python), and the closest passages to a piece. |
| `companion/listener.py`, `listener_turn.npy` | The repository's own model as a listener: SmolLM2-135M, layer 24, mean of unit states, partial whitening (power −0.25, as `Memory.observe`), in numpy. Keeps vectors by fingerprint in `listener/heard.sqlite3`, never words. Waking the companion never waits for it: `release_model()` leaves it to let go by itself after the passages in hand. The turn was fitted once on 530 passages from public-domain texts (NLTK's Gutenberg selection: Carroll, Burgess, the King James Bible, Whitman, Shakespeare, Milton, Blake; and US inaugural addresses) and tested on five other authors. |
| `companion/lookup.py` | Wikipedia, only on a click, only the words shown. `hold_back` turns a streamed `LOOK UP:` line into an offer. |
| `companion/gather.py` | Read-only import: Obsidian (only vaults listed in its own config), Apple Notes (JXA through `osascript`), files, paste. |
| `companion/keeper.py` | Starts, loads and stops the local model. A helper process holds a pipe from the app and undoes only what it did when the pipe closes, so quitting and crashing are covered too. `until_ready()` is what a question waits on; asking to wake it again while it is waking changes nothing. A failure has a reason (`memory`, `no_model`, `failed`…) and `details()` tells the rest, without a word of the writer's. It is woken only when the writer opens or asks the companion (`wake_model()` in `app.py`). Computers with 8 GB or less (`small()`) let it go ten minutes after it was last used (typing to it counts), or after half a minute when macOS has no memory left: `_watch_idle()` in `app.py`. It never goes while a question waits, and only Afterimage's own waking is undone. It is loaded and asked with the same `loading()` options from `llm.py`, because Ollama loads a model again when they differ. On such a computer `words_only()` leaves out the part of a model that looks at pictures (0.7 GB for Qwen 3.5 4B): it has Ollama list the same file a second time without it, as `afterimage-words-only/…`, uses that only when it is the same in everything else, and takes the entry away when its model is gone. `ModelKeeper.name_of()` says which of the two is loaded; the writer only ever sees their own model. |
| `companion/asking.py` | Streams a single answer with a heartbeat every second, and hangs up on the model when the page stops listening. |
| `companion/hardware.py` | What this Mac is and how short of memory it is just now, and the quiet lane for background work. Everything in it has a harmless answer elsewhere. |
| `companion/quoting.py` | Checks everything the companion puts in quotation marks against the page, as it streams. |
| `companion/models.py` | Pydantic request models for FastAPI routes. |
| `companion/app.py` | FastAPI loopback-only REST server, `settle_in()` (the daily copies and one quiet read through the book, after the page is up), `active_llm()` gate, `/api/llm/test`. Refuses any request whose `Host` is not loopback or whose `Origin` is another site. |
| `companion/multilingual.py` | Unicode NFC tokenization, script detection, RTL dominance, span-preserving sentence splitter (`।`, `۔`), compact Devanagari/Urdu-to-Latin folding. |
| `companion/embeddings.py` | Pluggable offline embeddings (`AFTERIMAGE_EMBEDDING_MODEL`, default `sentence-transformers/all-MiniLM-L6-v2`, `local_files_only=True`, isolated SQLite `_neural_provider_key`) with corpus-level multilingual lexical TF-IDF fallback. |
| `companion/recompute.py` | Span-verified claim/facet extraction (`_ACTION_BUCKETS`, `_TIME_EXPR_RE`, `_RITUAL_RE`, `_NARRATIVE_ACTOR_RE`, `_NOTICE_OR_CATALOGUE_RE`), stale-connection invalidation. |
| `companion/surprise.py` | 3-strata hybrid bounded shortlist, inventory/notice decoy guards, structural pattern scoring (`ritual_or_habit_echo`, `delayed_question_answer`, `imagined_vs_lived_asymmetry`, `public_vs_private_contradiction`, `place_change_contrast`, `omission_or_playlist_echo`, `revision_echo`), `verify_citation()`, blind A/B comparison, `evidence_summary`. |
| `companion/epistemic.py` | Hard visibility gates (future-chapter, private/unsent/lost, `disclosure_route`, out-of-order receipt, playlist `recipient_heard_version`, unknown sender tagging), staged reply drafting, post-generation epistemic leakage guard. |
| `companion/ambiguity.py` | On-demand "Can this still be read both ways?" check separating displayed markers vs. independent evidence, zero probabilities/percentages, deliberate contradiction vs. continuity mistake. |
| `companion/learning.py` | Human-checkpoint-only scoped linear preference rules (machine-origin edits ignored, weak edits filtered, reversible), raw-text 2-wording comparator (`compare_raw_wordings`). |
| `companion/llm.py` | Loopback-only connector: Ollama's own protocol where it is Ollama (it can say how much to read and not to think first), OpenAI-compatible elsewhere (`GET /models`, `POST /chat/completions`), reporting `available`, `server_reachable`, `preferred_model`, `models`, and honest fallback reasons. One question at a time: a new one ends the one before, and a `polite` one gives way. `read_ahead()` has the model read the page as soon as the companion opens, so that the answer starts sooner; a model that sees the same beginning again doesn't read it again, which is why `muse._steady_tail()`, `muse.lately()` and `fit()` all cut in steps. |
| `companion/io_formats.py` | Readable Markdown export (`reader` / `chronology`) and lossless JSON export/import preserving IDs, revisions, playlist duplicates/gaps/versions, uncertainty, privacy, dismissed pairs, and preference state. |
| `companion/evaluation.py` | Generic acceptance evaluator reading external bundle + answer key outside DB, prompts, and indexes. |
| `companion/mac/` | `launch_mac.py` (`pywebview` → chromeless Chromium app window → browser fallback, `--dry-run`), `build_mac_app.sh` (`.app` bundle builder), `install_mac.command` (one-click macOS installer), `get.sh` (the one-line install and update), `app_icon.svg` and `Afterimage.icns`, which is drawn from it: draw it again when the SVG changes. |
| `companion/tests/` | `test_companion.py` (21: manuscript, launcher, installer), `test_daily.py` (17: journal, companion, saving, access), `test_waiting.py` (15: a model that is slow, refuses, dies or is interrupted, reading ahead, what is sent staying steady, and the copy before an update), `test_world.py` (28: World, import, model starting and stopping, using stand-ins), `test_letters.py` (26: Pieces, names and dates, voices, what the model is shown and how it is asked), `test_listener.py` (13: the listener and looking things up, with stand-ins for both) `test_ends.py` (12: loose ends), `test_portrait.py` (11: the two in World), `test_tomorrow.py` (14: the note, what was cut, and an old journal opening unchanged), `test_steady.py` (11: what being quick must never cost), `test_performance.py` (7), `test_lean.py` (5: a model that takes no more memory than it needs), `test_m1_tuning.py` (21: what is done differently on an 8 GB Mac, when the model may rest, and the plain sky) and `test_launch.py` (21: the front door, keys pressed early, nothing kept going stale, words surviving a crash, opening under its own name on a stand-in Mac, and the sky's painter; the last needs Node and is skipped without it). |

---

## 4. REST API Contract

All endpoints live strictly on `127.0.0.1` (default port `8765`).

| Group | Endpoints |
|---|---|
| Health & Projects | `POST /api/awake` · `GET /api/health` · `GET /api/projects` · `POST /api/projects` · `POST /api/projects/{name}/select` |
| Manuscript & Chapters | `GET /api/manuscript` · `POST /api/chapters` · `PATCH /api/chapters/{chapter_id}` · `DELETE /api/chapters/{chapter_id}` · `POST /api/chapters/reorder` |
| Pieces, Revisions & Playlists | `POST /api/pieces` · `GET /api/pieces/{piece_id}` · `PATCH /api/pieces/{piece_id}` · `POST /api/pieces/{piece_id}/checkpoint` · `DELETE /api/pieces/{piece_id}` · `POST /api/pieces/{piece_id}/restore` · `POST /api/pieces/reorder` · `GET /api/pieces/{piece_id}/revisions` · `GET /api/pieces/{piece_id}/versions?all=` · `POST /api/pieces/{piece_id}/revisions/{revision_id}/restore` · `PUT /api/pieces/{piece_id}/playlist` |
| Perspective & Replies | `POST /api/pieces/{piece_id}/perspective` · `POST /api/pieces/{piece_id}/reply-draft` · `POST /api/reply-drafts/{draft_id}/accept` · `POST /api/reply-drafts/{draft_id}/discard` |
| Ambiguity & Discovery | `POST /api/pieces/{piece_id}/both-ways` · `POST /api/pieces/{piece_id}/surprise` · `POST /api/pieces/{piece_id}/surprise/blind-compare` · `POST /api/connections/{connection_id}/action` |
| Learning & Local LLM | `GET /api/learning/preferences` · `PATCH /api/learning/settings` · `POST /api/llm/test` · `POST /api/learning/compare-wordings` · `POST /api/learning/preferences/{rule_id}/action` |
| Daily pages | `GET /api/today/{day}` · `GET /api/days` · `PUT /api/days/{day}` · `GET /api/days/{day}/snapshots` · `GET /api/note` · `POST /api/days/{day}/opening\|line\|echo\|to-book` |
| Talk (NDJSON stream) | `POST\|DELETE /api/days/{day}/talk` · `GET\|POST\|DELETE /api/pieces/{piece_id}/talk` |
| App | `GET /api/search?q=` · `GET\|PATCH /api/settings` · `GET /api/companion/discover` · `GET /api/companion` · `GET /api/companion/details` · `POST /api/companion/connect\|start\|wake\|fetch` · `POST /api/listener/fetch` · `POST /api/lookup` · `POST /api/save` · `POST /api/save/picture/{day}` |
| World | `GET /api/world` · `POST /api/world/next\|stars\|figures\|answers\|scene\|ask\|whatif\|look\|names/dismiss` · `GET\|PATCH /api/world/stars/{id}` · `POST /api/world/stars/{id}/link` · `GET\|PATCH /api/world/figures/{id}` · `POST /api/world/figures/{id}/lines` · `GET\|POST\|DELETE /api/world/figures/{id}/talk` (`story` is an id too) |
| Pieces room | `GET /api/letters` · `POST /api/letters` · `POST /api/letters/begin\|spark` · `PATCH /api/letters/about` · `GET\|PATCH /api/letters/{id}` · `POST /api/letters/{id}/place\|loosen\|doors\|settle` · `GET /api/letters/{id}/known` · `GET\|POST\|DELETE /api/letters/{id}/talk` (`all` is an id too) |
| Bringing notes in | `GET /api/gather/sources` · `POST /api/gather/list\|bring` |
| Export, Import & Undo | `GET /api/export/markdown?order=reader\|chronology` · `GET /api/export/json` · `POST /api/import/json` · `POST /api/undo` |

---

## 5. Architecture Honesty: Learned vs. Optional Local Models vs. Heuristics vs. Rules

- **Neural training / fine-tuning:** None. No weights are trained inside `companion/`. The listener is a frozen network plus a fixed matrix, re-centred on the pages it is comparing.
- **Adaptive / learned state:**
  1. Corpus-level IDF weights (`embeddings.py`), deterministically recomputed from active `manuscript` pieces.
  2. Scoped linear preference rules (`learning.py`), stored reversibly in SQLite from deliberate human checkpoints only (`scope_correspondent`, `scope_form`).
- **Optional offline embedding model:** `EmbeddingManager` probes `AFTERIMAGE_EMBEDDING_MODEL` (default `sentence-transformers/all-MiniLM-L6-v2`) with `local_files_only=True`. Independent of the LLM toggle.
- **Optional local LLM:** Off by default (`llm_enabled: false`). When opted in against a loopback OpenAI-compatible server (e.g. LM Studio on `127.0.0.1:1234/v1`), used for the companion's questions and the line it suggests keeping (`muse.py`, accepted only when it is verbatim in the page), optional reply drafting (`epistemic.py`) and sharpening already-verified `Surprise` options (`surprise.py`). Replies pass a deterministic post-generation leakage guard checking distinctive tokens exclusive to shielded or future pieces.
- **Hardcoded invariants:** Loopback-only host enforcement, verbatim `body` preservation, exact `revision_id` + character-span/track-entry citation verification, future/private/receipt/version visibility gates, zero existence probabilities/percentages in `both-ways`, and permanent exclusion of dismissed connections.

---

## 6. Verification & macOS Packaging

```sh
# Isolated environment (do not install into research venv)
python3 -m venv companion/.venv
companion/.venv/bin/pip install -r companion/requirements.txt

# Run all 222 tests
PYTHONPATH=. companion/.venv/bin/python -m unittest discover -s companion/tests -v

# Optional: native macOS Cocoa window & offline embeddings
companion/.venv/bin/pip install pywebview
# companion/.venv/bin/pip install sentence-transformers

# Optional: alternate offline-cached multilingual encoder
AFTERIMAGE_EMBEDDING_MODEL="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2" ./companion/run.sh

# Build double-clickable Afterimage.app into ~/Applications/
./companion/mac/build_mac_app.sh
open ~/Applications/Afterimage.app
```

- `companion/mac/install_mac.command` provides a space-path-safe one-click installer that deploys into `~/Library/Application Support/Afterimage Companion/runtime/companion/` without ever touching existing `projects/` databases or `.venv/`.
