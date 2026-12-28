import { DisclosureSummary } from "./NxDisclosure.jsx";
import { NxChecklist } from "./NxChecklist.jsx";
import { NxMissionTimeline } from "./NxMissionTimeline.jsx";
import { useCalmPreferences } from "./nxCalmPreferences.js";
import { useNx } from "./nxStore.js";
import { planOf } from "./nxPlanModel.js";
export function NxGoalInfo({ sessionId, working, onOpenChat, location = "chat", beside = false }) {
  const prefs = useCalmPreferences();
  const thread = useNx(s => s.threads[sessionId]);
  if (location === "panel" && prefs.goalLayout !== "follow" || location === "chat" && prefs.goalLayout === "follow" && beside) return null;
  const body = <><NxChecklist sessionId={sessionId} working={working} /><NxMissionTimeline chat={sessionId || ""} variant="card" onOpenChat={onOpenChat} quiet={Boolean(planOf(thread))} /></>;
  if (prefs.goalLayout === "line") return planOf(thread) ? <details className="nx-goal-info is-line"><DisclosureSummary>Goal and checklist</DisclosureSummary>{body}</details> : null;
  return <div className="nx-goal-info">{body}</div>;
}
