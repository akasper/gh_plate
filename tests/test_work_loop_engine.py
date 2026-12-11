"""Tests for shared feature/bug work-loop stage engine (#1388)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from plate_core.bug_loop import advance_bug_loop, start_bug_loop, unblock_bug_loop
from plate_core.feature_loop import (
    advance_feature_loop,
    start_feature_loop,
    unblock_feature_loop,
    update_feature_loop,
)
from plate_core.work_loop_engine import (
    BUG_STAGES,
    FEATURE_STAGES,
    InvalidStage,
    TerminalRun,
    next_stage,
)


class TestLinearAdvance(unittest.TestCase):
    def test_feature_full_pipeline_with_skips(self):
        stage = "estimate_cost"
        stages_seen = [stage]
        while stage != "done":
            stage = next_stage(stage, FEATURE_STAGES, skip_checkpoint=True, skip_media=True)
            stages_seen.append(stage)
            if len(stages_seen) > 30:
                self.fail("stage loop did not terminate")
        self.assertEqual(stages_seen[-1], "done")
        self.assertNotIn("media_capture", stages_seen)
        self.assertNotIn("human_checkpoint", stages_seen)

    def test_bug_full_pipeline_with_skip_checkpoint(self):
        stage = "plan"
        stages_seen = [stage]
        while stage != "done":
            stage = next_stage(stage, BUG_STAGES, skip_checkpoint=True)
            stages_seen.append(stage)
            if len(stages_seen) > 25:
                self.fail("stage loop did not terminate")
        self.assertEqual(stages_seen[-1], "done")
        self.assertNotIn("human_checkpoint", stages_seen)


class TestUnknownStage(unittest.TestCase):
    def test_next_stage_rejects_unknown(self):
        with self.assertRaises(InvalidStage):
            next_stage("not_a_real_stage", FEATURE_STAGES)
        with self.assertRaises(InvalidStage):
            next_stage("blocked", BUG_STAGES)


class TestTerminalRuns(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_update_and_advance_reject_done(self):
        r = start_feature_loop(
            feature_number=1,
            feature_title="t",
            size="trivial",
            risk="low",
            needs_media_approval=False,
            risk_tolerance="high",
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        stage = r["run"]["stage"]
        for _ in range(25):
            out = advance_feature_loop(rid, skip_media=True, base_dir=self.base)
            self.assertTrue(out["ok"], out)
            if not out.get("advanced"):
                continue
            stage = out.get("to_stage") or stage
            if stage == "done":
                break
        self.assertEqual(stage, "done")
        self.assertEqual(
            advance_feature_loop(rid, skip_media=True, base_dir=self.base)["run"]["status"],
            "done",
        )
        upd = update_feature_loop(rid, stage="plan", base_dir=self.base)
        self.assertFalse(upd["ok"])
        adv = advance_feature_loop(rid, base_dir=self.base)
        self.assertFalse(adv["ok"])

    def test_cancel_done_raises(self):
        r = start_bug_loop(
            bug_number=2,
            bug_title="t",
            risk="low",
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        for _ in range(15):
            out = advance_bug_loop(rid, base_dir=self.base)
            if out.get("to_stage") == "done":
                break
        with self.assertRaises(TerminalRun):
            from plate_core.bug_loop import cancel_bug_loop

            cancel_bug_loop(rid, base_dir=self.base)


class TestBlockedUnblock(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_budget_blocked_then_unblock_and_advance(self):
        r = start_feature_loop(
            feature_number=99,
            feature_title="blocked",
            size="large",
            budget_remaining=50,
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        self.assertFalse(r["ok"])
        rid = r["run"]["id"]
        self.assertEqual(r["run"]["status"], "blocked")
        blocked_adv = advance_feature_loop(rid, base_dir=self.base)
        self.assertFalse(blocked_adv["ok"])
        un = unblock_feature_loop(rid, base_dir=self.base)
        self.assertTrue(un["ok"])
        self.assertEqual(un["run"]["status"], "active")
        adv = advance_feature_loop(
            rid,
            skip_media=True,
            force_skip_checkpoint=True,
            base_dir=self.base,
        )
        self.assertTrue(adv["ok"])
        self.assertTrue(adv["advanced"])
        self.assertEqual(adv["from_stage"], "estimate_cost")
        self.assertEqual(adv["to_stage"], "plan")

    def test_unblock_bug_loop(self):
        r = start_bug_loop(
            bug_number=8,
            size="large",
            budget_remaining=10,
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        self.assertEqual(r["run"]["status"], "blocked")
        out = unblock_bug_loop(rid, base_dir=self.base)
        self.assertTrue(out["ok"])
        self.assertEqual(out["run"]["status"], "active")


class TestSharedEngine(unittest.TestCase):
    def test_feature_and_bug_delegates_to_one_engine(self):
        from plate_core.bug_loop import next_stage as bug_next
        from plate_core.feature_loop import next_stage as feature_next
        from plate_core.work_loop_engine import next_stage as shared_next

        self.assertEqual(
            feature_next("docs_fragment", skip_media=True),
            shared_next("docs_fragment", FEATURE_STAGES, skip_media=True),
        )
        self.assertEqual(
            bug_next("babysit", skip_checkpoint=True),
            shared_next("babysit", BUG_STAGES, skip_checkpoint=True),
        )


if __name__ == "__main__":
    unittest.main()