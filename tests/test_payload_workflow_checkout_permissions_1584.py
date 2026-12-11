"""#1584: payload workflow jobs with checkout + job permissions must grant contents."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
PAYLOAD_WORKFLOWS = (
    REPO_ROOT / "src" / "plate_core" / "template_payload" / ".github" / "workflows"
)
ORCHESTRATOR_REPO = REPO_ROOT / ".github/workflows/plates-agentic-orchestrator.yml"
ORCHESTRATOR_PAYLOAD = PAYLOAD_WORKFLOWS / "plates-agentic-orchestrator.yml"


def _step_uses_checkout(step: object) -> bool:
    if not isinstance(step, dict):
        return False
    uses = step.get("uses")
    return isinstance(uses, str) and uses.startswith("actions/checkout")


def _job_uses_checkout(job: dict) -> bool:
    return any(_step_uses_checkout(step) for step in job.get("steps") or [])


def _permissions_grant_contents(permissions: object) -> bool:
    if permissions is None:
        return True
    if permissions in ("read-all", "write-all"):
        return True
    if isinstance(permissions, dict):
        contents = permissions.get("contents")
        return contents in ("read", "write")
    return False


def _normalize_orchestrator_for_sync(text: str) -> str:
    """Ignore intentional github-script major pin drift between repo and payload."""
    return re.sub(r"actions/github-script@v\d+", "actions/github-script@PIN", text)


class PayloadWorkflowCheckoutPermissionsTests(unittest.TestCase):
    def test_payload_jobs_with_permissions_and_checkout_grant_contents(self):
        violations: list[str] = []
        for wf_path in sorted(PAYLOAD_WORKFLOWS.glob("*.yml")):
            workflow = yaml.safe_load(wf_path.read_text(encoding="utf-8")) or {}
            jobs = workflow.get("jobs") or {}
            if not isinstance(jobs, dict):
                continue
            for job_id, job in jobs.items():
                if not isinstance(job, dict):
                    continue
                if "permissions" not in job or not _job_uses_checkout(job):
                    continue
                perms = job.get("permissions")
                if not _permissions_grant_contents(perms):
                    rel = wf_path.relative_to(REPO_ROOT).as_posix()
                    violations.append(f"{rel} job {job_id!r}")
        self.assertEqual(
            violations,
            [],
            "Job-level permissions omit contents while using actions/checkout:\n"
            + "\n".join(violations),
        )

    def test_plates_agentic_orchestrator_repo_and_payload_in_sync(self):
        repo_text = ORCHESTRATOR_REPO.read_text(encoding="utf-8")
        payload_text = ORCHESTRATOR_PAYLOAD.read_text(encoding="utf-8")
        self.assertEqual(
            _normalize_orchestrator_for_sync(repo_text),
            _normalize_orchestrator_for_sync(payload_text),
        )

    def test_plates_agentic_orchestrator_has_no_checkout_step(self):
        for path in (ORCHESTRATOR_REPO, ORCHESTRATOR_PAYLOAD):
            workflow = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            job = (workflow.get("jobs") or {}).get("orchestrate") or {}
            self.assertFalse(
                _job_uses_checkout(job),
                f"{path}: placeholder orchestrator must not checkout the repo",
            )
            self.assertEqual(
                job.get("permissions"),
                {"contents": "read"},
                f"{path}: orchestrator job permissions should be least-privilege",
            )