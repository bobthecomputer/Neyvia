import assert from "node:assert/strict";
import test from "node:test";
import { nameProblem, rowWords, takenAnswer, typedFolder } from "./nxFilesModel.js";

const HERE = [{ kind: "folder", name: "Leases", path: "/Users/you/Documents/Leases" }, { kind: "file", name: "prices.txt", path: "/Users/you/Documents/prices.txt" }];

test("a name is checked before anything is sent", () => {
  assert.match(nameProblem("prices: autumn.txt", HERE), /can't contain/);
  assert.equal(nameProblem("leases", HERE), "There is already something called “leases” here.");
  assert.equal(nameProblem("Prices.txt", HERE, "prices.txt"), "");
  assert.equal(nameProblem("autumn.txt", HERE), "");
});
test("the service's own answer names what is in the way", () => {
  assert.equal(takenAnswer(new Error("terrace lease.pdf already exists there")), "There is already something called “terrace lease.pdf” here.");
  assert.equal(takenAnswer("Leases already exists"), "There is already something called “Leases” here.");
  assert.equal(takenAnswer("The destination folder does not exist"), "");
});
test("a plain name is a folder in the one on screen", () => {
  assert.equal(typedFolder("leases", "/Users/you/Documents", HERE).path, "/Users/you/Documents/Leases");
  assert.equal(typedFolder("Old", "/Users/you/Documents", HERE).path, "/Users/you/Documents/Old");
  assert.equal(typedFolder("Old", "C:\\Users\\you", []).path, "C:\\Users\\you\\Old");
  for (const full of ["/Users/you/Desktop", "C:\\Work", "\\\\box\\share", "~/Desktop"]) assert.equal(typedFolder(full, "/Users/you", HERE).path, full);
  assert.equal(typedFolder("prices.txt", "/Users/you/Documents", HERE).missing, "There is no folder called “prices.txt” here.");
  assert.equal(typedFolder("  ", "/Users/you", HERE), null);
});
test("a row says whether it is a folder", () => {
  assert.equal(rowWords(HERE[0], "8 min ago"), "Leases, folder, 8 min ago");
  assert.match(rowWords({ ...HERE[1], size: 48 }, "now"), /^prices\.txt, 48 .*, now$/);
});
