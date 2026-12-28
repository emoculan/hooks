"""Behavior checks for a local OpenChamber adapter in disposable sessions.

Pass --adapter with an explicit source path, or place this file next to adapter.py.
Only synthetic prompts, helper processes, state and SQLite fixtures are used.
"""
import argparse
import sys
import contextlib
import fcntl
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

parser = argparse.ArgumentParser(add_help=False)
parser.add_argument('--adapter', type=Path, default=Path(__file__).with_name('adapter.py'))
options, rest = parser.parse_known_args()
ADAPTER = options.adapter.resolve(strict=True)
REAL_RUN = subprocess.run

spec = importlib.util.spec_from_file_location('adapter_under_test', ADAPTER)
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)

CUTOFF = 1796936190676


class AdapterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.base = self.root / 'base'
        self.local = self.root / 'protected-project'
        self.codex = self.home / '.codex'
        self.proj = self.root / 'project'
        for d in (self.base, self.local / '.git' / 'worktrees', self.codex,
                  self.proj,
                  self.home / '.local' / 'share' / 'hindsight'):
            d.mkdir(parents=True, exist_ok=True)
        (self.base / 'bootstrap.md').write_text(
            '<EXTREMELY_IMPORTANT>\nYou have superpowers.\nBOOTSTRAP-CONTENT')
        shutil.copyfile(ADAPTER, self.base / 'adapter.py')
        (self.home / '.local' / 'share' / 'hindsight' / 'new-sessions-since.txt').write_text('1')
        self.db = self.home / 'opencode.db'
        conn = sqlite3.connect(self.db)
        conn.executescript('''
            create table session_v2 (
                id text, directory text, time_created integer,
                parent_id text, fork_session_id text, metadata text);
            create table session_message (
                id text, session_id text, seq integer, type text, data text);
            create table session_part (
                message_id text, type text, data text, ordinal integer);
        ''')
        conn.commit()
        conn.close()

        self.orig = {k: getattr(adapter, k) for k in
                     ('HOME', 'BASE', 'CODEX', 'LOCAL', 'GUARD', 'NODE', 'GRAPH', 'DB')}
        adapter.HOME = self.home
        adapter.BASE = self.base
        adapter.CODEX = self.codex
        adapter.LOCAL = self.local
        adapter.GUARD = self.codex / 'hooks' / 'repo-guard.js'
        adapter.NODE = '/usr/bin/node'
        adapter.GRAPH = self.home / '.local' / 'bin' / 'codebase-memory-mcp'
        adapter.DB = self.db

        self.calls = []
        self.responder = None
        self.orig_run = adapter.subprocess.run

        def fake_run(args, **kw):
            payload = json.loads(kw.get('input') or '{}')
            self.calls.append((list(args), payload, dict(kw.get('env') or {}),
                               kw.get('timeout')))
            result = self.responder(args, payload, kw) if self.responder else None
            if isinstance(result, Exception):
                raise result
            code, out = 0, ''
            if isinstance(result, str):
                out = result
            elif isinstance(result, dict):
                out = json.dumps(result)
            elif isinstance(result, tuple):
                code, out = result
                if isinstance(out, (dict, list)):
                    out = json.dumps(out)
            return subprocess.CompletedProcess(args, code, out, '')

        adapter.subprocess.run = fake_run

    def tearDown(self):
        adapter.subprocess.run = self.orig_run
        for k, v in self.orig.items():
            setattr(adapter, k, v)
        self.tmp.cleanup()

    def add_session(self, sid, directory, **kw):
        metadata = kw.pop('metadata', {'openchamber': {}})
        if isinstance(metadata, dict):
            metadata = json.dumps(metadata)
        conn = sqlite3.connect(self.db)
        conn.execute('insert into session_v2 values (?,?,?,?,?,?)',
                     (sid, str(directory), kw.pop('time_created', CUTOFF),
                      kw.pop('parent_id', None), kw.pop('fork_session_id', None), metadata))
        conn.commit()
        conn.close()

    def add_turn(self, sid, user_id, user_text, user_seq, assistant_id,
                 assistant_text, assistant_seq, finish='stop'):
        conn = sqlite3.connect(self.db)
        conn.execute('insert into session_message values (?,?,?,?,?)',
                     (user_id, sid, user_seq, 'user', json.dumps({'text': user_text})))
        conn.execute('insert into session_message values (?,?,?,?,?)',
                     (assistant_id, sid, assistant_seq, 'assistant', json.dumps({'finish': finish})))
        conn.execute('insert into session_part values (?,?,?,?)',
                     (assistant_id, 'text', json.dumps({'text': assistant_text}), 0))
        conn.commit()
        conn.close()

    def model_context_path(self, sid, mid):
        return adapter.BASE / 'model-context' / (adapter.digest(sid + '\0' + mid) + '.json')

    def read_model_context(self, sid, mid):
        return json.loads(self.model_context_path(sid, mid).read_text(encoding='utf-8'))

    def default_responder(self, args, payload, kw):
        text = ' '.join(map(str, args))
        if any(str(x) == str(adapter.GUARD) for x in args):
            if 'session' in args:
                return {'systemMessage': 'GUARD-SESSION'}
            decision = getattr(self, 'decision', 'allow')
            return {'hookSpecificOutput': {
                'permissionDecision': decision,
                'permissionDecisionReason': 'needs ' + decision}}
        if 'agent_memory_hook.py' in text:
            return {'systemMessage': 'MEM'}
        if 'codex-hook.mjs' in text:
            return {'systemMessage': 'HIND'}
        if 'codebase-memory-mcp' in text:
            return {'hookSpecificOutput': {'additionalContext': 'GRAPH'}}
        return {}

    def run_dispatch(self, group, payload):
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                adapter.dispatch(group, payload)
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def test_project_worktree_and_hidden_characters(self):
        wt = self.root / 'worktree'
        wt.mkdir()
        (wt / '.git').write_text(f'gitdir: {self.local}/.git/worktrees/wt\u200b\n')
        self.assertTrue(adapter.project(wt))
        self.assertTrue(adapter.project(self.local / 'src' / 'file.py'))
        outside = self.root / 'outside'
        outside.mkdir()
        self.assertFalse(adapter.project(outside))
        (outside / '.git').write_text(f'gitdir: {outside}/other/worktrees/wt\n')
        self.assertFalse(adapter.project(outside))

    def test_guard_requires_repo_consent(self):
        self.responder = self.default_responder
        self.decision = 'allow'
        for command in ('git commit -m test', 'git merge topic', 'git cherry-pick abc',
                        'git rebase main', 'git pull', 'git push', 'git -C . push origin topic',
                        'gh workflow run build', 'gh issue close 3', 'gh release create v1',
                        'gh repo sync', 'gh pr merge 1', 'git status && git push'):
            with self.subTest(command=command):
                code, out, err = self.run_dispatch('guard', {'hook_event_name':'PreToolUse',
                    'tool_name':'shell', 'tool_input':{'command':command}, 'cwd':str(self.proj), 'session_id':'s1'})
                self.assertEqual(code, 0, err)
                self.assertIn('"ask"', out)

    def test_guard_propagates_ask_and_preserves_hard_deny(self):
        self.responder = self.default_responder
        payload = {'hook_event_name': 'PreToolUse', 'tool_name': 'Bash',
                   'tool_input': {'command': 'ls'}, 'cwd': str(self.proj),
                   'session_id': 's1'}
        self.decision = 'ask'
        code, out, err = self.run_dispatch('guard', dict(payload))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['hookSpecificOutput']['permissionDecision'], 'ask')
        self.decision = 'deny'
        code, out, err = self.run_dispatch('guard', dict(payload))
        self.assertEqual(code, 2)
        self.assertIn('needs deny', err)
        self.decision = 'allow'
        code, out, err = self.run_dispatch('guard', dict(payload))
        self.assertEqual(code, 0)
        self.assertEqual(err, '')

    def test_guard_session_start_top_level_child_and_unrelated_event(self):
        self.responder = self.default_responder
        sid = 'top'
        self.add_session(sid, self.proj)
        self.calls.clear()
        code, out, err = self.run_dispatch('guard', {
            'hook_event_name': 'SessionStart', 'session_id': sid,
            'cwd': str(self.proj)})
        self.assertEqual(code, 0)
        self.assertEqual(err, '')
        sess = [c for c in self.calls if 'session' in c[0]]
        self.assertEqual(len(sess), 1)
        self.assertEqual([str(x) for x in sess[0][0]],
                         [str(adapter.NODE), str(adapter.GUARD), 'session'])
        state_path = adapter.BASE / 'state' / adapter.digest(sid + '\0' + str(self.proj)) / 'state.json'
        state = json.loads(state_path.read_text())
        self.assertEqual(state.get('guardContext'), 'GUARD-SESSION')

        self.add_session('child', self.proj, parent_id=sid)
        self.calls.clear()
        code, out, err = self.run_dispatch('guard', {
            'hook_event_name': 'SessionStart', 'session_id': 'child',
            'cwd': str(self.proj)})
        self.assertEqual(code, 0)
        self.assertFalse(any('session' in c[0] for c in self.calls))

        with self.assertRaises(ValueError):
            adapter.dispatch('guard', {
                'hook_event_name': 'Stop', 'session_id': sid,
                'cwd': str(self.proj), 'tool_name': 'Bash',
                'tool_input': {'command': 'ls'}})

    def test_invalid_guard_input_exit_2_cli(self):
        script = str(self.base / 'adapter.py')
        cases = [
            '{invalid',
            json.dumps({'hook_event_name': 'Stop', 'tool_name': 'Bash',
                        'tool_input': {'command': 'ls'}, 'cwd': str(self.proj)}),
            json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'Bash',
                        'tool_input': {'command': 123}, 'cwd': str(self.proj)}),
            json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'read',
                        'tool_input': {}, 'cwd': str(self.proj)}),
        ]
        for body in cases:
            r = REAL_RUN(['/usr/bin/python3', script, 'guard'], input=body,
                         text=True, capture_output=True, cwd=self.root, timeout=10,
                         env={'PATH': '/usr/bin:/bin', 'HOME': str(self.home)})
            self.assertEqual(r.returncode, 2, (body, r.stderr))
            self.assertIn('Repo guard', r.stderr)

    def test_session_isolation_and_eligibility_filters(self):
        a, b = self.root / 'a', self.root / 'b'
        a.mkdir()
        b.mkdir()
        self.add_session('normal', a)
        db, row = adapter.session('normal', b)
        self.assertIsNone(row)
        db.close()
        db, row = adapter.session('normal', a)
        self.assertIsNotNone(row)
        db.close()

        self.assertTrue(adapter.eligible(row, {'metadata': {'openchamber': {}}}))
        self.assertFalse(adapter.eligible(row, {'metadata': {'openchamber': {}}, 'no_memory': True}))
        self.assertFalse(adapter.eligible(row, {'metadata': {'openchamber': {}, 'no_memory': True}}))
        self.assertFalse(adapter.eligible(row, {'metadata': {'openchamber': {}}, 'parent_id': 'p'}))
        self.assertFalse(adapter.eligible(row, {'metadata': {'openchamber': {}}, 'fork_session_id': 'f'}))

        cases = [
            ('nm', a, {'metadata': {'openchamber': {}, 'no_memory': True}}, {}),
            ('child', a, {'parent_id': 'p'}, {}),
            ('fork', a, {'fork_session_id': 'f'}, {}),
            ('pchild', a, {}, {'parent_id': 'p'}),
            ('pfork', a, {}, {'fork_session_id': 'f'}),
            ('old', a, {'time_created': CUTOFF - 1}, {}),
            ('plain', a, {'metadata': {}}, {}),
        ]
        self.responder = self.default_responder
        self.add_session('normal2', a)
        for sid, directory, row_kw, p_extra in cases:
            self.add_session(sid, directory, **row_kw)
            self.calls.clear()
            p = {'hook_event_name': 'UserPromptSubmit', 'session_id': sid,
                 'cwd': str(directory), 'prompt': 'hello ' + sid, 'message_id': 'm-' + sid,
                 **p_extra}
            code, out, err = self.run_dispatch('memory', p)
            self.assertEqual(code, 0, sid)
            self.assertEqual(out, '', sid)
            self.assertEqual(err, '', sid)
            self.assertFalse(any('agent_memory_hook.py' in ' '.join(map(str, c[0]))
                                 for c in self.calls), sid)
            state = json.loads((adapter.BASE / 'state' / adapter.digest(sid + '\0' + str(directory))
                                / 'state.json').read_text())
            self.assertNotIn('turn', state, sid)
            self.assertNotIn('turns', state, sid)
            ctx_path = self.model_context_path(sid, 'm-' + sid)
            if sid in ('child', 'fork', 'pchild', 'pfork'):
                self.assertEqual(self.read_model_context(sid, 'm-' + sid)['contexts'], ['GRAPH'], sid)
            else:
                self.assertIn('BOOTSTRAP-CONTENT', ctx_path.read_text(encoding='utf-8'), sid)

        self.calls.clear()
        p = {'hook_event_name': 'UserPromptSubmit', 'session_id': 'normal2',
             'cwd': str(a), 'prompt': 'hello normal', 'message_id': 'm-normal'}
        code, out, err = self.run_dispatch('memory', p)
        self.assertEqual(code, 0)
        self.assertEqual(out, '')
        self.assertEqual(err, '')
        ctx = self.read_model_context('normal2', 'm-normal')
        self.assertTrue(any('BOOTSTRAP-CONTENT' in c for c in ctx['contexts']))
        self.assertTrue(any('agent_memory_hook.py' in ' '.join(map(str, c[0]))
                            for c in self.calls))

    def test_new_session_openchamber_metadata_arriving_late_is_waited_for(self):
        self.responder = self.default_responder
        for event, group, sid in (
            ('UserPromptSubmit', 'memory', 'race-prompt'),
            ('SessionStart', 'memory', 'race-start'),
        ):
            self.add_session(
                sid,
                self.proj,
                time_created=int(time.time() * 1000),
                metadata={'permissions': {'mode': 'safety'}},
            )
            payload = {
                'hook_event_name': event,
                'session_id': sid,
                'cwd': str(self.proj),
                'directory': str(self.proj),
            }
            if event == 'UserPromptSubmit':
                payload.update(prompt='hello race', message_id='m-race')

            def update_metadata(session_id=sid):
                time.sleep(0.12)
                conn = sqlite3.connect(self.db)
                conn.execute(
                    'update session_v2 set metadata=? where id=?',
                    (json.dumps({'permissions': {'mode': 'safety'}, 'openchamber': {}}), session_id),
                )
                conn.commit()
                conn.close()

            thread = threading.Thread(target=update_metadata, daemon=True)
            thread.start()
            code, out, err = self.run_dispatch(group, payload)
            thread.join(timeout=2)
            self.assertEqual((code, out, err), (0, '', ''), sid)
            self.assertTrue(
                any('agent_memory_hook.py' in ' '.join(map(str, call[0])) for call in self.calls),
                sid,
            )
            state = json.loads(
                (adapter.BASE / 'state' / adapter.digest(sid + '\0' + str(self.proj)) / 'state.json').read_text()
            )
            if event == 'UserPromptSubmit':
                self.assertTrue(state.get('memory'), sid)
                self.assertNotIn('turns', state, sid)
                ctx = self.read_model_context(sid, 'm-race')
                self.assertIn('MEM', ctx['contexts'])
            else:
                self.assertEqual(state.get('memoryContext'), 'MEM', sid)

    def test_fresh_plain_session_stays_ineligible_and_wait_is_bounded(self):
        self.responder = self.default_responder
        sid = 'fresh-plain'
        self.add_session(sid, self.proj, time_created=int(time.time() * 1000), metadata={})
        start = time.monotonic()
        code, out, err = self.run_dispatch('memory', {
            'hook_event_name': 'UserPromptSubmit',
            'session_id': sid,
            'cwd': str(self.proj),
            'directory': str(self.proj),
            'prompt': 'hello plain',
            'message_id': 'm-plain',
        })
        elapsed = time.monotonic() - start
        self.assertEqual((code, out, err), (0, '', ''))
        self.assertLess(elapsed, 2.0)
        self.assertFalse(any('agent_memory_hook.py' in ' '.join(map(str, call[0])) for call in self.calls))
        state = json.loads(
            (adapter.BASE / 'state' / adapter.digest(sid + '\0' + str(self.proj)) / 'state.json').read_text()
        )
        self.assertNotIn('turns', state)
        self.assertNotIn('memory', state)

    def test_graph_pre_tool_use_native_context(self):
        self.responder = self.default_responder
        code, out, err = self.run_dispatch('graph', {
            'hook_event_name': 'PreToolUse', 'session_id': 's',
            'cwd': str(self.proj), 'tool_name': 'Bash',
            'tool_input': {'command': 'ls'}})
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data['hookSpecificOutput']['hookEventName'], 'PreToolUse')
        self.assertEqual(data['hookSpecificOutput']['additionalContext'], 'GRAPH')


    def state(self, sid):
        key = adapter.digest(sid + '\0' + str(self.proj))
        return json.loads((self.base / 'state' / key / 'state.json').read_text())

    def event(self, sid, group, name='UserPromptSubmit', **fields):
        payload = dict(session_id=sid, cwd=str(self.proj), hook_event_name=name)
        if name == 'UserPromptSubmit':
            payload.update(message_id='turn', prompt='PRIVATE_PROMPT')
        payload.update(fields)
        self.assertEqual(self.run_dispatch(group, payload), (0, '', ''))

    def test_first_turn_and_repeat_are_private_and_idempotent(self):
        self.responder = self.default_responder
        self.add_session('main', self.proj)
        for group in ('graph', 'guard', 'memory', 'hindsight'):
            self.event('main', group, 'SessionStart')
        self.event('main', 'memory')
        first = self.read_model_context('main', 'turn')
        for group in ('hindsight', 'memory', 'hindsight'):
            self.event('main', group)
        record = self.read_model_context('main', 'turn')
        self.assertEqual(first['createdAt'], record['createdAt'])
        self.assertEqual(record['graphContexts'], ['GRAPH'])
        for text in ('MEM', 'HIND', 'GUARD-SESSION', 'GRAPH', 'BOOTSTRAP-CONTENT'):
            self.assertEqual('\n'.join(record['contexts']).count(text), 1)
        self.assertNotIn('PRIVATE_PROMPT', json.dumps(record))
        self.assertNotIn('turns', self.state('main'))
        self.event('main', 'memory', message_id='second')
        self.assertEqual(self.read_model_context('main', 'second')['contexts'], ['MEM'])
        self.event('main', 'memory', 'PreCompact')
        self.event('main', 'memory', message_id='third')
        third = self.read_model_context('main', 'third')
        self.assertIn('BOOTSTRAP-CONTENT', '\n'.join(third['contexts']))
        self.assertEqual(third['graphContexts'], ['GRAPH'])

    def test_no_transcript_capture_even_with_delivered_messages_and_repeated_stop(self):
        self.responder = self.default_responder
        sid = 'delivered'
        self.add_session(sid, self.proj)
        self.add_turn(sid, 'one', 'PRIVATE_PROMPT', 1, 'reply', 'PRIVATE_RESPONSE', 2)
        for mid in ('one', 'queued'):
            for group in ('memory', 'hindsight'):
                self.event(sid, group, message_id=mid, prompt='PRIVATE_PROMPT ' + mid)
            self.assertEqual(self.read_model_context(sid, mid)['messageID'], mid)
        before = self.state(sid)
        self.assertNotIn('turns', before)
        self.calls.clear()
        for _ in range(2):
            for group in ('memory', 'hindsight'):
                self.event(sid, group, 'Stop', last_assistant_message='PRIVATE_RESPONSE')
        self.assertEqual(self.calls, [])
        self.assertEqual(self.state(sid), before)
        self.assertFalse(list(self.base.rglob('*.jsonl')))
        for path in self.base.rglob('*.json'):
            self.assertNotIn('PRIVATE_', path.read_text())

    def test_helpers_receive_scoped_events_without_prompt_or_response(self):
        self.responder = self.default_responder
        self.add_session('scope', self.proj)
        for group in ('hindsight', 'memory'):
            self.event('scope', group, metadata={'private': 'PRIVATE_META'},
                       last_assistant_message='PRIVATE_RESPONSE', transcript_path='/unused')
        calls = [(str(a[-1]), p, env) for a, p, env, _ in self.calls
                 if str(a[-1]).endswith(('codex-hook.mjs', 'agent_memory_hook.py'))]
        self.assertEqual(len(calls), 2)
        for path, payload, env in calls:
            self.assertEqual(payload, dict(hook_event_name='UserPromptSubmit',
                                           cwd=str(self.proj), session_id='scope'))
            self.assertEqual(env['CODEX_THREAD_ID'], 'scope')
            if path.endswith('.mjs'):
                self.assertEqual(env['HINDSIGHT_REPORT_HOOK_WARNING'], '1')
            else:
                self.assertEqual(env['AGENT_MEMORY_REPORT_HOOK_WARNING'], '1')
        self.assertIn('HIND', self.read_model_context('scope', 'turn')['contexts'])

    def test_invalid_submissions_never_spend_the_first_real_context(self):
        self.responder = self.default_responder
        for i, fields in enumerate((
            {'message_id': None}, {'message_id': ' '}, {'prompt': '  '}, {'synthetic': True},
            {'prompt': '<EXTREMELY_IMPORTANT>\nYou have superpowers.\nhelper'},
        )):
            sid = f'ignored-{i}'
            self.add_session(sid, self.proj)
            for group in ('guard', 'graph', 'memory', 'hindsight'):
                self.event(sid, group, 'SessionStart')
            self.calls.clear()
            for group in ('memory', 'hindsight'):
                self.event(sid, group, **fields)
            self.assertFalse(self.calls)
            self.assertFalse(self.state(sid).get('boot'))
            self.assertFalse(self.model_context_path(sid, fields.get('message_id') or 'turn').exists())
            self.event(sid, 'memory', message_id='real')
            contexts = '\n'.join(self.read_model_context(sid, 'real')['contexts'])
            for text in ('BOOTSTRAP-CONTENT', 'MEM', 'HIND', 'GRAPH', 'GUARD-SESSION'):
                self.assertIn(text, contexts)

    def test_graph_is_retained_for_the_reader_even_when_plugin_exists(self):
        self.responder = self.default_responder
        plugin = self.home / '.config/opencode/plugins/cbm-augment.ts'
        plugin.parent.mkdir(parents=True)
        plugin.touch()
        folder = self.base / 'model-context'
        folder.mkdir(mode=0o700)
        stale = folder / 'expired.json'
        stale.write_text('{}')
        os.utime(stale, (1, 1))
        for sid, fields in [('parent', {}), ('child', {'parent_id': 'parent'})]:
            self.add_session(sid, self.proj, **fields)
            self.event(sid, 'child' if fields else 'graph', 'SessionStart')
            self.event(sid, 'memory')
            record = self.read_model_context(sid, 'turn')
            self.assertEqual(record['graphContexts'], ['GRAPH'])
            self.assertEqual(record['contexts'].count('GRAPH'), 1)
            if fields:
                self.assertEqual(record['contexts'], ['GRAPH'])
        self.assertFalse(stale.exists())

    def test_late_opt_out_or_role_change_removes_private_context_in_either_order(self):
        self.responder = self.default_responder
        for i, fields in enumerate((
            {'no_memory': True}, {'metadata': {'openchamber': {'no_memory': True}}},
            {'parent_id': 'p'}, {'fork_session_id': 'f'},
            {'parentID': 'p'}, {'metadata': {'openchamber': {'forkSessionID': 'f'}}},
            {'metadata': {'parent_session_id': 'p'}}, {'metadata': {'openchamber': {'forked_from': 'f'}}},
        )):
            for first, last in [('memory', 'hindsight'), ('hindsight', 'memory')]:
                sid = f'{first}-{i}'
                self.add_session(sid, self.proj)
                self.event(sid, 'graph', 'SessionStart')
                self.event(sid, first)
                self.assertIn('MEM' if first == 'memory' else 'HIND',
                              self.read_model_context(sid, 'turn')['contexts'])
                self.event(sid, last, **fields)
                if self.model_context_path(sid, 'turn').exists():
                    ctx = self.read_model_context(sid, 'turn')['contexts']
                    self.assertTrue(set(ctx).isdisjoint({'MEM', 'HIND'}))
                    if i < 2:
                        self.assertIn('GRAPH', ctx)
                self.calls.clear()
                for group in ('memory', 'hindsight'):
                    self.event(sid, group, message_id='later')
                self.assertFalse(any(str(a[-1]).endswith(('.mjs', '.py')) for a, *_ in self.calls))

    def test_preserve_pending_context_on_publication_failure(self):
        self.responder = self.default_responder
        self.add_session('retry', self.proj)
        self.event('retry', 'guard', 'SessionStart')
        self.event('retry', 'graph', 'SessionStart')
        folder = self.base / 'model-context'
        folder.touch()
        with self.assertRaises(OSError):
            self.event('retry', 'memory')
        folder.unlink()
        self.event('retry', 'memory')
        record = self.read_model_context('retry', 'turn')
        self.assertIn('GUARD-SESSION', record['contexts'])
        self.assertIn('BOOTSTRAP-CONTENT', '\n'.join(record['contexts']))
        self.assertEqual(record['graphContexts'], ['GRAPH'])

    def test_otherwise_identical_legacy_record_cannot_bypass_opt_out(self):
        self.responder = self.default_responder
        self.add_session('legacy', self.proj)
        path = self.model_context_path('legacy', 'turn')
        path.parent.mkdir()
        path.write_text(json.dumps(dict(sessionID='legacy', messageID='turn', directory=str(self.proj),
                                        createdAt=int(time.time()*1000), contexts=['PRIOR-PRIVATE'])))
        self.event('legacy', 'memory', no_memory=True)
        self.assertNotIn('PRIOR-PRIVATE', path.read_text())

    def test_real_cli_private_files_and_safe_partial_failure(self):
        home = self.home
        script = home / '.codex/codex-agent-memory/bin/agent_memory_hook.py'
        script.parent.mkdir(parents=True)
        script.write_text("import json, sys\njson.load(sys.stdin)\n"
                          "print(json.dumps({'hookSpecificOutput': {'additionalContext': 'CLI-MEM'}}))\n")
        graph = home / '.local/bin/codebase-memory-mcp'
        graph.parent.mkdir(parents=True)
        graph.write_text('#!/usr/bin/python3\nimport json,sys\njson.load(sys.stdin)\n'
                         'print(json.dumps({"systemMessage":"CLI-GRAPH"}))\n')
        graph.chmod(0o700)
        db = home / '.local/share/opencode/opencode.db'
        db.parent.mkdir(parents=True)
        for sid in ('healthy', 'missing-graph', 'missing-agent'):
            self.add_session(sid, self.proj)
        shutil.copyfile(self.db, db)
        for sid in ('healthy', 'missing-graph', 'missing-agent'):
            if sid == 'missing-graph':
                graph.rename(graph.with_suffix('.disabled'))
            elif sid == 'missing-agent':
                graph.with_suffix('.disabled').rename(graph)
                script.unlink()
            payload = dict(hook_event_name='UserPromptSubmit', session_id=sid, directory=str(self.proj),
                           prompt='PRIVATE_PROMPT', message_id='m')
            r = REAL_RUN(['/usr/bin/python3', '-IBS', str(self.base / 'adapter.py'), 'memory'],
                         input=json.dumps(payload), capture_output=True, text=True, cwd=self.proj,
                         env={'HOME': str(home), 'PATH': '/usr/bin:/bin'}, timeout=15)
            self.assertEqual((r.returncode, r.stderr), (0, ''))
            file = self.model_context_path(sid, 'm')
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(file.parent.stat().st_mode), 0o700)
            record = self.read_model_context(sid, 'm')
            if sid == 'healthy':
                self.assertEqual(json.loads(r.stdout), {'hookSpecificOutput': {'notice': {
                    'version': 1, 'component': 'memory', 'code': 'published'}}})
            else:
                component = 'graph' if sid == 'missing-graph' else 'memory'
                self.assertNotIn('notice', json.loads(r.stdout)['hookSpecificOutput'])
                self.assertIn('Optional ' + component + ' hook failed',
                              json.loads(r.stdout)['hookSpecificOutput']['warning'])
            self.assertEqual(record['graphContexts'], [] if sid == 'missing-graph' else ['CLI-GRAPH'])
            self.assertEqual('CLI-MEM' in record['contexts'], sid != 'missing-agent')
            self.assertNotIn('PRIVATE_PROMPT', r.stdout + file.read_text())
        for name in ('errors.log', 'runs.jsonl'):
            self.assertNotIn('PRIVATE_PROMPT', (self.base / name).read_text())

    def test_timeout_and_lock(self):
        self.responder = lambda args, payload, kw: subprocess.TimeoutExpired(args, 1)
        with self.assertRaisesRegex(RuntimeError, 'timed out'):
            adapter.invoke(['/bin/true'], {'cwd': str(self.proj),
                                           'hook_event_name': 'Stop',
                                           'session_id': 's'})

        lock_path = self.root / 'lockfile'
        with lock_path.open('a') as held, lock_path.open('a') as other:
            adapter.acquire_lock(held, timeout=0.1)
            with self.assertRaises(TimeoutError):
                adapter.acquire_lock(other, timeout=0.05)


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], *rest])
