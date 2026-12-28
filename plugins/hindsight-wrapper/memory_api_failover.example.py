"""Yerel Hindsight API giriş noktası; sağlayıcı failover filtresini sıkılaştırır.

Hindsight 1.3.2'de yerleşik ``multi_llm._should_failover`` ``OutputTooLongError``
dışındaki tüm ``Exception`` nesnelerini zincirdeki sonraki üyeye devreder; bu
nedenle içerik/politika reddi, izin hatası ve kota olmayan ``retryable=False``
istemci hataları da yanlışlıkla sonraki hesaba taşınabilir. Bu sarmalayıcı
yalnızca bu Python sürecinde ``_should_failover`` fonksiyonunu değiştirir;
kurulu paketi değiştirmez:

- İçerik politikası reddi, açık izin/forbidden hataları ve 403 (kota kodu yoksa)
  failover yapmaz.
- HTTP 402 ve ``insufficient_credits`` / ``insufficient_quota`` /
  ``billing_hard_limit_reached`` / ``quota_exceeded`` / ``key_daily_cap`` gibi
  kota/ödeme kodları ile insan-okur kota/ödeme mesajları, ``retryable=False``
  olsa bile zincirdeki sonraki sağlayıcı/hesaba devredilir.
  ``HINDSIGHT_FAILOVER_QUOTA_CODES`` virgülle ayrılmış ek kodlar tanımlar.
- 401/404/408/429, 5xx ve model bulunamadı hataları failover yapabilir.
- Diğer 4xx hataları, kota olmayan ``retryable=False`` hataları ve yerleşik
  ``_should_failover`` false döndüğünde failover yapmaz.

Kullanım: Bu dosyayı yerel Hindsight çalışma klasörüne ``memory_api.py`` adıyla
kopyalayın veya ``start-hindsight.sh`` içindeki ``HINDSIGHT_API_SCRIPT``
değişkenini bu dosyaya yönlendirin. Yerel Python ortamı Hindsight'ın
``hindsight_api`` paketini içermelidir.
"""

from __future__ import annotations

import json
import os
import re

from hindsight_api.engine import multi_llm
from hindsight_api.engine.llm_interface import ProviderContentPolicyError
from hindsight_api.main import main

_CONTENT_CODES = frozenset({"content_filter", "content_policy_violation", "policy_violation", "refusal"})
_FORBIDDEN_CODES = frozenset({"forbidden", "permission_denied", "access_denied"})
_MODEL_MISSING_CODES = frozenset({"model_not_found", "model_unavailable", "model_not_available", "unsupported_model"})
_DEFAULT_QUOTA_CODES = frozenset(
    {
        "insufficient_credits",
        "insufficient_quota",
        "billing_hard_limit_reached",
        "quota_exceeded",
        "key_daily_cap",
    }
)
_QUOTA_MESSAGE_MARKERS = (
    "insufficient credits",
    "insufficient quota",
    "payment required",
    "credit balance is too low",
    "exceeded your current quota",
    "billing hard limit reached",
    "quota exceeded",
    "key daily cap",
)
_FAILOVER_FLAGGED_STATUSES = frozenset({401, 402, 404, 408, 429})

_native_failover = multi_llm._should_failover


def _quota_codes(extra: str | None = None) -> frozenset[str]:
    raw = os.environ.get("HINDSIGHT_FAILOVER_QUOTA_CODES", "") if extra is None else extra
    values = {item.strip().lower() for item in raw.split(",") if item.strip()}
    return _DEFAULT_QUOTA_CODES | values


def _mentions(text: str, codes: frozenset[str]) -> bool:
    return any(re.search(rf"(?<![a-z0-9_]){re.escape(code)}(?![a-z0-9_])", text) for code in codes)


def _body_details(error: BaseException) -> tuple[str | None, str | None]:
    body = getattr(error, "body", None)
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8", errors="replace")
    if isinstance(body, str):
        text = body.strip()
        if not text:
            return None, None
        try:
            body = json.loads(text)
        except ValueError:
            return None, text[:500]
    if isinstance(body, dict):
        raw_error = body.get("error")
        if isinstance(raw_error, dict):
            detail = raw_error
        elif isinstance(raw_error, str) and raw_error:
            return None, raw_error[:500]
        else:
            detail = body
        code = detail.get("code") or detail.get("type")
        message = detail.get("message")
        if not message:
            nested = detail.get("detail")
            if isinstance(nested, dict):
                code = code or nested.get("code") or nested.get("type")
                message = nested.get("message") or nested.get("error")
            elif isinstance(nested, str):
                message = nested
        if isinstance(code, str) and code:
            code = code.lower()
        elif isinstance(code, int) and not isinstance(code, bool):
            code = str(code)
        else:
            code = None
        return (
            code,
            message[:500] if isinstance(message, str) and message else None,
        )
    return None, None


def _status_code(error: BaseException) -> int | None:
    for name in ("status_code", "status"):
        value = getattr(error, name, None)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    code = getattr(error, "code", None)
    if isinstance(code, int) and not isinstance(code, bool) and 100 <= code < 600:
        return code
    return None


def should_failover(
    error: BaseException,
    *,
    native_failover=None,
    quota_codes: frozenset[str] | None = None,
) -> bool:
    """Return whether ``error`` may move to the next provider/account member."""
    native = _native_failover if native_failover is None else native_failover
    if not native(error):
        return False
    quota = _quota_codes() if quota_codes is None else quota_codes
    seen: set[int] = set()
    saw_quota = False
    saw_retryable_false = False
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (ProviderContentPolicyError, PermissionError)):
            return False
        status = _status_code(current)
        body_code, body_message = _body_details(current)
        code = body_code or getattr(current, "code", None)
        if code is not None:
            code = str(code).strip().lower() or None
        message = body_message or str(current.args[0] if current.args else current)
        lowered = message.lower()
        if (code is not None and code in _CONTENT_CODES) or _mentions(lowered, _CONTENT_CODES):
            return False
        if code is not None and code in _FORBIDDEN_CODES:
            return False
        if (
            status == 402
            or code == "402"
            or (code is not None and code in quota)
            or _mentions(lowered, quota)
            or any(marker in lowered for marker in _QUOTA_MESSAGE_MARKERS)
        ):
            # Kota/ödeme hataları başka bir sağlayıcı veya hesapta çözülebilir;
            # retryable=False olsa bile zincirdeki sonraki üyeye devam et.
            saw_quota = True
            current = current.__cause__
            continue
        if status == 403 or _mentions(lowered, _FORBIDDEN_CODES):
            return False
        if status is not None and 400 <= status < 500 and status not in _FAILOVER_FLAGGED_STATUSES:
            if not (status == 400 and code in _MODEL_MISSING_CODES):
                return False
        if isinstance(current, (TypeError, ValueError)) or getattr(current, "retryable", None) is False:
            saw_retryable_false = True
        current = current.__cause__
    if saw_quota:
        return True
    return not saw_retryable_false


def may_fail_over(error: BaseException) -> bool:
    return should_failover(error, native_failover=_native_failover)


# Yalnızca bu süreç için geçerlidir; kurulu Hindsight paketi değiştirilmez.
multi_llm._should_failover = may_fail_over


if __name__ == "__main__":
    raise SystemExit(main())
