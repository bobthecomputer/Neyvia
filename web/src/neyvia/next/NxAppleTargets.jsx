import {useState} from "react";
import { Download, Hammer } from "lucide-react";
import {Button} from "./nxPrimitives.jsx";
import {Fold} from "./NxPage.jsx";
import {when} from "./nxWhen.js";
import {CopyPath, JobLine, Missing} from "./NxMobileBuildParts.jsx";
import {backendBase} from "./nxApi.js";
import { ServiceImg } from "./NxServiceImg.jsx";
import { pcSystem } from "./nxMachine.js";
const NAMES = {macos:"Mac", ipados:"iPad", watchos:"Watch", tvos:"Apple TV", visionos:"Vision Pro"};
const SIMULATOR = {ios:"iPhone", ipados:"iPad"};

/** What the last Apple action did, in plain words. */
function said(answer) {
  if (answer.error) return answer.error;
  if (answer.status === "prepared") return "The files are ready, nothing was started. Copy the folder into a GitHub repository of yours and start the test there.";
  if (answer.status === "imported") return "Screenshot imported from your GitHub test.";
  if (answer.artifactSha256 && answer.ok) return "Checked: the files match the seals made when it was built. Opening it needs a real Apple device.";
  if (answer.frame?.name) return `Showing the ${answer.frame.name} frame.`;
  return answer.note || answer.job?.step || answer.status || "Done";
}

export function AppleTargets({status, busy, onAction, onStop}) {
  const [target, setTarget] = useState("macos");
  const [simulator, setSimulator] = useState("ios");
  const [answer, setAnswer] = useState(null);
  const [resultFolder, setResultFolder] = useState("");
  const [account, setAccount] = useState(status.cloudPreparation?.account || "");
  const supported = status.apple?.targets?.[target]?.build;
  const run = async (action, args) => setAnswer(await onAction(action, {...args, project: status.project.root}));
  const last = status.builds?.[target];
  const job = status.jobs?.find(row => row.platform === target && row.project === status.project.root);
  const built = last?.status === "completed";
  return <section className="nx-ms-part" aria-label="Other Apple devices">
    <select className="nx-input nx-ms-select" aria-label="Which Apple device" value={target} onChange={e=>{setTarget(e.target.value);if(SIMULATOR[e.target.value])setSimulator(e.target.value);setAnswer(null);}}>
      {Object.entries(NAMES).map(([value,name])=><option key={value} value={value}>{name}</option>)}
    </select>
    <p>{status.apple?.targets?.[target]?.kind}</p>
    {built ? <CopyPath path={last.artifactPath}/> : null}
    {supported && job?.status !== "running" ? <div className="nx-ms-row">
      <Button variant="primary" icon={Hammer} disabled={busy} onClick={()=>run("build", {platform:target})}>{built ? "Build again" : `Build for ${NAMES[target]}`}</Button>
      {built ? <Button disabled={busy} onClick={()=>run("verify", {platform:target})}>Check it</Button> : null}
    </div> : null}
    <JobLine job={job} onStop={onStop}/>
    {answer ? <div className="nx-ms-copy" role="status">{said(answer)}{answer.path ? <CopyPath path={answer.path}/> : null}{answer.steps ? <ol>{answer.steps.map(step=><li key={step}>{step}</li>)}</ol> : null}</div> : null}
    <Fold label="Try it without the device">
      <p className="nx-ms-copy">The frame has the device's size and safe areas. It does not run Apple's system.</p>
      <div className="nx-ms-row">
        <Button variant="outline" onClick={()=>run("simulate", {tier:"instant",platform:target})}>Show it in a {NAMES[target]} frame</Button>
        {supported ? <Button onClick={()=>run("simulate", {tier:"device",platform:target})}>Steps for a real one</Button> : null}
      </div>
    </Fold>
    <Fold label="Test in Apple's Simulator" aria-label="Apple Simulator test">
      <p className="nx-ms-copy">The Simulator only runs on a Mac. Neyvia prepares the files for a Mac that GitHub lends to your own account; you start it there, and GitHub may charge for the minutes.</p>
      <label>Your GitHub account<input className="nx-input" value={account} onChange={e=>setAccount(e.target.value)} placeholder="The name in github.com/name" spellCheck={false} /></label>
      <div className="nx-ms-row">
        <select className="nx-input nx-ms-select" aria-label="Simulator device" value={simulator} onChange={e=>{setSimulator(e.target.value);setAnswer(null);}}>
          {Object.entries(SIMULATOR).map(([value,name])=><option key={value} value={value}>{name}</option>)}
        </select>
        <Button variant="outline" disabled={busy || !account.trim()} onClick={()=>run("simulate", {tier:"cloud",platform:simulator,githubAccount:account.trim()})}>Prepare the files</Button>
      </div>
      <label>Folder with the result you downloaded<input className="nx-input" value={resultFolder} onChange={e=>setResultFolder(e.target.value)} placeholder="The one that has cloud-outcome.json" /></label>
      <Button variant="outline" disabled={busy || !resultFolder.trim()} onClick={()=>run("simulate", {tier:"cloud",platform:simulator,results:resultFolder})}>Bring in the {SIMULATOR[simulator]} screenshot</Button>
      {status.cloudResult?.screenshotUrl ? <figure><ServiceImg alt="Screenshot from Apple's Simulator" src={backendBase()+status.cloudResult.screenshotUrl} style={{maxWidth:"100%"}}/><figcaption>From your GitHub test. <a href={status.cloudResult.runUrl} target="_blank" rel="noreferrer">Open the run</a></figcaption></figure> : null}
    </Fold>
  </section>;
}

/** iPhone: the one-time compiler download, then the build, then how it gets on the phone. */
export function IosPart({ status, busy, onBuild, onSetup, onStop }) {
  const ios = status.ios || {};
  const job = (status.jobs || []).find(row => row.platform === "ios" && row.project === status.project?.root);
  const last = status.builds?.ios;
  const built = last?.status === "completed";
  const [confirm, setConfirm] = useState(false);
  const running = job?.status === "running";
  // The iPhone compiler is a set of Windows programs: anywhere else the download would only end in an error.
  const windowsOnly = !ios.ready && !["windows", ""].includes(pcSystem());
  return (
    <section className="nx-ms-part" aria-label="iPhone">
      <p>{windowsOnly ? "Neyvia can only build the .ipa on a Windows PC for now. You can still try the app here in the iPhone frame."
        : !ios.ready ? `The .ipa is made here on Windows. It needs a one-time download of ${ios.totalMissing}.` : built ? `Built ${when(last.finishedAt)}.` : "Ready to build the .ipa, here on Windows."}</p>
      {built ? <CopyPath path={last.ipaPath || last.artifactPath} /> : null}
      {confirm ? (
        <div className="nx-ms-confirm">
          <span>Download {ios.totalMissing} from GitHub? Every file is checked against its known checksum.</span>
          <Button variant="primary" icon={Download} onClick={() => { setConfirm(false); onSetup(); }}>Download</Button>
          <Button onClick={() => setConfirm(false)}>Not now</Button>
        </div>
      ) : running || windowsOnly ? null : ios.ready
        ? <Button variant={built ? "outline" : "primary"} icon={Hammer} disabled={busy} onClick={onBuild}>{built ? "Build again" : "Build the .ipa"}</Button>
        : <Button variant="primary" icon={Download} onClick={() => setConfirm(true)}>Get the iPhone compiler</Button>}
      <JobLine job={job} onStop={onStop} />
      {ios.missing?.length && !windowsOnly ? <Fold label="What is downloaded"><Missing items={ios.missing} /></Fold> : null}
      {ios.sideload?.length && (built || !windowsOnly) ? <Fold label="Put it on your iPhone with a free Apple ID" open={built}><ol className="nx-ms-steps">{ios.sideload.map(step => <li key={step}>{step}</li>)}</ol></Fold> : null}
    </section>
  );
}
