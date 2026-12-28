import { callNx } from "./next/nxApi.js";
import { useEffect, useState } from "react";
import { Wrench } from "lucide-react";
import { Facts, Loading, Problem } from "./next/NxDesk.jsx";

import { Empty, Find, Fold, Row, Section } from "./next/NxPage.jsx";
import { Button } from "./next/nxPrimitives.jsx";
import { ToolAnswer, ToolFields } from "./NeyviaToolForm.jsx";
import {
  asSchemaRecord,
  buildSchemaArguments,
  schemaArgumentProperties,
  schemaRequiredArguments,
} from "./neyviaSchemaArguments.js";

/** What a permission lets a tool do, as a person would say yes to it. */
const ALLOW = { "filesystem.read": "Let it read files", "filesystem.write": "Let it change files", "network.read": "Let it read from the internet", "network.write": "Let it send to the internet", "process.execute": "Let it run programs" };
const allowLine = permission => ALLOW[permission] || `Let it use ${String(permission).replace(/[._]/g, " ")}`;

function asList(value) {
  return Array.isArray(value) ? value : [];
}

function resultSummary(result) {
  if (!result) return "";
  if (result.ok === true) return "The tool ran, and the result is saved.";
  if (result.status === "approval_required") return "It still needs one of the permissions below.";
  if (result.status === "permission_denied") return "This folder does not allow it to run.";
  if (result.status === "adapter_required") return "The program it needs is not on this PC.";
  return "The tool stopped. What it said is below.";
}

export function NeyviaAuthoredToolPanel() {
  const [state, setState] = useState("loading");
  const [query, setQuery] = useState("");
  const [tools, setTools] = useState([]);
  const [loadErrors, setLoadErrors] = useState([]);
  const [selectedId, setSelectedId] = useState("");
  const [selected, setSelected] = useState(null);
  const [values, setValues] = useState({});
  const [extraArguments, setExtraArguments] = useState("");
  const [approvedPermissions, setApprovedPermissions] = useState([]);
  const [confirmed, setConfirmed] = useState(false);
  const [execution, setExecution] = useState(null);
  const [error, setError] = useState("");

  const load = async nextQuery => {
    setState("loading");
    setError("");
    try {
      const normalized = String(nextQuery || "").trim();
      const catalog = normalized
        ? await callNx("search_authored_tools_command", { query: normalized, limit: 50 })
        : await callNx("list_authored_tools_command");
      const rows = asList(catalog.tools);
      setTools(rows);
      setLoadErrors(asList(catalog.loadErrors));
      setSelectedId(current =>
        rows.some(item => item.toolId === current) ? current : rows[0]?.toolId || "",
      );
      setState("ready");
    } catch (nextError) {
      setState("unavailable");
      setError(nextError instanceof Error ? nextError.message : "The tools could not be read");
    }
  };

  useEffect(() => {
    void load("");
  }, []);

  useEffect(() => {
    if (!selectedId) {
      setSelected(null);
      return;
    }
    let active = true;
    setError("");
    void callNx("describe_authored_tool_command", { toolId: selectedId })
      .then(tool => {
        if (!active) return;
        setSelected(tool);
        setValues({});
        setExtraArguments("");
        setApprovedPermissions([]);
        setConfirmed(false);
        setExecution(null);
      })
      .catch(nextError => {
        if (active) setError(nextError instanceof Error ? nextError.message : "This tool could not be read");
      });
    return () => {
      active = false;
    };
  }, [selectedId]);

  const inputSchema = asSchemaRecord(selected?.inputSchema);
  const properties = schemaArgumentProperties(inputSchema);
  const required = schemaRequiredArguments(inputSchema);
  const permissions = asList(selected?.permissions);
  const missingPermissionApprovals = permissions.filter(item => !approvedPermissions.includes(item));

  const togglePermission = permission => {
    setApprovedPermissions(current =>
      current.includes(permission)
        ? current.filter(item => item !== permission)
        : [...current, permission],
    );
    setConfirmed(false);
  };

  const execute = async event => {
    event.preventDefault();
    setError("");
    setExecution(null);
    try {
      const argumentsPayload = buildSchemaArguments(inputSchema, values, extraArguments);
      setState("executing");
      const result = await callNx("execute_authored_tool_command", {
        toolId: selected.toolId,
        arguments: argumentsPayload,
        permissionMode: "workspace_safe",
        approvedPermissions,
        approved: confirmed,
      });
      setExecution(result);
      setState("ready");
      setConfirmed(false);
    } catch (nextError) {
      setState("ready");
      setError(nextError instanceof Error ? nextError.message : "The tool could not run");
    }
  };

  const source = selected?.provenance?.provider || selected?.provenance?.sourceKind || "";
  return (
    <section className="nx-desk-group" data-neyvia-authored-tool="true">
      <Problem text={state === "unavailable" ? "" : error} />
      {loadErrors.length ? <p className="nx-desk-muted" role="alert">{loadErrors.length} saved {loadErrors.length === 1 ? "tool" : "tools"} could not be read, so {loadErrors.length === 1 ? "it is" : "they are"} left out.</p> : null}

      {state === "unavailable" ? <Loading what="the tools" error={error} reload={() => void load(query)} />
        : !tools.length && !query.trim() ? (state === "loading" ? <Loading what="the tools" />
          : <Empty icon={Wrench} title="No agent has made a tool here yet" line="When a chat saves a tool in this folder, it shows here and you can run it yourself." />)
          : <>
            <form role="search" onSubmit={event => { event.preventDefault(); void load(query); }}>
              <Find value={query} onChange={text => { setQuery(text); if (!text) void load(""); }} label="Find a tool, then press Enter" />
            </form>
            {tools.length ? <Section title="Tools" count={tools.length}>
              {tools.map(tool => <Row key={tool.toolId} title={tool.name || tool.toolId} line={tool.description || ""} current={selectedId === tool.toolId}
                meta={asList(tool.permissions).length ? `${asList(tool.permissions).length} to allow` : null} onOpen={() => setSelectedId(tool.toolId)} />)}
            </Section> : state === "ready" ? <p className="nx-desk-muted">No saved tool matches "{query.trim()}".</p> : null}

            {selected ? <Section title={selected.name}>
              <form className="nx-desk-form" onSubmit={execute}>
                {selected.description ? <p className="nx-desk-copy">{selected.description}</p> : null}
                {!selected.available ? <p className="nx-desk-muted">The program it needs is not on this PC, so it cannot run here.</p> : null}
                <ToolFields properties={properties} required={required} values={values} onChange={setValues} extra={extraArguments} onExtra={setExtraArguments} />
                {permissions.map(permission => (
                  <label className="nx-desk-check" key={permission}>
                    <input checked={approvedPermissions.includes(permission)} onChange={() => togglePermission(permission)} type="checkbox" />
                    <span>{allowLine(permission)}, this time</span>
                  </label>
                ))}
                <label className="nx-desk-check">
                  <input checked={confirmed} disabled={Boolean(missingPermissionApprovals.length)} onChange={event => setConfirmed(event.target.checked)} type="checkbox" />
                  <span>I have read what it does and what I am sending</span>
                </label>
                <div><Button type="submit" variant="primary" loading={state === "executing"} disabled={!selected.available || !confirmed || state === "executing"}>Run it once</Button></div>
              </form>
              <ToolAnswer answer={execution} line={resultSummary(execution)} />
              <Fold label="Where it comes from">
                <Facts rows={[["Made by", source || "this folder"], ["Trusted", selected.provenance?.trustLevel || "not said"], ["Kind", [selected.kind, selected.version].filter(Boolean).join(", ")],
                  ["Runs with", selected.adapterDescriptor?.adapterId || selected.command?.adapterId || selected.delegated?.adapterId || "other tools"], ["Its id", selected.toolId]]} />
              </Fold>
            </Section> : null}
          </>}
    </section>
  );
}
