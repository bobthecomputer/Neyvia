import { DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useState } from "react";
import { Image } from "lucide-react";
import { Viewer, useSource } from "./NxMedia.jsx";
import { AssetThumb } from "./NxRunBoard.jsx";
import { useRunView, useCachedRunView } from "./nxRunViewApi.js";
import { assetAttachment, assetSource } from "./nxRunViewModel.js";
import { outputGroups, decidedForYou } from "./nxCatchUpModel.js";
import { useChatOutputs } from "./nxChatCardsApi.js";
import { useNx } from "./nxStore.js";
import { CloseButton, Icon, Spinner } from "./nxPrimitives.jsx";
import { OutputLink, outputGallery } from "./NxOutputLink.jsx";
import { SaveHere } from "./NxSaveHere.jsx";
import { MessageMeta } from "./NxCatchUp.jsx";
import { useCatchUpHistory } from "./nxCatchUpHistory.js";
import "./nxOutputsTab.css";

// Home rows use the shared observation if it is already known. A cold row reads only
// when requested, avoiding a full-history request for every chat on the phone home.
/** `shown`: opened from a menu, so the picture itself and no button for it; `onDone` when it closes. */
export function LatestFrame({ sessionId, compact = false, title = "this chat", shown = false, onDone = null }) {
  const [requested, setRequested] = useState(shown);
  const [open, setOpen] = useState(shown);
  const close = () => { setOpen(false); setRequested(false); onDone?.(); };
  const cached = useCachedRunView(sessionId);
  const live = useRunView(!compact || requested ? sessionId : null);
  const state = live.view ? live : cached;
  const { made, read } = outputGroups(state.view?.assets);
  const asset = [...made, ...read].find(row => row.kind === "image" && row.mediaRef);
  const src = useSource(asset ? sessionId : null, asset ? assetAttachment(asset, { thumb: true }) : null);
  const images = outputGallery(state.view?.assets || [], state.view);
  const full = useSource(open && asset ? sessionId : null, open && asset ? assetAttachment(asset) : null);
  // In the open chat, the newest picture the chat published (its Outputs card) wins over a map or reference the agent
  // only read: a forge's normal map was "Latest image" beside the material it made (11 Dec).
  const published = useChatOutputs(compact ? null : { id: sessionId }, true).items.find(row => row.thumb);
  if (!compact && published) {
    return <span className="nx-latest-frame">
      <button type="button" aria-label={`Latest image from ${title}`} title={published.title} onClick={event => { event.stopPropagation(); published.open(); }}>
        <img src={published.thumb} alt="" /><span>Latest image</span>
      </button>
    </span>;
  }
  if (!compact && !asset) return null;
  return <span className={`nx-latest-frame${compact ? " is-compact" : ""}`}>
    {shown ? null : <button type="button" aria-label={`Latest image from ${title}`} title={asset ? `${asset.name} · ${assetSource(asset, state.view)}` : `Latest image from ${title}`} onClick={event => { event.stopPropagation(); setRequested(true); setOpen(true); }}>
      {src ? <img src={src} alt="" /> : <Icon as={Image} size={14} />}{!compact && <span>Latest image</span>}
    </button>}
    {open && asset ? <Viewer src={full} caption={`${asset.name} · ${assetSource(asset, state.view)}`} sessionId={sessionId} items={images} index={Math.max(0, images.findIndex(row => row.key === asset.mediaRef))} alt={asset.name} onClose={close} /> : null}
    {open && !asset ? <span className="nx-latest-status" role="status">{state.status === "loading" || state.status === "idle" ? <><Spinner size={12} /> Reading images…</> : state.error || "No images in the history read so far."}<CloseButton size="xs" label="Close image notice" onClick={close} /></span> : null}
  </span>;
}

export function NxOutputs({ session }) {
  const { view, status, error, stale } = useRunView(session.id, { working: session.status === "working" });
  const published = useChatOutputs(session, true);
  const groups = outputGroups(view?.assets);
  return <section className="nx-outputs-tab nx-scroll" aria-label="Outputs">
    {status === "loading" && !view ? <p role="status"><Spinner size={13} /> Reading this chat’s files…</p> : null}
    {error || stale ? <p role="status">{(error ? (<ErrorNotice error={error} />) : "These files are from the last update.")}</p> : null}
    <h2>Made in this chat</h2>
    {!groups.made.length && !published.items.length && status === "ready" ? <p>No created files have been recorded yet.</p> : null}
    <div className="nx-outputs-grid">{groups.made.map(asset => <figure key={asset.mediaRef || asset.path}>{asset.kind === "image" ? <AssetThumb asset={asset} sessionId={session.id} view={view} size="lg" /> : null}<figcaption><OutputLink asset={asset} sessionId={session.id} view={view} /><small>{assetSource(asset, view)}</small><SaveHere path={asset.path} sha256={asset.sha256} /></figcaption></figure>)}</div>
    {published.error ? <p role="status">{(<ErrorNotice error={published.error} />)}</p> : null}
    {/* Published pictures show as pictures, like the files made here; other published files stay a list of links. */}
    {published.items.some(row => row.thumb) ? <div className="nx-outputs-grid">{published.items.filter(row => row.thumb).map(row => <figure key={row.key}><button type="button" className="nx-rv-thumb is-lg" aria-label={`Open ${row.title}`} onClick={row.open}><img src={row.thumb} alt="" loading="lazy" /></button><figcaption><button type="button" className="nx-output-title" onClick={row.open}>{row.title}</button>{row.detail ? <small>Published {row.detail}</small> : null}</figcaption></figure>)}</div> : null}
    {published.items.some(row => !row.thumb) ? <ul className="nx-output-files">{published.items.filter(row => !row.thumb).map(row => <li key={row.key}><button type="button" onClick={row.open}>{row.title}</button></li>)}</ul> : null}
    <details className="nx-outputs-read"><DisclosureSummary>Read or found · {groups.read.length}</DisclosureSummary><p>References the agents looked at or mentioned. They were not made in this chat.</p><div className="nx-outputs-grid">{groups.read.map(asset => <figure key={asset.mediaRef || asset.path}>{asset.kind === "image" ? <AssetThumb asset={asset} sessionId={session.id} view={view} size="lg" /> : null}<figcaption><OutputLink asset={asset} sessionId={session.id} view={view} /></figcaption></figure>)}</div></details>
    {view?.coverage?.complete === false ? <p>Earlier files are still loading.</p> : null}
  </section>;
}

export function DecidedForYou({ sessionId, onClose }) {
  const hour = useCatchUpHistory(sessionId);
  const items = useNx(state => state.threads[sessionId]?.items) || [];
  const decisions = decidedForYou(items);
  return <section className="nx-decisions nx-scroll" aria-label="Decided for you"><h3>Decided for you</h3>{hour.loading ? <p role="status">Reading decisions from the last hour…</p> : hour.failed ? <p role="alert">Earlier decisions could not be read. <button type="button" onClick={hour.retry}>Try again</button></p> : null}{!decisions.length && !hour.loading ? <p>No Overseer decisions in the loaded history.</p> : decisions.map(item => <article key={item.id}><MessageMeta item={item} /><p>{item.data.text}</p><button type="button" onClick={() => { window.dispatchEvent(new CustomEvent("nx-steer-draft", { detail: { sessionId, text: `Change this Overseer decision:\n“${item.data.text}”\n\nInstead, ` } })); onClose?.(); }}>Overrule</button></article>)}</section>;
}
