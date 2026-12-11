"""Contract for the merged PLATE PR gates workflow (#1209).

The GitHub required status check context is the job id ``pr-gates`` in
``.github/workflows/plate-pr-gates.yml``.
"""

from __future__ import annotations

import re
from pathlib import Path

# Job id reported to branch protection / PR checks UI.
PLATE_PR_GATES_CHECK_NAME = "pr-gates"

# PR type / process labels that should re-run merged gates on labeled/unlabeled events.
PLATE_PR_GATES_LABELS: frozenset[str] = frozenset(
    {
        "Feature",
        "Bug",
        "Documentation",
        "Feedback Response",
        "Hardening",
        "no-issue",
        "Release",
        "main-source-override",
        "release-window-override",
        "release-window:open",
    }
)

PLATE_PR_GATES_LABELS_JSON = '["Feature","Bug","Documentation","Feedback Response","Hardening","no-issue","Release","main-source-override","release-window-override","release-window:open"]'

# Matches Feature/Hardening fragment paths enforced by plate-pr-gates and gh plate pr verify (#1576).
RELEASE_FRAGMENT_PATH_RE = re.compile(
    r"^\.agentic/releases/(?:unreleased|epic-\d+-[^/]+)/[^/]+\.json$",
    re.IGNORECASE,
)

_FRAGMENT_PATH_JS_ASSIGN_RE = re.compile(
    r"const fragmentPath =\s*(?:\n\s*)?/[^;]+/i?;",
    re.MULTILINE,
)

RELEASE_FRAGMENT_GATE_FAILURE_LINES = (
    "Feature and Hardening pull requests must include a release fragment JSON under "
    ".agentic/releases/unreleased/<slug>.json or .agentic/releases/epic-<NNN>-<slug>/<file>.json. "
    "See .agentic/releases/unreleased/README.md for the required schema. "
    "If this PR is not a Feature or Hardening PR, remove the type label."
)

HARDENING_RELEASE_FRAGMENT_FAILURE_LINES = (
    "Hardening pull requests must add a new release fragment JSON at "
    ".agentic/releases/unreleased/<slug>.json with change_type \"hardening\". "
    "Epic directories (.agentic/releases/epic-<NNN>-<slug>/) are not accepted for "
    "Hardening PRs. The fragment file must be newly added in this PR (not only "
    "modified). See `.agentic/releases/unreleased/README.md`."
)

# Matches Hardening-only unreleased fragment paths (not epic-*).
UNRELEASED_FRAGMENT_PATH_RE = re.compile(
    r"^\.agentic/releases/unreleased/[^/]+\.json$",
    re.IGNORECASE,
)

RELEASE_FRAGMENT_GATE_CLI_MODULE = "plate_core.pr_release_fragment_gate"

# Unique substring for validate_merged_pr_gates_workflow (must stay in injected setFailed text).
RELEASE_FRAGMENT_GATE_FAILURE_MARKER = "release fragment JSON"
if RELEASE_FRAGMENT_GATE_FAILURE_MARKER not in RELEASE_FRAGMENT_GATE_FAILURE_LINES:
    raise RuntimeError(
        "RELEASE_FRAGMENT_GATE_FAILURE_MARKER must be a substring of RELEASE_FRAGMENT_GATE_FAILURE_LINES"
    )


def release_fragment_path_js_expression() -> str:
    """ECMAScript RegExp literal for plate-pr-gates (flags match IGNORECASE on Python regex)."""
    body = RELEASE_FRAGMENT_PATH_RE.pattern.replace("/", r"\/")
    if RELEASE_FRAGMENT_PATH_RE.flags & re.IGNORECASE:
        return f"/{body}/i"
    return f"/{body}/"


def _release_fragment_gate_set_failed_js() -> str:
    """First line of core.setFailed for the Feature/Hardening fragment gate."""
    text = RELEASE_FRAGMENT_GATE_FAILURE_LINES.replace("'", "\\'")
    return f"core.setFailed('{text}');"


def inject_release_fragment_gate_script(script: str) -> str:
    """Replace hand-written fragmentPath regex and failure copy with generated values (#1576)."""
    expr = release_fragment_path_js_expression()
    if not _FRAGMENT_PATH_JS_ASSIGN_RE.search(script):
        raise ValueError("Feature fragment gate script missing const fragmentPath assignment")
    line = f"const fragmentPath = {expr};"
    script = _FRAGMENT_PATH_JS_ASSIGN_RE.sub(lambda _m: line, script, count=1)
    # Replace multi-line setFailed for fragment gate
    fail_re = re.compile(
        r"if \(!hasReleaseChangeFile\) \{\s*core\.setFailed\([^;]+\);\s*\}",
        re.DOTALL,
    )
    if not fail_re.search(script):
        raise ValueError("Feature fragment gate script missing hasReleaseChangeFile failure block")
    return fail_re.sub(
        f"if (!hasReleaseChangeFile) {{\n              {_release_fragment_gate_set_failed_js()}\n            }}",
        script,
        count=1,
    )

# Status check contexts superseded by PLATE_PR_GATES_CHECK_NAME.
DEPRECATED_PR_GATE_CHECK_CONTEXTS: frozenset[str] = frozenset(
    {
        "check-pr-title",
        "check-issue-links",
        "feature-change-files",
        "feedback-resolution",
        "audit",
        "validate-release-pr",
    }
)

# Current recommended required contexts for PLATE repos (plus repo-specific checks).
RECOMMENDED_REQUIRED_CHECK_CONTEXTS: tuple[str, ...] = (
    "labels",
    PLATE_PR_GATES_CHECK_NAME,
    "test",
)

# Each gate must appear as a named workflow step and fail with a distinct message.
PR_GATE_STEP_CONTRACTS: tuple[dict[str, str], ...] = (
    {
        "step_name": "Gate — PR title",
        "failure_marker": "Invalid PR title format",
    },
    {
        "step_name": "Gate — issue links",
        "failure_marker": "No linked issue detected",
    },
    {
        "step_name": "Gate — main source",
        "failure_marker": "main-source",
    },
    {
        "step_name": "Gate — release window",
        "failure_marker": "release-window",
    },
    {
        "step_name": "Gate — reviewer model",
        "failure_marker": "Reviewer model must differ from author model",
    },
    {
        "step_name": "Gate — Feature release fragment",
        "failure_marker": RELEASE_FRAGMENT_GATE_FAILURE_MARKER,
    },
    {
        "step_name": "Gate — feedback resolution",
        "failure_marker": "CHANGES_REQUESTED",
    },
    {
        "step_name": "Gate — audit checkout",
        "failure_marker": "",  # placeholder gate; no failure path today
    },
    {
        "step_name": "Gate — validate release PR",
        "failure_marker": "already exists on origin",
    },
)


def workflow_paths(repo_root: Path | None = None) -> tuple[Path, Path]:
    root = repo_root or Path(__file__).resolve().parents[2]
    return (
        root / ".github" / "workflows" / "plate-pr-gates.yml",
        root
        / "src"
        / "plate_core"
        / "template_payload"
        / ".github"
        / "workflows"
        / "plate-pr-gates.yml",
    )


def find_stale_required_check_contexts(contexts: list[str]) -> list[str]:
    """Return deprecated gate contexts still present in branch protection."""
    present = {c.strip() for c in contexts if c and c.strip()}
    return sorted(present & DEPRECATED_PR_GATE_CHECK_CONTEXTS)


def missing_recommended_check_contexts(contexts: list[str]) -> list[str]:
    """Return recommended contexts absent from branch protection (case-insensitive)."""
    present = {c.strip().lower() for c in contexts if c and c.strip()}
    return sorted(
        name
        for name in RECOMMENDED_REQUIRED_CHECK_CONTEXTS
        if name.lower() not in present
    )


def validate_merged_pr_gates_workflow(text: str) -> list[str]:
    """Return human-readable errors when the merged workflow drifts from contract."""
    errors: list[str] = []
    if "jobs:" not in text or "pr-gates:" not in text:
        errors.append("missing pr-gates job")
    if f"name: {PLATE_PR_GATES_CHECK_NAME}" not in text and "pr-gates:" not in text:
        errors.append("missing pr-gates job id")
    for gate in PR_GATE_STEP_CONTRACTS:
        step = gate["step_name"]
        if f"name: {step}" not in text:
            errors.append(f"missing step: {step}")
        marker = gate.get("failure_marker") or ""
        if marker and marker not in text:
            errors.append(f"missing failure marker for {step}: {marker!r}")
    label_errors = validate_pr_gates_multi_label_event_safety(text)
    errors.extend(label_errors)
    errors.extend(validate_pr_gates_review_event_safety(text))
    errors.extend(validate_feature_fragment_gate_on_all_admitted_pr_events(text))
    errors.extend(validate_closing_keyword_parsing_contract(text))
    errors.extend(validate_sidebar_link_replay_contract(text))
    errors.extend(validate_feature_fragment_ignores_removed_files(text))
    errors.extend(validate_feature_fragment_js_regex_matches_python(text))
    return errors


_FEATURE_FRAGMENT_GATE_IF = re.compile(
    r"(?m)^      - name: Gate — Feature release fragment\n"
    r"        if: \|\n"
    r"((?:          .+\n)+?)"
    r"(?:        env:\n(?:          .+\n)+?)?"
    r"        (?:uses: actions/github-script@v8\n|run: \|\n)"
)


def validate_feature_fragment_gate_on_all_admitted_pr_events(text: str) -> list[str]:
    """Feature fragment gate must run on every admitted pull_request when Feature (#1239).

    Non-gating labeled events (e.g. area:*, risk:*) admit the pr-gates job; skipping the
    fragment step would let the check pass without enforcing unreleased fragments.
    """
    errors: list[str] = []
    match = _FEATURE_FRAGMENT_GATE_IF.search(text)
    if not match:
        errors.append("missing Feature release fragment gate step with multiline if")
        return errors
    if_block = match.group(1)
    if "steps.feature_labels.outputs.is_feature == 'true'" not in if_block:
        errors.append(
            "Feature release fragment gate if must depend on steps.feature_labels.outputs.is_feature"
        )
    if "github.event.action" in if_block or "github.event.label" in if_block:
        errors.append(
            "Feature release fragment gate if must not restrict pull_request actions or "
            "label names (area:* / risk:* labeled events must still enforce fragments)"
        )
    return errors


def validate_pr_gates_multi_label_event_safety(text: str) -> list[str]:
    """Ensure non-gating label events cannot cancel gate runs or skip the pr-gates job (#1228)."""
    errors: list[str] = []
    if "concurrency:" not in text:
        errors.append("missing concurrency block")
        return errors
    if re.search(r"cancel-in-progress:\s*true\s*$", text, re.MULTILINE):
        errors.append(
            "concurrency cancel-in-progress must not be unconditionally true "
            "(non-gating labeled events must not cancel in-progress gate runs)"
        )
    if "label-noop" not in text:
        errors.append("missing label-noop concurrency group suffix for non-gating labels")
    if "cancel-in-progress: ${{" not in text:
        errors.append("missing conditional cancel-in-progress expression")
    skip_job_pattern = (
        r"contains\(fromJSON\('\[\"labeled\",\"unlabeled\"\]'\), github\.event\.action\)"
        r"\s*&&\s*contains\(fromJSON\('" + re.escape(PLATE_PR_GATES_LABELS_JSON) + r"'\)"
    )
    if re.search(skip_job_pattern, text):
        errors.append(
            "pr-gates job must not skip on non-gating labeled/unlabeled events "
            "(skipped checks satisfy required status)"
        )
    if "github.event.action != 'closed'" not in text:
        errors.append("pr-gates job should run for all pull_request actions except closed")
    return errors


_REVIEW_EVENT_EQ = re.compile(
    r"github\.event_name\s*==\s*['\"]pull_request_review['\"]"
)
_REVIEW_COMMENT_EVENT_EQ = re.compile(
    r"github\.event_name\s*==\s*['\"]pull_request_review_comment['\"]"
)


def _step_if_requires_both_review_events(if_block: str) -> list[str]:
    """Both review event equalities must appear; substring checks are insufficient (#1258)."""
    errors: list[str] = []
    if not _REVIEW_EVENT_EQ.search(if_block):
        errors.append("missing exact github.event_name == 'pull_request_review' comparison")
    if not _REVIEW_COMMENT_EVENT_EQ.search(if_block):
        errors.append(
            "missing exact github.event_name == 'pull_request_review_comment' comparison"
        )
    return errors


def validate_pr_gates_review_event_safety(text: str) -> list[str]:
    """Review events must not cancel full gate runs or skip non-feedback gates (#1258)."""
    errors: list[str] = []
    if "concurrency:" not in text:
        errors.append("missing concurrency block for review-event safety")
        return errors
    if "'review'" not in text and '"review"' not in text:
        errors.append(
            "concurrency group must include a review suffix for pull_request_review events"
        )
    if "pull_request_review_comment" not in text.split("concurrency:")[1].split("jobs:")[0]:
        errors.append(
            "concurrency block must treat pull_request_review_comment like review events"
        )
    if "loadPullRequest" not in text:
        errors.append(
            "review-event gate runs must fetch fresh PR state via loadPullRequest helper"
        )
    title_idx = text.find("Gate — PR title")
    if title_idx >= 0:
        title_block = text[title_idx : title_idx + 800]
        title_if = title_block.split("uses:")[0]
        for msg in _step_if_requires_both_review_events(title_if):
            errors.append(f"Gate — PR title if: {msg}")
    issue_idx = text.find("Gate — issue links")
    if issue_idx >= 0:
        issue_if = text[issue_idx : issue_idx + 500].split("uses:")[0]
        for msg in _step_if_requires_both_review_events(issue_if):
            errors.append(f"Gate — issue links if: {msg}")
    labels_idx = text.find("Gate — Feature release fragment (labels)")
    if labels_idx >= 0:
        labels_block = text[labels_idx : labels_idx + 1200]
        if "loadPullRequest" not in labels_block:
            errors.append(
                "Feature release fragment (labels) must fetch current labels via loadPullRequest"
            )
    if "Select runs-on for heavy jobs" in text:
        errors.append(
            "pr-gates job must not run plate-select-runs-on without using its output "
            "(remove the step or wire runs-on from a probe job)"
        )
    return errors


_LOOSE_MARK_CLOSING = re.compile(r"#\?\(\\d\+\)")


def validate_closing_keyword_parsing_contract(text: str) -> list[str]:
    """Closing-keyword scans must ignore code/comments and require explicit #N or URL (#1231)."""
    errors: list[str] = []
    if "stripClosingScanText" not in text:
        errors.append("missing stripClosingScanText helper for closing-keyword scans")
    if "bodyHasStrictClosingKeyword" not in text:
        errors.append(
            "issue-link gate must validate closing keywords with bodyHasStrictClosingKeyword "
            "(owner/repo URLs, not loose github.com/.../issues/ pattern)"
        )
    if _LOOSE_MARK_CLOSING.search(text):
        errors.append(
            "mark-implemented closing parser must not use optional # before issue number (#?)"
        )
    mark_idx = text.find("mark-implemented-on-release-merge")
    if mark_idx < 0:
        mark_idx = text.find("Mark implemented")
    if mark_idx >= 0:
        mark_block = text[mark_idx : mark_idx + 4000]
        if "#?(\\d+)" in mark_block or "#?(\\d" in mark_block:
            errors.append("mark-implemented uses loose optional-hash closing pattern")
    issue_idx = text.find("Gate — issue links")
    if issue_idx >= 0:
        issue_block = text[issue_idx : issue_idx + 8000]
        if "closingIssuesReferences" in issue_block:
            errors.append(
                "issue-link gate should not rely on closingIssuesReferences (GitHub loose parse)"
            )
    return errors


def validate_sidebar_link_replay_contract(text: str) -> list[str]:
    """Sidebar links must replay CONNECTED/DISCONNECTED timeline in order (#1231)."""
    errors: list[str] = []
    issue_idx = text.find("Gate — issue links")
    if issue_idx < 0:
        errors.append("missing Gate — issue links step for sidebar replay contract")
        return errors
    block = text[issue_idx : issue_idx + 12000]
    if "CONNECTED_EVENT, DISCONNECTED_EVENT" not in block:
        errors.append(
            "issue-link gate must paginate CONNECTED_EVENT and DISCONNECTED_EVENT together"
        )
    if "createdAt" not in block:
        errors.append("issue-link sidebar replay must sort timeline events by createdAt")
    if "Issue { id" not in block:
        errors.append(
            "issue-link sidebar replay must track issues by global node id, not number alone"
        )
    if "disconnectedItems:" in block:
        errors.append(
            "issue-link gate must not use separate disconnectedItems subtract pass"
        )
    return errors


def validate_feature_fragment_ignores_removed_files(text: str) -> list[str]:
    """Feature fragment gate must ignore pulls.listFiles entries with status removed (#1231)."""
    errors: list[str] = []
    frag_idx = text.find("Gate — Feature release fragment\n        if:")
    if frag_idx < 0:
        frag_idx = text.find("Gate — Feature release fragment")
    if frag_idx < 0:
        errors.append("missing Feature release fragment gate for removed-file contract")
        return errors
    block = text[frag_idx : frag_idx + 3500]
    removed_filter_ok = (
        'status !== "removed"' in block
        or "status !== 'removed'" in block
        or RELEASE_FRAGMENT_GATE_CLI_MODULE in block
    )
    if not removed_filter_ok:
        errors.append(
            'Feature fragment gate must filter listFiles with status !== "removed"'
        )
    if "hasLegacyFile" in block:
        errors.append(
            "Feature fragment gate must not accept versioned .agentic/releases/**/*.json paths (#1576)"
        )
    gate_runtime_ok = RELEASE_FRAGMENT_GATE_CLI_MODULE in block or (
        "fragmentPath" in block or "hasFragment" in block
    )
    if not gate_runtime_ok:
        errors.append(
            "Feature fragment gate must invoke plate_core release-fragment gate or match "
            "unreleased or epic-* JSON fragment paths (#1576)"
        )
    return errors


def validate_feature_fragment_js_regex_matches_python(text: str) -> list[str]:
    """Workflow invokes plate-core release fragment gate (#1604); legacy JS regex optional."""
    errors: list[str] = []
    frag_idx = text.find("Gate — Feature release fragment")
    if frag_idx < 0:
        return errors
    block = text[frag_idx : frag_idx + 3500]
    if RELEASE_FRAGMENT_GATE_CLI_MODULE in block:
        if RELEASE_FRAGMENT_GATE_FAILURE_MARKER not in block:
            errors.append(
                "Feature fragment gate run step must include release fragment failure marker comment"
            )
        return errors
    expected = release_fragment_path_js_expression()
    if expected not in block:
        errors.append(
            f"Feature fragment gate must use generated JS regex {expected!r} "
            "(run scripts/build_plate_pr_gates_workflow.py)"
        )
    return errors


def normalize_workflow_for_parity(text: str) -> str:
    """Drop variant-specific release validation blocks for template vs plate parity."""
    # Plate monorepo uses validate_release_workspace; template uses git diff on release.json.
    text = re.sub(
        r"\n      - name: Gate — validate release PR\n.*?(?=\n      - name: |\n  [a-z])",
        "\n",
        text,
        flags=re.DOTALL,
    )
    return text.strip()
