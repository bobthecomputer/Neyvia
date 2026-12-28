// The longest busy stretch of a Chrome CPU profile (no idle sample inside it), with where its time went by original
// source (self and inclusive). node scripts/feel2_profile_window.mjs <run.cpuprofile> <dist folder> [top]
import { readFileSync, existsSync } from "node:fs";
import { join, basename } from "node:path";
import { TraceMap, originalPositionFor } from "@jridgewell/trace-mapping";

const [file, dist, top = "25"] = process.argv.slice(2);
const profile = JSON.parse(readFileSync(file, "utf8"));
const byId = new Map(profile.nodes.map(node => [node.id, node]));
const parent = new Map();
for (const node of profile.nodes) for (const child of node.children || []) parent.set(child, node.id);
const maps = new Map();
const mapFor = url => {
  const name = basename(String(url).split("?")[0]);
  if (!name.endsWith(".js")) return null;
  if (!maps.has(name)) {
    const path = join(dist, "assets", name + ".map");
    maps.set(name, existsSync(path) ? new TraceMap(readFileSync(path, "utf8")) : null);
  }
  return maps.get(name);
};
const label = id => {
  const frame = byId.get(id)?.callFrame || {};
  let where = frame.url ? basename(frame.url) : `(${frame.functionName || "program"})`;
  let name = frame.functionName || "(anonymous)";
  const map = frame.url ? mapFor(frame.url) : null;
  if (map && frame.lineNumber >= 0) {
    const at = originalPositionFor(map, { line: frame.lineNumber + 1, column: frame.columnNumber });
    if (at.source) { where = `${at.source.replace(/^.*?(src|node_modules)[\/]/, "$1/")}:${at.line}`; name = at.name || name; }
  }
  return `${name}  ${where}`;
};
const idle = id => byId.get(id)?.callFrame?.functionName === "(idle)";
// Sample times (ms from profile start).
const times = [];
let t = 0;
profile.samples.forEach((_, index) => { t += (profile.timeDeltas[index] || 0) / 1000; times.push(t); });
let best = [0, 0], start = null;
profile.samples.forEach((id, index) => {
  if (idle(id)) { if (start !== null && times[index] - times[start] > times[best[1]] - times[best[0]]) best = [start, index]; start = null; }
  else if (start === null) start = index;
});
const [from, to] = best;
const self = new Map(), inclusive = new Map();
for (let index = from; index < to; index += 1) {
  const ms = (profile.timeDeltas[index + 1] || 0) / 1000;
  const id = profile.samples[index];
  self.set(label(id), (self.get(label(id)) || 0) + ms);
  const seen = new Set();
  for (let at = id; at !== undefined; at = parent.get(at)) {
    const key = label(at);
    if (seen.has(key)) continue;
    seen.add(key);
    inclusive.set(key, (inclusive.get(key) || 0) + ms);
  }
}
const rank = values => [...values.entries()].sort((a, b) => b[1] - a[1]).slice(0, Number(top)).map(([key, ms]) => ({ ms: Math.round(ms), key }));
console.log(JSON.stringify({ windowStartMs: Math.round(times[from]), windowMs: Math.round(times[to] - times[from]), self: rank(self), inclusive: rank(inclusive) }, null, 1));
