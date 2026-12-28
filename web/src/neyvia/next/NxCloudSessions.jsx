import { useEffect, useRef, useState } from 'react';
import { callNx } from './nxApi.js';
import { whileVisible } from './nxVisibleStream.js';
import { Button, CloseButton } from './nxPrimitives.jsx';
import { ErrorNotice } from './NxErrorNotice.jsx';
import './nxCloudSessions.css';

const request = (action, args = {}) => callNx('connected_cloud_session_command', { ...args, action });

// Opened from the message box's Add; nothing shows above the box until then (12 Nov).
// `folderChoice`: the folder picker of the box it belongs to, for a folder the cloud cannot work on.
export function CloudSend({ cwd, sessionId, prompt = '', open = false, onClose = () => {}, folderChoice = null }) {
  const setOpen = value => { if (!value) onClose(); };
  const [state, setState] = useState(null);
  const [info, setInfo] = useState(null);
  const [environmentId, setEnvironmentId] = useState('');
  const [text, setText] = useState(prompt);
  const [allow, setAllow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [noGit, setNoGit] = useState(false); // an ordinary folder is no failure: say so instead of a form that cannot be sent
  const asked = useRef(0);
  useEffect(() => { if (open) { setText(prompt); void show(); } }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (open && asked.current) void show(); }, [cwd]); // eslint-disable-line react-hooks/exhaustive-deps
  async function show() {
    const turn = ++asked.current; // another folder may be chosen while this one is still being read
    setError(''); setAllow(false); setInfo(null);
    try {
      const saved = await request('state'); if (turn !== asked.current) return;
      setState(saved); setEnvironmentId(current => current || saved.environmentId);
      const next = await request('preview', { cwd, sessionId });
      if (turn === asked.current) { setNoGit(false); setInfo(next); }
    } catch (e) {
      if (turn !== asked.current) return;
      const plain = /not a git repository/i.test(e?.message || '');
      setNoGit(plain); if (!plain) setError(e.message);
    }
  }
  async function send() {
    setBusy(true); setError('');
    try {
      if (environmentId !== state?.environmentId) await request('configure', { environmentId });
      const result = await request('start', { cwd, sessionId, prompt: text, allowUnpushed: allow });
      if (!result.ok) { setInfo(result); setAllow(false); return; }
      window.dispatchEvent(new Event('nx-cloud-change')); setOpen(false);
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  if (!open) return null;
  if (noGit) return <div className="nx-cloud-send"><section className="nx-cloud-card" aria-label="Send to a cloud session">
    <header className="nx-cloud-head"><strong>Send to a cloud session</strong><CloseButton size="sm" label="Close" onClick={() => setOpen(false)} /></header>
    <p role="status">{cwd ? 'This folder isn’t a Git project yet, so the cloud can’t work on it. ' : ''}Cloud chats need a project that is on GitHub.</p>
    {folderChoice ? <div className="nx-cloud-folder"><span>{cwd ? 'Choose another folder' : 'Choose its folder'}</span>{folderChoice}</div> : null}
  </section></div>;
  return <div className="nx-cloud-send">
    {open && <section className="nx-cloud-card" aria-label="Send to a cloud session">
      <header className="nx-cloud-head"><strong>Send to a cloud session</strong><CloseButton size="sm" label="Close" onClick={() => setOpen(false)} /></header>
      <p>Codex Cloud works from your pushed branch. Keep using Neyvia while it runs.</p>
      <label>Cloud environment id<input value={environmentId} onChange={e => setEnvironmentId(e.target.value)} /></label>
      <p>{state?.instructions || 'Open chatgpt.com/codex → Settings → Environments. Open your repository’s environment and copy the id at the end of its URL.'}</p>
      <label>Task<textarea value={text} onChange={e => setText(e.target.value)} placeholder="What should the cloud agent do? Include any context it needs from this chat." /></label>
      {info && <p>Starts from <strong>{info.branch}</strong></p>}
      {!!info?.warnings?.length && <><p role="alert">{info.warnings.join(' ')}</p><label><input type="checkbox" checked={allow} onChange={e => setAllow(e.target.checked)} /> Send using the pushed version anyway</label></>}
      {error && <ErrorNotice error={error} />}
      <div className="nx-cloud-actions"><Button size="sm" variant="primary" disabled={busy || !info || !text.trim() || !environmentId.trim() || (info.warnings?.length > 0 && !allow)} onClick={() => void send()}>{busy ? 'Sending…' : 'Start cloud task'}</Button></div>
    </section>}
  </div>;
}

export function CloudSessions() {
  const [tasks, setTasks] = useState([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  useEffect(() => whileVisible(() => {
    let active = true;
    let loading = false;
    async function load() {
      if (loading) return;
      loading = true;
      try {
        const state = await request('state');
        const rows = [];
        for (const task of state.tasks.slice(-30).reverse()) {
          if (!active) return;
          if (['queued', 'running'].includes(task.state)) {
            try { rows.push((await request('refresh', { id: task.id })).task); }
            catch { rows.push(task); }
          } else rows.push(task);
        }
        if (active) setTasks(rows);
      } catch (e) { if (active) setError(e.message); }
      finally { loading = false; }
    }
    void load(); const timer = setInterval(load, 15000);
    window.addEventListener('nx-cloud-change', load);
    return () => { active = false; clearInterval(timer); window.removeEventListener('nx-cloud-change', load); };
  }), []);
  async function act(task, action) {
    setBusy(task.id); setError('');
    try {
      const result = await request(action, { id: task.id });
      setTasks(rows => rows.map(row => row.id === task.id ? result.task : row));
    } catch (e) { setError(e.message); }
    finally { setBusy(''); }
  }
  // Nothing sent to the cloud yet: no section, and no failure line for an optional feature (12 Nov: the sidebar
  // showed "connected_cloud_session_command is not …" to everyone who never used it).
  if (!tasks.length) return null;
  return <section className="nx-cloud-list" aria-label="Cloud sessions"><h3>Cloud sessions</h3>
    {error && <ErrorNotice error={error} />}
    {tasks.map(task => <article className="nx-cloud-card" key={task.id}>
      <strong>{task.title}</strong><p>{task.state} · {task.branch}</p>
      <p>{task.diff ? `+${task.diff.added}/−${task.diff.removed} · ${task.diff.files} files` : 'Diff size not available yet'}</p>
      {task.url && <a href={task.url} target="_blank" rel="noreferrer">Open cloud task{task.state === 'ready' ? ' / PR' : ''}</a>}
      {task.prUrl && <a href={task.prUrl} target="_blank" rel="noreferrer">Open PR</a>}
      {(task.error || task.refreshError) && <ErrorNotice error={task.error || task.refreshError} />}
      <button type="button" disabled={busy === task.id} onClick={() => void act(task, 'refresh')}>Refresh</button>
      {task.state === 'ready' && <button type="button" disabled={busy === task.id || !!task.appliedAt} onClick={() => void act(task, 'apply')}>{task.appliedAt ? 'Applied locally' : 'Apply locally'}</button>}
    </article>)}
  </section>;
}
