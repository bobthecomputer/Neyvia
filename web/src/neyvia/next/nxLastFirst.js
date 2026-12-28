import { startTransition, useEffect, useState } from 'react';

// A chat opens on its last screenful. Those rows are drawn first; the older ones follow right after that picture, above
// it, and the thread stays at its end, so nothing the reader sees moves. (Forty rows of a working chat took 0.3 to 0.8 s
// to build in one go, and the words stood ready all that time.)
const LINE_PX = 22, LINE_LETTERS = 90, ROW_PX = 34;

const tall = block => block.items ? ROW_PX : ROW_PX + LINE_PX * Math.ceil(String(block.item?.data?.text || '').length / LINE_LETTERS);

/** Index of the first block to draw so the last screen is full. A low guess per block: rather one row too many. */
export function lastScreenful(blocks, screen = globalThis.innerHeight || 900) {
  let from = blocks.length;
  for (let height = 0; from > 0 && height < screen * 1.25;) { from -= 1; height += tall(blocks[from]); }
  return from;
}

// A chat left halfway up comes back to that row, which only the whole thread has.
const keepsPlace = key => {
  try { return JSON.parse(sessionStorage.getItem(`nx.recovery.scroll.${key}`))?.pinned === false; } catch { return false; }
};

/** The index to draw a chat's blocks from: its last screenful in the first picture, then 0. */
export function useLastFirst(key, blocks) {
  const [whole, setWhole] = useState('');
  const ready = blocks.length > 0;
  useEffect(() => {
    if (!ready || whole === key) return undefined;
    let timer = 0, frame = 0;
    const rest = () => { timer = setTimeout(() => startTransition(() => setWhole(key)), 0); };
    if (document.hidden) rest(); else frame = requestAnimationFrame(rest);
    return () => { cancelAnimationFrame(frame); clearTimeout(timer); };
  }, [key, whole, ready]);
  return whole === key || keepsPlace(key) ? 0 : lastScreenful(blocks);
}
