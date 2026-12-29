#!/usr/bin/env python3
"""Prepare or explicitly apply a hook outcomes and graph context upgrade to an existing OpenChamber hook adapter.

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


# The local guard and project settings are intentionally outside these regions.
# Accept only reviewed versions of the publisher and the session tail.
CONTEXT = Path(__file__).with_name('openchamber-context.py.inc')
RESULTS = Path(__file__).with_name('openchamber-results.py.inc')
PRE_NOTICE_CONTEXT = 'aa70460fa555f82ceaa8b87e585eb4e93f0f71946bd5bdbb6f6fd2445fdeeb9f'
PRIOR_CONTEXT = {
    '7bd1ba6e4f258b5900621e2b932f5adbe45d517216addd755c789a2278391b22',
    '1e315afd1fe58f65f9e5c982b8bc2b80690f93eb15fdf7d2298926ebb8fefe7e',
}
CALL_CONTEXT = """        if db:
            db.close()
        try:
            prompt_event(group, p, row, data)
        finally:
            tmp = folder / 'next'
            tmp.write_text(json.dumps(data))
            tmp.replace(file)

"""


def prepare(source: str) -> str:
    fragment = ''.join(p.read_text(encoding='utf-8').rstrip() + '\n\n' for p in (CONTEXT, RESULTS))
    if source.count(fragment) == 1 and source.count(NOTICE_CONTEXT) == 1:
        for _, replacement in NOTICE_EDITS:
            if source.count(replacement) != 1:
                raise ValueError('Incomplete adapter notice upgrade; inspect before updating.')
        compile(source, 'openchamber-hook-adapter', 'exec')
        return source

    def section(first, last):
        if source.count(first) != 1 or source.count(last) != 1:
            raise ValueError('Unrecognized adapter structure. Inspect before updating.')
        start = source.index(first)
        end = source.index(last, start)
        return source[start:end]

    if 'def prompt_sources(' in source:
        publisher = section('# Prompt delivery is inserted', 'def acquire_lock(')
        if hashlib.sha256(publisher.encode()).hexdigest() != PRE_NOTICE_CONTEXT or source.count(CALL_CONTEXT) != 1:
            raise ValueError('Local delivery code differs from the reviewed versions.')
        tail = CALL_CONTEXT
    else:
        publisher = section('def publish_model_context(', 'def acquire_lock(')
        tail = section("        meta = parse_meta(row['metadata']) if row else {}", "if __name__=='__main__':")
        if hashlib.sha256((publisher + tail).encode()).hexdigest() not in PRIOR_CONTEXT:
            raise ValueError('Local delivery code differs from the reviewed versions.')
    updated = source.replace(publisher, fragment, 1).replace(tail, NOTICE_CONTEXT, 1)
    if 'class AdapterFailure(' not in source:
        updated = prepare_outcomes(updated)
    for original, replacement in NOTICE_EDITS:
        if updated.count(original) != 1:
            raise ValueError('Unrecognized adapter output; inspect before updating.')
        updated = updated.replace(original, replacement, 1)
    compile(updated, 'openchamber-hook-adapter', 'exec')
    return updated


NOTICE_CONTEXT = CALL_CONTEXT.replace(
    '            prompt_event(group, p, row, data)',
    "            code = prompt_event(group, p, row, data)\n"
    "            if group in HOOK_GROUPS:\n"
    "                return hook_notice(group, code)",
)

# Preserve machine-local guard logic and single-object stdout. The two
# PreToolUse responses already contain fields consumed by the permissions
# and model-context bridges; add the notice to those same objects.
NOTICE_EDITS = (
    ('def invoke(args, p, timeout=5, *, approvals=None, **env):',
     'def invoke(args, p, timeout=5, *, approvals=None, question_status=False, **env):'),
    ("    return decision.get('additionalContext') or out.get('systemMessage') or ''",
     "    if question_status:\n        return out.get('pending')\n"
     "    return decision.get('additionalContext') or out.get('systemMessage') or ''"),
    ("        print(json.dumps({'hookSpecificOutput':decision}))",
     """        code = 'approval_required' if decision.get('permissionDecision') == 'ask' else 'checked'
        decision['notice'] = hook_notice('guard', code)
        print(json.dumps({'hookSpecificOutput':decision}))
    else:
        return hook_notice('guard', 'checked')"""),
    ("            print(json.dumps({'hookSpecificOutput':{'hookEventName':'PreToolUse','additionalContext':ctx}},ensure_ascii=False))",
     """            print(json.dumps({'hookSpecificOutput':{'hookEventName':'PreToolUse','additionalContext':ctx,
                         'notice':hook_notice(group, 'prepared')}},ensure_ascii=False))
        else:
            return hook_notice(group, 'skipped')"""),
    ("    if event=='Stop' and group in ('memory','hindsight'): return",
     "    if event == 'Stop' and group == 'memory':\n        return hook_notice('memory', 'no_auto_save')"),
    ("    cwd = p.get('directory') or p.get('cwd')",
     """    if event == 'Stop' and group == 'hindsight':
        return hindsight_stop(p)
    cwd = p.get('directory') or p.get('cwd')"""),
    ("            return\n        db,row = session(sid,p['cwd'])",
     """            if group == 'memory':
                return hook_notice('memory', 'checked' if data.get('memory') else 'skipped')
            return
        db,row = session(sid,p['cwd'])"""),
    ("        return invoke([*PY,CODEX/'hooks/question_gate.py','clear' if event=='UserPromptSubmit' else 'stop'],p)",
     "        return question_notice(p)"),
    ("        dispatch(group,payload)\n        status='completed' if WORK_DONE else 'skipped'",
     """        notice = dispatch(group,payload)
        if notice is not None:
            print(json.dumps({'hookSpecificOutput': {'notice': notice}}))
        status='completed' if WORK_DONE else 'skipped'"""),
)


def prepare_outcomes(source: str) -> str:
    s=source
    def change(a,b):
        nonlocal s
        if s.count(a)!=1:
            raise ValueError('Adapter source differs from expected structure; review without applying.')
        s=s.replace(a,b,1)
    change('OPENCHAMBER_METADATA_WAIT_MARKER_SECONDS = 5\n','''OPENCHAMBER_METADATA_WAIT_MARKER_SECONDS = 5
AUDIT_LOG_MAX_BYTES = 256 * 1024
HOOK_GROUPS = {'guard', 'memory', 'question', 'graph', 'child', 'hindsight'}
HOOK_EVENTS = {'UserPromptSubmit','PreToolUse','PostToolUse','PermissionRequest','PreCompact','SessionStart','Interrupt','SessionEnd','Stop','ModelRequest','ModelResolve'}
WORK_DONE = False

class AdapterFailure(RuntimeError):
    def __init__(self, component, category):
        self.component = component
        self.category = category

def failure_category(error):
    if isinstance(error, AdapterFailure): return error.category
    if isinstance(error, (TimeoutError, subprocess.TimeoutExpired)): return 'timeout'
    if isinstance(error, sqlite3.Error): return 'database_error'
    if isinstance(error, OSError): return 'io_error'
    if isinstance(error, ValueError): return 'invalid_input'
    if isinstance(error, RuntimeError):
        return {'hook timed out':'timeout', 'invalid hook output':'invalid_output', 'hook failed':'command_failed'}.get(error.args[0] if error.args and isinstance(error.args[0], str) else '', 'runtime_error')
    return 'unexpected_error'

def write_audit(group, event, status, started, category=None):
    # Only fixed labels and elapsed time. Never record a payload, path or subprocess output.
    record = {'at':int(time.time()), 'group':group if group in HOOK_GROUPS else 'unknown',
              'event':event if isinstance(event, str) and event in HOOK_EVENTS else 'unknown',
              'status':status, 'durationMs':round((time.monotonic()-started)*1000)}
    if category: record['category']=category
    try:
        lock_fd=os.open(BASE/'runs.lock', os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW, 0o600)
        with os.fdopen(lock_fd,'a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            path=BASE/'runs.jsonl'
            if path.is_file() and path.stat().st_size >= AUDIT_LOG_MAX_BYTES:
                os.replace(path, BASE/'runs.previous.jsonl')
            fd=os.open(path, os.O_CREAT|os.O_WRONLY|os.O_APPEND|os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd,'a') as log:
                print(json.dumps(record,separators=(',',':')),file=log)
    except OSError:
        pass
''')
    change('def invoke(args, p, timeout=5, *, approvals=None, **env):\n    try:', 'def invoke(args, p, timeout=5, *, approvals=None, **env):\n    global WORK_DONE\n    WORK_DONE = True\n    try:')
    change("        if p.get('hook_event_name')=='PreToolUse':\n            print(decision.get('permissionDecisionReason') or 'Repo guard could not approve this operation.', file=sys.stderr)\n            raise SystemExit(2)\n        if r.returncode:","        if p.get('hook_event_name')=='PreToolUse' and (approvals is not None or any(value in ('deny','block','ask') for value in decisions)):\n            print(decision.get('permissionDecisionReason') or 'Repo guard could not approve this operation.', file=sys.stderr)\n            raise SystemExit(2)\n        if r.returncode:")
    change("def plugin_loaded():\n    try:\n        return (HOME/'.config/opencode/plugins/cbm-augment.ts').is_file()\n    except OSError:\n        return False\n\n",'')
    change("if __name__=='__main__':\n    group=sys.argv[1] if len(sys.argv)>1 else ''\n    try:\n        dispatch(group,json.load(sys.stdin))\n    except Exception as e:\n        if group=='guard':\n            print('Repo guard: input could not be verified.',file=sys.stderr)\n            sys.exit(2)\n        with (BASE/'errors.log').open('a') as log:\n            print(int(time.time()),group,type(e).__name__,file=log)\n", """if __name__=='__main__':
    group=sys.argv[1] if len(sys.argv)>1 else ''
    event=None
    started=time.monotonic()
    status='skipped'
    category=None
    try:
        payload=json.load(sys.stdin)
        event=payload.get('hook_event_name') if isinstance(payload,dict) else None
        dispatch(group,payload)
        status='completed' if WORK_DONE else 'skipped'
    except SystemExit as e:
        status='blocked' if e.code==2 else 'error'
        raise
    except Exception as e:
        category=failure_category(e)
        if group=='guard':
            status='blocked'
            print('Repo guard: input could not be verified.',file=sys.stderr)
            sys.exit(2)
        status='warning'
        component=e.component if isinstance(e,AdapterFailure) else group
        component=component if component in HOOK_GROUPS else 'unknown'
        try:
            with (BASE/'errors.log').open('a') as log:
                print(int(time.time()),group if group in HOOK_GROUPS else 'unknown',type(e).__name__,file=log)
        except OSError:
            pass
        print(json.dumps({'hookSpecificOutput':{'warning':f'Optional {component} hook failed ({category}).'}},ensure_ascii=False))
    finally:
        write_audit(group,event,status,started,category)
""")
    change("    decisions = (decision.get('permissionDecision'), decision.get('decision'), out.get('decision'))", "    if env.get('AGENT_MEMORY_REPORT_HOOK_WARNING')=='1' and decision.get('warning')=='Agent Memory context is unavailable.':\n        raise AdapterFailure('memory','context_unavailable')\n    if env.get('HINDSIGHT_REPORT_HOOK_WARNING')=='1' and decision.get('warning')=='Hindsight context is unavailable.':\n        raise AdapterFailure('hindsight','context_unavailable')\n    decisions = (decision.get('permissionDecision'), decision.get('decision'), out.get('decision'))")
    change("return invoke([NODE, HOME/'.local/share/hindsight/codex-hook.mjs'], scoped, 5)", "return invoke([NODE, HOME/'.local/share/hindsight/codex-hook.mjs'], scoped, 5,HINDSIGHT_REPORT_HOOK_WARNING='1')")
    change("if data.get('memory'): invoke([*PY,CODEX/'codex-agent-memory/bin/agent_memory_hook.py'],{k:p[k] for k in ('hook_event_name','session_id','cwd') if k in p})", "if data.get('memory'): invoke([*PY,CODEX/'codex-agent-memory/bin/agent_memory_hook.py'],{k:p[k] for k in ('hook_event_name','session_id','cwd') if k in p},AGENT_MEMORY_REPORT_HOOK_WARNING='1')")
    compile(s, 'openchamber-hook-adapter', 'exec')
    return s


def atomic_write(path: Path, contents: bytes, mode: int) -> None:
    fd, temporary = tempfile.mkstemp(prefix='.hook-outcomes-', dir=path.parent)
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
        if original == updated:
            print('Adapter is already current.')
            return 0
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        backup = adapter.with_name(f'{adapter.name}.hook-outcomes-backup-{stamp}')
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
