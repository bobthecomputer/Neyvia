// Speech is not set up on the PC: what to say, and the one press that leads to where it can be.
import { callNx } from "./nxApi.js";
import { os } from "./nxOsStore.js";

/** The service's reason when it helps the person; an older service only named the missing program. */
export function notSetUpWords(status) {
  const why = String(status?.error || "").trim();
  return !why || /or its Python isn't installed/.test(why) ? "Speech isn't set up on your PC yet." : why;
}

/** Can this computer fetch Neyvia's own speech engine? The service knows which systems have a download. */
export async function speechDownload() {
  try {
    const answer = await callNx("components_status_command", { component: "dictation" }, { signal: AbortSignal.timeout(4000) });
    return Boolean(answer?.components?.find(row => row.id === "dictation")?.actions?.includes("install"));
  } catch { return false; }
}

/** Start the download itself: the button that says "get" needs no second press. The downloads screen shows it arriving. */
export function getSpeech() {
  return callNx("components_install_command", { component: "dictation" }).catch(() => {}); // a failure shows on the download's own row
}

/** Straight to the download where there is one; everywhere else to the choices in Settings, Speech. */
export async function setUpSpeech() {
  if (await speechDownload()) os.openOnboarding("downloads");
  else os.showPane("settings", "voice");
}
