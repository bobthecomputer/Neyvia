import { useState } from "react";
import { Gamepad2, Globe, MousePointer2 } from "lucide-react";

import { callNx, isDesktopApp } from "./nxApi.js";
import { browserCall, openInSearch } from "./nxBrowserApi.js";
import { os, useOs } from "./nxOsStore.js";
import { CloseButton, Icon } from "./nxPrimitives.jsx";
import { NxLiveControl } from "./NxLiveControl.jsx";

// An agent handed the owner something to try (live_view.offer: a build it started hidden, a browser tab, an app
// window). The card says what and why; Take control opens the live view, Not now lets it go. Nothing opens by itself.

const KIND = {
  game: { icon: Gamepad2, what: "a build to play" },
  app: { icon: MousePointer2, what: "an app to try" },
  site: { icon: Globe, what: "a page to try" },
};

export function NxLiveOffer() {
  const offer = useOs(state => state.liveOffer);
  const live = useOs(state => state.live);
  const [opening, setOpening] = useState(false);
  const direct = offer?.kind === "site" && offer.key.startsWith("browser:") && isDesktopApp();
  const take = async () => {
    if (!direct) { os.takeLive(offer); return; }
    setOpening(true);
    try {
      const id = offer.key.slice("browser:".length);
      const state = await browserCall("state");
      const tab = state.tabs?.find(row => row.id === id);
      if (!tab) throw new Error("The agent closed this page.");
      if (tab.private) { os.takeLive(offer); return; }
      if (tab.engine === "obscura") await openInSearch(tab);
      // The service withdraws the offer as soon as the native tab opens.
      // A newer invitation may already be visible by the time this resolves.
      os.openApp("browser", "", `neyvia:tab/${id}`);
      os.dismissLiveOffer(offer.key);
    } catch (error) {
      os.notify({ level: "error", message: error.message || "The browser could not open this tab." });
    } finally { setOpening(false); }
  };
  const notNow = () => {
    if (offer) void callNx("connected_live_command", { id: offer.key, action: "close" }).catch(() => {});
    os.dismissLiveOffer(offer?.key);
  };
  const kind = KIND[offer?.kind] || KIND.game;
  return (
    <>
      {offer && !live ? (
        <section className="nx-live-offer" role="dialog" aria-label={`${offer.by || "An agent"} offers ${kind.what}`}>
          <span className="nx-live-offer-mark"><Icon as={kind.icon} size={17} /></span>
          <span className="nx-live-offer-words">
            <em>{offer.by || "An agent"} offers {kind.what}</em>
            <strong>{offer.title}</strong>
            {offer.note ? <span>{offer.note}</span> : null}
            <span className="nx-live-offer-hint">{direct ? "Open the page in Browser. Private tabs stay isolated." : "Use it here while the agent waits."}</span>
          </span>
          <span className="nx-live-offer-actions">
            <button type="button" className="is-primary" disabled={opening} onClick={take}><Icon as={MousePointer2} size={13} />{opening ? "Opening…" : "Take control"}</button>
            <button type="button" disabled={opening} onClick={notNow}>Not now</button>
          </span>
          {!opening ? <CloseButton size="sm" className="nx-live-offer-close" label="Not now" onClick={notNow} /> : null}
        </section>
      ) : null}
      {live ? <NxLiveControl sessionId={live.key} title={live.title} kind={live.kind} command={live.command} onClose={() => os.closeLive()} /> : null}
    </>
  );
}
