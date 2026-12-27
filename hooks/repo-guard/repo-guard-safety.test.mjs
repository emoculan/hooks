import test from 'node:test';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {mkdtempSync, mkdirSync, existsSync, writeFileSync, readFileSync, rmSync, symlinkSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';

const guard = path.join(import.meta.dirname, 'repo-guard.js');
function fixture(t, baseBranch = 'main', topic = 'feature/test') {
  const dir = mkdtempSync(path.join(tmpdir(), 'guard-safety-'));
  t.after(() => rmSync(dir,{recursive:true,force:true}));
  const base = path.join(dir,'base'), tree = path.join(dir,'linked tree');
  const env = { ...Object.fromEntries(Object.entries(process.env).filter(([k]) => !/^(GIT_|CODEX_|OPENCODE)/.test(k))),
    HOME:dir, CODEX_HOME:path.join(dir,'data'), CODEX_THREAD_ID:'one', GIT_CONFIG_NOSYSTEM:'1',
    GIT_CONFIG_GLOBAL:path.join(dir,'empty'), GIT_AUTHOR_NAME:'fixture', GIT_COMMITTER_NAME:'fixture',
    GIT_AUTHOR_EMAIL:'test@example.invalid', GIT_COMMITTER_EMAIL:'test@example.invalid' };
  function run(cwd,cmd,args,input='') {
    const p = spawnSync(cmd,args,{env,cwd,input,encoding:'utf8',timeout:8000});
    assert.ifError(p.error); assert.equal(p.signal,null);
    return p;
  }
  const git = (cwd,...args) => {
    const p = run(cwd,'git',args); assert.equal(p.status,0,p.stderr); return p.stdout.trim();
  };
  git(dir,'init','-q','-b',baseBranch,base);
  writeFileSync(path.join(base,'.gitignore'),'build/\nprivate/\n');
  writeFileSync(path.join(base,'evidence.txt'),'proof');
  git(base,'add','.');
  git(base,'commit','-qm','fixture');
  git(base,'worktree','add','-qb',topic,tree);
  const pending = path.join(env.CODEX_HOME,'hooks','repo-guard','pending.json');
  const cli = (cwd,args,payload={}) => run(cwd,process.execPath,[guard,...args],JSON.stringify(payload));
  const clean = (...args) => cli(base,['cleanup','--branch',topic,'--no-stop-processes','--json',...args]);
  const session = (cwd=tree,id='one') => cli(cwd,['session'],{cwd,hook_event_name:'SessionStart',session_id:id,source:'startup'});
  const inspect = (tool_name,tool_input,cwd=tree,id='one') => cli(cwd,[],{cwd,tool_name,tool_input,session_id:id,hook_event_name:'PreToolUse'});
  return {dir,base,tree,env,git,cli,clean,session,inspect,pending};
}

test('dirty worktree fails preview and apply before touching ignored build output',t=>{
  const {tree,clean,pending} = fixture(t);
  mkdirSync(path.join(tree,'build')); const file=path.join(tree,'build','keep.txt');
  writeFileSync(file,'keep');writeFileSync(path.join(tree,'draft.txt'),'private fixture');
  const dry=clean(), apply=clean('--apply');
  assert.equal(readFileSync(file,'utf8'),'keep');
  for(const p of [dry,apply]){
    assert.notEqual(p.status,0); assert.equal(JSON.parse(p.stdout).results[0].reason,'worktree-dirty');
    assert.doesNotMatch(p.stdout,/draft.txt/);
  }
  assert.equal(existsSync(pending),false);
});
test('untracked ignored evidence outside disposable output is preserved',t=>{
  const {tree,clean} = fixture(t);
  mkdirSync(path.join(tree,'private')); writeFileSync(path.join(tree,'private','keep.log'),'keep');
  assert.notEqual(clean('--apply').status,0);assert.ok(existsSync(path.join(tree,'private','keep.log')));
});
test('branch-only cleanup cannot delete a branch or enqueue the primary index',t=>{
  const {base,tree,git,clean,pending}=fixture(t);
  git(base,'worktree','remove',tree);
  assert.notEqual(clean('--apply').status,0);
  assert.equal(existsSync(pending),false);assert.ok(git(base,'branch','--list','feature/test'));
});
test('main is protected even as a linked worktree',t=>{
  const {tree,clean}=fixture(t,'feature/test','main');
  assert.notEqual(clean('--apply').status,0);assert.ok(existsSync(tree));
});
test('a skipped unmerged branch cannot report success',t=>{
  const {tree,git,clean}=fixture(t);
  git(tree,'commit','--allow-empty','-qm','unmerged');
  const p=clean(); assert.notEqual(p.status,0); assert.equal(JSON.parse(p.stdout).results[0].reason,'branch-not-merged');
});
test('lock, missing option values and invalid names halt cleanup',t=>{
  const {tree,base,git,clean,cli}=fixture(t);
  git(base,'worktree','lock',tree);assert.notEqual(clean('--apply').status,0);
  for (const args of [['--branch'],['--branch','-v'],['--scan','--branch','feature/test'],['--scan','--branch']])
    assert.notEqual(cli(base,['cleanup',...args]).status,0);
  assert.ok(existsSync(tree));
});
test('merged tree requires identical listed proof and preview has no side effects',t=>{
  const {base,tree,git,clean,pending,env}=fixture(t);
  writeFileSync(path.join(base,'evidence.txt'),'changed');
  git(base,'commit','-qam','changed proof');
  const p=clean('--evidence','.gitignore');
  assert.equal(p.status,0,p.stderr);assert.equal(JSON.parse(p.stdout).results[0].status,'dry-run');
  assert.equal(existsSync(path.join(env.CODEX_HOME,'hooks','repo-guard','logs')),false);
  assert.notEqual(clean('--evidence','evidence.txt','--apply').status,0);
  assert.ok(existsSync(tree)); assert.equal(existsSync(pending),false);
  assert.notEqual(clean('--evidence','absent').status,0);
});
test('only a removed linked tree is queued, scoped to its repository and never a reused path',t=>{
  const {base,tree,dir,clean,session,pending,git,cli}=fixture(t);
  mkdirSync(path.join(tree,'build'));writeFileSync(path.join(tree,'build','file'),'generated');
  const p=clean('--apply'); assert.equal(p.status,0,p.stderr);
  assert.ok(!existsSync(tree));assert.equal(git(base,'branch','--list','feature/test'),'');
  const [item]=JSON.parse(readFileSync(pending));assert.equal(item.root_path,tree);
  assert.match(session(base).stdout,/repo-guard-cleanup/);
  assert.doesNotMatch(session(dir).stdout,/repo-guard-cleanup/);
  mkdirSync(tree);assert.doesNotMatch(session(base).stdout,/repo-guard-cleanup/);
  assert.equal(cli(base,['cleanup','--ack',item.id]).status,0);
});
test('legacy primary index cannot be presented for deletion',t=>{
  const {base,pending,session}=fixture(t);
  mkdirSync(path.dirname(pending),{recursive:true});
  writeFileSync(pending,JSON.stringify([{id:'bad',status:'pending',main_root:base,root_path:base,branch:'old'}]));
  assert.doesNotMatch(session(base).stdout,/delete_project/);
});

test('same branch in another repository cannot receive a write from this session',t=>{
  const {tree,dir,git,session,inspect,cli} = fixture(t);
  const other=path.join(dir,'second');
  git(dir,'init','-q','-b','feature/test',other);
  git(other,'commit','--allow-empty','-qm','another repo');
  assert.equal(session().status,0);
  const bash = (command,workdir=tree) => inspect('Bash',{command,workdir});
  assert.equal(bash('git status',other).status,0);
  assert.equal(bash('git commit -m ok').status,0);
  for (const p of [
    bash('git commit -m test',other),bash('git -C "'+other+'" add .'),
    bash('cd "'+other+'" && git push origin HEAD'), bash('echo test > "'+other+'/test.txt"'),
    inspect('Write',{file_path:path.join(other,'src.txt')}),
    inspect('apply_patch',{command:'*** Begin Patch\n*** Update File: '+other+'/src\n+foo\n*** End Patch'}),
    inspect('mcp__fs__write_file',{path:path.join(other,'file')})
  ]) assert.equal(p.status,2,p.stderr);
  assert.equal(cli(tree,['scope','bind','--root',other,'--branch','wrong','--task','example']).status,2);
  assert.equal(cli(tree,['scope','bind','--root',other,'--branch','feature/test','--task','example']).status,2);
  assert.equal(cli(tree,['scope','bind','--root',other,'--branch','feature/test','--task','example','--add']).status,0);
  assert.equal(bash('git commit -m ok',other).status,0);
  assert.equal(bash('git commit -m ok').status,0);
  assert.equal(bash('git push origin HEAD:main',other).status,2);
  assert.equal(inspect('Write',{file_path:path.join(other,'file')},tree,'separate').status,2);
});
test('drift after checkout remains blocked on resume, explicit rebind confirms actual branch',t=>{
  const {tree,base,git,session,inspect,cli} = fixture(t);
  assert.equal(session().status,0);
  git(tree,'switch','-qc','changed');
  session();
  assert.equal(inspect('Bash',{command:'git add .'}).status,2);
  assert.equal(inspect('Write',{file_path:path.join(tree,'src')}).status,2);
  assert.equal(inspect('Write',{file_path:path.join(base,'src')}).status,2);
  assert.equal(cli(tree,['scope','bind','--root',tree,'--branch','changed','--task','next','--path','src']).status,0);
  assert.equal(inspect('Write',{file_path:path.join(tree,'src','readme')}).status,0);
  assert.equal(inspect('Write',{file_path:path.join(tree,'src-two','readme')}).status,2);
  assert.equal(inspect('Bash',{command:'git add .'}).status,2);
  assert.equal(inspect('Bash',{command:'git add -- src/readme'}).status,0);
  assert.equal(inspect('Write',{file_path:path.join(tree,'src','.env')}).status,2);
});
test('canonical write paths cannot wander via symlink, sibling checkout or nested repository',t=>{
  const {tree,base,session,inspect,git}=fixture(t);
  session();symlinkSync(base,path.join(tree,'sibling'),'junction');
  git(tree,'init','-qb','feature/test','nested');
  for (const where of ['sibling','nested']) {
    const p=inspect('Edit',{file_path:path.join(tree,where,'file')});
    assert.equal(p.status,2,p.stderr);
  }
  assert.equal(inspect('Read',{file_path:path.join(base,'file')}).status,0);
});
test('combined policy keeps platform markers, stronger credential matching and exact card guidance',t=>{
  const {tree,session,inspect}=fixture(t);
  for(const d of ['scripts','supabase','extracted']) mkdirSync(path.join(tree,d));
  for(const f of ['gate.sh','android-device.cmd']) writeFileSync(path.join(tree,'scripts',f),'');
  const info=session();
  assert.match(info.stdout,/--question/);
  assert.match(JSON.parse(info.stdout).hookSpecificOutput.additionalContext,/python3 -S \S+question_gate\.py ask --summary/);
  for (const rel of ['some-client-secret-v2.json','client-service-account-2.json','local.properties','signature.apk',
    'supabase/migrations/a.sql','supabase/functions/test/index.ts','extracted/file','private.env','.update-announce-secret']) {
    assert.equal(inspect('Write',{file_path:path.join(tree,rel)}).status,2,rel);
  }
  for(const command of ['./gradlew build','emulator -no-window','adb emu kill'])
    assert.equal(inspect('Bash',{command}).status,2);
});

test('unborn branch permits its first file and keeps main commit protection',t=>{
  const {dir,git,session,inspect}=fixture(t);
  const fresh=path.join(dir,'fresh');
  git(dir,'init','-q','-b','main',fresh);
  assert.equal(session(fresh).status,0);
  assert.equal(inspect('Write',{file_path:'file'},fresh).status,0);
  assert.equal(inspect('Bash',{command:'git commit -m initial'},fresh).status,2);
});
test('changed head since preview prevents cleanup even if merged again', t=>{
  const {tree,base,clean,git} = fixture(t);
  const before=git(tree,'rev-parse','HEAD');
  git(tree,'commit','--allow-empty','-qm','new');
  git(base,'merge','--ff-only','feature/test');
  assert.notEqual(clean('--apply','--expect-head',before).status,0);
  assert.ok(existsSync(tree));
});
test('non-repository session still needs explicit association before writing a Git checkout',t=>{
  const {dir,tree,session,inspect,cli}=fixture(t);
  session(dir);
  assert.equal(inspect('Write',{file_path:path.join(dir,'notes')},dir).status,0);
  assert.equal(inspect('Write',{file_path:path.join(tree,'notes')},dir).status,2);
  assert.equal(cli(dir,['scope','bind','--root',tree,'--branch','feature/test','--task','task']).status,0);
  assert.equal(inspect('Write',{file_path:path.join(tree,'notes')},dir).status,0);
});
test('nonzero merge proof remains protected against foreign working directory and relative references',t=>{
  const {base,tree,git,clean}=fixture(t);
  git(tree,'commit','--allow-empty','-qm','remote');
  git(base,'update-ref','refs/remotes/origin/main',git(tree,'rev-parse','HEAD'));
  const p=clean('--apply','--evidence','evidence.txt');
  assert.equal(p.status,0,p.stderr);assert.equal(JSON.parse(p.stdout).results[0].target,'origin/main');
  assert.ok(!existsSync(tree));
});

test('scan is a preview, conflicting flags and redirected Git environment cannot trigger cleanup', t=>{
  const {base,tree,env,cli,clean}=fixture(t);
  for(const args of [['--scan','--apply'],['--branch','feature/test','--apply','--dry-run']]) {
    assert.notEqual(cli(base,['cleanup','--no-stop-processes',...args]).status,0);
    assert.ok(existsSync(tree));
  }
  env.GIT_INDEX_FILE=path.join(tree,'alternate');
  assert.notEqual(clean('--apply').status,0);
  assert.ok(existsSync(tree));
});
test('scope and the existing file rules also apply to visible shell destinations and mixed case Git',t=>{
  const {tree,base,session,inspect}=fixture(t);
  session();
  for(const command of ['git -C "'+base+'" COMMIT -m sample','echo x > .env','touch project.apk','echo x > ../other-file'])
    assert.equal(inspect('Bash',{command}).status,2,command);
  assert.equal(inspect('Bash',{command:'echo x > result.txt'}).status,0);
});

test('finishing a task closes only its own bindings and never grants a Git write', t=>{
  const {tree,base,dir,session,inspect,cli}=fixture(t);
  session(dir);
  const scope=(...args)=>cli(dir,['scope',...args]);
  const bind=(root,branch,task,...args)=>scope('bind','--root',root,'--branch',branch,'--task',task,...args);
  const write=root=>inspect('Write',{file_path:path.join(root,'notes')},dir);
  assert.equal(bind(tree,'feature/test','one').status,0);
  assert.equal(bind(base,'main','two','--add').status,0);
  assert.equal(scope('finish','--task','unknown').status,2);
  assert.equal(scope('finish','--task','one','--add').status,2);
  assert.equal(write(tree).status,0);
  assert.equal(scope('finish','--task','one').status,0);
  assert.equal(write(tree).status,2);
  assert.equal(write(base).status,0);
  assert.equal(scope('finish','--task','two').status,0);
  assert.deepEqual(JSON.parse(scope('status').stdout).targets,[]);
  assert.equal(write(dir).status,0);
  assert.equal(write(base).status,2);
  assert.equal(write(tree).status,2);
  session(tree);
  assert.equal(write(tree).status,2);
});
