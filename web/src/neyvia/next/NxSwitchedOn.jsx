import { useState } from "react";
import { Power } from "lucide-react";
import { ErrorNotice, ErrorSummary } from "./NxErrorNotice.jsx";
import { Empty, Fold, Row, Section } from "./NxPage.jsx";
import { Button, StatusDot } from "./nxPrimitives.jsx";
import { os } from "./nxOsStore.js";
import { openItem, restoreRow, runControl, useSwitchedOn } from "./nxSwitchedOnApi.js";
import { controlKind, switchedOnView } from "./nxSwitchedOnModel.js";
import { when } from "./nxWhen.js";
import { PaneLoading } from "./NxPaneLoading.jsx";

/** One thing that stays on: its name, what it does for you, how it stands, and the button that stops it. Pressing the
 *  row opens its own screen or setting. The lesson about this page draws the same row. */
export function SwitchedRow({ item, busy = false, error = "", pressed = false, onControl, onOpen }) {
  const own = ["service", "settings"].includes(controlKind(item));
  return <Row data-switched-on={item.id} title={item.name} where={item.detail} line={error ? <ErrorSummary error={error} /> : item.what} tone={error ? "error" : ""} onOpen={onOpen}
    meta={<span title={item.since ? `Since ${new Date(item.since).toLocaleString("en-GB")}` : undefined}>{item.on ? <StatusDot tone={item.group === "switches" ? "green" : "live"} /> : null}{item.state}</span>}
    actions={own ? <Button size="sm" className={pressed ? "nx-tour-press" : ""} disabled={busy} aria-label={`${item.control.label}: ${item.name}`} onClick={onControl}>{busy ? "One moment" : item.control.label}</Button> : null} />;
}

function Item({ item, onDone }) {
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const act = async () => {
    setBusy(true); setError("");
    try {
      await runControl(item);
      os.notify({ level: "success", message: `${item.name}: ${item.control.label === "Cancel" ? "cancelled" : "done"}` });
      onDone();
    } catch (failure) { setError(failure.message); }
    finally { setBusy(false); }
  };
  return <SwitchedRow item={item} busy={busy} error={error} onControl={act} onOpen={item.pane || item.settings ? () => openItem(item) : undefined} />;
}

/**
 * Running in the background (Activity's menu): everything Neyvia keeps on besides the chats themselves, such as the
 * speech engine, scheduled follow-ups, shared folders and switches in Settings, each with the one button that stops it.
 * At the foot, what is off, and the rows taken out of Activity with Put back.
 */
export function NxSwitchedOn({ revision, removed = [], onChanged }) {
  const { data, error, reload } = useSwitchedOn(revision);
  const view = switchedOnView(data);
  const done = () => { void reload(); onChanged?.(); };
  const putBack = async id => {
    try { await restoreRow(id); onChanged?.(); } catch (failure) { os.notify({ level: "error", message: failure.message }); }
  };
  return <>
    {error && !data ? <p role="alert" className="nx-page-hint"><ErrorNotice error={`Could not read what is on: ${error}`} onRetry={reload} /></p>
      : !data ? <PaneLoading what="what is switched on" shape="rows" compact />
      : view.on ? <p className="nx-visually-hidden" role="status">{view.summary}</p>
      : <Empty icon={Power} title={view.summary} line="The speech engine, follow-ups, shared folders and other things that stay on show here." />}
    {view.groups.map(group => <Section key={group.key} title={group.name}>{group.items.map(item => <Item key={item.id} item={item} onDone={done} />)}</Section>)}
    {view.off.length || removed.length ? <div>
      {view.off.length ? <Fold label={`Off (${view.off.length})`}><div>{view.off.map(item => <Item key={item.id} item={item} onDone={done} />)}</div></Fold> : null}
      {removed.length ? <Fold label={`Removed from Activity (${removed.length})`} data-removed={removed.length}>
        <p className="nx-page-hint">Each one comes back by itself if it does something new.</p>
        <div>{removed.map(row => <Row key={row.id} data-removed-row={row.id} title={row.title || row.id} where={row.by === "autopilot" ? "removed in its chat, for good" : ""}
          meta={row.removedAt ? when(row.removedAt) : null} actions={row.by === "autopilot" ? null : <Button size="sm" onClick={() => putBack(row.id)}>Put back</Button>} />)}</div>
      </Fold> : null}
    </div> : null}
    {view.errors.length ? <p className="nx-page-hint" role="status">Could not read {view.errors.map(row => `${row.group}: ${row.error}`).join(", ")}</p> : null}
  </>;
}
