import { createContext, useContext, useEffect, useMemo, useRef, useState } from "react";

// One Menu per screen: an app's own menu (what AppFrame used to draw at the end of its tool line) joins the Menu in the
// title bar, above where the window goes. The stage gives a slot; the app hands its items to it on every draw; the title
// bar draws them again only when what they say changes, and a press always runs the newest item.

export const StageMenuSlot = createContext(null);

const said = items => (items || []).map(item => (item === "-" ? "-" : item ? `${item.id || item.label}|${item.label}|${item.checked}|${item.disabled}|${item.note || ""}` : "")).join("\n");

/** For the stage: the slot to provide, and the app's items to show in the title bar's Menu. */
export function useStageMenuSlot() {
  const latest = useRef([]);
  const [shown, setShown] = useState({ key: "", items: [] });
  const slot = useMemo(() => ({
    offer(items) {
      latest.current = items || [];
      const key = said(items);
      setShown(current => (current.key === key ? current : {
        key,
        items: latest.current.map(item => (item && item !== "-" ? { ...item, onSelect: () => latest.current.find(next => next && (next.id || next.label) === (item.id || item.label))?.onSelect?.() } : item)),
      }));
    },
  }), []);
  return { slot, items: shown.items };
}

/** For an app: hand its menu items to the title bar. Returns false where there is no title bar to take them (then the app draws its own). */
export function useOfferMenu(items) {
  const slot = useContext(StageMenuSlot);
  useEffect(() => { if (slot) slot.offer(items); });
  useEffect(() => () => slot?.offer([]), [slot]);
  return Boolean(slot);
}
