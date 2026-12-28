import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { memoryContext } from "./events.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const home = homedir();

function expandHome(value) {
  if (typeof value !== "string" || !value) return value;
  if (value === "~") return home;
  if (value.startsWith("~/") || value.startsWith("~\\")) return path.join(home, value.slice(2));
  return value;
}

function resolveHookScript(options) {
  if (options?.hookScript) return path.resolve(expandHome(options.hookScript));
  const bundled = path.resolve(__dirname, "../../hooks/agent-memory/bin/agent_memory_hook.py");
  if (existsSync(bundled)) return bundled;
  return path.join(home, ".codex", "codex-agent-memory", "bin", "agent_memory_hook.py");
}

function createInvoker({ python, script, codexHome }) {
  return function invoke(payload) {
    return new Promise((resolve, reject) => {
      const child = execFile(
        python,
        ["-I", "-S", script],
        {
          cwd: payload.cwd,
          env: { ...process.env, CODEX_HOME: codexHome },
          windowsHide: true,
          timeout: 10000,
          maxBuffer: 128 * 1024,
        },
        (error, stdout) => {
          if (error) {
            reject(new Error(`Bellek kancası başarısız (${error.code ?? "timeout"})`));
            return;
          }
          try {
            const output = stdout.trim() ? JSON.parse(stdout) : {};
            const context = output.hookSpecificOutput;
            resolve(context?.hookEventName === payload.hook_event_name ? context.additionalContext : "");
          } catch {
            reject(new Error("Bellek kancası çıktısı geçersiz."));
          }
        },
      );
      child.stdin.on("error", reject);
      child.stdin.end(JSON.stringify(payload));
    });
  };
}

export default {
  id: "agent-memory-learning-bridge",
  async setup(ctx) {
    const options = ctx.options ?? {};
    const since = options.since;
    if (!Number.isSafeInteger(since) || since <= 0) {
      throw new Error("Geçerli bir başlangıç zaman damgası (`options.since`) gerekli.");
    }
    const script = resolveHookScript(options);
    if (!existsSync(script)) {
      console.warn(`[learning-bridge] Hook scripti bulunamadı: ${script}`);
      return;
    }
    const python = options.pythonBinary || (process.platform === "win32" ? "python" : "python3");
    const codexHome = options.codexHome
      ? path.resolve(expandHome(options.codexHome))
      : (process.env.CODEX_HOME || path.join(home, ".codex"));
    const openchamberOnly = options.openchamberOnly !== false;

    const invoke = createInvoker({ python, script, codexHome });
    const inject = memoryContext({
      since,
      directory: ctx.location.directory,
      openchamberOnly,
      getSession: async (sessionID) => {
        const result = await ctx.session.get({ sessionID });
        return result?.data ?? result;
      },
      invoke,
    });
    await ctx.session.hook("context", async (event) => {
      try {
        await inject(event);
      } catch {
        console.warn("[learning-bridge] Bellek bağlamı alınamadı.");
      }
    });
  },
};
