"""Tests for the two who write to each other: what their own pages say they are like. All text is invented."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from companion.app import create_app
from companion.db import CompanionDB
from companion.letters import Letters
from companion.portrait import portraits, traits, writes
from companion.tests.test_daily import Client
from companion.world import World

SAYS = {
    "fear": ("I'm afraid of the day somebody mends it.",),
    "vow": ("I will never sell that house.", "I promised myself I would stay."),
    "am": ("I am not brave, whatever you told your brother.", "Everyone says I'm difficult."),
    "want": ("I want a photograph of the rope man.", "I've always wanted to see snow."),
    "usual": ("I never keep anything.", "I have always been late for the things that matter.", "Every morning I walk to the harbour.", "I’ve never learned to swim."),
    "ended": ("I used to think that leaving was a thing you did once.", "I don't sing any more."),
    "hate": ("I hate leaning out of windows.", "I can’t stand it when people are sensible."),
    "love": ("I love that door.", "I miss the smell of the bakery."),
    "still": ("I still have the watch.",),
}
SAYS_NOTHING = (
    "I hope you're well.", "I love you.", "I miss you.", "I want to tell you something.", "I'm a bit tired today.", "I'm not sure when the next boat is.", "I never told you that I went to the station.",
    "I've never seen so many birds.", "I'll never forget that night.", "I'm afraid I can't come on Sunday.", "Do you still have the watch?", "You'd love it here.", "I saw her every day that summer.",
    "“I never sleep,” the rope man said.", 'The rope man said "I always sing on Thursdays."', "I need to buy lamp oil.", "I am going to the market tomorrow.",
)


class TestTraits(unittest.TestCase):
    def test_a_line_says_what_somebody_is_like_or_it_is_left_alone(self) -> None:
        for kind, lines in SAYS.items():
            for line in lines:
                self.assertEqual([(who, k) for who, k, *_ in traits(line)], [("i", kind)], line)
        for line in SAYS_NOTHING:
            self.assertEqual(traits(line), (), line)

    def test_what_a_letter_says_about_the_one_who_gets_it(self) -> None:
        for line in ("You used to set my watch ten minutes fast.", "You never could wait for anything.", "You were the only one who noticed.", "You hate not knowing things."):
            self.assertEqual([who for who, *_ in traits(line)], ["you"], line)

    def test_a_short_line_that_leans_on_the_one_before_brings_it_along(self) -> None:
        self.assertEqual([shown for *_, shown in traits("The windows are high here. You always made me do it.")], ["The windows are high here. You always made me do it."])
        self.assertEqual([shown for *_, shown in traits("The windows are high here. I never keep anything.")], ["I never keep anything."])


class Book(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = CompanionDB("default", data_dir=Path(tmp.name))


class TestTwo(Book):
    def setUp(self) -> None:
        super().setUp()
        self.letters, self.world = Letters(self.db), World(self.db)

    def both(self) -> dict:
        return {p["name"]: p for p in portraits(self.letters, self.world)}

    def write(self, sender: str, body: str) -> str:
        return self.letters.add("letter", **{"from": sender, "body": body})["id"]

    def lines(self, name: str, who: str) -> list[str]:
        return [x["line"] for x in self.both()[name]["lines"] if x["who"] == who]

    def test_a_book_where_nobody_writes_to_anybody_has_none(self) -> None:
        self.letters.begin()
        self.letters.add("prose", body="I never keep anything.")
        self.world.add_figure("person", "Oona")
        self.assertEqual(portraits(self.letters, self.world), [])

    def test_what_each_says_what_the_other_says_and_what_the_pages_say(self) -> None:
        self.letters.begin("Mara", "Idris")
        letter = self.write("Mara", "Dear Idris,\n\nI never keep anything. You always leave out the good parts!")
        self.letters.add("prose", body="Idris was the kind of boy who read the instructions twice. The rain stopped.")
        self.assertEqual(self.lines("Mara", "own"), ["I never keep anything."])
        self.assertEqual(self.lines("Idris", "told"), ["You always leave out the good parts!"])
        self.assertEqual(self.lines("Idris", "page"), ["Idris was the kind of boy who read the instructions twice."])
        self.assertEqual(self.lines("Idris", "own"), [])
        line = next(x for x in self.both()["Mara"]["lines"] if x["who"] == "own")
        self.assertEqual((line["star"], line["label"]), (letter, "Letter from Mara to Idris"))
        for question, why in line["asks"]:
            self.assertNotIn("{", question + why)

    def test_a_line_can_be_built_on_and_the_guide_doesnt_ask_about_it_again(self) -> None:
        self.letters.begin("Mara", "Idris")
        self.write("Mara", "I never keep anything.")
        mara = self.both()["Mara"]
        line = mara["lines"][0]
        self.world.answer(mara["id"], line["key"], line["asks"][0][0], "Except the ticket.")
        self.assertEqual(self.both()["Mara"]["lines"][0]["answer"], "Except the ticket.")
        self.assertIn("Except the ticket.", [a["body"] for a in self.world.dossier(mara["id"])["answers"]])

    def test_a_line_that_isnt_a_trait_can_be_put_aside_and_comes_back(self) -> None:
        self.letters.begin("Mara", "Idris")
        self.write("Mara", "I never keep anything. I hate waiting.")
        mara = self.both()["Mara"]
        key = next(x["key"] for x in mara["lines"] if x["line"] == "I hate waiting.")
        self.world.set_line_aside(mara["id"], key, True)
        self.assertEqual(self.lines("Mara", "own"), ["I never keep anything."])
        self.world.set_line_aside(mara["id"], key, False)
        self.assertEqual(len(self.lines("Mara", "own")), 2)

    def test_it_changes_with_the_page_and_follows_a_new_name(self) -> None:
        self.letters.begin("Mara", "Idris")
        piece = self.write("Mara", "I never keep anything.")
        self.both()
        self.letters.edit(piece, body="I always keep everything.")
        self.assertEqual(self.lines("Mara", "own"), ["I always keep everything."])
        people = self.letters.about()["people"]
        self.letters.change(people=[{**people[0], "name": "Nell"}, people[1]])
        self.assertEqual(self.lines("Nell", "own"), ["I always keep everything."])

    def test_what_one_keeps_writing_about_and_the_other_never_mentions(self) -> None:
        self.letters.begin("Mara", "Idris")
        self.world.add_figure("thing", "The tide clock")
        for i in range(3):
            self.write("Mara", f"The tide clock is slow again, for the {i + 2}nd day.")
            self.write("Idris", "The rope shop was shut and the harbour was full of ships and I walked along it until the light went. " * 3 + f"Day {i}.")
        silent = [x for x in self.both()["Idris"]["lines"] if x["who"] == "silent"]
        self.assertEqual([x["line"] for x in silent], ["Mara has written about the tide clock 3 times. Idris never has."])
        self.write("Idris", "Is the tide clock still slow?")
        self.assertEqual([x for x in self.both()["Idris"]["lines"] if x["who"] == "silent"], [])

    def test_how_they_write_is_only_said_once_there_is_enough_of_it(self) -> None:
        short = "It rained. I went out. The boat was gone. Why? " * 16
        long = "There was a room above the shop where they sold rope and from the window of it I could see a corner of the harbour. " * 12
        self.assertEqual(writes("Mara", "Idris", ("It rained.",), (long,)), ((), ()))
        says, _ = writes("Mara", "Idris", (short,), (long,))
        self.assertEqual(says[0], "Shorter sentences: about 2 words, where Idris takes 25.")
        self.assertIn("One sentence in", says[1])
        self.assertTrue(writes("Idris", "Mara", (long,), (short,))[0][0].startswith("Longer sentences: about 25 words"))


class TestRoutes(unittest.TestCase):
    def test_they_come_with_the_world(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, Client(create_app(data_dir=tmp)) as client:
            self.assertEqual(client.get("/api/world").json()["two"], [])
            client.post("/api/letters/begin", json={"one": "Mara", "other": "Idris"})
            client.post("/api/letters", json={"form": "letter", "sender": "Mara", "body": "I never keep anything."})
            mara = client.get("/api/world").json()["two"][0]
            self.assertEqual((mara["name"], mara["lines"][0]["line"]), ("Mara", "I never keep anything."))
            put = client.post(f"/api/world/figures/{mara['id']}/lines", json={"key": mara["lines"][0]["key"]})
            self.assertEqual(put.status_code, 200)
            self.assertEqual(client.get("/api/world").json()["two"], [])
            self.assertEqual(client.post("/api/world/figures/none/lines", json={"key": "own-1"}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
