"""Edge-case unit tests for pr_watch_backoff and pr_watch_caps (#1581)."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from plate_core.pr_watch_backoff import (
    Backoff,
    SystemWatchClock,
    _pr_closed_unmerged,
    should_stop,
)
from plate_core.pr_watch_caps import (
    CAP_NOTE_MARKER,
    CapLedger,
    WatchCaps,
    caps_path,
    check_caps,
    has_cap_note,
    load_ledger,
    save_ledger,
    status_line,
)

UTC = timezone.utc


class _MarkerComment:
    def __str__(self) -> str:
        return f"hi {CAP_NOTE_MARKER} bye"


class TestSystemWatchClockEdges(unittest.TestCase):
    def test_now_is_tz_aware_utc(self) -> None:
        now = SystemWatchClock().now()
        self.assertIsNotNone(now.tzinfo)
        self.assertEqual(now.utcoffset(), timedelta(0))

    def test_sleep_delegates_to_time_sleep(self) -> None:
        with mock.patch("plate_core.pr_watch_backoff.time.sleep") as sleep:
            SystemWatchClock().sleep(0.5)
        sleep.assert_called_once_with(0.5)


class TestShouldStopEdges(unittest.TestCase):
    def setUp(self) -> None:
        self.start = datetime(2026, 1, 1, tzinfo=UTC)
        self.now = self.start + timedelta(hours=1)

    def test_lowercase_and_merged_marker_variants(self) -> None:
        self.assertEqual(should_stop({"state": "merged"}, self.start, self.now, 24.0), "merged")
        self.assertEqual(
            should_stop({"mergedAt": "2026-01-01T00:00:00Z"}, self.start, self.now, 24.0),
            "merged",
        )
        self.assertEqual(should_stop({"merged_at": "x"}, self.start, self.now, 24.0), "merged")

    def test_closed_marker_variants(self) -> None:
        self.assertEqual(should_stop({"state": "closed"}, self.start, self.now, 24.0), "closed")
        self.assertEqual(should_stop({"closed": True}, self.start, self.now, 24.0), "closed")
        self.assertEqual(should_stop({"closedAt": "x"}, self.start, self.now, 24.0), "closed")
        self.assertEqual(should_stop({"closed_at": "x"}, self.start, self.now, 24.0), "closed")

    def test_max_hours_zero_disables_budget(self) -> None:
        far = self.start + timedelta(hours=1000)
        self.assertIsNone(should_stop({"state": "OPEN"}, self.start, far, max_hours=0))

    def test_non_string_state_boundary(self) -> None:
        exact = self.start + timedelta(hours=5)
        just_under = exact - timedelta(microseconds=1)
        self.assertEqual(
            should_stop({"state": 5}, self.start, exact, max_hours=5.0),
            "max_hours_exceeded",
        )
        self.assertIsNone(should_stop({"state": 5}, self.start, just_under, max_hours=5.0))

    def test_closed_unmerged_false_when_merged(self) -> None:
        self.assertFalse(_pr_closed_unmerged({"merged": True, "state": "CLOSED"}))


class TestBackoffEdges(unittest.TestCase):
    def test_factor_three_clamps_to_max_and_resets(self) -> None:
        b = Backoff(min_interval=10, max_interval=50, factor=3.0)
        self.assertEqual([b.next_interval(False) for _ in range(4)], [10, 30, 50, 50])
        self.assertEqual(b.next_interval(True), 10)
        self.assertEqual(b.next_interval(False), 10)


class TestLedgerEdges(unittest.TestCase):
    def test_load_missing_with_naive_now(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "missing.caps.json"
            now = datetime(2026, 1, 2, 3, 4, 5)
            ledger = load_ledger(path, now=now)
            self.assertEqual(ledger.started_at, "2026-01-02T03:04:05")
            self.assertEqual(ledger.wakes, 0)
            self.assertIsNone(ledger.paused_reason)

    def test_save_creates_nested_dir_and_round_trips_caps(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "a" / "b" / "ledger.caps.json"
            ledger = CapLedger(
                started_at="2026-01-02T03:04:05+00:00",
                wakes=4,
                cap_note_posted=True,
                max_wakes=7,
                max_hours=9.5,
            )
            save_ledger(path, ledger)
            self.assertTrue(path.is_file())
            loaded = load_ledger(path)
            self.assertEqual(loaded.max_wakes, 7)
            self.assertEqual(loaded.max_hours, 9.5)
            self.assertTrue(loaded.cap_note_posted)
            self.assertEqual(loaded, ledger)


class TestCheckCapsEdges(unittest.TestCase):
    def test_manual_pause_is_returned_unchanged(self) -> None:
        ledger = CapLedger(started_at="2026-01-01T00:00:00", paused_reason="manual")
        now = datetime(2026, 1, 1, 1, 0, tzinfo=UTC)
        self.assertEqual(check_caps(ledger, WatchCaps(), now), "manual")
        self.assertEqual(ledger.paused_reason, "manual")

    def test_naive_aware_mixing_computes_one_hour(self) -> None:
        aware_now = datetime(2026, 1, 1, 1, 0, tzinfo=UTC)
        naive_now = datetime(2026, 1, 1, 1, 0)

        naive_ledger = CapLedger(started_at="2026-01-01T00:00:00", wakes=0)
        self.assertEqual(
            check_caps(naive_ledger, WatchCaps(max_wakes=10, max_hours=1.0), aware_now),
            "max hours reached (1h)",
        )

        aware_ledger = CapLedger(started_at="2026-01-01T00:00:00+00:00", wakes=0)
        self.assertEqual(
            check_caps(aware_ledger, WatchCaps(max_wakes=10, max_hours=1.0), naive_now),
            "max hours reached (1h)",
        )

    def test_under_budget_returns_none(self) -> None:
        ledger = CapLedger(started_at="2026-01-01T00:00:00", wakes=0)
        now = datetime(2026, 1, 1, 1, 0, tzinfo=UTC)
        self.assertIsNone(check_caps(ledger, WatchCaps(max_wakes=10, max_hours=2.0), now))


class TestStatusLineEdges(unittest.TestCase):
    def setUp(self) -> None:
        self.start = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
        self.caps = WatchCaps(max_wakes=10, max_hours=12.0)

    def test_tiny_elapsed_formats_zero(self) -> None:
        ledger = CapLedger(started_at=self.start.isoformat())
        now = self.start + timedelta(hours=0.01)
        self.assertEqual(status_line(ledger, self.caps, now), "wakes 0/10, 0h/12h")

    def test_exact_whole_hours(self) -> None:
        ledger = CapLedger(started_at=self.start.isoformat(), wakes=3)
        now = self.start + timedelta(hours=2)
        self.assertEqual(status_line(ledger, self.caps, now), "wakes 3/10, 2h/12h")

    def test_fractional_hours(self) -> None:
        ledger = CapLedger(started_at=self.start.isoformat(), wakes=3)
        now = self.start + timedelta(hours=2, minutes=30)
        self.assertEqual(status_line(ledger, self.caps, now), "wakes 3/10, 2.5h/12h")

    def test_naive_aware_mixing(self) -> None:
        naive_ledger = CapLedger(started_at="2026-01-01T00:00:00")
        aware_now = datetime(2026, 1, 1, 2, 0, tzinfo=UTC)
        self.assertEqual(status_line(naive_ledger, self.caps, aware_now), "wakes 0/10, 2h/12h")

        aware_ledger = CapLedger(started_at="2026-01-01T00:00:00+00:00")
        naive_now = datetime(2026, 1, 1, 2, 0)
        self.assertEqual(status_line(aware_ledger, self.caps, naive_now), "wakes 0/10, 2h/12h")

    def test_negative_elapsed_clamps_to_zero(self) -> None:
        ledger = CapLedger(started_at=self.start.isoformat())
        now = self.start - timedelta(hours=1)
        self.assertEqual(status_line(ledger, self.caps, now), "wakes 0/10, 0h/12h")


class TestHasCapNoteEdges(unittest.TestCase):
    def test_non_matching_comment_shapes(self) -> None:
        self.assertFalse(has_cap_note([123, None]))
        self.assertFalse(has_cap_note([{"body": None}]))

    def test_marker_in_str_and_string_comment(self) -> None:
        self.assertTrue(has_cap_note([_MarkerComment()]))
        self.assertTrue(has_cap_note(["x " + CAP_NOTE_MARKER]))


class TestCapsPathEdges(unittest.TestCase):
    def test_rejects_dot_component_and_space(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for repo in ("a/.", "a/b c"):
                with self.subTest(repo=repo):
                    with self.assertRaises(ValueError):
                        caps_path(repo, 42, root=root)


if __name__ == "__main__":
    unittest.main()
