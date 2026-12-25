"""What being quick must never cost: a save, a name, or an answer that fits the words as they are now."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from companion import embeddings
from companion.app import AppContext
from companion.db import CompanionDB
from companion.embeddings import EmbeddingManager
from companion.journal import Journal
from companion.learning import list_preferences
from companion.lent import KEEP
from companion.letters import Letters
from companion.llm import LocalLLMClient
from companion.recompute import RecomputeEngine


class SteadyTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def book(self) -> CompanionDB:
        db = CompanionDB("default", self.folder)
        self.addCleanup(db.close)
        return db

    @staticmethod
    def page(db: CompanionDB, body: str, title: str = "") -> str:
        chapter = (db.list_chapters() or [db.create_chapter("One")])[0]["chapter_id"]
        return db.create_piece({"chapter_id": chapter, "form": "prose", "title": title, "body": body})["piece_id"]

    # Connections --------------------------------------------------------

    def test_threads_that_end_leave_nothing_open(self) -> None:
        for store, ask in ((self.book(), CompanionDB.list_pieces), (Journal(self.folder), Journal.list_days)):
            opened, real = [], store._lent._connect
            store._lent._connect = lambda real=real, opened=opened: opened.append(real()) or opened[-1]
            for _ in range(40):
                one = threading.Thread(target=ask, args=(store,))
                one.start()
                one.join()
            self.assertLessEqual(len(opened), 1)

    def test_only_a_few_connections_wait(self) -> None:
        db, together = self.book(), threading.Barrier(12)

        def ask() -> None:
            with db.read() as conn:
                together.wait(10)
                conn.execute("SELECT 1").fetchone()

        crowd = [threading.Thread(target=ask) for _ in range(12)]
        for one in crowd:
            one.start()
        for one in crowd:
            one.join()
        self.assertEqual(len(db._lent._idle), KEEP)
        db.close()
        self.assertEqual(db._lent._idle, [])

    def test_a_save_in_progress_outlives_closing(self) -> None:
        db, journal = self.book(), Journal(self.folder)
        begun, closed, trouble = threading.Event(), threading.Event(), []

        def save() -> None:
            try:
                with db.transaction() as conn, journal._write() as days:
                    conn.execute("INSERT INTO project_settings VALUES ('halfway', '1', '')")
                    days.execute("INSERT INTO settings VALUES ('halfway', '1')")
                    begun.set()
                    closed.wait(10)
                    conn.execute("UPDATE project_settings SET value_json='2' WHERE key='halfway'")
                    days.execute("UPDATE settings SET value_json='2' WHERE key='halfway'")
            except Exception as exc:
                trouble.append(exc)

        saving = threading.Thread(target=save)
        saving.start()
        begun.wait(10)
        db.close()
        journal.close()
        closed.set()
        saving.join()
        self.assertEqual(trouble, [])
        self.assertEqual(CompanionDB("default", self.folder).get_settings()["halfway"], 2)
        self.assertEqual(Journal(self.folder).settings()["halfway"], 2)

    def test_changing_books_lets_a_save_finish(self) -> None:
        ctx = AppContext(self.folder)
        self.addCleanup(ctx.close)
        before = ctx.db
        piece = self.page(before, "The first words.")
        with before.transaction() as conn:
            other = threading.Thread(target=ctx.select_project, args=("another",))
            other.start()
            other.join()
            conn.execute("UPDATE pieces SET body='The last words.' WHERE piece_id=?", (piece,))
        self.assertNotEqual(ctx.db.project_name, before.project_name)
        self.assertEqual(CompanionDB("default", self.folder).get_piece(piece)["body"], "The last words.")

    # Settings -----------------------------------------------------------

    def test_a_refused_name_leaves_no_trace(self) -> None:
        db = self.book()
        letters = Letters(db)
        letters.begin("Oona", "Tomas")
        signed = {letters.add("letter", **{"from": who, "body": f"From {who}."})["id"]: who for who in ("Oona", "Oona", "Tomas")}
        names = lambda: [p["name"] for p in letters.about()["people"]]
        with self.assertRaises(ValueError):
            letters.change(people=[{"name": "Oona"}, {"name": "Oona"}])
        self.assertEqual(names(), ["Oona", "Tomas"])
        letters.let_be("something")  # writes all of it down again
        letters.change(people=[{"name": "Oona"}, {"name": "Tomas"}])
        self.assertEqual(names(), ["Oona", "Tomas"])
        self.assertEqual({pid: db.get_piece(pid)["displayed_sender"] for pid in signed}, signed)

    def test_nobody_can_change_what_is_kept(self) -> None:
        db = self.book()
        db.update_setting("nested", {"list": ["as it was"]})
        db.get_settings()["nested"]["list"].append("and more")
        self.assertEqual(db.get_settings()["nested"], {"list": ["as it was"]})
        with db.transaction() as conn:
            columns = {r["name"]: r for r in conn.execute("PRAGMA table_info(preference_rules)")}
            given = {n: ("[]" if n.endswith("_json") else "0" if c["type"] in ("REAL", "INTEGER") else "tentative") for n, c in columns.items()}
            conn.execute(f"INSERT INTO preference_rules({', '.join(given)}) VALUES ({', '.join('?' * len(given))})", list(given.values()))
        list_preferences(db)[0]["counterexamples"].append("not mine")
        self.assertEqual(list_preferences(db)[0]["counterexamples"], [])
        self.assertEqual(json.loads(list_preferences(db)[0]["counterexamples_json"]), [])

    # What was worked out from a page --------------------------------------

    def test_a_new_title_is_heard_at_once(self) -> None:
        db = self.book()
        near = EmbeddingManager(db)
        work = RecomputeEngine(db, near)
        one, other = self.page(db, "The harbour lamp was lit."), self.page(db, "Nobody came for the bread.", "Tuesday")
        likeness = lambda e: e.similarity(db.get_piece(one), db.get_piece(other))[0]
        before = likeness(near)
        db.update_piece_autosave(other, {"title": "The harbour lamp"})
        work.touch(other)
        self.assertGreater(likeness(near), before)
        self.assertEqual(likeness(near), likeness(EmbeddingManager(db)))

    def test_a_book_brought_in_over_another_is_read_anew(self) -> None:
        db = self.book()
        near = EmbeddingManager(db)
        piece = self.page(db, "The harbour lamp was lit.")
        old = near.get_vectors_batch([db.get_piece(piece)], "lexical_tfidf")[piece]
        with db.transaction() as conn:  # the same page, revision and time, with other words
            conn.execute("UPDATE pieces SET body='Nobody came for the bread.' WHERE piece_id=?", (piece,))
        RecomputeEngine(db, near).touch_all()
        self.assertNotEqual(near.get_vectors_batch([db.get_piece(piece)], "lexical_tfidf")[piece], old)

    def test_many_can_look_for_connections_at_once(self) -> None:
        near, trouble = EmbeddingManager(self.book()), []

        def look(who: int) -> None:
            try:
                for n in range(4000):
                    key = ("piece", str((n * 7 + who) % 24), "lexical_tfidf", "")
                    if near._cache_get(key) is None:
                        near._cache_put(key, {"w:a": 1.0})
                    if n % 50 == 0:
                        near.forget("piece" if n % 100 else None)
            except Exception as exc:
                trouble.append(exc)

        often = sys.getswitchinterval()
        self.addCleanup(sys.setswitchinterval, often)
        sys.setswitchinterval(1e-6)
        with mock.patch.object(embeddings, "_VEC_CACHE_MAX", 8):
            crowd = [threading.Thread(target=look, args=(n,)) for n in range(6)]
            for one in crowd:
                one.start()
            for one in crowd:
                one.join()
        self.assertEqual(trouble, [])
        self.assertLessEqual(len(near._vec_cache), 8)

    def test_a_save_that_lands_while_a_page_is_read(self) -> None:
        db = self.book()
        work = RecomputeEngine(db, EmbeddingManager(db))
        piece = self.page(db, "She waited at the station for an hour.")
        self.assertTrue(work.get_facets(piece)["actions"])
        for ask in (work.get_facets, lambda pid: work.get_facets_batch([pid])[pid]):
            db.update_piece_autosave(piece, {"body": "She waited at the station for an hour."})
            work.touch(piece)
            work.get_facets(piece)
            real, landed = db.kept.mark, []

            def mark() -> int:
                """The save comes just after the first look at how things stand, or just before the last."""
                landed.append(real())
                if len(landed) == when:
                    db.update_piece_autosave(piece, {"body": "Blue."})
                    work.touch(piece)
                    return real() if late else landed[-1]
                return landed[-1]

            for when, late in ((1, False), (2, False), (2, True), (3, False), (3, True)):
                db.update_piece_autosave(piece, {"body": "She waited at the station for an hour."})
                work.touch(piece)
                work._facets_cache.clear()
                landed.clear()
                with mock.patch.object(db.kept, "mark", mark):
                    ask(piece)
                if len(landed) >= when:
                    self.assertEqual(ask(piece)["actions"], [], (when, late))

    # The model ------------------------------------------------------------

    def test_ollama_is_known_once_it_has_started(self) -> None:
        says = [(503, b""), (429, b""), (200, b"starting"), (200, b'{"version": "0.9"}')]

        class Starting(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                status, body = says.pop(0)
                self.send_response(status)
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Starting)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        llm = LocalLLMClient(endpoint=f"http://127.0.0.1:{server.server_address[1]}/v1", model="test")
        self.assertEqual([llm._is_ollama() for _ in range(5)], [False, False, False, True, True])


if __name__ == "__main__":
    unittest.main()
