import { useEffect, useMemo, useState } from "react";
import { Check, Send } from "lucide-react";

import "./nxAtlasBrief.css";
import { DisclosureSummary } from "./NxDisclosure.jsx";
import { Fold } from "./NxPage.jsx";
import { docsCall } from "./nxDocsApi.js";
import { noticeWords } from "./nxErrorModel.js";
import { sendToChat } from "./nxGenUi.js";
import { VERDICT_COPY, briefChoices, choicesMessage, sentNote } from "./nxIdeaAtlasModel.js";
import { Button, Icon, Spinner } from "./nxPrimitives.jsx";

// An Idea Atlas brief, in the order a person decides: what it advises and what to build first, then every choice with
// the answer that stands, then Send. Everything behind the advice is folded under it. The same component is drawn in the
// conversation (a neyvia-ui "atlas" node), on the game shelf and at the top of the Atlas screen.

const Swatches = ({ colors, small = false }) => (colors?.length ? <span className={`nx-brief-swatches${small ? " is-small" : ""}`} aria-hidden="true">{colors.map(color => <i key={color} style={{ background: color }} />)}</span> : null);

// A choice is one line (the question and what stands) and opens into its options when you want to weigh it.
function Choice({ choice, index, value, onPick }) {
  const mine = name => choice.pick.toLowerCase().includes(name.toLowerCase());
  const mixed = choice.options.filter(option => mine(option.name)).length > 1;
  const colors = choice.options.find(option => (value ? option.name === value : mine(option.name)))?.colors;
  return (
    <details className="nx-brief-choice">
      <DisclosureSummary><span>{choice.question}</span><Swatches colors={colors} small /><strong data-yours={Boolean(value) || undefined}>{value || choice.pick}</strong></DisclosureSummary>
      <div className="nx-brief-options" role="radiogroup" aria-label={choice.question}>
        {choice.options.map(option => {
          const picked = value ? value === option.name : mine(option.name);
          return (
            <button key={option.name} type="button" role="radio" aria-checked={picked} className="nx-brief-option" onClick={() => onPick(index, mine(option.name) && !mixed ? null : option.name)}>
              <span className="nx-brief-tick" aria-hidden="true">{picked ? <Icon as={Check} size={13} /> : null}</span>
              <span className="nx-brief-option-text">
                <Swatches colors={option.colors} />
                <strong>{option.name}{option.like ? <small>like {option.like}</small> : null}</strong>
                <span>{option.gives}</span>
                {option.costs ? <span className="nx-brief-cost">But {option.costs.charAt(0).toLowerCase() + option.costs.slice(1)}</span> : null}
              </span>
              <em>{mine(option.name) ? (mixed ? "Part of the advice" : "Advised") : value === option.name ? "Yours" : ""}</em>
            </button>
          );
        })}
      </div>
      <p>{choice.why}</p>
    </details>
  );
}

const Lines = ({ items }) => <ul>{items.map(line => <li key={line}>{line}</li>)}</ul>;

export function NxAtlasBrief({ atlasId = "", data = null, sessionId = null }) {
  const [loaded, setLoaded] = useState(data);
  const [error, setError] = useState("");
  const [picks, setPicks] = useState({});
  const [note, setNote] = useState("");
  const [sent, setSent] = useState("");
  useEffect(() => { setLoaded(data); }, [data]);
  useEffect(() => {
    if (data || !atlasId) return undefined;
    let live = true;
    docsCall("atlas", "open", { atlas: atlasId }).then(value => { if (live) setLoaded({ title: value.atlas.title, question: value.atlas.question, brief: value.brief }); })
      .catch(failure => { if (live) setError(failure?.message || "This couldn't be opened."); });
    return () => { live = false; };
  }, [atlasId, data]);
  const brief = loaded?.brief;
  const changed = useMemo(() => briefChoices(brief, picks), [brief, picks]);
  if (error) return <p className="nx-brief-note" role="alert">{noticeWords(error)}</p>;
  if (!loaded) return <p className="nx-brief-note"><Spinner /> Opening it…</p>;
  if (!brief) return <p className="nx-brief-note">No advice yet. Ask the agent for a brief: it answers your questions and lays out what you can choose.</p>;
  const verdict = VERDICT_COPY[brief.verdict] || VERDICT_COPY.rethink;
  const name = brief.title || loaded.title;
  const pick = (index, value) => { setSent(""); setPicks(now => ({ ...now, [index]: value })); };
  const send = () => setSent(sentNote(sendToChat(sessionId, choicesMessage(name, changed, note))));
  // A game brief speaks of play, feel and the loop; anything else (a feature, a tool, a plan) of use, what decides it and its steps.
  const general = brief.shape === "general";
  const steps = (general ? brief.steps : brief.loop) || [];
  const works = (general ? brief.works : brief.feel) || [];
  const noteId = `nx-brief-note-${atlasId || name}`;
  return (
    <article className="nx-brief" aria-label={`Brief: ${name}`}>
      <header className="nx-brief-head">
        <h3>{name}</h3>
        <p className="nx-brief-verdict" data-tone={verdict.tone}><strong>{verdict.label}</strong>{brief.rank ? <span>Number {brief.rank} of your ideas</span> : null}</p>
        <p>{brief.why}</p>
        {brief.first ? <p className="nx-brief-first"><strong>Build this first</strong>{brief.first}</p> : null}
      </header>
      {brief.decisions.length ? (
        <section className="nx-brief-choices" aria-label="Your choices. Open one to pick a different answer.">
          <h4>Your choices<small>Each has an answer already. Open one to change it.</small></h4>
          {brief.decisions.map((choice, index) => <Choice key={choice.question} choice={choice} index={index} value={picks[index] || null} onPick={pick} />)}
        </section>
      ) : null}
      <footer className="nx-brief-send">
        <input id={noteId} className="nx-input" aria-label="Anything to add?" value={note} onChange={event => { setSent(""); setNote(event.target.value); }} onKeyDown={event => { if (event.key === "Enter" && !event.nativeEvent.isComposing) { event.preventDefault(); if (!sent) send(); } }} placeholder="Anything to add?" />
        <Button variant="primary" icon={Send} onClick={send} disabled={Boolean(sent)}>{changed.length ? `Send my ${changed.length} change${changed.length > 1 ? "s" : ""}` : note.trim() ? "Send my note" : "I agree, go on"}</Button>
        {sent ? <p role="status">{sent}</p> : changed.length ? <p>{changed.map(row => row.to).join(", ")}</p> : null}
      </footer>
      <div className="nx-brief-rest">
        {brief.answers?.length ? <Fold label={`What you asked, answered (${brief.answers.length})`} open={!brief.decisions.length}><dl>{brief.answers.map(row => <div key={row.question}><dt>{row.question}</dt><dd>{row.answer}</dd></div>)}</dl></Fold> : null}
        <Fold label={general ? "How it works" : "How it plays"}>
          <p className="nx-brief-pitch">{brief.pitch}</p>
          {steps.length ? <ol aria-label={general ? "How it unfolds" : "The loop"}>{steps.map(step => <li key={step}>{step}</li>)}</ol> : null}
          <p>{general ? brief.use : brief.play}</p>
        </Fold>
        {works.length ? <Fold label={general ? "What decides whether it works" : "What makes it feel real"}><Lines items={works} /></Fold> : null}
        {(brief.chapters || []).map(chapter => <Fold key={chapter.title} label={`${chapter.title} (${chapter.lines.length})`}><Lines items={chapter.lines} /></Fold>)}
        {brief.wrong?.length ? <Fold label={`What was wrong as first described (${brief.wrong.length})`}><Lines items={brief.wrong} /></Fold> : null}
        <Fold label={general ? "Where it fits, what makes it yours" : "What holds it together, your device, what makes it yours"}>{general ? <p>{brief.fit}</p> : <><p>{brief.structure}</p><p>{brief.device}</p></>}<p>{brief.different}</p></Fold>
        {brief.respects?.length ? <Fold label={`What you always want, and how this meets it (${brief.respects.length})`}><dl>{brief.respects.map(row => <div key={row.preference}><dt>{row.preference}</dt><dd>{row.how}</dd></div>)}</dl></Fold> : null}
        {brief.unknown?.length ? <Fold label={`Nobody knows this until it exists (${brief.unknown.length})`}><Lines items={brief.unknown} /></Fold> : null}
      </div>
    </article>
  );
}
