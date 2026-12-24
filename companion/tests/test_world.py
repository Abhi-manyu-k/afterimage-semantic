"""Tests for World, bringing notes in, and the model that wakes and rests with the app. All text is invented."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from companion import gather, keeper, world_api
from companion.app import create_app
from companion.db import CompanionDB
from companion.io_formats import export_lossless_json, import_lossless_json
from companion.llm import READS, LocalLLMClient
from companion.tests.test_daily import Client, FakeModel
from companion.world import KINDS, QUESTIONS, STORY, World, find_names, find_places, mentions, spoken

ROOT = Path(__file__).resolve().parents[2]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)


class WorldTest(Base):
    def world(self, *bodies: str) -> World:
        w = World(CompanionDB("default", data_dir=self.dir))
        w.add_stars([{"body": b} for b in bodies])
        return w

    def test_names_are_people_not_sentence_openers(self) -> None:
        texts = ["Rain again. Rain on the roof. Then Oona laughed.", "I told Oona Marsh about Pell Harbour. Everything was shut.", "Will Oona come? I will ask. Pell Harbour is far, said Oona."]
        self.assertEqual(find_names(texts), [("Oona", 3), ("Pell Harbour", 2)])

    def test_someone_who_keeps_opening_sentences_is_noticed(self) -> None:
        texts = ["Mirela was on the ferry.", "Everyone knows the third bell. Only Mirela remembers the fourth.", "Mirela asked what he was owed.", "Halves again. Halves of what?"]
        self.assertEqual(find_names(texts), [("Mirela", 3)])
        self.assertEqual(find_names(["Oda slept.", "Oda woke. Oda left."]), [("Oda", 2)])

    def test_naming_someone_gathers_every_scrap_about_them(self) -> None:
        w = self.world("Oona left the lamp on.", "The lamp was cold.", "Will you wait? I will.", "राम घर गया।", "रामायण पढ़ी।")
        oona, will = w.add_figure("person", "Oona"), w.add_figure("person", "Will")
        ram = w.add_figure("person", "राम")
        stars = w.stars()
        links = [w.linked(stars, w.figures())[s["star_id"]] for s in stars]
        self.assertEqual(links, [[oona], [], [will], [ram], []])
        w.link(stars[1]["star_id"], oona, True)
        w.link(stars[0]["star_id"], oona, False)
        links = w.linked(w.stars(), w.figures())
        self.assertEqual((links[stars[0]["star_id"]], links[stars[1]["star_id"]]), ([], [oona]))
        w.edit_figure(oona, aliases=["the lamp"])
        self.assertIn(oona, w.linked(w.stars(), w.figures())[stars[1]["star_id"]])

    def test_answers_are_kept_verbatim_and_replaced_not_piled_up(self) -> None:
        w = self.world()
        oona = w.add_figure("person", "Oona")
        first = w.answer(oona, "want", "What does she want?", "To be asked.")
        self.assertEqual(w.answer(oona, "want", "What does she want?", "To be asked twice."), first)
        self.assertEqual([a["body"] for a in w.dossier(oona)["answers"]], ["To be asked twice."])
        with self.assertRaises(KeyError):
            w.answer("fg_nobody", "want", "?", "x")

    def test_the_guide_always_has_one_next_thing_and_comes_to_rest(self) -> None:
        w = self.world()
        self.assertEqual(w.next_step()["kind"], "gather")
        w.add_stars([{"body": "Oona left the lamp on. I think Oona knew."}, {"body": "A door that only opens from inside."}])
        self.assertEqual((w.next_step()["kind"], w.next_step()["name"]), ("name", "Oona"))
        self.assertEqual(w.next_step(skip=["name:Oona"])["key"], "new:person")
        oona = w.add_figure("person", "Oona")
        kinds, skip = [], []
        for _ in range(200):
            step = w.next_step(skip=skip)
            kinds.append(step["kind"])
            if step["kind"] == "rest":
                break
            if step["kind"] == "question":
                w.answer(step["owner"], step["question_key"], step["question"], f"answer {len(kinds)}")
            elif step["kind"] == "new":
                w.add_figure(step["new_kind"], f"a {step['new_kind']}")
            else:
                skip.append(step["key"])
        self.assertEqual(kinds[-1], "rest")
        self.assertIn("scene", kinds)
        self.assertIn("loose", kinds)
        self.assertEqual(w.state()["story"]["answered"], len(QUESTIONS[STORY]))
        # Asked to go on about one person, it does, until there really is nothing left.
        for _ in range(40):
            step = w.next_step(focus=oona)
            if step["kind"] == "rest":
                break
            w.answer(oona, step["question_key"], step["question"], step["key"])
        self.assertEqual(step["kind"], "rest")

    def test_questions_start_from_the_writers_own_lines_and_do_not_repeat(self) -> None:
        w = self.world("Oona had stopped counting the bells years ago.", "Pell left the lamp on for somebody else.")
        for name in ("Oona", "Pell", "Idris"):
            w.add_figure("person", name)
        asked, skip = [], []
        for _ in range(14):
            step = w.next_step(skip=skip)
            skip.append(step["key"])
            if step["kind"] == "question" and step["owner"] != STORY:
                asked.append(step)
        quoted = {s["quote"] for s in asked if s.get("quote")}
        self.assertEqual(quoted, {"Oona had stopped counting the bells years ago.", "Pell left the lamp on for somebody else."})
        plain = [s["question_key"] for s in asked if not s.get("quote")]
        self.assertGreater(len(plain), 4)
        self.assertEqual(len(plain), len(set(plain)), "the same question was asked about two people")
        self.assertGreater(len({s["owner"] for s in asked[:5]}), 1)

    def pairs(self, w: World) -> dict[tuple[str, str], list[str]]:
        name = {f["figure_id"]: f["name"] for f in w.figures()}
        return {(name[t["a"]], name[t["b"]]): [e["line"] for e in t["lines"]] for t in w.threads()}

    def test_two_names_are_joined_only_by_a_line_of_the_writers_own(self) -> None:
        w = self.world(
            "Oona gave Pell the lamp. He said nothing.",
            "Pell shut the door.\n\nMuch later, somewhere else, it rained in Corran.",
            "Oona came late. The bell had already gone.",
        )
        for kind, name in (("person", "Oona"), ("person", "Pell"), ("thing", "lamp"), ("thing", "bell"), ("place", "Corran"), ("law", "Nobody lends the lamp")):
            w.add_figure(kind, name)
        self.assertEqual(self.pairs(w), {
            ("Oona", "Pell"): ["Oona gave Pell the lamp."],
            ("Oona", "lamp"): ["Oona gave Pell the lamp."],
            ("Pell", "lamp"): ["Oona gave Pell the lamp."],
            ("Oona", "bell"): ["Oona came late. The bell had already gone."],  # one after the other
            ("lamp", "Nobody lends the lamp"): ["Nobody lends the lamp"],
        })  # Pell and Corran are on one page, but nothing on it puts them together
        everything = " ".join(" ".join(s["body"].split()) for s in w.scraps()) + " Nobody lends the lamp"
        for lines in self.pairs(w).values():
            for line in lines:
                self.assertIn(line, everything)

    def test_letters_and_answers_join_people_too(self) -> None:
        w = self.world()
        oona = w.add_figure("person", "Oona")
        w.add_figure("person", "Pell"), w.add_figure("place", "Corran")
        clock = w.add_figure("thing", "tide clock")
        chapter = w.db.create_chapter("One")["chapter_id"]
        w.db.create_piece({"chapter_id": chapter, "form": "letter", "displayed_sender": "Oona", "addressee": "Pell", "city": "Corran",
                           "body": "Pell,\n\nIt has rained since you left. I walk past the tide clock every day.\n\nOona"})
        self.assertEqual(self.pairs(w), {
            ("Oona", "tide clock"): ["I walk past the tide clock every day."],
            ("Oona", "Pell"): ["It has rained since you left."], ("Oona", "Corran"): ["It has rained since you left."],
        })
        self.assertEqual({e["label"] for t in w.threads() for e in t["lines"]}, {"Letter from Oona to Pell · Corran"})
        # The guide asks about what the lines put together, and the answer belongs to both.
        asked = {}
        for _ in range(30):
            step = w.next_step(focus=oona, skip=list(asked))
            asked[step["key"]] = step
        step = asked[f"{oona}:pair-{clock}"]
        self.assertEqual(step["quote"], "I walk past the tide clock every day.")
        self.assertIn("the tide clock", step["question"])
        made = w.answer(oona, step["question_key"], step["question"], "She was the last to wind it.")
        self.assertEqual(self.pairs(w)[("Oona", "tide clock")][0], "She was the last to wind it.")
        self.assertIn(made, [s["id"] for s in w.dossier(clock)["stars"]])
        self.assertNotIn(step["key"], [w.next_step(focus=oona)["key"]])
        self.assertIn("Oona and tide clock, in their own words: “She was the last to wind it.”", w.as_text(STORY))

    def test_a_thing_is_found_however_the_page_puts_it(self) -> None:
        for name, kind, text, there in (
            ("The tide clock", "thing", "I keep walking past your tide clock.", True), ("The plums", "thing", "He sold the plums.", True),
            ("Plums", "thing", "A jar of plums.", True), ("The door", "thing", "Another door.", False),
            ("The Harbour Master", "person", "Ask the Harbour Master.", True), ("Will", "person", "She will go.", False),
            ("Will", "person", "She and Will go.", True),
        ):
            self.assertEqual(bool(mentions(name, kind).search(text)), there, (name, text))
        self.assertEqual([spoken("The tide clock", "thing"), spoken("The Hague", "place"), spoken("Idris", "person"), spoken("harbour master", "person")],
                         ["the tide clock", "The Hague", "Idris", "the harbour master"])
        w = self.world("Oona winds the tide clock, though nobody asked her to.")
        a, b = w.add_figure("person", "Oona"), w.add_figure("thing", "The tide clock")
        self.assertEqual([{t["a"], t["b"]} for t in w.state()["threads"]], [{a, b}])
        self.assertEqual(w.state()["stars"][0]["called"], "Oona winds the tide clock, though nobody asked her to.")

    def test_people_who_have_not_met_on_a_page_are_pointed_out(self) -> None:
        w = self.world("Oona counted the bells.", "Oona slept.", "Pell shut the door.")
        oona, pell = w.add_figure("person", "Oona"), w.add_figure("person", "Pell")
        self.assertEqual(w.state()["apart"], [[oona, pell]])
        w.add_stars([{"body": "Oona and Pell shared the last chair."}])
        self.assertEqual(w.state()["apart"], [])

    def test_a_place_is_noticed_the_first_time_it_is_used_as_one(self) -> None:
        self.assertEqual(find_places(["The ferry to Corran was late. In March it rained in Pell Harbour. She stood in Idris’s kitchen and spoke in English."]),
                         {"Corran": 1, "Pell Harbour": 1})
        w = self.world("We took the ferry to Corran.")
        self.assertEqual([(c["name"], c["kind"]) for c in w.state()["names"]], [("Corran", "place")])

    def test_every_question_can_be_asked(self) -> None:
        w = self.world()
        for kind in KINDS:
            figure = w.add_figure(kind, "Pell {braces}")
            for _ in QUESTIONS[kind]:
                step = w.next_step(focus=figure)
                self.assertNotIn("{name}", step["question"])
                w.answer(figure, step["question_key"], step["question"], step["key"])
            self.assertEqual(w.next_step(focus=figure)["kind"], "rest")

    def test_letting_go_of_someone_keeps_the_scraps(self) -> None:
        w = self.world("Oona left the lamp on.")
        oona = w.add_figure("person", "Oona")
        w.answer(oona, "want", "?", "To be asked.")
        w.set_figure_gone(oona, True)
        self.assertEqual(len(w.stars()), 2)
        w.set_figure_gone(oona, False)
        self.assertEqual(len(w.dossier(oona)["answers"]), 1)

    def test_a_full_copy_carries_the_world(self) -> None:
        w = self.world("Oona left the lamp on.")
        w.answer(w.add_figure("person", "Oona"), "want", "?", "To be asked.")
        bundle = json.loads(json.dumps(export_lossless_json(w.db)))
        other = CompanionDB("copy", data_dir=self.dir)
        import_lossless_json(other, bundle)
        self.assertEqual(World(other).state()["figures"], w.state()["figures"])
        self.assertEqual([s["body"] for s in World(other).stars()], [s["body"] for s in w.stars()])
        self.assertIn("To be asked.", w.export_markdown())
        bundle.pop("world")
        import_lossless_json(CompanionDB("older", data_dir=self.dir), bundle)

    def test_each_book_is_copied_once_a_day(self) -> None:
        w = self.world()
        self.assertIsNone(w.db.daily_backup())
        w.add_stars([{"body": "A lamp."}])
        made = w.db.daily_backup()
        self.assertTrue(made.is_file())
        self.assertEqual(w.db.daily_backup(), made)

    def test_model_cannot_invent_names_or_answer_for_the_writer(self) -> None:
        fake = FakeModel(['<think>x</think>Sure: [{"name":"the ferryman","kind":"person"},{"name":"Zorro","kind":"person"},{"name":"the river","kind":"mood"}]'])
        self.addCleanup(fake.close)
        self.assertEqual(world_api.model_names(LocalLLMClient(fake.url), ["He paid the ferryman by the river."]), [{"name": "the ferryman", "kind": "person"}])
        w = self.world("Oona left the lamp on.")
        oona = w.add_figure("person", "Oona")
        chatty = FakeModel(["Oona is brave and kind."])
        self.addCleanup(chatty.close)
        self.assertEqual(world_api.tailored_question(LocalLLMClient(chatty.url), w, oona, "What does she want?"), "")
        ideas = FakeModel(["1. What if the lamp was a signal?\n2. What if she never lived there?\n- What if someone else lit it?\nHope that helps!"])
        self.addCleanup(ideas.close)
        self.assertEqual(len(world_api.what_ifs(LocalLLMClient(ideas.url), w, oona, "?")), 3)

    def test_routes(self) -> None:
        with Client(create_app(data_dir=self.dir, project_name="default")) as c:
            self.assertTrue(c.get("/api/today/2031-03-01").json()["first_time"])
            got = c.post("/api/gather/bring", json={"source": "paste", "items": [{"body": "Oona left the lamp on. So Oona knew.\n\n---\n\nPell was shut."}]}).json()
            self.assertEqual(got["added"], 2)
            self.assertEqual(c.post("/api/gather/bring", json={"source": "paste", "items": [{"body": "Pell was   shut."}]}).json()["already"], 1)
            self.assertEqual(c.post("/api/world/next", json={}).json()["step"]["name"], "Oona")
            oona = c.post("/api/world/figures", json={"kind": "person", "name": "Oona"}).json()["figure_id"]
            c.post("/api/world/answers", json={"owner": oona, "key": "want", "question": "?", "body": "To be asked."})
            self.assertEqual(c.get("/api/world").json()["figures"][0]["answered"], 1)
            for name in ("So", "Pell"):
                c.post("/api/world/names/dismiss", json={"name": name})
            line = next(x for x in c.get("/api/today/2031-03-01").json()["afterimages"] if x["kind"] == "world")
            self.assertTrue(line["label"].startswith("Still open about ") and line["owner"])
            self.assertEqual(c.get("/api/world/figures/fg_none").status_code, 404)
            self.assertEqual(c.post("/api/world/look").json(), {"error": "not_connected"})
            made = c.post("/api/world/scene", json={"title": "Lamp", "body": ""}).json()["piece_id"]
            self.assertEqual(c.get("/api/manuscript").json()["pieces"][0]["piece_id"], made)
            fake = FakeModel(["What did ", "the lamp see?"])
            self.addCleanup(fake.close)
            c.post("/api/companion/connect", json={"enabled": True, "endpoint": fake.url, "model": "tiny-chat"})
            said = c.post(f"/api/world/figures/{oona}/talk", json={"ask": "unknown"}).text.splitlines()
            self.assertTrue(json.loads(said[-1])["done"])
            self.assertIn("To be asked.", fake.requests[-1]["messages"][0]["content"])
            self.assertEqual(len(c.get(f"/api/world/figures/{oona}/talk").json()["messages"]), 2)


class GatherTest(Base):
    def test_obsidian_plumbing_goes_and_words_stay(self) -> None:
        body, links = gather.clean("---\ntags: [x]\n---\n![[pic.png]]\nI saw [[People/Oona Marsh|Oona]] on [[2031-01-01]]. %%todo%%\n\nआज *सच* में।")
        self.assertEqual(body, "I saw Oona on 2031-01-01. \n\nआज *सच* में।")
        self.assertEqual(links, ["Oona Marsh"])

    def test_notes_are_cut_only_where_the_writer_drew_a_line(self) -> None:
        note = {"title": "Scraps", "ref": "a", "body": "one\n\nstill one\n\n---\ntwo\n\n## The lamp\nthree\n\n***\n"}
        self.assertEqual([(s["title"], s["body"]) for s in gather.scraps(note, "file")], [("Scraps", "one\n\nstill one"), ("Scraps", "two"), ("The lamp", "three")])
        self.assertEqual(len(gather.scraps(note, "file", cut=False)), 1)
        self.assertEqual(gather.scraps({"title": "Lamp", "body": "Lamp\nIt was cold.", "ref": "b"}, "notes")[0]["body"], "It was cold.")

    def test_only_known_vaults_can_be_read_and_nothing_is_changed(self) -> None:
        vault = self.dir / "Vault"
        (vault / ".trash").mkdir(parents=True)
        (vault / "Bits").mkdir()
        (vault / "Bits" / "lamp.md").write_text("The lamp was cold.", encoding="utf-8")
        (vault / ".trash" / "old.md").write_text("gone", encoding="utf-8")
        outside = self.dir / "secret.md"
        outside.write_text("secret", encoding="utf-8")
        (vault / "link.md").symlink_to(outside)
        config = self.dir / "obsidian.json"
        config.write_text(json.dumps({"vaults": {"v1": {"path": str(vault)}, "v2": {"path": "/nowhere"}}}), encoding="utf-8")
        before = {p: p.stat().st_mtime_ns for p in vault.rglob("*")}
        with mock.patch.object(gather, "_obsidian_configs", return_value=[config]), Client(create_app(data_dir=self.dir / "data")) as c:
            self.assertEqual(c.get("/api/gather/sources").json()["obsidian"], [{"id": "v1", "name": "Vault"}])
            notes = c.post("/api/gather/list", json={"source": "obsidian", "vault": "v1"}).json()["notes"]
            self.assertEqual([n["ref"] for n in notes], [str(Path("Bits/lamp.md"))])
            self.assertEqual(c.post("/api/gather/list", json={"source": "obsidian", "vault": str(self.dir)}).status_code, 409)
            got = c.post("/api/gather/bring", json={"source": "obsidian", "vault": "v1", "refs": [notes[0]["ref"], "../secret.md"]}).json()
            self.assertEqual(got["added"], 1)
            self.assertTrue(c.post("/api/gather/list", json={"source": "obsidian", "vault": "v1"}).json()["notes"][0]["here"])
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in vault.rglob("*")})

    def test_apple_notes_speaks_plainly_when_refused(self) -> None:
        def ran(code: int, out: str = "", err: str = "") -> object:
            return mock.patch.multiple(gather, notes_available=lambda: True, subprocess=mock.Mock(
                run=mock.Mock(return_value=mock.Mock(returncode=code, stdout=out, stderr=err)), TimeoutExpired=subprocess.TimeoutExpired))
        with ran(1, err="execution error: Not authorised to send Apple events to Notes. (-1743)"), self.assertRaisesRegex(gather.GatherError, "Automation"):
            gather.read_notes()
        with ran(0, out='[{"ref":"n1","title":"Lamp","folder":"Bits","body":"Lamp\\ncold","modified":""}]'):
            self.assertEqual(gather.read_notes()[0]["ref"], "n1")


FAKE_SERVER = '''
import json, sys, os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
log, port = sys.argv[1], int(sys.argv[2])
loaded = set(filter(None, os.environ.get("LOADED", "").split(",")))
def note(x): open(log, "a").write(x + "\\n")
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, v):
        b = json.dumps(v).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path == "/api/ps": self.out({"models": [{"name": m} for m in loaded]})
        elif self.path == "/api/v0/models": self.out({"data": [{"id": "tiny", "state": "loaded" if "tiny" in loaded else "not-loaded"}]})
        else: self.out({"data": [{"id": "tiny"}]})
    def do_POST(self):
        q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if q.get("keep_alive") == 0: loaded.discard(q["model"]); note("unloaded " + q["model"])
        else: loaded.add(q["model"]); note("loaded " + q["model"])
        self.out({})
note("up"); ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
'''


class KeeperTest(Base):
    """Stand-in model apps; the real ones are not needed."""

    def setUp(self) -> None:
        super().setUp()
        self.log = self.dir / "log"
        self.log.touch()
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}/v1"
        self.server = self.dir / "server.py"
        self.server.write_text(FAKE_SERVER, encoding="utf-8")

    def program(self, name: str, script: str) -> str:
        path = self.dir / name
        path.write_text(f"#!{sys.executable}\n" + textwrap.dedent(script), encoding="utf-8")
        path.chmod(0o755)
        return str(path)

    def ollama(self) -> dict[str, str]:
        script = f"import os, sys\nassert sys.argv[1:] == ['serve']\nos.execv({sys.executable!r}, [{sys.executable!r}, {str(self.server)!r}, {str(self.log)!r}, os.environ['OLLAMA_HOST'].split(':')[1]])\n"
        return {"id": "ollama", "name": "Ollama", "program": self.program("ollama", script), "endpoint": self.url}

    def lmstudio(self, loads: bool = True) -> dict[str, str]:
        script = f"""
        import os, signal, subprocess, sys
        log, pid = {str(self.log)!r}, {str(self.dir / 'pid')!r}
        if sys.argv[1:3] == ['server', 'start']:
            p = subprocess.Popen([sys.executable, {str(self.server)!r}, log, sys.argv[4]], start_new_session=True)
            open(pid, 'w').write(str(p.pid))
        elif sys.argv[1:3] == ['server', 'stop']:
            open(log, 'a').write('stopped\\n'); os.kill(int(open(pid).read()), signal.SIGTERM)
        else:
            open(log, 'a').write(' '.join(sys.argv[1:]) + '\\n')
            sys.exit(sys.argv[1] == 'load' and not {loads!r})
        """
        return {"id": "lmstudio", "name": "LM Studio", "program": self.program("lms", script), "endpoint": self.url}

    def until(self, check: object, what: str, seconds: float = 12) -> None:
        end = time.time() + seconds
        while not check():  # type: ignore[operator]
            if time.time() > end:
                self.fail(f"{what}; log: {self.log.read_text().split()}")
            time.sleep(0.05)

    def up(self) -> bool:
        return keeper._answers(self.url)

    def wake(self, app: dict[str, str]) -> keeper.ModelKeeper:
        k = keeper.ModelKeeper()
        self.addCleanup(k.close)
        with mock.patch.object(keeper, "installed", return_value=[app]):
            self.assertTrue(k.wake(self.url, "tiny"))
            self.assertFalse(k.wake("http://127.0.0.1:9/v1", "tiny"))
        self.until(lambda: k.now["state"] == "ready", "never became ready")
        return k

    def test_ollama_wakes_and_rests_with_the_app(self) -> None:
        k = self.wake(self.ollama())
        self.assertEqual(self.log.read_text().split("\n")[:2], ["up", "loaded tiny"])
        k.close()
        self.until(lambda: not self.up(), "still running after close")

    def test_a_model_app_that_stops_in_the_middle_of_an_answer_is_simply_not_there(self) -> None:
        with socket.create_server(("127.0.0.1", 0)) as cut_off:
            def answer() -> None:
                conn, _ = cut_off.accept()
                with conn:
                    conn.recv(4096)
                    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 26\r\n\r\n")

            threading.Thread(target=answer, daemon=True).start()
            self.assertFalse(keeper._answers(f"http://127.0.0.1:{cut_off.getsockname()[1]}/v1"))

    def test_lm_studio_wakes_and_rests_with_the_app(self) -> None:
        k = self.wake(self.lmstudio())
        k.close()
        self.until(lambda: not self.up(), "still running after close")
        self.assertEqual(self.log.read_text().split("\n")[:4], ["up", f"load tiny --context-length {READS} --yes", "unload tiny", "stopped"])

    def test_an_lm_studio_that_cannot_load_by_name_is_simply_asked_something(self) -> None:
        k = self.wake(self.lmstudio(loads=False))
        self.assertEqual(self.log.read_text().split("\n")[2], "loaded tiny")
        k.close()  # while the stand-in still exists to be told to stop
        self.until(lambda: not self.up(), "still running after close")

    def test_lm_studio_is_quit_only_if_afterimage_opened_it(self) -> None:
        for open_before in (False, True):
            with self.subTest(open_before=open_before):
                self.port = free_port()
                self.url = f"http://127.0.0.1:{self.port}/v1"
                studio = subprocess.Popen(["sleep", "30"])
                self.addCleanup(studio.wait)
                self.addCleanup(studio.kill)
                helper = keeper._Helper()
                with mock.patch.object(keeper, "_running", side_effect=[{studio.pid} if open_before else set(), {studio.pid}]):
                    self.assertTrue(helper.start(self.lmstudio(), self.url))
                    helper.rest()
                time.sleep(0.2)
                self.assertEqual(studio.poll() is None, open_before)
                self.assertFalse(self.up())

    def test_a_server_that_was_already_running_is_left_running(self) -> None:
        for already in ("", "tiny"):
            with self.subTest(loaded=already):
                self.log.write_text("")
                p = subprocess.Popen([sys.executable, str(self.server), str(self.log), str(self.port)], env={**os.environ, "LOADED": already})
                try:
                    self.until(self.up, "stand-in did not start")
                    k = self.wake(self.ollama())
                    k.close()
                    assert k.helper is not None
                    k.helper.wait(timeout=10)
                    self.assertTrue(self.up())
                    self.assertEqual("unloaded tiny" in self.log.read_text(), not already)
                finally:
                    p.kill()
                    p.wait()

    def test_the_model_rests_even_if_the_app_is_killed(self) -> None:
        code = textwrap.dedent(f"""
            import time
            from companion import keeper
            keeper.installed = lambda: [{self.ollama()!r}]
            k = keeper.ModelKeeper(); k.wake({self.url!r}, "tiny"); time.sleep(60)
        """)
        app = subprocess.Popen([sys.executable, "-c", code], cwd=str(ROOT))
        self.until(self.up, "never started")
        app.send_signal(signal.SIGKILL)
        app.wait()
        self.until(lambda: not self.up(), "left running after a crash")


if __name__ == "__main__":
    unittest.main()
