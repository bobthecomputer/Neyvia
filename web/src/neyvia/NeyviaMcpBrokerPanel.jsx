import { callNx } from "./next/nxApi.js";
import { useEffect, useState } from "react";
import { RefreshCw, Server } from "lucide-react";
import { Facts, Loading, Problem } from "./next/NxDesk.jsx";
import { AppFrame } from "./next/NxAppFrame.jsx";
import { Empty, Find, Fold, Menu, Row, Section } from "./next/NxPage.jsx";
import { Button } from "./next/nxPrimitives.jsx";
import { ToolAnswer, ToolFields } from "./NeyviaToolForm.jsx";
import {
  asSchemaRecord,
  buildSchemaArguments,
  schemaArgumentProperties,
  schemaRequiredArguments,
} from "./neyviaSchemaArguments.js";

function asList(value) {
  return Array.isArray(value) ? value : [];
}

/** How a server stands, in words: it works, it needs a sign-in, or why it does not answer. */
function standing(server) {
  if (server?.authState === "expired") return "sign in again";
  if (server?.authState === "error") return "sign-in failed";
  return server?.callable ? "ready" : "not ready";
}
const how = transport => (String(transport || "").startsWith("stdio") ? "a program on this PC" : /http|sse/.test(String(transport || "")) ? "a web address" : String(transport || ""));

export function NeyviaMcpBrokerPanel() {
  const [state, setState] = useState("loading");
  const [snapshot, setSnapshot] = useState(null);
  const [selectedServer, setSelectedServer] = useState("");
  const [query, setQuery] = useState("");
  const [tools, setTools] = useState([]);
  const [selectedName, setSelectedName] = useState("");
  const [selectedTool, setSelectedTool] = useState(null);
  const [values, setValues] = useState({});
  const [extraArguments, setExtraArguments] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [receipt, setReceipt] = useState(null);
  const [error, setError] = useState("");

  const loadSnapshot = async () => {
    setState("loading");
    setError("");
    try {
      const data = await callNx("get_mcp_broker_snapshot_command");
      const servers = asList(data.servers);
      setSnapshot(data);
      setSelectedServer(current =>
        servers.some(item => item.name === current) ? current : servers[0]?.name || "",
      );
      setState("ready");
    } catch (nextError) {
      setState("unavailable");
      setError(nextError instanceof Error ? nextError.message : "The servers could not be read");
    }
  };

  useEffect(() => {
    void loadSnapshot();
  }, []);

  useEffect(() => {
    setTools([]);
    setSelectedName("");
    setSelectedTool(null);
    setValues({});
    setExtraArguments("");
    setConfirmed(false);
    setReceipt(null);
  }, [selectedServer]);

  useEffect(() => {
    if (!selectedName) {
      setSelectedTool(null);
      return;
    }
    let active = true;
    setError("");
    void callNx("describe_mcp_tool_command", { name: selectedName })
      .then(tool => {
        if (!active) return;
        setSelectedTool(tool);
        setValues({});
        setExtraArguments("");
        setConfirmed(false);
        setReceipt(null);
      })
      .catch(nextError => {
        if (active) setError(nextError instanceof Error ? nextError.message : "This tool could not be read");
      });
    return () => {
      active = false;
    };
  }, [selectedName]);

  const servers = asList(snapshot?.servers);
  const server = servers.find(item => item.name === selectedServer) || null;
  const inputSchema = asSchemaRecord(selectedTool?.inputSchema);
  const properties = schemaArgumentProperties(inputSchema);
  const required = schemaRequiredArguments(inputSchema);

  const searchTools = async event => {
    event.preventDefault();
    if (!selectedServer) return;
    setState("searching");
    setError("");
    setReceipt(null);
    try {
      const result = await callNx("search_mcp_tools_command", {
        query,
        server: selectedServer,
        limit: 20,
      });
      const rows = asList(result.tools);
      setTools(rows);
      setSelectedName(rows[0]?.qualifiedName || "");
      setState("ready");
    } catch (nextError) {
      setState("ready");
      setError(nextError instanceof Error ? nextError.message : "The server did not answer");
    }
  };

  const execute = async event => {
    event.preventDefault();
    setError("");
    setReceipt(null);
    try {
      const argumentsPayload = buildSchemaArguments(inputSchema, values, extraArguments);
      setState("executing");
      const result = await callNx("call_mcp_tool_command", {
        name: selectedTool.qualifiedName,
        arguments: argumentsPayload,
        approved: confirmed,
      });
      setReceipt(result);
      setConfirmed(false);
      setState("ready");
    } catch (nextError) {
      setState("ready");
      setError(nextError instanceof Error ? nextError.message : "The tool could not run");
    }
  };

  const searching = state === "searching";
  return (
    <section className="nx-desk-group" data-neyvia-mcp-broker="true">
      <Problem text={state === "unavailable" ? "" : error} />
      {state === "unavailable" ? <Loading what="the servers" error={error} reload={() => void loadSnapshot()} />
        : !servers.length ? (state === "loading" ? <Loading what="the servers" />
          : <Empty icon={Server} title="No tool server set up yet" line="Ask a chat to add one, and its tools show here." />)
          : <>
            <Section title="Servers" count={servers.length}>
              {servers.map(item => <Row key={item.name} title={item.name} line={how(item.transport)} meta={standing(item)} current={selectedServer === item.name}
                tone={item.callable ? "" : "needs"} onOpen={() => setSelectedServer(item.name)} />)}
            </Section>

            {server ? <Section title={`What ${server.name} can do`}>
              <form className="nx-desk-add" role="search" onSubmit={searchTools}>
                <Find value={query} onChange={setQuery} label={`Find a tool on ${server.name}`} />
                <Button type="submit" variant={tools.length ? "outline" : "primary"} loading={searching} disabled={searching}>{query.trim() ? "Find it" : "Show its tools"}</Button>
                {!tools.length ? <p className="nx-desk-muted">{state === "ready" && receipt === null && query.trim() ? "Nothing found yet. " : ""}This starts the server if it is not running.</p> : null}
              </form>
              {tools.map(tool => <Row key={tool.qualifiedName} title={tool.name} line={tool.description || ""} meta={tool.requiresApproval ? "changes things" : "only reads"}
                current={selectedName === tool.qualifiedName} onOpen={() => setSelectedName(tool.qualifiedName)} />)}
            </Section> : null}

            {selectedTool ? <Section title={selectedTool.name}>
              <form className="nx-desk-form" onSubmit={execute}>
                {selectedTool.description ? <p className="nx-desk-copy">{selectedTool.description}</p> : null}
                {!selectedTool.available ? <p className="nx-desk-muted">The server is not answering for this tool right now.</p> : null}
                <ToolFields properties={properties} required={required} values={values} onChange={setValues} extra={extraArguments} onExtra={setExtraArguments} />
                <label className="nx-desk-check">
                  <input checked={confirmed} onChange={event => setConfirmed(event.target.checked)} type="checkbox" />
                  <span>Allow it this once{selectedTool.requiresApproval ? ". It can change things" : ""}</span>
                </label>
                <div><Button type="submit" variant="primary" loading={state === "executing"} disabled={!selectedTool.available || !confirmed || state === "executing"}>Run it once</Button></div>
              </form>
              <ToolAnswer answer={receipt} line={receipt?.ok ? "The tool ran, and the result is saved." : String(receipt?.error || receipt?.status || "").replace(/_/g, " ")} />
            </Section> : null}

            {server ? <Fold label={`About ${server.name}`}>
              <Facts rows={[["Sign-in", String(server.authState || "").replace(/_/g, " ")], ["Reached as", how(server.transport)], ["Tools known", server.toolCountCached ?? "not read yet"],
                ["Own settings", server.hasEnvironment ? "yes, kept hidden" : "none"], ["Notes", asList(server.notes).join(" ")]]} />
            </Fold> : null}
          </>}
    </section>
  );
}

/** The same, as a window of its own. */
export function NeyviaMcpBrokerScreen() {
  const [turn, setTurn] = useState(0);
  return (
    <AppFrame label="MCP servers" menu={<Menu items={[{ id: "refresh", label: "Read it again", icon: RefreshCw, onSelect: () => setTurn(value => value + 1) }]} />}>
      <div className="nx-desk-page"><NeyviaMcpBrokerPanel key={turn} /></div>
    </AppFrame>
  );
}
