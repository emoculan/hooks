#!/usr/bin/env node
'use strict';
/*
 * repo-guard — shared Codex and workspace guard.
 *
 * Applies the generic protections from the project-local repo guards to every
 * project: secret/credential files, destructive shell/git commands, apply_patch
 * and MCP file tools. Android gate/emulator, Supabase review and extracted/APK
 * rules activate only when the project has the matching marker.
 *
 * Contract: deny -> JSON on stdout and exit 2. All other paths -> silent exit 0.
 */

const fs = require('node:fs');
const path = require('node:path');

const SECRET_BASENAMES = new Set([
  '.env',
  'credentials',
  'credentials.json',
  'local.properties',
  '.update-announce-secret',
]);

for (const name of (process.env.REPO_GUARD_EXTRA_SECRETS || '').split(',')) {
  if (name.trim()) SECRET_BASENAMES.add(name.trim().toLowerCase());
}
const SECRET_PREFIXES = ['.env.'];
const SECRET_SUFFIXES = ['.env', '.pem', '.jks', '.keystore'];
const SECRET_REGEXES = [/^credentials.*\.json$/i, /service-account.*\.json$/i, /client-secret.*\.json$/i];
const WRITE_TOOLS = new Set(['Write', 'Edit', 'MultiEdit', 'NotebookEdit']);

let REPO_ROOT = process.cwd();
let requestCwd = process.cwd();
let checkScope;
function checkWrite(target, operation, args, customIndex) {
  try { checkScope(target, operation, args, customIndex); }
  catch { deny('Repo Guard: main dışındaki Git hedefi veya dosya kapsamı doğrulanamadı. Repo, worktree, dal ve görevi kontrol edin. scope status kullanın.'); }
}

function norm(value) {
  return String(value || '').replace(/\\/g, '/');
}

function isDirectory(value) {
  try {
    return fs.statSync(value).isDirectory();
  } catch (error) {
    return false;
  }
}

function resolveRepoRoot(start) {
  let directory = path.resolve(start || process.cwd());
  for (let depth = 0; depth < 20; depth += 1) {
    if (
      fs.existsSync(path.join(directory, '.git')) ||
      fs.existsSync(path.join(directory, 'settings.gradle.kts')) ||
      isDirectory(path.join(directory, 'supabase'))
    ) {
      return directory;
    }
    const parent = path.dirname(directory);
    if (parent === directory) break;
    directory = parent;
  }
  return path.resolve(start || process.cwd());
}

function projectFile(relative) {
  return path.join(REPO_ROOT, relative);
}

function hasProjectFile(relative) {
  return fs.existsSync(projectFile(relative));
}

function isAndroidProject() {
  return (
    hasProjectFile('settings.gradle.kts') ||
    hasProjectFile('scripts/gate.cmd') ||
    hasProjectFile('scripts/gate.sh') ||
    hasProjectFile('scripts/android-device.cmd')
  );
}

function hasGradleGate() {
  return hasProjectFile('scripts/gate.cmd') || hasProjectFile('scripts/gate.sh');
}

function hasAndroidDeviceScript() {
  return hasProjectFile('scripts/android-device.cmd');
}

function hasSupabase() {
  return isDirectory(projectFile('supabase'));
}

// Hooks can stop a write and instruct the agent. Only the conversation can
// display a question card and establish what the user actually approved.
function migrationApproval() {
  const marker = path.join(process.env.CODEX_HOME || path.join(require('node:os').homedir(), '.codex'), 'hooks', 'question_gate.py');
  const script = /^[\p{L}\p{N}_.:\\/~-]+$/u.test(marker) ? marker : '"' + marker + '"';
  return [
    'Migration öncesinde dosyayı, doğrulanmış hedefi (yerel test veya uzak proje), etkiyi ve geri alma yolunu belirt.',
    'Aynı işlem ve hedef için açık onay yoksa önce python3 -S ' + script +
      ' ask --summary "<kısa özet>" --question "<karttaki tam soru>" çalıştır, hemen ardından request_user_input_async kartını aç.',
    'Kartta “<dosya> migration’ını <hedef> üzerinde uygulamak istiyorum, onaylıyor musun?” diye sor.',
    'Yalnız dosya düzenlenecekse kartta bunu söyle. Açık onayı bekle. Sessizlik, soru veya kaydın temizlenmesi onay değildir.',
    'Bağımsız inceleme ve onaydan sonra yalnız ilgili dosyaya geçici security-contract kaydı ekle, işi bitirince kaldır.',
    'Dosya izni veritabanı uygulama izni vermez. Yalnız onaylanan hedefe uygula ve doğrula. Yerel izinle uzak işlem yapma.',
  ].join(' ');
}

function hasExtractedDirectory() {
  return isDirectory(projectFile('extracted'));
}

function isUnder(target, relative) {
  const absolute = path.resolve(target);
  const base = path.resolve(REPO_ROOT, relative);
  return absolute === base || absolute.startsWith(base + path.sep);
}

function secretReason(filePath) {
  if (!filePath) return null;
  const absolute = path.isAbsolute(filePath)
    ? path.resolve(filePath)
    : path.resolve(requestCwd, filePath);
  const normalized = norm(absolute).toLowerCase();
  const base = path.basename(normalized);
  if (!base) return null;
  if (base === 'local.properties' && !isAndroidProject() && !isDirectory(path.join(REPO_ROOT,'supabase')) && !(process.env.REPO_GUARD_EXTRA_SECRETS || '').toLowerCase().includes(base)) return null;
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
  // Codex reads the blocking reason from stderr on exit 2.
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

// Resolve the branch in the actual worktree. Never run the submitted shell
// command, its aliases or its user-supplied options to determine the target.
function gitRead(cwd, args, allowNoMatch = false) {
  const result = require('node:child_process').spawnSync('git', ['-C', cwd, ...args], {
    windowsHide: true, encoding: 'utf8', timeout: 1800, maxBuffer: 1024 * 1024,
  });
  if (allowNoMatch && result.status === 1 && !result.stderr) return '';
  if (result.status !== 0 || result.error) throw Error('Git context unavailable');
  return result.stdout;
}

function safePushDestination(spec) {
  const parts = spec.replace(/^\+/, '').split(':');
  const dest = parts.at(-1);
  if (!dest || parts.length > 2 || /[*?$%\x60{}\[\]]/.test(spec)) return false;
  if (parts.length === 1 && /^(?:HEAD|@)$/i.test(dest)) return true;
  // Symbolic HEAD on a remote can point at main.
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

function commandName(word) {
  return norm(word).split('/').pop().toLowerCase().replace(/\.exe$/, '');
}

// Resolve common shell prefixes without executing the submitted command.
// An index changes what is staged, whereas a Git directory changes the target.
function unwrapCommand(parts, cwd) {
  let env = false;
  let customIndex = false;
  while (parts.length) {
    const arg = parts[0];
    if (/^[a-z_]\w*=/i.test(arg)) {
      if (/^GIT_(?:DIR|COMMON_DIR|WORK_TREE|NAMESPACE|CONFIG\w*)=/i.test(arg)) cwd = null;
      if (/^GIT_INDEX_FILE=/i.test(arg)) customIndex = true;
    } else if (commandName(arg) === 'env') {
      env = true;
    } else if (env && /^(?:-C|--chdir)(?:=|$)/.test(arg)) {
      const dir = arg.includes('=') ? arg.slice(arg.indexOf('=') + 1) : parts.splice(1, 1)[0];
      cwd = cwd && dir && !/[$%\x60]/.test(dir) ? path.resolve(cwd, dir) : null;
    } else if (env && /^(?:-u|--unset)$/.test(arg)) {
      parts.splice(1, 1);
    } else if (env && /^-/.test(arg)) {
      if (!/^(?:--|-i|--ignore-environment|--unset=.+)$/.test(arg)) cwd = null;
    } else if (/^(?:command|exec|time)$/.test(arg)) {
      if (parts[1] === '--') parts.splice(1, 1);
    } else break;
    parts.shift();
  }
  return {target:cwd, customIndex};
}

function checkGitTarget(action, target, prior, parts, customIndex) {
  checkWrite(target,action,parts,customIndex);
  try {
    if (target) {
      const ref = gitRead(target, ['symbolic-ref', '--quiet', 'HEAD']).trim();
      const branch = prior?.cwd === target ? prior.branch : ref.startsWith('refs/heads/') && ref.slice(11);
      if (branch && (action === 'commit' ? branch.toLowerCase() !== 'main' : checkPush(target, branch, parts))) return;
    }
  } catch {
    // Missing metadata cannot establish a safe target.
  }
  deny('Global repo-guard: git ' + action +
    ' için main dışındaki dal ve hedef doğrulanmalıdır. Çalışma dalını kullanın ve main için PR açın.');
}

function checkShellPath(cwd, file) {
  if (!cwd || !file || /[$\x60]/.test(file)) deny('Repo Guard: yazma yolu doğrulanamadı.');
  if (file === '/dev/null' || file === 'NUL') return;
  const root = REPO_ROOT;
  try { checkFileTool('Write',path.resolve(cwd,file)); }
  finally { REPO_ROOT = root; }
}

// Strip only the current shell's quoting, keeping inner quotes for sh -c.
function shellWord(raw) {
  return raw.replace(/'([^']*)'|"((?:\\.|[^"\\])*)"|\\(.)/g, (text, single, double, escaped) => {
    if (single !== undefined) return single;
    if (double !== undefined) return double.replace(/\\(["\\$`])/g, '$1');
    return process.platform === 'win32' ? text : escaped;
  });
}

function readHereDoc(source, token, {delimiter, stripTabs}) {
  const start = token.lastIndex;
  for (let pos = start; pos < source.length;) {
    const end = source.indexOf('\n', pos);
    const line = source.slice(pos, end).replace(/\r$/, '');
    if ((stripTabs ? line.replace(/^\t+/, '') : line) === delimiter) {
      token.lastIndex = end + 1;
      return source.slice(start, pos);
    }
    pos = end + 1;
  }
  deny('Repo Guard: çok satırlı girdinin sonu doğrulanamadı.');
}

function* shellCommands(command) {
  // Keep operators separate from adjacent words, quoted fragments and escapes.
  const token = /#[^\r\n]*|(&>>?|>[>&|]?|<<<|<<-?|<[>&]?)|(&&|\|\||[;&|(){}]|\r?\n|\r)|(?:[^\s"'\\<>;&|(){}]|\\.|"(?:\\.|[^"\\])*"|'[^']*')+/g;
  const source = String(command).replace(/[\x60\\]\r?\n/g, '') + '\n';
  const line = [];
  let parts = [], outputs = [], hereDocs = [];
  let match, redirect;
  while ((match = token.exec(source))) {
    const [word, operator, separator] = match;
    if (word.startsWith('#')) continue;
    if (redirect) {
      if (operator || separator) deny('Repo Guard: yönlendirme hedefi doğrulanamadı.');
      const value = shellWord(word);
      if (redirect === '<<' || redirect === '<<-') {
        hereDocs.push({delimiter:value, stripTabs:redirect === '<<-', quoted:word !== value});
      } else if (redirect.includes('>') && !(redirect === '>&' && /^(?:\d+-?|-)$/.test(value))) {
        outputs.push(value);
      }
      redirect = undefined;
      continue;
    }
    if (operator) { redirect = operator; continue; }
    if (!separator) {
      // A number before an operator is an fd only if it isn't already a target (2>&1>file).
      if (!/^\d+$/.test(word) || !/[<>]/.test(source[token.lastIndex])) parts.push(shellWord(word));
      continue;
    }
    // Here-documents start after the complete command line, including any pipeline.
    line.push({parts, outputs, hereDocs, separator});
    parts = []; outputs = []; hereDocs = [];
    if (!separator.endsWith('\n')) continue;
    const literal = line.every(cmd => cmd.hereDocs.every(doc => doc.quoted));
    let piped = [];
    for (const cmd of line) {
      const inputs = literal && cmd.hereDocs.length
        ? cmd.hereDocs.map(doc => readHereDoc(source,token,doc)) : piped;
      yield {...cmd, inputs};
      piped = cmd.separator === '|' ? inputs : [];
    }
    line.length = 0;
  }
}

function checkGitWrites(command, cwd, depth = 0, inheritedIndex = false) {
  if (!/\b(?:commit|push|add|restore|reset|switch|checkout|merge|rebase|cherry-pick|revert|stash|apply|am|rm|mv|branch|worktree|cp|tee|touch|mkdir|install)\b|>/i.test(command)) return;
  if (depth > 5) deny('Global repo-guard: iç içe komutta main dışındaki hedef doğrulanamadı.');
  let context = cwd;
  let switched, previous;
  const subshells = [];
  for (const {parts, outputs, inputs, separator} of shellCommands(command)) {
    // Blank lines after && or || do not make a conditional unset unconditional.
    const conditional = ['&&','||','|'].includes(previous);
    if (conditional && !parts.length && !outputs.length && !separator.trim()) continue;
    if (previous === '(') subshells.push({context, inheritedIndex, switched});
    if (previous === ')' && subshells.length) ({context, inheritedIndex, switched} = subshells.pop());
    // The shell opens files before executing env -C, cd or a nested shell.
    for (const file of outputs) checkShellPath(context,file);
    if (!conditional && !['&','|'].includes(separator) &&
        parts.length === 2 && parts[0] === 'unset' && parts[1] === 'GIT_INDEX_FILE') inheritedIndex = false;
    previous = separator;
    const prior = switched;
    if (switched && separator !== '&&') { context = null; switched = undefined; }
    if (!parts.length) continue;
    if (/^\$[\w:]+$/.test(parts[0]) && parts[1] === '=') parts.splice(0, 2);
    let {target, customIndex} = unwrapCommand(parts, prior ? prior.cwd : context);
    if (!parts.length) {
      if (customIndex) inheritedIndex = true;
      continue;
    }
    const executable = commandName(parts.shift().replace(/^\$[\w:]+=/, ''));
    if (executable === 'export' && parts.some(p => /^GIT_INDEX_FILE=/i.test(p))) inheritedIndex = true;
    customIndex ||= inheritedIndex;
    if (/^(cd|chdir|set-location|sl|pushd|push-location)$/.test(executable)) {
      const dir = parts.find(p => !/^(-literalpath|-path|\/d)$/i.test(p));
      context = dir && !/[$%\x60]/.test(dir) && target ? path.resolve(target, dir) : null;
      switched = undefined;
      continue;
    }
    if (/^(popd|pop-location)$/.test(executable)) { context = null; switched = undefined; continue; }
    const shell = /^(?:ba|da|z|k)?sh$/.test(executable);
    if (shell) {
      const option = parts.findIndex(p => /^-[a-zA-Z]*c[a-zA-Z]*$/.test(p));
      if (option >= 0 && parts[option + 1]) {
        checkGitWrites(parts[option + 1], target, depth + 1, customIndex);
        continue;
      }
    }
    if (shell || executable === 'source' || executable === '.') {
      for (const input of inputs) checkGitWrites(input, target, depth + 1, customIndex);
    }
    // Only concrete, visible shell writes can be attributed here.
    const checkPath = file => checkShellPath(target,file);
    if (['touch','mkdir','tee','rm'].includes(executable)) {
      for (const file of parts.filter(p => !p.startsWith('-'))) checkPath(file);
    }
    if (['cp','mv','install'].includes(executable)) {
      const files = parts.filter(p=>!p.startsWith('-'));
      if (files.length) checkPath(files.at(-1));
      if (executable === 'mv') for (const file of files.slice(0,-1)) checkPath(file);
    }
    if (executable !== 'git') {
      // Visible commit requests get an early check. Only Git itself can see
      // the actual target selected by a script or a child process at runtime.
      if ((shell || /^(?:python(?:\d+(?:\.\d+)?)?|node|nodejs|ruby|perl|pwsh|powershell)$/.test(executable)) &&
          parts.some(p => p === 'commit' ||
            /\bgit(?:\.exe)?["']\s*,\s*["']commit["']/i.test(p) ||
            /\b(?:system|exec|execSync|popen|run|check_output|check_call)\s*\(\s*["']git\s+commit\b/i.test(p))) {
        checkGitTarget('commit', target, prior, [], customIndex);
      }
      continue;
    }
    while (parts[0]?.startsWith('-')) {
      const flag = parts.shift();
      if (flag === '-C' || flag.startsWith('-C')) {
        const dir = flag.slice(2) || parts.shift();
        target = dir && target && !/[$%\x60]/.test(dir) ? path.resolve(target, dir) : null;
      } else if (flag === '-c' && /^(?:(?:user\.(?:name|email|useConfigOnly)|commit\.gpgSign|core\.quotepath)=|core\.fsmonitor=false$)/i.test(parts[0])) {
        parts.shift();
      } else if (!/^(--no-pager|--paginate|-p|--no-optional-locks|--no-replace-objects)$/.test(flag)) {
        if (flag === '-c' || flag === '--git-dir' || flag === '--work-tree' || flag === '--config-env') parts.shift();
        target = null;
      }
    }
    const action = (parts.shift() || '').toLowerCase();
    if (['add','restore','reset','switch','checkout','merge','rebase','cherry-pick','revert','stash','apply','am','rm','mv'].includes(action) ||
        (action === 'branch' && parts.length && !parts.some(p=>['--list','--show-current','-a','-r','-v','-vv'].includes(p))) ||
        (action === 'worktree' && parts[0] !== 'list')) checkWrite(target,action,parts);
    if (action === 'switch' || action === 'checkout') {
      const create = action === 'switch' ? '-c' : '-b';
      const next = parts[0] === create && parts.length === 2 ? parts[1] : null;
      if (separator === '&&' && target === context && next && /^[a-zA-Z0-9_][\w./-]*$/.test(next)) {
        switched = { cwd: target, branch: next };
      } else { context = null; switched = undefined; }
      continue;
    }
    if (action === 'commit' || action === 'push') checkGitTarget(action, target, prior, parts, customIndex);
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
  if (hasGradleGate() && /(^|[;&|\r\n])[ \t]*\.{0,2}\/?gradlew(\.bat)?\s/i.test(value)) {
    deny(
      'Global repo-guard: Bu projede Gradle yalnız `scripts/gate.cmd <task>` (POSIX: `scripts/gate.sh <task>`) üzerinden çalıştırılır.'
    );
  }
  if (hasAndroidDeviceScript() && /(-no-window|--no-window|-headless|--headless)/i.test(value)) {
    deny('Global repo-guard: Bu projede emülatör başlıksız/headless başlatılamaz. `scripts/android-device.cmd start <AVD>` kullanın.');
  }
  if (hasAndroidDeviceScript() && (/\badb(\.exe)?\s+emu\s+kill\b/i.test(value) || /\bemulator(\.exe)?\s+-kill\b/i.test(value))) {
    deny('Global repo-guard: Başka bir instance\'ı kapatmak için `adb emu kill`/`emulator -kill` kullanılamaz.');
  }

  const readCommand = /^\s*(cat|type|head|tail|less|more|strings|xxd|base64|cp|scp|curl\s+-T|git\s+diff|grep|rg|Select-String|Get-Content)\b/i;
  for (const segment of value.split(/\r?\n|&&|\|\||[;|]/)) {
    if (!readCommand.test(segment)) continue;
    for (const rawToken of segment.split(/\s+/)) {
      const token = rawToken.replace(/^["'`]+|[,"']+$/g, '');
      if (!token || token.startsWith('-')) continue;
      const secret = secretReason(token);
      if (secret) {
        deny('Global repo-guard: `' + secret + '` secret/credential dosyası okunamaz veya kopyalanamaz.');
      }
    }
  }
}

function readGrants(relative) {
  const fullPath = projectFile('.codex/grants.json');
  try {
    const grants = JSON.parse(fs.readFileSync(fullPath, 'utf8'));
    const list = Array.isArray(grants) ? grants : [grants];
    return list.some((grant) => grant && grant.path === relative && grant.kind === 'security-contract');
  } catch (error) {
    if (fs.existsSync(fullPath)) {
      warn('grants dosyası okunamadı: ' + fullPath + ': ' + (error && error.message ? error.message : String(error)));
    }
    return false;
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
  // A single letter (hâlâ, Åland) or currency symbol is valid UTF-8.
  // Match common UTF-8 bytes misdecoded as Windows-1252 or Latin-1 in pairs.
  if (content && /[ÃÄÅâ][\u0080-\u00bf€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ]/u.test(content)) {
    deny(
      'Global repo-guard: Yazılan içerikte UTF-8/ANSI mojibake kalıntısı var. Kaynağı UTF-8 olarak okuyup yeniden yazın.'
    );
  }
}

function checkFileTool(tool, filePath, input = {}) {
  if (!filePath) return;
  const absolute = path.isAbsolute(filePath) ? path.resolve(filePath) : path.resolve(requestCwd, filePath);
  REPO_ROOT = resolveRepoRoot(path.dirname(absolute));
  const secret = secretReason(absolute);
  if (secret) {
    deny(
      'Global repo-guard G-01: `' +
        secret +
        '` secret/credential dosyası okunamaz veya yazılamaz. Anahtarlar Git\'e, build çıktısına veya loga kopyalanmaz.'
    );
  }

  if (!WRITE_TOOLS.has(tool)) return;
  checkWrite(absolute);

  if (hasExtractedDirectory() && isUnder(absolute, 'extracted')) {
    deny('Global repo-guard R-02: `extracted/` salt okunurdur; bu dizine yazma engellendi.');
  }
  if (/\.(apk|apkm)$/i.test(absolute)) {
    deny('Global repo-guard R-02: `*.apk`/`*.apkm` paket dosyaları değiştirilemez.');
  }

  if (hasSupabase()) {
    const relative = path.relative(REPO_ROOT, absolute).replace(/\\/g, '/');
    const isMigration = relative.startsWith('supabase/migrations/') && /\.(sql|psql)$/i.test(relative);
    const isEdgeFunction = relative.startsWith('supabase/functions/');
    if ((isMigration || isEdgeFunction) && !readGrants(relative)) {
      deny(
        'Global repo-guard A-02: `' +
          relative +
          '` güvenlik/backend contract değişikliğidir. ' +
          (isMigration
            ? 'İzin dosyası `.codex/grants.json`. ' + migrationApproval()
            : 'Önce reviewer ve açık kullanıcı onayı gerekir, sonra `.codex/grants.json` içine `security-contract` kaydı eklenir.')
      );
    }
  }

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
    warn('hook payload JSON değil: ' + (error && error.message ? error.message : String(error)));
    return;
  }

  if (!payload || typeof payload !== 'object') {
    warn('hook payload object değil');
    return;
  }

  const tool = payload.tool_name ? String(payload.tool_name) : '';
  const input = payload.tool_input || {};
  const cwd = typeof payload.cwd === 'string' && payload.cwd ? payload.cwd : process.cwd();
  requestCwd = cwd;
  REPO_ROOT = resolveRepoRoot(cwd);
  checkScope = require('./repo-guard-scope').guard(payload);

  try {
    if (tool === 'Bash' || tool === 'exec_command' || tool === 'shell_command') {
      const workdir = input.workdir ? path.resolve(cwd, input.workdir) : cwd;
      REPO_ROOT = resolveRepoRoot(workdir);
      checkBash(input.command || input.cmd || '',workdir);
    }
    else if (tool === 'apply_patch') checkApplyPatch(typeof input === 'string' ? input : input.command || input.patch || input.input || '');
    else if (['Read', 'Edit', 'Write', 'MultiEdit', 'NotebookEdit'].includes(tool)) {
      checkFileTool(tool, input.file_path || input.notebook_path || '', input);
    } else if (tool.startsWith('mcp__')) {
      checkMcpTool(tool, input);
    }
  } catch (error) {
    deny('Repo Guard: koruma kararı doğrulanamadı.');
  }
}

if (process.argv[2] === 'scope') {
  process.exitCode = require('./repo-guard-scope').main(process.argv.slice(3));
} else if (process.argv[2] === 'cleanup') {
  process.exitCode = require('./repo-guard-cleanup').main(process.argv.slice(3));
} else if (process.argv[2] === 'session') {
  let payload = {};
  try { if (!process.stdin.isTTY) payload = JSON.parse(fs.readFileSync(0,'utf8')) || {}; }
  catch { /* Non-Codex callers can omit stdin. */ }
  REPO_ROOT = resolveRepoRoot(payload.cwd || process.cwd());
  process.exitCode = require('./repo-guard-session').main(hasSupabase() ? migrationApproval() : '',payload);
} else {
  main();
}
