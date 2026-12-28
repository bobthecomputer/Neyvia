import { useState } from "react";
import { RotateCw, ShieldCheck } from "lucide-react";
import { Button } from "./nxPrimitives.jsx";
import { Empty } from "./NxPage.jsx";
import { promiseAction, readPromises, useRead } from "./nxChangesApi.js";
import "./nxStillHolds.css";

// What still holds (grant_agent/prove/promises.py): claims earlier turns proved, each with the line of code it rests
// on. The bar under that line is the claim's state: whole while it holds, open where it broke, dashed until someone
// looks, moving while its check runs. Nothing is drawn until there is a claim to keep.

const count = (rows, state) => rows.filter(row => row.state === state).length;

export function holdsLine(rows) {
  const broken = count(rows, "broken"), look = count(rows, "look"), holds = count(rows, "holds");
  if (!broken && !look) return rows.length === 1 ? "1 claim, and it does" : `all ${rows.length} claims`;
  return [broken && `${broken} broken`, look && `${look} to look at`, holds && `${holds} ${holds === 1 ? "holds" : "hold"}`].filter(Boolean).join(", ");
}

function Claim({ row, named, onOpenChat, onChanged }) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [letGo, setLetGo] = useState(null);
  const act = async (action, extra = {}) => {
    setBusy(action); setError("");
    try { onChanged(await promiseAction({ id: row.id, do: action, ...extra })); }
    catch (failure) { setError(failure.message); }
    finally { setBusy(""); }
  };
  const chat = row.state === "broken" && row.brokenBy?.id ? row.brokenBy : row.chat;
  return <li className="nx-holds-claim" data-state={busy === "again" ? "checking" : row.state}>
    <p className="nx-holds-words">{row.claim}</p>
    <p className="nx-holds-state" role="status">{busy === "again" ? "Checking in a copy of the project…" : row.words}{named ? <span> · {row.projectName}</span> : null}</p>
    <div className="nx-holds-line" title={row.restsOn.join(", ")}><code>{row.says || row.restsOn[0]}</code><small>{row.restsOn[0]}{row.restsOn.length > 1 ? ` and ${row.restsOn.length - 1} more` : ""}</small></div>
    <div className="nx-holds-acts">
      <Button size="sm" icon={RotateCw} loading={busy === "again"} disabled={Boolean(busy)} title={`Run: ${row.check}`} onClick={() => act("again")}>Check again</Button>
      {chat?.id && onOpenChat ? <Button size="sm" onClick={() => onOpenChat(chat.id)}>{chat === row.chat ? "Open its chat" : "Open the chat that broke it"}</Button> : null}
      {letGo === null && row.state !== "holds" ? <Button size="sm" disabled={Boolean(busy)} onClick={() => setLetGo("")}>It changed on purpose</Button> : null}
    </div>
    {letGo === null ? null : <form className="nx-holds-why" onSubmit={event => { event.preventDefault(); if (letGo.trim()) act("retire", { why: letGo }); }}>
      <label>What is true now?<input autoFocus value={letGo} maxLength={200} placeholder="Shipping is free above 50" onChange={event => setLetGo(event.target.value)} /></label>
      <Button size="sm" type="submit" loading={busy === "retire"} disabled={!letGo.trim() || Boolean(busy)}>Stop checking it</Button>
      <Button size="sm" onClick={() => setLetGo(null)}>Keep it</Button>
    </form>}
    {error ? <p className="nx-holds-error" role="alert">{error}</p> : null}
  </li>;
}

/** The claims of one project folder, or of every project: each with its name when there is more than one. */
export function useStillHolds(project = "") {
  const { data, reload } = useRead(() => readPromises(project), { every: 120000, deps: [project] });
  const [fresh, setFresh] = useState(null);
  return { rows: (fresh && fresh.from === data ? fresh.rows : data?.promises) || [],
    changed: (row, answer) => { setFresh({ from: data, rows: answer.promises.filter(one => !project || one.project === row.project) }); void reload(); } };
}

export function StillHoldsList({ holds: { rows, changed }, onOpenChat }) {
  const named = new Set(rows.map(row => row.project)).size > 1;
  return <ul className="nx-holds-list">{rows.map(row => <Claim key={row.id} row={row} named={named} onOpenChat={onOpenChat} onChanged={answer => changed(row, answer)} />)}</ul>;
}

/** Every project's claims, as Activity shows them. */
export function NxStillHolds({ onOpenChat }) {
  const holds = useStillHolds();
  return holds.rows.length ? <StillHoldsList holds={holds} onOpenChat={onOpenChat} />
    : <Empty icon={ShieldCheck} title="No claim to keep an eye on yet" line="When a chat proves something about your code, it is listed here and checked again after every change." />;
}
