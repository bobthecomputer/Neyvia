import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useEffect, useState } from "react";
import { KeyRound, LockKeyhole, Plus, RotateCw } from "lucide-react";
import { Button, CloseButton, Icon, Sheet } from "./nxPrimitives.jsx";
import { act, browserCall, observeTab } from "./nxBrowserApi.js";
import { BrowserPasswordImport } from "./NxBrowserPasswordImport.jsx";
import { useCover } from "./NxBrowserParts.jsx";
import { hasSignInForm, matchingSignIns } from "./nxBrowserModel.js";
import { noticeWords } from "./nxErrorModel.js";
import { pcSystem } from "./nxMachine.js";

// Saved sign-ins lean on Windows' own account protection (browser_vault.py). Elsewhere the service refuses with this code.
const notHere = failure => failure?.code === "vault_unavailable" && pcSystem() !== "windows";

/** A script an agent ran and a saved password never share a page (reload_first): the way on, beside the words that say so. */
const ReloadFirst = ({ tab, onDone }) => <Button size="sm" variant="outline" icon={RotateCw} onClick={() => { onDone(); void act("tab.reload", { tabId: tab.id }).catch(() => {}); }}>Reload the page</Button>;

/** Offer an exact-site saved handle on a login form; never fill or submit on detection. */
export function BrowserSignInOffer({ tab, onManage }) {
  const [entries, setEntries] = useState([]);
  const [dismissed, setDismissed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false); // the page has to be loaded afresh before a password goes in
  useEffect(() => {
    // A successful fill dismisses polling, but the confirmation stays until
    // closed or the parent mounts a new offer for a different tab or URL.
    if (dismissed) return undefined;
    let live = true, timer;
    setEntries([]); setError(""); setNotice("");
    if (!tab?.live || tab.loading || tab.private) return undefined;
    const check = async () => {
      try {
        const vault = await browserCall("vault.list", { profileId: tab.profileId }, { priority: "low" });
        const matches = matchingSignIns(vault, tab);
        if (!live) return;
        if (matches.length) {
          const observation = await observeTab(tab);
          if (live) setEntries(hasSignInForm(observation, tab) ? matches : []);
        } else { setEntries([]); return; }
      } catch (failure) { if (live) setEntries([]); if (notHere(failure)) return; }   // asking again changes nothing
      if (live) timer = setTimeout(check, 4000);
    };
    void check();
    return () => { live = false; clearTimeout(timer); };
  }, [tab?.id, tab?.url, tab?.profileId, tab?.live, tab?.loading, tab?.private, dismissed]);
  const fill = async entry => {
    setBusy(true); setError("");
    try {
      const observation = await observeTab(tab);
      const result = await act("vault.fill", { tabId: tab.id, entryId: entry.id, revision: observation.revision }, { wait: true });
      const effect = result.result || result;
      if (!(effect.filled || effect.verification?.verified)) throw new Error("This sign-in form could not be filled. Open saved sign-ins to check it.");
      setNotice("Sign-in filled. Check the page before signing in."); setEntries([]); setDismissed(true);
    } catch (failure) { setStale(failure.code === "reload_first"); setError(failure.message || "This sign-in could not be filled."); }
    finally { setBusy(false); }
  };
  if (!entries.length && !notice && !error) return null;
  return <div className="nx-br-signin" role="region" aria-label="Saved sign-in">
    <Icon as={KeyRound} size={16} />
    {notice ? <span role="status">{notice}</span> : <><span>Saved sign-in</span>{entries.map(entry => <Button key={entry.id} size="sm" disabled={busy} onClick={() => void fill(entry)}>
      {busy ? "Filling…" : `Fill ${entry.username || entry.label}`}</Button>)}<Button size="sm" onClick={onManage}>Manage</Button></>}
    {error ? <span role="alert">{noticeWords(error)}</span> : null}
    {error && stale ? <ReloadFirst tab={tab} onDone={() => setError("")} /> : null}
    <CloseButton size="sm" label="Dismiss saved sign-in" onClick={() => { setDismissed(true); setEntries([]); setNotice(""); setError(""); }} />
  </div>;
}

/** Profiles keep cookies separate. Agents may use every sign-in saved here, while the vault is unlocked. */
export function BrowserVault({ open, onClose, state, profileId, tab, onSpace }) {
  const [profile, setProfile] = useState(profileId);
  const [vault, setVault] = useState(null);
  const [away, setAway] = useState(false);   // no saved sign-ins on this system; profiles still work
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [label, setLabel] = useState("");
  const [origin, setOrigin] = useState(() => { try { return new URL(tab?.url).origin; } catch { return ""; } });
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [shared, setShared] = useState(false);
  const [editing, setEditing] = useState(null);
  useCover(open);
  // Mounted only while open. Freeze the form's initial site/profile: background
  // navigation must never retarget a password the owner is entering.
  useEffect(() => {
    if (!open) return undefined;
    let live = true;
    setVault(null);
    browserCall("vault.list", { profileId: profile }).then(value => { if (live) setVault(value); })
      .catch(failure => { if (live) { if (notHere(failure)) setAway(true); else setError(failure.message); } });
    return () => { live = false; };
  }, [open, profile]);
  const refresh = async () => { if (!away) setVault(await browserCall("vault.list", { profileId: profile })); };
  const run = async work => {
    setBusy(true); setError(""); setNotice("");
    try { await work(); await refresh(); }
    catch (failure) { setStale(failure.code === "reload_first"); setError(failure.message || "The password vault did not answer."); }
    finally { setBusy(false); }
  };
  const create = event => {
    event.preventDefault();
    void run(async () => {
      const created = await act("profile.create", { name });
      const space = await act("space.create", { name, profileId: created.id });
      setProfile(created.id); onSpace(space.id); setName("");
      setNotice(`Profile created. Its cookies${away ? " and history" : ", history and saved sign-ins"} are separate.`);
    });
  };
  const save = event => {
    event.preventDefault();
    void run(async () => {
      await browserCall("vault.save", { profileId: profile, origin, label, username, password, shared, ...(editing ? { entryId: editing } : {}) });
      setPassword(""); setUsername(""); setLabel(""); setEditing(null); setNotice("Sign-in saved. The password stays out of agent chats.");
    });
  };
  const fill = entry => void run(async () => {
    const observation = await observeTab(tab);
    const result = await act("vault.fill", { tabId: tab.id, entryId: entry.id, revision: observation.revision }, { wait: true });
    const effect = result.result || result;
    if (!(effect.filled || effect.verification?.verified)) throw new Error("The sign-in form could not be filled. Check this page and try again.");
    setNotice("Saved sign-in filled. Check the page before signing in.");
  });
  return <Sheet open={open} onClose={onClose} title="Profiles & passwords">
    <div className="nx-br-vault">
      <header className="nx-br-row"><Icon as={KeyRound} size={20} /><p>{away ? "Saved sign-ins work on Windows only for now. Sign in yourself in the tab and the agent can go on."
          : vault || error ? "Save a sign-in once. Your agents can use it on its saved site, in its profile." : ""}</p>
        <CloseButton label="Close profiles and passwords" onClick={onClose} /></header>
      <label className="nx-br-field"><span>Browser profile</span><select className="nx-input" value={profile} onChange={event => { setShared(false); setProfile(event.target.value); setEditing(null); setPassword(""); setUsername(""); }}>
        {state.profiles.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
      </select></label>
      <form className="nx-br-vault-profile" onSubmit={create}>
        <label className="nx-br-field"><span>New profile</span><input className="nx-input" value={name} onChange={event => setName(event.target.value)} placeholder="Personal or Work" maxLength={80} required /></label>
        <Button icon={Plus} type="submit" disabled={busy || !name.trim()}>Create profile</Button>
      </form>
      {error ? <p className="nx-br-error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
      {error && stale && tab ? <div className="nx-br-row"><ReloadFirst tab={tab} onDone={() => setError("")} /></div> : null}
      {notice ? <p role="status">{notice}</p> : null}
      {vault ? <>
        <BrowserPasswordImport profileId={profile} profiles={state.profiles} onImported={refresh} />
        <div className="nx-br-row"><h3>Saved sign-ins</h3><Button icon={LockKeyhole} disabled={busy} onClick={() => void run(() => browserCall("vault.lock", { locked: vault.enabled }))}>{vault.enabled ? "Lock vault" : "Unlock vault"}</Button></div>
        <p className="nx-br-menu-note">Encrypted for your Windows account on this PC. {vault.enabled ? "Your agents can sign in with any of these: Neyvia fills the password into the matching site and never shows it to the agent." : "The vault is locked. Agents cannot fill passwords."}</p>
        {vault.entries.length ? <ul className="nx-br-vault-list">{vault.entries.map(entry => {
          const matches = tab && !tab.private && tab.profileId === profile && (() => {try {return new URL(tab.url).origin === entry.origin;} catch {return false;}})();
          return <li key={entry.id}><div><strong>{entry.label}</strong><small>{entry.origin}</small>{entry.username ? <small>{entry.username}</small> : null}</div>
            <div className="nx-br-row"><Button disabled={busy || !vault.enabled || !matches} onClick={() => fill(entry)}>Fill current tab</Button>
              <Button disabled={busy} onClick={() => { setEditing(entry.id); setLabel(entry.label); setOrigin(entry.origin); setShared(entry.shared); setUsername(""); setPassword(""); }}>Update sign-in</Button>
              <Button disabled={busy} onClick={() => void run(() => browserCall("vault.update", { entryId: entry.id, active: false }))}>Remove access</Button></div>
          </li>;
        })}</ul> : <p>No sign-ins saved in this profile.</p>}
        <form className="nx-br-vault-save" onSubmit={save} autoComplete="off">
          <h3>{editing ? "Update sign-in" : "Add a sign-in"}</h3>
          {editing ? <p>Enter the username and replacement password for this saved sign-in.</p> : null}
          <label className="nx-br-field"><span>Label</span><input className="nx-input" value={label} onChange={event => setLabel(event.target.value)} placeholder="Nexus Mods" required maxLength={100} /></label>
          <label className="nx-br-field"><span>Sign-in website</span><input className="nx-input" type="url" value={origin} onChange={event => setOrigin(event.target.value)} placeholder="https://users.nexusmods.com" required /></label>
          <label className="nx-br-field"><span>Username or email</span><input className="nx-input" value={username} onChange={event => setUsername(event.target.value)} autoComplete="off" required maxLength={512} /></label>
          <label className="nx-br-field"><span>Password</span><input className="nx-input" type="password" value={password} onChange={event => setPassword(event.target.value)} autoComplete="new-password" required maxLength={8192} /></label>
          <Button variant="primary" type="submit" disabled={busy || !password || !username || !label}>Save sign-in</Button>
          {editing ? <Button onClick={() => { setEditing(null); setPassword(""); setUsername(""); setLabel(""); }}>Cancel update</Button> : null}
        </form>
      </> : !error && !away ? <p role="status">Opening password vault…</p> : null}
    </div>
  </Sheet>;
}
