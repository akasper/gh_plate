"""Tests for Q&A-driven feature/product planning (#630 / #628)."""

from __future__ import annotations

import json
import unittest

from pathlib import Path
import tempfile

from plate_core.planning import (
    apply_planning_answer,
    build_feature_plan,
    build_plan_from_session,
    build_product_plan,
    decide_pending_plan,
    estimate_planning_cost,
    get_planning_script,
    list_pending_plans,
    load_planning_session,
    planning_feed_items,
    start_planning_session,
)


class TestFeaturePlanning630(unittest.TestCase):
    def test_script_has_required_fields(self):
        script = get_planning_script("feature")
        self.assertEqual(script["kind"], "feature")
        self.assertGreaterEqual(script["count"], 6)
        ids = [q["id"] for q in script["questions"]]
        self.assertIn("problem", ids)
        self.assertIn("acceptance_criteria", ids)
        self.assertIn("media_plan", ids)

    def test_preview_persist_false_never_charges(self):
        from plate_core.autonomy import load_budget_spend

        root_before = int((load_budget_spend() or {}).get("spent_today") or 0)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            start = start_planning_session(
                "feature",
                base_dir=base,
                persist=False,
                use_live_budget=True,
            )
            self.assertTrue(start.get("ok", True))
            self.assertNotIn("budget_charge", start)
            self.assertTrue(
                any("skipped budget charge" in n for n in (start.get("notes") or []))
            )
            self.assertEqual(
                int((load_budget_spend() or {}).get("spent_today") or 0), root_before
            )

    def test_session_advances_and_builds(self):
        start = start_planning_session(
            "feature", persist=False, use_live_budget=False
        )
        self.assertTrue(start.get("ok", True))
        self.assertIn("cost_estimate_tokens", start)
        session = start["session"]
        self.assertFalse(session["complete"])
        self.assertIsNotNone(start["next_question"])

        answers_seq = [
            "Users cannot plan features without toil",
            "Agent runs Q&A and emits Feature stub",
            "AC1: creates Feature issue; AC2: includes tests section",
            "Unit tests for planning builders",
            "Fragment + wiki",
            "none",
            "risk:low",
            "gif of feed",
            "654",
        ]
        for text in answers_seq:
            out = apply_planning_answer(session, text, persist=False)
            session = out["session"]
        self.assertTrue(session["complete"])
        built = build_plan_from_session(
            session, persist_pending=False, use_live_budget=False
        )
        self.assertTrue(built["ok"])
        self.assertIn("cost_estimate_tokens", built)
        plan = built["plan"]
        self.assertEqual(plan["kind"], "feature")
        self.assertIn("[Feature]", plan["title"])
        self.assertIn("Feature", plan["labels"])
        self.assertTrue(plan["requires_approval"])
        self.assertIn("Acceptance criteria", plan["body"])
        self.assertIn("Media / demo plan", plan["body"])
        self.assertIn("PLATE-PLAN:BEGIN", plan["marker"])
        self.assertIn("ask_user_question", plan["prompt_segment"])

    def test_build_feature_with_design_and_research(self):
        plan = build_feature_plan(
            {
                "problem": "p",
                "desired_behavior": "does X",
                "acceptance_criteria": "works; tested",
                "tests": "unit",
                "design_needs": "both",
            },
            title_hint="Cool feature",
        )
        self.assertEqual(len(plan["linked_stubs"]), 2)
        types = {s["type"] for s in plan["linked_stubs"]}
        self.assertEqual(types, {"Design", "Research"})


class TestProductPlanning628(unittest.TestCase):
    def test_product_session_and_epics(self):
        start = start_planning_session(
            "product", persist=False, use_live_budget=False
        )
        session = start["session"]
        seq = [
            "Ship agentic SDLC",
            "Indie hackers; platform teams",
            "Autonomy; Feed; Safety",
            "No full PM UI",
            "Budget overruns",
            "Safety; Feed; PM loop",
            "SPEC Goals + roadmap",
        ]
        for text in seq:
            out = apply_planning_answer(session, text, persist=False)
            session = out["session"]
        self.assertTrue(session["complete"])
        plan = build_product_plan(session["answers"])
        self.assertEqual(plan["kind"], "product")
        self.assertGreaterEqual(len(plan["proposed_epics"]), 3)
        self.assertEqual(plan["proposed_epics"][0]["type"], "Epic")
        self.assertEqual(len(plan["proposed_epics"][0]["children"]), 3)
        self.assertTrue(plan["requires_approval"])


class TestPlanningDurableTUI(unittest.TestCase):
    def test_durable_session_and_tui_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "sessions"
            start = start_planning_session("feature", base_dir=sdir, persist=True, use_live_budget=False)
            self.assertIn("session_id", start)
            self.assertIn("ask_user_question", start)
            self.assertTrue(start["ask_user_question"]["allow_free_text"])
            sid = start["session_id"]
            loaded = load_planning_session(sid, base_dir=sdir)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["id"], sid)
            out = apply_planning_answer(
                start["session"], "problem text", base_dir=sdir, persist=True
            )
            self.assertIn("ask_user_question", out)
            loaded2 = load_planning_session(sid, base_dir=sdir)
            self.assertIn("problem", loaded2["answers"])

    def test_pending_plan_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            start = start_planning_session("feature", base_dir=root / "sessions", persist=True, use_live_budget=False)
            session = start["session"]
            answers_seq = [
                "Users cannot plan features without toil",
                "Agent runs Q&A and emits Feature stub",
                "AC1: creates Feature issue; AC2: includes tests section",
                "Unit tests for planning builders",
                "Fragment + wiki",
                "none",
                "risk:low",
                "gif of feed",
                "654",
            ]
            for text in answers_seq:
                out = apply_planning_answer(session, text, base_dir=root / "sessions", persist=True)
                session = out["session"]
            built = build_plan_from_session(session, planning_root=root, persist_pending=True, use_live_budget=False)
            self.assertTrue(built["ok"])
            self.assertIn("ask_user_question", built)
            self.assertTrue((root / "pending").is_dir())
            pending = list_pending_plans(base_dir=root / "pending")
            self.assertGreaterEqual(len(pending), 1)
            self.assertTrue(pending[0].get("ask_user_question"))

    def test_decide_and_feed_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdir = root / "sessions"
            pdir = root / "pending"
            start = start_planning_session("feature", base_dir=sdir, persist=True, use_live_budget=False)
            session = start["session"]
            answers_seq = [
                "problem",
                "behavior",
                "ac1; ac2",
                "unit tests",
                "docs",
                "none",
                "risk:medium",
                "none",
                "none",
            ]
            for text in answers_seq:
                out = apply_planning_answer(session, text, base_dir=sdir, persist=True)
                session = out["session"]
            # incomplete session remains for feed
            start2 = start_planning_session("product", base_dir=sdir, persist=True, use_live_budget=False)
            self.assertFalse(start2["session"]["complete"])

            built = build_plan_from_session(session, planning_root=root, persist_pending=True, use_live_budget=False)
            self.assertTrue(built["ok"])
            pid = built["plan"]["id"]
            feed = planning_feed_items(pending_dir=pdir, sessions_dir=sdir, limit=10)
            types = {f.get("item_type") for f in feed}
            self.assertIn("planning_approval", types)
            self.assertIn("planning_session", types)
            appr = next(f for f in feed if f.get("item_type") == "planning_approval")
            self.assertTrue(appr["ask_user_question"]["options"])

            dec = decide_pending_plan(
                pid, "approve", decided_by="test", base_dir=pdir, archive=True
            )
            self.assertTrue(dec["ok"])
            self.assertEqual(dec["status"], "approved")
            self.assertTrue(dec["next_steps"])
            # no longer pending
            self.assertEqual(list_pending_plans(base_dir=pdir), [])
            again = decide_pending_plan(pid, "approve", base_dir=pdir)
            # archived under decided — get finds it but not pending_approval
            self.assertFalse(again.get("ok"))

    def test_revise_stays_actionable_and_resubmit(self):
        from plate_core.planning import (
            decide_pending_plan,
            list_actionable_plans,
            planning_feed_items,
            resubmit_pending_plan,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdir = root / "sessions"
            pdir = root / "pending"
            start = start_planning_session("feature", base_dir=sdir, persist=True, use_live_budget=False)
            session = start["session"]
            for text in [
                "problem",
                "behavior",
                "ac1",
                "tests",
                "docs",
                "none",
                "risk:low",
                "none",
                "none",
            ]:
                out = apply_planning_answer(session, text, base_dir=sdir, persist=True)
                session = out["session"]
            built = build_plan_from_session(session, planning_root=root, persist_pending=True, use_live_budget=False)
            pid = built["plan"]["id"]
            rev = decide_pending_plan(pid, "revise", decided_by="test", base_dir=pdir)
            self.assertTrue(rev["ok"])
            self.assertEqual(rev["status"], "revise_requested")
            # still in pending dir and feed
            actionable = list_actionable_plans(base_dir=pdir)
            self.assertTrue(any(p.get("id") == pid for p in actionable))
            feed = planning_feed_items(pending_dir=pdir, sessions_dir=sdir, limit=10)
            appr = next(f for f in feed if f.get("id") == pid)
            self.assertEqual(appr["status"], "revise_requested")
            self.assertTrue(any(o["id"] == "resubmit" for o in appr["ask_user_question"]["options"]))
            # cannot approve until resubmit
            blocked = decide_pending_plan(pid, "approve", base_dir=pdir)
            self.assertFalse(blocked["ok"])
            res = resubmit_pending_plan(
                pid, title="Revised title", note="fixed ACs", base_dir=pdir
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "pending_approval")
            self.assertGreaterEqual(res["version"], 2)
            ok = decide_pending_plan(pid, "approve", base_dir=pdir, archive=True)
            self.assertTrue(ok["ok"])
            self.assertEqual(ok["status"], "approved")



class TestPlanningStateMachine1392(unittest.TestCase):
    def test_alias_normalized_on_write_and_load(self):
        from plate_core.planning import (
            get_pending_plan,
            save_pending_plan,
        )

        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "pending"
            saved = save_pending_plan(
                {"id": "alias-plan", "kind": "feature", "title": "t", "status": "pending"},
                base_dir=pdir,
            )
            self.assertEqual(saved["status"], "pending_approval")
            raw = (pdir / "alias-plan.json").read_text(encoding="utf-8")
            self.assertIn('"pending_approval"', raw)
            self.assertNotIn('"pending"', raw)
            (pdir / "legacy.json").write_text(
                '{"id": "legacy", "kind": "feature", "title": "t", "status": "revised"}',
                encoding="utf-8",
            )
            loaded = get_pending_plan("legacy", base_dir=pdir)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded["status"], "revise_requested")
            self.assertIn(
                '"revise_requested"',
                (pdir / "legacy.json").read_text(encoding="utf-8"),
            )

    def test_crash_duplicate_reconcile_decided_wins(self):
        from plate_core.planning import list_actionable_plans

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdir = root / "pending"
            ddir = root / "decided"
            pdir.mkdir(parents=True)
            ddir.mkdir(parents=True)
            pid = "crash-plan"
            pdir.joinpath(f"{pid}.json").write_text(
                json.dumps(
                    {
                        "id": pid,
                        "kind": "feature",
                        "title": "stale pending",
                        "status": "pending_approval",
                        "updated_at": "2020-01-01T00:00:00+00:00",
                    }
                ),
                encoding="utf-8",
            )
            ddir.joinpath(f"{pid}.json").write_text(
                json.dumps(
                    {
                        "id": pid,
                        "kind": "feature",
                        "title": "approved copy",
                        "status": "approved",
                        "updated_at": "2021-01-01T00:00:00+00:00",
                    }
                ),
                encoding="utf-8",
            )
            actionable = list_actionable_plans(base_dir=pdir)
            self.assertEqual(actionable, [])
            self.assertFalse((pdir / f"{pid}.json").is_file())
            from plate_core.planning import get_pending_plan

            loaded = get_pending_plan(pid, base_dir=pdir)
            assert loaded is not None
            self.assertEqual(loaded["status"], "approved")

    def test_plan_1_does_not_match_plan_10(self):
        from plate_core.planning import decide_pending_plan, get_pending_plan

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdir = root / "pending"
            ddir = root / "decided"
            pdir.mkdir(parents=True)
            ddir.mkdir(parents=True)
            pdir.joinpath("plan-1.json").write_text(
                json.dumps(
                    {
                        "id": "plan-1",
                        "kind": "feature",
                        "title": "one",
                        "status": "pending_approval",
                    }
                ),
                encoding="utf-8",
            )
            ddir.joinpath("plan-10.json").write_text(
                json.dumps(
                    {
                        "id": "plan-10",
                        "kind": "feature",
                        "title": "ten",
                        "status": "approved",
                    }
                ),
                encoding="utf-8",
            )
            loaded = get_pending_plan("plan-1", base_dir=pdir)
            assert loaded is not None
            self.assertEqual(loaded["id"], "plan-1")
            self.assertEqual(loaded["status"], "pending_approval")
            dec = decide_pending_plan("plan-1", "approve", base_dir=pdir, archive=True)
            self.assertTrue(dec["ok"])
            self.assertTrue((ddir / "plan-1.json").is_file())
            still_ten = get_pending_plan("plan-10", base_dir=pdir)
            assert still_ten is not None
            self.assertEqual(still_ten["id"], "plan-10")

    def test_ambiguous_prefix_is_error(self):
        from plate_core.planning import (
            PlanPathResolutionError,
            decide_pending_plan,
            get_pending_plan,
        )

        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "pending"
            pdir.mkdir(parents=True)
            for name in ("plan-foo-a.json", "plan-foo-b.json"):
                pdir.joinpath(name).write_text(
                    json.dumps(
                        {
                            "id": name.replace(".json", ""),
                            "kind": "feature",
                            "title": name,
                            "status": "pending_approval",
                        }
                    ),
                    encoding="utf-8",
                )
            with self.assertRaises(PlanPathResolutionError):
                get_pending_plan("plan-foo", base_dir=pdir)
            out = decide_pending_plan("plan-foo", "approve", base_dir=pdir)
            self.assertFalse(out.get("ok"))
            self.assertIn("ambiguous", out.get("error", ""))

    def test_cross_root_prefix_ambiguity(self):
        from plate_core.planning import (
            PlanPathResolutionError,
            get_pending_plan,
            record_pending_plan_materialization,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdir = root / "pending"
            ddir = root / "decided"
            pdir.mkdir(parents=True)
            ddir.mkdir(parents=True)
            pdir.joinpath("plan-foo-a.json").write_text(
                json.dumps(
                    {
                        "id": "plan-foo-a",
                        "kind": "feature",
                        "title": "a",
                        "status": "pending_approval",
                    }
                ),
                encoding="utf-8",
            )
            ddir.joinpath("plan-foo-b.json").write_text(
                json.dumps(
                    {
                        "id": "plan-foo-b",
                        "kind": "feature",
                        "title": "b",
                        "status": "approved",
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(PlanPathResolutionError):
                get_pending_plan("plan-foo", base_dir=pdir)
            mat = record_pending_plan_materialization("plan-foo", base_dir=pdir)
            self.assertFalse(mat.get("ok"))
            self.assertIn("ambiguous", mat.get("error", ""))

    def test_exact_pending_not_shadowed_by_decided_prefix(self):
        from plate_core.planning import decide_pending_plan, get_pending_plan

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdir = root / "pending"
            ddir = root / "decided"
            pdir.mkdir(parents=True)
            ddir.mkdir(parents=True)
            pdir.joinpath("plan-1.json").write_text(
                json.dumps(
                    {
                        "id": "plan-1",
                        "kind": "feature",
                        "title": "one",
                        "status": "pending_approval",
                    }
                ),
                encoding="utf-8",
            )
            ddir.joinpath("plan-1-old.json").write_text(
                json.dumps(
                    {
                        "id": "plan-1-old",
                        "kind": "feature",
                        "title": "old",
                        "status": "rejected",
                    }
                ),
                encoding="utf-8",
            )
            loaded = get_pending_plan("plan-1", base_dir=pdir)
            assert loaded is not None
            self.assertEqual(loaded["id"], "plan-1")
            dec = decide_pending_plan("plan-1", "approve", base_dir=pdir, archive=True)
            self.assertTrue(dec["ok"])

    def test_short_hex_prefix_resolves(self):
        from plate_core.planning import get_pending_plan, save_pending_plan

        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "pending"
            full_id = "plan-feature-ab12c3d4e5"
            prefix = "plan-feature-ab12"
            save_pending_plan(
                {"id": full_id, "kind": "feature", "title": "short id"},
                base_dir=pdir,
            )
            loaded = get_pending_plan(prefix, base_dir=pdir)
            assert loaded is not None
            self.assertEqual(loaded["id"], full_id)

    def test_get_plan_history_ambiguous_returns_empty(self):
        from plate_core.planning import get_plan_history

        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "pending"
            pdir.mkdir(parents=True)
            for name in ("plan-foo-a.json", "plan-foo-b.json"):
                pdir.joinpath(name).write_text(
                    json.dumps({"id": name[:-5], "kind": "feature", "status": "pending_approval"}),
                    encoding="utf-8",
                )
            self.assertEqual(get_plan_history("plan-foo", base_dir=pdir), [])

    def test_prefix_and_full_id_concurrent_decide(self):
        import threading

        from plate_core.planning import decide_pending_plan, save_pending_plan

        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "pending"
            full_id = "plan-race-abc123def0"
            prefix = "plan-race-abc"
            save_pending_plan(
                {"id": full_id, "kind": "feature", "title": "race"},
                base_dir=pdir,
            )
            barrier = threading.Barrier(2)
            results: list[dict] = []

            def worker(plan_key: str) -> None:
                barrier.wait()
                results.append(
                    decide_pending_plan(
                        plan_key, "approve", decided_by="test", base_dir=pdir, archive=True
                    )
                )

            threads = [
                threading.Thread(target=worker, args=(prefix,)),
                threading.Thread(target=worker, args=(full_id,)),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(len(results), 2)
            self.assertEqual(sum(1 for r in results if r.get("ok")), 1)

    def test_newer_pending_beats_stale_decided(self):
        from plate_core.planning import get_pending_plan

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdir = root / "pending"
            ddir = root / "decided"
            pdir.mkdir(parents=True)
            ddir.mkdir(parents=True)
            pid = "resubmit-plan"
            pdir.joinpath(f"{pid}.json").write_text(
                json.dumps(
                    {
                        "id": pid,
                        "kind": "feature",
                        "title": "fresh pending",
                        "status": "pending_approval",
                        "updated_at": "2022-01-01T00:00:00+00:00",
                    }
                ),
                encoding="utf-8",
            )
            ddir.joinpath(f"{pid}.json").write_text(
                json.dumps(
                    {
                        "id": pid,
                        "kind": "feature",
                        "title": "old approved",
                        "status": "approved",
                        "updated_at": "2021-01-01T00:00:00+00:00",
                    }
                ),
                encoding="utf-8",
            )
            loaded = get_pending_plan(pid, base_dir=pdir)
            assert loaded is not None
            self.assertEqual(loaded["status"], "pending_approval")
            self.assertTrue((pdir / f"{pid}.json").is_file())
            self.assertFalse((ddir / f"{pid}.json").is_file())

    def test_concurrent_approve_only_one_wins(self):
        import threading

        from plate_core.planning import (
            apply_planning_answer,
            build_plan_from_session,
            decide_pending_plan,
            start_planning_session,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdir = root / "sessions"
            pdir = root / "pending"
            start = start_planning_session(
                "feature", base_dir=sdir, persist=True, use_live_budget=False
            )
            session = start["session"]
            for text in [
                "problem",
                "behavior",
                "ac1",
                "tests",
                "docs",
                "none",
                "risk:low",
                "none",
                "none",
            ]:
                out = apply_planning_answer(session, text, base_dir=sdir, persist=True)
                session = out["session"]
            built = build_plan_from_session(
                session, planning_root=root, persist_pending=True, use_live_budget=False
            )
            pid = built["plan"]["id"]
            barrier = threading.Barrier(2)
            results: list[dict] = []

            def worker() -> None:
                barrier.wait()
                results.append(
                    decide_pending_plan(
                        pid, "approve", decided_by="test", base_dir=pdir, archive=True
                    )
                )

            threads = [threading.Thread(target=worker) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(len(results), 2)
            self.assertEqual(sum(1 for r in results if r.get("ok")), 1)

    def test_approved_vs_materialized(self):
        from plate_core.planning import (
            build_plan_from_session,
            list_actionable_plans,
            record_pending_plan_materialization,
            start_planning_session,
            apply_planning_answer,
            decide_pending_plan,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdir = root / "sessions"
            pdir = root / "pending"
            start = start_planning_session("feature", base_dir=sdir, persist=True, use_live_budget=False)
            session = start["session"]
            for text in [
                "problem",
                "behavior",
                "ac1",
                "tests",
                "docs",
                "none",
                "risk:low",
                "none",
                "none",
            ]:
                out = apply_planning_answer(session, text, base_dir=sdir, persist=True)
                session = out["session"]
            built = build_plan_from_session(
                session, planning_root=root, persist_pending=True, use_live_budget=False
            )
            pid = built["plan"]["id"]
            dec = decide_pending_plan(pid, "approve", base_dir=pdir, archive=True)
            self.assertTrue(dec["ok"])
            self.assertEqual(dec["status"], "approved")
            self.assertFalse(dec["plan"].get("materialized"))
            self.assertEqual(list_actionable_plans(base_dir=pdir), [])
            mat = record_pending_plan_materialization(
                pid, base_dir=pdir, issue_refs=["#1", "#2"]
            )
            self.assertTrue(mat["ok"])
            self.assertEqual(mat["status"], "materialized")
            self.assertTrue(mat["plan"].get("materialized"))

    def test_illegal_transitions(self):
        from plate_core.planning import (
            build_plan_from_session,
            decide_pending_plan,
            record_pending_plan_materialization,
            resubmit_pending_plan,
            start_planning_session,
            apply_planning_answer,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdir = root / "sessions"
            pdir = root / "pending"
            start = start_planning_session("feature", base_dir=sdir, persist=True, use_live_budget=False)
            session = start["session"]
            for text in [
                "problem",
                "behavior",
                "ac1",
                "tests",
                "docs",
                "none",
                "risk:low",
                "none",
                "none",
            ]:
                out = apply_planning_answer(session, text, base_dir=sdir, persist=True)
                session = out["session"]
            built = build_plan_from_session(
                session, planning_root=root, persist_pending=True, use_live_budget=False
            )
            pid = built["plan"]["id"]
            rev = decide_pending_plan(pid, "revise", base_dir=pdir)
            self.assertTrue(rev["ok"])
            blocked = decide_pending_plan(pid, "approve", base_dir=pdir)
            self.assertFalse(blocked["ok"])
            again = decide_pending_plan(pid, "approve", base_dir=pdir)
            self.assertFalse(again["ok"])
            resubmit_pending_plan(pid, title="ok", base_dir=pdir)
            ok = decide_pending_plan(pid, "approve", base_dir=pdir, archive=True)
            self.assertTrue(ok["ok"])
            self.assertFalse(decide_pending_plan(pid, "revise", base_dir=pdir).get("ok"))
            self.assertFalse(resubmit_pending_plan(pid, base_dir=pdir).get("ok"))
            self.assertFalse(
                record_pending_plan_materialization("not-there", base_dir=pdir).get("ok")
            )


class TestPlanningBudget634(unittest.TestCase):
    def test_budget_gate(self):
        est = estimate_planning_cost(kind="feature", phase="start")
        self.assertTrue(est["ok"])
        self.assertGreater(est["estimated_tokens"], 0)
        blocked = start_planning_session(
            "feature",
            persist=False,
            budget_remaining=10,
            use_live_budget=False,
        )
        self.assertFalse(blocked.get("ok"))
        self.assertTrue(blocked.get("blocked"))
        ok = start_planning_session(
            "feature",
            persist=False,
            budget_remaining=est["estimated_tokens"] + 1000,
            use_live_budget=False,
        )
        self.assertTrue(ok.get("ok", True))
        session = {
            "kind": "feature",
            "complete": True,
            "answers": {"problem": "p", "desired_behavior": "x"},
            "id": "plan-x",
        }
        b_block = build_plan_from_session(
            session,
            persist_pending=False,
            budget_remaining=10,
            use_live_budget=False,
        )
        self.assertFalse(b_block.get("ok"))
        self.assertTrue(b_block.get("blocked"))
        self.assertNotIn("budget_charge", ok)
        self.assertNotIn("budget_charge", b_block)

    def test_budget_blocks_on_durable_would_pause_risk_off(self):
        """#873: block when est fits remaining but next cycle would pause."""
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from plate_core.autonomy import save_budget_spend

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            bdir = base / "budget"
            today = (
                __import__("datetime")
                .datetime.now(__import__("datetime").timezone.utc)
                .date()
                .isoformat()
            )
            # remaining=5000, per_cycle=10000 → would_pause; start est=4000 < 5000
            save_budget_spend(
                {
                    "date": today,
                    "spent_today": 45000,
                    "spent_this_cycle": 0,
                    "spent_usd_today": 0.0,
                },
                base_dir=bdir,
            )

            class _Cfg:
                autonomy = {
                    "enabled": False,
                    "risk_tolerance": "off",
                    "token_budget": {
                        "daily": 50000,
                        "per_cycle": 10000,
                        "action": "pause",
                    },
                }

            with patch("plate_core.autonomy.load_plate_config", return_value=_Cfg()):
                out = start_planning_session(
                    "feature",
                    base_dir=base,
                    persist=False,
                    use_live_budget=True,
                )

        self.assertFalse(out.get("ok"), out)
        self.assertTrue(out.get("blocked"))
        self.assertIn("budget", out.get("error") or "")
        self.assertTrue(out.get("would_pause_next_cycle"))
        self.assertEqual(out.get("budget_remaining"), 5000)



if __name__ == "__main__":
    unittest.main()
