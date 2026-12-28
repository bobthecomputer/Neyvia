import { useCallback, useEffect, useRef, useState } from "react";
import { MessageSquarePlus, RotateCcw, Undo2, X } from "lucide-react";
import "./nxSuggestion.css";
import { Button, Segmented } from "./nxPrimitives.jsx";
import { when } from "./nxWhen.js";
import { Fold, Menu, Row as PageRow, Section } from "./NxPage.jsx";
import { applyUiAction, os } from "./nxOsStore.js";
import { refreshSuggestion } from "./NxSuggestion.jsx";
import { nightshift } from "./nxNightShiftApi.js";
import { layaText } from "./nxSuggestionModel.js";

// The suggestions Night Shift feeds on (src/grant_agent/neyvia_suggest.py feed): the ones you gave it,
// the ones an agent marked safe for it to take on its own, and what it already took. "Take" sets which
// of those it picks up; budgets, pauses and plan-limit holds still decide when each one runs. Open ones nobody
// has decided on yet wait here too, so a suggestion made outside a chat still has a place to be started from.

const suggestions = payload => nightshift("suggestions", payload);
const TAKE = [
  { value: "auto", label: "Safe ones" },
  { value: "given", label: "Only mine" },
  { value: "off", label: "None" },
];
const TAKES = {
  auto: { title: "Yours, and the ones an agent marked safe", line: "Each one is checked against what you asked for first." },
  given: { title: "Only the ones you put there", line: "The rest wait for you here." },
  off: { title: "None", line: "Not even the ones you put there." },
};
const TASK_WORD = { waiting: "waiting", running: "running", done: "done", blocked: "stuck", needs_review: "needs you" };

// Why a suggestion is held, or that it was approved, in words on the row and never only on hover. The contract
// nightshift.loop.hold-visible (proofs_nightshift_loop) reads this file for it.
function Row({ row, children, note, hold }) {
  const verdict = hold === undefined ? layaText(row) : hold;
  const at = row.layaHold?.at ? when(row.layaHold.at) : "";
  return (
    <PageRow title={row.title} line={note || row.why} actions={children} className="nx-ns-suggest-row">
      {verdict ? (
        <p className={`nx-ns-suggest-hold is-${verdict.tone}`} role="note" title={at ? `Decided ${at}` : undefined}>
          <span className="nx-ns-suggest-hold-chip">{verdict.label}</span>{verdict.note ? `: ${verdict.note.replace(/^LAYA held this for you[:,] (but )?/, "")}` : ""}
        </p>
      ) : null}
    </PageRow>
  );
}

export function NightSuggestions({ revision, onChanged }) {
  const [state, setState] = useState({ status: "loading", data: null, error: "" });
  const [busy, setBusy] = useState("");
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  const load = useCallback(async () => {
    try {
      const [data, open] = await Promise.all([suggestions({ op: "queue" }), suggestions({ op: "list", statuses: ["open"] })]);
      const waiting = (open?.suggestions || []).filter(row => !row.autoEligible);
      if (alive.current) setState({ status: "ready", data: { ...data, waiting }, error: "" });
    } catch (error) {
      if (alive.current) setState(current => ({ ...current, status: current.data ? "ready" : "error", error: error?.message || "Suggestions can't be read." }));
    }
  }, []);
  useEffect(() => { void load(); }, [load, revision]);

  const act = async (key, payload, message) => {
    setBusy(key);
    try {
      const result = await suggestions(payload);
      if (payload.id) refreshSuggestion(payload.id); // the chat's card shows the same change
      if (message) os.notify({ level: "success", message: message(result) });
      await load();
      onChanged?.();
    } catch (failure) { os.notify({ level: "warning", message: failure.message }); }
    finally { setBusy(""); }
  };

  if (state.status === "loading") return null;
  if (state.status === "error") return <Section title="From your chats"><p className="nx-page-hint">These can't be read right now.</p><div><Button icon={RotateCcw} onClick={() => void load()}>Try again</Button></div></Section>;
  const { given = [], auto = [], taken = [], waiting = [], policy = {}, nightLive } = state.data || {};
  const take = policy.take || "auto";
  const give = row => void act(row.id, { op: "give", id: row.id, nightShift: { mode: "autonomous" } }, () => "It's on the list");
  const app = policy.harness === "claude-code" ? "Claude Code" : policy.harness === "codex" ? "Codex" : policy.harness === "neyvia" || !policy.harness ? "Neyvia" : policy.harness;
  return (
    <>
      {waiting.length ? (
        <Section title="Waiting for you" count={waiting.length}>
          {waiting.map(row => (
            <Row key={row.id} row={row} note={`${row.why}${row.source && row.source !== "agent" ? `, from ${row.source}` : ""}`}>
              <Button size="sm" variant="outline" disabled={Boolean(busy)} loading={busy === row.id} onClick={() => give(row)}>Put on the list</Button>
              <Menu label={`More for ${row.title}`} items={[
                { id: "chat", label: "Open it as a new chat", icon: MessageSquarePlus, hint: "The brief waits in the box; nothing runs until you send it", onSelect: () => applyUiAction("newchat.open", { prompt: row.brief }) },
                { id: "dismiss", label: "Dismiss it", icon: X, disabled: Boolean(busy), onSelect: () => void act(row.id + ":dismiss", { op: "dismiss", id: row.id }) },
              ]} />
            </Row>
          ))}
        </Section>
      ) : null}
      {given.length ? (
        <Section title="Going on the list">
          {given.map(row => (
            <Row key={row.id} row={row} note={row.nightShiftError ? `Can't go on the list yet: ${row.nightShiftError}` : `You put it there ${when(row.givenAt || row.updatedAt)}`}>
              <Button size="sm" icon={Undo2} disabled={Boolean(busy)} loading={busy === row.id} onClick={() => void act(row.id, { op: "ungive", id: row.id })}>Take back</Button>
            </Row>
          ))}
        </Section>
      ) : null}
      {auto.length ? (
        <Section title="Marked safe by an agent">
          {auto.map(row => (
            <Row key={row.id} row={row} note={row.why}>
              <Button size="sm" variant="outline" disabled={Boolean(busy)} loading={busy === row.id} onClick={() => give(row)}>Put on the list</Button>
            </Row>
          ))}
        </Section>
      ) : null}
      {!given.length && !auto.length && !waiting.length ? (
        <Section title="From your chats"><p className="nx-page-hint">Nothing suggested. When an agent ends with a next step, you can put it on this list from its chat.</p></Section>
      ) : null}
      <Section title="What goes on the list by itself">
        <div className="nx-wk-limit">
          <span>{TAKES[take]?.title || TAKES.auto.title}<small>{take === "auto" && !nightLive ? "It starts after one of your own tasks has run." : TAKES[take]?.line}</small></span>
          <Segmented size="sm" label="Which suggestions go on the list by themselves" value={take} options={TAKE} disabled={Boolean(busy)} onChange={value => void act("policy", { op: "policy", patch: { take: value } })} />
        </div>
        {take === "off" ? null : <div className="nx-wk-limit"><span>Who does them</span><span>{app}, {policy.permissionMode === "read-only" ? "only reads" : policy.permissionMode === "full-access" ? "full access" : "changes files in the project"}</span></div>}
      </Section>
      {taken.length ? (
        <Fold label={`Went on the list before, ${Math.min(8, taken.length)}`}>
          {taken.slice(0, 8).map(row => (
            <Row key={row.id} row={row} note={`${row.takenBy === "auto" ? "By itself" : "By you"}, ${TASK_WORD[row.task?.status] || "no longer there"}${row.task?.reason ? `: ${row.task.reason}` : ""}`} />
          ))}
        </Fold>
      ) : null}
    </>
  );
}
