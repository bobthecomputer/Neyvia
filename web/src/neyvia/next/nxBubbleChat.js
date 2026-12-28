import { getOs, os, useOs } from "./nxOsStore.js";
import { prefKey } from "./nxPlacementModel.js";
import { currentSelection, targetsIn, windowTarget, anchorLabel } from "./nxCommentAnchors.js";
import { openCommentsFor } from "./nxComments.js";

// All floating chats use the OS bubbles/bubbleOpen state. A draft is a bubble too;
// it receives its real session id when the connected runtime starts the chat.
export const NEW_CHAT_BUBBLE = "draft:chat";
export const BUBBLE_HINT = "Describe the change you want…";
export const BUBBLE_MIN = { w: 320, h: 360 };
const chatOf = state => {
  const id = state.bubbleOpen;
  return { ...state.bubbleChats[id], bubbleId: id, open: Boolean(id), sessionId: id && id !== NEW_CHAT_BUBBLE ? id : null };
};
export const getBubbleChat = () => chatOf(getOs());
export function useBubbleChat() { return chatOf(useOs(state => state)); }
export function openChatBubble({ winId = "", desc = null, title = "", sessionId } = {}) {
  const state = getOs();
  const remembered = [...state.bubbles].reverse().find(bubble => state.bubbleChats[bubble.id]?.winId === winId);
  const id = sessionId === undefined ? state.bubbleOpen || remembered?.id || NEW_CHAT_BUBBLE : sessionId || NEW_CHAT_BUBBLE;
  os.openChatBubble(id, { winId, desc, title });
}
export const closeChatBubble = () => os.closeBubble();
export const setBubbleNewChat = (id, newChat) => os.patchBubbleChat(id, { newChat });
export const setBubblePending = (id, pendingRun) => os.patchBubbleChat(id, { pendingRun });
export function bindBubbleSession(sessionId, from = getOs().bubbleOpen) {
  if (sessionId) os.bindBubbleSession(from, sessionId);
  else {
    const context = getOs().bubbleChats[from] || {};
    os.openChatBubble(NEW_CHAT_BUBBLE, { ...context, pendingRun: null, newChat: null });
  }
}
export const toggleBubbleExpanded = () => {
  const { bubbleId, expanded } = getBubbleChat();
  os.patchBubbleChat(bubbleId, { expanded: !expanded });
};
export function geometryFor(desc, viewport) {
  const saved = getOs().bubbleGeometry[prefKey(desc) || "chat"];
  const w = Math.min(Math.max(saved?.w ?? 400, BUBBLE_MIN.w), viewport.width - 24);
  const h = Math.min(Math.max(saved?.h ?? 560, BUBBLE_MIN.h), viewport.height - 24);
  const x = Math.min(Math.max(saved?.x ?? viewport.width - w - 76, 8), Math.max(8, viewport.width - w - 8));
  const y = Math.min(Math.max(saved?.y ?? viewport.height - h - 20, 8), Math.max(8, viewport.height - h - 8));
  return { x, y, w, h };
}
export function saveGeometry(desc, geom) {
  os.saveBubbleGeometry(prefKey(desc) || "chat", Object.fromEntries(Object.entries(geom).map(([key, value]) => [key, Math.round(value)])));
}
const nameOf = path => String(path || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop();
export function windowContext(winId, desc) {
  const root = winId ? document.querySelector(`[data-window="${CSS.escape(winId)}"]`) : null;
  const body = root?.querySelector(".nx-stage-body") || root;
  const marked = targetsIn(body);
  const fallback = windowTarget(desc);
  const targets = marked.length ? marked.map(entry => ({ id: entry.id, label: entry.label || nameOf(entry.id.split(":").slice(1).join(":")) })) : [{ id: fallback.id, label: fallback.label }];
  return { root: body, targets, selection: currentSelection(body) };
}
export function contextBlock({ winId, desc, title }) {
  if (!desc) return "";
  const { targets, selection } = windowContext(winId, desc);
  const lines = [`[Neyvia context · ${title || (desc.type === "app" ? desc.app : desc.kind)}]`];
  const open = targets.filter(target => target.id && !/^(app|pane):/.test(target.id));
  if (open.length) lines.push(`Open: ${open.slice(0, 4).map(target => `${target.label} (${target.id})`).join("; ")}`);
  else if (desc.target) lines.push(`Open: ${desc.target}`);
  if (selection) lines.push(`Selected: "${selection}"`);
  const comments = openCommentsFor(winId, { unsent: true }).slice(0, 12);
  if (comments.length) {
    lines.push(`Comments not sent yet (${comments.length}):`);
    for (const comment of comments) lines.push(`- #${comment.number} ${anchorLabel(comment.anchor)}${comment.anchor?.quote ? ` "${comment.anchor.quote.slice(0, 80)}"` : ""}: ${comment.text} [id ${comment.id}]`);
  }
  return lines.join("\n");
}
export function windowForShortcut(focusedId) {
  const windows = getOs().windows;
  return windows.find(win => win.id === focusedId) || windows.find(win => win.placement === "main") || windows.find(win => win.placement === "full") || windows.find(win => win.placement === "side") || null;
}
