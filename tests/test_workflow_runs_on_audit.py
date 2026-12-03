"""Tests for workflow runs-on fork-guard audit and self-migrate rewrites (#1587)."""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from plate_core.self_migrate import verify_self_migrate
from plate_core.workflow_runs_on import LINUX_RUNS_ON_VAR_EXPRESSION
from plate_core.workflow_runs_on_audit import (
    audit_stale_plate_select_action,
    audit_workflow_runs_on,
    classify_runs_on_value,
    expected_plate_select_action_text,
    plan_runs_on_guard_rewrites,
    summarize_workflow_runs_on_audit,
)


class ClassifyRunsOnValueTests(unittest.TestCase):
    def test_bare_ci_runs_on_flagged(self):
        self.assertEqual(
            classify_runs_on_value("${{ vars.CI_RUNS_ON || 'ubuntu-latest' }}"),
            "bare_runs_on_vars",
        )

    def test_vars_only_in_comment_ignored(self):
        self.assertIsNone(
            classify_runs_on_value("windows-latest  # vars.CI_RUNS_ON unused here")
        )

    def test_guarded_canonical_ok(self):
        self.assertIsNone(classify_runs_on_value(LINUX_RUNS_ON_VAR_EXPRESSION))

    def test_probe_output_ok(self):
        self.assertIsNone(
            classify_runs_on_value("${{ fromJSON(needs.labels.outputs.runs_on) }}")
        )

    def test_bare_dual_var_flagged(self):
        self.assertEqual(
            classify_runs_on_value("${{ vars.CI_RUNS_ON || vars.PLATE_RUNS_ON }}"),
            "bare_runs_on_vars",
        )


class AuditWorkflowTests(unittest.TestCase):
    def _write(self, root: Path, name: str, body: str) -> Path:
        wf = root / ".github" / "workflows"
        wf.mkdir(parents=True)
        path = wf / name
        path.write_text(body, encoding="utf-8")
        return path

    def test_bare_line_reported_with_line_number(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write(
                root,
                "ci.yml",
                "jobs:\n  lint:\n    runs-on: ${{ vars.CI_RUNS_ON || 'ubuntu-latest' }}\n",
            )
            findings = audit_workflow_runs_on(root)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].line, 3)
        self.assertEqual(findings[0].severity, "blocking")

    def test_comment_only_vars_not_flagged(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write(
                root,
                "win.yml",
                "jobs:\n  t:\n    runs-on: windows-latest  # vars.CI_RUNS_ON\n",
            )
            self.assertEqual(audit_workflow_runs_on(root), [])

    def test_with_block_runs_on_input_ignored(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write(
                root,
                "x.yml",
                "jobs:\n  j:\n    steps:\n      - uses: ./action\n        with:\n"
                "          runs-on: ${{ vars.CI_RUNS_ON || 'ubuntu-latest' }}\n",
            )
            self.assertEqual(audit_workflow_runs_on(root), [])

    def test_guarded_json_array_form_ok(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write(
                root,
                "ok.yml",
                f"jobs:\n  lint:\n    runs-on: {LINUX_RUNS_ON_VAR_EXPRESSION}\n",
            )
            self.assertEqual(audit_workflow_runs_on(root), [])

    def test_probe_output_form_ok(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write(
                root,
                "ci.yml",
                "jobs:\n  test:\n    runs-on: ${{ fromJSON(needs.labels.outputs.runs_on) }}\n",
            )
            self.assertEqual(audit_workflow_runs_on(root), [])

    def test_non_linux_fallback_blocks_rewrite_not_apply(self):
        bare = "${{ vars.CI_RUNS_ON || 'windows-latest' }}"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(
                root,
                "legacy.yml",
                f"jobs:\n  audit:\n    runs-on: {bare}\n",
            )
            findings = audit_workflow_runs_on(root)
            self.assertEqual(len(findings), 1)
            dry = plan_runs_on_guard_rewrites(root, apply=False)
            self.assertEqual(dry["rewrite_count"], 0)
            self.assertEqual(dry["skipped_manual"][0]["reason"], "non_linux_fallback")
            apply = plan_runs_on_guard_rewrites(root, apply=True)
            self.assertEqual(apply["files_written"], 0)
            self.assertIn(bare, path.read_text(encoding="utf-8"))

    def test_list_form_manual_only(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write(
                root,
                "list.yml",
                'jobs:\n  m:\n    runs-on: [self-hosted, "${{ vars.CI_RUNS_ON }}"]\n',
            )
            findings = audit_workflow_runs_on(root)
            self.assertEqual(len(findings), 1)
            dry = plan_runs_on_guard_rewrites(root, apply=False)
            self.assertEqual(dry["rewrite_count"], 0)
            self.assertEqual(dry["skipped_manual"][0]["reason"], "list_or_array_form")

    def test_dry_run_lists_rewrites_and_apply_writes(self):
        bare = "${{ vars.PLATE_RUNS_ON || 'ubuntu-latest' }}"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(
                root,
                "legacy.yml",
                f"jobs:\n  audit:\n    runs-on: {bare}\n",
            )
            dry = plan_runs_on_guard_rewrites(root, apply=False)
            self.assertEqual(dry["rewrite_count"], 1)
            self.assertIn(LINUX_RUNS_ON_VAR_EXPRESSION, dry["rewrites"][0]["after"])
            apply = plan_runs_on_guard_rewrites(root, apply=True)
            self.assertEqual(apply["files_written"], 1)
            text = path.read_text(encoding="utf-8")
            self.assertIn(LINUX_RUNS_ON_VAR_EXPRESSION, text)
            again = plan_runs_on_guard_rewrites(root, apply=True)
            self.assertEqual(again["rewrite_count"], 0)
            self.assertEqual(again["files_written"], 0)

    def test_stale_guarded_action_is_advisory(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            action = root / ".github/actions/plate-select-runs-on"
            action.mkdir(parents=True)
            text = expected_plate_select_action_text().replace(
                "PLATE select runs-on", "PLATE select runs-on stale"
            )
            (action / "action.yml").write_text(text, encoding="utf-8")
            finding = audit_stale_plate_select_action(root)
        self.assertIsNotNone(finding)
        self.assertEqual(finding.severity, "advisory")  # type: ignore[union-attr]
        report = summarize_workflow_runs_on_audit(root)
        self.assertTrue(report["ok"])

    def test_stale_action_without_guard_is_blocking(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            action = root / ".github/actions/plate-select-runs-on"
            action.mkdir(parents=True)
            (action / "action.yml").write_text(
                "name: bad\nruns:\n  using: composite\n",
                encoding="utf-8",
            )
            finding = audit_stale_plate_select_action(root)
            self.assertEqual(finding.severity, "blocking")  # type: ignore[union-attr]
            report = summarize_workflow_runs_on_audit(root)
            self.assertFalse(report["ok"])

    def test_verify_ready_with_stale_guarded_action(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            from tests.test_self_migrate import VerifySelfMigrateTests

            VerifySelfMigrateTests()._core_ready_tree(root, version="0.7.2")
            action = root / ".github/actions/plate-select-runs-on"
            action.mkdir(parents=True)
            (action / "action.yml").write_text(
                expected_plate_select_action_text().replace("#1214", "#1214-stale"),
                encoding="utf-8",
            )
            report = verify_self_migrate(root, target_version="0.7.2")
            self.assertTrue(report["ready"], report["failures"])


class PlateMonorepoPayloadTests(unittest.TestCase):
    def test_plate_repo_passes_validate(self):
        """0.12.1 payload on plate-core main must have no bare runs-on findings."""
        repo_root = Path(__file__).resolve().parents[1]
        report = summarize_workflow_runs_on_audit(repo_root)
        self.assertTrue(report["ok"], msg=report.get("formatted_blocking"))