// Where a Chrome CPU profile of the built app spent its time, by original source file and function (via the
// build's source maps). node scripts/feel2_profile_map.mjs <run.cpuprofile> <dist folder> [top]
import { readFileSync, existsSync } from "node:fs";
import { join, basename } from "node:path";
import { TraceMap, originalPositionFor } from "@jridgewell/trace-mapping";

const [file, dist, top = "30"] = process.argv.slice(2);
const profile = JSON.parse(readFileSync(file, "utf8"));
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
const byId = new Map(profile.nodes.map(node => [node.id, node]));
const self = new Map();
const deltas = profile.timeDeltas || [];
profile.samples.forEach((id, index) => self.set(id, (self.get(id) || 0) + (deltas[index] || 0) / 1000));
const totals = new Map();
for (const [id, ms] of self) {
  const frame = byId.get(id)?.callFrame || {};
  let where = frame.url ? basename(frame.url) : `(${frame.functionName || "program"})`;
  let name = frame.functionName || "(anonymous)";
  const map = frame.url ? mapFor(frame.url) : null;
  if (map && frame.lineNumber >= 0) {
    const at = originalPositionFor(map, { line: frame.lineNumber + 1, column: frame.columnNumber });
    if (at.source) { where = `${at.source.replace(/^.*?(src|node_modules)[\/]/, "$1/")}:${at.line}`; name = at.name || name; }
  }
  const key = `${name}  ${where}`;
  totals.set(key, (totals.get(key) || 0) + ms);
}
const total = [...totals.values()].reduce((a, b) => a + b, 0);
const rows = [...totals.entries()].sort((a, b) => b[1] - a[1]).slice(0, Number(top));
console.log(JSON.stringify({ totalMs: Math.round(total), top: rows.map(([key, ms]) => ({ ms: Math.round(ms), key })) }, null, 1));
