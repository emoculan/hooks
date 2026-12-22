import { existsSync } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const home = homedir();

function expandHome(value) {
  if (typeof value !== "string" || !value) return value;
  if (value === "~") return home;
  if (value.startsWith("~/") || value.startsWith("~\\")) return path.join(home, value.slice(2));
  return value;
}

function resolveSuperpowersEntry(options) {
  const candidates = [
    options?.pluginPath && path.resolve(expandHome(options.pluginPath)),
    process.env.SUPERPOWERS_PLUGIN_PATH && path.resolve(expandHome(process.env.SUPERPOWERS_PLUGIN_PATH)),
  ].filter(Boolean);

  for (const candidate of candidates) {
    if (existsSync(candidate)) return candidate;
  }
  return null;
}

export default {
  id: "superpowers-loader",
  async setup(ctx) {
    const entry = resolveSuperpowersEntry(ctx.options);
    if (!entry) {
      console.warn(
        "[superpowers-loader] Superpowers eklenti yolu bulunamadı. `options.pluginPath` veya `SUPERPOWERS_PLUGIN_PATH` ayarlayın.",
      );
      return;
    }
    const mod = await import(pathToFileURL(entry).href);
    const upstream = mod.default;
    if (typeof upstream?.setup === "function") {
      return upstream.setup(ctx);
    }
  },
};
