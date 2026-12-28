import assert from "node:assert/strict";
import test from "node:test";

import { accessRefusal } from "./nxWorkflowModel.js";
import { presentError } from "./nxErrorModel.js";

const refused = (access, need, how) => `This routine has ${access} access (the access chosen for this chat), so it cannot run: step 1 (cut): neyvia.mod.filmcraft.assemble needs ${need} access. ${how}`;

test("a routine refused for its access says what to change, in words a notice shows", () => {
  const cases = [[refused("Read-only", "Workspace", "Switch the chat to Workspace in the composer and run it again."), /can only read$/, "Let it change files, then run the routine again."],
    [refused("Workspace", "Full access".replace(" access", ""), "Switch the chat to Full access in the composer and run it again."), /change files in its folder$/, "Give it full access, then run the routine again."],
    [refused("Read-only", "Workspace", "A scheduled run keeps the access of the chat that scheduled it; schedule it again from a chat with that access."), /can only read$/, "Let it change files, then schedule the routine again."]];
  for (const [text, title, sentence] of cases) {
    const view = accessRefusal(text);
    assert.match(view.title, title);
    assert.equal(view.sentence, sentence);
    assert.equal(presentError({ message: view.sentence, detail: text }).sentence, sentence);
  }
  assert.equal(accessRefusal("The model stopped."), null);
  assert.equal(accessRefusal(""), null);
});
