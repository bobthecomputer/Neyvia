// Plain-language reading of one connection card (pure, so the wording is checkable).

// Keep the plan sign-ins in sight when a different provider is already connected.
export function groupSignins(cards) {
  const visible = [], others = [];
  for (const card of cards) {
    const plan = ["claude-code", "codex", "antigravity"].includes(card.id);
    (plan ? visible : others).push(card);
  }
  return { visible, others };
}

export function needsGoogleSetup(card) {
  const setup = card.google?.setup;
  return card.id === "key-gemini" && card.google?.via !== "google" && !setup?.ready && !setup?.found;
}

const STEP = {
  start: "Starting a tiny chat",
  "tool call": "Reading a file with its tool",
  answer: "Checking the answer",
  compact: "Compacting the chat",
  "after compaction": "Asking again after compaction",
  error: "Test stopped",
};
export function describeStep(step) { return STEP[step] || "Working"; }

/** A row button's full name, for a list of buttons and for voice control: its own words first, then the row it belongs to. */
export function buttonName(words, title) {
  if (!title || String(words).includes(title)) return undefined;
  return `${words}${/^(Connect|Install|Set up)$/.test(words) ? "" : " for"} ${title}`;
}

/** What the button on a row that was never looked at does; "" leaves it to the PC's own sentence. */
function firstStep(card) {
  if (String(card.id).startsWith("key-")) return `Press Add key. Neyvia first looks for one on this PC, then you can ${card.fix?.kind === "provider" ? "sign in or paste yours" : "paste yours"}.`;
  return "";
}

/** The receipt only counts for a card that is still connected. */
export function mergeProof(card) {
  const proof = card?.proof;
  if (!["connected", "configured"].includes(card?.state) || !proof?.binding || !proof.at) return null;
  const age = Date.now() - Date.parse(proof.at);
  const binding = { id: card.id, version: card.version, route: card.route, accountIdentity: card.accountIdentity ?? null,
    observation: card.accountIdentity ? null : card.authObservedAt };
  return age >= 0 && age <= 300000 && Object.keys(binding).every(key => JSON.stringify(proof.binding[key]) === JSON.stringify(binding[key])) ? proof : null;
}

/** The sign-in a row has something to say about: one the person stopped is as if it never was. */
export const signinOf = card => card.signin && card.signin.state !== "cancelled" ? card.signin : null;

export function connectionTone(card, proving, waiting, proof = null) {
  if (waiting && card.signin?.state !== "starting") return "gold";
  if (proving || waiting || card.state === "checking" || card.state === "installing") return "live";
  if (card.signin?.state === "failed") return "red";
  if (card.signin?.state === "expired" && card.state !== "connected") return "gold";
  // A real test chat is the strongest answer: it outranks what the sign-in status says.
  if (proof) return proof.ok ? "green" : "red";
  if (card.state === "connected") return "green";
  if (card.state === "needs-signin") return "gold";
  if (card.state === "broken") return "red";
  return "idle";
}

const STATE_WORD = { unchecked: "Not connected yet", checking: "Checking", installing: "Installing…", connected: "Signed in", configured: "Not tested yet", "needs-signin": "Not connected", "not-installed": "Not installed", broken: "Not working" };

function failureReason(proof) {
  const bad = (proof.steps || []).find(step => !step.ok);
  return bad ? plainFailure(bad.detail) || `The test stopped at "${describeStep(bad.step).toLowerCase()}": ${bad.detail}` : "The last test did not pass.";
}

/** The provider's own refusal, said as what to do about it; "" when the words are not recognised. */
export function plainFailure(detail = "") {
  const text = String(detail);
  if (/api key has expired|key (has )?expired/i.test(text)) return `The provider says the key it used has expired. Make a new key with the provider and connect again. (${text.replace(/^.*?failed:\s*/, "").slice(0, 160)})`;
  if (/insufficient (balance|credits?)|add more using|out of credits?/i.test(text)) return "The account it used has no credit left. Top it up with the provider, or pick a model from another account.";
  if (/token refresh failed|\b401\b|unauthori[sz]ed|not (signed|logged) in/i.test(text)) return "Its sign-in has run out. Press Connect to sign in again.";
  return "";
}

/**
 * What "Sign out" / "Forget a key" does on this card, in plain words, or null when the card offers nothing.
 * kind: hidden (the program's own sign-out, run quietly), terminal (its own sign-out opens in a terminal),
 * forget (Neyvia deletes keys it saved), keys (no sign-in of its own: points to the API keys card),
 * none (nothing Neyvia can sign out: only the explanation is shown in the details).
 */
export function signoutOffer(card) {
  const offer = ["connected", "configured"].includes(card?.state) ? card.signout : null;
  if (!offer?.explain) return null;
  const confirm = { hidden: offer.label || "Sign out", terminal: "Open sign-out", keys: "Go to API keys", forget: null, none: null }[offer.kind];
  const keys = offer.kind === "forget" ? (card.keys || []).map(row => ({
    ...row, note: row.saved ? `Forget the ${row.label} key Neyvia saved` : `${row.label}: from this PC's environment or another app. Neyvia can't remove it; remove it there.`,
  })) : [];
  // "then needs Sign in again": the PC writes the button's name where a sentence needs a noun.
  return { kind: offer.kind, label: offer.label || "Sign out", explain: offer.explain.replace(/\bneeds Sign in again\b/g, "needs a new sign-in"), confirm, keys, command: offer.command || "" };
}

/** One provider key card (kind "key"): what the provider's own free check said, in a word. */
export function keyWord(card) {
  if (card.state === "connected") return card.paste ? "Working" : "Signed in";
  if (card.state === "configured") return card.check ? "Not checked just now" : `In ${otherApp(card)}`;
  if (card.state === "needs-signin") return { expired: "Expired", refused: "Not accepted" }[card.check?.verdict] || "Not signed in";
  if (card.state === "not-installed") return card.paste ? "Not set up" : "Not installed";
  return STATE_WORD[card.state] || "Unknown";
}

// The app a key was found in, when Neyvia itself does not hold it ("OpenCode's own store" -> "OpenCode").
function otherApp(card) {
  const label = String((card.sources || []).find(row => !row.used)?.label || "another app");
  return label.replace(/'s? (own )?store$/, "").replace(/ sign-in$/, "").replace(/^This PC's environment$/, "this PC's environment");
}

// Most-used providers first when several are in the same state; anything not listed follows in its own order.
const KEY_POPULARITY = ["openai", "anthropic", "gemini", "openrouter", "deepseek", "xai", "mistral", "opencode-go", "qwen", "zai",
  "kimi-code", "minimax", "groq", "together", "fireworks", "cerebras", "meta", "mimo"];

/** Where a key card goes in the list: working first, then keys found but not yet used, then keys that need a fix, then the rest. */
export function keyRank(card) {
  if (card.state === "connected") return 0;
  if (card.state === "configured") return card.check ? 1 : 2;
  if (card.state === "needs-signin" || card.state === "broken") return 3;
  if (card.state === "checking") return 4;
  return 5;
}

/** Provider key cards in a sensible order: what works, what is there, what needs a fix, then every other provider by popularity. */
export function orderKeyCards(cards) {
  const popularity = card => { const at = KEY_POPULARITY.indexOf(card.provider || String(card.id || "").replace(/^key-/, "")); return at === -1 ? KEY_POPULARITY.length : at; };
  return [...(cards || [])].map((card, index) => ({ card, index }))
    .sort((a, b) => keyRank(a.card) - keyRank(b.card) || popularity(a.card) - popularity(b.card) || a.index - b.index)
    .map(row => row.card);
}

export function connectionHeadline(card, proof, waiting, proving) {
  if (proving) return { state: "Testing", why: "Running one tiny chat that has to use a tool. This takes under a minute." };
  if (waiting && card.kind === "local") return { state: "Starting", why: "Starting your local model server. This card updates when it answers." };
  if (waiting) return { state: card.signin?.state === "starting" ? "Preparing sign-in" : "Waiting for you", why: "Finish on the provider's own sign-in page. This card updates automatically." };
  if (card.state !== "connected" && ["failed", "expired"].includes(card.signin?.state)) return {
    state: { failed: "Sign-in needs another try", expired: "Sign-in expired" }[card.signin.state],
    why: card.kind === "key" ? card.why : "Press Connect when you are ready to sign in again.",
  };
  if (card.state === "checking") return { state: "Checking", why: "Looking at this one…" };
  if (card.kind === "key") return { state: keyWord(card), why: card.why };
  if (["connected", "configured"].includes(card.state)) {
    const identity = card.accountIdentity ? "" : " Account identity unknown.";
    const tested = proof?.at ? ` Tested ${new Date(proof.at).toLocaleString("en-GB")} via ${proof.route || "unknown route"}.` : "";
    const word = card.kind === "local" ? "Running" : card.kind === "keys" || card.id === "gptme" ? "Set up" : STATE_WORD[card.state];
    if (proof?.ok) return { state: "Connected", why: `It answered a real test chat using a tool.${tested}${identity}` };
    if (proof && !proof.ok) return { state: "Not working", why: failureReason(proof) };
    // A signed-in agent app in plain words: the CLI's own status line ("`claude auth status` confirmed login") stays in the details.
    const signedIn = card.kind === "harness" && card.state === "connected"
      ? `Signed in on this PC${card.accountIdentity ? ` as ${card.accountIdentity}` : ""}.` : card.why;
    return { state: word, why: card.provable ? `${signedIn}${card.proofNote ? ` ${card.proofNote}` : card.proof ? " The last test is out of date: press Test it to run it again." : card.state === "configured" ? " Press Connect: Neyvia runs one tiny chat to make sure it really works." : card.state === "connected" ? " Press Test it to send one tiny real message and check that replies work." : ""}` : signedIn };
  }
  return { state: STATE_WORD[card.state] || "Unknown", why: card.state === "unchecked" ? firstStep(card) || card.why : card.why };
}
