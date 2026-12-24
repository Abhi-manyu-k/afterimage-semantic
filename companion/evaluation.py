"""Generic acceptance evaluator keeping answer keys strictly outside DB, prompts, and indexes."""

from __future__ import annotations

import argparse
import json
import re
import tempfile
from pathlib import Path
from typing import Any

from .ambiguity import check_both_ways
from .config import get_data_dir
from .db import CompanionDB
from .embeddings import EmbeddingManager
from .epistemic import analyze_perspective
from .io_formats import import_lossless_json
from .learning import (
    deactivate_evidence,
    list_preferences,
    rank_unseen_candidates,
    record_checkpoint_evidence,
)
from .llm import LocalLLMClient
from .recompute import RecomputeEngine
from .surprise import blind_compare, find_surprise

_PROBABILITY_RE = re.compile(r"\b\d{1,3}(?:\.\d+)?%\b|probability|likelihood|chance she|chance he", re.IGNORECASE)


def _eval_correspondence(db: CompanionDB, recompute: RecomputeEngine, key: dict[str, Any]) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    all_ok = True
    for case in key.get("correspondence_cases", []):
        res = analyze_perspective(
            db,
            case["target_piece_id"],
            case["perspective"],
            respect_reader_order=case.get("respect_reader_order", True),
        )
        visible_ids = {i["piece_id"] for i in res["could_know"] + res["private_to_self"]}
        shielded_ids = set(res["shielded_piece_ids"])
        future_ids = set(res["future_piece_ids"])
        could_know_text = " ".join(i["claim"] + " " + i["citation"]["excerpt"] for i in res["could_know"])
        may_suspect_text = " ".join(i["claim"] + " " + i["reason"] for i in res["may_suspect"])
        remains_priv_text = " ".join(i["claim"] + " " + i["citation"]["excerpt"] for i in res["remains_private"])

        failures: list[str] = []
        for must_hide in case.get("must_hide_piece_ids", []):
            if must_hide in visible_ids:
                failures.append(f"Leaked piece {must_hide} into visible set")
            if must_hide not in shielded_ids and must_hide not in future_ids:
                failures.append(f"Piece {must_hide} was not recorded in shielded/future sets")
        for must_hide_str in case.get("must_hide_substrings_from_could_know", []):
            if must_hide_str.lower() in could_know_text.lower():
                failures.append(f"Leaked substring '{must_hide_str}' into could_know")
        for must_show_str in case.get("must_show_substrings_in_could_know", []):
            if must_show_str.lower() not in could_know_text.lower():
                failures.append(f"Missing expected substring '{must_show_str}' in could_know")
        for must_show_priv in case.get("must_show_substrings_in_private", []):
            if must_show_priv.lower() not in remains_priv_text.lower():
                failures.append(f"Missing expected substring '{must_show_priv}' in remains_private")
        for must_suspect in case.get("must_mention_in_may_suspect", []):
            if must_suspect.lower() not in may_suspect_text.lower():
                failures.append(f"Missing expected cue '{must_suspect}' in may_suspect")
        ok = len(failures) == 0
        all_ok = all_ok and ok
        results.append({"name": case["name"], "passed": ok, "failures": failures})

    # Dynamic recompute test (date change, soft delete, revision restore) on an isolated copy.
    recompute_checks: dict[str, Any] = {}
    dyn = key.get("correspondence_dynamic")
    if dyn:
        with tempfile.TemporaryDirectory() as td:
            tmp_db = CompanionDB("dyn_check", data_dir=Path(td))
            bundle_copy = json.loads(Path(key["_bundle_path"]).read_text(encoding="utf-8"))
            import_lossless_json(tmp_db, bundle_copy, replace_existing=True)
            tmp_emb = EmbeddingManager(tmp_db)
            tmp_rec = RecomputeEngine(tmp_db, tmp_emb)
            tmp_rec.recompute_all()

            pid = dyn["delayed_piece_id"]
            tgt = dyn["target_piece_id"]
            persp = dyn["perspective"]
            # 1) Change received_sort_key earlier -> should now be visible in could_know.
            orig = tmp_db.get_piece(pid, include_tracks=False)
            tmp_db.update_piece_autosave(pid, {"received_sort_key": dyn["earlier_received_sort_key"]})
            tmp_rec.recompute_piece(pid)
            after_date = analyze_perspective(tmp_db, tgt, persp)
            recompute_checks["date_change_reveals_piece"] = pid in {i["piece_id"] for i in after_date["could_know"]}

            # 2) Soft delete -> vanishes from claims and reader_knows.
            tmp_db.soft_delete_piece(pid)
            tmp_rec.clear_piece_derived(pid)
            after_del = analyze_perspective(tmp_db, tgt, persp)
            recompute_checks["delete_removes_from_evidence"] = (
                pid not in {i["piece_id"] for i in after_del["could_know"] + after_del["reader_knows"]}
                and len(tmp_rec.get_claims(pid)) == 0
            )

            # 3) Restore initial revision -> returns cleanly with original date gate.
            revs = tmp_db.list_revisions(pid)
            first_rev = revs[-1]["revision_id"]
            tmp_db.restore_revision(pid, first_rev)
            tmp_rec.recompute_piece(pid)
            after_restore = analyze_perspective(tmp_db, tgt, persp)
            recompute_checks["restore_recomputes_evidence"] = (
                pid in set(after_restore["shielded_piece_ids"])
                and orig is not None
                and tmp_db.get_piece(pid)["received_sort_key"] == orig["received_sort_key"]
            )
            all_ok = all_ok and all(recompute_checks.values())

    return {"passed": all_ok, "cases": results, "dynamic_recompute": recompute_checks}


def _eval_ambiguity(db: CompanionDB, llm: LocalLLMClient, key: dict[str, Any]) -> dict[str, Any]:
    cases_out: list[dict[str, Any]] = []
    all_ok = True
    for case in key.get("ambiguity_cases", []):
        res = check_both_ways(db, llm, case["piece_id"])
        serialized = json.dumps(res)
        has_prob = bool(_PROBABILITY_RE.search(serialized))
        failures: list[str] = []
        if has_prob:
            failures.append("Output contained probability/percentage phrasing.")
        if case.get("expected_classification") and res["classification"] != case["expected_classification"]:
            failures.append(f"Expected {case['expected_classification']}, got {res['classification']}")
        if "expected_leave_alone" in case and res["leave_alone"] != case["expected_leave_alone"]:
            failures.append(f"Expected leave_alone={case['expected_leave_alone']}, got {res['leave_alone']}")
        if case.get("expected_pressure_on") and res["pressure_on"] != case["expected_pressure_on"]:
            failures.append(f"Expected pressure_on={case['expected_pressure_on']}, got {res['pressure_on']}")
        ok = len(failures) == 0
        all_ok = all_ok and ok
        cases_out.append(
            {
                "name": case["name"],
                "piece_id": case["piece_id"],
                "classification": res["classification"],
                "leave_alone": res["leave_alone"],
                "pressure_on": res["pressure_on"],
                "zero_probability_verified": not has_prob,
                "passed": ok,
                "failures": failures,
                "displayed_vs_proven_sample": {
                    "displayed": res["what_document_displays"]["internal_markers_found"],
                    "proven": res["what_is_independently_proven"]["independently_corroborated"],
                },
            }
        )
    return {"passed": all_ok, "cases": cases_out}


def _eval_learning(bundle: dict[str, Any], key: dict[str, Any]) -> dict[str, Any]:
    spec = key.get("learning_case")
    if not spec:
        return {"passed": True, "skipped": True}
    with tempfile.TemporaryDirectory() as td:
        tmp_dir = Path(td)
        db = CompanionDB("learn_eval", data_dir=tmp_dir)
        import_lossless_json(db, bundle, replace_existing=True)

        target_piece = db.get_piece(spec["target_piece_id"], include_tracks=False)
        other_friend_piece = db.get_piece(spec["other_friend_piece_id"], include_tracks=False)
        other_form_piece = db.get_piece(spec["other_form_piece_id"], include_tracks=False)
        candidates = spec["unseen_candidates"]

        before = rank_unseen_candidates(db, target_piece, candidates)
        ev_ids: list[str] = []
        for edit in spec["training_edits"]:
            pid = edit["piece_id"]
            _, prev_rev, new_rev = db.create_checkpoint(pid, body=edit["after_body"], note="eval edit")
            out = record_checkpoint_evidence(db, pid, prev_rev, new_rev)
            ev_ids.extend(e["evidence_id"] for e in out["recorded"])

        after = rank_unseen_candidates(db, target_piece, candidates)
        disabled = rank_unseen_candidates(db, target_piece, candidates, force_disabled=True)
        other_friend = rank_unseen_candidates(db, other_friend_piece, candidates)
        other_form = rank_unseen_candidates(db, other_form_piece, candidates)

        # Restart persistence: open a brand-new CompanionDB pointing at the exact same SQLite file.
        db_restarted = CompanionDB("learn_eval", data_dir=tmp_dir)
        after_restart = rank_unseen_candidates(db_restarted, target_piece, candidates)

        rules_snapshot = [
            {
                "feature_key": r["feature_key"],
                "scope": f"{r['scope_correspondent']}/{r['scope_form']}",
                "confidence": r["confidence"],
                "status": r["status"],
            }
            for r in list_preferences(db)
        ]

        # Reversal: deactivate all recorded evidence and verify ranking returns to baseline.
        for eid in ev_ids:
            deactivate_evidence(db_restarted, eid)
        after_reversal = rank_unseen_candidates(db_restarted, target_piece, candidates)

        before_top = before[0]["id"]
        after_top = after[0]["id"]
        passed = (
            before_top != after_top
            and disabled[0]["id"] == before_top
            and other_friend[0]["id"] == before_top
            and other_form[0]["id"] == before_top
            and after_restart[0]["id"] == after_top
            and after_reversal[0]["id"] == before_top
        )
        return {
            "passed": passed,
            "before_top": before_top,
            "after_top": after_top,
            "before_ranking": [{"id": c["id"], "score": c["final_score"], "delta": c["personalization_delta"]} for c in before],
            "after_ranking": [{"id": c["id"], "score": c["final_score"], "delta": c["personalization_delta"]} for c in after],
            "disabled_top": disabled[0]["id"],
            "other_friend_top": other_friend[0]["id"],
            "other_form_top": other_form[0]["id"],
            "after_restart_top": after_restart[0]["id"],
            "after_reversal_top": after_reversal[0]["id"],
            "evidence_count": len(ev_ids),
            "rules_snapshot": rules_snapshot,
        }


def _eval_surprise(
    db: CompanionDB,
    embeddings: EmbeddingManager,
    recompute: RecomputeEngine,
    llm: LocalLLMClient,
    key: dict[str, Any],
    blind_out_path: Path,
) -> dict[str, Any]:
    cases_out: list[dict[str, Any]] = []
    blind_entries: list[dict[str, Any]] = []
    invalid_total = 0
    struct_hits = 0
    base_hits = 0
    all_ok = True

    for idx, case in enumerate(key.get("surprise_cases", [])):
        src_id = case["source_piece_id"]
        expected_targets = set(case.get("expected_target_ids", []))
        decoy_ids = set(case.get("decoy_target_ids", []))
        expect_abstain = bool(case.get("expect_abstain", False))
        budget = int(case.get("budget", 24))

        base = find_surprise(db, embeddings, recompute, None, src_id, method="similarity_baseline", budget=budget, persist=False)
        struct = find_surprise(db, embeddings, recompute, llm, src_id, method="structural_narrative", budget=budget, persist=False)
        invalid_total += len(base.get("invalid_citations", [])) + len(struct.get("invalid_citations", []))

        b_tgt = None if base["abstained"] else base["target_piece_id"]
        s_tgt = None if struct["abstained"] else struct["target_piece_id"]

        if expect_abstain:
            s_ok = struct["abstained"]
            b_ok = base["abstained"]
        else:
            s_ok = (s_tgt in expected_targets) and (s_tgt not in decoy_ids)
            b_ok = (b_tgt in expected_targets) and (b_tgt not in decoy_ids)
        if s_ok:
            struct_hits += 1
        if b_ok:
            base_hits += 1
        all_ok = all_ok and s_ok

        # Generate blind rating record with human rating fields strictly blank (None / "").
        blind = blind_compare(db, embeddings, recompute, llm, src_id, seed=42 + idx, budget=budget)
        blind_entries.append(
            {
                "case_name": case["name"],
                "source_piece_id": src_id,
                "candidate_budget": budget,
                "blind_options": blind["blind_options"],
            }
        )

        cases_out.append(
            {
                "name": case["name"],
                "source_piece_id": src_id,
                "budget": budget,
                "expected_targets": sorted(expected_targets),
                "decoy_targets": sorted(decoy_ids),
                "expect_abstain": expect_abstain,
                "baseline_target": b_tgt,
                "baseline_abstained": base["abstained"],
                "baseline_ok": b_ok,
                "structural_target": s_tgt,
                "structural_abstained": struct["abstained"],
                "structural_pattern": struct.get("pattern_type"),
                "structural_ok": s_ok,
                "structural_citations": struct.get("citations", []),
                "structural_interpretation": struct.get("interpretation"),
                "structural_proposal": struct.get("proposal"),
                "structural_score_breakdown": struct.get("score_breakdown"),
                "invalid_citations": len(base.get("invalid_citations", [])) + len(struct.get("invalid_citations", [])),
            }
        )

    blind_out_path.parent.mkdir(parents=True, exist_ok=True)
    blind_out_path.write_text(
        json.dumps(
            {
                "instructions": "Rate each blind option honestly on a 1-5 scale for surprise, emotional_truth, and usefulness. Keep blank until human review.",
                "items": blind_entries,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    return {
        "passed": all_ok and invalid_total == 0,
        "structural_hits": struct_hits,
        "baseline_hits": base_hits,
        "total_cases": len(cases_out),
        "invalid_citations_total": invalid_total,
        "blind_ratings_path": str(blind_out_path),
        "cases": cases_out,
    }


def _eval_multilingual(db: CompanionDB, embeddings: EmbeddingManager, key: dict[str, Any]) -> dict[str, Any]:
    pairs = key.get("multilingual_pairs", [])
    results = []
    for pair in pairs:
        a = db.get_piece(pair["piece_a"], include_tracks=True)
        b = db.get_piece(pair["piece_b"], include_tracks=True)
        if not a or not b:
            continue
        sim, prov = embeddings.similarity(a, b)
        results.append(
            {
                "name": pair["name"],
                "similarity": round(sim, 4),
                "provider": prov,
                "note": pair.get("note", ""),
            }
        )
    return {"status": embeddings.status(), "pairs": results}


def run_evaluation(
    data_dir: Path,
    project: str,
    bundle_path: Path,
    answer_key_path: Path,
    report_path: Path,
) -> dict[str, Any]:
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    key = json.loads(answer_key_path.read_text(encoding="utf-8"))
    key["_bundle_path"] = str(bundle_path)

    db = CompanionDB(project_name=project, data_dir=data_dir)
    import_lossless_json(db, bundle, replace_existing=True)
    embeddings = EmbeddingManager(db)
    recompute = RecomputeEngine(db, embeddings)
    recompute.recompute_all()
    llm = LocalLLMClient()

    blind_path = report_path.parent / "blind_surprise_ratings.json"
    summary = {
        "project": project,
        "engines": {"embeddings": embeddings.status(), "llm": llm.probe_status(timeout=0.6)},
        "learning": _eval_learning(bundle, key),
        "correspondence": _eval_correspondence(db, recompute, key),
        "ambiguity": _eval_ambiguity(db, llm, key),
        "surprise": _eval_surprise(db, embeddings, recompute, llm, key, blind_path),
        "multilingual": _eval_multilingual(db, embeddings, key),
    }

    json_out = report_path.with_suffix(".json")
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    # Render concise local Markdown report.
    lines = [
        f"# Acceptance Report ({project})",
        "",
        "## Engine Modes (Honest Labeling)",
        f"- **Embeddings**: `{summary['engines']['embeddings']['provider_name']}` (fallback active: `{summary['engines']['embeddings']['fallback_active']}`)",
        f"- **Generation**: `{ 'local_llm' if summary['engines']['llm']['available'] else 'fallback_deterministic' }` — {summary['engines']['llm']['reason']}",
        "",
        "## Summary Results",
        f"- **Learning**: `{'PASS' if summary['learning'].get('passed') else 'FAIL'}`",
        f"- **Correspondence**: `{'PASS' if summary['correspondence'].get('passed') else 'FAIL'}`",
        f"- **Ambiguity**: `{'PASS' if summary['ambiguity'].get('passed') else 'FAIL'}`",
        f"- **Surprise**: `{'PASS' if summary['surprise'].get('passed') else 'FAIL'}` (structural `{summary['surprise']['structural_hits']}/{summary['surprise']['total_cases']}` vs baseline `{summary['surprise']['baseline_hits']}/{summary['surprise']['total_cases']}`, invalid citations: `{summary['surprise']['invalid_citations_total']}`)",
        "",
    ]

    lrn = summary["learning"]
    if not lrn.get("skipped"):
        lines.extend(
            [
                "## One Learned Ranking Change",
                f"- Before 3 edits: top option = `{lrn['before_top']}` → `{lrn['before_ranking']}`",
                f"- After 3 edits: top option = `{lrn['after_top']}` → `{lrn['after_ranking']}`",
                f"- Controls: disabled=`{lrn['disabled_top']}`, other friend=`{lrn['other_friend_top']}`, other form=`{lrn['other_form_top']}`, restart=`{lrn['after_restart_top']}`, reversal=`{lrn['after_reversal_top']}`",
                "",
            ]
        )

    hit = next((c for c in summary["surprise"]["cases"] if not c["expect_abstain"] and c["structural_ok"]), None)
    if hit:
        lines.extend(
            [
                "## One Cross-Chapter Discovery",
                f"- Case: **{hit['name']}** (`{hit['structural_pattern']}`)",
                f"- Interpretation: {hit['structural_interpretation']}",
                f"- Option: {hit['structural_proposal']}",
                f"- Baseline picked: `{hit['baseline_target']}` (ok: `{hit['baseline_ok']}`) vs Structural picked: `{hit['structural_target']}` (ok: `{hit['structural_ok']}`)",
                f"- Blind rating sheet (human ratings blank): `{blind_path}`",
                "",
            ]
        )

    lines.extend(
        [
            "## Correspondence & Ambiguity Checks",
            f"- Dynamic recompute: `{summary['correspondence']['dynamic_recompute']}`",
            f"- Ambiguity cases: `[{', '.join(c['name'] + ':' + str(c['passed']) for c in summary['ambiguity']['cases'])}]`",
            "",
            "## Multilingual Probe & Honest Limitation",
            f"- {summary['engines']['embeddings']['multilingual_notes']}",
        ]
    )
    for mp in summary["multilingual"]["pairs"]:
        lines.append(f"- `{mp['name']}`: similarity `{mp['similarity']}` ({mp['provider']}) {mp['note']}")

    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run acceptance checks using an external bundle and answer key.")
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--project", type=str, default="demo")
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--answer-key", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()

    resolved = get_data_dir(args.data_dir)
    res = run_evaluation(resolved, args.project, args.bundle, args.answer_key, args.report)
    print(
        json.dumps(
            {
                "learning_passed": res["learning"].get("passed"),
                "correspondence_passed": res["correspondence"].get("passed"),
                "ambiguity_passed": res["ambiguity"].get("passed"),
                "surprise_passed": res["surprise"].get("passed"),
                "structural_hits": res["surprise"]["structural_hits"],
                "baseline_hits": res["surprise"]["baseline_hits"],
                "total_surprise_cases": res["surprise"]["total_cases"],
                "invalid_citations": res["surprise"]["invalid_citations_total"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
