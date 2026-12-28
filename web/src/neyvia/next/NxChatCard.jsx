import { useCallback, useState } from "react";
import { DisclosureIcon } from "./NxDisclosure.jsx";
import { Icon, Spinner, local } from "./nxPrimitives.jsx";
import "./nxChatCards.css";

const OPEN_KEY = "cards.open";

/** One card: a header line (icon, title, value, chevron) that opens its body. */
export function ChatCard({ id, icon, title, value = null, tone = "", open, onToggle, children, live = false }) {
  return (
    <section className={`nx-ccard${open ? " is-open" : ""}${tone ? ` is-${tone}` : ""}`} data-card={id} aria-label={title}>
      <button type="button" className="nx-ccard-head" aria-expanded={open} onClick={() => onToggle(id)}>
        <Icon as={icon} size={14} className="nx-ccard-icon" />
        <span className="nx-ccard-title">{title}</span>
        <span className="nx-ccard-value">{live ? <Spinner size={10} /> : null}{value}</span>
        <DisclosureIcon open={open} />
      </button>
      {open ? <div className="nx-ccard-body">{children}</div> : null}
    </section>
  );
}

/** Which cards are open, kept in this browser across chats (Claude Code keeps them the same way). */
export function useOpenCards(initial = []) {
  const [open, setOpen] = useState(() => new Set(local.get(OPEN_KEY, initial)));
  const toggle = useCallback(id => {
    setOpen(current => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id); else next.add(id);
      local.set(OPEN_KEY, next.size ? [...next] : null);
      return next;
    });
  }, []);
  return [open, toggle];
}
