"""Tests for the isolated Codex CLI auth provider and helper schema conversion."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_memory.config import Config  # noqa: E402
from agent_memory.provider import (  # noqa: E402
    CodexProvider,
    ProviderError,
    _resolve_codex_python,
    codex_runtime_status,
)
from agent_memory.schemas import schema_for_request  # noqa: E402


def _write_script(tmp: Path, response: str, *, exit_code: int = 0, leak_check: bool = False,
                  infinite: bool = False) -> Path:
    tmp.mkdir(parents=True, exist_ok=True)
    script = tmp / "fake-python"
    lines = [
        "#!/bin/sh",
        "while IFS= read -r line; do :; done",
    ]
    if leak_check:
        lines.append('case "${AGENT_MEMORY_API_KEY:-}" in ?*) printf leaked > "$HOME/leak";; esac')
    if infinite:
        lines.append("while :; do :; done")
    else:
        lines.append(f"printf '%s' '{response}'")
        lines.append(f"exit {exit_code}")
    script.write_text("\n".join(lines) + "\n", encoding="utf-8")
    script.chmod(0o755)
    return script


MESSAGES = [{"role": "user", "content": "hi"}]
SCHEMA = {
    "name": "test",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["ok"],
        "properties": {"ok": {"type": "boolean"}},
    },
}


class CodexProviderTests(unittest.TestCase):
    def test_missing_python_is_codex_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "auth.json").write_text("{}", encoding="utf-8")
            helper = root / "helper.py"
            helper.write_text("# dummy\n", encoding="utf-8")
            provider = CodexProvider(
                "codex-test-model",
                5,
                python=root / "does-not-exist-python",
                helper=helper,
                codex_home=root,
            )
            with self.assertRaises(ProviderError) as caught:
                provider.complete(MESSAGES, SCHEMA, idempotency_key="k", max_tokens=128)
            self.assertEqual(caught.exception.kind, "codex_unavailable")
            self.assertFalse(caught.exception.retryable)

    @unittest.skipIf(os.name == "nt", "POSIX shell fake python")
    def test_success_response_and_environment_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "codex-home"
            home.mkdir()
            (home / "auth.json").write_text("{}", encoding="utf-8")
            helper = root / "helper.py"
            helper.write_text("# dummy\n", encoding="utf-8")
            response = json.dumps(
                {
                    "model": "codex-test-model",
                    "text": '{"ok": true}',
                    "id": "req-1",
                    "usage": {"prompt_tokens": 3, "completion_tokens": 4},
                }
            )
            script = _write_script(root, response, leak_check=True)
            provider = CodexProvider(
                "codex-test-model",
                5,
                python=script,
                helper=helper,
                codex_home=home,
            )
            with mock.patch.dict(
                os.environ,
                {"HOME": str(root), "AGENT_MEMORY_API_KEY": "secret-value", "CODEX_HOME": str(home)},
                clear=False,
            ):
                completion = provider.complete(MESSAGES, SCHEMA, idempotency_key="k", max_tokens=128)
            self.assertEqual(completion.text, '{"ok": true}')
            self.assertEqual(completion.model, "codex-test-model")
            self.assertEqual(completion.request_id, "req-1")
            self.assertEqual(completion.usage, {"prompt_tokens": 3, "completion_tokens": 4})
            self.assertFalse((root / "leak").exists())

    @unittest.skipIf(os.name == "nt", "POSIX shell fake python")
    def test_json_error_kinds_are_mapped(self):
        expected_retryable = {
            "timeout": True,
            "server": True,
            "network": True,
            "rate_limit": True,
            "auth": False,
            "forbidden": False,
            "quota": False,
            "model_unavailable": False,
            "model_mismatch": False,
            "invalid_request": False,
            "empty_completion": False,
            "invalid_response": False,
            "truncated": False,
            "codex_unavailable": False,
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "auth.json").write_text("{}", encoding="utf-8")
            helper = root / "helper.py"
            helper.write_text("# dummy\n", encoding="utf-8")
            for index, (kind, retryable) in enumerate(expected_retryable.items()):
                with self.subTest(kind=kind):
                    script = _write_script(root / f"case-{index}", json.dumps({"error": kind}))
                    provider = CodexProvider(
                        "codex-test-model",
                        5,
                        python=script,
                        helper=helper,
                        codex_home=root,
                    )
                    with self.assertRaises(ProviderError) as caught:
                        provider.complete(MESSAGES, SCHEMA, idempotency_key="k", max_tokens=128)
                    self.assertEqual(caught.exception.kind, kind)
                    self.assertEqual(caught.exception.retryable, retryable)

    @unittest.skipIf(os.name == "nt", "POSIX shell fake python")
    def test_unknown_error_kind_becomes_codex_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "auth.json").write_text("{}", encoding="utf-8")
            helper = root / "helper.py"
            helper.write_text("# dummy\n", encoding="utf-8")
            script = _write_script(root, json.dumps({"error": "mystery"}))
            provider = CodexProvider(
                "codex-test-model", 5, python=script, helper=helper, codex_home=root
            )
            with self.assertRaises(ProviderError) as caught:
                provider.complete(MESSAGES, SCHEMA, idempotency_key="k", max_tokens=128)
            self.assertEqual(caught.exception.kind, "codex_unavailable")

    @unittest.skipIf(os.name == "nt", "POSIX shell fake python")
    def test_wrong_model_empty_text_invalid_json_and_exit_failure(self):
        cases = [
            (
                json.dumps(
                    {"model": "other", "text": '{"ok": true}', "id": "r", "usage": {}}
                ),
                0,
                "model_mismatch",
            ),
            (
                json.dumps(
                    {"model": "codex-test-model", "text": "   ", "id": "r", "usage": {}}
                ),
                0,
                "empty_completion",
            ),
            ("not-json", 0, "invalid_response"),
            ("", 3, "codex_unavailable"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "auth.json").write_text("{}", encoding="utf-8")
            helper = root / "helper.py"
            helper.write_text("# dummy\n", encoding="utf-8")
            for index, (response, code, expected) in enumerate(cases):
                with self.subTest(expected=expected):
                    script = _write_script(root / f"case-{index}", response, exit_code=code)
                    provider = CodexProvider(
                        "codex-test-model", 5, python=script, helper=helper, codex_home=root
                    )
                    with self.assertRaises(ProviderError) as caught:
                        provider.complete(MESSAGES, SCHEMA, idempotency_key="k", max_tokens=128)
                    self.assertEqual(caught.exception.kind, expected)

    @unittest.skipIf(os.name == "nt", "POSIX shell fake python")
    def test_subprocess_timeout_maps_to_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "auth.json").write_text("{}", encoding="utf-8")
            helper = root / "helper.py"
            helper.write_text("# dummy\n", encoding="utf-8")
            script = _write_script(root, "", infinite=True)
            provider = CodexProvider(
                "codex-test-model", 5, python=script, helper=helper, codex_home=root
            )
            with self.assertRaises(ProviderError) as caught:
                provider.complete(MESSAGES, SCHEMA, idempotency_key="k", max_tokens=128, timeout=0.2)
            self.assertEqual(caught.exception.kind, "timeout")
            self.assertTrue(caught.exception.retryable)


class CodexRuntimeTests(unittest.TestCase):
    def test_python_resolution_priority(self):
        with mock.patch.dict(os.environ, {"AGENT_MEMORY_CODEX_PYTHON": "/env/python"}, clear=False):
            self.assertEqual(
                _resolve_codex_python("/explicit/python", "/config/python"),
                (Path("/explicit/python"), "parameter"),
            )
            self.assertEqual(
                _resolve_codex_python(None, "/config/python"),
                (Path("/env/python"), "env"),
            )
        with mock.patch.dict(os.environ, {"AGENT_MEMORY_CODEX_PYTHON": ""}, clear=False):
            self.assertEqual(
                _resolve_codex_python(None, "/config/python"),
                (Path("/config/python"), "config"),
            )

    def test_runtime_status_reports_paths_without_secret_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "codex-home"
            home.mkdir()
            (home / "auth.json").write_text('{"token": "do-not-print-this"}', encoding="utf-8")
            python = root / "python"
            python.write_text("# dummy\n", encoding="utf-8")
            config = Config(
                path=root / "config.toml",
                exists=False,
                codex_python=str(python),
                codex_home=str(home),
            )
            with mock.patch.dict(os.environ, {"AGENT_MEMORY_CODEX_PYTHON": ""}, clear=False):
                status = codex_runtime_status(config)
            self.assertEqual(status["python"], str(python))
            self.assertEqual(status["python_source"], "config")
            self.assertTrue(status["python_exists"])
            self.assertTrue(status["helper_exists"])
            self.assertTrue(status["auth_exists"])
            self.assertTrue(status["available"])
            serialized = json.dumps(status)
            self.assertNotIn("do-not-print-this", serialized)


class StrictFormatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helper_path = ROOT / "bin" / "codex_completion.py"
        spec = importlib.util.spec_from_file_location("codex_completion_under_test", helper_path)
        assert spec is not None and spec.loader is not None
        cls.helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.helper)

    def test_learn_candidates_schema_strict_conversion(self):
        schema = schema_for_request()
        formatted = self.helper.strict_format(schema)
        self.assertEqual(formatted["type"], "json_schema")
        self.assertEqual(formatted["name"], "agent_memory_candidates")
        self.assertTrue(formatted["strict"])
        items = formatted["schema"]["properties"]["candidates"]["items"]
        self.assertEqual(set(items["required"]), set(items["properties"].keys()))
        self.assertIn("branch", items["required"])
        self.assertIn("path_glob", items["required"])
        self.assertEqual(items["properties"]["kind"]["type"], "string")
        self.assertEqual(items["properties"]["proposed_scope"]["type"], "string")
        self.assertEqual(items["properties"]["branch"]["type"], ["string", "null"])
        self.assertEqual(items["properties"]["path_glob"]["type"], ["string", "null"])
        # The source schema must not be mutated.
        self.assertNotIn("type", schema["schema"]["properties"]["candidates"]["items"]["properties"]["kind"])

    def test_probe_schema_still_converts(self):
        probe = {
            "name": "agent_memory_probe",
            "strict": True,
            "schema": {
                "type": "object",
                "additionalProperties": False,
                "required": ["ok", "echo"],
                "properties": {
                    "ok": {"type": "boolean"},
                    "echo": {"type": "string", "maxLength": 40},
                },
            },
        }
        formatted = self.helper.strict_format(probe)
        inner = formatted["schema"]
        self.assertEqual(inner["required"], ["ok", "echo"])
        self.assertEqual(inner["properties"]["ok"]["type"], "boolean")
        self.assertEqual(inner["properties"]["echo"]["type"], "string")


if __name__ == "__main__":
    unittest.main()
