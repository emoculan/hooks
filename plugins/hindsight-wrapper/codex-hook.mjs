import { spawnSync } from "node:child_process";
import { createReadStream, readFileSync } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";
import { createInterface } from "node:readline";
import { newCodexSession, newTimestamp, resolveSince } from "./new-sessions.mjs";
import { ensureService } from "./session-start.mjs";

const entries = {
  SessionStart: "codex-sessionstart-hook.js",
  UserPromptSubmit: "codex-hook.js",
  Stop: "codex-stop-hook.js",
};

const since = resolveSince();
const input = readFileSync(0, "utf8");
const event = JSON.parse(input);

if (event.hook_event_name === "SessionStart") {
  await ensureService(event.cwd);
}
if (!Object.hasOwn(entries, event.hook_event_name) || !newCodexSession(event.session_id, since)) {
  process.exit(0);
}

if (event.hook_event_name === "Stop") {
  if (!event.transcript_path) process.exit(0);
  // Yalnızca üst bilgi satırını kontrol et; fork edilmiş eski oturum turlarını gönderme.
  const stream = createReadStream(event.transcript_path, { encoding: "utf8" });
  const lines = createInterface({ input: stream, crlfDelay: Infinity });
  let eligible = false;
  try {
    for await (const line of lines) {
      const header = JSON.parse(line);
      const meta = header.payload;
      eligible =
        header.type === "session_meta" &&
        meta?.id === event.session_id &&
        newTimestamp(Date.parse(meta.timestamp ?? header.timestamp), since) &&
        !meta.forked_from_id;
      break;
    }
  } finally {
    lines.close();
    stream.destroy();
  }
  if (!eligible) process.exit(0);
}

const distDir = process.env.HINDSIGHT_CODING_AGENTS_DIST || path.join(homedir(), ".hindsight", "coding-agents", "dist");
const entry = path.join(distDir, entries[event.hook_event_name]);
const result = spawnSync(process.execPath, [entry], {
  input,
  stdio: ["pipe", "inherit", "inherit"],
  windowsHide: true,
});
process.exit(result.status ?? 1);
