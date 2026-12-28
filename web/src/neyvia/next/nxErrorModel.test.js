import assert from "node:assert/strict";
import test from "node:test";

import { ERROR_KINDS, awayNotice, noticeWords, plainSentence, presentError } from "./nxErrorModel.js";
import { plainError } from "../neyviaSourceStoreModel.js";

const kind = error => presentError(error).kind;

test("nothing connected yet reads as a step to take, without the variable's name", () => {
  for (const text of ["RuntimeError: Provider credential is missing from OPENAI_API_KEY. (exit code 1)", "Provider credential is missing from OPENAI_API_KEY.",
    "Anthropic Messages credential is unavailable", "There's no OpenAI API key."]) {
    const view = presentError(text);
    assert.equal(view.kind, "not_connected", text);
    assert.equal(view.title, "Connect an AI first");
    assert.match(view.sentence, /not connected yet/);
    assert.match(view.details, /credential|API key/);
  }
  assert.equal(plainSentence("Provider credential is missing from OPENAI_API_KEY."), "");
});

test("an agent that was never set up is not a lost file", () => {
  const cases = { "Claude Code CLI (`claude`) was not found on PATH.": "Claude Code", "The Codex CLI was not found. Install it (npm i -g @openai/codex), run `codex login`, then try again.": "Codex",
    "Cursor Agent CLI was not found on PATH.": "Cursor", "Hermes CLI was not found on PATH (native or WSL).": "Hermes", "Codex CLI (`codex`) was not found on PATH.": "Codex",
    "Claude Code is not installed on this PC.": "Claude Code", "RuntimeError: Kimi Code CLI (`kimi`) was not found on PATH.": "Kimi Code", "The GitHub CLI (gh) is not installed on this PC.": "GitHub" };
  for (const [text, name] of Object.entries(cases)) {
    const view = presentError(new Error(text));
    assert.equal(view.kind, "not_installed", text);
    assert.equal(view.title, `${name} is not set up yet`);
    assert.doesNotMatch(view.sentence, /PATH|npm|`/);
  }
  // Another program, or a real missing file, keeps its own words.
  assert.equal(kind("The design tools need Node.js 22 or newer on this PC (node was not found on PATH)."), "crash");
  assert.equal(kind("ENOENT: no such file or directory, open 'x'"), "not_found");
  assert.equal(kind("GitHub couldn't find that repository, branch or tag."), "crash");
});

test("a busy provider asks for patience, not for settings", () => {
  for (const text of ['API Error: 529 {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}', "Claude is overloaded right now. Try again in a few minutes.",
    "Selected model is at capacity. Please try a different model."]) assert.equal(kind(text), "busy", text);
  assert.equal(kind(Object.assign(new Error("x"), { status: 529 })), "busy");
  assert.match(presentError("Claude is overloaded right now. Try again in a few minutes.").sentence, /^Claude is overloaded right now/);
  assert.equal(kind({ status: 503, message: "x" }), "unavailable");
  assert.equal(kind("The model is not available"), "unavailable");
});

test("a wrong path is a thing that is not there; a missing model is not", () => {
  for (const text of ["path does not exist: /bin/lss", "The folder does not exist.", "File /tmp/a.txt does not exist"]) assert.equal(kind(text), "not_found", text);
  assert.notEqual(kind("The model gpt-x does not exist or you do not have access to it."), "not_found");
});

test("the kinds that were right stay right", () => {
  const cases = { signed_out: { status: 401, message: "x" }, rate_limit: { status: 429, message: "x" }, quota: "insufficient_quota", permission: { status: 403, message: "x" }, not_found: { status: 404, message: "x" },
    timeout: "The request timed out", offline: "The PC service can't be reached.", invalid: { status: 422, message: "x" }, disk_full: "ENOSPC", interrupted: "Stopped: cancelled", device_control: "ownership_conflict", crash: "boom" };
  for (const [want, error] of Object.entries(cases)) assert.equal(kind(error), want, want);
  for (const name of ERROR_KINDS) assert.equal(presentError({ kind: name, message: "x" }).kind, name);
});

test("what the Apps and mods page says about a failure reaches the person", () => {
  for (const raw of ["Source needs exactly one neyvia.app.json or neyvia.module.json", "Use a GitHub HTTPS git URL", "Source folder is missing", "The app needs a static web entry point", "HTTP Error 404: Not Found",
    "<urlopen error [Errno 8] nodename nor servname provided, or not known>", "HTTP Error 403: rate limit exceeded", "Failed to fetch"]) {
    const { text } = plainError(new Error(raw));
    assert.equal(presentError(text).sentence, text, raw);
  }
  assert.equal(noticeWords("Saved."), "Saved.");
});

test("a missing program is named, a missing file is not taken for one", () => {
  const npm = presentError("[Errno 2] No such file or directory: 'npm'");
  assert.equal(npm.kind, "not_installed");
  assert.equal(npm.sentence, "This needs Node.js, which is not on this PC yet. Install it, then try again.");
  assert.notEqual(npm.action, "Set it up");
  assert.equal(kind("[Errno 2] No such file or directory: '/Users/robin/tides.csv'"), "not_found");
  assert.equal(kind("[Errno 2] No such file or directory: 'tides.csv'"), "not_found");
});

test("Details holds what the PC said, as text", () => {
  assert.equal(presentError({ message: "Let it change files, then run the routine again.", detail: "step 1 needs Workspace access" }).details, "step 1 needs Workspace access");
  assert.equal(presentError({ message: "native.live: x", detail: "y" }).details, "native.live: x\ny");
  assert.equal(kind({ message: "The disk is full now, so nothing was saved.", detail: "y" }), "disk_full");
  assert.match(presentError(Object.assign(new Error("boom"), { code: "x1" })).details, /x1/);
});

test("a press that could not reach the PC says what did not happen and what to do", () => {
  const lost = Object.assign(new Error("The PC service can't be reached."), { code: "network" });
  for (const action of ["send", "steer", "stop", "answer", "typed_answer"]) {
    const notice = awayNotice(lost, action), view = presentError(notice);
    assert.equal(notice.away, true);
    assert.equal(view.kind, "offline");
    assert.equal(view.sentence, notice.message, "its own sentence shows, not the general one");
    assert.match(view.details, /can't be reached/);
  }
  assert.doesNotMatch(awayNotice(lost, "send").message, /not sent/i, "a lost answer is no proof");
  assert.equal(awayNotice(Object.assign(new Error("Busy"), { code: "session_busy" }), "send"), null);
});

test("another person's account is told whose this is, without a way into Settings that would not help", () => {
  for (const said of ["Only the owner of this PC can do that.", "The PC owner's account is required", "Only the PC owner's Neyvia account can run agents or change files on this PC."]) {
    const shown = presentError(said);
    assert.equal(shown.title, "This is for the owner of this PC");
    assert.equal(shown.action, "Copy details");
  }
  assert.notEqual(presentError("Only the PC owner may acknowledge the pane").title, "This is for the owner of this PC");
});
