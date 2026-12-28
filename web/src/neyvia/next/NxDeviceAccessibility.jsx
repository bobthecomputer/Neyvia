import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { createRoot } from 'react-dom/client';
import { callNx, usesFixtures } from './nxApi.js';
import { busClientId } from './nxBus.js';
import { getNx, stopRun, useNx } from './nxStore.js';
import { useOs } from './nxOsStore.js';
import { guestSnapshot, isOwnerRefusal } from './nxOwner.js';
import { local, useFocusTrap } from './nxPrimitives.jsx';
import { CONTROL_DEFAULTS, SETTINGS_KEY, deviceIdentity, renameDevice, rememberOwnership, save, stored } from './nxDeviceContinuity.js';
import './NxDeviceAccessibility.css';

const COMMAND = 'connected_network_chats_command';
const routeChat = () => new URLSearchParams(location.search).get('chat') || '';
const managedTarget = () => new URLSearchParams(location.search).get('task') || routeChat();
const freshId = () => crypto.randomUUID();
const BOOT = Date.now() / 1000;
const BUTTON_ACTIONS = ['none', 'dictation.toggle', 'composer.send', 'run.stop'];
const ACTION_NAMES = { none: 'Unassigned', 'dictation.toggle': 'Dictation on / off', 'composer.send': 'Send / steer', 'run.stop': 'Stop chat' };
const formOnScreen = () => [...document.querySelectorAll('.nx-main .nx-composer')].find(form => !form.closest('[inert]')) || null;

/** One explicit edge per button press. Held buttons, focus loss and reconnects re-arm only after release. */
export function gamepadEdges(previous, pads, active) {
  const next = new Map(); const edges = [];
  for (const pad of pads || []) if (pad?.connected !== false && pad?.buttons) {
    pad.buttons.forEach((button, index) => {
      const key = `${pad.index}:${pad.id}:${index}`;
      const pressed = Boolean(button.pressed || button.value > .5);
      next.set(key, pressed);
      if (active && pressed && previous.has(key) && previous.get(key) === false) edges.push(index);
    });
  }
  return { next, edges };
}

async function applyControl(intent, sessionId) {
  if (document.hidden || !document.hasFocus() || sessionId !== (routeChat() || 'new')) throw new Error('Open and focus the intended chat first.');
  const form = formOnScreen();
  if (!form || !form.getClientRects().length || form.closest('[inert]')) throw new Error('Open the message box and close any dialog first.');
  if (intent.startsWith('dictation.')) {
    const mic = form.querySelector('.nx-mic');
    if (!mic || mic.disabled) throw new Error('Dictation is not ready yet.');
    const listening = mic.getAttribute('aria-pressed') === 'true';
    if (intent === 'dictation.start' && listening || intent === 'dictation.stop' && !listening) return;
    // The existing mic's keyboard path already implements tap-to-toggle.
    mic.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    mic.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', bubbles: true }));
  } else if (intent === 'composer.send') {
    if (!form.querySelector('textarea')?.value.trim()) throw new Error('The message box is empty.');
    const send = form.querySelector('[type="submit"]');
    if (!send || send.disabled) throw new Error('Send is unavailable right now.');
    form.requestSubmit();
  } else if (intent === 'run.stop') {
    const run = getNx().runs[sessionId];
    if (!run || !['queued', 'running', 'waiting_approval', 'waiting_input'].includes(run.state)) throw new Error('There is no active run in this chat.');
    await stopRun(sessionId);
  }
}

function useAnchors() {
  const [anchors, setAnchors] = useState({});
  useEffect(() => {
    let frame = 0; const made = new Set();
    const anchor = (parent, name) => {
      if (!parent) return null;
      let node = parent.querySelector(`:scope > [data-device-anchor="${name}"]`);
      if (!node) { node = document.createElement('div'); node.dataset.deviceAnchor = name; parent.prepend(node); made.add(node); }
      return node;
    };
    const update = () => {
      frame = 0;
      const toolbar = anchor(formOnScreen()?.parentElement, 'toolbar');
      const settings = anchor(document.querySelector('.nx-set-devices-home'), 'settings');
      setAnchors(old => old.toolbar === toolbar && old.settings === settings ? old : { toolbar, settings });
    };
    const observer = new MutationObserver(() => { if (!frame) frame = requestAnimationFrame(update); });
    observer.observe(document.body, { childList: true, subtree: true }); update();
    return () => { observer.disconnect(); cancelAnimationFrame(frame); made.forEach(node => node.remove()); };
  }, []);
  return anchors;
}

/** Preserve DOM order and existing labels; patch only missing names/landmarks. Every patch is reversible. */
export function enhanceChatAccessibility({ focus, reader }) {
  const changed = [];
  const attr = (node, name, value, replace = false) => {
    if (!node || !replace && node.hasAttribute(name)) return;
    if (node.getAttribute(name) === value) return;
    changed.push([node, name, node.getAttribute(name), value]); node.setAttribute(name, value);
  };
  const main = document.querySelector('.nx-main');
  const thread = main?.querySelector('.nx-thread');
  const composer = formOnScreen();
  if (reader) {
    attr(thread, 'role', 'region'); attr(thread, 'aria-label', 'Conversation messages');
    attr(composer, 'aria-label', 'Write and send a message');
    // Resolving .labels can walk the whole document for each control.
    // Only an otherwise unnamed control with a title needs that lookup.
    main?.querySelectorAll(':is(button,input,select,textarea)[title]:not([aria-label],[aria-labelledby])').forEach(node => {
      if (!node.title || node.textContent.trim() || node.labels?.length) return;
      attr(node, 'aria-label', node.title);
    });
  }
  if (focus) {
    attr(thread, 'tabindex', '0'); attr(thread, 'id', 'nx-device-messages');
    attr(composer?.querySelector('textarea'), 'id', 'nx-device-message');
    main?.querySelectorAll('[tabindex]').forEach(node => { if (Number(node.getAttribute('tabindex')) > 0) attr(node, 'tabindex', '0', true); });
  }
  const restore = () => changed.reverse().forEach(([node, name, old, value]) => {
    if (node.getAttribute(name) === value) { if (old == null) node.removeAttribute(name); else node.setAttribute(name, old); }
  });
  restore.count = changed.length; return restore;
}

function DeviceAccessibility() {
  const anchors = useAnchors();
  const [settings, setSettings] = useState(() => ({ ...CONTROL_DEFAULTS, ...stored(SETTINGS_KEY, {}) }));
  const [mapping, setMapping] = useState(() => stored('nx.device.buttons.v1', { 0: 'dictation.toggle', 1: 'run.stop', 2: 'composer.send' }));
  const [device, setDevice] = useState(() => deviceIdentity(busClientId()));
  const [chat, setChat] = useState(managedTarget);
  const [ownership, setOwnership] = useState(null);
  const [canAdopt, setCanAdopt] = useState(false);
  const [version, setVersion] = useState('');
  const [skip, setSkip] = useState('Skip to message box');
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [failure, setFailure] = useState('');
  const dialog = useRef(null); useFocusTrap(dialog, open);
  const currentChat = useRef(chat); currentChat.current = chat;
  const indicator = useOs(state => state.indicators?.accessibilityControl);
  const connection = useNx(state => state.connection);
  const pending = useRef(null);
  const mounted = useRef(true);
  useEffect(() => () => { mounted.current = false; }, []);

  // Nobody asked for this read, so lost contact is not its news: the app says that once, at the top.
  const unread = useRef(''); // what the last read failed with: the next good read takes it back, never another failure

  const refresh = useCallback(async () => {
    const id = currentChat.current;
    // Which device controls a chat is the owner's; another person's account only reads it.
    if (!id || usesFixtures() || guestSnapshot()) { setOwnership(null); return; }
    try {
      const result = await callNx(COMMAND, { continuity: 'status', id, device: deviceIdentity(busClientId()) });
      if (!mounted.current || currentChat.current !== id) return;
      setOwnership(result.ownership); rememberOwnership(id, result.ownership); setCanAdopt(Boolean(result.canAdopt)); setVersion(result.version);
      const was = unread.current; unread.current = '';
      if (was) setFailure(current => (current === was ? '' : current));
    } catch (error) { if (mounted.current && currentChat.current === id && !isOwnerRefusal(error) && error?.code !== 'network') { unread.current = error.message; setFailure(error.message); } }
  }, []);
  useEffect(() => {
    let last = managedTarget();
    const timer = setInterval(() => {
      const next = managedTarget();
      if (next !== last) { last = next; currentChat.current = next; setChat(next); setOwnership(null); setFailure(''); void refresh(); }
    }, 350);
    void refresh();
    const poll = setInterval(() => { if (!document.hidden) void refresh(); }, 3000);
    return () => { clearInterval(timer); clearInterval(poll); };
  }, [refresh]);
  useEffect(() => { if (connection === 'live') void refresh(); }, [connection, refresh]);
  // An error notice's "Ask for control" (a send refused because another device owns this chat) opens this dialog.
  useEffect(() => {
    const show = () => { setOpen(true); void refresh(); };
    window.addEventListener('nx:device-controls', show);
    return () => window.removeEventListener('nx:device-controls', show);
  }, [refresh]);
  useEffect(() => {
    // Register this window's bus client id so the existing voice route can find its optional settings.
    if (usesFixtures()) return;
    void callNx(COMMAND, { continuity: 'settings', device, settings }).catch(error => { if (!isOwnerRefusal(error) && error?.code !== 'network') setFailure(error.message); });
  }, [device, settings]);
  useEffect(() => {
    const root = document.querySelector('.nx-root');
    if (!open || !root) return;
    const was = root.inert; const previous = document.activeElement; root.inert = true;
    dialog.current?.focus();
    return () => {
      root.inert = was;
      requestAnimationFrame(() => { if (previous?.isConnected) previous.focus(); });
    };
  }, [open]);
  useEffect(() => {
    document.documentElement.classList.toggle('nx-device-keyboard', settings.focus);
    return () => document.documentElement.classList.remove('nx-device-keyboard');
  }, [settings.focus]);
  useEffect(() => {
    const cleanups = []; let frame = 0;
    const update = () => { frame = 0; const cleanup = enhanceChatAccessibility(settings); if (cleanup.count) cleanups.push(cleanup); };
    const observer = new MutationObserver(() => { if (!frame) frame = requestAnimationFrame(update); });
    observer.observe(document.body, { childList: true, subtree: true }); update();
    return () => { observer.disconnect(); cancelAnimationFrame(frame); cleanups.reverse().forEach(cleanup => cleanup()); };
  }, [settings.focus, settings.reader]);

  const control = useCallback(async intent => {
    try { setFailure(''); await applyControl(intent, routeChat() || 'new'); setNotice(ACTION_NAMES[intent] || 'Dictation updated.'); }
    catch (error) { setFailure(error.message); }
  }, []);
  useEffect(() => {
    if (!indicator || indicator.clientId !== busClientId() || indicator.issuedAt < BOOT || Date.now() / 1000 - indicator.issuedAt > 30) return;
    const key = `nx.device.voice-receipt.${indicator.controlRequestId}`;
    if (!indicator.controlRequestId || stored(key, false)) return;
    save(key, true); // consume before effect, including a failed action
    if (!settings.voice) { setFailure('Voice commands are off.'); return; }
    if (indicator.sessionId !== (routeChat() || 'new')) { setFailure('The voice command belongs to a different chat.'); return; }
    void control(indicator.intent);
  }, [indicator, settings.voice, control]);
  useEffect(() => {
    if (!settings.controller) return;
    let previous = new Map(); let timer; let wasActive = false;
    const tick = () => {
      const active = !document.hidden && document.hasFocus() && !open;
      if (active !== wasActive) previous = new Map();
      wasActive = active;
      const { next, edges } = gamepadEdges(previous, navigator.getGamepads?.() || [], active);
      previous = next;
      // One action per frame, even if several controllers/buttons are pressed together.
      if (active) { const action = edges.map(index => mapping[index]).find(value => value && value !== 'none'); if (action) void control(action); }
      timer = requestAnimationFrame(tick);
    };
    timer = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(timer);
  }, [settings.controller, mapping, open, control]);

  useEffect(() => {
    const received = ownership?.phase === 'transferred' && ownership?.handoff?.to?.id === device.id
      ? ownership.handoff : ownership?.owner?.id === device.id ? ownership.lastHandoff : null;
    if (!received?.snapshot || received.to.id !== device.id) return;
    const marker = `nx.device.handoff.applied.${received.handoffId}`;
    if (stored(marker, false)) return;
    const snapshot = received.snapshot;
    if (!snapshot.task) {
      const localDraft = formOnScreen()?.querySelector('textarea')?.value || '';
      if (localDraft && localDraft !== snapshot.draft) local.set(`draft.before-handoff.${chat}`, localDraft);
      local.set(`draft.${chat}`, snapshot.draft || ''); local.set(`choice.${chat}`, snapshot.choice || {});
    }
    save(marker, true);
    if (!stored(marker, false)) { setFailure('This browser keeps nothing between pages, so the draft could not be put here. It is still saved on the PC.'); return; }
    // Restore even if the transfer response was lost. A UI reload hydrates the
    // existing composer's model choice as well as its draft, without a new run.
    if (!snapshot.task) location.reload();
  }, [ownership, device.id, chat]);

  const handoff = async operation => {
    if (usesFixtures()) { setFailure('Device handoff needs the live PC service.'); return; }
    setBusy(true); setFailure('');
    const id = chat;
    const draft = chat === routeChat() ? formOnScreen()?.querySelector('textarea')?.value || '' : '';
    const payload = { continuity: operation, id, epoch: ownership?.epoch, device: deviceIdentity(busClientId()),
      ...(operation === 'accept' ? { draft, choice: local.get(`choice.${id}`, {}) } : {}),
      ...(operation === 'transfer' ? { digest: ownership?.handoff?.digest } : {}) };
    // A lost HTTP reply retains the complete request, including the original epoch and draft.
    const key = `nx.device.handoff.pending.${id}`;
    const kept = stored(key, null);
    const request = kept?.continuity === operation && kept.epoch === payload.epoch ? kept : { ...payload, requestId: freshId() };
    pending.current = request; save(key, request);
    try {
      const result = await callNx(COMMAND, request);
      save(key, null);
      if (currentChat.current !== id) return;
      setOwnership(result.ownership); rememberOwnership(id, result.ownership);
      setNotice(operation === 'release' ? 'Handed over. The agent goes on with the same work.' : operation === 'cancel' ? 'It stays where it is.' : '');
    } catch (error) {
      if (error.status >= 400 && error.status < 500 && error.code !== 'action_uncertain') save(key, null);
      setFailure(error.message);
    } finally { setBusy(false); void refresh(); }
  };
  const mine = ownership?.owner?.id === device.id;
  const target = ownership?.handoff?.to?.id === device.id;
  const stateLine = !chat ? 'Open a chat to manage control.' : ownership?.owner
    ? `${mine ? 'This device' : ownership.owner.label} has the chat.${ownership.handoff ? ' It is being handed over.' : ''}` : 'No device has taken this chat. The one you write on gets it.';
  const preferences = <section className="nx-device-preferences" aria-label="Optional accessibility controls">
    <h3>Controls on this device</h3>
    <label>Device name <input value={device.label} onChange={event => setDevice(renameDevice(event.target.value))} /></label>
    {Object.entries({ controller: 'One-press controller buttons', voice: 'Voice commands', focus: 'Keyboard focus and skip links', reader: 'Screen-reader descriptions' }).map(([key, label]) =>
      <label key={key}><input type="checkbox" checked={settings[key]} onChange={event => { const next = { ...settings, [key]: event.target.checked }; save(SETTINGS_KEY, next); setSettings(next); }} />{label}</label>)}
    {settings.controller ? <fieldset><legend>What each button does</legend>{Array.from({ length: 17 }, (_, index) =>
      <label key={index}>Button {index}{[' (A / Cross)', ' (B / Circle)', ' (X / Square)', ' (Y / Triangle)'][index] || ''}
        <select value={mapping[index] || 'none'} onChange={event => { const next = { ...mapping, [index]: event.target.value }; save('nx.device.buttons.v1', next); setMapping(next); }}>
          {BUTTON_ACTIONS.map(action => <option key={action} value={action}>{ACTION_NAMES[action]}</option>)}
        </select></label>)}</fieldset> : null}
    <p>Voice: “toggle dictation”, “start dictation”, “stop dictation”, “send”, “stop”. Commands apply only to the window you spoke to.</p>
    <p>Controller buttons act once per press while this window has focus. Release a held button before using it after reconnect.</p>
  </section>;
  const status = <><p role="status">{stateLine}</p>{notice ? <p role="status">{notice}</p> : null}{failure ? <p role="alert">{(<ErrorNotice error={failure} />)}</p> : null}</>;
  return <>
    {settings.focus ? <nav className="nx-device-skip" aria-label="Skip chat controls"><a href="#nx-device-message" onFocus={() => setSkip(formOnScreen() ? 'Skip to message box' : 'Skip to main content')}
      onClick={event => { event.preventDefault(); const page = document.getElementById('nx-main'); const box = formOnScreen()?.querySelector('textarea'); if (!box && page && !page.hasAttribute('tabindex')) page.tabIndex = -1; (box || page)?.focus(); }}>{skip}</a></nav> : null}
    {/* Above the message box only when there is something to say: another device owns the chat, a handoff is
        under way, or a control action just reported back. Otherwise it opens from the Chat menu (12 Nov). */}
    {anchors.toolbar && (failure || notice || ownership?.handoff || (ownership?.owner && !mine)) ? createPortal(<div className="nx-device-toolbar"><button type="button" onClick={() => setOpen(true)}>Devices and controls</button><span>{ownership?.owner ? `Control: ${ownership.owner.label}` : ''}</span>{failure ? <span role="alert">{(<ErrorNotice error={failure} />)}</span> : notice ? <span role="status">{notice}</span> : null}</div>, anchors.toolbar) : null}
    {anchors.settings ? createPortal(<div>{preferences}<button type="button" onClick={() => setOpen(true)}>Which device controls this chat…</button>{failure ? <p role="alert">{(<ErrorNotice error={failure} />)}</p> : null}</div>, anchors.settings) : null}
    {open ? <div className="nx-device-scrim" onClick={event => { if (event.target === event.currentTarget) setOpen(false); }}>
      <section ref={dialog} className="nx-device-dialog" role="dialog" aria-modal="true" aria-labelledby="nx-device-title" tabIndex={-1}
        onKeyDown={event => { if (event.key === 'Escape') { event.stopPropagation(); setOpen(false); } }}>
        <header><h2 id="nx-device-title">Devices and controls</h2><button type="button" onClick={() => setOpen(false)} aria-label="Close devices and controls">Close</button></header>
        {status}<p>The agent keeps running where it runs. Your draft and model choice move with the chat; attach files again on the other device.</p>
        <div className="nx-device-actions">
          <button type="button" disabled={busy} onClick={() => void refresh()}>Look again</button>
          {chat && !mine && (!ownership?.owner || canAdopt) ? <button disabled={busy} onClick={() => void handoff('acquire')}>Use it here</button> : null}
          {chat && ownership?.owner && !mine && !canAdopt && !ownership.handoff ? <button disabled={busy} onClick={() => void handoff('request')}>Ask to use it here</button> : null}
          {mine && ownership.phase === 'requested' ? <button disabled={busy} onClick={() => void handoff('accept')}>Let {ownership.handoff.to.label} have it</button> : null}
          {target && ownership.phase === 'state_ready' ? <button disabled={busy} onClick={() => void handoff('transfer')}>Take it over here</button> : null}
          {mine && ownership.phase === 'transferred' ? <button disabled={busy} onClick={() => void handoff('release')}>Finish handing it to {ownership.handoff.to.label}</button> : null}
          {ownership?.handoff && (mine || target) ? <button disabled={busy} onClick={() => void handoff('cancel')}>Keep it where it is</button> : null}
        </div>
        {ownership?.handoff?.snapshot ? <p>{ownership.handoff.snapshot.run?.runId ? 'The agent is still working on it.' : 'Nothing is running in it.'}{ownership.handoff.snapshot.draft.length ? ' Your unsent words come along.' : ''}</p> : null}
        {chat && local.get(`draft.before-handoff.${chat}`, '') ? <button type="button" onClick={() => {
          local.set(`draft.${chat}`, local.get(`draft.before-handoff.${chat}`, ''));
          window.dispatchEvent(new CustomEvent('nx:compose', { detail: { sessionId: chat } }));
          setNotice('What you were writing is back in the message box.');
        }}>Bring back what I was writing here</button> : null}
        {preferences}
      </section>
    </div> : null}
  </>;
}

export function installDeviceAccessibility() {
  const container = document.createElement('div'); container.id = 'nx-device-accessibility';
  container.dataset.nxTheme = document.querySelector('.nx-root')?.dataset.nxTheme || 'dark';
  document.body.prepend(container); const root = createRoot(container); root.render(<DeviceAccessibility />);
  return () => { root.unmount(); container.remove(); };
}
