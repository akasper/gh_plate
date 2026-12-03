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

_SHIPPED_ACTION_REL = ".github/actions/plate-select-runs-on/action.yml"


@dataclass(frozen=True)
class WorkflowRunsOnFinding:
    path: str
    line: int
    kind: str
    detail: str
    current: str | None = None

    def format(self) -> str:
        return f"{self.path}:{self.line}: {self.detail}"


def _normalize_yaml_text(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").split("\n")).strip() + "\n"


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


def classify_runs_on_value(expression: str) -> str | None:
    """Return finding kind when *expression* is unsafe; None when acceptable."""
    value = expression.strip()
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


def audit_workflow_file(path: Path) -> list[WorkflowRunsOnFinding]:
    findings: list[WorkflowRunsOnFinding] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    for line_no, line in enumerate(text.splitlines(), start=1):
        match = _RUNS_ON_LINE_RE.match(line)
        if not match:
            continue
        value = match.group(2).strip()
        kind = classify_runs_on_value(value)
        if kind is None:
            continue
        findings.append(
            WorkflowRunsOnFinding(
                path=str(path),
                line=line_no,
                kind=kind,
                detail=(
                    "runs-on references CI_RUNS_ON/PLATE_RUNS_ON without the "
                    "fork-guard expression (security: untrusted PRs may reach self-hosted runners)"
                ),
                current=value,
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
        findings.extend(audit_workflow_file(path))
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
    return WorkflowRunsOnFinding(
        path=str(local),
        line=1,
        kind="stale_plate_select_runs_on",
        detail=(
            "plate-select-runs-on/action.yml differs from the shipped plate-core payload "
            "(stale copies ignore plain-label CI_RUNS_ON/PLATE_RUNS_ON)"
        ),
        current=None,
    )


def summarize_workflow_runs_on_audit(repo_root: str | Path | None = None) -> dict[str, Any]:
    bare = audit_workflow_runs_on(repo_root)
    stale = audit_stale_plate_select_action(repo_root)
    findings = bare + ([stale] if stale else [])
    ok = not findings
    return {
        "ok": ok,
        "finding_count": len(findings),
        "findings": [asdict(f) for f in findings],
        "formatted": [f.format() for f in findings],
        "next_command": (
            "gh plate self-migrate --json"
            if findings
            else "gh plate self-migrate --verify --json"
        ),
    }


def plan_runs_on_guard_rewrites(
    repo_root: str | Path | None = None,
    *,
    apply: bool = False,
) -> dict[str, Any]:
    """Dry-run (default) or apply rewrites for bare runs-on lines (#1587)."""
    root = Path(repo_root or ".").resolve()
    bare_findings = audit_workflow_runs_on(root)
    stale = audit_stale_plate_select_action(root)
    rewrites: list[dict[str, Any]] = []
    written = 0
    errors: list[str] = []

    by_file: dict[str, list[WorkflowRunsOnFinding]] = {}
    for finding in bare_findings:
        by_file.setdefault(finding.path, []).append(finding)

    for rel_path, file_findings in sorted(by_file.items()):
        path = Path(rel_path)
        if not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        lines_set = {f.line for f in file_findings}
        new_lines: list[str] = []
        file_changed = False
        for line_no, line in enumerate(lines, start=1):
            if line_no not in lines_set:
                new_lines.append(line)
                continue
            match = _RUNS_ON_LINE_RE.match(line)
            if not match:
                new_lines.append(line)
                continue
            indent = match.group(1)
            new_line = f"{indent}runs-on: {LINUX_RUNS_ON_VAR_EXPRESSION}"
            finding = next(f for f in file_findings if f.line == line_no)
            rewrites.append(
                {
                    "path": str(path.relative_to(root)) if path.is_relative_to(root) else str(path),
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
                errors.append(f"{path}: {exc}")

    note = (
        "Dry-run only — pass apply=True to rewrite bare runs-on lines to "
        "LINUX_RUNS_ON_VAR_EXPRESSION (#1587)."
    )
    if apply:
        note = (
            "Applied bare runs-on rewrites (#1587). Regenerate stale "
            "plate-select-runs-on via gh plate import-payload when reported."
        )

    return {
        "ok": len(errors) == 0,
        "mode": "apply" if apply else "dry_run",
        "repo_root": str(root),
        "rewrites": rewrites,
        "rewrite_count": len(rewrites),
        "files_written": written,
        "stale_plate_select_action": asdict(stale) if stale else None,
        "errors": errors,
        "note": note,
    }