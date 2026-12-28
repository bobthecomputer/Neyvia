import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";

import { DisclosureIcon, DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Row } from "./NxPage.jsx";
import { Icon } from "./nxPrimitives.jsx";
import "./nxSettings.css"; // here, not in NxSettings: setup, the launcher and a new chat use these rows too

// How a setting is drawn, once: its name says what it changes, one short line when the name is not enough, and the
// control at the end of the row. Anything rarer than that opens under its own row (SettingMore).

/** One setting. The control is the child; `below` is what belongs to it but needs the whole width. */
export function Setting({ title, line = "", children = null, below = null, className = "", ...rest }) {
  return <Row className={`nx-set-item ${className}`} title={title} line={line} actions={children} {...rest}>{below ? <div className="nx-set-below">{below}</div> : null}</Row>;
}

/**
 * A setting with more behind it: the row says what it is set to; pressing it opens the rest right there. What is inside is
 * made the first time it opens (nothing is read for a closed row) unless it is `eager`.
 */
export function SettingMore({ mark = null, title, line = "", value = "", open = false, eager = false, children, className = "", ...rest }) {
  const [opened, setOpened] = useState(open || eager);
  return (
    <details className={`nx-set-more nx-page-row ${className}`} open={open || undefined} onToggle={event => { if (event.currentTarget.open) setOpened(true); }} {...rest}>
      <DisclosureSummary>
        {mark ? <span className="nx-page-row-mark" aria-hidden="true">{mark}</span> : null}
        <span className="nx-page-row-text">
          <span className="nx-page-row-title"><strong>{title}</strong></span>
          {line ? <span className="nx-page-row-line">{line}</span> : null}
        </span>
        {value ? <span className="nx-page-row-meta">{value}</span> : null}
      </DisclosureSummary>
      <div className="nx-set-below">{opened ? children : null}</div>
    </details>
  );
}

/**
 * A row that opens to more of itself: a press anywhere on it opens it, and its one `button` keeps its own press. `below` is
 * what must stay in sight even while it is closed (a sign-in under way, a question, an error).
 */
export function OpenRow({ mark = null, title, line = "", value = "", tone = "", button = null, open, onToggle, below = null, children = null, className = "", ...rest }) {
  return (
    <div className={`nx-page-row nx-set-open ${className}`} data-tone={tone || undefined} {...rest}>
      <div className="nx-page-row-head">
        <button type="button" className="nx-page-row-main" aria-expanded={open} onClick={onToggle}>
          {mark ? <span className="nx-page-row-mark" aria-hidden="true">{mark}</span> : null}
          <span className="nx-page-row-text">
            <span className="nx-page-row-title"><strong>{title}</strong></span>
            {line ? <span className="nx-page-row-line">{line}</span> : null}
          </span>
          {value ? <span className="nx-page-row-meta">{value}</span> : null}
        </button>
        {button ? <div className="nx-page-row-actions">{button}</div> : null}
        <DisclosureIcon open={open} />
      </div>
      {below || open ? <div className="nx-set-below">{below}{open ? children : null}</div> : null}
    </div>
  );
}

/** A row that leads to the screen a setting lives on. */
export function SettingLink({ title, line = "", value = "", onOpen, ...rest }) {
  return <Row className="nx-set-item nx-set-link" title={title} line={line} meta={<>{value}<Icon as={ChevronRight} size={14} /></>} onOpen={onOpen} {...rest} />;
}

/** On or off, with the setting's name for a screen reader. */
export function Switch({ label, checked, onChange, disabled = false, ...rest }) {
  return <input type="checkbox" role="switch" className="nx-set-switch" aria-label={label} checked={Boolean(checked)} disabled={disabled} onChange={event => onChange(event.target.checked)} {...rest} />;
}

/** One of a few named choices, in the platform's own list. options: [{value, label, disabled?}] */
export function Pick({ label, value, options, onChange, disabled = false, ...rest }) {
  return (
    <span className="nx-set-pick">
      <select aria-label={label} value={value} disabled={disabled} onChange={event => onChange(event.target.value)} {...rest}>
        {options.map(option => <option key={option.value} value={option.value} disabled={option.disabled}>{option.label}</option>)}
      </select>
      <Icon as={ChevronDown} size={14} />
    </span>
  );
}

/** What went wrong with a save, under the setting it belongs to. */
export function SettingError({ error }) {
  return error ? <p className="nx-notice is-error" role="alert"><ErrorNotice error={error} /></p> : null;
}
