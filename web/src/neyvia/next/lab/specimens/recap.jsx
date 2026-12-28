// 3 Dec: the recap beside a chat and the context every question carries, drawn by the real components from real
// backend output (recap-fixture.json is what report_cards.build, question_context.question_card and
// connected_story_summary.validate_recap returned on disposable input; regenerate it the same way).
import "../../nxGenUi.css";
import "../../nxStory.css";
import { StoryCard } from "../../NxStory.jsx";
import { NxGenUi } from "../../NxGenUi.jsx";
import { PendingCard } from "../../NxThread.jsx";
import { local } from "../../nxPrimitives.jsx";
import { stageFixture } from "../../nxStore.js";
import fixture from "./recap-fixture.json";

export const title = "3 Dec: recap card and question context";

const moments = [1, 2, 3, 4, 5].map(n => ({ id: `m${n}`, kind: n === 1 ? "user" : "report", text: `Moment ${n}`, at: "2026-12-03T09:00:00Z" }));
const account = (state = "ready") => ({
  complete: true, revision: 7, needsYou: [], needsYouCount: 0,
  narrative: { state, complete: true, recap: fixture.storyRecap, sentences: fixture.storySentences },
});
const view = { story: { moments, count: 24, version: 7, account: account() } };
local.set("story.expanded.lab-open", true);
local.set("story.expanded.lab-closed", false);

const ASK = "tour:recap-ask";
stageFixture(ASK, {
  session: { id: ASK, title: "Agents clean up their own clutter", cwd: "C:/Users/you/Projects/Neyvia/.claude/worktrees/agent-cleanup" },
  thread: { items: [
    { id: "u1", seq: 1, kind: "user", data: { text: "Make the agents clean up after themselves." } },
    { id: "a1", seq: 2, kind: "assistant", data: { text: "The cleanup branch is built: agent_cleanup.py removes finished worktrees, temp folders and Codex leftovers, and skips anything a live process uses. Its 11 contracts pass on disposable folders. It has not run against your real C: drive yet." } },
  ] },
});
const askRequest = {
  requestId: "lab-q1", kind: "question", title: "Claude Code has a question",
  questions: [{ id: "merge", header: "Merge", question: "How should agent-cleanup be merged?", options: [
    { label: "Switched off (Recommended)", description: "Nothing is deleted until you turn it on in Settings; you can watch what it would remove first." },
    { label: "As is", description: "Cleanup starts after the next Apply and runs after every finished chat." },
  ] }],
};
const block = card => JSON.stringify(card);

export default function Recap() {
  return (
    <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: 28, maxWidth: 760 }}>
      <section aria-label="Story strip closed">
        <h3>Story strip above the chat, closed: the lead line and what waits on you</h3>
        <StoryCard view={view} sessionId="lab-closed" />
      </section>
      <section aria-label="Story strip open">
        <h3>Story strip, opened: one lead line, then Changed / Proof / Still open / Waiting on you; tap a row for details</h3>
        <StoryCard view={view} sessionId="lab-open" />
      </section>
      <section aria-label="Question from an outside app">
        <h3>A live question from Claude Code: why (what the agent said just before), the recommended answer preselected</h3>
        <PendingCard sessionId={ASK} request={askRequest} appName="Claude Code" />
      </section>
      <section aria-label="Choice card with context">
        <h3>A choice card built by report-cards (it refuses to build without the context)</h3>
        <NxGenUi source={block(fixture.pause)} />
      </section>
      <section aria-label="Pause card">
        <h3>A run's pause card (pause_step): the four answers with what each does, the judged one first</h3>
        <NxGenUi source={block(fixture.paused)} />
      </section>
      <section aria-label="waiting.check card">
        <h3>The card neyvia.waiting.check returns when you are asked</h3>
        <NxGenUi source={block(fixture.waiting.card)} />
      </section>
      <section aria-label="Recap card in a reply">
        <h3>A recap card an agent posts in a reply (report "recap")</h3>
        <NxGenUi source={block(fixture.recap)} />
      </section>
      <section aria-label="Card without context">
        <h3>A card that asks without context: the gap shows instead of a blind question</h3>
        <NxGenUi source={block(fixture.bare)} />
      </section>
    </div>
  );
}
