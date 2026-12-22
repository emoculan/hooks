#!/usr/bin/env python3
"""Codex Stop / UserPromptSubmit kancaları için bekleyen soru kapısı.

Asenkron soru kartı aracı turu bloklamaz. Bu kapı soruyu ilgili Codex
oturumuna (`CODEX_THREAD_ID`) bağlar, yanıt gelmeden kapanmaya çalışan ilk
`Stop` olayını bloklar ve aynı sohbette yeni kullanıcı mesajı geldiğinde
(`UserPromptSubmit`) kaydı temizler.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path


def codex_home() -> Path:
    value = os.environ.get("CODEX_HOME")
    if value:
        return Path(os.path.expandvars(os.path.expanduser(value))).resolve()
    return (Path.home() / ".codex").resolve()


def state_path(session_id: str) -> Path:
    filename = sha256(session_id.encode("utf-8")).hexdigest() + ".json"
    return codex_home() / "hooks" / "question-gate" / "sessions" / filename


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime) -> str:
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def load_state(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def save_state(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".pending-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def clear_state(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def is_expired(value: dict) -> bool:
    expires = value.get("expires_at")
    if not isinstance(expires, str):
        return False
    try:
        parsed = datetime.fromisoformat(expires.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed <= now_utc()


def read_hook_payload() -> dict:
    if sys.stdin.isatty():
        return {}
    try:
        raw = sys.stdin.read()
    except OSError:
        return {}
    if not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def hook_session_id(payload: dict) -> str:
    value = payload.get("session_id")
    return value.strip() if isinstance(value, str) else ""


def emit(value: dict) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def command_ask(args: argparse.Namespace) -> int:
    summary = (args.summary or "").strip()[:500]
    if not summary:
        print("question_gate: --summary boş olamaz", file=sys.stderr)
        return 2
    session_id = os.environ.get("CODEX_THREAD_ID", "").strip()
    if not session_id:
        print("question_gate: CODEX_THREAD_ID gerekli", file=sys.stderr)
        return 2
    path = state_path(session_id)
    created = now_utc()
    value = {
        "summary": summary,
        "created_at": iso(created),
        "expires_at": iso(created + timedelta(minutes=max(1, args.expires_minutes))),
        "attempts": 0,
    }
    save_state(path, value)
    emit({"pending": True, "state": str(path), "summary": summary})
    return 0


def command_clear(_args: argparse.Namespace) -> int:
    session_id = hook_session_id(read_hook_payload())
    if session_id:
        clear_state(state_path(session_id))
    return 0


def command_status(_args: argparse.Namespace) -> int:
    session_id = os.environ.get("CODEX_THREAD_ID", "").strip()
    if not session_id:
        print("question_gate: CODEX_THREAD_ID gerekli", file=sys.stderr)
        return 2
    path = state_path(session_id)
    value = load_state(path)
    if value is None:
        emit({"pending": False})
        return 0
    if is_expired(value):
        clear_state(path)
        emit({"pending": False, "expired": True})
        return 0
    emit({"pending": True, **value, "state": str(path)})
    return 0


def command_stop(_args: argparse.Namespace) -> int:
    payload = read_hook_payload()
    session_id = hook_session_id(payload)
    if not session_id:
        return 0
    path = state_path(session_id)
    value = load_state(path)
    if value is None:
        return 0
    if is_expired(value):
        clear_state(path)
        return 0
    attempts = int(value.get("attempts") or 0)
    stop_hook_active = bool(payload.get("stop_hook_active"))
    if stop_hook_active or attempts >= 1:
        # Stop döngüsü oluşturma. Kayıt bir sonraki kullanıcı mesajına kadar korunur.
        emit(
            {
                "systemMessage": (
                    "Soru kartı hâlâ yanıtsız. Tur kapatılıyor; lütfen soru kartını yanıtlayın."
                )
            }
        )
        return 0
    value["attempts"] = attempts + 1
    value["last_blocked_at"] = iso(now_utc())
    save_state(path, value)
    emit(
        {
            "decision": "block",
            "reason": (
                "Kullanıcı soru kartını yanıtlamadı. Tur cevap gelmeden kapatılmamalı. "
                "Kullanıcı yanıtı geldiğinde UserPromptSubmit hook'u bu kaydı temizler."
            ),
        }
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="question_gate")
    sub = parser.add_subparsers(dest="command", required=True)
    ask = sub.add_parser("ask", help="Soru kartı öncesi bekleyen soru kaydı yaz")
    ask.add_argument("--summary", required=True)
    ask.add_argument("--expires-minutes", type=int, default=1440)
    ask.set_defaults(func=command_ask)
    clear = sub.add_parser("clear", help="Bekleyen soru kaydını sil")
    clear.set_defaults(func=command_clear)
    status = sub.add_parser("status", help="Bekleyen soru durumunu göster")
    status.set_defaults(func=command_status)
    stop = sub.add_parser("stop", help="Stop hook'u için kapı")
    stop.set_defaults(func=command_stop)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
