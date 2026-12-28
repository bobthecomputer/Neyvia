import { GENUI_LANG } from './nxGenUi.js';
import { openFormula } from './nxMessageMarkdown.js';

// Keep ambiguous trailing syntax out of the DOM until its shape is known.
// Completed replies always use the unmodified source. No transcript is edited.
export function streamingSource(text, streaming) {
  if (!streaming) return text;
  let source = text.replace(/[^\s]*$/, ''); // never move a word that is already being read
  let fence = null, fenceEnd = 0;
  for (const match of source.matchAll(/^ {0,3}(`{3,}|~{3,})(.*)$/gm)) {
    if (!fence) fence = match;
    else if (match[1][0] === fence[1][0] && match[1].length >= fence[1].length && !match[2].trim()) {
      fenceEnd = match.index + match[0].length; fence = null;
    }
  }
  if (fence) {
    // A fence's language must arrive before its first paint.
    // A ```math block is a formula: it appears once it is whole.
    if (!source.slice(fence.index).includes('\n') || /^\s*math\s*$/.test(fence[2])) source = source.slice(0, fence.index);
    return source;
  }
  // Only the unfinished paragraph may be ambiguous. Delimiters in completed
  // code/prose must never hide an earlier part of the answer.
  const boundary = source.lastIndexOf('\n\n');
  const start = Math.max(fenceEnd, boundary < 0 ? 0 : boundary + 2);
  let tail = source.slice(start);
  const lines = tail.split('\n');
  if (lines[0]?.includes('|') && (!/^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(lines[1] || '') || lines.length < 3)) return source.slice(0, start);
  // Count formatting outside literal code and escaped characters. Keep offsets
  // intact so withholding an opener cannot discard already completed text.
  let syntax = tail.replace(/\\./g, value => ' '.repeat(value.length));
  if (syntax.split('`').length % 2 === 0) {
    const at = syntax.lastIndexOf('`'); tail = tail.slice(0, at); syntax = syntax.slice(0, at);
  }
  syntax = syntax.replace(/(`+)[\s\S]*?\1/g, value => ' '.repeat(value.length))
    .replace(/^(\s*)\*(?=\s)/gm, (_, space) => space + ' ')
    .replace(/(?<=[\p{L}\p{N}])_(?=[\p{L}\p{N}])/gu, ' ');
  for (const marker of ['**', '__', '~~', '*', '_']) {
    if (syntax.split(marker).length % 2 === 0) {
      const at = syntax.lastIndexOf(marker); tail = tail.slice(0, at); syntax = syntax.slice(0, at);
    }
  }
  // A formula appears once it can be drawn, not as its half-written source.
  const done = source.slice(fenceEnd, start), formula = openFormula(done + tail, done.length);
  if (formula >= 0 && formula < done.length) return source.slice(0, fenceEnd + formula);
  if (formula >= 0) tail = tail.slice(0, formula - done.length);
  // Links need their destination before their label can take its final style.
  const pending = tail.match(/\[[^\]\n]*(?:\](?:\([^\)\n]*)?)?$/);
  if (pending) tail = tail.slice(0, pending.index);
  return source.slice(0, start) + tail;
}

// A small word is one compositor fade, not one DOM/animation per character.
// Split only long tokens; code and unusually long paths still fit a phone.
const pieces = value => (value.match(/\n|[^\S\n]+|\S+/gu) || []).flatMap(word => {
  const points = Array.from(word);
  if (points.length <= 12) return [word];
  return Array.from({ length: Math.ceil(points.length / 8) }, (_, i) => points.slice(i * 8, i * 8 + 8).join(''));
});

const piece = (children, word = false) => ({
  type: 'element', tagName: 'span', properties: { className: ['nv-flow-piece', ...(word ? ['nv-flow-word'] : [])], ariaHidden: 'true' }, children,
});

// Markdown is parsed on transport updates, NOT animation frames. Wrapping its
// existing HAST keeps GFM, output links, HTML safety and generated UI intact.
export function rehypeReplyFlow() {
  return tree => {
    const wrap = node => {
      if (!node.children) return;
      // A generated control is atomic; its source must remain untouched.
      if (node.tagName === 'code' && node.properties?.className?.includes(`language-${GENUI_LANG}`)) return;
      node.children = node.children.flatMap(child => {
        // A drawn formula is read as one piece.
        if (child.tagName === 'nx-formula') return [piece([child])];
        if (child.type !== 'text') { wrap(child); return [child]; }
        // Whitespace between rows/cells/list items is structural, not a glyph.
        if (/^\s*$/.test(child.value) && /^(table|thead|tbody|tr|ul|ol)$/.test(node.tagName)) return [child];
        return pieces(child.value).map(value => piece([{ type: 'text', value }], /\S/.test(value)));
      });
    };
    tree.children = tree.children.filter(node => node.type !== 'text' || node.value.trim()).map((node, index) => {
      wrap(node);
      return { type: 'element', tagName: 'div', properties: { className: ['nv-flow-block'], dataFlowBlock: index }, children: [
        { type: 'element', tagName: 'div', properties: { className: ['nv-flow-layout'] }, children: [node] },
      ] };
    });
  };
}

export function reducedReplyMotion(host) {
  return Boolean(host.closest('[data-nx-motion="reduce"], [data-neyvia-reduce-motion="true"]'))
    || globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
}
