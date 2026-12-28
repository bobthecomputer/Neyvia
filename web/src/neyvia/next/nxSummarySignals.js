// Literal milestone reports only. Never expose private reasoning or paraphrase output.
import { discoveryLine } from './nxSummaryMeaning.js';
const discovery = /\b(?:discovered|discovery|milestone|unlocked)\b/i;
const fenceOpen = /(`{3,}|~{3,})[ \t]*([\w.+-]*)[^\n]*\n?/g;
const cardField = /"(title|lead|why|text)"\s*:\s*"((?:[^"\\]|\\.)*)"/g;
const oneLine = value => String(value).split(/\s+/).filter(Boolean).join(' ');

// A card's own words for one line: its title, then its recap lead, strong line or first text (never its JSON).
function cardSaid(body) {
  let card = null, title = '', lines = [];
  try { card = JSON.parse(body); } catch { card = null; }
  if (card && typeof card === 'object' && !Array.isArray(card)) {
    const nodes = (Array.isArray(card.ui) ? card.ui : []).filter(node => node && typeof node === 'object');
    lines = [...nodes.filter(node => node.type === 'recap').map(node => node.lead),
      ...nodes.filter(node => node.type === 'text' && node.tone === 'strong').map(node => node.text),
      ...nodes.map(node => node.type === 'context' ? node.why : node.text)];
    title = card.title;
  } else {  // cut off by a length limit: the complete string fields that came before the cut
    const fields = {};
    for (const [, name, raw] of String(body).matchAll(cardField)) {
      if (name in fields) continue;
      try { fields[name] = JSON.parse(`"${raw}"`); } catch { /* a broken escape: skip the field */ }
    }
    title = fields.title;
    lines = [fields.lead, fields.why, fields.text];
  }
  title = typeof title === 'string' ? oneLine(title).slice(0, 120) : '';
  const line = oneLine(lines.find(value => typeof value === 'string' && value.trim()) || '').slice(0, 200);
  return title && line && line !== title ? `${title}: ${line}` : title || line;
}

/**
 * Text with every ```neyvia-ui card as the card's own words, for any one-line excerpt (Python twin:
 * summary_signals.card_words). A card cut mid-JSON by a length limit lost its closing fence, so excerpts showed
 * `neyvia-ui {"title": …`. Other closed code blocks are left for the caller; a block cut off by a limit is dropped.
 */
export function cardWords(value) {
  const text = String(value || '');
  if (!text.includes('```') && !text.includes('~~~')) return text;
  const out = [];
  let at = 0;
  fenceOpen.lastIndex = 0;
  for (let opened = fenceOpen.exec(text); opened; fenceOpen.lastIndex = at, opened = fenceOpen.exec(text)) {
    out.push(text.slice(at, opened.index));
    const [whole, fence, language] = opened;
    const start = opened.index + whole.length;
    const closer = new RegExp(`\\${fence[0]}{${fence.length},}`, 'g');
    closer.lastIndex = start;
    const closing = closer.exec(text);
    const body = text.slice(start, closing ? closing.index : text.length);
    at = closing ? closing.index + closing[0].length : text.length;
    if (language.toLowerCase() === 'neyvia-ui') { const words = cardSaid(body.trim()); out.push(words ? `\n${words}\n` : '\n'); }
    else if (closing) out.push(text.slice(opened.index, at));
    if (at >= text.length) break;
  }
  out.push(text.slice(at));
  return out.join('').trim();
}
/** A message as plain reading: a card's words instead of its code, a link's words instead of its address, no Markdown marks. */
export function plainWords(value) {
  return cardWords(value).replace(/!?\[([^\]]*)\]\((?:[^()\s]|\([^()\s]*\))*(?:\s+"[^"]*")?\)/g, '$1')
    .replace(/(\*\*|__|`+|^#+\s|^>\s)/gm, '');
}
export function milestoneText(item) {
  const data = item?.data;
  if (!data || typeof data !== 'object') return '';
  if (item.kind === 'notice') {
    const text = String(data.text || data.title || '').slice(0, 1200);
    return discoveryLine(text);
  }
  if (item.kind !== 'tool') return '';
  let output = data.output;
  if (typeof output === 'string') {
    output = output.slice(0, 8192);
    if (!discovery.test(output)) return '';
    try { output = JSON.parse(output); }
    catch { return output.split(/\r?\n/).map(discoveryLine).find(Boolean) || ''; }
  }
  if (!output || typeof output !== 'object' || Array.isArray(output)) return '';
  const rows = Array.isArray(output.events) ? output.events : [output];
  for (const row of rows.slice(0, 40)) {
    if (!row || typeof row !== 'object') continue;
    const text = String(row.text || row.message || row.title || '').slice(0, 1200);
    if (text && discovery.test(`${text} ${row.event || row.type || ''}`)) return text;
  }
  return '';
}

/** Keep the initial hour's start fixed during replay; new moments extend its end. */
export function catchUpWindow(previous, items) {
  let end = previous?.end ?? null;
  for (const row of items || []) {
    const at = !row.optimistic && Date.parse(row.at);
    if (Number.isFinite(at) && at !== false) end = Math.max(end ?? at, at);
  }
  return { start: previous?.start ?? (end == null ? null : end - 3600000), end };
}
