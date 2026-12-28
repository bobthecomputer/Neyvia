import assert from "node:assert/strict";
import test from "node:test";
import { chatMoved, chatOwner } from "./nxChatMovedModel.js";
const chat = (extra, caps) => ({ id: "x", app: "codex", status: "idle", live_owner: "app", capabilities: { continue_session: false, ...caps }, ...extra });

test("says nothing while the chat is here", () => {
  for (const session of [null, chat({ live_owner: null }), chat({ live_owner: "neyvia" }), chat({}, { continue_session: true })]) assert.equal(chatMoved(session, "Codex"), null);
});
test("an idle chat can return even when messages can be relayed, with warning about closing Codex", () => {
  const moved = chatMoved(chat({}, { message_owner: true }), "Codex");
  assert.equal(moved?.canBringBack, true);
  assert.match(moved.text, /send/i);
  assert.match(moved.text, /closes/i);
});
test("a busy app cannot be asked to quit, even with an outdated idle reason", () => {
  for (const status of ["working", "waiting_approval", "waiting_input"]) {
    assert.equal(chatMoved(chat({ status }, { reason: "This chat is open in the Codex app." }), "Codex").canBringBack, false);
  }
});
test("offers the button only for the Codex app", () => {
  assert.equal(chatMoved(chat(), "Codex").canBringBack, true);
  assert.match(chatMoved(chat(), "Codex").text, /moved to the Codex app/);
  assert.match(chatMoved(chat({ status: "working" }), "Codex").text, /working on it/);
  assert.equal(chatMoved(chat({ live_owner: "cli" }), "Codex").canBringBack, false);
  assert.equal(chatMoved(chat({}, { reclaim: false }), "Codex").canBringBack, false);
  assert.equal(chatMoved(chat({ app: "claude-code" }), "Claude").canBringBack, false);
});
test("a chat Neyvia stopped is still the Codex app's when only the reason says so", () => {
  const stopped = chat({ live_owner: null }, { reason: "This chat is open in the Codex app. Close it there to continue here." });
  assert.equal(chatOwner(stopped), "app");
  assert.equal(chatMoved(stopped, "Codex").canBringBack, true);
  assert.equal(chatOwner(chat({ live_owner: null })), null);
  assert.equal(chatOwner(chat({ live_owner: "neyvia" }, { reason: "This chat is open in the Codex app" })), "neyvia");
  assert.equal(chatOwner(null), null);
});
