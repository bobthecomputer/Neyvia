import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useState } from 'react';
import { Button, Sheet } from './nxPrimitives.jsx';
import { sessionAction } from './nxBus.js';
import { nameSuggestions } from './nxChatNames.js';

/** The review of shorter chat names, opened from the chat list's filter menu. Nothing changes until "Use these names". */
export function NxChatNameSuggestion({ rows, onClose }) {
  const [proposal, setProposal] = useState(() => nameSuggestions(rows)), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const close = () => { if (!busy) onClose(); };
  const confirm = async () => {
    setBusy(true); setError('');
    const current = new Map(nameSuggestions(rows).map(row => [row.id, row]));
    const kept = [];
    try {
      for (const row of proposal) {
        if (current.get(row.id)?.before !== row.before || current.get(row.id)?.title !== row.title) continue;
        const accepted = await sessionAction(row.id, 'rename', { title: row.title }, { title: row.title });
        if (!accepted.length) kept.push(row);
      }
      if (!kept.length) return onClose();
      setProposal(kept);
      setError('Some names could not be saved. You can try them again.');
    } catch (failure) { setError(failure.message || 'The names could not be saved.'); }
    finally { setBusy(false); }
  };
  return <Sheet open onClose={close} title="Short chat names">
      <div className="nx-chat-name-review"><p>Review these names. The conversations stay the same.</p>
      <ul className="nx-name-proposals">{proposal.map(row => <li key={row.id}><small>{row.before}</small><strong>{row.title}</strong></li>)}</ul>
      {error && <p role="alert">{(<ErrorNotice error={error} />)}</p>}
      <div className="nx-name-actions"><Button onClick={confirm} loading={busy}>Use these names</Button><Button onClick={close} disabled={busy}>Cancel</Button></div></div>
    </Sheet>;
}
