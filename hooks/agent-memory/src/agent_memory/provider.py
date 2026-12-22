"""OpenAI-uyumlu Chat Completions sağlayıcı istemcisi.

Çalışan oturumun ana model seçimi yerine yalnızca yapılandırmadaki `[model]`
alanında tanımlı öğrenme modeli kullanılır.
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from .config import DEFAULT_API_BASE_URL, DEFAULT_API_KEY_ENV, DEFAULT_MODEL, TOOL_VERSION


class ProviderError(Exception):
    """Sınıflandırılmış sağlayıcı hatası."""

    def __init__(
        self,
        kind: str,
        message: str,
        *,
        status: int | None = None,
        code: str | None = None,
        retryable: bool = False,
        retry_after: int | None = None,
        request_id: str | None = None,
    ):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.status = status
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after
        self.request_id = request_id


@dataclass
class Completion:
    text: str
    model: str
    finish_reason: str | None
    request_id: str | None
    usage: dict[str, Any] = field(default_factory=dict)
    warning: str | None = None
    raw_model: str | None = None
    format_used: str = "json_schema"
    requested_model: str = DEFAULT_MODEL


def validate_returned_model(expected: str, value: str | None) -> bool:
    if not value:
        return True
    if value == expected or value.endswith("/" + expected) or value.startswith(expected + "-"):
        return True
    return False


class Provider:
    def __init__(
        self,
        api_key: str | None,
        *,
        base_url: str = DEFAULT_API_BASE_URL,
        model: str = DEFAULT_MODEL,
        api_key_env: str = DEFAULT_API_KEY_ENV,
        timeout: int = 60,
        opener: Callable[..., Any] | None = None,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key_env = api_key_env
        self.timeout = timeout
        self._opener = opener

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        if not self.api_key:
            raise ProviderError("missing_key", f"{self.api_key_env} bulunamadı; canlı model çağrısı yapılamaz")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"codex-agent-memory/{TOOL_VERSION}",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        timeout: int | None = None,
    ) -> tuple[dict[str, Any], dict[str, str], int]:
        if not self.api_key:
            raise ProviderError("missing_key", f"{self.api_key_env} bulunamadı; canlı model çağrısı yapılamaz")
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=self._headers(idempotency_key),
            method=method,
        )
        try:
            opener = self._opener or urllib.request.urlopen
            with opener(request, timeout=timeout or self.timeout) as response:
                raw = response.read(4_000_000)
                headers = {key.lower(): value for key, value in response.headers.items()}
                status = getattr(response, "status", 200)
        except urllib.error.HTTPError as exc:
            raw = exc.read(200_000) if exc.fp else b""
            headers = {key.lower(): value for key, value in (exc.headers or {}).items()}
            status = int(exc.code)
            raise _http_error(status, raw, headers) from exc
        except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise ProviderError("timeout", f"Sağlayıcıya ulaşılamadı: {reason}", retryable=True) from exc
        except OSError as exc:
            raise ProviderError("network", f"Ağ hatası: {exc}", retryable=True) from exc
        try:
            parsed = json.loads(raw.decode("utf-8", errors="replace"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProviderError("invalid_response", "Sağlayıcı JSON olmayan yanıt döndürdü") from exc
        if not isinstance(parsed, dict):
            raise ProviderError("invalid_response", "Sağlayıcı beklenen nesneyi döndürmedi")
        return parsed, headers, status

    def check_model(self) -> dict[str, Any]:
        path = "/models/" + urllib.parse.quote(self.model, safe="")
        payload, headers, status = self._request("GET", path)
        return {
            "status": status,
            "request_id": _request_id(payload, headers),
            "model": payload.get("model") or payload.get("data") or payload,
        }

    def complete(
        self,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        *,
        idempotency_key: str,
        max_tokens: int = 2048,
        response_format: str = "json_schema",
        timeout: int | None = None,
    ) -> Completion:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "max_tokens": max_tokens,
        }
        if response_format == "json_schema":
            body["response_format"] = {"type": "json_schema", "json_schema": schema}
        elif response_format == "json_object":
            body["response_format"] = {"type": "json_object"}
        else:
            raise ValueError(f"unknown response_format: {response_format}")

        payload, headers, status = self._request(
            "POST", "/chat/completions", body=body, idempotency_key=idempotency_key, timeout=timeout
        )
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            warning = headers.get("x-gateway-warning")
            raise ProviderError(
                "empty_completion" if warning == "empty_completion" else "invalid_response",
                "Model boş veya eksik completion döndürdü",
                status=status,
                request_id=_request_id(payload, headers),
            )
        choice = choices[0] if isinstance(choices[0], dict) else {}
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        content = _content_text(message.get("content"))
        finish_reason = choice.get("finish_reason")
        if finish_reason in {"content_filter", "refusal"} or message.get("refusal"):
            raise ProviderError("forbidden", "Sağlayıcı bu isteği reddetti", status=status)
        returned_model = payload.get("model")
        if isinstance(returned_model, str) and not validate_returned_model(self.model, returned_model):
            raise ProviderError(
                "model_mismatch",
                f"Yanıt modeli beklenen kimlikle uyuşmuyor: {returned_model!r}",
                status=status,
                request_id=_request_id(payload, headers),
            )
        if not content:
            if finish_reason == "length":
                raise ProviderError(
                    "truncated",
                    "Model çıktı bütçesi düşünme sırasında tükendi (finish_reason=length)",
                    status=status,
                    request_id=_request_id(payload, headers),
                )
            raise ProviderError(
                "empty_completion",
                "Model boş içerik döndürdü",
                status=status,
                request_id=_request_id(payload, headers),
            )
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        return Completion(
            text=content,
            model=returned_model if isinstance(returned_model, str) else self.model,
            raw_model=returned_model if isinstance(returned_model, str) else None,
            finish_reason=finish_reason if isinstance(finish_reason, str) else None,
            request_id=_request_id(payload, headers),
            usage=usage,
            warning=headers.get("x-gateway-warning"),
            requested_model=self.model,
        )


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return ""


def _request_id(payload: dict[str, Any], headers: dict[str, str]) -> str | None:
    for key in ("x-request-id", "x-gateway-request-id", "request-id"):
        value = headers.get(key)
        if value:
            return value
    value = payload.get("id")
    return value if isinstance(value, str) else None


def _http_error(status: int, raw: bytes, headers: dict[str, str]) -> ProviderError:
    text = raw.decode("utf-8", errors="replace")
    code = None
    message = text[:500]
    error_type = None
    try:
        data = json.loads(text)
        error = data.get("error") if isinstance(data, dict) else None
        if isinstance(error, dict):
            code = error.get("code") if isinstance(error.get("code"), str) else None
            error_type = error.get("type") if isinstance(error.get("type"), str) else None
            message = error.get("message") if isinstance(error.get("message"), str) else message
    except json.JSONDecodeError:
        pass
    retry_after = None
    value = headers.get("retry-after")
    if value:
        try:
            retry_after = max(0, int(float(value)))
        except ValueError:
            retry_after = None
    request_id = _request_id({}, headers)
    if status == 403 or code in {"content_policy_violation", "content_filter", "refusal"}:
        kind, retryable = "forbidden", False
    elif code in {"model_not_found", "model_unavailable", "model_not_available", "no_available_provider"}:
        kind, retryable = "model_unavailable", False
    elif status == 401 or code == "invalid_key":
        kind, retryable = "auth", False
    elif status == 429:
        if code in {"insufficient_quota"} or "insufficient_credits" in message or "key_daily_cap" in message:
            kind, retryable = "quota", False
        else:
            kind, retryable = "rate_limit", True
    elif status == 409:
        kind, retryable = "idempotency", False
    elif status == 400 and code == "unsupported_capability":
        kind, retryable = "unsupported_schema", False
    elif status == 400:
        kind, retryable = "invalid_request", False
        if code in {"unsupported_parameter"}:
            kind = "unsupported_parameter"
    elif status in {500, 502, 503, 504}:
        kind, retryable = "server", True
    else:
        kind, retryable = "http", status >= 500
    return ProviderError(
        kind,
        f"HTTP {status}: {message[:300]}",
        status=status,
        code=code or error_type,
        retryable=retryable,
        retry_after=retry_after,
        request_id=request_id,
    )
