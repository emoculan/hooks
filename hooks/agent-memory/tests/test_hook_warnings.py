import contextlib
import io
import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_memory import hooks


class HookWarningTests(unittest.TestCase):
    def invoke(self, *, opted_in, error):
        config = SimpleNamespace(exists=True, is_enabled=True)
        environment = {"AGENT_MEMORY_REPORT_HOOK_WARNING": "1"} if opted_in else {}
        stdout = io.StringIO()
        with (
            patch.dict(os.environ, environment, clear=True),
            patch.object(hooks, "load_config", return_value=config),
            patch.object(hooks, "normalize_event", side_effect=error),
            patch.object(hooks, "_log") as log,
            contextlib.redirect_stdout(stdout),
        ):
            code = hooks.dispatch("SessionStart", {})
        self.assertEqual(code, 0)
        self.assertNotIn("private fixture", stdout.getvalue())
        return stdout.getvalue(), log.call_args.args

    def test_unexpected_exception_reports_fixed_marker_only_when_enabled(self):
        error = RuntimeError("private fixture")
        for opted_in in (False, True):
            output, log_args = self.invoke(opted_in=opted_in, error=error)
            self.assertEqual(log_args[2], "error")
            self.assertEqual(log_args[-1], "RuntimeError")
            if opted_in:
                self.assertEqual(json.loads(output), {
                    "hookSpecificOutput": {"warning": "Agent Memory context is unavailable."},
                })
            else:
                self.assertEqual(output, "")

    def test_expected_ignores_are_silent_even_when_enabled(self):
        for error in (hooks.CaptureError("private fixture"), hooks.IdentityError("private fixture")):
            output, log_args = self.invoke(opted_in=True, error=error)
            self.assertEqual(output, "")
            self.assertEqual(log_args[2], "ignored")

    def test_disabled_and_opted_out_are_silent(self):
        for enabled, payload in ((False, {}), (True, {"no_memory": True})):
            stdout = io.StringIO()
            with (
                patch.dict(os.environ, {"AGENT_MEMORY_REPORT_HOOK_WARNING": "1"}, clear=True),
                patch.object(hooks, "load_config", return_value=SimpleNamespace(exists=True, is_enabled=enabled)),
                patch.object(hooks, "normalize_event", return_value=SimpleNamespace()),
                patch.object(hooks, "Store") as store,
                contextlib.redirect_stdout(stdout),
            ):
                self.assertEqual(hooks.dispatch("SessionStart", payload), 0)
            self.assertEqual(stdout.getvalue(), "")
            store.assert_not_called()


if __name__ == "__main__":
    unittest.main()
