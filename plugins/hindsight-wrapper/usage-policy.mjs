import { createHash, randomUUID } from "node:crypto";
import { lstat, mkdir, readFile, rename, unlink, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import { memoryDisabled, projectScope } from "./session-start.mjs";

const key = (sessionID, value) => createHash("sha256").update(`${sessionID}\0${value}`).digest("hex");
const contextFolder = () => process.env.OPENCHAMBER_MODEL_CONTEXT_DIR ||
  join(homedir(), ".config/openchamber/hooks-adapter/model-context");
const requestKey = turn => key(turn.sessionID, `${turn.directory}\0${turn.messageID}`);
const denied = value => value?.no_memory || value?.child || value?.parentID || value?.parentSessionID ||
  value?.parent_id || value?.parent_session_id || value?.fork || value?.forked || value?.forkSessionID ||
  value?.fork_session_id || value?.forkedFrom || value?.forked_from;

export function excluded(value) {
  if (memoryDisabled(value) || denied(value) || denied(value?.openchamber) || value?.signal?.aborted) return true;
  let meta = value?.metadata;
  if (typeof meta === "string") {
    try { meta = JSON.parse(meta); } catch { return true; }
  }
  return !!(meta != null && (typeof meta !== "object" || Array.isArray(meta) ||
    denied(meta) || denied(meta.openchamber)));
}

async function adapterFile(path) {
  const info = await lstat(path);
  if (!info.isFile() || info.size > 256 * 1024 || info.uid !== process.getuid() || (info.mode & 0o022)) return null;
  const value = JSON.parse(await readFile(path, "utf8"));
  return value && typeof value === "object" && !Array.isArray(value) ? value : null;
}

const adapterState = (folder, { sessionID, directory }) =>
  adapterFile(join(folder, "../state", key(sessionID, directory), "state.json"));

async function matchesSession(ctx, { sessionID, directory, agent }, signal) {
  const response = await ctx.session.get({ sessionID }, { signal });
  const session = response?.data ?? response;
  const location = session?.location?.directory ?? session?.location ?? session?.directory;
  return session?.id === sessionID && location === directory && !excluded(session) &&
    (!agent || !session.agent || session.agent === agent);
}

// The first prompt can precede adapter setup. A missing file allows a local
// status check only; existing exclusions take effect even before dispatch.
export async function canWaitForStartup(ctx, turn, signal) {
  if (!await matchesSession(ctx, turn, signal) || signal.aborted) return false;
  try {
    const state = await adapterState(contextFolder(), turn);
    return !!state && !excluded(state);
  } catch (error) {
    return error.code === "ENOENT";
  }
}

// A fresh, labelled adapter delivery proves this particular prompt passed the
// existing opt-in and session-age gates. Never infer consent from prompt text.
export async function authorized(ctx, turn) {
  const { sessionID, messageID, directory, bank } = turn;
  const folder = contextFolder();
  try {
    if (!await matchesSession(ctx, turn)) return false;
    if (!turn.active) {
      const grant = await adapterFile(join(folder, key(sessionID, messageID) + ".json"));
      if (grant?.sessionID !== sessionID || grant.messageID !== messageID || grant.directory !== directory ||
          !Number.isSafeInteger(grant.createdAt) || Date.now() - grant.createdAt > 1_800_000 ||
          grant.createdAt > Date.now() + 60_000 || !Array.isArray(grant.contextGroups) ||
          !Array.isArray(grant.contexts) || grant.contextGroups.length !== grant.contexts.length ||
          !grant.contextGroups.some((group, i) => group === "hindsight" &&
            typeof grant.contexts[i] === "string" && grant.contexts[i].trim())) return false;
    }
    // The adapter can revoke access after publication. Its short-lived prompt
    // file may have expired during a long task; sticky session state must remain.
    const state = await adapterState(folder, turn);
    if (!state || excluded(state) || projectScope(directory)?.bank !== bank) return false;
    // Older adapters have no result channel. Their local checks still work.
    turn.canPublish = state.hindsightRequest === requestKey(turn);
    return true;
  } catch {
    return false;
  }
}

async function writePrivate(file, output) {
  const temporary = `${file}.${randomUUID()}`;
  try {
    await writeFile(temporary, JSON.stringify(output) + "\n", { flag: "wx", mode: 0o600 });
    await rename(temporary, file);
  } finally {
    await unlink(temporary).catch(() => {});
  }
}

// This short-lived handoff is separate from the durable receipt. The adapter
// cleans the directory with its other prompt files and rechecks eligibility.
export async function publishNotice(turn, checking = false) {
  if (!turn.canPublish) return;
  const request = requestKey(turn);
  const output = { version: 1, request, createdAt: Date.now(), code: checking ? "checking" : "usage" };
  if (!checking) {
    output.recall = turn.recall;
    output.docs = turn.docs;
    output.memory = turn.memory;
    if (turn.memory === "retained" && turn.save?.visible && turn.save.topic) output.topic = turn.save.topic;
  }
  try {
    await writePrivate(join(contextFolder(), `result-${request}.json`), output);
  } catch {
    console.warn("Hindsight: kapanış bildirimi hazırlanamadı.");
  }
}

// Keep only enumerated outcomes in the long-lived local report.
export async function report(turn, status) {
  const root = join(process.env.XDG_STATE_HOME || join(homedir(), ".local/state"), "hindsight/usage-checks");
  const file = join(root, key(turn.sessionID, turn.directory) + ".json");
  const output = { at: new Date().toISOString(), status, retry: turn.retry,
    recall: turn.recall, docs: turn.docs, memory: turn.memory };
  try {
    await mkdir(root, { recursive: true, mode: 0o700 });
    await writePrivate(file, output);
  } catch {
    console.warn("Hindsight: denetim sonucu yerel dosyaya yazılamadı.");
  }
}
