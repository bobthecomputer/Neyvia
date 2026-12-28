import { memo, useLayoutEffect, useMemo, useRef } from 'react';
import Markdown from 'react-markdown';
import { forgetLiveMessage } from '../neyviaLiveMessages.js';
import { prepareMarkdown, rehypeDirection } from './nxMessageMarkdown.js';
import { reducedReplyMotion, rehypeReplyFlow, streamingSource } from './nxStreamingMarkdown.js';

const FLOW = [rehypeDirection, rehypeReplyFlow];
// A drawn formula holds its source several times over; it is read as one word.
const glyphs = piece => Math.min(40, piece.textContent.length);

/** A single frame clock per reply. Geometry is laid out behind a clipped tail;
 * only the newly read line opens, so a provider burst never scrolls past blank
 * reserved space. Earlier text nodes and their formatting stay in place. */
export default memo(function NxStreamingMarkdown({ text, streaming, revealKey, components, remarkPlugins }) {
  const host = useRef(null);
  const clock = useRef({ frame: 0, previous: 0, credit: 0, blocks: [], sizes: new WeakMap(), streaming });
  clock.current.streaming = streaming;
  const source = useMemo(() => streamingSource(prepareMarkdown(text), streaming), [text, streaming]);

  useLayoutEffect(() => {
    const root = host.current, state = clock.current;
    state.blocks = [...root.querySelectorAll('.nv-flow-block')].map(block => {
      const layout = block.firstElementChild;
      const pieces = [...layout.querySelectorAll('.nv-flow-piece')];
      const shown = Math.min(Number(block.dataset.flowCount || 0), pieces.length);
      // A provider can complete an inline element. Restore already read glyphs
      // in its new DOM without replaying their entrance animation.
      for (let i = 0; i < shown; i++) if (!pieces[i].hasAttribute('data-flow-shown')) {
        pieces[i].dataset.flowShown = 'true';
        pieces[i].dataset.flowRestored = 'true';
        pieces[i].removeAttribute('aria-hidden');
      }
      return { block, layout, pieces, shown };
    });
    const open = (entry, count, height) => {
      const { block, pieces } = entry;
      for (let i = entry.shown; i < count; i++) {
        pieces[i].dataset.flowShown = 'true';
        pieces[i].removeAttribute('aria-hidden');
      }
      entry.shown = count;
      block.dataset.flowCount = count;
      block.dataset.flowOpen = 'true';
      block.style.height = pieces.length ? `${height}px` : 'auto';
    };
    const tick = now => {
      state.frame = 0;
      const elapsed = state.previous ? Math.min(32, now - state.previous) : 16;
      state.previous = now;
      if (document.hidden) { state.credit = 0; state.frame = requestAnimationFrame(tick); return; }
      const reduced = reducedReplyMotion(root);
      const backlog = state.blocks.reduce((sum, entry) => sum + entry.pieces.slice(entry.shown).reduce((n, piece) => n + glyphs(piece), 0), 0);
      // 400 glyphs/s near the provider, catching up within about a second when far behind (12 Nov: at 180-780/s a
      // fast reply finished arriving seconds before it finished showing; Codex and Claude Code print as it arrives).
      // Credit is capped per frame: a suspended tab or busy frame can never cause a burst.
      state.credit = Math.min(160, state.credit + elapsed * (400 + Math.min(6000, backlog * 2)) / 1000);
      let budget = reduced ? Infinity : Math.floor(state.credit);
      let consumed = 0, line = null, pending = false;
      const updates = [];
      // Read all geometry before writing: at most one layout flush per frame.
      for (const entry of state.blocks) {
        const { layout, pieces, shown, block } = entry;
        if (shown === pieces.length && block.dataset.flowOpen) continue;
        if (!budget) { pending = true; break; }
        const box = layout.getBoundingClientRect();
        if (!pieces.length) { // hr, or a completed generated control
          updates.push([entry, 0, box.height]);
          if (!reduced) { pending = true; break; }
          continue;
        }
        let count = shown, height = Number.parseFloat(block.style.height) || 0;
        while (count < pieces.length && budget) {
          const size = glyphs(pieces[count]);
          if (!reduced && size > budget) break;
          const rects = [...pieces[count].getClientRects()].filter(rect => rect.width && rect.height);
          const nextLine = rects.length ? `${block.dataset.flowBlock}:${Math.round(rects[0].top - box.top)}` : line;
          if (!reduced && line !== null && nextLine !== line) break;
          if (rects.length) {
            line = nextLine;
            height = Math.max(height, ...rects.map(rect => rect.bottom - box.top));
          }
          count++; budget -= size; consumed += size;
        }
        // Include padding and the final line descent only once the block is read.
        if (count === pieces.length) height = box.height;
        updates.push([entry, count, height]);
        if (count < pieces.length) { pending = true; break; }
        // A second block is a second reading line, even when it starts offscreen.
        if (!reduced) { pending = true; break; }
      }
      for (const update of updates) open(...update);
      state.credit = Math.max(0, state.credit - consumed);
      const caughtUp = state.blocks.every(entry => entry.shown === entry.pieces.length && entry.block.dataset.flowOpen);
      root.dataset.revealing = String(!caughtUp || state.streaming);
      root.dataset.streaming = String(!caughtUp || state.streaming);
      if (caughtUp && !state.streaming) forgetLiveMessage(revealKey);
      if (pending || !caughtUp || state.streaming) state.frame = requestAnimationFrame(tick);
      else state.previous = 0;
    };
    if (state.frame) cancelAnimationFrame(state.frame);
    state.frame = requestAnimationFrame(tick);
    // Orientation, split panes, font loading and text-size settings can change
    // wrapping after the queue drains. Observe the unclipped layout, whose size
    // does not change when only the reading window opens another line.
    const resize = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(changes => {
      const updates = [];
      for (const change of changes) {
        const { width, height: fullHeight } = change.contentRect;
        const previous = state.sizes.get(change.target);
        if (previous?.width === width && previous?.height === fullHeight) continue;
        state.sizes.set(change.target, { width, height: fullHeight });
        const entry = state.blocks.find(row => row.layout === change.target);
        if (!entry?.block.dataset.flowOpen || !entry.pieces.length) continue;
        const box = entry.layout.getBoundingClientRect();
        const height = entry.shown === entry.pieces.length ? fullHeight : Math.max(0,
          ...entry.pieces.slice(0, entry.shown).flatMap(piece => [...piece.getClientRects()].map(rect => rect.bottom - box.top)));
        updates.push([entry.block, height]);
      }
      for (const [block, height] of updates) block.style.height = `${height}px`;
    });
    for (const entry of state.blocks) resize?.observe(entry.layout);
    return () => { cancelAnimationFrame(state.frame); state.frame = 0; resize?.disconnect(); };
  }, [source, streaming, revealKey, components, remarkPlugins]);

  return <div ref={host} className="nv-reply-flow" data-revealing="true">
    <Markdown skipHtml components={components} remarkPlugins={remarkPlugins} rehypePlugins={FLOW}>{source}</Markdown>
  </div>;
});
