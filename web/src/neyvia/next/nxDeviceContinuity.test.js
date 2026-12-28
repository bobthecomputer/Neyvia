import test from "node:test";
import assert from "node:assert/strict";
import { RETRY_MS, deviceName, deviceRequest, forgetPending } from "./nxDeviceContinuity.js";

const SAFARI = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Safari/605.1.15";

test("an iPad that says it is a Mac is still named an iPad", () => {
  assert.equal(deviceName({ platform: "MacIntel", userAgent: SAFARI, maxTouchPoints: 5 }), "My iPad");
  assert.equal(deviceName({ platform: "MacIntel", userAgent: SAFARI, maxTouchPoints: 0 }), "My Mac");
  assert.equal(deviceName({ platform: "iPhone", userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X)", maxTouchPoints: 5 }), "My phone");
  assert.equal(deviceName({ platform: "Win32", userAgent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", maxTouchPoints: 10 }), "My PC");
});

// A PC that knows its request ids: the same id gets the old answer and does nothing (connected_device_bridge.once).
function pc() {
  const done = new Map(), did = [];
  let lose = false;
  return { did, loseNext: () => { lose = true; }, invoke: async (command, payload) => {
    if (command === "connected_network_chats_command") return { continuityProtocol: 1, ownership: { epoch: 1 } };
    const id = payload.deviceControl.requestId, before = done.get(id);
    if (!before) { did.push(payload.message || payload.action); done.set(id, { ok: true, id: payload.requestId || "" }); }
    if (lose) { lose = false; throw Object.assign(new Error("The PC service can't be reached."), { code: "network" }); }
    return before ? { ...before, replayed: true } : done.get(id);
  } };
}
const send = (service, message, requestId = "r-" + Math.random()) => deviceRequest("connected_session_send_command", { id: "chat", message, requestId, options: {} }, service.invoke);
const push = service => deviceRequest("connected_session_git_action_command", { id: "chat", action: "push", confirm: true }, service.invoke);

test("pressing again after a lost answer does nothing twice", async () => {
  const service = pc();
  service.loseNext();
  await assert.rejects(send(service, "continue"));
  assert.equal((await send(service, "continue")).replayed, true);
  assert.deepEqual(service.did, ["continue"]);
});

test("after a lost answer the same words later are a new message: another one went first, or the chat showed it", async () => {
  const service = pc();
  service.loseNext(); await assert.rejects(send(service, "yes"));
  await send(service, "and the prices too");
  assert.equal((await send(service, "yes")).replayed, undefined);
  service.loseNext(); await assert.rejects(send(service, "go on"));
  forgetPending(["other chat"]);
  forgetPending(["chat"]);
  assert.equal((await send(service, "go on")).replayed, undefined);
  assert.deepEqual(service.did, ["yes", "and the prices too", "yes", "go on", "go on"]);
});

test("a push after the state was read again, or some minutes later, really pushes", async t => {
  const service = pc();
  service.loseNext(); await assert.rejects(push(service));
  forgetPending(["chat"], "connected_session_git_action_command");
  await push(service);
  service.loseNext(); await assert.rejects(push(service));
  const now = Date.now();
  t.mock.method(Date, "now", () => now + RETRY_MS + 1);
  assert.equal((await push(service)).replayed, undefined);
  assert.equal(service.did.length, 4);
});
