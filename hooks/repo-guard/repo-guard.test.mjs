import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const guardScript = path.join(__dirname, 'repo-guard.js');

function runGuard(payload, env = {}) {
  return spawnSync(process.execPath, [guardScript], {
    input: JSON.stringify(payload),
    encoding: 'utf8',
    env: { ...process.env, ...env },
  });
}

test('.env okumasını engeller', () => {
  const res = runGuard({
    hook_event_name: 'PreToolUse',
    tool_name: 'Read',
    tool_input: { file_path: '/tmp/example/.env' },
    cwd: '/tmp',
  });
  assert.equal(res.status, 2);
  const body = JSON.parse(res.stdout);
  assert.equal(body.hookSpecificOutput.permissionDecision, 'deny');
});

test('REPO_GUARD_EXTRA_SECRETS ile ek gizli dosya adı engellenebilir', () => {
  const res = runGuard(
    {
      hook_event_name: 'PreToolUse',
      tool_name: 'Read',
      tool_input: { file_path: '/tmp/example/ozel-anahtar.txt' },
      cwd: '/tmp',
    },
    { REPO_GUARD_EXTRA_SECRETS: 'ozel-anahtar.txt' },
  );
  assert.equal(res.status, 2);
});

test('rm -rf ve git reset --hard komutlarını engeller', () => {
  for (const command of ['rm -rf /tmp/demo', 'git reset --hard HEAD~1', 'git clean -fd']) {
    const res = runGuard({
      hook_event_name: 'PreToolUse',
      tool_name: 'Bash',
      tool_input: { command },
      cwd: '/tmp',
    });
    assert.equal(res.status, 2, `Engellenmeliydi: ${command}`);
  }
});

test('sıradan bir dosya okumasına izin verir', () => {
  const res = runGuard({
    hook_event_name: 'PreToolUse',
    tool_name: 'Read',
    tool_input: { file_path: '/tmp/example/README.md' },
    cwd: '/tmp',
  });
  assert.equal(res.status, 0);
});

test('UTF-8 mojibake içeren yazımı engeller', () => {
  const res = runGuard({
    hook_event_name: 'PreToolUse',
    tool_name: 'Write',
    tool_input: { file_path: '/tmp/example/app.ts', content: 'const msg = "Ã§alÄ±ÅŸmÄ±yor";' },
    cwd: '/tmp',
  });
  assert.equal(res.status, 2);
});
