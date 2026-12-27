import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, rmSync, writeFileSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const guard = path.join(here, 'repo-guard.js');
const policy = path.join(here, 'repo-guard.gitconfig');

function fixture(t) {
  const dir = mkdtempSync(path.join(tmpdir(), 'repo guard '));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const feature = path.join(dir, 'feature');
  const main = path.join(dir, 'main tree');
  const env = Object.fromEntries(Object.entries(process.env).filter(([k]) =>
    !/^(GIT_|CODEX_|OPENCODE)/.test(k)));
  Object.assign(env, {
    HOME: dir, GIT_CONFIG_NOSYSTEM: '1', GIT_CONFIG_GLOBAL: path.join(dir, 'test.gitconfig'),
    GIT_AUTHOR_NAME: 'Guard test', GIT_AUTHOR_EMAIL: 'guard@example.invalid',
    GIT_COMMITTER_NAME: 'Guard test', GIT_COMMITTER_EMAIL: 'guard@example.invalid',
    CODEX_THREAD_ID: 'test-thread',
  });

  function run(cwd, exe, args, options = {}) {
    const res = spawnSync(exe, args, { cwd, env, encoding: 'utf8', timeout: 6000, ...options });
    assert.ifError(res.error);
    assert.equal(res.signal, null);
    return res;
  }
  function git(cwd, ...args) {
    const res = run(cwd, 'git', args);
    assert.equal(res.status, 0, res.stderr);
    return res.stdout.trim();
  }
  git(dir, 'init', '-q', '-b', 'feature/test', feature);
  git(feature, 'commit', '--allow-empty', '-qm', 'fixture');
  git(feature, 'worktree', 'add', '-q', '-b', 'main', main);
  function inspect(cwd, command, status, tool = 'Bash') {
    const payload = {
      hook_event_name: 'PreToolUse', cwd: dir, tool_name: tool,
      tool_input: { workdir: cwd, [tool === 'Bash' ? 'command' : 'cmd']: command },
    };
    const res = run(dir, process.execPath, [guard], { input: JSON.stringify(payload) });
    assert.equal(res.status, status, command + ' ' + res.stderr);
    if (status === 2) {
      const decision = JSON.parse(res.stdout).hookSpecificOutput;
      assert.equal(decision.permissionDecision, 'deny');
      assert.match(decision.permissionDecisionReason, /main/);
    } else assert.equal(res.stdout + res.stderr, '');
  }
  function install() {
    const key = 'includeIf.onbranch:main.path';
    git(dir, 'config', '--global', '--fixed-value', '--replace-all', key, policy, policy);
    git(dir, 'config', '--global', '--fixed-value', '--replace-all', key, policy, policy);
    assert.equal(git(dir, 'config', '--global', '--get-all', key), policy);
    for (const event of ['pre-commit', 'prepare-commit-msg']) {
      assert.match(git(main, 'hook', 'list', event), /repo-guard-main/);
    }
  }
  return { dir, feature, main, env, run, git, inspect, install };
}

test('PreToolUse rejects direct, prefixed and nested writes to main', t => {
  const { main, feature, inspect } = fixture(t);
  for (const cmd of [
    'git commit -m test', 'GIT_INDEX_FILE=idx git commit -m test',
    'env GIT_INDEX_FILE=idx git commit --amend', 'command git commit',
    'exec git commit -m test', 'env -- git commit', 'GIT_AUTHOR_NAME=bot command git commit',
    'bash -lc "git commit -m test"', "sh -c 'git commit --no-verify'",
    'git push origin HEAD:refs/heads/main',
  ]) inspect(main, cmd, 2);
  inspect(feature, 'env git -C "' + main + '" commit -m test', 2, 'exec_command');
  inspect(feature, 'bash -c \'git -C "' + main + '" commit\'', 2, 'shell_command');
  inspect(feature, 'GIT_DIR=elsewhere git commit', 2);
  inspect(feature, 'env -C "' + main + '" git commit', 2);
  inspect(feature, 'git switch -c topic && cd "' + main + '" && git commit', 2);
  inspect(feature, 'env git push origin HEAD:main', 2);
});

test('Explicit commit requests through a script require a verifiable target', t => {
  const { dir, main, inspect } = fixture(t);
  inspect(dir, 'python3 -I -S -B scoped.py commit 2>staging.log; rc=$?; exit "$rc"', 2);
  inspect(main, 'node tools/git-helper.mjs commit', 2);
  inspect(main, 'python3 -c "import subprocess; subprocess.run([\'git\', \'commit\'])"', 2);
});

test('PreToolUse preserves reads, ordinary scripts and verifiable feature writes', t => {
  const { dir, feature, main, inspect } = fixture(t);
  for (const cmd of [
    'git log --oneline', 'git show --format=%s HEAD', 'echo "git commit"',
    'rg "git commit" README.md', 'python3 -c "print(\'commit\')"',
    'python3 -I -S -B scoped.py check', 'node --test tests/commit.test.mjs',
    'python3 -c "print(\'git commit\')"', 'git status && echo commit',
    'git switch -c feature/new && git commit -m test',
  ]) inspect(main, cmd, 0);
  inspect(dir, 'python3 -m compileall src', 0);
  inspect(feature, 'GIT_INDEX_FILE=idx git commit -m test', 0);
  inspect(feature, 'env git --no-optional-locks -c core.fsmonitor=false commit -m test', 0);
  inspect(feature, 'git push origin HEAD:refs/heads/feature/test', 0);
  inspect(main, 'git -C "' + feature + '" commit -m test', 0);
  inspect(feature, 'bash -lc "git commit -m test"', 0);
});

function blocked(result) {
  assert.notEqual(result.status, 0, 'unexpected commit');
  assert.match(result.stderr, /repo-guard.*main/i);
}

test('Git rejects an opaque Python child with a separate index and a different worktree', t => {
  const { dir, main, feature, run, git, install } = fixture(t);
  install();
  const base = git(main, 'rev-parse', 'HEAD');
  const idx = git(main, 'rev-parse', '--path-format=absolute', '--git-path', 'index');
  const original = readFileSync(idx);
  const script = path.join(dir, 'opaque.py');
  writeFileSync(script, [
    'import os, subprocess, sys',
    'env = dict(os.environ, GIT_INDEX_FILE=sys.argv[2])',
    'def git(*args):',
    '    return subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", sys.argv[1], *args], env=env).returncode',
    'assert git("read-tree", "HEAD") == 0',
    'assert git("add", "--", "change.txt") == 0',
    'sys.exit(git("commit", "-m", "test"))',
  ].join('\n'));
  const invoke = (cwd, repo) => run(cwd, 'python3',
    ['-I', '-S', '-B', script, repo, path.join(dir, 'other index')]);
  for (const repo of [main, feature]) writeFileSync(path.join(repo, 'change.txt'), 'change\n');
  blocked(invoke(feature, main));
  assert.equal(git(main, 'rev-parse', 'HEAD'), base);
  assert.deepEqual(readFileSync(idx), original);
  const allowed = invoke(main, feature);
  assert.equal(allowed.status, 0, allowed.stderr);
  assert.equal(git(feature, 'show', 'HEAD:change.txt'), 'change');
  assert.equal(git(feature, 'rev-parse', 'HEAD^'), base);
  assert.equal(git(main, 'rev-parse', 'HEAD'), base);
});

test('Git blocks main with --no-verify, aliases, amend and an unborn branch', t => {
  const { dir, main, run, git, install } = fixture(t);
  install();
  const base = git(main, 'rev-parse', 'HEAD');
  git(main, 'config', 'alias.ci', 'commit');
  for (const args of [['commit'], ['ci', '--no-verify'], ['commit', '--amend', '-n']]) {
    blocked(run(main, 'git', [...args, '--allow-empty', '-m', 'blocked']));
    assert.equal(git(main, 'rev-parse', 'HEAD'), base);
  }
  const fresh = path.join(dir, 'new');
  git(dir, 'init', '-q', '-b', 'main', fresh);
  blocked(run(fresh, 'git', ['commit', '-n', '--allow-empty', '-m', 'blocked']));
  assert.notEqual(run(fresh, 'git', ['rev-parse', '--verify', 'HEAD']).status, 0);
});

test('Git keeps existing hooks, fast-forward sync and interactive user sessions intact', t => {
  const { dir, main, feature, env, run, git, install } = fixture(t);
  const hooks = path.join(dir, 'other hooks');
  mkdirSync(hooks);
  writeFileSync(path.join(hooks, 'pre-commit'), '#!/bin/sh\necho ran >> hook.log\n', { mode: 0o755 });
  git(feature, 'config', 'core.hooksPath', hooks);
  install();
  git(feature, 'commit', '--allow-empty', '-qm', 'on feature');
  assert.equal(readFileSync(path.join(feature, 'hook.log'), 'utf8'), 'ran\n');
  // Simulate an already merged PR fetched into the remote-tracking ref.
  git(feature, 'update-ref', 'refs/remotes/origin/main', 'HEAD');
  git(main, 'merge', '--ff-only', 'origin/main');
  assert.equal(git(main, 'rev-parse', 'HEAD'), git(feature, 'rev-parse', 'HEAD'));
  blocked(run(main, 'git', ['commit', '--allow-empty', '-m', 'blocked']));
  writeFileSync(path.join(main, 'hook.log'), '');
  delete env.CODEX_THREAD_ID;
  git(main, 'hook', 'run', 'pre-commit');
  assert.equal(readFileSync(path.join(main, 'hook.log'), 'utf8'), 'ran\n');
  env.OPENCODE = '1';
  blocked(run(main, 'git', ['commit', '--allow-empty', '-m', 'blocked']));
  assert.equal(git(main, 'config', '--get', 'core.hooksPath'), hooks);
});
