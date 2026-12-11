"""Tests for stub issue authoring + refinement lifecycle (#637)."""

from __future__ import annotations

import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from plate_core.github_client import GhApiError, GhClient
from plate_core.state_store import IllegalTransition, locked_json
from plate_core.stubs import (
    STUB_DRAFT_MACHINE,
    STUB_DRAFT_STATUS_DOC,
    _CREATE_AMBIGUOUS_META,
    _RESUME_LIST_CAP_ERROR,
    _empty_store,
    _issue_body_matches_draft,
    _list_issue_for_draft_resume,
    _store_path,
    abandon_stub_create,
    author_stub,
    create_stub_issue,
    detect_issue_type,
    estimate_stub_cost,
    list_stubs,
    refine_stub,
    render_stub_marker,
    stub_draft_reachable_states,
    stub_draft_transition,
    stubs_feed_items,
)


class TestDetectType(unittest.TestCase):
    def test_keywords(self):
        self.assertEqual(detect_issue_type("fix the broken login bug"), "Bug")
        self.assertEqual(detect_issue_type("research competitor pricing"), "Research")
        self.assertEqual(detect_issue_type("should we adopt X?"), "Question")
        self.assertEqual(detect_issue_type("add marketplace packaging support"), "Feature")
        self.assertEqual(detect_issue_type("roadmap epic for autonomy"), "Epic")
        self.assertEqual(detect_issue_type("anything", hint="Task"), "Task")
        self.assertEqual(detect_issue_type("Improve CI reliability"), "Hardening")
        self.assertEqual(detect_issue_type("Make CI reliable"), "Hardening")


class TestAuthorRefine(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_author_labels_and_body(self):
        r = author_stub(
            "Add feed ranking for cost signals",
            issue_type="Feature",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertTrue(r["ok"])
        self.assertIn("cost_estimate_tokens", r)
        d = r["draft"]
        self.assertEqual(d["issue_type"], "Feature")
        self.assertIn("status:stub", d["labels"])
        self.assertIn("need:refinement", d["labels"])
        self.assertIn("Feature", d["labels"])
        self.assertIn("Acceptance criteria", d["body"])
        self.assertTrue(list_stubs(base_dir=self.base))

    def test_budget_blocks_on_durable_would_pause_risk_off(self):
        """#877: author_stub blocks on would_pause even when est < remaining."""
        from unittest.mock import patch

        from plate_core.autonomy import save_budget_spend

        bdir = self.base / "budget"
        today = (
            __import__("datetime")
            .datetime.now(__import__("datetime").timezone.utc)
            .date()
            .isoformat()
        )
        save_budget_spend(
            {
                "date": today,
                "spent_today": 45000,
                "spent_this_cycle": 0,
                "spent_usd_today": 0.0,
            },
            base_dir=bdir,
        )

        class _Cfg:
            autonomy = {
                "enabled": False,
                "risk_tolerance": "off",
                "token_budget": {
                    "daily": 50000,
                    "per_cycle": 10000,
                    "action": "pause",
                },
            }

        with patch("plate_core.autonomy.load_plate_config", return_value=_Cfg()):
            out = author_stub(
                "Add feed ranking for cost signals",
                issue_type="Feature",
                base_dir=self.base,
                persist=False,
                use_live_budget=True,
            )

        self.assertFalse(out.get("ok"), out)
        self.assertTrue(out.get("blocked"))
        self.assertIn("budget", out.get("error") or "")
        self.assertTrue(out.get("would_pause_next_cycle"))
        self.assertEqual(out.get("budget_remaining"), 5000)

    def test_refine_and_ready(self):
        r = author_stub(
            "Investigate MCP latency",
            issue_type="Research",
            base_dir=self.base,
            use_live_budget=False,
        )
        did = r["draft"]["id"]
        ref = refine_stub(
            did,
            add_acceptance=["Document method", "Cite sources"],
            answers={"scope": "plate-core only"},
            base_dir=self.base,
        )
        self.assertTrue(ref["ok"])
        self.assertEqual(ref["draft"]["status"], "refining")
        self.assertIn("Document method", ref["draft"]["acceptance_criteria"])
        ready = refine_stub(did, mark_ready=True, base_dir=self.base)
        self.assertEqual(ready["draft"]["status"], "ready")
        self.assertIn("status:ready-to-work", ready["draft"]["labels"])
        self.assertNotIn("status:stub", ready["draft"]["labels"])

    def test_create_dry_run(self):
        r = author_stub(
            "broken CI on labels",
            issue_type="Bug",
            base_dir=self.base,
            use_live_budget=False,
        )
        c = create_stub_issue(
            r["draft"]["id"], dry_run=True, base_dir=self.base, use_live_budget=False
        )
        self.assertTrue(c["ok"])
        self.assertTrue(c["dry_run"])
        self.assertTrue(c["would_create"])
        self.assertIn("Bug", c["labels"])
        self.assertIn("cost_estimate_tokens", c)

    def test_create_dry_run_never_charges_live_budget(self):
        from plate_core.autonomy import load_budget_spend

        r = author_stub(
            "broken CI on labels",
            issue_type="Bug",
            base_dir=self.base,
            use_live_budget=False,
        )
        root_before = int((load_budget_spend() or {}).get("spent_today") or 0)
        c = create_stub_issue(
            r["draft"]["id"],
            dry_run=True,
            base_dir=self.base,
            use_live_budget=True,
        )
        self.assertTrue(c["ok"])
        self.assertNotIn("budget_charge", c)
        self.assertTrue(
            any("skipped budget charge" in n for n in (c.get("notes") or []))
        )
        self.assertEqual(
            int((load_budget_spend() or {}).get("spent_today") or 0), root_before
        )
        local = load_budget_spend(base_dir=self.base / "budget")
        self.assertEqual(int(local.get("spent_today") or 0), 0)

    def test_create_apply_mocked(self):
        r = author_stub(
            "design wireframes for feed",
            issue_type="Design",
            base_dir=self.base,
            use_live_budget=False,
        )
        mock = MagicMock()
        mock.api.side_effect = lambda url, method="GET", fields=None, retries=3, **kwargs: (
            {"number": 99, "html_url": "https://example.com/99"}
            if method == "POST"
            else []
        )
        c = create_stub_issue(
            r["draft"]["id"],
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertTrue(c["ok"])
        self.assertEqual(c["number"], 99)
        post_call = next(
            c for c in mock.api.call_args_list if c.kwargs.get("method") == "POST"
        )
        self.assertEqual(post_call.kwargs.get("retries"), 1)
        updated = list_stubs(status="created", base_dir=self.base)
        self.assertEqual(len(updated), 1)
        self.assertEqual(updated[0]["github_number"], 99)

    def test_feed(self):
        author_stub(
            "Question about release cadence",
            base_dir=self.base,
            use_live_budget=False,
        )
        feed = stubs_feed_items(base_dir=self.base)
        self.assertTrue(feed)
        self.assertIn("ask_user_question", feed[0])

    def test_budget_gate(self):
        est = estimate_stub_cost(create=False)
        self.assertTrue(est["ok"])
        self.assertGreater(est["estimated_tokens"], 0)
        blocked = author_stub(
            "Add feature under budget",
            base_dir=self.base,
            budget_remaining=10,
            use_live_budget=False,
        )
        self.assertFalse(blocked["ok"])
        self.assertTrue(blocked.get("blocked"))
        self.assertIn("budget", blocked.get("error") or "")
        ok = author_stub(
            "Add feature ok",
            base_dir=self.base,
            budget_remaining=est["estimated_tokens"] + 500,
            use_live_budget=False,
        )
        self.assertTrue(ok["ok"])
        c_block = create_stub_issue(
            ok["draft"]["id"],
            dry_run=False,
            budget_remaining=10,
            use_live_budget=False,
            base_dir=self.base,
        )
        self.assertFalse(c_block["ok"])
        self.assertTrue(c_block.get("blocked"))


class TestStubDraftStateMachine(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_no_phantom_states(self):
        documented = set(STUB_DRAFT_STATUS_DOC.split(" | "))
        self.assertEqual(documented, set(STUB_DRAFT_MACHINE.states))
        self.assertEqual(documented, stub_draft_reachable_states())
        assigned_targets = {
            to_state for (_f, _e), to_state in STUB_DRAFT_MACHINE.table.items()
        }
        assigned_targets.add(STUB_DRAFT_MACHINE.initial)
        self.assertEqual(documented, assigned_targets)

    def test_transitions_table(self):
        with self.assertRaises(IllegalTransition):
            stub_draft_transition("created", "refine")
        self.assertEqual(stub_draft_transition("ready", "refine"), "refining")
        self.assertEqual(stub_draft_transition("refining", "begin_create"), "pending_create")
        self.assertEqual(stub_draft_transition("ready", "mark_ready"), "ready")

        r = author_stub(
            "Add feed ranking",
            issue_type="Feature",
            base_dir=self.base,
            use_live_budget=False,
        )
        did = r["draft"]["id"]
        path = _store_path(self.base)
        with locked_json(path, missing_factory=_empty_store) as data:
            row = next(d for d in data["drafts"] if d["id"] == did)
            row["status"] = "created"
            row["github_number"] = 1
            row["github_url"] = "https://example.com/1"
        bad = refine_stub(did, note="nope", base_dir=self.base)
        self.assertFalse(bad.get("ok"))
        self.assertIn("created", bad.get("error") or "")

    def test_mark_ready_after_create_rejected(self):
        r = author_stub(
            "Broken login",
            issue_type="Bug",
            base_dir=self.base,
            use_live_budget=False,
        )
        did = r["draft"]["id"]
        mock = MagicMock()
        mock.api.side_effect = lambda url, method="GET", fields=None, retries=3, **kwargs: (
            {"number": 42, "html_url": "https://example.com/42"}
            if method == "POST"
            else []
        )
        create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        before = list_stubs(status="created", base_dir=self.base)[0]["labels"]
        out = refine_stub(did, mark_ready=True, base_dir=self.base)
        self.assertFalse(out.get("ok"))
        self.assertIn("mark ready", (out.get("error") or "").lower())
        after = list_stubs(status="created", base_dir=self.base)[0]["labels"]
        self.assertEqual(before, after)

    def test_create_crash_resume(self):
        r = author_stub(
            "design wireframes for feed",
            issue_type="Design",
            base_dir=self.base,
            use_live_budget=False,
        )
        did = r["draft"]["id"]
        marker_body = render_stub_marker({"id": did, "status": "stub"})
        path = _store_path(self.base)
        with locked_json(path, missing_factory=_empty_store) as data:
            row = next(d for d in data["drafts"] if d["id"] == did)
            row["status"] = "pending_create"
            row.setdefault("metadata", {})["pending_create_at"] = row.get("updated_at")

        mock = MagicMock()

        def _api(url, method="GET", fields=None, retries=3, **kwargs):
            if method == "POST":
                raise AssertionError("POST must not run when issue already exists")
            if "/issues?" in url:
                return [
                    {
                        "title": "other",
                        "number": 77,
                        "html_url": "https://example.com/77",
                        "body": f"pre\n{marker_body}\n",
                    }
                ]
            return []

        mock.api.side_effect = _api
        c = create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertTrue(c.get("ok"), c)
        self.assertEqual(c.get("number"), 77)
        self.assertTrue(c.get("resumed"))
        self.assertFalse(
            any(c.kwargs.get("method") == "POST" for c in mock.api.call_args_list)
        )
        updated = list_stubs(status="created", base_dir=self.base)
        self.assertEqual(updated[0]["github_number"], 77)

    def test_resume_list_query_encoded(self):
        mock = MagicMock(return_value=[])
        _list_issue_for_draft_resume(
            mock, "akasper/plate", "stub-deadbeef", "2026-01-01T00:00:00+00:00"
        )
        url = mock.api.call_args[0][0]
        self.assertIn("/issues?", url)
        self.assertNotIn(" ", url)
        self.assertEqual(mock.api.call_args.kwargs.get("retries"), 1)

    def test_resume_list_error_stays_pending(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        path = _store_path(self.base)
        with locked_json(path, missing_factory=_empty_store) as data:
            row = next(d for d in data["drafts"] if d["id"] == did)
            row["status"] = "pending_create"
        mock = MagicMock()
        mock.api.side_effect = RuntimeError("PROTOCOL_ERROR")
        out = create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertFalse(out.get("ok"))
        self.assertEqual(
            list_stubs(status="pending_create", base_dir=self.base)[0]["status"],
            "pending_create",
        )

    def test_create_failed_returns_to_ready(self):
        r = author_stub("x", issue_type="Feature", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        refine_stub(did, mark_ready=True, base_dir=self.base)
        mock = MagicMock()

        def _api(url, method="GET", fields=None, retries=3, **kwargs):
            if "/issues?" in url:
                return []
            if method == "POST":
                raise GhApiError("HTTP 422 Validation Failed")
            return []

        mock.api.side_effect = _api
        out = create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertFalse(out.get("ok"))
        self.assertEqual(list_stubs(status="ready", base_dir=self.base)[0]["status"], "ready")

    def test_post_ambiguous_failure_keeps_pending_create(self):
        r = author_stub("x", issue_type="Feature", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        mock = MagicMock()
        mock.api.side_effect = GhApiError("HTTP 503 Service Unavailable")
        out = create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertFalse(out.get("ok"))
        self.assertEqual(out.get("status"), "pending_create")
        self.assertEqual(
            list_stubs(status="pending_create", base_dir=self.base)[0]["status"],
            "pending_create",
        )

    def test_post_timeout_keeps_pending_for_resume(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        mock = MagicMock()
        mock.api.side_effect = GhApiError("connection timeout after POST")
        create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertEqual(
            list_stubs(status="pending_create", base_dir=self.base)[0]["status"],
            "pending_create",
        )

    def test_empty_post_response_not_created(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        mock = MagicMock()
        mock.api.return_value = {}
        out = create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertFalse(out.get("ok"))
        self.assertEqual(out.get("status"), "pending_create")
        row = list_stubs(status="all", base_dir=self.base)[0]
        self.assertIsNone(row.get("github_number"))
        self.assertEqual(row.get("status"), "pending_create")

    def test_resume_requires_exact_marker_id(self):
        did = "stub-exactid01"
        wrong = render_stub_marker({"id": "stub-other", "status": "stub"})
        right = render_stub_marker({"id": did, "status": "stub"})
        self.assertFalse(
            _issue_body_matches_draft(
                {"body": f"quoted below:\n{wrong}\n"},
                did,
            )
        )
        self.assertTrue(
            _issue_body_matches_draft(
                {"body": f"{wrong}\n{right}"},
                did,
            )
        )

    def test_stub_marker_payload_uses_last_block(self):
        from plate_core.stubs import _stub_marker_payload

        first = render_stub_marker({"id": "stub-old", "status": "stub"})
        last = render_stub_marker({"id": "stub-new", "status": "stub"})
        payload = _stub_marker_payload(f"{first}\n{last}")
        self.assertEqual(payload.get("id"), "stub-new")

    def test_abandon_stub_create(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        path = _store_path(self.base)
        with locked_json(path, missing_factory=_empty_store) as data:
            row = next(d for d in data["drafts"] if d["id"] == did)
            row["status"] = "pending_create"
            row.setdefault("metadata", {})["pending_create_from"] = "draft"
            row["metadata"]["pending_create_at"] = row.get("updated_at")
        mock = MagicMock()
        mock.api.return_value = []
        out = abandon_stub_create(
            did,
            base_dir=self.base,
            client=mock,
            repo="akasper/plate",
        )
        self.assertTrue(out.get("ok"))
        row = list_stubs(status="draft", base_dir=self.base)[0]
        self.assertEqual(row["status"], "draft")
        self.assertIn("pending_create_at", row.get("metadata") or {})

    def test_list_page_cap_skips_post(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        path = _store_path(self.base)
        with locked_json(path, missing_factory=_empty_store) as data:
            row = next(d for d in data["drafts"] if d["id"] == did)
            row["status"] = "pending_create"
            row.setdefault("metadata", {})["pending_create_at"] = row.get("updated_at")

        def _fake_page(url, method="GET", fields=None, retries=3, **kwargs):
            if method == "POST":
                raise AssertionError("POST must not run when list cap hit")
            if "/issues?" not in url:
                return {}
            return [{"number": n, "title": "noise"} for n in range(100)]

        mock = MagicMock()
        mock.api.side_effect = _fake_page
        out = create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertFalse(out.get("ok"))
        self.assertTrue(out.get("list_capped"))
        self.assertIn(_RESUME_LIST_CAP_ERROR, out.get("error") or "")

    def test_ambiguous_flag_prevents_later_rollback(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        path = _store_path(self.base)
        with locked_json(path, missing_factory=_empty_store) as data:
            row = next(d for d in data["drafts"] if d["id"] == did)
            row["status"] = "pending_create"
            row.setdefault("metadata", {})[_CREATE_AMBIGUOUS_META] = True
        mock = MagicMock()

        def _api(url, method="GET", fields=None, retries=3, **kwargs):
            if "/issues?" in url:
                return []
            if method == "POST":
                raise GhApiError("HTTP 422 Validation Failed")
            return {}

        mock.api.side_effect = _api
        out = create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertFalse(out.get("ok"))
        self.assertTrue(out.get("needs_force_abandon"))
        self.assertEqual(
            list_stubs(status="pending_create", base_dir=self.base)[0]["status"],
            "pending_create",
        )

    def test_context_deadline_is_ambiguous_not_abandon(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        mock = MagicMock()

        def _api(url, method="GET", fields=None, retries=3, **kwargs):
            if "/issues?" in url:
                return []
            if method == "POST":
                raise GhApiError("context deadline exceeded")
            return {}

        mock.api.side_effect = _api
        out = create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertFalse(out.get("ok"))
        self.assertFalse(out.get("abandoned"))
        self.assertEqual(
            list_stubs(status="pending_create", base_dir=self.base)[0]["status"],
            "pending_create",
        )

    def test_list_failure_releases_lease(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        path = _store_path(self.base)
        with locked_json(path, missing_factory=_empty_store) as data:
            row = next(d for d in data["drafts"] if d["id"] == did)
            row["status"] = "pending_create"
        mock = MagicMock()
        mock.api.side_effect = RuntimeError("list boom")
        create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        row = list_stubs(status="all", base_dir=self.base)[0]
        self.assertNotIn("pending_create_owner", row.get("metadata") or {})

    def test_list_skips_pull_requests(self):
        did = "stub-prskip01"
        marker = render_stub_marker({"id": did, "status": "stub"})
        mock = MagicMock()
        mock.api.return_value = [
            {"number": 1, "pull_request": {"url": "http://example/pr/1"}},
            {
                "number": 2,
                "body": marker,
                "html_url": "https://example.com/2",
            },
        ]
        found, err = _list_issue_for_draft_resume(
            mock, "akasper/plate", did, "2026-01-01T00:00:00+00:00"
        )
        self.assertIsNone(err)
        self.assertEqual(found.get("number"), 2)

    def test_non_http_error_stays_pending_create(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        mock = MagicMock()

        def _api(url, method="GET", fields=None, retries=3, **kwargs):
            if "/issues?" in url:
                return []
            if method == "POST":
                raise ValueError("unexpected local failure")
            return []

        mock.api.side_effect = _api
        out = create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertFalse(out.get("ok"))
        self.assertFalse(out.get("abandoned"))
        self.assertEqual(
            list_stubs(status="pending_create", base_dir=self.base)[0]["status"],
            "pending_create",
        )

    def test_broad_scan_after_filtered_miss_relabel(self):
        r = author_stub("x", issue_type="Feature", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        marker = render_stub_marker({"id": did, "status": "stub"})
        calls: list[str] = []

        def _api(url, method="GET", fields=None, retries=3, **kwargs):
            if method == "POST":
                raise AssertionError("POST must not run when broad scan finds issue")
            if "/issues?" in url:
                calls.append(url)
                if "labels=" in url:
                    return []
                return [{"number": 9, "body": marker, "html_url": "https://example.com/9"}]
            return []

        mock = MagicMock()
        mock.api.side_effect = _api
        out = create_stub_issue(
            did,
            dry_run=False,
            client=mock,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("number"), 9)
        self.assertTrue(any("labels=" in u for u in calls))
        self.assertTrue(any("labels=" not in u for u in calls))

    def test_abandon_refuses_ambiguous_without_force(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        path = _store_path(self.base)
        with locked_json(path, missing_factory=_empty_store) as data:
            row = next(d for d in data["drafts"] if d["id"] == did)
            row["status"] = "pending_create"
            row.setdefault("metadata", {})[_CREATE_AMBIGUOUS_META] = True
        mock = MagicMock()
        mock.api.return_value = []
        out = abandon_stub_create(did, base_dir=self.base, client=mock, repo="akasper/plate")
        self.assertFalse(out.get("ok"))
        self.assertTrue(out.get("needs_force_abandon"))

    def test_abandon_links_existing_issue(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        marker = render_stub_marker({"id": did, "status": "stub"})
        path = _store_path(self.base)
        with locked_json(path, missing_factory=_empty_store) as data:
            row = next(d for d in data["drafts"] if d["id"] == did)
            row["status"] = "pending_create"
        mock = MagicMock()
        mock.api.return_value = [
            {"number": 88, "body": marker, "html_url": "https://example.com/88"}
        ]
        out = abandon_stub_create(did, base_dir=self.base, client=mock, repo="akasper/plate")
        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("status"), "created")
        self.assertEqual(list_stubs(status="created", base_dir=self.base)[0]["github_number"], 88)

    def test_abandon_finds_issue_two_hours_after_pending_create_at(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        marker = render_stub_marker({"id": did, "status": "stub"})
        old_at = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        path = _store_path(self.base)
        with locked_json(path, missing_factory=_empty_store) as data:
            row = next(d for d in data["drafts"] if d["id"] == did)
            row["status"] = "pending_create"
            row.setdefault("metadata", {})["pending_create_at"] = old_at
        mock = MagicMock()

        def _api(url, method="GET", fields=None, retries=3, **kwargs):
            if "/issues?" not in url:
                return {}
            self.assertIn("since=", url)
            return [{"number": 44, "body": marker, "html_url": "https://example.com/44"}]

        mock.api.side_effect = _api
        out = abandon_stub_create(did, base_dir=self.base, client=mock, repo="akasper/plate")
        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("number"), 44)

    @patch("plate_core.stubs._CREATE_POST_TIMEOUT_SEC", 0.15)
    def test_create_post_subprocess_timeout_bounded(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        posts: list[int] = []

        def runner(cmd, **kwargs):
            if "-X" in cmd and cmd[cmd.index("-X") + 1] == "POST":
                posts.append(1)
                assert kwargs.get("timeout") == 0.15
                time.sleep(0.5)
                return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")

        gh = GhClient(runner=runner)
        out = create_stub_issue(
            did,
            dry_run=False,
            client=gh,
            repo="akasper/plate",
            base_dir=self.base,
            use_live_budget=False,
        )
        self.assertFalse(out.get("ok"))
        self.assertEqual(len(posts), 1)
        self.assertEqual(
            list_stubs(status="pending_create", base_dir=self.base)[0]["status"],
            "pending_create",
        )

    @patch("plate_core.stubs._CREATE_POST_TIMEOUT_SEC", 0.15)
    def test_concurrent_create_timeout_only_one_post(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]
        posts: list[int] = []
        post_lock = threading.Lock()
        barrier = threading.Barrier(2)

        def runner(cmd, **kwargs):
            if "-X" in cmd and cmd[cmd.index("-X") + 1] == "POST":
                with post_lock:
                    posts.append(1)
                time.sleep(0.5)
                return subprocess.CompletedProcess(
                    cmd, 0, stdout='{"number":1,"html_url":"https://x/1"}', stderr=""
                )
            return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")

        gh = GhClient(runner=runner)
        results: list[dict] = []

        def worker():
            barrier.wait()
            results.append(
                create_stub_issue(
                    did,
                    dry_run=False,
                    client=gh,
                    repo="akasper/plate",
                    base_dir=self.base,
                    use_live_budget=False,
                )
            )

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(posts), 1)

    def test_concurrent_resume_single_post(self):
        r = author_stub("x", base_dir=self.base, use_live_budget=False)
        did = r["draft"]["id"]

        post_count = 0
        post_lock = threading.Lock()
        barrier = threading.Barrier(2)

        def _api(url, method="GET", fields=None, retries=3, **kwargs):
            nonlocal post_count
            if "/issues?" in url:
                return []
            if method == "POST":
                with post_lock:
                    post_count += 1
                time.sleep(0.08)
                return {"number": 55, "html_url": "https://example.com/55"}
            return []

        mock = MagicMock()
        mock.api.side_effect = _api
        results: list[dict] = []

        def worker():
            barrier.wait()
            results.append(
                create_stub_issue(
                    did,
                    dry_run=False,
                    client=mock,
                    repo="akasper/plate",
                    base_dir=self.base,
                    use_live_budget=False,
                )
            )

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(post_count, 1)
        created_rows = list_stubs(status="created", base_dir=self.base)
        self.assertEqual(len(created_rows), 1)
        self.assertEqual(created_rows[0]["github_number"], 55)


if __name__ == "__main__":
    unittest.main()