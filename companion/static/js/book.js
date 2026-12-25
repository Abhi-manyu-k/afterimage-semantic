// The book: chapters, letters, playlists and drafts, with its four reading tools.
import { Paper } from "./paper.js";
import { Talk, talks, wakeModel } from "./talk.js";
import { $, api, askText, attempt, command, esc, keepPlace, lastPlace, latest, saveFile, send, showToast, words, unsaved } from "./util.js";

let paper, talk, openSettings, goTo;

const state = {
  manuscript: null,
  activePieceId: null,
  activePiece: null,
  activeChapterId: null,
  orderMode: "reader", // "reader" | "chronology"
  viewMode: "edit", // "edit" | "read"
  companionVisible: false, // quiet-first default
  sidebarVisible: true,
  focusMode: false,
  activeTab: "talk",
  autosaveTimer: null,
  pendingInference: null,
  excludedTargets: [],
  sbsCallback: null,
  dragPieceId: null,
};

function setSidebarVisible(show) {
  state.sidebarVisible = Boolean(show);
  $("workspace")?.classList.toggle("sidebar-hidden", !state.sidebarVisible);
  $("btn-toggle-sidebar")?.setAttribute("aria-expanded", String(state.sidebarVisible));
}

function setCompanionVisible(show) {
  state.companionVisible = Boolean(show);
  $("workspace")?.classList.toggle("companion-hidden", !state.companionVisible);
  $("btn-companion")?.setAttribute("aria-expanded", String(state.companionVisible));
}

function setFocusMode(enabled) {
  state.focusMode = Boolean(enabled);
  document.body.classList.toggle("focus-mode", state.focusMode);
  $("btn-exit-focus")?.classList.toggle("hidden", !state.focusMode);
  $("btn-focus-mode")?.classList.toggle("active", state.focusMode);
  if (state.focusMode) {
    $("more-menu")?.classList.add("hidden");
    $("btn-more-menu")?.setAttribute("aria-expanded", "false");
    if (state.activePiece && state.viewMode === "edit") {
      $("piece-body")?.focus();
    } else {
      document.activeElement?.blur?.();
    }
  }
}

const SURE = { approximate: ", about then", relative_only: ", more or less", exact: "" };

function detectScriptsClient(text) {
  const found = [];
  if (/[A-Za-z]/.test(text)) found.push("Latin");
  if (/[\u0900-\u097F]/.test(text)) found.push("Devanagari");
  if (/[\u0600-\u06FF\u0750-\u077F]/.test(text)) found.push("Urdu/Arabic");
  return found.join(" · ");
}

function engineBadge(mode) {
  return mode === "local_llm" ? `<span class="engine-tag">Worded by your local model</span>` : "";
}

async function loadProjects() {
  const { active, projects } = await api("/api/projects");
  $("project-select").innerHTML = projects
    .map((p) => `<option value="${esc(p)}"${p === active ? " selected" : ""}>${esc(p === "default" ? "My book" : p)}</option>`)
    .join("");
}

async function loadManuscript(selectPieceId = null) {
  await flushAutosave();
  const m = await latest("/api/manuscript");
  const same = m === state.manuscript; // then everything around the page is still right
  state.manuscript = m;
  $("toggle-personalization").checked = Boolean(m.settings.personalization_enabled);

  // Populate correspondent datalist.
  const dl = $("correspondent-list");
  dl.innerHTML = (m.correspondents || []).map((c) => `<option value="${esc(c)}"></option>`).join("");

  if (!same) {
    renderOutline();
    renderDrawers();
    renderPinnedConnections();
  }
  renderBookReader();

  const targetId = selectPieceId || state.activePieceId;
  const allAccessible = [
    ...m.pieces,
    ...Object.values(m.non_manuscript).flat(),
    ...m.deleted,
  ];
  if (targetId && allAccessible.some((p) => p.piece_id === targetId)) {
    await openPiece(targetId);
  } else if (m.pieces.length > 0) {
    await openPiece(m.pieces[0].piece_id);
  } else {
    state.activePieceId = null;
    state.activePiece = null;
    state.activeChapterId = m.chapters[0]?.chapter_id || null;
    updateCenterVisibility();
  }
}

function updateCenterVisibility() {
  if (state.viewMode === "read") {
    $("empty-state").classList.add("hidden");
    $("piece-editor-wrap").classList.add("hidden");
    $("book-reader-view").classList.remove("hidden");
    return;
  }
  $("book-reader-view").classList.add("hidden");
  if (!state.activePiece) {
    $("piece-editor-wrap").classList.add("hidden");
    $("empty-state").classList.remove("hidden");
  } else {
    $("empty-state").classList.add("hidden");
    $("piece-editor-wrap").classList.remove("hidden");
  }
}

function renderOutline() {
  const m = state.manuscript;
  if (!m) return;
  $("outline-reader-view").classList.toggle("hidden", state.orderMode !== "reader");
  $("outline-chronology-view").classList.toggle("hidden", state.orderMode !== "chronology");
  $("outline-heading").textContent = state.orderMode === "reader" ? "Manuscript" : "Chronology";

  // Reader Order
  const byCh = {};
  for (const p of m.pieces) {
    (byCh[p.chapter_id] = byCh[p.chapter_id] || []).push(p);
  }
  const container = $("outline-reader-view");
  if (m.chapters.length === 0) {
    container.innerHTML = `<p class="hint-text" style="padding:10px;">No chapters yet.</p>`;
  } else {
    container.innerHTML = m.chapters
      .map((ch, cIdx) => {
        const items = byCh[ch.chapter_id] || [];
        const chTitle = ch.title.trim() || `Chapter ${cIdx + 1}`;
        const piecesHtml = items
          .map((p, pIdx) => {
            const active = p.piece_id === state.activePieceId ? " active" : "";
            const privDot = p.form === "note" || ["private_only", "unsent_draft"].includes(p.delivery_status)
              ? `<span class="status-dot" title="Private / unsent"></span>`
              : "";
            return `
              <div class="piece-row${active}" draggable="true" data-piece-id="${esc(p.piece_id)}" data-chapter-id="${esc(ch.chapter_id)}">
                <div class="piece-label-wrap">
                  <div class="piece-row-title" dir="auto">${esc(p.called)}</div>
                  <div class="piece-row-meta">${privDot}<span>${esc(p.form)}</span>${p.city ? `<span>· ${esc(p.city)}</span>` : ""}</div>
                </div>
                <div class="move-btns">
                  <button class="move-btn" type="button" data-move-piece="up" data-pid="${esc(p.piece_id)}" data-cid="${esc(ch.chapter_id)}" ${pIdx === 0 ? "disabled" : ""} title="Move piece up">↑</button>
                  <button class="move-btn" type="button" data-move-piece="down" data-pid="${esc(p.piece_id)}" data-cid="${esc(ch.chapter_id)}" ${pIdx === items.length - 1 ? "disabled" : ""} title="Move piece down">↓</button>
                </div>
              </div>
            `;
          })
          .join("");
        return `
          <div class="chapter-block" data-chapter-id="${esc(ch.chapter_id)}">
            <div class="chapter-row">
              <button class="chapter-title-btn" type="button" data-select-chapter="${esc(ch.chapter_id)}" title="Double-click to rename">${esc(chTitle)}</button>
              <div class="move-btns">
                <button class="move-btn" type="button" data-move-ch="up" data-cid="${esc(ch.chapter_id)}" ${cIdx === 0 ? "disabled" : ""} title="Move chapter up">↑</button>
                <button class="move-btn" type="button" data-move-ch="down" data-cid="${esc(ch.chapter_id)}" ${cIdx === m.chapters.length - 1 ? "disabled" : ""} title="Move chapter down">↓</button>
              </div>
            </div>
            ${piecesHtml}
          </div>
        `;
      })
      .join("");
  }

  // Bind reader outline actions
  container.querySelectorAll("[data-select-chapter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeChapterId = btn.dataset.selectChapter;
    });
    btn.addEventListener("dblclick", async () => {
      const cid = btn.dataset.selectChapter;
      const ch = m.chapters.find((c) => c.chapter_id === cid);
      const next = await askText("Name this chapter", { value: ch?.title || "" });
      if (next !== null) {
        await api(`/api/chapters/${cid}`, { method: "PATCH", body: JSON.stringify({ title: next }) });
        await loadManuscript(state.activePieceId);
      }
    });
  });

  container.querySelectorAll("[data-move-ch]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const cid = btn.dataset.cid;
      const dir = btn.dataset.moveCh === "up" ? -1 : 1;
      const ids = m.chapters.map((c) => c.chapter_id);
      const i = ids.indexOf(cid);
      const j = i + dir;
      if (i < 0 || j < 0 || j >= ids.length) return;
      [ids[i], ids[j]] = [ids[j], ids[i]];
      await api("/api/chapters/reorder", { method: "POST", body: JSON.stringify({ ordered_ids: ids }) });
      await loadManuscript(state.activePieceId);
    });
  });

  container.querySelectorAll("[data-move-piece]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const pid = btn.dataset.pid;
      const cid = btn.dataset.cid;
      const dir = btn.dataset.movePiece === "up" ? -1 : 1;
      const siblings = (byCh[cid] || []).map((p) => p.piece_id);
      const i = siblings.indexOf(pid);
      const j = i + dir;
      if (i < 0 || j < 0 || j >= siblings.length) return;
      [siblings[i], siblings[j]] = [siblings[j], siblings[i]];
      const items = siblings.map((id, idx) => ({ piece_id: id, chapter_id: cid, piece_order: idx }));
      await api("/api/pieces/reorder", { method: "POST", body: JSON.stringify({ items }) });
      await loadManuscript(state.activePieceId);
    });
  });

  container.querySelectorAll(".piece-row").forEach((row) => {
    row.addEventListener("click", () => openPiece(row.dataset.pieceId));
    row.addEventListener("dragstart", () => { state.dragPieceId = row.dataset.pieceId; });
    row.addEventListener("dragover", (e) => { e.preventDefault(); row.classList.add("drag-over"); });
    row.addEventListener("dragleave", () => row.classList.remove("drag-over"));
    row.addEventListener("drop", async (e) => {
      e.preventDefault();
      row.classList.remove("drag-over");
      const fromId = state.dragPieceId;
      const toId = row.dataset.pieceId;
      const targetCh = row.dataset.chapterId;
      state.dragPieceId = null;
      if (!fromId || fromId === toId) return;
      const targetList = (byCh[targetCh] || []).map((p) => p.piece_id).filter((id) => id !== fromId);
      const insertAt = targetList.indexOf(toId);
      targetList.splice(insertAt < 0 ? targetList.length : insertAt, 0, fromId);
      const items = targetList.map((id, idx) => ({ piece_id: id, chapter_id: targetCh, piece_order: idx }));
      await api("/api/pieces/reorder", { method: "POST", body: JSON.stringify({ items }) });
      await loadManuscript(fromId);
    });
  });

  // Chronology view (preserves uncertainty & gaps; never reorders chapters)
  const chron = m.chronology;
  const kindAndPlace = (e) => `<span>${esc(e.form)}</span>${e.chapter_title ? `<span>· ${esc(e.chapter_title)}</span>` : ""}`;
  const cWrap = $("outline-chronology-view");
  const tlHtml = (chron.timeline || [])
    .map((entry) => {
      if (entry.type === "gap") {
        return `<div class="chron-gap">${esc(entry.note)}</div>`;
      }
      const anchors = (entry.anchors || [])
        .map((a) => `${{ event: "happened ", received: "received " }[a.anchor_type] || ""}${a.label || a.sort_key}`)
        .join(" · ");
      const active = entry.piece_id === state.activePieceId ? " active" : "";
      return `
        <div class="chron-item${active}" data-chron-pid="${esc(entry.piece_id)}">
          <div class="piece-row-title">${esc(entry.title)}</div>
          <div class="chron-anchors" dir="auto">${esc(anchors)}${SURE[entry.chronology_uncertainty] || ""}</div>
          <div class="piece-row-meta">${kindAndPlace(entry)}</div>
        </div>
      `;
    })
    .join("");
  const undatedHtml = (chron.undated_or_relative || []).length
    ? `<div class="chron-group-title">No fixed date</div>` +
      chron.undated_or_relative
        .map(
          (u) => `
        <div class="chron-item${u.piece_id === state.activePieceId ? " active" : ""}" data-chron-pid="${esc(u.piece_id)}">
          <div class="piece-row-title">${esc(u.title)}</div>
          <div class="chron-anchors" dir="auto">${esc(u.chronology_note || (u.anchors || []).map((a) => a.label).filter(Boolean).join(" · ") || "No date given")}</div>
          <div class="piece-row-meta">${kindAndPlace(u)}</div>
        </div>`
        )
        .join("")
    : "";
  cWrap.innerHTML = tlHtml + undatedHtml || `<p class="hint-text" style="padding:10px;">No manuscript pieces yet.</p>`;
  cWrap.querySelectorAll("[data-chron-pid]").forEach((el) => {
    el.addEventListener("click", () => openPiece(el.dataset.chronPid));
  });
}

function renderDrawers() {
  const m = state.manuscript;
  if (!m) return;
  const parts = [];
  const labels = {
    author_intention: "Intentions",
    real_world_research: "Research",
    rejected_draft: "Set aside",
  };
  for (const [layer, items] of Object.entries(m.non_manuscript)) {
    if (!items.length) continue;
    parts.push(`<div class="drawer-group-label">${esc(labels[layer])}</div>`);
    for (const p of items) {
      parts.push(`<div class="piece-row" data-drawer-pid="${esc(p.piece_id)}"><div class="piece-label-wrap"><div class="piece-row-title" dir="auto">${esc(p.called)}</div></div></div>`);
    }
  }
  if (m.deleted.length) {
    parts.push(`<div class="drawer-group-label">Deleted</div>`);
    for (const p of m.deleted) {
      parts.push(`
        <div class="piece-row">
          <div class="piece-label-wrap"><div class="piece-row-title" dir="auto">${esc(p.called)}</div></div>
          <button class="micro-btn" type="button" data-restore-pid="${esc(p.piece_id)}">Restore</button>
        </div>
      `);
    }
  }
  $("drawers-content").innerHTML = parts.join("") || `<p class="hint-text" style="padding:4px;">Empty.</p>`;
  $("drawers-content").querySelectorAll("[data-drawer-pid]").forEach((el) => {
    el.addEventListener("click", () => openPiece(el.dataset.drawerPid));
  });
  $("drawers-content").querySelectorAll("[data-restore-pid]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/pieces/${btn.dataset.restorePid}/restore`, { method: "POST" });
      showToast("Restored");
      await loadManuscript(btn.dataset.restorePid);
    });
  });
}

/** The whole book is a lot to lay out, so that is only done for somebody who is reading it. */
let readerShows = [];
function renderBookReader() {
  const m = state.manuscript;
  if (!m || state.viewMode !== "read") return;
  if (readerShows[0] === m && readerShows[1] === state.orderMode) return;
  readerShows = [m, state.orderMode];
  const view = $("book-reader-view");
  if (state.orderMode === "chronology") {
    const byId = new Map(m.pieces.map((x) => [x.piece_id, x]));
    const blocks = (m.chronology.timeline || []).map((entry) => {
      if (entry.type === "gap") return `<div class="chron-gap">${esc(entry.note)}</div>`;
      const p = byId.get(entry.piece_id);
      if (!p) return "";
      return renderReaderPieceHtml(p);
    });
    const undated = (m.chronology.undated_or_relative || []).map((u) => {
      const p = byId.get(u.piece_id);
      return p ? renderReaderPieceHtml(p) : "";
    });
    view.innerHTML =
      `<h2 class="reader-chapter-head">Chronological Reading</h2>` +
      blocks.join("") +
      (undated.length ? `<h2 class="reader-chapter-head">No fixed date</h2>` + undated.join("") : "");
    return;
  }

  const byCh = {};
  for (const p of m.pieces) (byCh[p.chapter_id] = byCh[p.chapter_id] || []).push(p);
  view.innerHTML = m.chapters
    .map((ch, i) => {
      const list = byCh[ch.chapter_id] || [];
      return `<h2 class="reader-chapter-head">${esc(ch.title || `Chapter ${i + 1}`)}</h2>` + list.map(renderReaderPieceHtml).join("");
    })
    .join("");
}

function renderReaderPieceHtml(p) {
  const meta = [p.form, p.displayed_sender ? `from ${p.displayed_sender}` : null, p.city || null, p.written_time_label || null]
    .filter(Boolean)
    .join(" · ");
  let tracksHtml = "";
  if (p.form === "playlist" && (p.tracks || []).length) {
    tracksHtml =
      `<ol style="padding-left:20px;">` +
      p.tracks
        .map(
          (t) =>
            `<li>${esc(t.title)}${t.artist ? ` — ${esc(t.artist)}` : ""}${
              t.status === "missing_gap" ? " <em>[missing]</em>" : t.status === "deliberate_repeat" ? " <em>[repeat]</em>" : ""
            }${t.annotation ? `<div style="font-size:15px;color:var(--ink-muted);">${esc(t.annotation)}</div>` : ""}</li>`
        )
        .join("") +
      `</ol>`;
  }
  return `
    <div class="reader-piece">
      <div class="reader-piece-meta">${esc(meta)}</div>
      ${p.title ? `<h3 class="reader-piece-title">${esc(p.title)}</h3>` : ""}
      ${tracksHtml}
      <p class="reader-piece-body" dir="auto">${esc(p.body || "")}</p>
    </div>
  `;
}

async function openPiece(pieceId) {
  await flushAutosave();
  const piece = await api(`/api/pieces/${pieceId}`);
  const another = state.activePieceId !== piece.piece_id;
  const writing = document.activeElement === $("piece-body");
  if (another) $("editor-pane").scrollTop = 0;
  state.activePieceId = piece.piece_id;
  state.activePiece = piece;
  state.activeChapterId = piece.chapter_id;
  state.excludedTargets = [];

  $("active-chapter-label").textContent = piece.chapter_title || "Chapter";
  $("piece-form-select").value = piece.form;
  $("piece-layer-select").value = piece.epistemic_layer;
  $("piece-title").value = piece.title || "";
  $("piece-body").value = piece.body || "";
  // A page opened from World keeps what it was opened for in sight until there are words on it.
  $("piece-body").placeholder = sessionStorage.getItem(`afterimage.prompt.${pieceId}`) || "Write here.";
  paper.fit();
  refreshTalk();

  // Back to where the cursor was, if this page has been written on here.
  const at = lastPlace(piece.piece_id, $("piece-body").value.length);
  if (at !== null) $("piece-body").setSelectionRange(at, at);

  // Metadata fields (keep empty when null/unknown).
  $("m-displayed-sender").value = piece.displayed_sender || "";
  $("m-sender-certainty").value = piece.sender_certainty || "unknown";
  $("m-addressee").value = piece.addressee || "";
  $("m-viewpoint").value = piece.viewpoint || "";
  $("m-city").value = piece.city || "";
  $("m-delivery-status").value = piece.delivery_status || "unknown";
  $("m-subject").value = piece.subject || "";
  $("m-thread-id").value = piece.thread_id || "";
  $("m-reply-to").value = piece.reply_to_piece_id || "";
  $("m-disclosure-route").value = piece.disclosure_route || "";
  $("m-event-label").value = piece.event_time_label || "";
  $("m-event-key").value = piece.event_sort_key ?? "";
  $("m-written-label").value = piece.written_time_label || "";
  $("m-written-key").value = piece.written_sort_key ?? "";
  $("m-received-label").value = piece.received_time_label || "";
  $("m-received-key").value = piece.received_sort_key ?? "";
  $("m-chronology-uncertainty").value = piece.chronology_uncertainty || "unknown";
  $("m-place-time-mode").value = piece.place_time_mode || "unspecified";
  $("m-authorship-evidence").value = piece.authorship_evidence || "";
  $("m-historical-source").value = piece.historical_source_note || "";
  $("m-intentional-error").value = piece.intentional_error_note || "";
  $("m-chronology-note").value = piece.chronology_note || "";

  suitHeading(piece);
  updateMetaSummary(piece);
  updateEditorStats();
  renderPlaylistEditor(piece);
  updateCenterVisibility();
  if (at !== null && (another || writing) && state.viewMode === "edit" && document.body.dataset.room === "book") {
    $("piece-body").focus({ preventScroll: true });
    const down = paper.caretTop() - innerHeight * 0.44;
    if (another && down > innerHeight * 0.3) $("editor-pane").scrollTop += down;
  }
  $("citation-focus-strip").classList.add("hidden");

  // Highlight active row in sidebar without re-fetching.
  document.querySelectorAll(".piece-row[data-piece-id], .chron-item[data-chron-pid]").forEach((el) => {
    const id = el.dataset.pieceId || el.dataset.chronPid;
    el.classList.toggle("active", id === pieceId);
  });

  // Default perspective input to viewpoint or sender if empty.
  if (!$("perspective-input").value.trim()) {
    const suggestion = piece.viewpoint || piece.displayed_sender || state.manuscript?.correspondents?.[0] || "";
    $("perspective-input").value = suggestion;
  }

  // Clear per-piece transient results cleanly.
  $("both-ways-results").innerHTML = "";
  $("reply-draft-stage").classList.add("hidden");
  $("compare-wordings-result")?.classList.add("hidden");
  updateCompareScopeLabel();
}

/** Each kind of page is headed the way it would be: a letter by who it's from and to, an email by its subject. A title that
    is already there is always shown, whatever the page is. */
const TITLES = { prose: "A title, or nothing", note: "A title, or nothing", playlist: "Name this playlist" };
function suitHeading(piece) {
  const signed = ["letter", "email"].includes(piece.form);
  const titled = !signed || Boolean($("piece-title").value.trim());
  $("piece-title").placeholder = TITLES[piece.form] || "Title";
  $("piece-title").classList.toggle("hidden", !titled);
  $("btn-give-title").classList.toggle("hidden", titled);
  $("piece-subject").classList.toggle("hidden", piece.form !== "email");
  $("piece-subject").value = $("m-subject").value;
  $("meta-summary-bar").classList.toggle("heads", piece.form === "letter" && !titled);
}

function updateMetaSummary(piece) {
  const { displayed_sender: sender, addressee, form } = piece;
  const heads = $("meta-summary-bar").classList.contains("heads");
  const who = sender && addressee ? `${sender} to ${addressee}` : sender ? `From ${sender}` : addressee ? `To ${addressee}` : "";
  const where = [piece.city, piece.written_time_label, piece.delivery_status !== "unknown" && piece.delivery_status?.replace(/_/g, " ")].filter(Boolean).join(" · ");
  const ask = !who && ["letter", "email"].includes(form);
  $("meta-who").textContent = who || (ask ? "Who is it from, and to?" : "");
  $("meta-who").classList.toggle("ask", ask);
  $("meta-where").textContent = where && !heads && (who || ask) ? ` · ${where}` : where;
  $("meta-summary-bar").classList.toggle("empty", !who && !ask && !where);
  const label = piece.written_time_label?.trim();
  $("m-written-read").textContent = !label || piece.written_sort_key !== null ? "" : piece.written_read ? `Read as ${piece.written_read.said}, for time order.` : "Kept as it is. There's no year in it to sort by.";
}

let scriptTimer = 0;
function updateEditorStats(immediate = true) {
  $("editor-word-count").textContent = words(paper.words);
  clearTimeout(scriptTimer);
  if (immediate) {
    $("editor-scripts").textContent = detectScriptsClient($("piece-body").value);
  } else {
    scriptTimer = setTimeout(() => {
      $("editor-scripts").textContent = detectScriptsClient($("piece-body").value);
    }, 250);
  }
}

function renderPlaylistEditor(piece) {
  const isPl = piece.form === "playlist";
  $("playlist-editor").classList.toggle("hidden", !isPl);
  if (!isPl) return;
  $("playlist-version-badge").textContent = `Version ${piece.current_playlist_version || 1}`;
  $("playlist-heard-version").value = piece.recipient_heard_version ?? "";
  const tracks = piece.tracks || [];
  const seenCounts = {};
  for (const tr of tracks) {
    const key = `${(tr.title || "").trim().toLowerCase()}::${(tr.artist || "").trim().toLowerCase()}`;
    seenCounts[key] = (seenCounts[key] || 0) + 1;
  }
  const list = $("playlist-tracks-list");
  list.innerHTML = tracks.length
    ? tracks.map((t, i) => trackRowHtml(t, i, seenCounts)).join("")
    : `<p class="hint-text" style="margin-bottom:8px;">No tracks yet. Add a track title, artist, or annotation.</p>`;
}

function trackRowHtml(t, idx, seenCounts = {}) {
  const key = `${(t.title || "").trim().toLowerCase()}::${(t.artist || "").trim().toLowerCase()}`;
  const isDup = (seenCounts[key] || 0) >= 2;
  return `
    <div class="track-row" data-track-entry-id="${esc(t.track_entry_id || "")}">
      <span class="track-pos">${idx + 1}</span>
      <input class="tr-title" type="text" value="${esc(t.title || "")}" placeholder="Track title" dir="auto" />
      <input class="tr-artist" type="text" value="${esc(t.artist || "")}" placeholder="Artist (optional)" dir="auto" />
      <select class="tr-status">
        <option value="present"${t.status === "present" ? " selected" : ""}>Present</option>
        <option value="deliberate_repeat"${t.status === "deliberate_repeat" ? " selected" : ""}>Deliberate repeat</option>
        <option value="missing_gap"${t.status === "missing_gap" ? " selected" : ""}>Missing / gap</option>
      </select>
      <div class="move-btns" style="opacity:1;">
        <button class="move-btn tr-up" type="button" title="Move track up">↑</button>
        <button class="move-btn tr-down" type="button" title="Move track down">↓</button>
        <button class="move-btn tr-del danger-text" type="button" title="Remove track">×</button>
      </div>
      <textarea class="track-ann" placeholder="Your annotation (optional)" dir="auto">${esc(t.annotation || "")}</textarea>
      ${isDup ? `<div class="track-dup-badge">Duplicate entry detected (preserved intentionally)</div>` : ""}
    </div>
  `;
}

function readTracksFromDom() {
  return Array.from($("playlist-tracks-list").querySelectorAll(".track-row")).map((row, i) => ({
    track_entry_id: row.dataset.trackEntryId || null,
    position: i + 1,
    title: row.querySelector(".tr-title").value,
    artist: row.querySelector(".tr-artist").value,
    status: row.querySelector(".tr-status").value,
    annotation: row.querySelector(".track-ann").value,
  }));
}

function renumberTracks() {
  $("playlist-tracks-list").querySelectorAll(".track-row").forEach((row, i) => {
    row.querySelector(".track-pos").textContent = String(i + 1);
  });
}

function gatherMetadataPayload() {
  const numOrNull = (v) => (v === "" || v === null || v === undefined ? null : Number(v));
  const strOrNull = (v) => (v === "" ? null : v);
  return {
    form: $("piece-form-select").value,
    epistemic_layer: $("piece-layer-select").value,
    title: $("piece-title").value,
    displayed_sender: strOrNull($("m-displayed-sender").value),
    sender_certainty: $("m-sender-certainty").value,
    addressee: strOrNull($("m-addressee").value),
    viewpoint: strOrNull($("m-viewpoint").value),
    city: strOrNull($("m-city").value),
    delivery_status: $("m-delivery-status").value,
    subject: strOrNull($("m-subject").value),
    thread_id: strOrNull($("m-thread-id").value),
    reply_to_piece_id: strOrNull($("m-reply-to").value),
    disclosure_route: strOrNull($("m-disclosure-route").value),
    event_time_label: strOrNull($("m-event-label").value),
    event_sort_key: numOrNull($("m-event-key").value),
    written_time_label: strOrNull($("m-written-label").value),
    written_sort_key: numOrNull($("m-written-key").value),
    received_time_label: strOrNull($("m-received-label").value),
    received_sort_key: numOrNull($("m-received-key").value),
    chronology_uncertainty: $("m-chronology-uncertainty").value,
    place_time_mode: $("m-place-time-mode").value,
    authorship_evidence: strOrNull($("m-authorship-evidence").value),
    historical_source_note: strOrNull($("m-historical-source").value),
    intentional_error_note: strOrNull($("m-intentional-error").value),
    chronology_note: strOrNull($("m-chronology-note").value),
  };
}

function scheduleAutosave() {
  if (!state.activePieceId) return;
  state.dirty = true;
  unsaved("book", true);
  $("save-status").textContent = "";
  clearTimeout(state.autosaveTimer);
  state.autosaveTimer = setTimeout(() => flushAutosave().catch(() => {}), 650);
}

/** Save the piece on screen. The piece and its text are read together, before anything can change. */
async function flushAutosave() {
  clearTimeout(state.autosaveTimer);
  while (state.saving) await state.saving.catch(() => {});
  if (!state.dirty || !state.activePieceId) return;
  const pieceId = state.activePieceId;
  state.dirty = false;
  state.saving = send("PATCH", `/api/pieces/${pieceId}`, { ...gatherMetadataPayload(), body: $("piece-body").value });
  try {
    const updated = await state.saving;
    if (!state.dirty) unsaved("book", false);
    if (state.activePieceId === pieceId) {
      state.activePiece = updated;
      updateMetaSummary(updated);
    }
    const row = document.querySelector(`.piece-row[data-piece-id="${pieceId}"] .piece-row-title`);
    if (row) row.textContent = updated.called;
  } catch (err) {
    state.dirty = true;
    $("save-status").textContent = "Not saved yet, still trying";
    state.autosaveTimer = setTimeout(() => flushAutosave().catch(() => {}), 3000);
    throw err;
  } finally {
    state.saving = null;
  }
}

function saveOnLeaving() {
  if (!state.dirty || !state.activePieceId) return;
  const body = JSON.stringify({ ...gatherMetadataPayload(), body: $("piece-body").value });
  if (body.length < 60000) fetch(`/api/pieces/${state.activePieceId}`, { method: "PATCH", body, keepalive: true, headers: { "Content-Type": "application/json" } }).catch(() => {});
}

function renderCiteButton(cite) {
  if (!cite) return "";
  const meta = [cite.chapter_title || "Chapter", cite.piece_title || "Untitled", cite.form].filter(Boolean).join(" · ");
  return `
    <button class="cite-link" type="button" data-jump-cite='${esc(JSON.stringify(cite))}'>
      <span class="cite-link-meta">${esc(meta)}</span>
      <span dir="auto">${esc(cite.excerpt || "")}</span>
    </button>
  `;
}

function bindCitationJumps(rootEl) {
  rootEl.querySelectorAll("[data-jump-cite]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const cite = JSON.parse(btn.dataset.jumpCite);
      if (state.viewMode !== "edit") {
        setViewMode("edit");
      }
      await openPiece(cite.piece_id);
      // Highlight cited playlist track row OR exact text span!
      if (cite.track_entry_id) {
        const row = document.querySelector(`.track-row[data-track-entry-id="${cite.track_entry_id}"]`);
        if (row) {
          row.classList.add("citation-highlight");
          row.scrollIntoView({ behavior: "smooth", block: "center" });
        }
      }
      const strip = $("citation-focus-strip");
      $("cfs-label").textContent = cite.track_entry_id ? "Cited playlist entry" : "Cited passage";
      $("cfs-excerpt").textContent = cite.excerpt || "";
      strip.classList.remove("hidden");
      if (!cite.track_entry_id && cite.char_start !== null && cite.char_end !== null) {
        const ta = $("piece-body");
        ta.focus({ preventScroll: true });
        ta.setSelectionRange(cite.char_start, cite.char_end);
        const pane = $("editor-pane");
        pane.scrollBy({ top: paper.rectAt(cite.char_start).top - innerHeight * 0.35, behavior: "smooth" });
      }
    });
  });
}

function switchTab(tabName) {
  state.activeTab = tabName;
  document.querySelectorAll(".comp-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabName);
    b.setAttribute("aria-selected", String(b.dataset.tab === tabName));
  });
  ["talk", "perspective", "surprise", "both-ways", "learning"].forEach((t) => {
    $(`tab-${t}`).classList.toggle("hidden", t !== tabName);
  });
  if (tabName === "learning") loadPreferences();
  if (tabName === "talk") refreshTalk();
}

function setOrderMode(mode) {
  state.orderMode = mode;
  $("order-reader").classList.toggle("active", mode === "reader");
  $("order-chronology").classList.toggle("active", mode === "chronology");
  renderOutline();
  renderBookReader();
}

function setViewMode(mode) {
  state.viewMode = mode;
  $("mode-edit").classList.toggle("active", mode === "edit");
  $("mode-read").classList.toggle("active", mode === "read");
  if (mode === "read") renderBookReader();
  updateCenterVisibility();
}

async function runPerspective() {
  if (!state.activePieceId) return;
  const perspective = $("perspective-input").value.trim();
  if (!perspective) {
    showToast("Choose a character first.");
    return;
  }
  const res = await api(`/api/pieces/${state.activePieceId}/perspective`, {
    method: "POST",
    body: JSON.stringify({
      perspective,
      respect_reader_order: $("perspective-reader-order").checked,
    }),
  });
  const renderGroup = (title, items) => {
    if (!items.length) return `<div class="epistemic-group"><h3 class="card-title">${esc(title)} (0)</h3><p class="hint-text">None.</p></div>`;
    return `<div class="epistemic-group"><h3 class="card-title">${esc(title)} (${items.length})</h3>` +
      items
        .map(
          (i) => `
        <div class="epistemic-item">
          <div>${esc(i.claim)}</div>
          <div class="hint-text">${esc(i.reason)}</div>
          ${renderCiteButton(i.citation)}
        </div>`
        )
        .join("") +
      `</div>`;
  };
  const root = $("perspective-results");
  root.innerHTML =
    renderGroup("Could know", res.could_know) +
    renderGroup("Keeps to themselves", res.private_to_self) +
    renderGroup("May suspect", res.may_suspect) +
    renderGroup("Reader knows", res.reader_knows) +
    renderGroup("Hidden from them", res.remains_private);
  bindCitationJumps(root);
}

async function draftReply() {
  if (!state.activePieceId) return;
  const perspective = $("perspective-input").value.trim();
  if (!perspective) { showToast("Choose a character first."); return; }
  const draft = await api(`/api/pieces/${state.activePieceId}/reply-draft`, {
    method: "POST",
    body: JSON.stringify({ perspective, guidance: $("reply-guidance").value }),
  });
  const stage = $("reply-draft-stage");
  stage.classList.remove("hidden");
  stage.innerHTML = `
    ${engineBadge(draft.engine_mode, draft.fallback_reason)}
    <div class="hint-text">Not part of your book unless you add it. It draws only on what ${esc(perspective)} could know.</div>
    <div dir="auto">${esc(draft.draft_body)}</div>
    <div class="action-row">
      <button id="btn-accept-reply" class="accent-btn btn-sm" type="button">Add to book</button>
      <button id="btn-discard-reply" class="quiet-btn btn-sm" type="button">Discard</button>
    </div>
  `;
  $("btn-accept-reply").addEventListener("click", async () => {
    const res = await api(`/api/reply-drafts/${draft.draft_id}/accept`, { method: "POST", body: JSON.stringify({}) });
    stage.classList.add("hidden");
    showToast("Added as an unsent draft");
    await loadManuscript(res.piece.piece_id);
  });
  $("btn-discard-reply").addEventListener("click", async () => {
    await api(`/api/reply-drafts/${draft.draft_id}/discard`, { method: "POST" });
    stage.classList.add("hidden");
    showToast("Draft discarded");
  });
}

async function runSurprise() {
  if (!state.activePieceId) return;
  await flushAutosave();
  const method = $("surprise-method").value;
  const res = await api(`/api/pieces/${state.activePieceId}/surprise`, {
    method: "POST",
    body: JSON.stringify({ method, exclude_target_ids: state.excludedTargets }),
  });
  const root = $("surprise-results");
  if (res.abstained) {
    root.innerHTML = `
      <div class="card-soft">
        ${engineBadge(res.engine_mode, res.fallback_reason || res.reason)}
        <h3 class="card-title">Nothing strong enough</h3>
        <p class="hint-text">No connection here is well enough supported to be worth your time. Try again as the book grows.</p>
      </div>
    `;
    return;
  }
  const citesHtml = (res.citations || []).map(renderCiteButton).join("");
  const contrastHtml = res.contrasting_option
    ? `<div class="hint-text" style="margin-top:8px;padding-top:8px;border-top:1px dashed var(--border);"><strong>Contrasting option:</strong> ${esc(res.contrasting_option.target_title)} (${esc(res.contrasting_option.note)})</div>`
    : "";
  root.innerHTML = `
    <div class="card-soft">
      ${engineBadge(res.engine_mode, res.fallback_reason)}
      <h3 class="card-title">${esc(res.pattern_label || res.pattern_type)}</h3>
      ${citesHtml}
      <p>${esc(res.interpretation)}</p>
      <p class="proposal"><strong>You could try:</strong> ${esc(res.proposal)}</p>
      ${contrastHtml}
      <div class="action-row">
        ${res.proposed_edit ? `<button id="btn-try-sbs" class="accent-btn btn-sm" type="button">Try side by side</button>` : ""}
        <button id="btn-pin-conn" class="quiet-btn btn-sm" type="button">Pin</button>
        <button id="btn-diff-reading" class="quiet-btn btn-sm" type="button">Different reading</button>
        <button id="btn-dismiss-conn" class="quiet-btn btn-sm" type="button">Dismiss</button>
      </div>
    </div>
  `;
  bindCitationJumps(root);
  $("btn-pin-conn")?.addEventListener("click", async () => {
    await api(`/api/connections/${res.connection_id}/action`, { method: "POST", body: JSON.stringify({ action: "pin" }) });
    showToast("Pinned");
    await loadManuscript(state.activePieceId);
  });
  $("btn-dismiss-conn")?.addEventListener("click", async () => {
    await api(`/api/connections/${res.connection_id}/action`, { method: "POST", body: JSON.stringify({ action: "dismiss" }) });
    showToast("Dismissed. It won’t come back.");
    root.innerHTML = `<p class="hint-text">Connection dismissed.</p>`;
  });
  $("btn-diff-reading")?.addEventListener("click", async () => {
    state.excludedTargets.push(res.target_piece_id);
    await runSurprise();
  });
  $("btn-try-sbs")?.addEventListener("click", () => {
    openSideBySide(
      res.proposed_edit.rationale,
      res.proposed_edit.before_excerpt,
      res.proposed_edit.proposed_excerpt,
      async (afterText) => {
        const body = $("piece-body").value;
        const before = res.proposed_edit.before_excerpt;
        if (!before || !body.includes(before)) {
          showToast("That passage has changed since, so nothing was replaced.");
          return;
        }
        const next = body.replace(before, () => afterText);
        $("piece-body").value = next;
        state.dirty = true;
        await flushAutosave();
        await api(`/api/connections/${res.connection_id}/action`, { method: "POST", body: JSON.stringify({ action: "accept" }) });
        showToast("Applied");
      }
    );
  });
}

async function runBlindCompare() {
  if (!state.activePieceId) return;
  await flushAutosave();
  const res = await api(`/api/pieces/${state.activePieceId}/surprise/blind-compare`, {
    method: "POST",
    body: JSON.stringify({}),
  });
  const root = $("surprise-results");
  root.innerHTML =
    `<p class="hint-text">Two different ways of searching, unlabelled. Trust the one that surprises you.</p>` +
    res.blind_options
      .map(
        (opt) => `
      <div class="card-soft">
        <h3 class="card-title">${esc(opt.label)}</h3>
        ${
          opt.abstained
            ? `<p class="hint-text">Found nothing strong enough.</p>`
            : `${(opt.citations || []).map(renderCiteButton).join("")}
               <p>${esc(opt.interpretation)}</p>
               <p class="proposal">${esc(opt.proposal)}</p>`
        }
      </div>`
      )
      .join("");
  bindCitationJumps(root);
}

function renderPinnedConnections() {
  const pinned = state.manuscript?.pinned_connections || [];
  $("pinned-connections-wrap").classList.toggle("hidden", pinned.length === 0);
  const list = $("pinned-connections-list");
  list.innerHTML = pinned
    .map(
      (c) => `
    <div class="card-soft" style="padding:8px 10px;">
      <div style="font-size:11.5px;font-weight:600;">${esc(c.pattern_type.replace(/_/g, " "))}</div>
      <div class="hint-text">${esc(c.interpretation.slice(0, 120))}</div>
      ${(c.citations || []).map(renderCiteButton).join("")}
    </div>`
    )
    .join("");
  bindCitationJumps(list);
}

async function runBothWays() {
  if (!state.activePieceId) return;
  await flushAutosave();
  const res = await api(`/api/pieces/${state.activePieceId}/both-ways`, { method: "POST" });
  const root = $("both-ways-results");
  const markers = (res.what_document_displays.internal_markers_found || []).map((m) => m.replace(/_/g, " ")).join(", ") || "none detected";
  const pressHtml = (res.pressure_details || [])
    .map(
      (d) => `
    <div class="epistemic-item">
      <div><strong>${esc(d.kind.replace(/_/g, " "))}</strong>${d.contradiction_kind ? ` (${esc(d.contradiction_kind.replace(/_/g, " "))})` : ""}</div>
      <div class="hint-text">${esc(d.detail)}</div>
      ${renderCiteButton(d.citation)}
      ${d.secondary_citation ? renderCiteButton(d.secondary_citation) : ""}
    </div>`
    )
    .join("");
  const histHtml = res.historical_check
    ? `<div class="card-soft"><h3 class="card-title">Memory and history</h3><p class="hint-text">${esc(res.historical_check.note)}</p></div>`
    : "";
  const revHtml = res.suggested_revision
    ? `<button id="btn-bw-try" class="quiet-btn btn-sm" type="button">See a small change side by side</button>`
    : `<div class="hint-text">Leave it as written.</div>`;
  root.innerHTML = `
    <div class="card-soft">
      ${engineBadge(res.engine_mode, res.fallback_reason)}
      <h3 class="card-title">What the text shows</h3>
      <p><strong>On the page:</strong> ${esc(res.what_document_displays.displayed_sender || "blank")} · markers: ${esc(markers)}</p>
      <p><strong>Proven elsewhere:</strong> ${esc(res.what_is_independently_proven.summary)}</p>
    </div>
    ${pressHtml ? `<div class="card-soft"><h3 class="card-title">What tips it</h3>${pressHtml}</div>` : ""}
    <div class="card-soft">
      <h3 class="card-title">How each reading survives</h3>
      <p><strong>External correspondent:</strong> ${esc(res.how_each_reading_survives.external_correspondent_reading)}</p>
      <p><strong>Solitary origin:</strong> ${esc(res.how_each_reading_survives.solitary_reading)}</p>
      <div style="margin-top:8px;">${revHtml}</div>
    </div>
    ${histHtml}
  `;
  bindCitationJumps(root);
  $("btn-bw-try")?.addEventListener("click", () => {
    openSideBySide(
      res.suggested_revision.rationale,
      res.suggested_revision.before_excerpt,
      res.suggested_revision.proposed_excerpt,
      async (afterText) => {
        const body = $("piece-body").value;
        if (body.includes(res.suggested_revision.before_excerpt)) {
          $("piece-body").value = body.replace(res.suggested_revision.before_excerpt, () => afterText);
          state.dirty = true;
          await flushAutosave();
          showToast("Applied");
        }
      }
    );
  });
}

function updateCompareScopeLabel() {
  const el = $("compare-scope-label");
  if (!el) return;
  const p = state.activePiece;
  if (!p) {
    el.textContent = "Select a piece to test against its scope.";
    return;
  }
  const corr = (p.viewpoint || p.displayed_sender || "unattributed").trim().toLowerCase() || "unattributed";
  el.textContent = `Scope: ${corr} / ${p.form}`;
}

async function runCompareWordings() {
  if (!state.activePieceId) {
    showToast("Select a piece first.");
    return;
  }
  const wordingA = $("compare-wording-a").value;
  const wordingB = $("compare-wording-b").value;
  if (!wordingA.trim() || !wordingB.trim()) {
    showToast("Paste both wording A and wording B.");
    return;
  }
  const res = await api("/api/learning/compare-wordings", {
    method: "POST",
    body: JSON.stringify({
      piece_id: state.activePieceId,
      wording_a: wordingA,
      wording_b: wordingB,
    }),
  });
  const out = $("compare-wordings-result");
  out.classList.remove("hidden");
  const winLabel = res.preferred === "tie" ? "Too close to call" : `Wording ${res.preferred} sounds more like you`;
  const fmtOpt = (label, opt, isWin) => {
    const traits = (opt.features.summary_traits || []).join(", ");
    const rules = (opt.applied_rules || []).map((r) => `${r.feature_key.replace(/_/g, " ")} (${r.delta >= 0 ? "+" : ""}${r.delta})`).join("; ");
    return `
      <div class="compare-opt-line${isWin ? " winner" : ""}">
        <div><strong>${label}</strong></div>
        <div class="hint-text">${esc(traits || "plain")}</div>
        ${rules ? `<div class="hint-text">Applied: ${esc(rules)}</div>` : ""}
      </div>`;
  };
  out.innerHTML =
    `<div><strong>${esc(winLabel)}</strong></div>` +
    `<div class="hint-text">${esc(res.explanation)}</div>` +
    fmtOpt("Wording A", res.option_a, res.preferred === "A") +
    fmtOpt("Wording B", res.option_b, res.preferred === "B");
  await loadPreferences();
}

async function loadPreferences() {
  const data = await api("/api/learning/preferences");
  $("toggle-personalization").checked = Boolean(data.settings.personalization_enabled);
  $("learning-counts").textContent = `Learned from ${data.strong_evidence_count} of your revisions. Small fixes are ignored.`;
  updateCompareScopeLabel();

  const pend = $("pending-inference-card");
  if (state.pendingInference) {
    pend.classList.remove("hidden");
    pend.innerHTML = `
      <div class="card-title">Something I noticed</div>
      <div>${esc(state.pendingInference.description)}</div>
      <div class="action-row">
        <button class="accent-btn btn-sm" type="button" data-p-act="confirm" data-rid="${esc(state.pendingInference.rule_id)}">Confirm</button>
        <button class="quiet-btn btn-sm" type="button" data-p-act="narrow" data-rid="${esc(state.pendingInference.rule_id)}">Narrow scope</button>
        <button class="quiet-btn btn-sm" type="button" data-p-act="contradict" data-rid="${esc(state.pendingInference.rule_id)}">Contradict</button>
        <button class="quiet-btn btn-sm" type="button" data-p-act="undo" data-rid="${esc(state.pendingInference.rule_id)}">Undo</button>
        <button class="quiet-btn btn-sm" type="button" data-p-act="erase" data-rid="${esc(state.pendingInference.rule_id)}">Erase</button>
      </div>
    `;
    bindRuleActions(pend);
  } else {
    pend.classList.add("hidden");
  }

  const list = $("preference-rules-list");
  if (!data.rules.length) {
    list.innerHTML = `<p class="hint-text">Nothing yet. Save a version before and after you revise, and your habits will show up here for you to confirm or erase.</p>`;
    return;
  }
  list.innerHTML = data.rules
    .map(
      (r) => `
    <div class="card-soft">
      <div class="card-title">${esc(r.feature_key.replace(/_/g, " "))} · ${esc(r.status)}</div>
      <div style="font-size:12.5px;margin-bottom:6px;">${esc(r.description)}</div>
      <div class="hint-text">Seen in ${words2(r.supporting_examples)}, against in ${words2(r.counterexamples)}</div>
      <div class="action-row">
        <button class="quiet-btn btn-sm" type="button" data-p-act="confirm" data-rid="${esc(r.rule_id)}">Confirm</button>
        <button class="quiet-btn btn-sm" type="button" data-p-act="narrow" data-rid="${esc(r.rule_id)}">Narrow</button>
        <button class="quiet-btn btn-sm" type="button" data-p-act="contradict" data-rid="${esc(r.rule_id)}">Contradict</button>
        <button class="quiet-btn btn-sm" type="button" data-p-act="undo" data-rid="${esc(r.rule_id)}">Undo last</button>
        <button class="quiet-btn btn-sm" type="button" data-p-act="erase" data-rid="${esc(r.rule_id)}">Erase</button>
      </div>
    </div>`
    )
    .join("");
  bindRuleActions(list);
}

const words2 = (list) => `${(list || []).length} ${(list || []).length === 1 ? "revision" : "revisions"}`;

function bindRuleActions(root) {
  root.querySelectorAll("[data-p-act]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const action = btn.dataset.pAct;
      const rid = btn.dataset.rid;
      await api(`/api/learning/preferences/${rid}/action`, {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      if (state.pendingInference && state.pendingInference.rule_id === rid) {
        state.pendingInference = null;
      }
      showToast(`Updated`);
      await loadPreferences();
    });
  });
}

function openSideBySide(rationale, before, after, onApply) {
  $("sbs-rationale").textContent = rationale || "";
  $("sbs-before").textContent = before || "";
  $("sbs-after").value = after ?? "";
  state.sbsCallback = onApply;
  $("side-by-side-modal").classList.remove("hidden");
}

const REVISION = { autosave: "saved as you wrote", manual_checkpoint: "version you saved", import: "imported", restore: "restored", accepted_edit: "accepted edit" };

async function openRevisionsModal() {
  if (!state.activePieceId) return;
  const data = await api(`/api/pieces/${state.activePieceId}/revisions`);
  const body = $("revisions-list");
  body.innerHTML = (data.revisions || [])
    .map(
      (r) => `
    <div class="rev-row">
      <div class="rev-head">
        <span>${esc(new Date(r.created_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }))} · ${REVISION[r.checkpoint_type] || ""}</span>
        <button class="micro-btn" type="button" data-rev-restore="${esc(r.revision_id)}">Restore</button>
      </div>
      <div class="rev-excerpt" dir="auto">${esc(r.body || "(empty)")}</div>
    </div>`
    )
    .join("");
  body.querySelectorAll("[data-rev-restore]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/pieces/${state.activePieceId}/revisions/${btn.dataset.revRestore}/restore`, { method: "POST" });
      $("revisions-drawer").classList.add("hidden");
      showToast("Restored");
      await loadManuscript(state.activePieceId);
    });
  });
  $("revisions-drawer").classList.remove("hidden");
}

function bindGlobalEvents() {
  $("project-select").addEventListener("change", async (e) => {
    await flushAutosave();
    state.activePieceId = null;
    await api(`/api/projects/${encodeURIComponent(e.target.value)}/select`, { method: "POST" });
    await loadManuscript();
  });
  $("btn-new-project").addEventListener("click", newBook);

  $("order-reader").addEventListener("click", () => setOrderMode("reader"));
  $("order-chronology").addEventListener("click", () => setOrderMode("chronology"));
  $("mode-edit").addEventListener("click", () => setViewMode("edit"));
  $("mode-read").addEventListener("click", () => setViewMode("read"));

  $("btn-toggle-sidebar").addEventListener("click", () => setSidebarVisible(!state.sidebarVisible));
  $("btn-focus-mode").addEventListener("click", () => setFocusMode(!state.focusMode));
  $("btn-exit-focus").addEventListener("click", () => setFocusMode(false));
  
  $("btn-to-world").addEventListener("click", () => goTo("world"));
  $("btn-start-chapter").addEventListener("click", async () => {
    const ch = await api("/api/chapters", { method: "POST", body: JSON.stringify({ title: "Chapter 1" }) });
    const p = await api("/api/pieces", { method: "POST", body: JSON.stringify({ chapter_id: ch.chapter_id, form: "prose", title: "" }) });
    await loadManuscript(p.piece_id);
    $("piece-body").focus();
  });

  $("btn-add-chapter").addEventListener("click", async () => {
    const count = (state.manuscript?.chapters.length || 0) + 1;
    const ch = await api("/api/chapters", { method: "POST", body: JSON.stringify({ title: `Chapter ${count}` }) });
    state.activeChapterId = ch.chapter_id;
    await loadManuscript(state.activePieceId);
    showToast(`Added Chapter ${count}.`);
  });

  $("btn-add-piece").addEventListener("click", async () => {
    let cid = state.activeChapterId || state.manuscript?.chapters[0]?.chapter_id;
    if (!cid) {
      const ch = await api("/api/chapters", { method: "POST", body: JSON.stringify({ title: "Chapter 1" }) });
      cid = ch.chapter_id;
    }
    const p = await api("/api/pieces", { method: "POST", body: JSON.stringify({ chapter_id: cid, form: "prose", title: "" }) });
    await loadManuscript(p.piece_id);
    $("piece-title").focus();
  });

  $("btn-toggle-meta").addEventListener("click", () => $("meta-drawer").classList.toggle("hidden"));
  $("meta-summary-bar").addEventListener("click", () => {
    if ($("meta-drawer").classList.toggle("hidden")) return;
    $(state.activePiece?.displayed_sender ? "m-written-label" : "m-displayed-sender").focus();
  });
  $("btn-give-title").addEventListener("click", () => {
    $("piece-title").classList.remove("hidden");
    $("btn-give-title").classList.add("hidden");
    $("meta-summary-bar").classList.remove("heads");
    updateMetaSummary(state.activePiece);
    $("piece-title").focus();
  });
  $("piece-subject").addEventListener("input", () => { $("m-subject").value = $("piece-subject").value; scheduleAutosave(); });
  $("m-subject").addEventListener("input", () => { $("piece-subject").value = $("m-subject").value; });
  $("btn-close-cfs").addEventListener("click", () => $("citation-focus-strip").classList.add("hidden"));
  $("btn-spellcheck-toggle").addEventListener("click", () => {
    const ta = $("piece-body");
    const next = !ta.spellcheck;
    ta.spellcheck = next;
    $("btn-spellcheck-toggle").textContent = `Turn spellcheck ${next ? "off" : "on"}`;
    $("more-menu").classList.add("hidden");
  });

  // Autosave bindings (silent, never interrupts).
  $("piece-body").addEventListener("input", () => { paper.fit(); updateEditorStats(false); scheduleAutosave(); });
  for (const type of ["input", "keyup", "mouseup"]) $("piece-body").addEventListener(type, () => state.activePieceId && keepPlace(state.activePieceId, $("piece-body").selectionEnd));
  $("piece-title").addEventListener("input", scheduleAutosave);
  $("piece-form-select").addEventListener("change", async () => {
    scheduleAutosave(); // choosing from a menu is a change like any other
    await flushAutosave();
    await loadManuscript(state.activePieceId);
  });
  $("piece-layer-select").addEventListener("change", async () => {
    scheduleAutosave(); // choosing from a menu is a change like any other
    await flushAutosave();
    await loadManuscript(state.activePieceId);
  });
  document.querySelectorAll("#meta-drawer input, #meta-drawer select").forEach((el) => {
    el.addEventListener("change", scheduleAutosave);
  });

  // Playlist controls (event delegation avoids duplicate listeners per row)
  $("playlist-tracks-list").addEventListener("click", (e) => {
    const btn = e.target.closest(".tr-up, .tr-down, .tr-del");
    if (!btn) return;
    const row = btn.closest(".track-row");
    if (!row) return;
    const list = $("playlist-tracks-list");
    if (btn.classList.contains("tr-up")) {
      if (row.previousElementSibling) list.insertBefore(row, row.previousElementSibling);
      renumberTracks();
    } else if (btn.classList.contains("tr-down")) {
      if (row.nextElementSibling) list.insertBefore(row.nextElementSibling, row);
      renumberTracks();
    } else if (btn.classList.contains("tr-del")) {
      row.remove();
      renumberTracks();
    }
  });
  $("btn-add-track").addEventListener("click", () => {
    const list = $("playlist-tracks-list");
    const idx = list.querySelectorAll(".track-row").length;
    const tmp = document.createElement("div");
    tmp.innerHTML = trackRowHtml({ title: "", artist: "", status: "present", annotation: "" }, idx);
    const node = tmp.firstElementChild;
    list.appendChild(node);
    node.querySelector(".tr-title").focus();
  });
  $("btn-save-playlist").addEventListener("click", async () => {
    if (!state.activePieceId) return;
    const heardRaw = $("playlist-heard-version").value;
    const res = await api(`/api/pieces/${state.activePieceId}/playlist`, {
      method: "PUT",
      body: JSON.stringify({
        tracks: readTracksFromDom(),
        recipient_heard_version: heardRaw === "" ? null : Number(heardRaw),
      }),
    });
    const d = res.version_diff;
    const banner = $("playlist-diff-banner");
    banner.classList.remove("hidden");
    banner.textContent = `Saved v${d.new_version} (from v${d.previous_version}) · Added: ${d.added.length} · Removed: ${d.removed.length} · Reordered: ${d.reordered ? "yes" : "no"} · Repeats: ${d.duplicates.length} · Missing gaps: ${d.missing_gaps.length}`;
    renderPlaylistEditor(res.piece);
    showToast(`Playlist saved as version ${d.new_version}.`);
  });

  $("btn-checkpoint").addEventListener("click", async () => {
    if (!state.activePieceId) return;
    await flushAutosave();
    const res = await api(`/api/pieces/${state.activePieceId}/checkpoint`, {
      method: "POST",
      body: JSON.stringify({ body: $("piece-body").value }),
    });
    if (res.learning?.tentative_inference) {
      state.pendingInference = res.learning.tentative_inference;
      showToast("Version saved. Your companion noticed something about your voice.");
    } else {
      showToast("Version saved");
    }
    if (state.activeTab === "learning") await loadPreferences();
  });

  $("btn-undo").addEventListener("click", async () => {
    $("more-menu").classList.add("hidden");
    const res = await api("/api/undo", { method: "POST" });
    if (res.undone) {
      showToast("Undone");
      await loadManuscript(res.piece_id || state.activePieceId);
    } else {
      showToast("Nothing to undo");
    }
  });

  $("btn-delete-piece").addEventListener("click", async () => {
    $("more-menu").classList.add("hidden");
    if (!state.activePieceId) return;
    await api(`/api/pieces/${state.activePieceId}`, { method: "DELETE" });
    showToast("Moved to the drawer. You can restore it from there.");
    state.activePieceId = null;
    await loadManuscript();
  });

  $("btn-revisions").addEventListener("click", () => {
    $("more-menu").classList.add("hidden");
    openRevisionsModal();
  });
  $("btn-close-revisions").addEventListener("click", () => $("revisions-drawer").classList.add("hidden"));
  $("btn-close-sbs").addEventListener("click", () => $("side-by-side-modal").classList.add("hidden"));
  $("btn-sbs-dismiss").addEventListener("click", () => $("side-by-side-modal").classList.add("hidden"));
  $("btn-sbs-apply").addEventListener("click", async () => {
    if (state.sbsCallback) await state.sbsCallback($("sbs-after").value);
    $("side-by-side-modal").classList.add("hidden");
  });

  // Companion tabs
  document.querySelectorAll(".comp-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  $("btn-run-perspective").addEventListener("click", runPerspective);
  $("btn-draft-reply").addEventListener("click", draftReply);
  $("btn-run-surprise").addEventListener("click", runSurprise);
  $("btn-blind-compare").addEventListener("click", runBlindCompare);
  $("btn-run-both-ways").addEventListener("click", runBothWays);
  $("toggle-personalization").addEventListener("change", async (e) => {
    await api("/api/learning/settings", {
      method: "PATCH",
      body: JSON.stringify({ personalization_enabled: e.target.checked }),
    });
    showToast(`Using what it learned: ${e.target.checked ? "on" : "off"}`);
    if ($("compare-wording-a").value.trim() && $("compare-wording-b").value.trim()) {
      await runCompareWordings();
    }
  });
  $("btn-compare-wordings").addEventListener("click", runCompareWordings);

  // Overflow ··· menu
  $("btn-more-menu").addEventListener("click", (e) => {
    e.stopPropagation();
    const menu = $("more-menu");
    const opening = menu.classList.contains("hidden");
    menu.classList.toggle("hidden", !opening);
    $("btn-more-menu").setAttribute("aria-expanded", String(opening));
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".dropdown-wrap")) {
      $("more-menu").classList.add("hidden");
      $("btn-more-menu").setAttribute("aria-expanded", "false");
    }
  });

  for (const [id, kind] of [["btn-export-md-reader", "book-reader"], ["btn-export-md-chron", "book-chronology"], ["btn-export-json", "book-json"]]) {
    $(id).addEventListener("click", async () => {
      $("more-menu").classList.add("hidden");
      await flushAutosave();
      await saveFile(kind);
    });
  }
  $("btn-import-json").addEventListener("click", () => {
    $("more-menu").classList.add("hidden");
    $("import-file-input").click();
  });
  $("import-file-input").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    e.target.value = "";
    let payload;
    try { payload = JSON.parse(await file.text()); } catch { showToast("That file isn't an Afterimage copy."); return; }
    // Importing replaces everything in the book it lands in, so it always gets a book of its own.
    const { projects } = await api("/api/projects");
    const own = payload.project_name || "imported";
    const name = await askText("What should this book be called here?", { value: projects.includes(own) ? `${own}_copy` : own, action: "Open", hint: "Letters, numbers, - and _" });
    if (!name) return;
    if (projects.includes(name)) { showToast(`You already have a book called “${name}”. Choose another name.`); return; }
    await flushAutosave();
    const res = await attempt(() => api("/api/import/json", {
      method: "POST",
      body: JSON.stringify({ payload, target_project: name, replace_existing: true }),
    }));
    if (!res) return;
    state.activePieceId = null;
    await loadProjects();
    await loadManuscript();
    if (document.body.dataset.room !== "book") await goTo(document.body.dataset.room);
    showToast(`Opened “${res.active_project}”${res.imported_pieces ? `, with ${res.imported_pieces} ${res.imported_pieces === 1 ? "piece" : "pieces"}` : ""}.`);
  });
}

async function newBook() {
  const name = await askText("Name your new book", { action: "Create", hint: "Letters, numbers, - and _" });
  if (!name) return;
  await flushAutosave();
  const created = await attempt(() => send("POST", "/api/projects", { name }));
  if (!created) return;
  state.activePieceId = null;
  await loadProjects();
  await loadManuscript();
}

async function refreshTalk() {
  const id = state.activePieceId;
  if (!id || !state.companionVisible || state.activeTab !== "talk") return;
  const { messages } = await api(`/api/pieces/${id}/talk`);
  if (id === state.activePieceId) talk.show(messages);
}

/** Shortcuts that belong to the book. Returns true when one was used. */
function bookKey(e) {
  if (command(e) && e.key === ".") setFocusMode(!state.focusMode);
  else if (command(e) && !e.shiftKey && e.key.toLowerCase() === "b") { setFocusMode(false); setSidebarVisible(!state.sidebarVisible); }
  else if (command(e) && !e.altKey && e.key.toLowerCase() === "s") $("btn-checkpoint").click();
  else if (e.key === "Escape") {
    if (!$("more-menu").classList.contains("hidden")) $("more-menu").classList.add("hidden");
    else if (!$("revisions-drawer").classList.contains("hidden")) $("revisions-drawer").classList.add("hidden");
    else if (!$("side-by-side-modal").classList.contains("hidden")) $("side-by-side-modal").classList.add("hidden");
    else if (state.focusMode) setFocusMode(false);
    else if (state.companionVisible) setCompanionVisible(false);
    else return false;
  } else return false;
  return true;
}

const toggleCompanion = () => { setFocusMode(false); setCompanionVisible(!state.companionVisible); const woken = state.companionVisible && document.body.dataset.model !== "off" && wakeModel(); if (!woken) talk.stop(); attempt(refreshTalk).then(() => { if (woken && state.companionVisible && state.activeTab === "talk" && state.activePieceId && !talk.running) talk.readAhead(woken); }); };

function initBook(deps) {
  ({ openSettings, goTo } = deps);
  paper = new Paper($("piece-body"));
  talk = new Talk($("tab-talk"), { where: () => `/api/pieces/${state.activePieceId}/talk`, before: flushAutosave, settings: openSettings });
  talks.push(talk);
  setSidebarVisible(true);
  setCompanionVisible(false);
  bindGlobalEvents();
  addEventListener("pagehide", saveOnLeaving);
}

/** Always reads the book afresh: passages may have arrived from a morning page. */
async function showBook(pieceId = null) {
  if (pieceId) setViewMode("edit");
  await Promise.all([loadProjects(), loadManuscript(pieceId)]);
  paper.fit();
}

export { bookKey, flushAutosave as saveBook, initBook, setCompanionVisible, setFocusMode, showBook, toggleCompanion };
