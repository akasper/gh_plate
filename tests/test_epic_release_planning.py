"""Tests for epic/release Q&A planning (#640 / #629)."""

from __future__ import annotations

import unittest

import tempfile
from pathlib import Path

from plate_core.epic_release_planning import (
    apply_er_answer,
    build_epic_plan,
    build_er_plan_from_session,
    build_release_plan,
    decide_er_plan,
    er_planning_feed_items,
    get_er_script,
    load_er_session,
    estimate_er_planning_cost,
    start_er_session,
)
from plate_core.planning import list_pending_plans


class TestEpicPlanning640(unittest.TestCase):
    def test_script(self):
        s = get_er_script("epic")
        self.assertEqual(s["kind"], "epic")
        self.assertGreaterEqual(s["count"], 6)

    def test_auto_children_and_high_risk(self):
        plan = build_epic_plan(
            {
                "intent": "Ship safety gates",
                "problem": "Autonomy is unsafe without gates",
                "success": "Shadow + checkpoint live",
                "scope_in": "shadow; checkpoint",
                "children": "auto",
                "risk": "high",
            }
        )
        self.assertEqual(plan["kind"], "epic")
        self.assertIn("[Epic]", plan["title"])
        self.assertGreaterEqual(len(plan["children"]), 4)  # R+D+2 features at high
        self.assertTrue(plan["requires_approval"])
        self.assertIn("PLATE-EPIC-RELEASE-PLAN", plan["marker"])

    def test_session_walk(self):
        start = start_er_session("epic", persist=False, use_live_budget=False)
        session = start["session"]
        answers = [
            "Feed UX",
            "Users lack a plan",
            "Epics exist with children",
            "Q&A; stubs",
            "Browser UI",
            "auto",
            "medium",
            "Minor",
        ]
        for a in answers:
            out = apply_er_answer(session, a, persist=False)
            session = out["session"]
        self.assertTrue(session["complete"])
        built = build_er_plan_from_session(session, persist_pending=False, use_live_budget=False)
        self.assertTrue(built["ok"])
        self.assertEqual(built["plan"]["kind"], "epic")


class TestReleasePlanning629(unittest.TestCase):
    def test_release_plan(self):
        plan = build_release_plan(
            {
                "version_intent": "v1.0 safety + feed",
                "semver_hint": "minor",
                "scope_items": "645; 648; 631",
                "success_signals": "CI green; checklist E2E",
                "risks": "PyPI human Task",
                "marketing": "Autonomous PLATE 1.0",
                "media_plan": "demo gif",
                "cost_estimate": "50k tokens",
            }
        )
        self.assertEqual(plan["kind"], "release")
        self.assertEqual(plan["semver_hint"], "minor")
        self.assertEqual(plan["scope_items"], ["645", "648", "631"])
        self.assertIn("Ceremony checklist", plan["body"])
        self.assertTrue(plan["requires_approval"])
        self.assertIn("demo gif", plan["notes_skeleton"]["media_plan"])

    def test_release_session(self):
        start = start_er_session("release", persist=False, use_live_budget=False)
        session = start["session"]
        for a in [
            "Ship 1.0 slice",
            "patch",
            "677; 678",
            "green CI",
            "none",
            "none",
            "none",
            "10k",
        ]:
            out = apply_er_answer(session, a, persist=False)
            session = out["session"]
        self.assertTrue(session["complete"])
        built = build_er_plan_from_session(session, persist_pending=False, use_live_budget=False)
        self.assertTrue(built["ok"])
        self.assertEqual(built["plan"]["kind"], "release")


class TestERDurableTUI(unittest.TestCase):
    def test_er_durable_and_tui(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "er_sessions"
            start = start_er_session("epic", base_dir=sdir, persist=True, use_live_budget=False)
            self.assertIn("session_id", start)
            self.assertIn("ask_user_question", start)
            self.assertTrue(start["ask_user_question"]["allow_free_text"])
            sid = start["session_id"]
            self.assertIsNotNone(load_er_session(sid, base_dir=sdir))
            out = apply_er_answer(start["session"], "Ship feed", base_dir=sdir, persist=True)
            self.assertIn("ask_user_question", out)
            loaded = load_er_session(sid, base_dir=sdir)
            self.assertIn("intent", loaded["answers"])

    def test_er_pending_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            start = start_er_session("release", base_dir=root / "er_sessions", persist=True, use_live_budget=False)
            session = start["session"]
            # walk remaining questions with dummy answers
            while not session.get("complete"):
                out = apply_er_answer(session, "x", base_dir=root / "er_sessions", persist=True)
                session = out["session"]
            built = build_er_plan_from_session(session, planning_root=root, persist_pending=True, use_live_budget=False)
            self.assertTrue(built["ok"])
            self.assertIn("ask_user_question", built)
            pending = list_pending_plans(base_dir=root / "pending")
            self.assertGreaterEqual(len(pending), 1)

    def test_er_decide_and_feed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdir = root / "er_sessions"
            pdir = root / "pending"
            # incomplete session for feed
            start_er_session("epic", base_dir=sdir, persist=True, use_live_budget=False)
            start = start_er_session("release", base_dir=sdir, persist=True, use_live_budget=False)
            session = start["session"]
            while not session.get("complete"):
                out = apply_er_answer(session, "x", base_dir=sdir, persist=True)
                session = out["session"]
            built = build_er_plan_from_session(session, planning_root=root, persist_pending=True, use_live_budget=False)
            self.assertTrue(built["ok"])
            pid = built["plan"]["id"]
            feed = er_planning_feed_items(pending_dir=pdir, sessions_dir=sdir, limit=10)
            types = {f.get("item_type") for f in feed}
            self.assertIn("er_planning_approval", types)
            self.assertIn("er_planning_session", types)
            dec = decide_er_plan(pid, "approve", decided_by="test", base_dir=pdir)
            self.assertTrue(dec["ok"])
            self.assertEqual(dec["status"], "approved")
            self.assertTrue(any("Next Release" in s or "notes" in s for s in dec["next_steps"]))
            self.assertEqual(
                [p for p in list_pending_plans(base_dir=pdir) if p.get("kind") == "release"],
                [],
            )

    def test_er_revise_resubmit_actionable(self):
        from plate_core.epic_release_planning import resubmit_er_plan

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdir = root / "er_sessions"
            pdir = root / "pending"
            start = start_er_session("epic", base_dir=sdir, persist=True, use_live_budget=False)
            session = start["session"]
            while not session.get("complete"):
                out = apply_er_answer(session, "x", base_dir=sdir, persist=True)
                session = out["session"]
            built = build_er_plan_from_session(session, planning_root=root, persist_pending=True, use_live_budget=False)
            pid = built["plan"]["id"]
            rev = decide_er_plan(pid, "revise", decided_by="test", base_dir=pdir)
            self.assertTrue(rev["ok"])
            self.assertEqual(rev["status"], "revise_requested")
            feed = er_planning_feed_items(pending_dir=pdir, sessions_dir=sdir, limit=10)
            appr = next(f for f in feed if f.get("id") == pid)
            self.assertEqual(appr["status"], "revise_requested")
            self.assertTrue(
                any(o["id"] == "resubmit" for o in appr["ask_user_question"]["options"])
            )
            blocked = decide_er_plan(pid, "approve", base_dir=pdir)
            self.assertFalse(blocked["ok"])
            res = resubmit_er_plan(pid, title="Epic v2", note="scope fix", base_dir=pdir)
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "pending_approval")
            ok = decide_er_plan(pid, "approve", base_dir=pdir)
            self.assertTrue(ok["ok"])
            self.assertEqual(ok["status"], "approved")



class TestERPlanningStateMachine1392(unittest.TestCase):
    def test_er_decide_uses_shared_machine(self):
        from plate_core.planning import (
            list_actionable_plans,
            record_pending_plan_materialization,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdir = root / "er_sessions"
            pdir = root / "pending"
            start = start_er_session("epic", base_dir=sdir, persist=True, use_live_budget=False)
            session = start["session"]
            while not session.get("complete"):
                out = apply_er_answer(session, "answer", base_dir=sdir, persist=True)
                session = out["session"]
            built = build_er_plan_from_session(
                session, planning_root=root, persist_pending=True, use_live_budget=False
            )
            pid = built["plan"]["id"]
            rev = decide_er_plan(pid, "revise", base_dir=pdir)
            self.assertTrue(rev["ok"])
            self.assertEqual(rev["status"], "revise_requested")
            self.assertFalse(decide_er_plan(pid, "approve", base_dir=pdir).get("ok"))
            ok = decide_er_plan(pid, "approve", base_dir=pdir)
            self.assertFalse(ok.get("ok"))
            from plate_core.epic_release_planning import resubmit_er_plan

            resubmit_er_plan(pid, note="fixed", base_dir=pdir)
            appr = decide_er_plan(pid, "approve", base_dir=pdir, archive=True)
            self.assertTrue(appr["ok"])
            self.assertEqual(appr["status"], "approved")
            self.assertEqual(list_actionable_plans(base_dir=pdir), [])
            mat = record_pending_plan_materialization(pid, base_dir=pdir)
            self.assertTrue(mat["ok"])
            self.assertEqual(mat["status"], "materialized")


class TestERBudget634(unittest.TestCase):
    def test_budget_gate(self):
        est = estimate_er_planning_cost(kind="epic", phase="start")
        self.assertTrue(est["ok"])
        self.assertGreater(est["estimated_tokens"], 0)
        blocked = start_er_session(
            "epic", persist=False, budget_remaining=10, use_live_budget=False
        )
        self.assertFalse(blocked.get("ok"))
        self.assertTrue(blocked.get("blocked"))
        ok = start_er_session(
            "epic",
            persist=False,
            budget_remaining=est["estimated_tokens"] + 1000,
            use_live_budget=False,
        )
        self.assertTrue(ok.get("ok", True))
        session = {
            "kind": "epic",
            "complete": True,
            "answers": {"intent": "Ship safety", "scope": "budgets"},
            "id": "er-x",
        }
        b_block = build_er_plan_from_session(
            session, persist_pending=False, budget_remaining=10, use_live_budget=False
        )
        self.assertFalse(b_block.get("ok"))
        self.assertTrue(b_block.get("blocked"))
        self.assertNotIn("budget_charge", ok)
        self.assertNotIn("budget_charge", b_block)

    def test_budget_blocks_on_durable_would_pause_risk_off(self):
        """#873: ER start blocks on would_pause even when est < remaining."""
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
            # remaining=5000, per_cycle=10000 → would_pause; epic start est=4500 < 5000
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
                out = start_er_session(
                    "epic",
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
