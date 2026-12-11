#!/usr/bin/env python3
"""Generate plate-pr-gates.yml for plate repo and template payload (#1209)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

import sys

sys.path.insert(0, str(ROOT / "src"))
from plate_core.workflow_runs_on import LINUX_RUNS_ON_VAR_EXPRESSION  # noqa: E402


def _plate_core_pip_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"(?P<ver>[^"]+)"', text, re.MULTILINE)
    if not match:
        raise SystemExit("could not read project version from pyproject.toml")
    return match.group("ver")


def _extract_script_block(workflow_path: Path, anchor: str) -> str:
    text = workflow_path.read_text(encoding="utf-8")
    anchor_idx = text.find(anchor)
    if anchor_idx < 0:
        raise SystemExit(f"anchor {anchor!r} not found in {workflow_path}")
    script_idx = text.find("script: |", anchor_idx)
    if script_idx < 0:
        raise SystemExit(f"script block not found after {anchor!r} in {workflow_path}")
    lines: list[str] = []
    for line in text[script_idx:].splitlines()[1:]:
        if line.startswith("            "):
            lines.append(line[12:])
        elif not line.strip():
            lines.append("")
        else:
            break
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines) + "\n"


def _yaml_script(script: str) -> str:
    indented = "".join(f"            {line}\n" for line in script.splitlines())
    return f"          script: |\n{indented}"


def _enforcing_gate_runtime_else(*, gh_title: str) -> str:
    """Bash else-branch when plate-core cannot be imported (enforcing pr-gates steps)."""
    # Placeholder @@*_RUNTIME_ELSE@@ sits on a line already indented 12 spaces; do not
    # prefix the `else` line again or the generated YAML over-indents (#1571).
    return (
        "else\n"
        '              if [ "${PLATE_GATES_RUNTIME_UNAVAILABLE:-}" = "warn" ]; then\n'
        f'                echo "::warning title={gh_title} (warn-only)::plate-core runtime unavailable; gate downgraded by PLATE_GATES_RUNTIME_UNAVAILABLE=warn."\n'
        "              else\n"
        f'                echo "::error title={gh_title}::plate-core runtime unavailable; install plate-core or set PLATE_GATES_RUNTIME_UNAVAILABLE=warn to downgrade."\n'
        "                exit 1\n"
        "              fi"
    )


HEADER = """name: PLATE PR Gates

# Required status check context: pr-gates (this job id).
# Replaces separate workflows: pr-title-check, pr-issue-link-check,
# pr-documentation-check, feedback-resolution-check, audit, and ci validate-release-pr.

on:
  pull_request:
    types:
      - opened
      - edited
      - synchronize
      - reopened
      - labeled
      - unlabeled
      - milestoned
      - demilestoned
      - ready_for_review
      - closed
  pull_request_review:
    types: [submitted, edited, dismissed]
  pull_request_review_comment:
    types: [created, edited, deleted]
  push:
    branches: [release, 'release-*', 'release-v*']

concurrency:
  # Non-gating label events use an isolated group and must not cancel real gate runs (#1228).
  # Review events use a separate group so they never cancel in-flight pull_request gate runs (#1258).
  group: plate-pr-gates-${{ github.event.pull_request.number || github.ref }}-${{ (github.event_name == 'pull_request_review' || github.event_name == 'pull_request_review_comment') && 'review' || github.event_name == 'pull_request' && contains(fromJSON('["labeled","unlabeled"]'), github.event.action) && !contains(fromJSON('["Feature","Bug","Documentation","Feedback Response","Hardening","no-issue","Release","main-source-override","release-window-override","release-window:open"]'), github.event.label.name) && 'label-noop' || 'gate' }}
  cancel-in-progress: ${{ (github.event_name == 'pull_request_review' || github.event_name == 'pull_request_review_comment') || !(github.event_name == 'pull_request' && contains(fromJSON('["labeled","unlabeled"]'), github.event.action) && !contains(fromJSON('["Feature","Bug","Documentation","Feedback Response","Hardening","no-issue","Release","main-source-override","release-window-override","release-window:open"]'), github.event.label.name)) }}

permissions:
  contents: read
  issues: read
  pull-requests: write
  actions: read

jobs:
  pr-gates:
    name: pr-gates
    if: |
      github.event_name == 'pull_request_review' ||
      github.event_name == 'pull_request_review_comment' ||
      (github.event_name == 'pull_request' && github.event.action != 'closed')
    runs-on: @@LINUX_RUNS_ON@@
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: Gate — PR title
        if: |
          github.event_name == 'pull_request_review' ||
          github.event_name == 'pull_request_review_comment' ||
          (github.event_name == 'pull_request' &&
          contains(fromJSON('["opened","edited","synchronize","reopened","labeled","unlabeled","milestoned","demilestoned","ready_for_review"]'), github.event.action))
        uses: actions/github-script@v8
        with:
@@TITLE_SCRIPT@@

      - name: Gate — issue links
        if: |
          github.event_name == 'pull_request' ||
          github.event_name == 'pull_request_review' ||
          github.event_name == 'pull_request_review_comment'
        uses: actions/github-script@v8
        with:
@@ISSUE_LINK_SCRIPT@@

@@MAIN_SOURCE_RUN@@

@@REVIEWER_MODEL_RUN@@

      - name: Gate — Feature release fragment (labels)
        if: |
          github.event_name == 'pull_request' ||
          github.event_name == 'pull_request_review' ||
          github.event_name == 'pull_request_review_comment'
        id: feature_labels
        uses: actions/github-script@v8
        with:
@@FEATURE_LABELS_SCRIPT@@

@@FEATURE_FRAGMENT_RUN@@

      - name: Gate — Feature release fragment (skip notice)
        if: |
          (github.event_name == 'pull_request' ||
           github.event_name == 'pull_request_review' ||
           github.event_name == 'pull_request_review_comment') &&
          steps.feature_labels.outputs.is_feature != 'true'
        run: echo "Not a Feature PR; release fragment in .agentic/releases/unreleased/ is not required by this check."

      - name: Gate — feedback resolution
        if: |
          github.event_name == 'pull_request_review' ||
          github.event_name == 'pull_request_review_comment' ||
          (github.event_name == 'pull_request' && contains(fromJSON('["opened","reopened","synchronize","ready_for_review","labeled","unlabeled","milestoned","demilestoned","edited"]'), github.event.action))
        uses: actions/github-script@v8
        env:
          PLATE_PR_FEEDBACK_AGENTS: ${{ vars.PLATE_PR_FEEDBACK_AGENTS }}
        with:
@@FEEDBACK_SCRIPT@@

      - name: Gate — audit checkout
        if: |
          github.event_name == 'pull_request_review' ||
          github.event_name == 'pull_request_review_comment' ||
          (github.event_name == 'pull_request' &&
          contains(fromJSON('["opened","synchronize","reopened","edited","labeled","unlabeled","milestoned","demilestoned","ready_for_review"]'), github.event.action))
        run: echo "Audit workflow context loaded (checkout complete)."

      - name: Gate — validate release PR (detect)
        if: |
          github.event_name == 'pull_request' ||
          github.event_name == 'pull_request_review' ||
          github.event_name == 'pull_request_review_comment'
        id: release_gate_detect
        uses: actions/github-script@v8
        with:
@@RELEASE_DETECT_SCRIPT@@

@@VALIDATE_RELEASE_RUN@@
"""

VALIDATE_PLATE = """
      - name: Gate — validate release PR
        if: steps.release_gate_detect.outputs.run == 'true'
        run: |
          set -euo pipefail
          export PYTHONPATH="$GITHUB_WORKSPACE/src"
          python - <<'PY'
          import json
          import os
          import sys
          from pathlib import Path
          from plate_core.release import validate_release_workspace

          report = validate_release_workspace(Path(os.environ["GITHUB_WORKSPACE"]))
          print(json.dumps(report.to_dict(), indent=2))
          if report.errors:
              print("\\n".join(report.errors), file=sys.stderr)
              raise SystemExit(1)
          PY
          RELEASE_TAG="$(python - <<'PY'
          import os
          from pathlib import Path
          from plate_core.release import validate_release_workspace
          report = validate_release_workspace(Path(os.environ["GITHUB_WORKSPACE"]))
          print(report.release_tag)
          PY
          )"
          if git ls-remote --tags origin "refs/tags/${RELEASE_TAG}" | grep -q .; then
            echo "Release tag ${RELEASE_TAG} already exists on origin."
            exit 1
          fi
"""

VALIDATE_TEMPLATE = """
      - name: Gate — validate release PR
        if: steps.release_gate_detect.outputs.run == 'true'
        env:
          BASE_SHA: ${{ steps.release_gate_detect.outputs.base_sha }}
          HEAD_SHA: ${{ steps.release_gate_detect.outputs.head_sha }}
        run: |
          set -euo pipefail
          release_files="$(git diff --name-only "${BASE_SHA}" "${HEAD_SHA}" | grep -E '^\\.agentic/releases/v[0-9]+\\.[0-9]+\\.[0-9]+/release\\.json$' || true)"
          release_file_count="$(printf '%s\\n' "${release_files}" | sed '/^$/d' | wc -l | tr -d ' ')"
          if [ "${release_file_count}" -ne 1 ]; then
            echo "Expected exactly one changed versioned release artifact in the PR, found ${release_file_count}."
            printf '%s\\n' "${release_files}"
            exit 1
          fi
          release_file="$(printf '%s\\n' "${release_files}" | sed -n '1p')"
          release_tag="$(python - "${release_file}" <<'PY'
          import json
          import sys
          with open(sys.argv[1], encoding="utf-8") as fh:
              data = json.load(fh)
          version = data.get("version")
          if not isinstance(version, str) or not version:
              raise SystemExit("release.json must include a non-empty string version")
          print(f"v{version}")
          PY
          )"
          if git ls-remote --tags origin "refs/tags/${release_tag}" | grep -q .; then
            echo "Release tag ${release_tag} already exists on origin."
            exit 1
          fi
"""

MAIN_SOURCE_PLATE = """
      - name: Gate — main source
        if: |
          github.event_name == 'pull_request' ||
          github.event_name == 'pull_request_review' ||
          github.event_name == 'pull_request_review_comment'
        env:
          GH_TOKEN: ${{ github.token }}
        run: |
          # pr-gates failure marker: main-source
          set -euo pipefail
          export PYTHONPATH="${GITHUB_WORKSPACE}/src"
          pr_number="${{ github.event.pull_request.number }}"
          base_ref="$(gh api "repos/${GITHUB_REPOSITORY}/pulls/${pr_number}" --jq .base.ref)"
          head_ref="$(gh api "repos/${GITHUB_REPOSITORY}/pulls/${pr_number}" --jq .head.ref)"
          labels="$(gh api "repos/${GITHUB_REPOSITORY}/pulls/${pr_number}" --jq '[.labels[].name] | join(",")')"
          python3 -m plate_core.pr_main_source_gate --base "${base_ref}" --head "${head_ref}" --labels "${labels}"
"""

RELEASE_WINDOW_PLATE = """
      - name: Gate — release window
        if: |
          github.event_name == 'pull_request' ||
          github.event_name == 'pull_request_review' ||
          github.event_name == 'pull_request_review_comment'
        env:
          GITHUB_REPOSITORY: ${{ github.repository }}
          GH_TOKEN: ${{ github.token }}
        run: |
          # pr-gates failure marker: release-window
          set -euo pipefail
          export PYTHONPATH="${GITHUB_WORKSPACE}/src"
          pr_number="${{ github.event.pull_request.number }}"
          base_ref="$(gh api "repos/${GITHUB_REPOSITORY}/pulls/${pr_number}" --jq .base.ref)"
          labels="$(gh api "repos/${GITHUB_REPOSITORY}/pulls/${pr_number}" --jq '[.labels[].name] | join(",")')"
          python3 -m plate_core.pr_release_window_gate --base "${base_ref}" --labels "${labels}"
"""

MAIN_SOURCE_TEMPLATE = """
      - name: Gate — main source
        if: |
          github.event_name == 'pull_request' ||
          github.event_name == 'pull_request_review' ||
          github.event_name == 'pull_request_review_comment'
        env:
          GH_TOKEN: ${{ github.token }}
          PLATE_GATES_RUNTIME_UNAVAILABLE: ${{ vars.PLATE_GATES_RUNTIME_UNAVAILABLE }}
        run: |
          # pr-gates failure marker: main-source
          set -euo pipefail
          pr_number="${{ github.event.pull_request.number }}"
          base_ref="$(gh api "repos/${GITHUB_REPOSITORY}/pulls/${pr_number}" --jq .base.ref)"
          head_ref="$(gh api "repos/${GITHUB_REPOSITORY}/pulls/${pr_number}" --jq .head.ref)"
          labels="$(gh api "repos/${GITHUB_REPOSITORY}/pulls/${pr_number}" --jq '[.labels[].name] | join(",")')"
          run_main_source_gate() {
            python3 -m plate_core.pr_main_source_gate --base "${base_ref}" --head "${head_ref}" --labels "${labels}"
          }
          if [ -d "${GITHUB_WORKSPACE}/src/plate_core" ]; then
            export PYTHONPATH="${GITHUB_WORKSPACE}/src"
            run_main_source_gate
          elif python3 -c "import plate_core.pr_main_source_gate" 2>/dev/null; then
            run_main_source_gate
          else
            python3 -m pip install --quiet --disable-pip-version-check "plate-core==@@PLATE_CORE_VERSION@@" || true
            if python3 -c "import plate_core.pr_main_source_gate" 2>/dev/null; then
              run_main_source_gate
            @@MAIN_SOURCE_RUNTIME_ELSE@@
            fi
          fi
"""

RELEASE_WINDOW_TEMPLATE = """
      - name: Gate — release window
        if: |
          github.event_name == 'pull_request' ||
          github.event_name == 'pull_request_review' ||
          github.event_name == 'pull_request_review_comment'
        env:
          GITHUB_REPOSITORY: ${{ github.repository }}
          GH_TOKEN: ${{ github.token }}
          PLATE_GATES_RUNTIME_UNAVAILABLE: ${{ vars.PLATE_GATES_RUNTIME_UNAVAILABLE }}
        run: |
          # pr-gates failure marker: release-window
          set -euo pipefail
          pr_number="${{ github.event.pull_request.number }}"
          base_ref="$(gh api "repos/${GITHUB_REPOSITORY}/pulls/${pr_number}" --jq .base.ref)"
          labels="$(gh api "repos/${GITHUB_REPOSITORY}/pulls/${pr_number}" --jq '[.labels[].name] | join(",")')"
          run_release_window_gate() {
            python3 -m plate_core.pr_release_window_gate --base "${base_ref}" --labels "${labels}"
          }
          if [ -d "${GITHUB_WORKSPACE}/src/plate_core" ]; then
            export PYTHONPATH="${GITHUB_WORKSPACE}/src"
            run_release_window_gate
          elif python3 -c "import plate_core.pr_release_window_gate" 2>/dev/null; then
            run_release_window_gate
          else
            python3 -m pip install --quiet --disable-pip-version-check "plate-core==@@PLATE_CORE_VERSION@@" || true
            if python3 -c "import plate_core.pr_release_window_gate" 2>/dev/null; then
              run_release_window_gate
            @@RELEASE_WINDOW_RUNTIME_ELSE@@
            fi
          fi
"""

REVIEWER_MODEL_PLATE = """
      - name: Gate — reviewer model
        if: |
          github.event_name == 'pull_request' ||
          github.event_name == 'pull_request_review' ||
          github.event_name == 'pull_request_review_comment'
        env:
          GH_TOKEN: ${{ github.token }}
        run: |
          # pr-gates failure marker: Reviewer model must differ from author model
          set -euo pipefail
          export PYTHONPATH="${GITHUB_WORKSPACE}/src"
          pr_number="${{ github.event.pull_request.number }}"
          body="$(gh api "repos/${GITHUB_REPOSITORY}/pulls/${pr_number}" --jq .body)"
          printf '%s' "${body}" | python3 -m plate_core.pr_reviewer_model_gate --stdin
"""

FEATURE_FRAGMENT_PLATE = """
      - name: Gate — Feature release fragment
        if: |
          (github.event_name == 'pull_request' ||
           github.event_name == 'pull_request_review' ||
           github.event_name == 'pull_request_review_comment') &&
          steps.feature_labels.outputs.is_feature == 'true'
        env:
          GH_TOKEN: ${{ github.token }}
          GITHUB_REPOSITORY: ${{ github.repository }}
        run: |
          # pr-gates failure marker: release fragment JSON
          set -euo pipefail
          export PYTHONPATH="${GITHUB_WORKSPACE}/src"
          pr_number="${{ github.event.pull_request.number }}"
          labels="$(gh api "repos/${GITHUB_REPOSITORY}/pulls/${pr_number}" --jq '[.labels[].name] | join(",")')"
          python3 -m plate_core.pr_release_fragment_gate \\
            --labels "${labels}" \\
            --pr-number "${pr_number}" \\
            --workspace "${GITHUB_WORKSPACE}"
"""

FEATURE_FRAGMENT_TEMPLATE = """
      - name: Gate — Feature release fragment
        if: |
          (github.event_name == 'pull_request' ||
           github.event_name == 'pull_request_review' ||
           github.event_name == 'pull_request_review_comment') &&
          steps.feature_labels.outputs.is_feature == 'true'
        env:
          GH_TOKEN: ${{ github.token }}
          GITHUB_REPOSITORY: ${{ github.repository }}
          PLATE_GATES_RUNTIME_UNAVAILABLE: ${{ vars.PLATE_GATES_RUNTIME_UNAVAILABLE }}
        run: |
          # pr-gates failure marker: release fragment JSON
          set -euo pipefail
          pr_number="${{ github.event.pull_request.number }}"
          labels="$(gh api "repos/${GITHUB_REPOSITORY}/pulls/${pr_number}" --jq '[.labels[].name] | join(",")')"
          run_release_fragment_gate() {
            python3 -m plate_core.pr_release_fragment_gate \\
              --labels "${labels}" \\
              --pr-number "${pr_number}" \\
              --workspace "${GITHUB_WORKSPACE}"
          }
          if [ -d "${GITHUB_WORKSPACE}/src/plate_core" ]; then
            export PYTHONPATH="${GITHUB_WORKSPACE}/src"
            run_release_fragment_gate
          elif python3 -c "import plate_core.pr_release_fragment_gate" 2>/dev/null; then
            run_release_fragment_gate
          else
            python3 -m pip install --quiet --disable-pip-version-check "plate-core==@@PLATE_CORE_VERSION@@" || true
            if python3 -c "import plate_core.pr_release_fragment_gate" 2>/dev/null; then
              run_release_fragment_gate
            @@FRAGMENT_RUNTIME_ELSE@@
            fi
          fi
"""

REVIEWER_MODEL_TEMPLATE = """
      - name: Gate — reviewer model
        if: |
          github.event_name == 'pull_request' ||
          github.event_name == 'pull_request_review' ||
          github.event_name == 'pull_request_review_comment'
        env:
          GH_TOKEN: ${{ github.token }}
          PLATE_GATES_RUNTIME_UNAVAILABLE: ${{ vars.PLATE_GATES_RUNTIME_UNAVAILABLE }}
        run: |
          # pr-gates failure marker: Reviewer model must differ from author model
          set -euo pipefail
          pr_number="${{ github.event.pull_request.number }}"
          body="$(gh api "repos/${GITHUB_REPOSITORY}/pulls/${pr_number}" --jq .body)"
          run_reviewer_model_gate() {
            printf '%s' "${body}" | python3 -m plate_core.pr_reviewer_model_gate --stdin
          }
          if [ -d "${GITHUB_WORKSPACE}/src/plate_core" ]; then
            export PYTHONPATH="${GITHUB_WORKSPACE}/src"
            run_reviewer_model_gate
          elif python3 -c "import plate_core.pr_reviewer_model_gate" 2>/dev/null; then
            run_reviewer_model_gate
          else
            python3 -m pip install --quiet --disable-pip-version-check "plate-core==@@PLATE_CORE_VERSION@@" || true
            if python3 -c "import plate_core.pr_reviewer_model_gate" 2>/dev/null; then
              run_reviewer_model_gate
            @@REVIEWER_MODEL_RUNTIME_ELSE@@
            fi
          fi
"""

MARK_IMPLEMENTED_PLATE = """
  mark-implemented-on-release-merge:
    if: |
      (github.event_name == 'pull_request' &&
       github.event.action == 'closed' &&
       github.event.pull_request.merged == true &&
       (startsWith(github.event.pull_request.base.ref, 'release') ||
        github.event.pull_request.base.ref == 'release' ||
        startsWith(github.event.pull_request.base.ref, 'epic/'))) ||
      (github.event_name == 'push' &&
       (startsWith(github.ref, 'refs/heads/release') || startsWith(github.ref, 'refs/heads/epic/')))
    runs-on: @@LINUX_RUNS_ON@@
    permissions:
      contents: read
      issues: write
      pull-requests: read
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 1

      - name: Mark implemented + auto-close linked issues (integration merge)
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          set -euo pipefail
          export PYTHONPATH="${GITHUB_WORKSPACE}/src"
          python3 -m plate_core.gh_actions_mark_implemented
"""

MARK_IMPLEMENTED_TEMPLATE = """
  mark-implemented-on-release-merge:
    if: |
      (github.event_name == 'pull_request' &&
       github.event.action == 'closed' &&
       github.event.pull_request.merged == true &&
       (startsWith(github.event.pull_request.base.ref, 'release') ||
        github.event.pull_request.base.ref == 'release' ||
        startsWith(github.event.pull_request.base.ref, 'epic/'))) ||
      (github.event_name == 'push' &&
       (startsWith(github.ref, 'refs/heads/release') || startsWith(github.ref, 'refs/heads/epic/')))
    runs-on: @@LINUX_RUNS_ON@@
    permissions:
      contents: read
      issues: write
      pull-requests: read
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 1

      - name: Mark implemented + auto-close linked issues (integration merge)
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          set -euo pipefail
          run_mark_implemented() {
            export PYTHONPATH="${GITHUB_WORKSPACE}/src"
            python3 -m plate_core.gh_actions_mark_implemented
          }
          if [ -d "${GITHUB_WORKSPACE}/src/plate_core" ]; then
            run_mark_implemented
          elif python3 -c "import plate_core.gh_actions_mark_implemented" 2>/dev/null; then
            run_mark_implemented
          else
            python3 -m pip install --quiet --disable-pip-version-check "plate-core==@@PLATE_CORE_VERSION@@" || true
            if python3 -c "import plate_core.gh_actions_mark_implemented" 2>/dev/null; then
              run_mark_implemented
            else
              # Post-merge side effect, not a merge gate — stay warn-only when runtime is missing.
              echo "::warning title=Integration merge (warn-only)::plate-core runtime unavailable; skipping mark-implemented until plate-core is installed."
            fi
          fi
"""


def _fill_enforcing_runtime_else_blocks(text: str) -> str:
    return (
        text.replace(
            "@@MAIN_SOURCE_RUNTIME_ELSE@@",
            _enforcing_gate_runtime_else(gh_title="Main source"),
        )
        .replace(
            "@@RELEASE_WINDOW_RUNTIME_ELSE@@",
            _enforcing_gate_runtime_else(gh_title="Release window"),
        )
        .replace(
            "@@REVIEWER_MODEL_RUNTIME_ELSE@@",
            _enforcing_gate_runtime_else(gh_title="Reviewer model"),
        )
        .replace(
            "@@FRAGMENT_RUNTIME_ELSE@@",
            _enforcing_gate_runtime_else(gh_title="Release fragment"),
        )
    )


def build(variant: str) -> str:
    gates_src = ROOT / ".github/workflows/plate-pr-gates.yml"
    title_script = _yaml_script(
        _extract_script_block(gates_src, "Gate — PR title")
    )
    issue_link_script = _yaml_script(
        _extract_script_block(gates_src, "Gate — issue links")
    )
    feature_labels_script = _yaml_script(
        _extract_script_block(gates_src, "Gate — Feature release fragment (labels)")
    )
    feature_fragment_run = (
        FEATURE_FRAGMENT_PLATE if variant == "plate" else FEATURE_FRAGMENT_TEMPLATE
    )
    if variant != "plate":
        feature_fragment_run = _fill_enforcing_runtime_else_blocks(
            feature_fragment_run
        ).replace("@@PLATE_CORE_VERSION@@", _plate_core_pip_version())
    release_detect_script = _yaml_script(
        _extract_script_block(gates_src, "Gate — validate release PR (detect)")
    )
    feedback_script = _yaml_script(
        _extract_script_block(gates_src, "Gate — feedback resolution")
    )
    validate_run = VALIDATE_PLATE if variant == "plate" else VALIDATE_TEMPLATE
    if variant == "plate":
        main_source_run = MAIN_SOURCE_PLATE + RELEASE_WINDOW_PLATE
        reviewer_run = REVIEWER_MODEL_PLATE
    else:
        template_gates = _fill_enforcing_runtime_else_blocks(
            MAIN_SOURCE_TEMPLATE + RELEASE_WINDOW_TEMPLATE + REVIEWER_MODEL_TEMPLATE
        ).replace("@@PLATE_CORE_VERSION@@", _plate_core_pip_version())
        main_marker = "      - name: Gate — reviewer model"
        main_source_run, reviewer_run = template_gates.split(main_marker, 1)
        reviewer_run = main_marker + reviewer_run
    body = HEADER.replace("@@LINUX_RUNS_ON@@", LINUX_RUNS_ON_VAR_EXPRESSION)
    body = body.replace("@@TITLE_SCRIPT@@", title_script)
    body = body.replace("@@ISSUE_LINK_SCRIPT@@", issue_link_script)
    body = body.replace("@@MAIN_SOURCE_RUN@@", main_source_run.lstrip("\n").rstrip())
    body = body.replace("@@REVIEWER_MODEL_RUN@@", reviewer_run.lstrip("\n").rstrip())
    body = body.replace("@@FEATURE_LABELS_SCRIPT@@", feature_labels_script)
    body = body.replace("@@FEATURE_FRAGMENT_RUN@@", feature_fragment_run.lstrip("\n").rstrip())
    body = body.replace("@@RELEASE_DETECT_SCRIPT@@", release_detect_script)
    body = body.replace("@@FEEDBACK_SCRIPT@@", feedback_script)
    body = body.replace(
        "@@VALIDATE_RELEASE_RUN@@", validate_run.lstrip("\n").rstrip() + "\n"
    )
    if variant == "plate":
        body += MARK_IMPLEMENTED_PLATE
    else:
        body += MARK_IMPLEMENTED_TEMPLATE.replace(
            "@@PLATE_CORE_VERSION@@", _plate_core_pip_version()
        )
    return body.replace("@@LINUX_RUNS_ON@@", LINUX_RUNS_ON_VAR_EXPRESSION)


def main() -> None:
    targets = {
        "plate": ROOT / ".github/workflows/plate-pr-gates.yml",
        "template": ROOT
        / "src/plate_core/template_payload/.github/workflows/plate-pr-gates.yml",
    }
    for variant, path in targets.items():
        path.write_text(build(variant), encoding="utf-8")
        print(f"wrote {path}")


if __name__ == "__main__":
    main()
