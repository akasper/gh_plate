"""Tests for plate_core.release module."""

from __future__ import annotations

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from plate_core.version_sync import read_repository_versions
from plate_core.release import (
    FragmentSummary,
    ReleaseNotesDiffReport,
    ReleaseStatusReport,
    ReleaseTargetEpicGuidance,
    _list_versions,
    _load_pending_fragments,
    _load_release,
    cut_release,
    cleanup_dead_branches,
    get_release_notes_diff,
    get_release_status,
    get_release_target_epic_guidance,
    validate_release_workspace,
    resolve_releases_dir,
    collect_closes_block,
    create_github_release,
    normalize_release_tag,
    infer_bump_type,
    validate_fragment,
    ALLOWED_CHANGE_TYPES,
    plan_gh_plate_sync,
    perform_guarded_hard_reset,
    fast_forward_release_branches,
    STANDING_TRACK_BRANCHES,
    format_fast_forward_failure_comment,
    format_release_finalize_recovery_command,
    assess_release_pr_merge_commit,
    suspect_squash_merged_release,
    list_release_json_paths_in_merge_commit,
    _diff_is_release_bump_only,
    _is_release_bump_path,
    format_release_pr_merge_reminder,
    ensure_next_release_issue,
    inherit_next_release_milestone_number,
    set_next_release_release_window_open,
    RELEASE_WINDOW_OPEN_LABEL,
    diagnose_release_standing_state,
    repair_release_standing_state,
    pick_canonical_next_release_issue,
    NEXT_RELEASE_CEREMONY_DOC,
    NEXT_RELEASE_MANDATORY_ADOPTION_ISSUE_URL,
    NEXT_RELEASE_STARTER_ISSUE_REASON,
)
from plate_core.github_client import GhApiError


class HardeningFragmentTests(unittest.TestCase):
    def _fragment(self, **overrides):
        fragment = {
            "slug": "hardening-1456",
            "change_type": "hardening",
            "surface": "tests/",
            "summary": "Add regression coverage without new capability.",
            "migration_impact": "None.",
            "agent_notes": "Run the tests.",
        }
        fragment.update(overrides)
        return fragment

    def test_hardening_is_an_allowed_change_type(self):
        self.assertIn("hardening", ALLOWED_CHANGE_TYPES)
        self.assertEqual(validate_fragment(self._fragment()), [])

    def test_unknown_change_type_fails_validation(self):
        errors = validate_fragment(self._fragment(change_type="hardening-plus"))
        self.assertTrue(any("unknown change_type" in error for error in errors))

    def test_missing_required_fields_fail_validation(self):
        errors = validate_fragment({"slug": "x", "change_type": "hardening"})
        self.assertTrue(any("migration_impact" in error for error in errors))

    def test_hardening_alone_routes_to_patch(self):
        self.assertEqual(infer_bump_type([self._fragment()]), "patch")

    def test_hardening_does_not_force_minor(self):
        self.assertEqual(
            infer_bump_type(
                [self._fragment(), {"change_type": "docs"}]
            ),
            "patch",
        )

    def test_breaking_hardening_still_routes_to_major(self):
        self.assertEqual(
            infer_bump_type([self._fragment(breaking=True)]), "major"
        )

    def test_feature_still_routes_to_minor(self):
        self.assertEqual(infer_bump_type([{"change_type": "feature"}]), "minor")


class ListVersionsTests(unittest.TestCase):
    def test_flat_files(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "v0.1.0.json").write_text('{"version":"0.1.0"}')
            (d / "v0.1.2.json").write_text('{"version":"0.1.2"}')
            (d / "v0.1.1.json").write_text('{"version":"0.1.1"}')
            versions = _list_versions(d)
            self.assertEqual(versions, ["0.1.0", "0.1.1", "0.1.2"])

    def test_versioned_dirs(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "v0.2.0").mkdir()
            (d / "v0.2.0" / "release.json").write_text('{"version":"0.2.0"}')
            (d / "v0.1.3").mkdir()
            (d / "v0.1.3" / "release.json").write_text('{"version":"0.1.3"}')
            versions = _list_versions(d)
            self.assertEqual(versions, ["0.1.3", "0.2.0"])

    def test_mixed_layout(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            # Legacy flat
            (d / "v0.1.0.json").write_text('{"version":"0.1.0"}')
            # New dir
            (d / "v0.2.0").mkdir()
            (d / "v0.2.0" / "release.json").write_text('{"version":"0.2.0"}')
            versions = _list_versions(d)
            self.assertIn("0.1.0", versions)
            self.assertIn("0.2.0", versions)
            self.assertEqual(versions[0], "0.1.0")
            self.assertEqual(versions[-1], "0.2.0")

    def test_empty_dir(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(_list_versions(Path(tmp)), [])


class LoadReleaseTests(unittest.TestCase):
    def test_load_flat_file(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            data = {"version": "0.1.0", "entries": []}
            (d / "v0.1.0.json").write_text(json.dumps(data))
            result = _load_release(d, "0.1.0")
            self.assertEqual(result, data)

    def test_load_versioned_dir(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            vdir = d / "v0.2.0"
            vdir.mkdir()
            data = {"version": "0.2.0", "entries": []}
            (vdir / "release.json").write_text(json.dumps(data))
            result = _load_release(d, "0.2.0")
            self.assertEqual(result, data)

    def test_load_missing(self):
        with TemporaryDirectory() as tmp:
            result = _load_release(Path(tmp), "9.9.9")
            self.assertIsNone(result)


class LoadPendingFragmentsTests(unittest.TestCase):
    def test_no_unreleased_dir(self):
        with TemporaryDirectory() as tmp:
            frags = _load_pending_fragments(Path(tmp))
            self.assertEqual(frags, [])

    def test_loads_fragments(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            unreleased = d / "unreleased"
            unreleased.mkdir()
            frag = {
                "slug": "test-feature",
                "change_type": "feature",
                "surface": "some surface",
                "summary": "A test feature",
                "links": ["#42"],
            }
            (unreleased / "test-feature.json").write_text(json.dumps(frag))
            frags = _load_pending_fragments(d)
            self.assertEqual(len(frags), 1)
            self.assertEqual(frags[0].slug, "test-feature")
            self.assertEqual(frags[0].change_type, "feature")
            self.assertEqual(frags[0].links, ["#42"])

    def test_skips_readme(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            unreleased = d / "unreleased"
            unreleased.mkdir()
            (unreleased / "README.md").write_text("# readme")
            frags = _load_pending_fragments(d)
            self.assertEqual(frags, [])


def _seed_version_files(repo_root: Path, version: str = "0.1.4") -> None:
    (repo_root / "src" / "plate_core").mkdir(parents=True, exist_ok=True)
    (repo_root / "plugin").mkdir(parents=True, exist_ok=True)
    (repo_root / ".plugin").mkdir(parents=True, exist_ok=True)
    (repo_root / ".github" / "plugin").mkdir(parents=True, exist_ok=True)
    (repo_root / ".grok-plugin").mkdir(parents=True, exist_ok=True)
    (repo_root / "src" / "plate_core" / "__init__.py").write_text(
        f'"""plate_core runtime package."""\n\n__version__ = "{version}"\n',
        encoding="utf-8",
    )
    (repo_root / "pyproject.toml").write_text(
        '\n'.join(
            [
                "[project]",
                'name = "plate-core"',
                f'version = "{version}"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    plugin_manifest = {
        "name": "plate-core",
        "version": version,
        "repository": "https://github.com/akasper/plate",
    }
    (repo_root / "plugin" / "plugin.json").write_text(json.dumps(plugin_manifest), encoding="utf-8")
    (repo_root / ".plugin" / "plugin.json").write_text(json.dumps(plugin_manifest), encoding="utf-8")
    (repo_root / ".github" / "plugin" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "plate-marketplace",
                "metadata": {"version": version},
                "plugins": [{"name": "plate-core", "source": "plugin", "version": version}],
            }
        ),
        encoding="utf-8",
    )
    (repo_root / ".grok-plugin" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "plate-marketplace",
                "plugins": [{"name": "plate-core", "source": {"type": "local", "path": "./.plugin"}, "version": version}],
            }
        ),
        encoding="utf-8",
    )

    def test_skips_malformed_json(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            unreleased = d / "unreleased"
            unreleased.mkdir()
            (unreleased / "bad.json").write_text("{not valid json}")
            frags = _load_pending_fragments(d)
            self.assertEqual(frags, [])


class GetReleaseNotesDiffTests(unittest.TestCase):
    def _make_releases_dir(self, tmp: str) -> Path:
        d = Path(tmp)
        v010 = {
            "version": "0.1.0",
            "summary": "Initial release",
            "entries": [
                {
                    "change_type": "feature",
                    "surface": "Initial feature",
                    "migration_impact": "None required",
                    "agent_notes": "Nothing to do",
                    "migration_guidance": ["Step 1", "Step 2"],
                }
            ],
        }
        v011 = {
            "version": "0.1.1",
            "summary": "Patch release",
            "entries": [
                {
                    "change_type": "fix",
                    "surface": "Bug fix",
                    "migration_impact": "No change",
                    "agent_notes": "None",
                }
            ],
        }
        (d / "v0.1.0.json").write_text(json.dumps(v010))
        (d / "v0.1.1.json").write_text(json.dumps(v011))
        return d

    def test_all_versions(self):
        with TemporaryDirectory() as tmp:
            d = self._make_releases_dir(tmp)
            report = get_release_notes_diff(releases_dir=d)
            self.assertEqual(report.releases_found, ["0.1.0", "0.1.1"])
            self.assertEqual(len(report.entries), 2)

    def test_from_version_filter(self):
        with TemporaryDirectory() as tmp:
            d = self._make_releases_dir(tmp)
            report = get_release_notes_diff(from_version="0.1.0", releases_dir=d)
            self.assertEqual(report.releases_found, ["0.1.1"])

    def test_to_version_filter(self):
        with TemporaryDirectory() as tmp:
            d = self._make_releases_dir(tmp)
            report = get_release_notes_diff(to_version="0.1.0", releases_dir=d)
            self.assertEqual(report.releases_found, ["0.1.0"])

    def test_migration_steps_extracted(self):
        with TemporaryDirectory() as tmp:
            d = self._make_releases_dir(tmp)
            report = get_release_notes_diff(releases_dir=d)
            self.assertIn("Step 1", report.migration_steps)
            self.assertIn("Step 2", report.migration_steps)

    def test_nonexistent_dir(self):
        report = get_release_notes_diff(releases_dir=Path("/nonexistent/path/xyz"))
        self.assertEqual(report.releases_found, [])
        self.assertEqual(report.entries, [])

    def test_to_dict(self):
        with TemporaryDirectory() as tmp:
            d = self._make_releases_dir(tmp)
            report = get_release_notes_diff(releases_dir=d)
            d_out = report.to_dict()
            self.assertIn("releases_found", d_out)
            self.assertIn("entries", d_out)
            self.assertIn("migration_steps", d_out)


class CutReleaseVersionSyncTests(unittest.TestCase):
    def test_core_cut_release_syncs_package_and_plugin_versions(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            _seed_version_files(d)
            (d / "v0.1.4.json").write_text('{"version":"0.1.4"}')
            unreleased = d / "unreleased"
            unreleased.mkdir()
            (unreleased / "cool.json").write_text(
                json.dumps(
                    {
                        "slug": "cool",
                        "change_type": "feature",
                        "surface": "s",
                        "migration_impact": "m",
                        "agent_notes": "n",
                    }
                ),
                encoding="utf-8",
            )

            rc = cut_release(version=None, releases_dir=d)

            self.assertEqual(rc, 0)
            self.assertIn('__version__ = "0.2.0"', (d / "src" / "plate_core" / "__init__.py").read_text(encoding="utf-8"))
            self.assertIn('version = "0.2.0"', (d / "pyproject.toml").read_text(encoding="utf-8"))
            self.assertEqual(
                json.loads((d / "plugin" / "plugin.json").read_text(encoding="utf-8"))["version"],
                "0.2.0",
            )
            self.assertEqual(
                json.loads((d / ".plugin" / "plugin.json").read_text(encoding="utf-8"))["version"],
                "0.2.0",
            )
            marketplace = json.loads((d / ".github" / "plugin" / "marketplace.json").read_text(encoding="utf-8"))
            self.assertEqual(marketplace["metadata"]["version"], "0.2.0")
            self.assertEqual(marketplace["plugins"][0]["version"], "0.2.0")
            grok_marketplace = json.loads((d / ".grok-plugin" / "marketplace.json").read_text(encoding="utf-8"))
            self.assertEqual(grok_marketplace["plugins"][0]["version"], "0.2.0")


class ClosesBlockHelperTests(unittest.TestCase):
    """Simple unit test for collect_closes_block (added per Q&A drive on fragment 569-release-ceremony-foundation-polish and #535/#580 polish)."""

    def test_basic_unique_closes_block(self):
        frags = [
            {"slug": "a", "links": ["#569", "#580"]},
            {"slug": "b", "links": ["#569", "#111"]},
            {"slug": "c", "links": []},
            {"slug": "d"},  # no links key
        ]
        block = collect_closes_block(frags)
        lines = [line for line in block.splitlines() if line.strip()]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0], "Closes #569")
        self.assertEqual(lines[1], "Closes #580")
        self.assertEqual(lines[2], "Closes #111")
        from plate_core.pr_gates_closing import parse_strict_closing_issue_numbers

        self.assertEqual(parse_strict_closing_issue_numbers(block), [569, 580, 111])

    def test_empty(self):
        self.assertEqual(collect_closes_block([]), "")
        self.assertEqual(collect_closes_block([{"links": []}]), "")


class VersionSyncReadTests(unittest.TestCase):
    def test_read_repository_versions_rejects_duplicate_version_lines(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            runtime = repo_root / "src" / "plate_core" / "__init__.py"
            runtime.write_text(
                '"""plate_core runtime package."""\n\n__version__ = "0.5.0"\n__version__ = "0.5.1"\n',
                encoding="utf-8",
            )

            with self.assertRaisesRegex(RuntimeError, "Expected exactly one version field"):
                read_repository_versions(repo_root)


class ReleaseWorkspaceValidationTests(unittest.TestCase):
    def test_validation_passes_for_synced_version_files_and_release_artifact(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            versioned_release = repo_root / ".agentic" / "releases" / "v0.5.0"
            versioned_release.mkdir(parents=True)
            (versioned_release / "release.json").write_text(
                json.dumps({"version": "0.5.0", "entries": []}),
                encoding="utf-8",
            )

            report = validate_release_workspace(repo_root)

            self.assertEqual(report.release_version, "0.5.0")
            self.assertEqual(report.release_tag, "v0.5.0")
            self.assertEqual(report.release_file, ".agentic/releases/v0.5.0/release.json")
            self.assertEqual(report.release_file_version, "0.5.0")
            self.assertEqual(report.errors, [])

    def test_validation_detects_out_of_sync_version_files(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            plugin_manifest_path = repo_root / "plugin" / "plugin.json"
            plugin_manifest = json.loads(plugin_manifest_path.read_text(encoding="utf-8"))
            plugin_manifest["version"] = "0.5.1"
            plugin_manifest_path.write_text(json.dumps(plugin_manifest), encoding="utf-8")

            report = validate_release_workspace(repo_root)

            self.assertIsNone(report.release_version)
            self.assertIsNone(report.release_tag)
            self.assertEqual(report.release_file, None)
            self.assertTrue(any("Repository version files are not in sync" in error for error in report.errors))

    def test_validation_requires_matching_release_artifact(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            versioned_release = repo_root / ".agentic" / "releases" / "v0.5.0"
            versioned_release.mkdir(parents=True)
            (versioned_release / "release.json").write_text(
                json.dumps({"version": "0.4.9", "entries": []}),
                encoding="utf-8",
            )

            report = validate_release_workspace(repo_root)

            self.assertEqual(report.release_version, "0.5.0")
            self.assertEqual(report.release_file_version, "0.4.9")
            self.assertTrue(
                any("does not match synced repository version" in error for error in report.errors),
                report.errors,
            )

    def test_validation_rejects_invalid_semver_without_follow_on_release_artifact_probe(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            pyproject = repo_root / "pyproject.toml"
            pyproject.write_text(
                "\n".join(
                    [
                        "[project]",
                        'name = "plate-core"',
                        'version = "../oops"',
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            (repo_root / "plugin" / "plugin.json").write_text(
                json.dumps({"name": "plate-core", "version": "../oops", "repository": "https://github.com/akasper/plate"}),
                encoding="utf-8",
            )
            (repo_root / ".plugin" / "plugin.json").write_text(
                json.dumps({"name": "plate-core", "version": "../oops", "repository": "https://github.com/akasper/plate"}),
                encoding="utf-8",
            )
            (repo_root / ".github" / "plugin" / "marketplace.json").write_text(
                json.dumps(
                    {
                        "name": "plate-marketplace",
                        "metadata": {"version": "../oops"},
                        "plugins": [{"name": "plate-core", "source": "plugin", "version": "../oops"}],
                    }
                ),
                encoding="utf-8",
            )
            (repo_root / ".grok-plugin" / "marketplace.json").write_text(
                json.dumps(
                    {
                        "name": "plate-marketplace",
                        "plugins": [{"name": "plate-core", "source": {"type": "local", "path": "./.plugin"}, "version": "../oops"}],
                    }
                ),
                encoding="utf-8",
            )
            (repo_root / "src" / "plate_core" / "__init__.py").write_text(
                '"""plate_core runtime package."""\n\n__version__ = "../oops"\n',
                encoding="utf-8",
            )

            report = validate_release_workspace(repo_root)

            self.assertEqual(report.release_version, "../oops")
            self.assertIn("Repository version '../oops' is not valid semver.", report.errors)
            self.assertEqual(report.release_file, None)
            self.assertEqual(report.release_file_version, None)
            self.assertEqual(len(report.errors), 1)


class VersionSyncReadTests(unittest.TestCase):
    def test_read_repository_versions_rejects_duplicate_version_lines(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            runtime = repo_root / "src" / "plate_core" / "__init__.py"
            runtime.write_text(
                '"""plate_core runtime package."""\n\n__version__ = "0.5.0"\n__version__ = "0.5.1"\n',
                encoding="utf-8",
            )

            with self.assertRaisesRegex(RuntimeError, "Expected exactly one version field"):
                read_repository_versions(repo_root)


class ReleaseWorkspaceValidationTests(unittest.TestCase):
    def test_validation_passes_for_synced_version_files_and_release_artifact(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            versioned_release = repo_root / ".agentic" / "releases" / "v0.5.0"
            versioned_release.mkdir(parents=True)
            (versioned_release / "release.json").write_text(
                json.dumps({"version": "0.5.0", "entries": []}),
                encoding="utf-8",
            )

            report = validate_release_workspace(repo_root)

            self.assertEqual(report.release_version, "0.5.0")
            self.assertEqual(report.release_tag, "v0.5.0")
            self.assertEqual(report.release_file, ".agentic/releases/v0.5.0/release.json")
            self.assertEqual(report.release_file_version, "0.5.0")
            self.assertEqual(report.errors, [])

    def test_validation_detects_out_of_sync_version_files(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            plugin_manifest_path = repo_root / "plugin" / "plugin.json"
            plugin_manifest = json.loads(plugin_manifest_path.read_text(encoding="utf-8"))
            plugin_manifest["version"] = "0.5.1"
            plugin_manifest_path.write_text(json.dumps(plugin_manifest), encoding="utf-8")

            report = validate_release_workspace(repo_root)

            self.assertIsNone(report.release_version)
            self.assertIsNone(report.release_tag)
            self.assertEqual(report.release_file, None)
            self.assertTrue(any("Repository version files are not in sync" in error for error in report.errors))

    def test_validation_requires_matching_release_artifact(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            versioned_release = repo_root / ".agentic" / "releases" / "v0.5.0"
            versioned_release.mkdir(parents=True)
            (versioned_release / "release.json").write_text(
                json.dumps({"version": "0.4.9", "entries": []}),
                encoding="utf-8",
            )

            report = validate_release_workspace(repo_root)

            self.assertEqual(report.release_version, "0.5.0")
            self.assertEqual(report.release_file_version, "0.4.9")
            self.assertTrue(
                any("does not match synced repository version" in error for error in report.errors),
                report.errors,
            )

    def test_validation_rejects_invalid_semver_without_follow_on_release_artifact_probe(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            pyproject = repo_root / "pyproject.toml"
            pyproject.write_text(
                "\n".join(
                    [
                        "[project]",
                        'name = "plate-core"',
                        'version = "../oops"',
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            (repo_root / "plugin" / "plugin.json").write_text(
                json.dumps({"name": "plate-core", "version": "../oops", "repository": "https://github.com/akasper/plate"}),
                encoding="utf-8",
            )
            (repo_root / ".plugin" / "plugin.json").write_text(
                json.dumps({"name": "plate-core", "version": "../oops", "repository": "https://github.com/akasper/plate"}),
                encoding="utf-8",
            )
            (repo_root / ".github" / "plugin" / "marketplace.json").write_text(
                json.dumps(
                    {
                        "metadata": {"version": "../oops"},
                        "plugins": [
                            {
                                "name": "plate-core",
                                "description": "PLATE core plugin",
                                "version": "../oops",
                                "repository": "https://github.com/akasper/plate",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            (repo_root / ".grok-plugin" / "marketplace.json").write_text(
                json.dumps(
                    {
                        "plugins": [
                            {
                                "name": "plate-core",
                                "version": "../oops",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            (repo_root / "src" / "plate_core" / "__init__.py").write_text(
                '"""plate_core runtime package."""\n\n__version__ = "../oops"\n',
                encoding="utf-8",
            )

            report = validate_release_workspace(repo_root)

            self.assertEqual(report.release_version, "../oops")
            self.assertIn("Repository version '../oops' is not valid semver.", report.errors)
            self.assertEqual(report.release_file, None)
            self.assertEqual(report.release_file_version, None)
            self.assertEqual(len(report.errors), 1)


class VersionSyncReadTests(unittest.TestCase):
    def test_read_repository_versions_rejects_duplicate_version_lines(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            runtime = repo_root / "src" / "plate_core" / "__init__.py"
            runtime.write_text(
                '"""plate_core runtime package."""\n\n__version__ = "0.5.0"\n__version__ = "0.5.1"\n',
                encoding="utf-8",
            )

            with self.assertRaisesRegex(RuntimeError, "Expected exactly one version field"):
                read_repository_versions(repo_root)


class ReleaseWorkspaceValidationTests(unittest.TestCase):
    def test_validation_passes_for_synced_version_files_and_release_artifact(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            versioned_release = repo_root / ".agentic" / "releases" / "v0.5.0"
            versioned_release.mkdir(parents=True)
            (versioned_release / "release.json").write_text(
                json.dumps({"version": "0.5.0", "entries": []}),
                encoding="utf-8",
            )

            report = validate_release_workspace(repo_root)

            self.assertEqual(report.release_version, "0.5.0")
            self.assertEqual(report.release_tag, "v0.5.0")
            self.assertEqual(report.release_file, ".agentic/releases/v0.5.0/release.json")
            self.assertEqual(report.release_file_version, "0.5.0")
            self.assertEqual(report.errors, [])

    def test_validation_detects_out_of_sync_version_files(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            plugin_manifest_path = repo_root / "plugin" / "plugin.json"
            plugin_manifest = json.loads(plugin_manifest_path.read_text(encoding="utf-8"))
            plugin_manifest["version"] = "0.5.1"
            plugin_manifest_path.write_text(json.dumps(plugin_manifest), encoding="utf-8")

            report = validate_release_workspace(repo_root)

            self.assertIsNone(report.release_version)
            self.assertIsNone(report.release_tag)
            self.assertEqual(report.release_file, None)
            self.assertTrue(any("Repository version files are not in sync" in error for error in report.errors))

    def test_validation_requires_matching_release_artifact(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            versioned_release = repo_root / ".agentic" / "releases" / "v0.5.0"
            versioned_release.mkdir(parents=True)
            (versioned_release / "release.json").write_text(
                json.dumps({"version": "0.4.9", "entries": []}),
                encoding="utf-8",
            )

            report = validate_release_workspace(repo_root)

            self.assertEqual(report.release_version, "0.5.0")
            self.assertEqual(report.release_file_version, "0.4.9")
            self.assertTrue(
                any("does not match synced repository version" in error for error in report.errors),
                report.errors,
            )

    def test_validation_rejects_invalid_semver_without_follow_on_release_artifact_probe(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            pyproject = repo_root / "pyproject.toml"
            pyproject.write_text(
                "\n".join(
                    [
                        "[project]",
                        'name = "plate-core"',
                        'version = "../oops"',
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            (repo_root / "plugin" / "plugin.json").write_text(
                json.dumps({"name": "plate-core", "version": "../oops", "repository": "https://github.com/akasper/plate"}),
                encoding="utf-8",
            )
            (repo_root / ".plugin" / "plugin.json").write_text(
                json.dumps({"name": "plate-core", "version": "../oops", "repository": "https://github.com/akasper/plate"}),
                encoding="utf-8",
            )
            (repo_root / ".github" / "plugin" / "marketplace.json").write_text(
                json.dumps(
                    {
                        "name": "plate-marketplace",
                        "metadata": {"version": "../oops"},
                        "plugins": [{"name": "plate-core", "source": "plugin", "version": "../oops"}],
                    }
                ),
                encoding="utf-8",
            )
            (repo_root / ".grok-plugin" / "marketplace.json").write_text(
                json.dumps(
                    {
                        "name": "plate-marketplace",
                        "plugins": [{"name": "plate-core", "source": {"type": "local", "path": "./.plugin"}, "version": "../oops"}],
                    }
                ),
                encoding="utf-8",
            )
            (repo_root / "src" / "plate_core" / "__init__.py").write_text(
                '"""plate_core runtime package."""\n\n__version__ = "../oops"\n',
                encoding="utf-8",
            )

            report = validate_release_workspace(repo_root)

            self.assertEqual(report.release_version, "../oops")
            self.assertIn("Repository version '../oops' is not valid semver.", report.errors)
            self.assertEqual(report.release_file, None)
            self.assertEqual(report.release_file_version, None)
            self.assertEqual(len(report.errors), 1)


class GetReleaseStatusTests(unittest.TestCase):
    @staticmethod
    def _base_api(endpoint, *, release_branch=False, releases=None):
        """Shared mock API for get_release_status tests."""
        if endpoint.startswith("repos/owner/repo/branches/"):
            if release_branch and endpoint.endswith("/release"):
                return {"name": "release"}
            raise GhApiError("Not Found")
        if endpoint.startswith("search/issues?q=") and "label%3ARelease" in endpoint:
            return {"items": [], "total_count": 0}
        if endpoint.startswith("search/issues?q=") and "label%3AMajor" in endpoint:
            return {"items": [], "total_count": 0}
        if "/releases/" in endpoint:
            if releases is None:
                raise GhApiError("Not Found")
            if endpoint.endswith("/releases/latest"):
                return releases.get("latest") or (_ for _ in ()).throw(GhApiError("Not Found"))
            # /releases/tags/vX.Y.Z
            tag = endpoint.rsplit("/", 1)[-1]
            row = (releases or {}).get(tag)
            if row:
                return row
            raise GhApiError("Not Found")
        raise AssertionError(f"Unexpected endpoint: {endpoint}")

    def test_basic_status_no_release_branch(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            unreleased = d / "unreleased"
            unreleased.mkdir()
            frag = {
                "slug": "my-feat",
                "change_type": "feature",
                "surface": "test",
                "summary": "A feature",
                "links": [],
            }
            (unreleased / "my-feat.json").write_text(json.dumps(frag))

            client = Mock()
            client.api.side_effect = lambda *a, **k: self._base_api(a[0])

            with patch("plate_core.release.resolve_repo", return_value="owner/repo"):
                report = get_release_status(repo="owner/repo", releases_dir=d, client=client)

            self.assertFalse(report.release_branch_exists)
            self.assertEqual(report.release_branch_mode, "none")
            self.assertEqual(report.release_track_branches["release"], False)
            self.assertEqual(report.release_branch_reset_target, "main")
            self.assertGreaterEqual(len(report.warnings), 1)
            self.assertEqual(report.pending_fragment_count, 1)
            self.assertEqual(report.pending_fragments[0].slug, "my-feat")
            self.assertFalse(report.github_release_exists)

    def test_release_branch_present(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "v0.1.3.json").write_text('{"version":"0.1.3","entries":[]}')

            client = Mock()

            def api_side_effect(endpoint, method="GET", fields=None, retries=3, base_backoff=0.5):
                if endpoint == "repos/owner/repo/branches/release":
                    return {"name": "release"}
                if endpoint.startswith("repos/owner/repo/branches/"):
                    raise GhApiError("Not Found")
                if endpoint.startswith("search/issues?q=") and "label%3ARelease" in endpoint:
                    return {
                        "items": [
                            {
                                "number": 10,
                                "title": "Release v0.2.0",
                                "html_url": "https://...",
                            }
                        ],
                        "total_count": 1,
                    }
                if endpoint.startswith("search/issues?q=") and "label%3AMajor" in endpoint:
                    return {"items": [], "total_count": 0}
                if "/releases/" in endpoint:
                    raise GhApiError("Not Found")
                raise AssertionError(f"Unexpected endpoint: {endpoint}")

            client.api.side_effect = api_side_effect

            with patch("plate_core.release.resolve_repo", return_value="owner/repo"):
                report = get_release_status(repo="owner/repo", releases_dir=d, client=client)

            self.assertTrue(report.release_branch_exists)
            self.assertEqual(report.release_branch_mode, "legacy")
            self.assertEqual(report.release_track_branches["release-major"], False)
            self.assertEqual(report.release_branch_reset_target, "main")
            self.assertGreaterEqual(len(report.warnings), 1)
            self.assertEqual(report.latest_version, "0.1.3")
            self.assertEqual(len(report.open_release_issues), 1)
            self.assertFalse(report.github_release_exists)
            self.assertTrue(any("GitHub Release object missing" in w for w in report.warnings))

    def test_github_release_present_and_latest(self):
        """#594: status reports GitHub Releases exists + is_latest."""
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "v0.7.2.json").write_text('{"version":"0.7.2","entries":[]}')

            client = Mock()
            releases = {
                "v0.7.2": {
                    "id": 99,
                    "tag_name": "v0.7.2",
                    "html_url": "https://github.com/owner/repo/releases/tag/v0.7.2",
                },
                "latest": {
                    "id": 99,
                    "tag_name": "v0.7.2",
                    "html_url": "https://github.com/owner/repo/releases/tag/v0.7.2",
                },
            }
            client.api.side_effect = lambda *a, **k: self._base_api(
                a[0], release_branch=True, releases=releases
            )

            with patch("plate_core.release.resolve_repo", return_value="owner/repo"):
                report = get_release_status(repo="owner/repo", releases_dir=d, client=client)

            self.assertTrue(report.github_release_exists)
            self.assertTrue(report.github_release_is_latest)
            self.assertEqual(
                report.github_release_url,
                "https://github.com/owner/repo/releases/tag/v0.7.2",
            )
            self.assertEqual(report.github_release_tag, "v0.7.2")

    def test_to_dict_schema(self):
        report = ReleaseStatusReport(
            repo="owner/repo",
            release_branch_exists=True,
            release_track_branches={},
            release_branch_mode="legacy",
            release_branch_reset_target="main",
            warnings=[],
            open_release_issues=[],
            current_version="0.1.3",
            latest_version="0.1.3",
            pending_fragment_count=0,
            pending_fragments=[],
            extension_release_checks=[],
            active_next_release=None,
            linked_epics=[],
            on_hold_epics=[],
            release_track_summary={},
            github_release_exists=True,
            github_release_is_latest=False,
            github_release_url="https://example/releases/tag/v0.1.3",
            github_release_tag="v0.1.3",
        )
        d = report.to_dict()
        self.assertIn("release_branch_exists", d)
        self.assertIn("release_track_branches", d)
        self.assertIn("release_branch_mode", d)
        self.assertIn("release_branch_reset_target", d)
        self.assertIn("warnings", d)
        self.assertIn("pending_fragments", d)
        self.assertIn("extension_release_checks", d)
        self.assertIn("active_next_release", d)
        self.assertIn("linked_epics", d)
        self.assertIn("on_hold_epics", d)
        self.assertIn("release_track_summary", d)
        self.assertIn("github_release_exists", d)
        self.assertIn("github_release_is_latest", d)
        self.assertIn("github_release_url", d)
        self.assertIn("github_release_tag", d)

    def test_status_populates_next_release_linked_epics_and_on_hold(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "v0.1.3.json").write_text('{"version":"0.1.3","entries":[]}')

            client = Mock()

            def api_side_effect(endpoint, method="GET", fields=None, retries=3, base_backoff=0.5):
                if endpoint in {
                    "repos/owner/repo/branches/release",
                    "repos/owner/repo/branches/release-major",
                    "repos/owner/repo/branches/release-minor",
                    "repos/owner/repo/branches/release-patch",
                }:
                    return {"name": "release"}
                if endpoint.startswith("search/issues?q=") and "label%3ARelease" in endpoint:
                    return {
                        "items": [
                            {
                                "number": 50,
                                "title": "Next Release",
                                "html_url": "https://github.com/owner/repo/issues/50",
                            }
                        ],
                        "total_count": 1,
                    }
                if endpoint == "graphql":
                    return {
                        "data": {
                            "repository": {
                                "issue": {
                                    "closingIssuesReferences": {
                                        "nodes": [
                                            {
                                                "number": 306,
                                                "title": "Targeted epic",
                                                "url": "https://github.com/owner/repo/issues/306",
                                                "labels": {"nodes": [{"name": "Epic"}, {"name": "Minor"}]},
                                            }
                                        ]
                                    },
                                    "timelineItems": {
                                        "nodes": [
                                            {
                                                "subject": {
                                                    "__typename": "Issue",
                                                    "number": 306,
                                                    "title": "Targeted epic",
                                                    "url": "https://github.com/owner/repo/issues/306",
                                                    "labels": {"nodes": [{"name": "Epic"}, {"name": "Minor"}]},
                                                }
                                            }
                                        ]
                                    },
                                }
                            }
                        }
                    }
                if endpoint.startswith("search/issues?q=") and "label%3AMajor" in endpoint:
                    return {
                        "items": [
                            {
                                "number": 306,
                                "title": "Targeted epic",
                                "html_url": "https://github.com/owner/repo/issues/306",
                                "labels": [{"name": "Epic"}, {"name": "Minor"}],
                            },
                            {
                                "number": 307,
                                "title": "On-hold epic",
                                "html_url": "https://github.com/owner/repo/issues/307",
                                "labels": [{"name": "Epic"}, {"name": "Patch"}],
                            },
                            {
                                "number": 308,
                                "title": "Tracked feature",
                                "html_url": "https://github.com/owner/repo/issues/308",
                                "labels": [{"name": "Feature"}, {"name": "Major"}],
                            },
                        ],
                        "total_count": 3,
                    }
                if "/releases/" in endpoint:
                    # #594: no published GitHub Release for this fixture
                    raise GhApiError("Not Found")
                raise AssertionError(f"Unexpected endpoint: {endpoint}")

            client.api.side_effect = api_side_effect

            with patch("plate_core.release.resolve_repo", return_value="owner/repo"):
                report = get_release_status(repo="owner/repo", releases_dir=d, client=client)

            self.assertEqual(report.active_next_release["number"], 50)
            self.assertEqual(report.active_next_release["html_url"], "https://github.com/owner/repo/issues/50")
            self.assertEqual(report.release_branch_mode, "multi-track")
            self.assertEqual(report.release_branch_reset_target, "main")
            # Only expected warning is missing GitHub Release for local version (#594)
            self.assertTrue(
                all("GitHub Release" in w for w in report.warnings),
                report.warnings,
            )
            self.assertFalse(report.github_release_exists)
            self.assertEqual(
                report.linked_epics,
                [
                    {
                        "number": 306,
                        "title": "Targeted epic",
                        "html_url": "https://github.com/owner/repo/issues/306",
                        "labels": ["Epic", "Minor"],
                    }
                ],
            )
            self.assertEqual(
                report.on_hold_epics,
                [
                    {
                        "number": 307,
                        "title": "On-hold epic",
                        "html_url": "https://github.com/owner/repo/issues/307",
                        "labels": ["Epic", "Patch"],
                    }
                ],
            )
            self.assertEqual(report.release_track_summary, {"Major": 1, "Minor": 1, "Patch": 1})

    def test_status_marks_track_labeled_epics_on_hold_without_active_next_release(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "v0.1.3.json").write_text('{"version":"0.1.3","entries":[]}')

            client = Mock()

            def api_side_effect(endpoint, method="GET", fields=None, retries=3, base_backoff=0.5):
                if endpoint in {
                    "repos/owner/repo/branches/release",
                    "repos/owner/repo/branches/release-major",
                    "repos/owner/repo/branches/release-minor",
                    "repos/owner/repo/branches/release-patch",
                }:
                    return {"name": "release"}
                if endpoint.startswith("search/issues?q=") and "label%3ARelease" in endpoint:
                    return {"items": [], "total_count": 0}
                if endpoint.startswith("search/issues?q=") and "label%3AMajor" in endpoint:
                    return {
                        "items": [
                            {
                                "number": 401,
                                "title": "Track epic without active next",
                                "html_url": "https://github.com/owner/repo/issues/401",
                                "labels": [{"name": "Epic"}, {"name": "Minor"}],
                            }
                        ],
                        "total_count": 1,
                    }
                raise AssertionError(f"Unexpected endpoint: {endpoint}")

            client.api.side_effect = api_side_effect

            with patch("plate_core.release.resolve_repo", return_value="owner/repo"):
                report = get_release_status(repo="owner/repo", releases_dir=d, client=client)

            self.assertEqual(report.active_next_release, None)
            self.assertEqual(
                report.on_hold_epics,
                [
                    {
                        "number": 401,
                        "title": "Track epic without active next",
                        "html_url": "https://github.com/owner/repo/issues/401",
                        "labels": ["Epic", "Minor"],
                    }
                ],
            )

    def test_status_reports_hybrid_mode_when_track_branches_are_partial(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "v0.1.3.json").write_text('{"version":"0.1.3","entries":[]}')

            client = Mock()

            def api_side_effect(endpoint, method="GET", fields=None, retries=3, base_backoff=0.5):
                if endpoint in {"repos/owner/repo/branches/release", "repos/owner/repo/branches/release-major"}:
                    return {"name": "release"}
                if endpoint in {"repos/owner/repo/branches/release-minor", "repos/owner/repo/branches/release-patch"}:
                    raise GhApiError("Not Found")
                if endpoint.startswith("search/issues?q=") and "label%3ARelease" in endpoint:
                    return {"items": [], "total_count": 0}
                if endpoint.startswith("search/issues?q=") and "label%3AMajor" in endpoint:
                    return {"items": [], "total_count": 0}
                raise AssertionError(f"Unexpected endpoint: {endpoint}")

            client.api.side_effect = api_side_effect

            with patch("plate_core.release.resolve_repo", return_value="owner/repo"):
                report = get_release_status(repo="owner/repo", releases_dir=d, client=client)

            self.assertEqual(report.release_branch_mode, "hybrid")
            self.assertEqual(report.release_track_branches["release"], True)
            self.assertEqual(report.release_track_branches["release-major"], True)
            self.assertEqual(report.release_track_branches["release-minor"], False)
            self.assertEqual(report.release_track_branches["release-patch"], False)
            self.assertGreaterEqual(len(report.warnings), 1)


class ReleaseTargetEpicGuidanceTests(unittest.TestCase):
    def test_guidance_returns_manual_steps_for_epic_and_next_release(self):
        client = Mock()
        client.api.return_value = {
            "number": 306,
            "title": "Release ceremony refinement",
            "html_url": "https://github.com/owner/repo/issues/306",
            "labels": [{"name": "Epic"}, {"name": "Minor"}],
        }
        status = ReleaseStatusReport(
            repo="owner/repo",
            release_branch_exists=True,
            release_track_branches={"release": True, "release-major": True, "release-minor": True, "release-patch": True},
            release_branch_mode="multi-track",
            release_branch_reset_target="main",
            warnings=[],
            open_release_issues=[{"number": 50, "title": "Next Release", "html_url": "https://github.com/owner/repo/issues/50"}],
            current_version="0.1.3",
            latest_version="0.1.3",
            pending_fragment_count=0,
            pending_fragments=[],
            extension_release_checks=[],
            active_next_release={"number": 50, "title": "Next Release", "html_url": "https://github.com/owner/repo/issues/50"},
            linked_epics=[],
            on_hold_epics=[],
            release_track_summary={"Major": 0, "Minor": 1, "Patch": 0},
        )

        with patch("plate_core.release.resolve_repo", return_value="owner/repo"):
            with patch("plate_core.release.get_release_status", return_value=status):
                guidance = get_release_target_epic_guidance(epic_number=306, repo="owner/repo", client=client)

        self.assertTrue(guidance.can_target)
        self.assertFalse(guidance.api_write_supported)
        self.assertEqual(guidance.epic["number"], 306)
        self.assertEqual(guidance.active_next_release["number"], 50)
        self.assertIn("GitHub's public API does not support", guidance.message)
        self.assertEqual(len(guidance.manual_steps), 4)


class CleanupDeadBranchesTests(unittest.TestCase):
    def test_cleanup_dead_branches_dry_run(self):
        client = Mock()

        def api_side_effect(endpoint, method="GET", fields=None, retries=3, base_backoff=0.5):
            if endpoint == "repos/owner/repo":
                return {"default_branch": "main"}
            if endpoint == "repos/owner/repo/branches?per_page=100&page=1":
                return [
                    {"name": "main", "protected": True},
                    {"name": "release", "protected": False},
                    {"name": "release-minor", "protected": False},
                    {"name": "feature-merged", "protected": False},
                    {"name": "feature-open-pr", "protected": False},
                    {"name": "feature-unmerged", "protected": False},
                    {"name": "protected-branch", "protected": True},
                ]
            if endpoint == "repos/owner/repo/branches?per_page=100&page=2":
                return []
            if endpoint == "repos/owner/repo/pulls?state=open&head=owner:feature-merged&per_page=1":
                return []
            if endpoint == "repos/owner/repo/pulls?state=open&head=owner:feature-open-pr&per_page=1":
                return [{"number": 101}]
            if endpoint == "repos/owner/repo/pulls?state=open&head=owner:feature-unmerged&per_page=1":
                return []
            if endpoint == "repos/owner/repo/compare/main...feature-merged":
                return {"status": "behind", "ahead_by": 0}
            if endpoint == "repos/owner/repo/compare/main...feature-unmerged":
                return {"status": "ahead", "ahead_by": 2}
            raise AssertionError(f"Unexpected endpoint: {endpoint}")

        client.api.side_effect = api_side_effect
        with patch("plate_core.release.resolve_repo", return_value="owner/repo"):
            report = cleanup_dead_branches(repo="owner/repo", client=client)

        self.assertEqual(report.base_branch, "main")
        self.assertFalse(report.apply)
        self.assertEqual(report.candidates, ["feature-merged"])
        self.assertEqual(report.skipped_open_pr, ["feature-open-pr"])
        self.assertEqual(report.skipped_not_merged, ["feature-unmerged"])
        self.assertEqual(report.deleted, [])

    def test_cleanup_dead_branches_apply_with_failure(self):
        client = Mock()

        def api_side_effect(endpoint, method="GET", fields=None, retries=3, base_backoff=0.5):
            if endpoint == "repos/owner/repo":
                return {"default_branch": "main"}
            if endpoint == "repos/owner/repo/branches?per_page=100&page=1":
                return [
                    {"name": "feature-merged-a", "protected": False},
                    {"name": "feature-merged-b", "protected": False},
                ]
            if endpoint == "repos/owner/repo/branches?per_page=100&page=2":
                return []
            if endpoint in {
                "repos/owner/repo/pulls?state=open&head=owner:feature-merged-a&per_page=1",
                "repos/owner/repo/pulls?state=open&head=owner:feature-merged-b&per_page=1",
            }:
                return []
            if endpoint in {
                "repos/owner/repo/compare/main...feature-merged-a",
                "repos/owner/repo/compare/main...feature-merged-b",
            }:
                return {"status": "behind", "ahead_by": 0}
            if endpoint == "repos/owner/repo/git/refs/heads/feature-merged-a" and method == "DELETE":
                return {}
            if endpoint == "repos/owner/repo/git/refs/heads/feature-merged-b" and method == "DELETE":
                raise GhApiError("delete failed")
            raise AssertionError(f"Unexpected endpoint: {endpoint} ({method})")

        client.api.side_effect = api_side_effect
        with patch("plate_core.release.resolve_repo", return_value="owner/repo"):
            report = cleanup_dead_branches(
                repo="owner/repo",
                apply=True,
                client=client,
            )

        self.assertTrue(report.apply)
        self.assertEqual(report.candidates, ["feature-merged-a", "feature-merged-b"])
        self.assertEqual(report.deleted, ["feature-merged-a"])
        self.assertEqual(len(report.failed), 1)
        self.assertEqual(report.failed[0]["branch"], "feature-merged-b")


class FinalizeAutomationTests(unittest.TestCase):
    """Tests for #592: create_github_release (notes + assets + idempotent), guarded reset, ensure next issue.
    Mocks GhClient + subprocess to keep tests hermetic.
    """

    def _make_versioned_release(self, tmp: str, ver: str = "0.7.1", summary: str = "Test finalize") -> Path:
        d = Path(tmp)
        vdir = d / f"v{ver}"
        vdir.mkdir(parents=True)
        data = {
            "version": ver,
            "summary": summary,
            "entries": [
                {"change_type": "process", "surface": "finalize", "migration_impact": "see #592"},
            ],
            "closes_block": "Closes #592",
        }
        (vdir / "release.json").write_text(json.dumps(data), encoding="utf-8")
        assets = vdir / "assets"
        assets.mkdir()
        (assets / "notes.md").write_text("# extra", encoding="utf-8")
        return d

    @patch("plate_core.release.GhClient")
    def test_create_skips_when_exists(self, mock_client_cls):
        mock_client = mock_client_cls.return_value
        mock_client.api.return_value = {"id": 123, "html_url": "https://example/releases/tag/v0.7.1"}
        with TemporaryDirectory() as tmp:
            d = self._make_versioned_release(tmp, "0.7.1")
            info = create_github_release("v0.7.1", releases_dir=d, client=mock_client)
            self.assertTrue(info["exists"])
            self.assertFalse(info.get("created", False))

    @patch("plate_core.release.GhClient")
    def test_create_dry_run_and_assets(self, mock_client_cls):
        mock_client = mock_client_cls.return_value
        mock_client.api.side_effect = GhApiError("404 not found")
        with TemporaryDirectory() as tmp:
            d = self._make_versioned_release(tmp, "0.7.1")
            info = create_github_release("0.7.1", releases_dir=d, dry_run=True, client=mock_client)
            self.assertTrue(info["would_create"])
            self.assertIn("assets", info)
            self.assertIn("notes.md", info.get("assets", []))

    @patch("plate_core.release.GhClient")
    @patch("plate_core.release.run_hidden")
    def test_guarded_reset_dry_or_no_apply_prints_command(self, mock_run, mock_client_cls):
        mock_client = mock_client_cls.return_value
        # Make ls-remote (the git call inside perform) succeed for the guard so we reach would_reset
        mock_run.return_value = type("P", (), {"stdout": "abc123 refs/tags/v0.7.1", "returncode": 0})()
        with TemporaryDirectory() as tmp:
            d = self._make_versioned_release(tmp, "0.7.1")
            info = perform_guarded_hard_reset("0.7.1", releases_dir=d, dry_run=True, apply=False, client=mock_client)
            self.assertTrue(info.get("would_reset"))
            self.assertIn("commands", info)
            joined = " ".join(item.get("command", "") for item in info["commands"])
            self.assertIn("release", joined)

    @patch("plate_core.release._release_git_root")
    @patch("plate_core.release.run_hidden")
    def test_fast_forward_all_branches_legacy_release_only(self, mock_run, mock_root):
        mock_root.return_value = Path("/tmp/repo")
        tag_commit = "a" * 40
        release_tip = "b" * 40

        def fake_run(argv, **kwargs):
            cmd = argv
            if cmd[:3] == ["git", "ls-remote", "--tags"]:
                return type("P", (), {
                    "stdout": (
                        f"{tag_commit} refs/tags/v0.9.0\n"
                        f"{tag_commit} refs/tags/v0.9.0^{{}}"
                    ),
                    "returncode": 0,
                })()
            if cmd[:3] == ["git", "ls-remote", "--heads"]:
                branch = cmd[4].removeprefix("refs/heads/")
                if branch == "release":
                    return type("P", (), {"stdout": f"{release_tip} refs/heads/release", "returncode": 0})()
                return type("P", (), {"stdout": "", "returncode": 0})()
            if cmd[:2] == ["git", "fetch"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            if cmd[:2] == ["git", "rev-parse"]:
                ref = cmd[2]
                if ref == "refs/tags/v0.9.0":
                    return type("P", (), {"stdout": tag_commit, "returncode": 0})()
                if ref == "origin/release":
                    return type("P", (), {"stdout": release_tip, "returncode": 0})()
            if cmd[:3] == ["git", "merge-base", "--is-ancestor"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            if cmd[:3] == ["git", "push", "origin"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            if cmd[:3] == ["git", "log", "--oneline"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            raise AssertionError(argv)

        mock_run.side_effect = fake_run
        info = fast_forward_release_branches(
            "v0.9.0",
            apply=True,
            branches=("release",),
        )
        self.assertTrue(info.get("ok"))
        statuses = [item["status"] for item in info["results"]]
        self.assertEqual(statuses, ["fast_forwarded"])

    @patch("plate_core.release._release_git_root")
    @patch("plate_core.release.run_hidden")
    def test_fast_forward_stop_on_first_block(self, mock_run, mock_root):
        mock_root.return_value = Path("/tmp/repo")
        tag_commit = "c" * 40
        tips = {"release-major": "d" * 40, "release-minor": "e" * 40}

        def fake_run(argv, **kwargs):
            if argv[:3] == ["git", "ls-remote", "--tags"]:
                return type("P", (), {
                    "stdout": (
                        f"{tag_commit} refs/tags/v1.0.0\n"
                        f"{tag_commit} refs/tags/v1.0.0^{{}}"
                    ),
                    "returncode": 0,
                })()
            if argv[:3] == ["git", "ls-remote", "--heads"]:
                branch = argv[4].removeprefix("refs/heads/")
                if branch in tips:
                    return type("P", (), {"stdout": f"{tips[branch]} refs/heads/{branch}", "returncode": 0})()
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:2] == ["git", "fetch"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:2] == ["git", "rev-parse"]:
                ref = argv[2]
                if ref == "refs/tags/v1.0.0":
                    return type("P", (), {"stdout": tag_commit, "returncode": 0})()
                for branch, tip in tips.items():
                    if ref == f"origin/{branch}":
                        return type("P", (), {"stdout": tip, "returncode": 0})()
            if argv[:3] == ["git", "merge-base", "--is-ancestor"]:
                ancestor, descendant = argv[3], argv[4]
                if ancestor == tips["release-major"]:
                    return type("P", (), {"stdout": "", "returncode": 1})()
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:2] == ["git", "rev-parse"] and argv[2].endswith("^{tree}"):
                if "tags" in argv[2] or argv[2] == tag_commit:
                    return type("P", (), {"stdout": "tagtree", "returncode": 0})()
                return type("P", (), {"stdout": "branchtree", "returncode": 0})()
            if argv[:3] == ["git", "diff", "--name-only"]:
                return type("P", (), {"stdout": "src/unrelated.py", "returncode": 0})()
            if argv[:3] == ["git", "rev-list", "--parents"]:
                return type("P", (), {"stdout": f"{tag_commit} parentmain", "returncode": 0})()
            if argv[:2] == ["git", "log"] and "--format=%s" in argv:
                return type("P", (), {"stdout": "Merge pull request #1", "returncode": 0})()
            if argv[:3] == ["git", "log", "--oneline"]:
                return type("P", (), {"stdout": "deadbeef diverged", "returncode": 0})()
            raise AssertionError(argv)

        mock_run.side_effect = fake_run
        info = fast_forward_release_branches(
            "v1.0.0",
            apply=True,
            branches=("release-major", "release-minor"),
        )
        self.assertFalse(info.get("ok"))
        self.assertEqual(info.get("stop_policy"), "stop_on_first_block")
        self.assertEqual(info["blocked"]["branch"], "release-major")
        self.assertEqual(info["results"], [])

    @patch("plate_core.release._release_git_root")
    @patch("plate_core.release.run_hidden")
    def test_fast_forward_apply_blocked_squash_merged_status_not_suspected(self, mock_run, mock_root):
        mock_root.return_value = Path("/tmp/repo")
        tag_commit = "c" * 40
        branch_tip = "d" * 40

        def fake_run(argv, **kwargs):
            if argv[:3] == ["git", "ls-remote", "--tags"]:
                return type("P", (), {"stdout": f"{tag_commit} refs/tags/v1.0.0", "returncode": 0})()
            if argv[:3] == ["git", "ls-remote", "--heads"]:
                if argv[4] == "release-minor":
                    return type("P", (), {"stdout": f"{branch_tip} refs/heads/release-minor", "returncode": 0})()
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:2] == ["git", "fetch"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:2] == ["git", "rev-parse"]:
                ref = argv[2]
                if ref == "refs/tags/v1.0.0":
                    return type("P", (), {"stdout": tag_commit, "returncode": 0})()
                if ref == "origin/release-minor":
                    return type("P", (), {"stdout": branch_tip, "returncode": 0})()
                if ref.endswith("^{tree}"):
                    base = ref.removesuffix("^{tree}")
                    if base == tag_commit:
                        return type("P", (), {"stdout": "tagtree", "returncode": 0})()
                    return type("P", (), {"stdout": "branchtree", "returncode": 0})()
            if argv[:3] == ["git", "merge-base", "--is-ancestor"]:
                return type("P", (), {"stdout": "", "returncode": 1})()
            if argv[:3] == ["git", "diff", "--name-only"]:
                return type("P", (), {"stdout": "src/unrelated.py", "returncode": 0})()
            if argv[:3] == ["git", "rev-list", "--parents"]:
                return type("P", (), {"stdout": f"{tag_commit} parentmain parentmain2", "returncode": 0})()
            if argv[:2] == ["git", "log"] and "--format=%s" in argv:
                return type("P", (), {"stdout": "Merge pull request #99", "returncode": 0})()
            if argv[:3] == ["git", "log", "--oneline"]:
                return type("P", (), {"stdout": "deadbeef diverged", "returncode": 0})()
            raise AssertionError(argv)

        mock_run.side_effect = fake_run
        info = fast_forward_release_branches(
            "v1.0.0",
            apply=True,
            branches=("release-minor",),
        )
        self.assertFalse(info.get("ok"))
        self.assertFalse(info.get("squash_merged_suspected"))
        self.assertEqual(info["blocked"].get("squash_merged_status"), "not_suspected")

    @patch("plate_core.release._release_git_root")
    @patch("plate_core.release.run_hidden")
    def test_fast_forward_preview_squash_suspect_missing_ref_no_hard_reset(self, mock_run, mock_root):
        """Preview must not recommend --force-hard-reset when local refs are missing (#1575 review)."""
        mock_root.return_value = Path("/tmp/repo")
        tag_commit = "c" * 40
        branch_tip = "d" * 40
        fetch_calls: list[list[str]] = []

        def fail():
            return type("P", (), {"stdout": "", "returncode": 128})()

        def fake_run(argv, **kwargs):
            if argv[:2] == ["git", "fetch"]:
                if kwargs.get("cwd") in ("/tmp/repo", str(Path("/tmp/repo"))):
                    fetch_calls.append(list(argv))
                return fail()
            if argv[:3] == ["git", "ls-remote", "--tags"]:
                return type("P", (), {"stdout": f"{tag_commit} refs/tags/v0.10.0", "returncode": 0})()
            if argv[:3] == ["git", "ls-remote", "--heads"]:
                if argv[4].removeprefix("refs/heads/") == "release-minor":
                    return type("P", (), {"stdout": f"{branch_tip} refs/heads/release-minor", "returncode": 0})()
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:3] == ["git", "merge-base", "--is-ancestor"]:
                return type("P", (), {"stdout": "", "returncode": 1})()
            if argv[:3] == ["git", "remote", "get-url"]:
                return type("P", (), {"stdout": "https://github.com/o/r.git", "returncode": 0})()
            if argv[:2] == ["git", "init"] or argv[:3] == ["git", "remote", "add"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            # Release commits are missing locally: every other git lookup fails.
            if argv[:1] == ["git"]:
                return fail()
            raise AssertionError(argv)

        mock_run.side_effect = fake_run
        info = fast_forward_release_branches(
            "v0.10.0",
            dry_run=True,
            apply=False,
            branches=("release-minor",),
        )
        self.assertFalse(info.get("ok"))
        self.assertEqual(fetch_calls, [])
        self.assertNotEqual(info.get("squash_merged_suspected"), True)
        self.assertNotIn("recovery_command", info)
        self.assertNotIn("recovery_command", info["blocked"])
        self.assertEqual(info["blocked"].get("squash_merged_status"), "unknown_in_preview")
        comment = format_fast_forward_failure_comment(info)
        self.assertNotIn("--force-hard-reset", comment)
        self.assertIn("skipped", comment.lower())
        self.assertIn("`--apply`", comment)
        self.assertIn("GitHub release", comment)
        self.assertIn("not a dry diagnostic", comment)

    @patch("plate_core.release.run_hidden")
    def test_diff_bump_only_fails_closed_on_git_error(self, mock_run):
        mock_run.return_value = type("P", (), {"stdout": "", "returncode": 128})()
        self.assertFalse(_diff_is_release_bump_only("a" * 40, "b" * 40, cwd="/tmp/repo"))

    @patch("plate_core.release.run_hidden")
    def test_suspect_squash_false_when_refs_missing(self, mock_run):
        """Apply path: unresolvable refs must not look like a bump-only squash."""

        def fake_run(argv, **kwargs):
            if argv[:3] == ["git", "merge-base", "--is-ancestor"]:
                return type("P", (), {"stdout": "", "returncode": 1})()
            return type("P", (), {"stdout": "", "returncode": 128})()

        mock_run.side_effect = fake_run
        self.assertFalse(suspect_squash_merged_release("d" * 40, "c" * 40, cwd="/tmp/repo"))

    @patch("plate_core.release._release_git_root")
    @patch("plate_core.release.run_hidden")
    def test_fast_forward_squash_detected_includes_recovery(self, mock_run, mock_root):
        """#1455 v0.10.0 shape: release-minor stayed on 0.9.0 trees while tag carried 0.10.0 bump files."""
        mock_root.return_value = Path("/tmp/repo")
        tag_commit = "43e6d95"
        branch_tip = "e84454f"
        bump_diff = "\n".join(
            [
                ".agentic/releases/v0.10.0/release.json",
                ".agentic/releases/v0.10.0/fragments/1455.json",
                "pyproject.toml",
                "src/plate_core/__init__.py",
            ]
        )

        def fake_run(argv, **kwargs):
            if argv[:3] == ["git", "ls-remote", "--tags"]:
                return type("P", (), {"stdout": f"{tag_commit} refs/tags/v0.10.0", "returncode": 0})()
            if argv[:3] == ["git", "ls-remote", "--heads"]:
                if argv[4] == "release-minor":
                    return type("P", (), {"stdout": f"{branch_tip} refs/heads/release-minor", "returncode": 0})()
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:2] == ["git", "fetch"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:2] == ["git", "rev-parse"]:
                ref = argv[2]
                if ref == "refs/tags/v0.10.0":
                    return type("P", (), {"stdout": tag_commit, "returncode": 0})()
                if ref == "origin/release-minor":
                    return type("P", (), {"stdout": branch_tip, "returncode": 0})()
                if ref.endswith("^{tree}"):
                    if tag_commit in ref or "tags" in ref:
                        return type("P", (), {"stdout": "tagtree10", "returncode": 0})()
                    return type("P", (), {"stdout": "branchtree09", "returncode": 0})()
            if argv[:3] == ["git", "merge-base", "--is-ancestor"]:
                return type("P", (), {"stdout": "", "returncode": 1})()
            if argv[:3] == ["git", "diff", "--name-only"]:
                return type("P", (), {"stdout": bump_diff, "returncode": 0})()
            if argv[:3] == ["git", "rev-list", "--parents"]:
                return type("P", (), {"stdout": f"{tag_commit} parentmain", "returncode": 0})()
            if argv[:2] == ["git", "log"] and "--format=%s" in argv:
                return type("P", (), {"stdout": "v0.10.0 (#1453)", "returncode": 0})()
            if argv[:3] == ["git", "log", "--oneline"]:
                return type("P", (), {"stdout": "abc123 squashed history", "returncode": 0})()
            raise AssertionError(argv)

        mock_run.side_effect = fake_run
        info = fast_forward_release_branches(
            "v0.10.0",
            apply=True,
            branches=("release-minor",),
        )
        self.assertFalse(info.get("ok"))
        self.assertTrue(info.get("squash_merged_suspected"))
        self.assertEqual(info["blocked"].get("squash_merged_status"), "suspected")
        self.assertEqual(
            info.get("recovery_command"),
            format_release_finalize_recovery_command("0.10.0"),
        )
        comment = format_fast_forward_failure_comment(info)
        self.assertIn("--force-hard-reset --apply", comment)

    @patch("plate_core.release._release_git_root")
    @patch("plate_core.release.run_hidden")
    def test_fast_forward_plan_mode_skips_fetch_in_user_checkout(self, mock_run, mock_root):
        mock_root.return_value = Path("/tmp/repo")
        tag_commit = "a" * 40
        release_tip = "b" * 40
        fetch_calls: list[list[str]] = []

        def fake_run(argv, **kwargs):
            cwd = kwargs.get("cwd")
            if argv[:2] == ["git", "fetch"]:
                if cwd == "/tmp/repo" or cwd == str(Path("/tmp/repo")):
                    fetch_calls.append(list(argv))
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:3] == ["git", "ls-remote", "--tags"]:
                return type("P", (), {
                    "stdout": (
                        f"{tag_commit} refs/tags/v0.9.0\n"
                        f"{tag_commit} refs/tags/v0.9.0^{{}}"
                    ),
                    "returncode": 0,
                })()
            if argv[:3] == ["git", "ls-remote", "--heads"]:
                branch = argv[4].removeprefix("refs/heads/")
                if branch == "release":
                    return type("P", (), {"stdout": f"{release_tip} refs/heads/release", "returncode": 0})()
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:3] == ["git", "merge-base", "--is-ancestor"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:2] == ["git", "remote"]:
                return type("P", (), {"stdout": "https://github.com/o/r.git", "returncode": 0})()
            if argv[:2] == ["git", "init"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:3] == ["git", "remote", "add"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            raise AssertionError(argv)

        mock_run.side_effect = fake_run
        info = fast_forward_release_branches(
            "v0.9.0",
            dry_run=True,
            apply=False,
            branches=("release",),
        )
        self.assertTrue(info.get("ok"))
        self.assertEqual(fetch_calls, [])
        self.assertEqual(info["results"][0]["status"], "would_fast_forward")

    @patch("plate_core.release._release_git_root")
    @patch("plate_core.release.run_hidden")
    def test_fast_forward_idempotent_noop(self, mock_run, mock_root):
        mock_root.return_value = Path("/tmp/repo")
        sha = "f" * 40

        def fake_run(argv, **kwargs):
            if argv[:3] == ["git", "ls-remote", "--tags"]:
                return type("P", (), {
                    "stdout": f"{sha} refs/tags/v0.9.1\n{sha} refs/tags/v0.9.1^{{}}",
                    "returncode": 0,
                })()
            if argv[:3] == ["git", "ls-remote", "--heads"]:
                return type("P", (), {"stdout": f"{sha} refs/heads/release", "returncode": 0})()
            if argv[:2] == ["git", "fetch"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:2] == ["git", "rev-parse"]:
                return type("P", (), {"stdout": sha, "returncode": 0})()
            raise AssertionError(argv)

        mock_run.side_effect = fake_run
        first = fast_forward_release_branches("v0.9.1", apply=True, branches=("release",))
        second = fast_forward_release_branches("v0.9.1", apply=True, branches=("release",))
        self.assertTrue(first.get("ok"))
        self.assertTrue(second.get("ok"))
        self.assertEqual(first["results"][0]["status"], "noop")
        self.assertEqual(second["results"][0]["status"], "noop")

    @patch("plate_core.release._release_git_root")
    @patch("plate_core.release.run_hidden")
    def test_fast_forward_multi_track_skips_missing(self, mock_run, mock_root):
        mock_root.return_value = Path("/tmp/repo")
        tag_commit = "1" * 40
        tip = "2" * 40

        def fake_run(argv, **kwargs):
            if argv[:3] == ["git", "ls-remote", "--tags"]:
                return type("P", (), {
                    "stdout": (
                        f"{tag_commit} refs/tags/v2.0.0\n"
                        f"{tag_commit} refs/tags/v2.0.0^{{}}"
                    ),
                    "returncode": 0,
                })()
            if argv[:3] == ["git", "ls-remote", "--heads"]:
                branch = argv[4].removeprefix("refs/heads/")
                if branch == "release-patch":
                    return type("P", (), {"stdout": f"{tip} refs/heads/{branch}", "returncode": 0})()
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:2] == ["git", "fetch"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:2] == ["git", "rev-parse"]:
                ref = argv[2]
                if "v2.0.0" in ref:
                    return type("P", (), {"stdout": tag_commit, "returncode": 0})()
                if ref == "origin/release-patch":
                    return type("P", (), {"stdout": tip, "returncode": 0})()
            if argv[:3] == ["git", "merge-base", "--is-ancestor"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:3] == ["git", "push", "origin"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            raise AssertionError(argv)

        mock_run.side_effect = fake_run
        info = fast_forward_release_branches("v2.0.0", apply=True, branches=STANDING_TRACK_BRANCHES)
        self.assertTrue(info.get("ok"))
        by_branch = {item["branch"]: item["status"] for item in info["results"]}
        self.assertEqual(by_branch["release-major"], "skipped_missing")
        self.assertEqual(by_branch["release-minor"], "skipped_missing")
        self.assertEqual(by_branch["release-patch"], "fast_forwarded")
        self.assertEqual(by_branch["release"], "skipped_missing")

    def test_parse_ls_remote_tag_commit_sha_prefers_peeled_annotated_tag(self):
        from plate_core.release import _parse_ls_remote_tag_commit_sha

        tag_object = "1" * 40
        peeled = "2" * 40
        stdout = f"{tag_object} refs/tags/v1.0.0\n{peeled} refs/tags/v1.0.0^{{}}"
        self.assertEqual(_parse_ls_remote_tag_commit_sha(stdout, "v1.0.0"), peeled)

    def test_parse_ls_remote_tag_commit_sha_lightweight_tag(self):
        from plate_core.release import _parse_ls_remote_tag_commit_sha

        commit = "3" * 40
        stdout = f"{commit} refs/tags/v0.1.0"
        self.assertEqual(_parse_ls_remote_tag_commit_sha(stdout, "v0.1.0"), commit)

    @patch("plate_core.release._release_git_root")
    @patch("plate_core.release.run_hidden")
    def test_fast_forward_plan_uses_peeled_sha_for_annotated_tag(self, mock_run, mock_root):
        mock_root.return_value = Path("/tmp/repo")
        tag_object = "1" * 40
        peeled = "2" * 40
        release_tip = "b" * 40

        def fake_run(argv, **kwargs):
            if argv[:3] == ["git", "ls-remote", "--tags"]:
                return type("P", (), {
                    "stdout": (
                        f"{tag_object} refs/tags/v0.9.0\n"
                        f"{peeled} refs/tags/v0.9.0^{{}}"
                    ),
                    "returncode": 0,
                })()
            if argv[:3] == ["git", "ls-remote", "--heads"]:
                branch = argv[4].removeprefix("refs/heads/")
                if branch == "release":
                    return type("P", (), {"stdout": f"{release_tip} refs/heads/release", "returncode": 0})()
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:3] == ["git", "merge-base", "--is-ancestor"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:2] == ["git", "remote"]:
                return type("P", (), {"stdout": "https://github.com/o/r.git", "returncode": 0})()
            if argv[:2] == ["git", "init"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:3] == ["git", "remote", "add"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            if argv[:2] == ["git", "fetch"]:
                return type("P", (), {"stdout": "", "returncode": 0})()
            raise AssertionError(argv)

        mock_run.side_effect = fake_run
        info = fast_forward_release_branches(
            "v0.9.0",
            dry_run=True,
            apply=False,
            branches=("release",),
        )
        self.assertTrue(info.get("ok"))
        self.assertEqual(info["tag_commit"], peeled)
        self.assertEqual(info["results"][0]["status"], "would_fast_forward")

    def test_format_fast_forward_failure_comment_includes_blocked_branch(self):
        body = format_fast_forward_failure_comment(
            {
                "tag": "v1.0.0",
                "tag_commit": "abc",
                "blocked": {
                    "branch": "release",
                    "branch_tip": "def",
                    "unshipped_commits": ["111 bad"],
                },
            }
        )
        self.assertIn("PLATE (Grok Bot):", body)
        self.assertIn("release", body)
        self.assertIn("111 bad", body)

    @patch("plate_core.release._release_git_root")
    @patch("plate_core.release.run_hidden")
    def test_assess_release_pr_merge_commit_merge_vs_squash(self, mock_run, mock_root):
        mock_root.return_value = Path("/tmp/repo")

        def merge_run(argv, **kwargs):
            if argv[:3] == ["git", "rev-list", "--parents"]:
                return type("P", (), {"stdout": "abcd1111 parent1 parent2", "returncode": 0})()
            if argv[:2] == ["git", "log"] and "--format=%s" in argv:
                return type("P", (), {"stdout": "Merge pull request #1", "returncode": 0})()
            raise AssertionError(argv)

        mock_run.side_effect = merge_run
        merge_info = assess_release_pr_merge_commit("abcd1111")
        self.assertTrue(merge_info.get("ok"))
        self.assertIsNone(merge_info.get("warning"))

        def squash_run(argv, **kwargs):
            if argv[:3] == ["git", "rev-list", "--parents"]:
                return type("P", (), {"stdout": "squashsha parent1", "returncode": 0})()
            if argv[:2] == ["git", "log"] and "--format=%s" in argv:
                return type("P", (), {"stdout": "v0.10.0 (#1453)", "returncode": 0})()
            raise AssertionError(argv)

        mock_run.side_effect = squash_run
        squash_info = assess_release_pr_merge_commit("squashsha")
        self.assertFalse(squash_info.get("ok"))
        self.assertIn("squash", (squash_info.get("warning") or "").lower())

        def ff_run(argv, **kwargs):
            if argv[:3] == ["git", "rev-list", "--parents"]:
                return type("P", (), {"stdout": "ffsha parent1", "returncode": 0})()
            if argv[:2] == ["git", "log"] and "--format=%s" in argv:
                return type("P", (), {"stdout": "Release v0.12.0", "returncode": 0})()
            raise AssertionError(argv)

        mock_run.side_effect = ff_run
        ff_info = assess_release_pr_merge_commit("ffsha")
        self.assertTrue(ff_info.get("ok"))
        self.assertEqual(ff_info.get("method"), "fast_forward")

    def test_format_release_pr_merge_reminder_mentions_merge_not_squash(self):
        body = format_release_pr_merge_reminder()
        self.assertIn("--merge", body)
        self.assertIn("never", body.lower())

    def test_release_bump_path_classifier(self):
        self.assertTrue(_is_release_bump_path(".agentic/releases/v0.10.0/release.json"))
        self.assertTrue(_is_release_bump_path("pyproject.toml"))
        self.assertFalse(_is_release_bump_path("src/plate_core/release.py"))

    @patch("plate_core.release.run_hidden")
    def test_diff_is_release_bump_only_v010_shape(self, mock_run):
        bump_diff = "\n".join(
            [
                ".agentic/releases/v0.10.0/release.json",
                "pyproject.toml",
                "src/plate_core/__init__.py",
            ]
        )
        mock_run.return_value = type("P", (), {"stdout": bump_diff, "returncode": 0})()
        self.assertTrue(_diff_is_release_bump_only("e84454f", "43e6d95", cwd="/tmp"))

    @patch("plate_core.release.run_hidden")
    def test_list_release_json_paths_uses_first_parent_diff(self, mock_run):
        calls: list[list[str]] = []

        def fake_run(argv, **kwargs):
            calls.append(list(argv))
            if argv[:2] == ["git", "rev-parse"]:
                return type("P", (), {"stdout": "parent1", "returncode": 0})()
            if argv[:3] == ["git", "diff-tree", "--no-commit-id"]:
                return type(
                    "P",
                    (),
                    {
                        "stdout": ".agentic/releases/v0.10.0/release.json\npyproject.toml\n",
                        "returncode": 0,
                    },
                )()
            raise AssertionError(argv)

        mock_run.side_effect = fake_run
        paths = list_release_json_paths_in_merge_commit("mergecommit", cwd="/tmp/repo")
        self.assertEqual(paths, [".agentic/releases/v0.10.0/release.json"])
        diff_calls = [c for c in calls if c[:3] == ["git", "diff-tree", "--no-commit-id"]]
        self.assertEqual(diff_calls[0][5:7], ["parent1", "mergecommit"])

    def test_list_release_json_paths_merge_commit_fixture_repo(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.com"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Test"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            (root / "README.md").write_text("base\n", encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=root, check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "base"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "branch", "-M", "main"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "checkout", "-b", "release-v0.10.0"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            rel_dir = root / ".agentic/releases/v0.10.0"
            rel_dir.mkdir(parents=True)
            (rel_dir / "release.json").write_text(
                '{"version": "0.10.0"}',
                encoding="utf-8",
            )
            subprocess.run(["git", "add", ".agentic"], cwd=root, check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "cut v0.10.0"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            subprocess.run(["git", "checkout", "main"], cwd=root, check=True, capture_output=True)
            head_before = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            subprocess.run(
                ["git", "merge", "--no-ff", "-m", "Merge pull request #1453 from release-v0.10.0", "release-v0.10.0"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            merge_sha = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            self.assertNotEqual(head_before, merge_sha)
            paths = list_release_json_paths_in_merge_commit(merge_sha, cwd=str(root))
            self.assertEqual(paths, [".agentic/releases/v0.10.0/release.json"])

    @patch("plate_core.release.assess_release_pr_merge_commit")
    @patch("plate_core.release.run_hidden")
    def test_suspect_squash_v010_incident_without_identical_trees(
        self, mock_run, mock_assess
    ):
        """Regression for #1455 production incident: 0.9.0 track tip vs 0.10.0 squash tag."""

        def fake_run(argv, **kwargs):
            if argv[:3] == ["git", "merge-base", "--is-ancestor"]:
                return type("P", (), {"returncode": 1})()
            if argv[:2] == ["git", "rev-parse"] and argv[2].endswith("^{tree}"):
                if "43e6d95" in argv[2]:
                    return type("P", (), {"stdout": "tagtree10", "returncode": 0})()
                return type("P", (), {"stdout": "branchtree09", "returncode": 0})()
            if argv[:3] == ["git", "diff", "--name-only"]:
                return type(
                    "P",
                    (),
                    {
                        "stdout": ".agentic/releases/v0.10.0/release.json\npyproject.toml\n",
                        "returncode": 0,
                    },
                )()
            raise AssertionError(argv)

        mock_run.side_effect = fake_run
        mock_assess.return_value = {"ok": False, "method": "squash_or_rebase_suspected"}
        self.assertTrue(
            suspect_squash_merged_release("e84454f", "43e6d95", cwd="/tmp/repo")
        )

    @patch("plate_core.release.GhClient")
    def test_ensure_next_issue_creates_when_missing(self, mock_client_cls):
        mock_client = mock_client_cls.return_value
        mock_client.api.side_effect = [
            {"items": []},
            {"items": [{"number": 100, "milestone": {"number": 5}}]},
            {"number": 999, "html_url": "https://ex/999"},
        ]
        info = ensure_next_release_issue(client=mock_client)
        self.assertTrue(info.get("created") or info.get("exists"))
        create_calls = [
            c
            for c in mock_client.api.call_args_list
            if len(c[0]) > 0 and str(c[0][0]).endswith("/issues") and c[1].get("method") == "POST"
        ]
        self.assertEqual(len(create_calls), 1)
        _args, kwargs = create_calls[0]
        fields = kwargs.get("fields", {})
        self.assertEqual(fields.get("labels"), ["Release"])
        self.assertEqual(fields.get("milestone"), 5)

    @patch("plate_core.release.GhClient")
    def test_ensure_next_issue_dry_run_and_search_fail_closed(self, mock_client_cls):
        mock_client = mock_client_cls.return_value
        mock_client.api.side_effect = RuntimeError("search down")
        info = ensure_next_release_issue(client=mock_client, dry_run=True)
        self.assertFalse(info.get("ok", True))
        self.assertIn("search_failed", info.get("error", ""))

        mock_client.api.side_effect = [
            {"items": [{"number": 12, "title": "Next Release", "html_url": "https://ex/12"}]},
        ]
        plan = ensure_next_release_issue(client=mock_client, dry_run=True)
        self.assertTrue(plan.get("exists"))

    @patch("plate_core.release.GhClient")
    def test_inherit_next_release_milestone_number(self, mock_client_cls):
        mock_client = mock_client_cls.return_value
        mock_client.api.return_value = {
            "items": [
                {"number": 200, "milestone": None},
                {"number": 150, "milestone": {"number": 7}},
            ]
        }
        self.assertEqual(inherit_next_release_milestone_number(client=mock_client), 7)

    @patch("plate_core.release.resolve_repo", return_value="owner/repo")
    @patch("plate_core.release.GhClient")
    def test_inherit_milestone_from_renamed_predecessor_issue(self, mock_client_cls, _repo):
        mock_client = mock_client_cls.return_value
        mock_client.api.side_effect = [
            {"milestone": {"number": 11}, "title": "v0.13.0"},
        ]
        self.assertEqual(
            inherit_next_release_milestone_number(client=mock_client, from_issue_number=200),
            11,
        )
        mock_client.api.assert_called_once_with("repos/owner/repo/issues/200")

    @patch("plate_core.release.resolve_repo", return_value="owner/repo")
    @patch("plate_core.release.GhClient")
    def test_ensure_next_release_uses_predecessor_milestone(self, mock_client_cls, _repo):
        mock_client = mock_client_cls.return_value
        mock_client.api.side_effect = [
            {"items": []},
            {"milestone": {"number": 9}, "title": "v0.12.0"},
            {"number": 300, "html_url": "https://ex/300"},
        ]
        info = ensure_next_release_issue(
            client=mock_client,
            predecessor_issue_number=200,
        )
        self.assertTrue(info.get("created"))
        create_call = mock_client.api.call_args_list[-1]
        self.assertEqual(create_call[0][0], "repos/owner/repo/issues")
        self.assertEqual(create_call[1]["fields"]["milestone"], 9)

    @patch("plate_core.release.GhClient")
    def test_release_window_cleared_on_cut_cycle_closed_issue(self, mock_client_cls):
        mock_client = mock_client_cls.return_value
        mock_client.api.side_effect = [
            {"items": []},
            {"labels": [{"name": "Release"}, {"name": RELEASE_WINDOW_OPEN_LABEL}]},
            None,
        ]

        info = set_next_release_release_window_open(
            want_open=False,
            client=mock_client,
            extra_issue_numbers=[1454],
        )
        self.assertTrue(info.get("ok"))
        self.assertEqual(info.get("issue_number"), 1454)

    @patch("plate_core.release.GhClient")
    @patch("plate_core.release.run_hidden")
    def test_create_github_release_uses_verify_tag_and_positional_assets(
        self, mock_run, mock_client_cls
    ):
        mock_client = mock_client_cls.return_value
        mock_client.api.side_effect = [
            GhApiError("404 not found"),
            {"id": 1, "html_url": "https://example/releases/tag/v0.7.1"},
        ]
        mock_run.return_value = type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        with TemporaryDirectory() as tmp:
            d = self._make_versioned_release(tmp, "0.7.1")
            create_github_release("0.7.1", releases_dir=d, client=mock_client)
        cmd = mock_run.call_args[0][0]
        self.assertIn("--verify-tag", cmd)
        self.assertNotIn("--asset", cmd)
        self.assertIn("notes.md", cmd[-1])


class GhPlateSyncPlanTests(unittest.TestCase):
    """#613 pure plan helper for thin-shim post-release sync."""

    def test_normalize_tag(self):
        self.assertEqual(normalize_release_tag("0.7.2"), "v0.7.2")
        self.assertEqual(normalize_release_tag("v1.0.0"), "v1.0.0")
        self.assertIsNone(normalize_release_tag(""))

    def test_plan_gh_plate_sync(self):
        plan = plan_gh_plate_sync("v0.8.0")
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["tag"], "v0.8.0")
        self.assertEqual(plan["version"], "0.8.0")
        self.assertEqual(plan["files"]["PLATE_CORE_VERSION"], "0.8.0")
        self.assertTrue(plan["idempotent"])
        self.assertIn("plate-core 0.8.0", plan["notes_body"])
        self.assertIn("publish-gh-plate-extension.yml", plan["workflow"])

    def test_plan_requires_version(self):
        plan = plan_gh_plate_sync(None)
        self.assertFalse(plan["ok"])


class ReleaseStandingRepairTests(unittest.TestCase):
    """#320 release init/repair standing state."""

    def test_diagnose_never_initialized(self):
        client = Mock()

        def api(endpoint, method="GET", fields=None, retries=3, base_backoff=0.5):
            if "/branches/" in endpoint:
                raise GhApiError("Not Found")
            if endpoint.startswith("search/issues"):
                return {"items": []}
            raise AssertionError(endpoint)

        client.api.side_effect = api
        with patch("plate_core.release.resolve_repo", return_value="owner/repo"), patch(
            "plate_core.release.run_hidden",
            return_value=type("P", (), {"stdout": "", "returncode": 0})(),
        ), patch("plate_core.release.Path") as MockPath:
            # No local versioned release dirs
            inst = MockPath.return_value
            inst.exists.return_value = False
            d = diagnose_release_standing_state(repo="owner/repo", client=client)
        self.assertEqual(d["health"], "never_initialized")
        self.assertEqual(len(d["missing_branches"]), 4)
        self.assertTrue(d["needs_next_issue"])

    def test_diagnose_healthy(self):
        client = Mock()

        def api(endpoint, method="GET", fields=None, retries=3, base_backoff=0.5):
            if "/branches/" in endpoint:
                return {"name": "ok"}
            if endpoint.startswith("search/issues"):
                return {
                    "items": [
                        {
                            "number": 1,
                            "title": "Next Release",
                            "html_url": "https://x/1",
                        }
                    ]
                }
            raise AssertionError(endpoint)

        client.api.side_effect = api
        with patch("plate_core.release.resolve_repo", return_value="owner/repo"):
            d = diagnose_release_standing_state(repo="owner/repo", client=client)
        self.assertEqual(d["health"], "healthy")
        self.assertFalse(d["needs_branch_repair"])

    def test_repair_dry_run_plans_branches(self):
        client = Mock()

        def api(endpoint, method="GET", fields=None, retries=3, base_backoff=0.5):
            if "/branches/release" in endpoint or endpoint.endswith("/branches/release-major") or endpoint.endswith("/branches/release-minor") or endpoint.endswith("/branches/release-patch") or endpoint.endswith("/branches/release"):
                raise GhApiError("Not Found")
            if "/branches/" in endpoint and method == "GET":
                # default branch
                return {"commit": {"sha": "abc1234deadbeef"}}
            if endpoint == "repos/owner/repo":
                return {"default_branch": "main"}
            if endpoint.startswith("search/issues"):
                return {"items": []}
            raise AssertionError(endpoint)

        client.api.side_effect = api
        with patch("plate_core.release.resolve_repo", return_value="owner/repo"), patch(
            "plate_core.release.run_hidden",
            return_value=type("P", (), {"stdout": "", "returncode": 0})(),
        ):
            out = repair_release_standing_state(
                repo="owner/repo", client=client, dry_run=True, apply=False
            )
        self.assertTrue(out["dry_run"])
        states = {a["action"]: a["state"] for a in out["actions"]}
        self.assertIn("planned", states.values())
        ensure = [a for a in out["actions"] if a["action"] == "ensure-next-release-issue"][0]
        self.assertTrue(ensure.get("required"))
        self.assertEqual(ensure.get("reason"), NEXT_RELEASE_STARTER_ISSUE_REASON)
        self.assertEqual(ensure.get("doc"), NEXT_RELEASE_CEREMONY_DOC)
        self.assertEqual(ensure.get("mandatory_adoption_issue"), NEXT_RELEASE_MANDATORY_ADOPTION_ISSUE_URL)
        self.assertIn("required starter issue", str(ensure.get("detail")))

    def test_pick_canonical_next_release_issue(self):
        issues = [
            {"number": 10, "title": "Next Release"},
            {"number": 5, "title": "Next Release"},
        ]
        canonical = pick_canonical_next_release_issue(issues)
        self.assertEqual(canonical["number"], 5)

    def test_repair_dedupe_need_human(self):
        client = Mock()

        def api(endpoint, method="GET", fields=None, retries=3, base_backoff=0.5):
            if "/branches/" in endpoint:
                return {"name": "ok"}
            if endpoint.startswith("search/issues"):
                return {
                    "items": [
                        {"number": 1, "title": "Next Release", "html_url": "u1"},
                        {"number": 2, "title": "Next Release", "html_url": "u2"},
                    ]
                }
            raise AssertionError(endpoint)

        client.api.side_effect = api
        with patch("plate_core.release.resolve_repo", return_value="owner/repo"):
            out = repair_release_standing_state(
                repo="owner/repo", client=client, dry_run=True, apply=False
            )
        self.assertEqual(out["diagnosis"]["health"], "drifted")
        dedupe = [a for a in out["actions"] if a["action"] == "dedupe-next-release-issues"]
        self.assertEqual(dedupe[0]["state"], "need:human")
        self.assertTrue(dedupe[0].get("required"))
        self.assertEqual(dedupe[0]["canonical_next_release_issue"]["number"], 1)
        self.assertEqual(dedupe[0]["detail"]["canonical_issue_number"], 1)

    def test_repair_already_configured_next_release_marks_required(self):
        client = Mock()

        def api(endpoint, method="GET", fields=None, retries=3, base_backoff=0.5):
            if "/branches/" in endpoint:
                return {"name": "ok"}
            if endpoint.startswith("search/issues"):
                return {
                    "items": [
                        {
                            "number": 42,
                            "title": "Next Release",
                            "html_url": "https://x/42",
                        }
                    ]
                }
            raise AssertionError(endpoint)

        client.api.side_effect = api
        with patch("plate_core.release.resolve_repo", return_value="owner/repo"):
            out = repair_release_standing_state(
                repo="owner/repo", client=client, dry_run=True, apply=False
            )
        ensure = [a for a in out["actions"] if a["action"] == "ensure-next-release-issue"][0]
        self.assertEqual(ensure["state"], "already-configured")
        self.assertTrue(ensure.get("required"))
        self.assertEqual(ensure.get("reason"), NEXT_RELEASE_STARTER_ISSUE_REASON)


class ReleaseFinalizeRelativeReleasesDirTests(unittest.TestCase):
    def test_validate_release_workspace_relative_and_default_releases_dir(self):
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            _seed_version_files(repo_root, version="0.5.0")
            versioned_release = repo_root / ".agentic" / "releases" / "v0.5.0"
            versioned_release.mkdir(parents=True)
            (versioned_release / "release.json").write_text(
                json.dumps({"version": "0.5.0", "entries": []}),
                encoding="utf-8",
            )

            previous = os.getcwd()
            try:
                os.chdir(repo_root)
                default_report = validate_release_workspace(Path("."))
                relative_report = validate_release_workspace(
                    repo_root,
                    releases_dir=Path(".agentic/releases"),
                )
            finally:
                os.chdir(previous)

            self.assertEqual(default_report.errors, [])
            self.assertEqual(relative_report.errors, [])
            self.assertEqual(
                relative_report.release_file,
                ".agentic/releases/v0.5.0/release.json",
            )


class ReleaseFinalizeAdopterRootDiscoveryTests(unittest.TestCase):
    """create_github_release / resolve_releases_dir outside plate-core source markers."""

    def _seed_release_tree(self, releases_root: Path, ver: str = "0.7.1") -> None:
        versioned = releases_root / f"v{ver}"
        versioned.mkdir(parents=True, exist_ok=True)
        (versioned / "release.json").write_text(
            json.dumps({"version": ver, "summary": "Adopter test", "entries": []}),
            encoding="utf-8",
        )

    @patch("plate_core.release.GhClient")
    @patch("plate_core.release.resolve_repo", return_value="owner/adopter")
    def test_resolve_and_create_with_absolute_releases_dir_outside_plate_core_tree(
        self, _mock_resolve, mock_client_cls
    ):
        mock_client = mock_client_cls.return_value
        mock_client.api.side_effect = GhApiError("404 not found")
        with TemporaryDirectory() as tmp:
            releases = Path(tmp) / "standalone-releases"
            self._seed_release_tree(releases)
            previous = os.getcwd()
            try:
                os.chdir("/tmp")
                resolved = resolve_releases_dir(Path("/tmp"), releases)
                self.assertEqual(resolved, releases.resolve())
                info = create_github_release(
                    "0.7.1",
                    releases_dir=releases,
                    repo="owner/adopter",
                    dry_run=True,
                    client=mock_client,
                )
            finally:
                os.chdir(previous)
            self.assertTrue(info["would_create"])

    @patch("plate_core.release.GhClient")
    @patch("plate_core.release.resolve_repo", return_value="owner/adopter")
    def test_resolve_and_create_with_relative_releases_dir_adopter_layout(
        self, _mock_resolve, mock_client_cls
    ):
        mock_client = mock_client_cls.return_value
        mock_client.api.side_effect = GhApiError("404 not found")
        with TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "adopter"
            releases = repo_root / ".agentic" / "releases"
            self._seed_release_tree(releases)
            previous = os.getcwd()
            try:
                os.chdir(repo_root)
                resolved = resolve_releases_dir(Path("."), Path(".agentic/releases"))
                self.assertEqual(resolved, releases.resolve())
                info = create_github_release(
                    "0.7.1",
                    releases_dir=Path(".agentic/releases"),
                    repo="owner/adopter",
                    dry_run=True,
                    client=mock_client,
                )
            finally:
                os.chdir(previous)
            self.assertTrue(info["would_create"])


if __name__ == "__main__":
    unittest.main()


