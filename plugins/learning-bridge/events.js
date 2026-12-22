import path from "node:path";

export const types = [
  "session.inbox.enqueued", "session.inbox.delivered", "session.inbox.cancelled",
  "session.text.ended", "session.step.ended", "session.execution.succeeded",
  "session.execution.interrupted", "session.execution.failed", "session.compaction.started",
  "session.archived", "session.deleted", "session.moved",
];

// Yalnızca aktif turların geçici durumunu tutar; geçmiş transkriptleri sorgulamaz.
export function receiveMemoryEvents({ directory, since, getSession, invoke, openchamberOnly = true }) {
  const sessions = new Map();
  return async (event) => {
    if (!event.location?.directory || path.relative(directory, event.location.directory) !== "") return;
    const data = event.data;
    const id = data?.sessionID;
    if (!id) return;
    const dispatch = (name, fields = {}) => invoke({
      hook_event_name: name, session_id: id, cwd: directory, ...fields,
    });
    let state = sessions.get(id);
    if (event.type === "session.inbox.enqueued") {
      if (data.item?.type !== "user") return;
      const { text, metadata } = data.item.payload ?? {};
      if (typeof text !== "string" || !text.trim() || metadata?.no_memory === true) return;
      const session = await getSession(id);
      if (
        !(session?.time?.created >= since) ||
        session.fork ||
        session.parentID ||
        (openchamberOnly && !session.metadata?.openchamber) ||
        session.metadata?.no_memory === true
      ) return;
      if (!state) {
        state = { pending: new Map(), turns: [], lastPart: null, answer: "", started: false };
        sessions.set(id, state);
      }
      state.pending.set(data.inboxID, text.slice(0, 24000));
      return;
    }
    if (!state) return;
    const resetOutput = () => { state.lastPart = null; state.answer = ""; };
    switch (event.type) {
      case "session.inbox.cancelled":
        state.pending.delete(data.inboxID);
        break;
      case "session.inbox.delivered": {
        const prompt = state.pending.get(data.inboxID);
        state.pending.delete(data.inboxID);
        if (prompt === undefined) {
          // İnsan turları arasında sentetik bir talimat çalışabilir; cevabını kullanıcıya mal etme.
          state.turns.length = 0;
          resetOutput();
          break;
        }
        if (!state.started) {
          await dispatch("SessionStart", { source: "startup" });
          state.started = true;
        }
        await dispatch("UserPromptSubmit", { turn_id: data.inboxID, prompt });
        state.turns.push(data.inboxID);
        resetOutput();
        break;
      }
      case "session.text.ended":
        if (state.turns.length && typeof data.text === "string") {
          state.lastPart = { id: data.assistantMessageID, text: data.text.slice(0, 24000) };
        }
        break;
      case "session.step.ended":
        state.answer = ["stop", "length"].includes(data.finish) && state.lastPart?.id === data.assistantMessageID
          ? state.lastPart.text : "";
        state.lastPart = null;
        break;
      case "session.execution.succeeded": {
        const turns = state.turns.splice(0);
        for (const turn_id of turns) {
          await dispatch("Stop", { turn_id, last_assistant_message: turn_id === turns.at(-1) ? state.answer : "" });
        }
        resetOutput();
        break;
      }
      case "session.execution.interrupted":
      case "session.execution.failed":
        for (const turn_id of state.turns.splice(0)) {
          await dispatch("Interrupt", { turn_id, reason: data.reason || "failed" });
        }
        resetOutput();
        break;
      case "session.compaction.started":
        if (state.started) await dispatch("PreCompact", { trigger: "auto" });
        break;
      case "session.archived":
      case "session.deleted":
      case "session.moved":
        sessions.delete(id);
        if (state.started) await dispatch("SessionEnd");
        break;
    }
    if (!state.started && !state.pending.size) sessions.delete(id);
  };
}
