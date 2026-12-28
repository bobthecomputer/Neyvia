// Pure helpers for the Idea Atlas panel: where a row sits in each view, its neighbours, plain labels.

export const VIEW_COPY = {
  similar: {
    title: "Similar games close",
    caption: "Position comes from each game's tags, mechanics and description. Numbered circles are empty spots next to proven games.",
  },
  ease: {
    title: "Easy to start × deep to master",
    axes: { x: { low: "hard to start", high: "easy to start" }, y: { low: "shallow", high: "deep to master" } },
    caption: "Games sit by their hand tags (1-5). Tested ideas sit by their measured playtest scores. Top right is the place to aim for.",
  },
};

const LABELS = {
  easyToStart: "Easy to start", deepToMaster: "Deep to master", variety: "Variety of play",
  understandingLoop: "Understanding pays off", mobileFit: "Fits mobile", manySolutions: "Many ways to win",
  movesThatMatter: "Moves that matter", chronosBridge: "Teaches real skills", solvable: "Every level can be finished",
  overall: "Overall",
};

export function scoreOrder(key) {
  const index = Object.keys(LABELS).indexOf(key);
  return index < 0 ? 99 : index;
}

export function scoreLabel(key) {
  return LABELS[key] || key.replace(/([A-Z])/g, " $1").replace(/^./, c => c.toUpperCase());
}

function jitter(id, salt) {
  let h = 2166136261;
  for (const ch of `${id}:${salt}`) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
  return ((h >>> 0) % 1000) / 1000 - 0.5;
}

const clamp = v => Math.max(0.02, Math.min(0.98, v));

/** [x, y] in 0..1 (y up) for a map item or a tested candidate in the chosen view. */
export function atlasPoint(row, kind, view) {
  if (view === "ease") {
    if (kind === "candidate") {
      const s = row.judge?.scores || {};
      return [clamp(s.easyToStart ?? 0), clamp(s.deepToMaster ?? s.manySolutions ?? 0)];
    }
    return [clamp((row.onboarding - 1) / 4 + jitter(row.id, "x") * 0.09), clamp((row.depth - 1) / 4 + jitter(row.id, "y") * 0.09)];
  }
  return kind === "candidate" ? row.xy : [row.x, row.y];
}

/** The closest existing games to an item on the similarity map. */
export function atlasNeighbours(item, items, k = 5) {
  return items.filter(o => o.id !== item.id && o.kind === "existing")
    .map(o => ({ ...o, d: Math.hypot(o.x - item.x, o.y - item.y) }))
    .sort((a, b) => a.d - b.d).slice(0, k);
}

const OPEN_EXPLAIN = {
  what: "What an agent found around one question, sorted into areas, and what nobody has looked at yet.",
  map: "Goals are diamonds, things that already exist are dots, ideas are triangles. Hatched ground has not been looked at.",
  how: "The agent adds goals and what exists, the atlas shows goals nothing covers, empty spots next to proven work and blind spots, and pushes when the agent circles one spot. Ideas are placed, and copies are refused.",
  limits: "An idea only passes when the host reads a real result file itself. Without the semantic encoder the map compares wording only, so nearby is a hint, not proof.",
};

/** Shape an agent-made atlas (POST /api/ui/atlas op open) like a lab's state, so one panel draws both. */
export function fromOpenAtlas(o) {
  const best = new Set((o.bestPerSquare || []).map(row => row.id));
  const titles = new Map(o.map.items.map(item => [item.id, item.title]));
  // The goals an idea named itself (not the nearest goal by wording) are what its card should show.
  const ideas = (o.ideas || []).map(idea => ({ ...idea, servesTitles: (idea.serves || []).map(id => titles.get(id)).filter(Boolean) }));
  return {
    kind: "open", built: true, brief: "open", domains: o.domains, openAtlases: o.openAtlases, explain: OPEN_EXPLAIN,
    briefInfo: { title: o.atlas.title, question: o.atlas.question, test: "Ideas are judged from real evidence the host reads itself." },
    map: { grid: o.map.grid, axes: o.map.axes, items: o.map.items.map(item => ({ ...item, acclaim: Math.max(1, item.proven || 1) })) },
    targets: (o.emptySpots || []).map(spot => ({ ...spot, anchorTitles: spot.between, relevance: spot.closeToQuestion })),
    latest: ideas, archive: { cells: o.counts.squaresHeld, elites: ideas.filter(idea => best.has(idea.id)) },
    goals: o.goals || [], next: o.next || [], blind: o.blindSpots || [], counts: o.counts, encoder: { note: o.encoder }, provenance: "",
    regions: o.regions || [], awareness: o.awareness || null,
    people: o.forPeople || null,
    proposal: o.brief || null, openQuestions: o.openQuestions || [], toDecide: o.toDecide || [], wants: o.theyAlwaysWant || [],
  };
}

/** How an area of an agent-made atlas stands, in the words and tone the panel shows. */
export const AREA_STATE = {
  passed: { label: "Has a passed idea", tone: "pass" },
  ideas: { label: "Ideas, none tested yet", tone: "wait" },
  "not looked at": { label: "Not looked at", tone: "fog" },
};

/** Width share of each area on the coverage strip: by how much already exists there, never thinner than a sliver. */
export function areaShares(areas) {
  const weights = (areas || []).map(a => Math.sqrt(Math.max(1, a.things)));
  const total = weights.reduce((sum, w) => sum + w, 0) || 1;
  return weights.map(w => Math.max(0.06, w / total));
}

/** What the panel says after a move was handed to the chat. */
export function sentNote(how) {
  return how === "sent" ? "Sent to the chat." : how === "drafted" ? "It is in the chat's box: send it when the agent is free." : "Open a chat beside this panel to send it.";
}

/** The four verdicts a brief can give, as a person reads them. */
export const VERDICT_COPY = {
  "build it": { label: "Good. Build it.", tone: "pass" },
  "good with changes": { label: "Good, with changes", tone: "pass" },
  rethink: { label: "Needs rethinking", tone: "wait" },
  drop: { label: "Not worth building as is", tone: "fog" },
};

/** The choices where the person picked something other than the agent's pick: [{question, from, to}]. */
export function briefChoices(brief, picks) {
  return (brief?.decisions || []).map((choice, index) => ({ question: choice.question, from: choice.pick, to: picks?.[index] || null }))
    .filter(row => row.to && !(row.from.toLowerCase().includes(row.to.toLowerCase()) && row.from.length <= row.to.length + 2));
}

/** The message the chat gets when the person sends their choices on a brief. */
export function choicesMessage(name, changed, note) {
  const lines = changed.map(row => `- ${row.question} I choose "${row.to}" (you picked: ${row.from}).`);
  const extra = String(note || "").trim();
  if (!lines.length && !extra) return `I agree with every pick in the brief "${name}". Go on to the next step it names.`;
  return [`About the brief "${name}":`, ...lines, ...(extra ? [extra] : []), "Rework the brief with these and show it again."].join("\n");
}
