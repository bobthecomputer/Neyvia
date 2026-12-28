import { useEffect, useRef, useState } from 'react';
import { callNx } from './nxApi.js';
import { matchingBlock, readSearchWindow } from './nxMessageSearch.js';
import { holdInView } from './nxThreadScroll.js';

// Keep the focus request independent of live updates. An answer growing, or a
// change of status, must not pull the reader back after they scrolled away.
export function useSearchJump({ target, sessionId, ready, blocks, reveal, scroller, leaveBottom, toBottom, onSearchDone, sending }) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState(null);
  const key = matchingBlock(blocks, target)?.key;
  const current = result?.target === target && result?.attempt === attempt ? result : null;
  const older = key == null ? current?.older : null;
  const error = current?.error;
  const back = () => { onSearchDone(target); toBottom(); };
  useEffect(() => {
    if (target && sending) onSearchDone(target);
    if (!target) setResult(null);
  }, [target, sending, onSearchDone]);
  useEffect(() => {
    if (!target || !ready || key != null) return;
    const request = new AbortController();
    const finish = state => {
      if (!request.signal.aborted) setResult({ target, attempt, ...state });
    };
    readSearchWindow(callNx, sessionId, target, request.signal).then(items => {
      finish(items ? { older: items } : { error: 'This message has moved or is no longer available.' });
    }, () => finish({ error: 'Couldn’t load this message.' }));
    return () => request.abort();
  }, [target, attempt, sessionId, ready, key]);

  const landed = useRef(null);
  useEffect(() => {
    if (!target || !ready || error || (key == null && !older) || landed.current === target) return;
    if (key != null) reveal([`g:quiet:${key}`, `activity.${target.id}`]);
    let frame;
    const find = () => {
      const root = scroller.current;
      const row = [...(root?.querySelectorAll('[data-item-id]') || [])].find(el => el.dataset.itemId === target.id);
      if (!row) {
        setResult({ target, attempt, error: 'Couldn’t find this message in the chat.' });
        return;
      }
      landed.current = target;
      leaveBottom();
      row.tabIndex = -1;
      row.focus({ preventScroll: true });
      holdInView(root, row);
    };
    frame = requestAnimationFrame(() => { frame = requestAnimationFrame(find); });
    return () => cancelAnimationFrame(frame);
  }, [target, attempt, ready, key, older, error, scroller, reveal, leaveBottom]);

  const bar = target && (
    <div className="nx-search-jump">
      <span role="status">{error || (older || key != null ? 'Search result' : 'Finding message…')}</span>
      {error && <button type="button" onClick={() => setAttempt(n => n + 1)}>Try again</button>}
      <button type="button" onClick={back}>Back to latest</button>
    </div>
  );
  return { bar, older, key };
}
