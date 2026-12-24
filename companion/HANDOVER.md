# Afterimage Companion (v0.4.0) — UI & Engineering Handover

A private, loopback-only writing companion built inside `companion/` with isolated dependencies, a zero-build frontend, and a standalone macOS `.app` launcher.

---

## 1. Scope & Privacy Boundary

- **What lives in this public repo (`companion/`):** Generic application code, zero-build UI (`companion/static/`), macOS launcher & one-click installer scripts (`companion/mac/`), documentation, and synthetic premise-free unit tests (`companion/tests/test_companion.py`).
- **What stays strictly outside Git:** Manuscripts, SQLite databases, backups, logs, embeddings caches, evaluation corpora, blind rating sheets, and screenshots.
  - macOS default data dir: `~/Library/Application Support/Afterimage Companion/`
  - Linux default data dir: `${XDG_DATA_HOME:-~/.local/share}/afterimage-companion/`
  - Override any platform: `AFTERIMAGE_COMPANION_DATA_DIR=/path/to/private/dir`
- **Root research repo isolation:** Files at the repository root (`4d3f8a0`) are untouched. The old research classification modules and heads are **never imported** by `companion/`.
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
| `companion/static/index.html` | Semantic shell: frosted `#top-bar`, `···` overflow menu (`#more-menu`), left `#manuscript-column`, center `#editor-pane` (metadata drawer, playlist editor, `#piece-body`, `#book-reader-view`), right slide-over `#companion-panel` (4 tabs: Read As, Surprise, Both Ways, Learning + `#local-model-card`), modals (`#revisions-drawer`, `#side-by-side-modal`), and `#toast`. |
| `companion/static/styles.css` | All design tokens, Warm Paper & Night Ink palettes, frosted header (`backdrop-filter: blur(14px)`), layout transitions, Focus mode (`body.focus-mode`), responsive drawer clearance, modals, and playlist/comparator styles. |
| `companion/static/app.js` | Single self-contained IIFE holding `state`, `api()` fetch helper, outline rendering/reordering, silent autosave (`650 ms` debounce), playlist versioning UI, citation jumps, all 4 Companion tab handlers, Local Companion Model test/save flow, keyboard shortcuts, and `localStorage` theme persistence (`afterimage_theme`). |

### Design Tokens (`companion/static/styles.css`)
- **Warm Paper** (`:root`, `[data-theme="light"]`):
  - `--bg-canvas`: `hsl(40, 38%, 96.5%)` (writing sheet)
  - `--bg-sidebar`: `hsl(39, 25%, 93%)` (outline column)
  - `--bg-surface`: `hsl(40, 42%, 98.5%)` (drawers, menus, modals)
  - `--bg-header`: `hsla(39, 32%, 95.5%, 0.84)` (frosted top bar)
  - `--ink`: `hsl(26, 12%, 17%)`, `--accent`: `hsl(14, 46%, 41%)`
- **Night Ink** (`[data-theme="dark"]`):
  - `--bg-canvas`: `hsl(28, 12%, 11%)`, `--bg-sidebar`: `hsl(28, 11%, 9.5%)`, `--bg-surface`: `hsl(28, 11%, 13.5%)`
  - `--ink`: `hsl(38, 20%, 87%)`, `--accent`: `hsl(18, 56%, 60%)`
- **Typography & Measure:**
  - `--font-serif`: `"Iowan Old Style", "Charter", "New York", "Palatino Linotype", "Book Antiqua", Georgia, "Noto Serif Devanagari", "Kohinoor Devanagari", "Noto Nastaliq Urdu", serif`
  - Body text (`.piece-body`): `19px`, `line-height: 1.82`, centered inside `.piece-editor-wrap` (`max-width: 660px`), `padding-bottom: 38vh`.
  - Top bar height: `--topbar-h: 46px`.
- **Layout Modes:**
  - Quiet-first default: `#workspace` starts with `.companion-hidden` (Companion drawer closed, left outline open).
  - Sidebar toggle: `.workspace.sidebar-hidden` collapses outline to `0px`.
  - Wide-screen drawer clearance: `@media (min-width: 1120px) { .workspace:not(.companion-hidden) .editor-pane { padding-right: 404px; } }`.
  - Focus / Paper mode: `body.focus-mode` hides both sidebars, fades `.top-bar` until hovered/focused, auto-focuses `#piece-body` so typing begins immediately, and shows the subtle `#btn-exit-focus` pill.

### Key DOM IDs to Preserve When Restyling
Keep these IDs intact so `app.js` bindings and smoke checks continue working without breakage:
- **Top bar & menus:** `#top-bar`, `#btn-toggle-sidebar`, `#project-select`, `#save-status`, `#btn-focus-mode`, `#btn-checkpoint`, `#btn-toggle-companion`, `#companion-llm-dot`, `#btn-more-menu`, `#more-menu`, `#mode-edit`, `#mode-read`, `#order-reader`, `#order-chronology`, `#btn-toggle-theme`, `#btn-new-project`, `#btn-undo`, `#btn-spellcheck-toggle`, `#btn-revisions`, `#btn-delete-piece`, `#btn-export-md-reader`, `#btn-export-md-chron`, `#btn-export-json`, `#btn-import-json`, `#import-file-input`, `#btn-exit-focus`.
- **Outline & drawers:** `#workspace`, `#manuscript-column`, `#outline-heading`, `#btn-add-chapter`, `#btn-add-piece`, `#outline-reader-view`, `#outline-chronology-view`, `#drawers-section`, `#drawers-content`.
- **Editor:** `#editor-pane`, `#empty-state`, `#btn-start-chapter`, `#piece-editor-wrap`, `#active-chapter-label`, `#piece-form-select`, `#piece-layer-select`, `#btn-toggle-meta`, `#piece-title`, `#meta-summary-bar`, `#meta-summary-text`, `#meta-drawer`, `#m-*` metadata inputs, `#playlist-editor`, `#playlist-version-badge`, `#playlist-heard-version`, `#btn-add-track`, `#btn-save-playlist`, `#playlist-diff-banner`, `#playlist-tracks-list`, `#piece-body`, `#citation-focus-strip`, `#editor-word-count`, `#editor-scripts`, `#book-reader-view`.
- **Companion panel:** `#companion-panel`, `#engine-status-bar`, `#tab-btn-perspective`, `#tab-btn-surprise`, `#tab-btn-both-ways`, `#tab-btn-learning`, `#tab-perspective`, `#tab-surprise`, `#tab-both-ways`, `#tab-learning`, `#perspective-input`, `#perspective-reader-order`, `#btn-run-perspective`, `#perspective-results`, `#reply-guidance`, `#btn-draft-reply`, `#reply-draft-stage`, `#surprise-method`, `#btn-run-surprise`, `#btn-blind-compare`, `#surprise-results`, `#pinned-connections-wrap`, `#pinned-connections-list`, `#btn-run-both-ways`, `#both-ways-results`, `#local-model-card`, `#toggle-llm-enabled`, `#llm-status-line`, `#llm-endpoint-input`, `#llm-model-select`, `#llm-model-input`, `#btn-test-llm`, `#toggle-personalization`, `#learning-counts`, `#pending-inference-card`, `#compare-wordings-box`, `#compare-scope-label`, `#compare-wording-a`, `#compare-wording-b`, `#btn-compare-wordings`, `#compare-wordings-result`, `#preference-rules-list`.
- **Modals & status:** `#revisions-drawer`, `#revisions-list`, `#side-by-side-modal`, `#sbs-rationale`, `#sbs-before`, `#sbs-after`, `#btn-sbs-dismiss`, `#btn-sbs-apply`, `#toast`.
- Keep `"Afterimage Companion"` present in `<meta name="description">` (checked by `test_loopback_http_api_smoke`).

### Keyboard Shortcuts
- `⌘.` (or `Ctrl+.`): Toggle Focus / Paper mode (`Esc` exits)
- `⌘\` (or `Ctrl+\`): Toggle Companion slide-over drawer
- `⌘B` (or `Ctrl+B`): Toggle manuscript outline sidebar
- `⌘⇧S` (or `Ctrl+Shift+S`): Save deliberate revision checkpoint
- `Esc`: Close `#more-menu` / modals, or exit Focus mode

### Natural UI Refinement Ideas
- Typography & reading comfort controls inside `#more-menu` (font size `S / M / L`, measure width, optional serif/sans switch) persisted in `localStorage`.
- Typewriter scroll centering in Focus mode (keep active line near vertical center while typing).
- Drag-resizable `#manuscript-column` and `#companion-panel` widths.
- Inline subtle form badges or better RTL styling tweaks for mixed Hindi/Urdu/English paragraphs inside `#book-reader-view`.
- Optional quiet **Ask / Notes** tab inside `#companion-panel` (staying hidden by default so writing remains distraction-free).

---

## 3. Backend Module Map

| File | Role |
|---|---|
| `companion/__init__.py` | Package version (`__version__ = "0.4.0"`). |
| `companion/__main__.py` | CLI server entrypoint (`python3 -m companion --port 8765`). |
| `companion/config.py` | OS-specific private data dir, project name sanitization, `MAX_ACTIVE_CANDIDATES = 24`, strict `validate_loopback_url()`. |
| `companion/db.py` | SQLite WAL schema (`chapters`, `pieces`, `piece_revisions`, `playlist_tracks`, `extracted_claims`, `structural_facets`, `embeddings`, `connections_log`, `reply_drafts`, `learning_evidence`, `preference_rules`, `project_settings`), blank `default` init, `llm_enabled: False` default, undo stack, chronology builder. |
| `companion/models.py` | Pydantic request models for FastAPI routes. |
| `companion/app.py` | FastAPI loopback-only REST server, static mount, `active_llm()` gate, `/api/llm/test`. |
| `companion/multilingual.py` | Unicode NFC tokenization, script detection, RTL dominance, span-preserving sentence splitter (`।`, `۔`), compact Devanagari/Urdu-to-Latin folding. |
| `companion/embeddings.py` | Pluggable offline embeddings (`AFTERIMAGE_EMBEDDING_MODEL`, default `sentence-transformers/all-MiniLM-L6-v2`, `local_files_only=True`, isolated SQLite `_neural_provider_key`) with corpus-level multilingual lexical TF-IDF fallback. |
| `companion/recompute.py` | Span-verified claim/facet extraction (`_ACTION_BUCKETS`, `_TIME_EXPR_RE`, `_RITUAL_RE`, `_NARRATIVE_ACTOR_RE`, `_NOTICE_OR_CATALOGUE_RE`), stale-connection invalidation. |
| `companion/surprise.py` | 3-strata hybrid bounded shortlist, inventory/notice decoy guards, structural pattern scoring (`ritual_or_habit_echo`, `delayed_question_answer`, `imagined_vs_lived_asymmetry`, `public_vs_private_contradiction`, `place_change_contrast`, `omission_or_playlist_echo`, `revision_echo`), `verify_citation()`, blind A/B comparison, `evidence_summary`. |
| `companion/epistemic.py` | Hard visibility gates (future-chapter, private/unsent/lost, `disclosure_route`, out-of-order receipt, playlist `recipient_heard_version`, unknown sender tagging), staged reply drafting, post-generation epistemic leakage guard. |
| `companion/ambiguity.py` | On-demand "Can this still be read both ways?" check separating displayed markers vs. independent evidence, zero probabilities/percentages, deliberate contradiction vs. continuity mistake. |
| `companion/learning.py` | Human-checkpoint-only scoped linear preference rules (machine-origin edits ignored, weak edits filtered, reversible), raw-text 2-wording comparator (`compare_raw_wordings`). |
| `companion/llm.py` | Loopback-only OpenAI-compatible HTTP connector (`GET /models`, `POST /chat/completions`) reporting `available`, `server_reachable`, `preferred_model`, `models`, and honest fallback reasons. |
| `companion/io_formats.py` | Readable Markdown export (`reader` / `chronology`) and lossless JSON export/import preserving IDs, revisions, playlist duplicates/gaps/versions, uncertainty, privacy, dismissed pairs, and preference state. |
| `companion/evaluation.py` | Generic acceptance evaluator reading external bundle + answer key outside DB, prompts, and indexes. |
| `companion/mac/` | `launch_mac.py` (`pywebview` → chromeless Chromium app window → browser fallback, `--dry-run`), `build_mac_app.sh` (`.app` bundle builder), `install_mac.command` (one-click macOS installer), `app_icon.svg`. |
| `companion/tests/test_companion.py` | 20 generic, premise-free unit, HTTP API, launcher, and installer tests. |

---

## 4. REST API Contract

All endpoints live strictly on `127.0.0.1` (default port `8765`).

| Group | Endpoints |
|---|---|
| Health & Projects | `GET /api/health` · `GET /api/projects` · `POST /api/projects` · `POST /api/projects/{name}/select` |
| Manuscript & Chapters | `GET /api/manuscript` · `POST /api/chapters` · `PATCH /api/chapters/{chapter_id}` · `DELETE /api/chapters/{chapter_id}` · `POST /api/chapters/reorder` |
| Pieces, Revisions & Playlists | `POST /api/pieces` · `GET /api/pieces/{piece_id}` · `PATCH /api/pieces/{piece_id}` · `POST /api/pieces/{piece_id}/checkpoint` · `DELETE /api/pieces/{piece_id}` · `POST /api/pieces/{piece_id}/restore` · `POST /api/pieces/reorder` · `GET /api/pieces/{piece_id}/revisions` · `POST /api/pieces/{piece_id}/revisions/{revision_id}/restore` · `PUT /api/pieces/{piece_id}/playlist` |
| Perspective & Replies | `POST /api/pieces/{piece_id}/perspective` · `POST /api/pieces/{piece_id}/reply-draft` · `POST /api/reply-drafts/{draft_id}/accept` · `POST /api/reply-drafts/{draft_id}/discard` |
| Ambiguity & Discovery | `POST /api/pieces/{piece_id}/both-ways` · `POST /api/pieces/{piece_id}/surprise` · `POST /api/pieces/{piece_id}/surprise/blind-compare` · `POST /api/connections/{connection_id}/action` |
| Learning & Local LLM | `GET /api/learning/preferences` · `PATCH /api/learning/settings` · `POST /api/llm/test` · `POST /api/learning/compare-wordings` · `POST /api/learning/preferences/{rule_id}/action` |
| Export, Import & Undo | `GET /api/export/markdown?order=reader\|chronology` · `GET /api/export/json` · `POST /api/import/json` · `POST /api/undo` |

---

## 5. Architecture Honesty: Learned vs. Optional Local Models vs. Heuristics vs. Rules

- **Neural training / fine-tuning:** None. No weights are trained inside `companion/`.
- **Adaptive / learned state:**
  1. Corpus-level IDF weights (`embeddings.py`), deterministically recomputed from active `manuscript` pieces.
  2. Scoped linear preference rules (`learning.py`), stored reversibly in SQLite from deliberate human checkpoints only (`scope_correspondent`, `scope_form`).
- **Optional offline embedding model:** `EmbeddingManager` probes `AFTERIMAGE_EMBEDDING_MODEL` (default `sentence-transformers/all-MiniLM-L6-v2`) with `local_files_only=True`. Independent of the LLM toggle.
- **Optional local LLM:** Off by default (`llm_enabled: false`). When opted in against a loopback OpenAI-compatible server (e.g. LM Studio on `127.0.0.1:1234/v1`), used strictly for optional reply drafting (`epistemic.py`) and sharpening already-verified `Surprise` options (`surprise.py`). Replies pass a deterministic post-generation leakage guard checking distinctive tokens exclusive to shielded or future pieces.
- **Hardcoded invariants:** Loopback-only host enforcement, verbatim `body` preservation, exact `revision_id` + character-span/track-entry citation verification, future/private/receipt/version visibility gates, zero existence probabilities/percentages in `both-ways`, and permanent exclusion of dismissed connections.

---

## 6. Verification & macOS Packaging

```sh
# Isolated environment (do not install into research venv)
python3 -m venv companion/.venv
companion/.venv/bin/pip install -r companion/requirements.txt

# Run all 20 unit, API, leak-guard, launcher, and installer tests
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
