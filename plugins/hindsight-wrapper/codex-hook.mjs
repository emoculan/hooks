import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { approvedDirectory, memoryDisabled } from "./session-start.mjs";
import { memoryReminder, startupInstructions } from "./instructions.mjs";

// Kanca yalnızca bağlam hatırlatır. Belleğe erişim, açık araç çağrısıyla yapılır.
export function contextForEvent(event, approvedDirs) {
  if (!memoryDisabled(event) && ["SessionStart", "UserPromptSubmit"].includes(event.hook_event_name) &&
      approvedDirectory(event.cwd, approvedDirs)) {
    return {
      hookSpecificOutput: {
        hookEventName: event.hook_event_name,
        additionalContext: event.hook_event_name === "SessionStart" ? startupInstructions : memoryReminder,
      },
    };
  }
}

export function contextForInput(input) {
  let event;
  try {
    event = JSON.parse(input);
  } catch (error) {
    if (error instanceof SyntaxError) return;
    throw error;
  }
  if (!event || typeof event !== "object" || Array.isArray(event)) return;
  return contextForEvent(event);
}

export function hookWarning() {
  if (process.env.HINDSIGHT_REPORT_HOOK_WARNING === "1") {
    return { hookSpecificOutput: { warning: "Hindsight context is unavailable." } };
  }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  try {
    const context = contextForInput(readFileSync(0, "utf8"));
    if (context) console.log(JSON.stringify(context));
  } catch {
    const warning = hookWarning();
    if (warning) console.log(JSON.stringify(warning));
  }
}
