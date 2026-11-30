"""Edge-case unit tests for comment_attribution and procutil (#1580)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from plate_core.comment_attribution import (
    DEFAULT_ATTRIBUTION_FORMAT,
    apply_comment_attribution,
    resolve_comment_attribution,
)
from plate_core.plate_config import DEFAULT_CONFIG
from plate_core.procutil import (
    CREATE_NO_WINDOW,
    STARTF_USESHOWWINDOW,
    SW_HIDE,
    check_call_hidden,
    check_output_hidden,
    hidden_subprocess_kwargs,
)

_DEFAULT_CA = (DEFAULT_CONFIG.get("autonomy") or {}).get("comment_attribution") or {}


class _FakeStartupInfo:
    """Minimal STARTUPINFO stand-in for the Windows branch."""

    def __init__(self) -> None:
        self.dwFlags = 0
        self.wShowWindow = None


class ResolveCommentAttributionEdgeTests(unittest.TestCase):
    def test_non_dict_is_treated_as_empty_and_uses_defaults(self):
        settings = resolve_comment_attribution(autonomy={"comment_attribution": "nope"})
        self.assertEqual(settings["enabled"], _DEFAULT_CA.get("enabled", True))
        self.assertEqual(settings["format"], _DEFAULT_CA.get("format") or DEFAULT_ATTRIBUTION_FORMAT)

    def test_non_bool_enabled_is_coerced_to_true(self):
        for value in ("yes", 1, 0, "false", []):
            with self.subTest(value=value):
                settings = resolve_comment_attribution(
                    autonomy={"comment_attribution": {"enabled": value}}
                )
                self.assertIs(settings["enabled"], True)

    def test_explicit_false_enabled_is_kept(self):
        settings = resolve_comment_attribution(
            autonomy={"comment_attribution": {"enabled": False}}
        )
        self.assertIs(settings["enabled"], False)

    def test_blank_or_non_string_format_falls_back_to_default(self):
        for value in ("   ", 5, None, ""):
            with self.subTest(value=value):
                settings = resolve_comment_attribution(
                    autonomy={"comment_attribution": {"format": value}}
                )
                self.assertEqual(settings["format"], DEFAULT_ATTRIBUTION_FORMAT)

    def test_valid_custom_format_is_kept(self):
        custom = "{agent} for {on_behalf_of}"
        settings = resolve_comment_attribution(
            autonomy={"comment_attribution": {"format": custom}}
        )
        self.assertEqual(settings["format"], custom)


class ApplyCommentAttributionEdgeTests(unittest.TestCase):
    def _root(self, tmp: str) -> Path:
        return Path(tmp)

    def test_disabled_returns_stripped_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = apply_comment_attribution(
                "  hi  ", agent="bot", enabled=False, repo_root=self._root(tmp)
            )
        self.assertEqual(out, "hi")

    def test_blank_agent_returns_stripped_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = apply_comment_attribution(
                "  hi  ", agent="  ", repo_root=self._root(tmp)
            )
        self.assertEqual(out, "hi")

    def test_none_on_behalf_of_uses_account_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = apply_comment_attribution(
                "hi", agent="bot", on_behalf_of=None, repo_root=self._root(tmp)
            )
        self.assertTrue(out.startswith("🤖 bot on behalf of the account owner"))

    def test_template_errors_fall_back_to_default_header(self):
        expected = DEFAULT_ATTRIBUTION_FORMAT.format(
            agent="bot", on_behalf_of="Andrew"
        )
        for tpl in ("{agent} {missing}", "{agent"):
            with self.subTest(tpl=tpl), tempfile.TemporaryDirectory() as tmp:
                out = apply_comment_attribution(
                    "hi",
                    agent="bot",
                    on_behalf_of="Andrew",
                    format_template=tpl,
                    repo_root=self._root(tmp),
                )
                self.assertEqual(out, f"{expected}\n\nhi")

    def test_blank_template_returns_body_without_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = apply_comment_attribution(
                "hi", agent="bot", format_template="   ", repo_root=self._root(tmp)
            )
        self.assertEqual(out, "hi")

    def test_existing_header_is_not_duplicated(self):
        header = DEFAULT_ATTRIBUTION_FORMAT.format(
            agent="bot", on_behalf_of="Andrew"
        )
        body = f"{header}\n\noriginal"
        with tempfile.TemporaryDirectory() as tmp:
            out = apply_comment_attribution(
                body, agent="bot", on_behalf_of="Andrew", repo_root=self._root(tmp)
            )
        self.assertEqual(out, body)

    def test_empty_body_returns_only_header(self):
        header = DEFAULT_ATTRIBUTION_FORMAT.format(
            agent="bot", on_behalf_of="Andrew"
        )
        with tempfile.TemporaryDirectory() as tmp:
            out = apply_comment_attribution(
                "", agent="bot", on_behalf_of="Andrew", repo_root=self._root(tmp)
            )
        self.assertEqual(out, header)

    def test_none_body_returns_only_header(self):
        header = DEFAULT_ATTRIBUTION_FORMAT.format(
            agent="bot", on_behalf_of="Andrew"
        )
        with tempfile.TemporaryDirectory() as tmp:
            out = apply_comment_attribution(
                None, agent="bot", on_behalf_of="Andrew", repo_root=self._root(tmp)
            )
        self.assertEqual(out, header)


class ProcutilWindowsStartupInfoEdgeTests(unittest.TestCase):
    def test_creates_fake_startupinfo_when_absent(self):
        with patch("plate_core.procutil.sys.platform", "win32"), patch(
            "plate_core.procutil.subprocess.STARTUPINFO", _FakeStartupInfo, create=True
        ):
            kwargs = hidden_subprocess_kwargs({})
        startup = kwargs["startupinfo"]
        self.assertIsInstance(startup, _FakeStartupInfo)
        self.assertTrue(startup.dwFlags & STARTF_USESHOWWINDOW)
        self.assertEqual(startup.wShowWindow, SW_HIDE)

    def test_caller_startupinfo_is_reused_and_flagged(self):
        caller = _FakeStartupInfo()
        caller.dwFlags = 0x4
        with patch("plate_core.procutil.sys.platform", "win32"), patch(
            "plate_core.procutil.subprocess.STARTUPINFO", _FakeStartupInfo, create=True
        ):
            kwargs = hidden_subprocess_kwargs({"startupinfo": caller})
        self.assertIs(kwargs["startupinfo"], caller)
        self.assertEqual(caller.dwFlags, 0x4 | STARTF_USESHOWWINDOW)

    def test_win32_without_startupinfo_still_sets_creationflags(self):
        with patch("plate_core.procutil.sys.platform", "win32"), patch(
            "plate_core.procutil.subprocess.STARTUPINFO", None, create=True
        ):
            kwargs = hidden_subprocess_kwargs({})
        self.assertNotIn("startupinfo", kwargs)
        self.assertTrue(kwargs["creationflags"] & CREATE_NO_WINDOW)


class ProcutilTextAndEnvEdgeTests(unittest.TestCase):
    def test_universal_newlines_sets_utf8_and_replace(self):
        kwargs = hidden_subprocess_kwargs({"universal_newlines": True})
        self.assertEqual(kwargs["encoding"], "utf-8")
        self.assertEqual(kwargs["errors"], "replace")

    def test_caller_encoding_is_kept(self):
        kwargs = hidden_subprocess_kwargs({"text": True, "encoding": "latin-1"})
        self.assertEqual(kwargs["encoding"], "latin-1")
        self.assertEqual(kwargs["errors"], "replace")

    def test_input_kwargs_dict_is_not_mutated(self):
        caller = {"text": True}
        hidden_subprocess_kwargs(caller)
        self.assertEqual(caller, {"text": True})

    def test_caller_env_dict_is_copied_not_mutated(self):
        caller_env = {"PATH": "x"}
        kwargs = hidden_subprocess_kwargs({"env": caller_env})
        self.assertIsNot(kwargs["env"], caller_env)
        self.assertEqual(caller_env, {"PATH": "x"})
        self.assertEqual(kwargs["env"]["GH_NO_UPDATE_NOTIFIER"], "1")
        self.assertEqual(kwargs["env"]["DO_NOT_TRACK"], "1")


class ProcutilRunnerEdgeTests(unittest.TestCase):
    def test_check_call_hidden_returns_zero(self):
        self.assertEqual(
            check_call_hidden([sys.executable, "-c", "pass"]),
            0,
        )

    def test_check_output_hidden_returns_text(self):
        out = check_output_hidden(
            [sys.executable, "-c", "print('hi')"], text=True
        )
        self.assertEqual(out, "hi\n")

    def test_check_output_hidden_rejects_shell(self):
        with self.assertRaises(ValueError):
            check_output_hidden("echo hi", shell=True)


if __name__ == "__main__":
    unittest.main()
