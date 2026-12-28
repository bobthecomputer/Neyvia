import { ErrorNotice } from "./next/NxErrorNotice.jsx";
import {useEffect, useRef, useState} from 'react';
import {ExternalLink, Link2, Maximize2, Minimize2, RefreshCw, RotateCw, Smartphone} from 'lucide-react';
import {Button, IconButton} from './next/nxPrimitives.jsx';
import {safeReceiptHref} from './neyviaRunActivity.js';
import './neyviaDevicePreview.css';

export function NeyviaDevicePreview({url = '', appName = 'Your app', running = false, starting = false, onOpenUrl}) {
  const [landscape, setLandscape] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [revision, setRevision] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [address, setAddress] = useState('');
  const [error, setError] = useState('');
  const [scale, setScale] = useState(1);
  const screen = useRef(null);
  useEffect(() => {
    const element=screen.current;
    if (!element) return;
    const observer=new ResizeObserver(() => setScale(element.clientWidth/(landscape?780:390)));
    observer.observe(element);
    return () => observer.disconnect();
  }, [landscape]);
  const href = running ? safeReceiptHref(url) : '';
  useEffect(() => setLoaded(false), [href, revision]);
  useEffect(() => {
    if (!expanded) return;
    const close = event => {if (event.key === 'Escape') setExpanded(false);};
    window.addEventListener('keydown', close);
    return () => window.removeEventListener('keydown', close);
  }, [expanded]);
  return <section className="neyvia-device-preview" data-device-preview="true" data-expanded={expanded} aria-label={`${appName} device preview`}>
    <header className="neyvia-device-toolbar">
      <span role="status">{href ? loaded ? 'You can use it here' : 'Opening' : ''}</span>
      {href && <IconButton icon={RefreshCw} label="Reload app" onClick={() => setRevision(value => value + 1)}/>}
      <IconButton icon={RotateCw} label={landscape ? 'Use portrait orientation' : 'Use landscape orientation'} onClick={() => setLandscape(value => !value)}/>
      <IconButton icon={expanded ? Minimize2 : Maximize2} label={expanded ? 'Restore device preview' : 'Expand device preview'} aria-pressed={expanded} onClick={() => setExpanded(value => !value)}/>
      {onOpenUrl && <IconButton icon={Link2} label="Connect a running app" aria-expanded={connecting} onClick={() => setConnecting(value => !value)}/>}
      {href && <a className="nx-iconbtn nx-iconbtn-md" href={href} target="_blank" rel="noreferrer" aria-label="Open app in a new tab" title="Open app in a new tab"><ExternalLink size={16}/></a>}
    </header>
    {connecting && <form className="neyvia-device-connect-form" onSubmit={event => {event.preventDefault(); const target=safeReceiptHref(address); if (!/^https?:\/\//i.test(target)) {setError('Enter an http or https address.');return;} onOpenUrl?.(target);setConnecting(false);setError('');}}><label className="nx-desk-field"><span>Running app URL</span><input className="nx-input" type="url" placeholder="http://localhost:3000" value={address} onChange={event=>setAddress(event.target.value)} required autoFocus/></label><Button type="submit">Open app</Button>{error && <span role="alert">{(<ErrorNotice error={error} />)}</span>}</form>}
    <div className="neyvia-device-stage">
      <div className="neyvia-device-frame" data-orientation={landscape ? 'landscape' : 'portrait'}>
        <div className="neyvia-device-camera" aria-hidden="true"/>
        <div className="neyvia-device-screen" ref={screen}>{href ? <iframe key={`${href}:${revision}`} src={href} title={`${appName} interactive web preview`} onLoad={() => setLoaded(true)} style={{width:landscape?780:390,height:landscape?390:780,transform:`scale(${scale})`}}/> : <div className="neyvia-device-empty"><Smartphone size={28}/><strong>{starting ? 'Starting' : 'Nothing running'}</strong></div>}</div>
        <span className="neyvia-device-home" aria-hidden="true"/>
      </div>
    </div>
  </section>;
}
