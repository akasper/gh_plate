"""Tests for issue lifecycle timeline (#1423)."""

from __future__ import annotations

import json
import random
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from plate_core.issue_lifecycle_events import append_issue_lifecycle_event, mint_ulid
from plate_core.issue_timeline import (
    COMPACT_BYTE_BUDGET,
    build_issue_timeline,
    decode_ulid_timestamp_ms,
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
    def test_decode_ulid_timestamp_round_trip(self):
        known_ms = 1_767_008_156_421
        ulid = mint_ulid(known_ms)
        self.assertEqual(decode_ulid_timestamp_ms(ulid), known_ms)

    def test_timeline_formats_known_ulid_time_et(self):
        known_ms = 1_767_008_156_421
        repo = "o/r"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            with mock.patch(
                "plate_core.issue_lifecycle_events.mint_ulid",
                return_value=mint_ulid(known_ms),
            ):
                append_issue_lifecycle_event(
                    repo,
                    1,
                    event_type="state_transition",
                    summary="known-time",
                    plate_root=root,
                    transition_id="t",
                )
            timeline = build_issue_timeline(repo, 1, plate_root=root)
            self.assertEqual(timeline["events"][0]["time"], "2025-12-29 06:35 ET")
            self.assertNotIn("1984", timeline["events"][0]["time"])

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

    def test_timeline_interleaved_versioned_slots_regression(self):
        repo = "o/r"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            steps: list[tuple[str, dict[str, int] | None, str | None]] = [
                ("v3", {"marker_version": 3}, "t3"),
                ("plain", None, None),
                ("v2", {"marker_version": 2}, "t2"),
                ("v1", {"marker_version": 1}, "t1"),
            ]
            for summary, extra, transition_id in steps:
                kwargs: dict = {
                    "repo": repo,
                    "issue_number": 10,
                    "event_type": "state_transition",
                    "summary": summary,
                    "plate_root": root,
                }
                if extra is not None:
                    kwargs["extra"] = extra
                if transition_id is not None:
                    kwargs["transition_id"] = transition_id
                append_issue_lifecycle_event(**kwargs)
            timeline = build_issue_timeline(repo, 10, plate_root=root)
            self.assertEqual(
                [e["summary"] for e in timeline["events"]],
                ["v1", "plain", "v2", "v3"],
            )

    def test_timeline_ordering_property_random_logs(self):
        repo = "o/r"
        random.seed(1423)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for trial in range(120):
                issue = 10_000 + trial
                spec: list[tuple[str, int | None]] = []
                count = random.randint(3, 100)
                for i in range(count):
                    marker_version: int | None
                    if random.random() < 0.5:
                        marker_version = random.randint(1, 40)
                    else:
                        marker_version = None
                    summary = f"case{trial}-evt{i}"
                    spec.append((summary, marker_version))
                    if marker_version is None:
                        append_issue_lifecycle_event(
                            repo,
                            issue,
                            event_type="pm_decision",
                            summary=summary,
                            plate_root=root,
                        )
                    else:
                        append_issue_lifecycle_event(
                            repo,
                            issue,
                            event_type="state_transition",
                            summary=summary,
                            plate_root=root,
                            extra={"marker_version": marker_version},
                            transition_id=f"prop-{trial}-{i}",
                        )
                events = build_issue_timeline(repo, issue, plate_root=root)["events"]
                self.assertEqual(len(events), count)
                plain_slots = [i for i, (_, mv) in enumerate(spec) if mv is None]
                versioned_slots = [i for i, (_, mv) in enumerate(spec) if mv is not None]
                for slot in plain_slots:
                    self.assertEqual(events[slot]["summary"], spec[slot][0])
                out_versioned = [
                    (events[i]["marker_version"], events[i]["summary"]) for i in versioned_slots
                ]
                in_versioned = [(spec[i][1], spec[i][0]) for i in versioned_slots]
                self.assertEqual(sorted(out_versioned), sorted(in_versioned))
                versioned_keys = [
                    (
                        events[i]["marker_version"],
                        events[i]["event_id"],
                        events[i]["seq"],
                    )
                    for i in versioned_slots
                ]
                self.assertEqual(versioned_keys, sorted(versioned_keys))

    def test_timeline_mixed_versioned_and_unversioned_keeps_append_order(self):
        repo = "o/r"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            append_issue_lifecycle_event(
                repo,
                8,
                event_type="pm_decision",
                summary="old-unversioned",
                plate_root=root,
            )
            append_issue_lifecycle_event(
                repo,
                8,
                event_type="state_transition",
                summary="new-versioned",
                plate_root=root,
                extra={"marker_version": 1},
                transition_id="mv1",
            )
            timeline = build_issue_timeline(repo, 8, plate_root=root)
            self.assertEqual(
                [e["summary"] for e in timeline["events"]],
                ["old-unversioned", "new-versioned"],
            )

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

    def test_timeline_reads_log_from_subdirectory_via_git_toplevel(self):
        repo = "o/r"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            sub = root / "src" / "nested"
            sub.mkdir(parents=True)
            subprocess.run(["git", "init"], cwd=root, capture_output=True, check=True)
            with mock.patch("pathlib.Path.cwd", return_value=sub):
                append_issue_lifecycle_event(
                    repo,
                    3,
                    event_type="error",
                    summary="seen-from-subdir",
                )
                timeline = build_issue_timeline(repo, 3)
            self.assertEqual(timeline["count"], 1)
            self.assertEqual(timeline["events"][0]["summary"], "seen-from-subdir")

    def test_timeline_tolerates_non_numeric_seq(self):
        repo = "o/r"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / ".agentic" / "events" / "o-r" / "issue-1.jsonl"
            log.parent.mkdir(parents=True)
            log.write_text(
                json.dumps(
                    {
                        "event_id": mint_ulid(1_700_000_000_000),
                        "type": "error",
                        "summary": "bad-seq",
                        "seq": "not-a-number",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            timeline = build_issue_timeline(repo, 1, plate_root=root)
            self.assertEqual(timeline["count"], 1)
            self.assertEqual(timeline["events"][0]["seq"], 0)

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
        known_ms = 1_767_008_156_421
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch(
                "plate_core.issue_lifecycle_events.mint_ulid",
                return_value=mint_ulid(known_ms),
            ):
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
            self.assertEqual(event["time"], "2025-12-29 06:35 ET")
            json.dumps(timeline)

    def test_timeline_empty_issue(self):
        repo = "o/r"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            timeline = build_issue_timeline(repo, 404, plate_root=root)
            self.assertEqual(timeline["count"], 0)
            self.assertEqual(timeline["events"], [])
            self.assertEqual(render_compact(timeline), "")

    def test_cmd_issue_timeline_empty_message(self):
        from argparse import Namespace

        from plate_core.cli import cmd_issue_timeline

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch(
                "plate_core.issue_timeline.resolve_events_plate_root",
                return_value=root,
            ), mock.patch("plate_core.cli.resolve_repo", return_value="o/r"):
                buf = []
                with mock.patch("builtins.print", side_effect=buf.append):
                    code = cmd_issue_timeline(Namespace(repo=None, issue=99, json=False))
        self.assertEqual(code, 0)
        self.assertEqual(buf, ["no lifecycle events for o/r#99"])
