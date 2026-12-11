"""Tests for stub issue authoring + refinement lifecycle (#637)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from plate_core.state_store import IllegalTransition, locked_json
from plate_core.stubs import (
    STUB_DRAFT_MACHINE,
    STUB_DRAFT_STATUS_DOC,
    _empty_store,
    _store_path,
    author_stub,
    create_stub_issue,
    detect_issue_type,
    estimate_stub_cost,
    list_stubs,
    refine_stub,
    stub_draft_reachable_states,
    stub_draft_transition,
    stubs_feed_items,
)


class TestDetectType(unittest.TestCase):
    def test_keywords(self):
        self.assertEqual(detect_issue_type("fix the broken login bug"), "Bug")
        self.assertEqual(detect_issue_type("research competitor pricing"), "Research")
        self.assertEqual(detect_issue_type("should we adopt X?"), "Question")
        self.assertEqual(detect_issue_type("add marketplace packaging support"), "Feature")
        self.assertEqual(detect_issue_type("roadmap epic for autonomy"), "Epic")
        self.assertEqual(detect_issue_type("anything", hint="Task"), "Task")
        self.assertEqual(detect_issue_type("Improve CI reliability"), "Hardening")
        self.assertEqual(detect_issue_type("Make CI reliable"), "Hardening")


class TestAuthorRefine(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_author_labels_and_body(self):
        r = author_stub(
            "Add feed ranking for cost signals",
            issue_type="Feature",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertTrue(r["ok"])
        self.assertIn("cost_estimate_tokens", r)
        d = r["draft"]
        self.assertEqual(d["issue_type"], "Feature")
        self.assertIn("status:stub", d["labels"])
        self.assertIn("need:refinement", d["labels"])
        self.assertIn("Feature", d["labels"])
        self.assertIn("Acceptance criteria", d["body"])
        self.assertTrue(list_stubs(base_dir=self.base))

    def test_budget_blocks_on_durable_would_pause_risk_off(self):
        """#877: author_stub blocks on would_pause even when est < remaining."""
        from unittest.mock import patch

        from plate_core.autonomy import save_budget_spend

        bdir = self.base / "budget"
        today = (
            __import__("datetime")
            .datetime.now(__import__("datetime").timezone.utc)
            .date()
            .isoformat()
        )
        # remaining=5000, per_cycle=10000 → would_pause; stub dry est=2000 < 5000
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
            out = author_stub(
                "Add feed ranking for cost signals",
                issue_type="Feature",
                base_dir=self.base,
                persist=False,
                use_live_budget=True,
            )

        self.assertFalse(out.get("ok"), out)
        self.assertTrue(out.get("blocked"))
        self.assertIn("budget", out.get("error") or "")
        self.assertTrue(out.get("would_pause_next_cycle"))
        self.assertEqual(out.get("budget_remaining"), 5000)

    def test_refine_and_ready(self):
        r = author_stub(
            "Investigate MCP latency",
            issue_type="Research",
            base_dir=self.base,
            use_live_budget=False,
        )
        did = r["draft"]["id"]
        ref = refine_stub(
            did,
            add_acceptance=["Document method", "Cite sources"],
            answers={"scope": "plate-core only"},
            base_dir=self.base,
        )
        self.assertTrue(ref["ok"])
        self.assertEqual(ref["draft"]["status"], "refining")
        self.assertIn("Document method", ref["draft"]["acceptance_criteria"])
        ready = refine_stub(did, mark_ready=True, base_dir=self.base)
        self.assertEqual(ready["draft"]["status"], "ready")
        self.assertIn("status:ready-to-work", ready["draft"]["labels"])
        self.assertNotIn("status:stub", ready["draft"]["labels"])

    def test_create_dry_run(self):
        r = author_stub(
            "broken CI on labels",
            issue_type="Bug",
            base_dir=self.base,
            use_live_budget=False,
        )
        c = create_stub_issue(
            r["draft"]["id"], dry_run=True, base_dir=self.base, use_live_budget=False
        )
        self.assertTrue(c["ok"])
        self.assertTrue(c["dry_run"])
        self.assertTrue(c["would_create"])
        self.assertIn("Bug", c["labels"])
        self.assertIn("cost_estimate_tokens", c)

    def test_create_dry_run_never_charges_live_budget(self):
        from plate_core.autonomy import load_budget_spend

        r = author_stub(
            "broken CI on labels",
            issue_type="Bug",
            base_dir=self.base,
            use_live_budget=False,
        )
        root_before = int((load_budget_spend() or {}).get("spent_today") or 0)
        c = create_stub_issue(
            r["draft"]["id"],
            dry_run=True,
            base_dir=self.base,
            use_live_budget=True,
        )
        self.assertTrue(c["ok"])
        self.assertNotIn("budget_charge", c)
        self.assertTrue(
            any("skipped budget charge" in n for n in (c.get("notes") or []))
        )
        self.assertEqual(
            int((load_budget_spend() or {}).get("spent_today") or 0), root_before
        )
        local = load_budget_spend(base_dir=self.base / "budget")
        self.assertEqual(int(local.get("spent_today") or 0), 0)

    def test_create_apply_mocked(self):
        r = author_stub(
            "design wireframes for feed",
            issue_type="Design",
            base_dir=self.base,
            use_live_budget=False,
        )
        mock = MagicMock()
        mock.api.return_value = {"number": 99, "html_url": "https://example.com/99"}
        c = create_stub_issue(
            r["draft"]["id"],
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertTrue(c["ok"])
        self.assertEqual(c["number"], 99)
        post_calls = [
            c
            for c in mock.api.call_args_list
            if c.kwargs.get("method") == "POST"
        ]
        self.assertEqual(len(post_calls), 1)
        updated = list_stubs(status="created", base_dir=self.base)
        self.assertEqual(len(updated), 1)
        self.assertEqual(updated[0]["github_number"], 99)

    def test_feed(self):
        author_stub(
            "Question about release cadence",
            base_dir=self.base,
            use_live_budget=False,
        )
        feed = stubs_feed_items(base_dir=self.base)
        self.assertTrue(feed)
        self.assertIn("ask_user_question", feed[0])

    def test_budget_gate(self):
        est = estimate_stub_cost(create=False)
        self.assertTrue(est["ok"])
        self.assertGreater(est["estimated_tokens"], 0)
        blocked = author_stub(
            "Add feature under budget",
            base_dir=self.base,
            budget_remaining=10,
            use_live_budget=False,
        )
        self.assertFalse(blocked["ok"])
        self.assertTrue(blocked.get("blocked"))
        self.assertIn("budget", blocked.get("error") or "")
        ok = author_stub(
            "Add feature ok",
            base_dir=self.base,
            budget_remaining=est["estimated_tokens"] + 500,
            use_live_budget=False,
        )
        self.assertTrue(ok["ok"])
        c_block = create_stub_issue(
            ok["draft"]["id"],
            dry_run=False,
            budget_remaining=10,
            use_live_budget=False,
            base_dir=self.base,
        )
        self.assertFalse(c_block["ok"])
        self.assertTrue(c_block.get("blocked"))


class TestStubDraftStateMachine(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_no_phantom_states(self):
        documented = set(STUB_DRAFT_STATUS_DOC.split(" | "))
        self.assertEqual(documented, set(STUB_DRAFT_MACHINE.states))
        self.assertEqual(documented, stub_draft_reachable_states())
        assigned_targets = {
            to_state for (_f, _e), to_state in STUB_DRAFT_MACHINE.table.items()
        }
        assigned_targets.add(STUB_DRAFT_MACHINE.initial)
        self.assertEqual(documented, assigned_targets)

    def test_transitions_table(self):
        with self.assertRaises(IllegalTransition):
            stub_draft_transition("created", "refine")
        with self.assertRaises(IllegalTransition):
            stub_draft_transition("refining", "begin_create")
        with self.assertRaises(IllegalTransition):
            stub_draft_transition("ready", "refine")

        r = author_stub(
            "Add feed ranking",
            issue_type="Feature",
            base_dir=self.base,
            use_live_budget=False,
        )
        did = r["draft"]["id"]
        path = _store_path(self.base)
        with locked_json(path, missing_factory=_empty_store) as data:
            row = next(d for d in data["drafts"] if d["id"] == did)
            row["status"] = "created"
            row["github_number"] = 1
            row["github_url"] = "https://example.com/1"
        bad = refine_stub(did, note="nope", base_dir=self.base)
        self.assertFalse(bad.get("ok"))
        self.assertIn("created", bad.get("error") or "")

    def test_mark_ready_after_create_rejected(self):
        r = author_stub(
            "Broken login",
            issue_type="Bug",
            base_dir=self.base,
            use_live_budget=False,
        )
        did = r["draft"]["id"]
        mock = MagicMock()
        mock.api.return_value = {"number": 42, "html_url": "https://example.com/42"}
        create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        before = list_stubs(status="created", base_dir=self.base)[0]["labels"]
        out = refine_stub(did, mark_ready=True, base_dir=self.base)
        self.assertFalse(out.get("ok"))
        self.assertIn("mark ready", (out.get("error") or "").lower())
        after = list_stubs(status="created", base_dir=self.base)[0]["labels"]
        self.assertEqual(before, after)

    def test_create_crash_resume(self):
        r = author_stub(
            "design wireframes for feed",
            issue_type="Design",
            base_dir=self.base,
            use_live_budget=False,
        )
        did = r["draft"]["id"]
        title = r["draft"]["title"]
        path = _store_path(self.base)
        with locked_json(path, missing_factory=_empty_store) as data:
            row = next(d for d in data["drafts"] if d["id"] == did)
            row["status"] = "pending_create"

        mock = MagicMock()

        def _api(url, method="GET", fields=None):
            if url.startswith("search/issues"):
                return {
                    "items": [
                        {
                            "title": title,
                            "number": 77,
                            "html_url": "https://example.com/77",
                        }
                    ]
                }
            if method == "POST":
                raise AssertionError("POST must not run when issue already exists")
            return {}

        mock.api.side_effect = _api
        c = create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertTrue(c.get("ok"), c)
        self.assertEqual(c.get("number"), 77)
        self.assertTrue(c.get("resumed"))
        post_calls = [
            cargs
            for cargs in mock.api.call_args_list
            if len(cargs[0]) > 1 and cargs[1].get("method") == "POST"
        ]
        self.assertEqual(post_calls, [])
        updated = list_stubs(status="created", base_dir=self.base)
        self.assertEqual(updated[0]["github_number"], 77)


if __name__ == "__main__":
    unittest.main()
