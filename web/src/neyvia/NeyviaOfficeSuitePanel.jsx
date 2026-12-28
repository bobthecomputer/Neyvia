import { useCallback, useEffect, useRef, useState } from "react";
import { FileOutput, FolderOpen, RefreshCw } from "lucide-react";

import { callNx } from "./next/nxApi.js";
import { AppFrame } from "./next/NxAppFrame.jsx";
import { Facts, Loading, Problem } from "./next/NxDesk.jsx";
import { os } from "./next/nxOsStore.js";
import { Fold, Menu, Row, Section } from "./next/NxPage.jsx";
import { Button } from "./next/nxPrimitives.jsx";
import {
  OFFICE_SUITE_TOOL_IDS,
  buildOfficeSuiteExecutePayload,
  defaultArgumentsForOperation,
  normalizeOfficeExecuteResult,
  normalizeOfficeToolDescribe,
  officeOutputFormatChoices,
  partitionOfficeFormFields,
} from "./neyviaOfficeSuiteModel.js";
import "./next/nxDesk.css";

// Office tools: pick a job on the left, fill in the file, press the one button. Both converters sit in one list, because
// a person looks for "make a PDF", not for the name of the program that does it.

// The jobs in the order people need them. A job the tool adds later keeps its own name and joins the end of its list.
const JOBS = [
  ["office.render-pdf", "Make a PDF", "From a Word, Excel or PowerPoint file", "Make the PDF"],
  ["office.convert", "Convert an office file", "Word, Excel, PowerPoint and their open formats", "Convert it"],
  ["document.convert", "Convert a text document", "Markdown, web page, Word, ebook, LaTeX", "Convert it"],
  ["document.inspect-ast", "See how a document is built", "Its headings, lists and tables", "Look inside"],
  ["document.list-formats", "Formats it can read and write", "", "List them"],
  ["office.version", "Check the office converter", "Which version is on this PC", "Check it"],
];
const TOOL_NAMES = { "tool.craft-office": "Craft office", "tool.pandoc": "Pandoc" };
const FIELD_NAMES = { path: "File to open", outputPath: "Save it as", outputFormat: "Turn it into", inputFormat: "What the file is" };
const FIELD_HINTS = { path: "Inside the folder this chat works in", outputPath: "A new file: nothing is overwritten", inputFormat: "Only if the ending does not say" };
const RESULT_WORDS = { verified: "Done and checked", completed: "Done, not checked", invalid: "Something in the form is missing or wrong", unavailable: "The converter is not set up on this PC", approval: "It is waiting for your approval", denied: "Not allowed", "backend-error": "It did not work" };
const spoken = key => { const words = String(key).replace(/([a-z])([A-Z])/g, "$1 $2").replace(/[._-]+/g, " ").toLowerCase(); return words.charAt(0).toUpperCase() + words.slice(1); };

function FieldControl({ fieldKey, schema, value, onChange, formatChoices = [] }) {
  const enumValues = Array.isArray(schema.enum)
    ? schema.enum
    : fieldKey === "outputFormat" && formatChoices.length
      ? formatChoices
      : null;
  const isLong =
    schema.type === "object" ||
    schema.type === "array" ||
    fieldKey.toLowerCase().includes("metadata") ||
    fieldKey.toLowerCase().includes("variable");

  if (enumValues) {
    return (
      <select
        className="nx-input"
        data-office-field={fieldKey}
        id={`neyvia-office-field-${fieldKey}`}
        onChange={event => onChange(fieldKey, event.target.value)}
        value={value ?? ""}
      >
        <option value="">Choose one</option>
        {enumValues.map(item => (
          <option key={String(item)} value={String(item)}>
            {String(item)}
          </option>
        ))}
      </select>
    );
  }
  if (schema.type === "boolean") {
    return (
      <select
        className="nx-input"
        data-office-field={fieldKey}
        id={`neyvia-office-field-${fieldKey}`}
        onChange={event => onChange(fieldKey, event.target.value === "true")}
        value={value === true ? "true" : "false"}
      >
        <option value="false">No</option>
        <option value="true">Yes</option>
      </select>
    );
  }
  if (isLong) {
    return (
      <textarea
        className="nx-input"
        data-office-field={fieldKey}
        id={`neyvia-office-field-${fieldKey}`}
        onChange={event => onChange(fieldKey, event.target.value)}
        spellCheck={false}
        value={
          typeof value === "string"
            ? value
            : value == null
              ? ""
              : formatJson(value)
        }
      />
    );
  }
  return (
      <input
        className="nx-input"
      data-office-field={fieldKey}
      id={`neyvia-office-field-${fieldKey}`}
      onChange={event => onChange(fieldKey, event.target.value)}
      type={schema.type === "integer" || schema.type === "number" ? "number" : "text"}
      value={value ?? ""}
    />
  );
}

function schemaPropertyKeys(operation) {
  const properties = operation?.inputSchema?.properties;
  if (!properties || typeof properties !== "object") return [];
  return Object.keys(properties).filter(key => key !== "operation");
}

function coerceFieldValue(key, value, schema = {}) {
  const type = String(schema.type || "").toLowerCase();
  if (type === "boolean") return Boolean(value);
  if (type === "integer") {
    if (value === "" || value == null) return undefined;
    const parsed = Number.parseInt(String(value), 10);
    return Number.isFinite(parsed) ? parsed : value;
  }
  if (type === "number") {
    if (value === "" || value == null) return undefined;
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : value;
  }
  if (type === "array") {
    if (Array.isArray(value)) return value;
    const text = String(value || "").trim();
    if (!text) return [];
    try {
      const parsed = JSON.parse(text);
      return Array.isArray(parsed) ? parsed : text.split(/[\n,]/).map(part => part.trim()).filter(Boolean);
    } catch {
      return text.split(/[\n,]/).map(part => part.trim()).filter(Boolean);
    }
  }
  if (type === "object") {
    if (value && typeof value === "object") return value;
    const text = String(value || "").trim();
    if (!text) return {};
    try {
      return JSON.parse(text);
    } catch {
      return text;
    }
  }
  return value;
}

function buildArgumentsFromForm(operation, formValues) {
  const properties = operation?.inputSchema?.properties || {};
  const required = Array.isArray(operation?.inputSchema?.required)
    ? operation.inputSchema.required
    : [];
  const args = {};
  for (const key of schemaPropertyKeys(operation)) {
    const schema = properties[key] || {};
    let value = formValues[key];
    if (schema.const !== undefined) {
      args[key] = schema.const;
      continue;
    }
    value = coerceFieldValue(key, value, schema);
    if (value === undefined || value === "") {
      if (required.includes(key)) args[key] = value === undefined ? "" : value;
      continue;
    }
    if (Array.isArray(value) && value.length === 0 && !required.includes(key)) continue;
    if (value && typeof value === "object" && !Array.isArray(value) && Object.keys(value).length === 0) {
      if (!required.includes(key)) continue;
    }
    args[key] = value;
  }
  return args;
}

function formatJson(value) {
  if (value == null) return "";
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}


export function NeyviaOfficeSuitePanel({ open = false }) {
  const [tools, setTools] = useState({});
  const [reading, setReading] = useState(true);
  const [picked, setPicked] = useState({ toolId: "", operationId: "" });
  const [formValues, setFormValues] = useState({});
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [showing, setShowing] = useState("list");
  const run = useRef(null);

  const load = useCallback(async () => {
    setReading(true);
    const answers = await Promise.all(OFFICE_SUITE_TOOL_IDS.map(async toolId => {
      try { return [toolId, normalizeOfficeToolDescribe(await callNx("describe_tool_suite_command", { toolId }))]; }
      catch (error) { return [toolId, normalizeOfficeToolDescribe(null, { connectionError: error })]; }
    }));
    setTools(Object.fromEntries(answers));
    setReading(false);
  }, []);
  useEffect(() => {
    if (!open) return undefined;
    void load();
    return () => run.current?.abort();
  }, [open, load]);
  if (!open) return null;

  const order = id => { const at = JOBS.findIndex(job => job[0] === id); return at < 0 ? JOBS.length : at; };
  const jobs = OFFICE_SUITE_TOOL_IDS.flatMap(toolId => (tools[toolId]?.operations || []).map(operation => ({ toolId, operation, words: JOBS.find(job => job[0] === operation.operationId) })))
    .sort((a, b) => order(a.operation.operationId) - order(b.operation.operationId));
  const job = jobs.find(row => row.toolId === picked.toolId && row.operation.operationId === picked.operationId) || jobs[0] || null;
  const operation = job?.operation || null;
  const described = job ? tools[job.toolId] : null;
  const values = picked.operationId ? formValues : defaultArgumentsForOperation(operation);
  const fields = partitionOfficeFormFields(operation);
  const required = Array.isArray(operation?.inputSchema?.required) ? operation.inputSchema.required.filter(key => key !== "operation") : [];
  const missing = required.filter(key => values[key] === undefined || values[key] === null || values[key] === "");
  const title = job ? job.words?.[1] || operation.name || spoken(operation.operationId) : "";
  const trouble = OFFICE_SUITE_TOOL_IDS.map(id => tools[id]?.error).find(Boolean) || "";

  const pick = row => {
    run.current?.abort();
    setPicked({ toolId: row.toolId, operationId: row.operation.operationId });
    setFormValues(defaultArgumentsForOperation(row.operation));
    setBusy(false); setResult(null); setShowing("work");
  };
  const change = (key, value) => {
    run.current?.abort();
    setPicked({ toolId: job.toolId, operationId: operation.operationId });
    setFormValues({ ...values, [key]: value });
    setBusy(false); setResult(null);
  };
  // Pressing the button is the approval: it names the one job it runs, with exactly the permissions that job asks for.
  const start = async () => {
    if (!job || busy || missing.length || !ready) return;
    run.current?.abort();
    const controller = new AbortController();
    run.current = controller;
    setBusy(true); setResult(null);
    const args = buildArgumentsFromForm(operation, values);
    const payload = buildOfficeSuiteExecutePayload({ toolId: job.toolId, operationId: operation.operationId, arguments: args, approvedPermissions: operation.permissions || [], permissionMode: "workspace_safe", capabilityId: described?.capabilities?.[0] || "" });
    let answer;
    try { answer = normalizeOfficeExecuteResult(await callNx("execute_tool_suite_command", payload, { signal: controller.signal }), { inputs: args }); }
    catch (error) { if (controller.signal.aborted) return; answer = normalizeOfficeExecuteResult(null, { connectionError: error, inputs: args }); }
    if (controller.signal.aborted) return;
    setResult(answer); setBusy(false);
  };
  const renderField = key => (
    <label className="nx-desk-field" key={key}>
      <span>{FIELD_NAMES[key] || spoken(key)}{required.includes(key) ? "" : <small> optional</small>}</span>
      <FieldControl fieldKey={key} formatChoices={officeOutputFormatChoices(operation)} onChange={change} schema={operation?.inputSchema?.properties?.[key] || {}} value={values[key]} />
      {FIELD_HINTS[key] ? <small>{FIELD_HINTS[key]}</small> : null}
    </label>
  );
  const output = result?.artifact?.outputPath || "";
  // Known to the service and its program really there: the first says only that Neyvia could use it.
  const ready = Boolean(described?.agentReady && described.raw?.executionReady !== false);

  return (
    <AppFrame label="Office tools" showing={showing} onBack={() => setShowing("list")} listLabel="What you can do" title={title}
      action={job ? <Button variant="primary" icon={FileOutput} busy={busy} disabled={Boolean(missing.length) || !ready} title={!ready ? `Needs ${TOOL_NAMES[job.toolId] || "a converter"}, which isn't set up on this PC` : missing.length ? `Fill in: ${missing.map(key => (FIELD_NAMES[key] || spoken(key)).toLowerCase()).join(", ")}` : undefined} data-office-action="execute" onClick={() => void start()}>{job.words?.[3] || "Run it"}</Button> : null}
      actionOn="work"
      menu={<Menu label="More for office tools" items={[
        { id: "read", label: "Read the list again", icon: RefreshCw, onSelect: () => void load() },
        { id: "files", label: "Files", icon: FolderOpen, onSelect: () => os.openApp("files") }]} />}
      list={jobs.length ? <Section title="What you can do">
        {jobs.map(row => <Row key={`${row.toolId} ${row.operation.operationId}`} title={row.words?.[1] || row.operation.name || spoken(row.operation.operationId)} line={row.words?.[2] || ""} current={row === job} data-office-tool={row.toolId} onOpen={() => pick(row)} />)}
      </Section> : null}>
      <div className="nx-desk-page" data-neyvia-office-suite="true" data-office-availability="true">
        {reading && !jobs.length ? <Loading what="the office tools" />
          : !job ? <Loading what="the office tools" error={trouble || "No converter is set up on this PC yet."} reload={() => void load()} />
            : <>
              <Problem text={described.error} />
              {ready || described.error ? null : <p className="nx-desk-muted" role="status">{`This needs ${TOOL_NAMES[job.toolId] || "a converter"}, which isn't set up on this PC.`}</p>}
              {fields.common.length ? <div className="nx-desk-form">{fields.common.map(renderField)}</div> : <p className="nx-desk-muted">Nothing to fill in.</p>}
              {fields.advanced.length ? <Fold label={`More choices (${fields.advanced.length})`}><div className="nx-desk-form">{fields.advanced.map(renderField)}</div></Fold> : null}
              {result ? <Section title="Result" data-office-proof="true" data-office-outcome={result.outcome}
                action={output ? <Button size="sm" icon={FolderOpen} onClick={() => os.showPane("artifact", output)}>Open it</Button> : null}>
                <Facts rows={[["", RESULT_WORDS[result.outcome] || "Finished"], ["Saved as", output], ["Said", result.summary], ["Size", result.artifact?.bytes ? `${Math.max(1, Math.round(result.artifact.bytes / 1024))} KB` : ""]].map(([name, value]) => [name || "How it went", value])} />
                <Fold label="Everything the tool answered"><pre className="nx-desk-pre">{formatJson({ inputs: result.inputs, permissions: result.permissionSummary, file: result.artifact, checks: result.verification, madeFrom: result.lineage, inputCheck: result.inputValidation })}</pre></Fold>
              </Section> : null}
            </>}
      </div>
    </AppFrame>
  );
}
