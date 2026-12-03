"""Audit and self-migrate repair for fork-guarded workflow runs-on (#1587)."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .template_payload import payload_root
from .workflow_runs_on import (
    LINUX_RUNS_ON_UNTRUSTED_CONDITION,
    LINUX_RUNS_ON_VAR_EXPRESSION,
)

_RUNS_ON_VAR_RE = re.compile(
    r"vars\.(?:CI_RUNS_ON|PLATE_RUNS_ON)",
    re.IGNORECASE,
)
_PROBE_OUTPUT_RE = re.compile(
    r"fromJSON\s*\(\s*needs\.[A-Za-z0-9_-]+\.outputs\.runs_on\s*\)",
    re.IGNORECASE,
)
_RUNS_ON_LINE_RE = re.compile(r"^(\s*)runs-on:\s*(.*)$")
_WITH_LINE_RE = re.compile(r"^(\s*)with:\s*(\S.*)?$")
_TRAILING_COMMENT_RE = re.compile(r"^(.*?)(\s+#\s*(?:\S.*)?)?$")
_NON_LINUX_FALLBACK_RE = re.compile(
    r"['\"]?(?:windows-|macos-|windows-latest|macos-latest)",
    re.IGNORECASE,
)

_SHIPPED_ACTION_REL = ".github/actions/plate-select-runs-on/action.yml"

BLOCKING_KINDS = frozenset({"bare_runs_on_vars", "stale_plate_select_runs_on_unsafe"})


@dataclass(frozen=True)
class WorkflowRunsOnFinding:
    path: str
    line: int
    kind: str
    severity: str
    detail: str
    current: str | None = None

    def format(self) -> str:
        prefix = "[advisory] " if self.severity == "advisory" else ""
        return f"{prefix}{self.path}:{self.line}: {self.detail}"


def _normalize_yaml_text(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").split("\n")).strip() + "\n"


def _strip_trailing_comment(value: str) -> str:
    """Drop YAML end-of-line comments (vars in comments are ignored)."""
    match = _TRAILING_COMMENT_RE.match(value)
    if not match:
        return value.strip()
    return (match.group(1) or "").strip()


def shipped_plate_select_action_path() -> Path:
    return payload_root() / _SHIPPED_ACTION_REL


def expected_plate_select_action_text() -> str:
    return _normalize_yaml_text(shipped_plate_select_action_path().read_text(encoding="utf-8"))


def references_runs_on_vars(expression: str) -> bool:
    return bool(_RUNS_ON_VAR_RE.search(expression))


def is_probe_output_runs_on(expression: str) -> bool:
    return bool(_PROBE_OUTPUT_RE.search(expression))


def has_fork_guard(expression: str) -> bool:
    if LINUX_RUNS_ON_UNTRUSTED_CONDITION in expression:
        return True
    return (
        "github.event.repository.private" in expression
        and "github.event.pull_request" in expression
        and "github.event.pull_request.head.repo.full_name" in expression
    )


def is_guarded_canonical_runs_on(expression: str) -> bool:
    return expression.strip() == LINUX_RUNS_ON_VAR_EXPRESSION


def is_list_or_array_runs_on(expression: str) -> bool:
    value = expression.strip()
    return value.startswith("[") or value.startswith("-")


def has_non_linux_fallback(expression: str) -> bool:
    return bool(_NON_LINUX_FALLBACK_RE.search(expression))


def classify_runs_on_value(expression: str) -> str | None:
    """Return finding kind when *expression* is unsafe; None when acceptable."""
    value = _strip_trailing_comment(expression)
    if not value:
        return None
    if is_probe_output_runs_on(value):
        return None
    if not references_runs_on_vars(value):
        return None
    if is_guarded_canonical_runs_on(value):
        return None
    if has_fork_guard(value):
        return None
    return "bare_runs_on_vars"


def can_auto_rewrite_runs_on(expression: str) -> tuple[bool, str | None]:
    """True when apply may replace this scalar Linux job runs-on line."""
    value = _strip_trailing_comment(expression)
    kind = classify_runs_on_value(expression)
    if kind is None:
        return False, "not_bare_or_already_guarded"
    if is_list_or_array_runs_on(value):
        return False, "list_or_array_form"
    if has_non_linux_fallback(value):
        return False, "non_linux_fallback"
    return True, None


def _plate_select_action_has_fork_guard(text: str) -> bool:
    return "isUnsafeForLocal" in text or (
        "pull_request" in text
        and "full_name" in text
        and ("private" in text or ".private" in text)
    )


def _runs_on_under_with(indent: int, with_indent: int | None) -> bool:
    return with_indent is not None and indent > with_indent


def audit_workflow_file(path: Path, repo_root: Path) -> list[WorkflowRunsOnFinding]:
    findings: list[WorkflowRunsOnFinding] = []
    rel = path.relative_to(repo_root).as_posix() if path.is_relative_to(repo_root) else path.as_posix()
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    with_indent: int | None = None

    for line_no, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped:
            indent = len(line) - len(line.lstrip())
            with_match = _WITH_LINE_RE.match(line)
            if with_match:
                with_indent = len(with_match.group(1))
                if with_match.group(2):
                    continue
            elif with_indent is not None and indent <= with_indent:
                with_indent = None

        match = _RUNS_ON_LINE_RE.match(line)
        if not match:
            continue
        if _runs_on_under_with(len(match.group(1)), with_indent):
            continue
        raw_value = match.group(2)
        value = _strip_trailing_comment(raw_value)
        kind = classify_runs_on_value(raw_value)
        if kind is None:
            continue
        findings.append(
            WorkflowRunsOnFinding(
                path=rel,
                line=line_no,
                kind=kind,
                severity="blocking",
                detail=(
                    "runs-on references CI_RUNS_ON/PLATE_RUNS_ON without the "
                    "fork-guard expression (security: untrusted PRs may reach self-hosted runners)"
                ),
                current=value or raw_value.strip(),
            )
        )
    return findings


def audit_workflow_runs_on(repo_root: str | Path | None = None) -> list[WorkflowRunsOnFinding]:
    root = Path(repo_root or ".").resolve()
    workflows = root / ".github" / "workflows"
    if not workflows.is_dir():
        return []
    findings: list[WorkflowRunsOnFinding] = []
    for path in sorted(workflows.glob("*.yml")) + sorted(workflows.glob("*.yaml")):
        findings.extend(audit_workflow_file(path, root))
    return findings


def audit_stale_plate_select_action(
    repo_root: str | Path | None = None,
) -> WorkflowRunsOnFinding | None:
    root = Path(repo_root or ".").resolve()
    local = root / _SHIPPED_ACTION_REL
    if not local.is_file():
        return None
    local_text = _normalize_yaml_text(local.read_text(encoding="utf-8"))
    expected = expected_plate_select_action_text()
    if local_text == expected:
        return None
    rel = _SHIPPED_ACTION_REL
    has_guard = _plate_select_action_has_fork_guard(local_text)
    if has_guard:
        return WorkflowRunsOnFinding(
            path=rel,
            line=1,
            kind="stale_plate_select_runs_on",
            severity="advisory",
            detail=(
                "plate-select-runs-on/action.yml differs from shipped payload "
                "(plain-label CI_RUNS_ON/PLATE_RUNS_ON may be ignored; fork guard still present)"
            ),
            current=None,
        )
    return WorkflowRunsOnFinding(
        path=rel,
        line=1,
        kind="stale_plate_select_runs_on_unsafe",
        severity="blocking",
        detail=(
            "plate-select-runs-on/action.yml differs from shipped payload and "
            "lacks isUnsafeForLocal()/fork guard (untrusted PRs may reach self-hosted runners)"
        ),
        current=None,
    )


def summarize_workflow_runs_on_audit(repo_root: str | Path | None = None) -> dict[str, Any]:
    bare = audit_workflow_runs_on(repo_root)
    stale = audit_stale_plate_select_action(repo_root)
    blocking = list(bare)
    advisory: list[WorkflowRunsOnFinding] = []
    if stale:
        if stale.severity == "blocking":
            blocking.append(stale)
        else:
            advisory.append(stale)
    all_findings = blocking + advisory
    ok = not blocking
    return {
        "ok": ok,
        "blocking_count": len(blocking),
        "advisory_count": len(advisory),
        "finding_count": len(all_findings),
        "findings": [asdict(f) for f in all_findings],
        "blocking": [asdict(f) for f in blocking],
        "advisory": [asdict(f) for f in advisory],
        "formatted": [f.format() for f in all_findings],
        "formatted_blocking": [f.format() for f in blocking],
        "formatted_advisory": [f.format() for f in advisory],
        "next_command": (
            "gh plate self-migrate --apply-runs-on --json"
            if any(f.kind == "bare_runs_on_vars" for f in blocking)
            else (
                "gh plate import-payload --dry-run --strategy conservative --json"
                if advisory
                else "gh plate self-migrate --verify --json"
            )
        ),
    }


def plan_runs_on_guard_rewrites(
    repo_root: str | Path | None = None,
    *,
    apply: bool = False,
) -> dict[str, Any]:
    """Dry-run (default) or apply rewrites for eligible bare runs-on lines (#1587)."""
    root = Path(repo_root or ".").resolve()
    bare_findings = audit_workflow_runs_on(root)
    stale = audit_stale_plate_select_action(root)
    rewrites: list[dict[str, Any]] = []
    skipped_manual: list[dict[str, Any]] = []
    written = 0
    errors: list[str] = []

    by_file: dict[str, list[WorkflowRunsOnFinding]] = {}
    for finding in bare_findings:
        by_file.setdefault(finding.path, []).append(finding)

    for rel_path, file_findings in sorted(by_file.items()):
        path = (root / rel_path).resolve()
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        with_indent: int | None = None
        line_map = {f.line: f for f in file_findings}
        new_lines: list[str] = []
        file_changed = False

        for line_no, line in enumerate(lines, start=1):
            stripped = line.strip()
            if stripped:
                indent = len(line) - len(line.lstrip())
                with_match = _WITH_LINE_RE.match(line)
                if with_match:
                    with_indent = len(with_match.group(1))
                elif with_indent is not None and indent <= with_indent:
                    with_indent = None

            if line_no not in line_map:
                new_lines.append(line)
                continue

            match = _RUNS_ON_LINE_RE.match(line)
            if not match or _runs_on_under_with(len(match.group(1)), with_indent):
                new_lines.append(line)
                continue

            raw_value = match.group(2)
            finding = line_map[line_no]
            can_rewrite, skip_reason = can_auto_rewrite_runs_on(raw_value)
            if not can_rewrite:
                skipped_manual.append(
                    {
                        "path": rel_path,
                        "line": line_no,
                        "reason": skip_reason,
                        "current": finding.current,
                    }
                )
                new_lines.append(line)
                continue

            indent = match.group(1)
            new_line = f"{indent}runs-on: {LINUX_RUNS_ON_VAR_EXPRESSION}"
            rewrites.append(
                {
                    "path": rel_path,
                    "line": line_no,
                    "before": finding.current,
                    "after": LINUX_RUNS_ON_VAR_EXPRESSION,
                }
            )
            new_lines.append(new_line)
            file_changed = True

        if file_changed and apply:
            try:
                path.write_text("\n".join(new_lines) + ("\n" if lines else ""), encoding="utf-8")
                written += 1
            except OSError as exc:
                errors.append(f"{rel_path}: {exc}")

    note = (
        "Dry-run only — pass apply=True to rewrite eligible bare Linux scalar runs-on lines (#1587). "
        "Non-Linux fallbacks, list forms, and with: inputs are skipped_manual."
    )
    if apply:
        note = (
            "Applied eligible bare runs-on rewrites (#1587). Review skipped_manual and regenerate "
            "stale plate-select-runs-on via import-payload when advisory reports one."
        )

    return {
        "ok": len(errors) == 0,
        "mode": "apply" if apply else "dry_run",
        "repo_root": str(root),
        "rewrites": rewrites,
        "rewrite_count": len(rewrites),
        "skipped_manual": skipped_manual,
        "files_written": written,
        "stale_plate_select_action": asdict(stale) if stale else None,
        "errors": errors,
        "note": note,
    }