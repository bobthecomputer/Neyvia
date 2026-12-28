#!/usr/bin/env node
// The older name of neyvia-cli.mjs, kept so that a saved command still works. Only `verify` is its own.
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

if (process.argv[2] === "verify") {
  const scriptDir = path.dirname(fileURLToPath(import.meta.url));
  // The Python this checkout was installed with has the packages the checks need; the system's own often has none.
  const ownPython = path.join(scriptDir, "..", ".venv", ...(process.platform === "win32" ? ["Scripts", "python.exe"] : ["bin", "python"]));
  const python = process.env.NEYVIA_PYTHON || (existsSync(ownPython) ? ownPython : process.platform === "win32" ? "python" : "python3");
  const result = spawnSync(python, [path.join(scriptDir, "verify_proofs.py"), ...process.argv.slice(3)], { stdio: "inherit" });
  if (result.error) console.error(result.error.message);
  process.exit(result.status ?? 1);
}
await import("./neyvia-cli.mjs");
