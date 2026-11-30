import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from plate_core.cli import _post_watch_cap_pause, main
from plate_core.pr_babysit import BabysitReport
from plate_core.bootstrap import BootstrapAction, BootstrapReport
from plate_core.epics import EpicStatusReport, EpicSummary
from plate_core.features import FeatureFlag, FeatureReport
from plate_core.health import HealthReport
from plate_core.migration import generate_migration_plan, apply_migration_plan
from plate_core.pr_watch_caps import CAP_NOTE_MARKER, CapLedger, WatchCaps, save_ledger


class CliTests(unittest.TestCase):
    @patch("plate_core.cli.get_health")
    def test_health_json_output(self, mock_get_health):
        mock_get_health.return_value = HealthReport(
            repo="akasper/plate_core",
            label_coverage_ok=True,
            missing_labels=[],
            binary_artifacts_tracked=0,
            branch_protection_enabled=True,
            open_epic_count=2,
            status="pass",
            goals_page_present=True,
            open_question_count=1,
            plate_config_present=False,
            plate_config_valid=False,
            curiosity_answers_present=False,
        )
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["health", "--repo", "akasper/plate_core", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue().strip())
        self.assertEqual(payload["repo"], "akasper/plate_core")
        self.assertEqual(payload["status"], "pass")

    @patch("plate_core.cli.get_health")
    def test_health_json_exits_one_when_adoption_incomplete(self, mock_get_health):
        mock_get_health.return_value = HealthReport(
            repo="akasper/plate_core",
            label_coverage_ok=True,
            missing_labels=[],
            binary_artifacts_tracked=0,
            branch_protection_enabled=True,
            open_epic_count=1,
            status="fail",
            goals_page_present=True,
            open_question_count=3,
            plate_config_present=True,
            plate_config_valid=True,
            adoption_complete=False,
        )
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["health", "--repo", "akasper/plate_core", "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(out.getvalue().strip())
        self.assertFalse(payload["adoption_complete"])

    @patch("plate_core.cli.get_epic_status")
    def test_epic_status_json_output(self, mock_get_epic_status):
        mock_get_epic_status.return_value = EpicStatusReport(
            repo="akasper/plate_core",
            open_epic_count=1,
            epics=[
                EpicSummary(
                    epic_label="Epic: plate-core-v1",
                    epic_issue_number=4,
                    epic_issue_title="v1 epic",
                    epic_issue_state="open",
                    open_child_issues=5,
                    closed_child_issues=3,
                )
            ],
        )
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["epic", "status", "--repo", "akasper/plate_core", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue().strip())
        self.assertEqual(payload["repo"], "akasper/plate_core")
        self.assertEqual(payload["open_epic_count"], 1)
        self.assertEqual(payload["epics"][0]["epic_label"], "Epic: plate-core-v1")

    @patch("plate_core.cli.get_features")
    def test_features_json_output(self, mock_get_features):
        mock_get_features.return_value = FeatureReport(
            repo="akasper/plate_core",
            features=[FeatureFlag(name="copilot-plugin-root", enabled=True, evidence=".plugin/plugin.json")],
        )
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["features", "--repo", "akasper/plate_core", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue().strip())
        self.assertEqual(payload["repo"], "akasper/plate_core")
        self.assertEqual(payload["features"][0]["name"], "copilot-plugin-root")

    @patch("plate_core.cli.run_bootstrap")
    def test_bootstrap_json_output(self, mock_run_bootstrap):
        mock_run_bootstrap.return_value = BootstrapReport(
            repo="akasper/plate_core",
            apply_mode=False,
            actions=[BootstrapAction(name="enable-wiki", state="planned", detail="Set has_wiki=true")],
        )
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["bootstrap", "--repo", "akasper/plate_core", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue().strip())
        self.assertEqual(payload["repo"], "akasper/plate_core")
        self.assertEqual(payload["actions"][0]["name"], "enable-wiki")

    @patch("plate_core.cli.run_bootstrap")
    def test_bootstrap_json_error_output(self, mock_run_bootstrap):
        mock_run_bootstrap.side_effect = RuntimeError("boom")
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["bootstrap", "--repo", "akasper/plate_core", "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(out.getvalue().strip())
        self.assertEqual(payload["error"], "boom")

    def test_config_show_json_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["config", "show", "--repo-root", tmp, "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue().strip())
            self.assertFalse(payload["present"])
            self.assertEqual(payload["source"], "defaults")
            self.assertEqual(payload["resolved_version"], "1.4")

    def test_config_init_json_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["config", "init", "--repo-root", tmp, "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue().strip())
            self.assertTrue(payload["present"])
            self.assertTrue((Path(tmp) / ".plate").exists())
            self.assertEqual(payload["resolved_version"], "1.4")

    def test_config_validate_invalid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".plate").write_text("{not-json", encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["config", "validate", "--repo-root", tmp, "--json"])
            self.assertEqual(code, 1)
            payload = json.loads(out.getvalue().strip())
            self.assertFalse(payload["valid"])

    def test_config_upgrade_json_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".plate").write_text(
                json.dumps(
                    {
                        "version": "1.0",
                        "methodology": {"marker_prefix": "PLATES-CORE"},
                        "extensions": {"enabled": True, "installed": {"release-track-management": True}},
                        "overrides": {},
                    }
                ),
                encoding="utf-8",
            )
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["config", "upgrade", "--repo-root", tmp, "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue().strip())
            self.assertTrue(payload["changed"])
            self.assertFalse(payload["applied"])
            self.assertEqual(payload["current_version"], "1.4")

    def test_agents_json_output(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["agents", "list", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue().strip())
        self.assertEqual(len(payload["agents"]), 29)
        self.assertEqual(payload["agents"][0]["id"], "project-manager")

    def test_context_list_json_output(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["context", "list", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue().strip())
        self.assertGreaterEqual(len(payload["contexts"]), 6)
        self.assertEqual(payload["contexts"][0]["id"], "process")

    def test_context_show_json_output(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["context", "show", "release-targeting", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue().strip())
        self.assertEqual(payload["id"], "release-targeting")
        self.assertIn("gh plate release status", payload["machine_surfaces"])

    def test_agent_show_json_output(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["agents", "show", "research-agent", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue().strip())
        self.assertEqual(payload["id"], "research-agent")
        self.assertIn("research-synthesis", payload["primary_skill_ids"])

    def test_skills_json_output(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["skills", "list", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue().strip())
        self.assertGreaterEqual(len(payload["skills"]), 18)
        self.assertEqual(payload["skills"][0]["id"], "crud-projects")

    @patch("plate_core.cli.babysit_pr")
    def test_pr_babysit_json_output(self, mock_babysit):
        mock_babysit.return_value = BabysitReport(
            repo="akasper/plate",
            pr_number=112,
            detected_threads=2,
            actionable_threads=1,
            trigger_comment_posted=True,
            trigger_comment_url="https://github.com/akasper/plate/pull/112#issuecomment-1",
        )
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["pr", "babysit", "112", "--repo", "akasper/plate", "--json", "--act"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue().strip())
        self.assertEqual(payload["pr_number"], 112)
        self.assertTrue(payload["trigger_comment_posted"])

    @patch("plate_core.cli.clear_babysit_watch_pid")
    @patch("plate_core.cli.sleep_until_watch_interval")
    @patch("plate_core.cli.pid_is_alive", return_value=True)
    @patch("plate_core.cli.GhClient")
    @patch("plate_core.cli.WatchCaps", return_value=WatchCaps(max_wakes=1, max_hours=12))
    @patch("plate_core.cli.caps_path")
    @patch("plate_core.cli.claim_babysit_watch")
    @patch("plate_core.cli.resolve_repo", return_value="owner/repo")
    @patch("plate_core.cli.babysit_pr")
    def test_pr_babysit_watch_enforces_cap_and_reports_status(
        self,
        mock_babysit,
        _mock_resolve_repo,
        mock_claim,
        mock_caps_path,
        _mock_caps,
        mock_gh,
        _mock_pid_alive,
        mock_sleep,
        _mock_clear_pid,
    ):
        with tempfile.TemporaryDirectory() as directory:
            ledger_path = Path(directory) / "watch.caps.json"
            mock_caps_path.return_value = ledger_path
            save_ledger(
                ledger_path,
                CapLedger(
                    started_at="2026-10-07T00:00:00+00:00",
                    wakes=10,
                    paused_reason="max wakes reached (10)",
                ),
            )
            mock_claim.return_value = {
                "claimed": True,
                "pidfile": str(Path(directory) / "watch.pid"),
                "pid": 123,
                "ppid": 456,
            }
            mock_babysit.return_value = BabysitReport(
                repo="owner/repo",
                pr_number=42,
                detected_threads=0,
                actionable_threads=0,
                trigger_comment_posted=False,
            )
            gh = mock_gh.return_value
            gh.api.side_effect = [
                {"state": "OPEN"},
                [],
                {"html_url": "https://github.com/owner/repo/pull/42#issuecomment-1"},
            ]
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(
                    ["pr", "babysit", "42", "--repo", "owner/repo", "--watch", "--reset-caps", "--json"]
                )

            self.assertEqual(code, 0)
            self.assertEqual(mock_babysit.call_count, 1)
            mock_sleep.assert_not_called()
            self.assertEqual(gh.api.call_count, 3)
            self.assertTrue(ledger_path.is_file())
            self.assertEqual(json.loads(ledger_path.read_text())["wakes"], 1)
            self.assertIn("<!-- plate-babysit-cap -->", gh.api.call_args_list[-1].kwargs["fields"]["body"])
            lines = [json.loads(line) for line in out.getvalue().splitlines()]
            self.assertEqual(lines[0]["watch_caps"], "wakes 1/1, 0h/12h")
            self.assertIn("max wakes", lines[1]["paused_reason"])
            self.assertTrue(lines[1]["pause_comment_posted"])

            status_out = io.StringIO()
            with patch("plate_core.cli.caps_path", return_value=ledger_path), patch(
                "plate_core.cli.resolve_repo", return_value="owner/repo"
            ), redirect_stdout(status_out):
                status_code = main(["pr", "babysit", "42", "--repo", "owner/repo", "--status", "--json"])
            self.assertEqual(status_code, 0)
            status = json.loads(status_out.getvalue())
            self.assertEqual(status["wakes"], 1)
            self.assertIn("wakes 1/1", status["status"])
            self.assertIn("max wakes", status["paused_reason"])

    def test_cap_pause_searches_later_comment_pages_for_the_marker(self):
        ledger = CapLedger(
            started_at="2026-10-07T00:00:00+00:00",
            wakes=10,
            paused_reason="max wakes reached (10)",
        )
        page_one = [{"body": "noise"} for _ in range(100)]
        page_two = [{"body": f"{CAP_NOTE_MARKER}\nalready posted"}]
        gh = Mock()
        gh.api.side_effect = [page_one, page_two]
        with tempfile.TemporaryDirectory() as directory:
            ledger_path = Path(directory) / "watch.caps.json"
            with patch("plate_core.cli.GhClient", return_value=gh):
                url = _post_watch_cap_pause(
                    "owner/repo",
                    42,
                    ledger.paused_reason,
                    ledger,
                    WatchCaps(),
                    ledger_path,
                )
            self.assertIsNone(url)
            self.assertTrue(ledger.cap_note_posted)
            self.assertTrue(json.loads(ledger_path.read_text(encoding="utf-8"))["cap_note_posted"])
        self.assertEqual(gh.api.call_count, 2)
        self.assertIn("page=2", gh.api.call_args_list[1].args[0])

    def test_cap_pause_skips_lookup_when_ledger_records_the_note(self):
        ledger = CapLedger(
            started_at="2026-10-07T00:00:00+00:00",
            wakes=10,
            paused_reason="max wakes reached (10)",
            cap_note_posted=True,
        )
        with patch("plate_core.cli.GhClient") as mock_client:
            url = _post_watch_cap_pause(
                "owner/repo",
                42,
                ledger.paused_reason,
                ledger,
                WatchCaps(),
                Path("unused.caps.json"),
            )
        self.assertIsNone(url)
        mock_client.assert_not_called()

    def test_watch_rejects_non_positive_cap_flags(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = main(["pr", "babysit", "42", "--watch", "--max-wakes", "0"])
        self.assertEqual(code, 2)
        self.assertIn("--max-wakes", err.getvalue())

    @patch("plate_core.cli.clear_babysit_watch_pid")
    @patch("plate_core.cli.sleep_until_watch_interval", return_value=True)
    @patch("plate_core.cli.pid_is_alive", side_effect=[True, False])
    @patch("plate_core.cli.GhClient")
    @patch("plate_core.cli.caps_path")
    @patch("plate_core.cli.claim_babysit_watch")
    @patch("plate_core.cli.resolve_repo", return_value="owner/repo")
    @patch("plate_core.cli.babysit_pr")
    def test_watch_caps_follow_cli_flags(
        self,
        mock_babysit,
        _mock_resolve_repo,
        mock_claim,
        mock_caps_path,
        mock_gh,
        _mock_pid_alive,
        _mock_sleep,
        _mock_clear_pid,
    ):
        with tempfile.TemporaryDirectory() as directory:
            ledger_path = Path(directory) / "watch.caps.json"
            mock_caps_path.return_value = ledger_path
            mock_claim.return_value = {
                "claimed": True,
                "pidfile": str(Path(directory) / "watch.pid"),
                "pid": 123,
                "ppid": 456,
            }
            mock_babysit.return_value = BabysitReport(
                repo="owner/repo",
                pr_number=42,
                detected_threads=0,
                actionable_threads=0,
                trigger_comment_posted=False,
            )
            mock_gh.return_value.api.return_value = {"state": "OPEN"}
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(
                    [
                        "pr",
                        "babysit",
                        "42",
                        "--repo",
                        "owner/repo",
                        "--watch",
                        "--json",
                        "--max-wakes",
                        "2",
                        "--cap-hours",
                        "4",
                    ]
                )
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue().splitlines()[0])
            self.assertEqual(payload["watch_caps"], "wakes 1/2, 0h/4h")
            saved = json.loads(ledger_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["max_wakes"], 2)
            self.assertEqual(saved["max_hours"], 4.0)

            status_out = io.StringIO()
            with redirect_stdout(status_out):
                status_code = main(["pr", "babysit", "42", "--repo", "owner/repo", "--status", "--json"])
            self.assertEqual(status_code, 0)
            status = json.loads(status_out.getvalue())
            self.assertEqual(status["max_wakes"], 2)
            self.assertEqual(status["max_hours"], 4.0)
            self.assertEqual(status["status"], "wakes 1/2, 0h/4h")

    @patch("plate_core.cli.core_cut_release")
    def test_release_cut_json_output(self, mock_core_cut):
        """First-class release cut using core (for #261)."""
        mock_core_cut.return_value = 0
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["release", "cut", "v0.1.5", "--dry-run", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(mock_core_cut.called)
        # Note: full output from core in real run; here stub verifies wiring.

    @patch("plate_core.cli.cleanup_dead_branches")
    def test_release_cleanup_branches_json_output(self, mock_cleanup):
        mock_cleanup.return_value = type(
            "CleanupReport",
            (),
            {
                "to_dict": lambda self: {
                    "repo": "owner/repo",
                    "base_branch": "main",
                    "apply": False,
                    "scanned_branches": 5,
                    "candidates": ["feature-merged"],
                    "deleted": [],
                    "failed": [],
                    "skipped_open_pr": [],
                    "skipped_not_merged": [],
                    "warnings": [],
                }
            },
        )()
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["release", "cleanup-branches", "--repo", "owner/repo", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue().strip())
        self.assertEqual(payload["repo"], "owner/repo")
        self.assertEqual(payload["candidates"], ["feature-merged"])


    @patch("plate_core.release.plan_gh_plate_sync")
    @patch("plate_core.release.ensure_next_release_issue")
    @patch("plate_core.release.set_next_release_release_window_open")
    @patch("plate_core.release.create_github_release")
    @patch("plate_core.release.fast_forward_release_branches")
    @patch("plate_core.release.perform_guarded_hard_reset")
    @patch("plate_core.release.validate_release_workspace")
    @patch("plate_core.release._load_release")
    def test_release_finalize_closes_window_before_ensure_next_issue(
        self,
        mock_load_release,
        mock_validate,
        mock_reset,
        mock_ff,
        mock_create,
        mock_set_rw,
        mock_ensure,
        mock_plan_sync,
    ):
        """#1439: close release window on the cut-cycle issue before creating the next standing Next Release."""
        repo_root = str(Path(__file__).resolve().parents[1])
        mock_validate.return_value = type(
            "R", (), {"errors": [], "release_version": "0.7.1", "repo_root": repo_root}
        )()
        mock_load_release.return_value = {
            "version": "0.7.1",
            "cut_cycle_next_release_issue": 1454,
        }
        mock_create.return_value = {"tag": "v0.7.1", "exists": True, "created": False}
        mock_ff.return_value = {"ok": True, "results": []}
        mock_set_rw.return_value = {"ok": True, "issue_number": 50}
        mock_ensure.return_value = {"created": True, "issue": {"number": 51}}
        mock_plan_sync.return_value = {"ok": True}

        order: list[str] = []

        def rw_side_effect(**kwargs):
            order.append("close_window")
            return mock_set_rw.return_value

        def ensure_side_effect(*_a, **_kw):
            order.append("ensure_next")
            return mock_ensure.return_value

        mock_set_rw.side_effect = rw_side_effect
        mock_ensure.side_effect = ensure_side_effect

        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["release", "finalize", "v0.7.1", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertEqual(order, ["close_window", "ensure_next"])
        mock_set_rw.assert_called_once()
        _rw_kwargs = mock_set_rw.call_args.kwargs
        self.assertFalse(_rw_kwargs.get("want_open", True))
        self.assertTrue(_rw_kwargs.get("dry_run"))
        self.assertEqual(_rw_kwargs.get("extra_issue_numbers"), [1454])
        mock_ensure.assert_called_once()
        self.assertTrue(mock_ensure.call_args.kwargs.get("dry_run"))
        self.assertEqual(mock_ensure.call_args.kwargs.get("predecessor_issue_number"), 1454)

    @patch("plate_core.release.validate_release_workspace")
    @patch("plate_core.release._load_release")
    @patch("plate_core.release.create_github_release")
    @patch("plate_core.release.fast_forward_release_branches")
    @patch("plate_core.release.perform_guarded_hard_reset")
    @patch("plate_core.release.ensure_next_release_issue")
    def test_release_finalize_dry_run_and_apply(
        self, mock_ensure, mock_reset, mock_ff, mock_create, mock_load, mock_validate
    ):
        """#592/#1434: finalize dry-run simulates; fast-forward on --apply; hard reset only with --force-hard-reset."""
        repo_root = str(Path(__file__).resolve().parents[1])
        mock_validate.return_value = type(
            "R", (), {"errors": [], "release_version": "0.7.1", "repo_root": repo_root}
        )()
        mock_load.return_value = {"version": "0.7.1"}
        mock_create.return_value = {"tag": "v0.7.1", "exists": True, "created": False}
        mock_ff.return_value = {"ok": True, "results": []}
        mock_reset.return_value = {"would_reset": True, "commands": []}
        mock_ensure.return_value = {"exists": True}
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["release", "finalize", "v0.7.1", "--dry-run"])
        self.assertEqual(code, 0)
        mock_create.assert_called()
        mock_ff.assert_called()
        _args, kwargs = mock_ff.call_args
        self.assertFalse(kwargs.get("apply", False))
        self.assertTrue(kwargs.get("dry_run"))
        mock_reset.assert_not_called()
        mock_ensure.assert_called_once()
        self.assertTrue(mock_ensure.call_args.kwargs.get("dry_run"))

    @patch("plate_core.release.validate_release_workspace")
    @patch("plate_core.release._load_release")
    @patch("plate_core.release.create_github_release")
    @patch("plate_core.release.fast_forward_release_branches")
    @patch("plate_core.release.perform_guarded_hard_reset")
    @patch("plate_core.release.ensure_next_release_issue")
    @patch("plate_core.release.set_next_release_release_window_open")
    @patch("plate_core.release.plan_gh_plate_sync")
    def test_release_finalize_squash_blocked_prints_recovery(
        self,
        mock_plan,
        mock_set_rw,
        mock_ensure,
        mock_reset,
        mock_ff,
        mock_create,
        mock_load_release,
        mock_validate,
    ):
        """#1455: squash-detected fast-forward failure prints exact admin recovery command."""
        repo_root = str(Path(__file__).resolve().parents[1])
        mock_validate.return_value = type(
            "R", (), {"errors": [], "release_version": "0.10.0", "repo_root": repo_root}
        )()
        mock_load_release.return_value = {"version": "0.10.0"}
        mock_create.return_value = {"tag": "v0.10.0", "exists": True}
        mock_ff.return_value = {
            "ok": False,
            "squash_merged_suspected": True,
            "recovery_command": "gh plate release finalize 0.10.0 --force-hard-reset --apply",
        }
        mock_set_rw.return_value = {"ok": True}
        mock_ensure.return_value = {"exists": True}
        mock_plan.return_value = {"ok": True}
        err = io.StringIO()
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["release", "finalize", "0.10.0", "--apply"])
        self.assertEqual(code, 1)
        self.assertIn("--force-hard-reset --apply", err.getvalue())

    @patch("plate_core.cli.get_autonomy_status")
    def test_autonomy_status_prints_pressure_and_pause(self, mock_status):
        """#634/#653: human-readable status surfaces pressure + next-cycle gate."""
        mock_status.return_value = {
            "enabled": False,
            "risk_tolerance": "off",
            "autopilot_score": 65,
            "burn_rate": 86.0,
            "budget_remaining_tokens": 7000,
            "daily_limit": 50000,
            "budget_pressure": "critical",
            "would_pause_next_cycle": True,
            "would_throttle_next_cycle": False,
            "spent_today_durable": 43000,
            "due_procedures": [],
            "throttled_actions": 0,
            "open_human_checkpoints": ["cp-1: Approve deploy"],
            "last_cycle": "2026-07-26T00:00:00+00:00",
        }
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["autonomy", "--status"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("Budget pressure: critical", text)
        self.assertIn("would_pause=True", text)
        self.assertIn("Budget remaining tokens: 7000/50000", text)
        self.assertIn("Open checkpoints: 1", text)

    def test_babysit_watch_uses_backoff_and_resets_on_report_change(self):
        reports = [
            BabysitReport("owner/repo", 123, 0, 0, False),
            BabysitReport("owner/repo", 123, 0, 0, False),
            BabysitReport("owner/repo", 123, 1, 0, False),
            BabysitReport("owner/repo", 123, 1, 0, False),
            BabysitReport("owner/repo", 123, 1, 0, False),
        ]
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("plate_core.cli.resolve_repo", return_value="owner/repo"),
            patch("plate_core.cli.caps_path", return_value=Path(directory) / "watch.caps.json"),
            patch(
                "plate_core.cli.claim_babysit_watch",
                return_value={
                    "claimed": True,
                    "pidfile": "/tmp/babysit-watch.pid",
                    "pid": 99,
                    "ppid": 100,
                },
            ),
            patch("plate_core.cli.pid_is_alive", side_effect=[True, True, True, True, True, False]),
            patch("plate_core.cli.babysit_pr", side_effect=reports),
            patch("plate_core.cli.GhClient") as mock_client,
            patch("plate_core.cli.sleep_until_watch_interval", side_effect=[True, True, True, True, True]) as sleep,
            patch("plate_core.cli.clear_babysit_watch_pid") as clear_pid,
        ):
            mock_client.return_value.api.return_value = {"state": "OPEN"}
            self.assertEqual(
                main(
                    [
                        "pr",
                        "babysit",
                        "123",
                        "--watch",
                        "--min-interval",
                        "5",
                        "--max-interval",
                        "20",
                    ]
                ),
                0,
            )

        self.assertEqual([call.args[0] for call in sleep.call_args_list], [5, 5, 5, 5, 10])
        clear_pid.assert_called_once()

    def test_babysit_watch_stops_on_closed_pr_and_clears_pidfile(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("plate_core.cli.resolve_repo", return_value="owner/repo"),
            patch("plate_core.cli.caps_path", return_value=Path(directory) / "watch.caps.json"),
            patch(
                "plate_core.cli.claim_babysit_watch",
                return_value={
                    "claimed": True,
                    "pidfile": "/tmp/babysit-watch.pid",
                    "pid": 99,
                    "ppid": 100,
                },
            ),
            patch("plate_core.cli.pid_is_alive", return_value=True),
            patch(
                "plate_core.cli.babysit_pr",
                return_value=BabysitReport("owner/repo", 123, 0, 0, False),
            ) as babysit,
            patch("plate_core.cli.GhClient") as mock_client,
            patch("plate_core.cli.sleep_until_watch_interval") as sleep,
            patch("plate_core.cli.clear_babysit_watch_pid") as clear_pid,
        ):
            mock_client.return_value.api.return_value = {"state": "CLOSED"}
            self.assertEqual(main(["pr", "babysit", "123", "--watch"]), 0)

        sleep.assert_not_called()
        babysit.assert_not_called()
        clear_pid.assert_called_once()

    def test_babysit_watch_stops_at_max_hours_with_fake_clock(self):
        class FakeClock:
            def __init__(self):
                self.current = datetime(2026, 1, 1, tzinfo=timezone.utc)

            def now(self):
                return self.current

            def advance(self, seconds):
                self.current += timedelta(seconds=seconds)

        clock = FakeClock()
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("plate_core.cli.resolve_repo", return_value="owner/repo"),
            patch("plate_core.cli.caps_path", return_value=Path(directory) / "watch.caps.json"),
            patch(
                "plate_core.cli.claim_babysit_watch",
                return_value={
                    "claimed": True,
                    "pidfile": "/tmp/babysit-watch.pid",
                    "pid": 99,
                    "ppid": 100,
                },
            ),
            patch("plate_core.cli.pid_is_alive", side_effect=[True, True]),
            patch(
                "plate_core.cli.babysit_pr",
                return_value=BabysitReport("owner/repo", 123, 0, 0, False),
            ),
            patch("plate_core.cli.GhClient") as mock_client,
            patch("plate_core.cli.SystemWatchClock", return_value=clock),
            patch(
                "plate_core.cli.sleep_until_watch_interval",
                side_effect=lambda seconds, _ppid: (clock.advance(seconds) or True),
            ) as sleep,
            patch("plate_core.cli.clear_babysit_watch_pid") as clear_pid,
        ):
            mock_client.return_value.api.return_value = {"state": "OPEN"}
            self.assertEqual(main(["pr", "babysit", "123", "--watch", "--max-hours", "0.0002"]), 0)

        sleep.assert_called_once_with(1, 100)
        clear_pid.assert_called_once()

    def test_ledger_record_jev_score_requires_jev_score(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = main(["ledger", "--record-jev-score", "--run-id", "run-1"])
        self.assertEqual(code, 2)
        self.assertIn("--jev-score", err.getvalue())


if __name__ == "__main__":
    unittest.main()
