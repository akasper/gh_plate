"""PM assignment queue state machine (#1371)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from plate_core.pm import (
    PM_ASSIGNMENT_MACHINE,
    PM_COMPLETE_STATUS_TO_EVENT,
    ProjectManager,
    assign_work,
    migrate_legacy_risk_off_blocked_assignment,
    normalize_pm_assignment_status,
    pm_assignment_event,
    quarantine_unknown_pm_assignment_status,
    resolve_pm_assignment_id,
)
from plate_core.state_store import IllegalTransition


def _asg(status: str, aid: str = "asg-test1234") -> dict:
    return {
        "assignment_id": aid,
        "status": status,
        "packet": {},
        "work_id": "w1",
    }


class TestPmAssignmentStateMachineTable(unittest.TestCase):
    def test_every_table_edge_is_legal(self):
        for (from_state, event), to_state in PM_ASSIGNMENT_MACHINE.table.items():
            row = _asg(from_state)
            pm_assignment_event(row, event)
            self.assertEqual(row["status"], to_state)

    def test_all_illegal_pairs_raise(self):
        legal = PM_ASSIGNMENT_MACHINE.table.keys()
        for from_state in PM_ASSIGNMENT_MACHINE.states:
            for event in {
                "dispatch_ok",
                "block",
                "unblock",
                "complete",
                "cancel",
            }:
                if (from_state, event) in legal:
                    continue
                row = _asg(from_state)
                with self.assertRaises(IllegalTransition):
                    pm_assignment_event(row, event)


class TestPmCompleteAssignment1371(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.pm = ProjectManager(repo=None, state_dir=Path(self._td.name))
        self._ledger = patch("plate_core.pm._ledger_pm")
        self._ledger.start()

    def tearDown(self):
        self._ledger.stop()
        self._td.cleanup()

    def test_complete_unknown_status_is_rejected_not_done(self):
        asg = assign_work(
            {"id": "1", "title": "Work", "type": "feature"},
            budget_remaining=50_000,
        )
        self.pm._assignments = [asg]
        out = self.pm.complete_assignment(asg["assignment_id"], status="shipped")
        self.assertFalse(out["ok"])
        self.assertIn("unknown", out["error"])
        self.assertEqual(asg["status"], "proposed")

    def test_complete_from_terminal_is_rejected(self):
        asg = _asg("done")
        self.pm._assignments = [asg]
        out = self.pm.complete_assignment(asg["assignment_id"], status="cancelled")
        self.assertFalse(out["ok"])
        self.assertTrue(out.get("illegal_transition"))

    def test_proposed_and_blocked_manual_complete_to_done(self):
        for status in ("proposed", "blocked"):
            asg = assign_work(
                {"id": f"1-{status}", "title": "Work", "type": "feature"},
                budget_remaining=50_000,
            )
            asg["status"] = status
            self.pm._assignments = [asg]
            out = self.pm.complete_assignment(asg["assignment_id"], status="done")
            self.assertTrue(out["ok"], status)
            self.assertEqual(asg["status"], "done")

    def test_delegated_can_complete_to_done(self):
        asg = _asg("delegated")
        self.pm._assignments = [asg]
        out = self.pm.complete_assignment(asg["assignment_id"], status="done")
        self.assertTrue(out["ok"])
        self.assertEqual(asg["status"], "done")

    def test_blocked_unblock_and_cancel(self):
        asg = _asg("blocked")
        self.pm._assignments = [asg]
        out = self.pm.complete_assignment(asg["assignment_id"], status="proposed")
        self.assertTrue(out["ok"])
        self.assertEqual(asg["status"], "proposed")
        out2 = self.pm.complete_assignment(asg["assignment_id"], status="cancelled")
        self.assertTrue(out2["ok"])
        self.assertEqual(asg["status"], "cancelled")

    def test_ambiguous_prefix_is_rejected(self):
        self.pm._assignments = [
            _asg("proposed", "asg-aaaa1111"),
            _asg("proposed", "asg-aaaa2222"),
        ]
        out = self.pm.complete_assignment("asg-aaaa", status="cancelled")
        self.assertFalse(out["ok"])
        self.assertIn("ambiguous", out["error"])

    def test_approve_run_aliases_still_delegate(self):
        asg = assign_work(
            {"id": "1", "title": "Work", "type": "feature"},
            risk_tolerance="off",
            budget_remaining=50_000,
        )
        self.pm._assignments = [asg]
        self.pm.dispatch_fleet = False
        self.pm.dispatch_loops = False
        for alias in ("run", "approve", "approve-and-run"):
            asg["status"] = "proposed"
            out = self.pm.complete_assignment(asg["assignment_id"], status=alias)
            self.assertTrue(out.get("ok"), alias)
            self.assertEqual(out.get("action"), "approve_run")
            self.assertEqual(asg["status"], "delegated")


class TestPmAssignmentHelpers1371(unittest.TestCase):
    def test_resolve_assignment_id_exact_and_unique_prefix(self):
        rows = [_asg("proposed", "asg-abc99999")]
        found, err = resolve_pm_assignment_id(rows, "asg-abc99999")
        self.assertIsNone(err)
        self.assertIs(found, rows[0])
        found2, err2 = resolve_pm_assignment_id(rows, "asg-abc")
        self.assertIsNone(err2)
        self.assertIs(found2, rows[0])

    def test_legacy_risk_off_migration_uses_unblock(self):
        asg = {
            "status": "blocked",
            "rationale": "x; blocked: risk_tolerance=off",
            "packet": {},
        }
        self.assertTrue(migrate_legacy_risk_off_blocked_assignment(asg))
        self.assertEqual(asg["status"], "proposed")

    def test_quarantine_unknown_status_on_load(self):
        asg = {"status": "flyaway", "packet": {}}
        self.assertTrue(quarantine_unknown_pm_assignment_status(asg))
        self.assertEqual(asg["status"], "blocked")
        self.assertEqual(asg["packet"]["block_reason"], "unknown_status")

    def test_normalize_rejects_unknown(self):
        with self.assertRaises(IllegalTransition):
            normalize_pm_assignment_status("nope")

    def test_complete_status_map_covers_machine_events(self):
        self.assertEqual(PM_COMPLETE_STATUS_TO_EVENT["done"], "complete")
        self.assertEqual(PM_COMPLETE_STATUS_TO_EVENT["proposed"], "unblock")


class TestPmTickBlockedComplete1371(unittest.TestCase):
    def test_blocked_assignment_completes_when_loop_done(self):
        from plate_core.bug_loop import start_bug_loop, update_bug_loop

        with tempfile.TemporaryDirectory() as tmp:
            pm_dir = Path(tmp) / "pm"
            bdir = Path(tmp) / "bugs"
            started = start_bug_loop(
                bug_number=9,
                bug_title="blocked but done",
                risk="low",
                use_live_budget=False,
                base_dir=bdir,
                record_ledger=False,
            )
            rid = started["run"]["id"]
            update_bug_loop(rid, stage="done", status="done", base_dir=bdir)
            pm = ProjectManager(
                repo=None,
                state_dir=pm_dir,
                bug_loop_base_dir=bdir,
                dispatch_fleet=False,
                dispatch_loops=False,
            )
            pm._assignments = [
                {
                    "assignment_id": "asg-blocked-done",
                    "work_id": "9",
                    "work_title": "blocked but done",
                    "work_type": "bugfix",
                    "status": "blocked",
                    "loop_run_id": rid,
                    "loop_kind": "bug",
                    "packet": {"block_reason": "dispatch_failed"},
                }
            ]
            ticks = pm.tick_delegated_loops(dry_run=False, complete_when_done=True)
            self.assertEqual(len(ticks), 1)
            self.assertTrue(ticks[0].get("completed_assignment"))
            self.assertNotIn(ticks[0], [{}])
            self.assertTrue(ticks[0]["ok"])
            self.assertEqual(pm._assignments[0]["status"], "done")

    def test_illegal_tick_transition_does_not_consume_limit_slot(self):
        from plate_core.bug_loop import start_bug_loop, update_bug_loop

        with tempfile.TemporaryDirectory() as tmp:
            pm_dir = Path(tmp) / "pm"
            bdir = Path(tmp) / "bugs"
            loops = []
            for num, title in ((1, "a"), (2, "b")):
                started = start_bug_loop(
                    bug_number=num,
                    bug_title=title,
                    risk="low",
                    use_live_budget=False,
                    base_dir=bdir,
                    record_ledger=False,
                )
                rid = started["run"]["id"]
                update_bug_loop(rid, stage="done", status="done", base_dir=bdir)
                loops.append(rid)
            pm = ProjectManager(
                repo=None,
                state_dir=pm_dir,
                bug_loop_base_dir=bdir,
                dispatch_fleet=False,
                dispatch_loops=False,
            )
            pm._assignments = [
                {
                    "assignment_id": "asg-blocked-fail",
                    "status": "blocked",
                    "loop_run_id": loops[0],
                    "loop_kind": "bug",
                    "packet": {},
                },
                {
                    "assignment_id": "asg-blocked-ok",
                    "status": "blocked",
                    "loop_run_id": loops[1],
                    "loop_kind": "bug",
                    "packet": {},
                },
            ]
            real_event = pm_assignment_event

            def flaky_complete(asg, event, **kwargs):
                if (
                    event == "complete"
                    and asg.get("assignment_id") == "asg-blocked-fail"
                ):
                    raise IllegalTransition("pm_assignment: forced test failure")
                return real_event(asg, event, **kwargs)

            with patch("plate_core.pm.pm_assignment_event", side_effect=flaky_complete):
                ticks = pm.tick_delegated_loops(
                    dry_run=False, complete_when_done=True, limit=1
                )
            self.assertEqual(len(ticks), 2)
            self.assertTrue(ticks[0].get("illegal_transition"))
            self.assertEqual(ticks[0]["assignment_id"], "asg-blocked-fail")
            self.assertTrue(ticks[1].get("completed_assignment"))
            self.assertEqual(ticks[1]["assignment_id"], "asg-blocked-ok")
            self.assertEqual(pm._assignments[1]["status"], "done")