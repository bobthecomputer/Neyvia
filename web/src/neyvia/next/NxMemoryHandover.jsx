import { Brain } from "lucide-react";
import { DisclosureSummary } from "./NxDisclosure.jsx";
import { Icon } from "./nxPrimitives.jsx";
import "./nxMemoryHandover.css";

/** Who said a line and when, in plain words. A stated rule was written down by an agent or atlas, so it is never
 *  presented as words the person said (said_memory.py on the host builds the same wording for the agent). */
export function saidOrigin(line) {
  const when = line.day ? `, ${line.day}` : "";
  if (line.lesson) return `summary of a correction${when}`;
  const where = line.via ? `, ${line.via}` : "";
  return line.said ? `said by you${when}${where}` : `a rule you set${when}${where}`;
}

const PROVIDERS = { claude: "Claude", codex: "Codex", "opencode-go": "OpenCode", gemini: "Gemini", antigravity: "Gemini" };
export const isProjectLesson = row => row?.kind === "pitfall" &&
  (row.provenance?.kind === "chat_capture" || row.provenance?.origin?.kind === "chat_capture");
const shortDay = value => value && Number.isFinite(Date.parse(value))
  ? new Date(value).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" }) : "";

/** A Memory panel row as the said line new chats are handed, or null when it is not the person's own words or may not
 *  reach an agent. The same rules as said_memory.memory_line on the host: a captured quote, or a line the person
 *  wrote (Memory panel, /remember --share); agent-written, derived and local-only memories never count. */
export function memorySaidLine(row) {
  if (isProjectLesson(row)) return null;
  if (!row || row.status !== "active" || row.exportPolicy !== "provider" || !["preference", "fact", "pitfall", "decision"].includes(row.kind)) return null;
  if (row.expiresAt && row.expiresAt <= new Date().toISOString()) return null;
  const source = row.provenance?.kind, evidence = row.captureEvidence;
  if (source === "chat_capture" && evidence?.quote) {
    const provider = PROVIDERS[evidence.provider];
    return { words: evidence.quote, said: true, day: shortDay(evidence.at), via: provider ? `in a ${provider} chat` : "in a chat" };
  }
  if (["user_action", "user_turn"].includes(source) && row.confidence?.basis === "explicit-user" && row.content?.trim())
    return { words: row.content, said: true, day: shortDay(row.observedAt || row.updatedAt), via: source === "user_action" ? "in Memory" : "in a chat" };
  return null;
}

/** One quiet row at the start of a turn: the person's own remembered words this chat was just given
 *  ("From your memory"), or the words a finished turn just kept ("Saved to your memory"). One line, expandable. */
export function NxMemoryHandover({ data }) {
  const lines = Array.isArray(data?.lines) ? data.lines.filter(line => line && typeof line.words === "string" && line.words) : [];
  if (!lines.length) return null;
  const [lead] = lines;
  const words = line => line.lesson ? <span>{line.words}</span> : <q>{line.words}</q>;
  const label = data.saved ? "Saved to your memory" : "From your memory";
  const more = lines.length > 1 ? ` · ${lines.length - 1} more` : "";
  return <details className="nx-memory-handover" data-memory-handover={data.saved ? "saved" : "handed"} aria-label={label}>
    <DisclosureSummary>
      <Icon as={Brain} size={13} />
      <span className="nx-memory-handover-line"><span className="nx-memory-handover-label">{label}:</span>{" "}
        {words(lead)}<span className="nx-memory-handover-meta"> · {saidOrigin(lead)}{more}</span></span>
    </DisclosureSummary>
    <div className="nx-memory-handover-body">
      <ul>{lines.map(line => <li key={line.key || line.id}>{words(line)}<small>{saidOrigin(line)}</small></li>)}</ul>
      <p>{lines.some(line => line.lesson)
        ? "Project lessons appear when their subject matches. You can edit or forget them in Memory."
        : data.saved
        ? "New chats in this project get this as your words, whichever AI runs them. Edit or forget it in Memory."
        : "This chat's AI was given these as your words. Edit or forget a line in Memory; text already sent can't be taken back."}</p>
    </div>
  </details>;
}
