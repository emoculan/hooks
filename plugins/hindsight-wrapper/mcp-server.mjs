import { createInterface } from "node:readline";
import { pathToFileURL } from "node:url";
import { callMemory } from "./memory-client.mjs";
import { recordInstructions } from "./instructions.mjs";

const tools = [
  {
    name: "hindsight_recall",
    description: "Explicitly search durable memory in the current approved project. Set legacy=true only to inspect an old upstream bank explicitly mapped to this project by HINDSIGHT_LEGACY_PROJECTS.",
    annotations: { readOnlyHint: true, openWorldHint: false },
    inputSchema: {
      type: "object",
      properties: {
        project_dir: { type: "string", description: "Absolute current project or Git worktree directory" },
        no_memory: { type: "boolean", description: "Respect this session's memory opt-out", default: false },
        query: { type: "string", minLength: 1, maxLength: 4000 },
        legacy: { type: "boolean", default: false },
      },
      required: ["project_dir", "query"],
      additionalProperties: false,
    },
  },
  {
    name: "hindsight_retain",
    description: "Retain one durable, verified project summary explicitly composed by the current parent or subagent. Omit credentials, private data, prompts, transcripts and raw tool output. Requires a verified local no-LLM Hindsight server.",
    annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false },
    inputSchema: {
      type: "object",
      properties: {
        project_dir: { type: "string", description: "Absolute current project or Git worktree directory" },
        no_memory: { type: "boolean", description: "Respect this session's memory opt-out", default: false },
        key: { type: "string", minLength: 1, maxLength: 120, description: "project-scan for a full project overview, otherwise a stable topic slug." },
        summary: { type: "string", minLength: 1, maxLength: 12000, description: recordInstructions },
      },
      required: ["project_dir", "key", "summary"],
      additionalProperties: false,
    },
  },
];

export async function handleRequest(message) {
  if (message.jsonrpc !== "2.0" || typeof message.method !== "string") {
    return { jsonrpc: "2.0", id: message.id ?? null, error: { code: -32600, message: "Invalid Request" } };
  }
  if (!Object.hasOwn(message, "id")) return undefined;

  const response = { jsonrpc: "2.0", id: message.id };
  switch (message.method) {
    case "initialize": {
      const supported = ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"];
      const requested = message.params?.protocolVersion;
      response.result = {
        protocolVersion: supported.includes(requested) ? requested : supported.at(-1),
        capabilities: { tools: { listChanged: false } },
        serverInfo: { name: "hindsight-session-memory", version: "1.0.0" },
      };
      break;
    }
    case "ping":
      response.result = {};
      break;
    case "tools/list":
      response.result = { tools };
      break;
    case "tools/call": {
      const definition = tools.find((tool) => tool.name === message.params?.name);
      if (!definition) {
        response.error = { code: -32602, message: "Unknown tool" };
        break;
      }
      try {
        const args = message.params?.arguments ?? {};
        if (typeof args !== "object" || Array.isArray(args) || args === null ||
            Object.keys(args).some((key) => !Object.hasOwn(definition.inputSchema.properties, key))) {
          throw new Error("Invalid tool arguments");
        }
        const result = await callMemory(definition.name === "hindsight_retain" ? "retain" : "recall", args);
        response.result = { content: [{ type: "text", text: JSON.stringify(result) }] };
      } catch (error) {
        response.result = { isError: true, content: [{ type: "text", text: error.message }] };
      }
      break;
    }
    default:
      response.error = { code: -32601, message: "Method not found" };
  }
  return response;
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  const lines = createInterface({ input: process.stdin, crlfDelay: Infinity });
  for await (const line of lines) {
    let response;
    try {
      response = await handleRequest(JSON.parse(line));
    } catch {
      response = { jsonrpc: "2.0", id: null, error: { code: -32700, message: "Parse error" } };
    }
    if (response) console.log(JSON.stringify(response));
  }
}
