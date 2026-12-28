import { DisclosureIcon, DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Confirm } from "./details/nxDetails.jsx";
import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { ArrowRight, Check, RotateCcw, Upload, X } from "lucide-react";

import "./nxRsiHistory.css";
import { callNx } from "./nxApi.js";
import { Button, Icon } from "./nxPrimitives.jsx";
import { os } from "./nxOsStore.js";

// "What got better": the self-improvement loop's promoted changes, inside the normal chat (orchestration lives in the
// chat, never a separate screen). Each row is a real promotion from the loop's ledger (src/grant_agent/rsi_loop.py,
// rsi_loop_command op history): its before → after measure, who decided (LAYA with its confidence, or you), whether it is
// still live or was rolled back, and the two owner actions that stay owner-only: Roll back, and Publish for a tool that
// sits privately in your library. Changes the loop built but held for you come first, with Keep (it goes live) and
// Don't keep (op decline: it never goes live and its worktree is removed). One read is shared by every open thread and
// refreshed after an action.

let state = { status: "idle", rows: [], error: "", at: 0 }; // replaced, never mutated: React compares snapshots by identity
const listeners = new Set();
const FRESH_MS = 60_000;
const REFRESH_MS = 90_000;

const publish = () => { for (const listener of listeners) listener(); };
const subscribe = listener => { listeners.add(listener); return () => listeners.delete(listener); };
const snapshot = () => state;

export function rsi(payload) { return callNx("rsi_loop_command", payload); }

export async function loadHistory(force = false) {
  if (state.status === "loading") return;
  if (!force && state.at && Date.now() - state.at < FRESH_MS) return;
  state = { ...state, status: "loading" };
  publish();
  try {
    const { rows = [] } = await rsi({ op: "history" });
    state = { status: "ready", rows, error: "", at: Date.now() };
  } catch (error) {
    state = { ...state, status: "error", error: error?.message || "The PC service did not answer.", at: Date.now() };
  }
  publish();
}

export function useRsiHistory() {
  const current = useSyncExternalStore(subscribe, snapshot, snapshot);
  useEffect(() => {
    void loadHistory();
    const timer = setInterval(() => void loadHistory(true), REFRESH_MS); // the loop promotes and rolls back on its own while a chat stays open
    return () => clearInterval(timer);
  }, []);
  return current;
}

function clock(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleString("en-GB", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function decidedLabel(row) {
  const decision = row.decision || {};
  if (row.state === "held") return decision.route === "laya" ? "held by LAYA" : "your call";
  if (row.state === "rolled_back") return row.rolledBackBy === "owner" ? "undone by you" : "undone by itself, it made something worse";
  if (row.decidedBy === "owner") return "kept by you";
  const confidence = typeof decision.confidence === "number" ? ` (${Math.round(decision.confidence * 100)}% sure)` : "";
  return `kept by LAYA${confidence}`;
}

function Row({ row, onChanged }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [confirming, setConfirming] = useState(false);
  const live = row.state !== "rolled_back";
  const waiting = row.state === "held";

  async function act(op) {
    if (busy) return;
    setConfirming(false);
    setBusy(op);
    setError("");
    try {
      const { candidate } = await rsi({ op, candidateId: row.id, ...(op === "rollback" ? { reason: "Rolled back from the What got better card" } : {}) });
      const publishState = candidate?.listing?.publish?.state;
      os.notify({
        level: op === "publish" && publishState !== "proposed" ? "warn" : "info",
        message: op === "keep"
          ? (["promoted", "watched"].includes(candidate?.state) ? `Kept and live: ${row.title}` : `Not live yet: ${candidate?.reason || String(candidate?.state || "see the loop").replaceAll("_", " ")}`)
          : op === "decline" ? `Not kept: ${row.title}`
          : op === "rollback"
          ? (candidate?.state === "rolled_back" ? `Rolled back: ${row.title}` : `Not rolled back: ${candidate?.reason || "see the loop"}`)
          : publishState === "proposed" ? `Proposed to the store: ${row.title} (packaging and signing follow)` : `Publish ${publishState || "failed"}: ${(candidate?.listing?.publish?.problems || [candidate?.listing?.publish?.error || ""]).join("; ")}`,
      });
      onChanged();
    } catch (err) {
      setError(err?.message || "The PC service did not answer.");
    } finally {
      setBusy("");
    }
  }

  const measure = row.measure || {};
  return (
    <li className={`nx-rsi-row is-${row.state}`}>
      <div className="nx-rsi-line">
        <button type="button" className="nx-rsi-more" aria-expanded={open} aria-label={open ? "Hide details" : "Show details"} onClick={() => setOpen(value => !value)}>
          <DisclosureIcon open={open} />
        </button>
        <span className="nx-rsi-title" title={row.title}>{row.title}</span>
        <span className={`nx-rsi-state is-${row.state}`}>{waiting ? "Waits for you" : live ? (row.kind === "tool" ? "New tool" : "In use") : "Undone"}</span>
        <span className="nx-rsi-who">{decidedLabel(row)}</span>
        <span className="nx-rsi-actions">
          {row.canKeep ? <Button size="sm" variant="outline" icon={Check} loading={busy === "keep"} disabled={Boolean(busy)} onClick={() => void act("keep")} title="Keep this change: it goes live now, its contracts run again on the live tree, and LAYA learns you wanted it">Keep</Button> : null}
          {row.canDecline ? <Button size="sm" icon={X} loading={busy === "decline"} disabled={Boolean(busy)} onClick={() => void act("decline")} title="Don't keep it: it never goes live, its worktree is removed, and LAYA learns you did not want it">Don't keep</Button> : null}
          {row.canPublish ? <Button size="sm" icon={Upload} loading={busy === "publish"} onClick={() => void act("publish")}>Publish</Button> : null}
          {row.canRollBack && !confirming ? <Button size="sm" icon={RotateCcw} loading={busy === "rollback"} onClick={() => setConfirming(true)}>Undo it</Button> : null}
        </span>
      </div>
      {confirming ? (
        <Confirm question={`Undo ${row.title}?`} yes="Undo it" icon={RotateCcw} onYes={() => void act("rollback")} onKeep={() => setConfirming(false)}>Neyvia goes back to how it worked before it, and LAYA learns you did not want it.</Confirm>
      ) : null}
      {measure.before || measure.after ? (
        <p className="nx-rsi-measure">
          <span>{measure.before || "before"}</span>
          <Icon as={ArrowRight} size={12} />
          <span>{measure.after || "after"}</span>
        </p>
      ) : null}
      {open ? (
        <div className="nx-rsi-detail">
          <p>{waiting ? `Built and checked, held ${clock(row.heldAt)}` : `In use since ${clock(row.promotedAt)}`}{row.rolledBackAt ? `, undone ${clock(row.rolledBackAt)}` : ""}{row.lastWatch?.at ? `, last checked ${clock(row.lastWatch.at)} (${row.lastWatch.ok ? "contracts pass" : "contracts failed"})` : ""}</p>
          {row.reason ? <p>{row.reason}</p> : null}
          {row.contracts?.length ? <p>Contracts: {row.contracts.join(", ")}</p> : null}
          {row.files?.length ? <p>Files: {row.files.join(", ")}</p> : null}
          {row.listing ? (
            <p>
              Library: {row.listing.state === "listed" ? `private${row.listing.itemId ? ` (${row.listing.itemId})` : ""}` : row.listing.state}
              {row.listing.publish?.state && row.listing.publish.state !== "draft" ? ` · publish ${row.listing.publish.state}${row.listing.publish.problems?.length ? `: ${row.listing.publish.problems.join("; ")}` : ""}` : ""}
            </p>
          ) : null}
        </div>
      ) : null}
      {error ? <p className="nx-rsi-error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
    </li>
  );
}

export function NxRsiHistory({ limit = 6 }) {
  const { status, rows, error } = useRsiHistory();
  const [all, setAll] = useState(false);
  const refresh = useCallback(() => void loadHistory(true), []);
  if (status === "error" && !rows.length) return null; // the chat must not nag when the loop cannot be read
  if (!rows.length) return null;
  const shown = all ? rows : rows.slice(0, limit);
  const waiting = rows.filter(row => row.state === "held").length;
  const back = rows.filter(row => row.state === "rolled_back").length;
  const live = rows.length - waiting - back;
  return (
    <details className="nx-rsi" aria-label="What got better" open={Boolean(waiting) || undefined}>
      <DisclosureSummary><strong>What got better</strong><span>{[waiting ? `${waiting} ${waiting === 1 ? "waits" : "wait"} for you` : "", live ? `${live} in use` : "", back ? `${back} undone` : ""].filter(Boolean).join(", ")}</span></DisclosureSummary>
      <p className="nx-rsi-sub">What Neyvia changed about itself, each one measured first. You can undo any of them.</p>
      {error ? <span className="nx-rsi-error">{(<ErrorNotice error={error} />)}</span> : null}
      <ul className="nx-rsi-list">
        {shown.map(row => <Row key={row.id} row={row} onChanged={refresh} />)}
      </ul>
      {rows.length > limit ? (
        <button type="button" className="nx-rsi-all" onClick={() => setAll(value => !value)}>{all ? "Show fewer" : `Show all ${rows.length}`}</button>
      ) : null}
    </details>
  );
}
