#!/usr/bin/env node
'use strict';
/*
 * repo-guard — Genel PreToolUse ve SessionStart koruma kancası (Codex + OpenCode/OpenChamber).
 *
 * Tüm projelerde ortak koruma kurallarını uygular:
 * - Gizli anahtar ve kimlik bilgisi dosyalarına (.env, *.pem, *.keystore, credentials*.json vb.) erişimi engeller
 * - Yıkıcı kabuk ve git komutlarını (rm -rf, git reset --hard, git clean -fd, git checkout --, git branch -D) engeller
 * - main dalına doğrudan commit/push işlemlerini engeller
 * - apply_patch ve MCP dosya araçlarını da aynı kurallardan geçirir
 * - Kaynak kod yazımlarında UTF-8/ANSI mojibake bozulmasını yakalar
 * - Birleşmiş worktree temizliği (`cleanup`) ve oturum açılışında bekleyen temizlik hatırlatması (`session`) sağlar
 *
 * Sözleşme: engelleme -> stdout'a JSON + stderr'e açıklama ve çıkış kodu 2.
 * Diğer tüm durumlar -> sessiz çıkış kodu 0.
 */

const fs = require('node:fs');
const path = require('node:path');

const SECRET_BASENAMES = new Set([
  '.env',
  'credentials',
  'credentials.json',
]);

if (process.env.REPO_GUARD_EXTRA_SECRETS) {
  for (const item of process.env.REPO_GUARD_EXTRA_SECRETS.split(',')) {
    const trimmed = item.trim().toLowerCase();
    if (trimmed) SECRET_BASENAMES.add(trimmed);
  }
}

const SECRET_PREFIXES = ['.env.'];
const SECRET_SUFFIXES = ['.env', '.pem', '.jks', '.keystore'];
const SECRET_REGEXES = [
  /^credentials.*\.json$/i,
  /^.*service-account.*\.json$/i,
  /^.*client-secret.*\.json$/i,
];
const WRITE_TOOLS = new Set(['Write', 'Edit', 'MultiEdit', 'NotebookEdit']);

let REPO_ROOT = process.cwd();

function norm(value) {
  return String(value || '').replace(/\\/g, '/');
}

function resolveRepoRoot(start) {
  let directory = path.resolve(start || process.cwd());
  for (let depth = 0; depth < 20; depth += 1) {
    if (fs.existsSync(path.join(directory, '.git'))) {
      return directory;
    }
    const parent = path.dirname(directory);
    if (parent === directory) break;
    directory = parent;
  }
  return path.resolve(start || process.cwd());
}

function secretReason(filePath) {
  if (!filePath) return null;
  const absolute = path.isAbsolute(filePath)
    ? path.resolve(filePath)
    : path.resolve(REPO_ROOT, filePath);
  const normalized = norm(absolute).toLowerCase();
  const base = path.basename(normalized);
  if (!base) return null;
  if (SECRET_BASENAMES.has(base)) return base;
  if (SECRET_PREFIXES.some((prefix) => base.startsWith(prefix))) return base;
  if (SECRET_SUFFIXES.some((suffix) => base.endsWith(suffix))) return base;
  if (SECRET_REGEXES.some((pattern) => pattern.test(base))) return base;
  if (normalized.endsWith('/.aws/credentials')) return '.aws/credentials';
  return null;
}

function warn(message) {
  process.stderr.write('[repo-guard] ' + message + '\n');
}

function deny(reason) {
  // Codex, çıkış kodu 2 durumunda engelleme gerekçesini stderr'den; JSON tüketicileri stdout'tan okur.
  process.stderr.write(reason + '\n');
  process.stdout.write(
    JSON.stringify({
      hookSpecificOutput: {
        hookEventName: 'PreToolUse',
        permissionDecision: 'deny',
        permissionDecisionReason: reason,
      },
    })
  );
  process.exit(2);
}

// Dal bilgisini doğrudan gerçek worktree üzerinden oku; gönderilen komuttaki takma adlara güvenme.
function gitRead(cwd, args, allowNoMatch = false) {
  const result = require('node:child_process').spawnSync('git', ['-C', cwd, ...args], {
    windowsHide: true, encoding: 'utf8', timeout: 1800, maxBuffer: 1024 * 1024,
  });
  if (allowNoMatch && result.status === 1 && !result.stderr) return '';
  if (result.status !== 0 || result.error) throw Error('Git bağlamı okunamadı');
  return result.stdout;
}

function safePushDestination(spec) {
  const parts = spec.replace(/^\+/, '').split(':');
  const dest = parts.at(-1);
  if (!dest || parts.length > 2 || /[*?$%\x60{}\[\]]/.test(spec)) return false;
  if (parts.length === 1 && /^(?:HEAD|@)$/i.test(dest)) return true;
  // Uzak depodaki sembolik HEAD main dalına işaret edebilir.
  return !/^(?:refs\/)?(?:heads\/)?(?:main|HEAD|@)$/i.test(dest);
}

function checkPush(cwd, branch, args) {
  let remote;
  const specs = [];
  let flags = true;
  for (let i = 0; i < args.length; i++) {
    const arg = args[i];
    if (flags && arg === '--') { flags = false; continue; }
    if (flags && arg.startsWith('-')) {
      if (arg === '--repo') { remote = args[++i]; if (!remote) return false; }
      else if (arg.startsWith('--repo=')) remote = arg.slice(7);
      else if (arg === '--push-option' || arg === '-o' || arg === '--receive-pack' || arg === '--exec') i++;
      else if (!/^(?:-[ufqvn46]+|--(?:set-upstream|quiet|verbose|porcelain|progress|dry-run|atomic|force|force-with-lease|force-if-includes|follow-tags|tags|delete|no-verify|thin|no-thin|ipv4|ipv6)|--(?:force-with-lease|push-option|receive-pack|exec)=.+)$/.test(arg)) return false;
    } else if (remote === undefined) remote = arg;
    else specs.push(arg);
  }
  const config = new Map();
  const entries = gitRead(cwd, ['config', '--null', '--includes', '--get-regexp',
    '^(push\\.default|remote\\.pushdefault|remote\\..+\\.(push|mirror|url)|branch\\..+\\.(merge|remote|pushremote))$'], true);
  for (const entry of entries.split('\0')) {
    const pos = entry.indexOf('\n');
    const key = pos < 0 ? entry : entry.slice(0, pos);
    if (!/^(push\.default|remote\.|branch\.)/.test(key)) continue;
    if (!config.has(key)) config.set(key, []);
    config.get(key).push(pos < 0 ? 'true' : entry.slice(pos + 1));
  }
  const last = key => config.get(key)?.at(-1);
  const prefix = 'branch.' + branch + '.';
  const remotes = [...config.keys()].filter(k => /^remote\..+\.url$/.test(k));
  remote ??= last(prefix + 'pushremote') || last('remote.pushdefault') || last(prefix + 'remote') ||
    (remotes.length === 1 ? remotes[0].slice(7, -4) : 'origin');
  if (!remote || /[$%\x60]/.test(remote) || /^(true|yes|on|1)$/i.test(last('remote.' + remote + '.mirror'))) return false;
  if (specs.length) return specs.every(s => safePushDestination(s) &&
    !(branch.toLowerCase() === 'main' && /^\+?(HEAD|@)$/i.test(s)));
  if (branch.toLowerCase() === 'main') return false;
  const configured = config.get('remote.' + remote + '.push');
  if (configured) return configured.every(safePushDestination);
  const mode = (last('push.default') || 'simple').toLowerCase();
  if (mode === 'current' || mode === 'simple') return true;
  if (mode === 'upstream' || mode === 'tracking') {
    const upstream = config.get(prefix + 'merge');
    return !!upstream?.length && upstream.every(safePushDestination);
  }
  return false;
}

function checkGitWrites(command, cwd) {
  if (!/\b(?:commit|push)\b/i.test(command)) return;
  // Kabuk komutlarını ayırırken tırnaklı yol, mesaj ve refspec değerlerini koru.
  const tokens = String(command).replace(/[\x60\\]\r?\n/g, '').match(/(?:[^\s"';&|(){}]+|"[^"]*"|'[^']*')+|&&|[;&|(){}\r\n]/g) || [];
  let context = cwd;
  let switched;
  let args = [];
  for (const word of [...tokens, ';']) {
    if (!/^(?:&&|[;&|(){}\r\n])$/.test(word)) {
      args.push(word.replace(/["']/g, ''));
      continue;
    }
    const parts = args;
    args = [];
    const prior = switched;
    if (switched && word !== '&&') { context = null; switched = undefined; }
    if (!parts.length) continue;
    if (/^\$[\w:]+$/.test(parts[0]) && parts[1] === '=') parts.splice(0, 2);
    if (!parts.length) continue;
    const executable = norm(parts.shift()).replace(/^\$[\w:]+=/, '').split('/').pop().toLowerCase();
    if (/^(cd|chdir|set-location|sl|pushd|push-location)$/.test(executable)) {
      const dir = parts.find(p => !/^(-literalpath|-path|\/d)$/i.test(p));
      context = dir && !/[$%\x60]/.test(dir) && context ? path.resolve(context, dir) : null;
      continue;
    }
    if (/^(popd|pop-location)$/.test(executable)) { context = null; continue; }
    if (!/^git(?:\.exe)?$/.test(executable)) continue;
    let target = prior ? prior.cwd : context;
    while (parts[0]?.startsWith('-')) {
      const flag = parts.shift();
      if (flag === '-C' || flag.startsWith('-C')) {
        const dir = flag.slice(2) || parts.shift();
        target = dir && target && !/[$%\x60]/.test(dir) ? path.resolve(target, dir) : null;
      } else if (flag === '-c' && /^(?:user\.(?:name|email|useConfigOnly)|commit\.gpgSign|core\.quotepath)=/i.test(parts[0])) {
        parts.shift();
      } else if (!/^(--no-pager|--paginate|-p|--no-optional-locks|--no-replace-objects)$/.test(flag)) {
        if (flag === '-c' || flag === '--git-dir' || flag === '--work-tree' || flag === '--config-env') parts.shift();
        target = null;
      }
    }
    const action = (parts.shift() || '').toLowerCase();
    if (action === 'switch' || action === 'checkout') {
      const create = action === 'switch' ? '-c' : '-b';
      const next = parts[0] === create && parts.length === 2 ? parts[1] : null;
      if (word === '&&' && target === context && next && /^[a-zA-Z0-9_][\w./-]*$/.test(next)) {
        switched = { cwd: target, branch: next };
      } else { context = null; switched = undefined; }
      continue;
    }
    if (action !== 'commit' && action !== 'push') continue;
    let permitted = false;
    try {
      if (target) {
        const ref = gitRead(target, ['symbolic-ref', '--quiet', 'HEAD']).trim();
        const branch = prior?.cwd === target ? prior.branch : ref.startsWith('refs/heads/') && ref.slice(11);
        permitted = branch && (action === 'commit' ? branch.toLowerCase() !== 'main' : checkPush(target, branch, parts));
      }
    } catch {
      // Git meta verisi eksikse veya hedef belirsizse yazmaya asla izin verme.
    }
    if (!permitted) deny('Global repo-guard: git ' + action +
      ' için main dışındaki dal ve hedef doğrulanmalıdır. Çalışma dalını kullanın ve main için PR açın.');
  }
}

function checkBash(command, cwd) {
  const value = norm(command);
  const segment = '(?:^|[;&|\\r\\n])[ \\t]*';
  const git = 'git(?:\\s+-C\\s+(?:"[^"]*"|\'[^\']*\'|\\S+))?';

  checkGitWrites(command, cwd);
  if (new RegExp(segment + git + '\\s+reset\\s+--hard\\b', 'i').test(value)) {
    deny('Global repo-guard: `git reset --hard` yerel değişiklikleri geri döndürülemez biçimde siler.');
  }
  if (
    new RegExp(segment + git + '\\s+clean\\b[^\\n;&|]*-[a-zA-Z]*f[a-zA-Z]*d', 'i').test(value) ||
    new RegExp(segment + git + '\\s+clean\\b[^\\n;&|]*-f\\b[^\\n;&|]*-d\\b', 'i').test(value)
  ) {
    deny('Global repo-guard: `git clean -fd` izlenmeyen dosyaları siler.');
  }
  if (new RegExp(segment + git + '\\s+checkout\\s+--\\s', 'i').test(value)) {
    deny('Global repo-guard: `git checkout --` yerel değişiklikleri siler.');
  }
  if (new RegExp(segment + git + '\\s+branch\\s+-D\\b', 'i').test(value)) {
    deny('Global repo-guard: `git branch -D` dalı zorla siler.');
  }
  if (/\brm\b[^\n;&|]*-[a-zA-Z]*r[a-zA-Z]*f/i.test(value) || /\brm\b[^\n;&|]*-r\b[^\n;&|]*-f\b/i.test(value)) {
    deny('Global repo-guard: `rm -rf` yıkıcı dosya silme komutu engellendi.');
  }
  if (/\bRemove-Item\b[^\n;&|]*-Recurse/i.test(value)) {
    deny('Global repo-guard: `Remove-Item -Recurse` yıkıcı dosya silme komutu engellendi.');
  }

  const readCommand = /^\s*(cat|type|head|tail|less|more|strings|xxd|base64|cp|scp|curl\s+-T|git\s+diff|grep|rg|Select-String|Get-Content)\b/i;
  for (const part of value.split(/\r?\n|&&|\|\||[;|]/)) {
    if (!readCommand.test(part)) continue;
    for (const rawToken of part.split(/\s+/)) {
      const token = rawToken.replace(/^["'`]+|[,"']+$/g, '');
      if (!token || token.startsWith('-')) continue;
      const secret = secretReason(token);
      if (secret) {
        deny('Global repo-guard: `' + secret + '` gizli anahtar/kimlik dosyası okunamaz veya kopyalanamaz.');
      }
    }
  }
}

function checkMojibake(input) {
  const content =
    typeof input.content === 'string'
      ? input.content
      : typeof input.new_string === 'string'
        ? input.new_string
        : typeof input.text === 'string'
          ? input.text
          : null;
  // Tekil geçerli UTF-8 harflerini (hâlâ, Åland) bozmadan Windows-1252/Latin-1 ikili bozulmalarını yakala.
  if (content && /[ÃÄÅâ][\u0080-\u00bf€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ]/u.test(content)) {
    deny(
      'Global repo-guard: Yazılan içerikte UTF-8/ANSI mojibake kalıntısı var. Kaynağı UTF-8 olarak okuyup yeniden yazın.'
    );
  }
}

function checkFileTool(tool, filePath, input = {}) {
  if (!filePath) return;
  const absolute = path.isAbsolute(filePath) ? path.resolve(filePath) : path.resolve(REPO_ROOT, filePath);
  const secret = secretReason(absolute);
  if (secret) {
    deny(
      'Global repo-guard: `' +
        secret +
        '` gizli anahtar/kimlik dosyası okunamaz veya yazılamaz. Anahtarlar Git\'e, derleme çıktısına veya günlüğe kopyalanmaz.'
    );
  }

  if (!WRITE_TOOLS.has(tool)) return;

  if (/\.(sql|ts|js|toml)$/i.test(absolute)) {
    checkMojibake(input);
  }
}

function checkApplyPatch(command) {
  const patch = String(command || '');
  if (!patch.trim()) return;
  let currentPath = '';
  let addedLines = [];

  const flush = () => {
    if (!currentPath) return;
    const content = addedLines.join('\n');
    checkFileTool('Write', currentPath, content ? { content } : {});
    currentPath = '';
    addedLines = [];
  };

  for (const line of patch.split(/\r?\n/)) {
    const fileMatch = /^\*\*\* (?:Add|Update|Delete) File:\s*(.+?)\s*$/.exec(line);
    const moveMatch = /^\*\*\* Move to:\s*(.+?)\s*$/.exec(line);
    if (fileMatch) {
      flush();
      currentPath = fileMatch[1];
      checkFileTool('Write', currentPath, {});
      continue;
    }
    if (moveMatch) {
      flush();
      currentPath = moveMatch[1];
      checkFileTool('Write', currentPath, {});
      continue;
    }
    if (/^\*\*\* End Patch\s*$/.test(line)) {
      flush();
      break;
    }
    if (currentPath && line.startsWith('+') && !line.startsWith('+++')) {
      addedLines.push(line.slice(1));
    }
  }
  flush();
}

function checkMcpTool(tool, input) {
  const targets = [input.file_path, input.filePath, input.path, input.filename, input.source, input.destination];
  if (Array.isArray(input.paths)) targets.push(...input.paths);
  const writeLike = /(write|edit|create|delete|remove|move|rename|patch)/i.test(tool);
  for (const target of targets) {
    if (typeof target === 'string' && target) checkFileTool(writeLike ? 'Write' : 'Read', target, input);
  }
}

function main() {
  let raw;
  try {
    raw = fs.readFileSync(0, 'utf8');
  } catch (error) {
    warn('stdin okunamadı: ' + (error && error.message ? error.message : String(error)));
    return;
  }

  let payload;
  try {
    payload = JSON.parse(raw);
  } catch (error) {
    warn('hook yükü JSON değil: ' + (error && error.message ? error.message : String(error)));
    return;
  }

  if (!payload || typeof payload !== 'object') {
    warn('hook yükü nesne değil');
    return;
  }

  const tool = payload.tool_name ? String(payload.tool_name) : '';
  const input = payload.tool_input || {};
  const cwd = typeof payload.cwd === 'string' && payload.cwd ? payload.cwd : process.cwd();
  REPO_ROOT = resolveRepoRoot(cwd);

  try {
    if (tool === 'Bash' || tool === 'exec_command' || tool === 'shell_command') {
      checkBash(input.command || input.cmd || '', input.workdir ? path.resolve(cwd, input.workdir) : cwd);
    }
    else if (tool === 'apply_patch') checkApplyPatch(input.command || '');
    else if (['Read', 'Edit', 'Write', 'MultiEdit', 'NotebookEdit'].includes(tool)) {
      checkFileTool(tool, input.file_path || input.notebook_path || '', input);
    } else if (tool.startsWith('mcp__')) {
      checkMcpTool(tool, input);
    }
  } catch (error) {
    warn('hook hatası: ' + (error && error.message ? error.message : String(error)));
    return;
  }
}

if (process.argv[2] === 'cleanup') {
  process.exitCode = require('./repo-guard-cleanup').main(process.argv.slice(3));
} else if (process.argv[2] === 'session') {
  process.exitCode = require('./repo-guard-session').main();
} else {
  main();
}
