import { test } from "node:test";
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import assert from "node:assert/strict";
import { handleRequest } from "../mcp-server.mjs";
import { memoryInstructions } from "../instructions.mjs";
import { POLICY_HEADER, POLICY_VERSION } from "../session-start.mjs";

test("the working agent owns new project notes and refreshes the existing index", () => {
  assert.match(memoryInstructions, /hindsight_recall.*yeterli kanıt.*project-scan/i);
  assert.match(memoryInstructions, /Agent Memory.*remember.*Codebase Memory.*ayrı ajan veya model başlatma/);
});

test("hooks and MCP describe the same ordered project scan", async () => {
  const list = await handleRequest({jsonrpc: "2.0", id: 1, method: "tools/list"});
  const schema = list.result.tools.find(t => t.name === "hindsight_retain").inputSchema;
  for (const guide of [memoryInstructions, schema.properties.summary.description]) {
    assert.match(guide, /project-scan.*Amaç:.*Mimari:.*Giriş noktaları:.*Çalıştırma:.*Test\/kalite:.*Önemli kararlar:.*Açık işler\/riskler:.*Tuzaklar:/);
  }
});

test("MCP returns the stored document name and reports missing fields", async t => {
  // A linked checkout can have its canonical Git root outside the checkout.
  // Give this format test a project of its own, even inside a nested TMPDIR.
  const project = mkdtempSync(join(tmpdir(), "hindsight-format-"));
  t.after(() => rmSync(project, { recursive: true, force: true }));
  execFileSync("git", ["-C", project, "init", "-q"], { stdio: "ignore" });
  const original = process.env.HINDSIGHT_APPROVED_DIRS;
  process.env.HINDSIGHT_APPROVED_DIRS = project;
  t.after(() => {
    if (original === undefined) delete process.env.HINDSIGHT_APPROVED_DIRS;
    else process.env.HINDSIGHT_APPROVED_DIRS = original;
  });
  const scan = { project_dir: project, key: "project-scan", summary: "Amaç: Test." };
  const retain = () => handleRequest({jsonrpc: "2.0", id: 1, method: "tools/call",
    params: { name: "hindsight_retain", arguments: scan }});
  const id = "project-scan-2026-12-27-demo";
  const policy = { [POLICY_HEADER]: POLICY_VERSION };
  let invalid = true;
  t.mock.method(globalThis, "fetch", async (url, opts) => {
    if (!opts.body) return Response.json({status:"healthy", database:"connected"}, {headers:policy});
    if (invalid) return Response.json({detail:"Eksik bölümler: Mimari"}, {
      status:422, headers:{...policy, "x-hindsight-record-error":"format"}});
    const bank_id = decodeURIComponent(url.pathname.split("/").at(-2));
    return Response.json({success:true, bank_id, items_count:1, async:false}, {
      headers:{...policy, "x-hindsight-document-id":id}});
  });
  const error = await retain();
  assert.equal(error.result.isError, true);
  assert.match(error.result.content[0].text, /Eksik bölümler: Mimari/);
  invalid = false;
  const ok = await retain();
  assert.equal(JSON.parse(ok.result.content[0].text).document_id, id);
});
