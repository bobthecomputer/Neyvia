import { phoneScopedUrl } from "../../phoneRouting.js";
import { needsServiceFetch, serviceOrigin } from "./nxServiceAuth.js";

// A frame, film, sound or link loads by its address alone. In the desktop window that request carries no sign-in, so the
// PC answered 401 and the place stayed empty. The window asks for an address that opens just that one page or file for a
// short time (GET /api/app-address, src/grant_agent/page_tickets.py). In a browser the plain address goes on working.

const TICKETED = new Set(["/api/artifact", "/api/connected-chat-media", "/api/gamedev/browser", "/api/project-files/download", "/api/project-files/archive",
  "/api/apps/pdf/file", "/api/ui/files/raw", "/api/ui/devices/raw", "/api/ui/desk/file", "/api/ui/image-file", "/api/ui/team/capture",
  "/api/ui/preview/file", "/api/ui/landing-clips/file"]);

async function ask(query) {
  const origin = serviceOrigin();
  let response;
  try { response = await globalThis.window.fetch(phoneScopedUrl(`${origin}/api/app-address?${query}`), { credentials: "include", cache: "no-store" }); }
  catch { throw new Error("The PC service can't be reached."); }
  const result = await response.json().catch(() => ({}));
  if (!response.ok || !result?.data?.path) throw Object.assign(new Error(result?.error || "Neyvia could not open this."), { code: result?.code || "", status: response.status });
  return phoneScopedUrl(`${origin}${result.data.path}`);
}

/** The address that shows this page or file here. `tab`: for a link or a download, which another program opens. */
export async function pageAddress(url, { tab = false } = {}) {
  if (!url || !needsServiceFetch(url)) return phoneScopedUrl(url);
  const page = new URL(url, globalThis.location?.href);
  if (!TICKETED.has(page.pathname)) return url; // it has a secret address of its own
  return `${await ask(`page=${encodeURIComponent(page.pathname + page.search)}${tab ? "&tab=1" : ""}`)}${page.hash}`;
}

/** The address of an app from the Store ({ application }) or of an App Factory preview ({ job }). Never kept: whoever has it can open the app. */
export const appAddress = ({ application, job }) => ask(job ? `job=${encodeURIComponent(job)}` : `application=${encodeURIComponent(application)}`);
