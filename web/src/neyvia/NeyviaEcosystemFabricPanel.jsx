import { callNx } from "./next/nxApi.js";
import { useEffect, useMemo, useState } from "react";
import { Check, Clipboard, Share2 } from "lucide-react";

import { Facts, Problem } from "./next/NxDesk.jsx";
import { Fold, Row, Section } from "./next/NxPage.jsx";
import { Button } from "./next/nxPrimitives.jsx";

import {
  COMMUNICATION_ROUTES,
  COMMUNICATION_STATES,
  PRESENTATION_PROFILES,
  buildCommunicationAccountPayload,
  canInsertPresentationPrompt,
  normalizeCommunicationFabric,
  permissionApprovalLabel,
} from "./neyviaEcosystemFabricModel.js";
import { buildPresentationCapturePayload } from "./neyviaEcosystemActionModel.js";

const INITIAL_ACCOUNT = Object.freeze({
  label: "",
  addressHint: "",
  organization: "",
  route: "file-import",
  state: "not-configured",
  limitation: "",
  permissions: ["read", "draft"],
});

function stateLabel(state) {
  return COMMUNICATION_STATES.find(item => item.id === state)?.label || state || "Not reported";
}

function routeLabel(route) {
  return COMMUNICATION_ROUTES.find(item => item.id === route)?.label || route || "Unknown route";
}

/** One of three parts, chosen in the Library: mail accounts, a question for ChatGPT, or something to share. */
export function NeyviaEcosystemFabricPanel({ part = "communication", onRequestAction }) {
  const activeTab = part;
  const [fabricState, setFabricState] = useState("loading");
  const [fabric, setFabric] = useState(normalizeCommunicationFabric(null));
  const [error, setError] = useState("");
  const [accountForm, setAccountForm] = useState(INITIAL_ACCOUNT);
  const [prompt, setPrompt] = useState("");
  const [profile, setProfile] = useState("explanation");
  const [compiledPrompt, setCompiledPrompt] = useState(null);
  const [copyState, setCopyState] = useState("idle");
  const [shareContent, setShareContent] = useState("");
  const [shareMode, setShareMode] = useState("standard-export");
  const [shareScan, setShareScan] = useState(null);
  const [shareCapsule, setShareCapsule] = useState(null);
  const [captureForm, setCaptureForm] = useState({
    source: "https://chatgpt.com/",
    content: "",
    destinationKind: "project",
    destinationId: "",
    userInitiated: false,
  });
  const [captureReceipt, setCaptureReceipt] = useState(null);
  const [archiveForm, setArchiveForm] = useState({
    accountId: "",
    sourcePath: "",
    userInitiated: false,
  });
  const [archiveInspection, setArchiveInspection] = useState(null);
  const [archiveReceipt, setArchiveReceipt] = useState(null);

  const refreshFabric = async () => {
    setFabricState("loading");
    setError("");
    try {
      const data = await callNx("get_communication_fabric_command");
      setFabric(normalizeCommunicationFabric(data));
      setFabricState("ready");
    } catch (nextError) {
      setFabricState("unavailable");
      setError(nextError instanceof Error ? nextError.message : "Communication fabric unavailable");
    }
  };

  useEffect(() => {
    refreshFabric();
  }, []);

  const permissionRows = useMemo(() => {
    if (fabric.permissionLadder.length) return fabric.permissionLadder;
    return ["read", "draft", "send", "forward", "delete", "unsubscribe"].map(permission => ({
      permission,
      approval: permissionApprovalLabel(permission),
    }));
  }, [fabric.permissionLadder]);

  const registerAccount = async event => {
    event.preventDefault();
    setError("");
    try {
      await callNx(
        "register_communication_account_command",
        buildCommunicationAccountPayload(accountForm),
      );
      setAccountForm(INITIAL_ACCOUNT);
      await refreshFabric();
      onRequestAction?.("neyvia:ecosystem:communication-account-registered", {
        route: accountForm.route,
        state: accountForm.state,
      });
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Account route could not be saved");
    }
  };

  const compilePrompt = async event => {
    event.preventDefault();
    setError("");
    setCompiledPrompt(null);
    try {
      const result = await callNx("compile_chatgpt_presentation_prompt_command", {
        profile,
        prompt,
        context: {
          source: "Neyvia Library",
          transferMode: "explicit-user-reviewed",
        },
      });
      setCompiledPrompt(result);
      setCopyState("idle");
      onRequestAction?.("neyvia:ecosystem:presentation-prompt-compiled", { profile });
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Prompt could not be prepared");
    }
  };

  const copyCompiledPrompt = async () => {
    if (!canInsertPresentationPrompt(compiledPrompt)) return;
    await navigator.clipboard.writeText(compiledPrompt.compiled);
    setCopyState("copied");
  };

  const scanShare = async event => {
    event.preventDefault();
    setError("");
    setShareCapsule(null);
    try {
      const scan = await callNx("scan_share_capsule_command", {
        content: { result: shareContent },
      });
      setShareScan(scan);
      onRequestAction?.("neyvia:ecosystem:share-capsule-scanned", {
        blocked: scan.blocked === true,
        findingCount: scan.findings?.length || 0,
      });
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Share content could not be inspected");
    }
  };

  const prepareShare = async () => {
    if (!shareScan || shareScan.blocked) return;
    setError("");
    try {
      const capsule = await callNx("build_share_capsule_command", {
        mode: shareMode,
        selection: ["result"],
        content: { result: shareContent },
      });
      setShareCapsule(capsule);
      onRequestAction?.("neyvia:ecosystem:share-capsule-prepared", {
        capsuleId: capsule.capsuleId,
        transportState: capsule.transportState,
      });
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Share Capsule could not be prepared");
    }
  };

  const capturePresentationContent = async event => {
    event.preventDefault();
    setError("");
    setCaptureReceipt(null);
    try {
      const receipt = await callNx(
        "capture_chatgpt_presentation_content_command",
        buildPresentationCapturePayload(captureForm),
      );
      setCaptureReceipt(receipt);
      onRequestAction?.("neyvia:ecosystem:presentation-content-captured", {
        captureId: receipt.captureId,
        destinationKind: captureForm.destinationKind,
      });
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Content could not be captured");
    }
  };

  const inspectArchive = async event => {
    event.preventDefault();
    setError("");
    setArchiveInspection(null);
    setArchiveReceipt(null);
    try {
      const inspection = await callNx("inspect_communication_archive_command", {
        sourcePath: archiveForm.sourcePath,
        limit: 100,
        userInitiated: archiveForm.userInitiated,
      });
      setArchiveInspection(inspection);
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Archive could not be inspected");
    }
  };

  const importArchive = async () => {
    if (!archiveInspection || archiveInspection.status !== "ready" || !archiveForm.accountId) return;
    setError("");
    try {
      const receipt = await callNx("import_communication_archive_command", {
        accountId: archiveForm.accountId,
        sourcePath: archiveForm.sourcePath,
        limit: 100,
        userInitiated: archiveForm.userInitiated,
      });
      setArchiveReceipt(receipt);
      await refreshFabric();
      onRequestAction?.("neyvia:ecosystem:communication-archive-imported", {
        importId: receipt.importId,
        messageCount: receipt.summary?.messageCount || 0,
      });
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Archive could not be imported");
    }
  };

  const set = (change, key) => event => change(current => ({ ...current, [key]: event.target.value }));
  const field = (name, control, hint = "") => <label className="nx-desk-field"><span>{name}</span>{control}{hint ? <small>{hint}</small> : null}</label>;
  const choices = rows => rows.map(item => <option key={item.id} value={item.id}>{item.label}</option>);

  return (
    <section aria-label="Connections and sharing" className="nx-desk-group" data-neyvia-ecosystem-fabric="true">
      <Problem text={error} />
      {activeTab === "communication" ? (
        <>
          {fabric.accounts.length ? <Section title="Accounts" count={fabric.accounts.length}>
            {fabric.accounts.map(account => <Row key={account.accountId} title={account.label} where={account.addressHint || account.organization || ""}
              line={[routeLabel(account.route), account.limitation, (account.permissions || []).join(", ")].filter(Boolean).join(", ")} meta={stateLabel(account.state)} data-connection-state={account.state} />)}
          </Section> : <p className="nx-desk-muted">{fabricState === "loading" ? "Reading your accounts" : fabricState === "unavailable" ? "Your accounts could not be read, so none is shown as connected." : "No mail or message account yet."}</p>}
          <Fold label="Add an account" open={fabricState === "ready" && !fabric.accounts.length}>
            <form className="nx-desk-form" onSubmit={registerAccount}>
              {field("Name", <input className="nx-input" onChange={set(setAccountForm, "label")} placeholder="Personal Gmail" required value={accountForm.label} />)}
              {field("Address", <input className="nx-input" onChange={set(setAccountForm, "addressHint")} placeholder="p…@example.com" value={accountForm.addressHint} />, "Enough to recognise it. No password is kept here.")}
              {field("How it connects", <select className="nx-input" onChange={set(setAccountForm, "route")} value={accountForm.route}>{choices(COMMUNICATION_ROUTES)}</select>)}
              {field("Where it stands", <select className="nx-input" onChange={set(setAccountForm, "state")} value={accountForm.state}>{choices(COMMUNICATION_STATES)}</select>)}
              {field("Anything it may not do", <input className="nx-input" onChange={set(setAccountForm, "limitation")} value={accountForm.limitation} />)}
              <div><Button type="submit" variant="primary">Save the account</Button></div>
            </form>
          </Fold>
          <Fold label="Bring in saved mail">
            <form className="nx-desk-form" onSubmit={inspectArchive}>
              {field("Into which account", <select className="nx-input" onChange={set(setArchiveForm, "accountId")} required value={archiveForm.accountId}>
                <option value="">Choose one</option>
                {fabric.accounts.filter(account => ["file-import", "outlook-bridge", "thunderbird-bridge"].includes(account.route)).map(account => <option key={account.accountId} value={account.accountId}>{account.label}</option>)}
              </select>)}
              {field("The mail file or folder", <input className="nx-input" onChange={event => { set(setArchiveForm, "sourcePath")(event); setArchiveInspection(null); setArchiveReceipt(null); }} placeholder="C:\\Mail\\Export" required value={archiveForm.sourcePath} />, "EML files and Maildir folders. Outlook MSG files can't be read yet.")}
              <label className="nx-desk-check"><input checked={archiveForm.userInitiated} onChange={event => setArchiveForm(current => ({ ...current, userInitiated: event.target.checked }))} type="checkbox" /> I chose this mail myself</label>
              <div><Button disabled={!archiveForm.userInitiated || !archiveForm.accountId} type="submit">See what is in it</Button></div>
              {archiveInspection ? <div className="nx-desk-group" data-archive-status={archiveInspection.status}>
                <Facts rows={[["Found", archiveInspection.status === "ready" ? `${archiveInspection.messageCount} messages, ${archiveInspection.attachmentCount} attachments` : String(archiveInspection.status).replace(/[_-]+/g, " ")], ["Kind", archiveInspection.format], ["Keep in mind", (archiveInspection.limitations || []).join(" ")]]} />
                <div><Button variant="primary" disabled={archiveInspection.status !== "ready" || Boolean(archiveReceipt)} onClick={importArchive}>{archiveReceipt ? "Brought in" : "Bring it in"}</Button></div>
              </div> : null}
              {fabric.imports.length ? <p className="nx-desk-muted">{fabric.imports.length} brought in before.</p> : null}
            </form>
          </Fold>
          {permissionRows.length ? <Fold label="What it asks you first">
            <Facts rows={permissionRows.map(row => [String(row.permission).replace(/[_.-]+/g, " "), row.approval === "per-action" ? "Every time" : row.approval === "per-account" ? "Once for each account" : String(row.approval).replace(/[_-]+/g, " ")])} />
          </Fold> : null}
        </>
      ) : activeTab === "presentation" ? (
        <>
          <form className="nx-desk-form" onSubmit={compilePrompt}>
            {field("Your question", <textarea className="nx-input" onChange={event => setPrompt(event.target.value)} required rows={5} value={prompt} />, "Neyvia adds what ChatGPT needs to know. You read it, copy it and paste it yourself.")}
            {field("What it is for", <select className="nx-input" onChange={event => setProfile(event.target.value)} value={profile}>{choices(PRESENTATION_PROFILES)}</select>)}
            <div><Button type="submit" variant="primary">Prepare it</Button></div>
          </form>
          {canInsertPresentationPrompt(compiledPrompt) ? <Section title="Ready to copy" data-prompt-ready="true" action={<Button size="sm" icon={copyState === "copied" ? Check : Clipboard} onClick={copyCompiledPrompt}>{copyState === "copied" ? "Copied" : "Copy"}</Button>}>
            <pre className="nx-desk-pre">{compiledPrompt.compiled}</pre>
          </Section> : null}
          <Fold label="Bring an answer back">
            <form className="nx-desk-form" onSubmit={capturePresentationContent}>
              {field("The answer", <textarea className="nx-input" onChange={set(setCaptureForm, "content")} required rows={5} value={captureForm.content} />)}
              {field("The page it came from", <input className="nx-input" onChange={set(setCaptureForm, "source")} required type="url" value={captureForm.source} />)}
              {field("Keep it with", <select className="nx-input" onChange={set(setCaptureForm, "destinationKind")} value={captureForm.destinationKind}><option value="project">A project</option><option value="conversation">A chat</option><option value="mission">A goal</option></select>)}
              {field("Which one", <input className="nx-input" onChange={set(setCaptureForm, "destinationId")} value={captureForm.destinationId} />, "Leave it empty to choose later")}
              <label className="nx-desk-check"><input checked={captureForm.userInitiated} onChange={event => setCaptureForm(current => ({ ...current, userInitiated: event.target.checked }))} type="checkbox" /> I chose this text myself</label>
              <div><Button disabled={!captureForm.userInitiated} type="submit">Keep the answer</Button></div>
              {captureReceipt ? <p className="nx-desk-muted" role="status" title={captureReceipt.contentSha256}>Kept, with where it came from.</p> : null}
            </form>
          </Fold>
        </>
      ) : (
        <>
          <form className="nx-desk-form" onSubmit={scanShare}>
            {field("What you want to share", <textarea className="nx-input" onChange={event => { setShareContent(event.target.value); setShareScan(null); setShareCapsule(null); }} required rows={7} value={shareContent} />, "It is checked here first. Nothing leaves this PC.")}
            {field("For whom", <select className="nx-input" onChange={event => setShareMode(event.target.value)} value={shareMode}>
              <option value="standard-export">A file for yourself</option>
              <option value="private-device">Another device of yours</option>
              <option value="neyvia-user">Someone else with Neyvia</option>
              <option value="expiring-link">A link that stops working</option>
              <option value="selected-collaborators">People you choose</option>
              <option value="public-showcase">Everyone</option>
              <option value="forkable-template">Others, to build on</option>
              <option value="social-summary">A short post</option>
            </select>)}
            <div><Button type="submit" variant={shareScan ? "outline" : "primary"}>Check it for private things</Button></div>
          </form>
          {shareScan ? <Section title={shareScan.findings?.length ? "Look at these first" : "Nothing private found"} count={shareScan.findings?.length || null} data-share-blocked={shareScan.blocked === true}>
            {(shareScan.findings || []).map(finding => <Row key={finding.findingId} title={finding.kind.replaceAll("-", " ")} where={finding.location} line={finding.preview} meta={finding.severity} />)}
            <div><Button variant="primary" icon={shareCapsule ? Check : Share2} disabled={shareScan.blocked || Boolean(shareCapsule)} onClick={prepareShare}>{shareCapsule ? "Ready, not sent" : shareScan.blocked ? "Take the secrets out first" : "Get it ready"}</Button></div>
            {(shareScan.checks || []).length ? <Fold label="What was checked"><p className="nx-desk-muted">{shareScan.checks.map(check => check.replaceAll("-", " ")).join(", ")}</p></Fold> : null}
          </Section> : null}
        </>
      )}
    </section>
  );
}
