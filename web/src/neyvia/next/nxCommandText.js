// The command a tool call or approval runs, as a person would type it: argv arrays joined, JSON arguments
// unpacked, and a shell wrapper ("pwsh.exe" -Command '...', bash -lc "...") reduced to the command inside it.

const SHELL = /(^|[\\/])(bash|sh|zsh|pwsh|powershell)(\.exe)?$/i;
const FLAGS = String.raw`(?:\s+-(?:NoProfile|NoLogo|NonInteractive|ExecutionPolicy\s+\S+))*`;
const WRAPPED = new RegExp(String.raw`^\s*(?:"([^"]+)"|(\S+))` + FLAGS + String.raw`\s+-(?:Command|l?c)\s+(['"])([\s\S]*)\3\s*$`, "i");

// A command the app cut short has no closing quote; it still reads as the command inside the shell.
const CUT = new RegExp(String.raw`^\s*(?:"([^"]+)"|(\S+))` + FLAGS + String.raw`\s+-(?:Command|l?c)\s+(['"])([\s\S]*)$`, "i");

// Only when the quote never closes: `bash -c 'a' && b` is more than one wrapped command, so it reads as it is.
function cutShort(text) {
  const found = CUT.exec(text);
  if (!found) return null;
  const rest = found[3] === "'" ? found[4].replace(/''/g, "") : found[4].replace(/\\"/g, "");
  return rest.includes(found[3]) ? null : found;
}

function unwrap(text) {
  const found = WRAPPED.exec(text) || cutShort(text);
  if (!found || !SHELL.test((found[1] || found[2]).replace(/\\\\/g, "\\"))) return text;
  const inner = found[4];
  return found[3] === "'" ? inner.replace(/''/g, "'") : inner.replace(/\\"/g, '"');
}

/** True when the text is a shell wrapper around a command ("pwsh.exe" -Command "..."). */
export const isWrapped = text => unwrap(String(text ?? "")) !== String(text ?? "");

/** Windows paths stored JSON-escaped twice (C:\\Users\\...) read with single backslashes. */
export const undouble = text => (/[A-Za-z]:\\\\/.test(text) ? text.replace(/\\\\/g, "\\") : text);

const escape = text => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/**
 * Release QA M16: a command line as a person reads it. Paths inside the chat's folder lose the folder,
 * a home folder reads as ~, and the full text stays for the tooltip.
 */
export function shortPaths(text, cwd = "") {
  let line = undouble(String(text ?? ""));
  const folder = undouble(String(cwd || "")).replace(/[\\/]+$/, "");
  if (folder.length > 3) {
    const pattern = escape(folder).replace(/\\\\|\//g, "[\\\\/]");
    line = line.replace(new RegExp(pattern + String.raw`[\\/]`, "gi"), "").replace(new RegExp(pattern + String.raw`(?![\w.-])`, "gi"), ".");
  }
  return line.replace(/\b[A-Za-z]:[\\/]Users[\\/][^\\/\s'"`]+(?=[\\/'"`\s]|$)/gi, "~").replace(/(^|[\s'"`=])\/(?:home|Users)\/[^/\s'"`]+(?=[/'"`\s]|$)/g, "$1~");
}

export function commandText(value) {
  if (Array.isArray(value)) {
    const parts = value.map(String);
    const wrapped = parts.length === 3 && SHELL.test(parts[0]) && /^-(l?c|Command)$/i.test(parts[1]);
    return wrapped ? parts[2] : parts.map(part => (/\s/.test(part) ? `"${part}"` : part)).join(" ");
  }
  if (value && typeof value === "object") return commandText(value.command ?? value.cmd ?? value.argv ?? value.code ?? "");
  const text = String(value ?? "");
  // JSON arguments ({"command": "..."}) read as the command they carry.
  if (/^\s*[{[]/.test(text)) { try { const parsed = JSON.parse(text); if (parsed && typeof parsed === "object") return commandText(parsed); } catch { /* plain text */ } }
  return unwrap(text);
}
