import { createHash } from "node:crypto";
import { projectScope, authorizedLegacyBank, memoryDisabled, sessionMemoryUrl, ensureService, POLICY_HEADER, POLICY_VERSION } from "./session-start.mjs";

function requiredText(value, limit, field) {
  if (typeof value !== "string" || !value.trim() || value.length > limit) {
    throw new Error(`${field} must contain 1–${limit} characters`);
  }
  return value.trim();
}

export async function callMemory(operation, args, options = {}) {
  if (memoryDisabled(args)) throw new Error("Hindsight memory is disabled for this request");
  const scope = projectScope(args.project_dir, options.approvedDirs);
  if (!scope) throw new Error("The project directory is not an approved project");
  let bank = scope.bank;
  let body;

  if (operation === "retain") {
    const key = requiredText(args.key, 120, "key");
    const summary = requiredText(args.summary, 12000, "summary");
    const documentId = createHash("sha256").update(JSON.stringify([bank, key, summary])).digest("hex");
    body = {
      project_dir: scope.project,
      items: [{
        content: summary,
        context: key,
        document_id: `session-agent-${documentId}`,
        metadata: { source: "session-agent" },
        tags: ["session-agent"],
      }],
      async: false,
    };
  } else if (operation === "recall") {
    const query = requiredText(args.query, 4000, "query");
    if (args.legacy !== undefined && typeof args.legacy !== "boolean") throw new Error("legacy must be a boolean");
    if (args.legacy) bank = authorizedLegacyBank(scope, options);
    body = { project_dir: scope.project, query, types: ["world", "experience", "observation"], budget: "mid", max_tokens: 2048 };
  } else {
    throw new Error("Unknown Hindsight operation");
  }

  const base = sessionMemoryUrl(options.healthUrl);
  if (!await ensureService(args.project_dir, options)) {
    throw new Error("Hindsight local no-LLM mode is unavailable or unverified");
  }
  const response = await fetch(new URL(`banks/${encodeURIComponent(bank)}/${operation}`, base), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    redirect: "error",
    signal: AbortSignal.timeout(30000),
  });
  if (response.headers.get(POLICY_HEADER) !== POLICY_VERSION) {
    throw new Error("Hindsight no-LLM endpoint could not be verified");
  }
  if (operation === "recall" && !args.legacy && response.status === 404) {
    const error = await response.json().catch(() => null);
    if (error?.detail === `Bank '${bank}' not found`) {
      return { bank, legacy: false, results: [] };
    }
  }
  if (operation === "retain" && response.status === 422 &&
      response.headers.get("x-hindsight-record-error") === "format") {
    const error = await response.json();
    throw new Error(`Hindsight kayıt biçimi: ${error.detail}`);
  }
  if (!response.ok) throw new Error(`Hindsight ${operation} failed (HTTP ${response.status})`);
  const result = await response.json();
  if (operation === "retain") {
    if (result.success !== true || result.items_count !== 1 || result.async !== false || result.bank_id !== bank) {
      throw new Error("Hindsight did not confirm the synchronous retain");
    }
    const document_id = response.headers.get("x-hindsight-document-id") || body.items[0].document_id;
    return { bank, document_id, retained: true };
  }
  if (!Array.isArray(result.results)) throw new Error("Hindsight returned an invalid recall response");
  return { bank, legacy: args.legacy === true, results: result.results };
}
