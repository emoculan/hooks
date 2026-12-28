import { approvedDirectory, memoryDisabled } from "./session-start.mjs";
import { memoryInstructions } from "./instructions.mjs";

export default {
  id: "hindsight-opencode2",
  async setup(ctx) {
    const cwd = ctx.location.directory;
    if (!approvedDirectory(cwd, ctx.options?.approvedDirs)) return;

    await ctx.session.hook("context", async (event) => {
      if (!event?.sessionID || memoryDisabled(event) || event.signal?.aborted) return;
      try {
        const result = await ctx.session.get({ sessionID: event.sessionID });
        const session = result?.data ?? result;
        if (!session || memoryDisabled(session) || event.signal?.aborted) return;
        const sessionDirectory = session.location?.directory || session.directory || cwd;
        if (sessionDirectory !== cwd || (event.directory && event.directory !== cwd)) return;
        const message = event.messages?.findLast((item) => item?.role === "user");
        if (memoryDisabled(message) || message?.content?.some?.(memoryDisabled)) return;
        if (Array.isArray(event.system)) event.system.push({ type: "text", text: memoryInstructions });
      } catch {
        // Oturum bağlamı doğrulanamazsa hatırlatma eklenmez.
      }
    });
  },
};
