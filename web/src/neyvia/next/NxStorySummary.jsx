import { useState } from 'react';
import { RecapCard } from './NxRecap.jsx';
import './nxStorySummary.css';

/** The recap (lead + changed / proof / still open / waiting on you) when the model wrote one; older saved summaries
 * still read as their paragraph. `needs` (the account's open questions) fills "Waiting on you" when the model left it out. */
export function StorySummary({ narrative, onSource, onRefresh, quietUpdate = false, needs = [] }) {
  const [sources, setSources] = useState(false);
  if (!narrative) return null;
  const sentences = narrative.sentences || [];
  const notice = narrative.state === 'unavailable' ? narrative.reason || 'The summary could not be updated.'
    : narrative.state === 'deferred' ? narrative.reason || 'The summary comes shortly.'
    : narrative.state !== 'ready' ? sentences.length ? (quietUpdate ? '' : 'Updating this earlier summary…') : 'Writing a summary from this chat…' : '';
  const recap = narrative.recap;
  if (recap && (recap.lead || recap.rows?.length)) {
    const rows = recap.rows || [];
    const waiting = rows.some(row => row.kind === 'waiting') ? [] : needs.slice(0, 3).map(row => ({ kind: 'waiting', text: row.text, sources: row.id ? [row.id] : [] }));
    return <div className="nx-story-summary is-recap">
      <RecapCard lead={recap.lead?.text || ''} rows={[...rows, ...waiting]} onSource={onSource}
        note={notice} />
      {['unavailable', 'deferred'].includes(narrative.state) && onRefresh && <button type="button" onClick={onRefresh}>Try summary again</button>}
    </div>;
  }
  return <div className="nx-story-summary">
    {sentences.length > 0 && <p>{sentences.map(row => row.text).join(' ')}</p>}
    {notice && <small role="status">{notice}</small>}
    {['unavailable', 'deferred'].includes(narrative.state) && onRefresh && <button type="button" onClick={onRefresh}>Try summary again</button>}
    {sentences.length > 0 && <>
      <button type="button" aria-expanded={sources} onClick={() => setSources(!sources)}>Sources</button>
      {sources && <ol>{sentences.map((row, index) => <li key={index}>{row.text}
        {row.sources.map((id, i) => <button type="button" key={id} onClick={() => onSource?.(id)}>Open moment{row.sources.length > 1 ? ` ${i + 1}` : ''}</button>)}
      </li>)}</ol>}
    </>}
  </div>;
}
