"""OpenAI-uyumlu Chat Completions sağlayıcı istemcisi.

Çalışan oturumun ana model seçimi yerine yalnızca yapılandırmadaki `[model]`
alanında tanımlı öğrenme modeli kullanılır.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .config import DEFAULT_API_BASE_URL, DEFAULT_API_KEY_ENV, DEFAULT_MODEL, TOOL_VERSION, Config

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
    "billing hard limit reached",
    "quota_exceeded",
    "quota exceeded",
    "key_daily_cap",
    "key daily cap",
    "credit balance is too low",
    "payment required",
    "exceeded your current quota",
)
FORBIDDEN_ERROR_CODES = frozenset({"content_policy_violation", "content_filter", "refusal"})
ACCESS_FORBIDDEN_CODES = frozenset({"forbidden", "permission_denied", "access_denied"})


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


class CodexProvider:
    """Run one request through the local Hindsight Codex adapter.

    The helper uses the existing Codex CLI sign-in (``$CODEX_HOME/auth.json``)
    in an isolated subprocess.  The Hindsight server does not need to be running
    and no primary-provider credentials or proxy settings are inherited.
    """

    def __init__(
        self,
        model: str,
        timeout: int = 60,
        *,
        python: str | Path | None = None,
        helper: str | Path | None = None,
        codex_home: str | Path | None = None,
        config_python: str | Path | None = None,
    ):
        self.model = model
        self.timeout = timeout
        self.python = python
        self.config_python = config_python
        self.helper = Path(helper) if helper else _default_codex_helper()
        self.codex_home = codex_home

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
        if response_format not in {"json_schema", "json_object"}:
            raise ValueError(f"unknown response_format: {response_format}")
        python, _python_source = _resolve_codex_python(self.python, self.config_python)
        helper = self.helper
        codex_home = _resolve_codex_home(self.codex_home)
        effective_timeout = timeout or self.timeout
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "timeout": effective_timeout,
            "schema": schema,
            "max_tokens": max_tokens,
            "codex_home": str(codex_home),
        }
        env = _codex_env()
        try:
            proc = subprocess.run(
                [str(python), "-I", "-B", str(helper)],
                cwd=helper.parent,
                env=env,
                input=json.dumps(payload).encode("utf-8"),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=effective_timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise ProviderError("timeout", "Codex timed out", retryable=True) from exc
        except OSError as exc:
            raise ProviderError(
                "codex_unavailable",
                f"Local Codex adapter unavailable: Hindsight Python not found or not executable at {python}",
            ) from exc
        if proc.returncode or len(proc.stdout) > 4_000_000:
            raise ProviderError("codex_unavailable", "Local Codex adapter failed")
        try:
            result = json.loads(proc.stdout)
        except (ValueError, UnicodeError) as exc:
            raise ProviderError("invalid_response", "Invalid Codex reply") from exc
        if not isinstance(result, dict):
            raise ProviderError("invalid_response", "Invalid Codex reply")
        if "error" in result:
            kind = result["error"]
            if not isinstance(kind, str) or kind not in {
                "timeout",
                "server",
                "network",
                "rate_limit",
                "auth",
                "forbidden",
                "quota",
                "model_unavailable",
                "model_mismatch",
                "invalid_request",
                "empty_completion",
                "invalid_response",
                "truncated",
                "codex_unavailable",
            }:
                kind = "codex_unavailable"
            raise ProviderError(
                kind,
                f"Codex: {kind}",
                retryable=kind in {"timeout", "server", "network", "rate_limit"},
            )
        if result.get("model") != self.model:
            raise ProviderError("model_mismatch", "Unexpected Codex model")
        text = result.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ProviderError("empty_completion", "Empty Codex reply")
        request_id = result.get("id")
        usage = result.get("usage")
        return Completion(
            text=text,
            model=self.model,
            finish_reason="stop",
            request_id=request_id if isinstance(request_id, str) else None,
            usage=usage if isinstance(usage, dict) else {},
            requested_model=self.model,
            format_used=response_format,
        )


def _default_codex_helper() -> Path:
    return Path(__file__).resolve().parents[2] / "bin" / "codex_completion.py"


def _default_codex_python() -> Path:
    home = Path.home()
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        base = Path(local) if local else home / "AppData" / "Local"
        return base / "Hindsight" / "venv" / "Scripts" / "python.exe"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Hindsight" / "venv" / "bin" / "python"
    return home / ".local" / "share" / "hindsight" / "venv" / "bin" / "python"


def _expand_path(value: str | Path) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(str(value).strip())))


def _resolve_codex_python(
    explicit: str | Path | None = None,
    config_python: str | Path | None = None,
) -> tuple[Path, str]:
    if explicit and str(explicit).strip():
        return _expand_path(explicit), "parameter"
    env_value = os.environ.get("AGENT_MEMORY_CODEX_PYTHON", "").strip()
    if env_value:
        return _expand_path(env_value), "env"
    if config_python and str(config_python).strip():
        return _expand_path(config_python), "config"
    return _default_codex_python(), "default"


def _resolve_codex_home(explicit: str | Path | None = None) -> Path:
    if explicit and str(explicit).strip():
        return _expand_path(explicit)
    env_value = os.environ.get("CODEX_HOME", "").strip()
    if env_value:
        return _expand_path(env_value)
    return (Path.home() / ".codex").resolve()


def _codex_env() -> dict[str, str]:
    names = (
        ("SYSTEMROOT", "WINDIR", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP")
        if os.name == "nt"
        else ("HOME", "LANG", "LC_ALL", "TMPDIR")
    )
    return {name: os.environ[name] for name in names if name in os.environ}


def codex_runtime_status(config: Config | None = None) -> dict[str, Any]:
    """Report the effective Codex fallback runtime without reading secret contents."""
    python, python_source = _resolve_codex_python(
        config_python=config.codex_python if config is not None else None
    )
    helper = _default_codex_helper()
    configured_home = config.codex_home if config is not None and config.codex_home else None
    home = _resolve_codex_home(configured_home)
    auth_file = home / "auth.json"
    python_exists = python.is_file()
    helper_exists = helper.is_file()
    auth_exists = auth_file.is_file()
    return {
        "python": str(python),
        "python_source": python_source,
        "python_exists": python_exists,
        "helper": str(helper),
        "helper_exists": helper_exists,
        "codex_home": str(home),
        "auth_file": str(auth_file),
        "auth_exists": auth_exists,
        "available": bool(python_exists and helper_exists and auth_exists),
    }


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
    error_codes = {str(item).lower() for item in (code, error_type) if item}
    lowered_message = message.lower()
    quota_failure = (
        status == 402
        or bool(error_codes & QUOTA_ERROR_CODES)
        or any(marker in lowered_message for marker in QUOTA_MESSAGE_MARKERS)
    )
    forbidden_failure = (
        bool(error_codes & (FORBIDDEN_ERROR_CODES | ACCESS_FORBIDDEN_CODES))
        or (status == 403 and not quota_failure)
    )
    if forbidden_failure:
        kind, retryable = "forbidden", False
    elif quota_failure:
        kind, retryable = "quota", False
    elif error_codes & {"model_not_found", "model_unavailable", "model_not_available", "no_available_provider"}:
        kind, retryable = "model_unavailable", False
    elif status == 401 or "invalid_key" in error_codes:
        kind, retryable = "auth", False
    elif status == 429:
        kind, retryable = "rate_limit", True
    elif status == 409:
        kind, retryable = "idempotency", False
    elif status == 400 and "unsupported_capability" in error_codes:
        kind, retryable = "unsupported_schema", False
    elif status == 400:
        kind, retryable = "invalid_request", False
        if "unsupported_parameter" in error_codes:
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
