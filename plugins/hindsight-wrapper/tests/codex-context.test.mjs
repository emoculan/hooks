import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,rmSync} from 'node:fs';
import path from 'node:path';
import {tmpdir} from 'node:os';
import {contextForEvent} from '../codex-hook.mjs';
import {recordInstructions} from '../instructions.mjs';

test('a prompt without a startup event still covers project history, docs and a confirmed save', t => {
  const project = mkdtempSync(path.join(tmpdir(), 'hindsight-reminder-'));
  t.after(() => rmSync(project, {recursive: true, force: true}));
  for (const hook_event_name of ['UserPromptSubmit', 'SessionStart']) {
    const event = {hook_event_name, cwd: project, prompt: 'private fixture'};
    const {additionalContext} = contextForEvent(event, [project]).hookSpecificOutput;
    assert.match(additionalContext, /hindsight_recall.*belge.*hindsight_retain/);
    assert.match(additionalContext, /\bretained\b.*\bdocument_id\b/);
    assert.doesNotMatch(additionalContext, /private fixture/);
    assert.equal(contextForEvent(event, []), undefined);
    assert.equal(contextForEvent({...event, metadata: {openchamber: {no_memory: true}}}, [project]), undefined);
  }
});

test('Codex restores durable guidance on start and compact, limits prompt reminders, never echoes input',t=>{
  const cwd=mkdtempSync(path.join(tmpdir(),'codex-context-'));
  t.after(()=>rmSync(cwd,{recursive:true,force:true}));
  const context = (hook_event_name,extra={}) => contextForEvent({hook_event_name,cwd,
    prompt:'not-for-memory',...extra},[cwd])?.hookSpecificOutput.additionalContext;
  const reminder = context('UserPromptSubmit');
  for (const source of ['startup','resume','compact','fork']) {
    const start = context('SessionStart',{source});
    assert.match(start,/project-scan/);
    assert.match(start,/no-LLM/);
    assert.ok(!start.includes(recordInstructions));
    assert.ok(reminder.length < start.length/2);
  }
  assert.match(reminder,/hindsight_retain/);
  assert.match(reminder,/hindsight_recall/);
  assert.match(reminder,/no-LLM/);
  assert.doesNotMatch(reminder,/not-for-memory|project-scan/);
  assert.equal(context('UserPromptSubmit',{metadata:{no_memory:true}}),undefined);
  assert.equal(context('Stop'),undefined);
  console.log('SessionStart chars',context('SessionStart').length,'UserPromptSubmit chars',reminder.length);
});
