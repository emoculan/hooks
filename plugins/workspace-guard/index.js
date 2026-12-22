import { execFile } from "node:child_process";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const home = homedir();

function expandHome(value) {
  if (typeof value !== "string" || !value) return value;
  if (value === "~") return home;
  if (value.startsWith("~/") || value.startsWith("~\\")) return path.join(home, value.slice(2));
  return value;
}

function readJsonOptional(filePath) {
  try {
    if (!filePath || !existsSync(filePath)) return {};
    return JSON.parse(readFileSync(filePath, "utf8"));
  } catch {
    return {};
  }
}

function resolveGuardScript(options) {
  if (options?.guardScript) return path.resolve(expandHome(options.guardScript));
  const bundled = path.resolve(__dirname, "../../hooks/repo-guard/repo-guard.js");
  if (existsSync(bundled)) return bundled;
  return path.join(home, ".codex", "hooks", "repo-guard.js");
}

function resolveCodebaseMemory(options) {
  if (options?.codebaseMemoryBin) {
    return { command: [expandHome(options.codebaseMemoryBin)], environment: options.codebaseMemoryEnv || {} };
  }
  const configPath = path.join(home, ".config", "opencode", "opencode.json");
  const opencodeConfig = readJsonOptional(configPath);
  return opencodeConfig.mcp?.servers?.["codebase-memory-mcp"] || null;
}

function within(root, directory) {
  if (!root || !directory) return false;
  const resolvedRoot = path.resolve(expandHome(root));
  const relative = path.relative(resolvedRoot, path.resolve(directory));
  return relative === "" || (!relative.startsWith(".." + path.sep) && relative !== ".." && !path.isAbsolute(relative));
}

function runHook(program, args, payload, environment = {}) {
  return new Promise((resolve, reject) => {
    const child = execFile(program, args, {
      cwd: payload.cwd,
      encoding: "utf8",
      windowsHide: true,
      timeout: 15000,
      maxBuffer: 256 * 1024,
      env: { ...process.env, ...environment },
    }, (error, stdout) => {
      try {
        const response = stdout.trim() ? JSON.parse(stdout) : {};
        const decision = response.hookSpecificOutput;
        if (decision?.permissionDecision === "deny" || decision?.permissionDecision === "ask") {
          reject(new Error(decision.permissionDecisionReason || "Repo guard onay gerektiriyor."));
        } else if (error) {
          reject(new Error(`Hook başarısız: ${path.basename(program)} (${error.code ?? "timeout"})`));
        } else {
          resolve(decision?.additionalContext || response.systemMessage || "");
        }
      } catch (parseError) {
        reject(parseError);
      }
    });
    child.stdin.on("error", (error) => {
      if (error.code !== "EPIPE") reject(error);
    });
    child.stdin.end(JSON.stringify(payload));
  });
}

function guardInput(tool, input) {
  if (tool === "shell" || tool === "bash") return ["Bash", { command: input.command }];
  if (["read", "edit", "write"].includes(tool)) {
    const name = { read: "Read", edit: "Edit", write: "Write" }[tool];
    return [name, { ...input, file_path: input.path ?? input.filePath, new_string: input.newString ?? input.new_string }];
  }
  if (tool === "patch" || tool === "apply_patch") {
    const command = typeof input === "string"
      ? input
      : input.patchText ?? input.patch ?? input.input ?? input.text ?? input.command;
    if (typeof command !== "string") throw new Error("Repo guard bu yama içeriğini inceleyemedi.");
    return ["apply_patch", { command }];
  }
  if (/^(?:mcp__)?(?:fs|filesystem)[_-]/.test(tool)) return ["mcp__" + tool, input];
}

function patchWrites(text) {
  const files = [];
  let current;
  for (const line of text.split(/\r?\n/)) {
    const match = /^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$/.exec(line);
    if (match) {
      current = { file_path: match[1], content: "" };
      files.push(current);
    } else if (current && line.startsWith("+")) {
      current.content += line.slice(1) + "\n";
    }
  }
  return files;
}

export default {
  id: "workspace-guard",
  async setup(ctx) {
    const options = ctx.options ?? {};
    const cwd = ctx.location.directory;
    const nodeBinary = options.nodeBinary || process.execPath;
    const guard = resolveGuardScript(options);
    const graph = resolveCodebaseMemory(options);
    const projectsPath = options.projectsFile
      ? path.resolve(expandHome(options.projectsFile))
      : path.join(__dirname, "projects.json");
    const projects = readJsonOptional(projectsPath);

    const projectKey = Object.keys(projects).find(
      (root) => within(root, cwd) || within(root, ctx.location.project?.canonical),
    );
    const projectRoot = projectKey ? path.resolve(expandHome(projectKey)) : (ctx.location.project?.canonical || cwd);

    if (projectKey) {
      const { servers = {}, agents = {}, extraSkillsDir } = projects[projectKey];
      if (Object.keys(servers).length && ctx.mcp?.transform) {
        await ctx.mcp.transform((editor) => {
          for (const [id, server] of Object.entries(servers)) {
            if (!editor.get(id)) editor.set(id, server);
          }
        });
      }
      if (Object.keys(agents).length && ctx.agent?.transform) {
        await ctx.agent.transform((editor) => {
          for (const [id, definition] of Object.entries(agents)) {
            if (!editor.get(id)) editor.update(id, (agent) => Object.assign(agent, definition));
          }
        });
      }
      const skillRoot = extraSkillsDir ? path.resolve(projectRoot, extraSkillsDir) : null;
      if (skillRoot && existsSync(skillRoot) && ctx.skill?.transform) {
        const imports = [];
        for (const entry of readdirSync(skillRoot, { withFileTypes: true })) {
          if (!entry.isDirectory()) continue;
          const file = path.join(skillRoot, entry.name, "SKILL.md");
          if (!existsSync(file)) continue;
          const source = readFileSync(file, "utf8").replace(/^\uFEFF/, "");
          const match = /^---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]*)$/.exec(source);
          if (!match) continue;
          imports.push({
            id: entry.name,
            name: entry.name,
            path: file,
            content: match[2],
            description: /^description:\s*(.+)$/m.exec(match[1])?.[1]?.trim(),
            autoinvoke: !/^disable-model-invocation:\s*true\s*$/m.test(match[1]),
          });
        }
        await ctx.skill.transform((editor) => {
          for (const skill of imports) if (!editor.get(skill.id)) editor.add(skill);
        });
      }
    }

    const localGuardRel = options.localGuardRelPath || ".codex/hooks/repo-guard.js";
    const candidateLocalGuard = projectRoot ? path.join(projectRoot, localGuardRel) : null;
    const localGuard = candidateLocalGuard && existsSync(candidateLocalGuard) && path.resolve(candidateLocalGuard) !== path.resolve(guard)
      ? candidateLocalGuard
      : undefined;

    await ctx.tool.hook("execute.before", async (event) => {
      const mapped = guardInput(event.tool, event.input ?? {});
      if (!mapped) return;
      const [tool_name, tool_input] = mapped;
      const directory = tool_name === "Bash" && event.input?.workdir ? path.resolve(cwd, event.input.workdir) : cwd;
      const payload = { hook_event_name: "PreToolUse", session_id: event.sessionID, cwd: directory, tool_name, tool_input };
      if (existsSync(guard)) {
        await runHook(nodeBinary, [guard], payload);
      }
      if (localGuard) {
        if (tool_name === "apply_patch") {
          for (const file of patchWrites(tool_input.command)) {
            await runHook(nodeBinary, [localGuard], { ...payload, tool_name: "Write", tool_input: file });
          }
        } else {
          await runHook(nodeBinary, [localGuard], payload);
        }
      }
    });

    const startup = new Map();
    await ctx.session.hook("context", async (event) => {
      if (!startup.has(event.sessionID)) {
        const pending = (async () => {
          const session = await ctx.session.get({ sessionID: event.sessionID });
          const name = session.parentID ? "SubagentStart" : "SessionStart";
          const payload = { hook_event_name: name, source: "startup", cwd, session_id: event.sessionID };
          const sources = [];
          if (graph?.command?.[0] && existsSync(graph.command[0])) {
            sources.push(runHook(graph.command[0], ["hook-augment", "--event", name], payload, graph.environment));
          }
          if (!session.parentID && existsSync(guard)) {
            sources.push(runHook(nodeBinary, [guard, "session"], payload));
          }
          const values = await Promise.allSettled(sources);
          return values.filter((x) => x.status === "fulfilled" && x.value).map((x) => x.value).join("\n");
        })();
        startup.set(event.sessionID, pending);
        if (startup.size > 128) startup.delete(startup.keys().next().value);
      }
      const text = await startup.get(event.sessionID);
      if (text) event.system.push({ type: "text", text });
    });
  },
};
