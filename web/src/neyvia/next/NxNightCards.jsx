import { DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
// Night Shift inside the normal chat (ideas 17, 18, 19, 23, 24). Two kinds of card:
// - under a Night Shift call the agent made (nxNightCardsModel.nightCalls): what the scheduler weighs, a colleague's task
//   with its model, memory and answer, recipes to rerun here, the morning review, the initiative's proposals;
// - at the end of the thread (NxNightThreadCards): the morning review and the initiative's proposals for this chat
//   (every chat's in the owner's main chat), with no call needed.
// Every card reads the saved Night Shift record and says what it is in plain words; nothing runs without the owner's click.
import { useCallback, useEffect, useRef, useState } from "react";
import { BookOpen, Check, Gauge, Lightbulb, MoonStar, Play, UserRound, X } from "lucide-react";

import "./nxNightCards.css";
import { Button, Icon, Spinner } from "./nxPrimitives.jsx";
import { needsConnecting } from "./nxErrorModel.js";
import { nightshift } from "./nxNightShiftApi.js";
import { TASK_WORDS, colleagueTask, minutes, modelName, nightCalls } from "./nxNightCardsModel.js";
import { useNx } from "./nxStore.js";

function openChat(id) {
  if (!id) return;
  const params = new URLSearchParams(window.location.search);
  params.set("chat", id); params.delete("view");
  window.history.pushState(null, "", `${window.location.pathname}?${params}`);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

/** Read one Night Shift record now and again every `every` ms while the tab is visible and `live` holds. */
function useRecord(action, payload, every, live = true) {
  const [state, setState] = useState({ data: null, error: "" });
  const key = JSON.stringify(payload);
  const load = useCallback(async () => {
    try { setState({ data: await nightshift(action, JSON.parse(key), { force: true }), error: "" }); }
    catch (failure) { setState(current => ({ ...current, error: failure?.message || "This couldn't be read." })); }
  }, [action, key]);
  useEffect(() => {
    void load();
    if (!every || !live) return undefined;
    const id = setInterval(() => { if (!document.hidden) void load(); }, every);
    return () => clearInterval(id);
  }, [load, every, live]);
  return [state, load];
}

function Card({ icon, kicker, title, children, tone = "", label }) {
  return (
    <section className={`nx-nightcard ${tone}`} aria-label={label || kicker}>
      <header className="nx-nightcard-head"><Icon as={icon} size={13} className="nx-nightcard-mark" /><span className="nx-nightcard-kicker">{kicker}</span></header>
      {title ? <p className="nx-nightcard-title">{title}</p> : null}
      {children}
    </section>
  );
}

// ---------------------------------------------------------------- 17: what Night Shift weighs before it starts work

export function BudgetCard() {
  const [{ data, error }] = useRecord("scheduler", {}, 30000);
  if (!data) return <Card icon={Gauge} kicker="Why something waits">{error ? <p className="nx-nightcard-fine">{(<ErrorNotice error={error} />)}</p> : <p className="nx-nightcard-fine"><Spinner size={11} /> Reading this PC…</p>}</Card>;
  const waiting = data.waiting || [];
  return (
    <Card icon={Gauge} kicker="Why something waits" title="What is looked at before a task starts">
      <ul className="nx-nightcard-lines">{(data.lines || []).map(line => <li key={line}>{line}</li>)}</ul>
      {waiting.length ? (
        <>
          <p className="nx-nightcard-sub">Waiting</p>
          <ul className="nx-nightcard-lines">{waiting.map(row => <li key={row.id}><strong>{row.title || row.id}</strong>: {row.reason}{row.seconds ? ` (for ${minutes(row.seconds)})` : ""}</li>)}</ul>
        </>
      ) : <p className="nx-nightcard-fine">Nothing is waiting.</p>}
      {(data.running || []).length ? <p className="nx-nightcard-fine">Running now: {data.running.map(row => row.title || row.id).join(", ")}</p> : null}
    </Card>
  );
}

// ---------------------------------------------------------------- 18: a colleague called by name

export function ColleagueCard({ taskId }) {
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [{ data, error }, load] = useRecord("colleagues", { op: "result", id: taskId }, 5000, true);
  if (!taskId) return null;
  if (!data) return <Card icon={UserRound} kicker="Colleague">{error ? <p className="nx-nightcard-fine">{(<ErrorNotice error={error} />)}</p> : <p className="nx-nightcard-fine"><Spinner size={11} /> Reading the task…</p>}</Card>;
  const dormant = data.status === "waiting" && !data.armed;
  const start = async () => {
    setBusy(true); setNote("");
    try { await nightshift("start", { ids: [taskId] }); await load(); }
    catch (failure) { setNote(<ErrorNotice error={failure?.message || "It could not start."} />); }
    finally { setBusy(false); }
  };
  const ran = data.ranModel ? modelName(data.ranModel) : "";
  const asked = modelName(data.askedModel) || "its app's default";
  return (
    <Card icon={UserRound} kicker={`${data.name}, this project's colleague`} title={data.title} tone={data.status === "done" || data.status === "needs_review" ? "is-done" : ""}>
      <p className="nx-nightcard-meta">
        <span className="nx-nightcard-chip">{TASK_WORDS[data.status] || data.status}{dormant ? ", not started" : ""}</span>
        <span>Model: {asked}{ran ? (data.modelNote ? ` asked, ${ran} answered` : `, ran on ${ran}`) : ""}</span>
        {data.permissionMode === "read-only" ? <span>Looks only, edits nothing</span> : null}
      </p>
      {data.modelNote ? <p className="nx-nightcard-warn">{data.modelNote}</p> : null}
      {data.preferences ? <p className="nx-nightcard-fine">You told it to always keep to: {data.preferences}</p> : null}
      {data.memoryGiven.length ? (
        <details className="nx-nightcard-more" open={!data.report}><DisclosureSummary>It remembers {data.memoryGiven.length} thing{data.memoryGiven.length === 1 ? "" : "s"} from earlier tasks here</DisclosureSummary>
          <ul className="nx-nightcard-lines">{data.memoryGiven.map(line => <li key={line}>{line}</li>)}</ul></details>
      ) : <p className="nx-nightcard-fine">Nothing remembered about this project yet.</p>}
      {dormant ? (
        <footer className="nx-nightcard-actions">
          <Button size="sm" variant="primary" icon={Play} loading={busy} onClick={() => void start()}>Start {data.name}</Button>
          <span className="nx-nightcard-fine">It works on its own, on its saved model, with its memory. {data.mode === "night" ? "Blocked questions wait for morning." : data.mode === "autonomous" ? "You can answer questions in Needs you." : "It keeps its saved availability instructions."}</span>
        </footer>
      ) : null}
      {data.status === "running" ? <p className="nx-nightcard-fine"><Spinner size={11} /> {data.name} is working.</p> : null}
      {data.report ? <div className="nx-nightcard-report">{data.report}</div> : null}
      {data.learned.length ? <p className="nx-nightcard-fine">Kept in its memory for this project: {data.learned.join("; ")}</p> : null}
      {data.reason && data.status !== "waiting" ? <p className="nx-nightcard-fine">{data.reason}</p> : null}
      {data.sessionId ? <Button size="sm" onClick={() => openChat(data.sessionId)}>Open {data.name}'s chat</Button> : null}
      {note ? <p className="nx-nightcard-warn" role="alert">{note}</p> : null}
    </Card>
  );
}

// ---------------------------------------------------------------- 19: recipes to rerun in this chat's project

export function RecipesCard({ sessionId }) {
  const [{ data, error }, load] = useRecord("recipes", { op: "list" }, 0);
  const [input, setInput] = useState({});
  const [busy, setBusy] = useState("");
  const [done, setDone] = useState({});
  const rerun = async recipe => {
    setBusy(recipe.id);
    try {
      const result = await nightshift("recipes", { op: "rerun", id: recipe.id, mainChatId: sessionId, input: input[recipe.id] || "" });
      setDone(current => ({ ...current, [recipe.id]: result.held ? `It waits: ${result.held}` : "New helpers are starting. Their plan shows in this chat." }));
      await load();
    } catch (failure) { setDone(current => ({ ...current, [recipe.id]: failure?.message || "It could not start." })); }
    finally { setBusy(""); }
  };
  const recipes = data?.recipes || [];
  return (
    <Card icon={BookOpen} kicker="Recipes" title={recipes.length ? "Plans that worked and were kept" : null}>
      {error ? <p className="nx-nightcard-fine">{(<ErrorNotice error={error} />)}</p> : null}
      {data && !recipes.length ? <p className="nx-nightcard-fine">None yet. When a team finishes and you take its work, you can keep its plan.</p> : null}
      {recipes.slice(0, 6).map(recipe => (
        <div key={recipe.id} className="nx-nightcard-recipe">
          <p className="nx-nightcard-title">{recipe.name}</p>
          <p className="nx-nightcard-fine">{recipe.workers.length} worker{recipe.workers.length === 1 ? "" : "s"}; first kept {String(recipe.origin?.acceptedAt || recipe.createdAt || "").slice(0, 10)}; run {(recipe.reruns || []).length} more time{(recipe.reruns || []).length === 1 ? "" : "s"}</p>
          <label className="nx-nightcard-field"><span>What is different this time</span>
            <input className="nx-input" value={input[recipe.id] || ""} placeholder="Nothing" onChange={event => setInput(current => ({ ...current, [recipe.id]: event.target.value }))} /></label>
          <footer className="nx-nightcard-actions">
            <Button size="sm" variant="primary" icon={Play} loading={busy === recipe.id} disabled={Boolean(busy)} onClick={() => void rerun(recipe)}>Run it here</Button>
            {done[recipe.id] ? <span className="nx-nightcard-fine" role="status">{done[recipe.id]}</span> : null}
          </footer>
        </div>
      ))}
    </Card>
  );
}

/** Under an accepted merge desk: save the plan as a recipe, or say plainly why it can't be one. */
export function SaveRecipe({ workId, desk }) {
  const accepted = desk?.status === "accepted";
  const [{ data }, load] = useRecord("recipes", { op: "check", workId }, accepted ? 15000 : 0, accepted);
  const [state, setState] = useState({ busy: false, saved: "", error: "" });
  if (!accepted || !data) return null;
  const save = async () => {
    setState({ busy: true, saved: "", error: "" });
    try { const recipe = await nightshift("recipes", { op: "save", workId }); setState({ busy: false, saved: recipe.name, error: "" }); await load(); }
    catch (failure) { setState({ busy: false, saved: "", error: failure?.message || "Not saved." }); }
  };
  if (!data.enabled) return null;
  if (state.saved || data.saved) {
    return <p className="nx-nightcard-fine" role="status"><Icon as={BookOpen} size={12} /> Kept as a recipe. Ask for your recipes in any chat to run it again.</p>;
  }
  return (
    <div className="nx-nightcard-actions">
      {data.saveable ? <Button size="sm" icon={BookOpen} loading={state.busy} onClick={() => void save()}>Keep this plan as a recipe</Button>
        : <span className="nx-nightcard-fine">Can't be kept as a recipe: {(data.reasons || []).join("; ")}</span>}
      {state.error ? <span className="nx-nightcard-warn" role="alert">{(<ErrorNotice error={state.error} />)}</span> : null}
    </div>
  );
}

// ---------------------------------------------------------------- 23: the morning review

function ReviewBody({ review }) {
  return (
    <>
      <p className="nx-nightcard-sub">Finished</p>
      {review.done.length ? <ul className="nx-nightcard-lines">{review.done.map(row => <li key={row.id}><strong>{row.title}</strong>: {row.proof || "proof saved"}{row.sessionId ? <> <button type="button" className="nx-nightcard-link" onClick={() => openChat(row.sessionId)}>Open</button></> : null}</li>)}</ul>
        : <p className="nx-nightcard-fine">Nothing finished.</p>}
      <p className="nx-nightcard-sub">Left to do</p>
      {review.notDone.length ? <ul className="nx-nightcard-lines">{review.notDone.map(row => <li key={row.id}><strong>{row.title}</strong>: {row.why}{row.sessionId ? <> <button type="button" className="nx-nightcard-link" onClick={() => openChat(row.sessionId)}>Open</button></> : null}</li>)}</ul>
        : <p className="nx-nightcard-fine">Nothing left.</p>}
      {review.risks.length ? <><p className="nx-nightcard-sub">Worth a look</p><ul className="nx-nightcard-lines">{review.risks.map(line => <li key={line}>{line}</li>)}</ul></> : null}
      <p className="nx-nightcard-sub">How much of your plans it used</p>
      <ul className="nx-nightcard-lines">{review.limitsUsed.map(line => <li key={line}>{line}</li>)}</ul>
    </>
  );
}

export function ReviewCard({ sessionId, fromCall = false, onSeen }) {
  const [{ data, error }, load] = useRecord("recap", fromCall ? { op: "read", transcripts: false } : { op: "chat", sessionId }, 60000);
  const [busy, setBusy] = useState(false);
  const review = fromCall ? data?.review : data?.show ? data.review : null;
  if (!review) return fromCall && error ? <Card icon={MoonStar} kicker="While you were away"><p className="nx-nightcard-fine">{(<ErrorNotice error={error} />)}</p></Card> : null;
  const seen = async () => {
    setBusy(true);
    try { await nightshift("recap", { op: "seen" }); await load(); onSeen?.(); } finally { setBusy(false); }
  };
  const still = data.running || data.waiting ? `${data.running || 0} still running, ${data.waiting || 0} waiting` : "";
  return (
    <Card icon={MoonStar} kicker="While you were away" label="While you were away"
      title={`${review.done.length} finished, ${review.notDone.length} left${still ? `, ${still}` : ""}`}>
      <ReviewBody review={review} />
      <footer className="nx-nightcard-actions">
        <Button size="sm" icon={Check} loading={busy} onClick={() => void seen()}>Got it</Button>
      </footer>
    </Card>
  );
}

// ---------------------------------------------------------------- 24: what Neyvia noticed and proposes

function Proposal({ row, onChanged, showChat }) {
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const act = async op => {
    setBusy(op); setNote("");
    try { await nightshift("initiative", { op, id: row.id }); await onChanged(); }
    catch (failure) { setNote(<ErrorNotice error={failure?.message || "That did not work."} />); }
    finally { setBusy(""); }
  };
  const outcome = row.outcome;
  return (
    <div className="nx-nightcard-proposal">
      <p className="nx-nightcard-title">{row.title}</p>
      <p className="nx-nightcard-fine">{row.why}</p>
      {row.message ? <p className="nx-nightcard-quote">It would send: “{row.message}”</p> : null}
      {row.status === "open" && row.action !== "look" ? (
        <footer className="nx-nightcard-actions">
          <Button size="sm" variant="primary" icon={Play} loading={busy === "approve"} disabled={Boolean(busy)} onClick={() => void act("approve")}>{row.action === "stop-and-continue" ? "Stop and continue here" : "Continue this chat"}</Button>
          <Button size="sm" icon={X} loading={busy === "dismiss"} disabled={Boolean(busy)} onClick={() => void act("dismiss")}>Dismiss</Button>
        </footer>
      ) : row.status === "open" ? (
        <footer className="nx-nightcard-actions">
          {row.sessionId ? <Button size="sm" variant="primary" onClick={() => openChat(row.sessionId)}>Open the chat</Button> : null}
          <Button size="sm" icon={X} loading={busy === "dismiss"} disabled={Boolean(busy)} onClick={() => void act("dismiss")}>Dismiss</Button>
        </footer>
      ) : <p className="nx-nightcard-fine">Sent to the chat{outcome ? `: ${String(TASK_WORDS[outcome.status] || outcome.status).toLowerCase()}${outcome.reason && outcome.status !== "running" ? ` (${outcome.reason})` : ""}` : ""}.</p>}
      {showChat && row.sessionId && row.status === "open" && row.action !== "look" ? <button type="button" className="nx-nightcard-link" onClick={() => openChat(row.sessionId)}>Open that chat</button> : null}
      {note ? <p className="nx-nightcard-warn" role="alert">{note}</p> : null}
    </div>
  );
}

export function InitiativeCard({ sessionId, fromCall = false }) {
  const [{ data }, load] = useRecord("initiative", fromCall ? { op: "list" } : { op: "chat", sessionId }, 30000);
  const runs = useNx(state => state.runs);
  const rows = (data?.proposals || []).filter(row => {
    if (row.status !== "open" && !(row.status === "approved" && row.sessionId)) return false;
    // "Continue this chat" would fail the same way until its model or agent is connected; the failed turn above says how.
    if (row.status === "open" && row.kind?.startsWith("chat-") && needsConnecting(row.why)) return false;
    const current = runs[row.sessionId];
    // A newer turn already continued the chat. Keep its old failure receipt in
    // history, without offering to send the obsolete recovery message again.
    return !(row.status === "open" && row.kind?.startsWith("chat-") && row.runId && current?.runId && row.runId !== current.runId);
  });
  const measured = fromCall ? data?.measurement : null;
  if (!rows.length && !measured) return null;
  const main = Boolean(data?.main) || fromCall;
  return (
    <Card icon={Lightbulb} kicker="Neyvia noticed" label="Suggested next steps"
      title={rows.length ? (main ? `${rows.length} thing${rows.length === 1 ? "" : "s"} you could do next` : "A next step for this chat") : "Daily check of itself"}>
      {rows.map(row => <Proposal key={row.id} row={row} onChanged={load} showChat={main} />)}
      {measured ? (
        <div className="nx-nightcard-proposal">
          <p className="nx-nightcard-sub">Checked {String(measured.at || "").slice(0, 16).replace("T", " ")}</p>
          <ul className="nx-nightcard-lines">{(measured.findings || []).map(line => <li key={line}>{line}</li>)}</ul>
        </div>
      ) : null}
    </Card>
  );
}

// ---------------------------------------------------------------- placement in the thread

/** Cards for the Night Shift calls in one thread block; nothing for any other block. */
export function NxNightCards({ block, sessionId }) {
  const calls = nightCalls(block);
  if (!calls.length) return null;
  return calls.map(({ item, call }) => {
    if (call.action === "scheduler") return <BudgetCard key={item.id} />;
    if (call.action === "colleagues") return call.running ? null : <ColleagueCard key={item.id} taskId={colleagueTask(call)} />;
    if (call.action === "recipes") return <RecipesCard key={item.id} sessionId={sessionId} />;
    if (call.action === "recap") return <ReviewCard key={item.id} sessionId={sessionId} fromCall />;
    if (call.action === "initiative") return <InitiativeCard key={item.id} sessionId={sessionId} fromCall />;
    return null;
  });
}

/** The morning review and the initiative's proposals for this chat, at the end of its thread. */
export function NxNightThreadCards({ sessionId }) {
  const [seen, setSeen] = useState(false);
  const last = useRef(sessionId);
  useEffect(() => { if (last.current !== sessionId) { last.current = sessionId; setSeen(false); } }, [sessionId]);
  if (!sessionId) return null;
  return (
    <div className="nx-nightcards-thread">
      {seen ? null : <ReviewCard key={"review" + sessionId} sessionId={sessionId} onSeen={() => setSeen(true)} />}
      <InitiativeCard key={"init" + sessionId} sessionId={sessionId} />
    </div>
  );
}
