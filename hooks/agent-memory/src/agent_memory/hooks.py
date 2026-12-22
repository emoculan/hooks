"""Komut kancası giriş noktası.

Kancalar yalnızca yerel ve kısa iş yapar: olayı doğrular, maskelenmiş küçük bir
kanıt kaydeder, idempotent bir öğrenme işi kuyruğa alır ve isteğe bağlı olarak
sınırlı bağlam döndürür. Asla canlı model çağırmaz ve stdout'a tanılama basmaz.
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any

from .capture import (
    CaptureError,
    HookEvent,
    TranscriptAdapter,
    normalize_event,
    read_stdin,
    save_masked_evidence,
    turn_source_order,
)
from .config import Config, ensure_data_dirs, load_config
from .identity import IdentityError, resolve_project
from .masking import mask_text, normalize_ws
from .policy import is_one_off_approval, is_temporary
from .retrieval import build_context
from .store import Store, sha256_text, utc_now
from .versioning import EXTRACTOR_VERSION, PROMPT_VERSION


def _log(config: Config, event: str, status: str, elapsed_ms: float, error: str | None = None) -> None:
    try:
        ensure_data_dirs(config)
        path = config.log_dir / "hooks.log"
        if path.exists() and path.stat().st_size > 1_048_576:
            for index in (2, 1):
                old = config.log_dir / f"hooks.log.{index}"
                new = config.log_dir / f"hooks.log.{index + 1}"
                if old.exists():
                    try:
                        old.replace(new)
                    except OSError:
                        pass
            try:
                path.replace(config.log_dir / "hooks.log.1")
            except OSError:
                pass
        record = {
            "ts": utc_now(),
            "event": event,
            "status": status,
            "elapsed_ms": round(elapsed_ms, 1),
        }
        if error:
            record["error"] = error[:300]
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _emit(value: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _project(store: Store, cwd: str) -> dict[str, Any] | None:
    try:
        identity = resolve_project(cwd)
    except (IdentityError, OSError):
        return None
    project = store.find_project_by_key(identity.canonical_key)
    if project:
        return project
    return store.project_for_path_alias(identity.canonical_key)


def _enqueue_turn(
    store: Store,
    config: Config,
    *,
    project: dict[str, Any],
    session_id: str,
    turn_id: str,
    user_prompt: str,
    assistant_message: str | None,
    source_at: str | None,
    interrupted: bool = False,
) -> dict[str, Any] | None:
    if not user_prompt.strip() or is_temporary(user_prompt) or is_one_off_approval(user_prompt):
        return None
    user = save_masked_evidence(
        store,
        project_id=project["id"],
        session_id=session_id,
        turn_id=turn_id,
        role="user",
        event_name="UserPromptSubmit",
        text=user_prompt,
        captured_at=source_at,
    )
    evidence: list[dict[str, Any]] = [
        {"id": user.id, "role": "user", "event": "UserPromptSubmit", "text": user.text}
    ]
    redactions = user.redactions
    if assistant_message and assistant_message.strip():
        assistant = save_masked_evidence(
            store,
            project_id=project["id"],
            session_id=session_id,
            turn_id=turn_id,
            role="assistant",
            event_name="Stop",
            text=assistant_message,
            captured_at=utc_now(),
        )
        evidence.append(
            {"id": assistant.id, "role": "assistant", "event": "Stop", "text": assistant.text}
        )
        redactions += assistant.redactions
    source_order = turn_source_order(source_at, session_id, turn_id)
    payload = {
        "schema_version": 1,
        "job_kind": "learn",
        "extractor_version": EXTRACTOR_VERSION,
        "prompt_version": PROMPT_VERSION,
        "project": {
            "id": project["id"],
            "canonical_key": project["canonical_key"],
            "display_name": project["display_name"],
        },
        "session_id": session_id,
        "turn_id": turn_id,
        "source_at": source_at or utc_now(),
        "source_order": source_order,
        "interrupted": interrupted,
        "evidence": evidence,
        "redactions": redactions,
    }
    payload["global_epoch"] = int(store.get_scope("global", None).get("epoch", 0))
    job = store.enqueue_job(
        project_id=project["id"],
        scope="project",
        session_id=session_id,
        turn_id=turn_id,
        payload=payload,
        source_order=source_order,
        window_hash=sha256_text(user.text),
        max_attempts=config.limits.max_attempts,
    )
    store.set_turn_job(session_id, turn_id, job["id"])
    store.add_audit("job_enqueued", job_id=job["id"], status=job["status"], detail=f"redactions={redactions}")
    return job


def _emit_context(
    store: Store,
    config: Config,
    project: dict[str, Any],
    event: HookEvent,
    prompt: str | None = None,
) -> None:
    if not config.inject_enabled:
        return
    context = build_context(
        store,
        config,
        project_id=project["id"],
        cwd=event.cwd,
        session_id=event.session_id,
        event=event.name,
        source=event.source,
        prompt=prompt,
    )
    if context:
        _emit({"hookSpecificOutput": {"hookEventName": event.name, "additionalContext": context}})


def dispatch(event_name: str, payload: dict[str, Any]) -> int:
    started = time.perf_counter()
    config: Config | None = None
    try:
        config = load_config()
        if not config.exists or not config.is_enabled:
            return 0
        event = normalize_event(payload, event_name)
        store = Store(config.db_path)
        if not config.db_path.exists():
            return 0
        project = _project(store, event.cwd)
        if not project:
            return 0
        if not config.project_allowed(project["id"]):
            return 0
        pause = store.pause_state(project["id"])
        if pause["global"] or pause["project"]:
            return 0

        if event.name == "SessionStart":
            store.touch_session(event.session_id, project["id"], event.cwd, event.source or "startup")
            if event.source == "compact":
                store.mark_session(event.session_id, "compact_at")
            _emit_context(store, config, project, event)
            return 0

        if event.name == "UserPromptSubmit":
            if event.prompt is None or event.turn_id is None:
                return 0
            masked_prompt = normalize_ws(mask_text(event.prompt, max_chars=12000).text)
            if config.learn and not is_temporary(event.prompt) and not is_one_off_approval(event.prompt):
                store.touch_session(event.session_id, project["id"], event.cwd, "prompt")
                store.save_turn(
                    event.session_id,
                    event.turn_id,
                    project["id"],
                    event.cwd,
                    user_prompt=masked_prompt,
                    source_at=utc_now(),
                    status="open",
                )
            _emit_context(store, config, project, event, masked_prompt)
            return 0

        if event.name == "Stop":
            if not config.learn:
                _emit({"continue": True})
                return 0
            turn_id = event.turn_id
            turn = store.get_turn(event.session_id, turn_id) if turn_id else None
            if turn is None:
                turn = store.last_open_turn(event.session_id)
            if turn is None:
                _emit({"continue": True})
                return 0
            turn_id = turn["turn_id"]
            user_prompt = turn.get("user_prompt") or ""
            assistant = event.last_assistant_message if event.last_assistant_message is not None else turn.get("assistant_message")
            if not assistant and event.transcript_path:
                transcript_messages = TranscriptAdapter().read_recent(event.transcript_path)
                assistant_messages = [item for item in transcript_messages if item.get("role") == "assistant"]
                if assistant_messages:
                    assistant = assistant_messages[-1]["text"]
            if assistant:
                assistant = normalize_ws(mask_text(assistant, max_chars=12000).text)
            if assistant:
                store.save_turn(
                    event.session_id,
                    turn_id,
                    project["id"],
                    event.cwd,
                    assistant_message=assistant,
                    status="completed",
                )
            else:
                store.save_turn(event.session_id, turn_id, project["id"], event.cwd, status="completed")
            if user_prompt:
                job = _enqueue_turn(
                    store,
                    config,
                    project=project,
                    session_id=event.session_id,
                    turn_id=turn_id,
                    user_prompt=user_prompt,
                    assistant_message=assistant,
                    source_at=turn.get("source_at"),
                )
                if job:
                    _log(config, "Stop", "queued", (time.perf_counter() - started) * 1000)
            _emit({"continue": True})
            return 0

        if event.name == "SessionEnd":
            if config.learn:
                turn = store.last_open_turn(event.session_id)
                if turn and turn.get("user_prompt") and turn.get("status") != "completed":
                    _enqueue_turn(
                        store,
                        config,
                        project=project,
                        session_id=event.session_id,
                        turn_id=turn["turn_id"],
                        user_prompt=turn["user_prompt"],
                        assistant_message=turn.get("assistant_message"),
                        source_at=turn.get("source_at"),
                    )
            store.mark_session(event.session_id, "ended_at")
            return 0

        if event.name == "PreCompact":
            if config.learn:
                store.add_checkpoint(event.session_id, event.turn_id, project["id"], "PreCompact", event.trigger or "")
            store.mark_session(event.session_id, "compact_at")
            return 0

        if event.name == "Interrupt":
            if config.learn:
                if event.turn_id:
                    store.save_turn(
                        event.session_id,
                        event.turn_id,
                        project["id"],
                        event.cwd,
                        status="interrupted",
                    )
                store.add_checkpoint(event.session_id, event.turn_id, project["id"], "Interrupt", "checkpoint-only")
            store.mark_session(event.session_id, "interrupted_at")
            return 0

        return 0
    except (CaptureError, IdentityError) as exc:
        if config:
            _log(config, event_name, "ignored", (time.perf_counter() - started) * 1000, type(exc).__name__)
        return 0
    except Exception as exc:
        if config:
            _log(
                config,
                event_name,
                "error",
                (time.perf_counter() - started) * 1000,
                f"{type(exc).__name__}: {exc}",
            )
        return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = list(sys.argv[1:] if argv is None else argv)
    event_name = args[0] if args else ""
    payload = read_stdin()
    if payload is None:
        return 0
    if not event_name:
        event_name = str(payload.get("hook_event_name") or "")
    return dispatch(event_name, payload)


if __name__ == "__main__":
    raise SystemExit(main())
