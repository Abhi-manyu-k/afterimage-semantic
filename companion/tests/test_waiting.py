"""Tests for a companion on a struggling computer: slow to wake, short of memory, or gone. And for the copy made before an
update. All text is invented."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterator
from unittest import mock

from companion import __version__, asking, keeper
from companion.app import create_app
from companion.llm import LocalLLMClient, fit, weigh
from companion.muse import PAGE_CHARS, build_messages, lately
from companion.safety import copy_before_update
from companion.tests.test_daily import Client

NO_ROOM = "model requires more system memory (4.9 GiB) than is available (3.1 GiB)"


class SlowOllama:
    """Stands in for Ollama: loads slowly, answers one thing at a time, and notices when nobody is listening any more."""

    def __init__(self, load: float = 0.0, first: float = 0.0, refuse: str = "", words: int = 6):
        self.loaded, self.asked, self.left, self.loads = False, [], 0, 0
        gate, outer = threading.Lock(), self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def reply(self, value: object, code: int = 200) -> None:
                body = json.dumps(value).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                self.reply({"/api/version": {"version": "1"}, "/api/ps": {"models": [{"name": "tiny:latest"}] if outer.loaded else []}}.get(self.path, {"data": [{"id": "tiny:latest"}]}))

            def do_POST(self) -> None:
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/generate" and request.get("keep_alive") == 0:
                    outer.loaded = False
                    return self.reply({})
                with gate:
                    if refuse:
                        return self.reply({"error": refuse}, 500)
                    if not outer.loaded:
                        outer.loads += 1
                        time.sleep(load)
                        outer.loaded = True
                    if self.path == "/api/generate":
                        return self.reply({"done": True})
                    outer.asked.append(request)
                    time.sleep(first)
                    self.send_response(200)
                    self.end_headers()
                    try:
                        for i in range(words):
                            self.wfile.write((json.dumps({"message": {"content": f"word{i} "}}) + "\n").encode())
                            self.wfile.flush()
                            time.sleep(0.05)
                        self.wfile.write(b'{"message": {"content": ""}, "done": true}\n')
                    except OSError:
                        outer.left += 1

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def until(check, seconds: float = 6.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


class WaitingTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def ollama(self, **how: object) -> SlowOllama:
        fake = SlowOllama(**how)  # type: ignore[arg-type]
        self.addCleanup(fake.close)
        patch = mock.patch.object(keeper, "installed", return_value=[{"id": "ollama", "name": "Ollama", "program": "/bin/false", "endpoint": fake.url}])
        patch.start()
        self.addCleanup(patch.stop)
        return fake

    def kept(self) -> keeper.ModelKeeper:
        k = keeper.ModelKeeper(self.dir)
        self.addCleanup(k.close)
        return k

    def client(self, fake: SlowOllama) -> tuple[Client, object]:
        app = create_app(self.dir)
        self.addCleanup(app.state.ctx.keeper.close)
        c = Client(app)
        c.__enter__()
        self.addCleanup(c.__exit__, None, None, None)
        c.post("/api/companion/connect", json={"enabled": True, "endpoint": fake.url, "model": "tiny"})
        return c, app.state.ctx

    # Waking -----------------------------------------------------------------

    def test_a_question_waits_for_a_slow_model_and_says_so(self) -> None:
        fake = self.ollama(load=2.4)
        k = self.kept()
        llm = LocalLLMClient(fake.url, "tiny")
        llm.before = lambda: k.until_ready(llm.endpoint, "tiny")
        for _ in range(5):
            self.assertTrue(k.wake(fake.url, "tiny"))  # asking again and again changes nothing
        steps = list(llm.stream([{"role": "user", "content": "Hm?"}]))
        self.assertGreaterEqual(len([s for s in steps if s.get("waiting") in ("starting", "loading")]), 2)
        self.assertEqual(steps[-1], {"done": True})
        self.assertEqual(fake.loads, 1)
        self.assertEqual(k.now["state"], "ready")
        # Let go of since, it is simply woken again.
        fake.loaded = False
        self.assertFalse(k.awake(fake.url, "tiny"))
        self.assertEqual(list(llm.stream([{"role": "user", "content": "Hm?"}]))[-1], {"done": True})
        self.assertEqual(fake.loads, 2)

    def test_why_it_could_not_wake_is_said_in_words_the_page_knows(self) -> None:
        for refusal, reason in ((NO_ROOM, "memory"), ("model 'tiny' not found", "no_model"), ("something odd", "failed")):
            fake = SlowOllama(refuse=refusal)
            self.addCleanup(fake.close)
            with mock.patch.object(keeper, "installed", return_value=[{"id": "ollama", "name": "Ollama", "program": "/bin/false", "endpoint": fake.url}]):
                k = self.kept()
                last = list(k.until_ready(fake.url, "tiny"))[-1]
            self.assertEqual((last["error"], last["detail"]), (reason, refusal))
            self.assertIn(refusal, "\n".join(k.details()))

    def test_a_helper_that_dies_is_a_failure_and_not_an_endless_wait(self) -> None:
        fake = self.ollama(load=20)
        k = self.kept()
        k.wake(fake.url, "tiny")
        self.assertTrue(until(lambda: k.now["state"] == "loading"))
        assert k.helper is not None
        k.helper.kill()
        self.assertTrue(until(lambda: k.now["state"] == "failed"))
        fake.loaded = True
        self.assertEqual(list(k.until_ready(fake.url, "tiny")), [])  # and the next question starts afresh

    # Asking -----------------------------------------------------------------

    def test_a_new_question_ends_the_one_before(self) -> None:
        fake = self.ollama(words=200)
        fake.loaded = True
        llm = LocalLLMClient(fake.url, "tiny")
        first = llm.stream([{"role": "user", "content": "One?"}])
        self.assertTrue(any("text" in next(first) for _ in range(6)))
        # Nobody is waiting for a polite question, so it leaves the other alone.
        self.assertEqual(llm.generate("s", "u", polite=True)["trouble"], "busy")
        second = llm.stream([{"role": "user", "content": "Two?"}])
        self.assertTrue(any("text" in next(second) for _ in range(6)))
        self.assertEqual(list(first)[-1], {"error": "replaced"})
        self.assertTrue(until(lambda: fake.left == 1))
        second.close()  # the page went away
        self.assertTrue(until(lambda: fake.left == 2))
        self.assertIsNone(llm._now)

    def test_a_finished_thing_says_what_it_waits_for_and_stops_when_nobody_listens(self) -> None:
        fake = self.ollama(first=1.3)
        fake.loaded = True
        llm = LocalLLMClient(fake.url, "tiny")
        got = list(asking.steps(llm, lambda m: {"line": m.generate("s", "u", timeout=20)["text"]}))
        self.assertIn({"waiting": "reading", "seconds": 1}, got)
        self.assertEqual((got[-1]["done"], got[-1]["line"][:5]), (True, "word0"))
        self.assertEqual(list(asking.steps(None, lambda m: {})), [{"error": "not_connected"}])
        self.assertEqual(list(asking.steps(llm, lambda m: {"line": ""}))[-1], {"error": "empty"})
        self.assertEqual(list(asking.steps(llm, lambda m: 1 / 0))[-1], {"error": "failed"})  # type: ignore[arg-type,return-value]
        waiting = asking.steps(llm, lambda m: {"line": m.generate("s", "u", timeout=20)["text"]})
        next(waiting)
        waiting.close()
        self.assertTrue(until(lambda: fake.left == 1))

    def test_what_is_sent_always_fits_what_the_model_can_hold(self) -> None:
        page = "It begins here. " + "The clock again, and the plums. " * 900 + "It ends here."
        talk = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"line {i} " * 90} for i in range(20)]
        sent = fit([{"role": "system", "content": page}, *talk, {"role": "user", "content": "And now?"}], 3400)
        self.assertLessEqual(sum(weigh(m["content"]) for m in sent), 3400)
        self.assertIn("It begins here.", sent[0]["content"])
        self.assertIn("It ends here.", sent[0]["content"])
        self.assertEqual(sent[-1]["content"], "And now?")

    def test_a_page_that_grew_a_little_begins_as_it_did(self) -> None:
        for line in ("The clock again, and the plums. ", "घड़ी फिर से, और आलूबुखारे। "):
            def shown(page: str) -> str:
                return fit(build_messages(page, [], "And now?"), 3436)[0]["content"]

            page = line * 260
            before, starts = shown(page), set()
            for more in range(1, 25):
                now = shown(page + "Then the lamp went out. " * more)
                self.assertIn("Then the lamp went out.\n", now)
                starts.add(now[:3000])
            self.assertIn(before[:3000], starts)
            self.assertLessEqual(len(starts), 3)  # 550 letters later it has moved once or twice, and not 24 times
        self.assertIn("“first”", shown("“first” " + "word " * 850))  # what fits is still shown whole
        self.assertGreaterEqual(len(shown("word " * 3000)), PAGE_CHARS)

    def test_a_long_conversation_forgets_in_steps_and_never_more_than_it_did(self) -> None:
        for long in (20, 400, 3000):
            talk, starts = [], []
            for i in range(60):
                talk.append({"role": "assistant" if i % 2 else "user", "content": f"{i} ".ljust(long, "x")})
                now, used, least = lately(talk), 0, 0
                for said in reversed(talk[-12:]):
                    used += len(said["content"])
                    if used > 2500:
                        break
                    least += 1
                self.assertEqual(now, talk[len(talk) - len(now):])
                self.assertGreaterEqual(len(now), least)
                self.assertLessEqual(sum(len(m["content"]) for m in now), 3750)
                starts.append(len(talk) - len(now))
            if long < 3000:
                self.assertLess(len(set(starts)), 24)  # it used to begin somewhere else after nearly every one

    def test_a_page_is_read_before_anything_is_asked(self) -> None:
        fake = self.ollama()
        c, ctx = self.client(fake)
        self.assertTrue(until(lambda: ctx.keeper.now["state"] == "ready"))
        c.put("/api/days/2031-04-02", json={"body": "The lamp was lit before anyone came."})
        piece = c.post("/api/letters", json={"form": "prose", "body": "The boat left without the box."}).json()["id"]
        for where in ("/api/days/2031-04-02", f"/api/letters/{piece}", f"/api/pieces/{piece}"):
            for again in range(2):  # the first time, and once there has been some talk
                said = [json.loads(x) for x in c.post(f"{where}/talk", json={"ahead": True}).text.splitlines()]
                self.assertEqual((said[-1], [s for s in said if "text" in s]), ({"done": True}, []))
                ahead = fake.asked[-1]
                self.assertEqual(ahead["options"]["num_predict"], 1)
                heard = c.get(f"{where}/talk").json()["messages"] if "days" not in where else c.get("/api/today/2031-04-02").json()["messages"]
                c.post(f"{where}/talk", json={"text": "What about the lamp?"})
                asked = fake.asked[-1]
                self.assertEqual(ahead["messages"][:-1], asked["messages"][:-1])  # so none of it has to be read again
                self.assertEqual({k: v for k, v in ahead["options"].items() if k != "num_predict"}, {k: v for k, v in asked["options"].items() if k != "num_predict"})
                self.assertEqual(sum(m["content"] == "…" for m in heard), 0)
            self.assertEqual(c.post(f"{where}/talk", json={}).status_code, 400)
        # Where the writer looks after the model themselves, opening the companion brings nothing in.
        self.assertEqual(c.ask("PATCH", "/api/settings", json={"llm_with_app": False}).status_code, 200)
        before = len(fake.asked)
        c.post("/api/days/2031-04-02/talk", json={"ahead": True})
        self.assertEqual(len(fake.asked), before)

    def test_reading_ahead_gives_way_to_a_question(self) -> None:
        fake = self.ollama(first=0.5, words=60)
        fake.loaded = True
        llm = LocalLLMClient(fake.url, "tiny")
        llm.hold = True
        ahead = llm.read_ahead([{"role": "user", "content": "…"}])
        self.assertIn("model", next(ahead))
        heard: list[dict[str, object]] = []
        reading = threading.Thread(target=lambda: heard.extend(ahead))
        reading.start()
        self.assertTrue(until(lambda: llm._now is not None))
        self.assertEqual(list(llm.stream([{"role": "user", "content": "Hm?"}]))[-1], {"done": True})
        reading.join(5)
        self.assertEqual(heard[-1], {"error": "replaced"})
        # A question that came while both were waiting for the model to wake is left alone.
        question = llm.stream([{"role": "user", "content": "Hm?"}])

        def waking() -> Iterator[dict[str, object]]:
            llm.before = None
            while llm._now is None:
                yield next(question)

        llm.before = waking
        ahead = llm.read_ahead([{"role": "user", "content": "…"}])
        first = next(ahead)  # the question is asked while this one waits
        self.assertNotIn("error", first)
        self.assertEqual(list(ahead)[-1], {"error": "busy"})
        self.assertEqual(list(question)[-1], {"done": True})

    def test_ollama_is_asked_to_keep_nothing_it_does_not_need(self) -> None:
        app = {"id": "ollama", "name": "Ollama", "program": "/bin/false"}
        for gigabytes, own, places, disk in ((8.0, {}, "6", "0"), (8.0, {"LLAMA_ARG_CTX_CHECKPOINTS": "12"}, "12", "0"), (24.0, {}, None, "0")):
            with mock.patch.object(keeper, "memory_gb", return_value=gigabytes), mock.patch.dict("os.environ", own), \
                    mock.patch.object(keeper, "_answers", return_value=True), mock.patch.object(keeper.subprocess, "Popen") as started:
                self.assertTrue(keeper._Helper().start(app, "http://127.0.0.1:11434/v1", small_mem=keeper.small()))
            env = started.call_args.kwargs["env"]
            self.assertEqual((env.get("LLAMA_ARG_CTX_CHECKPOINTS"), env["OLLAMA_KV_CACHE_DISK_SIZE"]), (places, disk))
            self.assertEqual((env.get("LLAMA_ARG_CACHE_RAM"), env.get("OLLAMA_KV_CACHE_POLICY")), ("0", "lean") if gigabytes < 12 else (None, None))
            self.assertNotIn("OLLAMA_KV_CACHE_TYPE", env)  # this one would change the answers

    # The app ------------------------------------------------------------------

    def test_nothing_wakes_until_the_companion_is_opened(self) -> None:
        fake = self.ollama()
        for gigabytes, reads in ((8.0, 4096), (24.0, 8192)):
            fake.loaded, fake.loads = False, 0
            with mock.patch.object(keeper, "memory_gb", return_value=gigabytes):
                c, ctx = self.client(fake)
            self.assertTrue(until(lambda: ctx.keeper.now["state"] == "ready"))  # connecting always brings it in
            ctx.keeper.rest()
            self.assertTrue(until(lambda: not fake.loaded))
            fake.loads = 0
            for url in ("/", "/api/today/2031-04-02", "/api/letters", "/api/world", "/api/manuscript", "/api/settings", "/api/companion"):
                self.assertEqual(c.get(url).status_code, 200)  # what opening the app and walking through it does
            self.assertEqual((fake.loads, ctx.keeper.now["state"], ctx.llm.reads), (0, "idle", reads))
            c.post("/api/companion/wake")  # what opening the companion does
            self.assertTrue(until(lambda: ctx.keeper.now["state"] == "ready"))
            self.assertEqual(fake.loads, 1)

    def test_the_page_hears_how_it_goes_and_can_pass_the_details_on(self) -> None:
        fake = self.ollama(refuse=NO_ROOM)
        c, ctx = self.client(fake)
        self.assertTrue(until(lambda: ctx.keeper.now["state"] == "failed"))
        model = c.get("/api/companion").json()["model"]
        self.assertEqual((model["enabled"], model["waking"]["state"], model["waking"]["why"]), (True, "failed", "memory"))
        c.put("/api/days/2031-04-02", json={"body": "The plums were a secret."})
        said = [json.loads(line) for line in c.post("/api/days/2031-04-02/talk", json={"ask": "alive"}).text.splitlines()]
        self.assertEqual(said[-1]["error"], "memory")
        details = c.get("/api/companion/details").json()["text"]
        self.assertIn(__version__, details)
        self.assertIn(NO_ROOM, details)
        self.assertNotIn("plums", details)
        self.assertNotIn(str(Path.home()) + "/", details)
        # Everything else goes on working.
        self.assertEqual(c.get("/api/today/2031-04-02").json()["day"]["body"], "The plums were a secret.")


class UpdateTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_everything_is_copied_before_a_new_version_opens_it(self) -> None:
        with Client(create_app(self.dir)) as c:
            c.put("/api/days/2031-04-02", json={"body": "The plums were a secret."})
            c.post("/api/letters/begin", json={})
            c.post("/api/letters", json={"body": "The bell is not a bell."})
        self.assertEqual(list((self.dir / "backups").glob("before-*")), [])  # the first version has nothing to copy
        (self.dir / "opened-with.txt").unlink()  # as 0.8 left it, which wrote no such thing
        made = copy_before_update(self.dir, "9.9.9")
        self.assertEqual(made, self.dir / "backups" / "before-9.9.9")
        self.assertEqual(sorted(str(f.relative_to(made)) for f in made.rglob("*") if f.is_file()), ["journal.sqlite3", "projects/default.sqlite3"])
        for name, table, words in (("journal.sqlite3", "days", "plums"), ("projects/default.sqlite3", "pieces", "bell")):
            conn = sqlite3.connect(made / name)
            self.assertIn(words, str(conn.execute(f"SELECT body FROM {table}").fetchall()))
            conn.close()
        self.assertIsNone(copy_before_update(self.dir, "9.9.9"))  # once

    def test_a_copy_that_fails_is_tried_again_and_keeps_nobody_out(self) -> None:
        with Client(create_app(self.dir)) as c:
            c.put("/api/days/2031-04-02", json={"body": "The plums were a secret."})
        with mock.patch("companion.safety._whole", return_value=False):
            self.assertIsNone(copy_before_update(self.dir, "9.9.9"))
        self.assertEqual(list((self.dir / "backups").glob("before-*")), [])
        self.assertIsNotNone(copy_before_update(self.dir, "9.9.9"))
        for n in range(6):
            copy_before_update(self.dir, f"10.0.{n}")
        self.assertEqual(len(list((self.dir / "backups").glob("before-*"))), 4)


if __name__ == "__main__":
    unittest.main()
