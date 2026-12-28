#!/usr/bin/env python3
"""Prepare or explicitly apply a narrow upgrade to an existing OpenChamber hook adapter.

The adapter is a machine-local file; its unrelated code and settings are kept as-is.
No transcript, runtime state, configuration or live service is read or changed.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def change_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise ValueError("Adapter source differs from the expected structure; review the existing code.")
    return source.replace(old, new, 1)


def splice(source: str, first: str, last: str, replacement: str) -> str:
    if source.count(first) != 1 or source.count(last) != 1:
        raise ValueError("Adapter source differs from the expected structure; review the existing code.")
    start = source.index(first)
    end = source.index(last, start)
    return source[:start] + replacement + source[end:]


def prepare(source: str) -> str:
    source = change_once(source, "TURN_RECORDS_LIMIT = 16\n", "")
    source = splice(source, "def answer(", "def digest(", "")
    source = splice(source, "def hindsight(", "def has_openchamber_namespace(", '''def hindsight(p):
    if p['hook_event_name'] not in ('SessionStart','UserPromptSubmit'): return ''
    scoped = {k:p[k] for k in ('hook_event_name','cwd','session_id','source','no_memory') if k in p}
    return invoke([NODE, HOME/'.local/share/hindsight/codex-hook.mjs'], scoped, 5)

''')
    source = change_once(source, "    if not isinstance(sid,str) or not sid: return\n    if group=='question':", '''    if event=='Stop' and group in ('memory','hindsight'): return
    if not isinstance(sid,str) or not sid: return
    if group=='question':''')
    source = splice(source, "        if event=='UserPromptSubmit' and group=='memory':", "        ctx=''", '''        # The existing model request carries its own context. Remove old transient digests;
        # no transcript or response is selected by this adapter.
        data.pop('turns',None)
        prompt = p.get('prompt')
        current_turn = bool(isinstance(p.get('message_id'),str) and p['message_id'] and
            isinstance(prompt,str) and prompt.strip() and not p.get('synthetic') and
            not prompt.startswith('<EXTREMELY_IMPORTANT>\\nYou have superpowers.'))
        if event=='UserPromptSubmit' and group=='memory':
            if not child and not data.get('forked') and not data.get('boot'):
                if not (isinstance(prompt,str) and prompt.startswith('<EXTREMELY_IMPORTANT>\\nYou have superpowers.')):
                    contexts.append((BASE/'bootstrap.md').read_text())
                data['boot']=True
        if event=='PreCompact': data.pop('boot',None)
        if db: db.close()
''')
    source = change_once(source,
        "elif group=='memory' and ok and (event!='Stop' or pair) and (event!='UserPromptSubmit' or current_turn):",
        "elif group=='memory' and ok and (event!='UserPromptSubmit' or current_turn):")
    source = change_once(source,
        "elif group=='hindsight' and ok and (event!='Stop' or pair) and (event!='UserPromptSubmit' or current_turn):",
        "elif group=='hindsight' and ok and event in ('SessionStart','UserPromptSubmit') and (event!='UserPromptSubmit' or current_turn):")
    source = change_once(source, "ctx=hindsight(p,pair[:2] if pair else None)", "ctx=hindsight(p)")
    source = change_once(source,
        "invoke([*PY,CODEX/'codex-agent-memory/bin/agent_memory_hook.py'],p)\n            return",
        "invoke([*PY,CODEX/'codex-agent-memory/bin/agent_memory_hook.py'],{k:p[k] for k in ('hook_event_name','session_id','cwd') if k in p})\n            return")
    source = change_once(source,
        "ctx=invoke([*PY,CODEX/'codex-agent-memory/bin/agent_memory_hook.py'],p)[:2500]",
        "scoped = {k:p[k] for k in ('hook_event_name','session_id','cwd','source','trigger') if k in p}\n                ctx=invoke([*PY,CODEX/'codex-agent-memory/bin/agent_memory_hook.py'],scoped)[:2500]")
    if any(marker in source for marker in ("def answer(", "turn.jsonl", "codex-stop-hook.js", "pair = answer(", "data['turns']=turns")):
        raise ValueError("Automatic transcript capture markers still present; review the adapter.")
    compile(source,"openchamber-memory-adapter","exec")
    return source


def atomic_write(path: Path, contents: bytes, mode: int) -> None:
    fd, temporary = tempfile.mkstemp(prefix='.memory-upgrade-', dir=path.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, 'wb') as output:
            output.write(contents)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adapter', type=Path, default=Path.home()/'.config/openchamber/hooks-adapter/adapter.py')
    parser.add_argument('--output', type=Path, help='Write a private staged copy without touching the adapter')
    parser.add_argument('--apply', action='store_true', help='Explicitly install the prepared change')
    parser.add_argument('--expected-sha256', help='Original adapter hash from a previously reviewed dry run')
    args = parser.parse_args()
    adapter = args.adapter.expanduser()
    if not adapter.is_file() or adapter.is_symlink():
        parser.error('adapter must be an existing regular file')
    if args.apply and args.output:
        parser.error('--output and --apply are mutually exclusive')
    original = adapter.read_bytes()
    old_hash = hashlib.sha256(original).hexdigest()
    updated = prepare(original.decode('utf-8')).encode('utf-8')
    new_hash = hashlib.sha256(updated).hexdigest()
    print('Original SHA256:', old_hash)
    print('Prepared SHA256:', new_hash)
    if args.output:
        output = args.output.expanduser()
        with output.open('xb') as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(updated)
        print('Staged copy written.')
    elif args.apply:
        if args.expected_sha256 != old_hash:
            parser.error('Original adapter hash is required and must match the reviewed dry run')
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        backup = adapter.with_name(f'{adapter.name}.memory-backup-{stamp}')
        mode = stat.S_IMODE(adapter.stat().st_mode)
        with backup.open('xb') as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(original)
        if adapter.read_bytes() != original:
            raise RuntimeError('Adapter changed concurrently; original adapter was left untouched.')
        atomic_write(adapter, updated, mode)
        if adapter.read_bytes() != updated:
            raise RuntimeError(f'Adapter post-write hash mismatch; inspect backup {backup} before restoration.')
        print('Backup:', backup)
        print('Prepared adapter installed.')
    else:
        print('Dry run; adapter unchanged.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
