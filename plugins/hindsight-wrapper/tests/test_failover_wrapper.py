"""Tests for the local Hindsight failover filter example."""

from __future__ import annotations

import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock


MODULE_PATH = Path(__file__).resolve().parents[1] / "memory_api_failover.example.py"


class FakeContentPolicyError(RuntimeError):
    pass


def load_wrapper():
    engine = types.ModuleType("hindsight_api.engine")
    multi_llm = types.ModuleType("hindsight_api.engine.multi_llm")
    multi_llm._should_failover = lambda error: True
    llm_interface = types.ModuleType("hindsight_api.engine.llm_interface")
    llm_interface.ProviderContentPolicyError = FakeContentPolicyError
    main_module = types.ModuleType("hindsight_api.main")
    main_module.main = lambda: 0
    package = types.ModuleType("hindsight_api")
    package.engine = engine
    package.main = main_module
    modules = {
        "hindsight_api": package,
        "hindsight_api.engine": engine,
        "hindsight_api.engine.multi_llm": multi_llm,
        "hindsight_api.engine.llm_interface": llm_interface,
        "hindsight_api.main": main_module,
    }
    spec = importlib.util.spec_from_file_location("memory_api_failover_example", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    with mock.patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module, multi_llm


class UpstreamHTTPError(Exception):
    """Mirror hindsight_api.engine.aiohttp_session.UpstreamHTTPError: no retryable."""

    def __init__(self, status_code, body, headers=None, url="https://example.invalid"):
        super().__init__(f"HTTP {status_code} from {url}: {body[:500]}")
        self.status_code = status_code
        self.body = body
        self.headers = headers or {}
        self.url = url


class ProviderResponseError(RuntimeError):
    """Mirror hindsight_api.engine.providers.openai_compatible_llm.ProviderResponseError."""

    def __init__(self, message, *, retryable=True, served_by=None):
        super().__init__(message)
        self.retryable = retryable
        self.served_by = served_by


class CodeOnlyError(RuntimeError):
    def __init__(self, code, message=None, *, retryable=None):
        super().__init__(message or code)
        self.code = code
        if retryable is not None:
            self.retryable = retryable


class FailoverFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wrapper, cls.multi_llm = load_wrapper()

    def test_inner_multi_llm_override_is_installed(self):
        self.assertIs(self.multi_llm._should_failover, self.wrapper.may_fail_over)

    def test_402_insufficient_credits_fails_over_by_default(self):
        error = UpstreamHTTPError(402, '{"error":{"code":"insufficient_credits","message":"no credits"}}')
        self.assertTrue(self.wrapper.should_failover(error))

    def test_402_without_code_still_fails_over(self):
        error = UpstreamHTTPError(402, "payment required")
        self.assertTrue(self.wrapper.should_failover(error, quota_codes=frozenset()))

    def test_402_payment_required_with_retryable_false_fails_over(self):
        error = ProviderResponseError("payment required", retryable=False)
        error.status_code = 402
        self.assertTrue(self.wrapper.should_failover(error, quota_codes=frozenset()))

    def test_402_numeric_body_code_fails_over(self):
        error = ProviderResponseError("provider error payload", retryable=False)
        error.body = '{"error":{"code":402,"message":"payment required"}}'
        self.assertTrue(self.wrapper.should_failover(error, quota_codes=frozenset()))

    def test_quota_code_on_nested_cause_fails_over(self):
        outer = RuntimeError("wrapper")
        inner = UpstreamHTTPError(429, '{"error":{"code":"insufficient_quota"}}')
        outer.__cause__ = inner
        self.assertTrue(self.wrapper.should_failover(outer, quota_codes=frozenset({"insufficient_quota"})))

    def test_quota_code_beats_outer_retryable_false(self):
        outer = ProviderResponseError("wrapped quota failure", retryable=False)
        inner = UpstreamHTTPError(429, '{"error":{"code":"billing_hard_limit_reached"}}')
        outer.__cause__ = inner
        self.assertTrue(self.wrapper.should_failover(outer))

    def test_content_policy_and_permission_do_not_fail_over(self):
        cases = [
            UpstreamHTTPError(400, '{"error":{"code":"content_policy_violation"}}'),
            UpstreamHTTPError(400, '{"error":{"code":"content_filter"}}'),
            UpstreamHTTPError(400, '{"error":{"code":"policy_violation"}}'),
            UpstreamHTTPError(400, '{"error":{"code":"refusal"}}'),
            ProviderResponseError("Provider refused (refusal=true)", retryable=True),
            FakeContentPolicyError("refused"),
            PermissionError("denied"),
        ]
        for error in cases:
            self.assertFalse(
                self.wrapper.should_failover(error, quota_codes=frozenset()),
                msg=repr(error),
            )

    def test_forbidden_does_not_fail_over(self):
        cases = [
            UpstreamHTTPError(403, '{"error":{"code":"forbidden"}}'),
            UpstreamHTTPError(403, "Forbidden"),
            UpstreamHTTPError(403, '{"error":{"code":"permission_denied"}}'),
            CodeOnlyError("forbidden", "Forbidden"),
        ]
        for error in cases:
            self.assertFalse(
                self.wrapper.should_failover(error, quota_codes=frozenset()),
                msg=repr(error),
            )

    def test_403_with_quota_code_fails_over(self):
        cases = [
            UpstreamHTTPError(403, '{"error":{"code":"insufficient_credits"}}'),
            UpstreamHTTPError(403, "Forbidden: insufficient_quota"),
        ]
        for error in cases:
            self.assertTrue(
                self.wrapper.should_failover(error),
                msg=repr(error),
            )

    def test_native_filter_veto_is_respected(self):
        self.assertFalse(
            self.wrapper.should_failover(RuntimeError("temporary"), native_failover=lambda error: False)
        )

    def test_invalid_request_and_other_4xx_do_not_fail_over(self):
        cases = [
            UpstreamHTTPError(400, '{"error":{"code":"invalid_request"}}'),
            UpstreamHTTPError(409, '{"error":{"code":"conflict"}}'),
            UpstreamHTTPError(422, '{"error":{"code":"unprocessable"}}'),
        ]
        for error in cases:
            self.assertFalse(
                self.wrapper.should_failover(error, quota_codes=frozenset()),
                msg=repr(error),
            )

    def test_missing_model_and_auth_and_rate_limit_fail_over(self):
        cases = [
            UpstreamHTTPError(400, '{"error":{"code":"model_not_found"}}'),
            UpstreamHTTPError(401, '{"error":{"code":"invalid_api_key"}}'),
            UpstreamHTTPError(404, '{"error":{"code":"not_found"}}'),
            UpstreamHTTPError(408, "request timeout"),
            UpstreamHTTPError(429, '{"error":{"code":"rate_limit_exceeded"}}'),
            UpstreamHTTPError(500, "internal server error"),
            UpstreamHTTPError(503, "unavailable"),
        ]
        for error in cases:
            self.assertTrue(
                self.wrapper.should_failover(error, quota_codes=frozenset()),
                msg=repr(error),
            )

    def test_provider_response_error_non_quota_retryable_false_does_not_fail_over(self):
        error = ProviderResponseError("Provider returned an unusable response", retryable=False)
        self.assertFalse(self.wrapper.should_failover(error, quota_codes=frozenset()))

    def test_provider_response_error_quota_payload_fails_over(self):
        error = ProviderResponseError(
            'Provider returned error payload: {"code":"insufficient_credits"}',
            retryable=False,
        )
        self.assertTrue(self.wrapper.should_failover(error))

    def test_human_readable_quota_messages_fail_over(self):
        cases = [
            ProviderResponseError(
                "Provider returned error payload (openrouter/model, scope=retain): Insufficient credits",
                retryable=False,
            ),
            ProviderResponseError(
                "Provider returned error payload (openrouter/model, scope=retain): "
                "You exceeded your current quota, please check your plan",
                retryable=False,
            ),
            UpstreamHTTPError(403, '{"error":{"message":"Insufficient credits"}}'),
            UpstreamHTTPError(403, "Forbidden: insufficient quota"),
        ]
        for error in cases:
            self.assertTrue(self.wrapper.should_failover(error), msg=repr(error))

    def test_explicit_forbidden_code_beats_quota_message(self):
        error = UpstreamHTTPError(
            403,
            '{"error":{"code":"forbidden","message":"Insufficient credits"}}',
        )
        self.assertFalse(self.wrapper.should_failover(error))

    def test_default_quota_codes_are_recognized(self):
        for code in (
            "insufficient_credits",
            "insufficient_quota",
            "billing_hard_limit_reached",
            "quota_exceeded",
            "key_daily_cap",
        ):
            error = UpstreamHTTPError(429, f'{{"error":{{"code":"{code}"}}}}')
            self.assertTrue(self.wrapper.should_failover(error), msg=code)

    def test_extra_quota_codes_can_be_configured_by_env(self):
        error = UpstreamHTTPError(400, '{"error":{"code":"custom_quota"}}')
        self.assertFalse(self.wrapper.should_failover(error, quota_codes=frozenset()))
        with mock.patch.dict(os.environ, {"HINDSIGHT_FAILOVER_QUOTA_CODES": "custom_quota, another_code"}):
            self.assertTrue(self.wrapper.should_failover(error))
            self.assertIn("custom_quota", self.wrapper._quota_codes())
            self.assertIn("another_code", self.wrapper._quota_codes())

    def test_extra_quota_code_on_error_attribute_fails_over(self):
        error = CodeOnlyError("my_quota_code", retryable=False)
        self.assertFalse(self.wrapper.should_failover(error))
        with mock.patch.dict(os.environ, {"HINDSIGHT_FAILOVER_QUOTA_CODES": "my_quota_code"}):
            self.assertTrue(self.wrapper.should_failover(error))


if __name__ == "__main__":
    unittest.main()
