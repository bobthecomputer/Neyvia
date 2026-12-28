import { useEffect, useId, useMemo, useRef, useState } from "react";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { awayNotice } from "./nxErrorModel.js";
import { Button, Spinner } from "./nxPrimitives.jsx";
import { Fold } from "./NxPage.jsx";
import { AnswerRow } from "./NxAnswerRow.jsx";
import { answerRun, useNx } from "./nxStore.js";
import { useQuestionTarget } from "./nxQuestionTarget.js";
import { commandText } from "./nxCommandText.js";
import { pendingContext, recommendedMark } from "./nxQuestionContext.js";
import { folderWords } from "./nxFolderWords.js";
import { parsePatch } from "./nxWorkspaceModel.js";
import { DiffRows, flatten } from "./NxWorkspaceDiff.jsx";
import "./nxPendingCard.css";

// The one thing on the screen that is raised: a question or an approval. What is asked, then the answers as numbered
// rows, each with what it does, the recommended one first. 1, 2, 3 answer from the keyboard, by the rules below.

// An edit approval whose detail carries a unified diff (OpenCode's edit tool) shows the change itself, not its JSON.
function proposedChange(detail) {
  try {
    const value = JSON.parse(detail);
    const diff = typeof value?.diff === "string" ? value.diff : "";
    if (!diff.includes("@@")) return null;
    const parsed = parsePatch(diff);
    return parsed.files.length ? { path: value.filepath || value.filePath || value.path || parsed.files[0].newPath || "", rows: flatten(parsed) } : null;
  } catch { return null; }
}

function ProposedChange({ change }) {
  return <div className="nx-pending-change">
    <p className="nx-tool-cwd">Change to {change.path.split(/[\\/]/).pop()}</p>
    <div className="nx-diff nx-scroll" role="region" aria-label={`Proposed change to ${change.path}`} tabIndex={0}>
      <div className="nx-diff-body"><DiffRows rows={change.rows} /></div>
    </div>
  </div>;
}

const PRIVATE_CHAT_FOLDER = /[\\/]\.neyvia[\\/]chats[\\/][a-f0-9]{24}[\\/]?$/i;
const placeWords = cwd => PRIVATE_CHAT_FOLDER.test(cwd) ? "this chat's private folder" : folderWords(cwd.split(/[\\/]/).filter(Boolean).pop() || cwd, cwd);
const valueOf = option => option?.label ?? option?.value ?? String(option);
const editable = element => Boolean(element?.closest?.("input, textarea, select, [contenteditable='true']"));

// ---- the number keys. An answer can run a command, so a "1" that was meant for something else must never be one.
// They work only while the card itself has the keyboard (its numbers are lit then), never from a box, a menu, an app or
// the page. The question and the answer must be on screen and have been there for SEEN_MS, and a key held down is no
// answer. A press lights its row and answers HOLD_MS later: Esc, a click elsewhere or any other key takes it back, and a
// message that happened to start with the digit gets it.
const SEEN_MS = 900, HOLD_MS = 600, BOX_REST_MS = 3000;

let boxUsedAt = -Infinity;
if (typeof document !== "undefined") for (const type of ["keydown", "pointerdown"]) document.addEventListener(type, event => { if (editable(event.target)) boxUsedAt = performance.now(); }, true);

/** Nothing has the keyboard, or only a message box that is empty and was left alone for a moment: then the card may take it. */
function keyboardIsFree() {
  const at = document.activeElement;
  return !at || at === document.body || (at.matches?.(".nx-composer textarea") && !at.value && performance.now() - boxUsedAt > BOX_REST_MS);
}

/** On screen with nothing over it. */
function canBeSeen(element) {
  const box = element?.getBoundingClientRect();
  const hit = box?.height && document.elementFromPoint(box.left + Math.min(box.width / 2, 40), box.top + box.height / 2);
  return Boolean(hit && element.contains(hit));
}

/** Put words in the chat's message box and the caret behind them, as if they were typed there. */
function typeInMessageBox(card, words) {
  const box = (card.closest(".nx-work-chat") || document.querySelector(".nx-main"))?.querySelector(".nx-composer textarea");
  if (!box) return;
  box.focus();
  if (words) { box.setSelectionRange(box.value.length, box.value.length); document.execCommand("insertText", false, words); }
}

/** The keys of one card: `rows` as they are numbered, `busy` while an answer is on its way. Returns the row that is about to answer. */
function useNumberKeys({ target, rows, busy, off, requestId }) {
  const [held, setHeld] = useState("");
  const hold = useRef(null), seenAt = useRef(0);
  const drop = () => { clearTimeout(hold.current?.timer); hold.current = null; setHeld(""); };
  useEffect(() => {
    if (off || window.matchMedia("(hover: none)").matches) return undefined;
    // The clock starts again whenever the card comes back into view: scrolled to, or the window picked up again.
    const appeared = () => { seenAt.current = performance.now(); drop(); };
    appeared();
    const eye = new IntersectionObserver(([entry]) => { if (entry.isIntersecting) appeared(); });
    eye.observe(target.current);
    window.addEventListener("focus", appeared);
    const take = () => { if (!keyboardIsFree()) return false; target.current?.focus({ preventScroll: true }); return true; };
    // The person had just used the message box: ask again once it has rested.
    const again = take() ? null : setInterval(() => { if (take()) clearInterval(again); }, 500);
    return () => { clearInterval(again); eye.disconnect(); window.removeEventListener("focus", appeared); drop(); };
  }, [requestId, off]); // eslint-disable-line react-hooks/exhaustive-deps
  const onKeyDown = event => {
    const card = target.current;
    if (off || !card || event.defaultPrevented || event.nativeEvent.isComposing || event.ctrlKey || event.metaKey || event.altKey || editable(event.target)) return;
    const waiting = hold.current;
    if (waiting && event.key !== "Shift") {
      drop();
      if (event.repeat) { event.preventDefault(); return; } // the key stayed down: nobody presses an answer like that
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); return; }
      if (event.key.length === 1) { typeInMessageBox(card, waiting.digit); return; }
    }
    const row = /^[1-9]$/.test(event.key) ? rows[Number(event.key) - 1] : null;
    if (row) {
      event.preventDefault();
      const answer = card.querySelectorAll(".nx-option")[Number(event.key) - 1];
      if (event.repeat || busy || performance.now() - seenAt.current < SEEN_MS || !canBeSeen(card.querySelector("header")) || !canBeSeen(answer)) return;
      hold.current = { digit: event.key, timer: setTimeout(() => { hold.current = null; setHeld(""); void row.run(); }, HOLD_MS) };
      setHeld(row.key);
    } else if (event.key.length === 1 && event.key !== " " && document.activeElement === card) typeInMessageBox(card, "");
  };
  const onBlur = event => { if (!event.currentTarget.contains(event.relatedTarget)) drop(); };
  return { held, onKeyDown, onBlur, onPointerDown: drop };
}

// Answers written but not sent, by question, so another chat or a closed panel does not lose them. In this page's memory
// only, never saved: some answers are secrets. The oldest go first when many pile up.
const unsent = new Map();
function keepUnsent(requestId, answers) {
  unsent.delete(requestId);
  if (Object.values(answers).some(value => value.length)) unsent.set(requestId, answers);
  if (unsent.size > 20) unsent.delete(unsent.keys().next().value);
}
/** What is sent for one question: the picked answers and the typed one, joined with commas when several may be picked. */
const answerText = value => (Array.isArray(value) ? value.map(part => part.trim()).filter(Boolean).join(", ") : String(value || ""));

// A provider may number its questions from 1 on each turn. The draft,
// keyboard timer and in-flight response all belong to one specific card.
export function PendingCard(props) {
  const runId = useNx(state => state.runs[props.sessionId]?.runId || "");
  const identity = JSON.stringify([props.sessionId, runId, props.request.requestId]);
  return <PendingForm key={identity} {...props} runId={runId} identity={identity} />;
}

let lastPointerAnswer = null;
function PendingForm({ sessionId, request, appName, compact = false, inThread = false, runId, identity }) {
  const target = useQuestionTarget(request.requestId);
  const nameId = useId();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [answers, setAnswers] = useState(() => unsent.get(identity) || {});
  useEffect(() => { keepUnsent(identity, answers); }, [identity, answers]);
  const [why, setWhy] = useState(false);
  const sending = useRef(false);
  const respond = async (decision, submitted, chosen = decision) => {
    if (sending.current) return;
    sending.current = true;
    setBusy(chosen); setError("");
    try { await answerRun(sessionId, { decision, ...(submitted ? { answers: submitted } : {}) }, request.requestId, runId); unsent.delete(identity); setAnswers({}); }
    catch (failure) { setError(awayNotice(failure, "answer") || failure?.message || "That answer didn't reach the app. Try again."); }
    finally { sending.current = false; setBusy(""); }
  };
  const connection = useNx(state => state.connection);
  useEffect(() => { if (connection === "live") setError(current => (current?.away ? "" : current)); }, [connection]);
  const questions = request.questions || [];
  const choices = request.choices?.length ? request.choices : ["approve", "deny"];
  const items = useNx(state => state.threads[sessionId]?.items);
  const session = useNx(state => state.sessions[sessionId]);
  const context = useMemo(() => pendingContext(request, { items, title: session?.title, cwd: session?.cwd }), [request, items, session?.title, session?.cwd]);
  // A Codex connected-service confirmation has kind question and no fields.
  const approval = request.kind === "approval" || !questions.length;
  const given = typeof request.given === "string" ? request.given : request.given ? JSON.stringify(request.given, null, 2) : "";
  const change = useMemo(() => (request.detail ? proposedChange(request.detail) : null), [request.detail]);
  const pick = String(context?.recommended?.choice || "").toLowerCase(), because = !context?.derived && context?.recommended?.why || "";
  const effectOf = label => context?.options?.find(option => option.label.toLowerCase() === String(label).toLowerCase())?.effect || "";
  // One question with answers to pick from is settled by one press; several wait for Send.
  const only = !approval && questions.length === 1 && questions[0].options?.length && !questions[0].multiSelect ? questions[0] : null;
  const first = rows => [...rows].sort((a, b) => Number(b.recommended) - Number(a.recommended));
  const rowsOf = question => first((question.options || []).map(option => {
    const value = valueOf(option), mark = recommendedMark(value);
    return { key: value, value, label: mark.label, recommended: mark.recommended || mark.label.toLowerCase() === pick, effect: option?.description || effectOf(mark.label) };
  }));
  const decisions = approval ? first([
    choices.includes("approve") && { key: "approve", label: "Approve", effect: effectOf("Approve"), run: () => respond("approve") },
    choices.includes("deny") ? { key: "deny", label: "Deny", effect: effectOf("Deny"), run: () => respond("deny") }
      : choices.includes("cancel") && { key: "cancel", label: "Don't allow", effect: "Refuses, and stops this turn so you can say what to do instead.", run: () => respond("cancel") },
  ].filter(Boolean).map(row => ({ ...row, recommended: row.label.toLowerCase() === pick }))) : [];
  const numbered = approval ? decisions : only ? rowsOf(only).map(row => ({ ...row, run: () => respond("approve", { [only.id]: row.value }, row.value) })) : [];

  const { held, ...keys } = useNumberKeys({ target, rows: numbered, busy: Boolean(busy), off: compact, requestId: request.requestId });

  const complete = questions.every(question => question.required === false || answerText(answers[question.id]).trim());
  const written = () => Object.fromEntries(Object.entries(answers).map(([id, value]) => [id, answerText(value)]));
  // Several may be picked: a list whose first place is the person's own words, then each picked answer in the order shown.
  const picksOf = question => (Array.isArray(answers[question.id]) ? answers[question.id].slice(1) : []);
  const toggle = (question, value) => setAnswers(current => {
    const [typed = "", ...picks] = Array.isArray(current[question.id]) ? current[question.id] : [];
    const next = picks.includes(value) ? picks.filter(pick => pick !== value) : [...picks, value];
    return { ...current, [question.id]: [typed, ...rowsOf(question).map(row => row.value).filter(row => next.includes(row))] };
  });
  // With one question the answer rows send by themselves: Send only belongs to words typed in the box.
  const needsSend = !approval && (!only || String(answers[only.id] || "").trim());
  const avoidDoubleTap = event => {
    if (!event.detail && !event.nativeEvent.pointerType) return; // keyboard or assistive activation
    const button = event.target.closest("button");
    if (!button || (!button.closest(".nx-pending-actions") && !((approval || only) && button.matches(".nx-option")))) return;
    const at = performance.now();
    if (lastPointerAnswer?.sessionId === sessionId && lastPointerAnswer.identity !== identity && at - lastPointerAnswer.at < 440) {
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    lastPointerAnswer = { sessionId, identity, at };
  };
  const left = questions.filter(question => question.required !== false && !answerText(answers[question.id]).trim()).length;
  const more = !context?.derived && (context?.affects?.length || context?.unknown?.length);
  return (
    <section ref={target} tabIndex={-1} data-request-id={request.requestId} data-session-id={sessionId} className={`nx-pending${compact ? " is-compact" : ""}`} data-kind={approval ? "approval" : "question"} aria-labelledby={`${nameId}-name`} onClickCapture={avoidDoubleTap} {...keys}>
      <header><strong id={`${nameId}-name`}>{request.title || (only ? only.question : "") || (approval ? `${appName} needs your approval` : `${appName} has a question`)}</strong></header>
      {change ? <ProposedChange change={change} /> : request.detail ? <p className="nx-pending-detail">{request.detail}</p> : null}
      {/* A send / pay stop says exactly what would leave. */}
      {request.leaves?.length ? <dl className="nx-pending-leaves" aria-label="What would leave">{request.leaves.map(item =>
        <div key={item.label}><dt>{item.label}</dt><dd>{item.value}</dd></div>)}</dl> : null}
      {request.command ? <pre dir="ltr" className="nx-pre is-input">{commandText(request.command)}</pre> : null}
      {given && !String(request.detail || "").includes(given) ? <pre dir="ltr" className="nx-pre is-input">{given}</pre> : null}
      {request.inputUnknown || request.stillAsks ? <p className="nx-pending-warning">{request.inputUnknown
        ? "Some tool details are missing. Check the action before approving."
        : "The preview may be incomplete. This action needs a separate decision."}</p> : null}
      {request.cwd && !String(request.detail || "").includes(request.cwd) ? request.category === "folder_trust"
        ? <p className="nx-pending-folder" title={request.cwd}>Folder: {request.cwd}</p>
        : <p className="nx-pending-where" title={request.cwd}>In {placeWords(String(request.cwd))}</p> : null}
      {/* Without a reason of its own the card falls back to the agent's last words: in the chat those stand right above it. */}
      {context?.why && !request.leaves?.length && !(inThread && context.derived) ? <p className="nx-pending-why">{why ? context.whyFull : context.why}
        {context.whyFull && context.whyFull.length > context.why.length + 4 ? <button type="button" className="nx-link" onClick={() => setWhy(!why)}>{why ? "Less" : "All of it"}</button> : null}</p> : null}
      {approval ? <div className="nx-question-options">{decisions.map((row, index) =>
        <AnswerRow key={row.key} number={compact ? 0 : index + 1} label={row.label} effect={row.effect} recommended={row.recommended} because={row.recommended ? because : ""} on={[busy, held].includes(row.key)} disabled={Boolean(busy)} onPick={row.run} />)}</div> : null}
      {questions.map(question => (
        <fieldset key={question.id} className="nx-question" aria-labelledby={question === only && !request.title ? `${nameId}-name` : undefined} disabled={Boolean(busy)} onKeyDown={event => {
          if (event.nativeEvent.isComposing || event.altKey) return;
          const option = event.target.closest(".nx-option");
          if (option && ["ArrowDown", "ArrowUp"].includes(event.key)) {
            event.preventDefault();
            const all = [...event.currentTarget.querySelectorAll(".nx-option")];
            all[(all.indexOf(option) + (event.key === "ArrowDown" ? 1 : -1) + all.length) % all.length]?.focus();
          } else if (!option && event.key === "Enter" && !busy && complete) { event.preventDefault(); void respond("approve", written(), "typed"); }
        }}>
          {question === only && !request.title ? null : <legend>{question.header && !only ? <span className="nx-question-header">{question.header}</span> : null}{question.question}{question.multiSelect ? <small className="nx-question-several"> Pick as many as you like.</small> : null}</legend>}
          {question.options?.length ? <div className="nx-question-options">{rowsOf(question).map((row, index) =>
            <AnswerRow key={row.key} number={only && !compact ? index + 1 : 0} label={row.label} effect={row.effect} ringed={Boolean(only)} recommended={row.recommended} because={row.recommended ? because : ""} several={Boolean(question.multiSelect)}
              on={only ? [busy, held].includes(row.value) : question.multiSelect ? picksOf(question).includes(row.value) : answers[question.id] === row.value} disabled={Boolean(busy)}
              onPick={() => only ? void respond("approve", { [question.id]: row.value }, row.value) : question.multiSelect ? toggle(question, row.value) : setAnswers(current => ({ ...current, [question.id]: row.value }))} />)}</div> : null}
          <input className="nx-input" aria-label={question.question || question.header || "Your answer"} type={question.isSecret ? "password" : "text"} autoComplete="off"
            placeholder={question.options?.length ? "Or type your own answer" : "Your answer"}
            value={question.multiSelect ? (Array.isArray(answers[question.id]) ? answers[question.id][0] : "") : question.options?.some(option => valueOf(option) === answers[question.id]) ? "" : answers[question.id] || ""}
            onChange={event => { const text = event.target.value; setAnswers(current => ({ ...current, [question.id]: question.multiSelect ? [text, ...(Array.isArray(current[question.id]) ? current[question.id].slice(1) : [])] : text })); }} />
        </fieldset>
      ))}
      {more ? <Fold label="What it touches, and what is not checked" className="nx-pending-more">
        {context.affects.length ? <ul>{context.affects.map(text => <li key={text}>{text}</li>)}</ul> : null}
        {context.unknown?.length ? <><strong>Not checked yet</strong><ul>{context.unknown.map(text => <li key={text}>{text}</li>)}</ul></> : null}
      </Fold> : null}
      {error ? <p className="nx-pending-error" role="alert"><ErrorNotice error={error} title={error.title} /></p> : null}
      {needsSend ? <div className="nx-pending-actions">
        <Button variant="primary" disabled={Boolean(busy) || !complete} onClick={() => respond("approve", written(), "typed")}>{busy ? <><Spinner size={12} />Sending…</> : "Send answer"}</Button>
        {!busy && !complete && questions.length > 1 && left < questions.length ? <span className="nx-pending-left" role="status">Answer {left} more {left === 1 ? "question" : "questions"}</span> : null}
      </div> : null}
    </section>
  );
}
