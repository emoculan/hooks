#!/usr/bin/env python3
"""Run adapter integration checks with a fresh private HOME, without external services."""
import argparse, fcntl, hashlib, importlib.util, json, shutil, sqlite3, subprocess, tempfile, time
from pathlib import Path

if not __debug__:
    raise RuntimeError("Run fixture assertions without Python optimization")

parser = argparse.ArgumentParser(description='Verify a reviewed adapter against disposable fixtures')
parser.add_argument('--adapter', type=Path, required=True, help='Read-only reviewed or already upgraded source')
parser.add_argument('--installer', type=Path, default=Path(__file__).resolve().parent.parent / 'install/prepare-openchamber-hook-outcomes.py')
parser.add_argument('--hooks-root', type=Path, default=Path(__file__).resolve().parents[2])
parser.add_argument('--agent-source', type=Path, help='Optional isolated Agent Memory package source directory')
parser.add_argument('--hindsight-source', type=Path, help='Optional isolated Hindsight wrapper source directory')
args = parser.parse_args()
spec = importlib.util.spec_from_file_location('adapter_upgrade', args.installer)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
prepared = module.prepare(args.adapter.read_text())
assert module.prepare(prepared) == prepared
try:
    module.prepare(prepared.replace('def publish_model_context(', 'def locally_changed_publisher(', 1))
except ValueError:
    pass
else:
    raise AssertionError('An unreviewed publisher must not be replaced')

with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    home = root / 'home'
    adapter_dir = home / '.config/openchamber/hooks-adapter'
    adapter_dir.mkdir(parents=True)
    project = root / 'project'
    project.mkdir()
    (adapter_dir / 'adapter.py').write_text(prepared)
    (adapter_dir / 'bootstrap.md').write_text('fixture-only')
    codex_hooks = home / '.codex/hooks'
    codex_hooks.mkdir(parents=True)
    for script_name in ('repo-guard.js', 'repo-guard-session.js', 'repo-guard-cleanup.js', 'repo-guard-scope.js'):
        shutil.copyfile(args.hooks_root / 'repo-guard' / script_name, codex_hooks / script_name)
    shutil.copyfile(args.hooks_root / 'question-gate/question_gate.py', codex_hooks / 'question_gate.py')
    memory_hook = home / '.codex/codex-agent-memory/bin/agent_memory_hook.py'
    memory_hook.parent.mkdir(parents=True)
    memory_hook.write_text('import json\nprint(json.dumps({"hookSpecificOutput":{"additionalContext":"fixture-memory"}}))\n')
    graph_hook = home / '.local/bin/codebase-memory-mcp'
    graph_hook.parent.mkdir(parents=True)
    graph_hook.write_text('#!/usr/bin/python3\nimport json,sys\np=json.load(sys.stdin)\nprint(json.dumps({"hookSpecificOutput":{"additionalContext":"fixture-graph-"+p["hook_event_name"]}}))\n')
    graph_hook.chmod(0o755)
    db = home / '.local/share/opencode/opencode.db'
    db.parent.mkdir(parents=True)
    with sqlite3.connect(db) as value:
        value.executescript('create table session_v2(id text,directory text,time_created integer,parent_id text,fork_session_id text,metadata text);create table session_message(id text,session_id text);')

    def create_session(session_id, meta, parent=None):
        with sqlite3.connect(db) as value:
            value.execute('insert into session_v2 values(?,?,?,?,?,?)', (session_id, str(project), int(time.time() * 1000), parent, None, json.dumps(meta)))
    env = {'HOME': str(home), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'CODEX_HOME': str(home / '.codex'), 'CODEX_THREAD_ID': 'question'}

    def run_hook(group, event, session_id='s', **fields):
        data = {'session_id': session_id, 'hook_event_name': event, 'cwd': str(project), 'directory': str(project), **fields}
        return subprocess.run(['/usr/bin/python3', '-I', '-S', str(adapter_dir / 'adapter.py'), group], input=json.dumps(data), capture_output=True, text=True, cwd=project, env=env, timeout=20)

    def read_context(session_id, message_id):
        return json.loads((adapter_dir / 'model-context' / (hashlib.sha256((session_id + '\x00' + message_id).encode()).hexdigest() + '.json')).read_text())

    def audit():
        return [json.loads(line) for line in (adapter_dir / 'runs.jsonl').read_text().splitlines()]
    create_session('s', {'openchamber': {}})
    assert run_hook('graph', 'SessionStart').returncode == 0
    assert run_hook('memory', 'UserPromptSubmit', prompt='fixture first', message_id='m').returncode == 0
    value = read_context('s', 'm')
    assert 'fixture-memory' in value['contexts'] and value['graphContexts'] == ['fixture-graph-SessionStart']
    print('PASS graph first prompt and memory context')
    create_session('child', {'openchamber': {'no_memory': True}}, 's')
    assert run_hook('memory', 'UserPromptSubmit', 'child', prompt='fixture child', message_id='m').returncode == 0
    value = read_context('child', 'm')
    assert value['graphContexts'] == ['fixture-graph-SubagentStart'] and 'fixture-memory' not in value['contexts']
    print('PASS child fallback with no_memory')
    memory_hook.write_text('raise RuntimeError("PRIVATE_TEST_SENTINEL")\n')
    create_session('warn', {'openchamber': {}})
    value = run_hook('memory', 'UserPromptSubmit', 'warn', prompt='PRIVATE_PROMPT', message_id='m')
    assert value.returncode == 0 and json.loads(value.stdout)['hookSpecificOutput']['warning'] == 'Optional memory hook failed (command_failed).'
    assert 'PRIVATE_' not in (adapter_dir / 'runs.jsonl').read_text() + value.stdout + value.stderr
    assert audit()[-1]['status'] == 'warning'
    assert read_context('warn', 'm')['graphContexts'] == ['fixture-graph-SessionStart']
    print('PASS memory failure preserves healthy graph and emits safe warning')
    create_session('private', {'openchamber': {'no_memory': True}})
    assert run_hook('memory', 'SessionStart', 'private').returncode == 0
    assert audit()[-1]['status'] == 'skipped'
    assert run_hook('memory', 'Stop', 'private').returncode == 0
    assert audit()[-1]['status'] == 'skipped'
    print('PASS explicit memory opt-out and Stop no-op')
    value = run_hook('guard', 'PreToolUse', tool_name='shell', tool_input={'command': 'echo harmless'})
    assert value.returncode == 0, value.stderr
    value = run_hook('guard', 'PreToolUse', tool_name='read', tool_input={'path': str(project / '.env')})
    assert value.returncode == 2
    assert audit()[-1]['status'] == 'blocked'
    print('PASS actual guard allow and reject without execution')
    with (adapter_dir / 'runs.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        start = time.monotonic()
        assert run_hook('guard', 'PreToolUse', tool_name='shell', tool_input={'command': 'echo harmless'}).returncode == 0
        assert run_hook('guard', 'PreToolUse', tool_name='read', tool_input={'path': str(project / '.env')}).returncode == 2
        assert run_hook('memory', 'UserPromptSubmit', 'warn', prompt='fixture retry', message_id='m2').returncode == 0
        assert time.monotonic() - start < 3
    print('PASS contended audit lock never stalls allowed, denied or optional hooks')
    memory_hook.write_text('import os,json\nassert os.environ.get("AGENT_MEMORY_REPORT_HOOK_WARNING")=="1"\nprint(json.dumps({"hookSpecificOutput":{"warning":"Agent Memory context is unavailable."}}))\n')
    create_session('soft', {'openchamber': {}})
    value = run_hook('memory', 'UserPromptSubmit', 'soft', prompt='fixture marker', message_id='m')
    assert value.returncode == 0 and json.loads(value.stdout)['hookSpecificOutput']['warning'] == 'Optional memory hook failed (context_unavailable).'
    assert read_context('soft', 'm')['graphContexts'] == ['fixture-graph-SessionStart']
    print('PASS opted-in Agent Memory marker preserves graph')
    hindsight_dir = home / '.local/share/hindsight'
    hindsight_dir.mkdir(parents=True)
    (hindsight_dir / 'new-sessions-since.txt').write_text('1')
    (hindsight_dir / 'codex-hook.mjs').write_text('if(process.env.HINDSIGHT_REPORT_HOOK_WARNING!=="1")process.exit(9); console.log(JSON.stringify({hookSpecificOutput:{warning:"Hindsight context is unavailable."}}));')
    create_session('hi', {'openchamber': {}})
    value = run_hook('hindsight', 'SessionStart', 'hi')
    assert value.returncode == 0 and json.loads(value.stdout)['hookSpecificOutput']['warning'] == 'Optional hindsight hook failed (context_unavailable).'
    print('PASS opted-in Hindsight marker is visible, no model context')
    if args.agent_source:
        real = args.agent_source
        dst = memory_hook.parent.parent / 'src/agent_memory'
        shutil.copytree(real, dst)
        memory_hook.write_text('import sys\nfrom pathlib import Path\nsys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))\nfrom agent_memory.hooks import main\nraise SystemExit(main())\n')
        cfg = home / '.codex/agent-memory'
        cfg.mkdir()
        (cfg / 'config.toml').write_text('invalid = [')
        create_session('real-memory', {'openchamber': {}})
        value = run_hook('memory', 'UserPromptSubmit', 'real-memory', prompt='fixture actual helper catch', message_id='m')
        assert value.returncode == 0 and json.loads(value.stdout)['hookSpecificOutput']['warning'] == 'Optional memory hook failed (context_unavailable).'
        assert read_context('real-memory', 'm')['graphContexts'] == ['fixture-graph-SessionStart']
        print('PASS actual copied Agent Memory internal catch through adapter')
    if args.hindsight_source:
        real = args.hindsight_source
        shutil.copytree(real, hindsight_dir, dirs_exist_ok=True)
        pre = root / 'fault.cjs'
        pre.write_text('const fs=require("node:fs");const read=fs.readFileSync;fs.readFileSync=function(source,...args){if(source===0)throw new Error("PRIVATE_FIXTURE");return read(source,...args)};require("node:module").syncBuiltinESMExports();')
        env['NODE_OPTIONS'] = '--require=' + str(pre)
        create_session('real-hi', {'openchamber': {}})
        value = run_hook('hindsight', 'SessionStart', 'real-hi')
        env.pop('NODE_OPTIONS')
        assert value.returncode == 0 and json.loads(value.stdout)['hookSpecificOutput']['warning'] == 'Optional hindsight hook failed (context_unavailable).'
        print('PASS actual copied Hindsight internal catch through adapter')
    subprocess.run(['/usr/bin/python3', '-I', '-S', str(codex_hooks / 'question_gate.py'), 'ask', '--summary', 'fixture question'], env=env, capture_output=True, text=True, check=True)
    marker = next((codex_hooks / 'question-gate/sessions').glob('*.json'))
    assert run_hook('question', 'Stop', 'question').returncode == 0
    assert json.loads(marker.read_text())['attempts'] == 1
    assert run_hook('question', 'UserPromptSubmit', 'question', prompt='fixture answer', message_id='m').returncode == 0
    assert not marker.exists()
    print('PASS actual question Stop observation and prompt clear')
