"""Regression tests for performance optimizations across companion subsystems."""

from __future__ import annotations

import json
import re
import tempfile
import threading
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from companion import quoting, recompute
from companion.db import CompanionDB
from companion.embeddings import (
    _BASIC_STOPWORDS,
    EmbeddingManager,
    _extract_lexical_terms,
    _norm_sparse,
)
from companion.journal import Journal
from companion.llm import LocalLLMClient
from companion.multilingual import (
    char_ngrams,
    tokenize_multilingual,
    transliterate_to_latin_approx,
)
from companion.world import World

try:
    import numpy as np
except ImportError:  # pragma: no cover - optional runtime dependency
    np = None


def _ref_extract_lexical_terms(text: str) -> Counter[str]:
    counts: Counter[str] = Counter()
    for tok in tokenize_multilingual(text):
        if len(tok) <= 1 or tok in _BASIC_STOPWORDS:
            continue
        counts[f"w:{tok}"] += 1.0
        approx = transliterate_to_latin_approx(tok)
        if approx and len(approx) >= 2 and approx not in _BASIC_STOPWORDS:
            counts[f"x:{approx}"] += 0.9
    for gram in char_ngrams(text, n_min=3, n_max=4):
        if gram.startswith("~"):
            counts[f"g:{gram}"] += 0.5
        else:
            counts[f"g:{gram}"] += 0.25
    return counts


def _ref_match_action_buckets(text: str) -> list[str]:
    lower = (text or "").lower()
    trans_tokens = {transliterate_to_latin_approx(tok) for tok in tokenize_multilingual(text)}
    matched: list[str] = []
    for bucket, cues in recompute._ACTION_BUCKETS.items():
        for cue in cues:
            if " " in cue or any(ord(ch) > 127 for ch in cue):
                if cue in lower:
                    matched.append(bucket)
                    break
            elif re.search(rf"\b{re.escape(cue)}\b", lower) or cue in trans_tokens:
                matched.append(bucket)
                break
    if "time_or_clock_check" not in matched and recompute._TIME_EXPR_RE.search(lower):
        matched.append("time_or_clock_check")
    return matched


def _ref_as_written(said: str, page: str) -> str:
    want = [quoting._plain(w) for w in quoting._WORD.findall(said)]
    here = [(m.start(), m.end(), quoting._plain(m.group())) for m in quoting._WORD.finditer(page)]
    if not want or not here:
        return ""
    words = [w for _, _, w in here]
    n = len(want)

    def cut(i: int, j: int) -> str:
        end = here[j - 1][1]
        while end < len(page) and page[end] in ".?!…।۔؟" and said.rstrip()[-1:] in ".?!…।۔؟":
            end += 1
        return " ".join(page[here[i][0]:end].split())

    for i in range(len(words) - n + 1):
        if words[i] == want[0] and words[i:i + n] == want:
            return cut(i, i + n)
    if n < 3:
        return ""
    best, where = 0.0, (0, 0)
    wanted = set(want)
    for i in range(len(words)):
        for size in {n, n - 1, n + 1}:
            window = words[i:i + size]
            if len(window) < size or size < 2 or len(wanted.intersection(window)) < 0.5 * n:
                continue
            alike = SequenceMatcher(None, want, window, autojunk=False).ratio()
            if alike > best:
                best, where = alike, (i, i + size)
    return cut(*where) if best >= quoting.CLOSE else ""


class PerformanceRegressionTest(unittest.TestCase):
    def test_db_and_journal_pooling_savepoints_kept_and_close(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            db1 = CompanionDB("default", data_dir=data_dir)
            db2 = CompanionDB("default", data_dir=data_dir)
            self.addCleanup(db1.close)
            self.addCleanup(db2.close)

            # Reuse same thread-local connection object within an instance.
            with db1.read() as c1:
                id1 = id(c1)
            with db1.read() as c2:
                id2 = id(c2)
            self.assertEqual(id1, id2)

            # Concurrent threads get distinct connections and execute cleanly.
            def worker(i: int) -> int:
                with db1.read() as conn:
                    row = conn.execute("SELECT ? AS v", (i,)).fetchone()
                    self.assertEqual(row["v"], i)
                    return id(conn)

            with ThreadPoolExecutor(max_workers=4) as pool:
                ids = list(pool.map(worker, range(4)))
            self.assertEqual(len(ids), 4)

            # Nested transaction savepoint rollback does not discard outer writes.
            with db1.transaction() as conn:
                conn.execute(
                    "INSERT INTO project_settings(key, value_json, updated_at) VALUES(?, ?, ?)",
                    ("outer_key", json.dumps("outer"), "2026-01-01T00:00:00Z"),
                )
                with self.assertRaises(RuntimeError):
                    with db1.transaction() as inner:
                        inner.execute(
                            "INSERT INTO project_settings(key, value_json, updated_at) VALUES(?, ?, ?)",
                            ("inner_key", json.dumps("inner"), "2026-01-01T00:00:00Z"),
                        )
                        raise RuntimeError("rollback inner")
            settings = db1.get_settings()
            self.assertEqual(settings.get("outer_key"), "outer")
            self.assertNotIn("inner_key", settings)

            # Shallow copy semantics on cached get_settings().
            settings["mutated"] = True
            self.assertNotIn("mutated", db1.get_settings())

            # Cross-instance Kept invalidation via PRAGMA data_version.
            self.assertEqual(db2.get_settings().get("outer_key"), "outer")
            db1.update_setting("outer_key", "updated")
            self.assertEqual(db2.get_settings().get("outer_key"), "updated")

            # Journal pooling, nested savepoints, cross-instance Kept invalidation, close().
            j1 = Journal(data_dir)
            j2 = Journal(data_dir)
            self.addCleanup(j1.close)
            self.addCleanup(j2.close)
            self.assertFalse(j1.has_setting("goal"))
            j1.update_settings({"goal": 300})
            self.assertTrue(j2.has_setting("goal"))
            self.assertEqual(j2.settings().get("goal"), 300)

            with j1._write() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO settings(key, value_json) VALUES(?, ?)",
                    ("j_outer", json.dumps(1)),
                )
                with self.assertRaises(RuntimeError):
                    with j1._write() as inner:
                        inner.execute(
                            "INSERT OR REPLACE INTO settings(key, value_json) VALUES(?, ?)",
                            ("j_inner", json.dumps(2)),
                        )
                        raise RuntimeError("rollback inner journal")
            j_settings = j2.settings()
            self.assertEqual(j_settings.get("j_outer"), 1)
            self.assertNotIn("j_inner", j_settings)
            j1.close()
            j2.close()
            db1.close()
            db2.close()

    def test_world_empty_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            db = CompanionDB("default", data_dir=data_dir)
            self.addCleanup(db.close)
            world = World(db)
            ch_id = (db.list_chapters() or [db.create_chapter("Chapter 1")])[0]["chapter_id"]

            self.assertTrue(world.empty())

            # Whitespace-only manuscript piece (including non-ASCII space) stays empty.
            ws = db.create_piece(
                {"chapter_id": ch_id, "title": "Blank", "body": "  \n\t\u00a0 ", "city": " \t ", "epistemic_layer": "manuscript"}
            )
            self.assertTrue(world.empty())
            db.soft_delete_piece(ws["piece_id"])

            # Non-manuscript piece does not make world non-empty.
            note = db.create_piece(
                {"chapter_id": ch_id, "title": "Note", "body": "Something", "epistemic_layer": "author_intention"}
            )
            self.assertTrue(world.empty())
            db.soft_delete_piece(note["piece_id"])

            # City-only manuscript piece makes world non-empty.
            city_only = db.create_piece(
                {"chapter_id": ch_id, "title": "Place", "body": "", "city": "Lahore", "epistemic_layer": "manuscript"}
            )
            self.assertFalse(world.empty())
            db.soft_delete_piece(city_only["piece_id"])
            self.assertTrue(world.empty())

            # Active manuscript piece makes world non-empty.
            m = db.create_piece(
                {"chapter_id": ch_id, "title": "Letter", "body": "A line.", "epistemic_layer": "manuscript"}
            )
            self.assertFalse(world.empty())
            db.soft_delete_piece(m["piece_id"])
            self.assertTrue(world.empty())

            # Figure makes world non-empty until removed.
            fig_id = world.add_figure("person", "Oona")
            self.assertFalse(world.empty())
            world.set_figure_gone(fig_id, True)
            self.assertTrue(world.empty())

    def test_embeddings_single_pass_idf_refresh_and_batch_parity(self) -> None:
        samples = [
            "The quay lamp blinked twice before dawn.",
            "मैं सुबह चाय के बाद नाव देखता हूँ।",
            "صبح کی خاموشی میں چراغ جلتا رہا۔",
            "Mixed script line with स्टेशन and platform 4 at 07:30.",
            "",
        ]
        for text in samples:
            self.assertEqual(dict(_extract_lexical_terms(text)), dict(_ref_extract_lexical_terms(text)))

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            db = CompanionDB("default", data_dir=data_dir)
            self.addCleanup(db.close)
            emb = EmbeddingManager(db)
            ch_id = (db.list_chapters() or [db.create_chapter("Chapter 1")])[0]["chapter_id"]
            p1 = db.create_piece({"chapter_id": ch_id, "title": "One", "body": "harbor lantern fog tide", "epistemic_layer": "manuscript"})
            p2 = db.create_piece({"chapter_id": ch_id, "title": "Two", "body": "harbor clock bell stone", "epistemic_layer": "manuscript"})

            provider = emb.active_provider()
            batch = emb.get_vectors_batch([p1, p2], provider)
            for piece in (p1, p2):
                pid = piece["piece_id"]
                single_vec = emb._get_stored_vector(piece, provider)
                self.assertEqual(batch[pid][0], single_vec)
                self.assertAlmostEqual(batch[pid][1], _norm_sparse(single_vec), places=10)

            idf_before = dict(emb._build_idf())
            db.update_piece_autosave(p2["piece_id"], {"body": "orchard plum cedar rain"})
            idf_after = dict(emb._build_idf())
            self.assertNotEqual(idf_before.get("w:cedar"), idf_after.get("w:cedar"))
            self.assertIn("w:cedar", idf_after)

    def test_match_action_buckets_parity(self) -> None:
        samples = [
            "She wrote a letter and looked at the clock at 11:45 pm.",
            "He waited near the bridge without sending a message.",
            "मैंने उसे एक चिट्ठी लिखी और दरवाज़े के पास इंतज़ार किया।",
            "اس نے خط لکھا اور خاموش بیٹھ گیا۔",
            "Walked across the courtyard carrying an envelope at noon.",
            "Nothing notable happened here.",
        ]
        for text in samples:
            self.assertEqual(recompute._match_action_buckets(text), _ref_match_action_buckets(text))

    def test_quoting_indexed_parity(self) -> None:
        page = (
            "The lamp by the quay was lit again, and Oona waited past midnight. "
            "There were no clocks in the harbor shed, only boats knocking quietly. "
            "Someone had left a warm tin of tarts beside the door with the blue chalk mark. "
            "Again the lamp flickered: lamp, quay, blue chalk, warm tin."
        )
        queries = [
            "lamp by the quay was lit again.",
            "Oona waited past midnight",
            "no clocks in the harbor shed",
            "warm tin tarts beside blue door",
            "completely absent unrelated phrase",
            "lamp lamp quay",
            "blue chalk mark",
            "warm",
            "clocks harbor boats knocking quietly",
        ]
        for q in queries:
            self.assertEqual(quoting.as_written(q, page), _ref_as_written(q, page), f"Mismatch for {q!r}")

        events = [
            {"text": 'She remembered “lamp by the quay was lit again.” '},
            {"text": 'And also "warm tin of tarts beside the door" '},
            {"text": 'But not “something completely fabricated here” at all.'},
            {"done": True},
        ]
        out = list(quoting.true_quotes(events, page))
        joined = "".join(ev["text"] for ev in out if "text" in ev)
        self.assertIn("“lamp by the quay was lit again”", joined)
        self.assertIn("“warm tin of tarts beside the door”", joined)
        self.assertIn("something completely fabricated here", joined)
        self.assertNotIn("“something completely fabricated here”", joined)
        self.assertEqual(out[-1], {"done": True})

    def test_llm_is_ollama_negative_caching_and_transport_error(self) -> None:
        hits = {"count": 0}
        lock = threading.Lock()

        class NotOllamaHandler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                with lock:
                    hits["count"] += 1
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b"not found")

        server = ThreadingHTTPServer(("127.0.0.1", 0), NotOllamaHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)

        client = LocalLLMClient(endpoint=f"http://127.0.0.1:{port}/v1", model="test")
        self.assertFalse(client._is_ollama())
        self.assertFalse(client._is_ollama())
        self.assertFalse(client._is_ollama())
        self.assertEqual(hits["count"], 1)

        # Transport error must NOT be cached so recovery works later.
        down_client = LocalLLMClient(endpoint=f"http://127.0.0.1:{port}/v1", model="test")
        with mock.patch("companion.llm._open", side_effect=OSError("refused")):
            self.assertFalse(down_client._is_ollama())
        self.assertNotIn(down_client.endpoint, down_client._ollama)

    @unittest.skipIf(np is None, "numpy unavailable")
    def test_small_read_and_listener_parity_and_clean_close(self) -> None:
        from companion import listener as hearing
        from companion.tests.test_listener import WORDS, small_files

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            turn = root / "turn.npy"
            np.save(turn, np.eye(12)[np.tril_indices(12)].astype(np.float16))
            with (
                mock.patch.multiple(hearing.Small, WIDTH=12, HEADS=3, SHARED=1),
                mock.patch.object(hearing, "LAYER", 1),
                mock.patch.object(hearing, "TURN", turn),
            ):
                small_files(root / "listener")
                small = hearing.Small(root / "listener" / "model.safetensors")

                def ref_read(batch: list[list[int]]) -> np.ndarray:
                    count, longest, each = len(batch), max(map(len, batch)), small.WIDTH // small.HEADS
                    ids = np.zeros((count, longest), int)
                    mask = np.zeros((count, longest, 1), np.float32)
                    for row, tokens in enumerate(batch):
                        ids[row, :len(tokens)] = tokens
                        mask[row, :len(tokens)] = 1
                    used, back = np.unique(ids, return_inverse=True)
                    x = small.tensor("model.embed_tokens.weight", used)[back.reshape(ids.shape)]
                    turns = np.arange(longest, dtype=np.float32)[:, None] * small.THETA ** (-np.arange(0, each, 2, dtype=np.float32) / each)
                    turns = np.concatenate([turns, turns], -1)
                    cos, sin = np.cos(turns), np.sin(turns)

                    def norm(v: np.ndarray, name: str) -> np.ndarray:
                        return v / np.sqrt((v * v).mean(-1, keepdims=True) + small.EPS) * small.tensor(name)

                    def turned(q: np.ndarray) -> np.ndarray:
                        return q * cos + np.concatenate([-q[..., each // 2:], q[..., :each // 2]], -1) * sin

                    later = np.triu(np.full((longest, longest), -1e9, np.float32), 1)
                    for n in range(hearing.LAYER):
                        at = f"model.layers.{n}."
                        y = norm(x, at + "input_layernorm.weight")
                        q, k, v = (
                            (y @ small.tensor(f"{at}self_attn.{part}_proj.weight").T).reshape(count, longest, heads, each).transpose(0, 2, 1, 3)
                            for part, heads in (("q", small.HEADS), ("k", small.SHARED), ("v", small.SHARED))
                        )
                        q, k = turned(q), np.repeat(turned(k), small.HEADS // small.SHARED, 1)
                        look = q @ k.transpose(0, 1, 3, 2) / each**0.5 + later
                        look = np.exp(look - look.max(-1, keepdims=True))
                        look /= look.sum(-1, keepdims=True)
                        y = (look @ np.repeat(v, small.HEADS // small.SHARED, 1)).transpose(0, 2, 1, 3).reshape(count, longest, small.WIDTH)
                        x = x + y @ small.tensor(at + "self_attn.o_proj.weight").T
                        y = norm(x, at + "post_attention_layernorm.weight")
                        gate = y @ small.tensor(at + "mlp.gate_proj.weight").T
                        x = x + (gate / (1 + np.exp(-gate)) * (y @ small.tensor(at + "mlp.up_proj.weight").T)) @ small.tensor(at + "mlp.down_proj.weight").T
                    return hearing._unit((hearing._unit(x) * mask).sum(1))

                seqs = [[5, 9, 40, 2, 11], [7, 7, 3, 60, 61, 90, 12, 13, 14]]
                got = small.read(seqs)
                np.testing.assert_allclose(got, ref_read(seqs), atol=1e-5, rtol=1e-5)

                # Close must succeed without BufferError from retained mmap views.
                small.close()

                ear = hearing.Listener(root)
                self.addCleanup(ear.close)
                texts = [" ".join(WORDS[(i * 2 + j) % len(WORDS)] for j in range(6)) for i in range(10)]
                ear.hear(texts, seconds=30)
                sims = ear.likeness(texts[0], texts)
                self.assertAlmostEqual(sims[0], 1.0, places=4)
                scores = ear.sounds_like([texts[0]], {"a": texts[1:4], "b": texts[4:7]})
                self.assertEqual(set(scores.keys()), {"a", "b"})
                ear.close()


if __name__ == "__main__":
    unittest.main()
