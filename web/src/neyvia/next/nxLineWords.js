// Words for one line: what a chat is called, and what it did. A line starts at the start of a sentence and ends at the
// end of one (or of a word, with "…"); a name is short. Nothing here renames a chat: a name the person gave is never
// passed in. Python twins: connected_sessions/titles.py (tidy_title) and owner_update_text.py (whole_start, clip).

import { presentError } from './nxErrorModel.js';

const ABBREVIATION = /\b(?:e\.g|i\.e|vs|etc|approx|Dr|Mr|Ms|Mrs|St|Fig|No)\.$/i;
const sentenceEnd = /[.!?](?=["')\]”’]*(?:\s|$))["')\]”’]*/g;

/** Where the sentence that starts at `from` ends; -1 when it never does. A dot inside "e.g." or "48.2" ends nothing. */
function endOfSentence(text, from = 0) {
  sentenceEnd.lastIndex = from;
  for (let found = sentenceEnd.exec(text); found; found = sentenceEnd.exec(text)) {
    if (!ABBREVIATION.test(text.slice(from, found.index + 1))) return found.index + found[0].length;
  }
  return -1;
}

/** Cut at the last whole sentence that fits, else after the last whole word with "…". */
export function cutLine(text, limit = 200) {
  const line = String(text || '').trim();
  if (line.length <= limit) return line;
  let end = 0;
  for (let next = endOfSentence(line); next > 0 && next <= limit; next = endOfSentence(line, next)) end = next;
  if (end >= limit * 0.4) return line.slice(0, end).trim();
  const head = line.slice(0, limit), space = head.lastIndexOf(' ');
  return `${(space > 0 ? head.slice(0, space) : head).replace(/[\s,;:.(–—-]+$/, '')}…`;
}

export function firstSentence(text) {
  const line = String(text || '').trim(), end = endOfSentence(line);
  return end > 0 ? line.slice(0, end).trim() : line;
}

// A name may start small: npm, iPhone, nx-ui, app.js, v1.4.
const SMALL_NAME = /^(?:[a-z]+(?:[A-Z\d._/\\-]|:\\)|(?:npm|git|node|python|pip|cargo|ssh|curl)\b)/;
/** A report stored from the tail of a long answer can begin in the middle of a sentence, even of a word. Start at the
 *  next whole sentence; when there is none, the fragment says nothing. */
export function wholeStart(text) {
  const line = String(text || '').trim();
  if (!/^[a-z]/.test(line) || SMALL_NAME.test(line)) return line.replace(/^[\s,;:.)\]}]+/, '');
  const end = endOfSentence(line);
  return end > 0 ? wholeStart(line.slice(end)) : '';
}

const FILLER = [
  /^\[?(?:image|attachment|file) ?#?\d*\]?[:\s]+/i,
  /^(?:okay|ok|so|hey|hi|hello|now|well|please|alright|all right|right|also|um+|uh+|yeah|yes|basically|urgent|sorry|and|but)\b[\s,.:!-]*/i,
  /^(?:what i(?:'d| would)? (?:want|need|like)(?: you)?(?: to do)? is(?: for you)?(?: to)?|i(?:'d| would)? (?:just )?(?:want|need|like)(?: for)?(?: you)?(?: to)?|(?:can|could|would|will) you(?: please)?(?: just)?|i think (?:that )?(?:you|we) should|let(?:'s| us)|we (?:should|need to|have to)|you (?:should|need to|have to|must|will)|(?:your|the) (?:task|job|goal) is(?: to)?|go ahead and)\b[\s,:]*/i,
  /^you (?=(?:do|make|build|write|fix|check|run|add|create|find|read|keep)\b)/i,
  /^(?:title|task|goal|project):\s*/i,
];
const DANGLING = new Set('a an and as at be because but by can did do for from had has have he her his i if in into is it its my not of on or our over she so some than that the their them then there these they this those through to under until up was we were what when where which while who will with without you your'.split(' '));
const TITLE_CHARS = 60, TITLE_WORDS = 10;
const titles = new Map();

/** A first message used as a name ("Okay, so what I want you to do is find…") becomes a short name. A name that is
 *  already short stays exactly as it is. */
export function tidyTitle(value) {
  const raw = String(value || '').replace(/\s+/g, ' ').trim();
  if (titles.has(raw)) return titles.get(raw);
  if (titles.size > 3000) titles.clear();
  const name = shorten(raw);
  titles.set(raw, name);
  return name;
}

function shorten(raw) {
  const cut = /(?:…|\.\.\.)$/.test(raw);
  const message = cut || raw.length > 90 || /^https?:/i.test(raw) || FILLER.slice(0, 3).some(rule => rule.test(raw)) && raw.length > 40;
  // A name whose first letters were lost with the cut ("he trailer OpenCode replaces…").
  const start = raw.replace(/^he (?=[a-z]+ )/, 'The ');
  if (!message) return start;
  // A pasted address is not the name, unless it is all there is: then the repository or the site.
  const address = /\bhttps?:\/\/(?:www\.)?([^\s/]+)(\/\S*)?/gi;
  const site = /\bhttps?:\/\/(?:www\.)?([^\s/]+)(?:\/([\w.-]+\/[\w.-]+))?/i.exec(start);
  let text = start.replace(/(?:…|\.\.\.)$/, '').replace(address, ' ').replace(/["“”`*#]/g, '').replace(/\s+/g, ' ').trim();
  for (let before = ''; before !== text;) { before = text; for (const rule of FILLER) text = text.replace(rule, ''); }
  // The first clause names the job; reasons and details follow it.
  const clause = text.split(/[.;:!?](?:\s|$)|\s[–—-]\s|,\s|\s(?=(?:because|so that|which|where|whereas|although)\b)/).reduce((head, part) => head.split(' ').length >= 3 ? head : [head, part].filter(Boolean).join(' '), '');
  let words = [];
  for (const word of clause.trim().split(' ')) {
    if (words.length === TITLE_WORDS || [...words, word].join(' ').length > TITLE_CHARS) break;
    words.push(word);
  }
  // The provider's own cut can end inside a word: the last one is only whole when something followed it.
  if (cut && text.endsWith(words.join(' '))) words.pop();
  while (words.length > 1 && DANGLING.has(words.at(-1).toLowerCase().replace(/[^a-z]/g, ''))) words.pop();
  const name = words.join(' ').replace(/[\s,;:.(–—-]+$/, '');
  if (site && words.length < 3) return site[2] || site[1];
  return name.length >= 3 ? name[0].toUpperCase() + name.slice(1) : cutLine(raw, TITLE_CHARS);
}

/** A line without the code of a card: what stands before a card that starts in it, and '' for a piece cut out of a card's
 *  middle ('Work continues meanwhile.", "options": [{…'): its words were never the chat's own. */
export function withoutCardCode(text) {
  const line = String(text || '').split(/\s*[[{]*\{\s*"[\w-]+"\s*:/)[0].trim();
  return /(?:["\]}]|\btrue|\bfalse|\bnull|\d)\s*,\s*"[\w-]+"\s*:|^"?[\w-]+"\s*:\s*["[{]/.test(line) ? '' : line;
}
// "RuntimeError: Provider credential is missing from …" is a program's sentence, not the chat's.
const RAW_ERROR = /^(?:[A-Z]\w*)?(?:Error|Exception):\s/;

/** What is left of a stored report after paths, hashes, card code and directives were cut out of it, as one line a
 *  person can read. '' when nothing is. */
export function plainLine(text, limit = 220) {
  let line = withoutCardCode(String(text || '').replace(/::[\w-]+\{[^}]*\}?/g, ' ').replace(/\s+/g, ' ').trim());
  if (/^[{[]\s*["{[]/.test(line)) return '';
  if (RAW_ERROR.test(line)) { const said = presentError(line); return said.kind === 'crash' ? '' : cutLine(said.sentence, limit); }
  // Its state is on the row already, and the files it changed are counted behind it.
  line = line.replace(/^(?:Asks you|Still waiting for you)(?: \([^)]*\))?:\s*/i, '').replace(/^Changed \d+ files?\.\s+(?=\S{2})/, '').replace(/^[\d–,\s-]+\]\s*/, '').replace(/\s+(?=[.!?](?:\s|$))/g, '');
  // Cut-out paths leave runs of commas: what comes after them, else the whole sentences before them.
  const [before, ...after] = line.split(/\S*\s*,(?:\s*,)+\s*/);
  if (after.length) line = after.join(' ').trim() || before.slice(0, Math.max(0, before.search(/[.!?][^.!?]*$/) + 1));
  line = line.replace(/(?:["'\]}]+\s*)+\.?\s*$/, end => /^["']\.?$/.test(end.trim()) ? end : '')
    .replace(/^(?:[0-9a-f]{12,}\S*|\S*\\\S*)\s*,?\s*/i, '').trim();
  if (/^Working files were left for review/i.test(line)) return 'Left changed files for you to review.';
  // "native.payload: …" is a check's own name, not a sentence.
  if (/^Ended its turn without a written report|^[a-z]\w*(?:\.\w+)+:/i.test(line)) return '';
  line = wholeStart(line);
  return /[a-z]{3}/i.test(line) ? cutLine(firstSentence(line).length >= 24 ? firstSentence(line) : line, limit) : '';
}
