"""Release status and notes diff surfaces shared across CLI and MCP."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, quote_plus

from .github_client import GhApiError, GhClient
from .health import resolve_repo
from .procutil import check_output_hidden, run_hidden
from .version_sync import find_repo_root, read_repository_versions, sync_repository_version


@dataclass
class FragmentSummary:
    slug: str
    change_type: str
    surface: str
    summary: str
    links: list[str]

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ReleaseStatusReport:
    repo: str
    release_branch_exists: bool
    release_track_branches: dict
    release_branch_mode: str
    release_branch_reset_target: str
    warnings: list[str]
    open_release_issues: list[dict]
    current_version: str | None
    latest_version: str | None
    pending_fragment_count: int
    pending_fragments: list[FragmentSummary]
    extension_release_checks: list[dict]
    # Refined ceremony (Epic #306): standing Next Release + track visibility + on-hold Epics via native links.
    active_next_release: dict | None = None
    release_window_open: bool = False
    linked_epics: list[dict] = field(default_factory=list)
    on_hold_epics: list[dict] = field(default_factory=list)
    release_track_summary: dict = field(default_factory=dict)  # e.g. {"Major": 3, "Minor": 5, "Patch": 2}
    # GitHub Releases object for latest/current version (#594)
    github_release_exists: bool = False
    github_release_is_latest: bool = False
    github_release_url: str | None = None
    github_release_tag: str | None = None

    def to_dict(self) -> dict:
        d = {
            "repo": self.repo,
            "release_branch_exists": self.release_branch_exists,
            "release_track_branches": self.release_track_branches,
            "release_branch_mode": self.release_branch_mode,
            "release_branch_reset_target": self.release_branch_reset_target,
            "warnings": self.warnings,
            "open_release_issues": self.open_release_issues,
            "current_version": self.current_version,
            "latest_version": self.latest_version,
            "pending_fragment_count": self.pending_fragment_count,
            "pending_fragments": [f.to_dict() for f in self.pending_fragments],
            "extension_release_checks": self.extension_release_checks,
            "active_next_release": self.active_next_release,
            "release_window_open": self.release_window_open,
            "linked_epics": self.linked_epics,
            "on_hold_epics": self.on_hold_epics,
            "release_track_summary": self.release_track_summary,
            "github_release_exists": self.github_release_exists,
            "github_release_is_latest": self.github_release_is_latest,
            "github_release_url": self.github_release_url,
            "github_release_tag": self.github_release_tag,
        }
        return d


def fetch_github_release_state(
    gh: GhClient,
    repo: str,
    version: str | None,
) -> dict:
    """Query GitHub Releases for a version tag (#594).

    Returns dict with keys: exists, is_latest, url, tag, warning.
    Graceful on 404 / permission / rate-limit (exists=False, optional warning).
    """
    out: dict = {
        "exists": False,
        "is_latest": False,
        "url": None,
        "tag": None,
        "warning": None,
    }
    if not version:
        return out
    ver = str(version).lstrip("v")
    tag = f"v{ver}"
    out["tag"] = tag
    try:
        existing = gh.api(f"repos/{repo}/releases/tags/{tag}")
    except GhApiError as exc:
        msg = str(exc).lower()
        if "404" in msg or "not found" in msg:
            out["warning"] = (
                f"GitHub Release object missing for tag {tag} "
                "(version artifacts may exist without a published Release)."
            )
            return out
        out["warning"] = f"Could not query GitHub Release for {tag}: {exc}"
        return out
    except Exception as exc:  # network / unexpected
        out["warning"] = f"Could not query GitHub Release for {tag}: {exc}"
        return out

    if not isinstance(existing, dict) or not existing.get("id"):
        out["warning"] = f"GitHub Release object missing for tag {tag}."
        return out

    out["exists"] = True
    out["url"] = existing.get("html_url") or existing.get("url")
    # Compare to /releases/latest
    try:
        latest = gh.api(f"repos/{repo}/releases/latest")
        if isinstance(latest, dict):
            latest_tag = (latest.get("tag_name") or "").lstrip("v")
            out["is_latest"] = latest_tag == ver or (latest.get("tag_name") == tag)
    except GhApiError:
        # No latest release or permissions — exists still true
        out["is_latest"] = False
    except Exception:
        out["is_latest"] = False
    return out


@dataclass
class ReleaseTargetEpicGuidance:
    repo: str
    epic: dict | None
    active_next_release: dict | None
    can_target: bool
    api_write_supported: bool
    message: str
    manual_steps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ReleaseNotesDiffReport:
    from_version: str | None
    to_version: str | None
    releases_found: list[str]
    entries: list[dict]
    migration_steps: list[str]

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DeadBranchCleanupReport:
    repo: str
    base_branch: str
    apply: bool
    scanned_branches: int
    candidates: list[str]
    deleted: list[str]
    failed: list[dict]
    skipped_open_pr: list[str]
    skipped_not_merged: list[str]
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ReleaseWorkspaceValidationReport:
    repo_root: str
    release_version: str | None
    release_tag: str | None
    version_files: dict[str, str]
    release_file: str | None
    release_file_version: str | None
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _list_versions(releases_dir: Path) -> list[str]:
    """Return sorted list of version strings from the releases directory."""
    versions = []

    # Legacy flat files: v0.1.0.json
    for f in releases_dir.glob("v*.json"):
        v = f.stem.lstrip("v")
        try:
            tuple(int(x) for x in v.split("."))
            versions.append(v)
        except ValueError:
            pass

    # New versioned dirs: v0.1.0/release.json
    for d in releases_dir.iterdir():
        if d.is_dir() and d.name.startswith("v"):
            release_file = d / "release.json"
            if release_file.exists():
                v = d.name.lstrip("v")
                try:
                    tuple(int(x) for x in v.split("."))
                    if v not in versions:
                        versions.append(v)
                except ValueError:
                    pass

    def _ver_key(v: str) -> tuple[int, ...]:
        try:
            return tuple(int(x) for x in v.split("."))
        except ValueError:
            return (0,)

    return sorted(versions, key=_ver_key)


def _load_release(releases_dir: Path, version: str) -> dict | None:
    """Load a release dict from either flat file or versioned directory."""
    versioned_dir = releases_dir / f"v{version}"
    if versioned_dir.is_dir():
        release_file = versioned_dir / "release.json"
        if release_file.exists():
            return json.loads(release_file.read_text(encoding="utf-8"))
    flat = releases_dir / f"v{version}.json"
    if flat.exists():
        return json.loads(flat.read_text(encoding="utf-8"))
    return None


def _load_pending_fragments(releases_dir: Path) -> list[FragmentSummary]:
    unreleased = releases_dir / "unreleased"
    if not unreleased.exists():
        return []
    fragments = []
    for f in sorted(unreleased.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            fragments.append(
                FragmentSummary(
                    slug=data.get("slug", f.stem),
                    change_type=data.get("change_type", ""),
                    surface=data.get("surface", ""),
                    summary=data.get("summary", ""),
                    links=data.get("links", []),
                )
            )
        except Exception:
            pass
    return fragments


def find_adopter_repo_root(start: Path) -> Path:
    """Locate a PLATE adopter repository root for release artifact paths.

    Unlike :func:`find_repo_root` (plate-core development tree markers), this
    accepts typical adopting layouts: git toplevel, or any ancestor with
    ``.agentic/releases``.
    """
    current = start.resolve()
    if current.is_file():
        current = current.parent
    try:
        proc = run_hidden(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(current),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return Path(proc.stdout.strip()).resolve()
    except Exception:
        pass
    for candidate in [current, *current.parents]:
        if (candidate / ".agentic" / "releases").is_dir():
            return candidate
        if (candidate / ".plate").exists():
            return candidate
    raise RuntimeError(f"Could not locate repository root from {start}")


def _resolve_repo_root_for_releases(start: Path) -> Path:
    """Prefer adopter layout discovery; fall back to plate-core dev tree markers."""
    try:
        return find_adopter_repo_root(start)
    except RuntimeError:
        return find_repo_root(start).resolve()


def resolve_releases_dir(repo_root: Path, releases_dir: Path | None = None) -> Path:
    """Return an absolute releases directory path.

    Absolute ``releases_dir`` values are honored without checkout discovery so
    finalize and ``create_github_release`` work when ``repo`` is explicit.
    Relative paths and the default layout anchor to :func:`find_adopter_repo_root`.
    """
    if releases_dir is not None:
        candidate = releases_dir.expanduser()
        if candidate.is_absolute():
            return candidate.resolve()
    root = _resolve_repo_root_for_releases(repo_root)
    if releases_dir is None:
        return (root / ".agentic" / "releases").resolve()
    return (root / candidate).resolve()


def validate_release_workspace(
    repo_root: Path,
    releases_dir: Path | None = None,
) -> ReleaseWorkspaceValidationReport:
    """Validate that the repository and release artifact agree on a single release version."""
    root = _resolve_repo_root_for_releases(repo_root)
    version_files = read_repository_versions(root)
    errors: list[str] = []

    discovered_versions = sorted(set(version_files.values()))
    release_version: str | None = None
    if not version_files:
        # Adopter layout: no plate-core version surfaces to validate against.
        pass
    elif len(discovered_versions) == 1:
        release_version = discovered_versions[0]
    else:
        mismatch_summary = ", ".join(f"{path}={version}" for path, version in version_files.items())
        errors.append(f"Repository version files are not in sync: {mismatch_summary}.")

    release_file_path: Path | None = None
    release_file_version: str | None = None
    effective_releases_dir = resolve_releases_dir(root, releases_dir)

    if release_version is not None:
        parsed_release_version = parse_version(release_version)
        if parsed_release_version is None:
            errors.append(f"Repository version {release_version!r} is not valid semver.")
        else:
            release_data = _load_release(effective_releases_dir, release_version)
            versioned_release_file = effective_releases_dir / f"v{release_version}" / "release.json"
            legacy_release_file = effective_releases_dir / f"v{release_version}.json"
            if versioned_release_file.exists():
                release_file_path = versioned_release_file
            elif legacy_release_file.exists():
                release_file_path = legacy_release_file

            if release_data is None:
                errors.append(
                    f"Expected release artifact for v{release_version} at "
                    f"{(effective_releases_dir / f'v{release_version}' / 'release.json').relative_to(root).as_posix()} "
                    f"or {(effective_releases_dir / f'v{release_version}.json').relative_to(root).as_posix()}."
                )
            else:
                candidate_version = release_data.get("version")
                if isinstance(candidate_version, str):
                    release_file_version = candidate_version
                else:
                    errors.append(f"Release artifact for v{release_version} is missing a string 'version' field.")
                if release_file_version is not None and release_file_version != release_version:
                    errors.append(
                        f"Release artifact version {release_file_version!r} does not match synced repository version {release_version!r}."
                    )

    return ReleaseWorkspaceValidationReport(
        repo_root=str(root),
        release_version=release_version,
        release_tag=f"v{release_version}" if release_version is not None else None,
        version_files=version_files,
        release_file=release_file_path.relative_to(root).as_posix() if release_file_path is not None else None,
        release_file_version=release_file_version,
        errors=errors,
    )


def _load_extension_release_checks(agentic_dir: Path) -> list[dict]:
    """Read release_checks from .agentic/extensions.yml if present.

    Uses indent-aware state machine (not regex-only) to correctly distinguish
    extension-level '- id:' from nested release_checks '- id:' items.
    """
    extensions_file = agentic_dir / "extensions.yml"
    if not extensions_file.exists():
        return []
    try:
        import re
        text = extensions_file.read_text(encoding="utf-8")
        checks = []
        current_ext: str | None = None
        in_release_checks = False
        release_checks_indent: int | None = None
        current_check: dict | None = None

        def _finish_check():
            nonlocal current_check
            if current_check is not None:
                checks.append(current_check)
            current_check = None

        for raw_line in text.splitlines():
            line = raw_line
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue

            leading = len(line) - len(line.lstrip(" "))
            if "\t" in line[:leading]:
                leading = len(line) - len(line.lstrip())

            # Extension id at shallow level (not inside a release_checks block)
            id_match = re.match(r'^\s+-\s+id:\s+"?([^"]+)"?', line)
            if id_match and (release_checks_indent is None or leading < (release_checks_indent or 999)):
                _finish_check()
                current_ext = id_match.group(1)
                in_release_checks = False
                release_checks_indent = None
                continue

            # Start of release_checks array under current ext
            if re.match(r'^\s+release_checks:', line):
                _finish_check()
                in_release_checks = True
                release_checks_indent = leading + 2
                continue

            # Deep in release_checks block - collect fields leniently
            if in_release_checks:
                # New check item (look for - id: at reasonable depth)
                if (stripped.startswith("- id:") or (stripped.startswith("-") and re.search(r"id:\s", stripped))) and (release_checks_indent is None or leading >= release_checks_indent - 2):
                    _finish_check()
                    check_id_match = re.search(r'id:\s+"?([^"]+)"?', line)
                    current_check = {
                        "extension_id": current_ext,
                        "id": check_id_match.group(1) if check_id_match else "",
                        "description": "",
                        "required": True,
                        "human_approval_required": False,
                        "satisfied": None,
                    }
                    # Parse any fields on the starter line
                    dm = re.search(r'description:\s+"?([^"]+)"?', line)
                    if dm: current_check["description"] = dm.group(1)
                    rm = re.search(r'^\s*required:\s+(true|false)', line)
                    if rm: current_check["required"] = rm.group(1) == "true"
                    hm = re.search(r'human_approval_required:\s+(true|false)', line)
                    if hm: current_check["human_approval_required"] = hm.group(1) == "true"
                    hml = re.search(r'human_approval:\s+(true|false)', line)
                    if hml and not hm: current_check["human_approval_required"] = hml.group(1) == "true"
                    continue

                # Field lines for the open current check (lenient, as long as we are in block)
                if current_check is not None:
                    dm = re.search(r'description:\s+"?([^"]+)"?', line)
                    if dm and not current_check.get("description"):
                        current_check["description"] = dm.group(1)
                    rm = re.search(r'^\s*required:\s+(true|false)', line)
                    if rm:
                        current_check["required"] = rm.group(1) == "true"
                    hm = re.search(r'human_approval_required:\s+(true|false)', line)
                    if hm:
                        current_check["human_approval_required"] = hm.group(1) == "true"
                    hml = re.search(r'human_approval:\s+(true|false)', line)
                    if hml and not hm:
                        current_check["human_approval_required"] = hml.group(1) == "true"
                    continue

            # Exiting the block
            if in_release_checks and release_checks_indent is not None and leading < release_checks_indent and stripped.startswith(("-", "extensions", "  - id:")):
                _finish_check()
                in_release_checks = False
                release_checks_indent = None
                # allow reprocessing id if it was an ext id
                if id_match:
                    current_ext = id_match.group(1)
                continue

        _finish_check()
        return checks
    except Exception:
        return []


def get_release_status(
    repo: str | None = None,
    releases_dir: Path | None = None,
    client: GhClient | None = None,
) -> ReleaseStatusReport:
    """Return the current release status for a repository."""
    gh = client or GhClient()
    target = resolve_repo(repo)

    def _branch_exists(branch_name: str) -> bool:
        try:
            gh.api(f"repos/{target}/branches/{branch_name}")
            return True
        except GhApiError:
            return False

    release_track_branches = {
        "release": _branch_exists("release"),
        "release-major": _branch_exists("release-major"),
        "release-minor": _branch_exists("release-minor"),
        "release-patch": _branch_exists("release-patch"),
    }
    release_branch_exists = release_track_branches["release"]
    tracks_present = [b for b in ["release-major", "release-minor", "release-patch"] if release_track_branches[b]]
    warnings: list[str] = []
    if len(tracks_present) == 3:
        release_branch_mode = "multi-track"
    elif release_branch_exists and len(tracks_present) == 0:
        release_branch_mode = "legacy"
        warnings.append(
            "Legacy release mode detected: track branches release-major/release-minor/release-patch are missing; "
            "feature work falls back to release. Run 'gh plate bootstrap --apply' to repair standing track branches."
        )
    elif release_branch_exists and 0 < len(tracks_present) < 3:
        release_branch_mode = "hybrid"
        missing = [b for b in ["release-major", "release-minor", "release-patch"] if b not in tracks_present]
        warnings.append(
            "Hybrid release mode detected: partial track branch state; missing "
            + ", ".join(missing)
            + ". Run 'gh plate bootstrap --apply' to repair standing track branches."
        )
    elif not release_branch_exists and len(tracks_present) > 0:
        release_branch_mode = "track-only"
        warnings.append(
            "Track branches exist but legacy release is missing. Verify whether migration is complete "
            "or recreate release as needed for compatibility."
        )
    else:
        release_branch_mode = "none"
        warnings.append(
            "No release integration branches detected. Run 'gh plate bootstrap --apply' to initialize standing release branches."
        )

    # Find open Release issues
    search = gh.api(
        f"search/issues?q={quote_plus(f'repo:{target} is:issue is:open label:Release')}"
    )
    open_release_issues = [
        {"number": i["number"], "title": i["title"], "html_url": i["html_url"]}
        for i in (search.get("items") or [])
    ]

    # Refined ceremony support (Epic #306): detect standing "Next Release" and its linked Epics (via native sidebar/connected events).
    # Also compute basic track summary from open Epics/Features with Major/Minor/Patch labels, and on-hold (track label but no link to active Next).
    active_next_release = None
    release_window_open = False
    linked_epics: list[dict] = []
    on_hold_epics: list[dict] = []
    release_track_summary: dict = {"Major": 0, "Minor": 0, "Patch": 0}

    active_next = next((i for i in open_release_issues if "next" in (i.get("title") or "").lower()), None)
    if active_next:
        active_next_release = dict(active_next)
        try:
            detail = gh.api(f"repos/{target}/issues/{active_next['number']}")
            if isinstance(detail, dict):
                labels_on_nr = [str(l.get("name", "")) for l in (detail.get("labels") or [])]
                active_next_release["labels"] = labels_on_nr
                release_window_open = RELEASE_WINDOW_OPEN_LABEL in labels_on_nr
        except Exception:
            release_window_open = False
        # Use GraphQL to get connected Epics (adapted from pr-issue-link-check and epics.py patterns).
        try:
            owner, repo_name = target.split("/", 1) if "/" in target else (target, target)
            gquery = """
            query($owner: String!, $repo: String!, $number: Int!) {
              repository(owner: $owner, name: $repo) {
                issue(number: $number) {
                  closingIssuesReferences(first: 20) {
                    nodes { number title url labels(first:5){nodes{name}} }
                  }
                  timelineItems(first: 50, itemTypes: [CONNECTED_EVENT]) {
                    nodes {
                      ... on ConnectedEvent {
                        subject { __typename ... on Issue { number title url labels(first:5){nodes{name}} } }
                      }
                    }
                  }
                }
              }
            }
            """
            # gh.api("graphql") via helper style
            gfields = {"query": gquery, "owner": owner, "repo": repo_name, "number": active_next["number"]}
            gdata = gh.api("graphql", method="POST", fields=gfields)
            nodes = []
            issue_data = (gdata.get("data") or {}).get("repository", {}).get("issue", {})
            for n in (issue_data.get("closingIssuesReferences", {}) or {}).get("nodes", []) or []:
                nodes.append(n)
            for n in (issue_data.get("timelineItems", {}) or {}).get("nodes", []) or []:
                subj = (n or {}).get("subject") or {}
                if subj.get("__typename") == "Issue":
                    nodes.append(subj)
            seen = set()
            for n in nodes:
                num = n.get("number")
                if num and num not in seen:
                    seen.add(num)
                    labels = [l["name"] for l in ((n.get("labels") or {}).get("nodes") or [])]
                    if "Epic" in labels:
                        linked_epics.append(
                            {"number": num, "title": n.get("title"), "html_url": n.get("url"), "labels": labels}
                        )
        except Exception:
            pass  # degrade gracefully

    # Basic track summary + on-hold detection (search open Epics/Features with track labels).
    try:
        track_search = gh.api(
            f"search/issues?q={quote_plus(f'repo:{target} is:issue is:open (label:Major OR label:Minor OR label:Patch) (label:Epic OR label:Feature)')}"
        )
        for item in (track_search.get("items") or []):
            labels = [l["name"] for l in item.get("labels", [])]
            for t in ["Major", "Minor", "Patch"]:
                if t in labels:
                    release_track_summary[t] += 1
            is_epic = "Epic" in labels
            if not is_epic:
                continue
            # On-hold heuristic:
            # - with active Next Release: Epic has track label but is not linked to Next
            # - without active Next Release: all open track-labeled Epics are on hold
            if active_next_release:
                linked_nums = {e["number"] for e in linked_epics}
                if item["number"] not in linked_nums:
                    on_hold_epics.append(
                        {"number": item["number"], "title": item["title"], "html_url": item["html_url"], "labels": labels}
                    )
            else:
                on_hold_epics.append(
                    {"number": item["number"], "title": item["title"], "html_url": item["html_url"], "labels": labels}
                )
    except Exception:
        pass

    # Discover versions from local releases dir if available
    pending_fragments: list[FragmentSummary] = []
    current_version: str | None = None
    latest_version: str | None = None
    extension_release_checks: list[dict] = []

    effective_releases_dir = releases_dir or Path(".agentic/releases")
    if effective_releases_dir.exists():
        versions = _list_versions(effective_releases_dir)
        if versions:
            latest_version = versions[-1]
            current_version = versions[-1]
        pending_fragments = _load_pending_fragments(effective_releases_dir)

    agentic_dir = (releases_dir.parent if releases_dir else Path(".agentic"))
    extension_release_checks = _load_extension_release_checks(agentic_dir)

    # GitHub Releases state for current/latest local version (#594)
    gh_rel = fetch_github_release_state(gh, target, latest_version or current_version)
    if gh_rel.get("warning"):
        warnings.append(str(gh_rel["warning"]))

    return ReleaseStatusReport(
        repo=target,
        release_branch_exists=release_branch_exists,
        release_track_branches=release_track_branches,
        release_branch_mode=release_branch_mode,
        release_branch_reset_target="main",
        warnings=warnings,
        open_release_issues=open_release_issues,
        current_version=current_version,
        latest_version=latest_version,
        pending_fragment_count=len(pending_fragments),
        pending_fragments=pending_fragments,
        extension_release_checks=extension_release_checks,
        active_next_release=active_next_release,
        release_window_open=release_window_open,
        linked_epics=linked_epics,
        on_hold_epics=on_hold_epics,
        release_track_summary=release_track_summary,
        github_release_exists=bool(gh_rel.get("exists")),
        github_release_is_latest=bool(gh_rel.get("is_latest")),
        github_release_url=gh_rel.get("url"),
        github_release_tag=gh_rel.get("tag"),
    )


def get_release_target_epic_guidance(
    epic_number: int,
    repo: str | None = None,
    client: GhClient | None = None,
) -> ReleaseTargetEpicGuidance:
    """Return validated guidance for targeting an Epic to the active Next Release.

    GitHub exposes read APIs for connected issue events, but it does not expose a public
    write API for creating the issue-to-issue sidebar link itself. This helper therefore
    validates the target state and returns precise manual steps instead of pretending to
    create an unsupported link.
    """
    gh = client or GhClient()
    target = resolve_repo(repo)
    issue = gh.api(f"repos/{target}/issues/{epic_number}")
    labels = [label["name"] for label in issue.get("labels", [])]
    epic = {
        "number": issue["number"],
        "title": issue["title"],
        "html_url": issue["html_url"],
        "labels": labels,
    }
    if issue.get("pull_request"):
        return ReleaseTargetEpicGuidance(
            repo=target,
            epic=epic,
            active_next_release=None,
            can_target=False,
            api_write_supported=False,
            message=f"#{epic_number} is a pull request, not an Epic issue.",
            manual_steps=[],
        )
    if "Epic" not in labels:
        return ReleaseTargetEpicGuidance(
            repo=target,
            epic=epic,
            active_next_release=None,
            can_target=False,
            api_write_supported=False,
            message=f"Issue #{epic_number} is not labeled Epic, so it cannot be targeted as an Epic.",
            manual_steps=[],
        )

    status = get_release_status(repo=target, client=gh)
    next_release = status.active_next_release
    if not next_release:
        return ReleaseTargetEpicGuidance(
            repo=target,
            epic=epic,
            active_next_release=None,
            can_target=False,
            api_write_supported=False,
            message="No active 'Next Release' issue is open, so there is nothing to target yet.",
            manual_steps=[
                "1. Open or identify the standing Release issue whose title includes 'Next Release'.",
                "2. Re-run `gh plate release target-epic <epic-number>` after that issue exists.",
            ],
        )

    return ReleaseTargetEpicGuidance(
        repo=target,
        epic=epic,
        active_next_release=next_release,
        can_target=True,
        api_write_supported=False,
        message=(
            "GitHub's public API does not support creating the issue-to-issue sidebar link directly, "
            "so the final targeting action must still be completed in the GitHub UI."
        ),
        manual_steps=[
            f"1. Open the Epic: {epic['html_url']}",
            f"2. Open the active Next Release issue: {next_release['html_url']}",
            "3. In the GitHub UI, create the issue-to-issue link between them.",
            "4. Re-run `gh plate release status` to verify the Epic moves into Linked Epics instead of On-hold Epics.",
        ],
    )


def get_release_notes_diff(
    from_version: str | None = None,
    to_version: str | None = None,
    releases_dir: Path | None = None,
) -> ReleaseNotesDiffReport:
    """Return a structured diff of release notes between two versions."""
    effective_dir = releases_dir or Path(".agentic/releases")
    if not effective_dir.exists():
        return ReleaseNotesDiffReport(
            from_version=from_version,
            to_version=to_version,
            releases_found=[],
            entries=[],
            migration_steps=[],
        )

    def _ver_key(v: str) -> tuple[int, ...]:
        try:
            return tuple(int(x) for x in v.split("."))
        except ValueError:
            return (0,)

    all_versions = _list_versions(effective_dir)
    from_key = _ver_key(from_version) if from_version else None
    to_key = _ver_key(to_version) if to_version else None

    selected = [
        v for v in all_versions
        if (from_key is None or _ver_key(v) > from_key)
        and (to_key is None or _ver_key(v) <= to_key)
    ]

    all_entries: list[dict] = []
    all_migration_steps: list[str] = []

    for version in selected:
        data = _load_release(effective_dir, version)
        if not data:
            continue
        for entry in data.get("entries", []):
            all_entries.append({"version": version, **entry})
            mg = entry.get("migration_guidance")
            if mg:
                steps = mg if isinstance(mg, list) else [mg]
                all_migration_steps.extend(steps)

    return ReleaseNotesDiffReport(
        from_version=from_version,
        to_version=to_version,
        releases_found=selected,
        entries=all_entries,
        migration_steps=all_migration_steps,
    )


def cleanup_dead_branches(
    repo: str | None = None,
    base_branch: str | None = None,
    apply: bool = False,
    limit: int | None = None,
    client: GhClient | None = None,
) -> DeadBranchCleanupReport:
    """Find and optionally delete dead remote branches."""
    gh = client or GhClient()
    target = resolve_repo(repo)
    owner, _repo_name = target.split("/", 1) if "/" in target else (target, target)

    repo_info = gh.api(f"repos/{target}")
    default_branch = repo_info.get("default_branch", "main")
    effective_base = base_branch or default_branch

    reserved = {
        effective_base,
        default_branch,
        "release",
        "release-major",
        "release-minor",
        "release-patch",
    }

    def _is_reserved(name: str) -> bool:
        if name in reserved:
            return True
        return (
            name.startswith("release-")
            or name.startswith("release/")
            or name.startswith("release-v")
        )

    branches: list[dict] = []
    page = 1
    while True:
        batch = gh.api(f"repos/{target}/branches?per_page=100&page={page}") or []
        if not batch:
            break
        branches.extend(batch)
        if len(batch) < 100:
            break
        page += 1

    candidates: list[str] = []
    deleted: list[str] = []
    failed: list[dict] = []
    skipped_open_pr: list[str] = []
    skipped_not_merged: list[str] = []
    warnings: list[str] = []

    for branch in branches:
        name = branch.get("name")
        if not name:
            continue
        if branch.get("protected"):
            continue
        if _is_reserved(name):
            continue

        open_prs = gh.api(
            f"repos/{target}/pulls?state=open&head={owner}:{quote(name, safe='')}&per_page=1"
        ) or []
        if open_prs:
            skipped_open_pr.append(name)
            continue

        cmp = gh.api(
            f"repos/{target}/compare/{quote(effective_base, safe='')}...{quote(name, safe='')}"
        )
        ahead_by = int(cmp.get("ahead_by", 0))
        status = (cmp.get("status") or "").lower()
        merged_into_base = ahead_by == 0 and status in {"behind", "identical"}
        if not merged_into_base:
            skipped_not_merged.append(name)
            continue

        candidates.append(name)

    if limit is not None and limit > 0 and len(candidates) > limit:
        warnings.append(
            f"Candidate set truncated by --limit: showing {limit} of {len(candidates)} merged branch candidates."
        )
        candidates = candidates[:limit]

    if apply:
        for name in candidates:
            try:
                gh.api(
                    f"repos/{target}/git/refs/heads/{quote(name, safe='')}",
                    method="DELETE",
                )
                deleted.append(name)
            except GhApiError as exc:
                failed.append({"branch": name, "error": str(exc)})

    return DeadBranchCleanupReport(
        repo=target,
        base_branch=effective_base,
        apply=apply,
        scanned_branches=len(branches),
        candidates=candidates,
        deleted=deleted,
        failed=failed,
        skipped_open_pr=skipped_open_pr,
        skipped_not_merged=skipped_not_merged,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Release cut logic (ported from scripts/cut_release.py for #261 first-class cut)
# ---------------------------------------------------------------------------

_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


def parse_version(v: str | None) -> tuple[int, int, int] | None:
    if not v:
        return None
    m = _SEMVER_RE.match(v.strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def fmt_version(t: tuple[int, int, int]) -> str:
    return f"{t[0]}.{t[1]}.{t[2]}"


def bump_version(current: tuple[int, int, int], bump: str) -> tuple[int, int, int]:
    major, minor, patch = current
    if bump == "major":
        return (major + 1, 0, 0)
    if bump == "minor":
        return (major, minor + 1, 0)
    return (major, minor, patch + 1)


def _git_versions(repo_root: Path) -> list[tuple[int, int, int]]:
    try:
        out = check_output_hidden(
            ["git", "-C", str(repo_root), "tag", "--list", "v*"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        vers = []
        for line in out.splitlines():
            t = parse_version(line.strip())
            if t:
                vers.append(t)
        return vers
    except Exception:
        return []


def detect_latest_version(releases_dir: Path) -> tuple[int, int, int] | None:
    candidates: list[tuple[int, int, int]] = []
    # Legacy flat
    for f in releases_dir.glob("v*.json"):
        t = parse_version(f.stem)
        if t:
            candidates.append(t)
    # Versioned dirs
    for d in releases_dir.iterdir():
        if d.is_dir() and _SEMVER_RE.match(d.name):
            t = parse_version(d.name)
            if t and (d / "release.json").exists():
                candidates.append(t)
    # Git tags
    repo_root = releases_dir
    for _ in range(6):
        if (repo_root / ".git").exists():
            break
        repo_root = repo_root.parent
    candidates.extend(_git_versions(repo_root))
    return max(candidates) if candidates else None


def _load_json_fragments_from_dir(source_dir: Path, source_label: str) -> list[dict]:
    fragments = []
    for f in sorted(source_dir.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"  WARNING: could not parse {f}: {exc}")
            continue
        data["_source_file"] = f.name
        data["_source_dir"] = str(source_dir)
        data["_source_label"] = source_label
        fragments.append(data)
    return fragments


def collect_fragments(releases_dir: Path) -> list[dict]:
    all_fragments: list[dict] = []
    unreleased = releases_dir / "unreleased"
    if unreleased.is_dir():
        all_fragments.extend(_load_json_fragments_from_dir(unreleased, "unreleased"))
    for d in sorted(releases_dir.iterdir()):
        if d.is_dir() and re.match(r"^epic-", d.name):
            all_fragments.extend(_load_json_fragments_from_dir(d, d.name))
    return all_fragments


def infer_bump_type(fragments: list[dict]) -> str:
    if any(f.get("breaking") for f in fragments):
        return "major"
    if any(f.get("change_type") == "feature" for f in fragments):
        return "minor"
    return "patch"


ALLOWED_CHANGE_TYPES: frozenset[str] = frozenset(
    {"feature", "fix", "docs", "process", "breaking", "hardening"}
)
REQUIRED_FRAGMENT_FIELDS: tuple[str, ...] = (
    "slug",
    "change_type",
    "surface",
    "summary",
    "migration_impact",
    "agent_notes",
)


def validate_fragment(fragment: dict) -> list[str]:
    """Return human-readable errors for a release fragment.

    ``hardening`` is a valid change type. Unknown change types fail so a
    breaking change cannot be hidden behind an unrecognized label.
    """
    errors: list[str] = []
    for field in REQUIRED_FRAGMENT_FIELDS:
        value = fragment.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"missing required field: {field}")
    change_type = fragment.get("change_type")
    if isinstance(change_type, str) and change_type.strip():
        if change_type not in ALLOWED_CHANGE_TYPES:
            allowed = ", ".join(sorted(ALLOWED_CHANGE_TYPES))
            errors.append(
                f"unknown change_type: {change_type!r} (allowed: {allowed})"
            )
    return errors


def fragment_to_entry(fragment: dict) -> dict:
    entry: dict = {
        "change_type": fragment.get("change_type", "docs"),
        "surface": fragment.get("surface", ""),
        "migration_impact": fragment.get("migration_impact", ""),
        "agent_notes": fragment.get("agent_notes", ""),
    }
    if "migration_guidance" in fragment:
        entry["migration_guidance"] = fragment["migration_guidance"]
    if fragment.get("breaking"):
        entry["breaking"] = True
    if fragment.get("links"):
        entry["links"] = fragment["links"]
    if fragment.get("requires"):
        entry["requires"] = fragment["requires"]
    # #635: optional demo media (gif/video) on fragments
    try:
        from .release_media import attach_media_to_entry

        entry = attach_media_to_entry(entry, fragment)
    except Exception:
        pass
    return entry


def build_release(version: str, fragments: list[dict]) -> dict:
    entries = [fragment_to_entry(f) for f in fragments]
    slugs = [f.get("slug", f.get("_source_file", "")) for f in fragments]
    summary_slugs = ", ".join(slugs[:5]) + ("..." if len(slugs) > 5 else "")
    release: dict = {
        "version": version,
        "summary": f"PLATE {version} -- {len(entries)} change(s): {summary_slugs}.",
        "cut_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "fragment_count": len(fragments),
        "fragment_slugs": [f.get("slug", f["_source_file"]) for f in fragments],
        "entries": entries,
    }
    try:
        from .release_media import build_media_manifest

        manifest = build_media_manifest(fragments, version=version)
        release["media"] = manifest.get("media") or []
        release["media_summary"] = manifest.get("summary")
        release["media_markdown"] = manifest.get("markdown_approved") or ""
    except Exception:
        release["media"] = []
    return release


def collect_closes_block(fragments: list[dict]) -> str:
    """Collect unique Closes links from fragment 'links' arrays for Release PR body.
    Enables one merge-to-main to auto-close the addressed issues (fixes GitHub Closes limitation
    for work landed on release branches). Part of #569 Closes auto-collection.

    Note: links referencing PRs (e.g. #577) rather than issues will be included; GitHub handles
    gracefully on merge (closes the PR if still open; no-op if merged/closed). See review on #584.
    """
    seen = []
    for f in fragments:
        for link in (f.get("links") or []):
            if link and isinstance(link, str) and link.startswith("#") and link not in seen:
                seen.append(link)
    if not seen:
        return ""
    return "\n".join(f"Closes {link}" for link in seen)


def cut_release(
    version: str | None,
    releases_dir: Path,
    version_type: str | None = None,
    dry_run: bool = False,
) -> int:
    fragments = collect_fragments(releases_dir)
    if not fragments:
        print("No pending fragments found. Nothing to cut.")
        return 1

    print(f"Found {len(fragments)} pending fragment(s):")
    for f in fragments:
        label = f.get("_source_label", "?")
        slug = f.get("slug", f["_source_file"])
        summary = f.get("summary", "(no summary)")
        print(f"  [{label}] {slug}: {summary}")

    if version:
        version = version.lstrip("v")
        if version_type:
            print("NOTE: --version-type is ignored when an explicit version is supplied.")
    else:
        latest = detect_latest_version(releases_dir)
        if latest is None:
            print(
                "ERROR: Could not detect the current PLATE baseline.\n"
                "No versioned release files or git tags found.\n"
                "Supply an explicit version: cut_release.py vX.Y.Z"
            )
            return 1
        bump_type = version_type or infer_bump_type(fragments)
        next_ver = bump_version(latest, bump_type)
        version = fmt_version(next_ver)
        override_note = "  (overridden via --version-type)" if version_type else ""
        print(
            f"\nCurrent baseline : v{fmt_version(latest)}"
            f"\nInferred bump    : {bump_type}{override_note}"
            f"\nProposed version : v{version}"
        )

    versioned_dir = releases_dir / f"v{version}"
    if versioned_dir.exists():
        print(f"ERROR: {versioned_dir} already exists. Choose a different version or remove it first.")
        return 1

    current = detect_latest_version(releases_dir)
    proposed = parse_version(version)
    if current and proposed and proposed <= current:
        print(
            f"WARNING: v{version} is not greater than the current baseline "
            f"v{fmt_version(current)}. Proceed with caution."
        )

    repo_root = _resolve_repo_root_for_releases(releases_dir)
    version_files = sync_repository_version(version, repo_root, dry_run=True)
    fragments_dir = versioned_dir / "fragments"
    release_data = build_release(version, fragments)

    # #569: auto-collect Closes block from fragment links so Release PR merge to main
    # auto-closes the addressed Bugs/Features (one merge closes everything).
    closes_block = collect_closes_block(fragments)
    if closes_block:
        release_data["closes_block"] = closes_block

    if dry_run:
        print("\n[DRY RUN] Would create:")
        print(f"  {versioned_dir / 'release.json'}")
        for frag in fragments:
            src_dir = Path(frag["_source_dir"])
            print(f"  {fragments_dir / frag['_source_file']}  (moved from {src_dir.name}/)")
        print("\n[DRY RUN] Would sync version files:")
        for path in version_files:
            print(f"  {path.relative_to(repo_root)} -> {version}")
        print("\n[DRY RUN] release.json preview:")
        print(json.dumps(release_data, indent=2))
        print(f"\n[DRY RUN] Recommended Release PR body sections:\n{format_release_pr_merge_reminder()}")
        if closes_block:
            print(f"\n[DRY RUN] Recommended Closes block for Release PR body:\n{closes_block}")
        return 0

    try:
        rw = set_next_release_release_window_open(want_open=True)
        cut_cycle = rw.get("issue_number")
        if cut_cycle is not None:
            release_data["cut_cycle_next_release_issue"] = int(cut_cycle)
    except Exception as exc:
        print(f"NOTE: release-window hook after cut failed: {exc}")

    versioned_dir.mkdir(parents=True, exist_ok=True)
    fragments_dir.mkdir(parents=True, exist_ok=True)

    release_file = versioned_dir / "release.json"
    release_file.write_text(json.dumps(release_data, indent=2) + "\n", encoding="utf-8")
    print(f"\nWrote {release_file}")
    sync_repository_version(version, repo_root)
    print("Synced version files:")
    for path in version_files:
        print(f"  {path.relative_to(repo_root)} -> {version}")

    seen_epic_dirs: set[Path] = set()
    for frag in fragments:
        src = Path(frag["_source_dir"]) / frag["_source_file"]
        dst = fragments_dir / frag["_source_file"]
        shutil.move(str(src), str(dst))
        label = frag.get("_source_label", "?")
        print(f"  Moved [{label}] {frag['_source_file']} -> fragments/")
        if frag.get("_source_label", "").startswith("epic-"):
            seen_epic_dirs.add(Path(frag["_source_dir"]))

    for epic_dir in seen_epic_dirs:
        remaining = [f for f in epic_dir.iterdir() if not f.name.startswith(".")]
        if not remaining:
            epic_dir.rmdir()
            print(f"  Removed empty epic dir: {epic_dir.name}/")

    print(f"\nRelease v{version} cut successfully.")
    print("Next steps:")
    print(f"  1. Review {versioned_dir / 'release.json'} and adjust the summary if needed.")
    print(f"  2. Commit the new {versioned_dir}/ directory.")
    print("  3. Open a Release PR: versioned release branch -> main (merge method required; see body sections below).")
    print(f"     CLI merge: gh pr merge <N> --{RELEASE_PR_REQUIRED_MERGE_METHOD}")
    print("\nRecommended Release PR body sections:\n")
    print(format_release_pr_merge_reminder())
    if closes_block:
        print(f"\nRecommended Closes block for Release PR body (enables one merge to main closing addressed issues):\n{closes_block}\n")
    print(f"  4. Ensure the Release PR passes version-sync and remote tag-conflict validation for v{version}.")
    print(f"  5. After merge, the release workflow will create/push tag v{version} from the merged Release PR commit.")
    print(f"  6. Run `gh plate release finalize {version}` (or equivalent) for hard-reset + gh release create + next-Release spawn.")
    print(
        f"  7. (Legacy) Hard-reset release branch: "
        f"git checkout release && git fetch origin && git reset --hard origin/main && git push --force-with-lease"
    )
    return 0


# ---------------------------------------------------------------------------
# Finalize automation (Epic #591 / Feature #592): actual gh release create,
# guarded hard-reset (opt-in via --apply), and simple assets support.
# Core helpers are reusable (CLI today; workflow/MCP slices later).
# ---------------------------------------------------------------------------


def _render_release_notes(release_data: dict, version: str) -> str:
    """Render a markdown release body from the structured release.json data."""
    summary = release_data.get("summary") or f"PLATE {version}"
    lines = [summary, ""]
    entries = release_data.get("entries", []) or []
    if entries:
        lines.append("## Changes")
        for e in entries:
            ct = e.get("change_type", "change")
            surface = e.get("surface", "")
            impact = e.get("migration_impact", "") or e.get("agent_notes", "")
            lines.append(f"- **{ct}** {surface}: {impact}".strip())
        lines.append("")
    if closes := release_data.get("closes_block"):
        lines.append(closes)
        lines.append("")
    return "\n".join(lines).strip()


def _find_simple_assets(versioned_dir: Path) -> list[Path]:
    """Simple convention for #592: any files under <versioned>/assets/ (non-recursive).
    Documented in fragment + finalize help. Notes body is primary; these are extras.
    """
    assets_dir = versioned_dir / "assets"
    if not assets_dir.is_dir():
        return []
    found = [p for p in sorted(assets_dir.iterdir()) if p.is_file()]
    return found


def create_github_release(
    version: str,
    releases_dir: Path | None = None,
    repo: str | None = None,
    dry_run: bool = False,
    client: GhClient | None = None,
) -> dict:
    """Ensure a GitHub Release object exists for the given tag/version.

    - Idempotent: checks /releases/tags/{tag} first.
    - Uses release.json for rich notes (summary + entries).
    - Simple assets: attaches files from v{ver}/assets/ if present.
    - Prefers `gh release create` (reliable notes + --asset handling) for execution.
    - Safe for re-run; returns info including created/existed.
    """
    gh = client or GhClient()
    target = resolve_repo(repo)
    effective = resolve_releases_dir(Path("."), releases_dir)
    ver = version.lstrip("v")
    tag = f"v{ver}"
    versioned_dir = effective / f"v{ver}"
    release_data = _load_release(effective, ver) or {}

    # Existence check (graceful 404)
    try:
        existing = gh.api(f"repos/{target}/releases/tags/{tag}")
        if existing and isinstance(existing, dict) and existing.get("id"):
            return {
                "tag": tag,
                "exists": True,
                "created": False,
                "release": {"id": existing.get("id"), "url": existing.get("html_url")},
            }
    except GhApiError as exc:
        if "404" not in str(exc).lower() and "not found" not in str(exc).lower():
            raise

    notes_body = _render_release_notes(release_data, ver)
    assets = _find_simple_assets(versioned_dir)

    if dry_run:
        asset_names = [a.name for a in assets]
        return {
            "tag": tag,
            "exists": False,
            "created": False,
            "would_create": True,
            "notes_preview": notes_body[:300] + ("..." if len(notes_body) > 300 else ""),
            "assets": asset_names,
            "command_preview": (
                f"gh release create {tag} --verify-tag --title 'PLATE {ver}' --notes-file <tmp>"
                + (" " + " ".join(asset_names) if asset_names else "")
            ),
        }

    # Write temp notes for gh release create (handles newlines reliably)
    notes_fd, notes_path = tempfile.mkstemp(suffix=".md", text=True)
    try:
        with os.fdopen(notes_fd, "w", encoding="utf-8") as f:
            f.write(notes_body)

        cmd = [
            "gh", "release", "create",
            tag,
            "--verify-tag",
            "--title", f"PLATE {ver}",
            "--notes-file", notes_path,
        ]
        for asset in assets:
            cmd.append(str(asset))

        proc = run_hidden(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            try:
                rel = gh.api(f"repos/{target}/releases/tags/{tag}")
                if rel:
                    return {"tag": tag, "exists": True, "created": False, "release": rel, "note": "existed after race"}
            except Exception:
                pass
            raise RuntimeError(f"gh release create failed for {tag}: {proc.stderr or proc.stdout}")

        rel = gh.api(f"repos/{target}/releases/tags/{tag}") or {}
        return {
            "tag": tag,
            "exists": True,
            "created": True,
            "release": {"id": rel.get("id"), "url": rel.get("html_url")},
            "assets_attached": [a.name for a in assets],
        }
    finally:
        try:
            os.unlink(notes_path)
        except Exception:
            pass


STANDING_TRACK_BRANCHES = ("release-major", "release-minor", "release-patch", "release")

RELEASE_WINDOW_OPEN_LABEL = "release-window:open"
RELEASE_WINDOW_OVERRIDE_LABEL = "release-window-override"
RELEASE_INTEGRATION_BRANCHES = frozenset(
    {"release", "release-patch", "release-minor", "release-major"}
)

RELEASE_BRANCH_FAST_FORWARD_BYPASS_HINT = (
    "A branch ruleset may block github-actions from pushing updates to standing release branches. "
    "Add your lifecycle GitHub App (or another bypass-capable identity) as a ruleset bypass actor "
    "with Always allow, or use an admin-performed manual fast-forward."
)


def find_standing_next_release_issue(
    repo: str | None = None,
    client: GhClient | None = None,
) -> dict | None:
    """Return the open standing Next Release issue, if any (does not create)."""
    gh = client or GhClient()
    target = resolve_repo(repo)
    q = quote_plus(f'repo:{target} is:issue is:open label:Release "Next Release"')
    try:
        search = gh.api(f"search/issues?q={q}") or {}
        items = search.get("items") or []
        canonical = pick_canonical_next_release_issue(items)
        if canonical:
            return {
                "number": canonical.get("number"),
                "url": canonical.get("html_url"),
                "title": canonical.get("title"),
            }
    except Exception:
        pass
    return None


def _issue_milestone_number(
    issue_number: int,
    *,
    repo: str,
    client: GhClient,
) -> int | None:
    try:
        detail = client.api(f"repos/{repo}/issues/{issue_number}") or {}
    except Exception:
        return None
    milestone = detail.get("milestone") or {}
    number = milestone.get("number")
    return int(number) if number is not None else None


def inherit_next_release_milestone_number(
    repo: str | None = None,
    client: GhClient | None = None,
    *,
    from_issue_number: int | None = None,
) -> int | None:
    """Return the milestone number from the most recent Next Release issue, if any (#1488)."""
    gh = client or GhClient()
    target = resolve_repo(repo)
    if from_issue_number is not None:
        number = _issue_milestone_number(from_issue_number, repo=target, client=gh)
        if number is not None:
            return number
    q = quote_plus(f'repo:{target} is:issue label:Release "Next Release"')
    try:
        search = gh.api(f"search/issues?q={q}") or {}
    except Exception:
        return None
    items = sorted(
        (search.get("items") or []),
        key=lambda item: int(item.get("number") or 0),
        reverse=True,
    )
    for item in items:
        milestone = item.get("milestone") or {}
        number = milestone.get("number")
        if number is not None:
            return int(number)
        issue_number = item.get("number")
        if issue_number is None:
            continue
        try:
            detail = gh.api(f"repos/{target}/issues/{issue_number}") or {}
        except Exception:
            continue
        milestone = detail.get("milestone") or {}
        number = milestone.get("number")
        if number is not None:
            return int(number)
    return None


def _patch_issue_release_window_label(
    issue_number: int,
    *,
    want_open: bool,
    dry_run: bool = False,
    repo: str | None = None,
    client: GhClient | None = None,
) -> dict:
    gh = client or GhClient()
    target = resolve_repo(repo)
    if dry_run:
        return {
            "ok": True,
            "skipped": True,
            "reason": "dry_run",
            "issue_number": issue_number,
            "would_set_open": want_open,
        }
    try:
        detail = gh.api(f"repos/{target}/issues/{issue_number}") or {}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "issue_number": issue_number}
    names = [str(label.get("name", "")) for label in (detail.get("labels") or [])]
    has = RELEASE_WINDOW_OPEN_LABEL in names
    if want_open and has:
        return {"ok": True, "skipped": True, "issue_number": issue_number, "state": "already_open"}
    if not want_open and not has:
        return {"ok": True, "skipped": True, "issue_number": issue_number, "state": "already_closed"}
    if want_open:
        new_labels = names + [RELEASE_WINDOW_OPEN_LABEL]
    else:
        new_labels = [label for label in names if label != RELEASE_WINDOW_OPEN_LABEL]
    try:
        gh.api(
            f"repos/{target}/issues/{issue_number}",
            method="PATCH",
            fields={"labels": new_labels},
        )
    except Exception as exc:
        return {"ok": False, "issue_number": issue_number, "error": str(exc)}
    return {"ok": True, "issue_number": issue_number, "release_window_open": want_open}


def set_next_release_release_window_open(
    *,
    want_open: bool,
    dry_run: bool = False,
    repo: str | None = None,
    client: GhClient | None = None,
    extra_issue_numbers: list[int] | None = None,
) -> dict:
    """Apply or remove ``release-window:open`` on the standing and cut-cycle Next Release issues (#1439, #1488)."""
    gh = client or GhClient()
    target = resolve_repo(repo)
    issue_numbers: list[int] = []
    if extra_issue_numbers:
        for raw in extra_issue_numbers:
            try:
                num = int(raw)
            except (TypeError, ValueError):
                continue
            if num not in issue_numbers:
                issue_numbers.append(num)
    standing = find_standing_next_release_issue(repo=target, client=gh)
    if standing and standing.get("number"):
        standing_number = int(standing["number"])
        if standing_number not in issue_numbers:
            issue_numbers.append(standing_number)
    if not issue_numbers:
        if dry_run:
            return {"ok": True, "skipped": True, "reason": "dry_run", "would_set_open": want_open}
        return {"ok": True, "skipped": True, "reason": "no_next_release"}
    results = [
        _patch_issue_release_window_label(
            number,
            want_open=want_open,
            dry_run=dry_run,
            repo=target,
            client=gh,
        )
        for number in issue_numbers
    ]
    primary = results[0]
    if len(results) > 1:
        primary = dict(primary)
        primary["cleared_issue_numbers"] = [r.get("issue_number") for r in results]
        primary["results"] = results
    primary["ok"] = all(r.get("ok", True) for r in results)
    return primary


def post_release_fast_forward_comment(
    body: str,
    *,
    repo: str | None = None,
    client: GhClient | None = None,
    issue_number: int | None = None,
) -> dict:
    """Post a ceremony comment on the standing Next Release issue (best-effort)."""
    gh = client or GhClient()
    target = resolve_repo(repo)
    number = issue_number
    if number is None:
        found = find_standing_next_release_issue(repo=repo, client=gh)
        number = found.get("number") if found else None
    if not number:
        return {"commented": False, "error": "no_target_issue"}
    try:
        created = gh.api(
            f"repos/{target}/issues/{number}/comments",
            method="POST",
            fields={"body": body},
        ) or {}
        return {
            "commented": True,
            "issue_number": number,
            "url": created.get("html_url"),
        }
    except Exception as exc:
        return {"commented": False, "error": f"comment_failed: {exc}"}


def _release_git_root(repo_root: Path | str | None) -> Path:
    if repo_root is not None:
        return Path(repo_root)
    return _resolve_repo_root_for_releases(Path("."))


def _remote_branch_exists(branch: str, *, cwd: str) -> bool:
    proc = run_hidden(
        ["git", "ls-remote", "--heads", "origin", branch],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    return bool((proc.stdout or "").strip())


def _parse_ls_remote_tag_commit_sha(stdout: str, tag_name: str) -> str | None:
    """Return the commit a tag points at (peeled SHA for annotated tags)."""
    peeled_ref = f"refs/tags/{tag_name}^{{}}"
    tag_ref = f"refs/tags/{tag_name}"
    peeled: str | None = None
    lightweight: str | None = None
    for line in (stdout or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split(maxsplit=1)
        if len(parts) != 2:
            continue
        sha, ref = parts[0], parts[1]
        if len(sha) < 7:
            continue
        if ref == peeled_ref:
            peeled = sha
        elif ref == tag_ref:
            lightweight = sha
    return peeled or lightweight


def _parse_ls_remote_exact_ref_sha(stdout: str, expected_ref: str) -> str | None:
    for line in (stdout or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split(maxsplit=1)
        if len(parts) != 2:
            continue
        sha, ref = parts[0], parts[1]
        if len(sha) < 7:
            continue
        if ref == expected_ref:
            return sha
    return None


def _ls_remote_sha(*, kind: str, name: str, cwd: str) -> str | None:
    if kind == "tags":
        proc = run_hidden(
            [
                "git",
                "ls-remote",
                "--tags",
                "origin",
                f"refs/tags/{name}",
                f"refs/tags/{name}^{{}}",
            ],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
        return _parse_ls_remote_tag_commit_sha(proc.stdout or "", name)
    head_ref = f"refs/heads/{name}"
    proc = run_hidden(
        ["git", "ls-remote", "--heads", "origin", head_ref],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    return _parse_ls_remote_exact_ref_sha(proc.stdout or "", head_ref)


def _is_git_ancestor_ephemeral(ancestor: str, descendant: str, *, cwd: str) -> bool:
    """Ancestry check in a disposable repo so plan-only finalize does not fetch into the user checkout."""
    import tempfile

    url_proc = run_hidden(
        ["git", "remote", "get-url", "origin"],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if url_proc.returncode != 0:
        return False
    remote_url = (url_proc.stdout or "").strip()
    if not remote_url:
        return False
    with tempfile.TemporaryDirectory(prefix="plate-ff-plan-") as tmp:
        init_proc = run_hidden(["git", "init"], cwd=tmp, capture_output=True, text=True, check=False)
        if init_proc.returncode != 0:
            return False
        remote_proc = run_hidden(
            ["git", "remote", "add", "origin", remote_url],
            cwd=tmp,
            capture_output=True,
            text=True,
            check=False,
        )
        if remote_proc.returncode != 0:
            return False
        fetch_proc = run_hidden(
            ["git", "fetch", "--quiet", "--depth", "500", "origin", ancestor, descendant],
            cwd=tmp,
            capture_output=True,
            text=True,
            check=False,
        )
        if fetch_proc.returncode != 0:
            return False
        proc = run_hidden(
            ["git", "merge-base", "--is-ancestor", ancestor, descendant],
            cwd=tmp,
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode == 0


def _is_git_ancestor_for_plan(ancestor: str, descendant: str, *, cwd: str) -> bool:
    if _is_git_ancestor(ancestor, descendant, cwd=cwd):
        return True
    return _is_git_ancestor_ephemeral(ancestor, descendant, cwd=cwd)


def _resolve_local_ref(ref: str, *, cwd: str) -> str | None:
    proc = run_hidden(
        ["git", "rev-parse", ref],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    sha = (proc.stdout or "").strip()
    return sha or None


def _is_git_ancestor(ancestor: str, descendant: str, *, cwd: str) -> bool:
    proc = run_hidden(
        ["git", "merge-base", "--is-ancestor", ancestor, descendant],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


RELEASE_PR_REQUIRED_MERGE_METHOD = "merge"

RELEASE_PR_MERGE_METHOD_GUIDANCE = (
    "Release PRs (versioned release branch → `main`) must land with a **merge commit** "
    "(GitHub: Create a merge commit) or fast-forward. Do **not** squash or rebase-merge. "
    "Squash/rebase breaks automatic post-tag fast-forward of standing release-track branches (#1455)."
)

RELEASE_PR_MAIN_PROTECTION_RECOMMENDATION = (
    "Optional maintainer hardening: in repository Settings → Rules, restrict allowed merge "
    "methods on `main` to **merge commits only** (disable squash and rebase). PLATE tooling "
    "documents this recommendation but never changes branch protection or rulesets for you."
)

# ``blocked["squash_merged_status"]`` when fast-forward stops on a non-ancestor branch (#1579).
FAST_FORWARD_SQUASH_STATUS_UNKNOWN_IN_PREVIEW = "unknown_in_preview"
FAST_FORWARD_SQUASH_STATUS_SUSPECTED = "suspected"
FAST_FORWARD_SQUASH_STATUS_NOT_SUSPECTED = "not_suspected"

FAST_FORWARD_PREVIEW_SQUASH_SKIP_LINES = (
    "Squash-merge detection was **skipped** in preview mode (no fetch into this checkout).",
    "Re-run the live finalize with `--apply` only when you intend to finalize "
    "(not a dry diagnostic): it creates the GitHub release, fetches, may fast-forward "
    "earlier standing branches before stop-on-first-block, and closes the release window. "
    "Use it to evaluate squash-merge suspicion here.",
    "Preview never prints a destructive recovery command.",
)


def format_release_pr_merge_reminder() -> str:
    """Markdown block for Release PR bodies and cut output (#1455)."""
    return "\n".join(
        [
            "## Release PR merge method (required)",
            "",
            RELEASE_PR_MERGE_METHOD_GUIDANCE,
            "",
            "CLI: `gh pr merge <N> --merge` (never `--squash` or `--rebase` on Release PRs).",
            "",
            RELEASE_PR_MAIN_PROTECTION_RECOMMENDATION,
        ]
    )


def format_release_finalize_recovery_command(version: str) -> str:
    """Exact admin repair command when a release was squash-merged (#1455)."""
    ver = str(version or "").strip().lstrip("v")
    if not ver:
        return "gh plate release finalize <ver> --force-hard-reset --apply"
    return f"gh plate release finalize {ver} --force-hard-reset --apply"


def _git_tree_id(ref: str, *, cwd: str) -> str | None:
    proc = run_hidden(
        ["git", "rev-parse", f"{ref}^{{tree}}"],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    tree = (proc.stdout or "").strip()
    return tree or None


_RELEASE_BUMP_PATH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\.agentic/releases/v[0-9]+\.[0-9]+\.[0-9]+/"),
    re.compile(r"^\.agentic/releases/unreleased/"),
    re.compile(r"^CHANGELOG(\.md)?$", re.IGNORECASE),
    re.compile(r"^CHANGES(\.md)?$", re.IGNORECASE),
    re.compile(r"^VERSION$"),
    re.compile(r"^pyproject\.toml$"),
    re.compile(r"^package\.json$"),
    re.compile(r"(^|/)plugin\.json$"),
    re.compile(r"(^|/)marketplace\.json$"),
    re.compile(r"^src/[^/]+/__init__\.py$"),
)

_RELEASE_JSON_IN_MERGE_RE = re.compile(
    r"^\.agentic/releases/v[0-9]+\.[0-9]+\.[0-9]+/release\.json$"
)


def _is_release_bump_path(path: str) -> bool:
    norm = path.strip().replace("\\", "/")
    return any(pattern.search(norm) for pattern in _RELEASE_BUMP_PATH_PATTERNS)


def _diff_name_only_between_refs(left: str, right: str, *, cwd: str) -> list[str] | None:
    """Changed paths between two refs, or ``None`` when git cannot diff them (e.g. missing refs)."""
    proc = run_hidden(
        ["git", "diff", "--name-only", left, right],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]


def _diff_is_release_bump_only(left: str, right: str, *, cwd: str) -> bool:
    names = _diff_name_only_between_refs(left, right, cwd=cwd)
    if names is None:
        # Fail closed: an unresolvable diff is never evidence of a bump-only squash.
        return False
    if not names:
        return True
    return all(_is_release_bump_path(name) for name in names)


def list_release_json_paths_in_merge_commit(merge_sha: str, *, cwd: str) -> list[str]:
    """List versioned release.json paths introduced by a merge/squash commit (#1455).

    Uses a first-parent diff so merge commits (required for Release PRs) resolve artifacts.
    """
    sha = (merge_sha or "").strip()
    if not sha:
        return []
    parent = _resolve_local_ref(f"{sha}^1", cwd=cwd)
    if parent:
        proc = run_hidden(
            ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", parent, sha],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
    else:
        proc = run_hidden(
            ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", sha],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
    if proc.returncode != 0:
        return []
    paths = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    return [path for path in paths if _RELEASE_JSON_IN_MERGE_RE.match(path)]


def suspect_squash_merged_release(
    branch_tip: str,
    tag_commit: str,
    *,
    cwd: str,
    release_pr_head: str | None = None,
) -> bool:
    """True when ancestry is broken and release history looks squash-rewritten (#1455)."""
    if _is_git_ancestor(branch_tip, tag_commit, cwd=cwd):
        return False
    branch_tree = _git_tree_id(branch_tip, cwd=cwd)
    tag_tree = _git_tree_id(tag_commit, cwd=cwd)
    if branch_tree and tag_tree and branch_tree == tag_tree:
        return True
    if _diff_is_release_bump_only(branch_tip, tag_commit, cwd=cwd):
        return True
    if release_pr_head:
        head_tree = _git_tree_id(release_pr_head, cwd=cwd)
        if head_tree and tag_tree and head_tree == tag_tree:
            return True
    assess = assess_release_pr_merge_commit(tag_commit, repo_root=cwd)
    if not assess.get("ok") and assess.get("method") == "squash_or_rebase_suspected":
        return True
    return False


def assess_release_pr_merge_commit(
    merge_sha: str,
    *,
    repo_root: Path | str | None = None,
) -> dict:
    """Heuristic warning when a merged Release PR may not preserve release-branch ancestry (#1455)."""
    sha = (merge_sha or "").strip()
    if not sha:
        return {"ok": True, "warning": None, "reason": "missing_merge_sha"}
    cwd = str(_release_git_root(repo_root))
    parents_proc = run_hidden(
        ["git", "rev-list", "--parents", "-n", "1", sha],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    line = (parents_proc.stdout or "").strip()
    if parents_proc.returncode != 0 or not line:
        return {"ok": True, "warning": None, "reason": "unresolved_merge_sha"}
    parts = line.split()
    parent_count = max(0, len(parts) - 1)
    subj_proc = run_hidden(
        ["git", "log", "-1", "--format=%s", sha],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    subject = (subj_proc.stdout or "").strip()
    merge_pr_subject = subject.startswith("Merge pull request")
    if parent_count >= 2 or merge_pr_subject:
        return {
            "ok": True,
            "method": RELEASE_PR_REQUIRED_MERGE_METHOD,
            "warning": None,
            "parent_count": parent_count,
        }
    if parent_count == 1 and not re.search(r"\(#\d+\)\s*$", subject):
        return {
            "ok": True,
            "method": "fast_forward",
            "warning": None,
            "parent_count": parent_count,
        }
    warning = (
        "Release PR merge commit has a single parent and does not look like a merge commit. "
        "If this Release PR was squash- or rebase-merged, standing release branches cannot "
        "fast-forward to the tag without admin repair (#1455). Merge Release PRs with "
        "Create a merge commit (or fast-forward), not squash/rebase."
    )
    return {
        "ok": False,
        "method": "squash_or_rebase_suspected",
        "warning": warning,
        "parent_count": parent_count,
    }


def _unshipped_commit_summaries(tag_commit: str, branch: str, *, cwd: str, limit: int = 20) -> list[str]:
    proc = run_hidden(
        ["git", "log", "--oneline", f"{tag_commit}..origin/{branch}"],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    return lines[:limit]


def _push_error_is_ruleset_bypass(stderr: str) -> bool:
    text = (stderr or "").lower()
    needles = (
        "protected",
        "refusing to allow",
        "gh006",
        "ruleset",
        "cannot force push",
        "permission denied",
        "bypass",
    )
    return any(item in text for item in needles)


def fast_forward_release_branches(
    tag: str,
    *,
    repo: str | None = None,
    repo_root: Path | str | None = None,
    dry_run: bool = False,
    apply: bool = True,
    client: GhClient | None = None,
    branches: tuple[str, ...] | None = None,
) -> dict:
    """Fast-forward existing release branches to a release tag without force push (#1434).

    Processes ``STANDING_TRACK_BRANCHES`` in order; stops on the first blocked branch
    (branch tip is not an ancestor of the tag commit). Missing remote branches are skipped.

    When blocked, ``result["blocked"]`` includes ``squash_merged_status``:

    - ``unknown_in_preview`` — preview/plan mode skipped squash detection (no local fetch).
    - ``suspected`` — apply path; ``suspect_squash_merged_release`` returned true.
    - ``not_suspected`` — apply path; ancestry is broken but squash-merge is not indicated.

    Top-level ``squash_merged_suspected`` mirrors the boolean (or ``None`` in preview); prefer
    ``blocked["squash_merged_status"]`` for stable consumer logic (#1579).
    """
    _ = client
    raw = (tag or "").strip()
    if not raw:
        return {"ok": False, "error": "invalid_tag", "tag": tag}
    tag_name = raw if raw.lower().startswith("v") else f"v{raw.lstrip('v')}"
    ver = tag_name.lstrip("v")
    branch_list = branches or STANDING_TRACK_BRANCHES

    try:
        ls = run_hidden(
            [
                "git",
                "ls-remote",
                "--tags",
                "origin",
                f"refs/tags/{tag_name}",
                f"refs/tags/{tag_name}^{{}}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if not _parse_ls_remote_tag_commit_sha(ls.stdout or "", tag_name):
            return {
                "ok": False,
                "error": "tag_not_found_on_origin",
                "tag": tag_name,
                "recommended": f"Confirm tag {tag_name} exists (release workflow or manual). Then re-run finalize.",
            }
    except Exception as exc:
        return {"ok": False, "error": f"tag_check_failed: {exc}", "tag": tag_name}

    plan_only = dry_run or not apply
    try:
        root = _release_git_root(repo_root)
        cwd = str(root)
        if plan_only:
            tag_commit = _ls_remote_sha(kind="tags", name=tag_name, cwd=cwd)
        else:
            fetch_refs = [tag_name, *branch_list]
            fetch_proc = run_hidden(
                ["git", "fetch", "origin", *fetch_refs],
                cwd=cwd,
                capture_output=True,
                text=True,
                check=False,
            )
            if fetch_proc.returncode != 0:
                return {
                    "ok": False,
                    "error": "fetch_failed",
                    "tag": tag_name,
                    "stderr": fetch_proc.stderr or fetch_proc.stdout,
                }
            tag_commit = _resolve_local_ref(f"refs/tags/{tag_name}", cwd=cwd) or _resolve_local_ref(
                tag_name, cwd=cwd
            )

        if not tag_commit:
            return {"ok": False, "error": "tag_commit_unresolved", "tag": tag_name}

        results: list[dict] = []
        for branch in branch_list:
            if not _remote_branch_exists(branch, cwd=cwd):
                results.append({"branch": branch, "status": "skipped_missing"})
                continue

            if plan_only:
                branch_tip = _ls_remote_sha(kind="heads", name=branch, cwd=cwd)
            else:
                branch_tip = _resolve_local_ref(f"origin/{branch}", cwd=cwd)
            if not branch_tip:
                return {
                    "ok": False,
                    "error": "branch_tip_unresolved",
                    "tag": tag_name,
                    "tag_commit": tag_commit,
                    "branch": branch,
                    "results": results,
                }

            if branch_tip == tag_commit:
                results.append({"branch": branch, "status": "noop", "commit": branch_tip})
                continue

            ancestor_check = _is_git_ancestor_for_plan if plan_only else _is_git_ancestor
            if not ancestor_check(branch_tip, tag_commit, cwd=cwd):
                # Preview mode does not fetch into the user checkout, so the release
                # commits may be missing locally; squash detection there is unreliable
                # and must never recommend a destructive hard reset.
                squash_suspected: bool | None
                if plan_only:
                    squash_suspected = None
                else:
                    squash_suspected = suspect_squash_merged_release(
                        branch_tip, tag_commit, cwd=cwd
                    )
                blocked = {
                    "branch": branch,
                    "branch_tip": branch_tip,
                    "tag_commit": tag_commit,
                    "unshipped_commits": [] if plan_only else _unshipped_commit_summaries(tag_commit, branch, cwd=cwd),
                    "squash_merged_suspected": squash_suspected,
                }
                if plan_only:
                    blocked["squash_merged_status"] = FAST_FORWARD_SQUASH_STATUS_UNKNOWN_IN_PREVIEW
                else:
                    blocked["squash_merged_status"] = (
                        FAST_FORWARD_SQUASH_STATUS_SUSPECTED
                        if squash_suspected
                        else FAST_FORWARD_SQUASH_STATUS_NOT_SUSPECTED
                    )
                if squash_suspected:
                    recovery = format_release_finalize_recovery_command(ver)
                    blocked["recovery_command"] = recovery
                payload = {
                    "ok": False,
                    "blocked": blocked,
                    "tag": tag_name,
                    "tag_commit": tag_commit,
                    "results": results,
                    "stop_policy": "stop_on_first_block",
                    "squash_merged_suspected": squash_suspected,
                }
                if squash_suspected:
                    payload["recovery_command"] = blocked["recovery_command"]
                return payload

            push_ref = f"{tag_commit}:refs/heads/{branch}"
            if plan_only:
                results.append(
                    {
                        "branch": branch,
                        "status": "would_fast_forward",
                        "from": branch_tip,
                        "to": tag_commit,
                        "push": f"git push origin {push_ref}",
                    }
                )
                continue

            push_proc = run_hidden(
                ["git", "push", "origin", push_ref],
                cwd=cwd,
                capture_output=True,
                text=True,
                check=False,
            )
            if push_proc.returncode != 0:
                err = push_proc.stderr or push_proc.stdout or ""
                payload: dict = {
                    "ok": False,
                    "error": "push_failed",
                    "tag": tag_name,
                    "tag_commit": tag_commit,
                    "branch": branch,
                    "stderr": err,
                    "results": results,
                }
                if _push_error_is_ruleset_bypass(err):
                    payload["bypass_required"] = True
                    payload["bypass_hint"] = RELEASE_BRANCH_FAST_FORWARD_BYPASS_HINT
                return payload

            results.append(
                {
                    "branch": branch,
                    "status": "fast_forwarded",
                    "from": branch_tip,
                    "to": tag_commit,
                }
            )

        return {
            "ok": True,
            "tag": tag_name,
            "version": ver,
            "tag_commit": tag_commit,
            "results": results,
            "repo": resolve_repo(repo),
        }
    except Exception as exc:
        return {"ok": False, "error": f"fast_forward_exception: {exc}", "tag": tag_name}


def perform_guarded_hard_reset(
    version: str,
    releases_dir: Path | None = None,
    repo: str | None = None,
    dry_run: bool = False,
    apply: bool = False,
    client: GhClient | None = None,
    branches: tuple[str, ...] | None = None,
) -> dict:
    """Admin-only force reset of standing release branches to the release tag.

    Strong guards per #592 planning:
    - Only mutates when apply=True (and not dry_run).
    - Verifies the tag exists on origin before any reset.
    - Uses --force-with-lease (never part of the automatic fast-forward path).
    - On failure or guard fail: clear error + recommended command, no mutation.
    - Reusable from CLI finalize with --force-hard-reset --apply only (#1434).
    """
    _ = client
    _ = releases_dir
    _ = repo
    ver = version.lstrip("v")
    tag = f"v{ver}"
    branch_list = branches or STANDING_TRACK_BRANCHES

    try:
        ls = run_hidden(
            ["git", "ls-remote", "--tags", "origin", tag],
            capture_output=True,
            text=True,
            check=False
        )
        if not ls.stdout.strip():
            return {
                "error": "tag_not_found_on_origin",
                "recommended": f"Confirm tag {tag} exists (release workflow or manual). Then re-run finalize.",
            }
    except Exception as e:
        return {"error": f"tag_check_failed: {e}"}

    try:
        root = _release_git_root(None)
        cwd = str(root)
        existing = [name for name in branch_list if _remote_branch_exists(name, cwd=cwd)]
        if not existing:
            return {"error": "no_release_branches_on_origin", "tag": tag}

        planned: list[dict] = []
        for target_branch in existing:
            shell_cmd = " ".join(
                [
                    "git", "fetch", "origin", tag,
                    "&&", "git", "update-ref", f"refs/heads/{target_branch}", f"refs/tags/{tag}",
                    "&&", "git", "push", "--force-with-lease", "origin", target_branch,
                ]
            )
            planned.append({"branch": target_branch, "command": shell_cmd})

        if dry_run or not apply:
            return {
                "would_reset": True,
                "branches": existing,
                "tag": tag,
                "commands": planned,
                "note": (
                    "Hard reset skipped (dry_run or --apply not passed). Destructive admin path only; "
                    "use --force-hard-reset --apply after confirming the tag."
                ),
            }

        applied: list[dict] = []
        for target_branch in existing:
            steps = [
                ["git", "fetch", "origin", tag],
                ["git", "update-ref", f"refs/heads/{target_branch}", f"refs/tags/{tag}"],
                ["git", "push", "--force-with-lease", "origin", target_branch],
            ]
            stdout_parts: list[str] = []
            stderr_parts: list[str] = []
            failed = False
            for step in steps:
                proc = run_hidden(
                    step,
                    cwd=cwd,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if proc.stdout:
                    stdout_parts.append(proc.stdout)
                if proc.stderr:
                    stderr_parts.append(proc.stderr)
                if proc.returncode != 0:
                    failed = True
                    break
            if failed:
                return {
                    "error": "reset_command_failed",
                    "branch": target_branch,
                    "stdout": "".join(stdout_parts),
                    "stderr": "".join(stderr_parts),
                    "applied": applied,
                }
            applied.append({"branch": target_branch, "reset": True})

        return {
            "reset": True,
            "branches": existing,
            "tag": tag,
            "applied": applied,
        }
    except Exception as e:
        return {"error": f"reset_exception: {e}"}



def format_fast_forward_failure_comment(result: dict) -> str:
    """Human-readable Next Release comment when fast-forward fails (#1434)."""
    lines = [
        "PLATE (Grok Bot): Release branch fast-forward **blocked** after tag creation.",
        "",
        f"Tag: `{result.get('tag', '')}` ({result.get('tag_commit', '')})",
    ]
    blocked = result.get("blocked") or {}
    if blocked:
        lines.extend(
            [
                "",
                f"Blocked branch: `{blocked.get('branch')}` (tip `{blocked.get('branch_tip')}`).",
                "The branch is not an ancestor of the tag commit; unshipped commits were not reset.",
            ]
        )
        if blocked.get("squash_merged_status") == FAST_FORWARD_SQUASH_STATUS_UNKNOWN_IN_PREVIEW:
            lines.extend(["", *FAST_FORWARD_PREVIEW_SQUASH_SKIP_LINES])
        elif blocked.get("squash_merged_suspected"):
            recovery = blocked.get("recovery_command") or result.get("recovery_command")
            lines.extend(
                [
                    "",
                    "Likely cause: the Release PR was **squash-merged** (or rebase-merged) into `main`.",
                    RELEASE_PR_MERGE_METHOD_GUIDANCE,
                ]
            )
            if recovery:
                lines.append("")
                lines.append(f"Recovery (admin, after maintainer approval): `{recovery}`")
        commits = blocked.get("unshipped_commits") or []
        if commits:
            lines.append("")
            lines.append("Unshipped commits (sample):")
            for item in commits:
                lines.append(f"- `{item}`")
    if result.get("bypass_hint"):
        lines.extend(["", str(result.get("bypass_hint"))])
    elif result.get("stderr"):
        lines.extend(["", "Push error:", "```", str(result.get("stderr")).strip(), "```"])
    lines.extend(["", "Design: #1433. Repair: repo admin resolves divergence, then re-run finalize or the workflow."])
    return "\n".join(lines)


def normalize_release_tag(version: str | None) -> str | None:
    """Return vX.Y.Z form for a version or tag string."""
    if not version:
        return None
    v = str(version).strip()
    if not v:
        return None
    bare = v[1:] if v.lower().startswith("v") else v
    return f"v{bare}"


def plan_gh_plate_sync(version: str | None) -> dict:
    """Plan post-release gh-plate thin-shim sync/tag/release (#613).

    Pure helper for CI/finalize: returns file markers, tag, notes body, idempotent steps.
    Actual git ops live in .github/workflows/publish-gh-plate-extension.yml (token-scoped).
    """
    tag = normalize_release_tag(version)
    if not tag:
        return {"ok": False, "error": "version_required"}
    bare = tag.lstrip("v")
    notes = (
        f"## gh-plate {tag}\n\n"
        f"Thin GitHub CLI extension shim matching **plate-core {bare}**.\n\n"
        f"- Install: `gh extension install akasper/gh-plate@{tag}`\n"
        f"- Or latest: `gh extension install akasper/gh-plate` then upgrade\n"
        f"- Runtime: pins `plate-core=={bare}` via VERSION/PLATE_CORE_VERSION (#614)\n"
        f"- Source of truth: [akasper/plate](https://github.com/akasper/plate) tag `{tag}`\n"
        f"- Plate GitHub Release: https://github.com/akasper/plate/releases/tag/{tag}\n"
    )
    return {
        "ok": True,
        "version": bare,
        "tag": tag,
        "files": {
            "gh-plate": "copy from plate monorepo root launcher",
            "VERSION": tag,
            "PLATE_CORE_VERSION": bare,
        },
        "steps": [
            "copy launcher + VERSION + PLATE_CORE_VERSION into akasper/gh-plate",
            "commit if tree dirty (idempotent if already synced)",
            "push main",
            f"create tag {tag} only if missing (no force-move of existing tags)",
            f"create GitHub Release on gh-plate for {tag} if missing (notes link to plate)",
        ],
        "notes_body": notes,
        "workflow": ".github/workflows/publish-gh-plate-extension.yml",
        "trigger": "push tags v* on akasper/plate (after Release PR merge tags main) or workflow_dispatch",
        "idempotent": True,
    }


def ensure_next_release_issue(
    repo: str | None = None,
    client: GhClient | None = None,
    *,
    dry_run: bool = False,
    predecessor_issue_number: int | None = None,
) -> dict:
    """Ensure a standing 'Next Release' issue (label: Release, title containing Next) exists.
    Low-risk; used by finalize for ceremony completeness.
    """
    gh = client or GhClient()
    target = resolve_repo(repo)
    q = quote_plus(f'repo:{target} is:issue is:open label:Release "Next Release"')
    try:
        search = gh.api(f"search/issues?q={q}") or {}
    except Exception as exc:
        return {"ok": False, "error": f"search_failed: {exc}"}
    for item in (search.get("items") or []):
        if "next" in (item.get("title") or "").lower():
            return {
                "ok": True,
                "exists": True,
                "issue": {"number": item.get("number"), "url": item.get("html_url")},
            }
    milestone_number = inherit_next_release_milestone_number(
        repo=target,
        client=gh,
        from_issue_number=predecessor_issue_number,
    )
    if dry_run:
        return {
            "ok": True,
            "skipped": True,
            "reason": "dry_run",
            "would_create": True,
            "milestone_number": milestone_number,
        }
    fields = {
        "title": "Next Release",
        "body": "Standing target for the next PLATE release (auto-created by finalize). Use the Development sidebar to link Epics and work targeting this release.",
        # Window starts closed; `cut_release` opens via `set_next_release_release_window_open` (#1439).
        "labels": ["Release"],
    }
    if milestone_number is not None:
        fields["milestone"] = milestone_number
    try:
        created = gh.api(f"repos/{target}/issues", method="POST", fields=fields) or {}
        return {
            "ok": True,
            "created": True,
            "issue": {"number": created.get("number"), "url": created.get("html_url")},
            "milestone_number": milestone_number,
        }
    except Exception as e:
        return {"ok": False, "error": f"create_failed: {e}"}


# Standing Next Release starter issue messaging (#1194; mandatory adoption #1193).
NEXT_RELEASE_CEREMONY_DOC = "docs/design/release-ceremony-refinement.md"
NEXT_RELEASE_MANDATORY_ADOPTION_ISSUE_URL = "https://github.com/akasper/plate/issues/1193"
NEXT_RELEASE_STARTER_ISSUE_REASON = (
    "Mandatory standing release-ceremony issue: Epics target it via the Development sidebar; "
    "release status, what-next, and semver track branches depend on exactly one open "
    "Release issue titled Next Release."
)


def pick_canonical_next_release_issue(issues: list[dict]) -> dict | None:
    """Pick the canonical standing Next Release issue when duplicates exist."""
    if not issues:
        return None
    exact = [
        item
        for item in issues
        if (item.get("title") or "").strip().lower() == "next release"
    ]
    pool = exact if exact else list(issues)
    return min(pool, key=lambda item: int(item.get("number") or 0))


def _next_release_starter_action_fields() -> dict:
    return {
        "required": True,
        "reason": NEXT_RELEASE_STARTER_ISSUE_REASON,
        "doc": NEXT_RELEASE_CEREMONY_DOC,
        "mandatory_adoption_issue": NEXT_RELEASE_MANDATORY_ADOPTION_ISSUE_URL,
    }


def format_release_repair_next_release_lines(action: dict) -> list[str]:
    """Extra human-readable lines for required Next Release repair actions (#1194)."""
    if action.get("action") not in ("ensure-next-release-issue", "dedupe-next-release-issues"):
        return []
    lines: list[str] = []
    if action.get("required"):
        lines.append(f"    REQUIRED starter issue — {action.get('reason', '')}")
        doc = action.get("doc")
        policy = action.get("mandatory_adoption_issue")
        refs = [part for part in (doc, policy) if part]
        if refs:
            lines.append(f"    See {' and '.join(refs)}")
    canonical = action.get("canonical_next_release_issue")
    if isinstance(canonical, dict) and canonical.get("number"):
        url = canonical.get("url") or canonical.get("html_url") or ""
        suffix = f" ({url})" if url else ""
        lines.append(f"    Canonical Next Release: #{canonical['number']}{suffix}")
    return lines


def diagnose_release_standing_state(
    repo: str | None = None,
    client: GhClient | None = None,
) -> dict:
    """Classify standing release state: healthy | never_initialized | drifted (#320)."""
    gh = client or GhClient()
    target = resolve_repo(repo)

    branches: dict[str, bool] = {}
    for name in STANDING_TRACK_BRANCHES:
        try:
            gh.api(f"repos/{target}/branches/{name}")
            branches[name] = True
        except Exception:
            branches[name] = False

    next_issues: list[dict] = []
    try:
        q = quote_plus(f'repo:{target} is:issue is:open label:Release')
        search = gh.api(f"search/issues?q={q}") or {}
        for item in search.get("items") or []:
            title = (item.get("title") or "").strip()
            if title.lower() == "next release" or title.lower().startswith("next release"):
                next_issues.append(
                    {
                        "number": item.get("number"),
                        "title": title,
                        "url": item.get("html_url"),
                    }
                )
    except Exception:
        pass

    missing_branches = [b for b, ok in branches.items() if not ok]
    n_next = len(next_issues)
    any_branch = any(branches.values())
    any_versioned_history = False
    try:
        # any v* tag or versioned release dir implies prior release activity
        tags = run_hidden(
            ["git", "tag", "-l", "v*"],
            capture_output=True,
            text=True,
            check=False,
        )
        if tags.stdout.strip():
            any_versioned_history = True
    except Exception:
        pass
    try:
        rel_dir = Path(".agentic/releases")
        if rel_dir.exists():
            for p in rel_dir.iterdir():
                if p.is_dir() and p.name.startswith("v"):
                    any_versioned_history = True
                    break
    except Exception:
        pass

    if not any_branch and n_next == 0 and not any_versioned_history:
        health = "never_initialized"
    elif not missing_branches and n_next == 1:
        health = "healthy"
    else:
        health = "drifted"

    return {
        "repo": target,
        "health": health,
        "branches": branches,
        "missing_branches": missing_branches,
        "next_release_issues": next_issues,
        "next_release_count": n_next,
        "has_version_history": any_versioned_history,
        "needs_branch_repair": bool(missing_branches),
        "needs_next_issue": n_next == 0,
        "needs_dedupe_next": n_next > 1,
    }


def repair_release_standing_state(
    repo: str | None = None,
    client: GhClient | None = None,
    *,
    dry_run: bool = True,
    apply: bool = False,
) -> dict:
    """Idempotent repair/init for standing release tracks + Next Release issue (#320).

    - Creates missing release-major/minor/patch/release from default branch.
    - Ensures exactly one open 'Next Release' issue (creates if zero; reports if >1).
    - Never force-deletes branches; never auto-closes extra Next Release issues
      (reports need:human for dedupe).
    """
    do_apply = bool(apply) and not dry_run
    gh = client or GhClient()
    target = resolve_repo(repo)
    diag = diagnose_release_standing_state(repo=target, client=gh)
    actions: list[dict] = []

    # Branch repair
    default_branch = "main"
    default_sha = None
    if diag["needs_branch_repair"]:
        try:
            repo_obj = gh.api(f"repos/{target}") or {}
            default_branch = str(repo_obj.get("default_branch") or "main")
            branch_data = gh.api(f"repos/{target}/branches/{default_branch}") or {}
            default_sha = (branch_data.get("commit") or {}).get("sha")
        except Exception as exc:
            actions.append(
                {
                    "action": "resolve_default_branch",
                    "state": "error",
                    "detail": str(exc),
                }
            )
            default_sha = None

        for name in diag["missing_branches"]:
            if not default_sha:
                actions.append(
                    {
                        "action": f"create-{name}",
                        "state": "blocked",
                        "detail": "cannot create branch without default SHA",
                    }
                )
                continue
            if do_apply:
                try:
                    gh.api(
                        f"repos/{target}/git/refs",
                        method="POST",
                        fields={"ref": f"refs/heads/{name}", "sha": default_sha},
                    )
                    actions.append(
                        {
                            "action": f"create-{name}",
                            "state": "applied",
                            "detail": f"Created {name} from {default_branch} at {str(default_sha)[:7]}",
                        }
                    )
                except Exception as exc:
                    actions.append(
                        {
                            "action": f"create-{name}",
                            "state": "error",
                            "detail": str(exc),
                        }
                    )
            else:
                actions.append(
                    {
                        "action": f"create-{name}",
                        "state": "planned",
                        "detail": f"Would create {name} from {default_branch}",
                    }
                )
    else:
        actions.append(
            {
                "action": "branches",
                "state": "already-configured",
                "detail": "All standing track branches present",
            }
        )

    # Next Release issue
    n_next = diag["next_release_count"]
    starter_fields = _next_release_starter_action_fields()
    if n_next == 0:
        planned_detail = (
            "Would create open Release issue titled 'Next Release' "
            "(required starter issue; not optional)"
        )
        if do_apply:
            created = ensure_next_release_issue(repo=target, client=gh)
            actions.append(
                {
                    "action": "ensure-next-release-issue",
                    "state": "applied" if created.get("created") or created.get("exists") else "error",
                    **starter_fields,
                    "detail": created,
                }
            )
        else:
            actions.append(
                {
                    "action": "ensure-next-release-issue",
                    "state": "planned",
                    **starter_fields,
                    "detail": planned_detail,
                }
            )
    elif n_next == 1:
        actions.append(
            {
                "action": "ensure-next-release-issue",
                "state": "already-configured",
                **starter_fields,
                "detail": diag["next_release_issues"][0],
            }
        )
    else:
        canonical = pick_canonical_next_release_issue(diag["next_release_issues"])
        actions.append(
            {
                "action": "dedupe-next-release-issues",
                "state": "need:human",
                **starter_fields,
                "canonical_next_release_issue": canonical,
                "detail": {
                    "message": (
                        "Multiple open 'Next Release' issues; keep exactly one and close or rename the rest."
                    ),
                    "issues": diag["next_release_issues"],
                    "canonical_issue_number": (canonical or {}).get("number"),
                    "canonical_note": (
                        f"Issue #{(canonical or {}).get('number')} is canonical "
                        "(lowest-number exact 'Next Release' title when present)."
                        if canonical
                        else None
                    ),
                },
            }
        )

    # Re-diagnose after apply for result health
    final = diagnose_release_standing_state(repo=target, client=gh) if do_apply else diag
    return {
        "ok": True,
        "repo": target,
        "dry_run": not do_apply,
        "apply": do_apply,
        "diagnosis": diag,
        "result_health": final.get("health"),
        "actions": actions,
    }
