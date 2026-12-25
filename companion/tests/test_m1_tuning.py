"""Tests for Apple Silicon (M1 / 8 GB unified memory) tuning across backend and frontend."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from companion import hardware, keeper, listener as hearing
from companion.app import IDLE_REST_SMALL, PRESSURE_REST_SMALL, AppContext, create_app
from companion.db import CompanionDB
from companion.door import day_for
from companion.embeddings import EmbeddingManager
from companion.journal import Journal
from companion.llm import READS, LocalLLMClient
from companion.listener import Listener, Small
from companion.tests.test_daily import Client
from companion.tests.test_listener import small_files
from companion.tests.test_world import Base


class HardwareHelpersTest(unittest.TestCase):
    def tearDown(self) -> None:
        hardware.clear_pressure_cache()
        hardware.perf_core_count.cache_clear()

    def test_perf_core_count_is_positive_and_reads_sysctl_on_apple_silicon(self) -> None:
        hardware.perf_core_count.cache_clear()
        with (
            mock.patch.object(hardware, "is_apple_silicon", return_value=True),
            mock.patch.object(hardware, "_sysctl_int", return_value=4),
        ):
            self.assertEqual(hardware.perf_core_count(), 4)
        hardware.perf_core_count.cache_clear()
        with mock.patch.object(hardware, "is_apple_silicon", return_value=False):
            self.assertGreaterEqual(hardware.perf_core_count(), 1)

    def test_memory_pressure_caches_and_clears(self) -> None:
        hardware.clear_pressure_cache()
        with mock.patch.object(hardware, "_sysctl_int", side_effect=[2, 4]) as sysctl:
            self.assertEqual(hardware.memory_pressure(max_age=10.0), 2)
            self.assertEqual(hardware.memory_pressure(max_age=10.0), 2)
            self.assertEqual(sysctl.call_count, 1)
            hardware.clear_pressure_cache()
            self.assertEqual(hardware.memory_pressure(max_age=10.0), 4)
            self.assertEqual(sysctl.call_count, 2)

    def test_set_background_qos_falls_back_safely_off_macos(self) -> None:
        with mock.patch.object(hardware.sys, "platform", "linux"):
            self.assertFalse(hardware.set_background_qos())

    def test_cap_blas_threads_sets_defaults_without_overriding_user_env(self) -> None:
        env = {"OPENBLAS_NUM_THREADS": "2"}
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(hardware, "is_apple_silicon", return_value=True),
            mock.patch.object(hardware, "perf_core_count", return_value=4),
        ):
            chosen = hardware.cap_blas_threads()
            self.assertEqual(chosen, 4)
            self.assertEqual(os.environ["VECLIB_MAXIMUM_THREADS"], "4")
            self.assertEqual(os.environ["OPENBLAS_NUM_THREADS"], "2")
            self.assertEqual(os.environ["OMP_NUM_THREADS"], "4")
            self.assertEqual(os.environ["MKL_NUM_THREADS"], "4")


class KeeperAndContextTest(Base):
    def test_ollama_env_sets_8gb_defaults_and_respects_user_env(self) -> None:
        helper = keeper._Helper()
        app = {"id": "ollama", "name": "Ollama", "program": "/usr/local/bin/ollama"}
        with (
            mock.patch.dict(os.environ, {"OLLAMA_KV_CACHE_TYPE": "q4_0"}, clear=False),
            mock.patch.object(keeper.subprocess, "Popen") as popen,
            mock.patch.object(keeper, "_answers", return_value=True),
        ):
            popen.return_value = mock.MagicMock(poll=mock.MagicMock(return_value=None))
            os.environ.pop("OLLAMA_MAX_QUEUE", None)
            os.environ.pop("OLLAMA_CONTEXT_LENGTH", None)
            started = helper.start(app, "http://127.0.0.1:11434/v1", reads=4096, small_mem=True)
            self.assertTrue(started)
            env = popen.call_args.kwargs["env"]
            self.assertEqual(env["OLLAMA_KV_CACHE_TYPE"], "q4_0")
            self.assertEqual(env["OLLAMA_CONTEXT_LENGTH"], "4096")
            self.assertEqual(env["OLLAMA_MAX_QUEUE"], "2")
            self.assertEqual(env["OLLAMA_FLASH_ATTENTION"], "1")
            self.assertEqual(env["OLLAMA_NUM_PARALLEL"], "1")
            self.assertEqual(env["OLLAMA_MAX_LOADED_MODELS"], "1")
            self.assertEqual(env["OLLAMA_HOST"], "127.0.0.1:11434")

    def test_context_keep_and_reads_for_8gb_vs_24gb(self) -> None:
        with mock.patch.object(keeper, "memory_gb", return_value=8.0):
            ctx_small = AppContext(data_dir=self.dir / "m8")
            self.addCleanup(ctx_small.close)
            self.assertTrue(ctx_small.small)
            self.assertEqual(ctx_small.keeper.keep, "3m")
            self.assertEqual(ctx_small.keeper.reads, 4096)
            self.assertEqual(ctx_small.llm.reads, 4096)
            self.assertTrue(ctx_small.llm.small)
        with mock.patch.object(keeper, "memory_gb", return_value=24.0):
            ctx_big = AppContext(data_dir=self.dir / "m24")
            self.addCleanup(ctx_big.close)
            self.assertFalse(ctx_big.small)
            self.assertEqual(ctx_big.keeper.keep, "2h")
            self.assertEqual(ctx_big.keeper.reads, 8192)
            self.assertEqual(ctx_big.llm.reads, 8192)
            self.assertFalse(ctx_big.llm.small)


class LLMAndAPITest(Base):
    def test_llm_small_options_and_default_max_tokens_and_explicit_override(self) -> None:
        client = LocalLLMClient(endpoint="http://127.0.0.1:11434/v1", model="qwen3.5:2b")
        client.small = True
        client._ollama[client.endpoint] = True
        with (
            mock.patch.object(hardware, "is_apple_silicon", return_value=True),
            mock.patch.object(hardware, "perf_core_count", return_value=4),
        ):
            _, body, _ = client._body("qwen3.5:2b", [{"role": "user", "content": "hi"}], 320, 0.7)
            self.assertEqual(body["options"]["num_batch"], 256)
            self.assertEqual(body["options"]["num_thread"], 4)

            captured: list[int] = []

            def fake_fetch(model, messages, max_tokens, temperature, mail, call, body, extra):
                captured.append(max_tokens)
                mail.put(None)

            with (
                mock.patch.object(client, "probe_status", return_value={"available": True, "server_reachable": True, "selected_model": "qwen3.5:2b"}),
                mock.patch.object(client, "_fetch", side_effect=fake_fetch),
            ):
                list(client.stream([{"role": "user", "content": "hi"}]))
                list(client.stream([{"role": "user", "content": "hi"}], max_tokens=120))
            self.assertEqual(captured, [320, 120])

    def test_probe_status_caches_when_max_age_positive_and_live_by_default(self) -> None:
        client = LocalLLMClient(endpoint="http://127.0.0.1:11434/v1", model="qwen3.5:2b")
        payload = json.dumps({"data": [{"id": "qwen3.5:2b"}]}).encode("utf-8")

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return payload

        with mock.patch("companion.llm._open", side_effect=[FakeResp(), FakeResp()]) as opener:
            first = client.probe_status(max_age=5.0)
            second = client.probe_status(max_age=5.0)
            self.assertTrue(first["available"])
            self.assertTrue(second["available"])
            self.assertEqual(opener.call_count, 1)
            third = client.probe_status(max_age=0.0)
            self.assertTrue(third["available"])
            self.assertEqual(opener.call_count, 2)

    def test_rest_endpoint_wake_release_watchdog_plain_horizon_and_door_small(self) -> None:
        with mock.patch.object(keeper, "memory_gb", return_value=8.0):
            app = create_app(data_dir=self.dir / "api")
            ctx: AppContext = app.state.ctx
            self.addCleanup(ctx.close)
            with Client(app) as client:
                self.assertTrue(day_for(ctx.journal, ctx.db, "2026-12-25")["small"])

                patched = client.ask("PATCH", "/api/settings", json={"horizon": "plain"})
                self.assertEqual(patched.status_code, 200)
                self.assertEqual(patched.json()["settings"]["horizon"], "plain")

                with (
                    mock.patch.object(ctx.keeper, "rest") as rest,
                    mock.patch.object(ctx.listener, "release_model") as release,
                    mock.patch.object(ctx.embeddings, "clear_caches") as clear_emb,
                ):
                    reply = client.post("/api/companion/rest")
                    self.assertEqual(reply.status_code, 200)
                    res = reply.json()
                    self.assertTrue(res["rested"])
                    self.assertIn("pressure", res["model"])
                    self.assertIn("apple_silicon", res["model"])
                    rest.assert_called_once()
                    release.assert_called_once()
                    clear_emb.assert_called_once()

                    ctx.llm._now = object()  # type: ignore[assignment]
                    try:
                        busy = client.post("/api/companion/rest").json()
                        self.assertFalse(busy["rested"])
                    finally:
                        ctx.llm._now = None

            ctx.journal.update_settings({"llm_enabled": True, "llm_with_app": True, "llm_endpoint": "http://127.0.0.1:11434/v1", "llm_model": "qwen3.5:2b"})
            with (
                mock.patch.object(ctx.listener, "release_model") as release,
                mock.patch.object(ctx.keeper, "wake", return_value=True) as wake,
                mock.patch.object(ctx, "_ensure_watchdog") as watch,
            ):
                self.assertTrue(ctx.wake_model())
                release.assert_called_once()
                wake.assert_called_once()
                watch.assert_called_once()

            # Watchdog rests faster under macOS memory pressure (>= 2).
            ctx.keeper.now = {"state": "ready"}
            ctx._last_model_use = time.monotonic() - (PRESSURE_REST_SMALL + 5.0)
            self.assertLess(PRESSURE_REST_SMALL, IDLE_REST_SMALL)
            with (
                mock.patch.object(hardware, "memory_pressure", return_value=2),
                mock.patch.object(ctx._stop_watch, "wait", side_effect=[False, True]),
                mock.patch.object(ctx, "rest_model", return_value=True) as rest_model,
            ):
                ctx._watch_idle()
                rest_model.assert_called_once()


class ListenerAndStorageTest(Base):
    def setUp(self) -> None:
        super().setUp()
        turn = self.dir / "turn.npy"
        np.save(turn, np.eye(12)[np.tril_indices(12)].astype(np.float16))
        for patch in (
            mock.patch.multiple(Small, WIDTH=12, HEADS=3, SHARED=1),
            mock.patch.object(hearing, "LAYER", 1),
            mock.patch.object(hearing, "TURN", turn),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_small_mem_read_matches_reference_and_closes_cleanly(self) -> None:
        small_files(self.dir / "f")
        path = self.dir / "f" / "model.safetensors"
        ref = Small(path, small_mem=False)
        mem = Small(path, small_mem=True)
        self.addCleanup(ref.close)
        try:
            tokens = [[5, 9, 40, 2], [7, 7, 3, 60, 61]]
            np.testing.assert_allclose(mem.read(tokens), ref.read(tokens), atol=1e-5)
        finally:
            mem.close()
        self.assertTrue(mem.file.closed)

    def test_listener_release_preserves_heard_and_reloads_transparently(self) -> None:
        small_files(self.dir / "listener")
        ear = Listener(self.dir, small_mem=True, idle_seconds=0.0)
        self.addCleanup(ear.close)
        first = ear.hear(["the lamp by quay was lit"], seconds=90)
        self.assertEqual(len(first), 1)
        heard_before = dict(ear.heard)
        self.assertTrue(ear.release_model())
        self.assertIsNone(ear.small)
        self.assertEqual(set(ear.heard.keys()), set(heard_before.keys()))
        second = ear.hear(["boats sell tarts carefully"], seconds=90)
        self.assertEqual(len(second), 1)
        self.assertIsNotNone(ear.small)

    def test_listener_catch_up_pauses_and_releases_on_completion(self) -> None:
        small_files(self.dir / "listener")
        paused_once = threading.Event()
        gate = {"paused": True}

        def should_pause() -> bool:
            if gate["paused"]:
                paused_once.set()
                return True
            return False

        ear = Listener(self.dir, small_mem=True, pause_when=should_pause, idle_seconds=0.0)
        self.addCleanup(ear.close)
        ear.catch_up(["one quiet passage by the quay"])
        self.assertTrue(paused_once.wait(timeout=3.0))
        self.assertIsNone(ear.small)
        gate["paused"] = False
        ear.waiting.join(timeout=10.0)
        self.assertFalse(ear.waiting.is_alive())
        self.assertIsNone(ear.small)
        self.assertEqual(len(ear.heard), 1)

    def test_sqlite_pragmas_shrink_memory_and_embedding_cache_cap(self) -> None:
        db = CompanionDB(project_name="m1", data_dir=self.dir / "db", small_mem=True)
        journal = Journal(data_dir=self.dir / "db", small_mem=True)
        self.addCleanup(db.close)
        self.addCleanup(journal.close)

        db_cache = db._conn().execute("PRAGMA cache_size").fetchone()[0]
        j_cache = journal._conn().execute("PRAGMA cache_size").fetchone()[0]
        self.assertEqual(db_cache, -4096)
        self.assertEqual(j_cache, -2048)
        db.shrink_memory()
        journal.shrink_memory()

        emb = EmbeddingManager(db, small_mem=True)
        self.assertEqual(emb._vec_cache_max, 512)
        for i in range(600):
            emb._cache_put(f"k-{i}", [float(i), 1.0])
        self.assertEqual(len(emb._vec_cache), 512)
        emb.clear_caches()
        self.assertEqual(len(emb._vec_cache), 0)


@unittest.skipUnless(shutil.which("node"), "node is required for JS checks")
class FrontendM1Test(unittest.TestCase):
    def test_city_build_scaled_half_is_four_times_smaller(self) -> None:
        city_js = (Path(__file__).resolve().parents[1] / "static" / "js" / "city.js").as_uri()
        script = f"""
class FakeCtx {{
  constructor(w, h) {{ this.w = w; this.h = h; this.fillStyle = ""; this.strokeStyle = ""; }}
  save() {{}} restore() {{}} setTransform() {{}} fillRect() {{}} beginPath() {{}} closePath() {{}}
  moveTo() {{}} lineTo() {{}} bezierCurveTo() {{}} quadraticCurveTo() {{}} arc() {{}} rect() {{}} roundRect() {{}} fill() {{}} stroke() {{}}
  getImageData(x, y, w, h) {{ return {{ data: new Uint8ClampedArray(w * h * 4) }}; }}
}}
globalThis.document = {{
  createElement() {{ return {{ width: 0, height: 0, getContext() {{ return new FakeCtx(this.width, this.height); }} }}; }}
}};
const {{ build, buildScaled, WIDE, HIGH }} = await import({json.dumps(city_js)});
const half = buildScaled(0.5);
const full = build();
console.log(JSON.stringify({{
  halfLen: half.data.byteLength,
  halfW: half.width,
  halfH: half.height,
  fullLen: full.byteLength,
  expectedFull: WIDE * HIGH * 4,
}}));
"""
        out = subprocess.check_output(["node", "--input-type=module", "-e", script], text=True)
        got = json.loads(out)
        self.assertEqual(got["halfW"], 2048)
        self.assertEqual(got["halfH"], 256)
        self.assertEqual(got["halfLen"], 2048 * 256 * 4)
        self.assertEqual(got["fullLen"], got["expectedFull"])
        self.assertEqual(got["halfLen"] * 4, got["fullLen"])

    def test_sky_plain_horizon_spawns_no_worker_and_no_webgl(self) -> None:
        sky_js = (Path(__file__).resolve().parents[1] / "static" / "js" / "sky.js").as_uri()
        script = f"""
let workers = 0;
let glCalls = 0;
let rafQueue = [];
globalThis.window = {{
  Worker: class {{ constructor() {{ workers++; }} }},
}};
globalThis.HTMLCanvasElement = class {{}};
globalThis.HTMLCanvasElement.prototype.transferControlToOffscreen = () => ({{}});
globalThis.matchMedia = () => ({{ matches: false }});
globalThis.addEventListener = () => {{}};
globalThis.requestAnimationFrame = (fn) => {{ rafQueue.push(fn); return rafQueue.length; }};
globalThis.performance = {{ now: () => 0 }};
globalThis.innerWidth = 1280;
globalThis.innerHeight = 800;
globalThis.devicePixelRatio = 2;
globalThis.document = {{
  hidden: false,
  hasFocus: () => true,
  addEventListener: () => {{}},
  createElement: () => ({{ getContext: () => {{ glCalls++; return null; }} }}),
}};
const {{ LiveSky, gradientFor, setPlace, setSmall, smallSky, skyFor }} = await import({json.dumps(sky_js)});
const todaySky = skyFor("2026-12-25");
setPlace("plain");
setSmall(true);
const added = new Set();
const canvas = {{
  style: {{ background: "" }},
  classList: {{ add: (c) => added.add(c) }},
  getContext: () => {{ glCalls++; return null; }},
}};
const sky = new LiveSky(canvas);
sky.setDate("2026-12-25");
while (rafQueue.length) rafQueue.shift()(100);
const nightBg = canvas.style.background;
sky.setLight(1.8, {{ seconds: 2 }});
while (rafQueue.length) rafQueue.shift()(120);
const dayBg = canvas.style.background;
let fills = 0;
const ctx2d = {{
  createLinearGradient: () => ({{ addColorStop() {{}} }}),
  fillRect: () => {{ fills++; }},
  fillStyle: "",
}};
smallSky(ctx2d, {{ sky: todaySky, light: 1.0, w: 64, h: 48 }});
console.log(JSON.stringify({{
  workers,
  glCalls,
  bg: nightBg,
  dayBg,
  expectedDayBg: gradientFor(todaySky, 1.8),
  up: added.has("up"),
  fills,
}}));
"""
        out = subprocess.check_output(["node", "--input-type=module", "-e", script], text=True)
        got = json.loads(out)
        self.assertEqual(got["workers"], 0)
        self.assertEqual(got["glCalls"], 0)
        self.assertTrue(got["bg"].startswith("linear-gradient("))
        self.assertEqual(got["dayBg"], got["expectedDayBg"])
        self.assertNotEqual(got["bg"], got["dayBg"])
        self.assertTrue(got["up"])
        self.assertEqual(got["fills"], 1)


if __name__ == "__main__":
    unittest.main()
