import { useEffect, useState } from "react";
import { connectionsApi } from "./NxConnections.jsx";
import { Check, ExternalLink, HardDrive, RefreshCw, TriangleAlert } from "lucide-react";
import { NeyviaPackCard } from "./NxHarnessMods.jsx";
import { openWebLink } from "./nxWebLinks.js";
import { NxKeyField } from "./NxKeyField.jsx";
import { OpenRow, Pick, SettingError } from "./NxSettingsKit.jsx";

import { ProviderMark, resolveProviderMarkId } from "./ProviderMark.jsx";
import { Confirm } from "./details/nxDetails.jsx";
import { Button, Icon, Spinner, ago } from "./nxPrimitives.jsx";
import { MAC_Q6_ROUTE } from "./nxModelLabel.js";
import { newChatApp, newChatDefaults, saveNewChatDefaults } from "./nxNewChatDefaults.js";
import { buttonName, connectionHeadline, connectionTone, describeStep, mergeProof, needsGoogleSetup, signinOf, signoutOffer } from "./nxConnectionsModel.js";
import { NxConnectionSignin } from "./NxConnectionSignin.jsx";
import { noticeWords } from "./nxErrorModel.js";

const TONES = { gold: "needs", live: "running", red: "error" };
export const BUILT_IN = { "neyvia-agent": "Neyvia", "fluxio-hybrid": "Neyvia Hybrid" };
// What the two are and how to use them, in the open row.
const BUILT_IN_WORDS = {
  "neyvia-agent": "Neyvia's own agent. Connect an AI here, then choose Neyvia and one of its models when you start a chat.",
  "fluxio-hybrid": "Neyvia leading the other agents on this PC. There is nothing to set up here.",
};

/** A question that arrives late never takes the keyboard from a field or from another row. */
function mayTakeFocus(id) {
  const at = document.activeElement;
  const row = document.querySelector(`[data-connection="${CSS.escape(id)}"]`);
  return !at || at.contains(row) || Boolean(row?.contains(at) && !at.matches("input, textarea"));
}

function Mark({ card }) {
  if (card.kind === "local" || card.id === "local-models") return <Icon as={HardDrive} size={16} />;
  const mark = resolveProviderMarkId(card.mark || card.id.replace(/^key-/, "")); // a key row says its mark only once it was looked at
  return mark ? <ProviderMark id={mark} size={18} /> : <span className="nx-cn-letter">{card.label.slice(0, 1)}</span>;
}

function Steps({ proof, proving }) {
  const steps = proving ? [] : proof?.steps || [];
  if (!steps.length) return null;
  return (
    <ol className="nx-cn-steps" aria-label="What the test did">
      {steps.map((step, index) => (
        <li key={`${step.step}-${index}`} className={step.ok ? "is-ok" : "is-bad"}>
          <Icon as={step.ok ? Check : TriangleAlert} size={14} />
          <span>{describeStep(step.step)}. {step.detail}</span>
        </li>
      ))}
    </ol>
  );
}

// One line per answering local server: its models, the ones in memory first and marked.
const MAX_NAMES = 6;
const localModels = row => {
  const names = [...row.inMemory, ...row.models.filter(name => !row.inMemory.includes(name))]
    .map(name => row.inMemory.includes(name) ? `${name} (in memory)` : name);
  if (!names.length) return "running, no model yet";
  return names.length > MAX_NAMES ? `${names.slice(0, MAX_NAMES).join(", ")} and ${names.length - MAX_NAMES} more` : names.join(", ");
};

// A provider's key. A row that was never looked at does not say so itself yet, only its id does.
const isKeyRow = card => card.kind === "key" ? card.paste : card.id.startsWith("key-");
const running = card => (card.servers || []).filter(row => row.running).map(row => `${row.label}, ${row.models} model${row.models === 1 ? "" : "s"}`).join(", ");

/** What the row says at its end, and the short line under the name: only what its state does not say already. */
function words(card, headline) {
  if (card.metal?.available) {
    const state = { loaded: "In memory", busy: "In use", loading: "Loading…", sleeping: "Asleep", error: "Check model" };
    return { state: state[card.metal.state] || "Ready", line: card.why };
  }
  if (BUILT_IN[card.id]) return { state: "Built in", line: "Uses any AI you connect here." };
  if (card.kind === "connector") return { state: "", line: card.about || "" };
  if (card.antigravity && !card.antigravity.acceptedRisk) return { state: "", line: "Google AI Pro or Ultra. Review the risk first." };
  if (card.id === "key-gemini" && card.paste && needsGoogleSetup(card) && card.state === "not-installed") {
    return { state: "", line: "Use a Gemini API key or set up Google sign-in." };
  }
  if (card.kind === "local") return card.state === "connected" ? { state: "Running", line: running(card) } : { state: "", line: card.why };
  if (card.kind === "key") {
    const failed = ["expired", "refused"].includes(card.check?.verdict) || card.state === "broken";
    return { state: card.state === "not-installed" ? "" : headline.state, line: failed ? card.why : "" };
  }
  if (card.state === "connected" && headline.state !== "Not working") return { state: headline.state, line: card.accountIdentity || "" };
  if (card.state === "checking") return { state: headline.state, line: card.accountIdentity || "" };
  if (card.signin?.state === "waiting") return { state: headline.state, line: "" }; // already beside the provider link
  if (card.state === "not-installed" && card.fix?.kind === "link") return { state: "", line: `Not on this PC yet. ${card.about || ""}`.trim() };
  if (["needs-signin", "not-installed", "unchecked"].includes(card.state) && !card.accountIdentity && !card.authSeenAt && !signinOf(card)) return { state: "", line: card.about || "" };
  return { state: headline.state, line: headline.why };
}

export function NxConnectionCard({ card: source, api, waiting, looking = false, onConnect, onStopWaiting, onInstall, consent, onConsent, onProve, onReconnect, onRecheck, onGet, endedHere = false, onKeys, askKey = 0, onKeySaved, onMemoryChange, onProviderChange, savedKey = null, error, compact,
  startOpen = false, name = "", about = "", through = "", signingOut, onAskSignout, onSignout, onForget, onCancelSignout, signoutBusy, notice, Extra = null }) {
  const [open, setOpen] = useState(startOpen || Boolean(askKey));
  const [option, setOption] = useState("");
  const [askOwnKey, setAskOwnKey] = useState(0); // each press of Add key puts the cursor in this row's key field again
  const addKey = () => {
    setOpen(true); setAskOwnKey(count => count + 1);
    if (isKeyRow(source) && !source.paste) void onReconnect(source); // never looked at: its field comes with the first look
  };
  useEffect(() => { if (askKey) addKey(); }, [askKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const [memory, setMemory] = useState({ action: "", error: "", notice: "" });
  const [picked, setPicked] = useState(false);
  const [reading, setReading] = useState(null);
  const [readError, setReadError] = useState("");
  const hasMetal = Boolean(source.metal);
  const card = hasMetal && reading ? { ...source, metal: reading,
    warning: reading.issue || (source.warning !== source.metal.issue ? source.warning : "") } : source;
  useEffect(() => {
    if (!hasMetal || !api || memory.action) return;
    let stopped = false, pending = false;
    const refresh = async () => {
      if (document.hidden || pending) return;
      pending = true;
      try {
        const { metal } = await api({ id: source.id, operation: "model-status" });
        if (!stopped && metal) { setReading(metal); setReadError(""); }
      } catch (failure) {
        if (!stopped) setReadError(failure.message);
      } finally { pending = false; }
    };
    void refresh();
    const timer = setInterval(refresh, open ? 2500 : 8000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      stopped = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [api, source.id, hasMetal, open, memory.action]);
  const accelerated = card.metal?.decoder === "dflash2";
  const wide = accelerated && card.metal?.parallelDrafts === true;
  const compactDecoder = accelerated && card.metal?.compact === true;
  const localDefault = () => newChatApp() === "neyvia" && newChatDefaults("neyvia").model === MAC_Q6_ROUTE;
  useEffect(() => {
    if (!card.metal?.available) return;
    const sync = () => setPicked(localDefault());
    sync();
    window.addEventListener("nx:new-chat-defaults", sync);
    return () => window.removeEventListener("nx:new-chat-defaults", sync);
  }, [card.metal?.available]);
  const manageMemory = async action => {
    setMemory({ action, error: "", notice: "" });
    try {
      const result = await api({ id: card.id, operation: "model-memory", action, fromClick: true });
      if (result.metal) { setReading(result.metal); setReadError(""); }
      if (result.metal?.decoder) window.dispatchEvent(new Event("nx:local-model-status"));
      void onMemoryChange?.();
      const notice = action === "verify" && (result.metal?.decoder === "dflash2") === accelerated
        ? (accelerated ? "Q6, the image encoder and DFlash-2 passed verification." : "Both Q6 files and the image encoder match the original checksums.")
        : "";
      setMemory({ action: "", error: "", notice });
    } catch (error) {
      setMemory({ action: "", error: error.message, notice: "" });
    }
  };
  const selectedOption = option || card.connectOptions?.[0]?.id || "";
  const offer = signoutOffer(card);
  const proving = Boolean(card.proving);
  const proof = mergeProof(card);
  const fix = card.fix;
  const keyCard = card.kind === "key";
  const title = name || BUILT_IN[card.id] || (card.id === "antigravity" ? "Gemini via Antigravity" : card.label);
  const googleSetup = needsGoogleSetup(card);
  const builtIn = card.state === "broken" ? "" : BUILT_IN_WORDS[card.id];
  const isAgent = !["key", "connector", "local"].includes(card.kind);
  // One button, and it always moves the row towards working: sign in, renew a key, install, or (once it is set up) run one
  // tiny real chat. A row that works has none: its test and its sign-out are inside.
  // Many rows, one word each: a button's full name says which row it is for. While its row is being asked it waits in place.
  const step = (words, onClick, more) => <Button variant="outline" aria-label={buttonName(words, title)} loading={looking} disabled={Boolean(card.refreshing)} onClick={onClick} {...more}>{words}</Button>;
  let action = null;
  if (card.state === "installing") action = <Button loading>Installing…</Button>;
  else if (card.metal?.available) action = picked ? null : <Button variant="outline"
    onClick={() => saveNewChatDefaults("neyvia", { model: MAC_Q6_ROUTE, effort: "low" })}>Use for new chats</Button>;
  else if (waiting && card.kind === "local") action = <Button loading>Starting…</Button>;
  else if (waiting) action = <Button aria-label={buttonName("Stop waiting", title)} onClick={() => onStopWaiting(card)}>Stop waiting</Button>;
  else if (proving) action = null; // its word says so already
  else if (BUILT_IN[card.id] && card.state === "unchecked") action = null; // nothing to connect: it uses the AI connected here
  else if (isKeyRow(card) && card.state !== "broken") action = card.state === "connected" ? null
    : card.state === "configured" && card.check ? step("Check again", () => onRecheck(card)) // a key is here, its provider did not answer
      : open && card.paste ? null : step(card.check ? "Replace key" : "Add key", addKey); // open, the field is right there
  else if (card.keyField && fix?.kind === "keys") action = step(fix.label, () => {
    addKey();
    void openWebLink(card.keyField.keyPage).catch(() => {}); // the field's own link stays there if no browser opened
  });
  else if (["needs-signin", "broken", "configured", "not-installed"].includes(card.state) && ["terminal", "provider"].includes(fix?.kind)) {
    const label = card.state === "needs-signin" && ["claude-code", "antigravity", "codex"].includes(card.id) ? "Sign in" : fix.label || "Connect";
    action = step(label, () => onConnect(card, selectedOption ? { option: selectedOption } : {}));
  }
  else if (["needs-signin", "not-installed", "configured"].includes(card.state) && fix?.kind === "keys") action = step(fix.label, () => onKeys(fix.provider));
  // Neyvia cannot install this one: its own page, and a way to look again once it is here.
  else if (["needs-signin", "not-installed"].includes(card.state) && fix?.kind === "link") action = <>
    <a className="nx-btn nx-btn-outline nx-btn-md" href={fix.url} target="_blank" rel="noreferrer" aria-label={buttonName(fix.label, title)} onClick={() => onGet?.(card)}><span className="nx-btn-label">{fix.label}</span></a>
    {step("Check again", () => onRecheck(card), { variant: "ghost", icon: RefreshCw })}
  </>;
  else if (fix?.kind === "setup" && card.antigravity) action = open ? null : step(fix.label, () => setOpen(true));
  else if (fix?.kind === "install") action = step(fix.label || "Install", () => onInstall(card), consent ? { disabled: true } : undefined);
  else if (card.kind === "local" && card.state !== "connected") action = step("Look again", () => onReconnect(card));
  else if (["broken", "unchecked"].includes(card.state) || fix?.kind === "recheck") action = step("Connect", () => onReconnect(card));
  else if (card.provable && !proof?.ok && (card.state === "configured" || (card.state === "connected" && proof))) action = step(proof ? "Try again" : "Connect", () => onProve(card, false));

  const tool = card.id === "github" ? "GitHub's own tool" : card.label;
  const quitting = Boolean(card.signingOut);
  const headline = connectionHeadline(card, proof, waiting, proving);
  const said = words(card, headline);
  const busyNow = proving || card.state === "checking" || (waiting && card.signin?.state === "starting");
  // One you stopped is said where you stopped it, and gone on the next visit.
  const signinShown = card.signin && !["connected", "completed"].includes(card.signin.state) && (card.signin.state !== "cancelled" || endedHere);
  const below = waiting || consent || error || notice || quitting || signingOut || signinShown ? <>
    {signinShown ? <NxConnectionSignin card={card} api={api} /> : null}
    {consent ? <Confirm takeFocus={mayTakeFocus(card.id)} question={through ? `Install ${tool} for ${title}?` : `Install ${tool}?`} danger={false} yes="Install it" keep="Not now" onYes={() => onConsent(card, true)} onKeep={() => onConsent(card, false)}>{`${through ? `${through} ` : ""}Neyvia downloads ${through ? "it" : tool} and anything it needs, quietly, and can keep it up to date.`}</Confirm> : null}
    {signingOut && offer?.confirm ? <Confirm question={`${offer.label}?`} yes={offer.confirm} keep="Stay signed in" busy={signoutBusy === card.id} onYes={() => onSignout(card, offer)} onKeep={onCancelSignout}>{offer.explain}</Confirm> : null}
    {signingOut && savedKey && !offer?.confirm ? <Confirm question={`Forget the ${card.label} key?`} yes="Forget this key" busy={signoutBusy === card.id} onYes={() => onForget(card, savedKey)} onKeep={onCancelSignout}>{`Neyvia deletes the key it saved here. It keeps working until you revoke it at ${card.label}.`}</Confirm> : null}
    {quitting ? <p>Finish signing out in the window that opened. This row updates by itself.</p> : null}
    {notice ? <p role="status">{notice}</p> : null}
    <SettingError error={error} />
  </> : null;
  const facts = [
    keyCard && card.sources?.length ? ["Found in", card.sources.map(row => row.used && card.sources.length > 1 ? `${row.label} (the one Neyvia uses)` : row.label).join(", ")] : null,
    card.version ? ["Version", card.version] : null,
    card.lastReply ? ["Last reply", `${ago(card.lastReply.at)}: ${card.lastReply.text}`] : null,
    card.check?.checkedAt ? ["Last checked", `${ago(card.check.checkedAt)}, free, no tokens used`] : null,
    proof ? ["Last test", `${proof.ok ? "Passed" : "Failed"}${proof.at ? ` ${ago(proof.at)}` : ""}${proof.ms ? `, ${Math.round(proof.ms / 1000)} s` : ""}${proof.model ? `, ${proof.model}` : ""}`] : null,
    card.historyScope ? ["Chat history", card.historyScope] : null,
    card.steering ? ["Corrections", card.steering] : null,
    ...(card.local || []).map(row => [row.label, localModels(row)]),
    card.servers?.length && !card.local ? ["On this PC", card.servers.map(row => `${row.label}: ${row.running ? `${row.models} model${row.models === 1 ? "" : "s"}` : row.installed ? "not running" : "not installed"}`).join(", ")] : null,
    card.updates ? ["Updates", card.updates] : null,
  ].filter(Boolean);
  const canTest = ["connected", "configured"].includes(card.state) && card.provable;
  const signOut = offer?.confirm && offer.kind !== "keys" && !proving && !waiting;
  return (
    <OpenRow className={`nx-cn-card is-${card.state}`} data-connection={card.id} data-state={card.state} data-proven={proof?.ok ? "yes" : "no"} data-signin={card.signin?.state || "idle"}
      mark={<Mark card={card} />} title={title} line={fix?.kind === "install" && !consent && !error && !busyNow ? "Press once: Neyvia downloads it and anything it needs." : about && !card.accountIdentity && (said.line === (card.about || "") || card.state === "connected") ? about : said.line} tone={card.kind === "local" || card.state === "checking" ? "" : TONES[connectionTone(card, proving, waiting, proof)] || ""}
      value={said.state ? <>{busyNow ? <Spinner size={12} /> : null}{said.state}</> : null} button={action} open={open} onToggle={() => { setOpen(!open); setAskOwnKey(0); }} below={below}>
      {card.metal?.available || card.metal?.canUnload || card.metal?.decoder ? <>
        {card.metal.available ? <p>{picked ? "New chats use Q6 on this Mac." : "Choose Q6 in the chat’s model menu. No API key is needed."} It loads on the first message and frees memory after {Math.round(card.metal.idleSeconds / 60)} idle minutes, or sooner if your Mac needs RAM.</p> : null}
        {card.metal.images ? <p>Text and images stay on this Mac for inference. Local text recognition can help read screenshots.</p>
          : card.metal.imageIssue ? <p>Text only. {card.metal.imageIssue}</p> : null}
        {card.metal.decoder ? <>
          <p aria-live="polite">
            <strong>{compactDecoder ? "DFlash-2 · Compact" : wide ? "DFlash-2 · Parallel drafts" : accelerated ? "DFlash-2 · Experimental" : "Standard Q6"}</strong>{" "}
            {compactDecoder
              ? "Q6 builds a smaller working copy in memory. Neyvia remembers this choice."
              : accelerated ? "The first load builds a local index. Neyvia remembers this choice."
              : "DFlash-2 can speed up longer replies. Q6 checks its suggestions, and answers can differ."}
            {!card.metal.decoderSelectable && card.metal.state !== "loading"
              ? (card.metal.loaded ? " Unload Q6 to switch." : " Release files to switch.") : ""}
          </p>
          <div className="nx-set-buttons">
            <Button variant="outline" disabled={Boolean(memory.action) || !card.metal.decoderSelectable}
              onClick={() => manageMemory(accelerated ? "standard" : "dflash2")}>
              {accelerated ? "Use Standard Q6" : "Try DFlash-2"}
            </Button>
            {typeof card.metal.compact === "boolean" ?
              <Button variant="outline" disabled={Boolean(memory.action) || !card.metal.decoderSelectable}
                onClick={() => manageMemory(compactDecoder ? "dflash2" : "dflash2-compact")}>
                {compactDecoder ? "Use regular DFlash-2" : "Try Compact"}
              </Button> : null}
            {typeof card.metal.parallelDrafts === "boolean" ?
              <Button variant="outline" disabled={Boolean(memory.action) || !card.metal.decoderSelectable}
                onClick={() => manageMemory(wide ? "dflash2" : "dflash2-wide")}>
                {wide ? "Use regular DFlash-2" : "Try Parallel drafts"}
              </Button> : null}
          </div>
        </> : null}
        {typeof card.metal?.compact === "boolean" ?
          <p>Compact is experimental. It rounds some weights in memory to speed up one reply. Answers can change, including code and math. Engine budget 31 GiB.</p> : null}
        {typeof card.metal?.parallelDrafts === "boolean" ? <p>{wide
          ? "In a new Q6 chat, use + → Parallel drafts or type /parallel. Each task sees only the shared instructions and its own text."
          : "Parallel drafts lets Q6 work on 2–16 independent parts of one reply. Longer tasks may wait for memory."}{" "}
          Experimental. Engine budget 35 GiB. Parts can disagree.</p> : null}
        {card.metal.poolTokens ? <p>
          Up to {card.metal.slots} chats share {Math.round(card.metal.poolTokens / 1024)}K tokens. Long requests wait for space.
          {card.metal.loaded && Number.isFinite(card.metal.residentBytes)
            ? ` Q6 uses ${(card.metal.residentBytes / (1024 ** 3)).toFixed(1)} GiB of resident memory.`
            : ""}
        </p> : accelerated && card.metal.loaded && Number.isFinite(card.metal.footprintBytes)
          ? <p>macOS reports a {(card.metal.footprintBytes / (1024 ** 3)).toFixed(1)} GiB memory footprint for the Q6 engine.</p>
          : null}
        <div className="nx-set-buttons">
          {card.metal.available ? <Button variant="outline" loading={memory.action === "load" || (memory.action === "unload" && card.metal.loaded) || card.metal.state === "loading"}
            disabled={Boolean(memory.action)} onClick={() => manageMemory(card.metal.loaded ? "unload" : "load")}>
            {card.metal.state === "loading" || memory.action === "load" ? "Loading…" : card.metal.loaded ? "Unload model" : "Load now"}
          </Button> : null}
          {card.metal.canUnload && !card.metal.loaded ? <Button loading={memory.action === "unload"} disabled={Boolean(memory.action)}
            onClick={() => manageMemory("unload")}>Release files</Button> : null}
          <Button loading={memory.action === "verify"} disabled={Boolean(memory.action)} onClick={() => manageMemory("verify")}>Verify files</Button>
          <Button disabled={Boolean(memory.action)} onClick={() => manageMemory("status")}>Refresh</Button>
        </div>
        <div aria-live="polite">
          {memory.action === "verify" ? <p>Checking the model files…</p> : null}
          {memory.notice ? <p>{memory.notice}</p> : null}
          <SettingError error={memory.error || readError} />
        </div>
      </> : null}
      {builtIn ? <p>{builtIn}</p> : !card.metal?.available && headline.why && headline.why !== said.line ? <p>{card.accountIdentity && said.line === card.accountIdentity ? headline.why.replace(`Signed in on this PC as ${card.accountIdentity}. `, "") : headline.why}</p> : null}
      {!builtIn && card.about && !said.line?.includes(card.about) ? <p>{card.about}</p> : null}
      {card.connectOptions?.length > 1 && !waiting && !proving && ["needs-signin", "broken", "configured"].includes(card.state)
        ? <label className="nx-set-buttons">Sign in with <Pick label={`Sign-in provider for ${card.label}`} value={selectedOption} onChange={setOption} options={card.connectOptions.map(choice => ({ value: choice.id, label: choice.label }))} /></label> : null}
      {card.keyField ? <NxKeyField api={api} card={card.keyField} focus={askOwnKey} onSaved={async () => { await api({ operation: "status", force: true, id: card.id }); await onKeySaved?.(); }} /> : null}
      {card.keyField && !waiting && card.state === "needs-signin" ? <div className="nx-set-buttons"><Button onClick={() => onConnect(card)}>Use my ChatGPT plan instead</Button></div> : null}
      {keyCard && card.paste ? <NxKeyField api={api} card={card} focus={askOwnKey} onSaved={onKeySaved} /> : null}
      {keyCard && card.paste && fix?.kind === "provider" && !waiting && !googleSetup ? <div className="nx-set-buttons"><Button variant="outline" onClick={() => onConnect(card)}>{fix.label === "Connect" ? `Sign in to ${card.label}` : fix.label}</Button></div> : null}
      {card.provider === "gemini" && card.google ? <GoogleGemini google={card.google} connected={card.state === "connected"} /> : null}
      {googleSetup && !waiting && fix?.kind === "provider" ? <div className="nx-set-buttons"><Button variant="outline" loading={looking} onClick={() => onRecheck(card)}>Check Google setup</Button></div> : null}
      {card.antigravity ? <Antigravity initial={card.antigravity} onChange={onProviderChange} /> : null}
      {card.warning ? <p className="nx-cn-warning" role="note"><Icon as={TriangleAlert} size={14} />{card.warning}</p> : null}
      {facts.length && !compact ? <dl className="nx-cn-facts">{facts.map(([name, text]) => <div key={name}><dt>{name}</dt><dd>{text}</dd></div>)}</dl> : null}
      <Steps proof={proof} proving={proving} />
      {canTest || signOut || savedKey || card.docs ? (
        <div className="nx-set-buttons">
          {canTest ? <Button variant="outline" disabled={proving} title="One tiny chat on your plan: it reads a file, and Neyvia checks the answer" onClick={() => onProve(card, false)}>{proof ? "Test it again" : "Test it"}</Button> : null}
          {canTest && !compact && !["kimi-code", "gptme"].includes(card.id) ? <Button disabled={proving} onClick={() => onProve(card, true)}>Test a long chat</Button> : null}
          {signOut && !compact ? <Button disabled={signingOut || quitting} onClick={() => onAskSignout(card)}>{quitting ? "Signing out…" : "Sign out…"}</Button> : null}
          {savedKey ? <Button disabled={signingOut} onClick={() => onAskSignout(card)}>Forget this key…</Button> : null}
          {card.docs ? <a className="nx-btn nx-btn-ghost nx-btn-md" href={card.docs} target="_blank" rel="noreferrer"><Icon as={ExternalLink} size={14} /><span className="nx-btn-label">Its own guide</span></a> : null}
        </div>
      ) : null}
      {isAgent && !compact ? <NeyviaPackCard identity={card.id} missing={card.state === "not-installed" ? card.label : ""} /> : null}
      {isAgent && !compact && Extra ? <Extra card={card} /> : null}
    </OpenRow>
  );
}

// Gemini's two official doors on one card (gemini_google.py): the one-time Google client setup as three linked steps
// until it is done, then what is true now: who signed in, which models answered, limits as observed.
function GoogleGemini({ google, connected }) {
  const setup = google.setup || {};
  const showSteps = !setup.ready && google.via !== "google";
  return (
    <div className="nx-cn-google" data-google-via={google.via || "none"}>
      {connected && google.lines?.length ? <ul className="nx-cn-google-lines">{google.lines.slice(1).map(line => <li key={line}>{line}</li>)}</ul> : null}
      {showSteps ? (
        <>
          <p>Gemini API usage has separate pricing. To sign in with Google, set up a desktop client first.</p>
          <ol className="nx-cn-google-steps">
            {(setup.steps || []).map(step => (
              <li key={step.id} data-done={step.done ? "yes" : "no"}>
                <a href={step.url} target="_blank" rel="noreferrer">{step.label}</a>{step.done ? " ✓" : ""}
              </li>
            ))}
          </ol>
          <p>{setup.found ? "Neyvia found the desktop client. You can sign in with Google." : "After downloading the client file, choose Check Google setup."}</p>
          {setup.keyDoor ? <p><a href={setup.keyDoor.url} target="_blank" rel="noreferrer">{setup.keyDoor.label}</a>: make a key there and paste it above.</p> : null}
        </>
      ) : null}
      {google.via === "google" && setup.note ? <p>{setup.note}</p> : null}
    </div>
  );
}

// Gemini on the Google subscription through Google's own Antigravity agent (antigravity_acp.py): the warning stays on
// the card; nothing installs, signs in or runs until Paul turns on "I accept this risk".
function Antigravity({ initial, onChange }) {
  const [state, setState] = useState(initial);
  useEffect(() => { setState(initial); }, [initial]);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const act = async (action, extra = {}) => {
    setBusy(action); setError("");
    try {
      const result = await connectionsApi({ operation: "antigravity", action, ...extra });
      if (result?.card) setState(result.card);
      await onChange?.();
    } catch (failure) {
      setError(failure.message || "Antigravity could not complete this step. Try again.");
      await onChange?.();
    }
    finally { setBusy(""); }
  };
  return (
    <div className="nx-cn-agy" data-agy-state={state.state}>
      <p role="note">{state.warning}</p>
      {busy === "install" ? <p role="status">Downloading and verifying the Antigravity CLI…</p> : null}
      {state.checking && !busy ? <p role="status">Checking your Google sign-in…</p> : null}
      <div className="nx-set-buttons">
        {!state.acceptedRisk ? <Button variant="outline" loading={busy === "accept"} onClick={() => act("accept")}>I accept this risk</Button>
          : <Button disabled={Boolean(busy)} onClick={() => act("accept", { accept: false })}>Turn it off</Button>}
        {state.acceptedRisk && !state.installed ? <Button variant="outline" loading={busy === "install"} onClick={() => act("install")}>Install Google's Antigravity CLI</Button> : null}
        {state.acceptedRisk && state.installed ? <Button disabled={Boolean(busy) || state.checking} loading={busy === "probe"} onClick={() => act("probe")}>Check again</Button> : null}
      </div>
      {error ? <p className="nx-notice is-error" role="alert">{noticeWords(error)}</p> : null}
    </div>
  );
}
