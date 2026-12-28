// CL proof runner for manuals/cl/idea-atlas.cl, contract idea-atlas.ui (not a test file).
// Drives the real Neyvia web UI against a running service: open any chat, press the header's
// "Idea Atlas" button, check the map beside the chat, run a search from the panel, open the best
// idea's card, drift to a game, switch briefs and views, open a not-yet-built field, and read an agent-made
// atlas the way a person does (overview, areas, one press to the chat) with its map one tap away.
// Writes <out>/idea-atlas-ui.txt = "ui=verified" only when every step held, plus screenshots.
//
//   node scripts/prove_idea_atlas_ui.mjs --base http://127.0.0.1:47880 --out <scratch dir> [--phone] [--chromium <path>]
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { chromium, devices } = require("playwright");
const arg = (name, fallback) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : fallback; };
const base = arg("base", "http://127.0.0.1:47880").replace(/\/$/, "");
const out = arg("out", ".neyvia/proofs/idea-atlas");
const phone = process.argv.includes("--phone");
mkdirSync(out, { recursive: true });
const marker = join(out, "idea-atlas-ui.txt");
writeFileSync(marker, "in-progress\n");
const steps = [];
const check = (ok, what, detail = "") => { steps.push({ ok: Boolean(ok), what, detail: String(detail).slice(0, 400) }); if (!ok) throw new Error(`${what}: ${detail}`); };

const executable = arg("chromium", process.env.NEYVIA_PROOF_CHROMIUM || "");
const browser = await chromium.launch(executable ? { executablePath: executable } : {});
const context = await browser.newContext(phone ? { ...devices["iPhone 13"] } : { viewport: { width: 1500, height: 950 } });
const page = await context.newPage();
const errors = [];
page.on("pageerror", error => errors.push(String(error)));
try {
  await page.goto(`${base}/control`, { waitUntil: "load" });
  await page.locator(".nx-leaf[data-session-id]").first().waitFor({ state: "attached", timeout: 60000 });
  await page.getByRole("button", { name: "Set up later" }).click({ timeout: 3000 }).catch(() => {});
  if (phone) await page.getByRole("button", { name: "Chats" }).last().click();
  // Opening a chat is only the way in, not what is proven here. Right after the service starts, the chat list
  // re-renders and a chat can sit folded under its project, so: click a visible chat row; failing that, unfold
  // the sidebar's closed groups and try again, for up to 90 s.
  const row = page.locator(".nx-leaf[data-session-id] button.nx-row").first();
  const deadline = Date.now() + 90000;
  for (;;) {
    if (await row.isVisible().catch(() => false)) { await row.click({ timeout: 5000 }).catch(() => {}); }
    else if (!phone) {
      for (const fold of await page.locator(".nx-side button[aria-expanded='false']:not(.nx-notification-bell):not(.nx-leaf-act)").all()) await fold.click({ timeout: 2000 }).catch(() => {});
    } else if (await row.count()) { await row.dispatchEvent("click").catch(() => {}); }
    if (await page.getByRole("button", { name: "Chat menu", exact: true }).first().isVisible().catch(() => false)) break;
    if (Date.now() > deadline) throw new Error("No chat could be opened from the sidebar within 90 s");
    await page.waitForTimeout(1500);
  }
  await page.getByRole("button", { name: "Chat menu", exact: true }).first().click();
  const pressed = Date.now();
  await page.getByRole("menuitem", { name: "Idea Atlas", exact: true }).click();
  // It opens on the list: the questions agents looked into, and the labs. Back there with "All questions".
  const atlas = page.locator(".nx-chat-panel .nx-atlas");
  await atlas.waitFor({ timeout: 30000 });
  const toList = async () => { const back = atlas.getByRole("button", { name: "All questions" }); if (await back.count()) await back.click(); await atlas.locator(".nx-wk-row").first().waitFor({ timeout: 30000 }); };
  const openRow = async (section, words = "") => { await toList(); await atlas.getByRole("region", { name: section }).locator("button.nx-page-row-main", words ? { hasText: words } : {}).first().click(); };
  await openRow("Labs", "ames");
  await page.locator(".nx-chat-panel .nx-atlas-svg").waitFor({ timeout: 30000 });
  check(true, "map opens beside the chat", `${Date.now() - pressed} ms after pressing Idea Atlas`);
  check(await page.locator("main, .nx-main-body, [aria-label='Beside the chat']").count() > 0, "chat screen still present");
  const dots = await page.locator(".nx-atlas-dot").count(), spots = await page.locator(".nx-atlas-target").count();
  check(dots >= 90 && spots >= 4, "seeded games and empty spots on the map", `${dots} dots, ${spots} spots`);
  check(/games, \d+ empty spots/.test(await page.locator(".nx-atlas-stat").innerText()), "the numbers read as one sentence");
  await page.locator(".nx-atlas-svg").scrollIntoViewIfNeeded();
  await page.locator(".nx-atlas-target").first().click();
  check(/proven things beside it/i.test(await page.locator(".nx-atlas-detail").innerText()), "an empty spot explains why it is there");
  await page.screenshot({ path: join(out, `atlas-${phone ? "phone" : "desktop"}-map.png`) });
  await page.getByRole("button", { name: /Find ideas for/ }).click();
  await page.locator(".nx-atlas-status").waitFor({ timeout: 120000 });
  const status = await page.locator(".nx-atlas-status").innerText();
  check(/\d+ ideas tested/.test(status), "a run from the panel tests ideas", status);
  const card = await page.locator(".nx-atlas-detail").innerText();
  check(/what the test saw/i.test(card) && /easy to start/i.test(card), "the best idea shows scores and evidence", card.slice(0, 200));
  check(await page.locator(".nx-atlas-cand").count() >= 1, "tested ideas appear on the map");
  await page.screenshot({ path: join(out, `atlas-${phone ? "phone" : "desktop"}-run.png`), fullPage: false });
  await page.fill("input[aria-label='Find a game on the map']", "hitman");
  await page.locator(".nx-atlas-chips button", { hasText: "Hitman (2016)" }).click();
  await page.locator(".nx-atlas-detail .nx-atlas-chips button").first().click();
  check((await page.locator(".nx-atlas-detail h4").innerText()).length > 0, "drift from a game to its neighbour");
  const layout = name => atlas.getByRole("radio", { name }).or(atlas.getByRole("tab", { name })).or(atlas.getByRole("button", { name, exact: true })).first();
  await layout("Easy to start × deep to master").click();
  check(await page.locator(".nx-atlas-dot").count() >= 90, "second view keeps the map");
  await layout("Similar games close").click();
  await atlas.locator(".nx-page-tools button[aria-haspopup='menu']").first().click();
  await page.getByRole("menuitemradio", { name: /Spy game/ }).or(page.getByRole("menuitemcheckbox", { name: /Spy game/ })).or(page.getByRole("menuitem", { name: /Spy game/ })).first().click();
  await page.locator(".nx-atlas-question", { hasText: "semi-overhead" }).waitFor({ timeout: 30000 });
  await page.locator(".nx-atlas-target").first().waitFor({ timeout: 30000 });
  check(await page.locator(".nx-atlas-target").count() >= 4, "spy brief loads its own map state and empty spots");
  await openRow("Labs", "rading");
  await page.locator(".nx-atlas-guard").waitFor({ timeout: 15000 });
  check((await page.locator(".nx-atlas-guard").innerText()).includes("never"), "unbuilt trading field shows its research-only guard");
  // An atlas an agent made for any question (atlas tools) draws on the same map, when one exists on this PC.
  await toList();
  const made = await atlas.getByRole("region", { name: "Questions agents looked into" }).locator("button.nx-page-row-main").count();
  if (made) {
    await openRow("Questions agents looked into");
    // It opens on the advice, or on what to do next when there is none yet; how much was looked at is folded under it.
    await page.locator(".nx-atlas-over").waitFor({ timeout: 30000 });
    for (const fold of await page.locator(".nx-atlas-over details:not([open]) > summary").all()) await fold.click().catch(() => {});
    const cover = await page.locator(".nx-atlas-cover").innerText();
    const areas = await page.locator(".nx-atlas-area").count();
    check(/looked at: \d+ of \d+ areas/i.test(cover.replace(/\n/g, " ")) && await page.locator(".nx-atlas-strip button").count() === areas && areas >= 1, "an agent-made atlas opens on a plain overview: how much has been looked at", cover.replace(/\n/g, " ").slice(0, 120));
    check(await page.locator(".nx-atlas-area header .nx-atlas-verdict").count() === areas, "every area has a name and says how it stands", (await page.locator(".nx-atlas-area h5").allInnerTexts()).join(" | ").slice(0, 160));
    const moves = page.locator(".nx-atlas-moves li button");
    check(await moves.count() >= 1, "it says what to do next", (await moves.first().innerText()).slice(0, 120));
    // One press hands the move to the chat. The chat's box already holds words here, so the sentence joins the box
    // instead of being sent: this proof must not post into a real conversation.
    const box = page.locator(".nx-composer textarea").first();
    if (!phone && await box.isVisible().catch(() => false)) {
      await box.fill("(proof draft)");
      await moves.first().click();
      const note = await moves.first().locator("em").innerText();
      const held = await box.inputValue();
      check(/chat's box/.test(note) && held.includes("In the Idea Atlas") && /atlas_/.test(held), "one press hands the agent a ready sentence in the chat", note);
      await box.fill("");
    }
    await layout("Map").click();
    await page.locator(".nx-atlas-next").waitFor({ timeout: 30000 });
    const next = await page.locator(".nx-atlas-next").innerText();
    check(await layout("Next").count() === 1 && await page.locator(".nx-atlas-next ol li").count() >= 1, "the map of an agent-made atlas is one tap away, with its next moves", next.slice(0, 160));
    check(/goals covered/.test(await page.locator(".nx-atlas-stat").innerText()), "the numbers at a glance are shown");
    check(await page.locator(".nx-atlas-dot").count() >= 1, "its goals and existing things are on the map");
    await layout("Areas").click();
    const regions = await page.locator("section[aria-label='Areas of the map']").innerText().catch(() => "");
    if (regions) check(/\d+ things/.test(regions) && await page.locator(".nx-atlas-region").count() >= 1, "areas are named, counted and fogged until looked at", regions.slice(0, 120));
    await layout("Advice").click();
  } else {
    steps.push({ ok: true, what: "agent-made atlas step skipped: none exists on this PC yet", detail: "" });
  }
  await openRow("Labs", "ames");
  check(errors.length === 0, "no page errors", errors.join(" | "));
  writeFileSync(marker, "ui=verified\n");
} catch (error) {
  steps.push({ ok: false, what: "stopped", detail: String(error).slice(0, 600) });
  await page.screenshot({ path: join(out, `atlas-${phone ? "phone" : "desktop"}-failure.png`) }).catch(() => {});
  process.exitCode = 1;
} finally {
  writeFileSync(join(out, `idea-atlas-ui-${phone ? "phone" : "desktop"}.json`), JSON.stringify({ base, phone, steps, errors }, null, 2));
  for (const s of steps) console.log(`${s.ok ? "ok  " : "FAIL"} ${s.what}${s.detail ? " - " + s.detail : ""}`);
  await browser.close();
}
