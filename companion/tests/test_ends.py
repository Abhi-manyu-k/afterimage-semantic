"""Tests for loose ends: what the writer left open, found in their own sentences and offered back. All text is invented."""

from __future__ import annotations

import unittest

from companion import ends, muse
from companion.app import create_app
from companion.db import CompanionDB
from companion.journal import Journal
from companion.letters import Letters
from companion.tests.test_daily import Client
from companion.tests.test_world import Base
from companion.world import World

LEFT = {
    "later": ("I'll tell you about the boat another time.", "I’ll explain when I see you, it's too long for paper.", "But that's another story.", "I keep meaning to write to Oona."),
    "unsaid": ("I never told Mara about the key.", "Nobody ever asked him where he had been.", "She left without saying goodbye to the house.", "I didn’t ask."),
    "almost": ("I should have stayed until the lamps came on.", "I wish I had kept the ticket.", "We almost missed the ferry."),
    "unknown": ("I still don't know why he sold the boat.", "I wonder who lives there now.", "I can't remember her other name."),
    "remembered": ("I vividly remember rowing out to the last lamp.", "I can still smell the paint on the stairs."),
}
CLOSED = ("The ferry left at six.", "I have to go to the market later.", "He told me that the bell was broken.", "Tell Oona I said hello.", "I'll be home soon.",
          "You could have the blue one if you like it.", "I remember to lock the door.", "He never eats plums.", "She writes every morning before the lamps go out.")


class TestSigns(unittest.TestCase):
    def test_a_turn_of_phrase_says_what_was_left_open_and_an_ordinary_sentence_says_nothing(self) -> None:
        for kind, lines in LEFT.items():
            for line in lines:
                self.assertEqual(ends.sign(line), kind, line)
        for line in CLOSED:
            self.assertEqual(ends.sign(line), "", line)

    def test_changing_the_subject_brings_back_the_sentence_before(self) -> None:
        text = "We waited on the quay until nobody came back. Anyway, the plums are ripe and Oona says hello to everybody."
        self.assertEqual(ends.of(text), (("aside", "We waited on the quay until nobody came back. Anyway…"),))
        self.assertEqual(ends.of("Anyway. The plums are ripe."), ())  # nothing came before it

    def test_a_page_that_stops_halfway_but_not_a_letter_that_ends_with_a_name_or_a_list(self) -> None:
        self.assertEqual(ends.of("Rain.\n\nHe put the kettle on and for a while the only thing"), (("halfway", "He put the kettle on and for a while the only thing"),))
        self.assertEqual(ends.of("Dear Idris,\n\nThe stairs smell of paint.\n\nYours always, until the ferry comes back for me,\nMara", True), ())
        self.assertEqual(ends.of("- bread and plums and string for the kite and lamp oil"), ())

    def test_a_question_counts_on_a_page_and_in_a_letter_waits_for_its_answer(self) -> None:
        asked = "Did anyone ever fix the bell? How are you?"
        self.assertEqual(ends.of(asked), (("asked", "Did anyone ever fix the bell?"),))
        self.assertEqual(ends.of(asked, True), ())


class TestOffering(Base):
    def setUp(self) -> None:
        super().setUp()
        self.db = CompanionDB("default", self.dir)
        self.room, self.world = Letters(self.db), World(self.db)
        self.room.begin("Mara", "Idris")

    def lines(self) -> list[str]:
        return [e["quote"] for e in self.room.loose_ends()]

    def test_the_newest_is_offered_first_and_following_or_leaving_it_settles_it(self) -> None:
        self.room.add("letter", **{"from": "Mara", "body": "Dear Idris,\n\nI’ll tell you about the boat another time.\n\nMara"})
        self.room.add("prose", body="I never asked who the second key was for.")
        got = self.room.next_spark()
        self.assertEqual((got["kind"], got["quote"], got["form"]), ("end", "I never asked who the second key was for.", ""))
        self.assertNotEqual(self.room.next_spark([got["key"]])["kind"], "end")  # never the same sort twice running
        self.room.add("prose", spark=got["key"], body="It was for the boathouse.")
        self.assertEqual(self.lines(), ["I’ll tell you about the boat another time."])
        promised = self.room.next_spark(["o-room", "between-x"])
        left = self.room.loose_ends()[0]
        self.assertEqual((left["kind"], left["where"]), ("later", "Letter from Mara to Idris"))
        if promised["kind"] == "end":  # what was promised in a letter is told in one, by whoever promised it
            self.assertEqual((promised["form"], promised["from"]), ("letter", "Mara"))
        self.room.let_be(left["key"])
        self.assertEqual(self.lines(), [])
        self.room.let_be(left["key"], False)
        self.assertEqual(len(self.lines()), 1)

    def test_no_page_asks_more_than_three_and_a_line_asks_once(self) -> None:
        body = " ".join(line for lines in LEFT.values() for line in lines)
        self.room.add("prose", body=body)
        self.room.add("prose", body="I never told Mara about the key.")
        self.assertEqual(len(self.lines()), 4)
        self.assertEqual(len(set(self.lines())), 4)

    def test_a_letters_own_draft_in_notes_is_not_asked_about_as_well(self) -> None:
        draft = "The stairs smell of paint and the bell is broken still. I never asked who the second key was for. The lamps came on late and I walked home."
        self.world.add_stars([{"body": draft, "source": "notes", "title": "Dear Idris,"}])
        self.assertEqual([e["star"] != "" for e in self.room.loose_ends()], [True])
        self.room.add("prose", body=draft.replace("late", "early") + " Oona was there.")
        self.assertEqual([e["piece"] != "" for e in self.room.loose_ends()], [True])

    def test_somebody_met_once_and_never_again(self) -> None:
        self.world.add_figure("person", "Pell")
        self.room.add("prose", body="Pell sold us the lamp and went back inside.")
        for n in range(2):
            self.room.add("prose", body=f"The ferry left at {n + 6} and the quay was empty.")
        self.assertEqual(self.lines(), [])
        self.room.add("prose", body="The ferry left at nine and the quay was empty.")
        got = self.room.loose_ends()
        self.assertEqual([(e["kind"], e["quote"]) for e in got], [("once", "Pell sold us the lamp and went back inside.")])
        self.assertIn("Pell", got[0]["question"])

    def test_the_guide_asks_what_the_line_itself_leaves_open(self) -> None:
        hult = self.world.add_figure("place", "Hult")
        self.room.add("prose", body="The road to Hult is long and wet and full of stones. I vividly remember rowing out to the last lamp in Hult when I was six.")
        step = self.world.next_step(focus=hult)
        self.assertEqual(step["quote"], "I vividly remember rowing out to the last lamp in Hult when I was six.")
        self.assertIn(step["question"], [q for q, _ in ends.ASKS["remembered"]])

    def test_a_page_named_after_its_place_says_it_once(self) -> None:
        made = self.room.add("note", title="Hult", place="Hult", body="Rain.", **{"from": "Idris"})["id"]
        self.assertEqual(World.label(self.world.star(made)), "Note from Idris · Hult")

    def test_a_blank_morning_brings_back_what_was_put_off(self) -> None:
        journal = Journal(self.dir)
        journal.save_day("2031-03-09", "Rain all night. I never asked Oona who rang the bell. The plums are ripe.")
        self.assertIn(("I never asked Oona who rang the bell.", "You left this unsaid yesterday"), [(a["line"], a["label"]) for a in muse.afterimages(journal, "2031-03-10")])

    def test_over_the_wire(self) -> None:
        self.room.add("prose", body="I never asked who the second key was for.")
        with Client(create_app(self.dir)) as client:
            got = client.post("/api/letters/spark", json={"skip": []}).json()
            self.assertEqual((got["ends"], got["spark"]["quote"]), (1, "I never asked who the second key was for."))
            self.assertTrue(any(line["label"] == "A loose end of yours" for line in client.get("/api/today/2031-04-02").json()["afterimages"]))
            key = client.get("/api/letters/ends").json()["ends"][0]["key"]
            self.assertEqual(client.post("/api/letters/ends", json={"key": key}).status_code, 200)
            self.assertEqual(client.get("/api/letters/ends").json()["ends"], [])
            self.assertEqual(client.post("/api/letters/ends", json={"key": "o-room"}).status_code, 422)
            client.post("/api/letters/begin", json={})  # what else is kept about the book leaves it alone
            self.assertEqual(client.get("/api/letters/ends").json()["ends"], [])


if __name__ == "__main__":
    unittest.main()
