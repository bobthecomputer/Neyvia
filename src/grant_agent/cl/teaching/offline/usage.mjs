// A synopsis can be the only documentation a command emits. Inspect it as
// untrusted data. No guessed arguments, executable names or writable files.
import { sha } from "./browser.mjs";
const appId = /^[a-z][a-z0-9_-]{1,39}$/;

export function synopsis(name, reply, allowed) {
  if (!appId.test(name) || !(allowed instanceof Set)) throw Error("Expected an approved command");
  const { out, err, status } = reply;
  if (
    ![0, 1, 2].includes(status) ||
    typeof out !== "string" ||
    typeof err !== "string" ||
    Boolean(out.trim()) === Boolean(err.trim())
  )
    throw Error("Ambiguous help response");
  const text = out.trim() ? out : err;
  if (text.length > 4096 || /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/.test(text))
    throw Error("Unsafe help text");
  const line = text.trim();
  if (!line.startsWith("Usage: " + name + " ") || line.includes("\n"))
    throw Error("Expected a single usage line for this command");
  const keys = new Set();
  for (const [, key] of line.matchAll(/(?:^|\s)\[(--[a-zA-Z][a-zA-Z0-9_-]{1,48})\](?=\s|$)/g)) {
    if (allowed.has(key)) keys.add(key);
  }
  if (!keys.size || keys.size > 32) throw Error("No bounded set of reviewed flags");
  return { text, keys: [...keys] };
}

export async function inspectSynopsis({ name, identity, sample, allowed, invoke }) {
  if (
    !appId.test(name) ||
    !/^[a-f0-9]{64}$/.test(identity) ||
    typeof sample !== "string" ||
    !sample ||
    sample.length > 4096 ||
    typeof invoke !== "function" ||
    !(allowed instanceof Set)
  )
    throw Error("Expected a pinned stdin filter");
  const start = performance.now();
  const response = await invoke(["--help"], "");
  const { text, keys } = synopsis(name, response, allowed);
  const controls = keys.map((key) => ({ argv: [key], summary: "[" + key + "]" }));
  const probes = [];
  for (const argv of [[], ...controls.map((x) => x.argv)]) {
    const { status, out } = await invoke(argv, sample);
    if (typeof out !== "string" || out.length > 64000) throw Error("Unsupported output");
    if (!argv.length && (status !== 0 || !out)) throw Error("Missing baseline");
    probes.push({ argv, status, out, hash: sha(out) });
  }
  return {
    name,
    identity,
    sample,
    help: text,
    helpStatus: response.status,
    helpStream: response.out.trim() ? "stdout" : "stderr",
    controls,
    probes,
    anchor: [],
    ms: Math.round(performance.now() - start),
  };
}
