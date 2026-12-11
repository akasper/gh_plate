"""Autonomous stub issue authoring + refinement lifecycle (#637).

Author and refine stubbed Issues of all PLATE types from Q&A/signals:
Release | Feature | Bug | Epic | Design | Research | Question | Task

Local durable drafts under .agentic/stubs/ before GitHub create.
Labels: type + status:stub + need:refinement (and optional area/risk).
Does not replace type-specific helpers (create_task, plan_epic) — unifies them.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from .github_client import GhClient
from .health import resolve_repo
from .state_store import (
    CorruptStateError,
    IllegalTransition,
    Machine,
    assert_terminal_states_have_no_outgoing,
    load_strict,
    locked_json,
)

STUBS_DIR = Path(".agentic/stubs")
DRAFTS_FILE = "drafts.json"
MARKER_BEGIN = "<!-- PLATE-STUB:BEGIN -->"
MARKER_END = "<!-- PLATE-STUB:END -->"

STUB_DRAFT_STATUS_DOC = "draft | refining | ready | pending_create | created"

_CREATE_LEASE_SECONDS = 120
_CREATE_POST_TIMEOUT_SEC = 60
_RESUME_SINCE_MARGIN = timedelta(minutes=10)
_RESUME_LIST_PER_PAGE = 100
_RESUME_LIST_MAX_PAGES = 10
_CREATE_AMBIGUOUS_META = "create_ambiguous_failure"
_RESUME_LIST_CAP_ERROR = (
    "resume list page cap reached without matching draft id; not posting"
)
_ABANDON_FORCE_HINT = (
    "ambiguous pending_create: no matching issue found after full list scan; "
    "the issue may still exist on GitHub — link via resume create or use "
    "forced abandon (gh plate stub --abandon <id> --force)"
)

STUB_DRAFT_MACHINE = Machine(
    "stub_draft",
    states=("draft", "refining", "ready", "pending_create", "created"),
    initial="draft",
    terminal=("created",),
    table=(
        ("draft", "refine", "refining"),
        ("refining", "refine", "refining"),
        ("ready", "refine", "refining"),
        ("draft", "mark_ready", "ready"),
        ("refining", "mark_ready", "ready"),
        ("ready", "mark_ready", "ready"),
        ("draft", "begin_create", "pending_create"),
        ("ready", "begin_create", "pending_create"),
        ("refining", "begin_create", "pending_create"),
        ("pending_create", "create_ok", "created"),
        ("pending_create", "create_failed_to_draft", "draft"),
        ("pending_create", "create_failed_to_ready", "ready"),
        ("pending_create", "create_failed_to_refining", "refining"),
    ),
)
assert_terminal_states_have_no_outgoing(STUB_DRAFT_MACHINE)


def stub_draft_transition(current: str, event: str) -> str:
    """Apply one explicit stub-draft event; raises ``IllegalTransition`` when illegal."""
    return STUB_DRAFT_MACHINE.next(current, event)


def stub_draft_reachable_states() -> set[str]:
    """States reachable from ``draft`` via the transition table (includes initial)."""
    reachable = {STUB_DRAFT_MACHINE.initial}
    changed = True
    while changed:
        changed = False
        for (from_state, _event), to_state in STUB_DRAFT_MACHINE.table.items():
            if from_state in reachable and to_state not in reachable:
                reachable.add(to_state)
                changed = True
    return reachable

ISSUE_TYPES = (
    "Feature",
    "Bug",
    "Epic",
    "Release",
    "Research",
    "Design",
    "Question",
    "Task",
    "Hardening",
)

# Intent keywords → type
_TYPE_HINTS: list[tuple[str, re.Pattern[str]]] = [
    ("Bug", re.compile(r"\b(bug|broken|fail|error|regression|crash|fix)\b", re.I)),
    ("Epic", re.compile(r"\b(epic|roadmap|theme|initiative|program)\b", re.I)),
    ("Release", re.compile(r"\b(release|semver|cut v|ship v|version)\b", re.I)),
    ("Research", re.compile(r"\b(research|investigate|spike|survey|benchmark)\b", re.I)),
    ("Design", re.compile(r"\b(design|wireframe|ux|ui|architecture diagram)\b", re.I)),
    ("Question", re.compile(r"\b(should we|how (do|should)|what if|decide|question)\b", re.I)),
    ("Task", re.compile(r"\b(human (only|action)|credential|manual|task:)\b", re.I)),
    ("Hardening", re.compile(r"\b(harden|hardening|flaky|reliab\w*|isolation|safety|test coverage)\b", re.I)),
    ("Feature", re.compile(r"\b(feature|add|support|implement|enable|build)\b", re.I)),
]


@dataclass
class StubDraft:
    """Local stub draft before/after GitHub create."""

    id: str
    issue_type: str
    title: str
    body: str
    labels: list[str] = field(default_factory=list)
    status: str = "draft"  # draft | refining | ready | pending_create | created
    acceptance_criteria: list[str] = field(default_factory=list)
    parent_epic: str | int | None = None
    milestone: str | int | None = None
    related_links: list[str] = field(default_factory=list)
    source: str = "qa"  # qa | signal | monitor | agent | human
    github_number: int | None = None
    github_url: str | None = None
    refinement_notes: list[str] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StubDraft":
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _store_path(base: Path | None = None) -> Path:
    d = base or STUBS_DIR
    if d.name == DRAFTS_FILE:
        return d
    return d / DRAFTS_FILE


def _empty_store() -> dict[str, Any]:
    return {"version": 1, "drafts": []}


def _load(base: Path | None = None) -> dict[str, Any]:
    path = _store_path(base)
    if not path.exists():
        return _empty_store()
    data = load_strict(path)
    if not isinstance(data, dict):
        raise CorruptStateError(f"expected JSON object at {path}")
    data.setdefault("version", 1)
    data.setdefault("drafts", [])
    if not isinstance(data["drafts"], list):
        data["drafts"] = []
    return data


def _find_draft_row(
    data: dict[str, Any], draft_id: str
) -> dict[str, Any] | None:
    for d in data.get("drafts") or []:
        if d.get("id") == draft_id or (
            draft_id.isdigit() and d.get("github_number") == int(draft_id)
        ):
            return d
    return None


_CREATE_DEFINITE_ROLLBACK_HTTP = frozenset({400, 401, 403, 404, 410, 422})


def _http_status_from_api_error(exc: BaseException) -> int | None:
    msg = str(exc)
    for pat in (r"\bHTTP\s+(\d{3})\b", r"\bgh:\s*HTTP\s+(\d{3})\b"):
        m = re.search(pat, msg, re.I)
        if m:
            return int(m.group(1))
    return None


def _should_rollback_pending_create(exc: BaseException) -> bool:
    """True only for definite client errors where GitHub did not create the issue."""
    code = _http_status_from_api_error(exc)
    return code in _CREATE_DEFINITE_ROLLBACK_HTTP if code is not None else False


def _is_ambiguous_create_error(exc: BaseException) -> bool:
    """Timeouts, 5xx, and non-HTTP errors may still have created the issue on GitHub."""
    code = _http_status_from_api_error(exc)
    if code is None:
        return True
    if code >= 500:
        return True
    if code in _CREATE_DEFINITE_ROLLBACK_HTTP:
        return False
    return True


def _should_rollback_after_create_attempts(
    excs: list[BaseException],
    *,
    ambiguous_prior: bool = False,
) -> bool:
    """Never roll back when any POST attempt was ambiguous (retries may hide a created issue)."""
    if ambiguous_prior:
        return False
    if not excs:
        return False
    if any(_is_ambiguous_create_error(exc) for exc in excs):
        return False
    return _should_rollback_pending_create(excs[-1])


def _parse_iso8601(ts: str) -> datetime:
    text = (ts or "").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text)


def _create_failed_event(from_status: str) -> str:
    if from_status == "ready":
        return "create_failed_to_ready"
    if from_status == "refining":
        return "create_failed_to_refining"
    return "create_failed_to_draft"


def _iter_stub_marker_payloads(body: str) -> list[dict[str, Any]]:
    """Parse every PLATE-STUB marker block in ``body`` (issues may quote several)."""
    if MARKER_BEGIN not in body or MARKER_END not in body:
        return []
    pattern = re.escape(MARKER_BEGIN) + r"(.*?)" + re.escape(MARKER_END)
    payloads: list[dict[str, Any]] = []
    for chunk in re.findall(pattern, body, flags=re.DOTALL):
        text = chunk.strip()
        if not text:
            continue
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            payloads.append(parsed)
    return payloads


def _stub_marker_payload(body: str) -> dict[str, Any] | None:
    blocks = _iter_stub_marker_payloads(body)
    return blocks[-1] if blocks else None


def _issue_body_matches_draft(issue: dict[str, Any], draft_id: str) -> bool:
    for payload in _iter_stub_marker_payloads(str(issue.get("body") or "")):
        if str(payload.get("id") or "") == draft_id:
            return True
    return False


def _ensure_body_has_draft_id(row: dict[str, Any]) -> None:
    draft_id = str(row.get("id") or "")
    if not draft_id:
        return
    body = str(row.get("body") or "")
    blocks = _iter_stub_marker_payloads(body)
    if blocks and all(str(block.get("id") or "") == draft_id for block in blocks):
        return
    payload = _stub_marker_payload(body) or {}
    payload.setdefault("issue_type", row.get("issue_type"))
    payload.setdefault("title", row.get("title"))
    payload.setdefault("source", row.get("source", "qa"))
    payload["id"] = draft_id
    payload.setdefault("status", "stub")
    marker = render_stub_marker(payload)
    if MARKER_BEGIN in body and MARKER_END in body:
        body = re.sub(
            re.escape(MARKER_BEGIN) + r".*?" + re.escape(MARKER_END),
            marker.strip(),
            body,
            count=1,
            flags=re.DOTALL,
        )
    else:
        body = body.rstrip() + "\n\n" + marker
    row["body"] = body


def _clear_create_lease(meta: dict[str, Any]) -> None:
    for key in ("pending_create_owner", "pending_create_lease_until"):
        meta.pop(key, None)


def _clear_pending_create_tracking(meta: dict[str, Any]) -> None:
    _clear_create_lease(meta)
    meta.pop("pending_create_at", None)
    meta.pop(_CREATE_AMBIGUOUS_META, None)


def _primary_issue_label(labels: list[str]) -> str | None:
    for lab in labels:
        if lab in ISSUE_TYPES:
            return lab
    return None


def _github_viewer_login(gh: GhClient) -> str | None:
    try:
        user = gh.api("user", retries=1)
        if isinstance(user, dict):
            login = str(user.get("login") or "").strip()
            return login or None
    except Exception:
        return None
    return None


def _release_create_lease_if_owner(path: Path, store_id: str, owner_id: str) -> None:
    with locked_json(path, missing_factory=_empty_store) as data:
        row = _find_draft_row(data, store_id)
        if not row:
            return
        meta = row.setdefault("metadata", {})
        if str(meta.get("pending_create_owner") or "") == owner_id:
            _clear_create_lease(meta)
            row["updated_at"] = _now()


def _lease_held_by_other(meta: dict[str, Any], owner_id: str, *, now: datetime | None = None) -> bool:
    other = str(meta.get("pending_create_owner") or "")
    if not other or other == owner_id:
        return False
    until_raw = meta.get("pending_create_lease_until")
    if not until_raw:
        return False
    try:
        until = _parse_iso8601(str(until_raw))
    except ValueError:
        return False
    clock = now or datetime.now(timezone.utc)
    return until > clock


def _stamp_pending_create_lease(row: dict[str, Any], owner_id: str) -> str:
    meta = row.setdefault("metadata", {})
    if not meta.get("pending_create_at"):
        meta["pending_create_at"] = _now()
    clock = datetime.now(timezone.utc)
    meta["pending_create_owner"] = owner_id
    meta["pending_create_lease_until"] = (
        clock + timedelta(seconds=_CREATE_LEASE_SECONDS)
    ).isoformat()
    return str(meta["pending_create_at"])


def _list_issue_for_draft_resume(
    gh: GhClient,
    target: str,
    draft_id: str,
    pending_create_at: str | None,
    *,
    filter_label: str | None = None,
    creator: str | None = None,
    narrow_filters: bool = True,
) -> tuple[dict[str, Any] | None, str | None]:
    """Paginated REST list (skips PRs) and match PLATE-STUB ``id`` in the body.

    Uses ``since`` anchored at ``pending_create_at`` minus margin. Stops at page cap without
    posting when the cap is reached and no marker match was found.
    """
    since_dt = datetime.now(timezone.utc) - timedelta(hours=24)
    if pending_create_at:
        try:
            since_dt = _parse_iso8601(pending_create_at) - _RESUME_SINCE_MARGIN
        except ValueError:
            pass
    since_param = (
        since_dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    )
    viewer: str | None = None
    if narrow_filters:
        viewer = creator if creator is not None else _github_viewer_login(gh)
    for page in range(1, _RESUME_LIST_MAX_PAGES + 1):
        query = (
            f"state=all&since={quote_plus(since_param)}"
            f"&per_page={_RESUME_LIST_PER_PAGE}&page={page}"
        )
        if narrow_filters and viewer:
            query += f"&creator={quote_plus(viewer)}"
        if narrow_filters and filter_label:
            query += f"&labels={quote_plus(filter_label)}"
        endpoint = f"repos/{target}/issues?{query}"
        try:
            data = gh.api(endpoint, retries=1)
        except Exception as exc:
            return None, str(exc)
        items = data if isinstance(data, list) else []
        for it in items:
            if not isinstance(it, dict):
                continue
            if it.get("pull_request"):
                continue
            if _issue_body_matches_draft(it, draft_id):
                return it, None
        if len(items) < _RESUME_LIST_PER_PAGE:
            return None, None
    return None, _RESUME_LIST_CAP_ERROR


def _find_existing_issue_for_draft(
    gh: GhClient,
    target: str,
    draft_id: str,
    pending_create_at: str | None,
    labels: list[str],
) -> tuple[dict[str, Any] | None, str | None]:
    """Narrow list (creator + type label), then broad scan by marker id only."""
    filter_label = _primary_issue_label(labels)
    found, err = _list_issue_for_draft_resume(
        gh,
        target,
        draft_id,
        pending_create_at,
        filter_label=filter_label,
        narrow_filters=True,
    )
    if found:
        return found, None
    if err and err != _RESUME_LIST_CAP_ERROR:
        return None, err
    found_broad, err_broad = _list_issue_for_draft_resume(
        gh,
        target,
        draft_id,
        pending_create_at,
        narrow_filters=False,
    )
    if found_broad:
        return found_broad, None
    return None, err_broad or err


def render_stub_marker(payload: dict[str, Any]) -> str:
    return f"{MARKER_BEGIN}\n{json.dumps(payload, indent=2)}\n{MARKER_END}\n"


def normalize_issue_type(issue_type: str | None) -> str:
    t = (issue_type or "").strip()
    for known in ISSUE_TYPES:
        if t.lower() == known.lower():
            return known
    return "Feature"


def detect_issue_type(intent: str, *, hint: str | None = None) -> str:
    """Infer PLATE issue type from free-text intent."""
    if hint:
        return normalize_issue_type(hint)
    text = intent or ""
    for itype, pat in _TYPE_HINTS:
        if pat.search(text):
            return itype
    return "Feature"


def default_labels_for_type(issue_type: str, *, as_stub: bool = True) -> list[str]:
    itype = normalize_issue_type(issue_type)
    labels = [itype]
    if as_stub:
        labels.append("status:stub")
        labels.append("need:refinement")
    return labels


def format_stub_title(issue_type: str, title: str) -> str:
    itype = normalize_issue_type(issue_type)
    t = (title or "").strip() or "Untitled"
    # Avoid double-prefix
    if re.match(rf"^\[{itype}\]", t, re.I) or t.lower().startswith(f"[{itype.lower()}]"):
        return t
    if t.lower().startswith("[stub"):
        return t
    return f"[Stub {itype}]: {t}"


def build_stub_body(
    *,
    issue_type: str,
    title: str,
    summary: str = "",
    acceptance_criteria: list[str] | None = None,
    parent_epic: str | int | None = None,
    related_links: list[str] | None = None,
    source: str = "qa",
    draft_id: str | None = None,
    extra_sections: dict[str, str] | None = None,
) -> str:
    itype = normalize_issue_type(issue_type)
    ac = list(acceptance_criteria or [])
    if not ac:
        ac = [
            "Refine scope and acceptance criteria via Q&A",
            "Confirm type labels and parent Epic/milestone",
            "Add tests / docs expectations when ready-to-work",
        ]
    lines = [
        f"**Stub {itype}** authored for autonomous lifecycle (#637).",
        "",
        f"**Source:** {source}",
        "",
        "## Summary",
        (summary or title).strip(),
        "",
        "## Acceptance criteria",
    ]
    for a in ac:
        lines.append(f"- [ ] {a}")
    lines.append("")
    if parent_epic is not None:
        lines.append(f"**Parent Epic / milestone:** {parent_epic}")
        lines.append("")
    if related_links:
        lines.append("## Related")
        for link in related_links:
            lines.append(f"- {link}")
        lines.append("")
    if extra_sections:
        for heading, content in extra_sections.items():
            lines.append(f"## {heading}")
            lines.append(content.strip())
            lines.append("")
    # Type-specific light scaffolding
    if itype == "Question":
        lines.extend(
            [
                "## Answer signal",
                "- Decision recorded with evidence links",
                "- Follow-up issues opened if product intent changes",
                "",
            ]
        )
    elif itype == "Bug":
        lines.extend(
            [
                "## Reproduction (stub)",
                "- [ ] Steps to reproduce",
                "- [ ] Expected vs actual",
                "",
            ]
        )
    elif itype == "Task":
        lines.extend(
            [
                "## Human action required",
                "(Fill via plate_task_create fields when promoting.)",
                "",
            ]
        )
    marker_payload: dict[str, Any] = {
        "issue_type": itype,
        "title": title,
        "source": source,
        "status": "stub",
    }
    if draft_id:
        marker_payload["id"] = draft_id
    lines.append(render_stub_marker(marker_payload))
    return "\n".join(lines)


# Heuristic stub costs (#634/#637).
_STUB_AUTHOR_BASE = 2000
_STUB_CREATE_APPLY = 1500
_STUB_CREATE_DRY = 400
_STUB_AC_EACH = 80


def estimate_stub_cost(
    *,
    n_acceptance: int = 0,
    create: bool = False,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Advisory token estimate for stub author/create (#634/#637)."""
    n_ac = max(0, int(n_acceptance or 0))
    tokens = _STUB_AUTHOR_BASE + min(2000, n_ac * _STUB_AC_EACH)
    if create:
        tokens += _STUB_CREATE_DRY if dry_run else _STUB_CREATE_APPLY
    return {
        "ok": True,
        "estimated_tokens": int(tokens),
        "breakdown": {
            "author": _STUB_AUTHOR_BASE + min(2000, n_ac * _STUB_AC_EACH),
            "create": (
                (_STUB_CREATE_DRY if dry_run else _STUB_CREATE_APPLY) if create else 0
            ),
        },
        "notes": [
            "Estimate is advisory; durable spend.json + AutonomyEngine enforce hard ceilings.",
            "author_stub / create_stub_issue hydrate remaining when use_live_budget.",
        ],
    }


def _stub_budget_gate(
    *,
    n_acceptance: int = 0,
    create: bool = False,
    dry_run: bool = True,
    budget_remaining: int | None,
    use_live_budget: bool,
    budget_base_dir: Path | None = None,
) -> tuple[dict[str, Any], int | None, list[str], dict[str, Any] | None]:
    cost_est = estimate_stub_cost(
        n_acceptance=n_acceptance, create=create, dry_run=dry_run
    )
    est = int(cost_est.get("estimated_tokens") or 0)
    notes: list[str] = []
    effective = budget_remaining
    if effective is None and use_live_budget:
        try:
            from .autonomy import durable_budget_surface_pause, get_budget_snapshot

            snap = get_budget_snapshot(
                estimate_tokens=est,
                base_dir=budget_base_dir,
            )
            rem = snap.get("remaining_tokens")
            if rem is not None:
                effective = int(rem)
                notes.append(
                    f"budget hydrated: remaining_tokens={effective} "
                    f"pressure={snap.get('budget_pressure')}"
                )
            # #634/#877: hard-block on durable would_pause / critical pressure
            surface = durable_budget_surface_pause(snap)
            if surface.get("pause"):
                notes.append(surface.get("reason") or "blocked: durable budget rails")
                rem_out = (
                    int(effective)
                    if effective is not None
                    else (
                        surface.get("remaining")
                        if surface.get("remaining") is not None
                        else 0
                    )
                )
                return (
                    cost_est,
                    int(rem_out) if rem_out is not None else effective,
                    notes,
                    {
                        "ok": False,
                        "blocked": True,
                        "reason": "budget",
                        "error": (
                            f"budget: durable rails pause stub authoring "
                            f"(pressure={surface.get('pressure')} remaining={rem_out})"
                        ),
                        "cost_estimate_tokens": est,
                        "budget_remaining": int(rem_out) if rem_out is not None else 0,
                        "budget_pressure": surface.get("pressure"),
                        "would_pause_next_cycle": True,
                        "cost_estimate": cost_est,
                        "notes": notes,
                    },
                )
        except Exception as exc:
            notes.append(f"budget hydrate skipped: {exc}")
    if effective is not None and est > int(effective):
        return (
            cost_est,
            effective,
            notes,
            {
                "ok": False,
                "blocked": True,
                "reason": "budget",
                "error": f"budget: est {est} tokens exceeds remaining {effective}",
                "cost_estimate_tokens": est,
                "budget_remaining": int(effective),
                "cost_estimate": cost_est,
                "notes": notes,
            },
        )
    return cost_est, effective, notes, None


def author_stub(
    intent: str,
    *,
    issue_type: str | None = None,
    title: str | None = None,
    summary: str | None = None,
    acceptance_criteria: list[str] | None = None,
    parent_epic: str | int | None = None,
    milestone: str | int | None = None,
    related_links: list[str] | None = None,
    source: str = "qa",
    labels: list[str] | None = None,
    persist: bool = True,
    base_dir: Path | None = None,
    budget_remaining: int | None = None,
    use_live_budget: bool = True,
) -> dict[str, Any]:
    """Author a local stub draft from intent/Q&A text.

    #634: hydrate remaining from durable budget when use_live_budget; block if est exceeds remaining.
    """
    text = (intent or "").strip()
    if not text and not title:
        return {"ok": False, "error": "intent or title required"}
    ac = list(acceptance_criteria or [])
    budget_base: Path | None = None
    if base_dir is not None:
        budget_base = Path(base_dir) / "budget"
    cost_est, effective_remaining, budget_notes, blocked = _stub_budget_gate(
        n_acceptance=len(ac),
        create=False,
        budget_remaining=budget_remaining,
        use_live_budget=use_live_budget,
        budget_base_dir=budget_base,
    )
    if blocked is not None:
        return blocked
    itype = detect_issue_type(text or title or "", hint=issue_type)
    clean_title = (title or "").strip()
    if not clean_title:
        # First line / sentence of intent
        clean_title = re.split(r"[\n.]", text)[0].strip()[:120] or "Untitled stub"
    display = format_stub_title(itype, clean_title)
    draft_id = f"stub-{uuid.uuid4().hex[:10]}"
    body = build_stub_body(
        issue_type=itype,
        title=clean_title,
        summary=summary or text,
        acceptance_criteria=ac,
        parent_epic=parent_epic,
        related_links=related_links,
        source=source,
        draft_id=draft_id,
    )
    labs = default_labels_for_type(itype, as_stub=True)
    for lab in labels or []:
        if lab and lab not in labs and lab not in ISSUE_TYPES:
            labs.append(lab)
        elif lab in ISSUE_TYPES and lab != itype:
            # ignore conflicting type labels
            pass
    ts = _now()
    draft = StubDraft(
        id=draft_id,
        issue_type=itype,
        title=display,
        body=body,
        labels=labs,
        status="draft",
        acceptance_criteria=ac,
        parent_epic=parent_epic,
        milestone=milestone,
        related_links=list(related_links or []),
        source=source,
        created_at=ts,
        updated_at=ts,
        metadata={
            "intent": text[:500],
            "cost_estimate_tokens": int(cost_est.get("estimated_tokens") or 0),
            "budget_remaining": effective_remaining,
            "budget_notes": budget_notes,
        },
    )
    if persist:
        path = _store_path(base_dir)
        with locked_json(path, missing_factory=_empty_store) as data:
            data.setdefault("version", 1)
            drafts = data.setdefault("drafts", [])
            if not isinstance(drafts, list):
                data["drafts"] = drafts = []
            drafts.append(draft.to_dict())
    est_tokens = int(cost_est.get("estimated_tokens") or 0)
    out: dict[str, Any] = {
        "ok": True,
        "draft": draft.to_dict(),
        "cost_estimate_tokens": est_tokens,
        "budget_remaining": effective_remaining,
        "cost_estimate": cost_est,
        "notes": list(budget_notes),
        "marker": render_stub_marker(draft.to_dict()),
    }
    try:
        from .autonomy import apply_live_budget_charge

        apply_live_budget_charge(
            out,
            tokens=est_tokens,
            use_live_budget=use_live_budget,
            action_kind="stub_author",
            reason=f"author_stub:{draft.id}",
        )
    except Exception:
        pass
    return out


def refine_stub(
    draft_id: str,
    *,
    answers: dict[str, Any] | None = None,
    add_acceptance: list[str] | None = None,
    summary_append: str | None = None,
    issue_type: str | None = None,
    note: str | None = None,
    mark_ready: bool = False,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Refine a stub draft from further Q&A / contemplation answers."""
    path = _store_path(base_dir)
    with locked_json(path, missing_factory=_empty_store) as data:
        found = _find_draft_row(data, draft_id)
        if not found:
            return {"ok": False, "error": f"draft not found: {draft_id}"}

        status = str(found.get("status") or STUB_DRAFT_MACHINE.initial)
        if status == "created":
            if mark_ready:
                return {
                    "ok": False,
                    "error": (
                        "cannot mark ready after GitHub create: issue labels were "
                        "set at create time and are not patched locally"
                    ),
                }
            return {
                "ok": False,
                "error": (
                    "cannot refine after GitHub create (status=created); "
                    "local changes would not sync to the issue"
                ),
            }
        if status == "pending_create":
            return {
                "ok": False,
                "error": (
                    "cannot refine while GitHub create is in flight "
                    "(status=pending_create)"
                ),
            }

        event = "mark_ready" if mark_ready else "refine"
        try:
            found["status"] = stub_draft_transition(status, event)
        except IllegalTransition as exc:
            return {"ok": False, "error": str(exc)}

        if issue_type:
            itype = normalize_issue_type(issue_type)
            found["issue_type"] = itype
            labs = [l for l in (found.get("labels") or []) if l not in ISSUE_TYPES]
            labs.insert(0, itype)
            if "status:stub" not in labs and not mark_ready:
                labs.append("status:stub")
            if "need:refinement" not in labs and not mark_ready:
                labs.append("need:refinement")
            found["labels"] = labs
            raw = re.sub(
                r"^\[Stub [^\]]+\]:\s*", "", str(found.get("title") or ""), flags=re.I
            )
            found["title"] = format_stub_title(itype, raw)

        ac = list(found.get("acceptance_criteria") or [])
        for a in add_acceptance or []:
            if a and a not in ac:
                ac.append(a)
        ans = answers or {}
        for k, v in ans.items():
            if v is None:
                continue
            note_line = f"{k}: {v}"
            if str(k).lower() in ("acceptance", "ac", "criteria") and isinstance(v, list):
                for item in v:
                    if item and str(item) not in ac:
                        ac.append(str(item))
            elif str(k).lower() in ("acceptance", "ac", "criteria") and isinstance(v, str):
                if v not in ac:
                    ac.append(v)
            else:
                found.setdefault("refinement_notes", []).append(note_line)
        found["acceptance_criteria"] = ac

        if summary_append:
            found["body"] = (
                str(found.get("body") or "")
                + f"\n\n## Refinement\n{summary_append.strip()}\n"
            )
        if note:
            found.setdefault("refinement_notes", []).append(note)

        body = str(found.get("body") or "")
        if ac:
            ac_block = "## Acceptance criteria\n" + "\n".join(f"- [ ] {a}" for a in ac) + "\n"
            if "## Acceptance criteria" in body:
                body = re.sub(
                    r"## Acceptance criteria\n(?:- \[[ x]\].*\n)*",
                    ac_block,
                    body,
                    count=1,
                )
            else:
                body = body.replace("## Summary", ac_block + "\n## Summary", 1)
            found["body"] = body

        if mark_ready:
            labs = [
                l
                for l in (found.get("labels") or [])
                if l not in ("status:stub", "need:refinement")
            ]
            labs.append("status:ready-to-work")
            found["labels"] = labs
        found["updated_at"] = _now()
        result = dict(found)
    return {"ok": True, "draft": result}


def list_stubs(
    *,
    status: str = "all",
    issue_type: str | None = None,
    limit: int = 50,
    base_dir: Path | None = None,
) -> list[dict[str, Any]]:
    data = _load(base_dir)
    out: list[dict[str, Any]] = []
    for d in data.get("drafts") or []:
        if status and status != "all" and d.get("status") != status:
            continue
        if issue_type and normalize_issue_type(str(d.get("issue_type"))) != normalize_issue_type(issue_type):
            continue
        out.append(d)
    return out[: max(1, int(limit or 50))]


def get_stub(draft_id: str, *, base_dir: Path | None = None) -> dict[str, Any] | None:
    for d in list_stubs(status="all", limit=500, base_dir=base_dir):
        if d.get("id") == draft_id:
            return d
        if draft_id.isdigit() and d.get("github_number") == int(draft_id):
            return d
    return None


def _link_draft_row_to_created(
    path: Path,
    store_id: str,
    number: Any,
    url: Any,
) -> dict[str, Any]:
    """Persist ``created`` for ``store_id`` (idempotent when already linked to same number)."""
    with locked_json(path, missing_factory=_empty_store) as data:
        row = _find_draft_row(data, store_id)
        if not row:
            return {"ok": False, "error": f"draft not found: {store_id}"}
        cur = str(row.get("status") or STUB_DRAFT_MACHINE.initial)
        meta = row.setdefault("metadata", {})
        if cur == "created":
            if row.get("github_number") == number:
                _clear_pending_create_tracking(meta)
                row["updated_at"] = _now()
            else:
                return {
                    "ok": False,
                    "error": (
                        "draft already linked to a different GitHub issue number"
                    ),
                }
        else:
            try:
                row["status"] = stub_draft_transition(cur, "create_ok")
            except IllegalTransition as exc:
                if row.get("github_number") == number:
                    _clear_pending_create_tracking(meta)
                    row["updated_at"] = _now()
                else:
                    return {"ok": False, "error": str(exc)}
            else:
                row["github_number"] = number
                row["github_url"] = url
                _clear_pending_create_tracking(meta)
                row["updated_at"] = _now()
    return {"ok": True, "number": number, "url": url, "status": "created"}


def create_stub_issue(
    draft_id: str | None = None,
    *,
    draft: dict[str, Any] | None = None,
    repo: str | None = None,
    client: GhClient | None = None,
    dry_run: bool = True,
    base_dir: Path | None = None,
    budget_remaining: int | None = None,
    use_live_budget: bool = True,
) -> dict[str, Any]:
    """Create GitHub issue from a draft (default dry_run).

    #634: hydrate remaining from durable budget when use_live_budget; block if est exceeds remaining.
    """
    store_id = str((draft or {}).get("id") or draft_id or "")
    if not store_id and draft_id:
        store_id = draft_id
    path = _store_path(base_dir)

    if not dry_run and store_id:
        with locked_json(path, missing_factory=_empty_store) as data:
            row = _find_draft_row(data, store_id)
            if row and str(row.get("status") or "") == "created":
                return {
                    "ok": True,
                    "dry_run": False,
                    "title": str(row.get("title") or ""),
                    "body": str(row.get("body") or ""),
                    "labels": list(row.get("labels") or []),
                    "repo": resolve_repo(repo),
                    "draft_id": row.get("id"),
                    "number": row.get("github_number"),
                    "url": row.get("github_url"),
                    "status": "created",
                }

    found = draft
    if draft_id and not found:
        found = get_stub(draft_id, base_dir=base_dir)
    if not found:
        return {"ok": False, "error": "draft required", "dry_run": dry_run}

    budget_base: Path | None = None
    if base_dir is not None:
        budget_base = Path(base_dir) / "budget"

    n_ac = len(list(found.get("acceptance_criteria") or []))
    cost_est, effective_remaining, budget_notes, blocked = _stub_budget_gate(
        n_acceptance=n_ac,
        create=True,
        dry_run=dry_run,
        budget_remaining=budget_remaining,
        use_live_budget=use_live_budget,
        budget_base_dir=budget_base,
    )
    if blocked is not None:
        blocked["dry_run"] = dry_run
        blocked["draft_id"] = found.get("id")
        return blocked

    target = resolve_repo(repo)
    title = str(found.get("title") or "")
    body = str(found.get("body") or "")
    labels = list(found.get("labels") or default_labels_for_type(str(found.get("issue_type") or "Feature")))
    est_tokens = int(cost_est.get("estimated_tokens") or 0)
    payload: dict[str, Any] = {
        "ok": True,
        "dry_run": dry_run,
        "title": title,
        "body": body,
        "labels": labels,
        "repo": target,
        "draft_id": found.get("id"),
        "cost_estimate_tokens": est_tokens,
        "budget_remaining": effective_remaining,
        "cost_estimate": cost_est,
        "notes": list(budget_notes),
    }

    milestone_num: int | None = None
    milestone = found.get("milestone") or found.get("parent_epic")
    if isinstance(milestone, int):
        milestone_num = milestone
    elif isinstance(milestone, str) and milestone.isdigit():
        milestone_num = int(milestone)

    def _charge(out: dict[str, Any]) -> dict[str, Any]:
        try:
            from .autonomy import apply_live_budget_charge

            apply_live_budget_charge(
                out,
                tokens=est_tokens,
                use_live_budget=use_live_budget,
                action_kind="stub_create",
                reason=f"create_stub_issue:{found.get('id')}",
                base_dir=budget_base,
            )
        except Exception:
            pass
        return out

    if dry_run:
        payload["would_create"] = True
        payload["milestone"] = milestone_num
        # Preview only — never charge durable spend on dry_run (#634).
        if use_live_budget and est_tokens > 0:
            payload["notes"] = list(payload.get("notes") or []) + [
                f"dry_run: skipped budget charge of est {est_tokens} tokens"
            ]
        return payload

    gh = client or GhClient()
    store_id = str(found.get("id") or store_id or "")
    if not store_id:
        return {"ok": False, "error": "draft id required", "dry_run": False}

    def _persist_created(number: Any, url: Any, *, resumed: bool) -> dict[str, Any]:
        linked = _link_draft_row_to_created(path, store_id, number, url)
        if not linked.get("ok"):
            out = dict(linked)
            out["dry_run"] = False
            return out
        notes = list(payload.get("notes") or [])
        if resumed:
            notes.append("create resumed: linked existing GitHub issue by draft id")
        out = dict(payload)
        out["notes"] = notes
        out.update({"number": number, "url": url, "status": "created"})
        if resumed:
            out["resumed"] = True
        return _charge(out)

    create_owner = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
    post_title = title
    post_body = body
    post_labels = labels
    pending_create_at: str | None = None
    with locked_json(path, missing_factory=_empty_store) as data:
        row = _find_draft_row(data, store_id)
        if not row:
            return {"ok": False, "error": f"draft not found: {store_id}", "dry_run": False}
        status = str(row.get("status") or STUB_DRAFT_MACHINE.initial)
        if status == "created":
            payload.update(
                {
                    "number": row.get("github_number"),
                    "url": row.get("github_url"),
                    "status": "created",
                }
            )
            return payload
        meta = row.setdefault("metadata", {})
        if status != "pending_create":
            _ensure_body_has_draft_id(row)
            cur = status
            meta["pending_create_from"] = cur
            try:
                row["status"] = stub_draft_transition(cur, "begin_create")
            except IllegalTransition as exc:
                return {"ok": False, "error": str(exc), "dry_run": False, "draft_id": store_id}
            row["updated_at"] = _now()
        if _lease_held_by_other(meta, create_owner):
            return {
                "ok": False,
                "error": "create lease held by another worker; retry after lease expires",
                "dry_run": False,
                "draft_id": store_id,
                "status": "pending_create",
            }
        pending_create_at = _stamp_pending_create_lease(row, create_owner)
        post_title = str(row.get("title") or title)
        post_body = str(row.get("body") or body)
        post_labels = list(row.get("labels") or labels)

    existing, list_err = _find_existing_issue_for_draft(
        gh,
        target,
        store_id,
        pending_create_at,
        post_labels,
    )
    if list_err:
        _release_create_lease_if_owner(path, store_id, create_owner)
        capped = list_err == _RESUME_LIST_CAP_ERROR
        return {
            "ok": False,
            "error": (
                f"create resume list failed: {list_err}"
                if not capped
                else list_err
            ),
            "dry_run": False,
            "draft_id": store_id,
            "status": "pending_create",
            "list_capped": capped,
        }
    if existing:
        number = existing.get("number")
        if not isinstance(number, int):
            return {
                "ok": False,
                "error": "matched issue missing integer number",
                "dry_run": False,
                "draft_id": store_id,
                "status": "pending_create",
            }
        return _persist_created(
            number,
            existing.get("html_url"),
            resumed=True,
        )

    fields: dict[str, Any] = {
        "title": post_title,
        "body": post_body,
        "labels": post_labels,
    }
    if milestone_num is not None:
        fields["milestone"] = milestone_num
    post_errors: list[BaseException] = []

    def _fail_post(exc: BaseException | None, *, message: str | None = None) -> dict[str, Any]:
        err_text = message or (str(exc) if exc is not None else "create failed")
        if exc is not None:
            post_errors.append(exc)
        ambiguous = exc is None or _is_ambiguous_create_error(exc)
        if message and exc is None:
            ambiguous = True
        pending_at_lookup = pending_create_at
        labels_lookup = list(post_labels)
        do_rollback = False
        ambiguous_prior = False
        with locked_json(path, missing_factory=_empty_store) as data:
            row = _find_draft_row(data, store_id)
            if row:
                meta = row.setdefault("metadata", {})
                if ambiguous:
                    meta[_CREATE_AMBIGUOUS_META] = True
                ambiguous_prior = bool(meta.get(_CREATE_AMBIGUOUS_META))
                pending_at_lookup = str(meta.get("pending_create_at") or pending_at_lookup or "")
                labels_lookup = list(row.get("labels") or labels_lookup)
                if exc is not None and _should_rollback_after_create_attempts(
                    post_errors, ambiguous_prior=ambiguous_prior
                ):
                    do_rollback = True
                    if str(row.get("status") or "") == "pending_create":
                        prev = str(meta.get("pending_create_from") or "draft")
                        try:
                            row["status"] = stub_draft_transition(
                                "pending_create", _create_failed_event(prev)
                            )
                        except IllegalTransition:
                            row["status"] = "draft"
                        _clear_pending_create_tracking(meta)
                elif str(meta.get("pending_create_owner") or "") == create_owner:
                    _clear_create_lease(meta)
                row["updated_at"] = _now()
        if do_rollback:
            return {"ok": False, "error": err_text, "dry_run": False, "draft_id": store_id}
        if ambiguous_prior:
            existing_retry, list_retry_err = _find_existing_issue_for_draft(
                gh,
                target,
                store_id,
                pending_at_lookup or None,
                labels_lookup,
            )
            if list_retry_err:
                return {
                    "ok": False,
                    "error": f"{err_text}; list re-check failed: {list_retry_err}",
                    "dry_run": False,
                    "draft_id": store_id,
                    "status": "pending_create",
                }
            if existing_retry:
                number = existing_retry.get("number")
                if isinstance(number, int):
                    return _persist_created(
                        number,
                        existing_retry.get("html_url"),
                        resumed=True,
                    )
            return {
                "ok": False,
                "error": f"{err_text}; {_ABANDON_FORCE_HINT}",
                "dry_run": False,
                "draft_id": store_id,
                "status": "pending_create",
                "needs_force_abandon": True,
            }
        return {
            "ok": False,
            "error": err_text,
            "dry_run": False,
            "draft_id": store_id,
            "status": "pending_create",
        }

    try:
        created = gh.api(
            f"repos/{target}/issues",
            method="POST",
            fields=fields,
            retries=1,
            timeout=float(_CREATE_POST_TIMEOUT_SEC),
        )
        if not isinstance(created, dict) or not created:
            return _fail_post(None, message="empty or non-object API response")
        number = created.get("number")
        if not isinstance(number, int):
            return _fail_post(None, message="API response missing integer issue number")
        url = created.get("html_url")
        return _persist_created(number, url, resumed=False)
    except Exception as exc:
        return _fail_post(exc)


def abandon_stub_create(
    draft_id: str,
    *,
    base_dir: Path | None = None,
    client: GhClient | None = None,
    repo: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Abandon ``pending_create`` after GitHub list resume, or link if issue already exists."""
    path = _store_path(base_dir)
    pending_at: str | None = None
    labels: list[str] = []
    ambiguous = False
    prev = "draft"
    with locked_json(path, missing_factory=_empty_store) as data:
        row = _find_draft_row(data, draft_id)
        if not row:
            return {"ok": False, "error": f"draft not found: {draft_id}"}
        if str(row.get("status") or "") != "pending_create":
            return {
                "ok": False,
                "error": f"draft not pending_create: {row.get('status')}",
            }
        meta = row.setdefault("metadata", {})
        pending_at = meta.get("pending_create_at")
        labels = list(row.get("labels") or [])
        ambiguous = bool(meta.get(_CREATE_AMBIGUOUS_META))
        prev = str(meta.get("pending_create_from") or "draft")

    target = resolve_repo(repo)
    gh = client or GhClient()
    existing, list_err = _find_existing_issue_for_draft(
        gh,
        target,
        draft_id,
        str(pending_at) if pending_at else None,
        labels,
    )
    if list_err:
        return {"ok": False, "error": f"abandon pre-check list failed: {list_err}"}
    if existing:
        number = existing.get("number")
        if not isinstance(number, int):
            return {"ok": False, "error": "matched issue missing integer number"}
        linked = _link_draft_row_to_created(
            path,
            draft_id,
            number,
            existing.get("html_url"),
        )
        if not linked.get("ok"):
            return linked
        return {
            "ok": True,
            "draft_id": draft_id,
            "status": "created",
            "number": number,
            "url": existing.get("html_url"),
            "resumed": True,
        }

    if ambiguous and not force:
        return {
            "ok": False,
            "error": _ABANDON_FORCE_HINT,
            "needs_force_abandon": True,
            "draft_id": draft_id,
            "status": "pending_create",
        }

    with locked_json(path, missing_factory=_empty_store) as data:
        row = _find_draft_row(data, draft_id)
        if not row:
            return {"ok": False, "error": f"draft not found: {draft_id}"}
        if str(row.get("status") or "") != "pending_create":
            return {
                "ok": False,
                "error": f"draft not pending_create: {row.get('status')}",
            }
        try:
            row["status"] = stub_draft_transition(
                "pending_create", _create_failed_event(prev)
            )
        except IllegalTransition as exc:
            return {"ok": False, "error": str(exc)}
        meta = row.setdefault("metadata", {})
        _clear_create_lease(meta)
        row["updated_at"] = _now()
        result = dict(row)
    return {"ok": True, "draft": result, "status": result.get("status")}


def author_and_create(
    intent: str,
    *,
    issue_type: str | None = None,
    title: str | None = None,
    dry_run: bool = True,
    repo: str | None = None,
    base_dir: Path | None = None,
    budget_remaining: int | None = None,
    use_live_budget: bool = True,
    **kwargs: Any,
) -> dict[str, Any]:
    """One-shot: author draft then optionally create on GitHub."""
    author_kwargs = {
        k: v
        for k, v in kwargs.items()
        if k
        in (
            "summary",
            "acceptance_criteria",
            "parent_epic",
            "milestone",
            "related_links",
            "source",
            "labels",
        )
    }
    authored = author_stub(
        intent,
        issue_type=issue_type,
        title=title,
        persist=True,
        base_dir=base_dir,
        budget_remaining=budget_remaining,
        use_live_budget=use_live_budget,
        **author_kwargs,
    )
    if not authored.get("ok"):
        return authored
    created = create_stub_issue(
        authored["draft"]["id"],
        dry_run=dry_run,
        repo=repo,
        base_dir=base_dir,
        budget_remaining=budget_remaining,
        use_live_budget=use_live_budget,
    )
    return {
        "ok": created.get("ok", False),
        "draft": authored.get("draft"),
        "create": created,
        "dry_run": dry_run,
        "cost_estimate_tokens": created.get("cost_estimate_tokens")
        or authored.get("cost_estimate_tokens"),
        "budget_remaining": created.get("budget_remaining")
        if created.get("budget_remaining") is not None
        else authored.get("budget_remaining"),
    }


def stubs_feed_items(
    *,
    limit: int = 10,
    base_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Feed presentation for drafts awaiting create or refinement."""
    items: list[dict[str, Any]] = []
    for d in list_stubs(status="all", limit=limit * 2, base_dir=base_dir):
        if d.get("status") not in ("draft", "refining", "pending_create"):
            continue
        did = d.get("id")
        items.append(
            {
                "id": did,
                "item_type": "stub_draft",
                "title": d.get("title"),
                "issue_type": d.get("issue_type"),
                "status": d.get("status"),
                "badges": ["stub", str(d.get("issue_type")), str(d.get("status"))],
                "source": "stubs",
                "impact": "medium",
                "reason": "Stub draft awaiting create/refinement (#637)",
                "ask_user_question": {
                    "question": f"Stub {d.get('issue_type')}: {str(d.get('title') or '')[:100]} — next?",
                    "options": [
                        {
                            "id": "create",
                            "label": "Create on GitHub",
                            "description": f"plate_stub_create {did} dry_run=false",
                        },
                        {
                            "id": "refine",
                            "label": "Refine further",
                            "description": f"plate_stub_refine {did}",
                        },
                        {
                            "id": "ready",
                            "label": "Mark ready-to-work",
                            "description": f"plate_stub_refine {did} mark_ready=true",
                        },
                    ],
                },
                "marker": render_stub_marker({"id": did, "status": d.get("status")}),
            }
        )
        if len(items) >= limit:
            break
    return items
