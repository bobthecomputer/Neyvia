import { checkedProofsEModel } from "./nxProofsEContracts.js";
// Presentation only: diagnostics remain available, never interpreted as markup or replayed as commands.
const COPY = {
  offline: ["Reconnecting…", "The connection to your PC was interrupted. Your work stays here while Neyvia reconnects.", "Reconnect", "quiet"],
  timeout: ["That took too long", "The request did not finish in time. Check its result before trying again.", "Try again", "failure"],
  signed_out: ["Sign in to continue", "Your connection needs a fresh sign-in before this can continue.", "Sign in", "needs"],
  // Nothing has failed yet for a new person: the model or the program behind this chat was never connected on this PC.
  not_connected: ["Connect an AI first", "The model this chat uses is not connected yet. Connect it, or pick another model.", "Connect an AI", "needs"],
  not_installed: ["A program is missing", "This needs a program that is not on this PC yet. Set it up, then try again.", "Set it up", "needs"],
  busy: ["The provider is busy", "It has too many requests right now. Try again in a few minutes.", "Try again", "quiet"],
  rate_limit: ["A short pause is needed", "The provider is limiting requests. Wait a moment before trying again.", "Try again", "quiet"],
  quota: ["Your provider limit was reached", "This provider has no allowance left. Choose another available connection in settings.", "Open settings", "needs"],
  unavailable: ["This connection is unavailable", "The selected model or provider cannot take this request. Choose an available connection in settings.", "Open settings", "failure"],
  permission: ["Access is needed", "This action is not allowed with the current access. Check permissions before continuing.", "Open settings", "needs"],
  not_found: ["This could not be found", "The file or item is not there. Check where it is, then try again.", "Try again", "failure"],
  disk_full: ["Your PC needs more space", "There is not enough disk space to save this change. Free some space before trying again.", "Try again", "needs"],
  invalid: ["Check what you entered", "Some information could not be accepted. Review your entry before trying again.", "Review entry", "needs"],
  interrupted: ["This work was interrupted", "Check the last result before continuing. Nothing will be sent again automatically.", "Copy details", "quiet"],
  device_control: ["Another device has this chat", "This chat is controlled from another device, so this was not done here. Ask for control, then try again.", "Ask for control", "needs"],
  closed: ["The app window closed", "The program closed its window, so there is nothing left to control. Open it again in Preview to go on.", "Close", "quiet"],
  screen: ["This screen stopped", "Your chats and what you typed are still here.", "Try again", "failure"],
  crash: ["This could not finish", "Something went wrong while handling this request. Your earlier work has not been replaced.", "Try again", "failure"],
};

export const ERROR_KINDS = Object.freeze(Object.keys(COPY));

export function errorDetails(value) {
  const seen = new WeakSet();
  let text;
  // A notice's own pair, its words and what the PC said: Details holds what is not on screen already, not the pair as code.
  if (value && typeof value === "object" && typeof value.detail === "string" && value.detail && Object.keys(value).every(key => ["message", "detail", "kind"].includes(key)))
    value = plainSentence(value) || !value.message ? value.detail : `${value.message}\n${value.detail}`;
  try {
    text = typeof value === "string" ? value : JSON.stringify(value, (key, item) => {
      if (/password|secret|authorization|cookie|api[_-]?key|access[_-]?token|refresh[_-]?token/i.test(key)) return "[redacted]";
      if (item instanceof Error) return { name: item.name, message: item.message, stack: item.stack, code: item.code, status: item.status, data: item.data };
      if (item && typeof item === "object") { if (seen.has(item)) return "[circular]"; seen.add(item); }
      return item;
    }, 2);
  } catch { text = "Diagnostics could not be read."; }
  // An empty message ("") still needs details: the notice contract requires some, and a throw here took the UI down.
  return String(text === "" || text == null ? "No further details were supplied." : text)
    .replace(/\bBearer\s+[^\s"']+/gi, "Bearer [redacted]")
    .replace(/((?:password|api[_-]?key|access[_-]?token|refresh[_-]?token|secret)\s*[=:]\s*)[^\s,;]+/gi, "$1[redacted]")
    .slice(0, 24000);
}

// A message Neyvia (or an app) already wrote as one plain sentence says more than the canned line for its kind
// ("Wait until the current turn finishes, then compact." used to show as "Something went wrong"). Anything that
// looks technical (a stack, JSON, a code name, a URL, a raw "Error:" prefix) keeps the canned sentence (12 Nov), and so
// does anything the browser itself said ("Cannot read properties of undefined"): that belongs under Details only.
const BROWSER_WORDS = /^Cannot (?:read|set|access|convert|destructure|assign|delete|create)\b|\bis not (?:a function|defined|iterable|a constructor|an object|extensible)\b|\bundefined\b|\bnull\b|\bNaN\b|Unexpected (?:token|end|identifier)|Minified React|Maximum (?:call stack|update depth)|Rendered (?:more|fewer) hooks|Failed to (?:execute|construct|fetch)|is not valid JSON|before initialization/;
export function plainSentence(error) {
  if (error instanceof TypeError || error instanceof ReferenceError || error instanceof RangeError || error instanceof SyntaxError) return "";
  const text = typeof error === "string" ? error : typeof error?.message === "string" ? error.message : "";
  const line = text.trim();
  if (!line || line.length >= 200 || /\n/.test(line)) return "";
  if (/Traceback|Exception|HTTP\s*\d|[{}[\]<>]|\bat\s+\w+\s*\(|^\w*Error\b|^[A-Z][A-Z_]{2,}:|\b[a-z]+_[a-z_]+\b|\b[A-Z]+_[A-Z_]+\b|[a-z][A-Z]\w*\(|https?:\/\/|\\|\/\w+\//.test(line)) return "";
  if (BROWSER_WORDS.test(line)) return "";
  // A check's own wording ("Contract files.trash-recoverable: …") reads like a sentence but names the PC's inner rule.
  if (/\bContract\s+[\w.-]+:|\b[a-z]+\.[a-z]+(?:[-.][a-z]+)+\b/.test(line)) return "";
  if (line.split(/\s+/).length < 4 || !/^[A-Z"“']/.test(line)) return "";
  return /[.!?…]$/.test(line) ? line : `${line}.`;
}

// A press that could not reach the PC says what did not happen and what to do; "Reconnecting…" alone reads as if Neyvia
// would still do it. A lost answer is not proof that nothing arrived, so a send never says "not sent".
const AWAY = {
  send: ["Not confirmed", "Neyvia couldn't confirm this was sent. Your message is back in the box. Sending it again unchanged won't send it twice."],
  steer: ["Not confirmed", "Neyvia couldn't confirm this reached the agent. Your message is back in the box. Look at the chat before you send it again."],
  stop: ["Not stopped", "Stop didn't reach your PC. Press Stop again when it is back."],
  answer: ["Not answered", "Your answer didn't reach your PC. Pick it again."],
  typed_answer: ["Not answered", "Your answer didn't reach your PC. It is still in the box, so you can send it again."],
};
/** The notice of an action that failed because the PC was away; null for every other failure. `away`: gone once it is back. */
export const awayNotice = (error, action) => (error?.code === "network" && AWAY[action]
  ? { code: "network", title: AWAY[action][0], message: AWAY[action][1], cause: error.message, away: true } : null);

/** A notice's own words, unless the browser wrote them. */
// The PC's inner wording: a check's name ("Contract files.trash-recoverable: …") or a command's ("tasks_create_command").
const INNER_WORDS = /\bContract\s+[\w.-]+:|\b[a-z]+_[a-z_]+_command\b|Traceback \(most recent/;
// An exception as the service or the browser names it ("KeyError: seq", "[Errno 28] …", "sqlite3.OperationalError: …",
// "Load failed"): the sentence for its kind, with the raw text left to Details.
const RAW_ERROR = /(?:^|[\s.])[A-Z]\w*(?:Error|Exception)\b\s*(?::|$)|\[(?:Errno|WinError) -?\d+\]|^(?:Load failed|Failed to fetch|fetch failed|NetworkError\b.*)\.?$/;
export const noticeWords = text => {
  const said = String(text || "");
  return RAW_ERROR.test(said) ? presentError(said).sentence : BROWSER_WORDS.test(said) || INNER_WORDS.test(said) ? COPY.crash[1] : text;
};

// "Claude Code CLI (`claude`) was not found on PATH.", "The Codex CLI was not found.": an agent nobody set up on this PC yet,
// not a lost file. Only programs Connections can set up; any other missing program keeps its own sentence.
const AGENT_MISSING = [/\b(Claude Code|Codex|OpenCode|OpenClaw|Hermes|Cursor|GitHub)(?: Agent)?(?: CLI(?: \([^)]*\))? (?:was not found|isn't installed)|(?: CLI(?: \([^)]*\))?)? is not installed)/, /(?:^|: )([^:]{2,40}?) CLI \(`[\w-]+`\) was not found/];
const missingAgent = error => { const text = typeof error === "string" ? error : String(error?.message || ""); return AGENT_MISSING.map(pattern => pattern.exec(text)?.[1]).find(Boolean) || ""; };
// "[Errno 2] No such file or directory: 'npm'": a bare name is a program the PC tried to start, not a file somebody lost.
const PROGRAMS = { npm: "Node.js", npx: "Node.js", node: "Node.js", git: "Git", ffmpeg: "FFmpeg", ffprobe: "FFmpeg", python: "Python", python3: "Python", xcodebuild: "Xcode", xcrun: "Xcode" };
const missingProgram = text => { const name = /No such file or directory: ["']([\w+-]+)(?:\.exe)?["']/.exec(text)?.[1]; return name ? PROGRAMS[name.toLowerCase()] || name : ""; };
// "path does not exist: /bin/lss". Not "model X does not exist", which is a provider's answer.
const NO_SUCH_PATH = /\b(?:path|file|folder|directory)\b(?:\s+\S+){0,2}\s+does(?: not|n't) exist/;

// Refusals a person can act on whose own text carries a path or an example with dots: the same reason in plain words.
// The service's answer to another person's account; not a failure, and nothing in Settings changes it.
const OWNERS_ONLY = /^(?:Only the owner of this PC can (?:do that|change settings)\.|Only the PC owner(?:'s Neyvia account can run agents| may access integrated browser state)|The PC owner's account is required)/;

const SAID_AGAIN = [[/folder is not empty\b/i, "That folder already has files in it. Choose another one."],
  [/reverse-domain bundle identifier/i, "Its id at Apple should look like com.yourname.yourapp."]];

export function presentError(error, { kind } = {}) {
  kind ||= COPY[error?.kind] ? error.kind : undefined;
  const details = errorDetails(error);
  const status = Number(error?.status || error?.response?.status || 0);
  const raw = `${error?.kind || ""} ${error?.code || ""} ${typeof error?.message === "string" ? error.message : ""} ${details}`.toLowerCase();
  const owners = OWNERS_ONLY.test(typeof error === "string" ? error : String(error?.message || error?.error || ""));
  const agent = missingAgent(error), program = missingProgram(details), said = SAID_AGAIN.find(([pattern]) => pattern.test(details))?.[1] || "";
  if (!COPY[kind]) {
    kind = owners ? "permission" : agent || program ? "not_installed" : said ? "invalid"
      : /credential (is )?(missing|unavailable)|\bno (\w+ )?api key\b|api key is (missing|not set)/.test(raw) ? "not_connected"
      : /app window closed|window_closed/.test(raw) ? "closed"
      : /enospc|disk.{0,12}full|no space left/.test(raw) ? "disk_full"
      // connected_device_bridge.py refuses a send or handoff step here while another device owns the chat (409).
      : /ownership_conflict|ownership_epoch|another device owns this chat|handoff is frozen|older ownership epoch/.test(raw) ? "device_control"
      : status === 401 || /signed.?out|unauthenticated|login_required|auth_required|expired.{0,12}(login|session|token)|sign in/.test(raw) ? "signed_out"
      // 529 is the provider's own "too busy right now": waiting is all it needs, a change in settings would not help.
      : status === 529 || /overloaded|\bat capacity\b|server is busy/.test(raw) ? "busy"
      : /quota|insufficient_quota|allowance|credit balance|billing limit/.test(raw) ? "quota"
      : status === 429 || /rate.?limit|too many requests|capacity.*wait/.test(raw) ? "rate_limit"
      // "Unsupported … permission mode" is a setting the PC did not know, not a person without access.
      : status === 403 || /permission(?!\s+modes?\b)|eacces|eperm|access denied|forbidden/.test(raw) ? "permission"
      : status === 404 || /enoent|not.found(?! on path)|no such file/.test(raw) || NO_SUCH_PATH.test(raw) ? "not_found"
      : /timeout|timed.out|deadline|aborterror/.test(raw) ? "timeout"
      : /network|failed to fetch|fetch failed|service.*(reach|offline)|connection.refused|econnrefused|err_connection|load failed|pc.*didn.t answer|may be restarting/.test(raw) ? "offline"
      : /provider.*unavailable|model.*(unavailable|not available|not supported)|runtime_unavailable|service_unavailable/.test(raw) || status === 503 ? "unavailable"
      : status === 400 || status === 422 || /invalid|validation|bad.request|required field|must (enter|choose|select)/.test(raw) ? "invalid"
      : /interrupted|cancelled|canceled|stop_unconfirmed/.test(raw) ? "interrupted" : "crash";
  }
  let [title, canned, action, tone] = COPY[kind];
  if (kind === "not_installed" && agent) { title = `${agent} is not set up yet`; canned = `It is not on this PC yet. Set it up, then try again.`; }
  // Connections cannot install these, so the notice offers no "Set it up".
  else if (kind === "not_installed" && program) { canned = `This needs ${program}, which is not on this PC yet. Install it, then try again.`; action = "Try again"; }
  if (owners) { title = "This is for the owner of this PC"; canned = "You can read the chats here. Only the owner can run agents or change things."; action = "Copy details"; }
  // These two are written for the person; the service's sentence for them names a variable or an install command.
  const sentence = (owners || kind === "not_connected" || kind === "not_installed" ? "" : said || plainSentence(error)) || canned;
  return checkedProofsEModel("errors.present", [error, { kind }], { kind, title, sentence, action, tone, details });
}

/** True for a failure that only connecting or setting something up can end: trying again gives the same answer. */
export const needsConnecting = error => Boolean(error) && ["not_connected", "not_installed"].includes(presentError(error).kind);
