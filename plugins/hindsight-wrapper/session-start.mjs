import { execFileSync } from "node:child_process";
import { readFileSync, realpathSync, statSync } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";
import { createHash } from "node:crypto";

const home = homedir();
export const POLICY_HEADER = "x-hindsight-session-memory";
export const POLICY_VERSION = "no-llm-v1";

function expandHome(value) {
  if (value === "~") return home;
  if (value.startsWith("~/") || value.startsWith("~\\")) return path.join(home, value.slice(2));
  return value;
}

function existingDirectory(value) {
  try {
    const real = realpathSync(path.resolve(expandHome(value)));
    return statSync(real).isDirectory() ? real : null;
  } catch {
    return null;
  }
}

export function resolveApprovedDirs(explicitDirs) {
  if (Array.isArray(explicitDirs)) return explicitDirs.map(existingDirectory).filter(Boolean);
  if (process.env.HINDSIGHT_APPROVED_DIRS) {
    return process.env.HINDSIGHT_APPROVED_DIRS.split(path.delimiter).filter(Boolean).map(existingDirectory).filter(Boolean);
  }
  // Preserve the installed upstream opt-in roots during migration. A malformed
  // config has no implicitly approved directories.
  try {
    const config = JSON.parse(readFileSync(path.join(home, ".hindsight", "coding-agent.json"), "utf8"));
    return config.optInOnly && Array.isArray(config.optInPaths)
      ? config.optInPaths.filter((p) => typeof p === "string").map(existingDirectory).filter(Boolean)
      : [];
  } catch (error) {
    if (error.code !== "ENOENT") return [];
    return [existingDirectory(path.join(home, "projects"))].filter(Boolean);
  }
}

function underAny(target, roots) {
  return roots.some((base) => {
    const rel = path.relative(base, target);
    return !path.isAbsolute(rel) && rel !== ".." && !rel.startsWith(".." + path.sep);
  });
}

function gitRoot(directory) {
  try {
    const common = execFileSync("git", ["-C", directory, "rev-parse", "--path-format=absolute", "--git-common-dir"], {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
      timeout: 1200,
    }).trim();
    const canonical = realpathSync(common);
    return path.basename(canonical) === ".git" ? path.dirname(canonical) : canonical;
  } catch (error) {
    if (error.status === 128) return null;
    throw error;
  }
}

export function projectScope(cwd, approvedDirs) {
  if (typeof cwd !== "string" || !path.isAbsolute(cwd)) return null;
  const directory = existingDirectory(cwd);
  if (!directory) return null;
  const roots = resolveApprovedDirs(approvedDirs);
  let project;
  try {
    project = gitRoot(directory) || directory;
  } catch {
    return null;
  }
  // A symlink or nested Git repository cannot move this scope outside the opt-in roots.
  if (!underAny(project, roots)) return null;
  const name = path.basename(project);
  const digest = createHash("sha256").update(project).digest("hex");
  return {
    project,
    bank: `session-agent::${digest}`,
    legacyBank: `coding-agent::${name}`,
  };
}

export function authorizedLegacyBank(scope, options = {}) {
  const configured = Array.isArray(options.legacyDirs)
    ? options.legacyDirs
    : (process.env.HINDSIGHT_LEGACY_PROJECTS || "").split(path.delimiter).filter(Boolean);
  const candidates = configured
    .filter((value) => typeof value === "string")
    .map((value) => projectScope(path.resolve(expandHome(value)), options.approvedDirs))
    .filter((candidate) => candidate?.legacyBank === scope.legacyBank);
  const projects = new Set(candidates.map((candidate) => candidate.project));
  if (projects.size !== 1 || !projects.has(scope.project)) {
    throw new Error("Legacy Hindsight bank ownership is unverified for this project");
  }
  return scope.legacyBank;
}

export function memoryDisabled(value) {
  const disabled = (metadata) => metadata?.no_memory === true || metadata?.openchamber?.no_memory === true;
  return ["1", "true"].includes((process.env.HINDSIGHT_NO_MEMORY || "").toLowerCase()) ||
    disabled(value) || disabled(value?.metadata);
}

export function approvedDirectory(cwd, approvedDirs) {
  return projectScope(cwd, approvedDirs) !== null;
}

export function sessionMemoryUrl(raw = process.env.HINDSIGHT_HEALTH_URL || "http://127.0.0.1:8888/health") {
  const url = new URL(raw);
  if (url.protocol !== "http:" || url.hostname !== "127.0.0.1" ||
      url.username || url.password || url.search || url.hash ||
      !["/", "/health", "/session-memory/v1/status"].includes(url.pathname)) {
    throw new Error("Hindsight requires the local session-memory endpoint at 127.0.0.1");
  }
  return new URL("/session-memory/v1/", url);
}

export async function ensureService(cwd, options = {}) {
  if (!approvedDirectory(cwd, options.approvedDirs)) return false;
  try {
    const base = sessionMemoryUrl(options.healthUrl);
    const response = await fetch(new URL("status", base), {
      redirect: "error",
      signal: AbortSignal.timeout(1500),
    });
    if (!response.ok || response.headers.get(POLICY_HEADER) !== POLICY_VERSION) return false;
    const health = await response.json();
    return health.status === "healthy" && health.database === "connected";
  } catch {
    return false;
  }
}
