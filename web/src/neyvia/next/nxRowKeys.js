import { useCallback, useEffect } from 'react';

const ROWS = 'button.nx-page-row-main';

/**
 * A list you can walk without the mouse: Up and Down move through the rows, Enter opens one (it is a button).
 * `idle`: with nothing focused, Down or Enter starts at the first row, so the first chat is one key away.
 * An empty message box above the list hands Down on to it. `follow`: moving also opens, for a list with its reading beside it.
 */
export function useRowKeys(container, { idle = false, follow = false } = {}) {
  const move = useCallback(event => {
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const rows = [...(container.current?.querySelectorAll(ROWS) || [])].filter(row => row.getClientRects().length);
    if (!rows.length) return;
    const at = rows.indexOf(event.target), box = event.target.matches?.('textarea, input');
    const first = box && (event.target.type === 'search' || !event.target.value) || event.target === document.body;
    if (at < 0 && !first) return;
    const next = { ArrowDown: at + 1, ArrowUp: at - 1, Home: at < 0 ? -1 : 0, End: at < 0 ? -1 : rows.length - 1 }[event.key];
    if (event.target === document.body && event.key === 'Enter') { event.preventDefault(); rows[0].click(); return; }
    if (next === undefined || !rows[next]) return;
    event.preventDefault();
    rows[next].focus();
    if (follow && rows[next].getAttribute('aria-current') !== 'true') rows[next].click();
  }, [container, follow]);
  useEffect(() => {
    if (!idle) return undefined;
    const onKey = event => { if (event.target === document.body && container.current?.getClientRects().length && !container.current.closest('[inert], [aria-hidden="true"]')) move(event); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [container, idle, move]);
  return move;
}
