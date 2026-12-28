import assert from "node:assert/strict";
import test from "node:test";

import { bootPage, savedWords } from "./nxThreadCache.js";

test("the opening screen gets an answer's words without its marks, tables and code", () => {
  const answer = "## What I found\n\nThe step is **50 metres**, see [the notes](https://example.org/a) and `tide.py`.\n\n| Port | High |\n|---|---|\n| Brest | 7.1 |\n\n- one\n- [x] two\n\n```python\nprint('**no**')\n```\n\n---\n> kept *this* too";
  assert.equal(savedWords(answer), "What I found\n\nThe step is 50 metres, see the notes and tide.py.\n\n• one\n• two\n\nkept this too");
  assert.equal(savedWords("5 * 3 * 2 and snake_case_name stay"), "5 * 3 * 2 and snake_case_name stay");
  assert.equal(savedWords("Before\n```js\nlet cut = 1;"), "Before");
  assert.equal(savedWords("At time $t$ it is $h = \\frac{a}{b}$.\n\n$$\nx^2\n$$\n\nIt costs $5 or $10."), "At time t it is (formula).\n\nIt costs $5 or $10.");
});

test("it carries who answered, the last four messages, and nothing that is only code", () => {
  const said = (kind, text, extra) => ({ kind, data: { text, ...extra } });
  const page = bootPage([said("user", "old"), said("user", "Why?"), said("assistant", "```\nx\n```"), said("tool", "ran"), said("assistant", "Because."), said("user", "Go on"), said("notice", "n")], "Codex");
  assert.deepEqual(page, { agent: "Codex", items: [{ kind: "user", text: "Why?" }, { kind: "assistant", text: "Because." }, { kind: "user", text: "Go on" }] });
  const long = bootPage([said("assistant", `${"word ".repeat(900)}end`)]).items[0].text;
  assert.ok(long.length <= 3002 && long.startsWith("… word") && long.endsWith("end"));
});
