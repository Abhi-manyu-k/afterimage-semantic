"""Tests for the note left for the next morning, and for finding again what was cut from a page. All text is invented."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from companion.app import create_app
from companion.cuts import cut_from
from companion.db import CompanionDB
from companion.door import lines_for, note_for
from companion.journal import Journal
from companion.letters import Letters
from companion.pages import lost
from companion.tests.test_daily import Client


def put_back(now: str, cut: dict) -> str:
    """As the page does it, counting the way a browser counts."""
    text, at = now.encode("utf-16-le"), cut["at"] * 2
    return (text[:at] + cut["put"].encode("utf-16-le") + text[at:]).decode("utf-16-le")


class TestCuts(unittest.TestCase):
    def one(self, now: str, before: str) -> dict:
        found = cut_from(now, [("then", before)])
        self.assertEqual(len(found), 1, found)
        return found[0]

    def test_a_line_that_was_taken_out_goes_back_exactly_where_it_stood(self) -> None:
        for before, gone in (
            ("The ferry left at six. I kept the ticket in my shoe. Nobody waved.", "I kept the ticket in my shoe. "),
            ("One is here.\n\nTwo was a good one. It had two lines.\n\nThree is here.", "Two was a good one. It had two lines.\n\n"),
            ("The plums were ripe. Nobody waved.", "The plums were ripe. "),
            ("🌧️ बारिश हुई। मैंने टिकट संभाल कर रखा। वह चली गई।", "मैंने टिकट संभाल कर रखा। "),
        ):
            now = before.replace(gone, "")
            cut = self.one(now, before)
            self.assertEqual(cut["text"], gone.strip())
            self.assertEqual(put_back(now, cut), before)

    def test_only_the_part_of_a_line_that_went_is_offered(self) -> None:
        for now, before, gone in (
            ("I kept the ticket. It rained.", "I kept the ticket in my shoe for years. It rained.", "in my shoe for years."),
            ("I kept the ticket.", "Well, and I suppose nobody asked but I kept the ticket.", "Well, and I suppose nobody asked but"),
            ("I hate it.\n\nOona", "I hate it.\n\nOona I wrote this at the end of the page.", "I wrote this at the end of the page."),
        ):
            cut = self.one(now, before)
            self.assertEqual(cut["text"], gone)
            self.assertEqual(put_back(now, cut), before)
        # A word that also stands somewhere else on the page is not the rest of this line.
        self.assertEqual(self.one("Yes. It rained. We stayed.", "It rained. Yes and then we left the harbour together. We stayed.")["text"], "Yes and then we left the harbour together.")

    def test_a_line_said_better_moved_or_caught_half_typed_was_never_cut(self) -> None:
        now = "The ferry left at seven. She waved, and I kept the ticket in my shoe for years. It rained."
        self.assertEqual(cut_from(now, [("3", "It rained. The ferry left at six. I kept the ticket in my shoe."), ("2", "The ferry le"), ("1", "I kept the tick")]), [])
        # It went a word at a time, and is offered once, whole.
        slowly = [("3", "Start. I never told her about the"), ("2", "Start. I never told her about the lamp and the oil."), ("1", "Start. I never told her")]
        self.assertEqual([c["text"] for c in cut_from("Start.", slowly)], ["I never told her about the lamp and the oil."])

    def test_the_newest_cut_comes_first_and_a_page_with_no_past_has_none(self) -> None:
        found = cut_from("The end.", [("noon", "The end. Plums are a poor reason to stay."), ("dawn", "The end. The lighthouse keeper had a daughter once.")])
        self.assertEqual([(c["when"], c["text"]) for c in found], [("noon", "Plums are a poor reason to stay."), ("dawn", "The lighthouse keeper had a daughter once.")])
        self.assertEqual(cut_from("The end.", []), [])

    def test_how_much_went_is_told_by_what_went_and_not_by_the_length(self) -> None:
        self.assertEqual(lost("one two three", "one two three four"), 0)
        self.assertEqual(lost("one two three", "one three"), 4)
        self.assertGreater(lost("A line about plums. The end.", "A longer line that is about ferries instead. The end."), 10)  # though it is longer now


class Book(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = CompanionDB("default", data_dir=Path(tmp.name))


class TestKept(Book):
    """A line that was written and cut within the same five minutes is still there to be found."""

    def test_on_a_morning_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(tmp)
            self.addCleanup(journal.close)
            for body in ("It rained.", "It rained. I thought about the slow clock again.", "It rained.", "It rained. So I went home."):
                journal.save_day("2031-03-01", body)
            self.assertIn("It rained. I thought about the slow clock again.", [s["body"] for s in journal.snapshots("2031-03-01")])

    def test_on_a_piece_even_when_as_much_was_written_in_its_place(self) -> None:
        letters = Letters(self.db)
        letters.begin()
        piece = letters.add("prose")["id"]
        for body in ("It rained. I thought about the slow clock again.", "It rained. A stranger mended the gate for nothing at all.", "It rained. A stranger mended the gate for nothing at all. Good."):
            letters.edit(piece, body=body)
        kept = self.versions(piece)
        self.assertIn("It rained. I thought about the slow clock again.", kept)
        self.assertNotIn("It rained. A stranger mended the gate for nothing at all.", kept)  # nothing went from that one, so it is folded away


    def versions(self, piece: str) -> list[str]:
        return [r["body"] for r in self.db.list_revisions(piece)]

    def test_what_goes_a_word_at_a_time_is_kept_and_a_slip_of_the_finger_is_not(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            journal, letters = Journal(tmp), Letters(self.db)
            self.addCleanup(journal.close)
            letters.begin()
            piece = letters.add("prose")["id"]
            page = "It rained."
            both = (lambda text: journal.save_day("2031-03-01", text), lambda text: letters.edit(piece, body=text))
            past = (lambda: [s["body"] for s in journal.snapshots("2031-03-01")], lambda: self.versions(piece)[1:])  # the first is the page itself

            def write(*texts: str) -> None:
                for text in texts:
                    for save in both:
                        save(text)

            line = " I thought about the slow clock again."
            write(page, page + line[:20], page + line)
            words = line.split(" ")
            write(*(page + " ".join(words[:n]) for n in range(len(words) - 1, 0, -1)), page + " So I went home.")
            for kept in past:
                self.assertIn(page + line, kept())
                self.assertNotIn(page + " I thought about", kept())  # only how it read before the cut began
                self.assertEqual([c["text"] for c in cut_from(page + " So I went home.", [("", b) for b in kept()])], [line.strip()])
            before = [len(kept()) for kept in past]
            for n in range(12):  # a letter wrong, taken out and put right, again and again
                page = f"It rained. So I went home. {'And then I slept. ' * n}"
                write(page + "And thne", page + "And th", page + "And then I slep", page + "And then I slept. ")
            self.assertLessEqual(max(len(kept()) - was for kept, was in zip(past, before)), 1)


class TestNote(Book):
    def setUp(self) -> None:
        super().setUp()
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.journal = Journal(self.home.name)
        self.addCleanup(self.journal.close)
        self.letters = Letters(self.db)
        self.letters.begin("Mara", "Idris")

    def waiting(self, day: str) -> dict | None:
        return note_for(self.journal, self.db, self.letters, day)

    def test_it_waits_until_a_later_day_has_been_written_on(self) -> None:
        self.journal.save_day("2031-03-01", "The plums were ripe.", note="  Start with\nwho winds the clock. ")
        self.assertIsNone(self.waiting("2031-03-01"))  # it is for tomorrow
        for day, when in (("2031-03-02", "yesterday"), ("2031-03-09", "last week")):
            note = self.waiting(day)
            self.assertEqual(note["line"], "Start with who winds the clock.")
            self.assertIn("You left yourself this", note["label"])
            self.assertIn(when if when == "yesterday" else "You", note["label"])
        self.journal.save_day("2031-03-02", "I wound it.")
        self.assertIsNotNone(self.waiting("2031-03-02"))  # all of that day
        self.assertIsNone(self.waiting("2031-03-03"))

    def test_it_is_the_first_thing_above_the_page_however_the_page_is_asked_for(self) -> None:
        self.journal.save_day("2031-03-01", "The plums were ripe and nobody had told me.", note="Who winds the clock?")
        for all_of_them in (True, False):
            self.assertEqual(lines_for(self.journal, self.db, "2031-03-02", all_of_them=all_of_them)[0]["line"], "Who winds the clock?")

    def test_it_can_be_about_one_piece_and_outlives_it(self) -> None:
        piece = self.letters.add("letter", **{"from": "Mara", "body": "Dear Idris,\n\nThe clock is slow."})["id"]
        self.journal.save_day("2031-03-01", note="Say it in the third line.", note_piece=piece)
        note = self.waiting("2031-03-02")
        self.assertEqual((note["piece"], note["label"]), (piece, "You left yourself this yesterday, for your letter to Idris"))
        self.db.soft_delete_piece(piece)
        note = self.waiting("2031-03-02")
        self.assertEqual((note["piece"], note["line"]), ("", "Say it in the third line."))

    def test_leaving_one_is_not_writing_and_never_touches_the_page(self) -> None:
        self.journal.save_day("2031-03-01", note="Only a thought.")
        self.assertEqual(self.journal.list_days(), [])
        blank = self.journal.get_day("2031-03-01")
        self.assertLess(blank["updated_at"], "2000")  # words still waiting in the window are newer than this
        self.journal.save_day("2031-03-02", "Every word of it.", kept_line="of it")
        before = self.journal.get_day("2031-03-02")
        after = self.journal.save_day("2031-03-02", note="And a note.")
        self.assertEqual({**after, "note": ""}, before)
        self.assertEqual(self.journal.save_day("2031-03-02", "Every word of it, and more.")["note"], "And a note.")
        self.assertEqual(self.journal.save_day("2031-03-02", note="")["note"], "")
        self.assertIn("*For the next day: Only a thought.*", self.journal.export_markdown())

    def test_a_journal_from_before_there_were_notes_opens_with_every_word_in_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old = sqlite3.connect(Path(tmp) / "journal.sqlite3")
            old.executescript("""CREATE TABLE days (date TEXT PRIMARY KEY, body TEXT NOT NULL DEFAULT '', kept_line TEXT NOT NULL DEFAULT '', words INTEGER NOT NULL DEFAULT 0,
                risen INTEGER NOT NULL DEFAULT 0, light REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                INSERT INTO days VALUES ('2031-02-01', 'Plums.\n\nAnd rain.', 'And rain.', 3, 1, 1.0, '2031-02-01T06:00:00+00:00', '2031-02-01T07:00:00+00:00');""")
            old.close()
            for _ in range(2):  # and again, now that it has them
                journal = Journal(tmp)
                day = journal.get_day("2031-02-01")
                self.assertEqual((day["body"], day["kept_line"], day["risen"], day["note"]), ("Plums.\n\nAnd rain.", "And rain.", True, ""))
                journal.close()


class TestRoutes(unittest.TestCase):
    def test_the_page_can_ask_for_all_of_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, Client(create_app(data_dir=tmp)) as client:
            client.post("/api/letters/begin", json={"one": "Mara", "other": "Idris"})
            piece = client.post("/api/letters", json={"form": "prose", "body": "It rained. The lamp in the hall went out by itself."}).json()["id"]
            client.ask("PATCH", f"/api/letters/{piece}", json={"body": "It rained."})
            got = client.get(f"/api/pieces/{piece}/versions").json()
            self.assertEqual([c["text"] for c in got["cut"]], ["The lamp in the hall went out by itself."])
            self.assertEqual(got["snapshots"][0]["body"], "It rained. The lamp in the hall went out by itself.")
            self.assertEqual(client.get("/api/pieces/none/versions").status_code, 404)

            today = (datetime.now() - timedelta(hours=3)).date()
            client.put(f"/api/days/{today - timedelta(days=1)}", json={"note": "Light the lamp.", "note_piece": ""})
            client.put(f"/api/days/{today}", json={"note": "Then put it out."})
            note = client.get("/api/note").json()
            self.assertEqual((note["left"]["line"], note["waiting"]["line"]), ("Then put it out.", "Light the lamp."))
            self.assertEqual(client.get(f"/api/today/{today}").json()["afterimages"][0]["line"], "Light the lamp.")


if __name__ == "__main__":
    unittest.main()
