import { useCallback, useEffect, useState } from "react";
import { Check, CircleUserRound, Copy, Eye, EyeOff, History, KeyRound, Laptop, LogOut, Monitor, RefreshCw, Smartphone, Tablet, Trash2, Type } from "lucide-react";

import "./nxAccounts.css";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { PanelError } from "./NxErrorNotice.jsx";
import { Menu, Row, Section } from "./NxPage.jsx";
import { Setting, SettingError, SettingMore } from "./NxSettingsKit.jsx";
import { Confirm } from "./details/nxDetails.jsx";
import { Button, Icon, IconButton } from "./nxPrimitives.jsx";
import { callNx, signOutHere } from "./nxApi.js";
import { canSignOutHere } from "./nxOwner.js";
import { os } from "./nxOsStore.js";
import {
  PASSWORD_MIN, STRENGTH_LABELS, generatePassword, groupSignIns, lastSeen, newAccountProblem, passwordStrength,
} from "./nxAccountsModel.js";

// Settings > Account: your name and password, where you are signed in, and (for the owner) who else may sign in here.

const say = (level, message) => os.notify({ level, message });
const signIns = count => `${count} sign-in${count === 1 ? "" : "s"}`;

function useAccounts() {
  const [state, setState] = useState({ status: "loading", data: null, error: "" });
  const refresh = useCallback(async () => {
    try {
      setState({ status: "ready", data: await callNx("accounts_list_command"), error: "" });
    } catch (failure) {
      setState(current => ({ ...current, status: current.data ? "ready" : "error", error: failure.message }));
    }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  /** Runs one change; resolves with the new data, and keeps the screen current. */
  const change = useCallback(async (op, payload = {}) => {
    const data = await callNx("accounts_update_command", { op, ...payload });
    setState({ status: "ready", data, error: "" });
    return data;
  }, []);
  return { ...state, refresh, change };
}

/** Run a change with a busy flag and an inline error. */
function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async (work, done) => {
    setBusy(true);
    setError("");
    try {
      const result = await work();
      done?.(result);
      return true;
    } catch (failure) {
      setError(failure?.message || "That didn't work.");
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, setError, run };
}

function PasswordInput({ value, onChange, autoComplete = "new-password", label, autoFocus = false }) {
  const [reveal, setReveal] = useState(false);
  return (
    <label className="nx-set-field">
      <span>{label}</span>
      <span className="nx-ac-password">
        <input className="nx-input" type={reveal ? "text" : "password"} value={value} autoComplete={autoComplete} autoFocus={autoFocus}
          spellCheck={false} onChange={event => onChange(event.target.value)} />
        <IconButton icon={reveal ? EyeOff : Eye} label={reveal ? "Hide password" : "Show password"} onClick={() => setReveal(!reveal)} />
      </span>
    </label>
  );
}

function Strength({ password }) {
  if (!password) return null;
  const level = passwordStrength(password);
  return <span className={`nx-ac-strength is-${level}`}><i><i style={{ transform: `scaleX(${(level + 1) / 4})` }} /></i>{STRENGTH_LABELS[level]}</span>;
}

function CopyText({ text }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); setCopied(true); setTimeout(() => setCopied(false), 1500); } catch { /* it stays visible */ }
  };
  return <Button variant="outline" onClick={() => void copy()} title="Copy"><code>{text}</code><Icon as={copied ? Check : Copy} size={14} /></Button>;
}

/** What a form still needs, under its fields: not a failure, so it has no title, details or copy button. */
const FormProblem = ({ text }) => text ? <p className="nx-notice is-error" role="alert">{text}</p> : null;

function NameForm({ you, change }) {
  const [name, setName] = useState(you.displayName);
  const action = useAction();
  return (
    <form className="nx-set-add" onSubmit={event => { event.preventDefault(); void action.run(() => change("profile", { displayName: name }), () => say("success", "Saved.")); }}>
      <input className="nx-input" value={name} maxLength={60} onChange={event => setName(event.target.value)} aria-label="Your name" />
      <Button variant="outline" type="submit" disabled={action.busy || !name.trim() || name === you.displayName}>Save name</Button>
      <SettingError error={action.error} />
    </form>
  );
}

// ``first``: on this PC the owner sets a new password without the current one, which Neyvia made and nobody has seen.
function PasswordForm({ change, first = false }) {
  const [form, setForm] = useState({ current: "", next: "", confirm: "" });
  const action = useAction();
  const mismatch = form.confirm && form.next !== form.confirm;
  const ready = (first || form.current) && form.next.length >= PASSWORD_MIN && form.next === form.confirm;
  const save = event => {
    event.preventDefault();
    if (!ready) return;
    void action.run(() => change("password", { currentPassword: form.current, newPassword: form.next }), () => {
      setForm({ current: "", next: "", confirm: "" });
      say("success", "Password changed. Your other devices were signed out.");
    });
  };
  return (
    <form className="nx-ac-form" onSubmit={save}>
      {first ? null : <PasswordInput label="Current password" value={form.current} autoComplete="current-password" onChange={current => setForm({ ...form, current })} />}
      <PasswordInput label="New password" value={form.next} onChange={next => setForm({ ...form, next })} />
      <Strength password={form.next} />
      <PasswordInput label="New password again" value={form.confirm} onChange={confirm => setForm({ ...form, confirm })} />
      {mismatch ? <FormProblem text="The two new passwords don't match." /> : <SettingError error={action.error} />}
      <div className="nx-set-buttons"><Button variant="outline" type="submit" disabled={action.busy || !ready}>{first ? "Set password" : "Change password"}</Button></div>
      <p>{first ? "Choose one to sign in from your phone or another computer. " : ""}This device stays signed in. Every other one signs in again.</p>
    </form>
  );
}

function You({ you, managed, change }) {
  const local = managed === "local";
  const signOut = useAction();
  return (
    <Section id="nx-set-sec-you">
      <Row className="nx-set-item" mark={<Icon as={CircleUserRound} size={18} />} title={you.displayName === "Account" ? "You" : you.displayName}
        line={`${you.role === "owner" ? "Owner of this PC" : "Can read your chats"}, signs in as ${you.username}`}
        actions={canSignOutHere() ? <Button variant="outline" icon={LogOut} disabled={signOut.busy} onClick={() => void signOut.run(signOutHere)}>Sign out here</Button> : null} />
      {signOut.error ? <p className="nx-notice is-error" role="alert">{signOut.error}</p> : null}
      {local ? <>
        <SettingMore mark={<Icon as={Type} size={18} />} title="Name" value={you.displayName}><NameForm key={you.displayName} you={you} change={change} /></SettingMore>
        <SettingMore mark={<Icon as={KeyRound} size={18} />} title="Password"><PasswordForm change={change} first={Boolean(you.canSetPassword)} /></SettingMore>
      </> : <Setting title="Name and password" line="Set where Neyvia was installed, so they are changed there." />}
    </Section>
  );
}

const PAGE = 20;
const DEVICE_ICONS = { iPhone: Smartphone, "Android phone": Smartphone, iPad: Tablet, Mac: Laptop };
const DeviceMark = ({ system }) => <Icon as={DEVICE_ICONS[system] || Monitor} size={18} />;

/** One device, however many times its browser signed in. Opens to the sign-ins behind it. */
function Device({ device, busy, onSignOut }) {
  const [shown, setShown] = useState(PAGE);
  const others = device.rows.filter(row => !row.current);
  const line = [device.browsers.join(", "), device.address].filter(Boolean).join(", ");
  // How often this browser signed in says nothing a person acts on: the row says when it was last used.
  const value = device.here ? "you are on it" : lastSeen(device.lastSeenAt);
  if (!others.length) return <Setting mark={<DeviceMark system={device.system} />} title={device.name} line={line}><span className="nx-page-row-meta">{value}</span></Setting>;
  // One sign-in on another device: its Sign out sits on the row, one press, as there is nothing behind it to open.
  if (device.rows.length === 1) return <Setting mark={<DeviceMark system={device.system} />} title={device.name} line={line}><span className="nx-page-row-meta">{value}</span><Button variant="outline" disabled={busy} onClick={() => onSignOut(others)}>Sign out</Button></Setting>;
  return (
    <SettingMore mark={<DeviceMark system={device.system} />} title={device.name} line={line} value={value}>
      {others.length > 1 ? <div className="nx-set-buttons"><Button variant="outline" disabled={busy} onClick={() => onSignOut(others)}>{`Sign out ${device.rows.some(row => row.current) ? "the others" : "all"}`}</Button></div> : null}
      <ul className="nx-set-lines">
        {device.rows.slice(0, shown).map(row => (
          <li key={row.id}><span>{row.device === "Unknown device" ? "No name given" : row.device}<small>{row.current ? "the one you are using" : lastSeen(row.lastSeenAt)}</small></span>
            {row.current ? null : <Button disabled={busy} onClick={() => onSignOut([row])}>Sign out</Button>}</li>
        ))}
      </ul>
      {shown < device.rows.length ? <div className="nx-set-buttons"><Button onClick={() => setShown(count => count + 100)}>Show more ({device.rows.length - shown} left)</Button></div> : null}
    </SettingMore>
  );
}

/** What Tailscale calls each address. Read after the list is up; a name only replaces "Windows PC". */
function useDeviceNames(wanted) {
  const [names, setNames] = useState({});
  useEffect(() => {
    if (!wanted) return undefined;
    let live = true;
    callNx("get_connected_devices_command").then(data => {
      const found = {};
      for (const device of [data?.host, ...(data?.devices || [])]) for (const address of device?.addresses || []) found[address] = device.name;
      if (live) setNames(found);
    }).catch(() => {});
    return () => { live = false; };
  }, [wanted]);
  return names;
}

const MONTH = 30 * 24 * 3600 * 1000;

function Devices({ sessions, change }) {
  const action = useAction();
  const [asking, setAsking] = useState(false);
  const devices = groupSignIns(sessions, useDeviceNames(sessions.some(row => row.address && !/^(127\.|::1$)/.test(row.address))));
  // Old devices fold into one row when there are several; a single one is just a row, with its Sign out on it.
  const stale = devices.filter(device => !device.here && Date.now() - Date.parse(device.lastSeenAt || 0) > MONTH);
  const old = stale.length > 1 ? stale : [];
  const recent = devices.filter(device => !old.includes(device));
  const others = sessions.filter(row => !row.current).length;
  const signOut = rows => action.run(async () => { for (const row of rows) await change("signOut", { sessionId: row.id }); }, () => rows.length > 1 && say("success", `Signed out ${rows.length} times.`));
  return (
    <Section id="nx-set-sec-devices" title="Where you're signed in" action={others && !asking ? <Button variant="outline" onClick={() => setAsking(true)}>Sign out everywhere else</Button> : null}>
      {asking ? (
        <Confirm question={`End ${signIns(others)}?`} yes="Sign out the rest" keep="Keep them" busy={action.busy} onKeep={() => setAsking(false)}
          onYes={() => void action.run(() => change("signOutOthers"), result => { setAsking(false); say("success", `Signed out everywhere else (${signIns(result.ended)}).`); })}>This one stays. Your phone and other PCs ask for the password next time.</Confirm>
      ) : null}
      {recent.map(device => <Device key={device.key} device={device} busy={action.busy} onSignOut={rows => void signOut(rows)} />)}
      {old.length ? (
        <SettingMore mark={<Icon as={History} size={18} />} title={`${old.length} not used for a month`} value={lastSeen(old[0].lastSeenAt)}>
          <div className="nx-set-buttons"><Button variant="outline" disabled={action.busy} onClick={() => void signOut(old.flatMap(device => device.rows))}>{old.length > 1 ? "Sign these out" : "Sign it out"}</Button></div>
          <ul className="nx-set-lines">{old.map(device => <li key={device.key}><span>{device.name}<small>{[device.browsers.join(", "), device.address].filter(Boolean).join(", ")}</small></span><small>{lastSeen(device.lastSeenAt)}</small></li>)}</ul>
        </SettingMore>
      ) : null}
      {devices.length ? null : <Setting title="Signed in on this device" />}
      <SettingError error={action.error} />
    </Section>
  );
}

function AddPerson({ taken, change, onDone }) {
  const [form, setForm] = useState({ displayName: "", username: "", password: generatePassword() });
  const [touchedName, setTouchedName] = useState(false);
  const [tried, setTried] = useState(false); // what is missing is said after the first press, then follows the typing
  const action = useAction();
  const problem = newAccountProblem(form, taken);
  const setDisplay = displayName => setForm(current => ({
    ...current,
    displayName,
    username: touchedName ? current.username : displayName.trim().toLowerCase().replace(/\s+/g, ".").replace(/[^a-z0-9._-]/g, "").slice(0, 32),
  }));
  const submit = event => {
    event.preventDefault();
    setTried(true); action.setError("");
    if (problem) return;
    void action.run(() => change("create", form), () => onDone(form));
  };
  return (
    <form className="nx-ac-form" onSubmit={submit}>
      <label className="nx-set-field"><span>Name</span>
        <input className="nx-input" value={form.displayName} maxLength={60} autoFocus placeholder="Maya Rivera" onChange={event => setDisplay(event.target.value)} /></label>
      <label className="nx-set-field"><span>Signs in as</span>
        <input className="nx-input" value={form.username} maxLength={32} autoCapitalize="none" spellCheck={false} placeholder="maya" onChange={event => { setTouchedName(true); setForm({ ...form, username: event.target.value }); }} /></label>
      <PasswordInput label="Password" value={form.password} onChange={password => setForm({ ...form, password })} />
      <div className="nx-set-buttons"><Strength password={form.password} /><Button icon={RefreshCw} onClick={() => setForm({ ...form, password: generatePassword() })}>Another password</Button></div>
      <p>They can read all your chats, from any device. Only you can run agents or change files on this PC.</p>
      {tried && problem ? <FormProblem text={problem} /> : <SettingError error={action.error} />}
      <div className="nx-set-buttons"><Button variant="primary" type="submit" disabled={action.busy}>Add {form.displayName.trim() || "this person"}</Button><Button onClick={() => onDone(null)}>Cancel</Button></div>
    </form>
  );
}

function Person({ person, change, onPassword, onGone }) {
  const [mode, setMode] = useState("");
  const [password, setPassword] = useState("");
  const action = useAction();
  const name = person.displayName || person.username;
  const below = mode === "reset" ? <>
    <p>Give {name} this password. They are signed out everywhere and sign in again with it.</p>
    <div className="nx-set-buttons"><CopyText text={password} /><Button icon={RefreshCw} onClick={() => setPassword(generatePassword())}>Another password</Button></div>
    <div className="nx-set-buttons">
      <Button variant="primary" disabled={action.busy} onClick={() => void action.run(() => change("reset", { username: person.username, newPassword: password }), () => { setMode(""); onPassword(person, password); say("success", `${name}'s password was changed.`); })}>Set this password</Button>
      <Button onClick={() => setMode("")}>Cancel</Button>
    </div>
  </> : mode === "remove" ? (
    <Confirm question={`Remove ${name}?`} yes={`Remove ${name}`} keep="Keep them" busy={action.busy} onKeep={() => setMode("")}
      onYes={() => void action.run(() => change("remove", { username: person.username }), () => { onGone(person); say("info", `${name} was removed.`); })}>They are signed out everywhere and can't sign in again. Their chats stay on this PC.</Confirm>
  ) : null;
  return (
    <Row className="nx-set-item" mark={<Icon as={CircleUserRound} size={18} />} title={name}
      line={[person.role === "owner" ? "Owner" : "Reads chats and projects", person.devices ? signIns(person.devices) : "not signed in anywhere"].join(", ")}
      meta={person.devices ? lastSeen(person.lastSeenAt) : null}
      actions={<Menu label={`More for ${name}`} items={[
        { id: "reset", icon: KeyRound, label: "Give a new password…", onSelect: () => { setPassword(generatePassword()); setMode("reset"); } },
        person.devices ? { id: "out", icon: LogOut, label: "Sign out everywhere", disabled: action.busy, onSelect: () => void action.run(() => change("signOutAll", { username: person.username }), () => say("success", `${name} was signed out everywhere.`)) } : null,
        { id: "remove", icon: Trash2, label: `Remove ${name}…`, danger: true, onSelect: () => setMode("remove") },
      ]} />}>
      {below || action.error ? <div className="nx-set-below">{below}<SettingError error={action.error} /></div> : null}
    </Row>
  );
}

function People({ people, managed, change }) {
  const [adding, setAdding] = useState(false);
  const [added, setAdded] = useState(null);
  const others = people.filter(person => !person.isYou); // you are at the top of this page
  return (
    <Section id="nx-set-sec-people" title="Other people on this PC" action={managed === "local" && !adding ? <Button onClick={() => { setAdding(true); setAdded(null); }}>Add someone</Button> : null}>
      {others.length || added || adding ? null : <Setting title="Nobody else yet" line="They get a name and a password of their own, and read your chats." />}
      {others.map(person => <Person key={person.username} person={person} change={change}
        onPassword={(who, password) => setAdded(current => (current?.username === who.username ? { ...current, password } : current))} onGone={who => setAdded(current => (current?.username === who.username ? null : current))} />)}
      {added ? (
        <Setting title={`${added.displayName || added.username} can sign in now`} line={`As ${added.username}, with this password. It is not shown again.`}><CopyText text={added.password} /><Button onClick={() => setAdded(null)}>Hide it</Button></Setting>
      ) : null}
      {adding ? <AddPerson taken={people.map(person => person.username)} change={change} onDone={result => { setAdding(false); setAdded(result); }} /> : null}
    </Section>
  );
}

export function AccountGroup() {
  const { status, data, error, refresh, change } = useAccounts();
  if (status === "loading") return <PaneLoading what="your account" shape="rows" compact onRetry={() => void refresh()} />;
  if (status === "error" || !data) return <PanelError error={error || "Accounts can't be read right now."} onRetry={() => void refresh()} />;
  return (
    <>
      <You key={data.you.username} you={data.you} managed={data.managed} change={change} />
      <Devices sessions={data.you.sessions || []} change={change} />
      {data.isOwner ? <People people={data.people || []} managed={data.managed} change={change} />
        : <Section id="nx-set-sec-people" title="Other people on this PC"><Setting title="The owner of this PC adds people and changes passwords" /></Section>}
    </>
  );
}
