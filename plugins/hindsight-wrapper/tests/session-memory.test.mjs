import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, rmSync, symlinkSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { projectScope, ensureService, POLICY_HEADER, POLICY_VERSION } from "../session-start.mjs";
import { callMemory } from "../memory-client.mjs";
import opencode from "../opencode-plugin.mjs";

import { contextForEvent } from "../codex-hook.mjs";
import { handleRequest } from "../mcp-server.mjs";
const root = mkdtempSync(path.join(tmpdir(), "hindsight-session-fixture-"));
const allowed = path.join(root, "allowed");
const first = path.join(allowed, "a", "project");
const second = path.join(allowed, "b", "project");
const outside = path.join(root, "outside");
for (const directory of [first, second, outside]) mkdirSync(directory, { recursive: true });

function git(directory, ...args) {
  return execFileSync("git", ["-C", directory, "-c", "core.hooksPath=/dev/null", ...args], { stdio: "ignore", timeout: 5000, env: { ...process.env, GIT_CONFIG_NOSYSTEM: "1", GIT_CONFIG_GLOBAL: "/dev/null" } });
}
git(first, "init", "-q");
git(first, "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "fixture");
const worktree = path.join(root, "linked");
git(first, "worktree", "add", "-qb", "fixture-worktree", worktree);
mkdirSync(path.join(first, "nested"));
symlinkSync(outside, path.join(allowed, "outside-link"));

const options = { approvedDirs: [allowed] };
const project = { project_dir: first, key: "test-finding", summary: "Synthetic durable fixture finding." };
const noLLM = { [POLICY_HEADER]: POLICY_VERSION };
const response = (payload, headers = noLLM, status = 200) => new Response(JSON.stringify(payload), { headers, status });

test("identity follows the canonical Git root across worktrees and separates same-name projects", () => {
  const original = projectScope(first, [allowed]);
  assert.equal(projectScope(worktree, [allowed]).bank, original.bank);
  assert.equal(projectScope(worktree, [worktree]), null, "a linked checkout alone cannot authorize its owner");
  assert.equal(projectScope(path.join(first, "nested"), [allowed]).bank, original.bank);
  assert.notEqual(projectScope(second, [allowed]).bank, original.bank);
  assert.equal(projectScope(outside, [allowed]), null);
  assert.equal(projectScope(path.join(allowed, "outside-link"), [allowed]), null);
});

test("Codex hooks provide safe context and never touch upstream, transcripts, or API", () => {
  const invoke = (event, cwd = first) => contextForEvent({
    hook_event_name: event, cwd, transcript_path: "/no-such-transcript",
  }, [allowed]);
  for (const event of ["SessionStart", "UserPromptSubmit"]) {
    const result = invoke(event);
    assert.match(result.hookSpecificOutput.additionalContext, /hindsight_retain/);
    assert.equal(result.hookSpecificOutput.hookEventName, event);
  }
  assert.equal(invoke("Stop"), undefined);
  assert.equal(invoke("UserPromptSubmit", outside), undefined);
  assert.equal(contextForEvent({ hook_event_name: "SessionStart", cwd: first, metadata: { no_memory: true } }, [allowed]), undefined);
});

test("OpenCode registers only an inert context reminder", async () => {
  const callbacks = [];
  const ctx = {
    location: { directory: first },
    options: { approvedDirs: [allowed], upstreamEntry: "/no-such-upstream" },
    session: { hook(name, fn) { callbacks.push({ name, fn }); }, async get() { return { id: "fixture" }; } },
  };
  await opencode.setup(ctx);
  assert.deepEqual(callbacks.map((entry) => entry.name), ["context"]);
  const event = { sessionID: "fixture", system: [] };
  await callbacks[0].fn(event);
  assert.match(event.system[0].text, /hindsight_retain/);
  const optedOut = { sessionID: "fixture", metadata: { no_memory: true }, system: [] };
  await callbacks[0].fn(optedOut);
  assert.deepEqual(optedOut.system, []);
});

test("legacy healthy server is never sent a retain or recall body", async (t) => {
  const requests = [];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    requests.push([String(url), init]);
    return response({ status: "healthy", database: "connected" }, {});
  });
  assert.equal(await ensureService(first, options), false);
  await assert.rejects(callMemory("retain", project, options), /unavailable or unverified/);
  await assert.rejects(callMemory("recall", { project_dir: first, query: "fixture" }, options), /unavailable or unverified/);
  assert.ok(requests.every(([url, init]) => url.endsWith("/session-memory/v1/status") && !init.body));
});

test("unapproved projects and remote/redirect URLs fail before content is sent", async (t) => {
  const fetchMock = t.mock.method(globalThis, "fetch", async () => { throw new Error("unexpected fetch"); });
  await assert.rejects(callMemory("retain", { ...project, project_dir: outside }, options), /not an approved/);
  await assert.rejects(callMemory("retain", project, { ...options, healthUrl: "http://example.invalid/health" }), /local session-memory/);
  await assert.rejects(callMemory("retain", { ...project, no_memory: true }, options), /disabled/);
  assert.equal(fetchMock.mock.callCount(), 0);
});

test("verified explicit retain uses a deterministic document and synchronous request", async (t) => {
  const requests = [];
  const scope = projectScope(first, [allowed]);
  t.mock.method(globalThis, "fetch", async (url, init) => {
    requests.push([String(url), init]);
    if (!init.body) return response({ status: "healthy", database: "connected" });
    return response({ success: true, bank_id: scope.bank, items_count: 1, async: false });
  });
  const firstAttempt = await callMemory("retain", project, options);
  const retry = await callMemory("retain", { ...project, project_dir: worktree }, options);
  assert.deepEqual(firstAttempt, retry);
  const writes = requests.filter(([, init]) => init.body);
  assert.equal(writes.length, 2);
  for (const [url, init] of writes) {
    assert.ok(url.endsWith("/retain"));
    assert.equal(init.redirect, "error");
    const body = JSON.parse(init.body);
    assert.equal(body.async, false);
    assert.equal(body.items.length, 1);
    assert.equal(body.items[0].content, project.summary);
    assert.match(body.items[0].document_id, /^session-agent-[0-9a-f]{64}$/);
  }
});

test("acknowledgment must represent the verified, completed retain", async (t) => {
  t.mock.method(globalThis, "fetch", async (_url, init) => init.body
    ? response({ success: true, bank_id: projectScope(first, [allowed]).bank, items_count: 1, async: true })
    : response({ status: "healthy", database: "connected" }));
  await assert.rejects(callMemory("retain", project, options), /did not confirm/);
});

test("explicit recall returns old observations and current records only for the requested bank", async (t) => {
  const actual = [];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    if (!init.body) return response({ status: "healthy", database: "connected" });
    actual.push(String(url));
    assert.deepEqual(JSON.parse(init.body).types, ["world", "experience", "observation"]);
    return response({ results: [{ text: "Synthetic record" }] });
  });
  const result = await callMemory("recall", { project_dir: first, query: "fixture" }, options);
  assert.equal(result.bank, projectScope(first, [allowed]).bank);
  const legacy = await callMemory("recall", { project_dir: first, query: "fixture", legacy: true }, { ...options, legacyDirs: [first] });
  assert.equal(legacy.bank, "coding-agent::project");
  await assert.rejects(callMemory("recall", { project_dir: second, query: "fixture", legacy: true },
    { ...options, legacyDirs: [first] }), /ownership is unverified/);
  await assert.rejects(callMemory("recall", { project_dir: first, query: "fixture", legacy: true },
    { ...options, legacyDirs: [first, second] }), /ownership is unverified/);
  assert.equal(actual.length, 2);
});

test("first recall of an absent new project bank is an empty result", async (t) => {
  const { bank } = projectScope(first, [allowed]);
  const requests = [];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    requests.push(String(url));
    if (!init.body) return response({ status: "healthy", database: "connected" });
    return response({ detail: `Bank '${bank}' not found` }, noLLM, 404);
  });
  const result = await callMemory("recall", { project_dir: first, query: "fixture" }, options);
  assert.deepEqual(result, { bank, legacy: false, results: [] });
  assert.equal(requests.length, 2);
  assert.ok(requests[1].endsWith("/recall"));
});

test("other 404 responses still fail closed", async (t) => {
  const { bank } = projectScope(first, [allowed]);
  let failure;
  t.mock.method(globalThis, "fetch", async (_url, init) => init.body
    ? failure()
    : response({ status: "healthy", database: "connected" }));
  const recall = { project_dir: first, query: "fixture" };
  for (const makeResponse of [
    () => response({ detail: "Not Found" }, noLLM, 404),
    () => response({ detail: "Bank 'other-bank' not found" }, noLLM, 404),
    () => new Response("Not Found", { headers: noLLM, status: 404 }),
  ]) {
    failure = makeResponse;
    await assert.rejects(callMemory("recall", recall, options), /HTTP 404/);
  }
  failure = () => response({ detail: `Bank '${bank}' not found` }, {}, 404);
  await assert.rejects(callMemory("recall", recall, options), /endpoint could not be verified/);
  failure = () => response({ detail: "Bank 'coding-agent::project' not found" }, noLLM, 404);
  await assert.rejects(callMemory("recall", { ...recall, legacy: true }, { ...options, legacyDirs: [first] }), /HTTP 404/);
  failure = () => response({ detail: `Bank '${bank}' not found` }, noLLM, 404);
  await assert.rejects(callMemory("retain", project, options), /HTTP 404/);
});

test("MCP exposes only explicit recall and retain without boot-time API calls", async () => {
  const requests = [
    { jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: "2025-06-18" } },
    { jsonrpc: "2.0", method: "notifications/initialized" },
    { jsonrpc: "2.0", id: 2, method: "tools/list" },
    { jsonrpc: "2.0", id: 3, method: "tools/call", params: { name: "hindsight_reflect", arguments: {} } },
  ];
  const [init, list, rejected] = (await Promise.all(requests.map(handleRequest))).filter(Boolean);
  assert.equal(init.result.protocolVersion, "2025-06-18");
  assert.deepEqual(list.result.tools.map((tool) => tool.name), ["hindsight_recall", "hindsight_retain"]);
  assert.equal(rejected.error.code, -32602);
});

test.after(() => rmSync(root, { recursive: true, force: true }));
