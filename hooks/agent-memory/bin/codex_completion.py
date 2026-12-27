"""Tek isteklik, araçsız Codex CLI auth tamamlayıcısı.

Bu yardımcı, Hindsight'ın kurulu ``hindsight_api`` Codex istemcisini kullanır ve
mevcut Codex CLI oturumunu (``$CODEX_HOME/auth.json``) değerlendirir. Girdi ve
çıktı özel boru üzerinden JSON olarak geçer; hiçbir istisna gövdesi, anahtar veya
kimlik bilgisi boruya yazılmaz.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import sys
from pathlib import Path

try:
    import aiohttp
    from hindsight_api.engine.aiohttp_session import UpstreamHTTPError
    from hindsight_api.engine.llm_interface import (
        ProviderContentPolicyError,
        ProviderRateLimitResetError,
        ProviderUnavailableError,
    )
    from hindsight_api.engine.providers.codex_llm import CodexLLM, CodexRefreshExpiredError

    _IMPORT_ERROR: str | None = None
except Exception as _import_exc:  # noqa: BLE001 - missing Hindsight maps to codex_unavailable
    _IMPORT_ERROR = type(_import_exc).__name__
    aiohttp = None  # type: ignore[assignment]
    UpstreamHTTPError = None  # type: ignore[assignment]
    ProviderContentPolicyError = None  # type: ignore[assignment]
    ProviderRateLimitResetError = None  # type: ignore[assignment]
    ProviderUnavailableError = None  # type: ignore[assignment]
    CodexLLM = None  # type: ignore[assignment]
    CodexRefreshExpiredError = None  # type: ignore[assignment]

try:
    from hindsight_api.engine.llm_interface import ProviderAuthError
except Exception:  # noqa: BLE001 - older Hindsight versions may not expose it
    class ProviderAuthError(Exception):  # type: ignore[no-redef]
        pass


QUOTA_ERROR_CODES = frozenset(
    {
        "insufficient_credits",
        "insufficient_quota",
        "billing_hard_limit_reached",
        "quota_exceeded",
        "key_daily_cap",
    }
)
QUOTA_MESSAGE_MARKERS = (
    "insufficient_credits",
    "insufficient_quota",
    "insufficient credits",
    "insufficient quota",
    "billing_hard_limit_reached",
    "quota_exceeded",
    "key_daily_cap",
    "credit balance is too low",
    "payment required",
)
FORBIDDEN_ERROR_CODES = frozenset({"content_policy_violation", "content_filter", "refusal"})
BLOCKED = FORBIDDEN_ERROR_CODES | {"policy_violation", "forbidden"}
MISSING_MODEL = frozenset(
    {"model_not_found", "model_unavailable", "model_not_available", "unsupported_model"}
)
INCOMPLETE_TRUNCATED = frozenset({"max_output_tokens", "length"})


def _make_nullable(spec: dict) -> None:
    if not isinstance(spec, dict):
        return
    enum = spec.get("enum")
    if isinstance(enum, list) and None not in enum:
        spec["enum"] = [*enum, None]
    schema_type = spec.get("type")
    if isinstance(schema_type, str):
        if schema_type != "null":
            spec["type"] = [schema_type, "null"]
    elif isinstance(schema_type, list):
        if "null" not in schema_type:
            spec["type"] = [*schema_type, "null"]
    elif isinstance(enum, list) and all(isinstance(item, str) or item is None for item in enum):
        spec["type"] = ["string", "null"]


def _strict_schema(node):
    """Recursively convert a JSON schema to strict Responses output format."""
    if isinstance(node, list):
        return [_strict_schema(item) for item in node]
    if not isinstance(node, dict):
        return copy.deepcopy(node)

    out = {
        key: copy.deepcopy(value)
        for key, value in node.items()
        if key not in {"properties", "items", "anyOf", "oneOf", "allOf", "not"}
    }
    properties = node.get("properties")
    if isinstance(properties, dict):
        required_raw = node.get("required")
        originally_required = (
            {item for item in required_raw if isinstance(item, str)}
            if isinstance(required_raw, list)
            else set()
        )
        transformed_properties = {}
        for name, spec in properties.items():
            transformed = _strict_schema(spec)
            if name not in originally_required:
                _make_nullable(transformed)
            transformed_properties[name] = transformed
        out["properties"] = transformed_properties
        out["required"] = list(properties.keys())
        out.setdefault("additionalProperties", False)
        if "type" not in out:
            out["type"] = "object"
    if "items" in node:
        out["items"] = _strict_schema(node["items"])
    for key in ("anyOf", "oneOf", "allOf"):
        if key in node and isinstance(node[key], list):
            out[key] = [_strict_schema(item) for item in node[key]]
    if "not" in node:
        out["not"] = _strict_schema(node["not"])
    if isinstance(out.get("enum"), list):
        if "type" not in out and all(isinstance(item, str) for item in out["enum"]):
            out["type"] = "string"
    return out


def strict_format(schema: dict) -> dict:
    """Return a Responses ``text.format`` json_schema descriptor."""
    if not isinstance(schema, dict):
        raise ValueError("schema must be an object")
    if isinstance(schema.get("schema"), dict):
        wrapper = {key: copy.deepcopy(value) for key, value in schema.items() if key != "schema"}
        wrapper["schema"] = _strict_schema(schema["schema"])
    else:
        wrapper = {"name": "agent_memory_response", "strict": True, "schema": _strict_schema(schema)}
    wrapper.setdefault("name", "agent_memory_response")
    wrapper["strict"] = True
    return {"type": "json_schema", **wrapper}


if _IMPORT_ERROR is None:
    class MemoryCodex(CodexLLM):
        """Keep the final response identity and completion marker."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.returned_model = None
            self.request_id = None
            self.completed = False
            self.incomplete_reason = None

        async def _iter_sse_lines(self, response):
            kind = None
            async for line in super()._iter_sse_lines(response):
                if line.startswith("event: "):
                    kind = line[7:].strip()
                elif (
                    line.startswith("data: ")
                    and kind
                    in {
                        "response.completed",
                        "response.failed",
                        "response.incomplete",
                        "error",
                        "response.refusal.delta",
                        "response.refusal.done",
                    }
                    and line != "data: [DONE]"
                ):
                    try:
                        event = json.loads(line[6:])
                    except (ValueError, TypeError):
                        event = None
                    if isinstance(event, dict):
                        result = event.get("response") or {}
                        if not isinstance(result, dict):
                            result = {}
                        error = result.get("error") or event.get("error") or event
                        if not isinstance(error, dict):
                            error = {}
                        reason = None
                        details = result.get("incomplete_details")
                        if isinstance(details, dict):
                            reason = details.get("reason")
                        error_code = error.get("code")
                        error_type = error.get("type")
                        if (
                            kind.startswith("response.refusal")
                            or reason in BLOCKED
                            or error_code in BLOCKED
                            or error_type in BLOCKED
                        ):
                            raise ProviderContentPolicyError("Request declined")
                        if kind == "response.incomplete":
                            self.incomplete_reason = reason or "incomplete"
                        if kind == "response.completed":
                            content_items = result.get("output")
                            if isinstance(content_items, list):
                                for item in content_items:
                                    if not isinstance(item, dict):
                                        continue
                                    for part in item.get("content") or []:
                                        if isinstance(part, dict) and part.get("type") == "refusal":
                                            raise ProviderContentPolicyError("Request declined")
                            self.completed = True
                            self.returned_model = result.get("model")
                            self.request_id = result.get("id")
                yield line
else:
    MemoryCodex = None  # type: ignore[assignment]


def _error_body_details(exc) -> tuple[str | None, str | None]:
    body = getattr(exc, "body", None)
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8", errors="replace")
    if not isinstance(body, str):
        return None, None
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return None, body[:500]
    if not isinstance(data, dict):
        return None, None
    error = data.get("error") if isinstance(data.get("error"), dict) else data
    code = error.get("code") or error.get("type")
    message = error.get("message")
    return (
        code.lower() if isinstance(code, str) and code else None,
        message[:500].lower() if isinstance(message, str) and message else None,
    )


def _resolve_codex_home(request: dict) -> str:
    explicit = request.get("codex_home")
    if isinstance(explicit, str) and explicit.strip():
        return str(Path(os.path.expandvars(os.path.expanduser(explicit.strip()))))
    env_value = os.environ.get("CODEX_HOME", "").strip()
    if env_value:
        return str(Path(os.path.expandvars(os.path.expanduser(env_value))))
    return str(Path.home() / ".codex")


async def complete(request: dict) -> dict:
    if not isinstance(request, dict):
        return {"error": "invalid_request"}
    model = request.get("model")
    messages = request.get("messages")
    schema = request.get("schema")
    max_tokens = request.get("max_tokens")
    timeout = request.get("timeout")
    if (
        not isinstance(model, str)
        or not model.strip()
        or not isinstance(messages, list)
        or not isinstance(schema, dict)
        or not isinstance(max_tokens, int)
        or isinstance(max_tokens, bool)
        or max_tokens <= 0
        or not isinstance(timeout, (int, float))
        or isinstance(timeout, bool)
        or timeout <= 0
    ):
        return {"error": "invalid_request"}

    client = MemoryCodex(
        provider="openai-codex",
        model=model,
        codex_home=_resolve_codex_home(request),
        api_key="",
        base_url="",
        timeout=timeout,
        extra_body={"text": {"format": strict_format(schema)}},
    )
    try:
        reply = await client.call(
            messages=messages,
            max_retries=0,
            scope="agent_memory",
            max_completion_tokens=max_tokens,
        )
        if client.incomplete_reason is not None:
            if client.incomplete_reason in INCOMPLETE_TRUNCATED:
                return {"error": "truncated"}
            return {"error": "invalid_response"}
        if not client.completed:
            return {"error": "network"}
        if client.returned_model != model:
            return {"error": "model_mismatch"}
        content = reply.content
        if not isinstance(content, str) or not content.strip():
            return {"error": "empty_completion"}
        usage = reply.usage
        input_tokens = getattr(usage, "input_tokens", 0) or 0
        output_tokens = getattr(usage, "output_tokens", 0) or 0
        thoughts_tokens = getattr(usage, "thoughts_tokens", 0) or 0
        completion_tokens = output_tokens + thoughts_tokens
        if completion_tokens > max_tokens:
            return {"error": "truncated"}
        return {
            "model": client.returned_model,
            "text": content,
            "id": client.request_id,
            "usage": {
                "prompt_tokens": input_tokens,
                "completion_tokens": completion_tokens,
            },
        }
    finally:
        await client.cleanup()


async def run(request: dict) -> dict:
    if _IMPORT_ERROR is not None:
        return {"error": "codex_unavailable"}
    try:
        return await complete(request)
    except ProviderContentPolicyError:
        return {"error": "forbidden"}
    except ProviderRateLimitResetError:
        return {"error": "rate_limit"}
    except (ProviderUnavailableError, CodexRefreshExpiredError, ProviderAuthError):
        return {"error": "auth"}
    except UpstreamHTTPError as exc:
        status_code = getattr(exc, "status_code", None)
        code, message = _error_body_details(exc)
        lowered_code = code or ""
        lowered_message = message or ""
        quota_failure = (
            status_code == 402
            or lowered_code in QUOTA_ERROR_CODES
            or any(marker in lowered_message for marker in QUOTA_MESSAGE_MARKERS)
        )
        if status_code == 403 or lowered_code in BLOCKED:
            return {"error": "forbidden"}
        if quota_failure:
            return {"error": "quota"}
        if isinstance(status_code, int) and status_code >= 500:
            return {"error": "server"}
        if lowered_code in MISSING_MODEL:
            return {"error": "model_unavailable"}
        kind = {
            401: "auth",
            403: "forbidden",
            404: "model_unavailable",
            408: "timeout",
            429: "rate_limit",
        }
        return {"error": kind.get(status_code, "invalid_request")}
    except TimeoutError:
        return {"error": "timeout"}
    except aiohttp.ClientError:
        return {"error": "network"}
    except Exception:  # noqa: BLE001 - unexpected failures stay classified and secret-free
        return {"error": "codex_unavailable"}


def main() -> int:
    logging.disable(logging.CRITICAL)
    try:
        request = json.load(sys.stdin.buffer)
    except Exception:  # noqa: BLE001 - never leak input/exception details
        response = {"error": "invalid_request"}
    else:
        if not isinstance(request, dict):
            response = {"error": "invalid_request"}
        else:
            try:
                response = asyncio.run(run(request))
            except Exception:  # noqa: BLE001 - only classified errors cross the pipe
                response = {"error": "codex_unavailable"}
    print(json.dumps(response, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
