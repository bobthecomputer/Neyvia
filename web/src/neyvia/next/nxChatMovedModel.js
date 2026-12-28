// After a run Neyvia stopped, the list names no owner, but the reason still says the Codex app holds the chat.
const heldIdle = session => session?.app === "codex" && /^This chat is open in the Codex app\b/.test(session.capabilities?.reason || "");
/** The app holding a chat: what the list says, else what its reason says. */
export const chatOwner = session => session?.live_owner || (heldIdle(session) ? "app" : null);

/** What to say when another app holds a chat, or null while it is Neyvia's. */
export function chatMoved(session, appName) {
  const owner = chatOwner(session);
  if (!["app", "cli"].includes(owner) || session.capabilities?.continue_session !== false) return null;
  if (owner === "cli") return { text: `This chat moved to a ${appName} terminal. Close it there to continue here.`, canBringBack: false };
  if (session.app !== "codex") return { text: `This chat moved to the ${appName} app. Close it there to continue here.`, canBringBack: false };
  if (session.status && !["idle", "interrupted", "failed", "unknown"].includes(session.status)) {
    return { text: `The ${appName} app is working on it. You can bring this chat back when it finishes.`, canBringBack: false };
  }
  const relay = session.capabilities.message_owner;
  if (session.capabilities.reclaim === false) {
    return { text: `${relay ? "You can send through Codex. " : ""}Close this chat in the Codex app to continue here.`, canBringBack: false };
  }
  const where = relay ? "You can send through the Codex app." : `This chat moved to the ${appName} app.`;
  return { text: `${where} Bringing it back closes Codex on the Mac.`, canBringBack: true };
}
