"""The listener: this repository's own small model, hearing which passages belong together and whose voice a page is in.

It is the frozen SmolLM2-135M from the root experiments, read the way features.py reads it (the mean of one layer's
states) and turned by a partial whitening, as Memory.observe does in memory.py. The turn was learned once from
public-domain books (HANDOVER.md says how) and is re-centred on the writer's own pages, so it works from the first
few and nothing has to be retrained. It runs here in plain numpy: no torch, no server, one layer in memory at a time.

It cannot talk. The local model does that. This one only listens, and everything works without it.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import mmap
import re
import sqlite3
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator, Sequence

try:
    import numpy as np
except ImportError:  # the app is whole without it
    np = None  # type: ignore[assignment]

from .lookup import trusted

LAYER = 24
LONGEST = 130  # tokens of a passage that are read
TURN = Path(__file__).with_name("listener_turn.npy")
# The same frozen files as download.py, checked against the same hashes (sources.json).
SOURCE = "https://huggingface.co/HuggingFaceTB/SmolLM2-135M-Instruct/resolve/12fd25f77366fa6b3b4b768ec3050bf629380bac/"
FILES = {
    "tokenizer.json": ("9ca9acddb6525a194ec8ac7a87f24fbba7232a9a15ffa1af0c1224fcd888e47c", 2_104_556),
    "model.safetensors": ("5af571cbf074e6d21a03528d2330792e532ca608f24ac70a143f6b369968ab8c", 269_060_552),
}
_PIECES = re.compile(r"'(?:[sdmt]|ll|ve|re)| ?[^\W\d_]+| ?\d| ?(?:[^\s\w]|_)+|\s+(?!\S)|\s+")


def _bytes_as_letters() -> dict[int, str]:
    kept = [*range(33, 127), *range(161, 173), *range(174, 256)]
    letters = {b: chr(b) for b in kept}
    for n, b in enumerate(b for b in range(256) if b not in letters):
        letters[b] = chr(256 + n)
    return letters


@lru_cache(maxsize=1)
def _turning(path: str) -> Any:
    """The whole matrix, from the half of it that is kept."""
    half = np.load(path).astype(np.float32)
    side = int((2 * len(half)) ** 0.5)
    full = np.zeros((side, side), np.float32)
    full[np.tril_indices(side)] = half
    return full + np.tril(full, -1).T


class Words:
    """The model's own byte-level word pieces."""

    def __init__(self, path: Path):
        model = json.loads(path.read_text(encoding="utf-8"))["model"]
        self.vocab: dict[str, int] = model["vocab"]
        self.rank = {tuple(m.split(" ")) if isinstance(m, str) else tuple(m): i for i, m in enumerate(model["merges"])}
        self.letters = _bytes_as_letters()
        self.known: dict[str, list[int]] = {}

    def _split(self, word: str) -> list[int]:
        parts = [self.letters[b] for b in word.encode("utf-8")]
        while len(parts) > 1:
            best, at = min((self.rank.get(pair, 1 << 30), i) for i, pair in enumerate(zip(parts, parts[1:])))
            if best == 1 << 30:
                break
            parts[at:at + 2] = [parts[at] + parts[at + 1]]
        return [self.vocab[p] for p in parts if p in self.vocab]

    def __call__(self, text: str) -> list[int]:
        out: list[int] = []
        for word in _PIECES.findall(text):
            if word not in self.known:
                self.known[word] = self._split(word)
            out += self.known[word]
            if len(out) >= LONGEST:
                break
        return out[:LONGEST]


def _unit(x: Any) -> Any:
    return x / np.linalg.norm(x, axis=-1, keepdims=True).clip(1e-9)


class Small:
    """The first layers of SmolLM2-135M. Weights stay on disk and are read a layer at a time."""

    WIDTH, HEADS, SHARED, THETA, EPS = 576, 9, 3, 100_000.0, 1e-5

    def __init__(self, path: Path):
        self.file = path.open("rb")
        self.data = mmap.mmap(self.file.fileno(), 0, access=mmap.ACCESS_READ)
        size = struct.unpack("<Q", self.data[:8])[0]
        self.where = json.loads(self.data[8:8 + size])
        self.base = 8 + size

    def close(self) -> None:
        self.data.close()
        self.file.close()

    def _raw(self, name: str) -> Any:
        entry = self.where[name]
        kind = {"BF16": np.uint16, "F16": np.float16, "F32": np.float32}[entry["dtype"]]
        start, end = entry["data_offsets"]
        return entry["dtype"], np.frombuffer(self.data[self.base + start:self.base + end], kind).reshape(entry["shape"])

    def tensor(self, name: str, rows: Any = None) -> Any:
        dtype, raw = self._raw(name)
        raw = raw if rows is None else raw[rows]
        return (raw.astype(np.uint32) << 16).view(np.float32) if dtype == "BF16" else raw.astype(np.float32)

    def _norm(self, x: Any, name: str) -> Any:
        return x / np.sqrt((x * x).mean(-1, keepdims=True) + self.EPS) * self.tensor(name)

    def read(self, batch: Sequence[Sequence[int]]) -> Any:
        """One vector for each list of tokens: the mean of its states after LAYER layers."""
        count, longest, each = len(batch), max(map(len, batch)), self.WIDTH // self.HEADS
        ids = np.zeros((count, longest), int)
        mask = np.zeros((count, longest, 1), np.float32)
        for row, tokens in enumerate(batch):
            ids[row, :len(tokens)] = tokens
            mask[row, :len(tokens)] = 1
        used, back = np.unique(ids, return_inverse=True)
        x = self.tensor("model.embed_tokens.weight", used)[back.reshape(ids.shape)]
        turns = np.arange(longest, dtype=np.float32)[:, None] * self.THETA ** (-np.arange(0, each, 2, dtype=np.float32) / each)
        turns = np.concatenate([turns, turns], -1)
        cos, sin = np.cos(turns), np.sin(turns)

        def turned(q: Any) -> Any:
            return q * cos + np.concatenate([-q[..., each // 2:], q[..., :each // 2]], -1) * sin

        later = np.triu(np.full((longest, longest), -1e9, np.float32), 1)
        for n in range(LAYER):
            at = f"model.layers.{n}."
            y = self._norm(x, at + "input_layernorm.weight")
            q, k, v = (
                (y @ self.tensor(f"{at}self_attn.{part}_proj.weight").T).reshape(count, longest, heads, each).transpose(0, 2, 1, 3)
                for part, heads in (("q", self.HEADS), ("k", self.SHARED), ("v", self.SHARED))
            )
            q, k = turned(q), np.repeat(turned(k), self.HEADS // self.SHARED, 1)
            look = q @ k.transpose(0, 1, 3, 2) / each**0.5 + later
            look = np.exp(look - look.max(-1, keepdims=True))
            look /= look.sum(-1, keepdims=True)
            y = (look @ np.repeat(v, self.HEADS // self.SHARED, 1)).transpose(0, 2, 1, 3).reshape(count, longest, self.WIDTH)
            x = x + y @ self.tensor(at + "self_attn.o_proj.weight").T
            y = self._norm(x, at + "post_attention_layernorm.weight")
            gate = y @ self.tensor(at + "mlp.gate_proj.weight").T
            x = x + (gate / (1 + np.exp(-gate)) * (y @ self.tensor(at + "mlp.up_proj.weight").T)) @ self.tensor(at + "mlp.down_proj.weight").T
        return _unit((_unit(x) * mask).sum(1))


class Listener:
    """Remembers what it heard in each passage, by fingerprint only: the words themselves are not kept here."""

    def __init__(self, data_dir: Path):
        self.home = Path(data_dir) / "listener"
        self.lock = threading.RLock()
        self.small: tuple[Words, Small] | None = None
        self.heard: dict[str, Any] = {}
        self.waiting: threading.Thread | None = None

    def ready(self) -> bool:
        return np is not None and TURN.exists() and all((self.home / name).exists() for name in FILES)

    def state(self) -> dict[str, Any]:
        return {"ready": self.ready(), "possible": np is not None, "size_mb": round(sum(size for _, size in FILES.values()) / 1e6)}

    def _db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.home / "heard.sqlite3", timeout=10)
        conn.execute("CREATE TABLE IF NOT EXISTS heard (mark TEXT PRIMARY KEY, states BLOB NOT NULL)")
        return conn

    @staticmethod
    def _mark(text: str) -> str:
        return hashlib.sha256(f"{LAYER}:{' '.join(text.split())}".encode()).hexdigest()[:32]

    def _recall(self, marks: set[str]) -> None:
        missing = list(marks - self.heard.keys())
        if not missing:
            return
        conn = self._db()
        try:
            for i in range(0, len(missing), 400):
                some = missing[i:i + 400]
                for mark, states in conn.execute(f"SELECT mark, states FROM heard WHERE mark IN ({','.join('?' * len(some))})", some):
                    self.heard[mark] = np.frombuffer(states, np.float16).astype(np.float32)
        finally:
            conn.close()

    def hear(self, texts: Sequence[str], seconds: float = 3.0) -> dict[str, Any]:
        """States for each text. Whatever isn't heard in time is left out, and finished in the background."""
        if not self.ready() or not texts:
            return {}
        marks = {t: self._mark(t) for t in texts if t.strip()}
        with self.lock:
            self._recall(set(marks.values()))
            new = sorted({m: t for t, m in marks.items() if m not in self.heard}.items(), key=lambda kv: len(kv[1]))
            until = time.monotonic() + seconds
            while new and time.monotonic() < until:
                some, new = new[:8], new[8:]
                try:
                    self._listen(some)
                except (OSError, ValueError, KeyError, MemoryError, sqlite3.Error):
                    return {t: self.heard[m] for t, m in marks.items() if m in self.heard}  # never stand between the writer and an answer
        if new and seconds < 60:
            self.catch_up([t for _, t in new])
        return {t: self.heard[m] for t, m in marks.items() if m in self.heard}

    def _listen(self, some: list[tuple[str, str]]) -> None:
        if self.small is None:
            self.small = (Words(self.home / "tokenizer.json"), Small(self.home / "model.safetensors"))
        words, small = self.small
        batch = [(mark, words(" ".join(text.split()))) for mark, text in some]
        batch = [(mark, tokens) for mark, tokens in batch if tokens]
        if not batch:
            return
        states = small.read([tokens for _, tokens in batch]).astype(np.float16)
        conn = self._db()
        try:
            with conn:
                conn.executemany("INSERT OR REPLACE INTO heard VALUES (?, ?)", [(m, s.tobytes()) for (m, _), s in zip(batch, states)])
        finally:
            conn.close()
        for (mark, _), s in zip(batch, states):
            self.heard[mark] = s.astype(np.float32)

    def catch_up(self, texts: Sequence[str]) -> None:
        """Hear these when nothing else is going on."""
        if not self.ready() or (self.waiting and self.waiting.is_alive()):
            return

        def work() -> None:
            for i in range(0, len(texts), 8):
                self.hear(texts[i:i + 8], seconds=90)
                time.sleep(0.15)  # leave room for the app

        self.waiting = threading.Thread(target=work, daemon=True, name="listener")
        self.waiting.start()

    @staticmethod
    def turn(states: Any, centre: Any) -> Any:
        return _unit((states - centre) @ _turning(str(TURN)))

    def likeness(self, text: str, kept: Sequence[str]) -> list[float | None]:
        """How much each kept passage has in common with this one. None where it hasn't been heard yet."""
        heard = self.hear([text, *kept])
        if text not in heard or len(heard) < 8:  # too few to know what is ordinary here
            return [None] * len(kept)
        order = list(heard)
        turned = dict(zip(order, self.turn(np.stack([heard[t] for t in order]), np.stack([heard[t] for t in order]).mean(0))))
        return [float(turned[k] @ turned[text]) if k in turned else None for k in kept]

    def sounds_like(self, page: Sequence[str], said: dict[str, list[str]]) -> dict[str, float]:
        """How much more a page (its passages) is in one voice than in the others. {} when there isn't enough to go by."""
        heard = self.hear([*page, *(t for ts in said.values() for t in ts)])
        groups = {who: [heard[t] for t in ts if t in heard] for who, ts in said.items()}
        if not all(t in heard for t in page) or len(groups) < 2 or min(map(len, groups.values())) < 3:
            return {}
        centre = np.mean([np.mean(g, 0) for g in groups.values()], 0)  # each voice counts the same, however much it has said
        mine = _unit(self.turn(np.stack([heard[t] for t in page]), centre).mean(0))
        near = {who: float(mine @ _unit(self.turn(np.stack(g), centre).mean(0))) for who, g in groups.items()}
        return {who: near[who] - max(v for other, v in near.items() if other != who) for who in near}

    # Getting it ---------------------------------------------------------------

    def fetch(self) -> Iterator[dict[str, Any]]:
        """Download the small model, checking every byte of it. Stopping part-way is fine."""
        if np is None:
            yield {"error": "The listener needs numpy, which isn't installed here."}
            return
        self.home.mkdir(parents=True, exist_ok=True)
        with (self.home / "getting").open("w") as turn:  # the installer and Settings may both be asked for it
            try:
                fcntl.flock(turn, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                yield {"error": "It is already on its way."}
                return
            yield from self._fetch()

    def _fetch(self) -> Iterator[dict[str, Any]]:
        total = sum(size for _, size in FILES.values())
        before = 0
        for name, (expected, size) in FILES.items():
            path, part = self.home / name, self.home / f"{name}.part"
            if not path.exists():
                have = part.stat().st_size if part.exists() else 0
                request = urllib.request.Request(SOURCE + name, headers={"User-Agent": "Afterimage", **({"Range": f"bytes={have}-"} if have else {})})
                try:
                    with urllib.request.urlopen(request, timeout=60, context=trusted()) as reply, part.open("ab" if have and reply.status == 206 else "wb") as out:
                        have, told = out.tell(), time.monotonic()
                        while chunk := reply.read(1 << 18):
                            out.write(chunk)
                            have += len(chunk)
                            if time.monotonic() - told > 0.3:
                                told = time.monotonic()
                                yield {"done": before + have, "total": total}
                except (urllib.error.URLError, OSError) as exc:
                    if not (isinstance(exc, urllib.error.HTTPError) and exc.code == 416):  # 416: we already had all of it
                        yield {"error": "The download stopped. Check your connection and try again; it carries on from where it was."}
                        return
                digest = hashlib.sha256()
                with part.open("rb") as f:
                    while chunk := f.read(1 << 20):
                        digest.update(chunk)
                if digest.hexdigest() != expected:
                    part.unlink()
                    yield {"error": "What arrived wasn't the file that was expected, so it was thrown away. Try again."}
                    return
                part.replace(path)
            before += size
            yield {"done": before, "total": total}
        yield {"ready": True}


def main() -> int:
    from .config import get_data_dir

    listener = Listener(get_data_dir())
    if listener.ready():
        print("The listener is already here.")
        return 0
    shown = -1
    for step in listener.fetch():
        if "error" in step:
            print(f"\n{step['error']}")
            return 1
        percent = 100 if step.get("ready") else step["done"] * 100 // step["total"]
        if percent != shown:
            shown = percent
            print(f"\r  {percent}%", end="", flush=True)
    print()
    return 0


__all__ = ["FILES", "Listener"]

if __name__ == "__main__":
    sys.exit(main())
