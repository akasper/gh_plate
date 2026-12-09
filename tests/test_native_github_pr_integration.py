import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]


def read_text(relative_path: str) -> str:
    return (REPO_ROOT / relative_path).read_text(encoding="utf-8")


def _fast_forward_release_job_block(workflow: str) -> str:
    return workflow.split("fast-forward-release-branches:", 1)[1].split("\n  deploy:", 1)[0]


_RELEASE_JSON_IN_MERGE_RE = re.compile(
    r"^\.agentic/releases/v[0-9]+\.[0-9]+\.[0-9]+/release\.json$"
)


def _tag_release_merge_job(relative_path: str) -> dict:
    doc = yaml.safe_load(read_text(relative_path))
    job = (doc.get("jobs") or {}).get("tag-release-merge")
    if not isinstance(job, dict):
        raise AssertionError(f"{relative_path}: missing tag-release-merge job")
    return job


def _list_versioned_release_json_in_merge(cwd: Path, merge_sha: str) -> list[str]:
    """Mirror adopter tag-release-merge resolver git logic (#1457 / #1525)."""
    parent_proc = subprocess.run(
        ["git", "rev-parse", f"{merge_sha}^1"],
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    parent_sha = (parent_proc.stdout or "").strip() if parent_proc.returncode == 0 else ""
    if parent_sha:
        argv = [
            "git",
            "diff-tree",
            "--no-commit-id",
            "--name-only",
            "-r",
            parent_sha,
            merge_sha,
        ]
    else:
        argv = ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", merge_sha]
    proc = subprocess.run(argv, cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        return []
    paths = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    return [path for path in paths if _RELEASE_JSON_IN_MERGE_RE.match(path)]


FF_SECRET_GATE_IF = (
    "${{ env.PLATE_FF_APP_ID != '' && env.PLATE_FF_APP_PRIVATE_KEY != '' }}"
)


def _fast_forward_step_if(relative_path: str, step_name: str) -> str | None:
    """Return a fast-forward job step's ``if`` expression (None when the step omits ``if``)."""
    doc = yaml.safe_load(read_text(relative_path))
    job = (doc.get("jobs") or {}).get("fast-forward-release-branches")
    if not isinstance(job, dict):
        raise AssertionError(f"{relative_path}: missing fast-forward-release-branches job")
    for step in job.get("steps") or []:
        if isinstance(step, dict) and step.get("name") == step_name:
            cond = step.get("if")
            return str(cond).strip() if cond is not None else None
    raise AssertionError(
        f"{relative_path}: fast-forward job has no step named {step_name!r}"
    )


def _step_if_secrets_violations(relative_path: str) -> list[str]:
    """GitHub rejects `secrets.*` in step-level `if:` expressions; map secrets to job env instead (#1444)."""
    text = read_text(relative_path)
    bad: list[str] = []
    for doc in yaml.safe_load_all(text):
        if not isinstance(doc, dict) or "jobs" not in doc:
            continue
        for job_id, job in doc["jobs"].items():
            if not isinstance(job, dict):
                continue
            for idx, step in enumerate(job.get("steps") or []):
                if not isinstance(step, dict):
                    continue
                cond = step.get("if")
                if cond is None:
                    continue
                if "secrets." in str(cond):
                    step_name = step.get("name", step.get("uses", f"step[{idx}]"))
                    bad.append(f"{relative_path} job={job_id} step {idx} ({step_name}): if contains secrets.*")
    return bad


class NativeGitHubPrIntegrationTests(unittest.TestCase):
    def test_feature_issue_template_uses_epic_milestones(self):
        template = read_text(".github/ISSUE_TEMPLATE/feature.yml")

        self.assertIn("Epic milestone", template)
        self.assertIn("assigned to the correct epic milestone", template)
        self.assertNotIn("Epic traceability label", template)

    def test_issue_label_check_requires_milestones_not_epic_labels(self):
        workflow = read_text(".github/workflows/label-check.yml")

        self.assertIn("requiresMilestone", workflow)
        self.assertIn("'Release'", workflow)
        self.assertIn("Release issues must be assigned to a GitHub milestone.", workflow)
        self.assertIn("must be assigned to a GitHub milestone", workflow)
        self.assertNotIn("must carry exactly one Epic: short-name label", workflow)
        # Release ceremony refinement: Release issues now also require a milestone
        self.assertIn("'Release'", workflow)  # or the array now includes Release in requiresMilestone

    def test_issue_label_check_accepts_spike_and_allowed_status_labels(self):
        """#1262 items 1–2: Spike type + AGENTS.md status:* exceptions."""
        repo_workflow = read_text(".github/workflows/label-check.yml")
        payload_workflow = read_text(
            "src/plate_core/template_payload/.github/workflows/label-check.yml"
        )
        self.assertEqual(repo_workflow, payload_workflow)
        for workflow in (repo_workflow, payload_workflow):
            self.assertIn("'Spike'", workflow)
            self.assertIn("allowedStatusLabels", workflow)
            self.assertIn("'status:stub'", workflow)
            self.assertIn("'status:blocked'", workflow)
            self.assertIn("'status:ready-to-work'", workflow)
            self.assertIn("'status:implemented'", workflow)
            self.assertNotIn(
                "labels.filter((label) => /^status:|^priority:/.test(label))",
                workflow.replace(" ", ""),
            )

    def test_issue_label_check_accepts_optional_tier_labels(self):
        """#1328: optional tier:T0..T3 on issues (at most one)."""
        repo_workflow = read_text(".github/workflows/label-check.yml")
        payload_workflow = read_text(
            "src/plate_core/template_payload/.github/workflows/label-check.yml"
        )
        self.assertEqual(repo_workflow, payload_workflow)
        for workflow in (repo_workflow, payload_workflow):
            self.assertIn("allowedTierLabels", workflow)
            self.assertIn("'tier:T0'", workflow)
            self.assertIn("'tier:T3'", workflow)
            self.assertIn("At most one optional tier label", workflow)

    def test_auto_merge_requires_marker_and_risk_low(self):
        """#1262 item 7: auto-merge stays on AUTONOMOUS_MODE + risk:low only."""
        repo_workflow = read_text(".github/workflows/auto-merge.yml")
        payload_workflow = read_text(
            "src/plate_core/template_payload/.github/workflows/auto-merge.yml"
        )
        self.assertEqual(repo_workflow, payload_workflow)
        for workflow in (repo_workflow, payload_workflow):
            self.assertIn(".github/AUTONOMOUS_MODE", workflow)
            self.assertIn("'risk:low'", workflow)
            self.assertNotIn("risk_tolerance", workflow)

    def test_bootstrap_exits_when_label_sync_failed(self):
        """#1262 item 8: bootstrap must fail when label sync errors occur."""
        for rel in (
            "scripts/bootstrap_github.sh",
            "src/plate_core/template_payload/scripts/bootstrap_github.sh",
        ):
            script = read_text(rel)
            self.assertIn("LABEL_SYNC_FAILED", script)
            self.assertIn('if [[ "$LABEL_SYNC_FAILED" -gt 0 ]]; then', script)
            self.assertIn("exit 1", script)

    def test_payload_agents_merge_gate_documents_pr_gates(self):
        """#1262: payload AGENTS.md references plate-pr-gates, not legacy feedback-resolution."""
        agents = read_text("src/plate_core/template_payload/AGENTS.md")
        self.assertIn("plate-pr-gates.yml", agents)
        self.assertIn("pr-gates", agents)
        self.assertNotIn("feedback-resolution-check.yml", agents)

    def test_conversation_graph_child_pr_closes_child_not_epic(self):
        """#1262 item 9: child PR template closes the child issue."""
        doc = read_text(
            "src/plate_core/template_payload/docs/design/conversation-to-issue-graph.md"
        )
        self.assertIn("Closes #{child_issue_number}", doc)
        self.assertIn("Child PR template", doc)
        self.assertNotIn("copy this keyword into the implementing PR body, where GitHub will then automatically close the issue when the PR merges to the default branch. **OR**", doc)
        self.assertNotIn("Closes #{epic_number}` (preferred)", doc)

    def test_pr_issue_link_check_accepts_development_links(self):
        workflow = read_text(".github/workflows/plate-pr-gates.yml")

        self.assertIn("CONNECTED_EVENT", workflow)
        self.assertIn("timelineItems", workflow)
        self.assertIn("Development sidebar", workflow)
        self.assertIn("['Feature', 'Bug', 'Documentation', 'Hardening']", workflow)
        self.assertIn("Warning-only rollout", workflow)
        self.assertIn("gh pr edit", workflow)

    def test_process_and_design_docs_record_warning_first_milestones(self):
        process = read_text(".agentic/process.yml")
        design_doc = read_text("docs/design/native-github-pr-integration.md")

        self.assertIn("required_for_release", process)
        self.assertIn("milestone_enforcement_status: \"warning_first\"", process)
        self.assertIn("Release issues also require milestones", design_doc)
        self.assertIn("warning-first check", design_doc)

    def test_pr_title_check_enforces_human_readable_titles(self):
        workflow = read_text(".github/workflows/plate-pr-gates.yml")

        self.assertIn("hasBracketPrefix", workflow)
        self.assertIn("hasClosingKeyword", workflow)
        self.assertIn("PR titles must be human-readable summaries only.", workflow)
        self.assertIn("closing keywords from the title", workflow)

    def test_bootstrap_scripts_default_branch_deletion_can_be_skipped(self):
        bash_script = read_text("scripts/bootstrap_github.sh")
        powershell_script = read_text("scripts/BootstrapGitHub.ps1")

        self.assertIn("--skip-delete-branch-on-merge", bash_script)
        self.assertIn("SKIP_DELETE_BRANCH_ON_MERGE=false", bash_script)
        self.assertIn("-SkipDeleteBranchOnMerge", powershell_script)
        self.assertIn("$SkipDeleteBranchOnMerge", powershell_script)

    def test_design_artifact_records_native_github_decisions(self):
        design_doc = read_text("docs/design/native-github-pr-integration.md")

        self.assertIn("Milestones are the canonical Epic container", design_doc)
        self.assertIn("Development sidebar links", design_doc)
        self.assertIn("Delete branch on merge", design_doc)

    def test_release_ci_validates_versions_and_remote_tag_conflicts(self):
        workflow = read_text(".github/workflows/plate-pr-gates.yml")

        self.assertIn("Gate — validate release PR", workflow)
        self.assertIn("validate_release_workspace", workflow)
        self.assertIn("git ls-remote --tags origin", workflow)
        self.assertIn("Release tag ${RELEASE_TAG} already exists on origin.", workflow)

    def test_release_workflow_tags_merged_release_pr_commit(self):
        workflow = read_text(".github/workflows/release.yml")

        self.assertIn("pull_request:", workflow)
        self.assertIn("types: [closed]", workflow)
        self.assertIn("github.event.pull_request.merge_commit_sha", workflow)
        self.assertIn('git tag "${RELEASE_TAG}" "${MERGE_SHA}"', workflow)
        self.assertIn('git push origin "refs/tags/${RELEASE_TAG}"', workflow)

    def test_template_release_workflow_merge_warning_is_plate_core_free(self):
        """#1455: adopter release.yml must not import plate_core before tagging."""
        for rel in (
            ".github/workflows/release.yml",
            "src/plate_core/template_payload/.github/workflows/release.yml",
        ):
            workflow = read_text(rel)
            if "Warn when Release PR merge may break" not in workflow:
                continue
            warn_block = workflow.split("Warn when Release PR merge may break", 1)[1].split(
                "Resolve release", 1
            )[0]
            self.assertIn("continue-on-error: true", warn_block)
            self.assertIn("git rev-list --parents", warn_block)
            self.assertNotIn("plate_core.release", warn_block)
            self.assertNotIn("PYTHONPATH", warn_block)

    def test_template_release_workflow_artifact_resolver_diffs_first_parent(self):
        payload = read_text("src/plate_core/template_payload/.github/workflows/release.yml")
        self.assertIn('git rev-parse "${MERGE_SHA}^1"', payload)
        self.assertIn(
            'git diff-tree --no-commit-id --name-only -r "${parent_sha}" "${MERGE_SHA}"',
            payload,
        )
        self.assertIn(
            "::error::Expected exactly one versioned release artifact in merged Release commit ${MERGE_SHA}",
            payload,
        )

    def test_template_tag_release_merge_checkout_fetches_full_history(self):
        rel = "src/plate_core/template_payload/.github/workflows/release.yml"
        job = _tag_release_merge_job(rel)
        checkout_steps = [
            step
            for step in job.get("steps") or []
            if isinstance(step, dict) and step.get("uses") == "actions/checkout@v4"
        ]
        self.assertEqual(len(checkout_steps), 1, msg=rel)
        self.assertEqual(checkout_steps[0].get("with", {}).get("fetch-depth"), 0)

    def _init_release_merge_fixture(self, tmp: str) -> Path:
        root = Path(tmp)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)
        subprocess.run(["git", "checkout", "-q", "-b", "main"], cwd=root, check=True)
        (root / "README.md").write_text("main\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "main init"], cwd=root, check=True)
        return root

    def test_release_merge_commit_resolver_finds_one_release_json(self):
        """#1525: merge commits must diff against first parent."""
        release_rel = ".agentic/releases/v0.1.0/release.json"
        with tempfile.TemporaryDirectory() as tmp:
            root = self._init_release_merge_fixture(tmp)
            subprocess.run(["git", "checkout", "-q", "-b", "release-v0.1.0"], cwd=root, check=True)
            rel_path = root / release_rel
            rel_path.parent.mkdir(parents=True, exist_ok=True)
            rel_path.write_text('{"version": "0.1.0"}\n', encoding="utf-8")
            subprocess.run(["git", "add", release_rel], cwd=root, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "release artifacts"], cwd=root, check=True)
            subprocess.run(["git", "checkout", "-q", "main"], cwd=root, check=True)
            subprocess.run(
                ["git", "merge", "--no-ff", "-q", "-m", "Merge release-v0.1.0", "release-v0.1.0"],
                cwd=root,
                check=True,
            )
            merge_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            broken = subprocess.check_output(
                ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", merge_sha],
                cwd=root,
                text=True,
            )
            self.assertEqual(broken.strip(), "")
            self.assertEqual(_list_versioned_release_json_in_merge(root, merge_sha), [release_rel])

    def test_release_merge_commit_resolver_fails_closed_on_zero_or_two_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._init_release_merge_fixture(tmp)
            subprocess.run(["git", "checkout", "-q", "-b", "noop-branch"], cwd=root, check=True)
            (root / "notes.txt").write_text("noop\n", encoding="utf-8")
            subprocess.run(["git", "add", "notes.txt"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "no release artifact"], cwd=root, check=True)
            subprocess.run(["git", "checkout", "-q", "main"], cwd=root, check=True)
            subprocess.run(
                ["git", "merge", "--no-ff", "-q", "-m", "Merge noop-branch", "noop-branch"],
                cwd=root,
                check=True,
            )
            merge_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            self.assertEqual(_list_versioned_release_json_in_merge(root, merge_sha), [])

            subprocess.run(["git", "checkout", "-q", "-b", "release-v0.2.0"], cwd=root, check=True)
            for version in ("0.1.0", "0.2.0"):
                rel = f".agentic/releases/v{version}/release.json"
                rel_path = root / rel
                rel_path.parent.mkdir(parents=True, exist_ok=True)
                rel_path.write_text(f'{{"version": "{version}"}}\n', encoding="utf-8")
                subprocess.run(["git", "add", rel], cwd=root, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "two release artifacts"], cwd=root, check=True)
            subprocess.run(["git", "checkout", "-q", "main"], cwd=root, check=True)
            subprocess.run(
                ["git", "merge", "--no-ff", "-q", "-m", "Merge two artifacts", "release-v0.2.0"],
                cwd=root,
                check=True,
            )
            two_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            self.assertEqual(len(_list_versioned_release_json_in_merge(root, two_sha)), 2)

    def test_release_single_parent_commit_resolver_finds_one_release_json(self):
        """Single-parent (fast-forward / squash-shaped) commits keep one-arg diff-tree fallback."""
        release_rel = ".agentic/releases/v0.1.0/release.json"
        with tempfile.TemporaryDirectory() as tmp:
            root = self._init_release_merge_fixture(tmp)
            rel_path = root / release_rel
            rel_path.parent.mkdir(parents=True, exist_ok=True)
            rel_path.write_text('{"version": "0.1.0"}\n', encoding="utf-8")
            subprocess.run(["git", "add", release_rel], cwd=root, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "single-parent release"], cwd=root, check=True)
            merge_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            self.assertEqual(_list_versioned_release_json_in_merge(root, merge_sha), [release_rel])

    def test_release_workflow_tag_push_uses_lifecycle_app_token(self):
        for rel in (
            ".github/workflows/release.yml",
            "src/plate_core/template_payload/.github/workflows/release.yml",
        ):
            workflow = read_text(rel)
            self.assertIn("Require lifecycle App token for tag push on official repo", workflow)
            self.assertIn("id: plate-app-token", workflow)
            self.assertIn(
                "token: ${{ steps.plate-app-token.outputs.token || github.token }}",
                workflow,
            )
            checkout_idx = workflow.index("uses: actions/checkout@v4")
            token_step_idx = workflow.index("id: plate-app-token")
            self.assertLess(token_step_idx, checkout_idx, msg=rel)
            tag_job = workflow.split("fast-forward-release-branches:")[0]
            self.assertIn("permission-contents: write", tag_job, msg=rel)

    def test_release_workflow_waits_for_publishers_after_tag_push(self):
        workflow = read_text(".github/workflows/release.yml")
        self.assertIn("verify-release-publishers:", workflow)
        self.assertIn("verify_publishers", workflow)
        self.assertIn(
            "needs.tag-release-merge.outputs.verify_publishers == 'true'",
            workflow,
        )
        self.assertNotIn(
            "needs.tag-release-merge.outputs.tag_pushed == 'true'",
            workflow,
        )
        self.assertIn("plate_core.release_publish_gate", workflow)
        self.assertIn("verify_publishers=true", workflow)

    def test_release_workflow_fast_forward_job_can_comment_on_issues(self):
        workflow = read_text(".github/workflows/release.yml")
        job_block = _fast_forward_release_job_block(workflow)
        self.assertIn("post_release_fast_forward_comment", workflow)
        self.assertIn("issues: write", job_block)
        self.assertIn("contents: write", job_block)

    def test_release_workflow_fast_forward_installs_plate_core_before_python(self):
        """#1501: FF job installs pinned plate-core before plate_core.release on adopter checkouts."""
        for rel in (
            ".github/workflows/release.yml",
            "src/plate_core/template_payload/.github/workflows/release.yml",
        ):
            block = _fast_forward_release_job_block(read_text(rel))
            self.assertIn("Install pinned plate-core for fast-forward", block)
            self.assertIn("id: plate-core-ff", block)
            self.assertIn("${RUNNER_TEMP}/plate-core-ff-venv", block)
            self.assertIn('plate-core==0.12.0', block)
            self.assertIn("steps.plate-core-ff.outputs.ff_python", block)
            self.assertIn("fast_forward_release_branches", block)
            install_marker = "Install pinned plate-core for fast-forward"
            ff_marker = "Fast-forward release branches to tag (no force push)"
            self.assertIn(install_marker, block, msg=f"missing install step in {rel}")
            self.assertIn(ff_marker, block, msg=f"missing fast-forward step in {rel}")
            install_idx = block.index(install_marker)
            ff_idx = block.index(ff_marker)
            self.assertLess(install_idx, ff_idx)

    def test_release_workflow_ff_install_shares_secret_gate_with_plate_core_step(self):
        """Install and plate_core.release fast-forward steps use the same secrets gate (#1507 review)."""
        install_name = "Install pinned plate-core for fast-forward"
        ff_name = "Fast-forward release branches to tag (no force push)"
        for rel in (
            ".github/workflows/release.yml",
            "src/plate_core/template_payload/.github/workflows/release.yml",
        ):
            install_if = _fast_forward_step_if(rel, install_name)
            ff_if = _fast_forward_step_if(rel, ff_name)
            self.assertEqual(
                install_if,
                ff_if,
                msg=f"{rel}: install and fast-forward step if: must match",
            )
            self.assertEqual(install_if, FF_SECRET_GATE_IF, msg=rel)
            text = read_text(rel)
            job_block = _fast_forward_release_job_block(text)
            self.assertIn("PLATE_FF_APP_ID: ${{ secrets.PLATE_APP_ID }}", job_block)
            self.assertIn("PLATE_FF_APP_PRIVATE_KEY: ${{ secrets.PLATE_APP_PRIVATE_KEY }}", job_block)

    def test_release_workflow_fast_forward_uses_app_token_and_missing_secret_fallback(self):
        """#1438: FF job uses create-github-app-token; warns and skips push without secrets."""
        repo = read_text(".github/workflows/release.yml")
        payload = read_text("src/plate_core/template_payload/.github/workflows/release.yml")
        repo_block = _fast_forward_release_job_block(repo)
        payload_block = _fast_forward_release_job_block(payload)
        self.assertEqual(repo_block, payload_block)
        for block in (repo_block, payload_block):
            self.assertIn("actions/create-github-app-token@v1", block)
            self.assertIn("id: plate-app-token", block)
            self.assertIn("app-id: ${{ secrets.PLATE_APP_ID }}", block)
            self.assertIn("private-key: ${{ secrets.PLATE_APP_PRIVATE_KEY }}", block)
            self.assertIn("PLATE_FF_APP_ID: ${{ secrets.PLATE_APP_ID }}", block)
            self.assertIn("PLATE_FF_APP_PRIVATE_KEY: ${{ secrets.PLATE_APP_PRIVATE_KEY }}", block)
            self.assertIn("repositories: |", block)
            self.assertIn("${{ github.event.repository.name }}", block)
            self.assertIn("token: ${{ steps.plate-app-token.outputs.token || github.token }}", block)
            self.assertIn("GH_TOKEN: ${{ github.token }}", block)
            self.assertIn("Warn when lifecycle App secrets are missing", block)
            self.assertIn(
                "if: ${{ env.PLATE_FF_APP_ID == '' || env.PLATE_FF_APP_PRIVATE_KEY == '' }}",
                block,
            )
            self.assertIn("if: ${{ env.PLATE_FF_APP_ID != '' && env.PLATE_FF_APP_PRIVATE_KEY != '' }}", block)
            self.assertIn("::warning::", block)
            self.assertIn("Release-branch fast-forward was skipped", block)
            self.assertNotIn("--force", block)
            self.assertNotIn("--force-with-lease", block)

    def test_release_workflows_have_no_secrets_in_step_if_expressions(self):
        """Regression: GitHub Actions rejects secrets.* in step `if:` — use job env (#1444 review)."""
        for rel in (
            ".github/workflows/release.yml",
            "src/plate_core/template_payload/.github/workflows/release.yml",
        ):
            bad = _step_if_secrets_violations(rel)
            self.assertEqual(bad, [], msg=";\n".join(bad) if bad else "")


if __name__ == "__main__":
    unittest.main()
