import { useCallback, useEffect, useRef, useState } from "react";
import { KeyRound, LogIn, Plus, RefreshCw } from "lucide-react";

import { backendBase, plainFailure } from "./nxApi.js";
import { openWebLink } from "./nxWebLinks.js";
import { getOs, os } from "./nxOsStore.js";
import { Button, Icon, ago } from "./nxPrimitives.jsx";
import { PanelError } from "./NxErrorNotice.jsx";
import { connectionSnapshot, subscribeConnection } from "./nxServiceFetch.js";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { Section } from "./NxPage.jsx";
import { SettingError, SettingMore } from "./NxSettingsKit.jsx";
import { announce } from "./nxAnnounce.js";
import { connectionHeadline, groupSignins, mergeProof, needsGoogleSetup, orderKeyCards, signoutOffer } from "./nxConnectionsModel.js";
import { BUILT_IN, NxConnectionCard } from "./NxConnectionCard.jsx";
import { ProviderMark } from "./ProviderMark.jsx";
import { signinActive, useConnectionSignin } from "./NxConnectionSignin.jsx";
import "./nxConnections.css";

// Every account, agent and key Neyvia works with, one row each: its name, its state in a word, and a button only when there
// is something to press. What works is in the open; what could be added waits in a closed row. The same list is Settings >
// Connections, the setup step (`compact`) and the launcher (`focus`: one row, and the step a typed command asked for).

function clearApproval(approvalId) {
  const clear = () => { for (const notice of getOs().notices.filter(row => row.approvalId === approvalId)) os.dismiss(notice.id); };
  clear();
  setTimeout(clear, 1200); // the bus notice can arrive after the card's own consent
}

function base() {
  const source = globalThis.window?.__NEYVIA_UI_SOURCE__;
  const service = globalThis.window?.__NEYVIA_UI_SERVICE__;
  return backendBase() || [source, service].find(value => typeof value === "string" && value.startsWith("http")) || "";
}

export async function connectionsApi(body) { return api(body); }

async function api(body, opening = false) {
  const target = base();
  // Provider callbacks must reach the PC service when this view is embedded in
  // a desktop webview. Its tauri.localhost origin cannot receive OAuth returns.
  if (body?.operation === "connect" && /^(?:tauri:|https?:\/\/tauri\.localhost(?:[:/]|$)|null$)/i.test(String(body.callbackBaseUrl || ""))) {
    body = { ...body, callbackBaseUrl: target };
  }
  const response = await fetch(`${target}/api/ui/connections`, body ? {
    method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : { credentials: "include", ...(opening ? { priority: "high" } : {}) });
  const result = await response.json().catch(() => ({}));
  const data = result?.data ?? result;
  if (!response.ok || result?.ok === false || data?.ok === false) {
    throw new Error(data?.why || data?.error || result?.error || plainFailure(response.status, "The connection check"));
  }
  return data;
}

// The last reading, so the list is there at once the next time; a fresh one fills in behind it.
let lastData = null;
// Runners for security tests: not chat agents, so they never sit among the ones you talk to.
const SECURITY = new Set(["rook", "wallbreaker"]);
// The plan name in Setup, and the program that handles its sign-in.
const FIRST = {
  "claude-code": ["Claude", "With your Claude plan.", "Claude works here through Claude Code, Anthropic's own program."],
  codex: ["ChatGPT", "With your ChatGPT plan.", "ChatGPT works here through Codex, OpenAI's own free program."],
  antigravity: ["Gemini", "Review the Antigravity warning before using a Google AI plan.", "Google's Antigravity handles this sign-in."],
};
const isKey = card => card.kind === "key" || card.id.startsWith("key-");
const providerOf = card => card.provider || (card.id.startsWith("key-") ? card.id.slice(4) : "");
const isSummary = card => card.kind === "keys" || card.id === "api-keys";
const isLocal = card => card.kind === "local" || card.id === "local-models";
// A service agents work with, not an agent: its row keeps its own sign-in, under the apps.
const isService = card => card.id === "github";
const isApp = card => card.kind === "connector" || card.id.startsWith("connector:");
const worked = card => Boolean(card.accountIdentity || card.authSeenAt || card.lastReply);

/** Where a row goes: "fix" (it worked and stopped), "ready", or "add" (never set up here). */
function placeOf(card) {
  if (isLocal(card)) return "ready";
  if (isKey(card)) return card.state === "connected" ? "ready" : ["expired", "refused"].includes(card.check?.verdict) || card.state === "broken" ? "fix" : "add";
  if (SECURITY.has(card.id)) return "add";
  if (BUILT_IN[card.id] && card.state === "unchecked") return "ready"; // nothing to add, so it never sits among those to connect
  if (card.state === "broken" || (card.state === "needs-signin" && worked(card))) return "fix";
  return card.state === "connected" || card.state === "configured" || (card.state === "checking" && card.installed) ? "ready" : "add";
}

// Rows whose Get or Install was pressed: the program may arrive from its own page, so these few are looked at again when the
// person comes back, also after a reload. A look at every missing one would ask ten programs on each return.
const WENT = "neyvia.connections.went";
const wentFor = () => { try { return JSON.parse(sessionStorage.getItem(WENT)) || []; } catch { return []; } };
const setWent = (id, on) => { try { sessionStorage.setItem(WENT, JSON.stringify([...wentFor().filter(row => row !== id), ...(on ? [id] : [])])); } catch { /* storage is off: Check again is on the row */ } };

/** The pressed button is often replaced (Connect becomes Get Hermes) or its row moves up: the keyboard goes along with it. */
function useKeptFocus() {
  const box = useRef(null);
  const held = useRef(null);
  useEffect(() => {
    const was = held.current, at = document.activeElement;
    if (!was || (at && at !== document.body) || (was.element.isConnected && was.element.disabled)) return;
    const row = [...(box.current?.querySelectorAll("[data-connection]") || [])].find(item => item.dataset.connection === was.id);
    const next = was.element.isConnected ? was.element : row?.querySelector(".nx-page-row-actions :is(a, button):not(:disabled)") || row?.querySelector(".nx-page-row-main");
    next?.focus({ preventScroll: true });
  });
  return {
    ref: box,
    onFocus: event => { const id = event.target.closest?.("[data-connection]")?.dataset.connection; held.current = id ? { element: event.target, id } : null; },
    // Moved on by the person. A button that went grey while its row is asked, or a window no longer in front, is not that.
    onBlur: event => { if (document.activeElement !== event.target && !event.target.disabled) held.current = null; },
  };
}

export function NxConnections({ compact = false, onConnected, onReady, focus = null, Extra = null, after = null }) {
  const [data, setData] = useState(() => lastData);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState({});
  const [keys, setKeys] = useState(focus?.keys || ""); // the provider whose key field is asked for, or true for any
  const [asks, setAsks] = useState(1); // how often: asking for the same field twice opens it twice
  const [looking, setLooking] = useState({}); // the rows whose button was pressed and that are being looked at
  const [consents, setConsents] = useState({});
  const [signout, setSignout] = useState(null); // the card id whose sign-out confirm is open
  const [signoutBusy, setSignoutBusy] = useState("");
  const [notices, setNotices] = useState({});

  const answered = useRef(new Set()); // install questions answered here: a late status must not ask them again
  const load = useCallback(async (force, id, opening = false) => {
    setBusy(true);
    try {
      const next = force ? await api({ operation: "status", force: true, ...(id ? { id } : {}) }) : await api(null, opening);
      lastData = next;
      setData(next);
      setError("");
      // A question left open by an agent or an earlier visit comes back on its card.
      const open = (next?.cards || []).filter(card => card.installRequest?.approvalId && !answered.current.has(card.installRequest.approvalId));
      if (open.length) setConsents(current => ({ ...Object.fromEntries(open.map(card => [card.id, card.installRequest.approvalId])), ...Object.fromEntries(Object.entries(current).filter(([, value]) => value)) }));
      return next;
    } catch (failure) {
      if (id) setErrors(current => ({ ...current, [id]: failure.message })); else setError(failure.message);
      return null;
    } finally { setBusy(false); }
  }, []);

  // On opening, and on coming back: a window beside the browser never becomes hidden, so the focus counts too.
  const lookBack = useRef(null);
  useEffect(() => {
    let last = Date.now();
    // The setup question has no choices to show until the first read.
    // Periodic checks keep the normal queue position.
    void load(false, null, true).then(next => lookBack.current?.(next?.cards));
    const refresh = async () => {
      if (document.visibilityState !== "visible" || Date.now() - last < 1500) return;
      last = Date.now();
      if (!(await lookBack.current?.())) void load(false);
    };
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("focus", refresh);
    return () => { document.removeEventListener("visibilitychange", refresh); window.removeEventListener("focus", refresh); };
  }, [load]);

  const cards = data?.cards || [];
  // An OpenAI key counts too: it runs the model a new chat starts with. Any other key still needs a model of its own picked first.
  const anyReady = cards.some(card => card.id === "key-openai" && card.state === "connected") || cards.some(card => !isKey(card) && !isSummary(card) && !isLocal(card) && !isApp(card) && !isService(card) && !BUILT_IN[card.id] && placeOf(card) === "ready");
  // The second word is which agents are ready, so setup can start the first chat on one of them.
  const readyAgents = cards.filter(card => ["claude-code", "codex"].includes(card.id) && placeOf(card) === "ready").map(card => card.id).join(",");
  useEffect(() => { onReady?.(anyReady, readyAgents ? readyAgents.split(",") : []); }, [anyReady, readyAgents, onReady]);
  // The list could not be read because the PC was away: read it again as soon as the PC is back.
  useEffect(() => (error ? subscribeConnection(() => { if (!connectionSnapshot()) void load(false); }) : undefined), [error, load]);
  const fail = useCallback((id, message) => setErrors(current => ({ ...current, [id]: message })), []);
  const { waiting, onConnect, onStopWaiting, expectSignin, endedHere } = useConnectionSignin({ cards, api, load, fail, onConnected });
  const kept = useKeptFocus();
  // What became of a button that was pressed, said once to a screen reader each time it changes.
  const pressed = useRef(new Map());
  const wordOf = card => connectionHeadline(card, mergeProof(card), Boolean(waiting[card.id] || signinActive(card)), Boolean(card.proving)).state;
  const listen = card => { if (!pressed.current.has(card.id)) pressed.current.set(card.id, wordOf(card)); };
  useEffect(() => {
    for (const card of cards) {
      const word = pressed.current.has(card.id) ? wordOf(card) : "";
      if (!word || pressed.current.get(card.id) === word) continue;
      pressed.current.set(card.id, word);
      // A key row without a key puts the cursor in its field, which says enough.
      if (!isKey(card) || card.state !== "not-installed" || card.signin) announce(`${(compact && FIRST[card.id]?.[0]) || card.label}: ${card.state === "not-installed" ? "not on this PC yet" : word}`);
    }
  }, [cards, waiting]); // eslint-disable-line react-hooks/exhaustive-deps
  const anyProving = cards.some(card => card.proving);
  const anyProof = cards.some(card => card.proof);
  useEffect(() => {
    const expiries = cards.map(card => Date.parse(card.proof?.at) + 300000 - Date.now()).filter(ms => Number.isFinite(ms) && ms >= 0);
    if (!expiries.length) return undefined;
    const timer = setTimeout(() => setData(current => ({ ...current })), Math.min(...expiries) + 1);
    return () => clearTimeout(timer);
  }, [data]);
  const anyInstalling = cards.some(card => card.state === "installing");
  const anyWaiting = Object.values(waiting).some(Boolean) || cards.some(card => signinActive(card) || card.signingOut);
  const measuring = Boolean(data?.checking || cards.some(card => card.antigravity?.checking));
  useEffect(() => {
    if (!anyProving && !anyWaiting && !anyInstalling && !measuring && !anyProof) return undefined;
    const timer = setInterval(() => void load(false), anyWaiting ? 1600 : anyProving || anyInstalling || measuring ? 2000 : 15000);
    return () => clearInterval(timer);
  }, [anyProving, anyWaiting, anyInstalling, measuring, anyProof, load]);

  // An install question left open is a "not now": without this, Home would go on asking for it long after the list is gone.
  const asked = useRef({});
  const askedHere = useRef(new Set()); // only the ones asked on this visit: an agent's own question stays open
  const gone = useRef(false);
  asked.current = consents;
  const dismiss = (id, approvalId) => { answered.current.add(approvalId); clearApproval(approvalId); return api({ operation: "dismiss-install", id, approvalId, fromClick: true }); };
  useEffect(() => {
    gone.current = false;
    const drop = () => { for (const [id, approvalId] of Object.entries(asked.current)) if (approvalId && askedHere.current.has(approvalId)) void dismiss(id, approvalId).catch(() => {}); };
    window.addEventListener("pagehide", drop);
    return () => { gone.current = true; window.removeEventListener("pagehide", drop); drop(); };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // `pressed`: the person pressed this card's own button, which says what gets downloaded, so that press is their yes.
  // A launcher command or an agent's request still shows the question.
  const askInstall = async (card, pressed = false) => {
    fail(card.id, ""); listen(card); setWent(card.id, true);
    try {
      const result = await api({ operation: "install", id: card.id, fromClick: true });
      if (result.needsConsent && result.approvalId) {
        if (gone.current) { await dismiss(card.id, result.approvalId); return; } // the list closed while it was being asked
        if (pressed) {
          answered.current.add(result.approvalId);
          clearApproval(result.approvalId);
          await api({ operation: "install", id: card.id, fromClick: true, consent: true, approvalId: result.approvalId });
          expectSignin(card);
        } else {
          askedHere.current.add(result.approvalId);
          setConsents(current => ({ ...current, [card.id]: result.approvalId }));
          clearApproval(result.approvalId); // the inline consent owns this decision
        }
      }
      else if (result.needsConsent) throw new Error(result.error || "Installation was declined. Try again when you are ready.");
      else {
        if (result.install?.approvalId) clearApproval(result.install.approvalId);
        expectSignin(card); // GitHub's sign-in starts by itself once its tool is here
      }
      await load(false);
    } catch (failure) { fail(card.id, failure.message); }
  };
  const onConsent = async (card, yes) => {
    const approvalId = consents[card.id];
    if (!approvalId) return;
    answered.current.add(approvalId);
    if (!yes) {
      try {
        await api({ operation: "dismiss-install", id: card.id, approvalId, fromClick: true });
      } catch (failure) { fail(card.id, failure.message); return; }
    }
    clearApproval(approvalId);
    setConsents(current => ({ ...current, [card.id]: null }));
    if (!yes) return;
    try {
      await api({ operation: "install", id: card.id, fromClick: true, consent: true, approvalId });
      expectSignin(card);
      await load(false);
    } catch (failure) { fail(card.id, failure.message); }
  };
  // Connect on a card that is broken or was never checked: ask the provider again, then keep going to whatever connecting
  // still needs (its sign-in, or one test chat), so the button never stops at "checked".
  const lookAt = async card => {
    fail(card.id, ""); notify(card.id, ""); listen(card);
    let next = await load(true, card.id);
    for (let tries = 0; next?.checking && tries < 40; tries += 1) {
      await new Promise(resolve => setTimeout(resolve, 1500));
      next = await load(false);
    }
    return next?.cards?.find(row => row.id === card.id) || null;
  };
  const whileLooking = async (card, act) => {
    setLooking(current => ({ ...current, [card.id]: true }));
    try { await act(); } finally { setLooking(current => ({ ...current, [card.id]: false })); }
  };
  // The row can be older than this PC: someone who installed the program themselves is told so, not asked to install it again.
  const onInstall = (card, pressed = false) => whileLooking(card, async () => {
    const fresh = card.state === "not-installed" ? await lookAt(card) : card;
    if (fresh?.fix?.kind === "install") await askInstall(fresh, pressed);
    else if (fresh && fresh.state !== "not-installed") { setWent(card.id, false); notify(card.id, "It is on this PC already, so nothing was installed."); }
  });
  lookBack.current = async (list = cards) => {
    const missing = list.filter(card => card.state === "not-installed" && wentFor().includes(card.id) && !looking[card.id] && !consents[card.id]);
    for (const card of missing) await whileLooking(card, async () => { if (((await lookAt(card))?.state || "not-installed") !== "not-installed") setWent(card.id, false); });
    return missing.length;
  };
  // Check again only looks: it never goes on to a sign-in or an install.
  const onRecheck = card => whileLooking(card, async () => {
    const fresh = await lookAt(card);
    if (fresh?.id === "key-gemini" && fresh.state !== "connected") {
      notify(card.id, needsGoogleSetup(fresh) ? "No Google desktop client found yet. Check Downloads or Desktop." : "Google setup is ready. You can sign in.");
    } else if (fresh?.state === "not-installed") notify(card.id, "Still not found on this PC.");
  });
  const onReconnect = card => whileLooking(card, async () => {
    const fresh = await lookAt(card);
    if (!fresh || (isKey(fresh) && fresh.paste)) return; // a key row has its field, and its own sign-in button, inside
    if (["needs-signin", "broken", "configured", "not-installed"].includes(fresh.state) && ["terminal", "provider"].includes(fresh.fix?.kind)) await onConnect(fresh);
    else if (fresh.fix?.kind === "keys" && fresh.state !== "connected") askFor(fresh);
    else if (fresh.fix?.kind === "install") await askInstall(fresh, true);
    else if (["connected", "configured"].includes(fresh.state) && fresh.provable && !mergeProof(fresh)?.ok) await onProve(fresh, false);
    else if (fresh.state === "broken") fail(card.id, fresh.why || "It still does not answer. Open the details for what it said.");
  });
  const onProve = async (card, longChat) => {
    fail(card.id, ""); listen(card);
    try {
      await api({ operation: "prove", id: card.id, longChat, fromClick: true });
      await load(false);
    } catch (failure) { fail(card.id, failure.message); }
  };

  const notify = (id, message) => setNotices(current => ({ ...current, [id]: message }));
  const onAskSignout = card => {
    fail(card.id, ""); notify(card.id, "");
    // gptme has no sign-in of its own: it uses the keys below.
    if (signoutOffer(card)?.kind === "keys") { openKeys(true); return; }
    setSignout(card.id);
  };
  const onSignout = async (card, offer) => {
    setSignoutBusy(card.id);
    try {
      const result = await api({ operation: "signout", id: card.id, fromClick: true, confirm: true });
      setSignout(null);
      notify(card.id, result.note || (result.signedOut ? `Signed out: ${card.label} ran its own sign-out (${result.ran}).` : ""));
      await load(false);
    } catch (failure) { fail(card.id, failure.message); }
    finally { setSignoutBusy(""); }
  };
  const onForget = async (card, row) => {
    setSignoutBusy(card.id);
    try {
      const result = await api({ operation: "forget-key", provider: row.id, fromClick: true, confirm: true });
      setSignout(null);
      notify(card.id, result.stillFound ? `Neyvia forgot the ${row.label} key it saved. A ${row.label} key is still found in this PC's environment or another app.` : `Neyvia forgot the ${row.label} key it saved.`);
      await load(false);
    } catch (failure) { fail(card.id, failure.message); }
    finally { setSignoutBusy(""); }
  };

  // A command from the launcher ("connect Claude", "sign out of Codex", "test OpenCode"): once the card is known, take the
  // step it asked for through the same handler as the card's own button. A sign-out only opens the confirm; an install only
  // asks for consent. A key field (OpenCode Go, API keys) is already open from the first render.
  const acted = useRef(Boolean(focus?.keys));
  useEffect(() => {
    if (!focus || acted.current) return;
    const card = cards.find(row => row.id === focus.card);
    if (!card || card.state === "checking" || card.proving) return;
    acted.current = true;
    const fix = card.fix;
    const offer = signoutOffer(card);
    if (focus.verb === "signout") { if (offer && offer.kind !== "none") onAskSignout(card); }
    else if (focus.verb === "test") { if (["connected", "configured"].includes(card.state) && card.provable) void onProve(card, false); }
    else if (focus.verb === "connect" || focus.verb === "renew") {
      if (["needs-signin", "broken", "configured", "not-installed"].includes(card.state) && ["terminal", "provider"].includes(fix?.kind)) void onConnect(card);
      else if (fix?.kind === "keys") askFor(card);
      else if (fix?.kind === "install") void onInstall(card);
    }
  }, [focus, cards]); // eslint-disable-line react-hooks/exhaustive-deps

  // An agent with a key field of its own (OpenCode) asks there: its provider's key row is not on every screen.
  const askFor = card => {
    if (!card.keyField) { openKeys(card.fix.provider); return; }
    openKeys(card.id);
    void openWebLink(card.keyField.keyPage).catch(() => {});
  };
  const openKeys = provider => { setKeys(typeof provider === "string" && provider ? provider : true); setAsks(count => count + 1); };
  // The keys Neyvia itself saved can be forgotten from their own row.
  const savedKeys = cards.find(isSummary)?.keys || [];
  const row = (card, more = {}) => (
    <NxConnectionCard key={card.id} card={card} api={api} compact={compact} startOpen={Boolean(focus)} looking={Boolean(looking[card.id])} waiting={Boolean(waiting[card.id] || signinActive(card))} error={errors[card.id]}
      consent={consents[card.id]} onInstall={next => onInstall(next, true)} onConsent={onConsent} onStopWaiting={onStopWaiting}
      onGet={next => setWent(next.id, true)} endedHere={endedHere(card)} onConnect={(next, extra) => { listen(next); return onConnect(next, extra); }} onProve={onProve} onReconnect={next => void onReconnect(next)} onRecheck={next => void onRecheck(next)} onKeys={openKeys} askKey={keys === (isKey(card) ? providerOf(card) : card.id) ? asks : 0} onKeySaved={async () => { await load(false); if (!isKey(card)) onConnected?.(card); }} onMemoryChange={() => load(false)} onProviderChange={() => load(false)}
      savedKey={savedKeys.find(key => key.saved && key.id === card.provider) || null}
      signingOut={signout === card.id} signoutBusy={signout === card.id ? signoutBusy : ""} notice={notices[card.id]}
      onAskSignout={onAskSignout} onSignout={onSignout} onForget={onForget} onCancelSignout={() => setSignout(null)} Extra={Extra} {...more} />
  );
  if (!data) return error ? <PanelError error={error} onRetry={() => void load(false)} /> : <PaneLoading what="Connections" shape="rows" compact onRetry={() => void load(false)} />;

  // One row, for the launcher and the new-chat menu. A key goes to its provider's own row.
  if (focus) {
    const asked = typeof focus.keys === "string" ? cards.filter(card => providerOf(card) === focus.keys) : cards.filter(card => card.id === focus.card && !isSummary(card));
    if (!asked.length && !focus.keys && focus.card && focus.card !== "api-keys") {
      return <PanelError error="This provider is missing from Connections." onRetry={() => void load(false)} />;
    }
    const list = asked.length ? asked : orderKeyCards(cards.filter(isKey));
    return <div className="nx-cn is-focus" {...kept} role="group" aria-label="Connections"><SettingError error={error} />{list.map(card => row(card, { startOpen: list.length === 1 }))}</div>;
  }

  // Sorted by id, not kind: a row still being checked has kind "pending" and must not jump to another list meanwhile.
  const agents = cards.filter(card => !isKey(card) && !isSummary(card) && !isLocal(card) && !isApp(card) && !isService(card));
  const services = cards.filter(isService);
  const builtIn = agents.filter(card => BUILT_IN[card.id]);
  const models = orderKeyCards(cards.filter(card => isKey(card)));
  // The keys that work, by name, for the closed row they sit in.
  const working = [...models.filter(card => card.state === "connected").map(card => card.label), ...cards.filter(card => isLocal(card) && card.state === "connected").map(card => card.label)];
  const apps = cards.filter(isApp);
  const at = (list, place) => list.filter(card => placeOf(card) === place);
  const add = { agents: [...at(agents, "add")].sort((a, b) => Number(SECURITY.has(a.id)) - Number(SECURITY.has(b.id))), models: at(models, "add") };
  const mine = at(agents, "ready").filter(card => !BUILT_IN[card.id]);
  const readyApps = apps.filter(card => card.state === "connected");
  const askApps = apps.filter(card => card.state !== "connected");
  const asking = busy || measuring;
  // Setup shows the plan choices first.
  if (compact) {
    const builtIn = cards.find(card => isLocal(card) && (card.metal?.available || card.metal?.canUnload));
    const named = Object.keys(FIRST).map(id => cards.find(card => card.id === id)).filter(Boolean);
    const others = agents.filter(card => !FIRST[card.id]);
    const works = others.filter(card => card.installed && placeOf(card) === "ready" && !BUILT_IN[card.id]);
    const rest = others.filter(card => !works.includes(card));
    return (
      <div className="nx-cn is-compact" {...kept} role="group" aria-label="The AI you use">
        <SettingError error={error} />
        {builtIn ? row(builtIn, { name: "On this Mac" }) : null}
        {named.map(card => row(card, { name: FIRST[card.id][0], about: FIRST[card.id][1], through: FIRST[card.id][2] }))}
        {works.map(card => row(card))}
        {rest.length ? <SettingMore mark={<Icon as={Plus} size={18} />} title="Another agent">{[...at(rest, "ready"), ...at(rest, "fix"), ...add.agents.filter(card => rest.includes(card))].map(card => row(card))}</SettingMore> : null}
        {models.length ? <SettingMore key={keys ? `asked-${asks}` : "closed"} mark={<Icon as={KeyRound} size={18} />} title="An API key" line={working.length ? `${new Intl.ListFormat("en-GB").format(working.length > 3 ? [...working.slice(0, 2), `${working.length - 2} more`] : working)} connected.` : builtIn ? "Use an API provider you pay for." : "Pay for what you use, or use a model that runs on this PC."} open={Boolean(keys)}>{[...at(models, "ready"), ...cards.filter(card => isLocal(card) && card !== builtIn), ...at(models, "fix"), ...add.models].map(card => row(card))}</SettingMore> : null}
      </div>
    );
  }
  const { visible, others } = groupSignins(add.agents);
  return (
    <div className="nx-cn" {...kept} role="group" aria-label="Connections">
      <Section id="nx-set-sec-agents" title="Agents" action={<Button loading={asking} icon={RefreshCw} disabled={asking} title={data.checkedAt ? `Last asked ${ago(data.checkedAt)}` : undefined} onClick={() => void load(true)}>Check all again</Button>}>
        <SettingError error={error} />
        {at(agents, "fix").map(card => row(card))}
        {mine.map(card => row(card))}
        {visible.map(card => row(card))}
        {builtIn.length ? <SettingMore mark={<ProviderMark id="neyvia" size={18} />} title="Built into Neyvia" value={builtIn.map(card => BUILT_IN[card.id]).join(", ")}>{builtIn.map(card => row(card))}</SettingMore> : null}
        {others.length ? <SettingMore mark={<Icon as={Plus} size={18} />} title={mine.length || visible.length ? "Connect another agent" : "Connect an agent"} value={`${others.length} more`} open={!visible.length && !mine.length && !at(agents, "fix").length}>{others.map(card => row(card))}</SettingMore> : null}
      </Section>
      <Section id="nx-set-sec-keys" title="Models and keys">
        {at(models, "fix").map(card => row(card))}
        {at(models, "ready").map(card => row(card))}
        {cards.filter(isLocal).map(card => row(card))}
        {add.models.length ? <SettingMore key={keys ? `asked-${asks}` : "closed"} mark={<Icon as={Plus} size={18} />} title="Add a key" value={`${add.models.length} providers`} open={Boolean(keys)}>{add.models.map(card => row(card))}</SettingMore> : null}
      </Section>
      {apps.length || services.length || after ? (
        <Section title="Apps your agents can use">
          {services.map(card => row(card))}
          {askApps.length ? <SettingMore mark={<Icon as={LogIn} size={18} />} title="Waiting for a sign-in" value={`${askApps.length} app${askApps.length === 1 ? "" : "s"}`}>{askApps.map(card => row(card))}</SettingMore> : null}
          {readyApps.length ? (
            <SettingMore mark={<ProviderMark id="codex" size={18} />} title="Ready in Codex" value={`${readyApps.length} app${readyApps.length === 1 ? "" : "s"}`}>
              <ul className="nx-set-lines nx-cn-apps">{readyApps.map(card => <li key={card.id}><span>{card.label}{card.about ? <small>{card.about}</small> : null}</span></li>)}</ul>
            </SettingMore>
          ) : null}
          {after}
        </Section>
      ) : null}
    </div>
  );
}

export default NxConnections;
