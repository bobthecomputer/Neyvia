import { invoke } from "@tauri-apps/api/core";
import { notificationActions, notificationReply } from "./nxNotificationReplyModel.js";
import { callNx, isDesktopApp, backendBase } from "./nxApi.js";

let audio = null, nativeReady = null, openEvent = null;
const visible = new Map();
const nativeActionTypes = new Map();
export async function armSound() {
  const Audio = window.AudioContext || window.webkitAudioContext;
  if (!Audio) return false;
  audio ||= new Audio();
  if (audio.state === "suspended") await audio.resume();
  return audio.state === "running";
}
export async function completionChime() {
  if (!await armSound()) throw new Error("Click in Neyvia once to enable its notification sound.");
  const now = audio.currentTime;
  for (const [frequency, delay] of [[660, 0], [880, 0.14]]) {
    const tone = audio.createOscillator(), gain = audio.createGain();
    tone.type = "sine"; tone.frequency.value = frequency;
    gain.gain.setValueAtTime(0.0001, now + delay);
    gain.gain.linearRampToValueAtTime(0.09, now + delay + 0.015);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + delay + 0.24);
    tone.connect(gain); gain.connect(audio.destination);
    tone.start(now + delay); tone.stop(now + delay + 0.25);
    tone.onended = () => { tone.disconnect(); gain.disconnect(); };
  }
}
function receipt(event, channel, status, errorMessage = "") {
  void callNx("record_delivery_receipt_command", { missionId: event.ref || event.id, missionTitle: event.title, channel, eventKind: `attention.${event.state}`, eventMessage: event.body, status, errorMessage, deliveryUrl: event.href, producer: "next-notifications" }).catch(() => {});
}
export async function nativeNotifications(onOpen) {
  if (onOpen) openEvent = onOpen;
  if (!nativeReady) nativeReady = import("@tauri-apps/plugin-notification").then(async module => {
    await module.onAction(async action => {
      const event = action.notification?.extra?.attention;
      if (!event) return;
      if (String(action.actionId).startsWith("question-choice-")) {
        const response = notificationReply(event.reply, action.actionId);
        try {
          if (!response) throw new Error("This reply could not be read. Check the current question.");
          await callNx("connected_session_answer_command", response);
          receipt(event, "desktop_notification_reply", "delivered");
          await closeAttentionNotice(event);
          const { syncAttention } = await import("./nxNotifications.js");
          void syncAttention();
          const { loadList } = await import("./nxStore.js");
          void loadList({ fresh: true });
        } catch (error) {
          receipt(event, "desktop_notification_reply", "error", error.message);
          await invoke("plugin:notification|notify", { options: { title: "Answer wasn’t sent", body: error.message, silent: true } });
        }
        return; // Reply buttons never foreground the app.
      }
      // Windows owns notification activation. Navigate without raising our window again.
      openEvent?.(event);
    });
    return module;
  }).catch(error => { nativeReady = null; throw error; });
  return nativeReady;
}
export async function closeAttentionNotice(event) {
  visible.get(String(event.id))?.close();
  visible.delete(String(event.id));
  const registration = await navigator.serviceWorker?.getRegistration();
  for (const notice of await registration?.getNotifications({ tag: `attention-${event.id}` }) || []) notice.close();
  // Windows' notification plugin cannot retract delivered notices. The in-app choice
  // still clears, and its link shows the saved answer rather than another approval.
}
async function desktopClaim(event, action = "claim") {
  const response = await fetch(`${backendBase()}/api/ui/attention/desktop`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: event.id, action }), signal: AbortSignal.timeout(8000) });
  const value = await response.json();
  if (!response.ok || value.ok === false) throw new Error(value.error || "Desktop delivery could not be reserved.");
  return Boolean(value.claimed);
}
export async function deliverAttentionNotice(event, prefs, onOpen) {
  if (event.state !== "needs_you" || event.resolvedAt || event.actionable === false || !prefs?.desktop) return;
  const channel = isDesktopApp() ? "desktop_notification" : "browser_notification";
  let claimed = false;
  try {
    const native = isDesktopApp() ? await nativeNotifications(onOpen) : null;
    const permitted = native ? await native.isPermissionGranted() : window.Notification?.permission === "granted";
    if (!permitted) { receipt(event, channel, "skipped", "Enable desktop notifications in Settings."); return; }
    claimed = await desktopClaim(event);
    if (!claimed) return;
    if (native) {
      const actions = notificationActions(event.reply);
      const actionTypeId = actions.length ? `neyvia-question-${event.id}` : null;
      if (actionTypeId) {
        nativeActionTypes.set(actionTypeId, { id: actionTypeId, actions: actions.map(action => ({ id: action.action, title: action.title, foreground: false })) });
        if (nativeActionTypes.size > 50) nativeActionTypes.delete(nativeActionTypes.keys().next().value);
        await native.registerActionTypes([...nativeActionTypes.values()]);
      }
      await invoke("plugin:notification|notify", { options: { id: Number(event.id), title: event.title, body: event.body,
        ...(actionTypeId ? { actionTypeId } : {}), extra: { attention: event }, silent: true } });
    } else {
      const registration = await navigator.serviceWorker?.getRegistration();
      if (registration) {
        await registration.showNotification(event.title, { body: event.body, tag: `attention-${event.id}`, data: { url: event.href, reply: event.reply }, actions: notificationActions(event.reply), silent: true });
      } else {
        const notice = new Notification(event.title, { body: event.body, tag: `attention-${event.id}`, silent: true });
        notice.onclick = () => { window.focus(); onOpen(event); notice.close(); };
        visible.set(String(event.id), notice);
        await new Promise((resolve, reject) => {
          const timer = setTimeout(() => reject(new Error("The browser did not confirm this notification.")), 5000);
          notice.onshow = () => { clearTimeout(timer); resolve(); };
          notice.onerror = () => { clearTimeout(timer); reject(new Error("The browser could not show this notification.")); };
        });
      }
    }
    if (prefs.sound && (!isDesktopApp() || document.hasFocus())) void completionChime().catch(error => receipt(event, "sound", "error", error.message));
    receipt(event, channel, "delivered");
  } catch (error) {
    if (claimed) await desktopClaim(event, "release").catch(() => {});
    receipt(event, channel, "error", error.message);
  }
}
/** A result, failure or owner question while you are away (PR #210): one desktop notice per batch.
 * Each member is claimed once across browser tabs and the desktop app; the notice names only what this window claimed. */
export async function deliverUpdateNotice(notice, prefs, onOpen) {
  if (!prefs?.desktop && !prefs?.sound) return;
  const channel = isDesktopApp() ? "desktop_notification" : "browser_notification";
  const members = [];
  for (const event of notice.members || [notice]) {
    try { if (await desktopClaim(event)) members.push(event); } catch (error) { receipt(event, channel, "error", error.message); }
  }
  if (!members.length) return;
  const latest = members.at(-1);
  const shown = members.length === notice.members?.length ? notice : { ...latest, title: members.length === 1 ? latest.title : `Neyvia: ${members.length} updates ready`, body: members.length === 1 ? latest.body : members.map(event => event.title).join("; ").slice(0, 140) };
  if (prefs.sound && (!isDesktopApp() || document.hasFocus())) void completionChime().then(() => receipt(latest, "sound", "delivered")).catch(error => receipt(latest, "sound", "error", error.message));
  if (!prefs.desktop) return;
  try {
    const native = isDesktopApp() ? await nativeNotifications(onOpen) : null;
    const permitted = native ? await native.isPermissionGranted() : window.Notification?.permission === "granted";
    if (!permitted) { receipt(latest, channel, "skipped", "Enable desktop notifications in Settings."); return; }
    if (native) {
      await invoke("plugin:notification|notify", { options: { id: Number(latest.id), title: shown.title, body: shown.body, extra: { attention: latest }, silent: true } });
    } else {
      const registration = await navigator.serviceWorker?.getRegistration();
      if (registration) await registration.showNotification(shown.title, { body: shown.body, tag: `attention-${latest.id}`, data: { url: latest.href }, silent: true });
      else {
        const browserNotice = new Notification(shown.title, { body: shown.body, tag: `attention-${latest.id}`, silent: true });
        browserNotice.onclick = () => { window.focus(); onOpen(latest); browserNotice.close(); };
      }
    }
    for (const event of members) receipt(event, channel, "delivered");
  } catch (error) {
    for (const event of members) await desktopClaim(event, "release").catch(() => {});
    receipt(latest, channel, "error", error.message);
  }
}
export function stopNotificationSound() { if (audio) { void audio.close(); audio = null; } }
