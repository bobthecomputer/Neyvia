#!/usr/bin/env node
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const systemPython = process.platform === "win32" ? "python" : "python3";
// The Python this checkout was installed with has the packages these commands need; the system's own often has none.
const ownPython = path.join(scriptDir, "..", ".venv", ...(process.platform === "win32" ? ["Scripts", "python.exe"] : ["bin", "python"]));
const toolPython = process.env.NEYVIA_APP_PYTHON || (existsSync(ownPython) ? ownPython : systemPython);
if (process.argv[2] === "mods") {
  const result = spawnSync(toolPython, [path.join(scriptDir, "run_grant_agent_cli.py"), ...process.argv.slice(2)], { stdio: "inherit" });
  if (result.error) console.error(result.error.message);
  process.exit(result.status ?? 1);
}
if (process.argv[2] === "app") {
  const result = spawnSync(toolPython, [path.join(scriptDir, "app_sdk.py"), ...process.argv.slice(3)], { stdio: "inherit", env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" } });
  if (result.error) console.error(result.error.message);
  process.exit(result.status ?? 1);
}
const launcher = path.join(scriptDir, "launch_neyvia.py");
const start = (python) => spawnSync(python, [launcher, ...process.argv.slice(2)], { stdio: "inherit" });
let result = start(process.env.NEYVIA_PYTHON || systemPython);
if (result.error && existsSync(ownPython)) result = start(ownPython);
if (result.error) console.error(`Python was not found (${result.error.message}). Install uv (https://docs.astral.sh/uv/), then run: npm run neyvia`);
process.exit(result.status ?? 1);
