import { createHash } from "node:crypto";
import { promises as fs } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";

const PLUGIN_ID = "local.model-context";
const DEFAULT_CONTEXT_DIR = path.join(
  homedir(),
  ".config",
  "openchamber",
  "hooks-adapter",
  "model-context",
);
const TTL_MS = 30 * 60 * 1000;
const FUTURE_SKEW_MS = 60 * 1000;
const MAX_FILE_BYTES = 256 * 1024;
const MAX_CONTEXTS = 32;
const MAX_CONTEXT_CHARS = 16_000;
const MAX_TOTAL_CHARS = 32_000;
const MAX_PRIOR_CONTEXTS = 32;
function contextDir() {
  return process.env.OPENCHAMBER_MODEL_CONTEXT_DIR || DEFAULT_CONTEXT_DIR;
}

function fileNameFor(sessionID, messageID) {
  const digest = createHash("sha256")
    .update(`${sessionID}\0${messageID}`, "utf8")
    .digest("hex");
  return `${digest}.json`;
}

function sameDirectory(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || !a || !b) return false;
  return path.resolve(a) === path.resolve(b);
}

function userText(message) {
  if (typeof message?.text === "string") return message.text;
  if (typeof message?.content === "string") return message.content;
  const parts = Array.isArray(message?.content) ? message.content : message?.parts;
  if (!Array.isArray(parts)) return undefined;
  const texts = parts.filter((part) => part?.type === "text" && typeof part.text === "string").map((part) => part.text);
  return texts.length ? texts.join("\n") : undefined;
}

async function deliveredUsers(ctx, sessionID) {
  if (!ctx?.session || typeof ctx.session.context !== "function") return undefined;
  let messages;
  try {
    messages = await ctx.session.context({ sessionID });
  } catch {
    return undefined;
  }
  if (!Array.isArray(messages)) return undefined;
  return messages.filter((message) => message && typeof message === "object"
    && (message.type === "user" || message.role === "user"))
    .map((message) => ({
      id: typeof message.id === "string" && message.id.length > 0 ? message.id : undefined,
      text: userText(message),
    }));
}

function boundedContexts(record) {
  if (!record || typeof record !== "object" || Array.isArray(record)) return [];
  if (!Array.isArray(record.contexts)) return [];
  const contexts = [];
  const seen = new Set();
  let total = 0;
  for (const value of record.contexts) {
    if (typeof value !== "string" || !value.trim() || seen.has(value)) continue;
    if (value.length > MAX_CONTEXT_CHARS) continue;
    if (contexts.length >= MAX_CONTEXTS || total + value.length > MAX_TOTAL_CHARS) break;
    seen.add(value);
    contexts.push(value);
    total += value.length;
  }
  return contexts;
}

async function readRecord(file, originalName, sessionID, now, expectedMessageID) {
  let stat;
  try {
    stat = await fs.lstat(file);
  } catch {
    return undefined;
  }
  if (!stat.isFile() || stat.size > MAX_FILE_BYTES) return undefined;
  const mtimeAge = now - stat.mtimeMs;
  if (mtimeAge < -FUTURE_SKEW_MS || mtimeAge > TTL_MS) return undefined;

  let record;
  try {
    const raw = await fs.readFile(file, "utf8");
    record = JSON.parse(raw);
  } catch {
    return undefined;
  }
  if (!record || typeof record !== "object" || Array.isArray(record)) return undefined;
  if (record.sessionID !== sessionID) return undefined;
  if (typeof record.messageID !== "string" || !record.messageID) return undefined;
  if (record.messageID !== expectedMessageID) return undefined;
  if (originalName !== fileNameFor(sessionID, record.messageID)) return undefined;
  if (typeof record.directory !== "string" || !path.isAbsolute(record.directory)) return undefined;
  if (typeof record.createdAt !== "number" || !Number.isFinite(record.createdAt)) return undefined;
  const createdAtAge = now - record.createdAt;
  if (createdAtAge < -FUTURE_SKEW_MS || createdAtAge > TTL_MS) return undefined;

  const contexts = boundedContexts(record);
  if (contexts.length === 0) return undefined;
  const graphContexts = new Set(Array.isArray(record.graphContexts)
    ? record.graphContexts.filter((value) => contexts.includes(value))
    : []);
  let groups;
  if (Object.hasOwn(record, "contextGroups")) {
    if (!Array.isArray(record.contextGroups) || record.contextGroups.length !== record.contexts.length) return undefined;
    groups = new Map();
    for (const [i, text] of record.contexts.entries()) {
      if (groups.has(text)) return undefined;
      groups.set(text, record.contextGroups[i]);
    }
  }
  return { contexts, graphContexts, groups, directory: record.directory, createdAt: record.createdAt };
}

function stripWholeContext(text, context) {
  // The vendor appends its context after a newline. Require this exact
  // terminal block; matching a line in the middle of actual tool output
  // could hide legitimate file or search content.
  const suffix = `\n${context}`;
  return text.endsWith(suffix) ? text.slice(0, -suffix.length) : text;
}

function stripResultContexts(result, contexts, depth = 0) {
  if (depth > 6 || result == null || contexts.size === 0) return result;
  if (typeof result === "string") {
    for (const context of contexts) result = stripWholeContext(result, context);
    return result;
  }
  if (Array.isArray(result)) {
    const next = result.map((part) => stripResultContexts(part, contexts, depth + 1));
    return next.some((part, index) => part !== result[index]) ? next : result;
  }
  if (typeof result !== "object") return result;
  const fields = result.type === "text" ? ["text", "value"] : ["content", "output", "result", "value"];
  let next = result;
  for (const field of fields) {
    if (!Object.hasOwn(result, field)) continue;
    const value = stripResultContexts(result[field], contexts, depth + 1);
    if (value !== result[field]) next = { ...next, [field]: value };
  }
  return next;
}

function identifyUserTurn(message, users) {
  if (typeof message.id === "string") return users.some((user) => user.id === message.id) ? message.id : undefined;
  // Model drafts may omit IDs. Only a unique exact match to a delivered user
  // message justifies associating the following tool output with that turn.
  const text = userText(message);
  if (!text) return undefined;
  const matching = users.filter((user) => user.text === text);
  return matching.length === 1 ? matching[0].id : undefined;
}

function stripStaleToolContexts(messages, users, records, directory) {
  // Only a proven older user turn can identify a stale appended lifecycle.
  // Current-turn tool output and unknown or compacted alignment stay intact.
  let historical = undefined;
  for (let index = 0; index < messages.length; index += 1) {
    const message = messages[index];
    if (message?.role === "user") {
      const messageID = identifyUserTurn(message, users);
      historical = messageID === users.at(-1)?.id ? undefined : records.get(messageID);
      if (historical && sameDirectory(historical.directory, directory)) historical = undefined;
    } else if (message?.role === "tool" && historical) {
      const content = stripResultContexts(message.content, historical.graphContexts);
      if (content !== message.content) messages[index] = { ...message, content };
    }
  }
}

function includesWholeContext(text, context) {
  return typeof text === "string" && (`\n${text.trimEnd()}\n`).includes(`\n${context.trimEnd()}\n`);
}

function resultIncludesContext(result, context, depth = 0) {
  if (depth > 6 || result == null) return false;
  if (typeof result === "string") return includesWholeContext(result, context);
  if (Array.isArray(result)) return result.some((part) => resultIncludesContext(part, context, depth + 1));
  if (typeof result !== "object") return false;
  if (result.type === "text") {
    return includesWholeContext(result.text, context) || includesWholeContext(result.value, context);
  }
  // OpenCode may project a text result as a content part, or wrap it as a
  // typed tool output in the provider draft. Only inspect its result fields.
  return [result.content, result.output, result.result, result.value]
    .some((value) => resultIncludesContext(value, context, depth + 1));
}

function currentToolResultsContain(messages, context) {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message?.role === "user") break;
    if (message?.role === "tool" && resultIncludesContext(message.content, context)) return true;
  }
  return false;
}

async function currentSession(ctx, sessionID) {
  const result = await ctx.session.get({ sessionID });
  const session = result && typeof result === "object" && "data" in result ? result.data : result;
  if (session?.id !== sessionID) return undefined;
  const location = typeof session.location === "string" ? session.location : session.location?.directory;
  const directory = location ?? session.directory;
  if (typeof directory === "string" && path.isAbsolute(directory)) return { directory, session };
}

async function scopedContexts(record, session, event) {
  // Session metadata may arrive after publication. Recheck it and the adapter's
  // sticky policy before reusing a queued turn, including retries after opt-out.
  const key = fileNameFor(event.sessionID, record.directory).slice(0, -5);
  const file = path.join(contextDir(), "..", "state", key, "state.json");
  let state;
  try {
    const stat = await fs.lstat(file);
    if (!stat.isFile() || stat.size > MAX_FILE_BYTES) return [];
    state = JSON.parse(await fs.readFile(file, "utf8"));
    if (!state || typeof state !== "object" || Array.isArray(state)) return [];
  } catch (error) {
    // Older standalone bridge records had no groups and no required state.
    if (record.groups || error.code !== "ENOENT") return [];
  }
  const sources = [state, session, event];
  for (const metadata of [session.metadata, event.metadata]) {
    if (metadata == null) continue;
    const value = typeof metadata === "string" ? JSON.parse(metadata) : metadata;
    if (!value || typeof value !== "object" || Array.isArray(value)) return [];
    sources.push(value, value.openchamber);
  }
  const child = sources.some((s) => s?.child || s?.parentID || s?.parentSessionID || s?.parent_id || s?.parent_session_id);
  const fork = sources.some((s) => s?.forked || s?.forkSessionID || s?.fork_session_id || s?.forkedFrom || s?.forked_from);
  if (!child && !fork && !sources.some((s) => s?.no_memory)) return record.contexts;

  return record.contexts.filter((text) => {
    const group = record.groups?.get(text);
    if (child) return group === "child";
    return group === "guard" || group === "graph" || (!fork && group === "bootstrap");
  });
}

// A draft may be reused while other hooks finish or session policy changes.
// Never identify our own additions by comparing them to text written by a user.
const additions = new WeakSet();
const revisions = new WeakMap();

function removeDraftAdditions(messages) {
  for (const [index, msg] of messages.entries()) {
    if (msg?.role !== "user" || !Array.isArray(msg.content)) continue;
    if (!msg.content.some((part) => additions.has(part))) continue;
    messages[index] = { ...msg, content: msg.content.filter((part) => !additions.has(part)) };
  }
}

function appendContextText(messages, messageID, text) {
  if (!text) return false;
  // Only the final user draft can receive the last delivered user's context.
  // A queue transition may leave the two views temporarily out of sync.
  const index = messages.findLastIndex((item) => item?.role === "user");
  const message = messages[index];
  if (message?.id !== messageID || !Array.isArray(message?.content)) return false;
  if (message.content.some((part) => part?.type === "text" && part.text === text)) return false;
  const part = { type: "text", text };
  additions.add(part);
  messages[index] = { ...message, content: [...message.content, part] };
  return true;
}

async function injectModelContext(ctx, event, injectCurrent = true) {
  try {
    if (!event || typeof event.sessionID !== "string" || !event.sessionID) return;
    if (!Array.isArray(event.messages)) return;
    if (event.signal?.aborted) return;

    const revision = {};
    revisions.set(event.messages, revision);
    const superseded = () => event.signal?.aborted || revisions.get(event.messages) !== revision;
    removeDraftAdditions(event.messages);
    const sessionID = event.sessionID;
    const users = await deliveredUsers(ctx, sessionID);
    const messageID = users?.at(-1)?.id;
    if (messageID === undefined || superseded()) return;
    if (injectCurrent && event.messages.findLast((m) => m?.role === "user")?.id !== messageID) return;

    const fileName = fileNameFor(sessionID, messageID);
    const original = path.join(contextDir(), fileName);
    const record = await readRecord(original, fileName, sessionID, Date.now(), messageID);
    const current = await currentSession(ctx, sessionID);
    if (!current || superseded()) return;
    const { directory, session } = current;

    if (users.length > 1) {
      const olderIDs = [...new Set(users.slice(0, -1).reverse().map((user) => user.id).filter(Boolean))].slice(0, MAX_PRIOR_CONTEXTS);
      const older = await Promise.all(olderIDs.map(async (olderID) => {
        const name = fileNameFor(sessionID, olderID);
        const prior = await readRecord(path.join(contextDir(), name), name, sessionID, Date.now(), olderID);
        return [olderID, prior];
      }));
      if (superseded()) return;
      const records = new Map(older.filter(([, prior]) => prior));
      if (record) records.set(messageID, record);
      stripStaleToolContexts(event.messages, users, records, directory);
    }
    if (!record || !injectCurrent || !sameDirectory(record.directory, directory)) return;

    const permitted = await scopedContexts(record, session, event);
    if (superseded()) return;
    const contexts = permitted.filter((context) => !record.graphContexts.has(context)
      || !currentToolResultsContain(event.messages, context));
    appendContextText(event.messages, messageID, contexts.join("\n\n"));
  } catch {
    // Invalid or unavailable context cannot justify modifying the request.
  }
}

export default {
  id: PLUGIN_ID,
  async setup(ctx) {
    if (!ctx?.session || typeof ctx.session.hook !== "function") return;
    await ctx.session.hook("context", (event) => injectModelContext(ctx, event));
    try {
      await ctx.session.hook("compaction", (event) => injectModelContext(ctx, event, false));
    } catch {
      // Older hosts may not expose a model-request compaction hook.
    }
  },
};
