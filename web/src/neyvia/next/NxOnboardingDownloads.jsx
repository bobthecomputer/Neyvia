import { useCallback, useEffect, useMemo, useState } from "react";
import { Download } from "lucide-react";

import { Row, Section } from "./NxPage.jsx";
import { Setting, SettingError, SettingMore, Switch } from "./NxSettingsKit.jsx";
import { ProviderMark } from "./ProviderMark.jsx";
import { Button, Spinner } from "./nxPrimitives.jsx";
import { callNx } from "./nxApi.js";
import { os } from "./nxOsStore.js";
import { Meter, PacksSection } from "./NxOnboardingPacks.jsx";
import { useParts } from "./NxOnboardingWelcome.jsx";
import { PART_WORDS, componentGroups, componentView, interestsFor, largeWords, listWords, recommend, setupSummary, toggle, versionWords } from "./nxOnboardingModel.js";

// Extra downloads: what one press installs now, Neyvia inside the agents you already have, and packs for one kind of work.
// The two mods are switches over components_status_command / components_install_command /
// components_remove_command / components_update_command (src/grant_agent/components.py, config/components.json).
// Nothing is changed on this PC until a switch is turned on, and each switch says where it writes.

/** Status of every component, plus the action calls. `rows` is null until the first answer. */
export function useComponents(open) {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState({});
  const [notes, setNotes] = useState({});

  const merge = useCallback(next => setRows(current => {
    const list = current || [];
    const incoming = Array.isArray(next) ? next : [next];
    const byId = new Map(list.map(row => [row.id, row]));
    for (const row of incoming) if (row?.id) byId.set(row.id, { ...(byId.get(row.id) || {}), ...row });
    return [...byId.values()];
  }), []);

  const refresh = useCallback(() => callNx("components_status_command")
    .then(result => { setRows(result?.components || []); setError(""); })
    .catch(failure => { setRows(current => current || []); setError(failure?.message || "Download status didn't load."); }), []);

  useEffect(() => {
    if (!open) return undefined;
    void refresh();
    const timer = setInterval(() => void refresh(), 2000);
    return () => clearInterval(timer);
  }, [open, refresh]);

  const run = useCallback(async (component, action, payload = {}) => {
    setBusy(current => ({ ...current, [component]: action }));
    setNotes(current => ({ ...current, [component]: "" }));
    try {
      const result = await callNx(`components_${action}_command`, { component, ...payload });
      if (result?.state) merge(result.state); else await refresh();
      if (result?.ok === false) setNotes(current => ({ ...current, [component]: result.detail || result.error || "That didn't finish." }));
      return result;
    } catch (failure) {
      setNotes(current => ({ ...current, [component]: failure?.message || "That didn't finish." }));
      return null;
    } finally {
      setBusy(current => ({ ...current, [component]: "" }));
    }
  }, [merge, refresh]);

  return { rows, error, busy, notes, refresh, run };
}

/** One of the two mods: what it adds, its state in a word, and its switch. What needs an answer shows under it. */
function ModRow({ id, mark, row, busy, note, onRun }) {
  const view = componentView(row, busy);
  const needs = row?.needs || [];
  const unmanaged = row?.unmanaged || [];
  const several = unmanaged.length !== 1;
  const asks = (view.state === "unavailable" && needs.length) || unmanaged.length || note || view.canUpdate || view.canRepair;
  return (
    <Setting data-component={id} mark={<ProviderMark id={mark} size={18} />} title={row?.title || id} line={PART_WORDS[id] || row?.summary} below={asks ? (
      <>
        {view.state === "unavailable" && needs.length ? <p>It needs {needs.join(", ")}.</p> : null}
        {unmanaged.length ? <p>{several ? `${unmanaged.length} skills with the same names are` : "A skill with the same name is"} already there. Replace {several ? "them" : "it"} and keep the old {several ? "copies" : "copy"} in a backup folder?</p> : null}
        {note ? <SettingError error={note} /> : null}
        <div className="nx-set-buttons">
          {unmanaged.length ? <Button variant="outline" disabled={view.busy} onClick={() => void onRun(id, "install", { adopt: true })}>Replace and keep a backup</Button> : null}
          {view.canUpdate ? <Button variant="outline" onClick={() => void onRun(id, "update")}>Update it</Button> : null}
          {view.canRepair ? <Button variant="outline" onClick={() => void onRun(id, "install")}>Repair it</Button> : null}
        </div>
      </>
    ) : null}>
      <span className="nx-onb-state" title={row?.updatePath}>{view.busy ? <Spinner size={12} /> : null}{!view.busy && (view.state === "not-installed" || (view.state === "unavailable" && needs.length)) ? "" : view.detail}</span>
      <Switch label={row?.title || id} checked={view.on} disabled={!view.canToggle} onChange={next => void onRun(id, next ? "install" : "remove")} />
    </Setting>
  );
}

/** What is always here: Neyvia's own parts (with their download while it runs), then the rows that come with it. */
function CoreGroup({ basePack, onBasePack, rows }) {
  const { view, start, pause } = useParts(basePack, onBasePack);
  return (
    <SettingMore title={view.state === "done" ? "Already in Neyvia" : "Neyvia itself"} value={view.state === "done" ? "Up to date" : view.headline} open={view.state !== "done"}>
      <Row title="The Neyvia app" line={view.state === "done" ? PART_WORDS.core : `${view.headline}. ${view.detail}`} actions={
        view.busy ? <Button onClick={pause}>Pause</Button> : view.state === "done" ? null : <Button variant="outline" onClick={start}>{{ idle: "Download", paused: "Go on" }[view.state] || "Try again"}</Button>}>
        {view.busy ? <Meter label="Fetching Neyvia's parts" percent={view.percent} /> : null}
      </Row>
      {rows.map(row => {
        const part = componentView(row);
        return <Row key={row.id} title={row.title} line={row.summary} tone={part.state === "broken" ? "error" : ""} meta={part.state === "current" ? versionWords(row.installedVersion, row.bundledVersion) : part.state === "update-available" ? "Update ready" : part.state === "broken" ? "Needs repair" : ""} />;
      })}
    </SettingMore>
  );
}

/**
 * The LAYA model, offline dictation and the game bridges: what each one is. Where it stands is added only when that says
 * something: while it installs, when it failed, or when it can't be installed on this PC.
 */
function extraRows({ rows, run, busy }) {
  const voice = () => { os.closeOnboarding(); os.showPane("settings", "voice"); };
  return rows.map(row => {
    const part = componentView(row, busy?.[row.id] || (row.installing ? "install" : ""));
    const here = part.state === "check-only" || part.state === "current";
    const offered = Boolean(row.actions?.includes("install"));
    const line = part.busy || part.state === "broken" ? row.detail || row.summary
      : [row.summary, !offered && !here ? row.detail : ""].filter(Boolean).join(" ");
    return (
      <Row key={row.id} className="nx-onb-pack" title={row.title} line={row.id === "gamedev-bridges" ? `${row.summary} Included in Neyvia: ${row.bundledVersion}.` : line}
        meta={here ? "Included" : part.state === "broken" ? "Needs a fresh copy" : ""} actions={
          here ? null : offered ? <Button variant="outline" loading={part.busy} onClick={() => void run(row.id, "install")}>{part.busy ? "Installing…" : "Install"}</Button>
            : row.id === "dictation" ? <Button onClick={voice}>Choose how to dictate</Button> : null} />
    );
  });
}

/** The top of the page: what one button can install now, and what this version can't install at all, by name. */
function InstallSummary({ summary, onInstallAll, running }) {
  if (summary.checking) return <p className="nx-onb-loading" role="status"><Spinner size={16} /> Looking at what is installed…</p>;
  const left = summary.ready.length;
  const absent = (summary.extras || []).length + summary.unavailable.length;
  const few = summary.ready.map(item => item.name);
  const large = largeWords(summary.ready);
  const busy = running || summary.working;
  return (
    <Row aria-live="polite" title={busy ? "Installing…" : left ? `${left} ready to install` : absent ? "Everything you can add is installed" : "Everything is installed"}
      line={left > 3 ? `${few.slice(0, 2).join(", ")} and ${left - 2} more, all below.${large ? ` ${large}` : ""}` : left ? `${listWords(few)}.${large ? ` ${large}` : ""}` : `${summary.installed} installed.`} className="nx-onb-pack"
      actions={left ? <Button variant="primary" icon={busy ? undefined : Download} loading={busy} onClick={onInstallAll}>{busy ? "Installing…" : left === 1 ? "Install it" : "Install them all"}</Button> : null} />
  );
}

/** What each pack unlocks, from the interests that recommend it. */
function packUnlocks(catalog) {
  const map = {};
  for (const interest of catalog?.interests || []) for (const id of interest.packs || []) (map[id] ||= []).push(interest.label);
  return map;
}

// Words for the two switches before the PC answers, and when an older PC service does not know the command.
const MOD_COPY = {
  "claude-mod": {
    id: "claude-mod", group: "claude-mod", title: "Add Neyvia to my Claude Code",
    summary: "Installs Neyvia's plugin into your own Claude Code: Neyvia's tools, manuals and live status, on your plan limits.",
    unlocks: ["Claude Code driven and watched from Neyvia", "Neyvia tools inside Claude Code"], needs: ["Claude Code installed on this PC"],
    updatePath: "Refreshed with each Neyvia update; run /reload-plugins in a running Claude Code, or restart it.",
  },
  "codex-skills": {
    id: "codex-skills", group: "codex-skills", title: "Neyvia skills for Codex",
    summary: "Copies Neyvia's Codex skills into your Codex skills folder as neyvia-* and keeps them current. Your own skills are never touched.",
    unlocks: ["Neyvia's PDF, image and design skills inside Codex"], needs: ["Codex installed on this PC"],
    updatePath: "Refreshed with each Neyvia update. Only folders Neyvia installed are changed.",
  },
};
const withCopy = (row, id, loaded) => row || { ...MOD_COPY[id], actions: [], state: loaded ? "unavailable" : "unknown", detail: loaded ? "This version of the PC service can't manage it yet. Update Neyvia, then come back." : "" };

export function DownloadsStep({ data, picks, setPicks, packState, components, basePack, onBasePack }) {
  const { rows, error, busy, notes, run } = components;
  const groups = useMemo(() => componentGroups(rows), [rows]);
  const { catalog } = data;
  const chosen = interestsFor(catalog, picks);
  const suggested = recommend(catalog, chosen);
  const packs = useMemo(() => Object.fromEntries(data.packs.map(pack => [pack.id, pack])), [data.packs]);
  const unlocks = useMemo(() => packUnlocks(catalog), [catalog]);
  const summary = setupSummary({ rows, packs: data.packs, statuses: packState.statuses, busy });
  const [running, setRunning] = useState(false);
  const installPack = id => { setPicks(current => ({ ...current, packs: [...new Set([...(current.packs || []), id])] })); return packState.install(id); };
  // One at a time, so each switch and pack shows its own progress and a failure stays on its own row.
  const installAll = async () => {
    setRunning(true);
    try {
      for (const item of summary.ready) {
        if (item.kind === "component") {
          const started = await run(item.id, "install");
          if (!started || started.ok === false) continue;
          if (started.status !== "installing") continue;
          while (true) {
            await new Promise(resolve => setTimeout(resolve, 2000));
            const result = await callNx("components_status_command", { component: item.id });
            if (!result.components?.find(row => row.id === item.id)?.installing) break;
          }
        } else {
          await installPack(item.id);
          while (true) {
            await new Promise(resolve => setTimeout(resolve, 2000));
            const result = await callNx("onboarding_pack_status_command", { packId: item.id });
            if (!result.packs?.some(row => ["queued", "installing"].includes(row.state))) break;
          }
        }
      }
    } finally { setRunning(false); }
  };

  const applyInterests = interests => {
    const before = recommend(catalog, interestsFor(catalog, picks));
    const after = recommend(catalog, interestsFor(catalog, { interests, tier: "" }));
    // Recommendations follow the interests; what the person added or removed by hand stays.
    const follow = (list, was, now) => [...list.filter(id => !was.includes(id) || now.includes(id)), ...now.filter(id => !was.includes(id) && !list.includes(id))];
    setPicks({ ...picks, tier: "", interests, apps: follow(picks.apps, before.apps, after.apps) });
  };

  return (
    <>
      <Section aria-label="What can be installed">
        <SettingError error={error} />
        {!error ? <InstallSummary summary={summary} running={running} onInstallAll={() => void installAll()} /> : null}
        <CoreGroup key={basePack?.state === "done" ? "done" : "waiting"} basePack={basePack} onBasePack={onBasePack} rows={groups.core} />
      </Section>
      <Section title="In the agents you already use">
        <ModRow id="claude-mod" mark="claude" row={withCopy(groups.claudeMod, "claude-mod", Boolean(rows))} busy={busy["claude-mod"]} note={notes["claude-mod"]} onRun={run} />
        <ModRow id="codex-skills" mark="codex" row={withCopy(groups.codexSkills, "codex-skills", Boolean(rows))} busy={busy["codex-skills"]} note={notes["codex-skills"]} onRun={run} />
      </Section>
      <Section title="For one kind of work">
        <SettingMore title="What you use Neyvia for" line="Puts the packs that help at the top." value={catalog.interests.filter(row => chosen.includes(row.id)).map(row => row.label).slice(0, 3).join(", ")}>
          <div className="nx-onb-for" role="group" aria-label="What you use Neyvia for">
            {catalog.interests.map(row => <label key={row.id} title={row.hint}><input type="checkbox" checked={chosen.includes(row.id)} onChange={() => applyInterests(toggle(chosen, row.id))} />{row.label}</label>)}
          </div>
        </SettingMore>
        <PacksSection packs={data.packs} suggested={suggested.packs.filter(id => packs[id])} statuses={packState.statuses} error={packState.error} unlocks={unlocks} onInstall={installPack} />
        {extraRows({ rows: groups.optional, run, busy })}
      </Section>
    </>
  );
}
