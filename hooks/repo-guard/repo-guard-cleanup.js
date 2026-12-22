'use strict';

const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { spawnSync } = require('node:child_process');

const BUILD_DIRS = [
  'build',
  'dist',
  'out',
  'target',
  'coverage',
  '.gradle',
  '.next',
  '.nuxt',
  'Binaries',
  'Intermediate',
  'Saved',
  'DerivedDataCache',
];

const EXCLUDED_PROCESS_NAMES = new Set([
  'codex',
  'chatgpt',
  'code',
  'windowsterminal',
  'powershell',
  'pwsh',
  'cmd',
  'explorer',
  'bash',
  'sh',
]);

function codexHome() {
  const value = process.env.CODEX_HOME;
  if (value) return path.resolve(value);
  return path.join(process.env.USERPROFILE || process.env.HOME || process.cwd(), '.codex');
}

function pendingPath() {
  return path.join(codexHome(), 'hooks', 'repo-guard', 'pending.json');
}

function logDir() {
  return path.join(codexHome(), 'hooks', 'repo-guard', 'logs');
}

function readPending() {
  try {
    const value = JSON.parse(fs.readFileSync(pendingPath(), 'utf8'));
    return Array.isArray(value) ? value : [];
  } catch (error) {
    return [];
  }
}

function writePending(value) {
  const target = pendingPath();
  fs.mkdirSync(path.dirname(target), { recursive: true });
  const temp = target + '.tmp-' + process.pid;
  fs.writeFileSync(temp, JSON.stringify(value, null, 2) + '\n', 'utf8');
  fs.renameSync(temp, target);
}

function nowIso() {
  return new Date().toISOString().replace(/\.\d{3}Z$/, 'Z');
}

function run(command, args, cwd, timeout = 30000) {
  const result = spawnSync(command, args, {
    cwd,
    encoding: 'utf8',
    timeout,
    windowsHide: true,
    maxBuffer: 10 * 1024 * 1024,
  });
  return {
    ok: result.status === 0,
    status: result.status,
    stdout: result.stdout || '',
    stderr: result.stderr || '',
    error: result.error ? String(result.error.message || result.error) : null,
  };
}

function git(args, cwd) {
  return run('git', args, cwd);
}

function mustGit(args, cwd) {
  const result = git(args, cwd);
  if (!result.ok) {
    throw new Error('git ' + args.join(' ') + ' başarısız: ' + (result.stderr || result.stdout || result.error || ''));
  }
  return result.stdout.trim();
}

function normalizePath(value) {
  return path.resolve(String(value)).replace(/\\/g, '/').replace(/\/+$/, '');
}

function samePath(left, right) {
  return normalizePath(left).toLowerCase() === normalizePath(right).toLowerCase();
}

function parseWorktrees(cwd) {
  const raw = mustGit(['worktree', 'list', '--porcelain'], cwd);
  const entries = [];
  let current = null;
  for (const line of raw.split(/\r?\n/)) {
    if (!line.trim()) {
      if (current) entries.push(current);
      current = null;
      continue;
    }
    if (line.startsWith('worktree ')) {
      if (current) entries.push(current);
      current = { path: line.slice('worktree '.length), branch: null, detached: false, locked: false };
    } else if (current && line.startsWith('branch refs/heads/')) {
      current.branch = line.slice('branch refs/heads/'.length);
    } else if (current && line === 'detached') {
      current.detached = true;
    } else if (current && line.startsWith('locked')) {
      current.locked = true;
    }
  }
  if (current) entries.push(current);
  return entries;
}

function isAncestor(branch, target, cwd) {
  const result = git(['merge-base', '--is-ancestor', branch, target], cwd);
  return result.status === 0;
}

function mergedTarget(branch, mainRoot) {
  if (isAncestor(branch, 'main', mainRoot)) return 'main';
  const origin = git(['rev-parse', '--verify', 'origin/main'], mainRoot);
  if (origin.ok && isAncestor(branch, 'origin/main', mainRoot)) return 'origin/main';
  return null;
}

function isDirectory(value) {
  try {
    return fs.statSync(value).isDirectory();
  } catch (error) {
    return false;
  }
}

function psQuote(value) {
  return "'" + String(value).replace(/'/g, "''") + "'";
}

function parseProcessJson(raw) {
  if (!raw.trim()) return [];
  try {
    const value = JSON.parse(raw);
    if (Array.isArray(value)) return value;
    return value ? [value] : [];
  } catch (error) {
    return [];
  }
}

function processName(value) {
  return String(value || '').replace(/\.exe$/i, '').toLowerCase();
}

function filterProcesses(items) {
  const self = process.pid;
  const parent = process.ppid;
  return items.filter((item) => {
    const pid = Number(item.ProcessId || item.pid || item.Id);
    if (!Number.isFinite(pid) || pid === self || pid === parent) return false;
    if (EXCLUDED_PROCESS_NAMES.has(processName(item.Name || item.name || item.ProcessName))) return false;
    return true;
  });
}

function scanProcesses(worktree) {
  if (process.platform === 'win32') {
    const quoted = psQuote(worktree);
    const cimScript = `$items = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf(${quoted}, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 } | ForEach-Object { [pscustomobject]@{ ProcessId = $_.ProcessId; Name = $_.Name; CommandLine = $_.CommandLine } }); $items | ConvertTo-Json -Compress`;
    const cim = run('powershell', ['-NoProfile', '-NonInteractive', '-Command', cimScript]);
    if (cim.ok && cim.stdout.trim()) {
      return { source: 'cim', items: filterProcesses(parseProcessJson(cim.stdout)) };
    }
    const pathScript = `$items = @(Get-Process -ErrorAction SilentlyContinue | ForEach-Object { try { $p = $_; if ($p.Path -and $p.Path.StartsWith(${quoted}, [System.StringComparison]::OrdinalIgnoreCase)) { [pscustomobject]@{ ProcessId = $p.Id; Name = $p.ProcessName; CommandLine = $p.Path } } } catch {} }); $items | ConvertTo-Json -Compress`;
    const fallback = run('powershell', ['-NoProfile', '-NonInteractive', '-Command', pathScript]);
    if (fallback.ok) {
      return { source: 'path', items: filterProcesses(parseProcessJson(fallback.stdout)) };
    }
    return { source: 'unavailable', items: [], error: (fallback.stderr || cim.stderr || '').slice(0, 300) };
  }

  const result = run('ps', ['-eo', 'pid=,args='], worktree);
  if (!result.ok) return { source: 'unavailable', items: [], error: result.stderr.slice(0, 300) };
  const items = [];
  for (const line of result.stdout.split(/\r?\n/)) {
    const match = /^\s*(\d+)\s+(.*)$/.exec(line);
    if (!match) continue;
    const pid = Number(match[1]);
    const commandLine = match[2];
    if (pid === process.pid || pid === process.ppid) continue;
    if (!commandLine.toLowerCase().includes(worktree.toLowerCase())) continue;
    items.push({ ProcessId: pid, Name: path.basename(commandLine.split(/\s+/)[0]), CommandLine: commandLine });
  }
  return { source: 'ps', items: filterProcesses(items) };
}

function stopProcesses(items) {
  const stopped = [];
  const failed = [];
  for (const item of items) {
    const pid = Number(item.ProcessId || item.pid || item.Id);
    if (!Number.isFinite(pid)) continue;
    if (process.platform === 'win32') {
      const result = run('powershell', ['-NoProfile', '-NonInteractive', '-Command', `Stop-Process -Id ${pid} -Force -ErrorAction SilentlyContinue`], process.cwd(), 15000);
      if (result.ok) stopped.push(pid);
      else failed.push({ pid, error: result.stderr.slice(0, 200) });
    } else {
      try {
        process.kill(pid, 'SIGTERM');
        stopped.push(pid);
      } catch (error) {
        failed.push({ pid, error: String(error.message || error).slice(0, 200) });
      }
    }
  }
  return { stopped, failed };
}

function addPending(entry) {
  const pending = readPending();
  const existing = pending.find((item) => item.root_path === entry.root_path && item.branch === entry.branch);
  if (existing) {
    existing.updated_at = nowIso();
    existing.main_root = entry.main_root;
    existing.target = entry.target;
    writePending(pending);
    return existing;
  }
  const created = {
    id: crypto.randomUUID().slice(0, 8),
    status: 'pending',
    created_at: nowIso(),
    updated_at: nowIso(),
    ...entry,
  };
  pending.push(created);
  writePending(pending);
  return created;
}

function ackPending(id) {
  const pending = readPending();
  const next = pending.filter((item) => item.id !== id);
  writePending(next);
  return pending.length - next.length;
}

function cleanupOne(mainRoot, worktree, options) {
  const result = {
    branch: worktree.branch,
    worktree: worktree.path,
    status: 'skipped',
    reason: null,
    build_dirs: [],
    processes: { source: 'disabled', items: [], stopped: [], failed: [] },
    worktree_removed: false,
    branch_deleted: false,
    pending: null,
  };
  const target = mergedTarget(worktree.branch, mainRoot);
  if (!target) {
    result.reason = 'branch-not-merged';
    return result;
  }
  result.target = target;
  if (worktree.path) {
    if (worktree.locked) {
      result.reason = 'worktree-locked';
      return result;
    }
    const status = git(['status', '--porcelain', '--untracked-files=all'], worktree.path);
    if (!status.ok) {
      result.reason = 'worktree-status-failed';
      result.error = status.stderr.slice(0, 300);
      return result;
    }
    result.build_dirs = BUILD_DIRS.filter((name) => isDirectory(path.join(worktree.path, name)));
    if (options.stopProcesses) result.processes = scanProcesses(worktree.path);
    if (!options.apply) {
      result.status = 'dry-run';
      return result;
    }
    for (const name of result.build_dirs) {
      try {
        fs.rmSync(path.join(worktree.path, name), { recursive: true, force: true });
      } catch (error) {
        result.reason = 'build-cleanup-failed';
        result.error = String(error.message || error).slice(0, 300);
        return result;
      }
    }
    const after = git(['status', '--porcelain', '--untracked-files=all'], worktree.path);
    if (!after.ok || after.stdout.trim()) {
      result.reason = 'worktree-dirty';
      result.error = after.stdout.trim().slice(0, 500);
      return result;
    }
    if (options.stopProcesses && result.processes.items.length) {
      const stopped = stopProcesses(result.processes.items);
      result.processes.stopped = stopped.stopped;
      result.processes.failed = stopped.failed;
    }
    const removed = git(['worktree', 'remove', worktree.path], mainRoot);
    if (!removed.ok) {
      result.reason = 'worktree-remove-failed';
      result.error = removed.stderr.slice(0, 500);
      return result;
    }
    result.worktree_removed = true;
  }
  if (options.apply) {
    let deleted = git(['branch', '-d', worktree.branch], mainRoot);
    if (!deleted.ok && result.target === 'origin/main') {
      deleted = git(['branch', '-D', worktree.branch], mainRoot);
    }
    if (!deleted.ok) {
      result.reason = 'branch-delete-failed';
      result.error = deleted.stderr.slice(0, 500);
      return result;
    }
    result.branch_deleted = true;
    result.pending = addPending({
      root_path: worktree.path || mainRoot,
      branch: worktree.branch,
      main_root: mainRoot,
      target: result.target,
    });
  }
  result.status = 'done';
  return result;
}

function parseArgs(argv) {
  const options = {
    apply: false,
    stopProcesses: true,
    scan: false,
    branch: null,
    main: process.cwd(),
    ack: null,
    json: false,
  };
  for (let index = 0; index < argv.length; index += 1) {
    const value = argv[index];
    if (value === '--apply') options.apply = true;
    else if (value === '--dry-run') options.apply = false;
    else if (value === '--no-stop-processes') options.stopProcesses = false;
    else if (value === '--scan') options.scan = true;
    else if (value === '--json') options.json = true;
    else if (value === '--branch') options.branch = argv[++index];
    else if (value === '--main') options.main = argv[++index];
    else if (value === '--ack') options.ack = argv[++index];
    else if (value === '--help' || value === '-h') options.help = true;
    else {
      throw new Error('Bilinmeyen argüman: ' + value);
    }
  }
  return options;
}

function usage() {
  console.log(`Kullanım:
  node repo-guard.js cleanup --branch <dal> [--apply] [--main <repo>] [--no-stop-processes] [--json]
  node repo-guard.js cleanup --scan [--apply] [--main <repo>] [--no-stop-processes] [--json]
  node repo-guard.js cleanup --ack <id>

Varsayılan kip kuru çalışmadır (--dry-run). --apply bayrağı birleşmiş worktree,
derleme çıktıları ve eşleşen süreçleri temizler; codebase-memory için bekleyen
kayıt bırakır. Dal silmede önce -d, origin/main doğrulaması varsa -D kullanılır.`);
}

function writeLog(result) {
  try {
    const directory = logDir();
    fs.mkdirSync(directory, { recursive: true });
    const target = path.join(directory, 'cleanup-' + nowIso().replace(/[:.]/g, '-') + '.json');
    fs.writeFileSync(target, JSON.stringify(result, null, 2) + '\n', 'utf8');
    return target;
  } catch (error) {
    return null;
  }
}

function main(argv = []) {
  let options;
  try {
    options = parseArgs(argv);
  } catch (error) {
    console.error('repo-guard cleanup: ' + error.message);
    return 2;
  }
  if (options.help) {
    usage();
    return 0;
  }
  if (options.ack) {
    const removed = ackPending(options.ack);
    const value = { ack: options.ack, removed };
    console.log(JSON.stringify(value));
    return removed === 1 ? 0 : 1;
  }

  let worktrees;
  try {
    worktrees = parseWorktrees(options.main);
  } catch (error) {
    console.error('repo-guard cleanup: ' + error.message);
    return 2;
  }
  if (!worktrees.length) {
    console.error('repo-guard cleanup: worktree bulunamadı');
    return 2;
  }
  const mainRoot = worktrees[0].path;
  const others = worktrees.filter((value) => !samePath(value.path, mainRoot));
  let candidates = [];
  if (options.branch) {
    const found = others.find((value) => value.branch === options.branch);
    candidates = [found || { path: null, branch: options.branch, locked: false }];
  } else if (options.scan) {
    candidates = others.filter((value) => value.branch && value.branch !== 'main' && mergedTarget(value.branch, mainRoot));
  } else {
    usage();
    return 2;
  }

  const results = candidates.map((candidate) => cleanupOne(mainRoot, candidate, options));
  const summary = {
    main_root: mainRoot,
    apply: options.apply,
    stop_processes: options.stopProcesses,
    candidates: results.length,
    results,
  };
  summary.log = writeLog(summary);
  if (options.json) {
    console.log(JSON.stringify(summary, null, 2));
  } else {
    console.log('repo-guard cleanup ' + (options.apply ? '(apply)' : '(dry-run)'));
    if (!results.length) console.log('  temizlenecek birleşmiş worktree yok');
    for (const result of results) {
      console.log('  ' + result.branch + ' -> ' + result.status + (result.reason ? ' (' + result.reason + ')' : ''));
      if (result.worktree) console.log('    worktree: ' + result.worktree);
      if (result.build_dirs.length) console.log('    derleme klasörleri: ' + result.build_dirs.join(', '));
      if (result.processes.items.length) console.log('    süreçler: ' + result.processes.items.map((item) => item.ProcessId).join(', '));
      if (result.pending) console.log('    codebase-memory bekleyen: ' + result.pending.id + ' root_path=' + result.pending.root_path);
    }
    if (summary.log) console.log('  günlük: ' + summary.log);
  }
  return results.some((result) => result.status === 'skipped' && result.reason !== 'branch-not-merged') ? 1 : 0;
}

module.exports = { main, readPending, pendingPath };
