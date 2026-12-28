import { prettyModel } from "./nxModelLabel.js";
import { ModelContractError } from "./nxModelContracts.js";
const AGENTS = { "claude-code": "Claude Code", codex: "Codex", opencode: "OpenCode", neyvia: "Neyvia" };
export const agentName = app => AGENTS[app] || app || "Agent";
/** A model nobody picked is the agent's own choice: the box names the agent, not "Provider default". */
export const whoAnswers = (label, app) => String(label || "").replace(/ · default effort$/, "").replace(/^Provider default/, AGENTS[app] || "Default model");
/** How far the agent may go, named only when it is worth knowing: everything on this PC, or nothing at all. */
export const accessWord = (permission, wide, modes = []) => wide ? "Full access" : /^read/i.test(String(permission || modes.find(mode => mode?.default)?.id || "")) ? "Read only" : "";

export function runSummary({ app, models = [], model, effort, modes = [], permission, folder, danger = false }) {
  const selected = models.find(m => m.id === model) || (!model ? models.find(m => m.default) : null);
  const mode = modes.find(m => m.id === permission) || modes.find(m => m.default);
  const agent = agentName(app);
  const label = prettyModel(selected?.label || selected?.id || model) || agent;
  const picked = permission || (danger ? null : mode?.id);
  const wide = picked ? /full|bypass|danger/i.test(picked) : danger;
  const folderName = typeof folder === "string" ? folder.split(/[\\/]/).filter(Boolean).pop() : folder?.name;
  return checkRunSummary({ app, models, model, effort, modes, permission, folder, danger }, { label: [folderName ? `In ${folderName}` : "", label, effort].filter(Boolean).join(" · "), detail: `${agent} · ${label}${effort ? ` · ${effort} effort` : ""} · ${wide ? "Full access to this PC" : mode?.label || "Access set by the agent"}`, wide });
}

export function checkRunSummary(input, result) {
  if (!result.label || !result.detail || typeof result.wide !== "boolean" || input.danger && !input.permission && !result.wide || input.effort && !result.label.includes(input.effort) || input.model && !input.models?.some(m => m.id === input.model) && !result.label.includes(prettyModel(input.model))) throw new ModelContractError("proofs-e.shell.runSummary");
  return result;
}

export function activeRunSummary(input, run) {
  const active = ["queued", "running", "starting", "thinking", "waiting", "waiting_approval", "waiting_input"].includes(run?.state);
  const next = runSummary(input);
  if (!active) return { ...next, active: false };
  const mode = run.permissionMode || run.effectiveMode;
  const current = runSummary({ ...input, model: run.model || "Model not reported", effort: run.effort === "default" ? null : run.effort,
    permission: mode || "unreported", modes: mode ? input.modes : [], danger: false });
  const access = mode ? input.modes?.find(row => row.id === mode)?.label
    || (current.wide ? "Full access" : mode) : null; // unknown access is left out of the chip (12 Nov)
  return { ...current, active: true, access, detail: `Current turn: ${current.detail}. Settings changes apply to the next turn.`, next };
}
