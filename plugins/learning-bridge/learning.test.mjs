import test from "node:test";
import assert from "node:assert/strict";
import { memoryContext } from "./events.js";
import plugin from "./index.js";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

const cwd = "/tmp/example-project";
const session = { id: "s", time: { created: 101 }, metadata: { openchamber: {} } };
const context = "Remember deliberately, in the active session.";

function fixture(overrides = {}) {
  const calls = [];
  const inject = memoryContext({ directory: cwd, since: 100, getSession: async () => session,
    invoke: async (payload) => { calls.push(payload); return context; }, ...overrides });
  const event = { sessionID: "s", messages: [
    { role: "assistant", content: [{ type: "text", text: "private assistant fixture" }] },
    { role: "user", content: [{ type: "text", text: "private user fixture" }] },
  ] };
  return { calls, inject, event };
}

test("existing model request gets one context part without sending transcript text", async () => {
  const f = fixture();
  await f.inject(f.event);
  await f.inject(f.event);
  assert.deepEqual(f.event.messages[1].content.map(({ text }) => text), ["private user fixture", context]);
  assert.equal(f.event.messages.length, 2);
  assert.deepEqual(f.calls[0], { hook_event_name: "UserPromptSubmit", session_id: "s", cwd, context_only: true });
  assert.doesNotMatch(JSON.stringify(f.calls), /private (assistant|user)/);
});

test("skip old/forked/child/unapproved/no-memory sessions and unrelated directories", async () => {
  for (const value of [
    { ...session, time: { created: 99 } },
    { ...session, metadata: {} },
    { ...session, parentID: "parent" },
    { ...session, fork: "another" },
    { ...session, metadata: { ...session.metadata, no_memory: true } },
    { ...session, directory: "/tmp/other" },
  ]) {
    const f = fixture({ getSession: async () => value });
    await f.inject(f.event);
    assert.equal(f.calls.length, 0);
  }
  const f = fixture();
  await f.inject({ ...f.event, directory: "/tmp/other" });
  await f.inject({ ...f.event, metadata: { no_memory: true } });
  f.event.messages[1].metadata = { no_memory: true };
  await f.inject(f.event);
  assert.equal(f.calls.length, 0);
});

test("actual plugin parses hook stdout, adds context to request and never creates a session turn", async (t) => {
  const dir = await mkdtemp(path.join(os.tmpdir(), "learning-bridge-test-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const script = path.join(dir, "hook.py");
  await writeFile(script, `import json, sys\np = json.load(sys.stdin)\nassert set(p) == {'hook_event_name', 'session_id', 'cwd', 'context_only'}\nprint(json.dumps({'hookSpecificOutput': {'hookEventName': p['hook_event_name'], 'additionalContext': '${context}'}}))\n`);
  let handler;
  await plugin.setup({
    options: { since: 100, hookScript: script, pythonBinary: "python3", codexHome: dir },
    location: { directory: dir },
    session: {
      get: async () => ({ ...session, directory: dir }),
      hook: async (name, callback) => { assert.equal(name, "context"); handler = callback; },
      synthetic: () => { assert.fail("no synthetic turn allowed"); },
      prompt: () => { assert.fail("no user turn allowed"); },
    },
    event: { subscribe: () => { assert.fail("no transcript event subscription"); } },
  });
  const event = fixture().event;
  await handler(event);
  assert.equal(event.messages.length, 2);
  assert.equal(event.messages[1].content.at(-1).text, context);
});
