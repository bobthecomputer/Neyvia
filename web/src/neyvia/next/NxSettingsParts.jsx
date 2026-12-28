import { useEffect, useMemo, useState } from "react";
import { Check, RefreshCw, ShieldCheck, X } from "lucide-react";

import { Button, Icon, IconButton, Segmented } from "./nxPrimitives.jsx";
import { Pick, Setting, SettingError, SettingMore, Switch } from "./NxSettingsKit.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useOs } from "./nxOsStore.js";
import { waitingSettings } from "./nxReports.js";
import { placeSession } from "./nxSidebarModel.js";
import { browserCall } from "./nxBrowserApi.js";
import { INITIATIVE, checkLocalOnly, explainSettingsError, refreshSettings, saveSettings } from "./nxSettingsApi.js";

// Settings that talk to the canonical record (T11) or the browser's site policy: what agents do unasked, keeping
// everything on this PC, and the websites they may open.

const isAbsolute = path => /^([a-z]:[\\/]|\\\\|\/)/i.test(String(path || ""));
const leaf = path => String(path).split(/[\\/]/).filter(Boolean).pop() || path;
const samePath = (a, b) => String(a).replace(/[\\/]+$/, "").toLowerCase() === String(b).replace(/[\\/]+$/, "").toLowerCase();

function useSave() {
  const [state, setState] = useState({ busy: "", error: null });
  const run = async (key, patch) => {
    setState({ busy: key, error: null });
    try { const data = await saveSettings(patch); setState({ busy: "", error: null }); return data; }
    catch (failure) { setState({ busy: "", error: explainSettingsError(failure) }); return null; }
  };
  return [state, run, () => setState({ busy: "", error: null })];
}

/** Project folders this PC knows (chats with a project folder, and projects made here), most chats first. */
function useProjects(rows) {
  const made = useOs(state => state.projects);
  return useMemo(() => {
    const counts = new Map();
    for (const row of rows) {
      const place = placeSession(row);
      if (place.group === "project" && isAbsolute(place.path)) counts.set(place.path, (counts.get(place.path) || 0) + 1);
    }
    for (const path of Object.keys(made || {})) if (isAbsolute(path) && !counts.has(path)) counts.set(path, 0);
    return [...counts.entries()].sort((a, b) => b[1] - a[1] || leaf(a[0]).localeCompare(leaf(b[0]))).map(([path, chats]) => ({ path, chats }));
  }, [rows, made]);
}

const LEVELS = INITIATIVE.map(({ value, label }) => ({ value, label }));

/** What agents do without being asked: one level everywhere, and another for the projects that need it. */
export function InitiativeSetting({ rows }) {
  const settings = useOs(state => state.prefs?.settings);
  const [{ busy, error }, save] = useSave();
  const projects = useProjects(rows);
  const level = settings?.initiative || "suggest";
  const overrides = settings?.projectInitiative || {};
  const overridden = Object.entries(overrides);
  const free = projects.filter(project => !overridden.some(([path]) => samePath(path, project.path)));
  const setOverride = (path, value) => {
    const next = { ...overrides };
    if (value == null) delete next[path]; else next[path] = value;
    return save(`p:${path}`, { projectInitiative: next });
  };
  const current = INITIATIVE.find(option => option.value === level) || INITIATIVE[0];
  return (
    <div id="nx-set-sec-initiative" aria-busy={Boolean(busy)}>
      <Setting title="Work they do without being asked" line={current.hint}>
        <Segmented label="Initiative" value={level} onChange={value => void save("level", { initiative: value })} options={LEVELS} />
      </Setting>
      <SettingMore id="nx-set-project-initiative" title="A different level for one project" value={overridden.length ? `${overridden.length} project${overridden.length === 1 ? "" : "s"}` : "None"}>
        <div className="nx-set-sub">
          {overridden.map(([path, value]) => (
            <div key={path} className="nx-set-line">
              <span title={path}>{leaf(path)}</span>
              <Pick label={`Initiative in ${leaf(path)}`} value={value} onChange={next => void setOverride(path, next)} options={LEVELS} />
              <IconButton icon={X} label={`Use the same level as everywhere in ${leaf(path)}`} disabled={busy === `p:${path}`} onClick={() => void setOverride(path, null)} />
            </div>
          ))}
          {free.length ? <Pick label="Add a project" value="" disabled={Boolean(busy)} onChange={path => void setOverride(path, level === "suggest" ? "act-and-tell" : "suggest")}
            options={[{ value: "", label: "Add a project…" }, ...free.map(project => ({ value: project.path, label: leaf(project.path) }))]} /> : overridden.length ? null : <p>No project folders yet.</p>}
        </div>
      </SettingMore>
      <SettingError error={error?.message} />
    </div>
  );
}

// What each refused attempt in the local-only check is, in plain words.
const CHECK_LABELS = {
  tcp: "Internet connection", connect_ex: "Internet connection (second way)", ipv6: "IPv6 connection", udp: "UDP message",
  dns: "Name lookup (DNS)", http: "Web page (HTTP)", https: "Secure web page (HTTPS)", child: "Starting a program",
  conpty_child: "Starting a terminal program", async_tcp: "Background connection",
};
const PROGRAM_LABELS = {
  "codex.exe": "Codex app server", "node.exe": "Node program", "cmd.exe": "Command window", "python.exe": "Python program (dictation or a tool)",
  "git.exe": "Git", "claude.exe": "Claude Code", "opencode.exe": "OpenCode", "powershell.exe": "PowerShell", "pwsh.exe": "PowerShell",
  subprocess: "A program Neyvia started", "unverified child": "A program Neyvia can't inspect",
};
const programLabel = kind => PROGRAM_LABELS[String(kind || "").toLowerCase()] || kind || "A program";

function programs(children) {
  const counts = new Map();
  for (const child of children || []) counts.set(programLabel(child.kind), (counts.get(programLabel(child.kind)) || 0) + 1);
  return [...counts.entries()].map(([label, count]) => (count > 1 ? `${label} ×${count}` : label));
}

/** Whether a chat with one company's model may be read by another company's: recaps, second checks, waiting questions. */
export function OtherCompanySetting() {
  const settings = useOs(state => state.prefs?.settings);
  const [{ busy, error }, save] = useSave();
  if (!settings || !("otherCompanyModels" in settings)) return null; // an older service has no such choice
  const on = Boolean(settings.otherCompanyModels);
  return <div id="nx-set-other-company" aria-busy={Boolean(busy)}>
    <Setting title="Let another company's model read a chat" below={error ? <SettingError error={error.message} /> : null}
      line={`${on ? "On. Recaps, second checks and answers to waiting questions may use another company's model, such as Anthropic's." : "Off. A chat stays with the company whose model you chose; some recaps and second checks are then missing."} A chat with a model on this PC is never sent.`}>
      <Switch label="Let another company's model read a chat" checked={on} disabled={Boolean(busy)} onChange={next => void save("other", { otherCompanyModels: next })} />
    </Setting>
  </div>;
}

/** Whether Neyvia may allow a low-risk step once while nobody is at the PC. */
export function AwayApprovalsSetting() {
  const [state, setState] = useState({ on: null, busy: false, error: "" });
  const ask = async patch => {
    setState(current => ({ ...current, busy: true, error: "" }));
    try { const next = await waitingSettings(patch); setState({ on: typeof next?.answerApprovals === "boolean" ? next.answerApprovals : null, busy: false, error: "" }); }
    catch (failure) { setState(current => ({ ...current, busy: false, error: failure.message })); }
  };
  useEffect(() => { void ask(); }, []);
  if (state.on === null) return null; // not read, or an older service without the choice
  return <Setting id="nx-set-away-approvals" title="Answer permission questions while you're away" below={state.error ? <SettingError error={state.error} /> : null}
    line={state.on ? "On. When you are away, Neyvia may allow a low-risk step once. It never makes a rule of it." : "Off. A permission question waits until you answer it."}>
    <Switch label="Answer permission questions while you're away" checked={state.on} disabled={state.busy} onChange={next => void ask({ answerApprovals: next })} />
  </Setting>;
}

/** Keep everything on this PC. Turning it on can wait for programs that are still running; while it is on it can be tested. */
export function LocalOnlySetting() {
  const prefs = useOs(state => state.prefs);
  const [{ busy, error }, save, clear] = useSave();
  const [check, setCheck] = useState({ status: "idle", result: null, error: "" });
  const network = prefs?.network || {};
  const on = Boolean(network.localOnly ?? prefs?.settings?.localOnly);
  const waiting = error?.kind === "children";
  const running = network.activeChildren || 0;
  const toggle = async next => { setCheck({ status: "idle", result: null, error: "" }); await save("local", { localOnly: next }); };
  const runCheck = async () => {
    setCheck({ status: "running", result: null, error: "" });
    try {
      setCheck({ status: "done", result: await checkLocalOnly(), error: "" });
      void refreshSettings().catch(() => {});
    } catch (failure) { setCheck({ status: "error", result: null, error: explainSettingsError(failure).message }); }
  };
  const checks = check.result?.checks || [];
  const blocked = checks.filter(row => row.blocked).length;
  const line = on ? `On. No internet, no cloud agents${network.blockedAttempts ? `; ${network.blockedAttempts} attempt${network.blockedAttempts === 1 ? "" : "s"} stopped` : ""}.` : "No internet and no cloud agents while it is on.";
  return (
    <div id="nx-set-sec-privacy" aria-busy={busy === "local"}>
      <Setting title="Keep everything on this PC" line={line} below={waiting ? (
        <div className="nx-set-wait" role="status">
          <p>{running ? <ErrorNotice error={error.message} /> : "They've stopped. You can turn this on now."}</p>
          {running ? <p>Still running: {programs(network.children).join(", ")}. Close the chats using them; this list updates by itself.</p> : null}
          <div className="nx-set-buttons"><Button variant="outline" icon={RefreshCw} onClick={() => void toggle(true)}>Try again</Button><Button onClick={clear}>Not now</Button></div>
        </div>
      ) : error ? <SettingError error={error.message} /> : null}>
        <Switch label="Local-only" checked={on} disabled={!prefs || busy === "local"} onChange={next => void toggle(next)} />
      </Setting>
      {on ? (
        <Setting className="nx-set-check" title="Check that nothing gets out" line="Really tries to reach the internet and start programs." below={check.status === "error" ? <SettingError error={check.error} /> : check.status === "done" ? (
          <div className="nx-set-result" role="status">
            <strong className={blocked === checks.length ? "is-ok" : "is-bad"}>{blocked === checks.length ? `All ${checks.length} attempts were stopped` : `${checks.length - blocked} of ${checks.length} attempts got through`}</strong>
            <ul>{checks.map(row => <li key={row.name} className={row.blocked ? "is-ok" : "is-bad"}><Icon as={row.blocked ? Check : X} size={14} /><span>{CHECK_LABELS[row.name] || row.name}</span><small>{row.blocked ? "Stopped" : "Got through"}</small></li>)}</ul>
          </div>
        ) : null}>
          <Button variant="outline" icon={ShieldCheck} loading={check.status === "running"} onClick={() => void runCheck()}>{check.status === "done" ? "Check again" : "Check now"}</Button>
        </Setting>
      ) : null}
    </div>
  );
}

// Which websites agents may open and use on their own (plans/31 §2). The PC service keeps the choice; signing in,
// paying, sending, posting and deleting wait for the person in every mode, and their own tabs stay theirs.
const BROWSING_MODES = [
  { value: "ask", label: "Only ones I hand over", hint: "You give each tab to them yourself." },
  { value: "intent", label: "Ones my request needs", hint: "Sites you name, common reference sites and ones that fit your request. They ask about the rest." },
  { value: "full", label: "Any public website", hint: "Addresses on your own network still ask first." },
];

export function BrowsingSetting() {
  const [policy, setPolicy] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [site, setSite] = useState("");
  useEffect(() => {
    let live = true;
    browserCall("site.policy").then(value => { if (live) setPolicy(value); })
      .catch(failure => { if (live) setError(failure.message || "Browsing settings aren't available right now."); });
    return () => { live = false; };
  }, []);
  const change = async patch => {
    setBusy(true); setError("");
    try { setPolicy(await browserCall("site.policy", patch)); return true; }
    catch (failure) { setError(failure.message || "That didn't save. Try again."); return false; }
    finally { setBusy(false); }
  };
  const mode = BROWSING_MODES.find(entry => entry.value === (policy?.mode || "intent"));
  const always = policy?.always || [];
  const remembered = (policy?.chatAllowances || 0) + (policy?.chatRefusals || 0);
  return (
    <div id="nx-set-sec-browsing" aria-busy={busy}>
      <Setting title="Websites agents may open" line={mode.hint}>
        <Pick label="Agent browsing" value={mode.value} disabled={busy || !policy} onChange={next => void change({ mode: next })} options={BROWSING_MODES} />
      </Setting>
      <SettingMore title="Websites you always allow" value={always.length ? String(always.length) : "None"} eager>
        <div className="nx-set-sub">
          {always.map(row => (
            <div key={row.host} className="nx-set-line"><span title={row.host}>{row.host}</span>
              <IconButton icon={X} label={`Stop always allowing ${row.host}`} disabled={busy} onClick={() => void change({ forget: row.host })} /></div>
          ))}
          <form className="nx-set-add" onSubmit={async event => { event.preventDefault(); if (site.trim() && await change({ allow: site.trim() })) setSite(""); }}>
            <input className="nx-input" type="text" aria-label="Website to always allow" placeholder="example.com" value={site} disabled={busy || !policy} onChange={event => setSite(event.target.value)} />
            <Button variant="outline" type="submit" disabled={busy || !policy || !site.trim()}>Allow this website</Button>
          </form>
          {remembered ? <p>{remembered} answer{remembered === 1 ? "" : "s"} for single chats {remembered === 1 ? "is" : "are"} remembered too.</p> : null}
          <p>Signing in, paying, sending, posting and deleting always wait for you.</p>
        </div>
      </SettingMore>
      <SettingError error={error} />
    </div>
  );
}
