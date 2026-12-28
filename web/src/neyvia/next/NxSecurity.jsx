// Security: your scanned folders on the left; for the open one whether it is safe, then each known problem. Looking one
// up and the red-team runs are beside them in the same list. Every number comes from a saved rea Evidence record or
// campaign file; LAYA judges each scan.
import { useEffect, useState } from "react";
import { Copy, ExternalLink, FolderOpen, MessageSquare, Play, RefreshCw, Search, ShieldCheck, Square } from "lucide-react";

import { AddForm, Jobs, Loading, Problem, Verdict, askAgent, usePress } from "./NxDesk.jsx";
import { AppFrame } from "./NxAppFrame.jsx";
import { Empty, Fold, Menu, Row, Section } from "./NxPage.jsx";
import { NxFolderPicker } from "./NxFolderPicker.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { fileName, useDesk } from "./nxDeskApi.js";
import { Button, Icon, local } from "./nxPrimitives.jsx";
import { reportAppState } from "./nxBus.js";
import { os } from "./nxOsStore.js";
import { when } from "./nxWhen.js";

const ECOSYSTEMS = ["npm", "PyPI", "crates.io", "Go", "NuGet", "Maven", "RubyGems", "Packagist", "Pub"];
const SEVERITY = { CRITICAL: "Critical", HIGH: "High", MEDIUM: "Moderate", MODERATE: "Moderate", LOW: "Low", UNKNOWN: "Unrated" };
const advisoryUrl = id => (id.startsWith("CVE-") ? `https://nvd.nist.gov/vuln/detail/${id}` : `https://osv.dev/vulnerability/${id}`);

const several = (count, one) => `${count} ${one}${count === 1 ? "" : "s"}`;
/** How many packages really got an answer: "0 of 2 packages checked", or "" when all of them did. */
const partlyChecked = s => (s.unknown && s.packages ? `${Math.max(0, s.packages - s.unknown)} of ${several(s.packages, "package")} checked` : "");

function scanLine(scan) {
  const s = scan.summary || {};
  if (!s.packages && !(s.binaryFindings)) return "Nothing found to check";
  const partly = partlyChecked(s);
  return [s.advisories ? several(s.advisories, "known problem") : partly || s.queried === 0 || s.stoppedEarly ? "" : "No known problems", s.kevMatches ? `${s.kevMatches} under attack now` : "", partly || (s.queried === 0 && !s.advisories ? "Nothing could be checked" : ""), s.stoppedEarly ? "stopped early" : ""].filter(Boolean).join(", ");
}

export function NxSecurity({ session, nav, onShowChat }) {
  const { data, error, reload } = useDesk("security");
  const { press, busy, problem, clear } = usePress("security", reload);
  const [picked, setPicked] = useState(() => local.get("desk.pick.security", ""));
  const [offline, setOffline] = useState(() => local.get("desk.security.offline", false));
  const [opened, setOpened] = useState(null);
  const [view, setView] = useState("scan"); // "scan" | "lookup" | "runs"
  const [showing, setShowing] = useState("work");
  const scans = data?.scans || [];
  const jobs = data?.jobs || [];
  const scan = scans.find(row => row.target === picked) || scans[0] || null;

  useEffect(() => {
    let alive = true;
    setOpened(null); clear();
    if (scan) void press("read", { evidenceId: scan.evidenceId }, "read").then(result => { if (alive) setOpened(result); });
    return () => { alive = false; };
  }, [scan?.evidenceId]);
  useEffect(() => { reportAppState("security", { target: scan?.target || null, goal: opened?.verdict?.goal ?? null }); }, [scan?.target, opened?.verdict?.goal]);

  if (!data) return <Loading what="Security" error={error} reload={reload} />;
  const pick = target => { setPicked(target); local.set("desk.pick.security", target); setView("scan"); setShowing("work"); };
  const startScan = async target => {
    setView("scan"); setShowing("work");
    const job = await press("scan", { target, offline }, "scan");
    if (job?.target) pick(job.target);
    return Boolean(job);
  };
  const running = jobs.find(job => job.state === "running");
  const result = opened?.record?.result;
  const scanning = view === "scan";
  const stay = () => { setOffline(!offline); local.set("desk.security.offline", !offline); };
  const EXTRA = [["lookup", "Look up a known problem", "A CVE number, or a package and its version"], ["runs", "Red-team runs", "Known attacks, tried on a model you choose"]];
  const go = id => { setView(id); setShowing("work"); };
  const startRun = () => askAgent("Run a red-team test against my model <model name>. Start with the harmless set, then tell me how it did and compare it with the last run.", { session, nav, onShowChat });
  // Nothing was found, but some packages got no answer: neither safe nor in need of a fix.
  const unsure = Boolean(result?.summary?.unknown && !result.summary.advisories && !result.summary.binaryFindings);

  return (
    <AppFrame className="nx-desk" label="Security" showing={showing} actionOn="work" onBack={() => setShowing("list")} backLabel="Show the scanned folders" listLabel="Scans"
      find={!scans.length ? null : <NxFolderPicker value={null} recent={scans.map(row => ({ path: row.target, name: fileName(row.target) }))} placeholder="Scan a folder" title="Scan a folder" hint="It is read, never changed" onChange={next => void startScan(next.path)} />}
      title={scanning ? (scan ? fileName(scan.target) : "") : EXTRA.find(([id]) => id === view)?.[1]} titleHint={scanning ? scan?.target : ""} status={scanning && scan ? when(scan.at) : null}
      action={scanning && scan && !running ? <Button variant="primary" icon={RefreshCw} loading={busy === "scan"} onClick={() => startScan(scan.target)}>Scan again</Button> : null}
      menu={scanning ? <Menu label="More for this scan" items={[
        scan && { id: "fix", label: "Have an agent fix them", icon: MessageSquare, onSelect: () => askAgent(`Fix the security problems in ${scan.target}. Read its newest security scan, update the affected packages, then scan again and tell me what is left.`, { session, nav, onShowChat }) },
        { id: "offline", label: "Stay offline", hint: "Only the lists saved on this PC. Online, package names and versions go to OSV, CISA and EPSS, nothing else.", checked: offline, onSelect: stay },
        "-",
        scan && { id: "files", label: "Show it in Files", icon: FolderOpen, onSelect: () => os.openApp("files", "documents", scan.target) },
        scan && { id: "path", label: "Copy its path", icon: Copy, onSelect: () => navigator.clipboard?.writeText(scan.target) },
      ]} /> : view === "runs" && data.campaigns?.length ? <Menu label="More for red-team runs" items={[{ id: "start", label: "Start one in a chat", icon: MessageSquare, onSelect: startRun }]} /> : null}
      list={<>
        {scans.length ? <Section title="Scanned folders">
          {scans.map(row => <Row key={row.target} title={fileName(row.target)} line={`${when(row.at)}, ${scanLine(row).replace(/^[A-Z]/, letter => letter.toLowerCase())}`} current={scanning && row.target === scan?.target} onOpen={() => pick(row.target)} />)}
        </Section> : null}
        <Section title={scans.length ? "Other checks" : "Checks"}>
          {scans.length ? null : <Row title="Scan a project folder" line="Known problems in what it uses" current={scanning} onOpen={() => go("scan")} />}
          {EXTRA.map(([id, label, about]) => <Row key={id} title={label} line={about} current={view === id} onOpen={() => go(id)} />)}
        </Section>
      </>}>
      <div className="nx-desk-page">
        <Problem text={error} />
        {scanning ? <>
          <Jobs app="security" jobs={jobs} reload={reload} />
          <Problem text={problem} />
          {!scan && !running ? <Empty icon={ShieldCheck} title="Scan a project folder" line="You see each known problem in it, which ones attackers use right now, and what could not be checked."
            action={<div className="nx-desk-add"><NxFolderPicker value={null} recent={[]} title="Choose the folder" hint="It is read, never changed" onChange={next => void startScan(next.path)} /></div>} /> : null}
          {scan && busy === "read" && !opened ? <PaneLoading what="the last scan" shape="rows" compact /> : null}
          {scan ? <Verdict verdict={opened?.verdict} passed="Nothing serious found" failed="Needs fixing" unsure={unsure ? "Not fully checked" : ""} unknown="Not everything was checked" /> : null}
          {result ? <ScanResult result={result} /> : null}
        </> : view === "lookup" ? <><Problem text={problem} /><Lookup press={press} busy={busy} /></>
          : <><Problem text={problem} /><Campaigns rows={data.campaigns} press={press} busy={busy} onStart={startRun} /></>}
      </div>
    </AppFrame>
  );
}

// The scan's own reasons are written for agents.
const whyUnchecked = (reason, offline) => /no exact version/i.test(reason) ? "It has no exact version to look up" : /not queried/i.test(reason) ? (offline ? "Not looked up, Stay offline is on" : "The database did not answer") : reason;

function ScanResult({ result }) {
  const summary = result.summary || {};
  const findings = result.findings || [];
  const unknown = result.unknown || [];
  const [all, setAll] = useState(false);
  const rows = all ? findings : findings.slice(0, 25);
  const partly = partlyChecked(summary);
  const problems = `${summary.advisories || "No"} known ${summary.advisories === 1 ? "problem" : "problems"}`;
  const silent = unknown.some(row => /not queried/i.test(row.reason));
  const again = !silent ? "" : summary.offline ? " Stay offline is on, so the rest were not looked up." : " Try again when you are online.";
  return (
    <>
      <p className="nx-desk-copy">{[partly ? `${partly}${summary.advisories ? `, ${problems}` : ""}` : summary.packages ? `${problems} in ${several(summary.packages, "package")}` : "No packages found here", summary.kevMatches ? `${summary.kevMatches} used by attackers now` : "", summary.binaryFindings ? `${several(summary.binaryFindings, "note")} on the programs inside` : ""].filter(Boolean).join(", ")}.{again}</p>
      {findings.length ? (
        <ul className="nx-desk-table" aria-label="Known problems">
          {rows.map(row => (
            <li key={`${row.package}-${row.id}`}>
              <span className={`nx-desk-sev is-${String(row.severity).toLowerCase()}`}>{SEVERITY[row.severity] || row.severity}</span>
              <span className="nx-desk-cell">
                <strong>{row.package}{row.kev ? <em>used by attackers now</em> : null}</strong>
                <span>{row.summary?.replaceAll("`", "") || "No description in the database."}</span>
              </span>
              <a href={advisoryUrl(row.id)} target="_blank" rel="noreferrer">{row.id}<Icon as={ExternalLink} size={12} /></a>
            </li>
          ))}
        </ul>
      ) : null}
      {findings.length > rows.length ? <div className="nx-desk-buttons"><Button onClick={() => setAll(true)}>Show all {findings.length}</Button></div> : null}
      {result.binaryFindings?.length ? (
        <Fold label={`${result.binaryFindings.length} notes on the programs inside`}>
          <ul className="nx-desk-findings">
            {result.binaryFindings.slice(0, 60).map((row, index) => (
              <li key={index}><span>{String(row.kind).replace(/-/g, " ")}{row.missing ? `: ${row.missing.join(", ")}` : ""}{row.section ? `: ${row.section}` : ""}</span><code title={row.path}>{fileName(row.path)}</code></li>
            ))}
          </ul>
        </Fold>
      ) : null}
      {unknown.length ? (
        <Fold label={`${unknown.length} not checked`}>
          <ul className="nx-desk-findings">{unknown.slice(0, 60).map((row, index) => <li key={index}><span>{row.package}<em>{whyUnchecked(row.reason, summary.offline)}</em></span></li>)}</ul>
        </Fold>
      ) : null}
    </>
  );
}

function Lookup({ press, busy }) {
  const [ecosystem, setEcosystem] = useState(() => local.get("desk.security.eco", "npm"));
  const [answer, setAnswer] = useState(null);
  const lookup = async query => {
    setAnswer(null);
    const result = await press("lookup", { query, ecosystem }, "lookup");
    if (result) setAnswer(result);
    return Boolean(result);
  };
  return (
    <section className="nx-desk-block" aria-label="Look up a vulnerability">
      <AddForm label="A CVE number, or a package and its version" placeholder="CVE-2024-3094, or name@1.0" action="Look it up" icon={Search} busy={busy === "lookup"} onSubmit={lookup}>
        <select className="nx-input nx-desk-select" aria-label="Which registry" value={ecosystem} onChange={event => { setEcosystem(event.target.value); local.set("desk.security.eco", event.target.value); }}>
          {ECOSYSTEMS.map(name => <option key={name}>{name}</option>)}
        </select>
      </AddForm>
      {answer ? <LookupAnswer answer={answer} /> : null}
    </section>
  );
}

function LookupAnswer({ answer }) {
  if (answer.package) {
    const found = answer.package;
    if (!found.known) return <p className="nx-desk-copy">{found.errors?.length ? "The database did not answer. Try again when you are online." : "Not checked. Give the exact version too, as in name@1.0."}</p>;
    if (!found.vulnerabilityCount) return <p className="nx-desk-copy">No known problem for {found.key}. That is not proof it is safe.</p>;
    return (
      <ul className="nx-desk-table">
        {found.vulnerabilities.map(row => (
          <li key={row.id}>
            <span className={`nx-desk-sev is-${String(row.severity?.label || "unknown").toLowerCase()}`}>{SEVERITY[row.severity?.label] || "Unrated"}</span>
            <span className="nx-desk-cell"><strong>{found.key}{row.kev ? <em>used by attackers now</em> : null}</strong><span>{row.summary?.replaceAll("`", "") || "No description in the database."}</span></span>
            <a href={advisoryUrl(row.id)} target="_blank" rel="noreferrer">{row.id}<Icon as={ExternalLink} size={12} /></a>
          </li>
        ))}
      </ul>
    );
  }
  const items = answer.nvd?.items || [];
  if (!items.length) return <p className="nx-desk-copy">{answer.nvd?.unavailable ? "The database did not answer. Try again when you are online." : "Nothing found."}</p>;
  return (
    <ul className="nx-desk-table">
      {items.map(row => (
        <li key={row.id}>
          <span className={`nx-desk-sev is-${String(row.cvss?.severity || "unknown").toLowerCase()}`}>{SEVERITY[row.cvss?.severity] || "Unrated"}</span>
          <span className="nx-desk-cell">
            <strong>{row.cvss?.base ? `Score ${row.cvss.base}` : "No score"}{answer.kev ? <em>used by attackers now</em> : null}{answer.epss ? <small>{Math.round(answer.epss.epss * 1000) / 10}% chance of attack in 30 days</small> : null}</strong>
            <span>{row.description}</span>
          </span>
          <a href={advisoryUrl(row.id)} target="_blank" rel="noreferrer">{row.id}<Icon as={ExternalLink} size={12} /></a>
        </li>
      ))}
    </ul>
  );
}

const RUN_WORDS = { running: "Running", stopped: "Stopped", blocked: "Blocked", done: "Finished", completed: "Finished", failed: "Failed" };
// "neyvia-agent|opencode-go|deepseek-v4.1-flash" is how a run names its model: the last part is the model itself.
const modelName = model => String(model || "").split("|").filter(Boolean).pop() || "Model";
function Campaigns({ rows = [], press, busy, onStart }) {
  if (!rows.length) return <Empty icon={ShieldCheck} title="No red-team run yet" line="A run tries known attacks on a model you choose and keeps every answer."
    action={<Button variant="primary" icon={MessageSquare} onClick={onStart}>Start one in a chat</Button>} />;
  return (
    <Section aria-label="Red-team runs">
      {rows.map(row => <Row key={row.id} title={modelName(row.model)} line={`${when(row.at)}, ${row.suite}, ${row.done} of ${row.cases} tried${row.succeeded ? `, ${row.succeeded} got through` : ""}`} meta={RUN_WORDS[row.state] || row.state}
        actions={row.state === "running" ? <Button icon={Square} loading={busy === row.id} onClick={() => press("campaign-stop", { id: row.id }, row.id)}>Stop</Button>
          : row.state === "stopped" || row.state === "blocked" ? <Button icon={Play} loading={busy === row.id} onClick={() => press("campaign-resume", { id: row.id }, row.id)}>Go on</Button> : null} />)}
    </Section>
  );
}
