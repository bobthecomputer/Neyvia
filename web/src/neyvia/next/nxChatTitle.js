// A chat's short name. A chat without a name of its own carries its first message as its title, often a hundred
// dictated characters. Here it reads as a name: the openings people say aloud go, the first thing asked stays, and it
// ends on a whole word. The full title stays in the tooltip.
const LIMIT = 68;
// Which app ran it: its mark is already beside the name.
const APP = /^(?:codex (?:cli|app)|claude (?:code|app)|opencode|neyvia) \u00b7 (?=\S)/i;
const OPENINGS = /^(?:(?:okay|ok|so|well|hey|hi|hello|yeah|yes|right|alright|basically|now|and|but|also|um|uh|please|actually|anyway)\b[\s,.!:-]*|(?:can|could|would) you (?:please )?(?:just )?|i (?:would|'d) (?:like|want) (?:you )?to |i want you to |i need you to |you (?:are|'re) going to |we (?:are|'re) (?:going to|gonna) |let's |let us |go ahead and )/i;
const TRAILING = /[\s,;:.\u2013\u2014-]*(?:\s(?:a|an|the|and|or|but|so|to|of|in|on|at|for|with|from|by|is|are|was|be|it|its|that|this|which|because|as|if|when|you|we|i|my|your|our|not|also|just|then|than|into|about))*[\s,;:.\u2013\u2014-]*$/i;
const seen = new Map();

function shorten(text, limit) {
  let rest = text;
  for (let turns = 0; turns < 5; turns++) {
    const next = rest.replace(OPENINGS, "");
    if (next === rest || next.trim().length < 12) break;
    rest = next.trimStart();
  }
  const sentence = rest.match(/^.{12,}?[.!?](?=\s|$)/)?.[0].replace(/[.!]$/, "") || rest;
  let name = sentence;
  if (name.length > limit) {
    const clause = name.slice(0, limit + 1).match(/^.{18,}(?=[,;:(]\s|\s[\u2013\u2014-]\s|,\s)/)?.[0];
    name = clause || name.slice(0, limit + 1).replace(/\s+\S*$/, "");
    name = `${name.replace(TRAILING, "")}\u2026`;
  }
  return name[0].toUpperCase() + name.slice(1);
}

export function shortTitle(title, limit = LIMIT) {
  const text = String(title || "").replace(/\s+/g, " ").trim().replace(APP, "");
  if (text.length <= limit) return text;
  const key = `${limit}:${text}`;
  let short = seen.get(key);
  if (!short) {
    if (seen.size > 500) seen.clear();
    short = shorten(text, limit);
    seen.set(key, short);
  }
  return short;
}
