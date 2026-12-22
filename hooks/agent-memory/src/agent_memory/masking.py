"""Deterministic masking for evidence before it reaches the queue or API."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class MaskResult:
    text: str
    redactions: int
    truncated: bool


_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL | re.IGNORECASE,
)
_TOKEN = re.compile(
    r"\b(?:sk|pk|rk|ghp|gho|ghu|ghs|ghr|glpat|xoxb|xoxp|xoxa|xoxr|xoxs|AKIA|ASIA)[-_A-Za-z0-9]{12,}\b"
)
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_ASSIGNMENT = re.compile(
    r"""(?ixm)
    (?:^|(?<=[\s,;{[(]))
    ([A-Z0-9_.-]*(?:API[_-]?KEY|SECRET|PASSWORD|PASSWD|TOKEN|PRIVATE[_-]?KEY|ACCESS[_-]?KEY|AUTHORIZATION)[A-Z0-9_.-]*)
    \s*[:=]\s*
    (?:
        "([^"\n]{4,})"
        | '([^'\n]{4,})'
        | ([^\s,;'"`]{6,})
    )
    """
)
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{12,}")
_AUTH_SCHEME = re.compile(r"(?i)\b(authorization)\s*:\s*[^\r\n]+")
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def mask_text(value: str, max_chars: int = 8000) -> MaskResult:
    if value is None:
        return MaskResult("", 0, False)
    text = str(value).replace("\x00", "")
    count = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return "[REDACTED_PRIVATE_KEY]"

    text = _PRIVATE_KEY.sub(replace, text)

    def replace_token(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return "[REDACTED_TOKEN]"

    text = _TOKEN.sub(replace_token, text)

    def replace_jwt(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return "[REDACTED_JWT]"

    text = _JWT.sub(replace_jwt, text)

    def replace_bearer(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return "Bearer [REDACTED]"

    text = _BEARER.sub(replace_bearer, text)

    def replace_auth_scheme(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return "Authorization: [REDACTED]"

    text = _AUTH_SCHEME.sub(replace_auth_scheme, text)

    def replace_assignment(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        key = match.group(1)
        if match.group(2) is not None:
            return f'{key}="[REDACTED]"'
        if match.group(3) is not None:
            return f"{key}='[REDACTED]'"
        if match.group(4) in {"Bearer", "[REDACTED]"}:
            return match.group(0)
        return f"{key}=[REDACTED]"

    text = _ASSIGNMENT.sub(replace_assignment, text)

    def replace_email(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return "[REDACTED_EMAIL]"

    text = _EMAIL.sub(replace_email, text)

    def replace_card(match: re.Match[str]) -> str:
        nonlocal count
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19 and _luhn_valid(digits):
            count += 1
            return "[REDACTED_NUMBER]"
        return match.group(0)

    text = _CARD.sub(replace_card, text)

    truncated = False
    if len(text) > max_chars:
        text = text[:max_chars] + "\n…[truncated]"
        truncated = True
    return MaskResult(text, count, truncated)


def _luhn_valid(digits: str) -> bool:
    total = 0
    parity = len(digits) % 2
    for index, char in enumerate(digits):
        value = int(char)
        if index % 2 == parity:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def contains_secret(text: str) -> bool:
    result = mask_text(text)
    return result.redactions > 0

