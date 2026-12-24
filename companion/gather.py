"""Bring in what is already written, from Obsidian, Apple Notes, files or a paste. Originals are only ever read."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_NOTES = 6000
MAX_BYTES = 1_000_000

_FRONT = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.S)
_LINK = re.compile(r"(!?)\[\[([^\]|#^]*)(?:[#^][^\]|]*)?(?:\|([^\]]*))?\]\]")
_COMMENT = re.compile(r"%%.*?%%", re.S)
_RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,}|(?:\*\s){2,}\*|⁂|~{3,})\s*$")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_DAILY = re.compile(r"^\d{4}[-_. ]\d{2}[-_. ]\d{2}")

NOTES_SCRIPT = r"""
function run() {
  const app = Application("Notes");
  const seen = {}, out = [];
  const each = (get) => { try { return get(); } catch (e) { return null; } };
  const visit = (folder, account) => {
    const name = folder.name();
    if (name === "Recently Deleted") return;
    const ids = folder.notes.id(), names = folder.notes.name(), dates = folder.notes.modificationDate();
    const bodies = each(() => folder.notes.plaintext()), locked = each(() => folder.notes.passwordProtected()) || [];
    ids.forEach((id, i) => {
      if (seen[id] || locked[i]) return;
      seen[id] = true;
      const body = bodies ? bodies[i] : each(() => folder.notes.byId(id).plaintext());
      if (body) out.push({ ref: id, title: names[i], folder: name, body: body, modified: dates[i] ? dates[i].toISOString() : "" });
    });
    folder.folders().forEach((inner) => visit(inner, account));
  };
  app.accounts().forEach((account) => account.folders().forEach((folder) => visit(folder, account)));
  return JSON.stringify(out);
}
"""


class GatherError(Exception):
    """Something the writer can act on, in plain words."""


# Obsidian ---------------------------------------------------------------


def _obsidian_configs() -> list[Path]:
    home = Path.home()
    return [
        home / "Library/Application Support/obsidian/obsidian.json",
        Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "obsidian/obsidian.json",
    ]


def vaults() -> list[dict[str, str]]:
    """The vaults Obsidian itself knows about. No other folder can be read through this."""
    out = {}
    for config in _obsidian_configs():
        try:
            listed = json.loads(config.read_text(encoding="utf-8")).get("vaults", {})
        except (OSError, ValueError, AttributeError):
            continue
        for key, vault in listed.items():
            path = Path(str(vault.get("path", "")))
            if path.is_absolute() and path.is_dir():
                out[key] = {"id": key, "name": path.name, "path": str(path)}
    return sorted(out.values(), key=lambda v: v["name"].casefold())


def read_vault(vault_id: str) -> list[dict[str, Any]]:
    vault = next((v for v in vaults() if v["id"] == vault_id), None)
    if vault is None:
        raise GatherError("Obsidian doesn't list that vault any more.")
    root = Path(vault["path"])
    try:
        os.listdir(root)
    except PermissionError as exc:
        raise GatherError("macOS didn't let Afterimage open that folder. Allow it in System Settings, Privacy & Security, Files and Folders.") from exc
    out = []
    for folder, inner, names in os.walk(root):
        inner[:] = sorted(d for d in inner if not d.startswith("."))
        for name in sorted(names):
            if name.startswith(".") or not name.lower().endswith((".md", ".txt")):
                continue
            path = Path(folder) / name
            try:
                if path.is_symlink() or path.stat().st_size > MAX_BYTES:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
            except OSError:
                continue
            where = path.parent.relative_to(root)
            out.append({"ref": str(path.relative_to(root)), "title": path.stem, "folder": "" if where == Path(".") else str(where), "body": text, "modified": modified})
            if len(out) >= MAX_NOTES:
                return out
    return out


# Apple Notes ------------------------------------------------------------


def notes_available() -> bool:
    return sys.platform == "darwin"


def read_notes() -> list[dict[str, Any]]:
    if not notes_available():
        raise GatherError("Apple Notes can only be read on a Mac.")
    try:
        done = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", NOTES_SCRIPT], capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired as exc:
        raise GatherError("Notes took too long to answer. Open Notes, let it finish syncing, and try again.") from exc
    if done.returncode != 0:
        if "-1743" in done.stderr or "not allowed" in done.stderr.lower() or "not authori" in done.stderr.lower():
            raise GatherError("macOS didn't let Afterimage read Notes. Allow it in System Settings, Privacy & Security, Automation, then try again.")
        raise GatherError("Notes couldn't be read. You can still copy a note and paste it here.")
    try:
        return json.loads(done.stdout)[:MAX_NOTES]
    except ValueError as exc:
        raise GatherError("Notes sent back something unreadable. You can still copy a note and paste it here.") from exc


# Turning notes into scraps ----------------------------------------------


def clean(text: str) -> tuple[str, list[str]]:
    """Take away Obsidian's plumbing and keep the words. Links are returned: they are names the writer chose."""
    text = text.replace("\r\n", "\n").replace("\ufeff", "")
    text = _COMMENT.sub("", _FRONT.sub("", text, count=1))
    links: list[str] = []

    def plain(m: re.Match[str]) -> str:
        if m.group(1):
            return ""
        target = m.group(2).split("/")[-1].strip()
        if target and not _DAILY.match(target) and target not in links:
            links.append(target)
        return (m.group(3) or target).strip()

    return re.sub(r"\n{3,}", "\n\n", _LINK.sub(plain, text)).strip(), links


def split(body: str, title: str = "") -> list[tuple[str, str]]:
    """Cut a note where its writer drew a line or a heading. (title, text) for each part that holds words."""
    parts: list[tuple[str, list[str]]] = [(title, [])]
    for line in body.split("\n"):
        heading = _HEADING.match(line)
        if _RULE.match(line):
            parts.append((title, []))
        elif heading:
            parts.append((heading.group(1), []))
        else:
            parts[-1][1].append(line)
    out = [(name, "\n".join(lines).strip()) for name, lines in parts]
    return [(name, text) for name, text in out if re.search(r"\w", text)]


def _without_title(title: str, body: str) -> str:
    """Apple Notes repeats the title as the first line. Drop it only when something follows."""
    first, _, rest = body.partition("\n")
    return rest.strip() if rest.strip() and first.strip() == title.strip() else body


def scraps(note: dict[str, Any], source: str, cut: bool = True) -> list[dict[str, Any]]:
    title = (note.get("title") or "").strip()
    body, links = clean(note.get("body") or "")
    if source == "notes":
        body = _without_title(title, body)
    parts = split(body, title) if cut else [(title, body)]
    return [
        {"title": name, "body": text, "source": source, "source_ref": str(note.get("ref") or ""), "hints": [link for link in links if link in text]}
        for name, text in parts
        if text.strip()
    ]


def summary(note: dict[str, Any], source: str) -> dict[str, Any]:
    body, _ = clean(note["body"])
    if source == "notes":
        body = _without_title(note["title"], body)
    flat = " ".join(re.sub(r"^\s*(?:#{1,6}\s+|>\s?|[-*+]\s+(?:\[.\]\s+)?|-{3,}\s*$|\*{3,}\s*$)", "", body, flags=re.M).replace("**", "").split())
    return {"ref": note["ref"], "title": note["title"], "folder": note["folder"], "modified": note["modified"], "words": len(flat.split()), "excerpt": flat[:200]}
