import { useCallback, useEffect, useRef, useState } from "react";
import { appAddress, pageAddress } from "./nxPageAddress.js";
import { needsServiceFetch, serviceOrigin } from "./nxServiceAuth.js";
import { os } from "./nxOsStore.js";
import { openWebLink } from "./nxWebLinks.js";
import { useServiceImageSrc } from "./NxServiceImg.jsx";
import { Button } from "./nxPrimitives.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";

/** { src, error } for a page or file shown by its address (nxPageAddress.js). `again` asks for a new one; the old one stays until it is there. */
export function usePageAddress(url, again = 0) {
  const asks = needsServiceFetch(url);
  const [state, setState] = useState({ url: "", src: "", error: "" });
  useEffect(() => {
    if (!asks) return undefined;
    let live = true;
    pageAddress(url).then(src => { if (live) setState({ url, src, error: "" }); }, error => { if (live) setState({ url, src: "", error: error.message }); });
    return () => { live = false; };
  }, [url, asks, again]);
  if (!asks) return { src: url || "", error: "" };
  return state.url === url ? state : { src: "", error: "" };
}

/** { src, error, code } for an app in a frame. `job` or `application`; neither: nothing is asked. */
export function useAppAddress({ job = "", application = "" }, again = 0) {
  const key = job || application;
  const [state, setState] = useState({ key: "", again: 0, src: "", error: "", code: "" });
  useEffect(() => {
    if (!key) return undefined;
    let live = true;
    appAddress({ job, application }).then(src => { if (live) setState({ key, again, src, error: "", code: "" }); },
      error => { if (live) setState({ key, again, src: "", error: error.message, code: error.code || "" }); });
    return () => { live = false; };
  }, [key, job, application, again]);
  return state.key === key ? state : { again: 0, src: "", error: "", code: "" };
}

const inBrowser = () => openWebLink(`${serviceOrigin()}/control`).catch(() => {});
/** Why an app does not open here, in the PC's own words. An app that works with the sign-in opens in the browser instead. */
export function AppNotHere({ error, code }) {
  return <div className="nx-pane-honest" role="alert">
    <ErrorNotice error={error} />
    {code === "opens_in_browser" ? <Button variant="outline" onClick={() => void inBrowser()}>Open Neyvia in your browser</Button> : null}
  </div>;
}

/** Open a page or file of this PC in a tab of the person's browser. */
export async function openPageTab(url) {
  if (!needsServiceFetch(url)) { globalThis.window.open(url, "_blank", "noopener,noreferrer"); return; }
  try { await openWebLink(await pageAddress(url, { tab: true })); }
  catch (error) { os.notify({ level: "warning", message: `This could not be opened in your browser. ${error.message}` }); }
}
export async function openAppTab(app, url) {
  if (!needsServiceFetch(url)) { globalThis.window.open(url, "_blank", "noopener,noreferrer"); return; }
  try { await openWebLink(await appAddress(app)); }
  catch (error) { os.notify({ level: "warning", message: error.message, ...(error.code === "opens_in_browser" ? { action: { label: "Open Neyvia there", run: inBrowser } } : {}) }); }
}

const SOON = 10000;
/** A film or sound of this PC. An address that ran out while it was paused is asked for again, and it goes on where it was. */
export function useMediaAddress(url) {
  const [again, setAgain] = useState(0);
  const asked = useRef(0);
  const { src, error } = usePageAddress(url, again);
  /** After a load error: true when a new address is on its way. */
  const renew = useCallback(() => {
    if (!needsServiceFetch(url) || Date.now() - asked.current < SOON) return false;
    asked.current = Date.now();
    setAgain(value => value + 1);
    return true;
  }, [url]);
  return { src, error, renew };
}

export function ServiceMedia({ as: Player = "video", src: url, poster, onError, onLoadedMetadata, playerRef = null, ...rest }) {
  const { src, error, renew } = useMediaAddress(url);
  const cover = useServiceImageSrc(poster || "");
  const at = useRef(null);
  const failed = useRef(onError);
  failed.current = onError;
  useEffect(() => { if (error) failed.current?.(); }, [error]);
  return <Player ref={playerRef} src={src || undefined} {...(poster ? { poster: cover || undefined } : {})} {...rest}
    onError={event => {
      const element = event.currentTarget, place = { time: element.currentTime, playing: !element.paused };
      if (renew()) at.current = place; else onError?.(event);
    }}
    onLoadedMetadata={event => {
      const element = event.currentTarget, back = at.current;
      at.current = null;
      if (back) { try { element.currentTime = back.time; } catch { /* it starts again */ } if (back.playing) void element.play().catch(() => {}); }
      onLoadedMetadata?.(event);
    }} />;
}
