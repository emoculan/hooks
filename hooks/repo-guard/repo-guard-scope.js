'use strict';

// A checkout binding narrows a task. It is never a grant, approval or sandbox.
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const {createHash, randomUUID} = require('node:crypto');
const {execFileSync} = require('node:child_process');

function git(cwd, ...args) {
  return execFileSync('git',['--no-optional-locks','-C',cwd,...args],
    {encoding:'utf8',windowsHide:true,timeout:1600,stdio:['ignore','pipe','pipe']}).trimEnd();
}

function canonical(file) {
  let existing = path.resolve(file);
  const rest = [];
  while (true) {
    try { fs.lstatSync(existing); break; }
    catch (err) {
      if (err.code !== 'ENOENT' || path.dirname(existing) === existing) throw err;
      rest.unshift(path.basename(existing));
      existing = path.dirname(existing);
    }
  }
  return path.join(fs.realpathSync(existing),...rest);
}

function within(base, target) {
  const rel = path.relative(base,target);
  return !path.isAbsolute(rel) && rel !== '..' && !rel.startsWith('..' + path.sep);
}

function checkout(file) {
  let dir = canonical(file);
  while (!fs.existsSync(path.join(dir,'.git'))) {
    if (path.dirname(dir) === dir) return null;
    dir = path.dirname(dir);
  }
  const fields = git(dir,'rev-parse','--path-format=absolute','--show-toplevel','--git-common-dir','--git-dir').split(/\r?\n/);
  if (fields.length !== 3 || fs.realpathSync(fields[0]) !== dir) throw Error('Git kökü doğrulanamadı.');
  const [,common,admin] = fields;
  let branch;
  try {
    const ref = git(dir,'symbolic-ref','--quiet','HEAD');
    if (!ref.startsWith('refs/heads/')) throw Error('Geçersiz dal.');
    branch = ref.slice(11);
  } catch (err) {
    if (err.status !== 1) throw err;
    branch = 'HEAD';
  }
  return {root:dir,common:fs.realpathSync(common),admin:fs.realpathSync(admin),branch};
}

function filename(id) {
  if (typeof id !== 'string' || !id.trim()) throw Error('Oturum kimliği gerekli.');
  const home = process.env.CODEX_HOME || path.join(os.homedir(),'.codex');
  return path.join(home,'hooks','repo-guard','scopes',createHash('sha256').update(id).digest('hex') + '.json');
}

function read(id) {
  let text;
  try { text = fs.readFileSync(filename(id),'utf8'); }
  catch (error) { if (error.code === 'ENOENT') return null; throw error; }
  const obj = JSON.parse(text);
  if (obj.version !== 1 || !Array.isArray(obj.targets)) throw Error('Kapsam okunamadı.');
  return obj;
}

function save(id,targets,initial=false) {
  const file = filename(id);
  fs.mkdirSync(path.dirname(file),{mode:0o700,recursive:true});
  const temp = file + '.' + randomUUID();
  fs.writeFileSync(temp,JSON.stringify({version:1,targets}) + '\n',{mode:0o600,flag:'wx'});
  try {
    if (!initial) fs.renameSync(temp,file);
    else fs.linkSync(temp,file);
  } catch (err) {
    if (!initial || err.code !== 'EEXIST') throw err;
  } finally { if (fs.existsSync(temp)) fs.unlinkSync(temp); }
}

function start(payload) {
  if (!payload.session_id || !payload.cwd) return '';
  const active = checkout(payload.cwd);
  const state = read(payload.session_id);
  if (!state) save(payload.session_id,active ? [{...active,task:'session',paths:[]}] : [],true);
  if (!active) return '';
  const bound = read(payload.session_id).targets.find(x => same(x,active));
  return bound ? 'Repo Guard ' + JSON.stringify({root:active.root,branch:active.branch,task:bound.task}) :
    'Git hedefi değişmiş. Yazmadan önce görev kapsamını yeniden doğrula.';
}

function same(a,b) {
  return a.root === b.root && a.common === b.common && a.admin === b.admin && a.branch === b.branch;
}

function guard(payload) {
  let state;
  return (target, operation='file', args=[], customIndex=false) => {
    if (!target) throw Error('Hedef belirsiz.');
    const file = canonical(target);
    if (state === undefined) {
      state = payload.session_id && read(payload.session_id);
      if (!state) {
        const base = checkout(payload.cwd || process.cwd());
        // Older adapters without an identity can still enforce the current checkout.
        state = {targets:base ? [{...base,paths:[]}] : [], legacy:!payload.session_id && !base};
        if (payload.session_id) save(payload.session_id,state.targets,true);
      }
    }
    if (state.legacy) return;
    const repo = checkout(file);
    if (!repo && !state.targets.length) return;
    const match = repo && state.targets.find(x => same(x,repo));
    if (!match || repo.branch === 'HEAD') throw Error('Depo, worktree veya dal görevle eşleşmedi.');
    if (!match.paths.length) return;
    const allowed = f => match.paths.some(rel => within(path.resolve(repo.root,rel),canonical(f)));
    if (operation === 'file' && allowed(file)) return;
    if (operation === 'add') {
      const paths = args[0] === '--' ? args.slice(1) : args;
      if (paths.length && paths.every(p => !/^(?:-|:)|[*?$%\x60\[\]{}]/.test(p) &&
          allowed(path.resolve(file,p)))) return;
    }
    if (operation === 'commit') {
      // Only the default index can be verified without evaluating the submitted environment.
      if (customIndex || process.env.GIT_INDEX_FILE !== undefined) throw Error('Commit için varsayılan indeks gerekli.');
      for (let i=0;i<args.length;i++) {
        const arg = args[i];
        if (['-m','--message','-F','--file'].includes(arg)) { i++; continue; }
        if (!/^(?:--(?:message|file)=.+|--quiet|--no-edit|--signoff|-q|-s)$/.test(arg)) throw Error('Commit kapsamı belirsiz.');
      }
      const staged = git(repo.root,'diff','--cached','--name-only','--no-renames','-z').split('\0').filter(Boolean);
      if (staged.length && staged.every(p => allowed(path.join(repo.root,p)))) return;
    }
    throw Error('İşlem kayıtlı dosya kapsamını aşıyor.');
  };
}

function update(id,expected,targets) {
  const file = filename(id);
  fs.mkdirSync(path.dirname(file),{mode:0o700,recursive:true});
  const lock = file + '.lock';
  const fd = fs.openSync(lock,'wx',0o600);
  try {
    const current = read(id);
    if (JSON.stringify(current?.targets || []) !== JSON.stringify(expected.targets))
      throw Error('Kapsam başka bir işlemde değişti. Önce durumu doğrula.');
    save(id,targets);
  } finally {
    fs.closeSync(fd);
    fs.unlinkSync(lock);
  }
}

function main(argv) {
  try {
    const id = process.env.CODEX_THREAD_ID || process.env.CODEX_SESSION_ID;
    const state = read(id) || {targets:[]};
    const [action,...args] = argv;
    if (action === 'status' && !args.length) { console.log(JSON.stringify(state)); return 0; }
    if (action === 'finish') {
      const [flag,task] = args;
      if (args.length !== 2 || flag !== '--task' || !task || task === 'session')
        throw Error('Yalnız açıkça bağlanmış görev kapatılabilir.');
      const remaining = state.targets.filter(item => item.task !== task);
      if (remaining.length === state.targets.length) throw Error('Bu oturumda eşleşen görev yok.');
      // Keep an empty record, so resume cannot silently adopt another checkout.
      update(id,state,remaining);
      console.log('Görev kapsamı kapandı. Diğer kayıtlar korundu.');
      return 0;
    }
    if (action !== 'bind') throw Error('scope status | scope finish --task <id> | scope bind --root <checkout> --branch <dal> --task <id> [--path <göreli>] [--add]');
    const paths = [], options = {};
    for (let i=0;i<args.length;i++) {
      const flag = args[i];
      if (flag === '--add') { options.add = true; continue; }
      if (!['--root','--branch','--task','--path'].includes(flag) || !args[i+1] || args[i+1].startsWith('--'))
        throw Error('Geçersiz kapsam seçeneği.');
      if (flag === '--path') paths.push(args[++i]);
      else options[flag.slice(2)] = args[++i];
    }
    if (!options.root || !path.isAbsolute(options.root) || !options.task || options.task === 'session' || !/^[\p{L}\p{N}._/-]{1,120}$/u.test(options.task))
      throw Error('Mutlak kök ve kısa görev kimliği gerekli.');
    const repo = checkout(options.root);
    if (!repo || canonical(options.root) !== repo.root || repo.branch === 'HEAD' || repo.branch !== options.branch)
      throw Error('Hedef dal veya worktree doğrulanamadı.');
    for (const rel of paths) {
      if (path.isAbsolute(rel) || /[:*?\x00-\x1f]/.test(rel) || rel.split(/[\\/]/).some(p=>!p || p==='..' || p==='.') ||
          !within(repo.root,canonical(path.join(repo.root,rel)))) throw Error('Yol depo dışına çıkamaz.');
    }
    const others = state.targets.filter(x => x.root !== repo.root);
    if (others.length && !options.add && others.length === state.targets.length)
      throw Error('Ek hedef için --add ve açık görev kapsamı gerekli.');
    update(id,state,[...(options.add ? others : []),{...repo,paths,task:options.task}]);
    console.log('Hedef eşleşti. Bu kayıt işlem izni vermez.');
    return 0;
  } catch (err) { console.error('Repo Guard: ' + err.message); return 2; }
}

module.exports = {start,guard,main};
