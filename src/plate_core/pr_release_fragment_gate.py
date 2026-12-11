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


def list_pr_changed_paths(*, repo: str, pr_number: int) -> list[str]:
    result = subprocess.run(
        [
            "gh",
            "api",
            f"repos/{repo}/pulls/{pr_number}/files",
            "--paginate",
            "--jq",
            '.[] | select(.status != "removed") | .filename',
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def run_gate(
    *,
    labels: list[str],
    changed_paths: list[str],
    workspace: Path,
) -> int:
    failure = check_feature_release_fragment(
        labels,
        changed_paths,
        workspace=workspace,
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
        changed_paths = json.loads(args.changed_paths_json)
        if not isinstance(changed_paths, list):
            raise SystemExit("changed-paths-json must be a JSON array")
        changed_paths = [str(p) for p in changed_paths]
    else:
        repo = (args.repo or "").strip()
        if not repo:
            print("GITHUB_REPOSITORY or --repo is required", file=sys.stderr)
            return 1
        changed_paths = list_pr_changed_paths(repo=repo, pr_number=args.pr_number)
    return run_gate(labels=labels, changed_paths=changed_paths, workspace=workspace)


if __name__ == "__main__":
    raise SystemExit(main())