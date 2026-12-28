import { useEffect, useMemo, useRef, useState } from "react";
import { DisclosureIcon } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { callNx } from "./nxApi.js";
import { groupItems } from "./nxThreadGroups.js";
import { visibleTranscriptItems } from "./nxTransparencyModel.js";
import { Spinner } from "./nxPrimitives.jsx";

/** The native transcript's recorded overflow, loaded only when opened or cited. */
export function NxThreadMoreActivity({ data, sessionId, appName, level, expanded, onToggle, reveal, Block }) {
  const { turnId, from = 0, count = 0 } = data.more;
  const root = useRef(null);
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState(null);
  const [citation, setCitation] = useState(null);
  const [state, setState] = useState({ busy: false, error: "" });
  useEffect(() => {
    const show = event => {
      if (event.detail?.sessionId !== sessionId || event.detail?.turnId !== turnId) return;
      setCitation({ itemId: event.detail.itemId, request: performance.now() });
      setOpen(true);
    };
    document.addEventListener("nx:judge-citation", show);
    return () => document.removeEventListener("nx:judge-citation", show);
  }, [sessionId, turnId]);
  useEffect(() => {
    if (!open) return undefined;
    let active = true;
    setState(current => ({ ...current, busy: true }));
    callNx("connected_session_turn_activity_command", { id: sessionId, turnId, from })
      .then(result => { if (active) { setRows(result.items || []); setState({ busy: false, error: "" }); } })
      .catch(error => { if (active) setState({ busy: false, error: error.message || "These rows could not be loaded. Try again." }); });
    return () => { active = false; };
  }, [open, sessionId, turnId, from, count]);
  const shownLevel = citation ? "everything" : level;
  const blocks = useMemo(() => rows ? groupItems(visibleTranscriptItems(rows, shownLevel), shownLevel) : [], [rows, shownLevel]);
  useEffect(() => {
    if (!citation || !open || !rows) return undefined;
    const block = blocks.find(row => (row.items || [row.item]).some(item => item?.id === citation.itemId));
    if (!block) { setState({ busy: false, error: "The cited activity row is no longer available in this turn." }); return undefined; }
    reveal([`g:quiet:${block.key}`, `activity.${citation.itemId}`, `reasoning.${block.key}`, `reasoning.${citation.itemId}`]);
    let next;
    const frame = requestAnimationFrame(() => { next = requestAnimationFrame(() => {
      const row = [...(root.current?.querySelectorAll("[data-item-id]") || [])].find(node => node.dataset.itemId === citation.itemId);
      if (!row) return;
      const reduced = row.closest('[data-nx-motion="reduce"]') || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      row.scrollIntoView({ behavior: reduced ? "instant" : "smooth", block: "center" }); row.tabIndex = -1; row.focus({ preventScroll: true });
    }); });
    return () => { cancelAnimationFrame(frame); if (next) cancelAnimationFrame(next); };
  }, [citation, open, rows, blocks, reveal]);
  const total = count || rows?.length || 0;
  return <div ref={root} className={`nx-toolgroup nx-more-activity${open ? " is-open" : ""}`}>
    <button type="button" className="nx-toolgroup-head" aria-expanded={open} onClick={() => setOpen(!open)}>
      <DisclosureIcon open={open} />
      {state.busy ? <Spinner size={11} /> : null}
      <span>{open ? "Hide additional activity" : `Show ${total} more activity ${total === 1 ? "row" : "rows"} from this turn`}</span>
    </button>
    {state.error ? <p className="nx-notice is-error" role="alert"><ErrorNotice error={state.error} /></p> : null}
    {open && rows ? <div className="nx-toolgroup-body">
      {blocks.length ? blocks.map(block => <Block key={block.key} block={block} expanded={expanded} onToggle={onToggle}
        appName={appName} sessionId={sessionId} liveId={null} level={shownLevel} />)
        : <p className="nx-notice">Nothing more was recorded for this turn.</p>}
    </div> : null}
  </div>;
}
