import { homeFreshness, standingWords } from './nxOverviewPresentation.js';
import { useTick } from './nxPrimitives.jsx';
import { loadList } from './nxStore.js';

// After this long with no chat list, the headline stops saying "Checking…" as if it had just started.
const SLOW_MS = 8000;
let waitingSince = 0; // kept while Home is closed and opened again

/** Home's heading: who needs you and what is working, in one sentence, from the one count (`view` of useNeedsYou). */
export function OverviewVerdict({ view, list, observation, away }) {
  // Nothing to show yet: no saved list on this device and no answer from the PC so far.
  const unknown = !view.visible.length && !['ready', 'cached'].includes(list.status);
  const failed = unknown && list.status === 'error';
  if (unknown && !failed) waitingSince ||= Date.now(); else waitingSince = 0;
  useTick(unknown && !failed, 1000);
  useTick(!unknown, 15000);
  const slow = unknown && !failed && Date.now() - waitingSince >= SLOW_MS;
  const state = { role: 'status', 'aria-live': 'polite', className: 'nx-overview-verdict is-sentence' };
  if (away) return <div className={state.className} data-state="offline">
    <h1><strong>{unknown ? 'Waiting for your PC' : 'Last known activity'}</strong></h1>
  </div>;
  if (unknown) {
    // Never "Checked just now" under "Checking…": while nothing is known, the small line says what is happening instead.
    const [lead, detail] = failed ? ["Can't reach your PC", 'Neyvia keeps trying. Your chats are safe on the PC.']
      : slow ? ['Still checking who needs you', 'Your PC is busy, so the first answer takes longer.'] : ['Checking who needs you', ''];
    return <div {...state} data-state={failed ? 'failed' : slow ? 'slow' : 'checking'}>
      <h1><strong>{lead}</strong></h1>
      {detail ? <small>{detail} <button type="button" className="nx-link" onClick={() => void loadList({ query: '', fresh: true })}>Try again</button></small> : null}
    </div>;
  }
  // Before the first chat there is nobody to need anyone, so Home asks instead.
  const { lead, rest, needs } = !view.visible.length && !view.counts.needs ? { lead: 'What should Neyvia do first?', rest: '' } : standingWords(view);
  return <div {...state} data-state={needs ? 'needs' : undefined} title={homeFreshness(list, observation) || undefined}>
    <h1><strong>{lead}{/[?]$/.test(lead) ? '' : '.'}</strong>{rest ? <span> {rest}.</span> : null}</h1>
  </div>;
}
