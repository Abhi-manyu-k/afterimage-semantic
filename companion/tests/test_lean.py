"""The companion taking no more memory than it needs, and saying the same. All stand-ins; no model is needed."""

from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from companion import keeper
from companion.llm import LocalLLMClient


class OllamaShelf:
    """Stands in for the part of Ollama that keeps models: what each is made of, and how one is made from files already here."""

    TEXT, SIGHT = "a" * 64, "b" * 64

    def __init__(self, **own: object):
        self.asked: list[str] = []
        self.made: list[dict[str, object]] = []
        self.forgets: set[str] = set()  # what this one leaves out when it makes a model
        whole = {"files": [self.TEXT, self.SIGHT], "template": "{{ .Prompt }}", "renderer": "own", "parser": "own", "parameters": 'stop                           "<end>"\nstop                           "<out>"\ntemperature                    1', **own}
        self.models: dict[str, dict[str, object]] = {"tiny:latest": whole}
        shelf = self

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
                self.reply({"models": [{"name": n} for n in shelf.models]} if self.path == "/api/tags" else {"data": [{"id": n} for n in shelf.models]})

            def do_POST(self) -> None:
                q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                shelf.asked.append(self.path)
                name = q["model"] if ":" in q["model"] else q["model"] + ":latest"
                if self.path == "/api/create":
                    shelf.made.append(q)
                    stops = [f'stop {json.dumps(s)}' for s in q.get("parameters", {}).get("stop", [])]
                    rest = [f"{k} {v}" for k, v in q.get("parameters", {}).items() if k != "stop"]
                    new = {**q, "files": [f.removeprefix("sha256:") for f in q["files"].values()], "parameters": "\n".join([*rest, *stops][::-1])}
                    shelf.models[name] = {k: v for k, v in new.items() if k not in shelf.forgets}
                    return self.reply({"status": "success"})
                if name not in shelf.models:
                    return self.reply({"error": "not found"}, 404)
                if self.path == "/api/delete":
                    del shelf.models[name]
                    return self.reply({})
                it = shelf.models[name]
                lines = [f"FROM /Users/me/.ollama/models/blobs/sha256-{f}" for f in it["files"]]  # type: ignore[attr-defined]
                shown = {**it, "modelfile": "\n".join(["# made by a stand-in", *lines, str(it.get("extra", ""))])}
                self.reply({**shown, "projector_info": {"clip": True} if len(lines) > 1 else None})

            do_DELETE = do_POST

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.root = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class WordsOnlyTest(unittest.TestCase):
    """A model without the part that looks at pictures, made from the file that is already there."""

    TWIN = "afterimage-words-only/tiny"

    def shelf(self, **own: object) -> OllamaShelf:
        shelf = OllamaShelf(**own)
        self.addCleanup(shelf.close)
        return shelf

    def test_it_is_made_once_from_what_is_there_and_says_the_same(self) -> None:
        shelf = self.shelf()
        before = json.dumps(shelf.models["tiny:latest"])
        self.assertEqual(keeper.words_only(shelf.root, "tiny"), self.TWIN)
        made = shelf.made[0]
        self.assertEqual(made["files"], {"words.gguf": f"sha256:{shelf.TEXT}"})
        self.assertEqual(made["parameters"], {"stop": ["<end>", "<out>"], "temperature": 1})
        self.assertEqual((made["template"], made["renderer"], made["parser"]), ("{{ .Prompt }}", "own", "own"))
        self.assertEqual(json.dumps(shelf.models["tiny:latest"]), before)
        self.assertEqual(keeper.words_only(shelf.root, "tiny:latest"), self.TWIN)
        self.assertEqual(len(shelf.made), 1)
        # A newer version of the model was fetched: the twin follows it.
        shelf.models["tiny:latest"]["files"] = ["c" * 64, shelf.SIGHT]
        self.assertEqual(keeper.words_only(shelf.root, "tiny"), self.TWIN)
        self.assertEqual(shelf.models[f"{self.TWIN}:latest"]["files"], ["c" * 64])

    def test_in_any_doubt_the_model_itself_is_used(self) -> None:
        for own in ({"files": [OllamaShelf.TEXT]}, {"files": ["a" * 64, "b" * 64, "c" * 64]}, {"extra": "ADAPTER /some/file"}, {"messages": [{"role": "user", "content": "Hi"}]}):
            shelf = self.shelf(**own)
            self.assertEqual((keeper.words_only(shelf.root, "tiny"), shelf.made), ("tiny", []), own)
        shelf = self.shelf()
        shelf.forgets = {"renderer"}  # an Ollama that can't make it the same
        self.assertEqual(keeper.words_only(shelf.root, "tiny"), "tiny")
        self.assertEqual(list(shelf.models), ["tiny:latest"])
        self.assertEqual(keeper.words_only(shelf.root, "not-here"), "not-here")
        self.assertEqual(keeper.words_only("http://127.0.0.1:9", "tiny"), "tiny")

    def test_a_template_that_is_in_the_file_is_left_there(self) -> None:
        shelf = self.shelf(template="{% if x %}", template_source="gguf_chat_template")
        with mock.patch.object(keeper, "_call", side_effect=keeper._call) as call:
            keeper.words_only(shelf.root, "tiny")
        self.assertNotIn("template", next(c.args[1] for c in call.call_args_list if c.args[0].endswith("/api/create")))

    def test_it_never_outlives_its_model_and_is_not_offered(self) -> None:
        shelf = self.shelf()
        keeper.words_only(shelf.root, "tiny")
        self.assertEqual(LocalLLMClient(f"{shelf.root}/v1").probe_status()["models"], ["tiny:latest"])
        shelf.models["other"] = shelf.models.pop("tiny:latest")
        keeper.words_only(shelf.root, "tiny")
        self.assertEqual(list(shelf.models), ["other"])

    def test_it_is_what_is_loaded_asked_and_put_away(self) -> None:
        names = {f"{self.TWIN}:latest"}
        self.assertEqual(keeper._held(names, "tiny:latest"), f"{self.TWIN}:latest")
        self.assertEqual(keeper._held(names | {"tiny:latest"}, "tiny"), "tiny:latest")
        self.assertEqual(keeper._held(names, "tin"), "")
        app = {"id": "ollama", "name": "Ollama", "program": "/bin/false"}
        for small, called in ((True, self.TWIN), (False, "tiny")):
            helper = keeper._Helper()
            with mock.patch.object(keeper, "_loaded", return_value=set()), mock.patch.object(keeper, "words_only", return_value=self.TWIN), \
                    mock.patch.object(keeper, "_answers", return_value=True), mock.patch.object(keeper, "_call") as call, mock.patch.object(helper, "say") as say:
                helper.wake(app, "http://127.0.0.1:11434/v1", "tiny", small_mem=small)
                helper.rest()
            self.assertEqual([c.args[1]["model"] for c in call.call_args_list], [called, called])
            self.assertEqual(say.call_args, mock.call("ready", name="Ollama", model="tiny", called=called))
        k = keeper.ModelKeeper()
        with mock.patch.object(keeper, "installed", return_value=[{**app, "endpoint": "http://127.0.0.1:11434/v1"}]), mock.patch.object(keeper, "_loaded", return_value=names):
            self.assertEqual(list(k.until_ready("http://127.0.0.1:11434/v1", "tiny")), [])
            self.assertTrue(k.awake("http://127.0.0.1:11434/v1", "tiny"))
        llm = LocalLLMClient("http://127.0.0.1:11434/v1", "tiny")
        llm._ollama[llm.endpoint], llm.name_of = True, k.name_of
        self.assertEqual(llm._body("tiny:latest", [], 1, 0)[1]["model"], f"{self.TWIN}:latest")


if __name__ == "__main__":
    unittest.main()
