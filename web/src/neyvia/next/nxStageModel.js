// Which window steps aside when a chat is picked (NxShell). Pure, so node --test checks it.

// Windows that take the whole work area: the chat hides behind them.
const WHOLE_PANES = ["settings", "runtime", "accounts", "usage", "agents", "builder", "mission", "parallel"];
export const coversWork = stage => stage?.type === "pane" && WHOLE_PANES.includes(stage.kind);
// Panes that show one chat: they belong to that chat, not to the next one.
const CHAT_PANES = ["live", "runboard", "replay", "diff", "outputs", "terminal", "agentview"];

/**
 * Picking a chat brings that chat to the front (Paul, 27 Oct: "the windows, they don't disappear. You have
 * to click manually"). A window covering the chat steps aside: Settings, Accounts and the other whole
 * panes close, an app on a phone becomes a bubble so it keeps its state, and a pane showing the chat being
 * left closes. With no chat open (`from` is empty) whatever was on screen filled the main area, so it steps aside too:
 * a screen closes, an app is parked and keeps its state. A window docked beside a chat on a wide screen stays.
 * Returns "keep", "close" or "bubble".
 */
export function stageAfterPick(stage, { phone = false, from = "", to = "" } = {}) {
  if (!stage) return "keep";
  if (coversWork(stage)) return "close";
  if (stage.type === "pane" && CHAT_PANES.includes(stage.kind) && from && from !== to && stage.target === from) return "close";
  if (phone || !from) return stage.type === "app" ? "bubble" : "close";
  return "keep";
}
