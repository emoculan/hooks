import { existsSync } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { newOpenCodeSession, newTimestamp, resolveSince } from "./new-sessions.mjs";
import { approvedDirectory, ensureService } from "./session-start.mjs";

const home = homedir();

function expandHome(value) {
  if (typeof value !== "string" || !value) return value;
  if (value === "~") return home;
  if (value.startsWith("~/") || value.startsWith("~\\")) return path.join(home, value.slice(2));
  return value;
}

async function loadUpstream(options) {
  const candidates = [
    options?.upstreamEntry && path.resolve(expandHome(options.upstreamEntry)),
    process.env.HINDSIGHT_UPSTREAM_ENTRY && path.resolve(expandHome(process.env.HINDSIGHT_UPSTREAM_ENTRY)),
    path.join(home, ".local", "share", "hindsight", "integration", "node_modules", "@vectorize-io", "hindsight-coding-agents", "index.js"),
    path.join(home, ".hindsight", "coding-agents", "index.js"),
  ].filter(Boolean);

  for (const candidate of candidates) {
    if (existsSync(candidate)) {
      const mod = await import(pathToFileURL(candidate).href);
      return mod.default;
    }
  }
  const pkg = await import("@vectorize-io/hindsight-coding-agents");
  return pkg.default;
}

export default {
  id: "hindsight-opencode2",
  async setup(ctx) {
    const options = ctx.options ?? {};
    const cwd = ctx.location.directory;
    if (!approvedDirectory(cwd, options.approvedDirs)) return;

    const since = resolveSince(options.since);
    const upstream = await loadUpstream(options);
    const checked = new Set();

    async function onStart(id) {
      if (checked.has(id)) return;
      if (await ensureService(cwd, options)) {
        checked.add(id);
        if (checked.size > 256) checked.delete(checked.values().next().value);
      }
    }

    await ctx.session.hook("context", (event) => onStart(event.sessionID));
    const session = { ...ctx.session };
    session.hook = (name, handler, ...rest) => ctx.session.hook(
      name,
      async (event) => {
        if (name === "prompt") {
          await onStart(event.sessionID);
          if (!newOpenCodeSession(await ctx.session.get({ sessionID: event.sessionID }), since)) return;
        }
        return handler(event);
      },
      ...rest,
    );
    session.context = async (input) => {
      if (!newOpenCodeSession(await ctx.session.get(input), since)) return [];
      return (await ctx.session.context(input)).filter((message) => newTimestamp(message.time?.created, since));
    };
    return upstream.setup({ ...ctx, session });
  },
};
