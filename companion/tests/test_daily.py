"""Tests for the daily page, the local companion's voice, and saving files. All text is invented."""

from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from json import dumps
from pathlib import Path
from typing import Any
from unittest import mock

import uvicorn

from companion import muse
from companion.app import create_app
from companion.db import CompanionDB
from companion.journal import BACKUPS_KEPT, Journal
from companion.quoting import true_quotes
from companion.llm import LocalLLMClient, ThinkFilter


class Reply:
    def __init__(self, status: int, body: bytes, headers: Any = None):
        self.status_code = status
        self.headers = headers
        self.text = body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text)


class Client:
    """The real server on a free loopback port, spoken to with the standard library."""

    def __init__(self, app: Any):
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="critical"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> "Client":
        self.thread.start()
        deadline = time.time() + 5
        while not self.server.started:
            if time.time() > deadline:
                raise RuntimeError("The server did not start.")
            time.sleep(0.01)
        self.port = self.server.servers[0].sockets[0].getsockname()[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=3)

    def ask(self, method: str, path: str, json: Any = None, content: bytes | None = None, headers: dict | None = None) -> Reply:
        body = content if json is None else dumps(json).encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body, {"Content-Type": "application/json", **(headers or {})})
            got = conn.getresponse()
            return Reply(got.status, got.read(), got.headers)
        finally:
            conn.close()

    def get(self, path: str, **kw: Any) -> Reply:
        return self.ask("GET", path, **kw)

    def put(self, path: str, **kw: Any) -> Reply:
        return self.ask("PUT", path, **kw)

    def post(self, path: str, **kw: Any) -> Reply:
        return self.ask("POST", path, **kw)

    def delete(self, path: str, **kw: Any) -> Reply:
        return self.ask("DELETE", path, **kw)


class FakeModel:
    """A tiny OpenAI-compatible server on loopback."""

    def __init__(self, pieces: list[str], redirect: str = ""):
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def _json(self, value: object) -> None:
                body = json.dumps(value).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                if redirect:
                    self.send_response(302)
                    self.send_header("Location", redirect)
                    self.end_headers()
                    return
                self._json({"data": [{"id": "text-embedding-small"}, {"id": "tiny-chat"}]})

            def do_POST(self) -> None:
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(request)
                if not request.get("stream"):
                    self._json({"choices": [{"message": {"content": "".join(pieces)}}]})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for piece in pieces:
                    self.wfile.write(f"data: {json.dumps({'choices': [{'delta': {'content': piece}}]})}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class DailyTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def model(self, *pieces: str, **kwargs: str) -> FakeModel:
        fake = FakeModel(list(pieces), **kwargs)
        self.addCleanup(fake.close)
        return fake

    def client(self) -> Client:
        return Client(create_app(data_dir=self.dir, project_name="default"))

    # The journal

    def test_page_is_kept_verbatim_and_a_blank_page_is_not_a_morning(self) -> None:
        journal = Journal(self.dir)
        journal.save_day("2031-03-01", "  \n")
        self.assertEqual(journal.list_days(), [])
        body = "  चाय ठंडी।\n\nخط لکھا۔\n\ttrailing  \n"
        self.assertEqual(journal.save_day("2031-03-01", body)["body"], body)
        self.assertEqual(Journal(self.dir).get_day("2031-03-01")["body"], body)
        with self.assertRaises(ValueError):
            journal.save_day("2031-13-01", "x")

    def test_sunrise_once_reached_stays(self) -> None:
        journal = Journal(self.dir)
        journal.update_settings({"goal": 4})
        self.assertEqual(journal.save_day("2031-03-01", "one two")["light"], 0.5)
        self.assertTrue(journal.save_day("2031-03-01", "one two three four")["risen"])
        self.assertTrue(journal.save_day("2031-03-01", "one")["risen"])

    def test_large_cut_keeps_the_earlier_wording(self) -> None:
        journal = Journal(self.dir)
        long = "a line worth having. " * 30
        journal.save_day("2031-03-01", "a")
        journal.save_day("2031-03-01", long)
        journal.save_day("2031-03-01", "gone")
        self.assertIn(long, [s["body"] for s in journal.snapshots("2031-03-01")])

    def test_backup_is_readable_and_old_ones_are_pruned(self) -> None:
        journal = Journal(self.dir)
        self.assertIsNone(journal.daily_backup())
        journal.save_day("2031-03-01", "kept safe")
        folder = self.dir / "backups"
        folder.mkdir(exist_ok=True)
        for n in range(1, 20):
            (folder / f"journal_2001-01-{n:02d}.sqlite3").touch()
        other = folder / "mine.sqlite3"
        other.touch()
        made = journal.daily_backup()
        self.assertEqual(len(list(folder.glob("journal_*.sqlite3"))), BACKUPS_KEPT)
        self.assertTrue(other.exists())
        restored = self.dir / "elsewhere"
        restored.mkdir()
        (restored / "journal.sqlite3").write_bytes(made.read_bytes())
        self.assertEqual(Journal(restored).get_day("2031-03-01")["body"], "kept safe")

    # The writer's own lines

    def test_afterimages_only_quote_earlier_pages(self) -> None:
        journal = Journal(self.dir)
        self.assertEqual(muse.afterimages(journal, "2031-03-10"), [])
        journal.save_day("2030-03-10", "The harbour lights went out one at a time.")
        journal.save_day("2031-03-09", "Who moved the ladder? I left it by the shed.")
        journal.save_day("2031-03-11", "This has not happened yet.")
        got = muse.afterimages(journal, "2031-03-10")
        self.assertEqual(got[0]["label"], "A year ago today")
        self.assertIn("I left it by the shed.", [g["line"] for g in got])
        self.assertIn("Who moved the ladder?", [g["line"] for g in got])
        for item in got:
            self.assertIn(item["line"], journal.get_day(item["date"])["body"])
            self.assertLess(item["date"], "2031-03-10")

    def test_echo_needs_more_than_one_shared_word(self) -> None:
        journal = Journal(self.dir)
        journal.save_day("2031-03-01", "The ladder leaned against the orchard wall all winter.")
        journal.save_day("2031-03-05", "I bought a ladder at the market for nothing.")
        self.assertIsNone(muse.echo(journal, "2031-03-05"))
        journal.save_day("2031-03-05", "The ladder is back in the orchard.")
        self.assertEqual(muse.echo(journal, "2031-03-05")["date"], "2031-03-01")

    def test_a_finished_page_has_its_line_at_once(self) -> None:
        """Choosing the line to keep never waits for the model, however slow or broken that is."""
        fake = self.model("never asked")
        body = "The kettle clicked off by itself. Nobody had touched the switch since noon."
        with self.client() as c:
            c.put("/api/days/2031-03-01", json={"body": body})
            c.post("/api/companion/connect", json={"enabled": True, "endpoint": fake.url, "model": "tiny-chat"})
            self.assertIn(c.post("/api/days/2031-03-01/line", json={"skip": 0}).json()["line"], body)
            self.assertFalse(c.post("/api/days/2031-03-02/opening", json={"skip": 0}).json()["from_model"])
        self.assertEqual(fake.requests, [])

    def test_whatever_is_in_quotation_marks_is_on_the_page(self) -> None:
        page = "Your mother's house has a new door. Green. I knocked, out of habit.\n\nI keep walking past the tide clock. It is still wrong."
        for said, right in (
            ('"I kept walking past the tide clock." She steps around it.', "“I keep walking past the tide clock.” She steps around it."),
            ("“out of habit,” she says", "“out of habit,” she says"),
            ("The “green” one, and “the bell that never rang” too.", "The “green” one, and the bell that never rang too."),
            ("“Your mother's house has a new door. Green.” Why?", "“Your mother's house has a new door. Green.” Why?"),
            ("It never ends. “It is still", "It never ends. “It is still"),
        ):
            for size in (1, 4, 80):
                parts = [{"text": said[i:i + size]} for i in range(0, len(said), size)] + [{"done": True}]
                events = list(true_quotes(parts, page))
                self.assertEqual("".join(e.get("text", "") for e in events), right)
                self.assertEqual(events[-1], {"done": True})

    def test_a_line_the_companion_made_up_is_no_truer_the_second_time(self) -> None:
        fake = self.model("You wrote “the bell that never rang” here.")
        with self.client() as c:
            c.put("/api/days/2031-03-01", json={"body": "I put the box on the table."})
            c.post("/api/companion/connect", json={"enabled": True, "endpoint": fake.url, "model": "tiny-chat"})
            for ask, marks in (("What is here?", False), ("Are you sure?", False), ("I did say the bell that never rang.", True)):
                said = c.post("/api/days/2031-03-01/talk", json={"text": ask}).text
                self.assertIn("the bell that never rang", said)
                self.assertEqual("\\u201c" in said or "“" in said, marks, ask)

    # The local model

    def test_thinking_is_dropped_wherever_the_tags_are_split(self) -> None:
        whole = "<think>secret plan</think>\n\nWhat was in the box? 3 < 4"
        for size in range(1, 12):
            f = ThinkFilter()
            out = "".join(f.feed(whole[i : i + size]) for i in range(0, len(whole), size)) + f.finish()
            self.assertEqual(out, "What was in the box? 3 < 4", size)

    def test_model_traffic_ignores_proxies_and_refuses_redirects(self) -> None:
        fake = self.model("Hello.")
        with mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "no_proxy": ""}):
            self.assertTrue(LocalLLMClient(fake.url).probe_status(timeout=2)["available"])
        away = self.model(redirect=f"{fake.url}/models")
        self.assertFalse(LocalLLMClient(away.url).probe_status(timeout=2)["available"])

    def test_talk_streams_and_is_remembered(self) -> None:
        fake = self.model("<thi", "nk>hm</think>", "What was ", "in the box?")
        with self.client() as c:
            c.put("/api/days/2031-03-01", json={"body": "I put the box on the table."})
            silent = c.post("/api/days/2031-03-01/talk", json={"ask": "question"})
            self.assertEqual(json.loads(silent.text), {"error": "not_connected"})
            bad = c.post("/api/companion/connect", json={"enabled": True, "endpoint": "http://example.com/v1"})
            self.assertEqual(bad.status_code, 400)
            ok = c.post("/api/companion/connect", json={"enabled": True, "endpoint": fake.url, "model": "tiny-chat"})
            self.assertTrue(ok.json()["model"]["ready"])
            self.assertEqual(ok.json()["model"]["models"], ["tiny-chat"])
            events = [json.loads(x) for x in c.post("/api/days/2031-03-01/talk", json={"ask": "question"}).text.splitlines()]
            self.assertEqual("".join(e.get("text", "") for e in events), "What was in the box?")
            self.assertTrue(events[-1]["done"])
            self.assertIn("I put the box on the table.", fake.requests[-1]["messages"][0]["content"])
            self.assertEqual([m["role"] for m in c.get("/api/today/2031-03-01").json()["messages"]], ["user", "assistant"])
            # One connection serves every book.
            c.post("/api/projects", json={"name": "second"})
            c.post("/api/projects/second/select")
            self.assertTrue(c.get("/api/settings").json()["model"]["ready"])
            c.delete("/api/days/2031-03-01/talk")
            self.assertEqual(c.get("/api/today/2031-03-01").json()["messages"], [])

    # The app around it

    def test_other_sites_are_refused(self) -> None:
        with self.client() as c:
            self.assertEqual(c.get("/api/days").status_code, 200)
            self.assertEqual(c.get("/api/days", headers={"Host": "evil.example:8765"}).status_code, 403)
            for origin in ("https://evil.example", "http://127.0.0.1:9", "null"):
                got = c.put("/api/days/2031-03-01", json={"body": "x"}, headers={"Origin": origin})
                self.assertEqual(got.status_code, 403, origin)
            self.assertEqual(c.get("/api/days").json()["days"], [])
            self.assertEqual(c.put("/api/days/2031-03-01", json={"body": "x"}, headers={"Origin": c.origin}).status_code, 200)

    def test_every_file_the_page_asks_for_is_served_locally(self) -> None:
        import re

        with self.client() as c:
            page = c.get("/").text
            wanted = set(re.findall(r'"(/static/[^"]+)"', page))
            static = Path(__file__).resolve().parents[1] / "static"
            for sheet in static.glob("*.css"):
                text = sheet.read_text(encoding="utf-8")
                self.assertNotIn("http", re.sub(r"/\*.*?\*/", "", text, flags=re.S))
                wanted |= {u if u.startswith("/") else f"/static/{u}" for u in re.findall(r"url\([\"']?([^\"')]+)", text) if not u.startswith("data:")}
            self.assertGreater(len(wanted), 5)
            for path in wanted:
                self.assertEqual(c.get(path).status_code, 200, path)

    def test_saved_files_never_replace_each_other(self) -> None:
        out = self.dir / "out"
        with mock.patch.dict(os.environ, {"AFTERIMAGE_EXPORT_DIR": str(out)}), self.client() as c:
            c.put("/api/days/2031-03-01", json={"body": "First light.", "kept_line": "First light."})
            one = c.post("/api/save", json={"kind": "pages"}).json()
            two = c.post("/api/save", json={"kind": "pages"}).json()
            self.assertNotEqual(one["path"], two["path"])
            self.assertIn("First light.", Path(one["path"]).read_text(encoding="utf-8"))
            for kind in ("book-reader", "book-chronology", "book-json"):
                self.assertTrue(Path(c.post("/api/save", json={"kind": kind}).json()["path"]).is_file())
            self.assertEqual(c.post("/api/save/picture/2031-03-01", content=b"<html>").status_code, 400)
            self.assertEqual(c.post("/api/save/picture/2031-03-01", content=b"\x89PNG\r\n\x1a\nxx").status_code, 200)

    def test_pages_reach_the_book_only_when_copied(self) -> None:
        with self.client() as c:
            c.put("/api/days/2031-03-01", json={"body": "The orchard gate was open."})
            self.assertEqual(c.get("/api/manuscript").json()["pieces"], [])
            self.assertEqual(len(c.get("/api/search?q=ORCHARD").json()["days"]), 1)
            made = c.post("/api/days/2031-03-01/to-book", json={"text": "The orchard gate was open.", "title": "Gate"}).json()
            found = c.get("/api/search?q=orchard").json()
            self.assertEqual(found["pieces"][0]["piece_id"], made["piece_id"])
            self.assertEqual(found["days"][0]["date"], "2031-03-01")

    def test_autosaves_fold_but_versions_you_saved_stay(self) -> None:
        db = CompanionDB("default", data_dir=self.dir)
        chapter = db.create_chapter("One")
        clock = datetime(2031, 3, 1, 6, 0, 1, tzinfo=timezone.utc)
        with mock.patch("companion.db.utc_now", side_effect=lambda: clock.isoformat()):
            pid = db.create_piece({"chapter_id": chapter["chapter_id"], "form": "prose", "title": "T", "body": "a"})["piece_id"]
            for n in range(10):
                db.update_piece_autosave(pid, {"body": f"draft {n}"})
            db.create_checkpoint(pid, body="chosen")
            for n in range(5):
                db.update_piece_autosave(pid, {"body": f"after {n}"})
            clock += timedelta(minutes=6)
            db.update_piece_autosave(pid, {"body": "later"})
        bodies = [r["body"] for r in db.list_revisions(pid)]
        self.assertIn("chosen", bodies)
        self.assertIn("later", bodies)
        self.assertIn("after 4", bodies)
        self.assertNotIn("after 2", bodies)
        self.assertLessEqual(len(bodies), 6)


if __name__ == "__main__":
    unittest.main()
