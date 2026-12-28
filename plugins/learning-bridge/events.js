import path from "node:path";

function disabled(metadata) {
  return metadata?.no_memory === true || metadata?.openchamber?.no_memory === true;
}

// Work on the actual model request. Never publish a new inbox item or synthetic session turn.
export function memoryContext({ directory, since, getSession, invoke, openchamberOnly = true }) {
  return async (event) => {
    const id = event?.sessionID;
    if (!id || !Array.isArray(event.messages) || event.signal?.aborted || disabled(event) || disabled(event.metadata)) return;
    const session = await getSession(id);
    const sessionDirectory = session?.location?.directory || session?.directory || event.directory || directory;
    if ((session?.id && session.id !== id) ||
        (event.directory && path.resolve(directory) !== path.resolve(event.directory)) ||
        path.resolve(directory) !== path.resolve(sessionDirectory) ||
        !(session?.time?.created >= since) || session.fork || session.parentID || disabled(session.metadata) ||
        (openchamberOnly && !session.metadata?.openchamber)) return;

    const index = event.messages.findLastIndex((message) => message?.role === "user" && Array.isArray(message.content));
    if (index < 0) return;
    const message = event.messages[index];
    if (message.synthetic || disabled(message) || disabled(message.metadata) ||
        message.content.some((part) => part?.synthetic || disabled(part) || disabled(part?.metadata))) return;

    // The local hook needs only session/project identity to retrieve context and a reminder.
    const text = await invoke({
      hook_event_name: "UserPromptSubmit", session_id: id, cwd: directory, context_only: true,
    });
    if (event.signal?.aborted || typeof text !== "string" || !text.trim() || text.length > 8000) return;
    if (message.content.some((part) => part?.type === "text" && part.text === text)) return;
    event.messages[index] = { ...message, content: [...message.content, { type: "text", text }] };
  };
}
