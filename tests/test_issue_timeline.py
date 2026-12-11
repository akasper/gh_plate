"""Tests for issue lifecycle timeline (#1423)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from plate_core.issue_lifecycle_events import append_issue_lifecycle_event
from plate_core.issue_timeline import (
    COMPACT_BYTE_BUDGET,
    build_issue_timeline,
    render_compact,
)

_EVENT_KEYS = frozenset(
    {
        "time",
        "type",
        "from",
        "to",
        "owner",
        "actor",
        "spend",
        "allocation",
        "lease_id",
        "lease_class",
        "summary",
        "links",
        "event_id",
        "seq",
    }
)


class IssueTimelineTests(unittest.TestCase):
    def test_timeline_orders_by_marker_version(self):
        repo = "o/r"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            append_issue_lifecycle_event(
                repo,
                9,
                event_type="state_transition",
                summary="third",
                plate_root=root,
                extra={"marker_version": 3, "from": "review", "to": "merged"},
                transition_id="t3",
            )
            append_issue_lifecycle_event(
                repo,
                9,
                event_type="state_transition",
                summary="first",
                plate_root=root,
                extra={"marker_version": 1, "from": "ready", "to": "in_progress"},
                transition_id="t1",
            )
            append_issue_lifecycle_event(
                repo,
                9,
                event_type="state_transition",
                summary="second",
                plate_root=root,
                extra={"marker_version": 2, "from": "in_progress", "to": "review"},
                transition_id="t2",
            )
            timeline = build_issue_timeline(repo, 9, plate_root=root)
            summaries = [e["summary"] for e in timeline["events"]]
            self.assertEqual(summaries, ["first", "second", "third"])
            versions = [e["marker_version"] for e in timeline["events"]]
            self.assertEqual(versions, [1, 2, 3])

    def test_timeline_orders_unversioned_by_append_order(self):
        repo = "o/r"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for label in ("a", "b", "c"):
                append_issue_lifecycle_event(
                    repo,
                    2,
                    event_type="pm_decision",
                    summary=label,
                    plate_root=root,
                )
            timeline = build_issue_timeline(repo, 2, plate_root=root)
            self.assertEqual([e["summary"] for e in timeline["events"]], ["a", "b", "c"])

    def test_timeline_compact_under_2kb_for_50_events(self):
        repo = "o/r"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            long_summary = "x" * 400
            for i in range(50):
                append_issue_lifecycle_event(
                    repo,
                    77,
                    event_type="state_transition",
                    summary=f"{long_summary}-{i}",
                    plate_root=root,
                    extra={
                        "marker_version": i + 1,
                        "from": "ready",
                        "to": "in_progress",
                        "owner": "pm",
                        "actor": f"agent-{i}",
                        "spend": i * 0.5,
                        "allocation": 100.0,
                        "lease_id": f"lease-{i}",
                        "lease_class": "agent-seat",
                    },
                    links={"pull_request": f"https://github.com/o/r/pull/{i}"},
                    transition_id=f"tr-{i}",
                )
            timeline = build_issue_timeline(repo, 77, plate_root=root)
            compact = render_compact(timeline)
            self.assertLessEqual(len(compact.encode("utf-8")), COMPACT_BYTE_BUDGET)
            self.assertIn("|", compact)

    def test_timeline_json_schema(self):
        repo = "o/r"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            append_issue_lifecycle_event(
                repo,
                5,
                event_type="lease_take",
                summary="lease",
                plate_root=root,
                extra={
                    "marker_version": 1,
                    "from": "ready",
                    "to": "in_progress",
                    "owner": "o1",
                    "actor": "a1",
                    "spend": 1.25,
                    "allocation": 10.0,
                    "lease_id": "L1",
                    "lease_class": "agent-seat",
                },
                links={"issue": "https://github.com/o/r/issues/5"},
                transition_id="lease-1",
            )
            timeline = build_issue_timeline(repo, 5, plate_root=root)
            self.assertEqual(set(timeline.keys()), {"repo", "issue", "events", "count"})
            self.assertEqual(timeline["repo"], repo)
            self.assertEqual(timeline["issue"], 5)
            self.assertEqual(timeline["count"], 1)
            event = timeline["events"][0]
            self.assertTrue(_EVENT_KEYS.issubset(event.keys()))
            self.assertEqual(event["type"], "lease_take")
            self.assertEqual(event["from"], "ready")
            self.assertEqual(event["to"], "in_progress")
            self.assertEqual(event["owner"], "o1")
            self.assertEqual(event["actor"], "a1")
            self.assertEqual(event["spend"], 1.25)
            self.assertEqual(event["allocation"], 10.0)
            self.assertEqual(event["lease_id"], "L1")
            self.assertEqual(event["lease_class"], "agent-seat")
            self.assertIsInstance(event["time"], str)
            self.assertIn("ET", event["time"])
            json.dumps(timeline)

    def test_timeline_empty_issue(self):
        repo = "o/r"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            timeline = build_issue_timeline(repo, 404, plate_root=root)
            self.assertEqual(timeline["count"], 0)
            self.assertEqual(timeline["events"], [])
            self.assertEqual(render_compact(timeline), "")