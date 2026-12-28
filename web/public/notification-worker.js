// Shared by the PC app's worker and the private phone entry's worker (importScripts). No PC content or API caching.
self.addEventListener("push", event => {
  let payload = {};
  try { payload = event.data?.json() || {}; } catch { payload = { body: event.data?.text() || "Work update" }; }
  event.waitUntil(self.registration.showNotification(payload.title || "Neyvia", {
    body: payload.body || "Work status changed.",
    icon: "/icons/neyvia-192.png",
    // A badge is drawn from its alpha channel alone; the colour tile would show as a plain white square.
    badge: "/icons/neyvia-badge-96.png",
    tag: [pcScope(), payload.tag || "neyvia-work-update"].filter(Boolean).join(":"),
    data: { url: payload.url || "/control", reply: payload.data?.reply },
    actions: payload.actions || [],
  }));
});

// A PC-scoped private-entry subscription sends its writes through that PC, never another one.
function pcScope() {
  const match = /^\/pc\/([a-zA-Z0-9_-]{1,64})\//.exec(new URL(self.registration.scope).pathname);
  return match ? match[1] : "";
}

function notificationTarget(value) {
  try {
    const url = new URL(value || "/control", self.location.origin);
    if (url.origin === self.location.origin && /^https?:$/.test(url.protocol)) return url.href;
  } catch { /* A malformed link opens Neyvia itself. */ }
  return new URL("/control", self.location.origin).href;
}

self.addEventListener("notificationclick", event => {
  event.notification.close();
  if (String(event.action).startsWith("question-choice-")) {
    event.waitUntil((async () => {
      const reply = event.notification.data?.reply;
      const match = /^question-choice-([0-2])$/.exec(event.action);
      const answer = match && reply?.choices?.[Number(match[1])];
      try {
        if (!reply?.sessionId || !reply.requestId || !reply.questionId || typeof answer !== "string" || !answer.trim()) throw new Error("This reply could not be read. Check the current question.");
        const pc = pcScope();
        const response = await fetch(pc ? `/pc/${pc}/api/backend` : "/api/backend", { method: "POST", credentials: "include",
          headers: { "Content-Type": "application/json", ...(pc ? { "X-Neyvia-Phone-PC": pc } : {}) }, body: JSON.stringify({
          command: "connected_session_answer_command", payload: { sessionId: reply.sessionId, runId: reply.runId || "", requestId: reply.requestId,
            response: { decision: "approve", answers: { [reply.questionId]: answer } } } }) });
        const value = await response.json();
        if (!response.ok || value.ok === false) throw new Error(value.error || "The answer was not saved. Check the current question.");
        for (const client of await self.clients.matchAll({ type: "window", includeUncontrolled: true })) client.postMessage({ type: "neyvia:question-answered", sessionId: reply.sessionId, requestId: reply.requestId });
      } catch (error) {
        await self.registration.showNotification("Answer wasn’t sent", { body: error.message, data: { url: event.notification.data?.url }, tag: "neyvia-reply-failed" });
      }
    })());
    return;
  }
  const targetUrl = notificationTarget(event.notification.data?.url);
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(async windows => {
    // A private-entry PC is an iframe; navigate the app, not a nested PC frame.
    const pc = pcScope();
    const eligible = windows.filter(client => {
      if (!("focus" in client) || client.frameType === "nested" || !client.url) return false;
      const current = new URL(client.url, self.location.origin);
      if (current.origin !== self.location.origin) return false;
      // The chooser can have another PC open without its ID in the address.
      // Leave that window, Web chat and any unsent drafts intact.
      if (pc) return current.pathname === "/phone" && current.searchParams.get("phonePC") === pc
        && !current.searchParams.has("nas");
      return current.pathname === "/control" || current.pathname === "/";
    });
    const existing = eligible.find(client => client.url === targetUrl) || eligible[0];
    if (existing) {
      // The page knows what is open in it and changes the chat itself, so nothing typed or attached is lost to a reload
      // (notificationNavigation.js). A window of the private entry can only be asked. One that does not answer is sent
      // there below.
      if (typeof existing.postMessage === "function" && typeof MessageChannel !== "undefined") {
        const channel = new MessageChannel();
        let timeout;
        const accepted = new Promise(resolve => {
          channel.port1.onmessage = message => resolve(message.data?.ok === true);
          timeout = setTimeout(() => resolve(false), 800);
        });
        existing.postMessage({ type: "neyvia:notification-open", url: targetUrl }, [channel.port2]);
        const received = await accepted;
        clearTimeout(timeout); channel.port1.close();
        if (received) return existing.focus().catch(() => undefined);
      }
      try {
        const navigated = await existing.navigate(targetUrl);
        if (navigated) return navigated.focus();
      } catch { /* The tab closed during the tap, or belongs to another worker; open the target below. */ }
    }
    return self.clients.openWindow(targetUrl);
  }));
});

self.addEventListener("pushsubscriptionchange", event => {
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(windows => {
    windows.forEach(client => client.postMessage({ type: "fluxio:pushsubscriptionchange" }));
  }));
});
