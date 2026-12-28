// The first run's one tap: words chosen in setup are sent by the new chat itself, through the same checks as a message
// typed there (folder, access, agent). They wait here until that screen takes them. Contract: onboarding.first-result.

/** Three asks that each end in a file, small enough to be done in about a minute. */
export const FIRST_ASKS = [
  { id: "packing", title: "A packing list", text: "Make a one-page packing list for a weekend away. Save it as a file." },
  { id: "card", title: "A birthday card", text: "Make a birthday card as one web page, with a short warm message. Save it as a file." },
  { id: "dinners", title: "A week of dinners", text: "Plan five easy dinners with one shopping list, on one page. Save it as a file." },
];

/** The connected agent a new chat should start on when the person has not chosen one; "" leaves Neyvia's own default. */
export const firstAgent = ready => ["claude-code", "codex"].find(id => (ready || []).includes(id)) || "";

let pending = "";
export function askToSend(text) { pending = text; window.dispatchEvent(new Event("nx:send-new")); }
export const takeSend = () => { const text = pending; pending = ""; return text; };
