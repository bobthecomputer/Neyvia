// Claims about how a plain-English command is read, checked before the launcher shows or runs it.
import { ModelContractError } from "./nxModelContracts.js";
import { searchLauncher } from "./nxLauncherModel.js";
import { SETTINGS_BY_ID } from "./nxSettingsIndex.js";

const fold = text => String(text || "").toLowerCase().normalize("NFKD").replace(/[̀-ͯ]/g, "").replace(/[^a-z0-9]+/g, " ").trim();
const working = chat => chat?.status === "working";

const ensure = (id, okay) => { if (!okay) throw new ModelContractError(id); };
const CARDS = ["claude-code", "codex", "opencode", "kimi-code", "gptme", "hermes", "openclaw", "grok-build", "cursor", "prime-agent", "pi", "deepseek-harness", "antigravity", "rook", "wallbreaker", "github", "api-keys", "local-models"];
const isCard = card => CARDS.includes(card) || /^key-[a-z-]+$/.test(card); // one card per key provider
const VERBS = ["connect", "renew", "key", "test", "signout", "show"];

export function checkCommand(query, sources, result) {
  const id = "proofs-e.shell.understandCommand";
  const { connections = [], ...launcher } = sources || {};
  const intents = result?.intents;
  ensure(id, Array.isArray(intents) && intents.length <= 5 && new Set(intents.map(intent => intent.key)).size === intents.length);
  ensure(id, intents.every((intent, index) => intent.rank > 0 && intent.rank <= 1 && (index === 0 || intents[index - 1].rank >= intent.rank)));
  if (!String(query || "").trim()) ensure(id, intents.length === 0 && result.confident === false);
  for (const intent of intents) {
    const payload = intent.payload || {};
    if (payload.type === "connection") {
      ensure(id, isCard(payload.card) && VERBS.includes(payload.verb) && intent.place === "here");
      // OpenCode Go is renewed by pasting the key in Neyvia (checked before it is saved), never by a terminal from the bar.
      if (payload.target === "opencode-go") ensure(id, payload.card === "opencode" && (["signout", "test"].includes(payload.verb) ? payload.keys === null : payload.keys === "opencode-go"));
      else ensure(id, payload.keys === null || (payload.card === "api-keys" && payload.keys === true) || payload.card === `key-${payload.keys}`);
      if (payload.verb === "signout" || payload.verb === "test") ensure(id, payload.keys === null);
      const card = connections.find(row => row.id === payload.card);
      if (card?.label && payload.target !== "opencode-go") ensure(id, intent.title.includes(card.label) || card.label === "API keys" || card.label === "Local models");
    } else if (payload.type === "launch") {
      const term = intent.key.replace(/^launch:/, "");
      // A screen, app, chat or project is only offered when the launcher's own search offers it.
      ensure(id, term === "action:settings" || searchLauncher(result.rest.replace(/\s+(?:chat|chats|conversation|session)$/, ""), launcher, 4).some(row => row.key === term && !row.disabled && JSON.stringify(row.payload) === JSON.stringify(payload.result)));
    } else if (payload.type === "setting") ensure(id, Boolean(SETTINGS_BY_ID[payload.id]));
    else if (payload.type === "chat") {
      // A chat is only offered when it exists and shares a said word with its title or project.
      const chat = (launcher.chats || []).find(row => row.id === payload.id);
      const said = fold(result.rest).split(" ");
      ensure(id, Boolean(chat) && fold(`${chat.title} ${chat.project}`).split(" ").some(word => word.length > 1 && said.some(term => term.length > 1 && word.startsWith(term))));
    } else ensure(id, ["connections", "chats"].includes(payload.type) && intent.place === "here");
  }
  // Equally good chats keep Paul's order: working ones first, then the latest reply.
  const chats = intents.filter(intent => intent.payload.type === "chat").map(intent => ({ rank: intent.rank, chat: (launcher.chats || []).find(row => row.id === intent.payload.id) }));
  for (let index = 1; index < chats.length; index++) {
    const [a, b] = [chats[index - 1], chats[index]];
    if (a.rank === b.rank) ensure(id, working(a.chat) || !working(b.chat) && String(a.chat.updated_at || "") >= String(b.chat.updated_at || ""));
  }
  const [top, next] = intents;
  // Dictation runs the best reading only when it is clear, and never a sign-out (that always asks on the card).
  if (result.confident) ensure(id, Boolean(top) && top.rank >= 0.9 && (!next || top.rank - next.rank >= 0.08) && top.payload.verb !== "signout");
  return result;
}
