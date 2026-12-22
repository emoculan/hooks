import test from "node:test";
import assert from "node:assert/strict";
import { existsSync } from "node:fs";

const moduleURL = new URL("./events.js", import.meta.url);
const bridge = existsSync(moduleURL) ? await import(moduleURL) : {};
const cwd = "/tmp/example-project";

async function fixture(session = { time: { created: 101 }, metadata: { openchamber: {} } }) {
  assert.equal(typeof bridge.receiveMemoryEvents, "function", "receiveMemoryEvents dışa aktarılmalı");
  const calls = [];
  const handle = bridge.receiveMemoryEvents({
    directory: cwd,
    since: 100,
    getSession: async () => session,
    invoke: async (payload) => { calls.push(payload); return ""; },
  });
  const send = (type, data = {}, directory = cwd) => handle({
    type: "session." + type,
    location: { directory },
    data: { sessionID: "s", ...data },
  });
  const enqueue = (id, text, type = "user") => send("inbox.enqueued", {
    inboxID: id,
    item: { type, payload: { text, files: [{ value: "not for learning" }] } },
  });
  const deliver = (id) => send("inbox.delivered", { inboxID: id });
  const answer = async (id, text, finish) => {
    await send("text.ended", { assistantMessageID: id, text, ordinal: 1 });
    await send("step.ended", { assistantMessageID: id, finish });
  };
  return { calls, send, enqueue, deliver, answer };
}

test("yalnızca teslim edilen insan metni ve nihai yanıt bellek kancasına gider", async () => {
  const f = await fixture();
  await f.enqueue("u", "merhaba");
  await f.deliver("u");
  await f.answer("a", "ara araç anlatımı", "tool-calls");
  await f.answer("b", "dünya", "stop");
  await f.send("execution.succeeded");
  await f.send("execution.succeeded");
  assert.deepEqual(f.calls.map((p) => p.hook_event_name), ["SessionStart", "UserPromptSubmit", "Stop"]);
  assert.equal(f.calls[1].prompt, "merhaba");
  assert.equal(f.calls[2].last_assistant_message, "dünya");
  assert.equal(f.calls[2].turn_id, "u");
  assert.doesNotMatch(JSON.stringify(f.calls), /ara araç|not for learning/);
});

test("eski oturumlar, OpenChamber dışı oturumlar, alt oturumlar ve farklı klasörler yok sayılır", async () => {
  for (const session of [
    { time: { created: 99 }, metadata: { openchamber: {} } },
    { time: { created: 101 }, metadata: {} },
    { time: { created: 101 }, metadata: { openchamber: {} }, parentID: "parent" },
  ]) {
    const f = await fixture(session);
    await f.enqueue("u", "gizli");
    await f.deliver("u");
    await f.send("execution.succeeded");
    assert.deepEqual(f.calls, []);
  }
  const f = await fixture();
  await f.send("inbox.enqueued", { inboxID: "u", item: { type: "user", payload: { text: "başka yer" } } }, "/tmp/other");
  await f.deliver("u");
  assert.deepEqual(f.calls, []);
});

test("iptal edilen ve sentetik istemler eğitmez; kesinti yarım cevabı kaydetmez", async () => {
  const f = await fixture();
  await f.enqueue("a", "iptal");
  await f.send("inbox.cancelled", { inboxID: "a" });
  await f.deliver("a");
  await f.enqueue("b", "otomasyon", "synthetic");
  await f.deliver("b");
  await f.enqueue("c", "gerçek");
  await f.deliver("c");
  await f.answer("d", "yarım", "length");
  await f.send("execution.interrupted", { reason: "user" });
  await f.send("execution.succeeded");
  assert.deepEqual(f.calls.map((p) => p.hook_event_name), ["SessionStart", "UserPromptSubmit", "Interrupt"]);
  assert.doesNotMatch(JSON.stringify(f.calls), /iptal|otomasyon|yarım/);
});
