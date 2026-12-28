import { DisclosureIcon } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { createRoot } from 'react-dom/client';
import { useEffect, useRef, useState } from 'react';
import { Monitor, RefreshCw, FolderOpen, ArrowUpRight, Settings2, Plug } from 'lucide-react';
import { PhoneInstall } from './NxPhoneInstall.jsx';
import { registerNeyviaPwa } from '../../pwa';
import './nxTokens.css';
import './nxThemes.css';
import './nxPhoneEntry.css';
import { NasProfiles } from "./NxNasProfiles.jsx";
import '../neyviaFonts.css';

const descriptions = { online: 'Ready', unreachable: 'Cannot be reached', not_paired: 'Pairing needs attention', not_allowed: 'Account check needed', needs_update: 'Update Neyvia on this PC' };

async function codexAccount(action, flow = "", signal) {
  const response = await fetch("/api/phone-entry/codex", {
    method: "POST", cache: "no-store", signal,
    headers: { "X-Neyvia-Account-Action": action, "X-Neyvia-Account-Flow": flow },
  });
  if (!response.ok) throw new Error("Account unavailable");
  return response.json();
}

function NasAccount() {
  const [account, setAccount] = useState({ state: "checking" });
  const flow = useRef("");
  const [confirm, setConfirm] = useState(false);
  const waiting = account.state === "waiting";
  useEffect(() => {
    const controller = new AbortController();
    codexAccount("status", "", controller.signal).then(setAccount).catch(() => {
      if (!controller.signal.aborted) setAccount({ state: "unavailable" });
    });
    return () => {
      controller.abort();
      if (flow.current) codexAccount("cancel", flow.current).catch(() => {});
    };
  }, []);
  useEffect(() => {
    if (!waiting) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const next = await codexAccount("poll", flow.current, controller.signal);
        if (next.state !== "waiting") flow.current = "";
        setAccount(next);
      } catch {
        if (!controller.signal.aborted) setAccount({ state: "unavailable" });
      }
    }, 2000);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [account, waiting]);
  const act = async action => {
    setConfirm(false);
    setAccount({ state: "checking" });
    try {
      const next = await codexAccount(action, flow.current);
      flow.current = next.flow || "";
      setAccount(next);
    } catch { setAccount({ state: "unavailable" }); }
  };
  const status = {
    checking: "Checking…", unavailable: "Couldn’t verify this installation.", failed: "Device sign-in failed or expired.",
    busy: "Sign-in in progress on another page.", connected: "Signed in with ChatGPT on the NAS.",
    signed_out: "Use your ChatGPT subscription on the NAS.", cancelled: "Sign-in cancelled.",
  };
  return <div className="nx-entry-installed nx-nas-account">
    <strong>Codex on the NAS</strong>
    <p aria-live="polite">{waiting ? (account.code ? "Enter this code on OpenAI’s page. Keep it private." : "Requesting a device code…") : status[account.state]}</p>
    {waiting && account.code && <p><b>{account.code}</b> · <a href="https://auth.openai.com/codex/device" target="_blank" rel="noopener noreferrer">Open OpenAI</a></p>}
    {waiting ? <button onClick={() => act("cancel")}>Cancel sign-in</button>
      : account.state === "connected" ? (confirm ? <><button onClick={() => act("logout")}>Confirm NAS sign-out</button><button onClick={() => setConfirm(false)}>Keep</button></>
        : <button onClick={() => setConfirm(true)}>Sign out here</button>)
      : account.state === "signed_out" ? <button onClick={() => act("start")}>Sign in with ChatGPT</button>
      : account.state !== "checking" && <button onClick={() => act("status")}>Check again</button>}
    <small>No API key. PC sessions still use the chosen PC’s accounts.</small>
  </div>;
}

function Connections({ pcs, label, manage, onClose }) {
  const [inventory, setInventory] = useState(null);
  useEffect(() => {
    const controller = new AbortController();
    fetch('/api/phone-entry/connections', { cache: 'no-store', signal: controller.signal })
      .then(response => response.ok ? response.json() : null)
      .then(data => setInventory(data?.tools || []))
      .catch(() => { if (!controller.signal.aborted) setInventory([]); });
    return () => controller.abort();
  }, []);
  return <section className="nx-entry-choice nx-entry-links" aria-label="Connections">
    <div className="nx-entry-title"><h1>Connections</h1><button onClick={onClose}>Back</button></div>
    <p>Choose the PC that runs your tools. This device only needs Tailscale and a browser.</p>
    {pcs.map(pc => <button key={pc.id} disabled={!['online','direct'].includes(pc.state)} onClick={() => manage(pc)}>
      <Monitor size={18}/><span><strong>{label(pc)}</strong>
        <small>{pc.state === 'online' ? 'Manage sign-ins through the NAS' : pc.state === 'direct' ? 'Open the PC, then Settings → Connections' : descriptions[pc.state] || 'Unavailable'}</small>
      </span>{pc.state === 'direct' && <ArrowUpRight size={17}/>}
    </button>)}
    {inventory?.includes("Codex") && <NasAccount />}
    <NasProfiles />
    <div className="nx-entry-installed"><strong>Installed on the NAS</strong>
      <p>{inventory === null ? 'Checking…' : inventory.join(' · ') || 'No tools reported'}</p>
      <small>Installation alone doesn’t confirm a working sign-in.</small>
    </div>
  </section>;
}

export function PhoneEntry() {
  const [look, setLook] = useState(() => localStorage.getItem("neyvia:phone:look") || "star");
  function chooseLook(value) {
    localStorage.setItem("neyvia:phone:look", value);
    setLook(value);
    frame.current?.contentWindow.postMessage({ type: "neyvia-entry-look", look: value, pc: selected }, location.origin);
  }
  const [settings, setSettings] = useState(false);
  const [names, setNames] = useState(() => {
    try { return JSON.parse(localStorage.getItem('neyvia:phone:names')) || {}; } catch { return {}; }
  });
  const [remember, setRemember] = useState(() => localStorage.getItem('neyvia:phone:remember') === 'yes');
  const [ready, setReady] = useState(false);
  const frame = useRef(null);
  const [connections, setConnections] = useState(false);
  const [openFor, setOpenFor] = useState('');
  const label = pc => names[pc.id]?.trim() || pc.name;
  function rename(values) {
    setNames(values);
    localStorage.setItem('neyvia:phone:names', JSON.stringify(values));
  }
  function rememberChoice(value) {
    setRemember(value);
    localStorage.setItem('neyvia:phone:remember', value ? 'yes' : 'no');
    if (value && selected) localStorage.setItem('neyvia:phone:last-pc', selected);
    else localStorage.removeItem('neyvia:phone:last-pc');
  }
  const [pcs, setPcs] = useState([]);
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(true);
  const [choosing, setChoosing] = useState(false);
  const [opened, setOpened] = useState(false);
  const [generation, setGeneration] = useState(0);
  const loaded = useRef(false);
  // A phone notification tap names its PC and chat (phonePC, chat); it never silently opens another PC.
  const updateTarget = useRef(new URLSearchParams(location.search));
  const inFlight = useRef(false);
  const stopped = useRef(false);
  const current = pcs.find(pc => pc.id === selected);
  const unavailable = Boolean(selected && current?.state !== 'online');
  async function refresh() {
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true);
    try {
      const response = await fetch('/api/phone-entry/status', { cache: 'no-store', signal: AbortSignal.timeout(12000) });
      if (response.status === 403) {
        if (!stopped.current) setError('Open this address with Tailscale signed in to your own account.');
        return;
      }
      if (!response.ok) throw Error('PC status unavailable');
      const data = await response.json();
      if (!Array.isArray(data.pcs) || !data.pcs.every(pc => /^[a-zA-Z0-9_-]{1,64}$/.test(pc.id) && typeof pc.name === 'string' && typeof pc.state === 'string')) throw Error('Invalid PC status');
      if (stopped.current) return;
      setPcs(data.pcs); setError('');
      if (!loaded.current) {
        loaded.current = true;
        const requested = updateTarget.current.get('phonePC');
        const saved = localStorage.getItem('neyvia:phone:last-pc');
        const first = requested ? data.pcs.find(pc => pc.id === requested && pc.state !== 'direct')
          : remember && data.pcs.find(pc => pc.id === saved && pc.state === 'online');
        if (requested && !first) setError('The PC named by this update is not paired with this phone. Choose a PC to continue.');
        if (first) choose(first.id);
      }
    } catch {
      if (!stopped.current) setError('The private entry could not check your PCs. Try again.');
    } finally { inFlight.current = false; if (!stopped.current) setBusy(false); }
  }
  function choose(id) {
    setChoosing(false); setSettings(false); setError('');
    if (selected === id) return;
    setReady(false); setSelected(id); setOpened(false); setGeneration(value => value + 1);
    if (remember) localStorage.setItem('neyvia:phone:last-pc', id);
  }
  function openPC(pc, manage = false) {
    if (pc.state === 'direct') {
      const target = new URL(pc.href);
      if (target.protocol === 'https:' && target.hostname.endsWith('.ts.net') && target.port === '8443' && target.pathname === '/control') window.open(target.href, '_blank', 'noopener,noreferrer');
      return;
    }
    setOpenFor(manage ? pc.id : '');
    setConnections(false);
    choose(pc.id);
  }
  useEffect(() => {
    if (!ready || !openFor || selected !== openFor || unavailable || error) return;
    frame.current?.contentWindow.postMessage({ type: 'neyvia-entry-connections', pc: selected }, location.origin);
    setOpenFor('');
  }, [ready, selected, openFor, unavailable, error]);
  useEffect(() => {
    const onMessage = e => {
      if (e.origin === location.origin && e.source === frame.current?.contentWindow && e.data?.pc === selected
          && e.data?.type === 'neyvia-entry-ready') setReady(true);
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [selected]);
  useEffect(() => {
    stopped.current = false;
    window.__neyviaBoot?.ready();
    void refresh();
    const timer = setInterval(() => { if (document.visibilityState === 'visible') void refresh(); }, 15000);
    const returned = () => { if (document.visibilityState === 'visible') void refresh(); };
    document.addEventListener('visibilitychange', returned);
    return () => { stopped.current = true; clearInterval(timer); document.removeEventListener('visibilitychange', returned); };
  }, []);
  const noOnline = !busy && !pcs.some(pc => ['direct', 'online'].includes(pc.state));
  const setupNeeded = pcs.some(pc => !['online', 'unreachable'].includes(pc.state));
  const frameQuery = new URLSearchParams({ ui: 'next', phonePC: selected });
  const updateChat = updateTarget.current.get('chat') || updateTarget.current.get('chatSessionId');
  if (selected === updateTarget.current.get('phonePC') && updateChat) frameQuery.set('chat', updateChat);
  return <main className="nx nx-phone-entry" data-nx-theme={look}>
    <header className="nx-entry-head">
      <img src="/icons/neyvia-mark.svg" width="32" height="32" alt="Neyvia" />
      <button className="nx-entry-picker" onClick={() => { setConnections(false); setChoosing(value => connections || !value); }} aria-expanded={!connections && (choosing || !selected)} aria-label={`Choose a PC${current ? ', ' + current.name : ''}`}>
        <Monitor size={17} aria-hidden="true" /><span>{current ? label(current) : 'Your PCs'}</span><DisclosureIcon open={choosing || !selected} direction="down" />
      </button>
      {ready && !choosing && !connections && !unavailable && !error ? <button className="nx-entry-files" onClick={() => frame.current?.contentWindow.postMessage({ type: 'neyvia-entry-files', pc: selected }, location.origin)}><FolderOpen size={17} />Files</button> : null}
      <button aria-label="Connections" aria-expanded={connections} onClick={() => setConnections(value => !value)}><Plug size={18} aria-hidden="true" /></button>
      <button className="nx-entry-refresh" aria-label="Check PCs again" disabled={busy} onClick={() => void refresh()}><RefreshCw size={18} aria-hidden="true" /></button>
    </header>
    {connections && <Connections pcs={pcs} label={label} manage={pc => openPC(pc, true)} onClose={() => setConnections(false)} />}
    {!connections && (choosing || !selected) && <section className="nx-entry-choice" aria-label="Your PCs">
      <div className="nx-entry-title"><h1>Choose a PC</h1><button aria-expanded={settings} aria-label="PC preferences" onClick={() => setSettings(!settings)}><Settings2 size={18} /></button></div>
      {settings && <div className="nx-entry-prefs">
        <label>Appearance<select value={look} onChange={e => chooseLook(e.target.value)}>
          <option value="star">North Star</option><option value="paper">Paper</option>
          <option value="ember">Ember</option><option value="dark">Forest</option>
        </select></label>
        {pcs.map(pc => <label key={pc.id}>{pc.name}<input aria-label={'Name for ' + pc.name} placeholder={pc.name} maxLength="36" value={names[pc.id] || ''} onChange={event => rename({ ...names, [pc.id]: event.target.value })} /></label>)}
        <label><input type="checkbox" checked={remember} onChange={e => rememberChoice(e.target.checked)} />Open my last paired PC on this device</label>
        <button onClick={() => { rename({}); rememberChoice(false); chooseLook("star"); }}>Reset preferences</button>
      </div>}
      {pcs.map(pc => <button key={pc.id} aria-pressed={pc.id === selected} disabled={!['online','direct'].includes(pc.state)}
        onClick={() => openPC(pc)}>
        <Monitor size={18} aria-hidden="true" /><span><strong>{label(pc)}</strong><small>{label(pc) !== pc.name ? pc.name + ' · ' : ''}{pc.state === 'direct' ? 'Open directly in a new tab' : pc.state === 'online' ? 'Ready through NAS' : descriptions[pc.state] || 'Cannot be reached'}</small></span>
        {pc.state === 'direct' && <ArrowUpRight size={17} />}
      </button>)}
      {pcs.some(pc => pc.state === 'online') && <p>Through the NAS, attach files in chat. To save a result here, select it in Files or Outputs and choose Download.</p>}
      {!pcs.length && busy ? <p role="status">Checking your PCs…</p> : null}
      <PhoneInstall />
    </section>}
    {error || noOnline || unavailable ? <section className="nx-entry-state" role="status">
      <h1>{error ? 'Cannot check your PCs' : noOnline ? setupNeeded ? 'No PC is ready' : 'No PC can be reached' : `${current?.name || 'This PC'} is not available`}</h1>
      <p>{(error ? (<ErrorNotice error={error} />) : setupNeeded ? 'Check the PC list for pairing or update steps. Keep Tailscale on, then check again.' : 'Keep Tailscale on. Open Neyvia on a paired PC, then check again.')}</p>
      {selected ? <p>Nothing will be sent to another PC. Check your chat before trying an interrupted action again.</p> : null}
      {pcs.some(pc => pc.state === 'online' && pc.id !== selected) ? <button onClick={() => setChoosing(true)}>Choose another PC</button> : null}
      <button disabled={busy} onClick={() => void refresh()}>{busy ? 'Checking…' : 'Check again'}</button>
    </section> : null}
    {selected ? <iframe ref={frame} key={`${selected}:${generation}`} title={`Neyvia on ${current?.name || 'your PC'}`} src={`/control?${frameQuery}`}
      className={error || unavailable || choosing || connections ? 'nx-entry-frame is-covered' : 'nx-entry-frame'}
      onLoad={() => setOpened(true)} allow="microphone; clipboard-read; clipboard-write" allowFullScreen /> : null}
    {selected && !opened && !error && !unavailable ? <p className="nx-entry-loading" role="status">Opening {current?.name}…</p> : null}
  </main>;
}

void registerNeyviaPwa();
createRoot(document.getElementById('root')).render(<PhoneEntry />);
