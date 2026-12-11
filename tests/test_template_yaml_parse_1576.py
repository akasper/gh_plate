"""Regression: payload and .github YAML must parse (#1576)."""

from __future__ import annotations

import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
PAYLOAD_ROOT = REPO_ROOT / "src" / "plate_core" / "template_payload"


def _yaml_paths(*roots: Path) -> list[Path]:
    paths: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if path.suffix.lower() in {".yml", ".yaml"}:
                paths.append(path)
    return paths


def _assert_parses(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for doc in yaml.safe_load_all(text):
        if doc is None:
            continue
        if not isinstance(doc, (dict, list, str, int, float, bool)):
            raise AssertionError(f"{path}: unexpected YAML root type {type(doc)}")


ISSUE_TEMPLATE_DIRS = (
    REPO_ROOT / ".github" / "ISSUE_TEMPLATE",
    PAYLOAD_ROOT / ".github" / "ISSUE_TEMPLATE",
)


class TemplateYamlParse1576Tests(unittest.TestCase):
    def test_all_issue_templates_parse_as_yaml(self):
        for root in ISSUE_TEMPLATE_DIRS:
            for path in sorted(root.glob("*.yml")):
                with self.subTest(path=path.relative_to(REPO_ROOT).as_posix()):
                    _assert_parses(path)

    def test_repo_github_yaml_files_parse(self):
        roots = [REPO_ROOT / ".github"]
        for path in _yaml_paths(*roots):
            with self.subTest(path=path.relative_to(REPO_ROOT).as_posix()):
                _assert_parses(path)

    def test_template_payload_yaml_files_parse(self):
        for path in _yaml_paths(PAYLOAD_ROOT):
            with self.subTest(path=path.relative_to(PAYLOAD_ROOT).as_posix()):
                _assert_parses(path)

    def test_hardening_issue_template_repo_matches_payload(self):
        repo = (REPO_ROOT / ".github" / "ISSUE_TEMPLATE" / "hardening.yml").read_text(
            encoding="utf-8"
        )
        payload = (
            PAYLOAD_ROOT / ".github" / "ISSUE_TEMPLATE" / "hardening.yml"
        ).read_text(encoding="utf-8")
        self.assertEqual(repo, payload)
