"""Tests for Pieces, for how the companion hears two voices, and for how it speaks to a local model. All text is invented."""

from __future__ import annotations

import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from companion import keeper
from companion.app import create_app
from companion.db import CompanionDB
from companion.ear import SURE, Voice, closest, describe_voice, passages, two_lines
from companion.io_formats import export_lossless_json, import_lossless_json
from companion.letters import OPEN_SPARKS, SPARKS, Letters, named
from companion.letters_api import ABOUT_ALL, question, two_doors
from companion.llm import READS, LocalLLMClient
from companion.muse import build_messages
from companion.pages import called, name_of, read_when
from companion.tests.test_daily import Client, FakeModel
from companion.tests.test_world import Base
from companion.world import World


class LettersTest(Base):
    def room(self) -> Letters:
        room = Letters(CompanionDB("default", data_dir=self.dir))
        room.begin("Mara", "Idris")
        return room

    def order(self, room: Letters) -> list[str]:
        return [p["title"] or p["body"] for p in room.pieces()[0]]

    def test_a_book_can_begin_with_nobody_in_it_and_two_people_can_come_later(self) -> None:
        room = Letters(CompanionDB("default", data_dir=self.dir))
        room.begin()
        self.assertTrue(room.ready())
        page = room.add("prose", body="A room, before anyone walks in.")
        self.assertEqual((page["form"], page["from"], page["to"]), ("prose", "", ""))
        letter = room.add("letter", **{"from": "Oda", "to": "the harbour"})
        self.assertEqual((letter["from"], letter["to"]), ("Oda", "the harbour"))
        waved: list[str] = []
        while spark := room.next_spark(waved):
            self.assertNotIn("{", spark["line"] + spark["why"])
            waved.append(spark["key"])
        self.assertEqual(len(waved), len(OPEN_SPARKS))
        room.change(people=[{"name": ""}, {"name": ""}])
        self.assertEqual(room.about()["people"], [])
        room.change(people=[{"name": "Mara", "hand": "type"}, {"name": "Idris"}], avoid="a tidy ending")
        self.assertEqual([p["name"] for p in room.about()["people"]], ["Mara", "Idris"])
        self.assertEqual(room.about()["avoid"], "a tidy ending")
        # A plain page still belongs to nobody, and turning it into a letter keeps every word.
        self.assertEqual(room.add("prose")["from"], "")
        turned = room.edit(page["id"], form="letter", **{"from": "Mara", "to": "Idris"})
        self.assertEqual((turned["form"], turned["body"]), ("letter", "A room, before anyone walks in."))

    def test_a_page_without_a_title_is_called_by_how_it_begins(self) -> None:
        for body, name in (
            ("Dear Mara,\n\nI sold the boat for a jar. It was my last day.", "I sold the boat for a jar."),
            ("Dear Mara,", "Dear Mara,"),
            ("Then one long sentence goes on for a good while without ever stopping to breathe", "Then one long sentence goes on for a good…"),
        ):
            self.assertEqual(called({"title": "", "subject": None, "body": body}), name)
        self.assertEqual([called({"title": "Oars", "body": "x"}), called({"title": "", "subject": "the ferry", "body": "x"}), name_of({"body": "", "form": "letter"})],
                         ["Oars", "the ferry", "an empty letter"])
        with Client(create_app(data_dir=self.dir)) as c:
            chapter = c.post("/api/chapters", json={"title": "One"}).json()["chapter_id"]
            made = c.post("/api/pieces", json={"chapter_id": chapter, "form": "letter", "title": "", "body": "Mara,\n\nThe lamp is out."}).json()
            self.assertEqual([p["called"] for p in c.get("/api/manuscript").json()["pieces"]], ["The lamp is out."])
            self.assertEqual(c.get("/api/search?q=lamp").json()["pieces"][0]["title"], "The lamp is out.")
            self.assertEqual(c.get(f"/api/pieces/{made['piece_id']}").json()["title"], "")  # nothing was written into it

    def test_dates_are_read_as_they_are_written_and_never_made_up(self) -> None:
        for label, said in (
            ("03.11.2026", "3 November 2026"), ("3/11/26", "3 November 2026"), ("11/23/2026", "23 November 2026"), ("2026-11-03", "3 November 2026"),
            ("Tuesday, 3 Nov 2026, 11.40pm", "3 November 2026"), ("November 3rd, 2026", "3 November 2026"), ("November 2026", "November 2026"),
            ("the winter of 1984", "1984"), ("the week of the storm", None), ("4 November", None), ("3:12", None), ("", None),
        ):
            read = read_when(label)
            self.assertEqual(read and read["said"], said, label)
        keys = [read_when(x)["key"] for x in ("2026", "November 2026", "03.11.2026", "3 Nov 2026, 11.40pm", "4/11/2026", "31.12.2026", "2027")]
        self.assertEqual(keys, sorted(keys))
        room = self.room()
        for when, title in (("05.12.2026", "third"), ("12 May 2024", "first"), ("one night", "undated"), ("03.11.2026", "second")):
            room.add("letter", title=title, when=when, body="The lamp.")
        view = room.db.build_chronology_view()
        self.assertEqual([e.get("title") or e["note"] for e in view["timeline"]], ["first", "About 2 years later", "second", "third"])
        self.assertEqual([e["title"] for e in view["undated_or_relative"]], ["undated"])
        # Somebody who numbers time their own way is left to it: their numbers and a year can't be put in one row.
        piece = next(p for p in room.db.list_pieces() if p["title"] == "undated")
        room.db.update_piece_autosave(piece["piece_id"], {"written_sort_key": 2.5})
        self.assertEqual([e["title"] for e in room.db.build_chronology_view()["timeline"]], ["undated"])

    def test_today_offers_to_carry_on_with_the_page_that_was_left(self) -> None:
        app = create_app(data_dir=self.dir)
        room = Letters(app.state.ctx.db)
        room.begin("Mara", "Idris")
        with Client(app) as c:
            self.assertNotIn("page", [x["kind"] for x in c.get("/api/today/2031-04-02").json()["afterimages"]])
            letter = room.add("letter", **{"from": "Mara", "to": "Idris"})
            room.edit(letter["id"], body="Idris,\n\nThe ferry has stopped. I kept your key.\n\nMara")
            first = c.get("/api/today/2031-04-02").json()["afterimages"][0]
            self.assertEqual((first["line"], first["label"], first["piece"]), ("I kept your key.", "Carry on with your letter to Idris", letter["id"]))
            time.sleep(0.005)
            c.put("/api/days/2031-04-02", json={"body": "The plums, again."})  # a morning page came after it, so there is nothing to go back to
            self.assertNotIn("page", [x["kind"] for x in c.get("/api/today/2031-04-02").json()["afterimages"]])

    def test_no_way_of_writing_is_pushed(self) -> None:
        room = self.room()
        World(room.db).add_figure("place", "Porto")
        kinds, forms = [], []
        for _ in range(16):
            spark = room.next_spark(day=3)
            kinds.append(spark["kind"])
            forms.append(spark["form"] or "prose")
            room.add(forms[-1], spark=spark["key"], body="The lamp by the quay was lit again. " * 9 + "Did you keep the key?")
        self.assertFalse(any(a == b for a, b in zip(kinds, kinds[1:])), kinds)
        self.assertGreaterEqual(len(set(kinds)), 4)
        self.assertGreaterEqual(forms.count("prose"), 5)
        self.assertLessEqual(max(forms.count(f) for f in set(forms) - {"prose"}), 5)
        # Waving things away moves on to something of another sort, too.
        waved: list[str] = []
        for _ in range(8):
            waved.append(room.next_spark(waved, day=3)["key"])
        kinds = [room.kind_of(k) for k in waved]
        self.assertFalse(any(a == b for a, b in zip(kinds, kinds[1:])), kinds)

    def test_two_people_need_two_different_names(self) -> None:
        room = Letters(CompanionDB("default", data_dir=self.dir))
        for pair in (("", "Idris"), ("Mara", " mara ")):
            with self.assertRaises(ValueError):
                room.begin(*pair)
        self.assertFalse(room.ready())
        room.begin("  Mara  ", "Idris")
        self.assertTrue(room.ready())
        self.assertEqual([f["name"] for f in World(room.db).figures()], ["Mara", "Idris"])
        with self.assertRaises(ValueError):
            room.begin("A", "B")

    def test_a_piece_starts_loose_and_an_answer_goes_back_the_other_way(self) -> None:
        room = self.room()
        first = room.add("letter", body="Did you keep the key?")
        self.assertEqual((first["from"], first["to"]), ("Mara", "Idris"))
        back = room.add("postcard", reply_to=first["id"])
        self.assertEqual((back["form"], back["from"], back["to"]), ("postcard", "Idris", "Mara"))
        note = room.add("note", **{"from": "Mara"})
        self.assertEqual((note["to"], note["arrived"]), ("", "private_only"))
        placed, loose = room.pieces()
        self.assertEqual((placed, len(loose)), ([], 3))

    def test_placing_loosening_and_order(self) -> None:
        room = self.room()
        a, b, c = (room.add("letter", title=t)["id"] for t in "abc")
        for piece in (a, b):
            room.place(piece)
        self.assertEqual(self.order(room), ["a", "b"])
        room.place(c, before=b)
        self.assertEqual(self.order(room), ["a", "c", "b"])
        room.place(b, before=a)
        self.assertEqual(self.order(room), ["b", "a", "c"])
        room.loosen(a)
        self.assertEqual(self.order(room), ["b", "c"])
        with self.assertRaises(KeyError):
            room.place(a, before="pc_nobody")
        self.assertEqual(self.order(room), ["b", "c"])
        # Loose pages stay after every other chapter, whatever is added later.
        room.db.create_chapter("Part two")
        self.assertEqual(room.db.list_chapters()[-1]["chapter_id"], room.about()["loose"])

    def test_two_people_can_swap_names_without_touching_a_word(self) -> None:
        room = self.room()
        letter = room.add("letter", body="Mara said this.")
        room.change(people=[{"name": "Idris", "hand": "type"}, {"name": "Mara", "hand": "nonsense"}])
        now = room.piece(letter["id"])
        self.assertEqual((now["from"], now["to"], now["body"]), ("Idris", "Mara", "Mara said this."))
        self.assertEqual([p["hand"] for p in room.about()["people"]], ["type", "quick"])
        with self.assertRaises(ValueError):
            room.change(people=[{"name": "Mara"}, {"name": "Mara"}])

    def test_a_playlist_keeps_its_songs_once_however_often_it_is_saved(self) -> None:
        room = self.room()
        made = room.add("playlist")
        songs = [{"title": "Low Tide", "artist": "Oda", "annotation": "", "status": "present"}]
        for note in ("", "for the boat", "for the last boat"):
            room.edit(made["id"], tracks=songs, body=note)
        room.edit(made["id"], body="only the note")
        self.assertEqual([t["title"] for t in room.piece(made["id"])["tracks"]], ["Low Tide"])
        self.assertEqual(len(room.db.get_piece(made["id"])["tracks"]), 1)

    def test_there_is_always_something_to_write_and_an_unanswered_question_comes_first(self) -> None:
        room = self.room()
        waved: list[str] = []
        while spark := room.next_spark(waved):
            self.assertNotIn("{", spark["line"] + spark["why"])
            waved.append(spark["key"])
        self.assertEqual(len(waved), len(SPARKS) + len(OPEN_SPARKS))
        letter = room.add("letter", body="It rained. Do you still have the blue key?")
        spark = room.next_spark()
        self.assertEqual((spark["line"], spark["reply_to"], spark["from"]), ("“Do you still have the blue key?”", letter["id"], "Idris"))
        room.add("letter", reply_to=letter["id"], body="No.")
        self.assertNotEqual(room.next_spark().get("reply_to"), letter["id"])

    def test_the_writers_own_ideas_come_before_the_built_in_ones(self) -> None:
        room = self.room()
        room._keep({**room.about(), "ideas": [{"key": "quay", "line": "{a} walks to the quay {twice}.", "form": "note", "from": "other", "why": ""}]})
        spark = room.next_spark()
        self.assertEqual((spark["key"], spark["from"], spark["line"]), ("quay", "Idris", "Idris walks to the quay {twice}."))
        room.add("note", spark="quay")
        self.assertNotEqual(room.next_spark()["key"], "quay")

    def test_letters_travel_in_the_full_copy(self) -> None:
        room = self.room()
        room.change(open_question={"question": "Did it arrive?", "one": "yes", "other": "no"}, avoid="a tidy ending")
        kept = room.add("postcard", body="Wish you were.", place="Porto")
        room.edit(kept["id"], silence="years", lean="open")
        room.place(kept["id"])
        other = CompanionDB("second", data_dir=self.dir)
        import_lossless_json(other, export_lossless_json(room.db), replace_existing=True)
        copy = Letters(other)
        self.assertEqual((copy.about()["open"]["question"], copy.about()["avoid"]), ("Did it arrive?", "a tidy ending"))
        placed, _ = copy.pieces()
        self.assertEqual([(p["form"], p["place"], p["silence"], p["lean"]) for p in placed], [("postcard", "Porto", "years", "open")])

    def test_what_a_piece_is_called_skips_the_greeting(self) -> None:
        self.assertEqual(named({"title": "", "subject": "", "form": "letter", "body": "Dear Idris,\n\nThe ferry has stopped."}), "The ferry has stopped.")
        self.assertEqual(named({"title": "", "subject": "", "form": "letter", "body": "Idris,"}), "Idris,")


class EarTest(unittest.TestCase):
    MARA = "Anyway, the lamp is on again. I walked past the quay and the lamp was careful, anyway, as lamps go. "
    IDRIS = "Can you believe it? No clocks here! They sell tarts. Did you see the boats? No boats at all! "

    def test_each_voice_is_told_by_what_the_other_does_not_do(self) -> None:
        mine, theirs = [self.MARA * 10, self.MARA * 10], [self.IDRIS * 10, self.IDRIS * 10]
        mara, idris = Voice(mine, theirs), Voice(theirs, mine)
        self.assertGreaterEqual(min(mara.count, idris.count), SURE)
        self.assertGreater(mara.score("Anyway, the lamp was careful."), 0)
        self.assertLess(mara.score("Did you see it? No clocks!"), 0)
        said = describe_voice("Mara", "Idris", mara, idris)
        self.assertIn("lamp", said)
        self.assertEqual(said.count("the lamp was careful, anyway"), 1)
        self.assertIn("questions", describe_voice("Idris", "Mara", idris, mara))
        most, least = two_lines("Anyway, the lamp is careful. Nothing else to say here. Did you believe the clocks?", mara)
        self.assertEqual((most, least), ("Anyway, the lamp is careful.", "Did you believe the clocks?"))

    def test_little_is_said_about_a_voice_until_there_is_enough_of_it(self) -> None:
        self.assertEqual(describe_voice("Mara", "Idris", Voice(["Two words."], []), Voice([], [])), "")

    def test_closest_passages_are_exact_and_absent_when_nothing_is_near(self) -> None:
        kept = [("a letter", "The tide clock by the quay is eleven minutes wrong."), ("notes", "He sold plums to a man in slippers."), ("notes", "Snow.")]
        self.assertEqual(closest("I keep walking past the tide clock", kept, 1), [kept[0]])
        self.assertEqual(closest("zzz qqq", kept), [])
        text = "One thing happened. " * 30
        self.assertTrue(all(p in text for p in passages(text)))


class ModelTest(Base):
    def ollama(self, asks: list[dict]) -> str:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def reply(self, *values: object) -> None:
                self.send_response(200)
                self.end_headers()
                for v in values:
                    self.wfile.write(json.dumps(v).encode() + b"\n")

            def do_GET(self) -> None:
                self.reply({"version": "1"} if self.path == "/api/version" else {"data": [{"id": "small:4b"}]})

            def do_POST(self) -> None:
                ask = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                asks.append({"path": self.path, **ask})
                if self.path == "/api/pull":
                    self.reply({"status": "x", "digest": "a", "total": 10, "completed": 4}, {"digest": "b", "total": 10}, {"digest": "a", "total": 10, "completed": 10}, {"status": "success"})
                elif ask["stream"]:
                    self.reply({"message": {"content": "The "}}, {"message": {"content": "quay."}}, {"done": True})
                else:
                    self.reply({"message": {"content": "The quay."}})

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_ollama_is_told_how_much_to_read_and_not_to_think(self) -> None:
        asks: list[dict] = []
        llm = LocalLLMClient(self.ollama(asks) + "/v1")
        self.assertEqual(llm.generate("s", "u")["text"], "The quay.")
        llm.hold = True
        self.assertEqual("".join(e.get("text", "") for e in llm.stream([{"role": "user", "content": "u"}])), "The quay.")
        self.assertEqual([(a["path"], a["think"], a["options"]["num_ctx"], a.get("keep_alive")) for a in asks], [("/api/chat", False, READS, None), ("/api/chat", False, READS, "2h")])

    def test_the_model_that_was_chosen_is_the_one_that_answers(self) -> None:
        listed = [{"id": "other:4b"}, {"id": "mine:latest"}, {"id": "small:4b"}]
        with mock.patch("companion.llm._open") as opened:
            opened.return_value.__enter__.return_value.read.return_value = json.dumps({"data": listed}).encode()
            for asked, answers in (("mine", "mine:latest"), ("small:4b", "small:4b"), ("", "other:4b")):
                self.assertEqual(LocalLLMClient(model=asked).probe_status()["selected_model"], answers)

    def test_fetching_a_model_says_how_far_it_is(self) -> None:
        asks: list[dict] = []
        root = self.ollama(asks)
        with mock.patch.object(keeper, "installed", return_value=[{"id": "ollama", "name": "Ollama", "program": "x", "endpoint": f"{root}/v1"}]):
            steps = list(keeper.fetch("small:4b"))
        self.assertEqual(steps[:3], [{"done": 4, "total": 10}, {"done": 4, "total": 20}, {"done": 10, "total": 20}])
        self.assertEqual(steps[-1], {"ready": True, "endpoint": f"{root}/v1", "model": "small:4b"})
        with mock.patch.object(keeper, "memory_gb", return_value=7.99):
            offer = keeper.suits_this_mac()
        self.assertEqual((offer["model"], offer["memory_gb"]), ("qwen3.5:4b", 8))
        with mock.patch.object(keeper, "memory_gb", return_value=16.0):
            self.assertEqual(keeper.suits_this_mac()["model"], "gemma4:e4b")

    def test_what_the_model_is_shown_about_a_letter(self) -> None:
        room = Letters(CompanionDB("default", data_dir=self.dir))
        room.begin("Mara", "Idris")
        room.change(open_question={"question": "Did the third letter arrive?"}, avoid="A mystery that gets solved.")
        World(room.db).add_stars([{"body": "The tide clock was set wrong on purpose, by a child standing on another child."}])
        first = room.add("letter", body="The tide clock is still wrong. Who did that?")
        back = room.add("letter", reply_to=first["id"], body="You set the tide clock wrong yourself.")
        shown = room.as_text(back["id"])
        for part in ("You set the tide clock", "Who did that?", "Did the third letter arrive?", "a child standing on another child"):
            self.assertIn(part, shown)
        self.assertLess(shown.index("ABOUT THE BOOK"), shown.index("You set the tide clock"))
        # However much there is to say, what the model is given still holds how the piece opens and how it ends.
        room.edit(back["id"], body="It begins here. " + "The clock again. " * 600 + "It ends here.")
        given = build_messages(room.as_text(back["id"]), [], "Anything?", "s")[0]["content"]
        self.assertIn("It begins here.", given)
        self.assertIn("It ends here.", given)
        self.assertIn("THIS IS THE ONE", given)
        room.edit(back["id"], body="You set the tide clock wrong yourself.")
        # The thing to avoid is only mentioned when that is the question.
        shown, asked = question(room, back["id"], "drift")
        self.assertIn("A mystery that gets solved.", asked)
        for ask in ("unsaid", "voice", "reader"):
            shown, asked = question(room, back["id"], ask)
            self.assertIn("You set the tide clock", shown)
            self.assertNotIn("A mystery", shown + asked)
            self.assertIn("Idris", asked)
        page = room.add("prose", body="Nobody signed this one.")
        for ask in ("unsaid", "alive"):
            shown, asked = question(room, page["id"], ask)
            self.assertIn("Nobody signed this one.", shown)
            self.assertNotIn("the other one", asked)
        fake = FakeModel(["One line."])
        self.addCleanup(fake.close)
        llm = LocalLLMClient(fake.url)
        for ask in ABOUT_ALL:
            shown, _ = question(room, "all", ask)
            self.assertIn("Who did that?", shown)
        self.assertIn("a child standing on another child", room.about_all("Who set the tide clock wrong?"))
        self.assertEqual(two_doors(llm, room, back["id"]), {"line": "", "one": "", "other": ""})
        for quoted, kept in (("You set the tide clock wrong yourself.", True), ("I never said this.", False)):
            both = FakeModel([f'LINE: "{quoted}"\n**A:** She is teasing.\nB. He is talking to himself.'])
            self.addCleanup(both.close)
            got = two_doors(LocalLLMClient(both.url), room, back["id"])
            self.assertEqual((got["line"], got["one"], got["other"]), (quoted if kept else "", "She is teasing.", "He is talking to himself."))

    def test_the_room_over_http(self) -> None:
        with Client(create_app(self.dir)) as client:
            self.assertFalse(client.get("/api/letters").json()["ready"])
            self.assertEqual(client.post("/api/letters/begin", json={"one": "Mara", "other": ""}).status_code, 400)
            client.post("/api/letters/begin", json={"one": "Mara", "other": "Idris"})
            self.assertEqual(client.post("/api/letters", json={"body": "x"}).json()["form"], "prose")
            made = client.post("/api/letters", json={"form": "email", "sender": "Idris", "subject": "tides"}).json()
            self.assertEqual((made["from"], made["to"], made["subject"]), ("Idris", "Mara", "tides"))
            self.assertEqual(client.ask("PATCH", f"/api/letters/{made['id']}", json={"form": "postcard", "body": "Hm."}).json()["form"], "postcard")
            self.assertEqual(client.ask("PATCH", f"/api/letters/{made['id']}", json={"silence": "a while"}).status_code, 400)
            self.assertEqual(client.ask("PATCH", "/api/letters/pc_nobody", json={"body": "x"}).status_code, 404)
            placed = client.post(f"/api/letters/{made['id']}/place", json={}).json()
            self.assertEqual((len(placed["placed"]), len(placed["loose"])), (1, 1))
            self.assertTrue(client.get("/api/world").json()["letters"])
            self.assertTrue(any(line["kind"] == "letter" for line in client.get("/api/today/2031-04-02").json()["afterimages"]))
            said = client.post(f"/api/letters/{made['id']}/talk", json={"ask": "voice"}).text
            self.assertIn("not_connected", said)
            self.assertIn("not_connected", client.post("/api/letters/all/talk", json={"ask": "next"}).text)
            self.assertEqual(client.post("/api/letters/all/talk", json={"ask": "voice"}).status_code, 400)
            self.assertEqual(client.post(f"/api/letters/{made['id']}/talk", json={"ask": "next"}).status_code, 400)

    def test_what_was_decided_in_world_is_there_while_writing(self) -> None:
        with Client(create_app(self.dir)) as client:
            client.post("/api/letters/begin", json={"one": "Mara", "other": "Idris"})
            mara = next(f["id"] for f in client.get("/api/world").json()["figures"] if f["name"] == "Mara")
            made = client.post("/api/letters", json={"body": "Mara keeps the third key."}).json()
            self.assertEqual(client.get(f"/api/letters/{made['id']}/known").json(), {"known": []})
            client.post("/api/world/answers", json={"owner": mara, "key": "want", "question": "What does Mara want?", "body": "To be asked twice."})
            known = client.get(f"/api/letters/{made['id']}/known").json()["known"]
            self.assertEqual([(k["name"], k["said"]) for k in known], [("Mara", [{"question": "What does Mara want?", "body": "To be asked twice."}])])
            fake = FakeModel(["Hm."])
            self.addCleanup(fake.close)
            client.post("/api/companion/connect", json={"enabled": True, "endpoint": fake.url, "model": "tiny-chat"})
            client.post(f"/api/letters/{made['id']}/talk", json={"ask": "unsaid"})
            self.assertIn("To be asked twice.", fake.requests[-1]["messages"][0]["content"])

    def test_a_letter_begun_in_notes_and_finished_here_is_one_letter(self) -> None:
        note = ("I went to Pell’s house earlier today. The stairs still smell of paint and the bell is still broken. Nobody had fixed it. "
                "I waited on the step until the lamps came on, and then I walked home the long way by the ferry. Oona was not there.")
        letter = ("Dear Idris,\n\nI went over to Pell's house today. The stairs still smell of paint and the bell is still broken. "
                  "Turns out Pell's mother sold the boat a few months ago. I waited on the step until the lamps came on, and then I walked home the long way by the ferry.")
        with Client(create_app(self.dir)) as client:
            client.post("/api/letters/begin", json={"one": "Mara", "other": "Idris"})
            pell, oona = (client.post("/api/world/figures", json={"kind": "person", "name": n}).json()["figure_id"] for n in ("Pell", "Oona"))
            for title, body in (("Dear Idris,", note), ("Shopping", "Pell owes me a lamp.\n\nBread, plums, string for the kite.")):
                client.post("/api/gather/bring", json={"source": "file", "items": [{"title": title, "body": body}]})
            where = lambda who: [s["label"] for s in client.get(f"/api/world/figures/{who}").json()["stars"]]
            world = lambda: client.get("/api/world").json()
            drafted = next(s["id"] for s in world()["stars"] if s["title"] == "Dear Idris,")
            self.assertEqual(where(pell), ["From a file · Dear Idris,", "From a file · Shopping"])
            made = client.post("/api/letters", json={"form": "letter", "sender": "Mara", "body": letter}).json()["id"]
            self.assertEqual(where(pell), ["From a file · Shopping", "Letter from Mara to Idris"])
            name = {f["id"]: f["name"] for f in world()["figures"]}
            self.assertEqual({(name[t["a"]], name[t["b"]]) for t in world()["threads"]}, {("Mara", "Idris"), ("Mara", "Pell")})
            self.assertEqual(where(oona), ["From a file · Dear Idris,"])  # whoever was left out on the way is still found in the note
            self.assertEqual(client.get(f"/api/world/stars/{drafted}").json()["page"], made)
            room = Letters(CompanionDB("default", self.dir))
            self.assertFalse([t for _, t in room.near(room.piece(made)) if "smell of paint" in t])  # nor is it shown to the companion as something else
            # Nothing was taken away: without the letter, the note counts again.
            client.ask("DELETE", f"/api/pieces/{made}")
            self.assertEqual(where(pell), ["From a file · Dear Idris,", "From a file · Shopping"])

    def test_one_scene_out_of_a_long_note_leaves_the_rest_of_it_counting(self) -> None:
        scenes = ["Mara hid the plums under the stairs and told nobody about it at all.", "Idris broke the tide clock with a spoon and blamed the cat for a week.",
                  "Mara rowed out past the last lamp because the letter had said to.", "Idris learned to whistle from a man who sold rope on the quay."]
        room = Letters(CompanionDB("default", self.dir))
        world = World(room.db)
        mara, idris = world.add_figure("person", "Mara"), world.add_figure("person", "Idris")
        world.add_stars([{"body": "\n\n".join(scenes), "source": "notes", "title": "Bits"}])
        room.add("prose", body=scenes[0])
        self.assertEqual([(s["source"], s["lines"]) for s in world.dossier(mara)["stars"]], [("notes", [scenes[2]]), ("piece", [scenes[0]])])
        self.assertEqual([s["lines"] for s in world.dossier(idris)["stars"]], [[scenes[1], scenes[3]]])

    def test_a_piece_with_a_new_place_in_it_reaches_world(self) -> None:
        with Client(create_app(self.dir)) as client:
            client.post("/api/letters/begin", json={"one": "Mara", "other": "Idris"})
            world = lambda: client.get("/api/world").json()
            made = client.post("/api/letters", json={"form": "letter", "sender": "Mara", "body": "We took the ferry to Corran and nobody spoke."}).json()
            here = next(s for s in world()["stars"] if s["id"] == made["id"])
            self.assertEqual((here["source"], len(here["figures"])), ("piece", 2))  # signed by one, sent to the other
            self.assertEqual([(n["name"], n["kind"]) for n in world()["names"]], [("Corran", "place")])
            self.assertEqual(client.post(f"/api/letters/{made['id']}/settle").json(), {"placed": [], "new": [{"name": "Corran", "kind": "place"}]})
            # Asked about once. Left for later, it doesn't join by itself; it waits in World.
            self.assertEqual(client.post(f"/api/letters/{made['id']}/settle").json(), {"placed": [], "new": []})
            self.assertEqual([(n["name"], n["kind"]) for n in world()["names"]], [("Corran", "place")])
            self.assertNotIn("Corran", [f["name"] for f in world()["figures"]])
            # A place written on the page's own line needs no asking.
            client.ask("PATCH", f"/api/letters/{made['id']}", json={"place": "Pell Harbour"})
            self.assertEqual([p["name"] for p in client.post(f"/api/letters/{made['id']}/settle").json()["placed"]], ["Pell Harbour"])
            pell = next(f for f in world()["figures"] if f["name"] == "Pell Harbour")
            self.assertEqual([s["id"] for s in client.get(f"/api/world/figures/{pell['id']}").json()["stars"]], [made["id"]])
            # Let go of, it stays gone; and World never changes the page or keeps a copy of it.
            client.ask("PATCH", f"/api/world/figures/{pell['id']}", json={"gone": True})
            self.assertEqual(client.post(f"/api/letters/{made['id']}/settle").json()["placed"], [])
            self.assertEqual(client.ask("PATCH", f"/api/world/stars/{made['id']}", json={"body": "changed"}).status_code, 400)
            client.ask("PATCH", f"/api/world/stars/{made['id']}", json={"gone": True})
            self.assertIn("Corran", client.get(f"/api/letters/{made['id']}").json()["body"])
            client.ask("PATCH", f"/api/letters/{made['id']}", json={"body": "We stayed at home.", "place": ""})
            self.assertEqual(world()["names"], [])
            client.ask("DELETE", f"/api/pieces/{made['id']}")
            self.assertEqual(world()["stars"], [])


if __name__ == "__main__":
    unittest.main()
