import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ENTRY = Path(os.environ.get("HINDSIGHT_HOOK_TEST_ENTRY", Path(__file__).resolve().parents[1] / "codex-hook.mjs"))
NODE = shutil.which("node")


class HookWarningTests(unittest.TestCase):
    def test_cli_warns_only_on_unexpected_failure_with_explicit_opt_in(self):
        with tempfile.TemporaryDirectory(prefix="hindsight-hook-warning-") as temporary:
            root = Path(temporary)
            approved = root / "approved"
            outside = root / "outside"
            approved.mkdir()
            outside.mkdir()
            fault = root / "fault.mjs"
            fault.write_text('''import fs from "node:fs";
import { syncBuiltinESMExports } from "node:module";
const old = fs.readFileSync;
fs.readFileSync = (file, ...args) => {
  if (file === 0) throw new Error("private fixture");
  return old(file, ...args);
};
syncBuiltinESMExports();
''', encoding="utf-8")
            event = {"hook_event_name": "SessionStart", "cwd": str(approved)}

            def run(payload, opted_in, failing=False):
                env = {
                    "HOME": str(root),
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "HINDSIGHT_APPROVED_DIRS": str(approved),
                }
                if opted_in:
                    env["HINDSIGHT_REPORT_HOOK_WARNING"] = "1"
                command = [NODE]
                if failing:
                    command += ["--import", str(fault)]
                command += [str(ENTRY)]
                result = subprocess.run(command, input=payload if isinstance(payload, str) else json.dumps(payload),
                                        text=True, capture_output=True, cwd=root, env=env, timeout=5, check=False)
                self.assertEqual(result.returncode, 0)
                self.assertNotIn("private fixture", result.stdout + result.stderr)
                return result.stdout.strip()

            context = json.loads(run(event, True))["hookSpecificOutput"]["additionalContext"]
            self.assertIn("hindsight_recall", context)
            self.assertEqual(run(event, False, True), "")
            self.assertEqual(json.loads(run(event, True, True)), {
                "hookSpecificOutput": {"warning": "Hindsight context is unavailable."},
            })
            for skipped in (
                "{", None, [],
                {**event, "hook_event_name": "Stop"},
                {**event, "no_memory": True},
                {**event, "cwd": str(outside)},
            ):
                self.assertEqual(run(skipped, True), "")


if __name__ == "__main__":
    unittest.main()
