"""Shared table-driven stage engine for feature and bug work loops (#1388)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .state_store import IllegalTransition, Machine, assert_terminal_states_have_no_outgoing

RUN_STATUSES = frozenset({"active", "blocked", "done", "cancelled"})
TERMINAL_STATUSES = frozenset({"done", "cancelled"})
KNOWN_SKIP_FLAGS = frozenset({"skip_media", "skip_checkpoint"})
KNOWN_STAGE_GUARDS = frozenset({"babysit_gates"})
UPDATE_FORBIDDEN_STATUSES = frozenset({"active", "done", "cancelled"})
LEGACY_STATUS_STAGE_NAMES = frozenset({"blocked", "cancelled"})

FEATURE_REQUIRED_STAGE_NAMES = frozenset(
    {
        "estimate_cost",
        "babysit",
        "human_checkpoint",
        "merge_eligible",
        "media_capture",
        "done",
    }
)
BUG_REQUIRED_STAGE_NAMES = frozenset(
    {"plan", "babysit", "human_checkpoint", "merge_eligible", "done"}
)


@dataclass(frozen=True)
class StageDef:
    name: str
    skip_if: str | None = None
    guard: str | None = None


FEATURE_STAGES: tuple[StageDef, ...] = (
    StageDef("estimate_cost"),
    StageDef("plan"),
    StageDef("open_pr_draft"),
    StageDef("add_failing_tests"),
    StageDef("implement"),
    StageDef("docs_fragment"),
    StageDef("media_capture", skip_if="skip_media"),
    StageDef("ready_for_review"),
    StageDef("babysit", guard="babysit_gates"),
    StageDef("human_checkpoint", skip_if="skip_checkpoint"),
    StageDef("merge_eligible", guard="babysit_gates"),
    StageDef("done"),
)

BUG_STAGES: tuple[StageDef, ...] = (
    StageDef("plan"),
    StageDef("open_pr_draft"),
    StageDef("add_failing_test"),
    StageDef("implement_fix"),
    StageDef("ready_for_review"),
    StageDef("babysit", guard="babysit_gates"),
    StageDef("human_checkpoint", skip_if="skip_checkpoint"),
    StageDef("merge_eligible", guard="babysit_gates"),
    StageDef("done"),
)

RUN_STATUS_MACHINE = Machine(
    name="work_loop_run_status",
    states=("active", "blocked", "done", "cancelled"),
    initial="active",
    terminal=("done", "cancelled"),
    table=(
        ("active", "cancel", "cancelled"),
        ("active", "block", "blocked"),
        ("active", "complete", "done"),
        ("blocked", "cancel", "cancelled"),
        ("blocked", "unblock", "active"),
    ),
)
assert_terminal_states_have_no_outgoing(RUN_STATUS_MACHINE)


class WorkLoopError(IllegalTransition):
    """Base error for work-loop engine violations."""


class RunNotActive(WorkLoopError):
    def __init__(self, run_id: str, status: str) -> None:
        self.run_id = run_id
        self.status = status
        super().__init__(f"run not active: {run_id} (status={status})")


class InvalidStage(WorkLoopError):
    def __init__(self, stage: str) -> None:
        self.stage = stage
        super().__init__(f"invalid stage: {stage}")


class InvalidRunStatus(WorkLoopError):
    def __init__(self, status: str) -> None:
        self.status = status
        super().__init__(f"invalid run status: {status}")


class InvalidStageTransition(WorkLoopError):
    def __init__(self, message: str) -> None:
        super().__init__(message)


class TerminalRun(WorkLoopError):
    def __init__(self, run_id: str, status: str) -> None:
        self.run_id = run_id
        self.status = status
        super().__init__(f"run is terminal: {run_id} (status={status})")


class RunNotBlocked(WorkLoopError):
    def __init__(self, run_id: str, status: str) -> None:
        self.run_id = run_id
        self.status = status
        super().__init__(f"run is not blocked: {run_id} (status={status})")


def validate_stage_table(
    stages: tuple[StageDef, ...],
    *,
    table_name: str,
    required_names: frozenset[str],
) -> None:
    """Validate a linear stage pipeline table at import or in tests."""
    if not stages:
        raise ValueError(f"{table_name}: stage table is empty")
    seen: set[str] = set()
    for stage_def in stages:
        if stage_def.name in seen:
            raise ValueError(f"{table_name}: duplicate stage name {stage_def.name!r}")
        seen.add(stage_def.name)
        if stage_def.skip_if is not None and stage_def.skip_if not in KNOWN_SKIP_FLAGS:
            raise ValueError(
                f"{table_name}: unknown skip_if {stage_def.skip_if!r} on {stage_def.name!r}"
            )
        if stage_def.guard is not None and stage_def.guard not in KNOWN_STAGE_GUARDS:
            raise ValueError(
                f"{table_name}: unknown guard {stage_def.guard!r} on {stage_def.name!r}"
            )
    names = [s.name for s in stages]
    if names[-1] != "done":
        raise ValueError(f"{table_name}: final stage must be 'done', got {names[-1]!r}")
    missing = required_names - set(names)
    if missing:
        raise ValueError(f"{table_name}: missing required stage(s) {sorted(missing)!r}")


def stage_names(stages: tuple[StageDef, ...]) -> tuple[str, ...]:
    return tuple(s.name for s in stages)


def stage_names_with_guard(stages: tuple[StageDef, ...], guard: str) -> frozenset[str]:
    return frozenset(s.name for s in stages if s.guard == guard)


def find_run_in_store(data: dict[str, Any], run_id: str) -> dict[str, Any] | None:
    for r in data.get("runs") or []:
        if r.get("id") == run_id:
            return r
    return None


def validate_stage(stage: str, stages: tuple[StageDef, ...]) -> None:
    if stage not in stage_names(stages):
        raise InvalidStage(stage)


def validate_run_status(status: str) -> None:
    if status not in RUN_STATUSES:
        raise InvalidRunStatus(status)


def validate_update_status(status: str) -> None:
    if status in UPDATE_FORBIDDEN_STATUSES:
        raise InvalidRunStatus(
            f"status {status!r} cannot be set via update; use cancel, unblock, or advance"
        )
    validate_run_status(status)


def validate_update_stage(
    current: str,
    new_stage: str,
    stages: tuple[StageDef, ...],
) -> None:
    validate_stage(current, stages)
    validate_stage(new_stage, stages)
    if new_stage == "done":
        raise InvalidStageTransition("stage 'done' must be reached via advance, not update")
    if new_stage == current:
        return
    names = stage_names(stages)
    idx_cur = names.index(current)
    idx_new = names.index(new_stage)
    if idx_new < idx_cur:
        return
    raise InvalidStageTransition(
        f"forward stage moves must use advance, not update ({current!r} -> {new_stage!r})"
    )


def _cleared_checkpoint_ids(run: dict[str, Any]) -> set[str]:
    return {str(x) for x in (run.get("cleared_checkpoints") or [])}


def supersede_run_checkpoint(run: dict[str, Any], checkpoint_id: str | None) -> None:
    """Mark a checkpoint id unusable for this run; clear active approval fields."""
    run.pop("last_gate_checks", None)
    if not checkpoint_id or checkpoint_id == "gate_checks":
        run.pop("checkpoint_id", None)
        return
    cid = str(checkpoint_id)
    if str(run.get("checkpoint_id") or "") == cid:
        run.pop("checkpoint_id", None)
    cleared = run.setdefault("cleared_checkpoints", [])
    if cid not in _cleared_checkpoint_ids(run):
        cleared.append(cid)


def run_checkpoint_is_active(run: dict[str, Any], checkpoint_id: str | None = None) -> bool:
    """True when ``checkpoint_id`` is the run's current checkpoint and not superseded."""
    cid = checkpoint_id if checkpoint_id is not None else run.get("checkpoint_id")
    if not cid:
        return False
    if str(run.get("checkpoint_id") or "") != str(cid):
        return False
    return str(cid) not in _cleared_checkpoint_ids(run)


def checkpoint_belongs_to_run(
    run: dict[str, Any],
    checkpoint_id: str,
    *,
    base_dir: Path | None,
    action_kind: str | None = None,
) -> bool:
    """Verify durable #648 checkpoint scope matches this run (fail closed)."""
    try:
        from .checkpoint import get_checkpoint
    except Exception:
        return False
    rec = get_checkpoint(str(checkpoint_id), base_dir=base_dir)
    if not rec:
        return False
    cp_kind = (rec.get("action_kind") or "").strip().lower().replace("-", "_")
    if not cp_kind:
        return False
    scope = rec.get("scope") if isinstance(rec.get("scope"), dict) else {}
    scoped_run = scope.get("run_id")
    if not scoped_run:
        return False
    if str(scoped_run) != str(run.get("id") or ""):
        return False
    want = (action_kind or "").strip().lower().replace("-", "_")
    if want and cp_kind != want:
        return False
    return True


def apply_rewind_checkpoint_invalidation(
    run: dict[str, Any],
    *,
    from_stage: str,
    to_stage: str,
    stages: tuple[StageDef, ...],
    checkpoint_base_dir: Path | None = None,
) -> str | None:
    """Drop stale #648 approval when rewinding to human_checkpoint or earlier."""
    names = stage_names(stages)
    if "human_checkpoint" not in names:
        return None
    idx_cur = names.index(from_stage)
    idx_new = names.index(to_stage)
    if idx_new >= idx_cur:
        return None
    hc_idx = names.index("human_checkpoint")
    if idx_new > hc_idx:
        return None
    if not run.get("checkpoint_id") and not run.get("last_gate_checks"):
        return None
    cleared = run.pop("checkpoint_id", None)
    if cleared:
        supersede_run_checkpoint(run, str(cleared))
        try:
            from .checkpoint import supersede_checkpoint

            supersede_checkpoint(
                str(cleared),
                base_dir=checkpoint_base_dir,
                reason="stage_rewind",
            )
        except Exception:
            pass
    else:
        run.pop("last_gate_checks", None)
    return str(cleared) if cleared else "gate_checks"


def repair_legacy_run(run: dict[str, Any], stages: tuple[StageDef, ...]) -> bool:
    """Map legacy status values stored in ``stage`` to a valid pipeline stage."""
    stage = str(run.get("stage") or "")
    if stage not in LEGACY_STATUS_STAGE_NAMES:
        return False
    valid = set(stage_names(stages))
    fallback = stage_names(stages)[0]
    recovered = fallback
    for entry in reversed(run.get("history") or []):
        cand = str(entry.get("stage") or "")
        if cand in valid and cand not in LEGACY_STATUS_STAGE_NAMES:
            recovered = cand
            break
    current_status = str(run.get("status") or "active")
    if current_status == "done":
        run["stage"] = "done"
    else:
        if stage == "cancelled" and current_status not in TERMINAL_STATUSES:
            run["status"] = "cancelled"
        elif stage == "blocked" and current_status not in TERMINAL_STATUSES:
            if current_status in ("", "active"):
                run["status"] = "blocked"
        run["stage"] = recovered
    repaired_stage = str(run.get("stage") or recovered)
    run.setdefault("notes", []).append(
        f"repaired legacy stage {stage!r} -> {repaired_stage!r}"
    )
    return True


def initial_run_status(*, blocked: bool) -> str:
    if blocked:
        return RUN_STATUS_MACHINE.next("active", "block")
    return "active"


def transition_run_status(run: dict[str, Any], event: str) -> str:
    st = str(run.get("status") or "active")
    if st not in RUN_STATUS_MACHINE.states:
        raise InvalidRunStatus(st)
    new_st = RUN_STATUS_MACHINE.next(st, event)
    run["status"] = new_st
    return new_st


def assert_run_mutable(run: dict[str, Any]) -> None:
    st = str(run.get("status") or "")
    if st in TERMINAL_STATUSES:
        raise TerminalRun(str(run.get("id") or ""), st)


def assert_run_active_for_advance(run: dict[str, Any]) -> None:
    st = str(run.get("status") or "")
    if st != "active":
        raise RunNotActive(str(run.get("id") or ""), st)


def apply_cancel_run(run: dict[str, Any]) -> bool:
    """Cancel run status. Returns False if already cancelled (no-op). Raises TerminalRun if done."""
    st = str(run.get("status") or "")
    rid = str(run.get("id") or "")
    if st == "cancelled":
        return False
    if st == "done":
        raise TerminalRun(rid, st)
    if st not in RUN_STATUS_MACHINE.states:
        raise InvalidRunStatus(st)
    run["status"] = RUN_STATUS_MACHINE.next(st, "cancel")
    return True


def unblock_run(run: dict[str, Any]) -> None:
    rid = str(run.get("id") or "")
    st = str(run.get("status") or "")
    if st != "blocked":
        raise RunNotBlocked(rid, st)
    run["status"] = RUN_STATUS_MACHINE.next(st, "unblock")


def budget_still_blocks_run(
    run: dict[str, Any],
    *,
    budget_base_dir: Path | None,
    use_live_budget: bool,
) -> tuple[bool, str | None]:
    """Re-evaluate #634 budget gate before unblocking a run that never started spend."""
    est = int(run.get("cost_estimate_tokens") or 0)
    meta = run.get("metadata") if isinstance(run.get("metadata"), dict) else {}
    effective: int | None = None
    try:
        from .autonomy import durable_budget_surface_pause, get_budget_snapshot

        snap = get_budget_snapshot(estimated_tokens=est, base_dir=budget_base_dir)
        if snap.get("remaining_tokens") is not None:
            effective = int(snap.get("remaining_tokens") or 0)
        if use_live_budget:
            surface = durable_budget_surface_pause(snap)
            if surface.get("pause") or snap.get("would_throttle"):
                return True, str(
                    surface.get("reason")
                    or snap.get("gate_reason")
                    or "blocked: live budget estimate gate"
                )
    except Exception:
        snap = None
    if effective is None:
        br = meta.get("budget_remaining")
        if br is not None:
            effective = int(br)
    if effective is not None and est > int(effective):
        return True, f"blocked: est {est} > budget remaining {effective}"
    return False, None


def _skip_flags(*, skip_checkpoint: bool, skip_media: bool) -> dict[str, bool]:
    return {"skip_checkpoint": skip_checkpoint, "skip_media": skip_media}


def _should_skip(stage_def: StageDef, flags: dict[str, bool]) -> bool:
    if stage_def.skip_if and flags.get(stage_def.skip_if):
        return True
    return False


def next_stage(
    current: str,
    stages: tuple[StageDef, ...],
    *,
    skip_checkpoint: bool = False,
    skip_media: bool = False,
) -> str:
    """Return the next pipeline stage after ``current``; unknown stages are rejected."""
    validate_stage(current, stages)
    names = stage_names(stages)
    i = names.index(current)
    if current == "done":
        return "done"
    flags = _skip_flags(skip_checkpoint=skip_checkpoint, skip_media=skip_media)
    j = i + 1
    while j < len(stages):
        candidate = stages[j]
        if _should_skip(candidate, flags):
            j += 1
            continue
        return candidate.name
    return "done"


def advance_run_stage(
    run: dict[str, Any],
    stages: tuple[StageDef, ...],
    next_stage_name: str,
) -> None:
    """Apply a forward stage transition; run must be active."""
    assert_run_active_for_advance(run)
    validate_stage(next_stage_name, stages)
    run["stage"] = next_stage_name
    if next_stage_name == "done":
        transition_run_status(run, "complete")


validate_stage_table(
    FEATURE_STAGES, table_name="FEATURE_STAGES", required_names=FEATURE_REQUIRED_STAGE_NAMES
)
validate_stage_table(BUG_STAGES, table_name="BUG_STAGES", required_names=BUG_REQUIRED_STAGE_NAMES)