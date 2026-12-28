import { local } from "./nxPrimitives.jsx";
import { MAC_Q6_ROUTE } from "./nxModelLabel.js";

// What a new chat starts with, per agent: the model, its thinking time and what it may do, chosen in Settings > Basics.
// Kept on this PC. The agent itself is "new.app", the one the last chat used, which Settings also sets.

const KEY = "new.defaults";
export const newChatApp = () => local.get("new.app", "neyvia");

export function newChatDefaults(app) {
  const { model = null, effort = null, permission = null } = local.get(KEY, {})[app] || {};
  return { ...(model ? { model, effort } : {}), ...(permission ? { permission } : {}) };
}

/** Without a model or a mode the agent no longer offers; the agent's own default takes its place. */
export function offeredDefaults(choice, options) {
  const next = { ...choice };
  // A missing private install must not send an offline chat to a remote default.
  // An explicit choice still reaches the local availability check and its remedy.
  if (next.model && next.model !== MAC_Q6_ROUTE && options?.models?.length && !options.unavailable && !options.models.some(model => model.id === next.model)) { delete next.model; delete next.effort; }
  if (next.permission && options?.permissionModes?.length && !options.permissionModes.some(mode => mode.id === next.permission)) delete next.permission;
  return next;
}

export function saveNewChatDefaults(app, patch) {
  local.set("new.app", app);
  if (patch) local.set(KEY, { ...local.get(KEY, {}), [app]: { ...newChatDefaults(app), ...patch } });
  window.dispatchEvent(new Event("nx:new-chat-defaults"));
}
