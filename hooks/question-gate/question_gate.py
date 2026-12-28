#!/usr/bin/env python3
"""Keep a Codex turn open until its pending question card is answered."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import re
from pathlib import Path
import sys
import tempfile
from typing import BinaryIO, Iterator


def digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def codex_home() -> Path:
    value = os.environ.get("CODEX_HOME")
    if value:
        return Path(os.path.expandvars(os.path.expanduser(value))).resolve()
    return (Path.home() / ".codex").resolve()


def state_path(session: str) -> Path:
    return codex_home() / "hooks" / "question-gate" / "sessions" / (digest(session) + ".json")


@contextmanager
def session_lock(path: Path):
    # A concurrent Stop must never put an already answered card back on disk.
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            # Closing the handle releases the POSIX lock.


def save(path: Path, value: dict) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, UnicodeError):
        return {}
    return data if isinstance(data, dict) else {}


def emit(**fields) -> None:
    print(json.dumps(fields, ensure_ascii=False), flush=True)


def title_key(title: str) -> str:
    return digest(" ".join(title.split()))


# Codex stores native card replies inside the existing turn. Generic tool output
# (including the outer exec/wait result) is untrusted and must never open the gate.
def transcript(session_id: str, hint: str | None) -> Path | None:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", session_id):
        return None
    root = codex_home() / "sessions"
    pattern = f"rollout-*-{session_id}.jsonl"
    if hint:
        path = Path(hint).resolve()
        if path.is_relative_to(root) and path.match(pattern) and path.is_file():
            return path
        return None
    paths = list(root.glob(f"*/*/*/{pattern}"))
    if len(paths) == 1 and paths[0].resolve().is_relative_to(root):
        return paths[0]
    return None


def records(stream: BinaryIO) -> Iterator[dict]:
    # Skip large tool results and incomplete JSONL writes without buffering the log.
    limit = 1024 * 1024
    while line := stream.readline(limit):
        if not line.endswith(b"\n"):
            while line and not line.endswith(b"\n"):
                line = stream.readline(limit)
            continue
        if not any(key in line for key in (b'"turn_id"', b'"function_call"', b'"message"')):
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(record, dict) and isinstance(record.get("payload"), dict):
            yield record


def matches_session(stream: BinaryIO, session_id: str) -> bool:
    try:
        header = json.loads(stream.readline(1024 * 1024))
    except (ValueError, RecursionError):
        return False
    if not isinstance(header, dict) or header.get("type") != "session_meta":
        return False
    meta = header.get("payload")
    if not isinstance(meta, dict):
        return False
    ids = [meta[key] for key in ("id", "session_id") if key in meta]
    return bool(ids) and all(value == session_id for value in ids)


def question_cursor(session_id: str) -> dict | None:
    try:
        path = transcript(session_id, None)
        if not path:
            return None
        with path.open("rb") as stream:
            if not matches_session(stream, session_id):
                return None
            stat = os.fstat(stream.fileno())
            stream.seek(max(0, stat.st_size - 256 * 1024))
            turn_id = None
            for row in records(stream):
                item = row["payload"]
                if item.get("thread_id", session_id) != session_id:
                    continue
                if (row.get("type") in ("turn_context", "token_usage_record") or
                        (row.get("type") == "event_msg" and item.get("type") in
                         ("task_started", "item_completed"))):
                    turn_id = item.get("turn_id") or turn_id
            return {"inode": stat.st_ino, "offset": stat.st_size, "turn_id": turn_id}
    except (OSError, ValueError):
        return None


def reply_key(prompt: str, keys: list[str]) -> str | None:
    """Match a complete Codex card reply, never an unrelated user prompt."""
    start = "<send_user_message_question_reply>"
    end = "</send_user_message_question_reply>"
    if not isinstance(prompt, str):
        return None
    prompt = prompt.strip()
    if not (prompt.startswith(start) and prompt.endswith(end)):
        return None
    try:
        rows = json.loads(prompt[len(start):-len(end)])
        if not isinstance(rows, list) or len(rows) != (len(keys) or 1):
            return None
        indices = set()
        call = None
        for row in rows:
            if not isinstance(row, dict):
                return None
            extracted = json.loads(row["questionItemId"])
            if not isinstance(extracted, list) or len(extracted) != 3:
                return None
            tool, item_call, index = extracted
            if tool != "request_user_input_async" or not isinstance(item_call, str) or not item_call.strip():
                return None
            if call is not None and item_call != call:
                return None
            if type(index) is not int or not 0 <= index < len(rows) or index in indices:
                return None
            if not isinstance(row["answer"], str) or not row["answer"].strip():
                return None
            if keys and (not isinstance(row["question"], str) or title_key(row["question"]) != keys[index]):
                return None
            call = item_call
            indices.add(index)
        return digest(call)
    except (KeyError, ValueError, TypeError, RecursionError):
        return None


def call_titles(item: dict) -> list[str]:
    """Only a native async call can establish the IDs of its later replies."""
    if item.get("name") != "request_user_input_async":
        return []
    try:
        args = json.loads(item["arguments"])
        titles = [q["title"] for q in args["questions"]]
        if 1 <= len(titles) <= 3 and all(isinstance(t, str) and t.strip() for t in titles):
            return [title_key(t) for t in titles]
    except (ValueError, TypeError, KeyError, RecursionError):
        pass
    return []


def native_answer(item: dict, turn_id: str, keys: list[str]) -> bool:
    if not turn_id or item.get("type") != "verified_answer" or item.get("turn_id") != turn_id:
        return False
    questions = item.get("questions")
    if not isinstance(questions, list) or not 1 <= len(questions) <= 3:
        return False
    if keys and len(keys) != len(questions):
        return False
    for i, question in enumerate(questions):
        if not isinstance(question, dict):
            return False
        title = question.get("question")
        answer = question.get("answer")
        if not isinstance(title, str) or not title.strip() or not isinstance(answer, str) or not answer.strip():
            return False
        # Codex appends the choices on a new line.
        if keys and keys[i] not in (title_key(title), title_key(title.rsplit("\n", 1)[0])):
            return False
    return True


def scan_answers(stream: BinaryIO, session: str, card: dict, payload: dict) -> str | None:
    cursor = card.get("cursor") or {}
    created = datetime.fromisoformat(card["created_at"])
    turn = cursor.get("turn_id") or payload.get("turn_id")
    keys = card.get("question_keys", [])
    call = None
    for row in records(stream):
        item = row["payload"]
        if item.get("thread_id", session) != session or item.get("session_id", session) != session:
            continue
        try:
            stamp = datetime.fromisoformat(row["timestamp"])
            if stamp < created or (not cursor and stamp == created):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        call_id = item.get("call_id")
        if row.get("type") == "retained_context":
            if (not call and payload.get("turn_id") in (None, turn)
                    and isinstance(call_id, str) and call_id.strip() and native_answer(item, turn, keys)):
                return digest(call_id)
        elif row.get("type") == "response_item":
            if not call and item.get("type") == "function_call" and isinstance(call_id, str) and call_id.strip():
                titles = call_titles(item)
                if titles and (not keys or keys == titles):
                    call = digest(call_id)
                    keys = titles
            elif call and item.get("type") == "message" and item.get("role") == "user":
                content = item.get("content")
                if not isinstance(content, list):
                    continue
                for part in content:
                    if (isinstance(part, dict) and part.get("type") == "input_text"
                            and reply_key(part.get("text"), keys) == call):
                        return call
    # UserPromptSubmit can run before the user message is flushed to disk.
    if call and reply_key(payload.get("prompt"), keys) == call:
        return call
    return None


def answer_receipt(session: str, card: dict, payload: dict) -> str | None:
    cursor = card.get("cursor")
    try:
        path = transcript(session, payload.get("transcript_path"))
        if path and card.get("created_at"):
            with path.open("rb") as stream:
                if not matches_session(stream, session):
                    return None
                if cursor:
                    stat = os.fstat(stream.fileno())
                    if stat.st_ino != cursor["inode"] or stat.st_size < cursor["offset"]:
                        return None
                    stream.seek(cursor["offset"])
                return scan_answers(stream, session, card, payload)
    except (OSError, KeyError, ValueError, TypeError, OverflowError):
        return None
    if cursor or payload.get("transcript_path"):
        return None
    # Older markers and clients with transcript storage disabled.
    return reply_key(payload.get("prompt"), card.get("question_keys", []))


def adapter_prompt(payload: dict) -> bool:
    # The OpenChamber adapter forwards its own prompt event, with a message ID
    # and project directory. Its question cards already wait for the user.
    return (bool(payload.get("directory")) and payload.get("cwd") == payload["directory"]
            and bool(payload.get("message_id")) and not payload.get("synthetic")
            and isinstance(payload.get("prompt"), str) and bool(payload["prompt"].strip()))


def handle(args: argparse.Namespace, path: Path, payload: dict, session: str) -> int:
    card = read(path)
    if card and args.command != "cancel":
        key = answer_receipt(session, card, payload)
        receipt = path.with_suffix(".receipt")
        prior = read(receipt) if key else {}
        if key and (key != prior.get("last") or (card.get("card_id") and prior.get("card_id") == card["card_id"])):
            save(receipt, {"last": key, "card_id": card.get("card_id")})
            path.unlink()
            card = {}
        elif args.command == "clear" and not card.get("cursor") and adapter_prompt(payload):
            path.unlink()
            card = {}

    if args.command == "ask":
        if card:
            raise ValueError("Bu sohbette zaten bir soru bekliyor. Mevcut kartın yanıtını bekle.")
        if not args.summary.strip() or len(args.question) > 3 or any(not q.strip() for q in args.question):
            raise ValueError("Kısa bir özet ve en fazla üç boş olmayan soru gerekli.")
        card = {
            "card_id": os.urandom(16).hex(),
            "summary": args.summary.strip()[:500],
            "question_keys": [title_key(q) for q in args.question],
            "created_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "cursor": question_cursor(session),
            "attempts": 0,
        }
        save(path, card)

    if args.command in ("ask", "status"):
        if card and not card.get("card_id"):
            card["card_id"] = os.urandom(16).hex()
            save(path, card)
        if card:
            emit(pending=True, state=str(path), card_id=card["card_id"],
                 count=len(card.get("question_keys", [])) or 1, summary=card.get("summary", ""),
                 attempts=card.get("attempts", 0))
        else:
            emit(pending=False)
    elif args.command == "cancel":
        if not card or card.get("card_id") != args.card_id:
            raise ValueError("Bu kimlikle bekleyen kart yok.")
        path.unlink()
        emit(pending=False, outcome=args.reason)
    elif card and args.command == "stop":
        attempts = card.get("attempts")
        card["attempts"] = attempts + 1 if isinstance(attempts, int) else 1
        save(path, card)
        emit(decision="block", reason=(
            "Soru kartı için yanıt bekleniyor. Aynı soruyu tekrar sorma. Boş sonuç onay sayılmaz. "
            "Bağımsız işler bitince kullanıcı girdisini clock.sleep ile süre sınırı olmadan bekle. "
            "Yanıt gelene kadar turu kapatma ve tekrar uyarı yazma."
        ))
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="strict" if stream is sys.stdin else "replace")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(prog="question_gate")
    sub = parser.add_subparsers(dest="command", required=True)
    ask = sub.add_parser("ask", help="Soru kartını göndermeden önce kaydet")
    ask.add_argument("--summary", required=True)
    ask.add_argument("--question", action="append", default=[], help="Karttaki soru başlığı, her soru için tekrarla")
    # Old launchers pass this flag. Elapsed time can never answer a card.
    ask.add_argument("--expires-minutes", type=int, help=argparse.SUPPRESS)
    sub.add_parser("clear", help="UserPromptSubmit ile gelen kart yanıtını işle")
    sub.add_parser("stop", help="Yanıt beklenen turu açık tut")
    sub.add_parser("status", help="Bu sohbetin bekleyen kartını göster")
    cancel = sub.add_parser("cancel", help="Açılamayan veya kullanıcı tarafından iptal edilen kart")
    cancel.add_argument("--card-id", required=True)
    cancel.add_argument("--reason", choices=("tool-failed", "user-cancelled"), required=True)
    args = parser.parse_args(argv)
    payload = {}
    event = {"clear": "UserPromptSubmit", "stop": "Stop"}.get(args.command)
    if event:
        try:
            payload = json.load(sys.stdin) if not sys.stdin.isatty() else {}
        except (OSError, ValueError, RecursionError):
            return 0
        if not isinstance(payload, dict) or payload.get("hook_event_name", event) != event:
            return 0
        session = payload.get("session_id")
        if not isinstance(session, str) or not session.strip():
            return 0
    else:
        session = os.environ.get("CODEX_THREAD_ID", "")
        if not session.strip():
            parser.error("CODEX_THREAD_ID gerekli")
    path = state_path(session.strip())
    if args.command != "ask" and not path.exists():
        if args.command == "cancel":
            parser.error("Bu kimlikle bekleyen kart yok.")
        if args.command == "status":
            emit(pending=False)
        return 0
    try:
        with session_lock(path):
            return handle(args, path, payload, session.strip())
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
