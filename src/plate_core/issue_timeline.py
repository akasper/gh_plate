"""Compact issue lifecycle timeline from the local JSONL outbox (#1423 / #1383).

Ordering keeps JSONL append position for mixed versioned and unversioned events.
When two events both carry ``extra.marker_version``, they sort by that version
(with ties on ``event_id`` and ``seq``). Marker writes that populate
``marker_version`` land with #1424.
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import cmp_to_key
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo

from .issue_lifecycle_events import _BASE32, iterate_issue_lifecycle_events
from .release import find_adopter_repo_root

__all__ = [
    "COMPACT_BYTE_BUDGET",
    "build_issue_timeline",
    "decode_ulid_timestamp_ms",
    "render_compact",
    "resolve_events_plate_root",
]

COMPACT_BYTE_BUDGET = 2048
_ET = ZoneInfo("America/New_York")


def decode_ulid_timestamp_ms(ulid: str) -> int | None:
    """Return the millisecond timestamp embedded in a 26-character ULID."""
    if len(ulid) != 26:
        return None
    bits = 0
    for ch in ulid:
        try:
            idx = _BASE32.index(ch.upper())
        except ValueError:
            return None
        bits = (bits << 5) | idx
    return int(bits >> 80)


def _event_timestamp_ms(record: Mapping[str, Any]) -> int | None:
    ts = record.get("ts")
    if ts is not None:
        if isinstance(ts, (int, float)):
            ms = int(ts)
            if ms < 10_000_000_000:
                ms *= 1000
            return ms
        if isinstance(ts, str) and ts.strip():
            normalized = ts.strip().replace("Z", "+00:00")
            try:
                dt = datetime.fromisoformat(normalized)
            except ValueError:
                pass
            else:
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return int(dt.timestamp() * 1000)
    eid = str(record.get("event_id") or "")
    return decode_ulid_timestamp_ms(eid)


def _format_time_et(record: Mapping[str, Any]) -> str | None:
    ms = _event_timestamp_ms(record)
    if ms is None:
        return None
    dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).astimezone(_ET)
    return dt.strftime("%Y-%m-%d %H:%M ET")


def _tolerant_seq(record: Mapping[str, Any]) -> int:
    raw = record.get("seq")
    if raw is None:
        return 0
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def _pick_extra(extra: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in extra and extra[key] is not None:
            return extra[key]
    return None


def _marker_version_from_record(record: Mapping[str, Any]) -> int | None:
    extra_raw = record.get("extra")
    if not isinstance(extra_raw, dict):
        return None
    mv = extra_raw.get("marker_version")
    if mv is None:
        return None
    try:
        return int(mv)
    except (TypeError, ValueError):
        return None


def _normalize_event(record: Mapping[str, Any]) -> dict[str, Any]:
    extra_raw = record.get("extra")
    extra = dict(extra_raw) if isinstance(extra_raw, dict) else {}

    links_raw = record.get("links")
    links = dict(links_raw) if isinstance(links_raw, dict) else {}

    spend = _pick_extra(extra, "spend", "spend_usd", "spend_so_far")
    allocation = _pick_extra(extra, "allocation", "allocation_usd")

    lease_blob = extra.get("lease")
    lease_id = _pick_extra(extra, "lease_id")
    lease_class = _pick_extra(extra, "lease_class", "class")
    if isinstance(lease_blob, dict):
        if lease_id is None:
            lease_id = lease_blob.get("id")
        if lease_class is None:
            lease_class = lease_blob.get("class")

    marker_version = _marker_version_from_record(record)

    event: dict[str, Any] = {
        "time": _format_time_et(record),
        "type": str(record.get("type") or ""),
        "from": _pick_extra(extra, "from"),
        "to": _pick_extra(extra, "to"),
        "owner": _pick_extra(extra, "owner"),
        "actor": _pick_extra(extra, "actor"),
        "spend": spend,
        "allocation": allocation,
        "lease_id": lease_id,
        "lease_class": lease_class,
        "summary": str(record.get("summary") or ""),
        "links": links,
        "event_id": str(record.get("event_id") or ""),
        "seq": _tolerant_seq(record),
    }
    if marker_version is not None:
        event["marker_version"] = marker_version
    return event


def _compare_indexed_events(
    left: tuple[int, Mapping[str, Any]],
    right: tuple[int, Mapping[str, Any]],
) -> int:
    append_left, rec_left = left
    append_right, rec_right = right
    mv_left = _marker_version_from_record(rec_left)
    mv_right = _marker_version_from_record(rec_right)

    if mv_left is not None and mv_right is not None:
        if mv_left != mv_right:
            return -1 if mv_left < mv_right else 1
    else:
        if append_left != append_right:
            return -1 if append_left < append_right else 1

    eid_left = str(rec_left.get("event_id") or "")
    eid_right = str(rec_right.get("event_id") or "")
    if eid_left != eid_right:
        return -1 if eid_left < eid_right else 1

    seq_left = _tolerant_seq(rec_left)
    seq_right = _tolerant_seq(rec_right)
    if seq_left != seq_right:
        return -1 if seq_left < seq_right else 1
    return 0


def _sort_indexed_events(indexed: list[tuple[int, Mapping[str, Any]]]) -> list[dict[str, Any]]:
    ordered = sorted(indexed, key=cmp_to_key(_compare_indexed_events))
    return [_normalize_event(rec) for _, rec in ordered]


def resolve_events_plate_root(start: Path | str | None = None) -> Path:
    """Resolve the repository root that owns ``.agentic/events`` for reads."""
    base = Path.cwd() if start is None else Path(start)
    try:
        return find_adopter_repo_root(base)
    except RuntimeError:
        return base.resolve()


def build_issue_timeline(
    repo: str,
    issue: int,
    *,
    plate_root: Any = None,
) -> dict[str, Any]:
    """Build a structured timeline dict for ``repo`` issue ``issue``."""
    if plate_root is None:
        root = resolve_events_plate_root()
    else:
        root = Path(plate_root)
    raw = list(iterate_issue_lifecycle_events(repo, int(issue), plate_root=root))
    indexed = list(enumerate(raw))
    events = _sort_indexed_events(indexed)
    return {
        "repo": str(repo).strip(),
        "issue": int(issue),
        "events": events,
        "count": len(events),
    }


def _truncate_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    if max_bytes <= len("…".encode("utf-8")):
        return encoded[:max_bytes].decode("utf-8", errors="ignore")
    return encoded[: max_bytes - len("…".encode("utf-8"))].decode(
        "utf-8", errors="ignore"
    ) + "…"


def _spend_fragment(event: Mapping[str, Any]) -> str:
    spend = event.get("spend")
    allocation = event.get("allocation")
    if spend is None and allocation is None:
        return "-"
    left = "-" if spend is None else str(spend)
    right = "-" if allocation is None else str(allocation)
    return f"{left}/{right}"


def _transition_fragment(event: Mapping[str, Any]) -> str:
    src = event.get("from")
    dst = event.get("to")
    if src is None and dst is None:
        return "-"
    return f"{src or '-'}→{dst or '-'}"


def _render_event_line(event: Mapping[str, Any], *, summary_max_bytes: int) -> str:
    time_part = event.get("time") or "??:??"
    typ = _truncate_utf8(str(event.get("type") or ""), 32)
    transition = _transition_fragment(event)
    owner = event.get("owner")
    actor = event.get("actor")
    owner_actor = "-"
    if owner or actor:
        owner_actor = f"{owner or '-'}@{actor or '-'}"
    spend = _spend_fragment(event)
    lease_id = event.get("lease_id")
    lease_class = event.get("lease_class")
    lease = "-"
    if lease_id or lease_class:
        lease = f"{lease_id or '-'}:{lease_class or '-'}"
    summary = _truncate_utf8(str(event.get("summary") or ""), summary_max_bytes)
    links = event.get("links") if isinstance(event.get("links"), dict) else {}
    link_bits = []
    for key in ("pull_request", "pr", "issue"):
        if key in links:
            link_bits.append(f"{key}={links[key]}")
            break
    else:
        for key, val in list(links.items())[:1]:
            link_bits.append(f"{key}={val}")
    link_suffix = f" {' '.join(link_bits)}" if link_bits else ""
    return (
        f"{time_part} | {typ} | {transition} | {owner_actor} | {spend} | {lease} | "
        f"{summary}{link_suffix}"
    )


def render_compact(timeline: Mapping[str, Any]) -> str:
    """Render one line per event; UTF-8 size stays within ``COMPACT_BYTE_BUDGET``."""
    events = timeline.get("events") or []
    if not events:
        return ""

    summary_budget = 120
    while summary_budget >= 16:
        lines = [_render_event_line(ev, summary_max_bytes=summary_budget) for ev in events]
        text = "\n".join(lines)
        if len(text.encode("utf-8")) <= COMPACT_BYTE_BUDGET:
            return text
        summary_budget //= 2

    lines_out: list[str] = []
    total = len(events)
    suffix_reserve = len(f"\n… {total} more".encode("utf-8"))
    budget = COMPACT_BYTE_BUDGET

    for ev in events:
        line = _render_event_line(ev, summary_max_bytes=24)
        projected = "\n".join(lines_out + [line]).encode("utf-8")
        need = len(projected) + (suffix_reserve if lines_out else 0)
        if need > budget and lines_out:
            break
        if len(projected) > budget and not lines_out:
            line = _truncate_utf8(line, budget)
        lines_out.append(line)

    omitted = total - len(lines_out)
    if omitted > 0:
        marker = f"… {omitted} more"
        combined = "\n".join(lines_out + [marker])
        while len(combined.encode("utf-8")) > COMPACT_BYTE_BUDGET and lines_out:
            lines_out.pop()
            omitted = total - len(lines_out)
            marker = f"… {omitted} more"
            combined = "\n".join(lines_out + [marker]) if omitted else "\n".join(lines_out)
        if omitted > 0:
            return "\n".join(lines_out + [marker])
    return "\n".join(lines_out)