"""Tests for gh plate pr preflight / pr create wrapper (#1418)."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import plate_core.pr_gates_payload as payload
import plate_core.pr_preflight as preflight
from plate_core.pr_gates_checks import (
    check_feature_release_fragment,
    check_pr_type_labels,
    check_strict_closing_keyword,
    closing_keyword_fix_message,
    run_preflight_gate_checks,
)


class PrPreflightGateTests(unittest.TestCase):
    def test_refs_only_body_fails_with_exact_fix_line(self):
        failure = check_strict_closing_keyword(
            "Refs #1418\n\nSummary",
            ["Feature"],
            owner="akasper",
            repo="plate",
        )
        self.assertIsNotNone(failure)
        self.assertEqual(
            failure.message,
            closing_keyword_fix_message(issue_number=1418),
        )

    def test_passing_feature_slice(self):
        failures = run_preflight_gate_checks(
            body="Closes #1418\n",
            labels=["Feature", "area:cli"],
            base="release",
            changed_paths=[".agentic/releases/unreleased/pr-preflight-1418.json"],
            owner="akasper",
            repo="plate",
            release_branch_mode="legacy",
            release_track_branches={"release": True},
        )
        self.assertEqual(failures, [])

    def test_preflight_and_payload_share_gate_functions(self):
        from plate_core.pr_gates_checks import issue_link_gate_failure_lines as checks_fn

        self.assertIs(preflight.run_preflight_gate_checks, run_preflight_gate_checks)
        self.assertIs(payload.issue_link_gate_failure_lines, checks_fn)

    def test_run_preflight_report_passes_with_injected_state(self):
        report = preflight.run_preflight(
            body="Closes #1418",
            labels=["Feature", "area:cli"],
            base="release",
            changed_paths=[".agentic/releases/unreleased/x.json"],
            repo="akasper/plate",
            release_status={
                "release_branch_mode": "legacy",
                "release_track_branches": {"release": True},
            },
        )
        self.assertTrue(report["passed"])
        self.assertEqual(report["expected_base"], "release")

    def test_missing_type_label_reports_create_fix(self):
        report = preflight.run_preflight(
            body="Closes #1",
            labels=[],
            base="release",
            changed_paths=[],
            repo="akasper/plate",
            release_status={
                "release_branch_mode": "legacy",
                "release_track_branches": {"release": True},
            },
        )
        self.assertFalse(report["passed"])
        messages = [item["message"] for item in report["failures"]]
        self.assertTrue(any("gh pr create --label" in msg for msg in messages))


def _hardening_fragment_payload(path: str = ".agentic/releases/unreleased/hardening-1456.json") -> dict[str, object]:
    return {path: {"change_type": "hardening", "slug": "hardening-1456"}}


def _added(path: str) -> dict[str, str]:
    return {path: "added"}


class HardeningPrTypeTests(unittest.TestCase):
    def test_hardening_only_is_accepted(self):
        self.assertIsNone(check_pr_type_labels(["Hardening", "area:tests"]))

    def test_hardening_plus_feature_is_rejected(self):
        failure = check_pr_type_labels(["Hardening", "Feature"])
        self.assertIsNotNone(failure)
        self.assertIn("exactly one type label", failure.message)

    def test_hardening_plus_bug_is_rejected(self):
        failure = check_pr_type_labels(["Hardening", "Bug"])
        self.assertIsNotNone(failure)
        self.assertIn("exactly one type label", failure.message)

    def test_hardening_requires_release_fragment(self):
        failure = check_feature_release_fragment(["Hardening"], ["src/plate_core/x.py"])
        self.assertIsNotNone(failure)
        self.assertEqual(failure.check_id, "release_fragment")

    def test_hardening_with_fragment_passes(self):
        path = ".agentic/releases/unreleased/hardening-1456.json"
        self.assertIsNone(
            check_feature_release_fragment(
                ["Hardening"],
                [path],
                fragment_payloads=_hardening_fragment_payload(path),
                file_statuses=_added(path),
            )
        )

    def test_hardening_modified_existing_fragment_fails(self):
        path = ".agentic/releases/unreleased/prior-pr-fragment.json"
        self.assertIsNotNone(
            check_feature_release_fragment(
                ["Hardening"],
                [path],
                fragment_payloads={path: {"change_type": "hardening"}},
                file_statuses={path: "modified"},
            )
        )

    def test_hardening_wrong_type_unreleased_fragment_fails(self):
        path = ".agentic/releases/unreleased/wrong.json"
        self.assertIsNotNone(
            check_feature_release_fragment(
                ["Hardening"],
                [path],
                fragment_payloads={path: {"change_type": "feature"}},
                file_statuses=_added(path),
            )
        )

    def test_hardening_legacy_release_json_alone_fails(self):
        self.assertIsNotNone(
            check_feature_release_fragment(
                ["Hardening"],
                [".agentic/releases/v0.11.0/release.json"],
            )
        )

    def test_hardening_released_only_fragment_fails(self):
        self.assertIsNotNone(
            check_feature_release_fragment(
                ["Hardening"],
                [".agentic/releases/v0.11.0/fragments/hardening-issue-type-1456.json"],
            )
        )

    def test_versioned_release_json_does_not_satisfy_fragment_gate(self):
        self.assertIsNotNone(
            check_feature_release_fragment(
                ["Feature"],
                [".agentic/releases/v0.11.0/fragments/hardening-issue-type-1456.json"],
            )
        )

    def test_hardening_epic_fragment_without_unreleased_hardening_fails(self):
        self.assertIsNotNone(
            check_feature_release_fragment(
                ["Hardening"],
                [".agentic/releases/epic-123-delete-boondoggles/change.json"],
                fragment_payloads={
                    ".agentic/releases/epic-123-delete-boondoggles/change.json": {
                        "change_type": "hardening"
                    }
                },
            )
        )

    def test_epic_fragment_directory_still_accepted(self):
        self.assertIsNone(
            check_feature_release_fragment(
                ["Feature"],
                [".agentic/releases/epic-123-delete-boondoggles/change.json"],
            )
        )

    def test_release_fragment_path_rejects_invalid_paths(self):
        rejects = [
            ".agentic/releases/unreleased/nested/extra.json",
            ".agentic/releases/unreleased/foo.txt",
            ".agentic/releases/v0.11.0/fragments/x.json",
            ".agentic/releases/epic-abc-slug/change.json",
            ".agentic/releases/epic-123/change.json",
            ".agentic/releases/epic-123-/change.json",
            ".agentic/releases/epic-123-slug/nested/extra.json",
        ]
        accepts = [
            ".agentic/releases/unreleased/slug.json",
            ".agentic/Releases/Unreleased/slug.JSON",
            ".agentic/releases/epic-99-splines/spline.json",
        ]
        for path in rejects:
            with self.subTest(path=path, expect="reject"):
                self.assertIsNotNone(
                    check_feature_release_fragment(["Feature"], [path]),
                    msg=path,
                )
        for path in accepts:
            with self.subTest(path=path, expect="accept"):
                self.assertIsNone(
                    check_feature_release_fragment(["Feature"], [path]),
                    msg=path,
                )

    def test_hardening_requires_closing_keyword(self):
        failure = check_strict_closing_keyword(
            "Refs #1456\n",
            ["Hardening"],
            owner="akasper",
            repo="plate",
        )
        self.assertIsNotNone(failure)
        self.assertEqual(failure.check_id, "closing_keyword")

    def test_hardening_preflight_slice_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frag = root / ".agentic/releases/unreleased/hardening-1456.json"
            frag.parent.mkdir(parents=True, exist_ok=True)
            frag.write_text(
                json.dumps({"change_type": "hardening", "slug": "hardening-1456"}),
                encoding="utf-8",
            )
            frag_path = ".agentic/releases/unreleased/hardening-1456.json"
            failures = run_preflight_gate_checks(
                body="Closes #1456\n",
                labels=["Hardening", "area:tests"],
                base="release",
                changed_paths=[frag_path],
                owner="akasper",
                repo="plate",
                release_branch_mode="legacy",
                release_track_branches={"release": True},
                workspace=root,
                file_statuses=_added(frag_path),
            )
        self.assertEqual(failures, [])


class PrCreateBaseTests(unittest.TestCase):
    LEGACY_RELEASE_STATUS = {
        "release_branch_mode": "legacy",
        "release_track_branches": {"release": True},
    }

    def test_prepare_pr_create_argv_conflict(self):
        gh_argv, _effective, err = preflight.prepare_pr_create_argv(
            ["--base", "release-minor", "--body", "x"],
            flag_base="release",
            expected_base="release",
        )
        self.assertEqual(err, preflight.DUPLICATE_BASE_MESSAGE)
        self.assertEqual(gh_argv, [])

    def _run_create(self, argv: list[str], **kwargs):
        captured: list[list[str]] = []

        def gh_runner(cmd):
            captured.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0)

        passed = {"passed": True, "expected_base": "release"}
        with patch.object(preflight, "run_preflight", return_value=passed):
            code, report = preflight.create_pr_with_preflight(
                argv,
                release_status=self.LEGACY_RELEASE_STATUS,
                gh_runner=gh_runner,
                **kwargs,
            )
        return code, report, captured

    def test_default_integration_base_used(self):
        code, report, captured = self._run_create(["--body", "Closes #1"])
        self.assertEqual(code, 0)
        self.assertEqual(captured[0][0:4], ["gh", "pr", "create", "--base"])
        self.assertEqual(captured[0][4], "release")
        self.assertEqual(report.get("gh_argv")[0:2], ["--base", "release"])

    def test_explicit_plate_base_flag(self):
        code, _report, captured = self._run_create(["--body", "Closes #1"], base="release-minor")
        self.assertEqual(code, 0)
        self.assertEqual(captured[0][3:5], ["--base", "release-minor"])

    def test_conflicting_base_sources_fail(self):
        captured: list[list[str]] = []

        def gh_runner(cmd):
            captured.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0)

        code, report = preflight.create_pr_with_preflight(
            ["--base", "release-patch", "--body", "x"],
            base="release",
            release_status=self.LEGACY_RELEASE_STATUS,
            gh_runner=gh_runner,
        )
        self.assertEqual(code, 2)
        self.assertFalse(report["passed"])
        self.assertEqual(report["failures"][0]["message"], preflight.DUPLICATE_BASE_MESSAGE)
        self.assertEqual(captured, [])

    def test_passthrough_base_still_works(self):
        code, _report, captured = self._run_create(["--base", "release-patch", "--body", "Closes #1"])
        self.assertEqual(code, 0)
        self.assertEqual(captured[0].count("--base"), 1)
        self.assertIn("release-patch", captured[0])


if __name__ == "__main__":
    unittest.main()
