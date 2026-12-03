"""Tests for workflow runs-on fork-guard audit and self-migrate rewrites (#1587)."""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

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
        self.assertEqual(findings[0].kind, "bare_runs_on_vars")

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
            self.assertNotIn("vars.PLATE_RUNS_ON || 'ubuntu-latest'", text)

    def test_stale_plate_select_action_detected(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            action = root / ".github/actions/plate-select-runs-on"
            action.mkdir(parents=True)
            (action / "action.yml").write_text("name: stale\n", encoding="utf-8")
            finding = audit_stale_plate_select_action(root)
        self.assertIsNotNone(finding)
        self.assertEqual(finding.kind, "stale_plate_select_runs_on")  # type: ignore[union-attr]

    def test_current_plate_select_action_not_stale(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            action = root / ".github/actions/plate-select-runs-on"
            action.mkdir(parents=True)
            (action / "action.yml").write_text(
                expected_plate_select_action_text(), encoding="utf-8"
            )
            self.assertIsNone(audit_stale_plate_select_action(root))


class PlateMonorepoPayloadTests(unittest.TestCase):
    def test_plate_repo_passes_validate(self):
        """0.12.1 payload on plate-core main must have no bare runs-on findings."""
        repo_root = Path(__file__).resolve().parents[1]
        report = summarize_workflow_runs_on_audit(repo_root)
        self.assertTrue(report["ok"], msg=report.get("formatted"))