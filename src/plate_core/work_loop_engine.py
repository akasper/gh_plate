"""Shared table-driven stage engine for feature and bug work loops (#1388)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


RUN_STATUSES = frozenset({"active", "blocked", "done", "cancelled"})
TERMINAL_STATUSES = frozenset({"done", "cancelled"})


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
    StageDef("babysit"),
    StageDef("human_checkpoint"),
    StageDef("merge_eligible"),
    StageDef("done"),
)

BUG_STAGES: tuple[StageDef, ...] = (
    StageDef("plan"),
    StageDef("open_pr_draft"),
    StageDef("add_failing_test"),
    StageDef("implement_fix"),
    StageDef("ready_for_review"),
    StageDef("babysit"),
    StageDef("human_checkpoint"),
    StageDef("merge_eligible"),
    StageDef("done"),
)


class WorkLoopError(Exception):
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


def stage_names(stages: tuple[StageDef, ...]) -> tuple[str, ...]:
    return tuple(s.name for s in stages)


def validate_stage(stage: str, stages: tuple[StageDef, ...]) -> None:
    if stage not in stage_names(stages):
        raise InvalidStage(stage)


def validate_run_status(status: str) -> None:
    if status not in RUN_STATUSES:
        raise InvalidRunStatus(status)


def assert_run_mutable(run: dict[str, Any]) -> None:
    st = str(run.get("status") or "")
    if st in TERMINAL_STATUSES:
        raise TerminalRun(str(run.get("id") or ""), st)


def assert_run_active_for_advance(run: dict[str, Any]) -> None:
    st = str(run.get("status") or "")
    if st != "active":
        raise RunNotActive(str(run.get("id") or ""), st)


def assert_cancel_allowed(run: dict[str, Any]) -> None:
    st = str(run.get("status") or "")
    if st == "done":
        raise TerminalRun(str(run.get("id") or ""), st)
    if st == "cancelled":
        raise TerminalRun(str(run.get("id") or ""), st)


def unblock_run(run: dict[str, Any]) -> None:
    rid = str(run.get("id") or "")
    st = str(run.get("status") or "")
    if st != "blocked":
        raise RunNotBlocked(rid, st)
    run["status"] = "active"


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
    names = stage_names(stages)
    validate_stage(current, stages)
    i = names.index(current)
    if current == "done":
        return "done"
    flags = _skip_flags(skip_checkpoint=skip_checkpoint, skip_media=skip_media)
    j = i + 1
    while j < len(stages):
        candidate = stages[j]
        if candidate.name == "human_checkpoint" and skip_checkpoint:
            return "merge_eligible"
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
    """Apply a stage transition and set status done when entering terminal stage."""
    validate_stage(next_stage_name, stages)
    run["stage"] = next_stage_name
    if next_stage_name == "done":
        run["status"] = "done"