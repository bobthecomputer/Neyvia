import assert from "node:assert/strict";
import test from "node:test";

import { OWNER_WORDS, guestSnapshot, installOwnerMemory, ownsThisPc, requestKey, takeForGuest } from "./nxOwner.js";

const OWNER_ONLY = "Only the PC owner's Neyvia account can run agents or change files on this PC.";
const settle = async () => { for (let i = 0; i < 20; i += 1) await new Promise(resolve => setImmediate(resolve)); };

test("another person's account asks a refused thing once a minute, the owner's asks as always", async () => {
  let owner = false, clock = 0;
  const calls = [];
  const answer = (status, body) => new Response(JSON.stringify(body), { status });
  const w = { location: { href: "http://pc.test/control", origin: "http://pc.test" }, fetch: async (url, init) => {
    const command = JSON.parse(init?.body || "{}").command || String(url); calls.push(command);
    if (command === "accounts_list_command") return answer(200, { ok: true, data: { isOwner: owner } });
    if (command === "connected_sessions_list_command" || String(url).includes("/auth/")) return answer(200, { ok: true });
    return owner ? answer(200, { ok: true }) : command === "/api/ui/app-state" ? answer(403, { ok: false, error: "The PC owner's account is required" }) : answer(403, { ok: false, code: "owner_required", error: OWNER_ONLY });
  } };
  installOwnerMemory(w, () => clock);
  const backend = command => w.fetch("/api/backend", { method: "POST", body: JSON.stringify({ command, payload: {} }) });
  const count = name => calls.filter(call => call === name).length;

  assert.equal((await backend("sidebar_state_command")).status, 403);
  await settle();
  assert.equal(guestSnapshot(), true);
  for (let i = 0; i < 5; i += 1) { const again = await backend("sidebar_state_command"); assert.equal(again.status, 403); assert.equal((await again.json()).error, OWNER_WORDS); }
  assert.equal(count("sidebar_state_command"), 1);
  assert.equal((await (await w.fetch("/api/ui/app-state", { method: "POST" })).json()).code, "owner_required"); // the service leaves the code out here
  await w.fetch("/api/ui/app-state", { method: "POST" });
  assert.equal(count("/api/ui/app-state"), 1);
  await backend("connected_sessions_list_command"); await backend("connected_sessions_list_command");
  assert.equal(count("connected_sessions_list_command"), 2, "what it may read is always asked");
  await backend("connected_session_send_command"); await backend("connected_session_send_command");
  assert.equal(count("connected_session_send_command"), 2, "one chat's refusal says nothing about another chat");
  clock = 61000;
  await backend("sidebar_state_command");
  assert.equal(count("sidebar_state_command"), 2);

  owner = true;
  await w.fetch("/api/auth/login", { method: "POST" });
  assert.equal(guestSnapshot(), false);
  assert.equal((await backend("sidebar_state_command")).status, 200);
});

test("the owner keeps the service's own words when one thing is refused", async () => {
  const said = "Only the PC owner may acknowledge the pane";
  const w = { location: { href: "http://pc.test/", origin: "http://pc.test" }, fetch: async (url, init) => JSON.parse(init?.body || "{}").command === "accounts_list_command"
    ? new Response(JSON.stringify({ ok: true, data: { isOwner: true } })) : new Response(JSON.stringify({ ok: false, code: "owner_required", error: said }), { status: 403 }) };
  installOwnerMemory(w, () => 0);
  assert.equal((await (await w.fetch("/api/ui/browser", { method: "POST" })).json()).error, said);
  assert.equal(guestSnapshot(), false);
});

test("a refusal that is not about the account is left alone", () => {
  assert.equal(requestKey("/api/backend", { body: '{"command":"connected_session_read_command"}' }), "");
  assert.equal(requestKey("/api/backend", { body: '{"command":"connected_network_chats_command"}' }), "connected_network_chats_command");
  assert.equal(requestKey("/api/ui/attention"), "GET /api/ui/attention");
});

test("the first account on the PC is its owner, anyone else reads; the PC has the last word", async () => {
  const people = [{ username: "Ana" }, { username: "ben" }];
  assert.equal(ownsThisPc({ username: "ana" }, people), true);
  assert.equal(ownsThisPc({ username: "ben" }, people), false);
  // Nothing is taken away while it is not known who is who.
  for (const [user, hints] of [[null, people], [{ username: "ben" }, []], [{ username: "ben" }, undefined]]) assert.equal(ownsThisPc(user, hints), true);

  let owner = false;
  const w = { location: { href: "http://pc.test/", origin: "http://pc.test" }, fetch: async () => new Response(JSON.stringify({ ok: true, data: { isOwner: owner } }), { status: 200 }) };
  installOwnerMemory(w, () => 0);
  takeForGuest(); assert.equal(guestSnapshot(), true);
  await settle(); assert.equal(guestSnapshot(), true);
  await w.fetch("/api/auth/login", { method: "POST" }); assert.equal(guestSnapshot(), false);
  owner = true;
  takeForGuest(); await settle(); assert.equal(guestSnapshot(), false);
});
