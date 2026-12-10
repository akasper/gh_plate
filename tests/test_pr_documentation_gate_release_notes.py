import unittest
from pathlib import Path

from plate_core.pr_gates_contract import RELEASE_FRAGMENT_GATE_FAILURE_MARKER

REPO_ROOT = Path(__file__).resolve().parents[1]


class PrDocumentationGateReleaseNotesTests(unittest.TestCase):
    def test_feature_documentation_gate_requires_release_change_files(self):
        workflow = (REPO_ROOT / ".github" / "workflows" / "plate-pr-gates.yml").read_text(encoding="utf-8")

        self.assertIn(".agentic/releases/", workflow)
        self.assertIn(RELEASE_FRAGMENT_GATE_FAILURE_MARKER, workflow)
        self.assertNotIn("CURRENT.md", workflow)


if __name__ == "__main__":
    unittest.main()
