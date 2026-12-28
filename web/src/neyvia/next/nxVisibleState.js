// Small, content-free renderer feedback for every tool surface. Measure after
// commit; neither requested OS-store state nor delivered events prove visibility.
import { useEffect } from "react";
import { reportAppState } from "./nxBus.js";
import { frameVisibility } from "./nxFrameVisibility.js";
import { elementVisible } from "./nxPaneObserve.js";

export function onScreen(element) {
  const measured = frameVisibility(element);
  return measured.visibleFraction > 0 && measured.unobscuredSamples > 0;
}

const cleanPage = value => {
  try { const page = new URL(value, location.href); page.username = ""; page.password = ""; page.search = ""; page.hash = ""; return page.href; }
  catch { return ""; }
};
const question = text => /(?:^|[.!?\n]\s*)\s*(?:would you|could you|can you|will you|do you|did you|are you|have you|should (?:I|we)|shall (?:I|we)|may I|which\b|what\b|where\b|when\b|how (?:would|should|do|can)\b)[^?\n]{0,700}\?/i.test(text);

export function visibleState(root) {
  // A modal in Neyvia's portal may cover the shell; it does not hide the app.
  const visible = !document.hidden && elementVisible(root);
  const shown = selector => visible ? [...document.querySelectorAll(selector)].filter(onScreen) : [];
  const questions = shown('.nx-pending[data-kind="question"]').map(card => ({
    requestId: card.dataset.requestId || "", sessionId: card.dataset.sessionId || "",
    // Choice buttons, not the separate Send answer control.
    buttons: [...card.querySelectorAll(".nx-option")].filter(onScreen).length,
  }));
  const proseQuestions = [];
  for (const thread of root.querySelectorAll(".nx-thread-wrap[data-session-id]")) {
    const latest = [...thread.querySelectorAll(".nx-msg-user, .nx-msg-assistant")].at(-1);
    if (!latest?.matches(".nx-msg-assistant") || !onScreen(latest)) continue;
    const body = latest.querySelector(".neyvia-message-body");
    if (!body || latest.querySelector(".nx-options")) continue;
    const copy = body.cloneNode(true);
    copy.querySelectorAll("pre, code, blockquote").forEach(node => node.remove());
    const text = (copy.textContent || "").trim();
    if (question(text) || /[^\n]{2,700}\?[\s*_]*$/.test(text)) proseQuestions.push(thread.dataset.sessionId);
  }
  return {
    visible, focused: document.hasFocus(), desktop: Boolean(window.__TAURI_INTERNALS__),
    theme: root.getAttribute("data-nx-theme") || "",
    surfaces: [...new Set(shown("[data-pane-kind], [data-seen-surface]").map(pane => pane.dataset.paneKind || pane.dataset.seenSurface))].slice(0, 12),
    browserVisible: shown(".nx-br, .nx-pane-browser, [data-pane-kind=browser], [data-seen-page]").length > 0,
    pages: shown("[data-seen-page]").filter(page => ![...page.querySelectorAll("[data-seen-page]")].some(onScreen)).slice(0, 8).map(page => ({
      tabId: page.dataset.tabId || "", url: cleanPage(page.dataset.seenPage),
      interactive: page.dataset.interactive === "true" && !page.querySelector('[aria-busy="true"], .nx-br-center'),
    })),
    previewVisible: shown(".nx-pv, .nx-pp, [data-pane-kind=preview], [data-pane-kind=project-preview], [data-pane-kind=artifact]").length > 0,
    questions, notifications: shown(".nx-toast, [data-nx-away-line], .nx-notification-row").length,
    proseQuestions,
  };
}

export function useVisibleState(rootRef) {
  useEffect(() => {
    const runtimeId = `visible-${crypto.randomUUID()}`;
    let revision = 0, timer = 0, signature = "", lastSent = 0;
    const report = (force = false) => {
      clearTimeout(timer); timer = 0;
      if (!rootRef.current) return;
      const state = visibleState(rootRef.current), next = JSON.stringify(state);
      if (!force && next === signature && Date.now() - lastSent < 4000) return;
      signature = next; lastSent = Date.now();
      reportAppState("visibility", { ...state, runtimeId, revision: ++revision });
    };
    const schedule = () => { if (!timer) timer = setTimeout(report, 80); };
    const observer = new MutationObserver(schedule);
    if (rootRef.current) observer.observe(rootRef.current, { subtree: true, childList: true, characterData: true, attributes: true,
      attributeFilter: ["class", "style", "hidden", "aria-hidden", "disabled", "data-seen-page", "data-tab-id", "data-interactive", "data-page-ready", "data-seen-surface", "data-nx-theme"] });
    const fresh = () => report(true);
    document.addEventListener("visibilitychange", fresh);
    window.addEventListener("focus", fresh); window.addEventListener("blur", fresh);
      window.addEventListener("resize", schedule); document.addEventListener("scroll", schedule, { capture: true, passive: true });
    // Liveness only while visible. Each heartbeat re-measures the DOM.
    const beat = setInterval(() => { if (!document.hidden) report(true); }, 4000);
    report(true);
    return () => {
      clearTimeout(timer); clearInterval(beat); observer.disconnect();
      document.removeEventListener("visibilitychange", fresh);
      window.removeEventListener("focus", fresh); window.removeEventListener("blur", fresh);
      window.removeEventListener("resize", schedule); document.removeEventListener("scroll", schedule, true);
      reportAppState("visibility", { visible: false, focused: false, desktop: Boolean(window.__TAURI_INTERNALS__),
        browserVisible: false, previewVisible: false, pages: [], questions: [], notifications: 0, proseQuestions: [], runtimeId, revision: ++revision });
    };
  }, [rootRef]);
}
