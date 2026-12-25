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
import weakref
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

try:
    import numpy as np
except ImportError:  # the app is whole without it
    np = None  # type: ignore[assignment]

from . import hardware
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


@lru_cache(maxsize=1)
def _bytes_table() -> tuple[str, ...]:
    kept = set(range(33, 127)) | set(range(161, 173)) | set(range(174, 256))
    table = [""] * 256
    extra = 0
    for b in range(256):
        if b in kept:
            table[b] = chr(b)
        else:
            table[b] = chr(256 + extra)
            extra += 1
    return tuple(table)


def _bytes_as_letters() -> dict[int, str]:
    return {b: ch for b, ch in enumerate(_bytes_table())}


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
        self.letters = _bytes_table()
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


def _close_listener_resources(conn_box: list[sqlite3.Connection | None], small_box: list[Any]) -> None:
    if small_box and small_box[0] is not None:
        try:
            small_box[0][1].close()
        except Exception:
            pass
        small_box[0] = None
    if conn_box and conn_box[0] is not None:
        try:
            conn_box[0].close()
        except sqlite3.Error:
            pass
        conn_box[0] = None


class Small:
    """The first layers of SmolLM2-135M. Weights stay on disk and are read a layer at a time."""

    WIDTH, HEADS, SHARED, THETA, EPS = 576, 9, 3, 100_000.0, 1e-5

    def __init__(self, path: Path, small_mem: bool = False):
        self.file = path.open("rb")
        self.data = mmap.mmap(self.file.fileno(), 0, access=mmap.ACCESS_READ)
        self._small_mem = small_mem
        if hasattr(self.data, "madvise") and hasattr(mmap, "MADV_SEQUENTIAL"):
            try:
                self.data.madvise(mmap.MADV_SEQUENTIAL)
            except OSError:
                pass
        size = struct.unpack("<Q", self.data[:8])[0]
        self.where = json.loads(self.data[8:8 + size])
        self.base = 8 + size
        self._rope_cache: dict[tuple[int, int], tuple[Any, Any]] = {}
        self._mask_cache: dict[int, Any] = {}

    def close(self) -> None:
        self.data.close()
        self.file.close()

    def _raw(self, name: str) -> Any:
        entry = self.where[name]
        dtype = entry["dtype"]
        kind = {"BF16": np.uint16, "F16": np.float16, "F32": np.float32}[dtype]
        start, end = entry["data_offsets"]
        count = (end - start) // np.dtype(kind).itemsize
        return dtype, np.frombuffer(self.data, dtype=kind, count=count, offset=self.base + start).reshape(entry["shape"])

    def tensor(self, name: str, rows: Any = None) -> Any:
        dtype, raw = self._raw(name)
        raw = raw if rows is None else raw[rows]
        if dtype == "BF16":
            out = np.empty(raw.shape, dtype=np.uint32)
            out[:] = raw
            out <<= 16
            return out.view(np.float32)
        return raw.astype(np.float32)

    def _rope(self, each: int, longest: int) -> tuple[Any, Any]:
        cap = max(LONGEST, longest)
        key = (each, cap)
        cached = self._rope_cache.get(key)
        if cached is None:
            turns = np.arange(cap, dtype=np.float32)[:, None] * self.THETA ** (-np.arange(0, each, 2, dtype=np.float32) / each)
            turns = np.concatenate([turns, turns], -1)
            cached = (np.cos(turns), np.sin(turns))
            self._rope_cache[key] = cached
        return cached[0][:longest], cached[1][:longest]

    def _causal_mask(self, longest: int) -> Any:
        cap = max(LONGEST, longest)
        cached = self._mask_cache.get(cap)
        if cached is None:
            cached = np.triu(np.full((cap, cap), -1e9, np.float32), 1)
            self._mask_cache[cap] = cached
        return cached[:longest, :longest]

    def _norm(self, x: Any, name: str) -> Any:
        inv = np.sqrt((x * x).mean(-1, keepdims=True) + self.EPS)
        np.reciprocal(inv, out=inv)
        y = x * inv
        y *= self.tensor(name)
        return y

    def read(self, batch: Sequence[Sequence[int]]) -> Any:
        """One vector for each list of tokens: the mean of its states after LAYER layers."""
        count, longest, each = len(batch), max(map(len, batch)), self.WIDTH // self.HEADS
        groups = self.HEADS // self.SHARED
        scale = each ** -0.5
        half = each // 2
        ids = np.zeros((count, longest), int)
        mask = np.zeros((count, longest, 1), np.float32)
        for row, tokens in enumerate(batch):
            ids[row, :len(tokens)] = tokens
            mask[row, :len(tokens)] = 1
        used, back = np.unique(ids, return_inverse=True)
        x = self.tensor("model.embed_tokens.weight", used)[back.reshape(ids.shape)]
        cos, sin = self._rope(each, longest)

        def turned(q: Any) -> Any:
            return q * cos + np.concatenate([-q[..., half:], q[..., :half]], -1) * sin

        later = self._causal_mask(longest)
        for n in range(LAYER):
            at = f"model.layers.{n}."
            y = self._norm(x, at + "input_layernorm.weight")
            q, k, v = (
                (y @ self.tensor(f"{at}self_attn.{part}_proj.weight").T).reshape(count, longest, heads, each).transpose(0, 2, 1, 3)
                for part, heads in (("q", self.HEADS), ("k", self.SHARED), ("v", self.SHARED))
            )
            q_rot = turned(q).reshape(count, self.SHARED, groups, longest, each)
            k_rot = turned(k)[:, :, None, :, :]
            v_bc = v[:, :, None, :, :]
            look = (q_rot @ k_rot.swapaxes(-1, -2)) * scale + later
            look -= look.max(-1, keepdims=True)
            np.exp(look, out=look)
            look /= look.sum(-1, keepdims=True)
            y = (look @ v_bc).reshape(count, self.HEADS, longest, each).transpose(0, 2, 1, 3).reshape(count, longest, self.WIDTH)
            x += y @ self.tensor(at + "self_attn.o_proj.weight").T
            y = self._norm(x, at + "post_attention_layernorm.weight")
            gate = y @ self.tensor(at + "mlp.gate_proj.weight").T
            sig = np.exp(-gate)
            sig += 1.0
            gate /= sig
            gate *= y @ self.tensor(at + "mlp.up_proj.weight").T
            x += gate @ self.tensor(at + "mlp.down_proj.weight").T
            del q, k, v, q_rot, k_rot, v_bc, look, gate, sig, y
        result = _unit((_unit(x) * mask).sum(1))
        if self._small_mem and hasattr(self.data, "madvise") and hasattr(mmap, "MADV_DONTNEED"):
            try:
                self.data.madvise(mmap.MADV_DONTNEED)
            except OSError:
                pass
        return result


class Listener:
    """Remembers what it heard in each passage, by fingerprint only: the words themselves are not kept here."""

    def __init__(
        self,
        data_dir: Path,
        small_mem: bool = False,
        pause_when: Callable[[], bool] | None = None,
        idle_seconds: float | None = None,
    ):
        self.home = Path(data_dir) / "listener"
        self.lock = threading.RLock()
        self.small_mem = small_mem
        self.pause_when = pause_when
        self.batch_size = 4 if small_mem else 8
        self.idle_seconds = (45.0 if small_mem else 180.0) if idle_seconds is None else idle_seconds
        self._idle_timer: threading.Timer | None = None
        self._let_go = False  # somebody wants the small model gone as soon as the passages in hand have been heard
        self.small: tuple[Words, Small] | None = None
        self.heard: dict[str, Any] = {}
        self._proj: dict[str, Any] = {}
        self._proj_turn: str = ""
        self._conn: sqlite3.Connection | None = None
        self._conn_box: list[sqlite3.Connection | None] = [None]
        self._small_box: list[Any] = [None]
        self._finalizer = weakref.finalize(self, _close_listener_resources, self._conn_box, self._small_box)
        self.waiting: threading.Thread | None = None

    def release_model(self) -> bool:
        """Close the SmolLM2 mmap and tokenizer while keeping already-heard vectors in memory. Never waits: if it is hearing
        something just now, it does this itself right after, and False comes back."""
        self._let_go = True
        if not self.lock.acquire(blocking=False):
            return False
        try:
            self._let_go = False
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            had = self.small is not None or self._small_box[0] is not None
            if self.small is not None:
                try:
                    self.small[1].close()
                except Exception:
                    pass
                self.small = None
            if self._small_box[0] is not None:
                try:
                    self._small_box[0][1].close()
                except Exception:
                    pass
                self._small_box[0] = None
            return had
        finally:
            self.lock.release()

    def _arm_idle_release(self) -> None:
        if self.idle_seconds <= 0:
            return
        with self.lock:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
            timer = threading.Timer(self.idle_seconds, self.release_model)
            timer.daemon = True
            self._idle_timer = timer
            timer.start()

    def close(self) -> None:
        with self.lock:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            self.small = None
            self._conn = None
            _close_listener_resources(self._conn_box, self._small_box)

    def ready(self) -> bool:
        return np is not None and TURN.exists() and all((self.home / name).exists() for name in FILES)

    def state(self) -> dict[str, Any]:
        return {"ready": self.ready(), "possible": np is not None, "size_mb": round(sum(size for _, size in FILES.values()) / 1e6)}

    def _db(self) -> sqlite3.Connection:
        if self._conn is None:
            conn = sqlite3.connect(self.home / "heard.sqlite3", timeout=10, check_same_thread=False)
            conn.execute("CREATE TABLE IF NOT EXISTS heard (mark TEXT PRIMARY KEY, states BLOB NOT NULL)")
            self._conn = conn
            self._conn_box[0] = conn
        return self._conn

    @staticmethod
    def _mark(text: str) -> str:
        return hashlib.sha256(f"{LAYER}:{' '.join(text.split())}".encode()).hexdigest()[:32]

    def _recall(self, marks: set[str]) -> None:
        missing = list(marks - self.heard.keys())
        if not missing:
            return
        conn = self._db()
        for i in range(0, len(missing), 400):
            some = missing[i:i + 400]
            for mark, states in conn.execute(f"SELECT mark, states FROM heard WHERE mark IN ({','.join('?' * len(some))})", some):
                self.heard[mark] = np.frombuffer(states, np.float16).astype(np.float32)

    def hear(self, texts: Sequence[str], seconds: float = 3.0) -> dict[str, Any]:
        """States for each text. Whatever isn't heard in time is left out, and finished in the background."""
        if not self.ready() or not texts:
            return {}
        marks = {t: self._mark(t) for t in texts if t.strip()}
        encoded = False
        if not self.lock.acquire(timeout=seconds):  # busy with other passages: go by what it has heard already
            return {t: self.heard[m] for t, m in marks.items() if m in self.heard}
        try:
            self._recall(set(marks.values()))
            new = sorted({m: t for t, m in marks.items() if m not in self.heard}.items(), key=lambda kv: len(kv[1]))
            until = time.monotonic() + seconds
            step = self.batch_size
            while new and time.monotonic() < until and not self._let_go:
                some, new = new[:step], new[step:]
                try:
                    self._listen(some)
                    encoded = True
                except (OSError, ValueError, KeyError, MemoryError, sqlite3.Error):
                    return {t: self.heard[m] for t, m in marks.items() if m in self.heard}  # never stand between the writer and an answer
            if encoded:
                self._arm_idle_release()
        finally:
            self.lock.release()
        if self._let_go:
            self.release_model()
        if new and seconds < 60:
            self.catch_up([t for _, t in new])
        return {t: self.heard[m] for t, m in marks.items() if m in self.heard}

    def _listen(self, some: list[tuple[str, str]]) -> None:
        if self.small is None:
            self.small = (Words(self.home / "tokenizer.json"), Small(self.home / "model.safetensors", small_mem=self.small_mem))
            self._small_box[0] = self.small
        words, small = self.small
        batch = [(mark, words(" ".join(text.split()))) for mark, text in some]
        batch = [(mark, tokens) for mark, tokens in batch if tokens]
        if not batch:
            return
        states = small.read([tokens for _, tokens in batch]).astype(np.float16)
        conn = self._db()
        with conn:
            conn.executemany("INSERT OR REPLACE INTO heard VALUES (?, ?)", [(m, s.tobytes()) for (m, _), s in zip(batch, states)])
        for (mark, _), s in zip(batch, states):
            self.heard[mark] = s.astype(np.float32)

    def catch_up(self, texts: Sequence[str]) -> None:
        """Hear these when nothing else is going on."""
        if not self.ready() or (self.waiting and self.waiting.is_alive()):
            return

        def work() -> None:
            hardware.set_background_qos()
            step = self.batch_size
            pause = 0.25 if self.small_mem else 0.15
            for i in range(0, len(texts), step):
                waited = 0.0
                while (self.pause_when and self.pause_when()) or hardware.memory_pressure() >= 4:
                    self.release_model()
                    if waited >= 60.0:
                        return
                    time.sleep(0.5)
                    waited += 0.5
                self.hear(texts[i:i + step], seconds=90)
                time.sleep(pause)  # leave room for the app
            if self.small_mem:
                self.release_model()

        self.waiting = threading.Thread(target=work, daemon=True, name="listener")
        self.waiting.start()

    @staticmethod
    def turn(states: Any, centre: Any) -> Any:
        return _unit((states - centre) @ _turning(str(TURN)))

    def _projected(self, texts: Sequence[str], heard: dict[str, Any]) -> Any:
        turn_path = str(TURN)
        if self._proj_turn != turn_path:
            self._proj.clear()
            self._proj_turn = turn_path
        marks: list[str] = []
        to_compute: dict[str, Any] = {}
        for t in texts:
            m = self._mark(t)
            marks.append(m)
            if m not in self._proj and m not in to_compute:
                to_compute[m] = heard[t]
        if to_compute:
            keys = list(to_compute)
            turned_mat = np.stack([to_compute[k] for k in keys]) @ _turning(turn_path)
            for k, row in zip(keys, turned_mat):
                self._proj[k] = row
        return np.stack([self._proj[m] for m in marks])

    def likeness(self, text: str, kept: Sequence[str]) -> list[float | None]:
        """How much each kept passage has in common with this one. None where it hasn't been heard yet."""
        heard = self.hear([text, *kept])
        if text not in heard or len(heard) < 8:  # too few to know what is ordinary here
            return [None] * len(kept)
        order = list(heard)
        proj = self._projected(order, heard)
        turned = dict(zip(order, _unit(proj - proj.mean(0))))
        return [float(turned[k] @ turned[text]) if k in turned else None for k in kept]

    def sounds_like(self, page: Sequence[str], said: dict[str, list[str]]) -> dict[str, float]:
        """How much more a page (its passages) is in one voice than in the others. {} when there isn't enough to go by."""
        heard = self.hear([*page, *(t for ts in said.values() for t in ts)])
        groups = {who: [t for t in ts if t in heard] for who, ts in said.items()}
        if not all(t in heard for t in page) or len(groups) < 2 or min(map(len, groups.values())) < 3:
            return {}
        proj_groups = {who: self._projected(ts, heard) for who, ts in groups.items()}
        centre = np.mean([g.mean(0) for g in proj_groups.values()], 0)  # each voice counts the same, however much it has said
        proj_page = self._projected(page, heard)
        mine = _unit(_unit(proj_page - centre).mean(0))
        near = {who: float(mine @ _unit(_unit(g - centre).mean(0))) for who, g in proj_groups.items()}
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
