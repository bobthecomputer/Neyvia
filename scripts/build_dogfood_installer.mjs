/** Build the Windows installer (Neyvia_<version>_x64-setup.exe) from this checkout, for testing on this PC.
 *
 * The signed release comes from .github/workflows/publish-desktop-release.yml. This local build differs in two
 * ways: updater signatures are off (the signing key is a CI secret), and the backend bundle is staged in dogfood
 * mode, which lists registered files this snapshot lacks or has edited instead of failing (see
 * prepare_backend_bundle.mjs). The result is safe to give to anyone; for an installer that stays on this PC and keeps
 * the owner's manual, vault setup and this checkout as its update source, add `-- --owner-pc`. Run: npm run installer
 */
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";
import { buildPathsRemapped } from "./stage_evolver_core.mjs";

const repo = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const venvPython = join(repo, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const config = join(mkdtempSync(join(tmpdir(), "neyvia-installer-")), "tauri.local.json");
const local = { bundle: { createUpdaterArtifacts: false } };
if (process.argv.includes("--owner-pc")) {
  const { beforeBuildCommand } = JSON.parse(readFileSync(join(repo, "src-tauri", "tauri.conf.json"), "utf8")).build;
  local.build = { beforeBuildCommand: `${beforeBuildCommand} --owner-pc` };
}
writeFileSync(config, JSON.stringify(local));

const env = { ...buildPathsRemapped(repo), NEYVIA_BUNDLE_DOGFOOD: "1" };
if (!env.NEYVIA_BUILD_PYTHON && existsSync(venvPython)) env.NEYVIA_BUILD_PYTHON = venvPython;
const bundles = process.platform === "win32" ? ["--bundles", "nsis"] : [];
const result = spawnSync(process.platform === "win32" ? "npx.cmd" : "npx", ["tauri", "build", ...bundles, "--config", config],
  { cwd: repo, env, stdio: "inherit", shell: process.platform === "win32" });
if (result.status === 0 && process.platform === "win32") {
  const version = JSON.parse(readFileSync(join(repo, "package.json"), "utf8")).version;
  console.log(`\nInstaller: ${join(repo, "src-tauri", "target", "release", "bundle", "nsis", `Neyvia_${version}_x64-setup.exe`)}`);
}
process.exit(result.status ?? 1);
