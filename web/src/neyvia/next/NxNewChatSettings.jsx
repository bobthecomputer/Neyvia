import { lazy, Suspense, useLayoutEffect, useRef, useState } from "react";
import { loadList } from "./nxStore.js";
import { forgetProviderOptions } from "./NxComposer.jsx";
import { DisclosureSummary } from "./NxDisclosure.jsx";
import { Check, GitBranch, Layers } from "lucide-react";
import { ProviderMark } from "./ProviderMark.jsx";
import { Icon, radioGroupKeys } from "./nxPrimitives.jsx";
import { appLabel } from "./NxSidebar.jsx";
import { RunSetting } from "./NxRunChip.jsx";
import { ChatCard } from "./NxChatCard.jsx";
import { NxProjectWall } from "./NxProjectWall.jsx";
import { NxScreenControlPolicy } from "./NxScreenControlPolicy.jsx";
import { NeyviaPackCard } from "./NxHarnessMods.jsx";
import { FolderSettings } from "./NxFolderSettings.jsx";

const NxConnections = lazy(() => import("./NxConnections.jsx").then(module => ({ default: module.NxConnections })));

export function NewChatSettings({ available, app, onApp, onSetUp }) {
  // An agent that can't start yet opens its own setup right here (accept, install, sign in), not a trip to
  // Settings → Connections. Until somebody asks for another agent, only the ones that can answer are listed.
  const [setup, setSetup] = useState("");
  const waiting = available.filter(entry => entry.available === false);
  const [more, setMore] = useState(false);
  const setupEntry = waiting.find(entry => entry.app === setup);
  const setupId = setupEntry?.app;
  const setupPanel = useRef(null);
  const picker = useRef(null);
  const lastSetup = useRef("");
  useLayoutEffect(() => {
    if (setupId) {
      lastSetup.current = setupId;
      setupPanel.current?.focus({ preventScroll: true });
      setupPanel.current?.scrollIntoView({ block: "nearest" });
    } else if (lastSetup.current) {
      const row = Array.from(picker.current?.querySelectorAll("[data-provider]") || [])
        .find(node => node.dataset.provider === lastSetup.current);
      row?.focus();
      lastSetup.current = "";
      setSetup("");
    }
  }, [setupId]);
  const pick = entry => {
    if (entry.available === false) { setSetup(entry.app); return; }
    setSetup("");
    onApp(entry.app);
  };
  const row = entry => {
    const off = entry.available === false, on = app === entry.app, name = entry.label || appLabel(entry.app);
    return <button key={entry.app} data-provider={entry.app} type="button" role="radio" aria-checked={on} tabIndex={on ? 0 : -1}
      title={off ? entry.reason || undefined : [`${name}${entry.version ? ` ${entry.version}` : ""}`, entry.connectionNote].filter(Boolean).join(" · ")}
      className={`nx-picker-row nx-app-card${on ? " is-on" : ""}${off ? " is-setup" : ""}`} onClick={() => pick(entry)}>
      <ProviderMark id={entry.mark} size={16} /><span className="nx-picker-main"><strong>{name}</strong></span>
      {off ? <span className="nx-tag">Set up</span> : on ? <Icon as={Check} size={14} className="nx-picker-check" /> : null}
    </button>;
  };
  // Replace the long list while setting up one provider. In the compact run
  // menu, appending the form beneath every provider left it outside the viewport.
  if (setupEntry) {
    const name = setupEntry.label || appLabel(setupEntry.app);
    return <RunSetting name="Who answers">
      <div className="nx-new-setup" role="group" aria-label={`Set up ${name}`}>
        <button ref={setupPanel} type="button" className="nx-link" onClick={() => setSetup("")}>Back to agents</button>
        <Suspense fallback={<p role="status" className="nx-new-agent-note">Opening {name} setup…</p>}>
          <NxConnections key={setupEntry.app} focus={{ card: setupEntry.app, verb: "show" }}
            onConnected={() => { forgetProviderOptions(setupEntry.app); onSetUp?.(setupEntry.app); void loadList({ fresh: true }); }} />
        </Suspense>
      </div>
    </RunSetting>;
  }
  return <RunSetting name="Who answers">
      <div ref={picker} className="nx-picker-list is-inline" role="radiogroup" aria-label="Agent" onKeyDown={radioGroupKeys}>
        {available.filter(entry => entry.available !== false || more || entry.app === app).map(row)}
      </div>
      {waiting.length && !more ? <button type="button" className="nx-link" onClick={() => setMore(true)}>Set up another agent</button> : null}
    </RunSetting>;
}

export function NewChatProjectSettings({ app, folder, isGit, worktree, setWorktree, envOpen, setEnvOpen, onFolderPolicy }) {
  return <>
    <RunSetting name="Starting folder"><FolderSettings onSaved={onFolderPolicy} /></RunSetting>
    {isGit ? <RunSetting name="Project branch">
      <div className="nx-new-folders">
        <ChatCard id="new-env" icon={Layers} title="Work on a separate branch" open={envOpen} onToggle={() => setEnvOpen(value => !value)}
          value={<span className="nx-ccard-branch"><Icon as={GitBranch} size={11} />{worktree.on ? worktree.branch.trim() || "Name your new branch" : folder?.branch || "Current branch"}</span>}>
          <label className={`nx-worktree${worktree.on ? " is-on" : ""}`}>
            <input type="checkbox" checked={worktree.on} onChange={event => setWorktree(current => ({ ...current, on: event.target.checked }))} />
            <span>Use a separate working copy</span>
            <span className="nx-worktree-hint">{worktree.on ? "Name the branch above the message box" : "Keep your current branch untouched"}</span>
          </label>
        </ChatCard>
      </div>
    </RunSetting> : null}
    <NeyviaPackCard key={app} identity={app} project={folder?.path || ""} compact />
    <NxScreenControlPolicy key={folder?.path || ""} folder={folder?.path || ""} />
    <details className="nx-run-project"><DisclosureSummary>Project memory</DisclosureSummary><NxProjectWall folder={folder?.path || ""} /></details>
  </>;
}
