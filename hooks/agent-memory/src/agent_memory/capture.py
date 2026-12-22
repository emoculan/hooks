"""Hook payload normalization and masked evidence capture."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .masking import MaskResult, mask_text, normalize_ws
from .store import Store, sha256_text, utc_now

MAX_STDIN_BYTES = 1_048_576


class CaptureError(Exception):
    """Raised when a hook payload is unusable."""


@dataclass(frozen=True)
class HookEvent:
    name: str
    session_id: str
    cwd: str
    transcript_path: str | None
    model: str | None
    permission_mode: str | None
    raw: dict[str, Any]
    turn_id: str | None = None
    source: str | None = None
    prompt: str | None = None
    last_assistant_message: str | None = None
    stop_hook_active: bool = False
    reason: str | None = None
    trigger: str | None = None
    agent_type: str | None = None


class TranscriptAdapter:
    """Best-effort reader for Codex JSONL transcripts.

    Transcript format is explicitly not a stable hook interface.  This adapter
    is used only to enrich a turn that already has hook-captured text.  It never
    turns an unverifiable transcript line into an active memory by itself.
    """

    name = "codex-jsonl-tolerant-v1"

    def __init__(self, max_bytes: int = 2_000_000):
        self.max_bytes = max_bytes

    def read_recent(self, path: str | None) -> list[dict[str, str]]:
        if not path:
            return []
        try:
            file_path = Path(path)
            if not file_path.is_file():
                return []
            size = file_path.stat().st_size
            with file_path.open("rb") as handle:
                if size > self.max_bytes:
                    handle.seek(size - self.max_bytes)
                data = handle.read()
        except OSError:
            return []
        messages: list[dict[str, str]] = []
        for raw_line in data.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                value = json.loads(line.decode("utf-8", errors="replace"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            messages.extend(_extract_messages(value))
        return messages[-20:]


def _extract_messages(value: Any, depth: int = 0) -> list[dict[str, str]]:
    if depth > 6:
        return []
    if isinstance(value, list):
        result: list[dict[str, str]] = []
        for item in value:
            result.extend(_extract_messages(item, depth + 1))
        return result
    if not isinstance(value, dict):
        return []
    result: list[dict[str, str]] = []
    role = value.get("role")
    if role in {"user", "assistant", "tool", "system"}:
        text = _content_text(value.get("content"))
        if text:
            result.append({"role": str(role), "text": text})
    type_value = value.get("type")
    if type_value in {"user_message", "agent_message"}:
        text = _content_text(value.get("message") or value.get("content"))
        if text:
            result.append({"role": "user" if type_value == "user_message" else "assistant", "text": text})
    for key in ("payload", "item", "event", "data"):
        if key in value:
            result.extend(_extract_messages(value[key], depth + 1))
    return result


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text") or item.get("content")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    if isinstance(content, dict):
        text = content.get("text") or content.get("content")
        return text if isinstance(text, str) else ""
    return ""


def read_stdin() -> dict[str, Any] | None:
    try:
        data = sys.stdin.buffer.read(MAX_STDIN_BYTES + 1)
    except (OSError, ValueError):
        return None
    if not data or len(data) > MAX_STDIN_BYTES:
        return None
    try:
        value = json.loads(data.decode("utf-8", errors="replace"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


def normalize_event(payload: dict[str, Any], expected: str | None = None) -> HookEvent:
    name = str(payload.get("hook_event_name") or expected or "")
    if expected and name != expected:
        name = expected
    if name not in {
        "SessionStart",
        "SessionEnd",
        "UserPromptSubmit",
        "Stop",
        "PreCompact",
        "PostCompact",
        "Interrupt",
        "SubagentStart",
        "SubagentStop",
    }:
        raise CaptureError(f"Desteklenmeyen hook olayı: {name!r}")
    session_id = payload.get("session_id")
    cwd = payload.get("cwd")
    if not isinstance(session_id, str) or not session_id:
        raise CaptureError("session_id eksik")
    if not isinstance(cwd, str) or not cwd:
        raise CaptureError("cwd eksik")
    transcript = payload.get("transcript_path")
    if transcript is not None and not isinstance(transcript, str):
        transcript = None
    model = payload.get("model") if isinstance(payload.get("model"), str) else None
    permission = payload.get("permission_mode") if isinstance(payload.get("permission_mode"), str) else None
    turn_id = payload.get("turn_id") if isinstance(payload.get("turn_id"), str) else None
    source = payload.get("source") if isinstance(payload.get("source"), str) else None
    prompt = payload.get("prompt") if isinstance(payload.get("prompt"), str) else None
    last_assistant = payload.get("last_assistant_message")
    if last_assistant is not None and not isinstance(last_assistant, str):
        last_assistant = None
    stop_active = bool(payload.get("stop_hook_active")) if isinstance(payload.get("stop_hook_active"), bool) else False
    reason = payload.get("reason") if isinstance(payload.get("reason"), str) else None
    trigger = payload.get("trigger") if isinstance(payload.get("trigger"), str) else None
    agent_type = payload.get("agent_type") if isinstance(payload.get("agent_type"), str) else None
    return HookEvent(
        name=name,
        session_id=session_id,
        cwd=cwd,
        transcript_path=transcript,
        model=model,
        permission_mode=permission,
        raw=payload,
        turn_id=turn_id,
        source=source,
        prompt=prompt,
        last_assistant_message=last_assistant,
        stop_hook_active=stop_active,
        reason=reason,
        trigger=trigger,
        agent_type=agent_type,
    )


@dataclass
class CapturedEvidence:
    id: str
    role: str
    event: str
    text: str
    redactions: int
    truncated: bool


def save_masked_evidence(
    store: Store,
    *,
    project_id: str,
    session_id: str,
    turn_id: str,
    role: str,
    event_name: str,
    text: str,
    captured_at: str | None = None,
    max_chars: int = 12000,
) -> CapturedEvidence:
    masked: MaskResult = mask_text(text, max_chars=max_chars)
    normalized = normalize_ws(masked.text)
    if not normalized:
        raise CaptureError("Boş kanıt kaydedilmeyecek")
    source_hash = sha256_text(f"{project_id}|{role}|{normalized}")
    evidence_id = store.insert_evidence(
        project_id=project_id,
        session_id=session_id,
        turn_id=turn_id,
        source_role=role,
        source_event=event_name,
        source_hash=source_hash,
        quote=normalized,
        captured_at=captured_at,
        redaction_count=masked.redactions,
    )
    return CapturedEvidence(
        id=evidence_id,
        role=role,
        event=event_name,
        text=normalized,
        redactions=masked.redactions,
        truncated=masked.truncated,
    )


def turn_source_order(source_at: str | None, session_id: str, turn_id: str) -> str:
    return f"{source_at or utc_now()}|{session_id}|{turn_id}"

