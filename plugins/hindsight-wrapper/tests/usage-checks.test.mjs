import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import plugin from "../usage-checks.mjs";

const digest = (a, b) => createHash("sha256").update(`${a}\0${b}`).digest("hex");
const privateText = "private fixture content";

async function fixture(t, { approved = true } = {}) {
  const home = mkdtempSync(join(tmpdir(), "hindsight-usage-"));
  const directory = join(home, "repo");
  const context = join(home, "adapter/model-context");
  const reports = join(home, "state/hindsight/usage-checks");
  for (const dir of [directory, context, join(home, "state")]) mkdirSync(dir, { recursive: true });
  const env = {
    OPENCHAMBER_MODEL_CONTEXT_DIR: context,
    HINDSIGHT_APPROVED_DIRS: approved ? directory : join(home, "unknown"),
    HINDSIGHT_NO_MEMORY: "",
    XDG_STATE_HOME: join(home, "state"),
  };
  for (const [key, value] of Object.entries(env)) {
    const old = process.env[key];
    process.env[key] = value;
    t.after(() => { if (old === undefined) delete process.env[key]; else process.env[key] = old; });
  }
  t.after(() => rmSync(home, { recursive: true, force: true }));
  const bank = `session-agent::${createHash("sha256").update(directory).digest("hex")}`;
  const session = {}, tool = {}, sessions = {}, notices = [], tools = {};
  const ctx = {
    location: { directory },
    session: {
      hook(name, fn) { session[name] = fn; },
      get: async ({ sessionID }) => sessions[sessionID],
      synthetic: async (notice) => { notices.push(notice); },
    },
    tool: {
      hook(name, fn) { tool[name] = fn; },
      transform(fn) { fn({ add(info) { tools[info.name] = info; } }); },
    },
  };
  await plugin.setup(ctx);
  function state(sid, data) {
    const folder = join(home, "adapter/state", digest(sid, directory));
    mkdirSync(folder, { recursive: true });
    writeFileSync(join(folder, "state.json"), JSON.stringify(data), { mode: 0o600 });
  }
  function prepare(sid = "s", mid = "m", { meta = {}, info = {}, record = {}, sticky = {} } = {}) {
    sessions[sid] = { id: sid, location: { directory }, metadata: { openchamber: {} }, ...info };
    state(sid, { hindsightRequest: digest(sid, `${directory}\0${mid}`), ...sticky });
    const grant = { sessionID: sid, messageID: mid, directory, createdAt: Date.now(),
      contextGroups: ["hindsight"], contexts: [privateText], ...record };
    writeFileSync(join(context, digest(sid, mid) + ".json"), JSON.stringify(grant), { mode: 0o600 });
    return { sessionID: sid, messageID: mid, metadata: meta, prompt: { text: privateText } };
  }
  async function draft(sid, mid, metadata = {}) {
    const event = { sessionID: sid, system: [], agent: "build", tools: { ...tools },
      messages: [{ role: "user", id: mid, metadata, content: [{ type: "text", text: privateText }] }] };
    await session.context?.(event);
    return event;
  }
  async function start(sid = "s", mid = "m", options) {
    const prompt = prepare(sid, mid, options);
    await session.prompt?.(prompt);
    return draft(sid, mid, prompt.metadata);
  }
  let count = 0;
  const call = (name, sid = "s") => ({ sessionID: sid, messageID: `a${++count}`,
    id: `call${count}`, agent: "build", tool: name, codemode: false, input: {} });
  async function innerMemory(outer, op, extra = {}) {
    const inner = { ...call(`hindsight_hindsight_${op}`, outer.sessionID), messageID: outer.messageID,
      info: { name: `hindsight_${op}`, options: { namespace: "hindsight" } }, codemode: true,
      input: { project_dir: directory, ...(op === "recall" ? { query: privateText } : { key: "fixture", summary: privateText }) },
      status: "completed", result: { output: op === "recall" ? { bank, legacy: false, results: [] } :
        { bank, retained: true, document_id: privateText } }, ...extra };
    await tool["execute.before"](inner);
    await tool["execute.after"](inner);
  }
  async function memory(op, extra = {}, sid = "s") {
    const outer = call("execute", sid);
    await tool["execute.before"](outer);
    await innerMemory(outer, op, extra);
    await tool["execute.after"]({ ...outer, status: "completed", result: { output: privateText } });
  }
  async function check(input, sid = "s") {
    const tc = call("hindsight_check", sid);
    await tool["execute.before"]({ ...tc, input });
    const result = await tools.hindsight_check.execute(input, tc);
    await tool["execute.after"]({ ...tc, input, status: "completed", result });
    return result;
  }
  const idle = (sessionID = "s", background = []) => session["experimental.idle"]?.({ sessionID, background });
  const report = (sid = "s") => {
    const file = join(reports, digest(sid, directory) + ".json");
    assert.equal(statSync(file).mode & 0o777, 0o600);
    const raw = readFileSync(file, "utf8");
    for (const value of [privateText, directory, bank]) assert.ok(!raw.includes(value));
    return JSON.parse(raw);
  };
  const noReports = () => assert.deepEqual(readdirSync(join(home, "state"), { recursive: true })
    .filter(p => p.endsWith(".json")), []);
  const result = (sid = "s", mid = "m") => {
    const request = digest(sid, `${directory}\0${mid}`);
    const path = join(context, `result-${request}.json`);
    if (!readdirSync(context).includes(`result-${request}.json`)) return;
    assert.equal(statSync(path).mode & 0o777, 0o600);
    const raw = readFileSync(path, "utf8");
    for (const value of [directory, privateText, bank]) assert.ok(!raw.includes(value));
    const { createdAt, request: actual, ...notice } = JSON.parse(raw);
    assert.equal(actual, request);
    assert.ok(Number.isSafeInteger(createdAt));
    return notice;
  };
  return { directory, bank, ctx, tool, session, sessions, tools, notices, state, prepare, draft,
    start, call, memory, innerMemory, check, idle, report, noReports, result };
}

test("an empty local recall, a synchronous retain and a docs decision finish without a follow-up", async t => {
  const f = await fixture(t);
  const event = await f.start();
  assert.ok(event.tools.hindsight_check);
  assert.match(event.system.map(s => s.text).join(" "), /hindsight_check/);
  await f.memory("recall");
  await f.memory("retain");
  await f.check({ docs: "updated" });
  await f.idle();
  assert.deepEqual(f.notices, []);
  const r = f.report();
  assert.equal(r.status, "complete");
  assert.equal(r.memory, "retained");
  assert.equal(r.docs, "updated");
  assert.equal(r.recall, "start");
});

const server = (status, name = "hindsight") => ({ name, status: { status } });
const nextTurn = () => new Promise(resolve => setImmediate(resolve));

test("prompt admission waits for Hindsight, ignores other servers and rechecks consent at dispatch", async t => {
  const f = await fixture(t);
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const listening = Promise.withResolvers();
  let status = "pending", notify, signal, admitted = false;
  f.ctx.mcp = { list: async () => [server(status), server("pending", "other")] };
  f.ctx.event = { async *subscribe(options) {
    signal = options.signal;
    listening.resolve();
    while (!signal.aborted) yield await new Promise(done => { notify = done; });
  } };
  const prompt = Promise.resolve(f.session.prompt(f.prepare())).then(() => { admitted = true; });
  await listening.promise;
  assert.equal(admitted, false);
  notify({ data: { server: "other" } });
  await nextTurn();
  assert.equal(admitted, false);
  notify({ data: { server: "hindsight" } });
  await nextTurn();
  assert.equal(admitted, false, "still pending after the initial status event");
  f.state("s", { no_memory: true });
  status = "connected";
  notify({ data: { server: "hindsight" } });
  await nextTurn();
  assert.equal(admitted, true, "the connection event must release the prompt without advancing the clock");
  await prompt;
  assert.equal(signal.aborted, true);
  assert.deepEqual((await f.draft("s", "m")).system, []);
  await f.idle();
  f.noReports();
});

test("concurrent admissions of the same prompt share the startup wait and retry allowance", async t => {
  const f = await fixture(t);
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const listening = Promise.withResolvers();
  let status = "pending", finish, subscriptions = 0, admitted = 0;
  f.ctx.mcp = { list: async () => [server(status)] };
  f.ctx.event = { async *subscribe() {
    subscriptions++;
    listening.resolve();
    yield await new Promise(done => { finish = done; });
  } };
  const event = f.prepare();
  const admit = async () => { await f.session.prompt(event); admitted++; };
  const both = Promise.all([admit(), admit()]);
  await listening.promise;
  await nextTurn();
  assert.equal(admitted, 0);
  assert.equal(subscriptions, 1);
  status = "connected";
  finish({ data: { server: "hindsight" } });
  await both;
  assert.equal(admitted, 2);
  await f.draft("s", "m");
  await Promise.all([f.idle(), f.idle()]);
  assert.equal(f.notices.length, 1);
});

test("an intervening message cannot let a duplicate bypass startup or replace the newer turn", async t => {
  const f = await fixture(t);
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const first = Promise.withResolvers(), reading = Promise.withResolvers();
  let reads = 0, duplicateReady = false;
  f.ctx.mcp = { list: async () => {
    if (++reads > 1) return [server("connected")];
    reading.resolve();
    return first.promise;
  } };
  f.ctx.event = { async *subscribe() {} };
  const a = f.prepare("s", "a");
  const pending = f.session.prompt(a);
  await reading.promise;
  await f.session.prompt(f.prepare("s", "b"));
  const duplicate = Promise.resolve(f.session.prompt(a)).then(() => { duplicateReady = true; });
  await nextTurn();
  assert.equal(duplicateReady, false);
  first.resolve([server("connected")]);
  await Promise.all([pending, duplicate]);
  assert.equal(reads, 2);
  assert.ok((await f.draft("s", "b")).tools.hindsight_check);
});

test("a connection between the first status read and subscription does not wait for a missed event", async t => {
  const f = await fixture(t);
  let subscribed = false, closed = false;
  f.ctx.mcp = { list: async () => [server(subscribed ? "connected" : "pending")] };
  f.ctx.event = { async *subscribe({ signal }) {
    subscribed = true;
    await new Promise(done => signal.addEventListener("abort", done));
    closed = true;
  } };
  t.mock.timers.enable({ apis: ["setTimeout"] });
  await f.session.prompt(f.prepare());
  assert.ok(closed);
});

test("a stalled Hindsight connection or status read cannot hold a prompt past four seconds", async t => {
  const f = await fixture(t);
  t.mock.timers.enable({ apis: ["setTimeout"] });
  for (const stuck of ["connection", "list"]) {
    const waiting = Promise.withResolvers();
    let released = false, stopped = false;
    const stall = signal => new Promise(done => {
      waiting.resolve();
      signal.addEventListener("abort", () => {
        stopped = true;
        done([]);
      });
    });
    f.ctx.mcp = { list: async (_, { signal }) => stuck === "list" ? stall(signal) : [server("pending")] };
    f.ctx.event = { async *subscribe({ signal }) { await stall(signal); } };
    const admitted = Promise.resolve(f.session.prompt(f.prepare("s", stuck))).then(() => { released = true; });
    await waiting.promise;
    t.mock.timers.tick(3999);
    await nextTurn();
    assert.equal(released, false);
    t.mock.timers.tick(1);
    await admitted;
    assert.equal(stopped, true);
  }
  await f.draft("s", "list");
  await f.idle();
  await f.draft("s", "repair", f.notices[0].metadata);
  await f.idle();
  assert.equal(f.notices.length, 1);
  assert.equal(f.report().status, "incomplete");
});

test("only a pending Hindsight server on an eligible session can delay admission", async t => {
  const f = await fixture(t);
  let reads = 0, subscriptions = 0;
  f.ctx.event = { async *subscribe() { subscriptions++; } };
  f.ctx.mcp = { list: async () => { reads++; return [server("pending")]; } };
  for (const [i, options] of [
    { meta: { no_memory: true } }, { info: { parentID: "p" } }, { info: { fork: {} } },
    { info: { metadata: { openchamber: { no_memory: true } } } },
    { sticky: { no_memory: true } }, { sticky: { child: true } }, { sticky: { forked: true } },
  ].entries()) await f.session.prompt(f.prepare("s", `excluded-${i}`, options));
  assert.equal(reads, 0);
  for (const status of ["missing", "connected", "failed", "disabled", "needs_auth", "error"]) {
    f.ctx.mcp.list = async () => {
      if (status === "error") throw new Error(privateText);
      return [server("pending", "other"), ...(status === "missing" ? [] : [server(status)])];
    };
    assert.ok((await f.start("s", status)).tools.hindsight_check);
  }
  assert.equal(subscriptions, 0);
});

test("the local decision tool accepts only defined skip reasons and never invents a save", async t => {
  const f = await fixture(t);
  await f.start();
  await f.memory("recall");
  await f.check({ docs: "current", skip: privateText });
  await f.idle();
  assert.equal(f.notices.length, 1);
  assert.ok(!JSON.stringify(f.notices).includes(privateText));
  await f.draft("s", "synthetic", f.notices[0].metadata);
  await f.check({ docs: "current", skip: "already_recorded" });
  await f.idle();
  assert.equal(f.report().memory, "already_recorded");
  assert.equal(f.report().status, "complete");
  assert.equal(f.notices.length, 1);
});

test("model text, successful shells and tool-shaped Code Mode outputs cannot satisfy the checks", async t => {
  const f = await fixture(t);
  await f.start();
  for (const name of ["shell", "execute", "hindsight_retain", "other_hindsight_recall"]) {
    const event = f.call(name);
    await f.tool["execute.before"](event);
    await f.tool["execute.after"]({ ...event, status: "completed",
      result: { output: { bank: f.bank, results: [], retained: true, document_id: "fake", docs: "updated", exitCode: 0 } } });
  }
  await f.idle("s", [{ sessionID: "s", kind: "shell" }]);
  assert.equal(f.notices.length, 0);
  await Promise.all([f.idle(), f.idle()]);
  assert.equal(f.notices.length, 1);
  assert.equal(f.notices[0].sessionID, "s");
  assert.match(f.notices[0].description, /eksik/i);
  await f.draft("s", "synthetic", f.notices[0].metadata);
  await f.idle();
  await f.idle();
  await f.draft("s", "m");
  await f.idle();
  assert.equal(f.notices.length, 1);
  assert.equal(f.report().status, "incomplete");
  assert.equal(f.report().recall, "missing");
  assert.equal(f.report().memory, "missing");
  assert.equal(f.report().docs, "missing");
});

test("a repair can finish missed checks, while the report distinguishes a late recall", async t => {
  const f = await fixture(t);
  await f.start();
  await f.idle();
  await f.draft("s", "synthetic", f.notices[0].metadata);
  await f.memory("recall");
  await f.check({ docs: "not_applicable", skip: "no_change" });
  await f.idle();
  assert.equal(f.notices.length, 1);
  assert.equal(f.report().recall, "late");
  assert.equal(f.report().status, "late");
  assert.equal(f.report().memory, "no_change");
});

test("missing acknowledgments, MCP errors or another bank cannot be hidden by a later skip", async t => {
  const f = await fixture(t);
  for (const [i, extra] of [
    { result: { output: { bank: f.bank, retained: true, document_id: " " } } },
    { result: { output: { bank: "different", retained: true, document_id: "doc" } } },
    { result: { output: { bank: f.bank, retained: false, document_id: "doc" } } },
    { status: "error" },
    { input: { project_dir: "/outside", key: "x", summary: privateText } },
  ].entries()) {
    await f.start("s", `m${i}`);
    await f.memory("recall", { result: { output: { bank: "different", results: [] } } });
    await f.memory("retain", extra);
    await f.check({ docs: "current", skip: "no_change" });
    await f.idle();
    await f.draft("s", "synthetic", f.notices.at(-1).metadata);
    await f.idle();
    assert.equal(f.report().status, "incomplete");
    assert.equal(f.report().memory, "failed");
    assert.equal(f.report().recall, "failed");
  }
  assert.equal(f.notices.length, 5);
});

test("overlapping execute calls on one message keep observing a verified retain after the first exits", async t => {
  const f = await fixture(t);
  await f.start();
  const first = f.call("execute");
  const second = { ...f.call("execute"), messageID: first.messageID };
  await f.tool["execute.before"](first);
  await f.tool["execute.before"](second);
  await f.innerMemory(first, "recall");
  await f.tool["execute.after"]({ ...first, status: "completed" });
  await f.innerMemory(second, "retain");
  await f.tool["execute.after"]({ ...second, status: "completed" });
  await f.check({ docs: "updated" });
  await f.idle();
  assert.deepEqual(f.notices, []);
  assert.equal(f.report().status, "complete");
  assert.deepEqual(f.result(), { version: 1, code: "usage", recall: "start", docs: "updated", memory: "retained" });
});

test("duplicate and unknown execute completions cannot close the remaining call", async t => {
  const f = await fixture(t);
  await f.start();
  const first = f.call("execute");
  const second = { ...f.call("execute"), messageID: first.messageID, status: "error" };
  await f.tool["execute.before"](first);
  await f.tool["execute.before"](second);
  await f.tool["execute.after"](second);
  await f.tool["execute.after"](second);
  await f.tool["execute.after"]({ ...second, id: "unknown" });
  await f.innerMemory(first, "recall");
  await f.tool["execute.after"]({ ...first, status: "completed" });
  await f.check({ docs: "current", skip: "no_change" });
  await f.idle();
  assert.deepEqual(f.notices, []);
  assert.equal(f.report().recall, "start");
});

test("after the last execute exits another message cannot authorize a late nested save", async t => {
  const f = await fixture(t);
  await f.start();
  const first = f.call("execute"), other = f.call("execute");
  const second = { ...f.call("execute"), messageID: first.messageID };
  for (const call of [first, second, second, other]) await f.tool["execute.before"](call);
  await f.tool["execute.after"]({ ...first, status: "completed" });
  await f.tool["execute.after"]({ ...second, status: "error" });
  await f.innerMemory(second, "retain");
  await f.innerMemory(other, "recall");
  await f.tool["execute.after"]({ ...other, status: "completed" });
  await f.check({ docs: "current", skip: "privacy" });
  await f.idle();
  assert.deepEqual(f.notices, []);
  assert.equal(f.report().memory, "privacy");
  assert.equal(f.report().recall, "start");
});

test("late results and background Code Mode work do not carry into another prompt or session", async t => {
  const f = await fixture(t);
  await f.start("a");
  assert.ok((await f.start("b")).tools.hindsight_check);
  await f.memory("recall", {}, "a");
  await f.check({ docs: "current", skip: "privacy" }, "a");
  const old = f.call("execute", "b");
  await f.tool["execute.before"](old);
  await f.start("b", "next");
  await f.innerMemory(old, "recall");
  await f.idle("a", [{ sessionID: "child", kind: "shell" }]);
  await f.idle("b");
  await f.draft("b", "synthetic", f.notices.at(-1).metadata);
  await f.idle("b");
  assert.equal(f.report("a").status, "complete");
  assert.equal(f.report("b").recall, "missing");
  assert.deepEqual(f.notices.map(n => n.sessionID), ["b"]);
});

test("a late opt-out, session move, missing adapter approval or unsupported session never triggers a repair", async t => {
  const f = await fixture(t);
  for (const [i, options] of [
    { info: { parentID: "parent" } }, { info: { fork: { sessionID: "parent" } } },
    { info: { metadata: { openchamber: { no_memory: true } } } },
    { info: { openchamber: { fork: { sessionID: "other" } } } },
    { meta: { no_memory: true } }, { meta: { openchamber: { forkedFrom: "parent" } } },
    { info: { metadata: "broken" } }, { sticky: { child: true } }, { sticky: { forked: true } },
    { record: { contextGroups: ["memory"] } }, { record: { messageID: "wrong" } },
    { record: { directory: "/other" } }, { record: { createdAt: 0 } },
  ].entries()) {
    const event = await f.start("s", `m${i}`, options);
    assert.deepEqual(event.system, []);
    assert.ok(!event.tools.hindsight_check);
    await f.idle();
  }
  await f.start("s", "late");
  f.state("s", { no_memory: true });
  await f.idle();
  await f.start("s", "move");
  f.sessions.s.location.directory = "/other";
  await f.idle();
  await f.start("s", "policy");
  f.sessions.s.metadata.openchamber.no_memory = true;
  await f.idle();
  await f.start("s", "env");
  process.env.HINDSIGHT_NO_MEMORY = "1";
  await f.idle();
  assert.deepEqual(f.notices, []);
  f.noReports();
});

test("outside the approved roots even a plausible adapter file registers nothing", async t => {
  const f = await fixture(t, { approved: false });
  assert.deepEqual(f.tools, {});
  assert.deepEqual(f.session, {});
  assert.deepEqual(f.tool, {});
});

test("hook notices do not shadow a delivered user prompt, and reusing a draft after opt-out removes guidance", async t => {
  const f = await fixture(t);
  await f.session.prompt(f.prepare());
  const event = { sessionID: "s", agent: "build", tools: { ...f.tools }, system: [],
    messages: [{ role: "user", id: "m" },
      { role: "user", id: "notice", metadata: { source: "openchamber-hooks", hookNotice: { status: "ok" } } }] };
  await f.session.context(event);
  await f.session.context(event);
  assert.equal(event.system.length, 1);
  assert.ok(event.tools.hindsight_check);
  f.state("s", { no_memory: true });
  await f.session.context(event);
  assert.deepEqual(event.system, []);
  assert.ok(!event.tools.hindsight_check);
  await f.idle();
  f.noReports();
});

test("a new edit invalidates a previous docs decision and skip, without repeating a successful recall", async t => {
  const f = await fixture(t);
  await f.start();
  await f.memory("recall");
  await f.check({ docs: "current", skip: "no_change" });
  const edit = f.call("patch");
  await f.tool["execute.before"](edit);
  await f.tool["execute.after"]({ ...edit, status: "completed" });
  await f.idle();
  assert.match(f.notices[0].description, /belge/);
  assert.doesNotMatch(f.notices[0].description, /recall/);
  await f.draft("s", "synthetic", f.notices[0].metadata);
  await f.memory("retain");
  await f.check({ docs: "updated" });
  await f.idle();
  assert.equal(f.report().status, "complete");
});

// Pause just the first check inside authorized(); later calls can finish first.
async function checkDuring(f, input, concurrent) {
  const get = f.ctx.session.get;
  const entered = Promise.withResolvers(), release = Promise.withResolvers();
  f.ctx.session.get = () => {
    f.ctx.session.get = get;
    entered.resolve();
    return release.promise;
  };
  const pending = f.check(input);
  await entered.promise;
  try {
    await concurrent();
  } finally {
    release.resolve(f.sessions.s);
  }
  return pending;
}

for (const name of ["patch", "edit", "write"]) {
  test(`${name} during authorization invalidates the pending docs decision and skip`, async t => {
    const f = await fixture(t);
    await f.start();
    await f.memory("recall");
    const edit = f.call(name);
    await f.tool["execute.before"](edit);
    const result = await checkDuring(f, { docs: "current", skip: "no_change" }, () =>
      f.tool["execute.after"]({ ...edit, status: "completed" }));
    await f.idle();
    assert.equal(f.notices.length, 1);
    assert.match(result.content, /geçersiz/);
    assert.match(f.notices[0].description, /belge kararı.*hindsight_retain/);
    assert.doesNotMatch(f.notices[0].description, /recall/);
    assert.deepEqual(f.result(), { version: 1, code: "checking" });
    await f.draft("s", "synthetic", f.notices[0].metadata);
    await f.check({ docs: "updated", skip: "already_recorded" });
    await f.idle();
    assert.equal(f.notices.length, 1);
    assert.equal(f.report().status, "complete");
    assert.deepEqual(f.result(), { version: 1, code: "usage", docs: "updated", recall: "start",
      memory: "already_recorded" });
  });
}

test("a failed edit during authorization leaves the pending decision valid", async t => {
  const f = await fixture(t);
  await f.start();
  await f.memory("recall");
  const edit = f.call("edit");
  await f.tool["execute.before"](edit);
  await checkDuring(f, { docs: "current", skip: "no_change" }, () =>
    f.tool["execute.after"]({ ...edit, status: "error" }));
  await f.idle();
  assert.deepEqual(f.notices, []);
  assert.equal(f.report().status, "complete");
});

test("a stale check cannot overwrite a fresh decision made after an edit during authorization", async t => {
  const f = await fixture(t);
  await f.start();
  await f.memory("recall");
  await checkDuring(f, { docs: "current", skip: "no_change" }, async () => {
    const edit = f.call("write");
    await f.tool["execute.before"](edit);
    await f.tool["execute.after"]({ ...edit, status: "completed" });
    await f.check({ docs: "updated", skip: "privacy" });
  });
  await f.idle();
  assert.deepEqual(f.notices, []);
  assert.deepEqual(f.result(), { version: 1, code: "usage", docs: "updated", recall: "start", memory: "privacy" });
});

test("the agent cannot carry a delayed decision from another prompt; switching agents cancels follow-up", async t => {
  const f = await fixture(t);
  await f.start();
  const old = f.call("hindsight_check");
  await f.tool["execute.before"](old);
  await f.start("s", "next");
  await f.memory("recall");
  await f.tools.hindsight_check.execute({ docs: "current", skip: "no_change" }, old);
  await f.idle();
  assert.equal(f.notices.length, 1);
  await f.start("s", "third");
  f.sessions.s.agent = "different";
  await f.idle();
  assert.equal(f.notices.length, 1);
});

test("ambiguous delivery or a repeated prompt does not open a second retry", async t => {
  const f = await fixture(t);
  await f.start();
  let calls = 0;
  f.ctx.session.synthetic = async () => { calls++; throw new Error(privateText); };
  await f.idle();
  await f.idle();
  await f.start();
  await f.idle();
  assert.equal(f.report().status, "incomplete");
  assert.equal(calls, 1);
});

test("a synthetic reminder cannot survive a transition to a disabled prompt", async t => {
  const f = await fixture(t);
  await f.start();
  await f.idle();
  await f.start("s", "second", { meta: { no_memory: true } });
  const latest = { role: "user", id: "second" };
  const event = { sessionID: "s", agent: "build", tools: { ...f.tools }, system: [],
    messages: [{ role: "user", id: "synthetic", metadata: f.notices[0].metadata }, latest] };
  await f.session.context(event);
  assert.deepEqual(event.messages, [latest]);
  assert.deepEqual(event.system, []);
});

test("a different user draft cannot act on an already active prompt", async t => {
  const f = await fixture(t);
  await f.start();
  const unrelated = await f.draft("s", "unrelated");
  assert.deepEqual(unrelated.system, []);
  assert.ok(!unrelated.tools.hindsight_check);
  await f.memory("recall");
  await f.check({ docs: "current", skip: "privacy" });
  await f.idle();
  f.noReports();
  assert.deepEqual(f.notices, []);
});

test("an edit completing from an earlier prompt cannot invalidate the new decision", async t => {
  const f = await fixture(t);
  await f.start();
  const old = f.call("patch");
  await f.tool["execute.before"](old);
  await f.start("s", "new");
  await f.memory("recall");
  await f.check({ docs: "current", skip: "no_change" });
  await f.tool["execute.after"]({ ...old, status: "completed" });
  await f.idle();
  assert.deepEqual(f.notices, []);
  assert.equal(f.report().status, "complete");
});

test("another idle before delivery cannot consume the pending follow-up", async t => {
  const f = await fixture(t);
  await f.start();
  await f.idle();
  await f.idle();
  f.noReports();
  const retry = await f.draft("s", "synthetic", f.notices[0].metadata);
  assert.equal(retry.messages.length, 1);
  assert.ok(retry.tools.hindsight_check);
  await f.memory("recall");
  await f.check({ docs: "current", skip: "no_change" });
  await f.idle();
  assert.equal(f.report().status, "late");
  assert.equal(f.notices.length, 1);
});

test("a host shell completion retains the original prompt and its existing recall", async t => {
  const f = await fixture(t);
  await f.start();
  await f.memory("recall");
  await f.idle("s", [{ kind: "shell", sessionID: "s", shellID: "job" }]);
  const event = { sessionID: "s", agent: "build", tools: { ...f.tools }, system: [],
    messages: [{ role: "user", id: "m" }, { role: "user", id: "completion",
      metadata: { source: "shell", shellID: "job", jobID: "job", state: "completed" } }] };
  await f.session.context(event);
  assert.ok(event.tools.hindsight_check);
  await f.check({ docs: "current", skip: "no_change" });
  await f.idle();
  assert.equal(f.report().status, "complete");
  assert.deepEqual(f.notices, []);
});

test("Stop receives the verified topic only for the matching user message, never in the durable report", async t => {
  const f = await fixture(t);
  await f.start();
  await f.memory("recall");
  await f.memory("retain", { input: { project_dir: f.directory, key: "hook-result-notices", summary: privateText } });
  await f.check({ docs: "updated", show_topic: true });
  assert.equal(f.result(), undefined);
  await f.idle();
  assert.deepEqual(f.result(), { version: 1, code: "usage", recall: "start", docs: "updated",
    memory: "retained", topic: "hook-result-notices" });
  assert.ok(!JSON.stringify(f.report()).includes("hook-result-notices"));
  assert.equal(f.result("s", "other"), undefined);
  assert.equal(f.result("other"), undefined);
  assert.deepEqual(f.notices, []);
});

test("unsafe keys, missing approval, a changed key and failed writes never expose a topic", async t => {
  const f = await fixture(t);
  for (const [i, key] of ["fixture-key", "a\nprivate-key", "simple-key\n", "a-" + "b".repeat(63),
    "secret-value", "api-key-123", "bad/path", "user@example.org", "different-key", "later-failed"].entries()) {
    const mid = `m${i}`;
    await f.start("s", mid);
    await f.memory("recall");
    await f.memory("retain", { input: { project_dir: f.directory, key, summary: privateText } });
    await f.check({ docs: "updated", show_topic: i !== 0 });
    if (key === "different-key") await f.memory("retain", { input: { project_dir: f.directory, key: "new-topic" } });
    if (key === "later-failed") await f.memory("retain", { status: "error" });
    await f.idle();
    if (key === "later-failed") {
      assert.deepEqual(f.result("s", mid), { version: 1, code: "checking" });
      await f.draft("s", "synthetic", f.notices.at(-1).metadata);
      await f.idle();
    }
    const result = f.result("s", mid);
    assert.equal(result.memory, key === "later-failed" ? "failed" : "retained");
    assert.ok(!Object.hasOwn(result, "topic"));
  }
});

test("a pending check becomes a final skip and opt-out prevents publication", async t => {
  const f = await fixture(t);
  await f.start();
  await f.idle();
  assert.deepEqual(f.result(), { version: 1, code: "checking" });
  await f.draft("s", "synthetic", f.notices[0].metadata);
  await f.memory("recall");
  await f.check({ docs: "current", skip: "privacy" });
  await f.idle();
  assert.deepEqual(f.result(), { version: 1, code: "usage", docs: "current", recall: "late", memory: "privacy" });
  await f.start("s", "second");
  f.state("s", { no_memory: true });
  await f.idle();
  assert.equal(f.result("s", "second"), undefined);
  await f.start("s", "legacy", { sticky: { hindsightRequest: undefined } });
  await f.memory("recall");
  await f.check({ docs: "current", skip: "no_change" });
  await f.idle();
  assert.equal(f.result("s", "legacy"), undefined);
  assert.equal(f.report().status, "complete");
});

test("topic approval is bound to the save observed before the asynchronous policy check", async t => {
  const f = await fixture(t);
  await f.start();
  await f.memory("recall");
  await f.memory("retain", { input: { project_dir: f.directory, key: "public-topic" } });
  await checkDuring(f, { docs: "current", show_topic: true }, () =>
    f.memory("retain", { input: { project_dir: f.directory, key: "other-topic" } }));
  await f.idle();
  assert.equal(f.result().memory, "retained");
  assert.ok(!Object.hasOwn(f.result(), "topic"));
});
