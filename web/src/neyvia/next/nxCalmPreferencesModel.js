import { ModelContractError } from "./nxModelContracts.js";
export const CALM_DEFAULTS = { goalLayout: "follow", showScreen: "beside", leaveLive: "mini" };
export function calmPreferences(value = {}) {
  const choices = { goalLayout: ["follow", "chat", "line"], showScreen: ["beside", "full"], leaveLive: ["mini", "close"] };
  const result = Object.fromEntries(Object.entries(CALM_DEFAULTS).map(([key, fallback]) => [key, choices[key].includes(value?.[key]) ? value[key] : fallback]));
  return checkCalmPreferences(value, result);
}
export function checkCalmPreferences(value, result) {
  const choices = { goalLayout: ["follow", "chat", "line"], showScreen: ["beside", "full"], leaveLive: ["mini", "close"] };
  if (Object.keys(result).length !== 3 || Object.entries(CALM_DEFAULTS).some(([key, fallback]) => result[key] !== (choices[key].includes(value?.[key]) ? value[key] : fallback))) throw new ModelContractError("proofs-e.shell.calmPreferences");
  return result;
}
