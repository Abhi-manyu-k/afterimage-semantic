"""Generic, premise-free unit and loopback HTTP tests for the Afterimage Companion."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import uvicorn

from companion import __version__
from companion.ambiguity import check_both_ways
from companion.app import create_app
from companion.config import validate_loopback_url
from companion.db import CompanionDB
from companion.embeddings import EmbeddingManager
from companion.epistemic import analyze_perspective, draft_reply_in_voice
from companion.io_formats import export_lossless_json, export_readable_markdown, import_lossless_json
from companion.learning import (
    apply_preference_action,
    compare_raw_wordings,
    deactivate_evidence,
    list_preferences,
    rank_unseen_candidates,
    record_checkpoint_evidence,
)
from companion.llm import LocalLLMClient
from companion.multilingual import detect_scripts, transliterate_to_latin_approx
from companion.recompute import RecomputeEngine
from companion.surprise import apply_connection_action, find_surprise, get_bounded_candidates, verify_citation


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class CompanionUnitTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.db = CompanionDB("default", data_dir=self.data_dir)
        self.emb = EmbeddingManager(self.db)
        self.rec = RecomputeEngine(self.db, self.emb)
        self.llm = LocalLLMClient(endpoint="http://127.0.0.1:19999/v1")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_default_project_starts_blank(self) -> None:
        self.assertEqual(self.db.list_chapters(), [])
        self.assertEqual(self.db.list_pieces(), [])
        self.assertEqual(list_preferences(self.db), [])

    def test_loopback_only_guard(self) -> None:
        self.assertEqual(validate_loopback_url("http://127.0.0.1:1234/v1"), "http://127.0.0.1:1234/v1")
        self.assertEqual(validate_loopback_url("http://localhost:8080/v1/"), "http://localhost:8080/v1")
        for bad in ("https://api.openai.com/v1", "http://example.com:1234/v1", "ftp://127.0.0.1/v1"):
            with self.assertRaises(ValueError):
                validate_loopback_url(bad)

    def test_multilingual_typo_and_three_word_note(self) -> None:
        ch = self.db.create_chapter("Archive 1")
        raw = "tea went coldd.\nबारिश फिर शुरू।\nشام خاموش ہے\n\nstill waiting."
        p = self.db.create_piece(
            {
                "chapter_id": ch["chapter_id"],
                "form": "note",
                "title": "",
                "body": raw,
                "delivery_status": "private_only",
                "viewpoint": "Mara",
            }
        )
        short = self.db.create_piece(
            {
                "chapter_id": ch["chapter_id"],
                "form": "note",
                "title": "Tiny",
                "body": "Left the key.",
                "delivery_status": "private_only",
                "viewpoint": "Mara",
            }
        )
        fetched = self.db.get_piece(p["piece_id"])
        self.assertEqual(fetched["body"], raw)
        self.assertEqual(self.db.get_piece(short["piece_id"])["body"], "Left the key.")
        self.assertEqual(detect_scripts(raw), ["latin", "devanagari", "arabic_urdu"])
        self.assertEqual(transliterate_to_latin_approx("बारिश"), "barish")
        self.assertEqual(transliterate_to_latin_approx("شام"), "shaam")

    def test_chronology_gaps_without_reordering_chapters(self) -> None:
        c1 = self.db.create_chapter("Book First", reader_order=0)
        c2 = self.db.create_chapter("Book Second", reader_order=1)
        self.db.create_piece(
            {
                "chapter_id": c1["chapter_id"],
                "form": "letter",
                "title": "Later Event",
                "body": "Dock flood.",
                "event_time_label": "Autumn Year 5",
                "event_sort_key": 5.0,
                "chronology_uncertainty": "approximate",
            }
        )
        self.db.create_piece(
            {
                "chapter_id": c2["chapter_id"],
                "form": "letter",
                "title": "Earlier Event",
                "body": "First catalogue.",
                "event_time_label": "Winter Year 1",
                "event_sort_key": 1.0,
                "chronology_uncertainty": "approximate",
            }
        )
        self.db.create_piece(
            {
                "chapter_id": c2["chapter_id"],
                "form": "note",
                "title": "Floating",
                "body": "No date at all.",
            }
        )
        chron = self.db.build_chronology_view()
        self.assertEqual(chron["timeline"][0]["title"], "Earlier Event")
        self.assertEqual(chron["timeline"][1]["type"], "gap")
        self.assertEqual(chron["timeline"][2]["title"], "Later Event")
        self.assertEqual(len(chron["undated_or_relative"]), 1)
        # Reader order remains untouched.
        self.assertEqual(self.db.list_pieces()[0]["title"], "Later Event")

    def test_correspondence_zero_leakage_and_playlist_versions(self) -> None:
        c1 = self.db.create_chapter("Ch 1")
        c2 = self.db.create_chapter("Ch 2")
        priv = self.db.create_piece(
            {
                "chapter_id": c1["chapter_id"],
                "form": "note",
                "title": "Emil Private",
                "body": "Emil secretly bought ferry tickets to Halifax.",
                "viewpoint": "Emil",
                "delivery_status": "private_only",
                "written_sort_key": 1.0,
            }
        )
        unsent = self.db.create_piece(
            {
                "chapter_id": c1["chapter_id"],
                "form": "email",
                "title": "Unsent Draft",
                "body": "I never sent this apology.",
                "displayed_sender": "Emil",
                "addressee": "Mara",
                "viewpoint": "Emil",
                "delivery_status": "unsent_draft",
                "written_sort_key": 1.5,
            }
        )
        delayed = self.db.create_piece(
            {
                "chapter_id": c1["chapter_id"],
                "form": "letter",
                "title": "Delayed Packet",
                "body": "Lost inside a crate for weeks.",
                "displayed_sender": "Emil",
                "addressee": "Mara",
                "delivery_status": "delayed",
                "written_sort_key": 1.2,
                "received_sort_key": 5.0,
            }
        )
        pl = self.db.create_piece(
            {
                "chapter_id": c1["chapter_id"],
                "form": "playlist",
                "title": "Harbor Tape",
                "displayed_sender": "Emil",
                "addressee": "Mara",
                "delivery_status": "shared_playlist",
                "recipient_heard_version": 1,
                "written_sort_key": 1.0,
            },
            tracks=[
                {"title": "Fog Bell", "artist": "Unit A", "status": "present"},
                {"title": "Fog Bell", "artist": "Unit A", "status": "deliberate_repeat"},
            ],
        )
        self.db.update_playlist(
            pl["piece_id"],
            [
                {"title": "Fog Bell", "artist": "Unit A", "status": "present"},
                {"title": "Salt Air", "artist": "Unit B", "status": "missing_gap"},
                {"title": "Cold Wharf", "artist": "Unit C", "status": "present"},
            ],
            recipient_heard_version=1,
        )
        unk = self.db.create_piece(
            {
                "chapter_id": c1["chapter_id"],
                "form": "email",
                "title": "Unattributed Note",
                "body": "Parcel left at Cork pier.",
                "displayed_sender": None,
                "sender_certainty": "deliberately_unknown",
                "addressee": "Mara",
                "delivery_status": "delivered",
                "written_sort_key": 1.8,
            }
        )
        cur = self.db.create_piece(
            {
                "chapter_id": c1["chapter_id"],
                "form": "letter",
                "title": "Harbor Ledger",
                "body": "Checking the morning tide table. Did you close the annex?",
                "displayed_sender": "Mara",
                "addressee": "Emil",
                "viewpoint": "Mara",
                "city": "Bergen",
                "delivery_status": "delivered",
                "written_sort_key": 2.0,
            }
        )
        future = self.db.create_piece(
            {
                "chapter_id": c2["chapter_id"],
                "form": "prose",
                "title": "Future Scene",
                "body": "Six months later the lighthouse was sold.",
                "viewpoint": "Mara",
                "written_sort_key": 9.0,
            }
        )
        self.rec.recompute_all()

        res = analyze_perspective(self.db, cur["piece_id"], "Mara", respect_reader_order=True)
        visible = {i["piece_id"] for i in res["could_know"] + res["private_to_self"]}
        self.assertNotIn(priv["piece_id"], visible)
        self.assertNotIn(unsent["piece_id"], visible)
        self.assertNotIn(delayed["piece_id"], visible)
        self.assertNotIn(future["piece_id"], visible)
        self.assertIn(future["piece_id"], res["future_piece_ids"])
        self.assertIn(unk["piece_id"], visible)
        could_txt = " ".join(i["claim"] for i in res["could_know"])
        priv_txt = " ".join(i["claim"] for i in res["remains_private"])
        self.assertIn("Fog Bell", could_txt)
        self.assertNotIn("Cold Wharf", could_txt)
        self.assertIn("Cold Wharf", priv_txt)
        suspect_txt = " ".join(i["claim"] for i in res["may_suspect"])
        self.assertIn("Unattributed Note", suspect_txt)

        # Draft reply must remain staged outside manuscript with zero leaks.
        reply = draft_reply_in_voice(self.db, self.llm, cur["piece_id"], "Mara")
        self.assertEqual(reply["status"], "staged")
        self.assertEqual(reply["engine_mode"], "fallback_deterministic")
        self.assertTrue(reply["epistemic_audit"]["zero_leak_verified"])

    def test_ambiguity_no_probabilities_and_separation(self) -> None:
        ch = self.db.create_chapter("Ch 1")
        apparent = self.db.create_piece(
            {
                "chapter_id": ch["chapter_id"],
                "form": "email",
                "title": "Header Only",
                "body": "From: Emil\nSubject: Ledger\nI remember the desk lamp buzzing.\n— Emil",
                "displayed_sender": "Emil",
                "sender_certainty": "attributed_in_text",
                "delivery_status": "delivered",
            }
        )
        strong = self.db.create_piece(
            {
                "chapter_id": ch["chapter_id"],
                "form": "prose",
                "title": "Clerk Witness",
                "body": "The stationmaster verified Emil's signature and handed me the stamped parcel.",
                "displayed_sender": "Mara",
                "sender_certainty": "independently_corroborated",
                "authorship_evidence": "Stamped customs ledger dated March 4.",
            }
        )
        undecidable = self.db.create_piece(
            {
                "chapter_id": ch["chapter_id"],
                "form": "prose",
                "title": "Quiet Rain",
                "body": "Two umbrellas leaned by the hall bench. Nobody mentioned the wind.",
                "sender_certainty": "unknown",
            }
        )
        r_app = check_both_ways(self.db, self.llm, apparent["piece_id"])
        self.assertEqual(r_app["classification"], "apparent_confirmation_both_survive")
        self.assertTrue(r_app["leave_alone"])
        self.assertIsNone(r_app["suggested_revision"])
        self.assertNotIn("%", json.dumps(r_app))

        r_str = check_both_ways(self.db, self.llm, strong["piece_id"])
        self.assertEqual(r_str["pressure_on"], "solitary_reading")
        self.assertIsNotNone(r_str["suggested_revision"])

        r_und = check_both_ways(self.db, self.llm, undecidable["piece_id"])
        self.assertEqual(r_und["classification"], "undecidable_both_survive")
        self.assertTrue(r_und["leave_alone"])

    def test_surprise_decoy_penalty_abstention_and_citation_verify(self) -> None:
        c1 = self.db.create_chapter("Ch 1")
        c2 = self.db.create_chapter("Ch 2")
        c3 = self.db.create_chapter("Ch 3")
        src = self.db.create_piece(
            {
                "chapter_id": c1["chapter_id"],
                "form": "letter",
                "title": "Archive Latch",
                "body": "Before leaving I always tapped the brass latch twice and checked the clock timer.",
                "viewpoint": "Mara",
                "city": "Bergen",
                "delivery_status": "delivered",
            }
        )
        # Superficial noun decoy (shares weather/paper words but no shared action motif).
        self.db.create_piece(
            {
                "chapter_id": c2["chapter_id"],
                "form": "prose",
                "title": "Hardware Catalogue",
                "body": "Brass latch catalogue order sheet. Brass latch inventory costs.",
                "viewpoint": "Mara",
                "city": "Bergen",
            }
        )
        echo = self.db.create_piece(
            {
                "chapter_id": c3["chapter_id"],
                "form": "note",
                "title": "Halifax Door",
                "body": "I still check the timer twice and press the bolt closed before sleeping.",
                "viewpoint": "Emil",
                "city": "Halifax",
                "delivery_status": "private_only",
            }
        )
        nolink = self.db.create_piece(
            {
                "chapter_id": c3["chapter_id"],
                "form": "note",
                "title": "Grocery List",
                "body": "Oats. Soap. Batteries.",
                "viewpoint": "Mara",
                "delivery_status": "private_only",
            }
        )
        self.rec.recompute_all()
        res = find_surprise(self.db, self.emb, self.rec, self.llm, src["piece_id"], method="structural_narrative")
        self.assertFalse(res["abstained"])
        self.assertEqual(res["target_piece_id"], echo["piece_id"])
        self.assertEqual(res["invalid_citations"], [])
        self.assertIn("neither character has access", res["interpretation"].lower())
        for cite in res["citations"]:
            ok, _ = verify_citation(self.db, cite)
            self.assertTrue(ok)

        # Dismissed connection stays out of subsequent suggestions.
        apply_connection_action(self.db, res["connection_id"], "dismiss")
        res_after = find_surprise(self.db, self.emb, self.rec, self.llm, src["piece_id"], method="structural_narrative")
        if not res_after["abstained"]:
            self.assertNotEqual(res_after["target_piece_id"], echo["piece_id"])

        # No-link piece abstains cleanly.
        res_none = find_surprise(self.db, self.emb, self.rec, self.llm, nolink["piece_id"], method="structural_narrative")
        self.assertTrue(res_none["abstained"])

    def test_learning_scoping_weak_edits_machine_exclusion_and_reversal(self) -> None:
        ch = self.db.create_chapter("Ch 1")
        e1 = self.db.create_piece({"chapter_id": ch["chapter_id"], "form": "email", "viewpoint": "Emil", "body": "I stayed late because I wanted you to understand I was worried."})
        e2 = self.db.create_piece({"chapter_id": ch["chapter_id"], "form": "email", "viewpoint": "Emil", "body": "I mailed the crate, the reason being I could not keep it."})
        e3 = self.db.create_piece({"chapter_id": ch["chapter_id"], "form": "email", "viewpoint": "Emil", "body": "I left early, to explain simply put I needed air."})
        other_friend = self.db.create_piece({"chapter_id": ch["chapter_id"], "form": "email", "viewpoint": "Mara", "body": "Morning note."})
        other_form = self.db.create_piece({"chapter_id": ch["chapter_id"], "form": "note", "viewpoint": "Emil", "body": "Private note."})
        unseen = [
            {"id": "verbose", "base_score": 0.62, "style_tags": ["verbose_addition"]},
            {"id": "restrained", "base_score": 0.56, "style_tags": ["restrained_cut"]},
        ]

        # Weak typo fix + machine-origin draft produce zero rule updates.
        _, prev, nxt = self.db.create_checkpoint(e1["piece_id"], body="I stayed ltae because I wanted you to understand I was worried.")
        record_checkpoint_evidence(self.db, e1["piece_id"], prev, nxt)
        _, mp, mn = self.db.create_checkpoint(e1["piece_id"], body="Machine rewrite", is_machine_origin=True)
        self.assertEqual(record_checkpoint_evidence(self.db, e1["piece_id"], mp, mn)["recorded"], [])
        self.assertEqual(list_preferences(self.db), [])

        # Three deliberate human edits cutting explanations in (Emil, email).
        ev_ids = []
        for piece, trimmed in (
            (e1, "I stayed late."),
            (e2, "I mailed the crate."),
            (e3, "I left early."),
        ):
            _, p_rev, n_rev = self.db.create_checkpoint(piece["piece_id"], body=trimmed)
            out = record_checkpoint_evidence(self.db, piece["piece_id"], p_rev, n_rev)
            ev_ids.extend(x["evidence_id"] for x in out["recorded"])

        self.assertEqual(rank_unseen_candidates(self.db, e1, unseen)[0]["id"], "restrained")
        self.assertEqual(rank_unseen_candidates(self.db, e1, unseen, force_disabled=True)[0]["id"], "verbose")
        self.assertEqual(rank_unseen_candidates(self.db, other_friend, unseen)[0]["id"], "verbose")
        self.assertEqual(rank_unseen_candidates(self.db, other_form, unseen)[0]["id"], "verbose")

        # Contradict preserves earlier voice snapshot.
        rule_id = list_preferences(self.db)[0]["rule_id"]
        c_res = apply_preference_action(self.db, rule_id, "contradict", note="Keep warmth in chapter 4.")
        self.assertEqual(len(c_res["rule"]["earlier_voice_snapshot"]), 1)

        # Erase / remove evidence reverses ranking back to baseline.
        for eid in ev_ids:
            deactivate_evidence(self.db, eid)
        apply_preference_action(self.db, rule_id, "erase")
        self.assertEqual(rank_unseen_candidates(self.db, e1, unseen)[0]["id"], "verbose")

    def test_export_import_roundtrip_and_markdown(self) -> None:
        ch = self.db.create_chapter("One")
        self.db.create_piece(
            {
                "chapter_id": ch["chapter_id"],
                "form": "playlist",
                "title": "Night Queue",
                "body": "kept typo teh\nनमस्ते\nسلام",
                "sender_certainty": "deliberately_unknown",
                "chronology_uncertainty": "relative_only",
            },
            tracks=[
                {"title": "Track A", "artist": "X", "annotation": "plays twice", "status": "present"},
                {"title": "Track A", "artist": "X", "annotation": "duplicate", "status": "deliberate_repeat"},
                {"title": "Unlisted", "artist": "", "annotation": "missing", "status": "missing_gap"},
            ],
        )
        md = export_readable_markdown(self.db)
        self.assertIn("kept typo teh", md)
        self.assertIn("[missing]", md)
        self.assertIn("नमस्ते", md)
        bundle = export_lossless_json(self.db)
        dest_db = CompanionDB("reimported", data_dir=self.data_dir)
        import_lossless_json(dest_db, bundle, replace_existing=True)
        dest_piece = dest_db.list_pieces()[0]
        full = dest_db.get_piece(dest_piece["piece_id"], include_tracks=True)
        self.assertEqual(full["body"], "kept typo teh\nनमस्ते\nسلام")
        self.assertEqual(full["sender_certainty"], "deliberately_unknown")
        self.assertEqual(len(full["tracks"]), 3)
        self.assertEqual(full["tracks"][1]["status"], "deliberate_repeat")

    def test_loopback_http_api_smoke(self) -> None:
        port = _free_port()
        app = create_app(data_dir=self.data_dir, project_name="default")
        cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="critical")
        server = uvicorn.Server(cfg)
        t = threading.Thread(target=server.run, daemon=True)
        t.start()
        try:
            deadline = time.time() + 5.0
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.0) as r:
                        health = json.loads(r.read().decode("utf-8"))
                        self.assertEqual(health["status"], "ok")
                        self.assertTrue(health["privacy"]["loopback_only"])
                        break
                except urllib.error.URLError:
                    time.sleep(0.05)
            else:
                self.fail("Server did not start on loopback in time.")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2.0) as r:
                html = r.read().decode("utf-8")
                self.assertIn("Afterimage Companion", html)
                self.assertNotIn("https://", html)

            # Verify llm_enabled defaults to False and toggles cleanly via PATCH without affecting embeddings.
            self.assertFalse(health["llm"]["llm_enabled"])
            patch_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/learning/settings",
                data=json.dumps({"llm_enabled": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="PATCH",
            )
            with urllib.request.urlopen(patch_req, timeout=2.0) as r:
                upd = json.loads(r.read().decode("utf-8"))
                self.assertTrue(upd["settings"]["llm_enabled"])
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2.0) as r:
                h2 = json.loads(r.read().decode("utf-8"))
                self.assertTrue(h2["llm"]["llm_enabled"])
                self.assertEqual(h2["embeddings"]["provider_name"], health["embeddings"]["provider_name"])
        finally:
            server.should_exit = True
            t.join(timeout=3.0)

    def test_raw_wording_comparison_scoping_restart_and_reversal(self) -> None:
        ch = self.db.create_chapter("Ch 1")
        e1 = self.db.create_piece({"chapter_id": ch["chapter_id"], "form": "email", "viewpoint": "Emil", "body": "I waited outside because I wanted you to understand I felt uneasy."})
        e2 = self.db.create_piece({"chapter_id": ch["chapter_id"], "form": "email", "viewpoint": "Emil", "body": "I packed the crate, the reason being I could not store it here."})
        e3 = self.db.create_piece({"chapter_id": ch["chapter_id"], "form": "email", "viewpoint": "Emil", "body": "I skipped dinner, simply put to explain I wanted quiet."})
        other_friend = self.db.create_piece({"chapter_id": ch["chapter_id"], "form": "email", "viewpoint": "Mara", "body": "Morning."})
        other_form = self.db.create_piece({"chapter_id": ch["chapter_id"], "form": "note", "viewpoint": "Emil", "body": "Private."})

        # Pure raw text — zero style_tags supplied.
        raw_expl = "I stayed inside because the reason was I wanted you to understand I needed quiet."
        raw_bare = "I left the lamp off beside the kettle."

        before = compare_raw_wordings(self.db, e1, raw_expl, raw_bare)
        self.assertEqual(before["preferred"], "tie")

        ev_ids: list[str] = []
        for piece, trimmed in ((e1, "I waited outside."), (e2, "I packed the crate."), (e3, "I skipped dinner.")):
            _, p_rev, n_rev = self.db.create_checkpoint(piece["piece_id"], body=trimmed)
            out = record_checkpoint_evidence(self.db, piece["piece_id"], p_rev, n_rev)
            ev_ids.extend(x["evidence_id"] for x in out["recorded"])

        after = compare_raw_wordings(self.db, e1, raw_expl, raw_bare)
        self.assertEqual(after["preferred"], "B")
        self.assertEqual(compare_raw_wordings(self.db, e1, raw_expl, raw_bare, force_disabled=True)["preferred"], "tie")
        self.assertEqual(compare_raw_wordings(self.db, other_friend, raw_expl, raw_bare)["preferred"], "tie")
        self.assertEqual(compare_raw_wordings(self.db, other_form, raw_expl, raw_bare)["preferred"], "tie")

        # Restart persistence via brand-new CompanionDB handle.
        restarted = CompanionDB("default", data_dir=self.data_dir)
        self.assertEqual(compare_raw_wordings(restarted, e1, raw_expl, raw_bare)["preferred"], "B")

        # Reversal after removing evidence.
        for eid in ev_ids:
            deactivate_evidence(restarted, eid)
        self.assertEqual(compare_raw_wordings(restarted, e1, raw_expl, raw_bare)["preferred"], "tie")

    def test_object_list_decoy_and_errand_abstention(self) -> None:
        c1 = self.db.create_chapter("Ch 1")
        c2 = self.db.create_chapter("Ch 2")
        c3 = self.db.create_chapter("Ch 3")
        src = self.db.create_piece(
            {
                "chapter_id": c1["chapter_id"],
                "form": "letter",
                "title": "Evening Tea",
                "body": "Every evening I brewed tea in the old kettle and poured two cups before checking the clock.",
                "viewpoint": "Mara",
                "city": "Bergen",
                "place_time_mode": "remembered_past",
            }
        )
        catalogue = self.db.create_piece(
            {
                "chapter_id": c2["chapter_id"],
                "form": "prose",
                "title": "Kettle Catalogue",
                "body": "Kettle inventory list: ceramic saucers, tea tins, and steel cups discounted in bulk.",
                "viewpoint": "Mara",
                "city": "Bergen",
            }
        )
        errand = self.db.create_piece(
            {
                "chapter_id": c3["chapter_id"],
                "form": "note",
                "title": "Errand",
                "body": "Two wood screws.\nSandpaper.\nCollar pin.",
                "viewpoint": "Mara",
                "delivery_status": "private_only",
            }
        )
        self.rec.recompute_all()
        self.assertTrue(self.rec.get_facets(catalogue["piece_id"])["is_inventory_or_notice"])
        self.assertTrue(self.rec.get_facets(errand["piece_id"])["is_inventory_or_notice"])
        res_src = find_surprise(self.db, self.emb, self.rec, None, src["piece_id"], method="structural_narrative")
        self.assertTrue(res_src["abstained"])
        res_err = find_surprise(self.db, self.emb, self.rec, None, errand["piece_id"], method="structural_narrative")
        self.assertTrue(res_err["abstained"])

    def test_hybrid_candidate_selection_on_larger_manuscript(self) -> None:
        chapters = [self.db.create_chapter(f"Ch {i}") for i in range(1, 13)]
        src = self.db.create_piece(
            {
                "chapter_id": chapters[0]["chapter_id"],
                "form": "letter",
                "title": "Source Latch",
                "body": "I still check the brass latch twice before turning off the porch light every night.",
                "viewpoint": "Mara",
                "city": "Bergen",
            }
        )
        # Put the intended match only 2 chapters away (would be dropped by farthest-first cap at budget=24).
        near_match = self.db.create_piece(
            {
                "chapter_id": chapters[1]["chapter_id"],
                "form": "note",
                "title": "Matching Note",
                "body": "Every night I check the door latch twice and turn off the hall light before bed.",
                "viewpoint": "Emil",
                "city": "Halifax",
                "delivery_status": "private_only",
            }
        )
        # Fill 34 distant mundane pieces across later chapters.
        for idx in range(34):
            ch = chapters[min(11, 2 + idx // 4)]
            self.db.create_piece(
                {
                    "chapter_id": ch["chapter_id"],
                    "form": "prose",
                    "title": f"Filler {idx}",
                    "body": f"Ordinary ledger record number {idx} filed on shelf {idx}.",
                    "viewpoint": "Emil",
                    "city": "Cork",
                }
            )
        self.rec.recompute_all()
        _, farthest_pool, _ = get_bounded_candidates(self.db, src["piece_id"], limit=24)
        _, hybrid_pool, _ = get_bounded_candidates(self.db, src["piece_id"], limit=24, embeddings=self.emb, recompute=self.rec)
        self.assertNotIn(near_match["piece_id"], {p["piece_id"] for p in farthest_pool})
        self.assertIn(near_match["piece_id"], {p["piece_id"] for p in hybrid_pool})

    def test_time_bucket_excludes_i_am_and_allows_short_fragment_echo(self) -> None:
        from companion.recompute import _match_action_buckets

        self.assertNotIn("time_or_clock_check", _match_action_buckets("I am tired after walking home."))
        wait_hits = _match_action_buckets("I waited outside until the lights went out.")
        self.assertIn("waiting_or_delay", wait_hits)
        self.assertNotIn("time_or_clock_check", wait_hits)

        c1 = self.db.create_chapter("Ch 1")
        c2 = self.db.create_chapter("Ch 2")
        frag = self.db.create_piece(
            {
                "chapter_id": c1["chapter_id"],
                "form": "note",
                "title": "Slip",
                "body": "Pier clock stopped at nine.",
                "viewpoint": "Mara",
                "city": "Bergen",
                "delivery_status": "private_only",
            }
        )
        letter = self.db.create_piece(
            {
                "chapter_id": c2["chapter_id"],
                "form": "letter",
                "title": "Harbor Report",
                "body": "We watched the pier clock creep past nine before the ferry pulled away.",
                "viewpoint": "Emil",
                "city": "Halifax",
                "delivery_status": "delivered",
            }
        )
        self.rec.recompute_all()
        self.assertFalse(self.rec.get_facets(frag["piece_id"])["is_inventory_or_notice"])
        res = find_surprise(self.db, self.emb, self.rec, None, frag["piece_id"], method="structural_narrative")
        self.assertFalse(res["abstained"])
        self.assertEqual(res["target_piece_id"], letter["piece_id"])

    def test_place_change_and_playlist_alignment_scoring(self) -> None:
        c1 = self.db.create_chapter("Ch 1")
        c2 = self.db.create_chapter("Ch 2")
        c3 = self.db.create_chapter("Ch 3")
        past = self.db.create_piece(
            {
                "chapter_id": c1["chapter_id"],
                "form": "prose",
                "title": "Old Arcade",
                "body": "I remember the stone arch painted yellow every spring.",
                "city": "Bergen",
                "place_time_mode": "remembered_past",
            }
        )
        present = self.db.create_piece(
            {
                "chapter_id": c3["chapter_id"],
                "form": "prose",
                "title": "New Scaffold",
                "body": "The stone arch was torn down for a concrete tower and scaffolding.",
                "city": "Bergen",
                "place_time_mode": "present_lived",
            }
        )
        self.db.create_piece(
            {
                "chapter_id": c2["chapter_id"],
                "form": "note",
                "title": "Unrelated Fold",
                "body": "I folded a receipt into a small square.",
                "city": "Halifax",
                "viewpoint": "Emil",
            }
        )
        self.rec.recompute_all()
        res_place = find_surprise(self.db, self.emb, self.rec, None, past["piece_id"], method="structural_narrative")
        self.assertFalse(res_place["abstained"])
        self.assertEqual(res_place["target_piece_id"], present["piece_id"])
        self.assertEqual(res_place["pattern_type"], "place_change_contrast")

        # Separate project DB for clean playlist alignment isolation.
        db2 = CompanionDB("pl_align", data_dir=self.data_dir)
        emb2 = EmbeddingManager(db2)
        rec2 = RecomputeEngine(db2, emb2)
        a1 = db2.create_chapter("P1")
        a2 = db2.create_chapter("P2")
        pl = db2.create_piece(
            {
                "chapter_id": a1["chapter_id"],
                "form": "playlist",
                "title": "Late Tape",
                "delivery_status": "shared_playlist",
                "city": "Bergen",
            },
            tracks=[
                {"title": "Harbor Bell", "artist": "Unit A", "status": "present"},
                {"title": "Unnamed Gap", "artist": "", "status": "missing_gap"},
            ],
        )
        db2.create_piece(
            {
                "chapter_id": a2["chapter_id"],
                "form": "prose",
                "title": "Train Departure",
                "body": "I left the station early with my suitcase packed.",
                "city": "Cork",
            }
        )
        omission_note = db2.create_piece(
            {
                "chapter_id": a2["chapter_id"],
                "form": "note",
                "title": "Unsent Line",
                "body": "I crossed out the paragraph and never told you what happened.",
                "city": "Halifax",
                "delivery_status": "private_only",
            }
        )
        rec2.recompute_all()
        res_pl = find_surprise(db2, emb2, rec2, None, pl["piece_id"], method="structural_narrative")
        self.assertFalse(res_pl["abstained"])
        self.assertEqual(res_pl["target_piece_id"], omission_note["piece_id"])
        self.assertEqual(res_pl["pattern_type"], "omission_or_playlist_echo")

    def test_custom_embedding_model_env_override_offline_safe(self) -> None:
        custom = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
        old = os.environ.get("AFTERIMAGE_EMBEDDING_MODEL")
        try:
            os.environ["AFTERIMAGE_EMBEDDING_MODEL"] = custom
            em = EmbeddingManager(self.db)
            st = em.status()
            self.assertEqual(st["configured_model"], custom)
            self.assertTrue(st["neural_provider_key"].startswith("neural_"))
            self.assertNotEqual(st["neural_provider_key"], "neural_minilm")
            if not st["neural_available"]:
                self.assertEqual(st["provider_name"], "multilingual_lexical_tfidf")
                self.assertTrue(st["fallback_active"])
        finally:
            if old is None:
                os.environ.pop("AFTERIMAGE_EMBEDDING_MODEL", None)
            else:
                os.environ["AFTERIMAGE_EMBEDDING_MODEL"] = old

    def test_post_generation_epistemic_leak_guard(self) -> None:
        ch = self.db.create_chapter("Ch 1")
        self.db.create_piece(
            {
                "chapter_id": ch["chapter_id"],
                "form": "note",
                "title": "Emil Secret",
                "body": "Secretly purchased mahogany compass instruments before leaving Halifax.",
                "viewpoint": "Emil",
                "delivery_status": "private_only",
                "written_sort_key": 1.0,
            }
        )
        cur = self.db.create_piece(
            {
                "chapter_id": ch["chapter_id"],
                "form": "letter",
                "title": "Harbor Check",
                "body": "Hope the weather stays calm this week.",
                "displayed_sender": "Mara",
                "addressee": "Emil",
                "viewpoint": "Mara",
                "delivery_status": "delivered",
                "written_sort_key": 2.0,
            }
        )
        self.rec.recompute_all()

        class _LeakyMockLLM:
            def generate(self, *_args, **_kwargs):
                return {
                    "used_llm": True,
                    "engine_mode": "local_llm",
                    "model_id": "mock-leaky",
                    "fallback_reason": None,
                    "text": "I heard about those mahogany compass instruments you bought.",
                }

        blocked = draft_reply_in_voice(self.db, _LeakyMockLLM(), cur["piece_id"], "Mara")  # type: ignore[arg-type]
        self.assertTrue(blocked["epistemic_audit"]["post_gen_leak_checked"])
        self.assertTrue(blocked["epistemic_audit"]["post_gen_leak_blocked"])
        self.assertFalse(blocked["epistemic_audit"]["zero_leak_verified"])
        self.assertEqual(blocked["engine_mode"], "fallback_deterministic")
        self.assertNotIn("mahogany", blocked["draft_body"].lower())

        class _SafeMockLLM:
            def generate(self, *_args, **_kwargs):
                return {
                    "used_llm": True,
                    "engine_mode": "local_llm",
                    "model_id": "mock-safe",
                    "fallback_reason": None,
                    "text": "The week looks calm here too. Take care.",
                }

        allowed = draft_reply_in_voice(self.db, _SafeMockLLM(), cur["piece_id"], "Mara")  # type: ignore[arg-type]
        self.assertTrue(allowed["epistemic_audit"]["post_gen_leak_checked"])
        self.assertFalse(allowed["epistemic_audit"]["post_gen_leak_blocked"])
        self.assertTrue(allowed["epistemic_audit"]["zero_leak_verified"])
        self.assertEqual(allowed["engine_mode"], "local_llm")

    def test_llm_test_endpoint_and_loopback_validation(self) -> None:
        port = _free_port()
        app = create_app(data_dir=self.data_dir, project_name="default")
        cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="critical")
        server = uvicorn.Server(cfg)
        t = threading.Thread(target=server.run, daemon=True)
        t.start()
        try:
            deadline = time.time() + 5.0
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.0) as r:
                        if r.status == 200:
                            break
                except urllib.error.URLError:
                    time.sleep(0.05)
            else:
                self.fail("Server did not start in time.")

            # Reject non-loopback endpoint
            bad_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/learning/settings",
                data=json.dumps({"llm_endpoint": "https://api.example.com/v1"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="PATCH",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_req, timeout=2.0)
            self.assertEqual(ctx.exception.code, 400)

            # Accept loopback endpoint/model and test /api/llm/test
            good_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/learning/settings",
                data=json.dumps({"llm_endpoint": "http://127.0.0.1:19998/v1", "llm_model": "local-test-model"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="PATCH",
            )
            with urllib.request.urlopen(good_req, timeout=2.0) as r:
                upd = json.loads(r.read().decode("utf-8"))
                self.assertEqual(upd["settings"]["llm_endpoint"], "http://127.0.0.1:19998/v1")
                self.assertEqual(upd["settings"]["llm_model"], "local-test-model")
                self.assertIn("server_available", upd["llm"])

            test_req = urllib.request.Request(f"http://127.0.0.1:{port}/api/llm/test", method="POST")
            with urllib.request.urlopen(test_req, timeout=3.0) as r:
                tested = json.loads(r.read().decode("utf-8"))
                self.assertEqual(tested["endpoint"], "http://127.0.0.1:19998/v1")
                self.assertEqual(tested["preferred_model"], "local-test-model")
                self.assertFalse(tested["available"])
                self.assertFalse(tested["llm_enabled"])
        finally:
            server.should_exit = True
            t.join(timeout=3.0)

    def test_mac_launcher_dry_run_and_app_bundle_builder(self) -> None:
        import plistlib
        import stat

        repo_root = Path(__file__).resolve().parents[2]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(repo_root)
        dry = subprocess.run(
            [sys.executable, "-m", "companion.mac.launch_mac", "--dry-run", "--port", str(_free_port()), "--data-dir", str(self.data_dir)],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=12,
        )
        self.assertEqual(dry.returncode, 0, dry.stderr + dry.stdout)
        payload = json.loads(dry.stdout.strip().splitlines()[-1])
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["version"], "0.11.0")

        app_path = self.data_dir / "Afterimage.app"
        build = subprocess.run(
            ["bash", str(repo_root / "companion" / "mac" / "build_mac_app.sh"), "--output", str(app_path)],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(build.returncode, 0, build.stderr + build.stdout)
        plist_data = plistlib.loads((app_path / "Contents" / "Info.plist").read_bytes())
        self.assertEqual(plist_data["CFBundleName"], "Afterimage")
        self.assertEqual(plist_data["CFBundleShortVersionString"], "0.11.0")
        launcher = app_path / "Contents" / "MacOS" / "Afterimage"
        self.assertTrue(launcher.exists())
        self.assertTrue(bool(os.stat(launcher).st_mode & stat.S_IXUSR))

    def test_the_window_never_opens_on_a_page_kept_from_an_earlier_version(self) -> None:
        """0.4.0 let the Mac keep its page, so a newer app at the same address opened on the old one."""
        fake = self.data_dir / "fake"
        fake.mkdir(parents=True)
        (fake / "webview.py").write_text(
            "import urllib.request\n"
            "settings = {}\n"
            "class Event:\n"
            "    def __iadd__(self, _): return self\n"
            "class Window:\n"
            "    native = None\n"
            "    class events: before_show, loaded, closing = Event(), Event(), Event()\n"
            "def create_window(_title, url, **_):\n"
            "    global opened\n"
            "    opened = url\n"
            "    return Window()\n"
            "def start(**_):\n"
            "    reply = urllib.request.urlopen(opened)\n"
            "    print(opened, reply.headers['Cache-Control'], b'id=\"letters\"' in reply.read())\n",
            encoding="utf-8",
        )
        repo = Path(__file__).resolve().parents[2]
        out = subprocess.run(
            [sys.executable, "-m", "companion.mac.launch_mac", "--port", str(_free_port()), "--data-dir", str(self.data_dir / "d")],
            cwd=repo, env={**os.environ, "PYTHONPATH": f"{fake}{os.pathsep}{repo}"}, capture_output=True, text=True, timeout=30,
        )
        self.assertRegex(out.stdout.strip(), rf"^http://127\.0\.0\.1:\d+/\?v={re.escape(__version__)} no-store True$", out.stderr)

    def test_mac_one_click_installer_script_end_to_end(self) -> None:
        import plistlib
        import shutil
        import stat
        import subprocess

        repo_root = Path(__file__).resolve().parents[2]
        installer_dir = self.data_dir / "My Downloads" / "Afterimage Installer"
        payload_dir = installer_dir / ".payload" / "companion"
        installer_dir.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            repo_root / "companion",
            payload_dir,
            ignore=shutil.ignore_patterns("__pycache__", ".venv", "*.pyc", "*.sqlite3*"),
        )
        cmd_path = installer_dir / "Install Afterimage.command"
        shutil.copy2(repo_root / "companion" / "mac" / "install_mac.command", cmd_path)
        os.chmod(cmd_path, 0o755)

        app_support = self.data_dir / "Application Support" / "Afterimage Companion"
        projects_dir = app_support / "projects"
        projects_dir.mkdir(parents=True, exist_ok=True)
        sentinel = projects_dir / "existing_novel.sqlite3"
        sentinel_bytes = b"sentinel-user-data-preserve-me"
        sentinel.write_bytes(sentinel_bytes)

        runtime_root = app_support / "runtime"
        app_output = self.data_dir / "Applications" / "Afterimage.app"

        proc = subprocess.run(
            [
                "bash",
                str(cmd_path),
                "--runtime-root", str(runtime_root),
                "--app-output", str(app_output),
                "--data-dir", str(app_support),
                "--skip-pip",
                "--no-open",
                "--non-interactive",
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertEqual(sentinel.read_bytes(), sentinel_bytes)
        plist_data = plistlib.loads((app_output / "Contents" / "Info.plist").read_bytes())
        self.assertEqual(plist_data["CFBundleName"], "Afterimage")
        self.assertEqual(plist_data["CFBundleShortVersionString"], "0.11.0")
        launcher = app_output / "Contents" / "MacOS" / "Afterimage"
        self.assertTrue(launcher.exists())
        self.assertTrue(bool(os.stat(launcher).st_mode & stat.S_IXUSR))
        self.assertIn(str(runtime_root), launcher.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
