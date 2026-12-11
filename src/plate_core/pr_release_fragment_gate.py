"""PR gate: Feature/Hardening release fragments (#1576, #1604)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from plate_core.pr_gates_checks import check_feature_release_fragment


def parse_labels(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def list_pr_changed_files(*, repo: str, pr_number: int) -> list[tuple[str, str]]:
    result = subprocess.run(
        [
            "gh",
            "api",
            f"repos/{repo}/pulls/{pr_number}/files",
            "--paginate",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    files = json.loads(result.stdout or "[]")
    if not isinstance(files, list):
        raise SystemExit("unexpected pulls.listFiles payload")
    out: list[tuple[str, str]] = []
    for item in files:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "").strip()
        if status == "removed":
            continue
        path = str(item.get("filename") or "").strip()
        if path:
            out.append((path, status or "changed"))
    return out


def parse_changed_files_json(raw: str) -> tuple[list[str], dict[str, str]]:
    """Accept a JSON array of path strings or {path, status} objects (for tests)."""
    parsed = json.loads(raw)
    if not isinstance(parsed, list):
        raise SystemExit("changed-paths-json must be a JSON array")
    paths: list[str] = []
    statuses: dict[str, str] = {}
    for item in parsed:
        if isinstance(item, str):
            path = item.strip()
            if path:
                paths.append(path)
                statuses.setdefault(path, "added")
            continue
        if isinstance(item, dict):
            path = str(item.get("path") or item.get("filename") or "").strip()
            if not path:
                continue
            paths.append(path)
            statuses[path] = str(item.get("status") or "added").strip() or "added"
            continue
        raise SystemExit("changed-paths-json entries must be strings or objects")
    return paths, statuses


def run_gate(
    *,
    labels: list[str],
    changed_paths: list[str],
    workspace: Path,
    file_statuses: dict[str, str] | None = None,
) -> int:
    failure = check_feature_release_fragment(
        labels,
        changed_paths,
        workspace=workspace,
        file_statuses=file_statuses,
    )
    if failure is None:
        return 0
    print(
        "\n".join(["", failure.message, ""]),
        file=sys.stderr,
    )
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PLATE Feature/Hardening release-fragment gate")
    parser.add_argument("--labels", default="", help="Comma-separated PR labels")
    parser.add_argument("--pr-number", type=int, required=True, help="Pull request number")
    parser.add_argument(
        "--workspace",
        default=os.environ.get("GITHUB_WORKSPACE", "."),
        help="Repository root (read fragment JSON from checkout)",
    )
    parser.add_argument(
        "--changed-paths-json",
        help="JSON array of changed paths (for tests; skips gh api)",
    )
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY", ""),
        help="owner/repo for gh api file listing",
    )
    args = parser.parse_args(argv)
    labels = parse_labels(args.labels)
    workspace = Path(args.workspace).resolve()
    if args.changed_paths_json:
        changed_paths, file_statuses = parse_changed_files_json(args.changed_paths_json)
    else:
        repo = (args.repo or "").strip()
        if not repo:
            print("GITHUB_REPOSITORY or --repo is required", file=sys.stderr)
            return 1
        changed_files = list_pr_changed_files(repo=repo, pr_number=args.pr_number)
        changed_paths = [path for path, _ in changed_files]
        file_statuses = dict(changed_files)
    return run_gate(
        labels=labels,
        changed_paths=changed_paths,
        workspace=workspace,
        file_statuses=file_statuses,
    )


if __name__ == "__main__":
    raise SystemExit(main())