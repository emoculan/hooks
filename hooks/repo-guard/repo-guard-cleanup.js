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
    if (!Array.isArray(value)) throw Error('invalid pending queue');
    return value;
  } catch (error) {
    if (error.code === 'ENOENT') return [];
    throw error;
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
  return run('git', ['--no-optional-locks', '-c', 'core.fsmonitor=false', ...args], cwd);
}

function mustGit(args, cwd) {
  const result = git(args, cwd);
  if (!result.ok) {
    throw new Error('git ' + args.join(' ') + ' başarısız: ' + (result.stderr || result.stdout || result.error || ''));
  }
  return result.stdout.trim();
}

function samePath(a, b) {
  return path.relative(path.resolve(a), path.resolve(b)) === '';
}

function parseWorktrees(cwd) {
  const raw = mustGit(['worktree', 'list', '--porcelain', '-z'], cwd);
  return raw.split('\0\0').filter(Boolean).map(block => {
    const lines = block.split('\0');
    const field = name => lines.find(line => line.startsWith(name + ' '))?.slice(name.length + 1);
    const branch = field('branch');
    return {
      path: field('worktree'), head: field('HEAD'),
      branch: branch?.startsWith('refs/heads/') ? branch.slice(11) : null,
      locked: lines.some(line => /^locked(?: |$)/.test(line)),
      prunable: lines.some(line => /^prunable(?: |$)/.test(line)),
    };
  });
}

function oid(root, ref) {
  const result = git(['rev-parse', '--verify', '--end-of-options', ref], root);
  return result.ok && /^[0-9a-f]{40,64}$/.test(result.stdout.trim()) ? result.stdout.trim() : null;
}

function mergedTarget(tree, root) {
  if (!tree.head || oid(root, 'refs/heads/' + tree.branch) !== tree.head) return null;
  for (const [name, ref] of [['main','refs/heads/main'], ['origin/main','refs/remotes/origin/main']]) {
    const head = oid(root, ref);
    if (head && git(['merge-base', '--is-ancestor', tree.head, head], root).ok) return {name, ref, head};
  }
  return null;
}

function pendingForRepo(cwd) {
  const pending = readPending();
  if (!pending.length) return [];
  const trees = parseWorktrees(cwd);
  const root = trees[0]?.path;
  return pending.filter(item => root && item?.status === 'pending' && item.main_root === root &&
    typeof item.root_path === 'string' && path.isAbsolute(item.root_path) &&
    !trees.some(t => samePath(t.path, item.root_path)) &&
    !fs.existsSync(item.root_path) && !/^main$/i.test(item.branch) &&
    /^[a-f0-9-]{8,36}$/.test(item.id) && !/[\r\n]/.test(item.root_path + item.branch));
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
    const quoted = psQuote(worktree + path.sep);
    const cimScript = `$items = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith(${quoted}, [System.StringComparison]::OrdinalIgnoreCase) } | ForEach-Object { [pscustomobject]@{ ProcessId = $_.ProcessId; Name = $_.Name; CommandLine = $_.CommandLine } }); $items | ConvertTo-Json -Compress`;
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
    // A path in a diagnostic argument is not sufficient proof of ownership.
    if (process.platform === 'linux') {
      if (!commandLine.includes(worktree)) continue;
      try {
        const cwd = fs.readlinkSync('/proc/' + pid + '/cwd');
        if (cwd !== worktree && !cwd.startsWith(worktree + path.sep)) continue;
      } catch { continue; }
    } else if (!commandLine.startsWith(worktree + path.sep)) continue;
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

function verifyTree(root, tree, target, evidence) {
  if (!tree.path || samePath(root, tree.path) || tree.prunable || !isDirectory(tree.path)) return 'worktree-missing';
  if (tree.locked) return 'worktree-locked';
  if (!samePath(fs.realpathSync(tree.path), tree.path) || !fs.lstatSync(path.join(tree.path, '.git')).isFile())
    return 'checkout-mismatch';
  const common = where => fs.realpathSync(mustGit(['rev-parse','--path-format=absolute','--git-common-dir'], where));
  if (!samePath(common(root), common(tree.path)) ||
      !samePath(mustGit(['rev-parse','--show-toplevel'], tree.path), tree.path) ||
      mustGit(['symbolic-ref','--quiet','HEAD'], tree.path) !== 'refs/heads/' + tree.branch ||
      oid(tree.path,'HEAD') !== tree.head || oid(root,target.ref) !== target.head) return 'checkout-mismatch';
  const status = git(['status','--porcelain=v1','-z','--untracked-files=all','--ignore-submodules=none'],tree.path);
  if (!status.ok) return 'worktree-status-failed';
  if (status.stdout) return 'worktree-dirty';
  // Git also removes ignored files. Never discard local evidence, secrets or user data.
  const ignored = git(['ls-files','--others','--ignored','--exclude-standard','-z'], tree.path);
  if (!ignored.ok) return 'ignored-files-unavailable';
  for (const file of ignored.stdout.split('\0').filter(Boolean)) {
    const parts = file.split('/');
    if (!parts.slice(0,-1).some(dir => BUILD_DIRS.includes(dir)) ||
        parts.some(dir => /^(?:evidence|proof|saved|credentials.*|local\.properties|\.env.*|.*(?:client-secret|service-account).*\.json|.*\.(?:env|jks|keystore|pem))$/i.test(dir))) return 'ignored-files';
  }
  for (const file of evidence) {
    const blob = oid(root,tree.head + ':' + file);
    if (!blob || blob !== oid(root,target.head + ':' + file) ||
        mustGit(['cat-file','-t',blob],root) !== 'blob') return 'evidence-mismatch';
  }
  return null;
}

function cleanupOne(mainRoot, tree, options) {
  const result = {
    branch:tree.branch, worktree:tree.path, status:'skipped', reason:null,
    build_dirs:[], processes:{source:'disabled',items:[],stopped:[],failed:[]},
    worktree_removed:false, branch_deleted:false, pending:null,
  };
  const skip = reason => Object.assign(result, {reason});
  if (!tree.branch || /^main$/i.test(tree.branch)) return skip('protected-branch');
  if (!tree.path || samePath(mainRoot,tree.path)) return skip('worktree-missing');
  if (tree.locked || tree.prunable) return skip(tree.locked ? 'worktree-locked' : 'worktree-missing');
  const target = mergedTarget(tree,mainRoot);
  if (!target) return skip('branch-not-merged');
  result.target = target.name;
  result.head = tree.head;
  result.target_head = target.head;
  if (options.expectHead && options.expectHead !== tree.head) return skip('head-changed');
  const check = () => verifyTree(mainRoot,tree,target,options.evidence);
  const reason = check();
  if (reason) return skip(reason);
  result.build_dirs = BUILD_DIRS.filter(name => isDirectory(path.join(tree.path,name)));
  if (options.stopProcesses) {
    const scan = scanProcesses(tree.path);
    if (scan.source === 'unavailable') return skip('process-check-unavailable');
    result.processes.source = scan.source;
    result.processes.items = scan.items.map(({ProcessId}) => ({ProcessId}));
  }
  if (!options.apply) return Object.assign(result,{status:'dry-run'});
  const changed = check();
  if (changed) return skip(changed);
  if (result.processes.items.length) {
    const live = scanProcesses(tree.path);
    if (live.source === 'unavailable') return skip('process-check-unavailable');
    const confirmed = live.items.filter(item => result.processes.items.some(p => p.ProcessId === item.ProcessId));
    Object.assign(result.processes,stopProcesses(confirmed));
    if (result.processes.failed.length) return skip('process-stop-failed');
    const dirty = check();
    if (dirty) return skip(dirty);
  }
  // Only Git removes the registered tree. Never recursively delete guessed build paths.
  if (!git(['worktree','remove','--',tree.path],mainRoot).ok) return skip('worktree-remove-failed');
  result.worktree_removed = true;
  result.pending = addPending({root_path:tree.path, branch:tree.branch, main_root:mainRoot, target:target.name});
  const stillMerged = () => oid(mainRoot,'refs/heads/' + tree.branch) === tree.head &&
    oid(mainRoot,target.ref) === target.head;
  if (!stillMerged()) return skip('ref-changed');
  let deleted = git(['branch','-d','--',tree.branch],mainRoot);
  if (!deleted.ok && target.name === 'origin/main' && stillMerged()) {
    deleted = git(['branch','-D','--',tree.branch],mainRoot);
  }
  if (!deleted.ok) return skip('branch-delete-failed');
  result.branch_deleted = true;
  return Object.assign(result,{status:'done'});
}

function parseArgs(argv) {
  const options = {
    apply: false, evidence: [], expectHead: null,
    stopProcesses: true,
    scan: false,
    branch: null,
    main: process.cwd(),
    ack: null,
    json: false,
  };
  for (let index = 0; index < argv.length; index += 1) {
    const value = argv[index];
    if (['--branch','--main','--ack','--expect-head','--evidence'].includes(value) &&
        (!argv[index+1] || argv[index+1].startsWith('-'))) throw Error('Eksik veya geçersiz değer: ' + value);
    if (value === '--evidence') {
      const file = argv[++index];
      if (path.isAbsolute(file) || /[:\\\r\n]/.test(file) || file.split('/').some(p => !p || p === '..' || p === '.'))
        throw Error('Kanıt yolu depo köküne göre verilmeli.');
      options.evidence.push(file);
    }
    else if (value === '--expect-head') options.expectHead = argv[++index];
    else if (value === '--apply') options.apply = true;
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
  if ((options.apply && options.scan) ||
      (argv.includes('--apply') && argv.includes('--dry-run')) ||
      ['--branch','--main','--expect-head','--apply','--ack'].some(flag=>argv.filter(x=>x===flag).length>1) ||
      (options.scan && options.branch) ||
      (options.ack && argv.length !== 2) || (options.scan && (options.expectHead || options.evidence.length)) ||
      (options.expectHead && !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(options.expectHead))) throw Error('Çelişen veya geçersiz seçenekler.');
  return options;
}

function usage() {
  console.log(`Usage:
  node repo-guard.js cleanup --branch <branch> [--expect-head <sha>] [--evidence <file> ...] [--apply] [--main <repo>] [--no-stop-processes] [--json]
  node repo-guard.js cleanup --scan [--main <repo>] [--no-stop-processes] [--json]
  node repo-guard.js cleanup --ack <id>

Default is dry-run. --apply removes merged worktree/build outputs/processes and writes a
codebase-memory pending cleanup record. Branch deletion uses -d first; -D only when the
branch is verified merged into origin/main.`);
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

function withLock(fn) {
  const lock = pendingPath() + '.lock';
  fs.mkdirSync(path.dirname(lock),{recursive:true,mode:0o700});
  const fd = fs.openSync(lock,'wx',0o600);
  try {
    readPending();
    return fn();
  } finally {
    fs.closeSync(fd);
    fs.unlinkSync(lock);
  }
}

function main(argv = []) {
  try { return executeCommand(argv); }
  catch { console.error('repo-guard: doğrulama, kilit veya kuyruk hatası. İşlem tamamlanmadı.'); return 2; }
}

function executeCommand(argv) {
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
    const removed = withLock(() => ackPending(options.ack));
    const value = { ack: options.ack, removed };
    console.log(JSON.stringify(value));
    return removed === 1 ? 0 : 1;
  }

  if (Object.keys(process.env).some(k => /^GIT_(?:DIR|COMMON_DIR|WORK_TREE|INDEX_FILE|OBJECT_DIRECTORY|ALTERNATE_OBJECT_DIRECTORIES|NAMESPACE)$/i.test(k))) {
    console.error('repo-guard: yönlendirilmiş Git ortamında temizlik yapılmaz.');
    return 2;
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
    candidates = others.filter((value) => value.branch && value.branch !== 'main' && mergedTarget(value, mainRoot));
  } else {
    usage();
    return 2;
  }

  const execute = () => candidates.map(candidate => cleanupOne(mainRoot,candidate,options));
  const results = options.apply ? withLock(execute) : execute();
  const summary = {
    main_root: mainRoot,
    apply: options.apply,
    stop_processes: options.stopProcesses,
    candidates: results.length,
    results,
  };
  if (options.apply) summary.log = writeLog(summary);
  if (options.json) {
    console.log(JSON.stringify(summary, null, 2));
  } else {
    console.log('repo-guard cleanup ' + (options.apply ? '(apply)' : '(dry-run)'));
    if (!results.length) console.log('  temizlenecek merge edilmiş worktree yok');
    for (const result of results) {
      console.log('  ' + result.branch + ' -> ' + result.status + (result.reason ? ' (' + result.reason + ')' : ''));
      if (result.worktree) console.log('    worktree: ' + result.worktree);
      if (result.build_dirs.length) console.log('    build dirs: ' + result.build_dirs.join(', '));
      if (result.processes.items.length) console.log('    processes: ' + result.processes.items.map((item) => item.ProcessId).join(', '));
      if (result.pending) console.log('    codebase-memory pending: ' + result.pending.id + ' root_path=' + result.pending.root_path);
    }
    if (summary.log) console.log('  log: ' + summary.log);
  }
  return results.some((result) => result.status === 'skipped') ? 1 : 0;
}

module.exports = { main, readPending, pendingPath, pendingForRepo };
