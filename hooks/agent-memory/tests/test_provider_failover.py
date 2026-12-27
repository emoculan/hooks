"""Tests for quota classification, model failover and Codex configuration."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_memory.config import (  # noqa: E402
    Config,
    ConfigError,
    Limits,
    load_config,
    render_config,
    write_config,
)
from agent_memory.provider import (  # noqa: E402
    Completion,
    ProviderError,
    _http_error,
)
from agent_memory.store import Store  # noqa: E402
from agent_memory.worker import Worker  # noqa: E402

PROJECT_ID = "12345678-1234-4123-8123-123456789abc"


def _http(status: int, body: dict | str, headers: dict | None = None) -> ProviderError:
    raw = body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8")
    return _http_error(status, raw, headers or {})


class HttpErrorClassificationTests(unittest.TestCase):
    def test_402_insufficient_credits_is_quota(self):
        error = _http(402, {"error": {"code": "insufficient_credits", "message": "no credits"}})
        self.assertEqual(error.kind, "quota")
        self.assertFalse(error.retryable)
        self.assertEqual(error.status, 402)

    def test_402_without_code_is_quota(self):
        error = _http(402, {"error": {"message": "payment required"}})
        self.assertEqual(error.kind, "quota")
        self.assertFalse(error.retryable)

    def test_429_insufficient_quota_is_quota(self):
        error = _http(429, {"error": {"code": "insufficient_quota", "message": "quota"}})
        self.assertEqual(error.kind, "quota")
        self.assertFalse(error.retryable)

    def test_quota_codes_and_error_type_are_classified(self):
        cases = [
            {"error": {"code": "billing_hard_limit_reached"}},
            {"error": {"code": "quota_exceeded"}},
            {"error": {"code": "key_daily_cap"}},
            {"error": {"type": "insufficient_quota", "message": "limit"}},
            {"error": {"message": "Insufficient credits on this account"}},
            {"error": {"message": "insufficient quota"}},
        ]
        for body in cases:
            with self.subTest(body=body):
                error = _http(429, body)
                self.assertEqual(error.kind, "quota")
                self.assertFalse(error.retryable)

    def test_403_content_policy_is_forbidden(self):
        cases = [
            _http(403, {"error": {"message": "forbidden"}}),
            _http(403, {"error": {"code": "content_policy_violation"}}),
            _http(403, {"error": {"code": "forbidden", "message": "Insufficient credits"}}),
            _http(400, {"error": {"code": "content_filter"}}),
            _http(400, {"error": {"code": "refusal"}}),
        ]
        for error in cases:
            with self.subTest(error=error.message):
                self.assertEqual(error.kind, "forbidden")
                self.assertFalse(error.retryable)

    def test_403_quota_code_or_message_is_quota(self):
        cases = [
            _http(403, {"error": {"code": "insufficient_credits", "message": "no credits"}}),
            _http(403, {"error": {"message": "Insufficient credits"}}),
            _http(403, "Forbidden: insufficient quota"),
        ]
        for error in cases:
            with self.subTest(error=error.message):
                self.assertEqual(error.kind, "quota")
                self.assertFalse(error.retryable)

    def test_429_rate_limit_stays_rate_limit(self):
        error = _http(429, {"error": {"code": "rate_limit_exceeded", "message": "slow down"}})
        self.assertEqual(error.kind, "rate_limit")
        self.assertTrue(error.retryable)

    def test_other_error_kinds_preserved(self):
        self.assertEqual(_http(401, {"error": {"code": "invalid_api_key"}}).kind, "auth")
        self.assertEqual(_http(400, {"error": {"code": "invalid_request"}}).kind, "invalid_request")
        self.assertEqual(_http(400, {"error": {"code": "model_not_found"}}).kind, "model_unavailable")
        self.assertEqual(_http(500, {"error": {"message": "boom"}}).kind, "server")


class FakeProvider:
    def __init__(self, model: str, calls: list[str], *, error: ProviderError | None = None, text: str = '{"candidates": []}'):
        self.model = model
        self.calls = calls
        self.error = error
        self.text = text

    def complete(self, messages, schema, *, idempotency_key, max_tokens=2048, response_format="json_schema", timeout=None):
        self.calls.append(self.model)
        if self.error is not None:
            raise self.error
        return Completion(
            text=self.text,
            model=self.model,
            finish_reason="stop",
            request_id="req-test",
            usage={"prompt_tokens": 1, "completion_tokens": 1},
            requested_model=self.model,
            format_used=response_format,
        )


def _make_worker(tmp: Path, *, model_name="primary-model", fallback_models=(), codex_fallback_models=(),
                 provider_factory=None, fallback_factory=None):
    config_path = tmp / "config.toml"
    config = Config(
        path=config_path,
        exists=True,
        mode="active",
        learn=True,
        use=True,
        data_dir=tmp,
        model_name=model_name,
        model_base_url="http://127.0.0.1:9/v1",
        fallback_models=tuple(fallback_models),
        codex_fallback_models=tuple(codex_fallback_models),
        api_key_env="TEST_AGENT_MEMORY_KEY",
        allow_projects=(PROJECT_ID,),
        limits=Limits(daily_calls=50),
    )
    write_config(config)
    loaded = load_config(config_path)
    store = Store(loaded.db_path)
    store.init()
    worker = Worker(
        store,
        loaded,
        provider_factory=provider_factory,
        fallback_factory=fallback_factory,
    )
    return worker, store


def _job() -> dict:
    payload = {
        "schema_version": 1,
        "job_kind": "learn",
        "project": {"id": PROJECT_ID, "canonical_key": "path:/tmp/demo", "display_name": "demo"},
        "session_id": "session-1",
        "turn_id": "turn-1",
        "source_order": "2026-01-01T00:00:00Z",
        "evidence": [],
        "redactions": 0,
        "global_epoch": 0,
    }
    return {
        "id": "job-1",
        "idempotency_key": "idem-1",
        "payload_json": json.dumps(payload),
        "scope_epoch": 0,
        "attempts": 0,
        "max_attempts": 3,
        "lease_owner": "test-worker",
    }


SCHEMA = {
    "name": "test",
    "strict": True,
    "schema": {"type": "object", "properties": {}, "required": []},
}


class WorkerFailoverTests(unittest.TestCase):
    def test_primary_quota_fails_over_to_fallback_model(self):
        calls: list[str] = []
        errors = {
            "primary-model": ProviderError("quota", "HTTP 402", status=402, code="insufficient_credits"),
        }

        def factory(_config, model):
            return FakeProvider(model, calls, error=errors.get(model))

        with tempfile.TemporaryDirectory() as tmp:
            worker, store = _make_worker(
                Path(tmp),
                fallback_models=("backup-model",),
                provider_factory=factory,
            )
            completion = worker._call_with_fallback(
                [{"role": "user", "content": "hi"}], SCHEMA, "key-1", _job()
            )
            self.assertEqual(calls, ["primary-model", "backup-model"])
            self.assertEqual(completion.requested_model, "backup-model")
            audits = store.last_audit(10)
            events = {(row["event"], row["model"]) for row in audits}
            self.assertIn(("provider_error", "primary-model"), events)
            self.assertIn(("provider_response", "backup-model"), events)

    def test_quota_chain_continues_to_codex_route(self):
        calls: list[str] = []
        errors = {
            "primary-model": ProviderError("quota", "HTTP 402", status=402, code="insufficient_credits"),
            "backup-model": ProviderError("quota", "HTTP 429", status=429, code="insufficient_quota"),
        }

        def factory(_config, model):
            return FakeProvider(model, calls, error=errors.get(model))

        def fallback_factory(model):
            return FakeProvider(model, calls)

        with tempfile.TemporaryDirectory() as tmp:
            worker, _store = _make_worker(
                Path(tmp),
                fallback_models=("backup-model",),
                codex_fallback_models=("codex-model",),
                provider_factory=factory,
                fallback_factory=fallback_factory,
            )
            completion = worker._call_with_fallback(
                [{"role": "user", "content": "hi"}], SCHEMA, "key-2", _job()
            )
            self.assertEqual(calls, ["primary-model", "backup-model", "codex-model"])
            self.assertEqual(completion.requested_model, "openai-codex/codex-model")

    def test_quota_message_without_code_fails_over(self):
        calls: list[str] = []

        def factory(_config, model):
            if model == "primary-model":
                return FakeProvider(
                    model,
                    calls,
                    error=ProviderError("http", "HTTP 402: insufficient credits", status=402),
                )
            return FakeProvider(model, calls)

        with tempfile.TemporaryDirectory() as tmp:
            worker, _store = _make_worker(
                Path(tmp),
                fallback_models=("backup-model",),
                provider_factory=factory,
            )
            completion = worker._call_with_fallback(
                [{"role": "user", "content": "hi"}], SCHEMA, "key-3", _job()
            )
            self.assertEqual(calls, ["primary-model", "backup-model"])
            self.assertEqual(completion.requested_model, "backup-model")

    def test_403_quota_fails_over(self):
        calls: list[str] = []

        def factory(_config, model):
            if model == "primary-model":
                return FakeProvider(
                    model,
                    calls,
                    error=ProviderError(
                        "quota", "HTTP 403: insufficient credits", status=403, code="insufficient_credits"
                    ),
                )
            return FakeProvider(model, calls)

        with tempfile.TemporaryDirectory() as tmp:
            worker, _store = _make_worker(
                Path(tmp),
                fallback_models=("backup-model",),
                provider_factory=factory,
            )
            completion = worker._call_with_fallback(
                [{"role": "user", "content": "hi"}], SCHEMA, "key-3b", _job()
            )
            self.assertEqual(calls, ["primary-model", "backup-model"])
            self.assertEqual(completion.requested_model, "backup-model")

    def test_explicit_forbidden_code_stops_chain(self):
        calls: list[str] = []

        def factory(_config, model):
            return FakeProvider(
                model,
                calls,
                error=ProviderError("http", "HTTP 403: forbidden", status=403, code="forbidden"),
            )

        with tempfile.TemporaryDirectory() as tmp:
            worker, _store = _make_worker(
                Path(tmp),
                fallback_models=("backup-model",),
                provider_factory=factory,
            )
            with self.assertRaises(ProviderError):
                worker._call_with_fallback(
                    [{"role": "user", "content": "hi"}], SCHEMA, "key-3c", _job()
                )
            self.assertEqual(calls, ["primary-model"])

    def test_forbidden_does_not_fail_over(self):
        calls: list[str] = []

        def factory(_config, model):
            return FakeProvider(
                model,
                calls,
                error=ProviderError("forbidden", "HTTP 403", status=403, code="content_policy_violation"),
            )

        def fallback_factory(model):
            return FakeProvider(model, calls)

        with tempfile.TemporaryDirectory() as tmp:
            worker, _store = _make_worker(
                Path(tmp),
                fallback_models=("backup-model",),
                codex_fallback_models=("codex-model",),
                provider_factory=factory,
                fallback_factory=fallback_factory,
            )
            with self.assertRaises(ProviderError) as caught:
                worker._call_with_fallback([{"role": "user", "content": "hi"}], SCHEMA, "key-4", _job())
            self.assertEqual(caught.exception.kind, "forbidden")
            self.assertEqual(calls, ["primary-model"])

    def test_content_policy_code_with_http_kind_does_not_fail_over(self):
        calls: list[str] = []

        def factory(_config, model):
            return FakeProvider(
                model,
                calls,
                error=ProviderError("http", "HTTP 400", status=400, code="content_policy_violation"),
            )

        with tempfile.TemporaryDirectory() as tmp:
            worker, _store = _make_worker(
                Path(tmp),
                fallback_models=("backup-model",),
                provider_factory=factory,
            )
            with self.assertRaises(ProviderError) as caught:
                worker._call_with_fallback([{"role": "user", "content": "hi"}], SCHEMA, "key-5", _job())
            self.assertEqual(caught.exception.kind, "http")
            self.assertEqual(calls, ["primary-model"])

    def test_codex_model_mismatch_stops_chain(self):
        calls: list[str] = []

        def factory(_config, model):
            return FakeProvider(
                model,
                calls,
                error=ProviderError("quota", "HTTP 402", status=402, code="insufficient_credits"),
            )

        def fallback_factory(model):
            provider = FakeProvider(model, calls)
            provider.model = "wrong-codex-model"
            return provider

        with tempfile.TemporaryDirectory() as tmp:
            worker, _store = _make_worker(
                Path(tmp),
                codex_fallback_models=("codex-model",),
                provider_factory=factory,
                fallback_factory=fallback_factory,
            )
            with self.assertRaises(ProviderError) as caught:
                worker._call_with_fallback([{"role": "user", "content": "hi"}], SCHEMA, "key-6", _job())
            self.assertEqual(caught.exception.kind, "model_mismatch")
            self.assertEqual(calls[0], "primary-model")
            self.assertEqual(len(calls), 2)

    def test_codex_unavailable_does_not_fail_over(self):
        calls: list[str] = []

        def factory(_config, model):
            return FakeProvider(
                model,
                calls,
                error=ProviderError("quota", "HTTP 402", status=402, code="insufficient_credits"),
            )

        def fallback_factory(model):
            if model == "codex-model-1":
                return FakeProvider(model, calls, error=ProviderError("codex_unavailable", "missing"))
            return FakeProvider(model, calls)

        with tempfile.TemporaryDirectory() as tmp:
            worker, _store = _make_worker(
                Path(tmp),
                codex_fallback_models=("codex-model-1", "codex-model-2"),
                provider_factory=factory,
                fallback_factory=fallback_factory,
            )
            with self.assertRaises(ProviderError) as caught:
                worker._call_with_fallback([{"role": "user", "content": "hi"}], SCHEMA, "key-7", _job())
            self.assertEqual(caught.exception.kind, "codex_unavailable")
            self.assertEqual(calls, ["primary-model", "codex-model-1"])

    def test_repair_with_unknown_requested_route_does_not_send_other_provider_output(self):
        calls: list[str] = []
        seen_messages: dict[str, list] = {}

        class RecordingProvider(FakeProvider):
            def complete(self, messages, schema, **kwargs):
                seen_messages[self.model] = messages
                return super().complete(messages, schema, **kwargs)

        def factory(_config, model):
            return RecordingProvider(model, calls)

        with tempfile.TemporaryDirectory() as tmp:
            worker, _store = _make_worker(Path(tmp), provider_factory=factory)
            repair = Completion(
                text="bad",
                model="removed-model",
                finish_reason="stop",
                request_id="req",
                requested_model="removed-model",
            )
            repair_messages = [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "bad"},
                {"role": "user", "content": "fix it"},
            ]
            original_messages = [{"role": "user", "content": "hi"}]
            completion = worker._call_with_fallback(
                original_messages,
                SCHEMA,
                "key-9",
                _job(),
                repair=repair,
                repair_messages=repair_messages,
            )
            self.assertEqual(calls, ["primary-model"])
            self.assertEqual(seen_messages["primary-model"], original_messages)
            self.assertEqual(completion.requested_model, "primary-model")

    def test_repair_starts_at_requested_route_and_next_route_gets_original_messages(self):
        calls: list[str] = []
        seen_messages: dict[str, list] = {}

        class RecordingProvider(FakeProvider):
            def complete(self, messages, schema, **kwargs):
                seen_messages[self.model] = messages
                return super().complete(messages, schema, **kwargs)

        def factory(_config, model):
            return RecordingProvider(
                model,
                calls,
                error=ProviderError("quota", "HTTP 402", status=402, code="insufficient_credits"),
            )

        def fallback_factory(model):
            return RecordingProvider(model, calls)

        with tempfile.TemporaryDirectory() as tmp:
            worker, _store = _make_worker(
                Path(tmp),
                fallback_models=("backup-model",),
                codex_fallback_models=("codex-model",),
                provider_factory=factory,
                fallback_factory=fallback_factory,
            )
            repair = Completion(
                text="bad",
                model="backup-model",
                finish_reason="stop",
                request_id="req",
                requested_model="backup-model",
            )
            repair_messages = [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "bad"},
                {"role": "user", "content": "fix it"},
            ]
            original_messages = [{"role": "user", "content": "hi"}]
            completion = worker._call_with_fallback(
                original_messages,
                SCHEMA,
                "key-8",
                _job(),
                repair=repair,
                repair_messages=repair_messages,
            )
            self.assertEqual(calls, ["backup-model", "codex-model"])
            self.assertEqual(seen_messages["backup-model"], repair_messages)
            self.assertEqual(seen_messages["codex-model"], original_messages)
            self.assertEqual(completion.requested_model, "openai-codex/codex-model")


class ConfigCodexFieldsTests(unittest.TestCase):
    def test_old_config_without_new_fields_loads_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                'version = 1\nmode = "observe"\n[model]\nname = "m"\nbase_url = "http://localhost/v1"\n',
                encoding="utf-8",
            )
            config = load_config(path)
            self.assertEqual(config.codex_fallback_models, ())
            self.assertEqual(config.codex_python, "")
            self.assertEqual(config.codex_home, "")

    def test_new_fields_load_and_render_with_comments(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            config = Config(
                path=path,
                exists=True,
                mode="observe",
                model_name="primary",
                model_base_url="http://localhost/v1",
                fallback_models=("backup",),
                codex_fallback_models=("codex-a", "codex-b"),
                codex_python="/opt/hindsight/bin/python",
                codex_home="/tmp/codex-home",
            )
            write_config(config)
            loaded = load_config(path)
            self.assertEqual(loaded.fallback_models, ("backup",))
            self.assertEqual(loaded.codex_fallback_models, ("codex-a", "codex-b"))
            self.assertEqual(loaded.codex_python, "/opt/hindsight/bin/python")
            self.assertEqual(loaded.codex_home, "/tmp/codex-home")
            rendered = render_config(loaded)
            self.assertIn("codex_fallback_models = [\"codex-a\", \"codex-b\"]", rendered)
            self.assertIn('codex_python = "/opt/hindsight/bin/python"', rendered)
            self.assertIn('codex_home = "/tmp/codex-home"', rendered)
            self.assertIn("# İsteğe bağlı Codex CLI auth yedekleri", rendered)

    def test_invalid_codex_fallback_models_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                'version = 1\nmode = "observe"\n[model]\ncodex_fallback_models = [""]\n',
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_config(path)


if __name__ == "__main__":
    unittest.main()
