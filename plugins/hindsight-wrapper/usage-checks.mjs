import { memoryDisabled, projectScope } from "./session-start.mjs";
import { authorized, canWaitForStartup, excluded, publishNotice, report } from "./usage-policy.mjs";

const id = "local.hindsight-checks";
const check = "hindsight_check";
const edits = new Set(["patch", "edit", "write"]);
const docs = ["updated", "current", "not_applicable"];
const reasons = ["no_change", "already_recorded", "privacy"];
const instructions = "Görev başında Hindsight geçmişini ara. Son yanıttan önce ilgili belgeleri inceleyip " +
  "hindsight_check ile belge kararını bildir. Bu görevde doğrulanmış bir kayıt yoksa yalnız " +
  "gerekçeli atlama için skip kullan. Başarısız yazımı atlama sayma.";
const absent = value => value === "missing" || value === "failed";

function missing(turn) {
  const items = [];
  if (absent(turn.recall)) items.push("hindsight_recall");
  if (absent(turn.docs)) items.push("belge kararı");
  if (absent(turn.memory)) items.push(turn.memory === "failed" ? "doğrulanmamış kayıt" : "hindsight_retain veya atlama gerekçesi");
  return items;
}

function operation(event) {
  if (event.tool === check || edits.has(event.tool)) return event.tool;
  const name = event.info?.name;
  if (event.info?.options?.namespace !== "hindsight" || event.tool !== `hindsight_${name}`) return;
  if (name === "hindsight_recall") return "recall";
  if (name === "hindsight_retain") return "retain";
}

function safeTopic(key) {
  if (typeof key !== "string" || key.length > 64 || !/^[a-z][a-z0-9]*(?:-[a-z0-9]+)+$/.test(key)) return;
  if (/(?:^|-)(?:sk|ghp|token|secret|password|passwd|credential|authorization|bearer|api-key|private-key)(?:-|$)|[a-z0-9]{25}|\d{7}/.test(key)) return;
  return key;
}

function observe(turn, event, call) {
  const { input, result, status } = event;
  const value = result?.output;
  const confirmed = status === "completed" && !memoryDisabled(input) &&
    value?.bank === turn.bank && projectScope(input?.project_dir)?.bank === turn.bank;
  if (call.op === "recall") {
    if (!absent(turn.recall)) return;
    const ok = confirmed && !input.legacy && value.legacy === false && Array.isArray(value.results) &&
      typeof input.query === "string" && input.query.trim();
    turn.recall = ok ? (call.early ? "start" : "late") : "failed";
  } else {
    turn.memory = confirmed && value.retained === true && typeof value.document_id === "string" &&
      value.document_id.trim() ? "retained" : "failed";
    turn.save = turn.memory === "retained" ? { topic: safeTopic(input.key) } : undefined;
  }
}

function decisionTool(ctx, turns) {
  return {
    name: check,
    description: "İlgili belgeleri inceledikten sonra kararını bildir. Kayıt yaptıysan skip verme. " +
      "Kalıcı yeni bilgi yoksa no_change, zaten kayıtlıysa already_recorded, gizlilik için privacy seç. Belleğe yazmaz.",
    input: {
      type: "object", additionalProperties: false, required: ["docs"],
      properties: {
        docs: { type: "string", enum: docs, description: "updated: güncelledim; current: güncel; not_applicable: ilgili belge yok" },
        skip: { type: "string", enum: reasons },
        show_topic: { type: "boolean", description: "Kaydedilen son konu anahtarı herkese gösterilebilecek bir teknik başlıksa true ver. Özel bilgi varsa boş bırak." },
      },
    },
    options: { codemode: false },
    async execute(input, context) {
      const turn = turns.get(context.sessionID);
      const call = turn?.calls.get(context.id);
      if (!turn?.active || turn.agent !== context.agent || context.signal?.aborted ||
          call?.op !== check || call.messageID !== context.messageID ||
          !docs.includes(input?.docs) || (input.skip !== undefined && !reasons.includes(input.skip)) ||
          !await authorized(ctx, turn) || turns.get(context.sessionID) !== turn || context.signal?.aborted) {
        return { content: "Denetim etkin değil veya karar geçersiz." };
      }
      if (call.editGeneration !== turn.editGeneration) {
        return { content: "Denetim sırasında dosya değişti. Önceki karar geçersiz; belgeleri yeniden kontrol et." };
      }
      turn.docs = input.docs;
      // Bind approval to the exact retain observed before the asynchronous
      // policy check. A concurrent retain gets a different object, even for
      // two writes with the same key.
      if (turn.save && turn.save === call.save) turn.save.visible = input.show_topic === true && !input.skip;
      if (turn.memory !== "retained" && turn.memory !== "failed") turn.memory = input.skip ?? "missing";
      const needs = missing(turn);
      return { content: needs.length ? `Hindsight denetimi eksik: ${needs.join(", ")}.` :
        `Hindsight: belge=${turn.docs}, geçmiş=${turn.recall}, kayıt=${turn.memory}.` };
    },
  };
}

function filterDraft(event, turn) {
  if (!turn && event.tools) delete event.tools[check];
  if (!Array.isArray(event.messages)) return;
  for (let i = event.messages.length - 1; i >= 0; i--) {
    const message = event.messages[i];
    if (message.role !== "user" || message.metadata?.source !== id) continue;
    if (!turn?.retry || message.metadata.request !== turn.messageID) event.messages.splice(i, 1);
  }
}

// OpenCode projects background completions as user messages. Look past these
// notices, still requiring the original prompt ID or our own one-shot retry.
function isNotice({ metadata: meta }) {
  switch (meta?.source) {
    case "openchamber-hooks": return !!meta.hookNotice;
    case "shell": return !!meta.shellID && meta.shellID === meta.jobID;
    case "subagent": return !!(meta.childSessionID || meta.jobID);
    case "codemode": return !!meta.jobID;
    default: return false;
  }
}

// OpenCode snapshots Code Mode tools before the context hook. Its own startup
// grace can expire while the local MCP process is still handshaking. Observe
// host status only; the adapter may deliver its grant later in prompt admission.
async function waitForStartup(ctx, turn) {
  if (!ctx.mcp?.list || !ctx.event?.subscribe) return;
  const controller = new AbortController();
  const { signal } = controller;
  let timer;
  const deadline = new Promise(done => { timer = setTimeout(done, 4_000); });
  async function pending() {
    const servers = await ctx.mcp.list({}, { signal });
    return (servers?.data ?? servers).some(s => s.name === "hindsight" && s.status?.status === "pending");
  }
  async function changes() {
    for await (const event of ctx.event.subscribe({ types: ["mcp.status.changed"], signal })) {
      if (signal.aborted || (event.data?.server === "hindsight" && !await pending())) return;
    }
  }
  try {
    if (!await Promise.race([canWaitForStartup(ctx, turn, signal), deadline])) return;
    if (!await Promise.race([pending(), deadline])) return;
    // Subscribe before the second read so a connection between reads is not lost.
    await Promise.race([deadline, changes(), pending().then(wait => wait ? deadline : undefined)]);
  } catch {
    // Status is advisory. Missing tools still require the usual verified checks.
  } finally {
    clearTimeout(timer);
    controller.abort();
  }
}

export default {
  id,
  async setup(ctx) {
    const directory = ctx.location.directory;
    const scope = projectScope(directory);
    if (!scope || memoryDisabled()) return;
    const turns = new Map();
    const prompts = new Map();
    const guidance = new WeakSet();
    const current = turn => turns.get(turn.sessionID) === turn;
    const drop = turn => { if (current(turn)) turns.delete(turn.sessionID); };
    await ctx.tool.transform(editor => editor.add(decisionTool(ctx, turns)));

    // Only a genuine prompt can open a turn. Synthetic messages, compaction,
    // background wakes and repeated drafts cannot reset its retry allowance.
    await ctx.session.hook("prompt", event => {
      const { sessionID, messageID } = event;
      if (!sessionID || !messageID) return;
      if (excluded(event) || excluded(event.prompt)) return void turns.delete(sessionID);
      const key = `${sessionID}\0${messageID}`;
      // A duplicate must share its original wait even if a newer prompt
      // has already taken ownership of the session.
      if (prompts.has(key)) return prompts.get(key);
      if (prompts.size >= 512) prompts.delete(prompts.keys().next().value);
      turns.delete(sessionID);
      if (turns.size >= 256) turns.delete(turns.keys().next().value);
      const turn = {
        sessionID, messageID, directory, bank: scope.bank, active: false, started: false, retry: false,
        recall: "missing", docs: "missing", memory: "missing", editGeneration: 0, calls: new Map(), executing: new Map(),
      };
      turns.set(sessionID, turn);
      const startup = waitForStartup(ctx, turn).finally(() => {
        if (prompts.get(key) === startup) prompts.set(key, undefined);
      });
      prompts.set(key, startup);
      return startup;
    });

    await ctx.session.hook("context", async event => {
      const turn = turns.get(event.sessionID);
      if (event.system.some(part => guidance.has(part))) event.system = event.system.filter(part => !guidance.has(part));
      const message = event.messages?.findLast(m => m.role === "user" && !isNotice(m));
      const repair = turn?.retry && message?.metadata?.source === id && message.metadata.request === turn.messageID;
      if (!turn || (message?.id !== turn.messageID && !repair)) {
        // A queued prompt may not have appeared in a draft yet. Once active,
        // never give another user's draft authority over this prompt's calls.
        if (turn?.active) drop(turn);
        return filterDraft(event);
      }
      if (excluded(event) || excluded(message) || message?.content?.some?.(excluded) ||
          (event.directory && event.directory !== directory) || (turn.active && turn.agent !== event.agent) ||
          !await authorized(ctx, turn) || !current(turn) || event.signal?.aborted) {
        drop(turn);
        return filterDraft(event);
      }
      turn.active = true;
      turn.agent = event.agent;
      if (repair) turn.awaitingRepair = false;
      filterDraft(event, turn);
      const part = { type: "text", text: instructions };
      guidance.add(part);
      event.system.push(part);
    });
    for (const kind of ["compaction", "generate"]) {
      await ctx.session.hook(kind, event => filterDraft(event));
    }

    await ctx.tool.hook("execute.before", event => {
      const turn = turns.get(event.sessionID);
      if (!turn?.active || turn.agent !== event.agent) return;
      if (event.tool === "execute") {
        // Nested tools share the assistant message with all its active wrappers.
        const active = turn.executing.get(event.messageID) ?? new Set();
        active.add(event.id);
        turn.executing.set(event.messageID, active);
        return;
      }
      // Detached work must not mark an unrelated foreground recall as late.
      if (event.codemode && !turn.executing.has(event.messageID)) return;
      const op = operation(event);
      if (op) {
        turn.calls.set(event.id, { op, messageID: event.messageID, early: !turn.started && !turn.retry,
          editGeneration: turn.editGeneration, save: op === check ? turn.save : undefined });
      }
      if (op !== "recall" && event.tool !== "skill") turn.started = true;
    });
    await ctx.tool.hook("execute.after", event => {
      const turn = turns.get(event.sessionID);
      if (!turn?.active || turn.agent !== event.agent) return;
      if (event.tool === "execute") {
        const active = turn.executing.get(event.messageID);
        if (active?.delete(event.id) && active.size === 0) turn.executing.delete(event.messageID);
        return;
      }
      const call = turn.calls.get(event.id);
      if (!call || call.messageID !== event.messageID || call.op !== operation(event)) return;
      turn.calls.delete(event.id);
      if (call.op === "recall" || call.op === "retain") observe(turn, event, call);
      if (event.status === "completed" && edits.has(call.op)) {
        turn.editGeneration++;
        turn.docs = "missing";
        if (turn.save) turn.save = { topic: turn.save.topic };
        if (reasons.includes(turn.memory)) turn.memory = "missing";
      }
    });

    await ctx.session.hook("experimental.idle", async event => {
      const { sessionID } = event;
      const turn = turns.get(sessionID);
      if (!turn?.active || turn.busy || turn.awaitingRepair || event.background?.some(job => job.sessionID === sessionID)) return;
      turn.busy = true;
      try {
        if (excluded(event) || !await authorized(ctx, turn) || !current(turn)) return drop(turn);
        const needs = missing(turn);
        if (needs.length && !turn.retry) {
          await publishNotice(turn, true);
          if (!current(turn)) return;
          turn.retry = true;
          turn.awaitingRepair = true;
          const description = `Hindsight denetimi eksik: ${needs.join(", ")}`;
          try {
            await ctx.session.synthetic({
              sessionID, description, metadata: { source: id, request: turn.messageID },
              text: `${description}. Yalnız eksikleri bu turda bir kez tamamla. ${instructions} ` +
                "Mevcut aramayı veya doğrulanmış kaydı yineleme. Gereksiz kayıt oluşturma. " +
                "Hizmet yoksa ya da doğrulanamıyorsa eksiği kısaca belirt. Önceki yanıtı tekrarlama.",
            });
            return;
          } catch {
            // Delivery may already have happened. Never submit another prompt.
          }
        }
        // In OpenCode 2.6.7 even resume:false inside idle can drive another step.
        // Close with a local receipt, never with a second synthetic message.
        drop(turn);
        if (needs.length) console.warn(`Hindsight denetimi eksik: ${needs.join(", ")}`);
        await Promise.all([publishNotice(turn), report(turn, needs.length ? "incomplete" : turn.recall === "late" ? "late" : "complete")]);
      } finally {
        turn.busy = false;
      }
    });
  },
};
