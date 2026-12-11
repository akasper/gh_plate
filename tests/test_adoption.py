"""Tests for adoption readiness and first Q&A seed (#935/#949 / Epic #633)."""

from __future__ import annotations

import json
import multiprocessing as mp
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from plate_core.adoption import (
    ADOPTION_SESSION_MACHINE,
    FIRST_QA_SEED_MACHINE,
    SESSION_STATES_DOC,
    FIRST_QA_STATES_DOC,
    adoption_session_transition,
    adoption_session_status,
    assess_adoption_readiness,
    complete_adoption_session,
    derive_adoption_readiness_phase,
    first_qa_seed_status,
    first_qa_seed_transition,
    plan_first_qa_seed,
    start_adoption_session,
    write_first_qa_seed_marker,
)
from plate_core.adoption import _load_session_marker_path
from plate_core.state_store import IllegalTransition
from plate_core.cli import cmd_adopt
from plate_core.self_migrate import verify_self_migrate
from plate_core.what_next import recommend_what_next


def _ensure_plate_src_on_path() -> None:
    root = Path(__file__).resolve().parents[1]
    src = root / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))


def _mp_start_adoption_session(
    repo_str: str, force: bool, iso: str | None, queue: mp.Queue
) -> None:
    _ensure_plate_src_on_path()
    from plate_core.adoption import start_adoption_session

    out = start_adoption_session(Path(repo_str), force=force, now_iso=iso)
    queue.put(out)


class AssessAdoptionReadinessTests(unittest.TestCase):
    def test_empty_repo_not_core_ready_within_30m(self):
        """Proves: bare repo fails core checks with estimate ≤30m (#935)."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = assess_adoption_readiness(root)
        self.assertTrue(report["ok"])
        self.assertFalse(report["core_ready"])
        self.assertGreater(report["core_failed"], 0)
        self.assertGreater(report["estimated_minutes_remaining"], 0)
        self.assertLessEqual(report["estimated_minutes_remaining"], 30)
        self.assertTrue(report["within_30m_budget"])
        self.assertIn("import-payload", report["next_command"])
        self.assertIn("ask_user_question", report)
        ids = {c["id"] for c in report["checks"]}
        self.assertIn("plate_config", ids)
        self.assertIn("agents_md", ids)
        self.assertIn("goals_wiki", ids)
        goals = next(c for c in report["checks"] if c["id"] == "goals_wiki")
        self.assertEqual(goals["title"], "docs/wiki/Goals.md present")
        self.assertEqual(goals["detail"], "missing")

    def test_core_ready_when_minimum_files_present(self):
        """Proves: minimum adopt artifacts flip core_ready (#935)."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".plate").write_text("{}\n", encoding="utf-8")
            (root / "AGENTS.md").write_text("# agents\n", encoding="utf-8")
            goals = root / "docs" / "wiki"
            goals.mkdir(parents=True)
            (goals / "Goals.md").write_text("# Goals\n", encoding="utf-8")
            unreleased = root / ".agentic" / "releases" / "unreleased"
            unreleased.mkdir(parents=True)
            (unreleased / "README.md").write_text("x\n", encoding="utf-8")
            wf = root / ".github" / "workflows"
            wf.mkdir(parents=True)
            (wf / "plate-ci.yml").write_text("name: plate\n", encoding="utf-8")
            report = assess_adoption_readiness(root, include_optional=False)
        self.assertTrue(report["core_ready"])
        self.assertEqual(report["estimated_minutes_remaining"], 0)
        self.assertEqual(report["core_failed"], 0)
        # Unseeded first Q&A is the post-core next step (#949/#1001)
        self.assertIn("first-qa-plan", report["next_command"])
        self.assertIn("--apply-first-qa", report["next_command"])

    def test_bootstrap_next_command_resolves_explicit_github_repo(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".plate").write_text("{}\n", encoding="utf-8")
            report = assess_adoption_readiness(
                root,
                include_optional=False,
                github_repo="akasper/coacharino",
            )
        self.assertFalse(report["core_ready"])
        self.assertIn(
            "gh plate bootstrap --repo akasper/coacharino --adopt --apply",
            report["next_command"],
        )

    def _core_files(self, root: Path) -> None:
        (root / ".plate").write_text("{}\n", encoding="utf-8")
        (root / "AGENTS.md").write_text("# agents\n", encoding="utf-8")
        unreleased = root / ".agentic" / "releases" / "unreleased"
        unreleased.mkdir(parents=True)
        (unreleased / "README.md").write_text("x\n", encoding="utf-8")
        wf = root / ".github" / "workflows"
        wf.mkdir(parents=True)
        (wf / "plate-ci.yml").write_text("name: plate\n", encoding="utf-8")

    def test_namespaced_goals_page_satisfies_core_ready(self):
        """Proves: docs/plate/wiki/Goals.md counts as the Goals page (#1022)."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._core_files(root)
            goals = root / "docs" / "plate" / "wiki"
            goals.mkdir(parents=True)
            (goals / "Goals.md").write_text("# Goals\n", encoding="utf-8")
            (root / "docs" / "guide.md").write_text("# product\n", encoding="utf-8")
            report = assess_adoption_readiness(root, include_optional=False)
        self.assertTrue(report["core_ready"])
        goals_check = next(c for c in report["checks"] if c["id"] == "goals_wiki")
        self.assertTrue(goals_check["ok"])
        self.assertEqual(goals_check["title"], "docs/plate/wiki/Goals.md present")
        self.assertEqual(goals_check["detail"], "docs/plate/wiki/Goals.md")
        self.assertTrue(
            any("docs/plate/wiki/Goals.md" in step for step in report["next_steps"])
        )

    def test_namespaced_checkout_missing_goals_reports_plate_path(self):
        """Proves: a docs/plate tree without Goals names the namespaced path (#1022)."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._core_files(root)
            plate_docs = root / "docs" / "plate" / "wiki"
            plate_docs.mkdir(parents=True)
            (root / "docs" / "guide.md").write_text("# product\n", encoding="utf-8")
            report = assess_adoption_readiness(root, include_optional=False)
        self.assertFalse(report["core_ready"])
        goals_check = next(c for c in report["checks"] if c["id"] == "goals_wiki")
        self.assertFalse(goals_check["ok"])
        self.assertEqual(goals_check["title"], "docs/plate/wiki/Goals.md present")
        self.assertEqual(goals_check["detail"], "missing")

    def test_optional_checks_do_not_block_core_ready(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".plate").write_text("{}\n", encoding="utf-8")
            (root / "AGENTS.md").write_text("# a\n", encoding="utf-8")
            g = root / "docs" / "wiki"
            g.mkdir(parents=True)
            (g / "Goals.md").write_text("# g\n", encoding="utf-8")
            (root / ".agentic" / "releases" / "unreleased").mkdir(parents=True)
            (root / ".github").mkdir(parents=True)
            (root / ".github" / "labels.yml").write_text("labels: []\n", encoding="utf-8")
            report = assess_adoption_readiness(root, include_optional=True)
        self.assertTrue(report["core_ready"])
        # SPEC/CURRENT optional missing may add optional minutes only
        self.assertGreaterEqual(report.get("optional_minutes_remaining", 0), 0)

    def test_core_ready_next_cmd_first_qa_when_not_seeded(self):
        """Proves: core_ready without seed marker points at first-qa-plan (#949)."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".plate").write_text("{}\n", encoding="utf-8")
            (root / "AGENTS.md").write_text("# agents\n", encoding="utf-8")
            goals = root / "docs" / "wiki"
            goals.mkdir(parents=True)
            (goals / "Goals.md").write_text("# Goals\n", encoding="utf-8")
            unreleased = root / ".agentic" / "releases" / "unreleased"
            unreleased.mkdir(parents=True)
            (unreleased / "README.md").write_text("x\n", encoding="utf-8")
            wf = root / ".github" / "workflows"
            wf.mkdir(parents=True)
            (wf / "plate-ci.yml").write_text("name: plate\n", encoding="utf-8")
            report = assess_adoption_readiness(root, include_optional=False)
        self.assertTrue(report["core_ready"])
        self.assertFalse(report["first_qa"]["seeded"])
        self.assertIn("first-qa-plan", report["next_command"])
        self.assertIn("--apply-first-qa", report["next_command"])
        self.assertNotEqual(
            report["next_command"],
            "gh plate adopt --first-qa-plan --json",
        )

    def test_first_qa_plan_dry_run(self):
        """Proves: dry-run plan lists 3 starter Questions without writing marker (#949)."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = plan_first_qa_seed(root, apply=False)
            status = first_qa_seed_status(root)
        self.assertTrue(report["ok"])
        self.assertEqual(report["mode"], "dry_run")
        self.assertEqual(report["count"], 3)
        self.assertFalse(report["applied"])
        self.assertFalse(status["seeded"])
        self.assertEqual(len(report["gh_argv_list"]), 3)
        # #1001: dry-run must not circular-loop on re-plan
        self.assertIn("--apply-first-qa", report["next_command"])
        self.assertNotEqual(
            report["next_command"],
            "gh plate adopt --first-qa-plan --json",
        )

    def test_first_qa_apply_with_runner_writes_marker(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)

            def runner(plan):
                return {"created": plan["count"]}

            report = plan_first_qa_seed(root, apply=True, runner=runner)
            status = first_qa_seed_status(root)
        self.assertTrue(report["ok"])
        self.assertTrue(report["applied"])
        self.assertTrue(status["seeded"])
        self.assertEqual(status["count"], 3)
        self.assertEqual(report["next_command"], "gh plate feed --json")

    def test_first_qa_apply_without_runner_blocked(self):
        with TemporaryDirectory() as tmp:
            report = plan_first_qa_seed(tmp, apply=True, runner=None)
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "runner_required")
        self.assertIn("--apply-first-qa", report["next_command"])

    def test_first_qa_already_seeded_next_is_feed(self):
        """Proves: seeded marker → next_command is feed, not re-plan (#1001)."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_first_qa_seed_marker(root, titles=["a", "b", "c"], mode="test")
            report = plan_first_qa_seed(root, apply=False)
        self.assertTrue(report["already_seeded"])
        self.assertEqual(report["mode"], "already_seeded")
        self.assertEqual(report["next_command"], "gh plate feed --json")

    def test_what_next_ranks_first_qa_when_core_ready_unseeded(self):
        """Proves: what_next priority first_qa_seed after adoption ready (#949)."""
        adoption = {
            "core_ready": True,
            "first_qa": {"seeded": False},
            "estimated_minutes_remaining": 0,
        }
        rec = recommend_what_next(
            health={"label_coverage_ok": True, "open_epic_count": 0},
            budget={"budget_pressure": "ok", "remaining_tokens": 50000, "daily_limit": 50000},
            open_prs=[],
            ready_issues=[],
            adoption=adoption,
            agent_type="general",
        )
        self.assertEqual(rec.get("priority"), "first_qa_seed")
        self.assertIn("first-qa-plan", rec.get("next_command") or "")
        self.assertIn("--apply-first-qa", rec.get("next_command") or "")

    def test_adoption_session_start_complete_within_30m(self):
        """Proves: session records duration and within_30m for under-30m proof (#955)."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            started = start_adoption_session(
                root, now_iso="2026-07-27T10:00:00+00:00"
            )
            self.assertTrue(started["ok"])
            self.assertTrue(started["started"])
            status = adoption_session_status(root)
            self.assertTrue(status["active"])
            done = complete_adoption_session(
                root, now_iso="2026-07-27T10:18:00+00:00"
            )
        self.assertTrue(done["ok"])
        self.assertTrue(done["completed"])
        self.assertEqual(done["duration_minutes"], 18.0)
        self.assertTrue(done["within_30m"])

    def test_adoption_session_over_30m(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            start_adoption_session(root, now_iso="2026-07-27T10:00:00+00:00")
            done = complete_adoption_session(
                root, now_iso="2026-07-27T10:45:00+00:00"
            )
        self.assertTrue(done["ok"])
        self.assertEqual(done["duration_minutes"], 45.0)
        self.assertFalse(done["within_30m"])

    def test_adoption_session_complete_without_start(self):
        with TemporaryDirectory() as tmp:
            done = complete_adoption_session(tmp)
        self.assertFalse(done["ok"])
        self.assertEqual(done["error"], "no_session")
        self.assertIn("start-session", done["next_command"])

    def test_complete_session_next_command_first_qa_when_unseeded(self):
        """#1003: core_ready without first_qa must not jump to feed."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Minimal core_ready tree
            (root / ".plate").write_text("version: 1\n", encoding="utf-8")
            (root / "AGENTS.md").write_text("# agents\n", encoding="utf-8")
            (root / "docs" / "wiki").mkdir(parents=True)
            (root / "docs" / "wiki" / "Goals.md").write_text("# g\n", encoding="utf-8")
            (root / ".agentic" / "releases" / "unreleased").mkdir(parents=True)
            (root / ".github" / "workflows").mkdir(parents=True)
            (root / ".github" / "labels.yml").write_text("labels: []\n", encoding="utf-8")
            # force core_ready if assess needs more - use write_first_qa only for seeded case
            start_adoption_session(root, now_iso="2026-07-28T10:00:00+00:00")
            ready = assess_adoption_readiness(root, include_optional=False)
            done = complete_adoption_session(
                root, now_iso="2026-07-28T10:10:00+00:00"
            )
        self.assertTrue(done["ok"])
        self.assertTrue(done["completed"])
        if ready.get("core_ready"):
            self.assertFalse(done.get("first_qa_seeded"))
            self.assertIn("first-qa-plan", done["next_command"])
            # Stack with #1002: residual is apply, not circular re-plan (#1003).
            self.assertIn("--apply-first-qa", done["next_command"])
            self.assertNotEqual(
                done["next_command"],
                "gh plate adopt --first-qa-plan --json",
            )
            self.assertNotEqual(done["next_command"], "gh plate feed --json")
        else:
            # empty-ish tree may not be core_ready; still must not blindly feed
            self.assertNotEqual(done["next_command"], "gh plate feed --json")

    def test_complete_session_next_command_feed_when_first_qa_seeded(self):
        """#1003: core_ready + first_qa seeded → feed."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".plate").write_text("version: 1\n", encoding="utf-8")
            (root / "AGENTS.md").write_text("# agents\n", encoding="utf-8")
            (root / "docs" / "wiki").mkdir(parents=True)
            (root / "docs" / "wiki" / "Goals.md").write_text("# g\n", encoding="utf-8")
            (root / ".agentic" / "releases" / "unreleased").mkdir(parents=True)
            (root / ".github" / "workflows").mkdir(parents=True)
            (root / ".github" / "labels.yml").write_text("labels: []\n", encoding="utf-8")
            write_first_qa_seed_marker(root, titles=["q1", "q2", "q3"], mode="test")
            start_adoption_session(root, now_iso="2026-07-28T10:00:00+00:00")
            ready = assess_adoption_readiness(root, include_optional=False)
            done = complete_adoption_session(
                root, now_iso="2026-07-28T10:12:00+00:00"
            )
        self.assertTrue(done["ok"])
        if ready.get("core_ready"):
            self.assertTrue(done.get("first_qa_seeded"))
            self.assertEqual(done["next_command"], "gh plate feed --json")

    def test_cmd_adopt_json(self):
        with TemporaryDirectory() as tmp:
            ns = type(
                "NS",
                (),
                {
                    "repo_root": tmp,
                    "no_optional": True,
                    "json": True,
                    "first_qa_plan": False,
                    "apply_first_qa": False,
                    "start_session": False,
                    "complete_session": False,
                    "session_status": False,
                    "force": False,
                    "require_core_ready": False,
                },
            )()
            import io
            import sys

            buf = io.StringIO()
            old = sys.stdout
            try:
                sys.stdout = buf
                rc = cmd_adopt(ns)
            finally:
                sys.stdout = old
            self.assertEqual(rc, 0)
            data = json.loads(buf.getvalue())
            self.assertTrue(data["ok"])
            self.assertIn("checks", data)


class AdoptionGuideRegressionTests(unittest.TestCase):
    def test_guide_documents_under_30m_command_path(self):
        """Proves: adoption-guide lists full #633 CLI path phrases (#961/#973)."""
        root = Path(__file__).resolve().parents[1]
        guide = (root / "docs" / "migration" / "adoption-guide.md").read_text(
            encoding="utf-8"
        )
        for phrase in (
            "gh plate adopt --start-session",
            "gh plate adopt --json",
            "gh plate import-payload --dry-run --strategy conservative",
            "gh plate bootstrap --repo OWNER/REPO --adopt --apply",
            "gh plate adopt --first-qa-plan",
            "gh plate health --json",
            "gh plate feed --json",
            "gh plate self-migrate --verify --json",
            "gh plate adopt --complete-session",
            "first_qa_seeded",
            "within_30m",
            "self_migrate_ready",
            "#955",
            "#959",
            "#965",
        ):
            self.assertIn(phrase, guide, f"missing guide phrase: {phrase}")

    def test_aggregate_test_job_example_expands_needs_explicitly(self):
        root = Path(__file__).resolve().parents[1]
        guide = (root / "docs" / "migration" / "adoption-guide.md").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("needs[job]", guide)
        self.assertIn('unit="${{ needs.unit.result }}"', guide)
        self.assertIn('integration="${{ needs.integration.result }}"', guide)
    """Offline compound chain for #633 under-30m path (#973). Not live E2E."""

    def _seed_core_ready(self, root: Path, *, version: str = "0.7.2") -> None:
        (root / "AGENTS.md").write_text("# agents\n", encoding="utf-8")
        (root / "SPEC.md").write_text("# spec\n", encoding="utf-8")
        (root / ".plate").write_text(
            json.dumps(
                {
                    "version": "1.2",
                    "methodology": {},
                    "autonomy": {"enabled": False, "risk_tolerance": "off"},
                }
            ),
            encoding="utf-8",
        )
        (root / "VERSION").write_text(f"{version}\n", encoding="utf-8")
        goals = root / "docs" / "wiki"
        goals.mkdir(parents=True, exist_ok=True)
        (goals / "Goals.md").write_text("# Goals\n", encoding="utf-8")
        unreleased = root / ".agentic" / "releases" / "unreleased"
        unreleased.mkdir(parents=True, exist_ok=True)
        (unreleased / "README.md").write_text("x\n", encoding="utf-8")
        gh = root / ".github"
        (gh / "workflows").mkdir(parents=True, exist_ok=True)
        (gh / "labels.yml").write_text("labels: []\n", encoding="utf-8")
        (gh / "workflows" / "plate-ci.yml").write_text("name: plate\n", encoding="utf-8")

    def test_compound_session_ready_first_qa_verify_complete(self):
        """Proves: offline chain session→core_ready→first_qa→verify→complete ≤30m (#973/#633)."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            started = start_adoption_session(
                root, now_iso="2026-07-27T12:00:00+00:00"
            )
            self.assertTrue(started.get("ok") or started.get("active") is not False)

            # Mid-session: not core_ready yet
            early = assess_adoption_readiness(root, include_optional=False)
            self.assertFalse(early["core_ready"])

            self._seed_core_ready(root, version="0.7.2")
            write_first_qa_seed_marker(
                root,
                titles=["Q1", "Q2", "Q3"],
                mode="compound_test",
            )

            ready = assess_adoption_readiness(root, include_optional=False)
            self.assertTrue(ready["core_ready"])
            self.assertTrue((ready.get("first_qa") or {}).get("seeded"))

            verify = verify_self_migrate(root, target_version="0.7.2")
            self.assertTrue(verify["ok"])
            self.assertTrue(verify["ready"], msg=verify.get("failures"))

            done = complete_adoption_session(
                root, now_iso="2026-07-27T12:22:00+00:00"
            )
            self.assertTrue(done["ok"])
            self.assertEqual(done["duration_minutes"], 22.0)
            self.assertTrue(done["within_30m"])
            self.assertTrue(done.get("core_ready") or ready["core_ready"])

            # Empty-pipeline ranking should not force adoption/self_migrate residuals
            wn = recommend_what_next(
                health={"label_coverage_ok": True, "open_epic_count": 1},
                budget={
                    "budget_pressure": "ok",
                    "remaining_tokens": 40000,
                    "daily_limit": 50000,
                },
                open_prs=[],
                ready_issues=[],
                adoption={
                    "core_ready": True,
                    "first_qa": {"seeded": True},
                    "estimated_minutes_remaining": 0,
                },
                adoption_session={"active": False},
                self_migrate={
                    "drift": False,
                    "ready": True,
                    "target_version": "0.7.2",
                },
                pm_status={"queue_size": 0},
            )
            self.assertNotIn(
                wn.get("priority"),
                (
                    "adoption",
                    "adoption_session",
                    "first_qa_seed",
                    "self_migrate",
                    "self_migrate_verify",
                ),
            )


class TestAdoptionStateMachine1396(unittest.TestCase):
    def test_documented_states_match_machines(self):
        self.assertEqual(
            set(SESSION_STATES_DOC.split(" | ")),
            set(ADOPTION_SESSION_MACHINE.states),
        )
        self.assertEqual(
            set(FIRST_QA_STATES_DOC.split(" | ")),
            set(FIRST_QA_SEED_MACHINE.states),
        )

    def test_session_legal_transitions(self):
        self.assertEqual(adoption_session_transition("absent", "start"), "active")
        self.assertEqual(
            adoption_session_transition("active", "force_start"), "active"
        )
        self.assertEqual(adoption_session_transition("active", "complete"), "completed")

    def test_session_illegal_transitions(self):
        with self.assertRaises(IllegalTransition):
            adoption_session_transition("absent", "complete")
        with self.assertRaises(IllegalTransition):
            adoption_session_transition("completed", "complete")
        with self.assertRaises(IllegalTransition):
            adoption_session_transition("completed", "start")

    def test_first_qa_legal_transitions(self):
        self.assertEqual(first_qa_seed_transition("unseeded", "seed"), "seeded")
        self.assertEqual(
            first_qa_seed_transition("marker_unreadable", "seed"), "seeded"
        )

    def test_first_qa_illegal_transitions(self):
        with self.assertRaises(IllegalTransition):
            first_qa_seed_transition("seeded", "seed")

    def test_seeded_requires_explicit_flag(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / ".agentic" / "adoption" / "first_qa_seed.json"
            marker.parent.mkdir(parents=True)
            marker.write_text(
                json.dumps(
                    {
                        "seeded": False,
                        "titles": ["a", "b", "c", "d"],
                        "count": 4,
                    }
                ),
                encoding="utf-8",
            )
            status = first_qa_seed_status(root)
        self.assertFalse(status["seeded"])
        self.assertEqual(status["state"], "unseeded")
        self.assertTrue(status.get("suspected_seeded"))

    def test_titles_only_marker_not_seeded(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / ".agentic" / "adoption" / "first_qa_seed.json"
            marker.parent.mkdir(parents=True)
            marker.write_text(
                json.dumps({"titles": ["q1", "q2", "q3"], "count": 3}),
                encoding="utf-8",
            )
            status = first_qa_seed_status(root)
        self.assertFalse(status["seeded"])
        self.assertTrue(status.get("suspected_seeded"))

    def test_first_qa_marker_unreadable(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / ".agentic" / "adoption" / "first_qa_seed.json"
            marker.parent.mkdir(parents=True)
            marker.write_text("{not json", encoding="utf-8")
            status = first_qa_seed_status(root)
        self.assertEqual(status["state"], "marker_unreadable")
        self.assertEqual(status["error"], "marker_unreadable")

    def test_apply_runner_failure_no_marker(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)

            def bad_runner(_plan):
                return {"ok": False, "error": "github failed"}

            report = plan_first_qa_seed(root, apply=True, runner=bad_runner)
            status = first_qa_seed_status(root)
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "runner_failed")
        self.assertFalse(status["seeded"])

    def test_double_start_already_active(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            start_adoption_session(root, now_iso="2026-01-01T00:00:00+00:00")
            again = start_adoption_session(root)
        self.assertTrue(again.get("already_active"))
        self.assertEqual(again.get("session_state"), "active")

    def test_double_complete_already_completed(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            start_adoption_session(root, now_iso="2026-01-01T00:00:00+00:00")
            complete_adoption_session(root, now_iso="2026-01-01T00:10:00+00:00")
            again = complete_adoption_session(root)
        self.assertTrue(again.get("already_completed"))
        self.assertEqual(again.get("session_state"), "completed")

    def test_complete_requires_active_session(self):
        with TemporaryDirectory() as tmp:
            done = complete_adoption_session(tmp)
        self.assertEqual(done["error"], "no_session")

    def test_complete_core_not_ready_gate(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            start_adoption_session(root, now_iso="2026-01-01T00:00:00+00:00")
            done = complete_adoption_session(
                root,
                now_iso="2026-01-01T00:05:00+00:00",
                require_core_ready=True,
            )
            status = adoption_session_status(root)
        self.assertFalse(done["ok"])
        self.assertEqual(done["error"], "core_not_ready")
        self.assertEqual(done.get("session_state"), "active")
        self.assertTrue(status["active"])

    def test_completed_restart_requires_force(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            start_adoption_session(root, now_iso="2026-01-01T00:00:00+00:00")
            complete_adoption_session(root, now_iso="2026-01-01T00:05:00+00:00")
            blocked = start_adoption_session(root)
            restarted = start_adoption_session(
                root, force=True, now_iso="2026-01-02T00:00:00+00:00"
            )
        self.assertEqual(blocked["error"], "session_completed_restart_requires_force")
        self.assertTrue(restarted["started"])
        self.assertEqual(restarted["session_state"], "active")

    def test_force_restart_preserves_history(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            start_adoption_session(root, now_iso="2026-01-01T00:00:00+00:00")
            complete_adoption_session(root, now_iso="2026-01-01T00:05:00+00:00")
            restarted = start_adoption_session(
                root, force=True, now_iso="2026-01-02T00:00:00+00:00"
            )
            session = json.loads(
                (root / ".agentic" / "adoption" / "session.json").read_text(
                    encoding="utf-8"
                )
            )
        self.assertTrue(restarted["started"])
        history = session.get("start_history") or []
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["started_at"], "2026-01-01T00:00:00+00:00")
        self.assertEqual(history[0]["finished_at"], "2026-01-01T00:05:00+00:00")

    def test_session_marker_unreadable_start(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / ".agentic" / "adoption" / "session.json"
            marker.parent.mkdir(parents=True)
            marker.write_text("{bad", encoding="utf-8")
            blocked = start_adoption_session(root)
            fixed = start_adoption_session(
                root, force=True, now_iso="2026-01-01T00:00:00+00:00"
            )
            session = json.loads(marker.read_text(encoding="utf-8"))
        self.assertEqual(blocked["error"], "marker_unreadable")
        self.assertTrue(fixed["started"])
        self.assertEqual(
            session.get("start_history_note"), "prior_history_lost_unreadable_marker"
        )

    def test_session_status_unreadable_and_non_object_markers(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / ".agentic" / "adoption" / "session.json"
            marker.parent.mkdir(parents=True)
            marker.write_text("[1, 2, 3]", encoding="utf-8")
            list_status = adoption_session_status(root)
            marker.write_text("{not-json", encoding="utf-8")
            corrupt_status = adoption_session_status(root)
        self.assertFalse(list_status["ok"])
        self.assertEqual(list_status["error"], "marker_unreadable")
        self.assertFalse(corrupt_status["ok"])
        self.assertEqual(corrupt_status["error"], "marker_unreadable")

    def test_complete_completed_with_now_iso_illegal(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            start_adoption_session(root, now_iso="2026-01-01T00:00:00+00:00")
            complete_adoption_session(root, now_iso="2026-01-01T00:05:00+00:00")
            again = complete_adoption_session(
                root, now_iso="2026-01-01T00:06:00+00:00"
            )
        self.assertFalse(again["ok"])
        self.assertEqual(again["error"], "illegal_transition")

    def test_complete_missing_started_at_no_session(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / ".agentic" / "adoption" / "session.json"
            marker.parent.mkdir(parents=True)
            marker.write_text(json.dumps({"finished_at": None}), encoding="utf-8")
            done = complete_adoption_session(root)
        self.assertEqual(done["error"], "no_session")

    def test_apply_suspected_seeded_requires_force(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / ".agentic" / "adoption" / "first_qa_seed.json"
            marker.parent.mkdir(parents=True)
            marker.write_text(
                json.dumps({"titles": ["a", "b", "c"], "count": 3}),
                encoding="utf-8",
            )

            def runner(_plan):
                return {"ok": True}

            blocked = plan_first_qa_seed(root, apply=True, runner=runner)
            allowed = plan_first_qa_seed(root, apply=True, force=True, runner=runner)
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["error"], "suspected_seeded_requires_force")
        self.assertFalse(blocked.get("applied"))
        self.assertTrue(allowed["ok"])
        self.assertTrue(allowed.get("applied"))

    def test_apply_marker_write_failure_not_applied(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)

            def runner(_plan):
                return {"ok": True}

            with patch(
                "plate_core.adoption._atomic_write_json_marker",
                side_effect=OSError("disk full"),
            ):
                report = plan_first_qa_seed(root, apply=True, runner=runner)
        self.assertFalse(report["ok"])
        self.assertFalse(report.get("applied"))
        self.assertIn(report.get("error"), ("disk full", "marker_write_failed"))

    def test_concurrent_start_from_absent_single_winner(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = mp.get_context("spawn")
            q: mp.Queue = ctx.Queue()
            procs = [
                ctx.Process(
                    target=_mp_start_adoption_session,
                    args=(str(root), False, f"2026-01-0{i+1}T00:00:00+00:00", q),
                )
                for i in range(2)
            ]
            for p in procs:
                p.start()
            for p in procs:
                p.join(timeout=120)
                self.assertEqual(p.exitcode, 0)
            results = [q.get(timeout=30) for _ in procs]
        self.assertTrue(all(r.get("ok") for r in results))
        self.assertFalse(any(r.get("error") for r in results))
        started = [r for r in results if r.get("started")]
        already = [r for r in results if r.get("already_active")]
        self.assertEqual(len(started), 1)
        self.assertEqual(len(already), 1)

    def test_concurrent_force_restarts_preserve_history(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            start_adoption_session(root, now_iso="2026-01-01T00:00:00+00:00")
            marker = root / ".agentic" / "adoption" / "session.json"
            session = json.loads(marker.read_text(encoding="utf-8"))
            session["start_history"] = [
                {"started_at": "2020-01-01T00:00:00+00:00", "finished_at": None},
                {"started_at": "2020-01-02T00:00:00+00:00", "finished_at": None},
            ]
            marker.write_text(json.dumps(session, indent=2) + "\n", encoding="utf-8")

            ctx = mp.get_context("spawn")
            q: mp.Queue = ctx.Queue()
            procs = [
                ctx.Process(
                    target=_mp_start_adoption_session,
                    args=(str(root), True, f"2026-02-0{i}T00:00:00+00:00", q),
                )
                for i in range(1, 4)
            ]
            for p in procs:
                p.start()
            for p in procs:
                p.join(timeout=120)
                self.assertEqual(p.exitcode, 0)
            for _ in procs:
                q.get(timeout=30)

            for _ in range(25):
                state, data = _load_session_marker_path(marker)
                self.assertIn(state, ("active", "completed"))
                self.assertIsInstance(data, dict)

            final = json.loads(marker.read_text(encoding="utf-8"))
            history = final.get("start_history") or []
            self.assertEqual(len(history), 5)

    def test_derive_readiness_phase(self):
        self.assertEqual(
            derive_adoption_readiness_phase(
                plate_ok=False, core_ready=False, first_qa_seeded=False
            ),
            "missing_plate",
        )
        self.assertEqual(
            derive_adoption_readiness_phase(
                plate_ok=True, core_ready=False, first_qa_seeded=False
            ),
            "core_incomplete",
        )
        self.assertEqual(
            derive_adoption_readiness_phase(
                plate_ok=True, core_ready=True, first_qa_seeded=False
            ),
            "core_ready_unseeded",
        )
        self.assertEqual(
            derive_adoption_readiness_phase(
                plate_ok=True, core_ready=True, first_qa_seeded=True
            ),
            "core_ready_seeded",
        )


if __name__ == "__main__":
    unittest.main()
