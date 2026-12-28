import assert from "node:assert/strict"; import test from "node:test";
import { clampPage, itemRect, searchTexts, stepZoom } from "./nxPdfModel.js";
test("pdf geometry, search, zoom steps and page clamping", () => {
  const item = { str: "Hello manual world", transform: [12, 0, 0, 12, 100, 700], width: 180, height: 12 };
  const [x1, , x2] = itemRect(item, 6, 6);
  assert.equal(Math.round(x1), 160); assert.equal(Math.round(x2), 220);
  const hits = searchTexts([{ page: 2, items: [item, { ...item, str: "MANUAL again manual" }] }], "manual");
  assert.equal(hits.length, 3); assert.equal(hits[0].page, 2);
  assert.equal(stepZoom(1, 1), 1.25); assert.equal(stepZoom(1, -1), 0.8); assert.equal(stepZoom(3, 1), 3);
  assert.equal(clampPage(9, 3), 3); assert.equal(clampPage(0, 3), 1);
});
