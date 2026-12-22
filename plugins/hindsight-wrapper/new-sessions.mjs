import { existsSync, readFileSync } from "node:fs";

function parseTimestamp(raw) {
  const value = Number(String(raw ?? "").trim());
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}

export function resolveSince(explicitSince) {
  const direct = parseTimestamp(explicitSince);
  if (direct) return direct;
  const fromEnv = parseTimestamp(process.env.HINDSIGHT_SINCE_MS);
  if (fromEnv) return fromEnv;
  const fileUrl = new URL("./new-sessions-since.txt", import.meta.url);
  if (existsSync(fileUrl)) {
    const fromFile = parseTimestamp(readFileSync(fileUrl, "utf8"));
    if (fromFile) return fromFile;
  }
  throw new Error(
    "Hindsight başlangıç zaman damgası eksik. `options.since`, `HINDSIGHT_SINCE_MS` veya `new-sessions-since.txt` tanımlayın.",
  );
}

export function newTimestamp(value, since) {
  return Number.isSafeInteger(value) && value >= since;
}

export function newOpenCodeSession(session, since) {
  return newTimestamp(session?.time?.created, since) && !session.fork && !session.parentID;
}

export function newCodexSession(id, since) {
  const match = /^([0-9a-f]{8})-([0-9a-f]{4})-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.exec(id ?? "");
  return !!match && newTimestamp(parseInt(match[1] + match[2], 16), since);
}
