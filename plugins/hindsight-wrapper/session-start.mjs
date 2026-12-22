import { execFileSync, spawn } from "node:child_process";
import { closeSync, existsSync, mkdirSync, openSync } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { setTimeout as delay } from "node:timers/promises";

const root = path.dirname(fileURLToPath(import.meta.url));
const home = homedir();

function expandHome(value) {
  if (typeof value !== "string" || !value) return value;
  if (value === "~") return home;
  if (value.startsWith("~/") || value.startsWith("~\\")) return path.join(home, value.slice(2));
  return value;
}

export function resolveApprovedDirs(explicitDirs) {
  const raw = Array.isArray(explicitDirs) && explicitDirs.length
    ? explicitDirs
    : (process.env.HINDSIGHT_APPROVED_DIRS
      ? process.env.HINDSIGHT_APPROVED_DIRS.split(path.delimiter).filter(Boolean)
      : [path.join(home, "projects")]);
  return raw.map((item) => path.resolve(expandHome(item)));
}

function underAny(target, roots) {
  const resolved = path.resolve(target);
  return roots.some((base) => {
    const rel = path.relative(base, resolved);
    return !path.isAbsolute(rel) && rel !== ".." && !rel.startsWith(".." + path.sep);
  });
}

export function approvedDirectory(cwd, approvedDirs) {
  if (!cwd || !path.isAbsolute(cwd)) return false;
  const roots = resolveApprovedDirs(approvedDirs);
  if (underAny(cwd, roots)) return true;
  try {
    const common = execFileSync("git", ["-C", cwd, "rev-parse", "--path-format=absolute", "--git-common-dir"], {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
      timeout: 1200,
    }).trim();
    return path.isAbsolute(common) && underAny(common, roots);
  } catch {
    return false;
  }
}

async function healthy(healthUrl) {
  try {
    const r = await fetch(healthUrl, { signal: AbortSignal.timeout(1000) });
    if (!r.ok) return false;
    const health = await r.json();
    return health.status === "healthy" && health.database === "connected";
  } catch {
    return false;
  }
}

let starting;

async function startIfNeeded({ healthUrl, startScript }) {
  if (await healthy(healthUrl)) return true;
  if (!startScript || !existsSync(startScript)) return false;

  const logDir = path.join(home, ".local", "state", "hindsight");
  mkdirSync(logDir, { recursive: true, mode: 0o700 });
  const log = openSync(path.join(logDir, "session-start.log"), "a", 0o600);
  try {
    const child = spawn("/usr/bin/env", ["bash", startScript], {
      cwd: path.dirname(startScript),
      detached: true,
      stdio: ["ignore", log, log],
    });
    await new Promise((resolve, reject) => {
      child.once("spawn", resolve);
      child.once("error", reject);
    });
    child.unref();
  } finally {
    closeSync(log);
  }

  // Soğuk başlangıç bir kancanın zaman aşımını geçebilir; ayrılan süreç arka planda açılmaya devam eder.
  const deadline = Date.now() + 15000;
  do {
    await delay(400);
    if (await healthy(healthUrl)) return true;
  } while (Date.now() < deadline);
  return false;
}

export async function ensureService(cwd, options = {}) {
  if (!approvedDirectory(cwd, options.approvedDirs)) return false;
  const healthUrl = options.healthUrl || process.env.HINDSIGHT_HEALTH_URL || "http://127.0.0.1:8888/health";
  const startScript = options.startScript
    ? path.resolve(expandHome(options.startScript))
    : (process.env.HINDSIGHT_START_SCRIPT || path.join(root, "start-hindsight.sh"));
  starting ??= startIfNeeded({ healthUrl, startScript }).finally(() => { starting = undefined; });
  return starting;
}
