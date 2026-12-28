import { NeyviaSourceMarketplace } from "./NeyviaSourceMarketplace.jsx";

/** One store and one lifecycle, hosted by the normal Neyvia stage. */
export function NeyviaMarketplacePanel({ open = false }) {
  return open ? <NeyviaSourceMarketplace /> : null;
}
