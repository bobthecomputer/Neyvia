import { useEffect, useState } from "react";

import { Section } from "./NxPage.jsx";
import { Button } from "./nxPrimitives.jsx";
import { Setting, SettingError, SettingMore, Switch } from "./NxSettingsKit.jsx";
import { callNx, isDesktopApp } from "./nxApi.js";
import { nativeNotifications } from "./nxNotificationDelivery.js";
import { NOTIFICATION_KINDS, changeNotificationSetting, loadNotificationSettings, saveNotificationDigest, saveNotificationTopic, syncAttention, useNotifications } from "./nxNotifications.js";
import { connectPush, getPushRegistration, pushEnvironment, subscriptionRecord } from "./nxPush.js";

// What reaches you, and where. Choices, results, failures and questions are announced; an ordinary end of a turn stays in
// the bell. In Neyvia, sound and desktop belong to this device; phone messages come from the PC even when this is closed.

const CHANNELS = [["in_app", "In Neyvia"], ["sound", "Play a sound"], ["desktop", "Desktop"], ["phone", "Phone"]];
const SHORT = { in_app: "in Neyvia", sound: "sound", desktop: "desktop", phone: "phone" };
const ABOUT = { run: "Chats", nightshift: "Work on its own", mission: "Goals with several steps", workflow: "Routines", job: "Background jobs" };
const KINDS = [...new Set([...Object.keys(ABOUT), ...Object.keys(NOTIFICATION_KINDS)])].filter(kind => NOTIFICATION_KINDS[kind]).map(kind => [kind, ABOUT[kind] || NOTIFICATION_KINDS[kind]]);

function summary(choices) {
  const on = CHANNELS.filter(([id]) => choices?.[id]).map(([id]) => SHORT[id]);
  const words = on.join(", ");
  return words ? words[0].toUpperCase() + words.slice(1) : "Off";
}

export function NotificationSettings() {
  const { settings } = useNotifications();
  const [busy, setBusy] = useState(""), [message, setMessage] = useState(""), [error, setError] = useState("");
  const [push, setPush] = useState(null), [subscription, setSubscription] = useState(null), [ntfy, setNtfy] = useState(null);
  const [topic, setTopic] = useState(settings.ntfyTopic || "");
  const [desktopAllowed, setDesktopAllowed] = useState(window.Notification?.permission === "granted");
  const canAsk = isDesktopApp() || Boolean(window.Notification); // Safari on a phone has nothing to allow outside the Home Screen
  useEffect(() => { setTopic(settings.ntfyTopic || ""); }, [settings.ntfyTopic]);
  const refresh = async () => {
    const value = await loadNotificationSettings();
    if (!value) setError("Notification preferences could not be loaded. Try again when the service is connected.");
    setDesktopAllowed(isDesktopApp() ? await (await nativeNotifications()).isPermissionGranted() : window.Notification?.permission === "granted");
    const [pushStatus] = await Promise.allSettled([callNx("get_web_push_status_command").then(value => { setPush(value); return value; }), callNx("get_ntfy_status_command").then(setNtfy)]);
    if ("serviceWorker" in navigator) {
      const registration = await getPushRegistration();
      const sub = await registration?.pushManager?.getSubscription() || null;
      // A retained phone subscription can outlive a restored PC state store: save it again, no new permission prompt.
      if (sub && pushStatus.value?.senderConfigured && window.Notification?.permission === "granted") {
        await callNx("record_web_push_subscription_command", subscriptionRecord(sub)).catch(() => {});
      }
      setSubscription(sub);
    }
  };
  useEffect(() => { void refresh().catch(failure => setError(failure.message)); }, []);
  const act = async (id, run) => { setBusy(id); setError(""); setMessage(""); try { await run(); } catch (failure) { setError(failure.message); } finally { setBusy(""); } };
  const subscribe = async () => {
    const sub = await connectPush(push, callNx);
    setSubscription(sub); setMessage("This device gets messages now.");
    void syncAttention({ summary: false });
  };
  const unsubscribe = async () => {
    await callNx("record_web_push_subscription_command", { ...subscriptionRecord(subscription), status: "unsubscribed" });
    await subscription.unsubscribe(); setSubscription(null); setMessage("This device no longer gets messages.");
  };
  const pushLine = isDesktopApp() ? "Open Neyvia on your phone, then connect it there."
    : pushEnvironment() || (push?.configured && !push.privateKeyConfigured ? "The PC's sending key is missing. Put the matching key back on the PC."
      : subscription ? "This device is connected." : push?.senderConfigured ? "Press Connect this device, then allow notifications."
        : push?.dependencyAvailable === false ? "Update Neyvia on the PC first." : "Set it up on the PC, then connect this device.");
  return (
    <>
      <Section id="nx-set-sec-notifications" title="Tell me about">
        {canAsk && !desktopAllowed ? <Setting title="Desktop notifications are off" line="This device has not allowed them yet. Everything still waits in the bell.">
          <Button variant="outline" onClick={() => void act("desktop-permission", async () => { await changeNotificationSetting("run", "desktop", true); await refresh(); })}>Allow them</Button>
        </Setting> : null}
        {KINDS.map(([kind, label]) => (
          <SettingMore key={kind} title={label} value={summary(settings.kinds[kind])} eager>
            <div className="nx-set-channels" role="group" aria-label={label}>
              {CHANNELS.map(([channel, name]) => (
                <label key={channel}><span>{name}</span>
                  <Switch label={`${label}: ${name}`} checked={settings.kinds[kind]?.[channel]} disabled={Boolean(busy)} onChange={on => void act(`${kind}.${channel}`, () => changeNotificationSetting(kind, channel, on))} />
                </label>
              ))}
            </div>
          </SettingMore>
        ))}
        <Setting title="A summary while agents work" line="At most every two hours, only when there is something new.">
          <Switch label="A summary while agents work" checked={settings.digest} disabled={Boolean(busy)} onChange={on => void act("digest", () => saveNotificationDigest(on))} />
        </Setting>
      </Section>
      <Section title="On your phone">
        <Setting title="Messages when Neyvia is closed" line={pushLine}>
          {!push?.configured && push?.dependencyAvailable ? <Button variant="outline" disabled={Boolean(busy)} onClick={() => void act("setup", async () => { await callNx("generate_web_push_vapid_config_command"); await refresh(); setMessage("The PC can send now. Connect your phone next."); })}>Set up on this PC</Button> : null}
          {subscription ? <Button disabled={Boolean(busy)} onClick={() => void act("test", async () => { const result = await callNx("send_web_push_notification_command", { title: "Neyvia is connected", body: "Your notifications can reach this device.", targetUrl: "/control?view=new", eventKind: "notification.test" }); if (!result.deliveredCount) throw new Error("The PC could not deliver the test notification."); setMessage("Test sent. Check this device's notifications."); })}>Send a test</Button> : null}
          {subscription || (push?.senderConfigured && !isDesktopApp()) ? <Button variant="outline" disabled={Boolean(busy)} onClick={() => void act("push", subscription ? unsubscribe : subscribe)}>{subscription ? "Disconnect this device" : "Connect this device"}</Button> : null}
        </Setting>
        {"ntfyTopic" in settings ? (
          <SettingMore title="Send them through the ntfy app" value={ntfy?.topic || settings.ntfyTopic || "Off"}>
            <form className="nx-set-add" onSubmit={event => { event.preventDefault(); void act("topic", async () => { await saveNotificationTopic(topic.trim()); setMessage("Saved. The PC sends to that topic now."); }); }}>
              <input id="nx-notification-topic" className="nx-input" aria-label="ntfy topic" value={topic} onChange={event => setTopic(event.target.value)} maxLength={200} placeholder="The topic name from the ntfy app" />
              <Button type="submit" variant="outline" disabled={Boolean(busy)}>Save the topic</Button>
            </form>
          </SettingMore>
        ) : ntfy?.topic || ntfy?.topicUrl ? <Setting title="Sent through the ntfy app" line={ntfy.topic || ntfy.topicUrl} /> : null}
      </Section>
      {message ? <p role="status" className="nx-set-said">{message}</p> : null}
      {error ? <div className="nx-set-buttons"><SettingError error={error} /><Button onClick={() => void act("refresh", refresh)}>Try again</Button></div> : null}
    </>
  );
}
