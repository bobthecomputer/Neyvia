import rules from '../../../../src/grant_agent/summary_rules.json' with { type: 'json' };
const patterns = Object.fromEntries(['unfinished', 'needsYou', 'blocked', 'eventCode', 'claimsDone', 'evidence', 'notChecked'].map(key => [key, rules[key].map(pattern => new RegExp(pattern, 'i'))]));
export const NEEDS_YOU = rules.labels.needsYou;
const event = new RegExp(rules.eventLine, 'i');
const nonFailures = rules.nonFailures.map(pattern => new RegExp(pattern, 'gi'));
// The same message is read by every rule below, for every chat, on each render: cleaning it once per text (not once per
// pattern): these rules were ~1.4 s of a long-chat open in the 2 Nov profile. Bounded; results are pure.
const cleanedTexts = new Map();
export function reportText(text) {
  const key = String(text || '').slice(0, 4096);  // all a rule ever reads
  const known = cleanedTexts.get(key);
  if (known !== undefined) return known;
  if (cleanedTexts.size >= 800) cleanedTexts.clear();
  const value = cleanReport(key);
  cleanedTexts.set(key, value);
  return value;
}
function cleanReport(text) {
  const cleaned = String(text || '').slice(0, 4096).replace(/’/g, "'").replace(/```[\s\S]*?```|`[^`]*`|"[^"\n]*"|“[^”\n]*”/g, '').replace(/[*_#>]/g, '').trim();
  // Match Python: exclude negated failure spans without hiding later failures.
  return nonFailures.reduce((value, pattern) => value.replace(pattern, ''), cleaned);
}
export const unfinished = text => needsYou(text) || blocked(text) || patterns.unfinished.some(pattern => pattern.test(reportText(text)));
export const needsYou = text => patterns.needsYou.some(pattern => pattern.test(reportText(text)));
export const blocked = text => patterns.blocked.some(pattern => pattern.test(reportText(text)));
// The label rules read each chat's latest report on every sidebar render: one answer per text (bounded, pure).
const byText = fn => { const kept = new Map(); return text => { const key = String(text || '').slice(0, 4096); if (kept.has(key)) return kept.get(key); if (kept.size >= 800) kept.clear(); const value = fn(key); kept.set(key, value); return value; }; };
export const storyLabel = byText(text => needsYou(text) ? rules.labels.needsYou : blocked(text) ? rules.labels.blocked : null);
export const claimsDone = text => patterns.claimsDone.some(pattern => pattern.test(reportText(text)));
const sentences = text => reportText(text).split(/(?<=[.!?])\s+|\n+/).map(s => s.trim()).filter(Boolean);
const saysNotChecked = text => patterns.notChecked.some(pattern => pattern.test(text));
const showsEvidence = text => patterns.evidence.some(pattern => pattern.test(text));
// Python twin: summary_meaning.proof. A report that says it is done must also say what was run or looked at.
export const unproven = text => claimsDone(text) && !sentences(text).some(s => saysNotChecked(s)) && !sentences(text).some(s => showsEvidence(s) && !saysNotChecked(s));
export const endedLabel = byText(text => rules.labels[needsYou(text) ? 'needsYou' : unfinished(text) ? 'unfinished' : unproven(text) ? 'unproven' : 'ended']);
export function discoveryLine(line) {
  const text = String(line).trim().slice(0, 1200), match = text.match(event);
  return match && !patterns.eventCode.some(pattern => pattern.test(match[1])) ? text : '';
}
