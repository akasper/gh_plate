"""Tests for shared feature/bug work-loop stage engine (#1388)."""

from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from plate_core import bug_loop as bug_loop_mod
from plate_core.bug_loop import (
    advance_bug_loop,
    cancel_bug_loop,
    get_bug_loop,
    list_bug_loops,
    start_bug_loop,
    unblock_bug_loop,
    update_bug_loop,
)
from plate_core.cli import main
from plate_core.mcp_server import _handle_tools_call
from plate_core.checkpoint import decide_checkpoint
from plate_core.feature_loop import (
    advance_feature_loop,
    cancel_feature_loop,
    start_feature_loop,
    unblock_feature_loop,
    update_feature_loop,
)
from plate_core import feature_loop as feature_loop_mod
from plate_core.work_loop_engine import (
    BUG_REQUIRED_STAGE_NAMES,
    BUG_STAGES,
    FEATURE_REQUIRED_STAGE_NAMES,
    FEATURE_STAGES,
    InvalidStage,
    StageDef,
    next_stage,
    repair_legacy_run,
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
            validate_stage_table(
                bad,
                table_name="bad",
                required_names=BUG_REQUIRED_STAGE_NAMES,
            )
        bad_skip = (
            StageDef("plan"),
            StageDef("x", skip_if="typo_flag"),
            StageDef("done"),
        )
        with self.assertRaises(ValueError):
            validate_stage_table(
                bad_skip,
                table_name="bad_skip",
                required_names=BUG_REQUIRED_STAGE_NAMES,
            )
        missing_gate = (
            StageDef("plan"),
            StageDef("done"),
        )
        with self.assertRaises(ValueError):
            validate_stage_table(
                missing_gate,
                table_name="missing",
                required_names=FEATURE_REQUIRED_STAGE_NAMES,
            )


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

    def test_cancel_unknown_status_returns_error_not_raise(self):
        r = start_bug_loop(
            bug_number=4,
            bug_title="paused",
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        data_path = self.base / "runs.json"
        data = json.loads(data_path.read_text(encoding="utf-8"))
        data["runs"][0]["status"] = "paused"
        data_path.write_text(json.dumps(data), encoding="utf-8")
        out = cancel_bug_loop(rid, base_dir=self.base)
        self.assertFalse(out["ok"])
        self.assertIn("invalid run status", out["error"].lower())

    def test_cancel_idempotent_skips_save(self):
        r = start_feature_loop(
            feature_number=31,
            feature_title="nosave",
            size="trivial",
            risk="low",
            needs_media_approval=False,
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        cancel_feature_loop(rid, base_dir=self.base)
        with patch.object(feature_loop_mod, "_mutate_store") as mock_mut:
            again = cancel_feature_loop(rid, base_dir=self.base)
            self.assertTrue(again["ok"])
            mock_mut.assert_not_called()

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

    def test_update_cannot_step_past_babysit_gates(self):
        r = start_bug_loop(
            bug_number=12,
            bug_title="gates",
            risk="high",
            labels=["need:human-review"],
            pr_number=5,
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        self.assertEqual(r["run"]["stage"], "babysit")
        self.assertTrue(r["run"]["requires_human"])
        u1 = update_bug_loop(rid, stage="human_checkpoint", base_dir=self.base)
        self.assertFalse(u1["ok"])
        u2 = update_bug_loop(rid, stage="merge_eligible", base_dir=self.base)
        self.assertFalse(u2["ok"])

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
        un = unblock_bug_loop(rid, base_dir=self.base, force=True, use_live_budget=False)
        self.assertTrue(un["ok"])

    def test_update_rewind_is_allowed(self):
        r = start_feature_loop(
            feature_number=13,
            feature_title="rewind",
            size="trivial",
            risk="low",
            needs_media_approval=False,
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        adv = advance_feature_loop(rid, skip_media=True, base_dir=self.base)
        self.assertEqual(adv["to_stage"], "plan")
        back = update_feature_loop(rid, stage="estimate_cost", base_dir=self.base)
        self.assertTrue(back["ok"])

    def test_rewind_after_approval_requires_fresh_checkpoint_bug(self):
        r = start_bug_loop(
            bug_number=30,
            bug_title="rewind cp",
            risk="high",
            labels=["Bug", "need:human-review"],
            pr_number=5,
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        out = advance_bug_loop(rid, base_dir=self.base)
        self.assertEqual(out["to_stage"], "human_checkpoint")
        cid = out.get("checkpoint_id") or out["run"]["checkpoint_id"]
        decide_checkpoint(cid, "approve", decided_by="test", base_dir=self.base / "checkpoints")
        out2 = advance_bug_loop(rid, base_dir=self.base)
        self.assertEqual(out2["to_stage"], "merge_eligible")
        old_cid = cid
        rew = update_bug_loop(rid, stage="implement_fix", base_dir=self.base)
        self.assertTrue(rew["ok"])
        self.assertIsNone(rew["run"].get("checkpoint_id"))
        for _ in range(10):
            adv = advance_bug_loop(rid, base_dir=self.base)
            if adv.get("to_stage") == "human_checkpoint":
                break
        blocked = advance_bug_loop(rid, base_dir=self.base)
        self.assertFalse(blocked.get("advanced"))
        new_cid = blocked["run"].get("checkpoint_id")
        self.assertTrue(new_cid and str(new_cid).startswith("cp-"))
        self.assertNotEqual(new_cid, old_cid)

    def test_rewind_after_approval_requires_fresh_checkpoint_feature(self):
        r = start_feature_loop(
            feature_number=31,
            feature_title="rewind cp",
            risk="high",
            labels=["Feature", "need:human-review"],
            pr_number=5,
            needs_media_approval=False,
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        out = advance_feature_loop(rid, base_dir=self.base)
        self.assertEqual(out["to_stage"], "human_checkpoint")
        cid = out.get("checkpoint_id") or out["run"]["checkpoint_id"]
        decide_checkpoint(cid, "approve", decided_by="test", base_dir=self.base / "checkpoints")
        out2 = advance_feature_loop(rid, base_dir=self.base)
        self.assertEqual(out2["to_stage"], "merge_eligible")
        rew = update_feature_loop(rid, stage="implement", base_dir=self.base)
        self.assertTrue(rew["ok"])
        self.assertIsNone(rew["run"].get("checkpoint_id"))
        for _ in range(12):
            adv = advance_feature_loop(rid, skip_media=True, base_dir=self.base)
            if adv.get("to_stage") == "human_checkpoint":
                break
        blocked = advance_feature_loop(rid, base_dir=self.base)
        self.assertFalse(blocked.get("advanced"))

    def test_reattached_stale_checkpoint_cannot_advance_bug(self):
        r = start_bug_loop(
            bug_number=32,
            bug_title="stale reattach",
            risk="high",
            labels=["Bug", "need:human-review"],
            pr_number=7,
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        out = advance_bug_loop(rid, base_dir=self.base)
        cid = out.get("checkpoint_id") or out["run"]["checkpoint_id"]
        decide_checkpoint(cid, "approve", decided_by="test", base_dir=self.base / "checkpoints")
        advance_bug_loop(rid, base_dir=self.base)
        old_cid = cid
        update_bug_loop(rid, stage="implement_fix", base_dir=self.base)
        data = bug_loop_mod._load(self.base)
        run_row = data["runs"][0]
        run_row["checkpoint_id"] = old_cid
        bug_loop_mod._save(data, self.base)
        for _ in range(12):
            adv = advance_bug_loop(rid, base_dir=self.base)
            if adv.get("to_stage") == "human_checkpoint":
                break
        at_hc = advance_bug_loop(rid, base_dir=self.base)
        self.assertFalse(at_hc.get("advanced"))
        self.assertIn(old_cid, at_hc["run"].get("cleared_checkpoints") or [])

    def test_reattached_stale_checkpoint_cannot_advance_feature_mcp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            loop_dir = root / ".agentic" / "feature_loops"
            loop_dir.mkdir(parents=True)
            old = os.getcwd()
            self.addCleanup(os.chdir, old)
            os.chdir(root)
            r = start_feature_loop(
                feature_number=33,
                feature_title="stale mcp",
                risk="high",
                labels=["Feature", "need:human-review"],
                pr_number=7,
                needs_media_approval=False,
                use_live_budget=False,
                base_dir=loop_dir,
                record_ledger=False,
            )
            rid = r["run"]["id"]
            cp_dir = loop_dir / "checkpoints"
            out = advance_feature_loop(rid, base_dir=loop_dir)
            cid = out.get("checkpoint_id") or out["run"]["checkpoint_id"]
            decide_checkpoint(cid, "approve", decided_by="test", base_dir=cp_dir)
            advance_feature_loop(rid, base_dir=loop_dir)
            old_cid = cid
            update_feature_loop(rid, stage="implement", base_dir=loop_dir)
            data = feature_loop_mod._load(loop_dir)
            data["runs"][0]["checkpoint_id"] = old_cid
            feature_loop_mod._save(data, loop_dir)
            for _ in range(14):
                adv = advance_feature_loop(rid, skip_media=True, base_dir=loop_dir)
                if adv.get("to_stage") == "human_checkpoint":
                    break
            with patch("plate_core.mcp_server._write") as mock_write:
                _handle_tools_call(
                    9010,
                    {
                        "name": "plate_feature_loop_advance",
                        "arguments": {"run_id": rid},
                    },
                )
                payload = json.loads(
                    mock_write.call_args[0][0]["result"]["content"][0]["text"]
                )
            self.assertFalse(payload.get("advanced"))


class TestLegacyRepair(unittest.TestCase):
    def test_repair_stage_cancelled_on_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            loop_dir = base / ".agentic" / "bug_loops"
            loop_dir.mkdir(parents=True)
            runs = {
                "version": 1,
                "runs": [
                    {
                        "id": "bugloop-legacy1",
                        "bug_number": 1,
                        "bug_title": "legacy",
                        "stage": "cancelled",
                        "status": "active",
                        "history": [{"stage": "plan", "event": "started"}],
                    }
                ],
            }
            (loop_dir / "runs.json").write_text(json.dumps(runs), encoding="utf-8")
            self.assertTrue(repair_legacy_run(runs["runs"][0], BUG_STAGES))
            from plate_core import bug_loop

            data = bug_loop._load(loop_dir)
            run = data["runs"][0]
            self.assertEqual(run["stage"], "plan")
            self.assertEqual(run["status"], "cancelled")

    def test_repair_preserves_done_status(self):
        run = {
            "id": "x",
            "stage": "cancelled",
            "status": "done",
            "history": [{"stage": "done", "event": "advanced"}],
        }
        self.assertTrue(repair_legacy_run(run, BUG_STAGES))
        self.assertEqual(run["status"], "done")
        self.assertEqual(run["stage"], "done")

    def test_list_does_not_persist_repair_on_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            loop_dir = Path(tmp) / "loops"
            loop_dir.mkdir(parents=True)
            raw = {
                "version": 1,
                "runs": [
                    {
                        "id": "bugloop-leg2",
                        "bug_title": "t",
                        "stage": "blocked",
                        "status": "active",
                        "history": [{"stage": "plan", "event": "started"}],
                    }
                ],
            }
            path = loop_dir / "runs.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            before = path.read_text(encoding="utf-8")
            from plate_core.bug_loop import list_bug_loops

            listed = list_bug_loops(status="all", base_dir=loop_dir)
            rows = listed if isinstance(listed, list) else listed["runs"]
            self.assertEqual(rows[0]["stage"], "plan")
            after = path.read_text(encoding="utf-8")
            self.assertEqual(before, after)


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
        budget_dir = self.base / "budget"
        budget_dir.mkdir(parents=True)
        today = datetime.now(timezone.utc).date().isoformat()
        (budget_dir / "spend.json").write_text(
            json.dumps({"date": today, "spent_today": 49_980, "spent_this_cycle": 0}),
            encoding="utf-8",
        )
        fail_un = unblock_feature_loop(
            rid,
            base_dir=self.base,
            budget_base_dir=budget_dir,
            use_live_budget=False,
        )
        self.assertFalse(fail_un["ok"])
        un = unblock_feature_loop(
            rid, base_dir=self.base, force=True, use_live_budget=False, record_ledger=False
        )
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

    def test_unblock_active_run_before_budget(self):
        r = start_bug_loop(
            bug_number=7,
            bug_title="active",
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        self.assertEqual(r["run"]["status"], "active")
        out = unblock_bug_loop(rid, base_dir=self.base, use_live_budget=False)
        self.assertFalse(out["ok"])
        self.assertIn("not blocked", out["error"].lower())

    def test_unblock_non_force_refused_when_current_budget_low(self):
        budget_dir = self.base / "budget"
        budget_dir.mkdir(parents=True)
        today = datetime.now(timezone.utc).date().isoformat()
        (budget_dir / "spend.json").write_text(
            json.dumps({"date": today, "spent_today": 49_980, "spent_this_cycle": 0}),
            encoding="utf-8",
        )
        r = start_bug_loop(
            bug_number=12,
            bug_title="budget gate",
            size="large",
            budget_remaining=50,
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        self.assertEqual(r["run"]["status"], "blocked")
        refuse = unblock_bug_loop(
            rid,
            base_dir=self.base,
            budget_base_dir=budget_dir,
            use_live_budget=False,
            record_ledger=False,
        )
        self.assertFalse(refuse["ok"])
        self.assertTrue(refuse.get("blocked"))

    def test_unblock_non_force_succeeds_when_current_budget_ok(self):
        budget_dir = self.base / "budget"
        budget_dir.mkdir(parents=True)
        today = datetime.now(timezone.utc).date().isoformat()
        (budget_dir / "spend.json").write_text(
            json.dumps({"date": today, "spent_today": 0, "spent_this_cycle": 0}),
            encoding="utf-8",
        )
        r = start_bug_loop(
            bug_number=13,
            bug_title="budget ok",
            size="large",
            budget_remaining=50,
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        self.assertEqual(r["run"]["status"], "blocked")
        ok = unblock_bug_loop(
            rid,
            base_dir=self.base,
            budget_base_dir=budget_dir,
            use_live_budget=False,
            record_ledger=False,
        )
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["run"]["status"], "active")

    def test_force_unblock_audit_trail(self):
        r = start_bug_loop(
            bug_number=14,
            size="large",
            budget_remaining=10,
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        out = unblock_bug_loop(
            rid,
            base_dir=self.base,
            force=True,
            use_live_budget=False,
            record_ledger=False,
        )
        hist = out["run"].get("history") or []
        unblocked = [h for h in hist if h.get("event") == "unblocked"][-1]
        self.assertTrue(unblocked.get("forced"))
        self.assertTrue(out.get("forced"))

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
        out = unblock_bug_loop(
            rid, base_dir=self.base, force=True, use_live_budget=False, record_ledger=False
        )
        self.assertTrue(out["ok"])
        self.assertEqual(out["run"]["status"], "active")


class TestMcpUnblock(unittest.TestCase):
    @patch("plate_core.mcp_server._write")
    def test_plate_bug_loop_unblock_mcp(self, mock_write):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = os.getcwd()
            self.addCleanup(os.chdir, old)
            os.chdir(root)
            started = start_bug_loop(
                bug_number=40,
                size="trivial",
                budget_remaining=1,
                use_live_budget=False,
                record_ledger=False,
            )
            rid = started["run"]["id"]
            _handle_tools_call(
                9001,
                {
                    "name": "plate_bug_loop_unblock",
                    "arguments": {"run_id": rid, "force": True, "note": "mcp"},
                },
            )
            payload = json.loads(mock_write.call_args[0][0]["result"]["content"][0]["text"])
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["run"]["status"], "active")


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
            old = os.getcwd()
            self.addCleanup(os.chdir, old)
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
            old = os.getcwd()
            self.addCleanup(os.chdir, old)
            os.chdir(root)
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["bug-loop", "--cancel", rid, "--json"])
            payload = json.loads(out.getvalue().strip())
            self.assertEqual(code, 1)
            self.assertFalse(payload["ok"])
            self.assertIn("error", payload)

    def test_bug_loop_unblock_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            loop_dir = root / ".agentic" / "bug_loops"
            loop_dir.mkdir(parents=True)
            r = start_bug_loop(
                bug_number=22,
                bug_title="cli unblock",
                size="large",
                budget_remaining=50,
                use_live_budget=False,
                base_dir=loop_dir,
                record_ledger=False,
            )
            rid = r["run"]["id"]
            self.assertEqual(r["run"]["status"], "blocked")
            old = os.getcwd()
            self.addCleanup(os.chdir, old)
            os.chdir(root)
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["bug-loop", "--unblock", rid, "--force", "--json"])
            payload = json.loads(out.getvalue().strip())
            self.assertEqual(code, 0)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["run"]["status"], "active")

    def test_feature_loop_unblock_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            loop_dir = root / ".agentic" / "feature_loops"
            loop_dir.mkdir(parents=True)
            r = start_feature_loop(
                feature_number=23,
                feature_title="cli unblock",
                size="large",
                budget_remaining=50,
                use_live_budget=False,
                base_dir=loop_dir,
                record_ledger=False,
            )
            rid = r["run"]["id"]
            self.assertEqual(r["run"]["status"], "blocked")
            old = os.getcwd()
            self.addCleanup(os.chdir, old)
            os.chdir(root)
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["feature-loop", "--unblock", rid, "--force", "--json"])
            payload = json.loads(out.getvalue().strip())
            self.assertEqual(code, 0)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["run"]["status"], "active")


class TestStoreLocking(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_concurrent_updates_do_not_lose_writes(self):
        r = start_bug_loop(
            bug_number=50,
            bug_title="race",
            use_live_budget=False,
            base_dir=self.base,
            record_ledger=False,
        )
        rid = r["run"]["id"]
        barrier = threading.Barrier(2)

        def note_a():
            barrier.wait()
            update_bug_loop(rid, note="note-a", base_dir=self.base)

        def pr_b():
            barrier.wait()
            update_bug_loop(rid, pr_number=123, base_dir=self.base)

        t1 = threading.Thread(target=note_a)
        t2 = threading.Thread(target=pr_b)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        final = get_bug_loop(rid, base_dir=self.base)
        assert final is not None
        self.assertEqual(final.get("pr_number"), 123)
        self.assertTrue(any("note-a" in str(n) for n in final.get("notes") or []))

    def test_start_bug_loop_corrupt_store_returns_error(self):
        loop_dir = self.base / "loops"
        loop_dir.mkdir(parents=True)
        (loop_dir / "runs.json").write_text("{not-json", encoding="utf-8")
        out = start_bug_loop(
            bug_number=51,
            bug_title="corrupt",
            use_live_budget=False,
            base_dir=loop_dir,
            record_ledger=False,
        )
        self.assertFalse(out["ok"])
        self.assertTrue(out.get("store_corrupt"))
        self.assertNotIn("blocked", out)
        self.assertIn("corrupt", out["error"].lower())

    def test_missing_run_leaves_no_store_file(self):
        loop_dir = self.base / "noloop"
        self.assertFalse((loop_dir / "runs.json").exists())
        self.assertFalse(update_bug_loop("nope", note="x", base_dir=loop_dir)["ok"])
        self.assertFalse(cancel_bug_loop("nope", base_dir=loop_dir)["ok"])
        self.assertFalse(advance_bug_loop("nope", base_dir=loop_dir)["ok"])
        self.assertFalse((loop_dir / "runs.json").exists())

    def test_list_get_report_corrupt_store(self):
        loop_dir = self.base / "corrupt"
        loop_dir.mkdir(parents=True)
        (loop_dir / "runs.json").write_text("{bad", encoding="utf-8")
        listed = list_bug_loops(status="all", base_dir=loop_dir)
        self.assertIsInstance(listed, dict)
        self.assertTrue(listed.get("store_corrupt"))
        got = get_bug_loop("any", base_dir=loop_dir)
        self.assertTrue(got.get("store_corrupt"))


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