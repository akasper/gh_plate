import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from plate_core.pr_gates_contract import (
    PLATE_PR_GATES_CHECK_NAME,
    PLATE_PR_GATES_LABELS,
    PLATE_PR_GATES_LABELS_JSON,
    PR_GATE_STEP_CONTRACTS,
    RELEASE_FRAGMENT_PATH_RE,
    find_stale_required_check_contexts,
    missing_recommended_check_contexts,
    validate_feature_fragment_gate_on_all_admitted_pr_events,
    validate_merged_pr_gates_workflow,
    validate_pr_gates_multi_label_event_safety,
    workflow_paths,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

ENFORCING_TEMPLATE_GATES = (
    ("Gate — main source", "Main source", "pr_main_source_gate"),
    ("Gate — release window", "Release window", "pr_release_window_gate"),
    ("Gate — reviewer model", "Reviewer model", "pr_reviewer_model_gate"),
)


def _extract_post_pip_runtime_fallback(run_block: str) -> str:
    """Inner else after pip install when plate_core import still fails."""
    marker = 'if python3 -c "import plate_core.'
    start = run_block.rfind(marker)
    if start < 0:
        raise AssertionError("post-pip import check not found")
    tail = run_block[start:]
    match = re.search(
        r"if python3 -c .*? then\n              run_.*?\n            else\n(.*)\n            fi\n          fi",
        tail,
        re.DOTALL,
    )
    if match is None:
        raise AssertionError("runtime-unavailable fallback else block not found")
    return match.group(1)


def _bash_runtime_fallback_script(
    *,
    fallback_body: str,
    env: dict[str, str],
    python3: Path,
    tmp: Path,
) -> tuple[int, str]:
    script_path = tmp / "gate_fallback.sh"
    exports = "\n".join(f'export {k}="{v}"' for k, v in env.items())
    script_path.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
{exports}
{fallback_body}
""",
        encoding="utf-8",
    )
    script_path.chmod(0o755)
    proc = subprocess.run(
        [str(shutil.which("bash") or "bash"), str(script_path)],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PATH": f"{tmp}:{os.environ.get('PATH', '')}",
        },
    )
    return proc.returncode, proc.stdout + proc.stderr


def _extract_step_run_block(workflow: str, step_name: str) -> str:
    pattern = re.compile(
        rf"- name: {re.escape(step_name)}\n.*?\n        run: \|\n(.*?)(?=\n      - name: |\n  [a-z])",
        re.DOTALL,
    )
    match = pattern.search(workflow)
    if match is None:
        raise AssertionError(f"step not found: {step_name}")
    return match.group(1)


class PlatePrGatesRuntimeUnavailableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _, cls.payload_path = workflow_paths(REPO_ROOT)
        cls.payload = cls.payload_path.read_text(encoding="utf-8")

    def test_template_enforcing_gates_fail_closed_when_runtime_missing(self) -> None:
        for step_name, title, _ in ENFORCING_TEMPLATE_GATES:
            block = _extract_step_run_block(self.payload, step_name)
            with self.subTest(gate=step_name):
                self.assertIn(f"::error title={title}::", block)
                self.assertIn("exit 1", block)
                self.assertIn("vars.PLATE_GATES_RUNTIME_UNAVAILABLE", self.payload)

    def test_template_enforcing_gates_opt_in_warn_downgrade(self) -> None:
        for step_name, title, _ in ENFORCING_TEMPLATE_GATES:
            block = _extract_step_run_block(self.payload, step_name)
            with self.subTest(gate=step_name):
                self.assertIn(
                    '${PLATE_GATES_RUNTIME_UNAVAILABLE:-}" = "warn"',
                    block,
                )
                self.assertIn(
                    "gate downgraded by PLATE_GATES_RUNTIME_UNAVAILABLE=warn",
                    block,
                )
                self.assertIn(f"::warning title={title} (warn-only)::", block)

    def test_template_enforcing_gates_runtime_present_unchanged(self) -> None:
        for step_name, _, mod in ENFORCING_TEMPLATE_GATES:
            block = _extract_step_run_block(self.payload, step_name)
            with self.subTest(gate=step_name):
                self.assertIn('src/plate_core"', block)
                self.assertIn(f"import plate_core.{mod}", block)
                self.assertIn("plate-core==", block)

    @unittest.skipUnless(shutil.which("bash"), "bash required")
    def test_template_runtime_fallback_else_executes_fail_closed_and_warn(self) -> None:
        # Stub python3 is a real shell script that always fails, so no import
        # probe can succeed through an ambient interpreter or `import` binary.
        stub = "#!/bin/sh\nexit 1\n"
        for step_name, title, _ in ENFORCING_TEMPLATE_GATES:
            with self.subTest(gate=step_name):
                block = _extract_step_run_block(self.payload, step_name)
                fallback = _extract_post_pip_runtime_fallback(block)
                with tempfile.TemporaryDirectory() as tmpdir:
                    tmp = Path(tmpdir)
                    (tmp / "python3").write_text(stub, encoding="utf-8")
                    (tmp / "python3").chmod(0o755)
                    code, out = _bash_runtime_fallback_script(
                        fallback_body=fallback,
                        env={"PLATE_GATES_RUNTIME_UNAVAILABLE": ""},
                        python3=tmp / "python3",
                        tmp=tmp,
                    )
                    self.assertEqual(code, 1, msg=out)
                    self.assertIn(f"::error title={title}::", out)
                    code_warn, out_warn = _bash_runtime_fallback_script(
                        fallback_body=fallback,
                        env={"PLATE_GATES_RUNTIME_UNAVAILABLE": "warn"},
                        python3=tmp / "python3",
                        tmp=tmp,
                    )
                    self.assertEqual(code_warn, 0, msg=out_warn)
                    self.assertIn(f"::warning title={title} (warn-only)::", out_warn)

    def test_mark_implemented_stays_warn_only_post_merge_side_effect(self) -> None:
        self.assertIn(
            "Post-merge side effect, not a merge gate", self.payload
        )
        idx = self.payload.index(
            "Mark implemented + auto-close linked issues (integration merge)"
        )
        tail = self.payload[idx : idx + 1500]
        self.assertIn("Integration merge (warn-only)", tail)
        self.assertNotIn("::error title=Integration merge", tail)


class PlatePrGatesWorkflowTests(unittest.TestCase):
    def test_repo_and_payload_workflows_share_gate_steps(self):
        repo_path, payload_path = workflow_paths(REPO_ROOT)
        repo_text = repo_path.read_text(encoding="utf-8")
        payload_text = payload_path.read_text(encoding="utf-8")
        for gate in PR_GATE_STEP_CONTRACTS:
            name = gate["step_name"]
            self.assertIn(name, repo_text, f"repo missing {name}")
            self.assertIn(name, payload_text, f"payload missing {name}")
            marker = gate.get("failure_marker") or ""
            if marker:
                self.assertIn(marker, repo_text)
                self.assertIn(marker, payload_text)

    def test_contract_validation_passes_on_committed_workflows(self):
        repo_path, payload_path = workflow_paths(REPO_ROOT)
        for path in (repo_path, payload_path):
            errors = validate_merged_pr_gates_workflow(path.read_text(encoding="utf-8"))
            self.assertEqual(errors, [], msg=f"{path}: {errors}")

    def test_multi_label_event_safety_on_committed_workflows(self):
        repo_path, payload_path = workflow_paths(REPO_ROOT)
        for path in (repo_path, payload_path):
            errors = validate_pr_gates_multi_label_event_safety(
                path.read_text(encoding="utf-8")
            )
            self.assertEqual(errors, [], msg=f"{path}: {errors}")

    def test_feature_fragment_gate_on_area_or_risk_label_events(self):
        """area:* / risk:* labels admit pr-gates; fragment step must still run (#1239)."""
        stale_if = """
      - name: Gate — Feature release fragment
        if: |
          github.event_name == 'pull_request' && steps.feature_labels.outputs.is_feature == 'true' && (
            contains(fromJSON('["opened","synchronize","reopened","edited"]'), github.event.action) ||
            (github.event.action == 'labeled' && github.event.label.name == 'Feature')
          )
        uses: actions/github-script@v8
          script: |
            core.setFailed('per-feature change files');
"""
        errors = validate_feature_fragment_gate_on_all_admitted_pr_events(stale_if)
        self.assertEqual(len(errors), 1)
        self.assertIn("area:*", errors[0])

        repo_path, payload_path = workflow_paths(REPO_ROOT)
        for path in (repo_path, payload_path):
            errors = validate_feature_fragment_gate_on_all_admitted_pr_events(
                path.read_text(encoding="utf-8")
            )
            self.assertEqual(errors, [], msg=f"{path}: {errors}")

    def test_each_gate_failure_message_is_distinct(self):
        markers = [
            g["failure_marker"]
            for g in PR_GATE_STEP_CONTRACTS
            if g.get("failure_marker")
        ]
        self.assertEqual(len(markers), len(set(markers)))

    def test_stale_branch_protection_detection(self):
        stale = find_stale_required_check_contexts(
            ["labels", "test", "check-pr-title", "pr-gates"]
        )
        self.assertEqual(stale, ["check-pr-title"])

    def test_recommended_check_name_is_pr_gates(self):
        self.assertEqual(PLATE_PR_GATES_CHECK_NAME, "pr-gates")

    def test_hardening_is_a_gating_label(self):
        self.assertIn("Hardening", PLATE_PR_GATES_LABELS)
        self.assertIn('"Hardening"', PLATE_PR_GATES_LABELS_JSON)
        repo_path, payload_path = workflow_paths(REPO_ROOT)
        for path in (repo_path, payload_path):
            text = path.read_text(encoding="utf-8")
            self.assertIn('"Hardening"', text, msg=f"{path} concurrency labels missing Hardening")
            self.assertIn("labels.includes('Hardening')", text, msg=f"{path} fragment gate missing Hardening")

    def test_pr_gates_does_not_run_unused_runs_on_probe(self):
        repo_path, payload_path = workflow_paths(REPO_ROOT)
        for path in (repo_path, payload_path):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(
                "Select runs-on for heavy jobs",
                text,
                msg=f"{path}: pr-gates should not probe runners without using output",
            )

    def test_review_event_safety_on_committed_workflows(self):
        from plate_core.pr_gates_contract import validate_pr_gates_review_event_safety

        repo_path, payload_path = workflow_paths(REPO_ROOT)
        for path in (repo_path, payload_path):
            errors = validate_pr_gates_review_event_safety(
                path.read_text(encoding="utf-8")
            )
            self.assertEqual(errors, [], msg=f"{path}: {errors}")

    def test_review_event_if_requires_both_event_equalities(self):
        from plate_core.pr_gates_contract import (
            _step_if_requires_both_review_events,
        )

        comment_only = """
      - name: Gate — PR title
        if: |
          github.event_name == 'pull_request_review_comment'
        uses: actions/github-script@v8
"""
        comment_only_if = comment_only.split("uses:")[0]
        self.assertEqual(
            _step_if_requires_both_review_events(comment_only_if),
            ["missing exact github.event_name == 'pull_request_review' comparison"],
        )
        review_only = """
      - name: Gate — issue links
        if: |
          github.event_name == 'pull_request_review'
        uses: actions/github-script@v8
"""
        self.assertIn(
            "pull_request_review_comment",
            _step_if_requires_both_review_events(review_only.split("uses:")[0])[0],
        )

    def test_feature_fragment_gate_uses_plate_core_runtime(self):
        from plate_core.pr_gates_contract import RELEASE_FRAGMENT_GATE_CLI_MODULE

        repo_path, payload_path = workflow_paths(REPO_ROOT)
        for path in (repo_path, payload_path):
            text = path.read_text(encoding="utf-8")
            self.assertIn(RELEASE_FRAGMENT_GATE_CLI_MODULE, text, msg=f"{path}")
        sample_ok = ".agentic/Releases/Unreleased/slug.JSON"
        self.assertTrue(RELEASE_FRAGMENT_PATH_RE.match(sample_ok))

    def test_build_plate_pr_gates_workflow_regenerates_without_diff(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "build_plate_pr_gates_workflow",
            REPO_ROOT / "scripts" / "build_plate_pr_gates_workflow.py",
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        repo_path, payload_path = workflow_paths(REPO_ROOT)
        self.assertEqual(
            mod.build("plate"),
            repo_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(
            mod.build("template"),
            payload_path.read_text(encoding="utf-8"),
        )

    def test_local_composite_action_requires_checkout_first(self):
        """Local ./.github/actions/* must run after actions/checkout (#1222)."""
        workflow_paths_to_check = [
            REPO_ROOT / ".github" / "workflows" / "ci.yml",
            REPO_ROOT
            / "src"
            / "plate_core"
            / "template_payload"
            / ".github"
            / "workflows"
            / "ci.yml",
            REPO_ROOT
            / "src"
            / "plate_core"
            / "template_payload"
            / ".github"
            / "workflows"
            / "test-e2e.yml",
        ]
        for path in workflow_paths_to_check:
            text = path.read_text(encoding="utf-8")
            if "./.github/actions/plate-select-runs-on" not in text:
                continue
            action_idx = text.index("./.github/actions/plate-select-runs-on")
            checkout_idx = text.index("actions/checkout")
            self.assertLess(
                checkout_idx,
                action_idx,
                f"{path}: actions/checkout must appear before plate-select-runs-on",
            )

    def test_recommended_checks_match_branch_protection_case_insensitively(self):
        self.assertEqual(
            missing_recommended_check_contexts(["Labels", "test", "pr-gates"]),
            [],
        )


if __name__ == "__main__":
    unittest.main()
