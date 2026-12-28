import { useEffect, useRef, useState } from "react";
import { Gauge, RefreshCw } from "lucide-react";
import { callTool } from "./nxBus.js";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Icon, IconButton, Spinner } from "./nxPrimitives.jsx";
import "./nxToolFriction.css";

// How tools feel: what agents said about the tools at the end of their turns (tool_feelings.py), next to what Neyvia
// measured about the same calls. Felt is never proof; the screen says so and keeps the two apart.

const count = (value, word) => `${value || 0} ${word}${(value || 0) === 1 ? "" : "s"}`;
const KIND_WORDS = { confusing: "confusing", slow: "slow", missing: "something missing", misleading: "misleading", good: "worked well" };
const when = value => value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString() : "";
// The tool answer arrives inside a tool receipt, which has a schema of its own: go down to the board (or the action's
// own answer), never stop at the receipt.
const BOARD = "neyvia.tool-feelings.v1";
const unwrap = answer => {
  let value = answer;
  for (let i = 0; i < 4 && value && value.schema !== BOARD && (value.result || value.data); i += 1) value = value.result || value.data;
  return value;
};

function FeltCounts({ felt }) {
  const parts = Object.entries(felt || {}).filter(([, count]) => count > 0);
  if (!parts.length) return null;
  return <p className="nx-friction-counts">{parts.map(([kind, count]) => (
    <span key={kind} data-kind={kind}>{count} {KIND_WORDS[kind] || kind}</span>
  ))}</p>;
}

function Measured({ measured }) {
  if (!measured) return <p className="nx-friction-measured">Measured: no calls recorded for this tool yet.</p>;
  const bits = [`${measured.calls ?? 0} calls`];
  if (measured.argumentErrors) bits.push(`${measured.argumentErrors} with wrong arguments`);
  if (measured.userCorrections) bits.push(`${measured.userCorrections} corrected by you`);
  if (measured.p50LatencyMs) bits.push(`usually ${Math.round(measured.p50LatencyMs)} ms`);
  return <p className="nx-friction-measured">Measured: {bits.join(", ")}.</p>;
}

function ToDo({ asks, busy, onClose }) {
  if (!asks?.length) return null;
  return (
    <div className="nx-friction-todo">
      <p><b>To do: what agents asked for</b></p>
      <ul>{asks.map(item => (
        <li key={item.id}><span>{item.ask} <small>· {when(item.at)}</small></span>
          <button type="button" disabled={busy} onClick={() => onClose(item.id)}>Done</button></li>
      ))}</ul>
    </div>
  );
}

function ToolRow({ row, busy, onUndo, onClose }) {
  return (
    <article className="nx-friction-row" aria-label={row.tool}>
      <header>
        <strong title={row.tool}>{row.tool.replace(/^neyvia\./, "")}</strong>
        <small>{row.kind} · {row.chats === 1 ? "1 chat" : `${row.chats} chats`}</small>
      </header>
      <FeltCounts felt={row.felt} />
      <ul className="nx-friction-quotes">
        {row.latest.map((note, index) => (
          <li key={`${note.at}-${index}`} data-kind={note.kind}>
            <span>{KIND_WORDS[note.kind] || note.kind}:</span> {note.words}
            <small> · {note.harness && note.harness !== "unknown" ? `${note.harness}, ` : ""}{when(note.at)}</small>
          </li>
        ))}
      </ul>
      <Measured measured={row.measured} />
      <ToDo asks={row.todo} busy={busy} onClose={onClose} />
      {row.added ? (
        <div className="nx-friction-rewrite">
          <p><b>Agents added a line {when(row.added.at)}:</b> {row.added.text}</p>
          <p className="nx-friction-before">It stands after the tool's own description: {row.added.own}</p>
          <button type="button" disabled={busy} onClick={() => onUndo(row.tool)}>Take the line off</button>
        </div>
      ) : null}
    </article>
  );
}

export function NxToolFriction() {
  const [board, setBoard] = useState(null), [error, setError] = useState(""), [busy, setBusy] = useState(false), [done, setDone] = useState("");
  const live = useRef(true);
  const read = async () => {
    try {
      const value = unwrap(await callTool("neyvia.feelings.board", { limit: 60 }));
      if (live.current) { setBoard(value); setError(""); }
    } catch (err) {
      if (live.current) setError(err.message || "The board did not load.");
    }
  };
  useEffect(() => { live.current = true; void read(); return () => { live.current = false; }; }, []);
  const act = async (tool, args, message) => {
    setBusy(true); setDone("");
    try {
      const answer = unwrap(await callTool(tool, args));
      if (answer?.ok === false) throw new Error(answer.error || "That did not work.");
      setDone(message);
      await read();
    } catch (err) {
      setError(err.message || "That did not work.");
    } finally { setBusy(false); }
  };

  if (!board && !error) return <div className="nx-friction nx-friction-loading"><Spinner size={16} /> Reading what agents said about the tools…</div>;
  const totals = board?.totals || {};
  return (
    <section className="nx-friction" aria-label="How tools feel">
      <div className="nx-friction-head">
        <h2><Icon as={Gauge} size={18} /> How tools feel</h2>
        <IconButton icon={RefreshCw} label="Read again" onClick={() => void read()} />
      </div>
      <p className="nx-friction-explain">
        At the end of a working turn, agents say in one short step which tools were confusing, slow, missing something or misleading.
        This is how the tools felt to them, not proof that anything works; the measured line under each tool comes from Neyvia's own records of the calls.
        What they asked a tool to do better waits here as a to-do. It never changes the tool's own description.
      </p>
      {error ? <ErrorNotice message={error} /> : null}
      {done ? <p className="nx-friction-done" role="status">{done}</p> : null}
      {board ? <>
        <p className="nx-friction-totals">
          {count(totals.notes, "note")} from {count(totals.chats, "chat")} · asked {count(totals.asked, "time")}, answered {totals.answered || 0}
          {totals.nothingToReport ? ` · ${totals.nothingToReport} said nothing stood out` : ""}
          {totals.todo ? ` · ${totals.todo} to do` : ""}
        </p>
        <div className="nx-friction-switch">
          {board.on === false ? <span>Switched off on this PC.</span> : board.asking ? (
            <button type="button" disabled={busy} onClick={() => void act("neyvia.feelings.asking", { on: false }, "Agents will no longer be asked at the end of a turn. What they already said stays here.")}>Stop asking agents</button>
          ) : (
            <button type="button" disabled={busy} onClick={() => void act("neyvia.feelings.asking", { on: true }, "Agents will be asked again after turns with real tool work.")}>Ask agents again</button>
          )}
        </div>
        {!board.tools?.length ? <p className="nx-friction-empty">No agent has said anything about the tools yet. Notes appear here after working turns.</p> : null}
        {board.tools?.map(row => <ToolRow key={row.tool} row={row} busy={busy}
          onClose={close => void act("neyvia.feelings.undo", { close }, "Closed. It will not come back.")}
          onUndo={tool => void act("neyvia.feelings.undo", { tool }, "The line is off for every agent within two minutes.")} />)}
        {board.missing?.length ? <section className="nx-friction-missing" aria-label="Tools agents wished for">
          <h3>Tools agents wished they had</h3>
          <ul>{board.missing.map((row, index) => <li key={`${row.at}-${index}`}>{row.words} <small>· {when(row.at)}</small></li>)}</ul>
        </section> : null}
      </> : null}
    </section>
  );
}
