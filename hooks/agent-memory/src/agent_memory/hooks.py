"""Oturum içi bellek okuma ve bilinçli kayıt hatırlatması."""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

from .capture import (
    CaptureError,
    HookEvent,
    normalize_event,
    read_stdin,
)
from .config import Config, ensure_data_dirs, load_config
from .identity import IdentityError, resolve_project
from .masking import mask_text, normalize_ws
from .retrieval import build_context
from .store import Store, utc_now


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


def _remember_context(config: Config, event: HookEvent) -> str:
    if not config.learn or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,200}", event.session_id):
        return ""
    runner = Path(__file__).resolve().parents[2] / "bin" / "agent_memory.py"
    return (
        "[Agent Memory — bilinçli kayıt] Oturumun ana veya alt ajanı, yalnız kalıcı, "
        "doğrulanmış proje bilgisini ve açık kullanıcı kararlarını seçerek gerekli "
        "olduğunda bu görev tamamlanmadan kaydetsin. Sır, kişisel veri, geçici talimat, "
        "tek seferlik onay ve sohbet dökümü kaydetme. Global kapsam yalnız açık kullanıcı "
        "talimatıyla. Ek ajan/model başlatma. Kısa kaynak kanıtıyla stdin JSON gönder: "
        f'python3 -I -S "{runner}" remember --session-id {event.session_id} --json '
        '(alanlar: key, title, statement, kind, evidence, source; isteğe bağlı scope, replaces).'
        " Kayıt gerekmiyorsa işlem yapma."
    )


def _emit_context(
    store: Store,
    config: Config,
    project: dict[str, Any],
    event: HookEvent,
    prompt: str | None = None,
) -> None:
    reminder = _remember_context(config, event)
    context = build_context(
        store,
        config,
        project_id=project["id"],
        cwd=event.cwd,
        session_id=event.session_id,
        event=event.name,
        source=event.source,
        prompt=prompt,
        dry_run=event.raw.get("context_only") is True,
    )
    output = "\n\n".join(part for part in (reminder, context) if part)
    if output:
        _emit({"hookSpecificOutput": {"hookEventName": event.name, "additionalContext": output}})


def dispatch(event_name: str, payload: dict[str, Any]) -> int:
    started = time.perf_counter()
    config: Config | None = None
    try:
        config = load_config()
        if not config.exists or not config.is_enabled:
            return 0
        event = normalize_event(payload, event_name)
        metadata = payload.get("metadata")
        if payload.get("no_memory") or (isinstance(metadata, dict) and metadata.get("no_memory")):
            return 0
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
            store.touch_session(event.session_id, project["id"], event.cwd, "prompt")
            masked_prompt = normalize_ws(mask_text(event.prompt, max_chars=12000).text) if event.prompt else None
            _emit_context(store, config, project, event, masked_prompt)
            return 0

        if event.name == "Stop":
            _emit({"continue": True})
            return 0

        if event.name == "SessionEnd":
            store.mark_session(event.session_id, "ended_at")
        elif event.name == "PreCompact":
            store.mark_session(event.session_id, "compact_at")
        elif event.name == "Interrupt":
            store.mark_session(event.session_id, "interrupted_at")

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
                type(exc).__name__,
            )
        if os.environ.get("AGENT_MEMORY_REPORT_HOOK_WARNING") == "1":
            _emit({"hookSpecificOutput": {"warning": "Agent Memory context is unavailable."}})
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
