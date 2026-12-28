import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Cake, ChevronLeft, ChevronRight, BookOpen, Luggage, RotateCcw, SquarePen, Utensils } from "lucide-react";

import "./nxOnboarding.css";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Fold, Row, Section } from "./NxPage.jsx";
import { NxTour } from "./NxTour.jsx";
import { ProviderMark } from "./ProviderMark.jsx";
import { Button, CloseButton, Icon, Spinner, local, useFocusTrap } from "./nxPrimitives.jsx";
import { callNx } from "./nxApi.js";
import { connectionSnapshot, subscribeConnection } from "./nxServiceFetch.js";
import { os, useOs } from "./nxOsStore.js";
import { addToNewDraft } from "./nxNewDraft.js";
import { FIRST_ASKS, askToSend, firstAgent } from "./nxFirstAsk.js";
import { saveNewChatDefaults } from "./nxNewChatDefaults.js";
import { firstRunState, hasBegun, opensSetup } from "./nxFirstRun.js";
import { neyviaBootReady } from "../neyviaBoot.js";
import { PartsLine } from "./NxOnboardingWelcome.jsx";
import { useGuest } from "./NxOwnerOnly.jsx";
import { isOwnerRefusal } from "./nxOwner.js";
import { usePackStatus } from "./NxOnboardingPacks.jsx";
import { DownloadsStep, useComponents } from "./NxOnboardingDownloads.jsx";
import { ConnectionsStep } from "./NxOnboardingConnections.jsx";
import { ThisComputer } from "./NxOnboardingThisComputer.jsx";
import { getSpeech } from "./nxSpeechSetup.js";
import { PART_WORDS, STEPS, UNLOCKS, componentGroups, componentView, stepFor, timeline, tourLength, uniqueChapters } from "./nxOnboardingModel.js";

// First start, and Setup from Settings: two questions, each on its own screen and each skippable. "Which AI do you use?"
// signs an agent in; "Tap one. Get the file." gets a first result. The downloads and the tour of what only Neyvia does are
// pages of their own, opened from the second question, from Settings or by an agent. Every choice is saved through
// onboarding_save_command, the same state neyvia.onboarding.* reads.

function useSnapshot(open, tourOnly) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!open) return;
    let live = true;
    setError("");
    callNx("onboarding_state_command", { tourOnly }).then(result => { if (live) { setData(result); setError(""); } })
      .catch(failure => { if (live) setError(failure?.message || "Setup could not load."); });
    return () => { live = false; };
  }, [open, tourOnly]);
  return { data, error };
}

/** On a fresh install, setup opens once, by itself, or is offered in a line to somebody who has already begun (nxFirstRun). */
function useFirstRun() {
  useEffect(() => {
    let live = true;
    firstRunState().then(result => {
      if (!live || !opensSetup(result)) return;
      if (!hasBegun()) os.openOnboarding("welcome");
      else os.notify({ level: "info", message: "Two questions set Neyvia up for you.", action: { label: "Set up", run: () => os.openOnboarding("welcome") } });
    }).catch(() => { /* an older PC service has no setup; nothing to show */ });
    return () => { live = false; };
  }, []);
}

/** Under each tour caption: what unlocks the feature, and a way to get it. */
function UnlockNote({ chapter, rows, onGo }) {
  const unlock = UNLOCKS[chapter.unlockedBy];
  if (!unlock) return null;
  const groups = componentGroups(rows);
  const row = chapter.unlockedBy === "claude-mod" ? groups.claudeMod : chapter.unlockedBy === "codex-skills" ? groups.codexSkills : null;
  const on = row ? componentView(row).installed : false;
  return (
    <p className="nx-tour-unlock" data-unlock={chapter.unlockedBy}>
      <span>{on ? `${unlock.label}, on` : unlock.label}.{PART_WORDS[chapter.unlockedBy] ? ` ${PART_WORDS[chapter.unlockedBy]}` : ""}</span>
      {unlock.step && !on ? <button type="button" className="nx-link" onClick={() => onGo(unlock.step)}>{chapter.unlockedBy === "connections" ? "Connect an agent" : "Turn it on"}</button> : null}
    </p>
  );
}

const mark = icon => <Icon as={icon} size={18} />;
const onward = <Icon as={ChevronRight} size={16} />;

const ASK_MARKS = { packing: Luggage, card: Cake, dinners: Utensils };

/** The second question. One tap gets a real result: each of the three is sent as it stands and ends in a file. With no
 *  agent ready the words only go into the box. Everything else waits one press further on. */
function FirstThing({ ready, onAsk, onChat, onGuide, onGo, here, startersOnly }) {
  return (
    <>
      <div className="nx-onb-asks" role="group" aria-label="Things to ask for">
        {FIRST_ASKS.map(ask => (
          <button key={ask.id} type="button" data-first-ask={ask.id} onClick={() => onAsk(ask.text)}>
            <Icon as={ASK_MARKS[ask.id]} size={26} />
            <span>{ask.title}</span>
          </button>
        ))}
      </div>
      <p className="nx-onb-asks-note">{startersOnly ? "Choose a starter to edit in a new chat. You decide when to send it." : ready ? "One tap sends it to your AI." : "No AI yet, so it only fills the message box."}</p>
      {startersOnly ? null : here}
      <Section aria-label="Other ways to start">
        <Row mark={mark(SquarePen)} title="Ask my own" meta={onward} onOpen={onChat} />
        <Row mark={mark(BookOpen)} title="Try the quick guide" line="Five things to try on a weekend trip." meta={onward} onOpen={onGuide} />
      </Section>
      {startersOnly ? null : <Fold label="Feature film and downloads">
        <Section aria-label="Feature film and downloads">
          <Row title="What only Neyvia does" line="A short film of it." meta={onward} onOpen={() => onGo("unique")} />
          <Row title="Extra downloads" line="Optional extras for one kind of work." meta={onward} onOpen={() => onGo("downloads")} />
        </Section>
      </Fold>}
    </>
  );
}

const count = ["Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve"];
/** Each screen: its question or name, and one line under it. "welcome" and "connections" are the same first question. */
const WORDS = {
  connections: ["Which AI do you use?", import.meta.env.VITE_NEYVIA_PRIVATE_MAC
    ? "Choose a model on this Mac or sign in with your plan."
    : "Use the plan you already have."],
  done: ["Tap one. Get the file.", ""],
  downloads: ["Extra downloads", "Neyvia works without any of these. Add them whenever you need them."],
  unique: ["What only Neyvia does", ""],
};

export function NxOnboarding() {
  useFirstRun();
  const request = useOs(state => state.onboarding);
  const open = Boolean(request);
  const startersOnly = request?.only === "starters";
  useEffect(() => { if (open) neyviaBootReady(); }, [open]); // a first start waited for this (NeyviaApp.tsx, ShellReady)
  const tourOnly = request?.only === "tour" || request?.only === "unique";
  const guest = useGuest();
  // Setup signs agents in and downloads parts, which the PC takes from its owner only; the tour is for everybody.
  useEffect(() => { if (open && guest && !tourOnly) { os.closeOnboarding(); os.notify({ level: "info", message: "Only the owner of this PC can set Neyvia up." }); } }, [open, guest, tourOnly]);
  const [attempt, setAttempt] = useState(0);
  const { data, error } = useSnapshot(open && !startersOnly ? `${request.at}:${attempt}` : 0, tourOnly); // reloads each time setup opens, and on Try again
  const away = useSyncExternalStore(subscribeConnection, connectionSnapshot);
  useEffect(() => { if (error && !away) setAttempt(tries => tries + 1); }, [away]); // the PC is back: setup reads itself again
  const [step, setStep] = useState("connections");
  const [picks, setPicks] = useState(null);
  const [basePack, setBasePack] = useState(null);
  const [laya, setLaya] = useState(null);
  const [ready, setReady] = useState(false); // an agent works, so the first question is answered
  const [agents, setAgents] = useState([]);
  const onReady = useCallback((any, ids) => { setReady(any); setAgents(ids); }, []);
  const moved = useRef(0); // the setup opening that has already moved past its first question by itself
  const [saving, setSaving] = useState(false);
  const [wantParts, setWantParts] = useState(false);
  const lastChapter = useRef("");
  const dialog = useRef(null);
  const packState = usePackStatus(open && !tourOnly && wantParts);
  const components = useComponents(open && wantParts);

  const goTo = useCallback(id => { const next = stepFor(id); setStep(next === "welcome" ? "connections" : next); }, []);
  useEffect(() => { if (request) { goTo(request.step); setWantParts(false); } }, [request, goTo]);
  // The PC is asked about downloads only once the person gets near them (or opens the tour, which shows what is on).
  useEffect(() => { if (open && !startersOnly && (step === "unique" || step === "downloads" || tourOnly)) setWantParts(true); }, [open, step, tourOnly, startersOnly]);
  useEffect(() => {
    if (!data) return;
    const saved = data.state;
    setPicks({ interests: saved.interests, tier: saved.tier, apps: saved.apps, packs: saved.packs, runtime: saved.runtime });
    setBasePack(data.basePack);
    setLaya(data.onThisComputer?.laya || null);
  }, [data]);
  // On a first start with an agent already signed in, the first question is answered: go to the second (Back returns).
  useEffect(() => {
    if (open && step !== "connections") moved.current = request.at; // left it once, by hand or not
    if (!open || startersOnly || step !== "connections" || !ready || !data?.state.firstRun || moved.current === request.at) return undefined;
    const timer = setTimeout(() => goTo("done"), 700);
    return () => clearTimeout(timer);
  }, [open, startersOnly, step, ready, data, request, goTo]);
  useEffect(() => { if (open) dialog.current?.focus(); }, [open, step]);
  useFocusTrap(dialog, open);

  const save = useCallback(async patch => {
    try { return await callNx("onboarding_save_command", patch); } catch (failure) {
      if (!isOwnerRefusal(failure)) os.notify({ level: "warning", message: `Setup wasn't saved: ${failure?.message || "the PC didn't answer"}` });
      return null;
    }
  }, []);

  const close = useCallback(async ({ finished = false } = {}) => {
    if (startersOnly) { os.closeOnboarding(); return; }
    if (saving) return;
    setSaving(true);
    const tour = { seen: finished || Boolean(lastChapter.current), lastChapter: lastChapter.current };
    // Close at once; the save finishes in the background and warns if it fails.
    // "Set up later" counts even when the PC has not said yet what was picked before: what is not known is left as it is.
    const pending = save(tourOnly ? { tour } : { ...picks, tour, ...(finished ? { completed: true } : { dismissed: true }) });
    os.closeOnboarding();
    await pending;
    setSaving(false);
  }, [saving, startersOnly, tourOnly, picks, save]);

  useEffect(() => {
    if (!open) return undefined;
    // Escape leaves what is innermost first: an open question answers its own (Not now), a field is left with its words kept.
    const onKey = event => {
      if (event.key !== "Escape" || event.isComposing || event.target.closest?.(".nx-confirm")) return;
      event.stopPropagation();
      if (event.target !== dialog.current && dialog.current?.contains(event.target) && event.target.matches("input:not([type=checkbox]), textarea, select")) { dialog.current.focus(); return; }
      void close();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [open, close]);

  if (!open) return null;
  // "Replay the full tour" plays every chapter at its authored length; "What only Neyvia does" is the short tour.
  const fullTour = request?.only === "tour";
  const chapters = fullTour ? data?.catalog?.tutorial?.chapters || [] : uniqueChapters(data?.catalog?.tutorial?.chapters);
  // From the tour on its own, "Turn it on" leaves the tour and opens that page of setup.
  const jump = id => { if (tourOnly) os.openOnboarding(stepFor(id)); else goTo(id); };
  const onChapter = id => { lastChapter.current = id; };
  const finish = then => { void close({ finished: true }); setTimeout(then, 300); };
  const here = <ThisComputer laya={laya} onLaya={on => { setLaya(current => ({ ...current, on })); void save({ laya: on }); }}
    onGetSpeech={() => { void getSpeech(); goTo("downloads"); }} onChooseSpeech={() => finish(() => os.showPane("settings", "voice"))} />;
  const ask = text => {
    // A connected agent the person has not yet replaced with another takes the first chat.
    const agent = startersOnly ? "" : firstAgent(agents);
    if (agent && !local.get("new.app", null)) saveNewChatDefaults(agent);
    finish(() => {
      // New chat reads the saved draft on mount, even if its bundle takes time to load.
      if (startersOnly || !ready) addToNewDraft(local, text, { suggestion: true });
      window.dispatchEvent(new Event("nx:new-chat"));
      if (!startersOnly && ready) setTimeout(() => askToSend(text), 200);
    });
  };
  const question = startersOnly ? 0 : step === "connections" ? 1 : step === "done" ? 2 : 0;
  const [title, line] = startersOnly ? ["File starters", ""] : WORDS[step];
  const said = step === "unique" ? chapters.length && `${count[chapters.length] || chapters.length} things a plain chat window does not do, in about ${tourLength(timeline(chapters).totalMs)}.` : line;
  const tour = <NxTour chapters={chapters} fit={!fullTour} onChapter={onChapter} onDone={tourOnly ? () => void close({ finished: true }) : undefined} extra={chapter => <UnlockNote chapter={chapter} rows={components.rows} onGo={jump} />} />;
  const failed = error ? (
    <div className="nx-onb-failed" role="alert">
      <p className="nx-notice is-error">{tourOnly ? "The tour" : "Setup"} could not load: <ErrorNotice error={error} /></p>
      <div className="nx-set-buttons"><Button variant="primary" icon={RotateCcw} onClick={() => setAttempt(tries => tries + 1)}>Try again</Button><Button onClick={() => void close()}>Close</Button></div>
    </div>
  ) : null;

  return (
    <div className="nx-onb-scrim" role="presentation">
      <div className={`nx-onb${tourOnly ? " is-tour-only" : ""}`} data-step={STEPS.includes(step) ? step : undefined} role="dialog" aria-modal="true" aria-labelledby="nx-onb-title" ref={dialog} tabIndex={-1}>
        {tourOnly ? null : (
          <header className="nx-onb-head">
            <span className="nx-onb-brand"><ProviderMark id="neyvia" size={20} />Neyvia</span>
            {question ? <span className="nx-onb-at">{question} of 2</span> : null}
            {question === 1 ? <Button onClick={() => void close()}>Set up later</Button> : <CloseButton label="Close setup" onClick={() => void close({ finished: step === "done" })} />}
          </header>
        )}
        <div className="nx-onb-scroll nx-scroll" key={tourOnly ? "tour" : step}>
          {startersOnly || (away && step === "connections" && !tourOnly) ? null : failed /* the list below says it, once */}
          {tourOnly ? (
            <>
              <h2 id="nx-onb-title" className="nx-visually-hidden">{fullTour ? "Neyvia tour" : "What only Neyvia does"}</h2>
              {data ? tour : failed ? null : <p className="nx-onb-loading" role="status"><Spinner size={16} /> Opening the tour…</p>}
            </>
          ) : (
            <div className={`nx-onb-step${step === "unique" ? " is-wide" : ""}`}>
              <div className="nx-onb-ask"><h2 id="nx-onb-title">{title}</h2>{said ? <p>{said}</p> : null}</div>
              {!startersOnly && step === "connections" ? <ConnectionsStep onReady={onReady} />
                : startersOnly || step === "done" ? <FirstThing startersOnly={startersOnly} ready={ready} here={here} onGo={goTo} onGuide={() => finish(() => os.openGuide())}
                  onAsk={ask}
                  onChat={() => finish(() => window.dispatchEvent(new Event("nx:new-chat")))} />
                  : !data || !picks ? (error ? null : <p className="nx-onb-loading" role="status"><Spinner size={16} /> Looking at what is here…</p>)
                    : step === "unique" ? tour
                      : <DownloadsStep data={data} picks={picks} setPicks={setPicks} packState={packState} components={components} basePack={basePack} onBasePack={setBasePack} />}
              {startersOnly ? null : <div className="nx-onb-next">
                {step === "connections" ? <Button size="lg" variant={ready ? "primary" : "outline"} onClick={() => goTo("done")}>Next</Button>
                  : <Button icon={ChevronLeft} onClick={() => goTo(question ? "connections" : "done")}>Back</Button>}
              </div>}
            </div>
          )}
        </div>
        {tourOnly ? null : <PartsLine basePack={basePack} onStatus={setBasePack} firstRun={Boolean(data?.state.firstRun)} quiet={step === "downloads"} />}
      </div>
    </div>
  );
}
