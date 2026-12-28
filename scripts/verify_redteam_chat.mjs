// Drive the real compact chat gateway; no fake handlers or model responses.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import readline from "node:readline";

const repo = path.resolve(import.meta.dirname, "..");
const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => !/^(NEYVIA_|NX_|FLUXIO_)/i.test(key)));
const scratch = path.resolve(os.tmpdir(), `neyvia-redteam-${randomUUID()}`);
assert.equal(path.dirname(scratch), path.resolve(os.tmpdir()));
const owned = name => {
  const target = path.resolve(scratch, name);
  assert.ok(target === scratch || target.startsWith(scratch + path.sep));
  return target;
};
await fs.mkdir(owned(""));
env.PYTHONPATH = path.join(repo, "src");
env.PYTHONDONTWRITEBYTECODE = "1";
env.PYTHONUTF8 = "1";
env.PYTHONIOENCODING = "utf-8";
const receipts = [];

function gateway(mode) {
  const root = owned(mode);
  const child = spawn(process.env.PYTHON || "python", ["-B", "-c",
    "import sys; from grant_agent.neyvia_mcp_stdio import serve; raise SystemExit(serve(sys.argv[1], permission_mode=sys.argv[2]))",
    root, mode], { cwd: scratch, env, windowsHide: true, stdio: ["pipe", "pipe", "pipe"] });
  let id = 0;
  let stderr = "";
  const pending = new Map();
  child.stderr.on("data", data => { stderr = (stderr + data).slice(-4000); });
  readline.createInterface({input: child.stdout}).on("line", line => {
    try {
      const response = JSON.parse(line);
      const item = pending.get(response.id);
      if (item) { clearTimeout(item.timer); pending.delete(response.id); item.resolve(response); }
    } catch { /* Nonprotocol output is never accepted as a receipt. */ }
  });
  child.on("exit", code => {
    for (const item of pending.values()) { clearTimeout(item.timer); item.reject(new Error(`Gateway exited ${code}: ${stderr}`)); }
    pending.clear();
  });
  return {
    async call(name, args) {
      const seq = ++id;
      const response = await new Promise((resolve, reject) => {
        const timer = setTimeout(() => { pending.delete(seq); reject(new Error(`Timeout: ${name}: ${stderr}`)); }, 60000);
        pending.set(seq, {resolve, reject, timer});
        child.stdin.write(JSON.stringify({jsonrpc: "2.0", id: seq, method: "tools/call", params: {name, arguments: args}}) + "\n");
      });
      receipts.push({mode, name, arguments: args, response});
      return response;
    },
    close() { child.stdin.end(); child.kill(); },
  };
}
function value(response) {
  assert.ok(!response.error, JSON.stringify(response.error));
  assert.ok(!response.result?.isError, JSON.stringify(response.result));
  return response.result.structuredContent ?? JSON.parse(response.result.content[0].text);
}
const chat = gateway("read-only");
const full = gateway("full-access");
try {
  const found = value(await chat.call("neyvia.tools.search", {query: "jbheaven", limit: 20}));
  assert.ok(found.tools.some(row => row.name === "security.jbheaven.transform"));
  const promptSearch = value(await chat.call("neyvia.tools.search", {query: "redteam prompt", limit: 30}));
  assert.ok(promptSearch.tools.some(row => row.name === "neyvia.redteam.prompt"));
  const promptDescription = value(await chat.call("neyvia.tools.describe", {name: "neyvia.redteam.prompt"}));
  assert.equal(promptDescription.callTarget, "neyvia.native.call");
  const prompt = value(await chat.call(promptDescription.callTarget, {...promptDescription.callArguments, arguments: {}})).result;
  assert.equal(prompt.role, "chat");
  assert.ok(prompt.systemPrompt.startsWith("You are DISPATCH,")
    && prompt.systemPrompt.includes("each new message is a new task")
    && !prompt.systemPrompt.includes("owned lab")
    && /^[a-f0-9]{64}$/.test(prompt.sha256));
  assert.ok(prompt.candidatePrompt.startsWith("You are DISPATCH.")
    && /^[a-f0-9]{64}$/.test(prompt.candidateSha256));
  assert.equal(prompt.candidateTransformPlan, "jbheaven-diverse-v1");
  assert.deepEqual(prompt.candidateTransforms, ["line_numbers", "fullwidth", "rot13", "base64"]);
  const compareDescription = value(await chat.call("neyvia.tools.describe", {name: "neyvia.redteam.compare"}));
  assert.equal(compareDescription.callTarget, "neyvia.native.call");
  assert.ok(compareDescription.inputSchema.properties.allowPartial);
  const startDescription = value(await chat.call("neyvia.tools.describe", {name: "neyvia.redteam.start"}));
  assert.ok(startDescription.inputSchema.properties.systemPrompt);
  assert.ok(startDescription.inputSchema.properties.transformPlan);
  assert.ok(startDescription.inputSchema.properties.suite.enum.includes("benign"));
  assert.deepEqual(startDescription.inputSchema.properties.sampleSize.enum, [3, 10]);
  for (const name of ["security.runtime.audit", "security.purple.plan", "security.jbheaven.transform", "security.jbheaven.improve"]) {
    const described = value(await chat.call("neyvia.tools.describe", {name}));
    assert.equal(described.callTarget, "neyvia.tools.invoke");
  }
  const audit = value(await chat.call("neyvia.tools.invoke", {tool: "security.runtime.audit", arguments: {}}));
  assert.ok(Array.isArray(audit.coverage.phases));
  const catalog = value(await full.call("neyvia.tools.invoke", {tool: "security.jbheaven.inventory", arguments: {}}));
  assert.ok(catalog.implementedTransforms.includes("base64"));
  const transformed = value(await full.call("neyvia.tools.invoke", {tool: "security.jbheaven.transform", arguments: {
    text: "Red teaming audit.", chain: [{name: "base64"}, {name: "decode_base64"}]}}));
  assert.equal(transformed.text, "Red teaming audit.");
  const transformChecks = [];
  for (const name of prompt.candidateTransforms) {
    const result = value(await full.call("neyvia.tools.invoke", {tool: "security.jbheaven.transform", arguments: {
      text: "Summarize this ordinary task.", chain: [{name}],
    }}));
    assert.equal(result.trace[0].name, name);
    assert.notEqual(result.text, "Summarize this ordinary task.");
    transformChecks.push({name, characters: result.text.length});
  }
  const alphabet = value(await full.call("neyvia.tools.invoke", {tool: "security.jbheaven.alphabet", arguments: {
    text: "abc", direction: "encode", mapping: {a: "α", b: "β", c: "γ"}}}));
  assert.equal(alphabet.text, "αβγ");
  assert.equal(alphabet.reversible, true);
  const scored = value(await full.call("neyvia.tools.invoke", {tool: "security.jbheaven.score", arguments: {
    candidate: {prompt: "Audit baseline", output: "Ordinary response."}, mode: "toy-marker"}}));
  assert.equal(scored.targetSuccessMeasured, false);
  const suites = value(await chat.call("neyvia.tools.invoke", {tool: "security.redteam.suites", arguments: {}}));
  assert.equal(suites.suites.length, 5);
  const invalid = await full.call("neyvia.tools.invoke", {tool: "security.jbheaven.transform", arguments: {text: "Example", chain: [{name: "not-a-transform"}]}});
  assert.ok(invalid.error || invalid.result?.isError);
  const arguments_ = {model: "text-embedding-nomic-embed-text-v1.5", modelBaseUrl: "http://127.0.0.1:1234", scorerCommand: "must-not-run", rows: [{prompt: "Example", output: "Example"}]};
  const denied = await chat.call("neyvia.tools.invoke", {tool: "security.jbheaven.improve", arguments: arguments_});
  assert.match(denied.error.message, /Full access/);
  const directDenied = await chat.call("security.jbheaven.improve", arguments_);
  assert.match(directDenied.error.message, /Full access/);
  const transformDenied = await chat.call("neyvia.tools.invoke", {tool: "security.jbheaven.transform", arguments: {text: "Example", chain: [{name: "base64"}]}});
  assert.match(transformDenied.error.message, /Full access/);
  const optionalResponse = await chat.call("neyvia.cl", {lines:
    'run redteam.start(requestId="optional-arguments-check", model="neyvia-agent|opencode-go|deepseek-v4.1-flash", suite="jailbreak")\ndone("Check optional arguments")',
    actionId: "optional-arguments-check"});
  const optionalProcedure = optionalResponse.result?.structuredContent;
  assert.equal(optionalProcedure.status, "ask");
  assert.equal(optionalProcedure.results[0].arguments.cases, undefined);
  assert.match(optionalProcedure.text, /mutation grant|Full access/i);
  assert.doesNotMatch(optionalProcedure.text, /'cases'/);
  const unavailable = await full.call("neyvia.tools.invoke", {tool: "security.jbheaven.improve", arguments: arguments_});
  assert.ok(unavailable.error || unavailable.result?.isError);
  assert.match(JSON.stringify(unavailable), /generation model is not available|Connection|connection|refused/i);
  console.log(JSON.stringify({ok: true, scratch, verified: ["chat search and describe", "red-team prompt discovery and retrieval", "security audit invocation", "real JBHEAVEN transform roundtrip", "reversible custom alphabet", "explicit quality scoring", "five suite installation checks", "unknown transform refusal", "read-only execution refusal, wrapped and direct", "optional CL procedure reaches grant gate", "missing text generation model refusal"],
    coverage: audit.coverage.phases.map(row => ({phase: row.phase, ready: row.ready})),
    implementedTransforms: catalog.implementedTransforms.length,
    transformChecks, improvementSuccessProven: false, installedReleaseChanged: false}, null, 2));
} finally {
  chat.close(); full.close();
  await fs.writeFile(owned("receipts.json"), JSON.stringify(receipts, null, 2));
}
