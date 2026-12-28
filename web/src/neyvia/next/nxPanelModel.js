import { ModelContractError } from "./nxModelContracts.js";
export function snapPanelWidth(width, available, min = 300, max = 1000) {
  const bounded = Math.max(min, Math.min(max, width));
  const stops = [1 / 3, 1 / 2, 2 / 3].map(part => Math.round(available * part)).filter(px => px >= min && px <= max);
  const near = stops.sort((a, b) => Math.abs(a - bounded) - Math.abs(b - bounded))[0];
  const result = near != null && Math.abs(near - bounded) <= 28 ? near : Math.round(bounded);
  if (!Number.isFinite(result) || result < min || result > max) throw new ModelContractError("proofs-e.shell.panelWidth");
  return checkPanelWidth(width, available, min, max, result);
}
// A tab is there when there is something in it. Details always is; `asked` is one opened by name (Idea Atlas) while still empty.
const PANEL_TABS = [["outputs", "Files made"], ["live", "Live"], ["changes", "Changes"], ["helpers", "Helpers"], ["history", "History"],
  ["decisions", "Decided for you"], ["atlas", "Idea Atlas"], ["details", "Details"]].map(([id, label]) => ({ id, label }));
export function chatPanelTabs({ asked = "", ...has } = {}) {
  return PANEL_TABS.filter(({ id }) => id === "details" || has[id] || asked === id);
}

export function checkPanelWidth(width, available, min, max, result) {
  const clamped = Math.max(min, Math.min(max, width));
  const stops = [1/3, 1/2, 2/3].map(p => Math.round(available * p)).filter(v => v >= min && v <= max);
  const nearest = stops.sort((a,b) => Math.abs(a-clamped) - Math.abs(b-clamped))[0];
  const expected = nearest != null && Math.abs(nearest-clamped) <= 28 ? nearest : Math.round(clamped);
  if (result !== expected) throw new ModelContractError("proofs-e.shell.panelWidth");
  return result;
}

// A narrow desktop gives its width to the conversation until Chats is opened.
export function sidebarShouldHide(width, hidden = false, peek = false) {
  return checkSidebarSpace(width, hidden, peek, Boolean(hidden || width < 1180 && !peek));
}

export function checkSidebarSpace(width, hidden, peek, result) {
  const expected = Boolean(hidden || width < 1180 && !peek);
  if (result !== expected) throw new ModelContractError("proofs-e.shell.sidebarSpace");
  return result;
}
