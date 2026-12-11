"""Tests for shared feature/bug work-loop stage engine (#1388)."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from plate_core.bug_loop import (
    advance_bug_loop,
    cancel_bug_loop,
    start_bug_loop,
    unblock_bug_loop,
    update_bug_loop,
)
from plate_core.cli import main
from plate_core.feature_loop import (
    advance_feature_loop,
    cancel_feature_loop,
    start_feature_loop,
    unblock_feature_loop,
    update_feature_loop,
)
from plate_core.work_loop_engine import (
    BUG_STAGES,
    FEATURE_STAGES,
    InvalidStage,
    StageDef,
    next_stage,
    validate_stage_table,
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


class TestStageTableValidation(unittest.TestCase):
    def test_rejects_duplicate_and_bad_skip(self):
        bad = (
            StageDef("plan"),
            StageDef("plan"),
            StageDef("done"),
        )
        with self.assertRaises(ValueError):
            validate_stage_table(bad, table_name="bad")
        bad_skip = (
            StageDef("plan"),
            StageDef("x", skip_if="typo_flag"),
            StageDef("done"),
        )
        with self.assertRaises(ValueError):
            validate_stage_table(bad_skip, table_name="bad_skip")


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
        upd = update_feature_loop(rid, stage="plan", base_dir=self.base)
        self.assertFalse(upd["ok"])
        adv = advance_feature_loop(rid, base_dir=self.base)
        self.assertFalse(adv["ok"])

    def test_cancel_done_returns_error_dict(self):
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
        out = cancel_bug_loop(rid, base_dir=self.base)
        self.assertFalse(out["ok"])
        self.assertIn("terminal", out["error"].lower())
        self.assertEqual(out["run"]["status"], "done")

    def test_cancel_idempotent_when_already_cancelled(self):
        r = start_feature_loop(
            feature_number=3,
            feature_title="c",
            size="trivial",
            risk="low",
            needs_media_approval=False,
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        first = cancel_feature_loop(rid, base_dir=self.base)
        self.assertTrue(first["ok"])
        stage_before = first["run"]["stage"]
        second = cancel_feature_loop(rid, base_dir=self.base)
        self.assertTrue(second["ok"])
        self.assertEqual(second["run"]["status"], "cancelled")
        self.assertEqual(second["run"]["stage"], stage_before)


class TestUpdateGuards(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_update_cannot_skip_to_merge_eligible(self):
        r = start_feature_loop(
            feature_number=10,
            feature_title="jump",
            size="trivial",
            risk="low",
            needs_media_approval=False,
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        bad = update_feature_loop(rid, stage="merge_eligible", base_dir=self.base)
        self.assertFalse(bad["ok"])
        adv = advance_feature_loop(rid, skip_media=True, base_dir=self.base)
        self.assertTrue(adv["advanced"])
        self.assertNotEqual(adv["to_stage"], "done")

    def test_update_rejects_status_done_and_active_reactivation(self):
        r = start_bug_loop(
            bug_number=11,
            bug_title="st",
            size="large",
            budget_remaining=10,
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        self.assertEqual(r["run"]["status"], "blocked")
        active = update_bug_loop(rid, status="active", base_dir=self.base)
        self.assertFalse(active["ok"])
        un = unblock_bug_loop(rid, base_dir=self.base)
        self.assertTrue(un["ok"])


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


class TestCliCancelJson(unittest.TestCase):
    def test_feature_loop_cancel_json_no_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            loop_dir = root / ".agentic" / "feature_loops"
            loop_dir.mkdir(parents=True)
            r = start_feature_loop(
                feature_number=20,
                feature_title="cli",
                size="trivial",
                risk="low",
                needs_media_approval=False,
                use_live_budget=False,
                base_dir=loop_dir,
                record_ledger=False,
            )
            rid = r["run"]["id"]
            os.chdir(root)
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["feature-loop", "--cancel", rid, "--json"])
            payload = json.loads(out.getvalue().strip())
            self.assertEqual(code, 0)
            self.assertTrue(payload["ok"])
            out2 = io.StringIO()
            with redirect_stdout(out2):
                code2 = main(["feature-loop", "--cancel", rid, "--json"])
            payload2 = json.loads(out2.getvalue().strip())
            self.assertEqual(code2, 0)
            self.assertTrue(payload2["ok"])

    def test_bug_loop_cancel_done_json_returns_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            loop_dir = root / ".agentic" / "bug_loops"
            loop_dir.mkdir(parents=True)
            r = start_bug_loop(
                bug_number=21,
                bug_title="cli done",
                risk="low",
                use_live_budget=False,
                base_dir=loop_dir,
                record_ledger=False,
            )
            rid = r["run"]["id"]
            for _ in range(15):
                adv = advance_bug_loop(rid, base_dir=loop_dir)
                if adv.get("to_stage") == "done":
                    break
            os.chdir(root)
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["bug-loop", "--cancel", rid, "--json"])
            payload = json.loads(out.getvalue().strip())
            self.assertEqual(code, 1)
            self.assertFalse(payload["ok"])
            self.assertIn("error", payload)


class TestSharedEngine(unittest.TestCase):
    def test_loop_wrappers_call_engine_next_stage(self):
        from plate_core import work_loop_engine
        from plate_core.bug_loop import next_stage as bug_next
        from plate_core.feature_loop import next_stage as feature_next

        with patch(
            "plate_core.feature_loop.engine_next_stage",
            wraps=work_loop_engine.next_stage,
        ) as feature_mock:
            feature_next("plan")
            feature_mock.assert_called_once()
        with patch(
            "plate_core.bug_loop.engine_next_stage",
            wraps=work_loop_engine.next_stage,
        ) as bug_mock:
            bug_next("plan")
            bug_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()