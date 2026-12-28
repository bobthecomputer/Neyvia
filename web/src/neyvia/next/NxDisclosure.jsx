import { forwardRef } from "react";
import { ChevronRight } from "lucide-react";
import { disclosurePresentation } from "./nxDisclosureModel.js";
import "./nxDisclosure.css";

/** Decorative only: the containing button or native summary owns focus and state. */
export function DisclosureIcon({ open, direction = "right", native = false }) {
  const view = disclosurePresentation({ open, direction, native });
  return <i className="nx-disclosure-icon" aria-hidden="true" data-native={native || undefined}
    data-open={view.expanded} style={{ "--nx-disclosure-angle": `${view.angle}deg` }}>
    <ChevronRight size={12} strokeWidth={2} focusable="false" />
  </i>;
}

/** Native details keeps its built-in keyboard, focus and open/closed semantics. */
export const DisclosureSummary = forwardRef(function DisclosureSummary({ children, className = "", ...props }, ref) {
  return <summary ref={ref} className={`nx-disclosure-summary ${className}`} {...props}>
    {children}<DisclosureIcon native />
  </summary>;
});
