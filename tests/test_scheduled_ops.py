"""Tests for scheduled autonomous operations (#641)."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from plate_core.scheduled_ops import (
    MAX_RENEW_EXTEND_SEC,
    RUNS_FILE,
    complete_op_run,
    renew_op_run_lease,
    estimate_op_cost,
    get_op,
    last_runs,
    list_ops,
    list_op_runs,
    ops_feed_items,
    plan_op,
    run_procedure_dispatch,
    run_scheduled_op,
    scheduled_ops_status,
)


class TestCatalog(unittest.TestCase):
    def test_ops_present(self):
        ids = {o["id"] for o in list_ops()}
        for need in (
            "scheduled-refactor",
            "release-cut-prep",
            "deploy-production",
            "marketplace-package",
            "implement-epic-slice",
            "review-discussions",
            "monitor-market",
        ):
            self.assertIn(need, ids)
        self.assertIsNotNone(get_op("scheduled-refactor"))
        self.assertEqual(get_op("review-discussions")["risk_level"], "low")


class TestRunGates(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_dry_run_refactor_ok(self):
        out = run_scheduled_op(
            "scheduled-refactor",
            dry_run=True,
            risk_tolerance="medium",
            base_dir=self.base,
            record_ledger=False,
            use_live_budget=False,
        )
        self.assertTrue(out["ok"])
        self.assertEqual(out["status"], "dry-run")
        self.assertTrue(out["packet"]["steps"])
        # #645: medium+ ops attach shadow preview (diff/worktree)
        self.assertTrue(out.get("shadow_id") or out["packet"].get("shadow_id"))
        # #641: dry-run previews fleet handoff without writing
        fd = out.get("fleet_dispatch") or {}
        self.assertTrue(fd.get("dry_run"))
        self.assertEqual(fd.get("to_agent"), "implementer")

    def test_live_refactor_dispatches_fleet_handoff(self):
        """#641: live scheduled-refactor opens a #644 implementer handoff."""
        import tempfile
        from pathlib import Path

        from plate_core.fleet import list_handoffs
        from plate_core.scheduled_ops import run_scheduled_op

        with tempfile.TemporaryDirectory() as tmp:
            ops_dir = Path(tmp) / "ops"
            fleet_dir = Path(tmp) / "fleet"
            out = run_scheduled_op(
                "scheduled-refactor",
                dry_run=False,
                risk_tolerance="medium",
                base_dir=ops_dir,
                fleet_base_dir=fleet_dir,
                record_ledger=False,
                budget_remaining=100_000,
                use_live_budget=False,
            )
            self.assertTrue(out["ok"], out)
            self.assertEqual(out["status"], "executed")
            fd = out.get("fleet_dispatch") or {}
            self.assertTrue(fd.get("ok"), fd)
            self.assertTrue(fd.get("handoff_id"))
            self.assertEqual(fd.get("to_agent"), "implementer")
            rows = list_handoffs(status="active", base_dir=fleet_dir)
            self.assertTrue(any(h.get("handoff_id") == fd.get("handoff_id") for h in rows))
            self.assertEqual(
                (out.get("run") or {}).get("metadata", {}).get("fleet_handoff_id"),
                fd.get("handoff_id"),
            )

    def test_deploy_op_skips_fleet_auto_dispatch(self):
        """Critical deploy never auto-opens fleet handoffs without human path."""
        from plate_core.scheduled_ops import dispatch_fleet_for_scheduled_op

        out = dispatch_fleet_for_scheduled_op("deploy-production")
        self.assertTrue(out.get("skipped"))

    def test_review_discussions_dry_run_and_live_fleet(self):
        """#642: review-discussions dry-run attaches monitor; live opens market-monitor handoff."""
        import tempfile
        from pathlib import Path

        from plate_core.fleet import list_handoffs
        from plate_core.scheduled_ops import run_scheduled_op

        with tempfile.TemporaryDirectory() as tmp:
            ops_dir = Path(tmp) / "ops"
            fleet_dir = Path(tmp) / "fleet"
            dry = run_scheduled_op(
                "review-discussions",
                dry_run=True,
                risk_tolerance="medium",
                base_dir=ops_dir,
                record_ledger=False,
                budget_remaining=100_000,
                use_live_budget=False,
            )
            self.assertTrue(dry["ok"], dry)
            self.assertIn("monitor", dry)
            self.assertTrue((dry.get("fleet_dispatch") or {}).get("dry_run"))
            self.assertEqual((dry.get("fleet_dispatch") or {}).get("to_agent"), "market-monitor")

            live = run_scheduled_op(
                "review-discussions",
                dry_run=False,
                risk_tolerance="low",
                base_dir=ops_dir,
                fleet_base_dir=fleet_dir,
                record_ledger=False,
                budget_remaining=100_000,
                use_live_budget=False,
            )
            self.assertTrue(live["ok"], live)
            fd = live.get("fleet_dispatch") or {}
            self.assertTrue(fd.get("ok"), fd)
            self.assertEqual(fd.get("to_agent"), "market-monitor")
            rows = list_handoffs(status="active", base_dir=fleet_dir)
            self.assertTrue(any(h.get("handoff_id") == fd.get("handoff_id") for h in rows))

    def test_critical_blocked_without_approve(self):
        out = run_scheduled_op(
            "deploy-production",
            dry_run=True,
            risk_tolerance="high",
            approved=False,
            base_dir=self.base,
            record_ledger=False,
            use_live_budget=False,
        )
        self.assertFalse(out["ok"])
        self.assertTrue(out["blocked"])
        # Still get a shadow preview when blocked
        self.assertIn("shadow_report", out)
        self.assertTrue(out["shadow_report"].get("worktree_plan"))

    def test_critical_ok_with_approve(self):
        out = run_scheduled_op(
            "deploy-production",
            dry_run=True,
            risk_tolerance="high",
            approved=True,
            base_dir=self.base,
            record_ledger=False,
            use_live_budget=False,
        )
        self.assertTrue(out["ok"])
        self.assertTrue(out.get("shadow_id"))

    def test_live_critical_requires_shadow_ack(self):
        """#879/#645: live high-impact ops need shadow_ack, not approve alone."""
        # approved without shadow_ack → blocked
        blocked = run_scheduled_op(
            "deploy-production",
            dry_run=False,
            risk_tolerance="high",
            approved=True,
            base_dir=self.base,
            record_ledger=False,
            use_live_budget=False,
            dispatch_fleet=False,
        )
        self.assertFalse(blocked["ok"], blocked)
        self.assertTrue(blocked["blocked"])
        self.assertIn("shadow", (blocked.get("error") or "").lower())
        self.assertTrue(blocked.get("shadow_id"))

        # dry-run first for shadow_id, then live with ack + approve
        preview = run_scheduled_op(
            "deploy-production",
            dry_run=True,
            risk_tolerance="high",
            approved=False,
            base_dir=self.base,
            record_ledger=False,
            use_live_budget=False,
        )
        sid = preview.get("shadow_id")
        self.assertTrue(sid)
        ok = run_scheduled_op(
            "deploy-production",
            dry_run=False,
            risk_tolerance="high",
            approved=True,
            shadow_ack=sid,
            base_dir=self.base,
            record_ledger=False,
            use_live_budget=False,
            dispatch_fleet=False,
        )
        self.assertTrue(ok["ok"], ok)
        self.assertFalse(ok.get("blocked"))

    def test_plan_and_status(self):
        p = plan_op("release-cut-prep")
        self.assertTrue(p["ok"])
        st = scheduled_ops_status(risk_tolerance="low", base_dir=self.base)
        self.assertGreater(st["n_ops"], 0)
        self.assertTrue(st["gated"])

    def test_dispatch_unknown(self):
        self.assertIsNone(run_procedure_dispatch("not-an-op", base_dir=self.base))
        d = run_procedure_dispatch(
            "scheduled-refactor",
            dry_run=True,
            risk_tolerance="medium",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertTrue(d["ok"])
        self.assertTrue(list_op_runs(base_dir=self.base))

    def test_estimate_op_cost(self):
        dry = estimate_op_cost("scheduled-refactor", dry_run=True)
        apply = estimate_op_cost("scheduled-refactor", dry_run=False)
        self.assertTrue(dry["ok"])
        self.assertGreater(apply["estimated_tokens"], dry["estimated_tokens"])
        self.assertGreater(dry["estimated_tokens"], 0)
        bad = estimate_op_cost("no-such-op")
        self.assertFalse(bad["ok"])

    def test_budget_blocks_when_est_exceeds_remaining(self):
        est = estimate_op_cost("scheduled-refactor", dry_run=True)["estimated_tokens"]
        out = run_scheduled_op(
            "scheduled-refactor",
            dry_run=True,
            risk_tolerance="medium",
            base_dir=self.base,
            record_ledger=False,
            budget_remaining=max(0, est - 1),
            use_live_budget=False,
        )
        self.assertFalse(out["ok"])
        self.assertTrue(out["blocked"])
        self.assertIn("budget", out.get("error") or "")
        self.assertEqual(out.get("cost_estimate_tokens"), est)
        self.assertEqual(out.get("budget_remaining"), max(0, est - 1))

    def test_budget_blocks_on_durable_would_pause_risk_off(self):
        """#871/#634: hard-block when remaining > 0 but next cycle would pause."""
        from unittest.mock import patch

        from plate_core.autonomy import save_budget_spend

        bdir = self.base / "budget"
        today = (
            __import__("datetime")
            .datetime.now(__import__("datetime").timezone.utc)
            .date()
            .isoformat()
        )
        save_budget_spend(
            {
                "date": today,
                "spent_today": 9000,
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
                    "daily": 10000,
                    "per_cycle": 2000,
                    "action": "pause",
                },
            }

        with patch("plate_core.autonomy.load_plate_config", return_value=_Cfg()):
            # review-discussions dry_run est is small (750) < remaining 1000,
            # so est-exceeds-remaining would NOT fire — would_pause must hard-block.
            out = run_scheduled_op(
                "review-discussions",
                dry_run=True,
                risk_tolerance="off",
                base_dir=self.base,
                record_ledger=False,
                use_live_budget=True,
            )

        self.assertFalse(out["ok"], out)
        self.assertTrue(out["blocked"])
        self.assertIn("budget", out.get("error") or "")
        self.assertTrue(out.get("would_pause_next_cycle"))
        self.assertEqual(out.get("budget_remaining"), 1000)
        self.assertEqual(out.get("budget_pressure"), "critical")

    def test_budget_allows_when_remaining_sufficient_no_charge(self):
        est = estimate_op_cost("scheduled-refactor", dry_run=True)["estimated_tokens"]
        out = run_scheduled_op(
            "scheduled-refactor",
            dry_run=True,
            risk_tolerance="medium",
            base_dir=self.base,
            record_ledger=False,
            budget_remaining=est + 1000,
            use_live_budget=False,
        )
        self.assertTrue(out["ok"])
        self.assertEqual(out.get("budget_remaining"), est + 1000)
        self.assertIn("cost_estimate_tokens", out)
        self.assertNotIn("budget_charge", out)

    def test_dry_run_never_charges_live_budget(self):
        """dry_run previews must not deplete durable spend even with use_live_budget."""
        from plate_core.autonomy import load_budget_spend, save_budget_spend
        from plate_core.ledger import list_decisions

        bdir = self.base / "budget"
        bdir.mkdir(parents=True, exist_ok=True)
        save_budget_spend(
            {
                "date": __import__("datetime")
                .datetime.now(__import__("datetime").timezone.utc)
                .date()
                .isoformat(),
                "spent_today": 100,
                "spent_this_cycle": 0,
                "spent_usd_today": 0.0,
            },
            base_dir=bdir,
        )
        root_before = int((load_budget_spend() or {}).get("spent_today") or 0)
        root_ledger = len(list_decisions(limit=500))
        out = run_scheduled_op(
            "scheduled-refactor",
            dry_run=True,
            risk_tolerance="medium",
            base_dir=self.base,
            record_ledger=True,
            use_live_budget=True,
        )
        self.assertTrue(out["ok"])
        self.assertNotIn("budget_charge", out)
        self.assertTrue(
            any("skipped budget charge" in n for n in (out.get("notes") or []))
        )
        local = load_budget_spend(base_dir=bdir)
        self.assertEqual(int(local.get("spent_today") or 0), 100)
        self.assertEqual(
            int((load_budget_spend() or {}).get("spent_today") or 0), root_before
        )
        # Ledger isolated under base_dir/ledger
        local_led = list_decisions(limit=20, base_dir=self.base / "ledger")
        self.assertTrue(any(x.get("id") == out.get("ledger_id") for x in local_led))
        self.assertEqual(len(list_decisions(limit=500)), root_ledger)

    def test_live_apply_charges_isolated_budget(self):
        """Non-dry_run charge stays under base_dir/budget, not repo root."""
        from plate_core.autonomy import load_budget_spend

        root_before = int((load_budget_spend() or {}).get("spent_today") or 0)
        est = estimate_op_cost("scheduled-refactor", dry_run=False)["estimated_tokens"]
        out = run_scheduled_op(
            "scheduled-refactor",
            dry_run=False,
            risk_tolerance="medium",
            approved=True,
            base_dir=self.base,
            record_ledger=False,
            budget_remaining=est + 5000,
            use_live_budget=True,
            dispatch_fleet=False,
        )
        self.assertTrue(out["ok"], out)
        self.assertIn("budget_charge", out)
        self.assertTrue((out.get("budget_charge") or {}).get("ok"))
        local = load_budget_spend(base_dir=self.base / "budget")
        self.assertEqual(int(local.get("spent_today") or 0), est)
        self.assertEqual(
            int((load_budget_spend() or {}).get("spent_today") or 0), root_before
        )

    def test_plan_includes_cost_estimate(self):
        p = plan_op("scheduled-refactor")
        self.assertTrue(p["ok"])
        self.assertIn("cost_estimate", p)
        self.assertGreater(p["cost_estimate"]["estimated_tokens"], 0)

    def test_status_includes_budget_fields(self):
        st = scheduled_ops_status(
            risk_tolerance="medium",
            base_dir=self.base,
            include_budget=True,
        )
        self.assertIn("budget_remaining_tokens", st)
        # Runnable items carry estimates
        for row in st.get("runnable_at_tolerance") or []:
            self.assertIn("estimated_tokens_dry_run", row)

    def test_status_hydrates_budget_under_base_dir(self):
        """base_dir status must read base_dir/budget and expose would_pause_next_cycle."""
        from unittest.mock import patch

        from plate_core.autonomy import save_budget_spend

        bdir = self.base / "budget"
        today = (
            __import__("datetime")
            .datetime.now(__import__("datetime").timezone.utc)
            .date()
            .isoformat()
        )
        save_budget_spend(
            {
                "date": today,
                "spent_today": 0,
                "spent_this_cycle": 0,
                "spent_usd_today": 0.0,
            },
            base_dir=bdir,
        )

        class _Cfg:
            autonomy = {
                "enabled": True,
                "risk_tolerance": "medium",
                "token_budget": {
                    "daily": 10000,
                    "per_cycle": 2000,
                    "action": "pause",
                },
            }

        with patch("plate_core.autonomy.load_plate_config", return_value=_Cfg()):
            st = scheduled_ops_status(
                risk_tolerance="medium",
                base_dir=self.base,
                include_budget=True,
            )
        self.assertEqual(st.get("budget_remaining_tokens"), 10000)
        self.assertEqual(st.get("budget_pressure"), "ok")
        self.assertIn("would_pause_next_cycle", st)
        self.assertFalse(st.get("would_pause_next_cycle"))


class TestScheduledOpsSurfaceShadowAck881(unittest.TestCase):
    """#881: CLI/MCP must expose shadow_ack for live high-impact runs."""

    def test_cli_parser_has_shadow_ack(self):
        from plate_core.cli import build_parser

        p = build_parser()
        # parse scheduled-ops --run with --shadow-ack
        ns = p.parse_args(
            [
                "scheduled-ops",
                "--run",
                "deploy-production",
                "--apply",
                "--approved",
                "--shadow-ack",
                "shad-test-id",
            ]
        )
        self.assertEqual(ns.run, "deploy-production")
        self.assertTrue(ns.apply)
        self.assertTrue(ns.approved)
        self.assertEqual(ns.shadow_ack, "shad-test-id")

    def test_mcp_tool_schema_includes_shadow_ack(self):
        import json
        from pathlib import Path

        # Schema is embedded in mcp_server module source; assert property present.
        src = Path("src/plate_core/mcp_server.py").read_text(encoding="utf-8")
        self.assertIn("plate_scheduled_op_run", src)
        self.assertIn('"shadow_ack"', src)
        # Handler must pass the kwarg through
        self.assertIn("shadow_ack=args.get(\"shadow_ack\")", src)


def _mp_second_live_start(base_str: str, q: Any) -> None:
    from plate_core.scheduled_ops import run_scheduled_op as _run

    out = _run(
        "scheduled-refactor",
        dry_run=False,
        risk_tolerance="medium",
        approved=True,
        base_dir=Path(base_str),
        record_ledger=False,
        budget_remaining=100_000,
        use_live_budget=False,
        dispatch_fleet=False,
    )
    q.put(bool(out.get("ok")))


def _write_runs_store(base: Path, runs: list[dict], last_run_by_op: dict | None = None) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    path = base / RUNS_FILE
    payload = {
        "version": 1,
        "runs": runs,
        "last_run_by_op": last_run_by_op or {},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class TestScheduledOpStateMachine1377(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_running_run_expires_to_failed_after_lease(self):
        past = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        _write_runs_store(
            self.base,
            [
                {
                    "id": "sop-expired",
                    "op_id": "scheduled-refactor",
                    "status": "running",
                    "dry_run": False,
                    "lease_until": past,
                    "created_at": past,
                    "updated_at": past,
                    "notes": [],
                    "metadata": {},
                    "packet": {},
                }
            ],
        )
        rows = list_op_runs(base_dir=self.base)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "failed")
        self.assertTrue(rows[0].get("completed_at"))

    def test_new_run_supersedes_previous_blocked_run(self):
        blocked = run_scheduled_op(
            "deploy-production",
            dry_run=True,
            risk_tolerance="high",
            approved=False,
            base_dir=self.base,
            record_ledger=False,
            use_live_budget=False,
        )
        self.assertFalse(blocked["ok"])
        blocked_id = blocked["run"]["id"]
        second = run_scheduled_op(
            "deploy-production",
            dry_run=False,
            risk_tolerance="high",
            approved=False,
            base_dir=self.base,
            record_ledger=False,
            use_live_budget=False,
            dispatch_fleet=False,
        )
        self.assertFalse(second["ok"])
        by_id = {r["id"]: r for r in list_op_runs(base_dir=self.base, limit=20)}
        self.assertEqual(by_id[blocked_id]["status"], "superseded")
        self.assertEqual(by_id[second["run"]["id"]]["status"], "blocked")

    def test_complete_rejects_unknown_and_terminal(self):
        preview = run_scheduled_op(
            "scheduled-refactor",
            dry_run=True,
            risk_tolerance="medium",
            base_dir=self.base,
            record_ledger=False,
            use_live_budget=False,
        )
        run_id = preview["run"]["id"]
        bad = complete_op_run(run_id, status="ok", base_dir=self.base)
        self.assertFalse(bad["ok"])
        self.assertIn("unknown", bad["error"])
        again = complete_op_run(run_id, status="done", base_dir=self.base)
        self.assertTrue(again["ok"])
        self.assertTrue(again.get("already"))

    def test_second_live_start_of_same_op_refused_while_lease_held(self):
        first = run_scheduled_op(
            "scheduled-refactor",
            dry_run=False,
            risk_tolerance="medium",
            approved=True,
            base_dir=self.base,
            record_ledger=False,
            budget_remaining=100_000,
            use_live_budget=False,
            dispatch_fleet=False,
        )
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["run"]["status"], "running")
        second = run_scheduled_op(
            "scheduled-refactor",
            dry_run=False,
            risk_tolerance="medium",
            approved=True,
            base_dir=self.base,
            record_ledger=False,
            budget_remaining=100_000,
            use_live_budget=False,
            dispatch_fleet=False,
        )
        self.assertFalse(second["ok"])
        self.assertEqual(second.get("existing_run_id"), first["run"]["id"])
        err_blob = f"{second.get('error') or ''} {second.get('reason') or ''}".lower()
        self.assertTrue("lease" in err_blob or "live run" in err_blob)
        self.assertEqual(
            len(
                [
                    r
                    for r in list_op_runs(base_dir=self.base)
                    if r.get("status") == "running"
                ]
            ),
            1,
        )

    def test_feed_excludes_superseded_and_expired(self):
        now = datetime.now(timezone.utc)
        past = (now - timedelta(hours=1)).isoformat()
        future = (now + timedelta(hours=1)).isoformat()
        _write_runs_store(
            self.base,
            [
                {
                    "id": "sop-super",
                    "op_id": "scheduled-refactor",
                    "status": "superseded",
                    "dry_run": True,
                    "created_at": past,
                    "updated_at": past,
                    "notes": [],
                    "metadata": {},
                    "packet": {},
                },
                {
                    "id": "sop-exp",
                    "op_id": "scheduled-refactor",
                    "status": "running",
                    "dry_run": False,
                    "lease_until": past,
                    "created_at": past,
                    "updated_at": past,
                    "notes": [],
                    "metadata": {},
                    "packet": {},
                },
                {
                    "id": "sop-active",
                    "op_id": "review-discussions",
                    "status": "blocked",
                    "dry_run": True,
                    "created_at": now.isoformat(),
                    "updated_at": now.isoformat(),
                    "notes": ["gate"],
                    "metadata": {},
                    "packet": {},
                },
                {
                    "id": "sop-live",
                    "op_id": "implement-epic-slice",
                    "status": "running",
                    "dry_run": False,
                    "lease_until": future,
                    "created_at": now.isoformat(),
                    "updated_at": now.isoformat(),
                    "notes": [],
                    "metadata": {},
                    "packet": {},
                },
            ],
        )
        feed_ids = {i["id"] for i in ops_feed_items(limit=20, base_dir=self.base)}
        self.assertIn("sop-active", feed_ids)
        self.assertIn("sop-live", feed_ids)
        self.assertNotIn("sop-super", feed_ids)
        self.assertNotIn("sop-exp", feed_ids)

    def test_last_run_by_op_semantics_consistent(self):
        blocked = run_scheduled_op(
            "deploy-production",
            dry_run=True,
            risk_tolerance="high",
            approved=False,
            base_dir=self.base,
            record_ledger=False,
            use_live_budget=False,
        )
        self.assertFalse(blocked["ok"])
        self.assertNotIn("deploy-production", last_runs(self.base))
        good = run_scheduled_op(
            "scheduled-refactor",
            dry_run=True,
            risk_tolerance="medium",
            base_dir=self.base,
            record_ledger=False,
            use_live_budget=False,
        )
        self.assertTrue(good["ok"])
        lr = last_runs(self.base)
        self.assertEqual(lr["scheduled-refactor"]["run_id"], good["run"]["id"])
        self.assertEqual(lr["scheduled-refactor"]["status"], "done")
        # Completing to cancelled updates last_run; completing blocked stays skipped on create.
        live = run_scheduled_op(
            "implement-epic-slice",
            dry_run=False,
            risk_tolerance="medium",
            approved=True,
            base_dir=self.base,
            record_ledger=False,
            budget_remaining=50_000,
            use_live_budget=False,
            dispatch_fleet=False,
        )
        self.assertTrue(live["ok"], live)
        done = complete_op_run(
            live["run"]["id"], status="cancelled", base_dir=self.base
        )
        self.assertTrue(done["ok"], done)
        self.assertEqual(
            last_runs(self.base)["implement-epic-slice"]["status"], "cancelled"
        )

    def test_legacy_running_without_lease_is_reaped(self):
        past = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        _write_runs_store(
            self.base,
            [
                {
                    "id": "sop-legacy",
                    "op_id": "scheduled-refactor",
                    "status": "running",
                    "dry_run": False,
                    "created_at": past,
                    "updated_at": past,
                    "notes": [],
                    "metadata": {},
                    "packet": {},
                }
            ],
        )
        rows = list_op_runs(base_dir=self.base)
        self.assertEqual(rows[0]["status"], "failed")
        self.assertEqual(last_runs(self.base)["scheduled-refactor"]["status"], "failed")

    def test_unparsable_and_naive_lease_do_not_break_store(self):
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime(
            "%Y-%m-%dT%H:%M:%S"
        )
        _write_runs_store(
            self.base,
            [
                {
                    "id": "sop-bad",
                    "op_id": "scheduled-refactor",
                    "status": "running",
                    "dry_run": False,
                    "lease_until": "soon",
                    "created_at": past,
                    "updated_at": past,
                    "notes": [],
                    "metadata": {},
                    "packet": {},
                },
                {
                    "id": "sop-naive",
                    "op_id": "review-discussions",
                    "status": "running",
                    "dry_run": False,
                    "lease_until": past,
                    "created_at": past,
                    "updated_at": past,
                    "notes": [],
                    "metadata": {},
                    "packet": {},
                },
            ],
        )
        rows = {r["id"]: r for r in list_op_runs(base_dir=self.base, limit=10)}
        self.assertEqual(rows["sop-bad"]["status"], "failed")
        self.assertEqual(rows["sop-naive"]["status"], "failed")
        self.assertTrue(ops_feed_items(limit=5, base_dir=self.base) == [])

    def test_renew_op_run_lease_extends_active_run(self):
        live = run_scheduled_op(
            "scheduled-refactor",
            dry_run=False,
            risk_tolerance="medium",
            approved=True,
            base_dir=self.base,
            record_ledger=False,
            budget_remaining=100_000,
            use_live_budget=False,
            dispatch_fleet=False,
        )
        self.assertTrue(live["ok"], live)
        rid = live["run"]["id"]
        before = live["run"]["lease_until"]
        renewed = renew_op_run_lease(rid, extend_sec=7200, base_dir=self.base)
        self.assertTrue(renewed["ok"], renewed)
        self.assertNotEqual(renewed.get("lease_until"), before)

    def test_late_complete_after_lease_expiry_records_note(self):
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        _write_runs_store(
            self.base,
            [
                {
                    "id": "sop-late",
                    "op_id": "scheduled-refactor",
                    "status": "failed",
                    "dry_run": False,
                    "lease_until": past,
                    "created_at": past,
                    "updated_at": past,
                    "completed_at": past,
                    "notes": ["lease expired at " + past],
                    "metadata": {"lease_reaped": True, "lease_reaped_at": past},
                    "packet": {},
                }
            ],
        )
        late = complete_op_run(
            "sop-late", status="done", note="finished anyway", base_dir=self.base
        )
        self.assertFalse(late["ok"])
        self.assertTrue(late.get("late_completion_recorded"))
        self.assertIn("lease expired", late["error"])
        notes = late["run"]["notes"]
        self.assertTrue(
            any(n.startswith("late completion (status='done'):") for n in notes)
        )
        self.assertTrue(any("finished anyway" in n for n in notes))
        again = complete_op_run("sop-late", status="done", base_dir=self.base)
        self.assertTrue(again.get("already_recorded"))
        self.assertEqual(
            sum(1 for n in again["run"]["notes"] if "late completion" in n),
            1,
        )

    def test_renew_never_shortens_active_lease(self):
        future = (datetime.now(timezone.utc) + timedelta(hours=10)).isoformat()
        _write_runs_store(
            self.base,
            [
                {
                    "id": "sop-long",
                    "op_id": "scheduled-refactor",
                    "status": "running",
                    "dry_run": False,
                    "lease_until": future,
                    "created_at": future,
                    "updated_at": future,
                    "notes": [],
                    "metadata": {},
                    "packet": {},
                }
            ],
        )
        renewed = renew_op_run_lease(
            "sop-long", extend_sec=60, base_dir=self.base
        )
        self.assertTrue(renewed["ok"], renewed)
        self.assertEqual(renewed.get("lease_until"), future)

    def test_renew_extend_sec_validation(self):
        live = run_scheduled_op(
            "scheduled-refactor",
            dry_run=False,
            risk_tolerance="medium",
            approved=True,
            base_dir=self.base,
            record_ledger=False,
            budget_remaining=100_000,
            use_live_budget=False,
            dispatch_fleet=False,
        )
        rid = live["run"]["id"]
        for bad in (-1, MAX_RENEW_EXTEND_SEC + 1, 10**13):
            out = renew_op_run_lease(rid, extend_sec=bad, base_dir=self.base)
            self.assertFalse(out["ok"], bad)
            self.assertIn("extend_sec", out.get("error", "") + str(out.get("extend_sec", "")))
        bad_type = renew_op_run_lease(rid, extend_sec="abc", base_dir=self.base)
        self.assertFalse(bad_type["ok"])
        self.assertIn("integer", bad_type["error"])

    def test_renew_on_reaped_run_returns_lease_expired(self):
        past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        _write_runs_store(
            self.base,
            [
                {
                    "id": "sop-reap",
                    "op_id": "scheduled-refactor",
                    "status": "running",
                    "dry_run": False,
                    "lease_until": past,
                    "created_at": past,
                    "updated_at": past,
                    "notes": [],
                    "metadata": {},
                    "packet": {},
                }
            ],
        )
        list_op_runs(base_dir=self.base)
        out = renew_op_run_lease("sop-reap", extend_sec=120, base_dir=self.base)
        self.assertFalse(out["ok"])
        self.assertTrue(out.get("lease_expired"))

    def test_late_complete_not_for_explicit_failure(self):
        live = run_scheduled_op(
            "scheduled-refactor",
            dry_run=False,
            risk_tolerance="medium",
            approved=True,
            base_dir=self.base,
            record_ledger=False,
            budget_remaining=100_000,
            use_live_budget=False,
            dispatch_fleet=False,
        )
        rid = live["run"]["id"]
        failed = complete_op_run(
            rid, status="failed", note="boom", base_dir=self.base
        )
        self.assertTrue(failed["ok"], failed)
        late = complete_op_run(rid, status="done", base_dir=self.base)
        self.assertFalse(late["ok"])
        self.assertNotIn("lease_expired", late)
        self.assertFalse(late.get("late_completion_recorded"))

    def test_reaped_completed_at_matches_lease_end(self):
        past = datetime(2020, 6, 1, 12, 0, tzinfo=timezone.utc)
        past_iso = past.isoformat()
        _write_runs_store(
            self.base,
            [
                {
                    "id": "sop-at",
                    "op_id": "scheduled-refactor",
                    "status": "running",
                    "dry_run": False,
                    "lease_until": past_iso,
                    "created_at": past_iso,
                    "updated_at": past_iso,
                    "notes": [],
                    "metadata": {},
                    "packet": {},
                }
            ],
        )
        rows = list_op_runs(base_dir=self.base)
        self.assertEqual(rows[0]["status"], "failed")
        self.assertEqual(rows[0]["completed_at"], past_iso)

    def test_legacy_future_anchor_clamped_on_backfill(self):
        future = (datetime.now(timezone.utc) + timedelta(days=365 * 10)).isoformat()
        _write_runs_store(
            self.base,
            [
                {
                    "id": "sop-skew",
                    "op_id": "scheduled-refactor",
                    "status": "running",
                    "dry_run": False,
                    "created_at": future,
                    "updated_at": future,
                    "notes": [],
                    "metadata": {},
                    "packet": {},
                }
            ],
        )
        rows = list_op_runs(base_dir=self.base, limit=5)
        end = datetime.fromisoformat(rows[0]["lease_until"])
        self.assertLess(end, datetime.now(timezone.utc) + timedelta(hours=6))

    def test_dry_run_does_not_supersede_blocked_attempt(self):
        blocked = run_scheduled_op(
            "deploy-production",
            dry_run=False,
            risk_tolerance="high",
            approved=False,
            base_dir=self.base,
            record_ledger=False,
            use_live_budget=False,
            dispatch_fleet=False,
        )
        self.assertFalse(blocked["ok"])
        blocked_id = blocked["run"]["id"]
        dry = run_scheduled_op(
            "deploy-production",
            dry_run=True,
            risk_tolerance="high",
            approved=True,
            base_dir=self.base,
            record_ledger=False,
            use_live_budget=False,
        )
        self.assertTrue(dry["ok"], dry)
        by_id = {r["id"]: r for r in list_op_runs(base_dir=self.base, limit=10)}
        self.assertEqual(by_id[blocked_id]["status"], "blocked")

    def test_list_op_runs_read_does_not_create_missing_store(self):
        missing = self.base / "no-store"
        list_op_runs(base_dir=missing, limit=5)
        self.assertFalse((missing / RUNS_FILE).exists())

    def test_list_op_runs_newest_first(self):
        _write_runs_store(
            self.base,
            [
                {
                    "id": "sop-old",
                    "op_id": "scheduled-refactor",
                    "status": "superseded",
                    "dry_run": True,
                    "created_at": "2020-01-01T00:00:00+00:00",
                    "updated_at": "2020-01-01T00:00:00+00:00",
                    "notes": [],
                    "metadata": {},
                    "packet": {},
                },
                {
                    "id": "sop-new",
                    "op_id": "scheduled-refactor",
                    "status": "done",
                    "dry_run": True,
                    "created_at": "2026-01-01T00:00:00+00:00",
                    "updated_at": "2026-01-01T00:00:00+00:00",
                    "notes": [],
                    "metadata": {},
                    "packet": {},
                },
            ],
        )
        rows = list_op_runs(base_dir=self.base, limit=1)
        self.assertEqual(rows[0]["id"], "sop-new")

    def test_multiprocess_second_live_start_refused(self):
        import multiprocessing as mp

        start = run_scheduled_op(
            "scheduled-refactor",
            dry_run=False,
            risk_tolerance="medium",
            approved=True,
            base_dir=self.base,
            record_ledger=False,
            budget_remaining=100_000,
            use_live_budget=False,
            dispatch_fleet=False,
        )
        self.assertTrue(start["ok"], start)

        ctx = mp.get_context("spawn")
        q: mp.Queue = ctx.Queue()
        proc = ctx.Process(target=_mp_second_live_start, args=(str(self.base), q))
        proc.start()
        proc.join(timeout=120)
        self.assertEqual(proc.exitcode, 0)
        self.assertFalse(q.get_nowait())


if __name__ == "__main__":
    unittest.main()
