import { Fold } from "./NxPage.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useEffect, useRef, useState } from "react";
import NeyviaMessageBody from "../NeyviaMessageBody.jsx";
import { callNx } from "./nxApi.js";
import { AnswerRow } from "./NxAnswerRow.jsx";
import { CloseButton } from "./nxPrimitives.jsx";
import { useQuestionTarget } from "./nxQuestionTarget.js";
import { useSource } from "./NxMedia.jsx";
import { answerBody, optionsFromText } from "./nxTurnMessages.js";
import "./NxOptionsCard.css";

export { optionsFromText };
const labels = { original: "Kept your idea", practical: "Chose the practical option", inventive: "Chose the inventive option", combine: "Chose to combine", dismiss: "Dismissed" };

const canonical = value => JSON.stringify(value, (_, item) => item && typeof item === "object" && !Array.isArray(item)
  ? Object.fromEntries(Object.keys(item).sort().map(key => [key, item[key]])) : item);

const needsEnrichment = engine => !Array.isArray(engine?.results) || /timeout|busy|missing|unavailable/.test(engine?.engine || "");

function OptionPicture({ item, sessionId }) {
  const src = useSource(sessionId, { url: item.src, mediaRef: item.mediaRef });
  return src ? <img src={src} alt={item.caption || item.title} width="480" height="300" loading="lazy" style={{ maxWidth: "100%", height: "auto" }} /> : null;
}

function Comparison({ options, suggested, engine, busy, sessionId, save }) {
  const other = options.alternatives.find(item => item.id !== suggested.id);
  const level = engine?.dataLevel || "";
  const historyCount = engine?.historyCount ?? Number(level.match(/\((\d+) records\)/)?.[1] || 0);
  const dataLine = engine?.source === "options-engine-archive" ? `Archive options · ${level || "data level unavailable"}` : needsEnrichment(engine) ? "Shown without repo checks — the judge was busy"
    : historyCount ? `Judged with ${historyCount} past records` : "Judged from the repo map only — little history yet";
  const own = { ...options.original, id: "original" };
  const approaches = [suggested, own, ...(other ? [other] : [])];
  const what = item => <>{item.src || item.mediaRef ? <OptionPicture item={item} sessionId={sessionId} /> : null}<span>For: {item.gain}</span><span>Against: {item.cost}</span></>;
  return <>
    <p className="nx-options-goal">{options.goal}</p>
    <div className="nx-question-options">
      {approaches.map(item => <AnswerRow key={item.id} label={item === own ? `Keep yours: ${item.title}` : `Use ${item.title}`} effect={what(item)} recommended={item === suggested}
        disabled={busy || !sessionId} onPick={() => save(item.id)} />)}
      <AnswerRow label="Mix them" effect="Your idea, with what is better in the recommended one" disabled={busy || !sessionId} onPick={() => save("combine")} />
    </div>
    <Fold label="Why this came up">
      <p>{options.reason}</p>
      {engine?.results?.map(result => <div key={result.id}><strong>{approaches.find(item => item.id === result.id)?.title || result.id}</strong>
        <ul>{result.highlights?.slice(0, 3).map((line, index) => { const split = line.indexOf(" — "); return <li key={index}>{split > 0 ? <><code>{line.slice(0, split)}</code>{line.slice(split)}</> : line}</li>; })}</ul>
      </div>)}
      <p className="nx-options-data">{dataLine}. Confidence {Math.round(options.confidence * 100)}%.</p>
    </Fold>
  </>;
}

/** One assistant-message mount; receipts and streamed text use the same card. */
export default function NxOptionsCard({ data = {}, sessionId, streaming = false, revealKey }) {
  const text = data.text || "";
  const candidate = data.options || optionsFromText(text);
  const target = useQuestionTarget("options:" + candidate?.id);
  const [restored, setRestored] = useState(null);
  const fingerprint = canonical(candidate);
  const options = restored?.id === candidate?.id ? restored : candidate;
  const [choice, setChoice] = useState(null);
  const [engine, setEngine] = useState(data.engine || null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const interacted = useRef(false);
  useEffect(() => {
    let active = true;
    let retry;
    interacted.current = false;
    setChoice(null); setError("");
    setRestored(null);
    setEngine(data.engine || null);
    if (candidate?.original && candidate.id && candidate.recommendation !== "original" && sessionId && !streaming) {
      const deadline = Date.now() + 720000;
      const read = () => callNx("connected_session_options_command", { id: sessionId, optionsId: candidate.id })
        .then(value => {
          if (!active || !value.options || (canonical(value.options) !== canonical(candidate) && value.engine?.source !== "options-engine-archive")) return;
          setRestored(value.options); setEngine(value.engine || null);
          if (!interacted.current) setChoice(value.choice || null);
          if (Date.now() < deadline && !value.choice && !interacted.current && (needsEnrichment(value.engine) || value.proposer?.status === "pending")) {
            retry = setTimeout(() => { if (active && !interacted.current) read(); }, 4000);
          }
        })
        .catch(failure => { if (active) setError(failure.message || "The saved choice could not be loaded."); });
      read();
    }
    return () => { active = false; clearTimeout(retry); };
  }, [candidate?.id, fingerprint, sessionId, streaming]);
  const save = async selected => {
    interacted.current = true;
    setBusy(true); setError("");
    try {
      const result = await callNx("connected_session_options_command", { id: sessionId, optionsId: options.id, choice: selected });
      if (!result.saved) throw new Error("The choice was not saved. Try again.");
      setChoice(result.choice);
    } catch (failure) { setError(failure.message || "The choice could not be saved. Try again."); }
    finally { setBusy(false); }
  };
  const usable = options?.recommendation !== "original" && options?.original && Array.isArray(options.alternatives) && options.alternatives.length >= 1 && options.alternatives.length <= 2;
  const suggested = usable ? options.alternatives.find(item => item.id === options.recommendation) || options.alternatives[0] : null;
  // An incomplete streaming block stays hidden until it is complete.
  const body = answerBody(data, candidate);
  return <>
    <NeyviaMessageBody text={body} streaming={streaming} revealKey={revealKey} sessionId={sessionId}
      breaks={Boolean(data.usage?.metal)} />
    {usable && !streaming ? <section ref={target} tabIndex={-1} data-request-id={"options:" + candidate?.id} className="nx-options" aria-label="Compare approaches">
      {choice ? <p className="nx-options-saved" role="status">{choice === "combine" ? `Mixing your idea with ${suggested.title}` : choice === "original" ? `Keeping ${options.original.title}` : choice === "dismiss" ? labels.dismiss : `Using ${options.alternatives.find(item => item.id === choice)?.title || choice}`}. Remembered for future work.</p> : <>
        <header><strong>There may be a better way</strong><CloseButton size="sm" label="Dismiss options" disabled={busy || !sessionId} onClick={() => save("dismiss")} /></header>
        <Comparison {...{ options, suggested, engine, busy, sessionId, save }} />
      </>}
      {error ? <p role="alert">{(<ErrorNotice error={error} />)}</p> : null}
    </section> : null}
  </>;
}
