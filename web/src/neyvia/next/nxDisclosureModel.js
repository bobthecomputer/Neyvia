import { checkedProofsEModel } from "./nxProofsEContracts.js";

/** Disclosures point toward hidden content, then down into revealed content. Menus start down. */
export function disclosurePresentation({ open = false, direction = "right", native = false } = {}) {
  const expanded = Boolean(open);
  return checkedProofsEModel("disclosure.presentation", [{ open, direction, native }], {
    expanded: native ? undefined : String(expanded),
    angle: native ? 0 : direction === "down" ? expanded ? 270 : 90 : expanded ? 90 : 0,
  });
}
