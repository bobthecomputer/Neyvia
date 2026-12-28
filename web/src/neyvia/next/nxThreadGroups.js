import { isMissionProposal, isSubAgentSpawn } from "./nxSubAgentModel.js";
import { isNeedsCall } from "./nxNeedsModel.js";
import { isTeamStart } from "./nxTeamApi.js";

// Everything between two messages is one line of steps (NxThread ToolGroup): calls, changes, the thinking around them and
// what the agent said it needed. Sub-agents a call started are never folded away: consecutive spawns become one "agents"
// block of live rows (NxSubAgents), and a proposed orchestration (mission.create) one "orchestration" block
// (NxOrchestraConfirm).
export function groupItems(items, level, unreadId = null) {
  const joins = item => item.kind === "tool" || item.kind === "diff";
  const blocks = [];
  for (const item of items) {
    const last = blocks.at(-1);
    // An agent's orchestration proposal (mission.create) is its own confirm card, then its live view.
    // A live team (neyvia.team.start) is its own card: roles, newest captures, notes bound to frames.
    if (isTeamStart(item)) blocks.push({ type: "team", key: `team:${item.id}`, item });
    else if (isMissionProposal(item)) blocks.push({ type: "orchestration", key: `orchestration:${item.id}`, item });
    else if (isSubAgentSpawn(item)) {
      if (last?.type === "agents") last.items.push(item);
      else blocks.push({ type: "agents", key: `agents:${item.id}`, items: [item] });
    } else if (item.kind === 'reasoning' && last?.type === 'tools' && item.id !== unreadId) last.items.push(item);
    else if (joins(item) && /^reasoning/.test(last?.type) && item.id !== unreadId) {
      blocks[blocks.length - 1] = { type: 'tools', key: last.key, items: [...(last.items || [last.item]), item] };
    } else if (item.kind === 'reasoning' && item.id !== unreadId && (last?.type === 'reasoning' || last?.type === 'reasoning-group')) {
      if (last.type === 'reasoning') {
        last.type = 'reasoning-group'; last.items = [last.item]; delete last.item;
      }
      last.items.push(item);
    } else if (joins(item) && last?.type === "tools" && item.id !== unreadId) last.items.push(item);
    else if (joins(item)) blocks.push({ type: "tools", key: item.id, items: [item] });
    else blocks.push({ type: item.kind, key: item.id, item });
  }
  // A step on its own keeps its own row: a change reads as a change, the needs call (plan 41) as its chips.
  return blocks.map(block => {
    const only = block.type === "tools" && block.items.length === 1 ? block.items[0] : null;
    if (only && isNeedsCall(only)) return { type: "needs", key: block.key, item: only };
    return only && only.kind !== "tool" ? { type: only.kind, key: block.key, item: only } : block;
  });
}
