import assert from "node:assert/strict";
import test from "node:test";

// A PC that answers when the test says so: every read or save waits in `asked` until it is given its answer.
const asked = [];
let over = false;
const saved = { revision: 1, settings: { theme: "forest", density: "calm", look: { font: "neyvia", textSize: "m", background: { kind: "solid", color: "#13241b", dim: 10 } } } };
const record = look => ({ revision: saved.revision, settings: { ...saved.settings, look: { ...saved.settings.look, ...look } } });
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.fetch = (url, init) => new Promise(resolve => {
  const { command, payload } = JSON.parse(init.body);
  const row = { command, payload, answer: data => resolve(new Response(JSON.stringify({ ok: true, data }), { status: 200, headers: { "content-type": "application/json" } })) };
  if (over) row.answer(record()); else asked.push(row);
});
// A request nobody answers is watched for as long as it is open (nxServiceFetch), which would keep this file running.
test.after(() => { over = true; for (const row of asked.splice(0)) row.answer(record()); });
const next = async command => {
  for (let i = 0; i < 200 && !asked.some(row => row.command === command); i += 1) await new Promise(resolve => setTimeout(resolve, 5));
  const at = asked.findIndex(row => row.command === command);
  assert.ok(at >= 0, `${command} was asked`);
  return asked.splice(at, 1)[0];
};

const { getOs, os } = await import("./nxOsStore.js");
const { holdLook, refreshSettings, saveSettings, startSettings } = await import("./nxSettingsApi.js");
const look = () => { const { font, textSize, background } = getOs().look; return `${font} ${textSize} ${background.dim}`; };
const pick = patch => os.setLook({ ...getOs().look, ...patch });

test("the first read never undoes a look chosen while the PC was answering", async () => {
  const start = startSettings();
  const read = await next("settings_get_command");
  pick({ font: "editorial" });
  read.answer(record());
  await start;
  assert.equal(getOs().look.font, "editorial");
  assert.equal(getOs().prefs.revision, 1);
});

test("the poll's older answer leaves a look alone, whether it changed since or still waits to be saved", async () => {
  const poll = refreshSettings();
  const read = await next("settings_get_command");
  pick({ textSize: "l" });
  read.answer(record());
  await poll;
  assert.equal(getOs().look.textSize, "l");

  const release = holdLook(); // a slider that is still moving, asked about after its last step
  pick({ background: { ...getOs().look.background, dim: 60 } });
  const during = refreshSettings();
  (await next("settings_get_command")).answer(record());
  await during;
  assert.equal(getOs().look.background.dim, 60);
  release();
  const after = refreshSettings();
  (await next("settings_get_command")).answer(record());
  await after;
  assert.equal(look(), "neyvia m 10", "with nothing newer here, the PC's record shows again");
});

test("a save answered late leaves the choices made after it", async () => {
  pick({ font: "editorial" });
  const first = saveSettings({ look: getOs().look });
  const save = await next("settings_update_command");
  pick({ textSize: "l" });
  os.setTheme("night");
  saved.revision = 2;
  save.answer(record({ font: "editorial" }));
  await first;
  assert.equal(look(), "editorial l 10");
  assert.equal(getOs().theme, "night");
  assert.equal(getOs().prefs.settings.look.textSize, "m", "the record still says what the PC holds");
});
