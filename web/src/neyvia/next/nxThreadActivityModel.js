import { commandText, isWrapped, shortPaths } from "./nxCommandText.js";
import { readJsonStringField } from "../neyviaToolCallPresentation.js";
import { isNeedsCall } from "./nxNeedsModel.js";
import { toolFailed, toolSucceeded } from "./nxTransparencyModel.js";

const TOOL_VERBS = {
  command: ["Ran", "command", "commands"], edit: ["Made", "edit", "edits"], read: ["Read", "file", "files"],
  search: ["Ran", "search", "searches"], web: ["Browsed", "page", "pages"], mcp: ["Used", "tool", "tools"],
  agent: ["Ran", "agent", "agents"], other: ["Used", "tool", "tools"],
};

// Provider item types that are not a title Paul can read (Codex/Neyvia runtime names).
const RAW_TYPES = /^(commandExecution|command_execution|localShellCall|local_shell_call|functionCall|function_call|mcpToolCall|mcp_tool_call|toolCall|tool_call|shell|exec|exec_command|bash|Bash|runtime_tool)$/;

// A saved sign-in (browser.vault.*) reads by the label the owner gave it, never by its raw entry id (N3). The label comes
// from the call's receipt (entryLabel); the password never reaches a tool reply. Direct and tools_call rows alike.
const VAULT_TOOL = /(?:^|[._])vault[._](fill|verify)$/;
const VAULT_WORDS = { fill: ["Filling", "Filled"], verify: ["Checking", "Checked"] };
function vaultCall(data) {
  let input = data.input ?? data.args;
  if (typeof input === "string") { try { input = JSON.parse(input); } catch { input = null; } }
  const invoked = input && typeof input === "object" && typeof input.tool === "string" ? input.tool : "";
  const op = [invoked, data.title, data.name].map(value => VAULT_TOOL.exec(String(value || "").trim())).find(Boolean)?.[1];
  if (!op) return null;
  const args = invoked && input.arguments && typeof input.arguments === "object" ? input.arguments : input;
  const output = typeof data.output === "string" ? data.output : typeof data.result === "string" ? data.result : JSON.stringify(data.output ?? data.result ?? "");
  const label = (/"entryLabel"\s*:\s*"((?:[^"\\]|\\.){1,100})"/.exec(output || "")?.[1] || "").replace(/\\(.)/g, "$1").trim();
  return { op, label, input, args, invoked };
}
export function vaultLabel(data = {}) {
  const call = vaultCall(data);
  if (!call) return "";
  const [now, done] = VAULT_WORDS[call.op];
  return `${data.status === "running" ? now : done} the saved sign-in${call.label ? ` “${call.label}”` : ""}`;
}

/** Neyvia's stop gate on a chat row (N4, claude_code_host.send_back_item): it sent the turn back with list items still
 *  open, or it gave up at its limit and the turn ended unproven. '' when the row carries no gate reading. */
export function stopGateLine(gate) {
  if (!gate || typeof gate !== "object") return "";
  const listed = (Array.isArray(gate.names) ? gate.names : []).map(name => String(name ?? "").trim()).filter(Boolean);
  const names = listed.join("; ");
  if (gate.unproven) return names ? `Ended as unproven: the list still had ${names}` : "Ended as unproven: its list still had open items";
  const count = Math.max(Number(gate.n) || 0, listed.length);
  if (!count) return "";
  return `Sent back: ${count} item${count === 1 ? "" : "s"} on its list still open${names ? ` (${names})` : ""}`;
}

/** The tool data as shown: the real command text wherever the transport put it. */
// Read for every tool row each time a thread draws; a row's data object never changes, so its reading is kept.
const shownData = new WeakMap();
export function displayData(data = {}) {
  let shown = shownData.get(data);
  if (!shown) { shown = readDisplayData(data); shownData.set(data, shown); }
  return shown;
}
function readDisplayData(data) {
  const vault = vaultCall(data);
  if (vault?.label && vault.args && typeof vault.args === "object" && vault.args.entryId) {
    // The detail shows the sign-in's label in place of its id; the recorded call is otherwise unchanged.
    const { entryId: _id, ...rest } = vault.args;
    const args = { signIn: vault.label, ...rest };
    return { ...data, input: vault.invoked ? { ...vault.input, arguments: args } : args };
  }
  if (/^file_?change$/i.test(data.name || "")) {
    const file = data.files?.[0];
    const path = (typeof file === "string" ? file : file?.path) || readJsonStringField(data.input || "", "path")?.value;
    return { ...data, category: "edit", title: path ? `Edit ${String(path).split(/[\\/]/).pop()}` : "File changes",
      ...(!data.files?.length && path ? { files: [path] } : {}) };
  }
  if (data.category !== "command") return data;
  const command = commandText(data.command) || commandText(data.input) || commandText(data.args);
  if (!command) return data;
  // JSON arguments that only carry the command are not shown twice.
  return { ...data, command, ...(commandText(data.input) === command ? { input: command } : {}) };
}

// The agent's checklist tools (Codex update_plan, Neyvia's plan.update, Claude Code's todos and tasks).
const PLAN_TOOL = /(^|[._])(update_plan|plan_update|plan\.update|todowrite|todo_write|taskcreate|taskupdate)$/i;
const STEP_WORDS = { completed: "done", in_progress: "now", pending: "to do" };

/**
 * A checklist call as what it changed, read from the operation the backend took from the call's input
 * (`data.plan`): every step for a whole checklist, one line for a single added or changed step.
 * null when the call is not a checklist call, or its operation is missing or unreadable (the row then
 * keeps its recorded input and output, as any other tool).
 */
export function planChange(data = {}) {
  const op = data.plan;
  if (!op || typeof op !== "object") return null;
  const word = status => STEP_WORDS[status] || "to do";
  if (op.op === "replace" && Array.isArray(op.items)) {
    const steps = op.items.filter(item => String(item?.text || "").trim());
    if (!steps.length) return { line: "Cleared the checklist", status: "pending" };
    const done = steps.filter(step => step.status === "completed").length;
    return { steps, explanation: op.explanation || "", done, total: steps.length };
  }
  if (op.op === "add" && op.item?.text) return { line: `Added: ${op.item.text}`, status: op.item.status || "pending" };
  if (op.op === "update" && op.id != null) {
    if (op.status === "deleted") return { line: `Removed step ${op.id}`, status: "pending" };
    return { line: `${op.text ? `Step ${op.id}: ${op.text}` : `Step ${op.id}`}${op.status ? ` · ${word(op.status)}` : ""}`, status: op.status || "pending" };
  }
  return null;
}

export const isPlanTool = data => Boolean(data?.plan) || PLAN_TOOL.test(String(data?.title || data?.name || "").trim());

// Neyvia's own tool ids (neyvia.tools.search, mcp__neyvia__neyvia_cl) read as what they did, not as ids (calm voice).
const PLAIN_TOOLS = {
  "tools.search": "Looked for a tool", "tools.describe": "Read how a tool works", "tools.invoke": "Used a tool",
  "intent.checklist": "Listed the asks in your message", cl: "Ran Neyvia steps", "cl.describe": "Read how a step works",
  "manual.load": "Read a manual", "memory.list": "Checked what it remembers", "memory.search": "Searched its memory",
  "pane.show": "Showed it beside the chat", "conversation.list": "Looked at other chats", "message": "Sent a message",
};
export function plainToolName(name) {
  const raw = String(name || "").trim();
  const id = raw.replace(/^mcp__neyvia__/i, "").replace(/^(?:neyvia[._])+/i, "");
  if (id === raw && !/^[a-z][\w-]*(?:\.[\w-]+)+$/i.test(raw)) return "";
  const dotted = id.replace(/_/g, ".");
  const known = PLAIN_TOOLS[id] || PLAIN_TOOLS[dotted];
  if (known) return known;
  const words = id.split(/[._]+/).filter(Boolean).join(" ");
  return words ? `Used ${words}` : "";
}

// A CL program reads as the change it made and what it says will be true after (its G line), never "Used a tool"
// (12 Dec: the film's "every change says what will be true after" beat had nothing readable to show).
export function clLabel(data, running = false) {
  let input = data.input ?? data.args;
  if (typeof input === "string") { try { input = JSON.parse(input); } catch { return ""; } }
  const program = input && typeof input === "object" ? input.lines ?? input.program : "";
  const lines = (Array.isArray(program) ? program : String(program || "").split("\n")).map(line => String(line).trim()).filter(Boolean);
  const goal = lines.find(line => /^G\s*:/.test(line));
  if (!goal) return "";
  const call = (lines.find(line => /^do\s+/.test(line)) || "").replace(/^do\s+/, "");
  const verb = call ? plainToolName(call.split("(")[0]).replace(/^Used /, "") : "";
  const after = goal.replace(/^G\s*:\s*/, "");
  return `${running ? "Running" : "Ran"} ${verb || "Neyvia steps"} · true after: ${clip(after, 64)}`;
}

// A tool that runs another tool (Neyvia's tools.invoke, the mod's tools_call) reads as the tool it ran, never "Used a tool".
const INVOKER = /^(?:mcp__neyvia__)?(?:neyvia[._])*tools[._](?:invoke|call)$/i;
function invokedLabel(data) {
  if (![data.title, data.name].some(value => INVOKER.test(String(value || "").trim()))) return "";
  const tool = inputField(data, ["tool", "toolName", "name"]);
  return tool ? plainToolName(tool) || `Used ${tool}` : "";
}

/** The row's title: the command itself for commands, never a raw provider type name. */
export function toolLabel(data, cwd = "") {
  const title = String(data.title || "").trim();
  const vault = vaultLabel(data);
  if (vault) return vault;
  const invoked = invokedLabel(data);
  if (invoked) return invoked;
  // Neyvia's question tool reads as the question it asked; the question card carries the choices.
  if (/(^|[._])ask_user$/.test(title || String(data.name || ""))) {
    let input = data.input;
    if (typeof input === "string") { try { input = JSON.parse(input); } catch { input = null; } }
    const question = String(input?.question || "").trim();
    if (question) return `Asked you: ${question.split("\n")[0]}`;
  }
  if (data.category === "command") {
    const command = String(data.command || "").trim();
    if (command && (!title || RAW_TYPES.test(title) || title === data.name || isWrapped(title) || title === command)) return shortPaths(command.split("\n")[0], cwd);
  }
  if (title && !RAW_TYPES.test(title)) return plainToolName(title) || title;
  if (data.category === "command") return "Command (the app didn't record its text)";
  return String(data.name || "").trim() && !RAW_TYPES.test(data.name) ? plainToolName(data.name) || data.name : "Tool";
}

/** Plumbing has a plain one-line title; its exact command stays in the detail. */
export function activityLabel(data, cwd = '') {
  const running = data.status === 'running';
  const file = data.files?.[0];
  const path = typeof file === 'string' ? file : file?.path;
  const name = path ? String(path).split(/[\\/]/).at(-1) : '';
  if (isPlanTool(data)) {
    const change = planChange(data);
    if (running) return 'Updating the checklist';
    if (data.status === 'error' || !change) return data.status === 'error' ? 'Checklist update refused' : 'Updated the checklist';
    return change.steps ? `Updated the checklist · ${change.done} of ${change.total} done` : change.line;
  }
  const vault = vaultLabel(data);
  if (vault) return vault;
  // The row names what ran, as Codex and Claude Code do: "Ran npm test", "Searched for "TODO"", "Opened github.com/…"
  // (12 Nov). Long or missing text falls back to the plain verb; the full command stays in the detail.
  if (data.category === 'command') {
    const shown = displayData(data).command || (data.title && !RAW_TYPES.test(data.title) && data.title !== data.name ? data.title : "");
    const line = shown ? shortPaths(String(shown).trim().split("\n")[0], cwd) : '';
    return line ? `${running ? 'Running' : 'Ran'} ${clip(line, 72)}` : running ? 'Running a command' : 'Ran a command';
  }
  if (data.category === 'edit') {
    const pasted = ['neyvia_apply_quoted_edit', 'neyvia_replace_selected_text', 'neyvia_replace_pasted_text'].includes(data.name);
    const target = pasted ? 'pasted text' : name || 'a file';
    if (running) return `Editing ${target}`;
    if (toolFailed(data)) return `Couldn’t edit ${target}`;
    return toolSucceeded(data) ? `Edited ${target}` : `Edit unconfirmed for ${target}`;
  }
  if (data.category === 'read') return name && data.files?.length === 1 ? `${running ? 'Reading' : 'Read'} ${name}` : `${running ? 'Reading' : 'Read'} ${data.files?.length || 1} file${data.files?.length > 1 ? 's' : ''}`;
  if (data.category === 'search' && /^select:/i.test(inputField(data, ["query", "pattern"]) || data.title || "")) return running ? 'Loading its tools' : 'Loaded its tools';
  if (data.category === 'search') {
    const pattern = inputField(data, ["pattern", "query", "regex", "q", "search"]) || (data.title && !RAW_TYPES.test(data.title) && data.title !== data.name && !/\s/.test(data.title) ? data.title : "");
    return pattern ? `${running ? 'Searching for' : 'Searched for'} “${clip(pattern, 56)}”` : running ? 'Searching files' : 'Searched files';
  }
  if (data.category === 'web') {
    // A search is not a page that was opened: Codex says so in the step's title, Claude Code in the tool's name.
    const asked = /^web_?search$/i.test(data.name || "") ? inputField(data, ["query", "q"]) || (/^searched the web for\s+/i.test(data.title || "") ? data.title.replace(/^searched the web for\s+/i, "") : "") : "";
    if (asked) return `${running ? 'Searching the web for' : 'Searched the web for'} “${clip(asked.replace(/^["“]|["”]$/g, ""), 56)}”`;
    const where = pageName(inputField(data, ["url", "href", "uri"]) || inputField(data, ["query", "q"]));
    return where ? `${running ? 'Opening' : 'Opened'} ${clip(where, 64)}` : running ? 'Browsing a page' : 'Browsed a page';
  }
  if (/(^|[._])goal$/.test(data.name || '')) return running ? 'Updating the goal' : 'Updated the goal';
  const cl = clLabel(data, running);
  if (cl) return cl;
  if (data.category === 'mcp') {
    const named = invokedLabel(data) || plainToolName(data.title || data.name) || mcpName(data.title || data.name);
    return named && !/^Used a tool$/.test(named) ? (running ? `${named}…` : named) : running ? 'Using a tool' : 'Used a tool';
  }
  return toolLabel(data, cwd);
}

const clip = (text, max) => text.length > max ? `${text.slice(0, max - 1).trimEnd()}…` : text;
function inputField(data, keys) {
  let input = data.input ?? data.args;
  if (typeof input === "string") { try { input = JSON.parse(input); } catch { return ""; } }
  if (!input || typeof input !== "object") return "";
  const key = keys.find(name => typeof input[name] === "string" && input[name].trim());
  return key ? input[key].trim().split("\n")[0] : "";
}
// A URL reads as its host and path, without the scheme or query.
function pageName(value) {
  if (!value) return "";
  try { const url = new URL(value); return `${url.hostname.replace(/^www\./, "")}${url.pathname === "/" ? "" : url.pathname}`; }
  catch { return value; }
}
// mcp__server__tool_name -> "server · tool name"
function mcpName(value) {
  const match = /^mcp__([^_]+(?:_[^_]+)*?)__(.+)$/.exec(String(value || ""));
  return match ? `${match[1]} · ${match[2].replace(/_/g, " ")}` : "";
}

/**
 * Everything between two messages reads as one line, the way Codex and Claude show it: calls, changes and the thinking
 * around them. The line counts the calls and changes; thinking and the needs call open with it.
 */
export function toolSummary(items) {
  const counts = new Map();
  let changed = 0, attempts = 0;
  for (const item of items) {
    if (item.kind === "reasoning" || isNeedsCall(item)) continue;
    if (item.kind === "diff") { changed += Math.max(1, item.data?.files?.length || 0); continue; }
    const data = displayData(item.data);
    const category = data.category || "other";
    if (category === "edit" && !toolSucceeded(data)) { attempts++; continue; }
    counts.set(category, (counts.get(category) || 0) + 1);
  }
  const parts = [...counts.entries()].map(([category, count]) => {
    const [verb, one, many] = TOOL_VERBS[category] || TOOL_VERBS.other;
    return `${verb} ${count} ${count === 1 ? one : many}`;
  });
  if (attempts) parts.push(`Attempted ${attempts} ${counts.has("edit") ? "other " : ""}${attempts === 1 ? "edit" : "edits"}`);
  if (changed) parts.push(`Changed ${changed} ${changed === 1 ? "file" : "files"}`);
  return parts.map((part, index) => index ? part[0].toLowerCase() + part.slice(1) : part).join(", ");
}


/** A provider left the call open, but its parent ended. This is not a successful result. */
export function settleToolActivity(items, session = {}, run = {}) {
  const owned = run?.delivery ? {} : run || {};
  const liveStates = ['queued', 'running', 'waiting_input', 'waiting_approval'];
  const active = liveStates.includes(owned.state) || ['working', 'waiting_input', 'waiting_approval'].includes(session?.status);
  const began = Date.parse(liveStates.includes(owned.state) ? owned.startedAt : active ? session?.status_since : null);
  const terminal = ['completed', 'failed', 'interrupted', 'cancelled'].includes(owned.state) || ['idle', 'done', 'completed', 'failed', 'interrupted', 'cancelled'].includes(session?.status);
  return items.map(item => {
    const data = item.data || {};
    const at = Date.parse(data.startedAt || item.at);
    const earlier = active && Number.isFinite(began) && Number.isFinite(at) && at < began;
    return item.kind === 'tool' && data.status === 'running' && (earlier || terminal && !active)
      ? {...item, data: {...data, status: 'unknown', resultAvailability: 'not_reported', activityEnd: {source: 'parent-turn', runId: owned.runId, reason: earlier ? 'A later turn started' : "The chat turn ended without this tool's result"}}} : item;
  });
}
