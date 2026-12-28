// Launch the installed, version-matched Hindsight Control Plane, outside the
// npm cache. The API credential stays in this process and never enters a URL.
import { constants, openSync, fstatSync, readFileSync, closeSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

export function readKey(file) {
  const fd = openSync(file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const s = fstatSync(fd);
    if (!s.isFile() || s.uid !== process.getuid() || (s.mode & 0o077) || s.size > 65) {
      throw new Error("Control Plane key must be private");
    }
    const value = readFileSync(fd, "utf8").trim();
    if (!/^[0-9a-f]{64}$/.test(value)) throw new Error("Invalid Control Plane key");
    return value;
  } finally {
    closeSync(fd);
  }
}

async function start() {
  const endpoint = "http://127.0.0.1:8888";
  const status = await fetch(endpoint + "/session-memory/v1/status", {
    redirect: "error", signal: AbortSignal.timeout(5000),
  });
  const health = await status.json();
  if (!status.ok || status.headers.get("x-hindsight-session-memory") !== "no-llm-v1" ||
      health.status !== "healthy" || health.database !== "connected") {
    throw new Error("Verified local Hindsight service required");
  }
  Object.assign(process.env, {
    // The Next.js locale router expects localhost. The unit pins IPv4.
    HOSTNAME: "localhost", PORT: "9999", NODE_ENV: "production", NEXT_TELEMETRY_DISABLED: "1",
    HINDSIGHT_CP_WRAPPED_ENABLED: "false",
    HINDSIGHT_CP_DATAPLANE_API_URL: endpoint,
    HINDSIGHT_CP_DATAPLANE_API_KEY: readKey(join(homedir(), ".config/hindsight/control-plane.key")),
  });
  await import("./control-plane/server.js");
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await start();
