import { backendBase } from "./nxApi.js";

export async function projectScreenControl(folder, policy) {
  const saving = policy !== undefined;
  const endpoint = `${backendBase()}/api/ui/cua/project-policy`;
  const response = await fetch(saving ? endpoint : `${endpoint}?path=${encodeURIComponent(folder)}`, {
    credentials: "include", signal: AbortSignal.timeout(15000),
    ...(saving ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path: folder, policy }) } : {}),
  });
  const reply = await response.json();
  if (!response.ok || !reply.ok) throw new Error(reply.error || `Screen control couldn't be ${saving ? "saved" : "loaded"}.`);
  return reply.data;
}
