"""Tests for the listener and for looking things up. All text is invented, and nothing here uses the internet."""

from __future__ import annotations

import fcntl
import hashlib
import json
import random
import struct
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest import mock

import numpy as np

from companion import listener as hearing
from companion.app import create_app
from companion.db import CompanionDB
from companion.ear import closest
from companion.letters import CLEAR, PROOF, Letters
from companion.letters_api import question
from companion.listener import Listener, Small, Words
from companion.lookup import MAY_ASK, asks_for_a_fact, few_words, hold_back, look_up
from companion.tests.test_daily import Client, FakeModel
from companion.tests.test_world import Base

WORDS = "the lamp by quay was lit again no clocks here did you see boats they sell tarts anyway careful as go".split()


def small_files(folder) -> None:
    """The same layout as the real files, with one narrow layer of noise in it."""
    folder.mkdir(parents=True, exist_ok=True)
    letters = hearing._bytes_as_letters()
    vocab = {letter: i for i, letter in enumerate(letters.values())}
    merges = []
    for a, b in (("t", "h"), ("th", "e"), ("\u0120", "the")):
        vocab[a + b] = len(vocab)
        merges.append(f"{a} {b}")
    (folder / "tokenizer.json").write_text(json.dumps({"model": {"vocab": vocab, "merges": merges}}), encoding="utf-8")
    noise, at, header, blobs = np.random.default_rng(1), 0, {}, []
    at_layer = "model.layers.0."
    shapes = {"model.embed_tokens.weight": (len(vocab), 12), **{f"{at_layer}{n}.weight": s for n, s in {
        "input_layernorm": (12,), "post_attention_layernorm": (12,), "self_attn.q_proj": (12, 12), "self_attn.k_proj": (4, 12), "self_attn.v_proj": (4, 12),
        "self_attn.o_proj": (12, 12), "mlp.gate_proj": (20, 12), "mlp.up_proj": (20, 12), "mlp.down_proj": (12, 20)}.items()}}
    for name, shape in shapes.items():
        raw = (noise.normal(size=shape).astype(np.float32).view(np.uint32) >> 16).astype(np.uint16).tobytes()
        header[name] = {"dtype": "BF16", "shape": list(shape), "data_offsets": [at, at + len(raw)]}
        at += len(raw)
        blobs.append(raw)
    head = json.dumps(header).encode()
    (folder / "model.safetensors").write_bytes(struct.pack("<Q", len(head)) + head + b"".join(blobs))


class ListenerTest(Base):
    def setUp(self) -> None:
        super().setUp()
        turn = self.dir / "turn.npy"
        np.save(turn, np.eye(12)[np.tril_indices(12)].astype(np.float16))
        for patch in (mock.patch.multiple(Small, WIDTH=12, HEADS=3, SHARED=1), mock.patch.object(hearing, "LAYER", 1), mock.patch.object(hearing, "TURN", turn)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_shipped_turn_is_whole(self) -> None:
        half = np.load(hearing.__file__.replace("listener.py", "listener_turn.npy"))
        self.assertEqual((half.shape, bool(np.isfinite(half).all())), ((576 * 577 // 2,), True))

    def test_pieces_of_words_are_the_models_own(self) -> None:
        small_files(self.dir / "f")
        words = Words(self.dir / "f" / "tokenizer.json")
        names = {i: t for t, i in words.vocab.items()}
        self.assertEqual([names[i] for i in words("the then, the")], ["the", "\u0120the", "n", ",", "\u0120the"])
        self.assertEqual(len(words("lamp " * 400)), hearing.LONGEST)
        self.assertTrue(words("\u0932\u0948\u0902\u092a"))

    def test_a_passage_sounds_the_same_whatever_is_read_beside_it(self) -> None:
        small_files(self.dir / "f")
        small = Small(self.dir / "f" / "model.safetensors")
        self.addCleanup(small.close)
        a, b = [5, 9, 40, 2], [7, 7, 3, 60, 61, 90, 12, 13, 14]
        together = small.read([a, b])
        np.testing.assert_allclose(together[0], small.read([a])[0], atol=1e-5)
        np.testing.assert_allclose(together[1], small.read([b])[0], atol=1e-5)
        self.assertGreater(np.abs(together[0] - together[1]).max(), 1e-3)

    def test_it_listens_once_and_keeps_no_words(self) -> None:
        small_files(self.dir / "listener")
        ear, chance = Listener(self.dir), random.Random(2)
        texts = [" ".join(chance.choices(WORDS, k=14)) for _ in range(20)]
        self.assertEqual(len(ear.hear(texts, seconds=90)), 20)
        likeness = ear.likeness(texts[0], [texts[0], *texts[1:]])
        self.assertAlmostEqual(likeness[0], 1.0, places=4)
        again = Listener(self.dir)
        with mock.patch.object(again, "_listen", side_effect=AssertionError("heard before")):
            self.assertEqual(len(again.hear(texts)), 20)
        kept = (self.dir / "listener" / "heard.sqlite3").read_bytes()
        self.assertFalse(any(t.encode() in kept for t in texts))

    def test_without_it_everything_still_works(self) -> None:
        ear = Listener(self.dir)
        self.assertEqual((ear.ready(), ear.hear(["a"]), ear.likeness("a", ["b"]), ear.sounds_like(["a"], {"x": ["a"], "y": ["b"]})), (False, {}, [None], {}))
        ear.catch_up(["a"])
        self.assertIsNone(ear.waiting)
        with mock.patch.object(hearing, "np", None):
            self.assertFalse(ear.ready())
            self.assertIn("numpy", next(ear.fetch())["error"])

    def test_likeness_changes_which_passages_come_first(self) -> None:
        kept = [("a", "The lamp by the quay."), ("b", "A lamp, unlit."), ("c", "Snow on the tarts."), ("d", "The bell.")]
        self.assertEqual(closest("the lamp by the quay", kept, 1)[0][0], "a")
        self.assertEqual(closest("the lamp by the quay", kept, 1, [0.0, 0.0, 0.9, 0.0])[0][0], "a")
        self.assertIn("c", [w for w, _ in closest("the lamp by the quay", kept, 4, [0.0, 0.0, 0.9, 0.0])])
        self.assertEqual(closest("the lamp by the quay", kept, 4, [0.1, None, 0.9, 0.0]), closest("the lamp by the quay", kept, 4))

    def test_it_speaks_about_voices_only_after_knowing_the_letters_already_signed(self) -> None:
        ear = Listener(self.dir)
        room = Letters(CompanionDB("default", data_dir=self.dir), ear)
        room.begin("Mara", "Idris")
        for n in range(PROOF):
            who = ("Mara", "Idris")[n % 2]
            room.add("letter", body=f"This is number {n} from {who}, by the quay again. " * 6, **{"from": who})
        asked = room.add("letter", body="No clocks here! Did you see the boats? They sell tarts, says Idris, they sell. " * 6, **{"from": "Mara"})["id"]

        def sound(mistakes: int, near: float):
            wrong = {f"number {n} " for n in range(mistakes)}

            def heard(page: list[str], said: dict[str, list[str]]) -> dict[str, float]:
                self.assertFalse(set(page) & {t for ts in said.values() for t in ts}, "a letter was compared with itself")
                who, clear = ("Idris", near) if "tarts" in page[0] else ("Mara" if "from Mara" in page[0] else "Idris", 0.05)
                if any(w in page[0] for w in wrong):
                    who = "Idris" if who == "Mara" else "Mara"
                return {n: clear if n == who else -clear for n in ("Mara", "Idris")}

            return mock.patch.object(ear, "sounds_like", side_effect=heard)

        for mistakes, near, said in ((0, CLEAR, "Idris"), (1, CLEAR, "Idris"), (2, 0.9, ""), (0, 0.1, "")):
            with sound(mistakes, near):
                self.assertEqual(room.heard_as(asked), said)
                self.assertEqual("closer to how Idris writes" in question(room, asked, "voice")[1], said == "Idris")
        first = next(p["id"] for p in room.pieces()[1] if p["id"] != asked)
        room.edit(first, body="Short.")
        with sound(0, 0.9):
            self.assertEqual(room.heard_as(asked), "")

    def test_the_download_carries_on_and_is_checked(self) -> None:
        files, ranges = {"one.json": b"1" * 500, "two.bin": bytes(range(256)) * 9000}, []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                body, start = files[self.path.rsplit("/", 1)[1]], 0
                if asked := self.headers.get("Range"):
                    ranges.append(asked)
                    start = int(asked[6:-1])
                self.send_response(206 if start else 200)
                self.end_headers()
                self.wfile.write(body[start:])

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        listed = {name: (hashlib.sha256(body).hexdigest(), len(body)) for name, body in files.items()}
        home = self.dir / "listener"
        home.mkdir()
        (home / "two.bin.part").write_bytes(files["two.bin"][:1000])
        with mock.patch.multiple(hearing, FILES=listed, SOURCE=f"http://127.0.0.1:{server.server_port}/"):
            ear = Listener(self.dir)
            steps = list(ear.fetch())
            self.assertEqual((steps[-1], ranges, (home / "two.bin").read_bytes()), ({"ready": True}, ["bytes=1000-"], files["two.bin"]))
            self.assertTrue(ear.ready())
            (home / "one.json").unlink()
            files["one.json"] = b"2" * 500
            self.assertIn("error", list(ear.fetch())[-1])
            self.assertEqual([p.name for p in home.glob("one*")], [])
            with (home / "getting").open("w") as turn:
                fcntl.flock(turn, fcntl.LOCK_EX)
                self.assertIn("already", next(ear.fetch())["error"])


class LookupTest(Base):
    REPLY = {"query": {"pages": [
        {"title": "Tide (other)", "index": 1, "extract": "Tide may refer to:", "pageprops": {"disambiguation": ""}, "fullurl": "https://en.wikipedia.org/wiki/Tide_(other)"},
        {"title": "Tide clock", "index": 2, "extract": "A tide clock is a clock. " + "It keeps the moon's time. " * 60, "fullurl": "https://en.wikipedia.org/wiki/Tide_clock"},
    ]}}

    def sent(self, reply: object):
        opened = mock.patch("companion.lookup.urllib.request.urlopen").start()
        self.addCleanup(mock.patch.stopall)
        opened.return_value.__enter__.return_value.read.return_value = json.dumps(reply).encode()
        return opened

    def test_only_the_words_are_sent(self) -> None:
        opened = self.sent(self.REPLY)
        got = look_up("  tide “clock”\n ")
        self.assertEqual((got["words"], got["title"], got["url"]), ("tide clock", "Tide clock", "https://en.wikipedia.org/wiki/Tide_clock"))
        self.assertTrue(got["text"].endswith("time.") and len(got["text"]) <= 900)
        request = opened.call_args[0][0]
        self.assertTrue(request.full_url.startswith("https://en.wikipedia.org/w/api.php?"))
        self.assertIn("gsrsearch=tide+clock&", request.full_url)
        self.assertEqual((request.data, set(request.headers)), (None, {"User-agent", "Accept"}))
        look_up("\u0918\u0921\u093c\u0940")
        self.assertIn("https://hi.wikipedia.org/", opened.call_args[0][0].full_url)

    def test_nothing_found_and_no_connection(self) -> None:
        opened = self.sent({"batchcomplete": True})
        self.assertEqual(look_up("zzzz")["title"], "")
        as_object = {"query": {"pages": {str(i): p for i, p in enumerate(self.REPLY["query"]["pages"])}}}
        opened.return_value.__enter__.return_value.read.return_value = json.dumps(as_object).encode()
        self.assertEqual(look_up("tide clock")["title"], "Tide clock")
        opened.side_effect = OSError("offline")
        with self.assertRaises(ConnectionError):
            look_up("tide clock")
        with self.assertRaises(ValueError):
            look_up(" “” ")
        self.assertLessEqual(len(few_words("plum " * 60)), 80)

    def test_a_request_to_look_something_up_is_never_spoken(self) -> None:
        def heard(text: str, size: int) -> tuple[str, list[str]]:
            events = list(hold_back({"text": text[i:i + size]} for i in range(0, len(text), size)))
            return "".join(e.get("text", "") for e in events), [e["lookup"] for e in events if "lookup" in e]

        for size in (1, 3, 400):
            self.assertEqual(heard("I don't know tide clocks.\nLOOK UP: tide clock\nThanks", size), ("I don't know tide clocks.", ["tide clock"]))
            self.assertEqual(heard("**Look up:** “tide clock”.", size), ("", ["tide clock"]))
            self.assertEqual(heard("Look up at the LOOKOUT. L", size), ("Look up at the LOOKOUT. L", []))
        ended = iter([{"text": "Hm.\nLOOK UP:"}, {"text": " tide clock"}, {"text": "\n"}, {"text": "never read"}])
        self.assertEqual([*hold_back(ended)][-1], {"lookup": "tide clock"})
        self.assertEqual(next(ended), {"text": "never read"})
        self.assertEqual(list(hold_back([{"text": "Hm."}, {"done": True}])), [{"text": "Hm."}, {"done": True}])

    def test_only_questions_about_the_world_may_need_looking_up(self) -> None:
        for ask in ("Were people ever really paid in fish?", "How do tide clocks work?", "When did the last ferry run?", "Is it true that plums keep all winter?", "What is a Michaelmas rent?"):
            self.assertTrue(asks_for_a_fact(ask), ask)
        for ask in ("What is this page really about?", "Is this any good?", "Is she lying?", "How do I end it?", "Where is the best line in this letter?", "Who is the light for?"):
            self.assertFalse(asks_for_a_fact(ask), ask)

    def test_the_writer_decides(self) -> None:
        fake = FakeModel(["I don't know it. ", "LOOK", " UP: tide clock"])
        self.addCleanup(fake.close)
        opened = self.sent(self.REPLY)
        with Client(create_app(self.dir)) as client:
            client.post("/api/companion/connect", json={"enabled": True, "endpoint": fake.url, "model": "tiny-chat"})
            client.post("/api/letters/begin", json={})
            page = client.post("/api/letters", json={"body": "The tide clock is wrong."}).json()["id"]
            said = [json.loads(line) for line in client.post(f"/api/letters/{page}/talk", json={"text": "Are they ever right?"}).text.splitlines()]
            self.assertEqual([e["lookup"] for e in said if "lookup" in e], ["tide clock"])
            self.assertIn(MAY_ASK.strip(), fake.requests[-1]["messages"][-1]["content"])
            for about_the_page in ({"ask": "alive"}, {"text": "Is this any good?"}):
                client.post(f"/api/letters/{page}/talk", json=about_the_page)
                self.assertNotIn(MAY_ASK.strip(), fake.requests[-1]["messages"][-1]["content"])
            self.assertEqual(client.get(f"/api/letters/{page}/talk").json()["messages"][-1]["content"][:16], "I don't know it.")
            opened.assert_not_called()
            self.assertEqual(client.post("/api/lookup", json={"words": "tide clock"}).json()["title"], "Tide clock")
            client.ask("PATCH", "/api/settings", json={"lookups": "off"})
            self.assertEqual(client.post("/api/lookup", json={"words": "tide clock"}).status_code, 403)
            client.post(f"/api/letters/{page}/talk", json={"text": "Are they ever right?"})
            self.assertNotIn(MAY_ASK.strip(), fake.requests[-1]["messages"][-1]["content"])
            self.assertEqual(opened.call_count, 1)


if __name__ == "__main__":
    unittest.main()
