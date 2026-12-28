import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useState, useSyncExternalStore } from 'react';
import { Download } from 'lucide-react';
import { Button } from './nxPrimitives.jsx';
import { isDesktopApp } from './nxApi.js';
import { installSnapshot, subscribeInstall, phoneInstallPlatform, requestPhoneInstall } from '../../phoneInstall.js';

export function PhoneInstall({ entryUrl = '' }) {
  const install = useSyncExternalStore(subscribeInstall, installSnapshot);
  const [open, setOpen] = useState(false);
  const [message, setMessage] = useState('');
  const platform = phoneInstallPlatform(navigator, window.matchMedia('(display-mode: standalone)').matches);
  if (isDesktopApp() || platform === 'other') return null;
  let shared;
  try { shared = entryUrl ? new URL(entryUrl, window.location.href) : null; } catch { shared = null; }
  if (shared && shared.origin !== window.location.origin && shared.protocol === 'https:' && shared.hostname.endsWith('.ts.net')) return <div className="nx-phone-install">
    <p className="nx-set-said">Use your shared address before adding Neyvia to Home Screen.</p>
    <a className="nx-btn nx-btn-outline nx-btn-md" href={shared.href}>Open Neyvia for all PCs</a>
  </div>;
  if (platform === 'installed') return <p className="nx-set-said" role="status">Neyvia is open as an app.</p>;
  if (install.installed) return <p className="nx-set-said" role="status">Neyvia was added. Open its Home Screen icon.</p>;
  async function add() {
    setOpen(true); setMessage('');
    if (!install.prompt || !window.isSecureContext) return;
    try {
      const outcome = await requestPhoneInstall();
      setMessage(outcome === 'accepted' ? 'Finish adding Neyvia in your browser.' : 'You can add Neyvia later.');
    } catch { setMessage(<ErrorNotice error={'The browser could not open installation. Use its menu below.'} />); }
  }
  return <div className="nx-phone-install">
    <div className="nx-set-buttons">
      <Button variant="outline" icon={Download} onClick={() => void add()} aria-expanded={open}>Add Neyvia to Home Screen</Button>
    </div>
    {open ? <div className="nx-set-said" role="status">
      {!window.isSecureContext ? <p>Open Neyvia's private HTTPS address first. Your browser cannot install this connection.</p> : <>
        <p>{platform === 'ios' ? 'In Safari, open Share and choose Add to Home Screen. Keep Open as Web App on if Safari offers it, then tap Add.' : 'In Chrome, open the menu and choose Add to Home screen, then Install. If Chrome offers a shortcut instead, finish that step in its menu.'}</p>
        <p>Open Neyvia from its Home Screen icon to use it without the browser bar.</p>
      </>}
      {message ? <p>{message}</p> : null}
    </div> : null}
  </div>;
}
