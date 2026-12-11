"""Local adoption readiness for frictionless <30m onboarding (#935/#949 / Epic #633).

Pure filesystem checks — no network, no auto-apply by default. Operators use the
report to drive import-payload + bootstrap --adopt + first Q&A seed in order
(see docs/migration/adoption-guide.md).
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .payload_surface import resolve_local_goals_wiki
from .health import bootstrap_adopt_apply_command
from .state_store import (
    IllegalTransition,
    Machine,
    assert_terminal_states_have_no_outgoing,
    file_lock,
)

# Shared catalog with bootstrap seed-initial-questions (#153 / #949).
STARTER_QUESTIONS: list[dict[str, str]] = [
    {
        "title": "[Question]: What is the primary purpose or value proposition of this software?",
        "body": (
            "What problem does this project solve? Who benefits and how?\n\n"
            "**Answer signal:** A clear, one-paragraph statement that can guide "
            "all future work and prioritization."
        ),
    },
    {
        "title": "[Question]: Who are the primary users or customers of this software?",
        "body": (
            "Describe the main personas or organizations that will use or pay for this.\n\n"
            "**Answer signal:** A concise description of the target users that can be "
            "used for roadmap and design decisions."
        ),
    },
    {
        "title": "[Question]: What are the biggest risks or unknowns for this project right now?",
        "body": (
            "Technical, market, team, or other uncertainties that could derail success.\n\n"
            "**Answer signal:** A short prioritized list that the team can actively de-risk."
        ),
    },
]

_FIRST_QA_MARKER = Path(".agentic") / "adoption" / "first_qa_seed.json"
_SESSION_MARKER = Path(".agentic") / "adoption" / "session.json"
_TARGET_MINUTES = 30

# Explicit adoption session + first-Q&A seed machines (#1396).
SESSION_STATES_DOC = "absent | active | completed"
FIRST_QA_STATES_DOC = "unseeded | seeded | marker_unreadable"

ADOPTION_SESSION_MACHINE = Machine(
    name="adoption_session",
    states=("absent", "active", "completed"),
    initial="absent",
    terminal=("completed",),
    table=(
        ("absent", "start", "active"),
        ("active", "force_start", "active"),
        ("active", "complete", "completed"),
    ),
)
FIRST_QA_SEED_MACHINE = Machine(
    name="first_qa_seed",
    states=("unseeded", "seeded", "marker_unreadable"),
    initial="unseeded",
    terminal=("seeded",),
    table=(
        ("unseeded", "seed", "seeded"),
        ("marker_unreadable", "seed", "seeded"),
    ),
)
assert_terminal_states_have_no_outgoing(ADOPTION_SESSION_MACHINE)
assert_terminal_states_have_no_outgoing(FIRST_QA_SEED_MACHINE)


def adoption_session_transition(current: str, event: str) -> str:
    """Apply one session event; raises ``IllegalTransition`` when illegal."""
    return ADOPTION_SESSION_MACHINE.next(current, event)


def first_qa_seed_transition(current: str, event: str) -> str:
    """Apply one first-Q&A seed event; raises ``IllegalTransition`` when illegal."""
    return FIRST_QA_SEED_MACHINE.next(current, event)


def _session_state_from_payload(data: dict[str, Any] | None) -> str:
    if not data:
        return "absent"
    if data.get("finished_at"):
        return "completed"
    if data.get("started_at"):
        return "active"
    return "absent"


def _load_session_marker_path(marker: Path) -> tuple[str, dict[str, Any] | None]:
    if not marker.is_file():
        return "absent", None
    try:
        raw = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "marker_unreadable", None
    if not isinstance(raw, dict):
        return "marker_unreadable", None
    return _session_state_from_payload(raw), raw


def _load_session_marker(root: Path) -> tuple[str, dict[str, Any] | None]:
    return _load_session_marker_path(root / _SESSION_MARKER)


def _first_qa_state_from_payload(data: dict[str, Any] | None) -> str:
    if not data:
        return "unseeded"
    if data.get("seeded") is True:
        return "seeded"
    return "unseeded"


def _load_first_qa_marker_path(marker: Path) -> tuple[str, dict[str, Any] | None]:
    if not marker.is_file():
        return "unseeded", None
    try:
        raw = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "marker_unreadable", None
    if not isinstance(raw, dict):
        return "marker_unreadable", None
    return _first_qa_state_from_payload(raw), raw


def _load_first_qa_marker(root: Path) -> tuple[str, dict[str, Any] | None]:
    return _load_first_qa_marker_path(root / _FIRST_QA_MARKER)


def derive_adoption_readiness_phase(
    *,
    plate_ok: bool,
    core_ready: bool,
    first_qa_seeded: bool,
) -> str:
    """Read-only readiness tier used internally (#1396); mirrors assess_adoption_readiness."""
    if not plate_ok:
        return "missing_plate"
    if not core_ready:
        return "core_incomplete"
    if not first_qa_seeded:
        return "core_ready_unseeded"
    return "core_ready_seeded"


def _atomic_write_json_marker(path: Path, payload: dict[str, Any]) -> None:
    """Atomically persist adoption markers with a unique temp file (#1396 review)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=f"{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _runner_succeeded(result: Any) -> bool:
    if isinstance(result, dict):
        if result.get("ok") is False:
            return False
        if result.get("error"):
            return False
    return True


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        # Support trailing Z
        t = str(ts).strip().replace("Z", "+00:00")
        return datetime.fromisoformat(t)
    except ValueError:
        return None


def _check(
    *,
    check_id: str,
    title: str,
    ok: bool,
    minutes: int,
    fix_command: str,
    detail: str = "",
) -> dict[str, Any]:
    return {
        "id": check_id,
        "title": title,
        "ok": ok,
        "minutes_if_missing": minutes if not ok else 0,
        "fix_command": fix_command if not ok else "",
        "detail": detail,
    }


def assess_adoption_readiness(
    repo_root: str | Path | None = None,
    *,
    include_optional: bool = True,
    github_repo: str | None = None,
) -> dict[str, Any]:
    """Assess local checkout against #633 adoption criteria (status only).

    Returns checklist, estimated minutes remaining, next_command, and TUI payload.
    """
    root = Path(repo_root or ".").resolve()
    checks: list[dict[str, Any]] = []

    plate = root / ".plate"
    plate_ok = plate.is_file() or (plate.is_dir() and any(plate.iterdir()))
    checks.append(
        _check(
            check_id="plate_config",
            title=".plate config present",
            ok=plate_ok,
            minutes=5,
            fix_command=(
                "gh plate import-payload --apply --strategy conservative  # seeds .plate; "
                "or gh plate config init --apply"
            ),
            detail=str(plate.relative_to(root)) if plate_ok else "missing",
        )
    )

    agents = root / "AGENTS.md"
    checks.append(
        _check(
            check_id="agents_md",
            title="AGENTS.md present",
            ok=agents.is_file(),
            minutes=3,
            fix_command="gh plate import-payload --dry-run --strategy conservative --json",
            detail="AGENTS.md" if agents.is_file() else "missing",
        )
    )

    _goals_path, goals_rel, goals_ok = resolve_local_goals_wiki(root)
    checks.append(
        _check(
            check_id="goals_wiki",
            title=f"{goals_rel} present",
            ok=goals_ok,
            minutes=4,
            fix_command="gh plate bootstrap --adopt --apply  # seeds Goals when wiki enabled",
            detail=goals_rel if goals_ok else "missing",
        )
    )

    releases = root / ".agentic" / "releases"
    unreleased = releases / "unreleased"
    agentic_ok = releases.is_dir() and (unreleased.is_dir() or any(releases.glob("v*")))
    checks.append(
        _check(
            check_id="agentic_releases",
            title=".agentic/releases layout present",
            ok=agentic_ok,
            minutes=3,
            fix_command="gh plate import-payload --apply --strategy conservative",
            detail=".agentic/releases" if agentic_ok else "missing",
        )
    )

    labels = root / ".github" / "labels.yml"
    plate_ci = root / ".github" / "workflows" / "plate-ci.yml"
    ci_any = list((root / ".github" / "workflows").glob("*.yml")) if (root / ".github" / "workflows").is_dir() else []
    process_ok = labels.is_file() or plate_ci.is_file() or any(
        "plate" in p.name.lower() for p in ci_any
    )
    checks.append(
        _check(
            check_id="github_process",
            title="GitHub labels or plate workflow present",
            ok=process_ok,
            minutes=5,
            fix_command="gh plate import-payload --apply --strategy conservative; gh plate bootstrap --adopt --apply",
            detail="labels/workflows" if process_ok else "missing",
        )
    )

    if include_optional:
        spec = root / "SPEC.md"
        checks.append(
            _check(
                check_id="spec_md",
                title="SPEC.md present (optional)",
                ok=spec.is_file(),
                minutes=2,
                fix_command="gh plate import-payload --dry-run  # review SPEC conflict",
                detail="SPEC.md" if spec.is_file() else "optional missing",
            )
        )
        current = root / "CURRENT.md"
        checks.append(
            _check(
                check_id="current_md",
                title="CURRENT.md present (optional index)",
                ok=current.is_file(),
                minutes=1,
                fix_command="gh plate import-payload --apply  # seeds CURRENT.md when absent (#618)",
                detail="CURRENT.md" if current.is_file() else "optional missing",
            )
        )

    failed = [c for c in checks if not c["ok"]]
    # Optional failures do not block "core ready" or inflate hard budget the same way
    core_failed = [c for c in failed if c["id"] not in ("spec_md", "current_md")]
    est = sum(int(c["minutes_if_missing"]) for c in core_failed)
    optional_est = sum(
        int(c["minutes_if_missing"]) for c in failed if c["id"] in ("spec_md", "current_md")
    )

    core_ready = len(core_failed) == 0
    first_qa = first_qa_seed_status(root)
    # Same apply routing as plan_first_qa_seed dry-run (#1001): do not re-plan forever.
    first_qa_apply_cmd = "gh plate adopt --first-qa-plan --apply-first-qa --json"

    if not plate_ok:
        next_cmd = "gh plate import-payload --dry-run --strategy conservative --json"
    elif core_failed:
        next_cmd = bootstrap_adopt_apply_command(github_repo, repo_root=root)
    elif core_ready and not first_qa.get("seeded"):
        next_cmd = first_qa_apply_cmd
    else:
        next_cmd = "gh plate health && gh plate feed --json"

    next_steps: list[str] = []
    if not plate_ok or not agents.is_file() or not agentic_ok:
        next_steps.append(
            "1. Local payload: gh plate import-payload --dry-run --strategy conservative"
        )
        next_steps.append(
            "2. Apply payload: gh plate import-payload --apply --strategy conservative"
        )
    if not plate_ok or not goals_ok or not process_ok:
        next_steps.append(
            "3. GitHub baseline: gh plate bootstrap --adopt --apply (labels/wiki/.plate)"
        )
    next_steps.append(f"4. Verify: gh plate health; write mission text in {goals_rel}")
    if core_ready and not first_qa.get("seeded"):
        next_steps.append(
            "5. First Q&A seed: "
            f"{first_qa_apply_cmd} "
            "(injectable runner required for live issue create; #949/#1001)"
        )
    else:
        next_steps.append("5. First Q&A: gh plate feed / gh plate plan (product planning)")

    within_30 = est <= 30

    ask = {
        "question": (
            "Adoption readiness: continue under-30m PLATE onboarding?"
            if not core_ready
            else (
                "Core adoption ready — seed first Q&A Questions?"
                if not first_qa.get("seeded")
                else "Core adoption + first Q&A seeded — open feed / product planning?"
            )
        ),
        "options": (
            [
                {"label": "Import payload dry-run", "description": next_cmd},
                {"label": "Bootstrap --adopt", "description": "GitHub-side baseline"},
                {"label": "Open adoption guide", "description": "docs/migration/adoption-guide.md"},
                {"label": "Defer", "description": "Leave status report only"},
            ]
            if not core_ready
            else (
                [
                    {
                        "label": "First Q&A apply seed",
                        "description": first_qa_apply_cmd,
                    },
                    {"label": "Open feed", "description": "gh plate feed --json"},
                    {"label": "Health only", "description": "gh plate health"},
                ]
                if not first_qa.get("seeded")
                else [
                    {"label": "Open feed", "description": "gh plate feed --json"},
                    {"label": "Start product plan", "description": "gh plate plan"},
                    {"label": "Health only", "description": "gh plate health"},
                ]
            )
        ),
    }

    return {
        "ok": True,
        "repo_root": str(root),
        "core_ready": core_ready,
        "first_qa": first_qa,
        "checks": checks,
        "passed": sum(1 for c in checks if c["ok"]),
        "failed": len(failed),
        "core_failed": len(core_failed),
        "estimated_minutes_remaining": est,
        "optional_minutes_remaining": optional_est,
        "within_30m_budget": within_30,
        "target_minutes": 30,
        "next_command": next_cmd,
        "next_steps": next_steps,
        "ask_user_question": ask,
        "guide": "docs/migration/adoption-guide.md",
        "related_issues": ["#935", "#949", "#633", "#619", "#616", "#654"],
        "note": (
            "Status only — does not apply import/bootstrap/seed. "
            "Human/agent executes next_command."
        ),
    }


def first_qa_seed_status(repo_root: str | Path | None = None) -> dict[str, Any]:
    """Offline status of first Q&A seed marker (#949 / #1396)."""
    root = Path(repo_root or ".").resolve()
    marker = root / _FIRST_QA_MARKER
    state, data = _load_first_qa_marker(root)
    if state == "marker_unreadable":
        return {
            "seeded": False,
            "state": state,
            "marker_path": str(marker),
            "count": 0,
            "titles": [],
            "error": "marker_unreadable",
        }
    if state == "unseeded":
        titles = list((data or {}).get("titles") or []) if data else []
        suspected = len(titles) >= 3
        out: dict[str, Any] = {
            "seeded": False,
            "state": state,
            "marker_path": str(marker),
            "count": int((data or {}).get("count") or len(titles)),
            "titles": titles,
        }
        if suspected:
            out["suspected_seeded"] = True
        if data:
            out["applied_at"] = data.get("applied_at")
            out["mode"] = data.get("mode")
        return out
    titles = list(data.get("titles") or []) if data else []
    return {
        "seeded": True,
        "state": state,
        "marker_path": str(marker),
        "count": int(data.get("count") or len(titles)) if data else 0,
        "titles": titles,
        "applied_at": (data or {}).get("applied_at"),
        "mode": (data or {}).get("mode"),
    }


def write_first_qa_seed_marker(
    repo_root: str | Path | None = None,
    *,
    titles: list[str] | None = None,
    mode: str = "manual",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write offline first Q&A seed marker (#949/#951). Idempotent overwrite.

    Used by plan_first_qa_seed apply and bootstrap apply after seeding Questions.
    """
    root = Path(repo_root or ".").resolve()
    marker = root / _FIRST_QA_MARKER
    title_list = list(titles) if titles is not None else [q["title"] for q in STARTER_QUESTIONS]
    payload: dict[str, Any] = {
        "seeded": True,
        "count": len(title_list),
        "titles": title_list,
        "mode": mode,
    }
    if extra:
        payload.update(extra)
    with file_lock(marker):
        prior_state, _prior = _load_first_qa_marker_path(marker)
        if prior_state != "seeded":
            try:
                first_qa_seed_transition(prior_state, "seed")
            except IllegalTransition as exc:
                return {
                    "ok": False,
                    "marker_path": str(marker),
                    "error": "illegal_transition",
                    "detail": str(exc),
                    "state": prior_state,
                    "seeded": False,
                }
        try:
            _atomic_write_json_marker(marker, payload)
        except OSError as exc:
            return {
                "ok": False,
                "marker_path": str(marker),
                "error": str(exc),
                "seeded": False,
            }
    return {
        "ok": True,
        "marker_path": str(marker),
        "seeded": True,
        "state": "seeded",
        "count": len(title_list),
        "titles": title_list,
        "mode": mode,
    }


def plan_first_qa_seed(
    repo_root: str | Path | None = None,
    *,
    apply: bool = False,
    force: bool = False,
    runner: Callable[[dict[str, Any]], Any] | None = None,
    questions: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Plan (and optionally apply via runner) first Q&A seed after adoption (#949).

    Dry-run by default. Does not call GitHub unless an injectable ``runner`` is
    provided with ``apply=True``. Writes local marker only when apply succeeds
    or when apply with runner returns ok / when dry-run writes nothing.
    """
    root = Path(repo_root or ".").resolve()
    status = first_qa_seed_status(root)
    catalog = list(questions or STARTER_QUESTIONS)
    gh_argv_list: list[list[str]] = []
    for q in catalog:
        gh_argv_list.append(
            [
                "gh",
                "issue",
                "create",
                "--title",
                q["title"],
                "--body",
                q["body"],
                "--label",
                "Question",
            ]
        )

    # After dry-run, agents must not re-plan forever (#1001): point at apply.
    apply_cmd = "gh plate adopt --first-qa-plan --apply-first-qa --json"
    plan: dict[str, Any] = {
        "ok": True,
        "mode": "dry_run",
        "repo_root": str(root),
        "already_seeded": bool(status.get("seeded")),
        "questions": catalog,
        "count": len(catalog),
        "gh_argv_list": gh_argv_list,
        "marker_path": str(root / _FIRST_QA_MARKER),
        "auto_apply": False,
        "applied": False,
        "related_issues": ["#949", "#633", "#935", "#654", "#1000", "#1001"],
        "next_command": (
            "gh plate feed --json" if status.get("seeded") else apply_cmd
        ),
        "note": (
            "Already seeded (local marker); no-op."
            if status.get("seeded")
            else (
                "Dry-run plan only — no GitHub issue create. "
                "Next: apply with injectable runner "
                f"(`{apply_cmd}`); CLI alone cannot open issues (#949/#1001)."
            )
        ),
        "ask_user_question": {
            "question": "Seed 3 starter Curiosity Questions for first Q&A?",
            "options": [
                {
                    "label": "Apply seed via runner",
                    "description": apply_cmd,
                },
                {"label": "Plan only", "description": "Keep dry-run artifact"},
                {"label": "Open feed without seed", "description": "gh plate feed --json"},
            ],
        },
    }

    if status.get("seeded"):
        plan["mode"] = "already_seeded"
        return plan

    if not apply:
        return plan

    if status.get("suspected_seeded") and not force:
        plan["ok"] = False
        plan["mode"] = "apply"
        plan["error"] = "suspected_seeded_requires_force"
        plan["applied"] = False
        plan["note"] = (
            "Offline marker suggests prior seeding (titles without seeded:true). "
            "Pass force=true to apply after verifying GitHub state."
        )
        return plan

    # Live apply path
    plan["mode"] = "apply"
    if runner is None:
        plan["ok"] = False
        plan["error"] = "runner_required"
        plan["next_command"] = apply_cmd
        plan["note"] = (
            "Live seed requires injectable runner(plan); "
            "CLI/MCP never create GitHub issues alone (#949). "
            f"Re-run with runner: `{apply_cmd}` (or create Questions via gh_argv_list)."
        )
        return plan

    try:
        result = runner(plan)
    except Exception as exc:  # noqa: BLE001
        plan["ok"] = False
        plan["error"] = str(exc)
        plan["note"] = "Runner failed during first Q&A seed apply."
        return plan

    if not _runner_succeeded(result):
        plan["ok"] = False
        plan["error"] = "runner_failed"
        plan["runner_result"] = result
        plan["note"] = "Runner returned failure; first Q&A seed marker not written."
        return plan

    marker_out = write_first_qa_seed_marker(
        root,
        titles=[q["title"] for q in catalog],
        mode="apply",
        extra={
            "runner_result": result
            if isinstance(result, (dict, list, str, int, float, bool, type(None)))
            else str(result),
        },
    )
    if not marker_out.get("ok"):
        plan["ok"] = False
        plan["applied"] = False
        plan["error"] = marker_out.get("error") or "marker_write_failed"
        plan["note"] = "Runner succeeded but local first Q&A seed marker write failed."
        return plan
    plan["applied"] = True
    plan["runner_result"] = result
    plan["already_seeded"] = True
    plan["next_command"] = "gh plate feed --json"
    plan["note"] = "Seed applied via runner; local marker written. Open feed for first Q&A."
    return plan


def adoption_session_status(repo_root: str | Path | None = None) -> dict[str, Any]:
    """Read offline adoption session timer (#955)."""
    root = Path(repo_root or ".").resolve()
    marker = root / _SESSION_MARKER
    readiness = None
    try:
        readiness = assess_adoption_readiness(root, include_optional=False)
    except Exception as exc:  # noqa: BLE001
        readiness = {"ok": False, "error": str(exc)}

    base: dict[str, Any] = {
        "ok": True,
        "repo_root": str(root),
        "marker_path": str(marker),
        "active": False,
        "completed": False,
        "target_minutes": _TARGET_MINUTES,
        "related_issues": ["#955", "#633", "#935", "#654"],
    }
    if readiness and readiness.get("ok"):
        base["core_ready"] = readiness.get("core_ready")
        base["first_qa_seeded"] = (readiness.get("first_qa") or {}).get("seeded")
        base["estimated_minutes_remaining"] = readiness.get("estimated_minutes_remaining")

    state, data = _load_session_marker_path(marker)
    if state == "absent":
        base["session_state"] = state
        base["note"] = "No adoption session started. Use gh plate adopt --start-session."
        base["next_command"] = "gh plate adopt --start-session --json"
        return base

    if state == "marker_unreadable":
        base["ok"] = False
        base["error"] = "marker_unreadable"
        base["session_state"] = state
        base["note"] = "Session marker unreadable."
        base["next_command"] = "gh plate adopt --start-session --force --json"
        return base

    assert data is not None
    base["session_state"] = state
    started = data.get("started_at")
    finished = data.get("finished_at")
    base["started_at"] = started
    base["finished_at"] = finished
    base["active"] = bool(started) and not finished
    base["completed"] = bool(finished)
    if data.get("duration_minutes") is not None:
        base["duration_minutes"] = data.get("duration_minutes")
    if data.get("within_30m") is not None:
        base["within_30m"] = data.get("within_30m")
    base["session"] = data

    if base["active"]:
        start_dt = _parse_iso(str(started) if started else None)
        if start_dt:
            elapsed = (datetime.now(timezone.utc) - start_dt.astimezone(timezone.utc)).total_seconds() / 60.0
            base["elapsed_minutes"] = round(elapsed, 2)
            base["within_30m_so_far"] = elapsed <= _TARGET_MINUTES
        base["next_command"] = "gh plate adopt --complete-session --json"
        base["note"] = "Adoption session in progress; complete when core_ready + first_qa seeded."
    elif base["completed"]:
        base["next_command"] = "gh plate feed --json"
        base["note"] = (
            f"Session complete duration_minutes={base.get('duration_minutes')} "
            f"within_30m={base.get('within_30m')}."
        )
    return base


def start_adoption_session(
    repo_root: str | Path | None = None,
    *,
    force: bool = False,
    now_iso: str | None = None,
) -> dict[str, Any]:
    """Start local adoption wall-clock session (#955 / #1396). No network."""
    root = Path(repo_root or ".").resolve()
    marker = root / _SESSION_MARKER
    started_at = now_iso or _utc_now_iso()

    with file_lock(marker):
        state, existing = _load_session_marker_path(marker)

        if state == "marker_unreadable" and not force:
            return {
                "ok": False,
                "started": False,
                "error": "marker_unreadable",
                "session_state": state,
                "repo_root": str(root),
                "marker_path": str(marker),
                "next_command": "gh plate adopt --start-session --force --json",
                "note": "Session marker unreadable; pass force=true to overwrite.",
                "related_issues": ["#955", "#633", "#1396"],
            }

        if state == "active" and not force:
            return {
                "ok": True,
                "started": False,
                "already_active": True,
                "session_state": state,
                "repo_root": str(root),
                "marker_path": str(marker),
                "started_at": (existing or {}).get("started_at"),
                "note": "Session already active; pass force=true to restart.",
                "next_command": "gh plate adopt --session-status --json",
                "related_issues": ["#955", "#633", "#1396"],
            }

        if state == "completed" and not force:
            return {
                "ok": False,
                "started": False,
                "error": "session_completed_restart_requires_force",
                "session_state": state,
                "repo_root": str(root),
                "marker_path": str(marker),
                "started_at": (existing or {}).get("started_at"),
                "finished_at": (existing or {}).get("finished_at"),
                "note": "Session already completed; pass force=true to start a new timer.",
                "next_command": "gh plate adopt --start-session --force --json",
                "related_issues": ["#955", "#633", "#1396"],
            }

        if state == "marker_unreadable":
            transition_from = "absent"
        elif state == "completed" and force:
            transition_from = None
        else:
            transition_from = state
        event = "force_start" if state == "active" and force else "start"
        if transition_from is not None:
            try:
                adoption_session_transition(transition_from, event)
            except IllegalTransition as exc:
                return {
                    "ok": False,
                    "started": False,
                    "error": "illegal_transition",
                    "detail": str(exc),
                    "session_state": state,
                    "repo_root": str(root),
                    "marker_path": str(marker),
                }

        start_history: list[dict[str, Any]] = []
        history_note: str | None = None
        if existing:
            start_history = list(existing.get("start_history") or [])
        elif state == "marker_unreadable":
            history_note = "prior_history_lost_unreadable_marker"

        if force and existing and existing.get("started_at"):
            start_history.append(
                {
                    "started_at": existing.get("started_at"),
                    "finished_at": existing.get("finished_at"),
                    "duration_minutes": existing.get("duration_minutes"),
                }
            )

        payload: dict[str, Any] = {
            "started_at": started_at,
            "finished_at": None,
            "target_minutes": _TARGET_MINUTES,
            "mode": "force_start" if event == "force_start" else "start",
            "session_state": "active",
        }
        if start_history:
            payload["start_history"] = start_history
        if history_note:
            payload["start_history_note"] = history_note
        try:
            _atomic_write_json_marker(marker, payload)
        except OSError as exc:
            return {
                "ok": False,
                "started": False,
                "error": str(exc),
                "repo_root": str(root),
                "marker_path": str(marker),
            }

    readiness = assess_adoption_readiness(root, include_optional=False)
    return {
        "ok": True,
        "started": True,
        "already_active": False,
        "session_state": "active",
        "repo_root": str(root),
        "marker_path": str(marker),
        "started_at": started_at,
        "target_minutes": _TARGET_MINUTES,
        "core_ready": readiness.get("core_ready"),
        "first_qa_seeded": (readiness.get("first_qa") or {}).get("seeded"),
        "next_command": readiness.get("next_command") or "gh plate adopt --json",
        "note": (
            "Adoption session started. Run import-payload/bootstrap/first-qa, "
            "then gh plate adopt --complete-session --json (#955)."
        ),
        "related_issues": ["#955", "#633", "#935", "#654", "#1396"],
        "ask_user_question": {
            "question": "Adoption session started — continue under-30m onboarding?",
            "options": [
                {"label": "Show readiness", "description": "gh plate adopt --json"},
                {"label": "Import payload dry-run", "description": "gh plate import-payload --dry-run --json"},
                {"label": "Complete session later", "description": "gh plate adopt --complete-session"},
            ],
        },
    }


# Align with plan_first_qa_seed dry-run next_command (#1001 / #1002): after plan,
# agents must not re-plan forever — point at apply (runner still required).
_FIRST_QA_APPLY_CMD = "gh plate adopt --first-qa-plan --apply-first-qa --json"


def _session_complete_next_command(
    *,
    core_ready: bool,
    first_qa_seeded: bool,
    readiness: dict[str, Any] | None = None,
) -> str:
    """Single next CLI after session complete (#1003 / #955).

    Prefer residual adoption work over jumping straight to feed when first Q&A
    is still unseeded (under-30m path integrity). When core is ready and first
    Q&A is unseeded, route to the **apply** path (same as #1002 dry-run
    next_command), not a circular re-plan of ``--first-qa-plan`` alone.
    """
    if not core_ready:
        return str((readiness or {}).get("next_command") or "gh plate adopt --json")
    if not first_qa_seeded:
        return _FIRST_QA_APPLY_CMD
    return "gh plate feed --json"


def complete_adoption_session(
    repo_root: str | Path | None = None,
    *,
    now_iso: str | None = None,
    require_core_ready: bool = False,
) -> dict[str, Any]:
    """Complete adoption session and record duration vs 30m budget (#955 / #1396)."""
    root = Path(repo_root or ".").resolve()
    marker = root / _SESSION_MARKER
    finished_at = now_iso or _utc_now_iso()
    readiness = assess_adoption_readiness(root, include_optional=False)
    core_ready_live = bool(readiness.get("core_ready"))
    first_qa_live = bool((readiness.get("first_qa") or {}).get("seeded"))

    with file_lock(marker):
        state, data = _load_session_marker_path(marker)

        if state == "absent" or (data is not None and not data.get("started_at")):
            return {
                "ok": False,
                "completed": False,
                "error": "no_session",
                "session_state": "absent" if state == "absent" else state,
                "repo_root": str(root),
                "marker_path": str(marker),
                "next_command": "gh plate adopt --start-session --json",
                "note": "No session to complete. Start with gh plate adopt --start-session.",
                "related_issues": ["#955", "#633", "#1003", "#1396"],
            }

        if state == "marker_unreadable":
            return {
                "ok": False,
                "completed": False,
                "error": "marker_unreadable",
                "session_state": state,
                "repo_root": str(root),
                "marker_path": str(marker),
                "next_command": "gh plate adopt --start-session --force --json",
                "related_issues": ["#955", "#633", "#1396"],
            }

        assert data is not None

        if state == "completed":
            if now_iso:
                return {
                    "ok": False,
                    "completed": False,
                    "error": "illegal_transition",
                    "session_state": state,
                    "repo_root": str(root),
                    "marker_path": str(marker),
                    "note": "Session already completed; cannot re-complete with an explicit timestamp.",
                    "related_issues": ["#1396"],
                }
            core_ready = bool(data.get("core_ready"))
            first_qa = bool(data.get("first_qa_seeded"))
            live_readiness: dict[str, Any] | None = None
            if not core_ready:
                core_ready = core_ready_live
                first_qa = first_qa_live
                live_readiness = readiness
            return {
                "ok": True,
                "completed": True,
                "already_completed": True,
                "session_state": state,
                "repo_root": str(root),
                "marker_path": str(marker),
                "started_at": data.get("started_at"),
                "finished_at": data.get("finished_at"),
                "duration_minutes": data.get("duration_minutes"),
                "within_30m": data.get("within_30m"),
                "core_ready": core_ready,
                "first_qa_seeded": first_qa,
                "next_command": _session_complete_next_command(
                    core_ready=core_ready,
                    first_qa_seeded=first_qa,
                    readiness=live_readiness,
                ),
                "note": "Session already completed.",
                "session": data,
                "related_issues": ["#955", "#633", "#1003", "#1396"],
            }

        if state != "active":
            return {
                "ok": False,
                "completed": False,
                "error": "illegal_transition",
                "session_state": state,
                "repo_root": str(root),
                "marker_path": str(marker),
                "note": f"Cannot complete session from state {state!r}.",
                "related_issues": ["#1396"],
            }

        try:
            adoption_session_transition(state, "complete")
        except IllegalTransition as exc:
            return {
                "ok": False,
                "completed": False,
                "error": "illegal_transition",
                "detail": str(exc),
                "session_state": state,
                "repo_root": str(root),
                "marker_path": str(marker),
            }

        started_at = data.get("started_at")
        start_dt = _parse_iso(str(started_at) if started_at else None)
        end_dt = _parse_iso(finished_at) or datetime.now(timezone.utc)
        if start_dt is None:
            return {
                "ok": False,
                "completed": False,
                "error": "no_session",
                "session_state": state,
                "repo_root": str(root),
                "session": data,
            }

        duration = (
            end_dt.astimezone(timezone.utc) - start_dt.astimezone(timezone.utc)
        ).total_seconds() / 60.0
        duration_minutes = round(duration, 2)
        within = duration_minutes <= _TARGET_MINUTES

        if require_core_ready and not core_ready_live:
            return {
                "ok": False,
                "completed": False,
                "error": "core_not_ready",
                "session_state": "active",
                "repo_root": str(root),
                "core_ready": core_ready_live,
                "first_qa_seeded": first_qa_live,
                "elapsed_minutes": duration_minutes,
                "next_command": _session_complete_next_command(
                    core_ready=core_ready_live,
                    first_qa_seeded=first_qa_live,
                    readiness=readiness,
                ),
                "note": "Session not completed: core_ready is false (require_core_ready).",
                "related_issues": ["#955", "#633", "#1003", "#1396"],
            }

        payload = {
            "started_at": started_at,
            "finished_at": finished_at,
            "duration_minutes": duration_minutes,
            "within_30m": within,
            "target_minutes": _TARGET_MINUTES,
            "core_ready": core_ready_live,
            "first_qa_seeded": first_qa_live,
            "mode": "complete",
            "session_state": "completed",
        }
        if data.get("start_history"):
            payload["start_history"] = data["start_history"]
        if data.get("start_history_note"):
            payload["start_history_note"] = data["start_history_note"]
        try:
            _atomic_write_json_marker(marker, payload)
        except OSError as exc:
            return {
                "ok": False,
                "completed": False,
                "error": str(exc),
                "repo_root": str(root),
            }

    next_cmd = _session_complete_next_command(
        core_ready=core_ready_live,
        first_qa_seeded=first_qa_live,
        readiness=readiness,
    )
    return {
        "ok": True,
        "completed": True,
        "already_completed": False,
        "session_state": "completed",
        "repo_root": str(root),
        "marker_path": str(marker),
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_minutes": duration_minutes,
        "within_30m": within,
        "target_minutes": _TARGET_MINUTES,
        "core_ready": core_ready_live,
        "first_qa_seeded": first_qa_live,
        "session": payload,
        "next_command": next_cmd,
        "note": (
            f"Adoption session complete in {duration_minutes}m "
            f"(target {_TARGET_MINUTES}m, within_30m={within}). "
            f"Next: `{next_cmd}` (#1003)."
        ),
        "related_issues": ["#955", "#633", "#935", "#654", "#1000", "#1003", "#1396"],
        "ask_user_question": {
            "question": f"Adoption finished in {duration_minutes}m (within_30m={within}). Next?",
            "options": [
                {"label": "Do next_command", "description": next_cmd},
                {"label": "Open feed", "description": "gh plate feed --json"},
                {"label": "Health", "description": "gh plate health --json"},
                {"label": "Start new session", "description": "gh plate adopt --start-session --force"},
            ],
        },
    }
