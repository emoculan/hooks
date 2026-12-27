import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,rmSync} from 'node:fs';
import path from 'node:path';
import {tmpdir} from 'node:os';
import {contextForEvent} from '../codex-hook.mjs';
import {recordInstructions} from '../instructions.mjs';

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
