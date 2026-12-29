// Opt-in host test: use a disposable OpenCode home, the installed adapter and
// a deterministic loopback provider. No credentials or live Hindsight writes.
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { homedir, tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { test } from "node:test";

const source = resolve(import.meta.dirname, "../..");
const installed = process.argv.includes("--installed");
const notices = process.argv.includes("--notices");
const local = join(homedir(), ".config/opencode/plugins");
const adapter = join(homedir(), ".config/openchamber/hooks-adapter/adapter.py");
const runtime = installed ? join(homedir(), ".local/share/hindsight/session-memory") : source;

// Simulate OpenChamber's prompt and Stop dispatch. The actual adapter reads the
// disposable host's session row and invokes the normal hook for that project.
const bridge = `
import { execFileSync } from "node:child_process";
import { appendFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
export default {
  id: "test.hindsight-bridge",
  async setup(ctx) {
    let message;
    function send(input) {
      const out = execFileSync("python3", ["-IB", join(homedir(), ".config/openchamber/hooks-adapter/adapter.py"), "hindsight"],
        { input: JSON.stringify(input), timeout: 8000, encoding: "utf8" });
      if (process.env.CHECK_NOTICE) appendFileSync(join(homedir(), "notices"), out);
    }
    await ctx.session.hook("prompt", async ({ sessionID, messageID }) => {
      const metadata = { openchamber: { no_memory: process.env.CHECK_CASE === "opt-out" } };
      await ctx.session.update({ sessionID, metadata });
      const input = { session_id: sessionID, message_id: messageID, hook_event_name: "UserPromptSubmit",
        prompt: "fixture", cwd: ctx.location.directory, metadata };
      message = messageID;
      send(input);
    });
    if (process.env.CHECK_NOTICE) await ctx.session.hook("experimental.idle", ({sessionID}) => {
      send({session_id: sessionID, message_id: message, hook_event_name: "Stop", cwd: ctx.location.directory});
    });
  },
};`;

function prepare(home, scenario) {
  const project = join(home, "work");
  const config = join(home, ".config/opencode");
  const plugins = join(config, "plugins");
  const checks = join(plugins, "hindsight-checks");
  const hooks = join(home, ".config/openchamber/hooks-adapter");
  const helper = join(home, ".local/share/hindsight");
  for (const dir of [project, checks, hooks, helper]) mkdirSync(dir, { recursive: true });
  if (notices && !installed) {
    execFileSync("python3", ["-IBS", resolve(source, "../../hooks/agent-memory/install/prepare-openchamber-hook-outcomes.py"),
      "--adapter", adapter, "--output", join(hooks, "adapter.py")]);
  } else copyFileSync(adapter, join(hooks, "adapter.py"));
  copyFileSync(join(local, "model-context.js"), join(plugins, "model-context.js"));
  for (const name of ["index.js", "usage-policy.mjs", "session-start.mjs"]) {
    const from = installed ? join(local, "hindsight-checks", name) :
      join(source, name === "index.js" ? "usage-checks.mjs" : name);
    copyFileSync(from, join(checks, name));
  }
  for (const name of ["codex-hook.mjs", "session-start.mjs", "instructions.mjs"]) {
    copyFileSync(join(runtime, name), join(helper, name));
  }
  writeFileSync(join(helper, "new-sessions-since.txt"), scenario === "old" ? "9999999999999" : "1");
  writeFileSync(join(plugins, "test-dispatch.js"), bridge);
  return { project, config };
}

function answer(res, index, action, project) {
  const code = `const project_dir=${JSON.stringify(project)};
    await tools.hindsight.hindsight_recall({project_dir,query:"fixture"});
    ${action === "save" ? 'await tools.hindsight.hindsight_retain({project_dir,key:"hook-result-notices",summary:"private fixture"});' : ""}
    return "ok"`;
  const func = action === "docs" || action === "skip" ? {
    name: "hindsight_check", arguments: JSON.stringify(action === "skip" ?
      { docs: "current", skip: "no_change" } : { docs: "updated", ...(notices && { show_topic: true }) }),
  } : action && { name: "execute", arguments: JSON.stringify({ code }) };
  const message = func ? { role: "assistant", tool_calls: [
    { index: 0, id: `call_${index}`, type: "function", function: func },
  ] } : { role: "assistant", content: "done" };
  res.setHeader("Content-Type", "text/event-stream");
  for (const [delta, finish_reason] of [[message, null], [{}, func ? "tool_calls" : "stop"]]) {
    const chunk = { id: `chatcmpl-${index}`, object: "chat.completion.chunk", created: 1700000000, model: "local",
      choices: [{ index: 0, delta, finish_reason }] };
    res.write(`data: ${JSON.stringify(chunk)}\n\n`);
  }
  res.end("data: [DONE]\n\n");
}

for (const [scenario, actions, expected] of [
  ["saved", ["save", "docs", null], ["complete", "start", "retained", false]],
  ["slow-start", ["save", "docs", null], ["complete", "start", "retained", false]],
  ["missing-mcp", ["save", "docs", null, null], ["incomplete", "missing", "missing", true]],
  ["skipped", ["recall", "skip", null], ["complete", "start", "no_change", false]],
  ["repaired", [null, "recall", "skip", null], ["late", "late", "no_change", true]],
  ["unresolved", [null, null], ["incomplete", "missing", "missing", true]],
  ["failed-write", ["save", "skip", null, null], ["incomplete", "start", "failed", true]],
  ["opt-out", [null]], ["old", [null]], ["outside", [null]],
]) {
  test(`${installed ? "installed" : "source"}: OpenCode + adapter + MCP: ${scenario}`, async t => {
    const home = mkdtempSync(join(tmpdir(), "usage-checks-host-"));
    t.after(() => rmSync(home, { recursive: true, force: true }));
    const { project, config } = prepare(home, scenario);
    const drafts = [], memory = [];
    const server = createServer(async (req, res) => {
      let body = "";
      for await (const part of req) body += part;
      if (req.url.startsWith("/session-memory/v1/")) {
        const op = req.url.split("/").at(-1);
        if (op !== "status") memory.push(op);
        res.setHeader("x-hindsight-session-memory", "no-llm-v1");
        res.end(JSON.stringify(op === "status" ? { status: "healthy", database: "connected" } :
          op === "recall" ? { results: [] } :
            { success: true, async: scenario === "failed-write", items_count: 1,
              bank_id: decodeURIComponent(req.url.split("/").at(-2)) }));
        return;
      }
      if (req.url !== "/v1/chat/completions" || drafts.length > actions.length) {
        res.writeHead(400).end();
        return;
      }
      const request = JSON.parse(body);
      drafts.push({ tool: request.tools.some(item => item.function.name === "hindsight_check"),
        reminder: JSON.stringify(request.messages).includes("hindsight_recall"),
        retry: request.messages.some(m => m.role === "user" && JSON.stringify(m).includes("Hindsight denetimi eksik:")) });
      answer(res, drafts.length, actions[drafts.length - 1], project);
    });
    await new Promise(done => server.listen(0, "127.0.0.1", done));
    t.after(() => server.close());
    const host = `http://127.0.0.1:${server.address().port}`;
    const approved = scenario === "outside" ? config : project;
    const command = [process.execPath];
    if (scenario === "slow-start") {
      // Exceed OpenCode 2.7's two-second MCP grace period, leaving the real
      // stdio handshake, tool discovery and Code Mode calls intact.
      const preload = join(home, "slow-start.mjs");
      writeFileSync(preload, "await new Promise(done => setTimeout(done, 2600));");
      command.push("--import", preload);
    }
    command.push(join(runtime, "mcp-server.mjs"));
    writeFileSync(join(config, "opencode.json"), JSON.stringify({
      update: "disable", model: "fixture/local",
      providers: { fixture: {
        name: "Fixture", package: "aisdk:@ai-sdk/openai-compatible", settings: { apiKey: "fixture", baseURL: `${host}/v1` },
        models: { local: { name: "Local", capabilities: { tools: true, input: ["text"], output: ["text"] },
          cost: { input: 0, output: 0 }, limit: { context: 100_000, output: 10_000 } } },
      } },
      mcp: { servers: scenario === "missing-mcp" ? {} : { hindsight: {
        type: "local", command,
        environment: { HINDSIGHT_APPROVED_DIRS: approved, HINDSIGHT_HEALTH_URL: `${host}/health` },
      } } },
    }));
    const proc = spawn("opencode", ["run", "--standalone", "--auto", "--title", "fixture", "-m", "fixture/local", "fixture"], {
      cwd: project, timeout: 25_000, stdio: "ignore",
      env: { HOME: home, PATH: process.env.PATH, XDG_CONFIG_HOME: join(home, ".config"), XDG_RUNTIME_DIR: home,
        XDG_DATA_HOME: join(home, ".local/share"), XDG_CACHE_HOME: join(home, ".cache"), XDG_STATE_HOME: join(home, ".local/state"),
        OPENCODE_DISABLE_MODELS_FETCH: "1", OPENCODE_DISABLE_AUTOUPDATE: "1",
        HINDSIGHT_APPROVED_DIRS: approved, CHECK_CASE: scenario, CHECK_NOTICE: notices ? "1" : "" },
    });
    const code = await new Promise((done, fail) => { proc.once("close", done); proc.once("error", fail); });
    const folder = join(home, ".local/state/hindsight/usage-checks");
    const files = readdirSync(join(home, ".local/state"), { recursive: true }).filter(f => f.startsWith("hindsight/usage-checks/"));
    const result = files.length === 1 ? JSON.parse(readFileSync(join(folder, readdirSync(folder)[0]), "utf8")) : undefined;
    const diagnostics = JSON.stringify({ drafts, memory, recall: result?.recall, docs: result?.docs, write: result?.memory });
    assert.equal(code, 0, diagnostics);
    assert.equal(drafts.length, actions.length, diagnostics);
    assert.equal(drafts[0].reminder, !!expected, "adapter reminder in the model request");
    assert.ok(drafts.every(d => d.tool === !!expected), "decision tool visibility");
    assert.equal(drafts.some(d => d.retry), expected?.[3] ?? false);
    assert.deepEqual(memory, scenario === "missing-mcp" ? [] :
      actions.includes("save") ? ["recall", "retain"] : actions.includes("recall") ? ["recall"] : []);
    assert.equal(files.length, expected ? 1 : 0);
    if (expected) {
      assert.deepEqual([result.status, result.recall, result.memory, result.retry], expected);
    }
    if (notices) {
      const records = readFileSync(join(home, "notices"), "utf8").trim().split("\n")
        .map(line => JSON.parse(line).hookSpecificOutput.notice);
      const notice = code => ({ version: 1, component: "hindsight", code });
      const expectedRecords = [notice(expected ? "published" : "skipped")];
      if (expected?.[3]) expectedRecords.push(notice("checking"));
      expectedRecords.push(expected ? {
        ...notice("usage"), recall: expected[1], docs: actions.includes("docs") ? "updated" :
          scenario === "unresolved" ? "missing" : "current", memory: expected[2],
        ...(expected[2] === "retained" && { topic: "hook-result-notices" }),
      } : notice("skipped"));
      assert.deepEqual(records, expectedRecords);
    }
  });
}
