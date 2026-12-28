import assert from "node:assert/strict";
import test from "node:test";

import { buildTimeline, formatSpan, playbackMs, recordedAt, timelineMarks, visibleCount } from "./nxReplayModel.js";

const T0 = Date.parse("2026-10-01T10:00:00Z");
const at = seconds => new Date(T0 + seconds * 1000).toISOString();
const items = [
  { id: "u1", seq: 1, kind: "user", at: at(0), data: { text: "go" } },
  { id: "t1", seq: 2, kind: "tool", at: at(2), data: { status: "ok" } },
  { id: "a1", seq: 4, kind: "assistant", at: at(3600), data: { text: "done" } }, // an hour later
  { id: "t2", seq: 3, kind: "tool", at: at(5), data: { status: "error" } },
  { id: "x", seq: 5, kind: "assistant", data: { text: "no stamp" } },
  { id: "o", seq: 6, kind: "user", optimistic: true, at: at(3700) },
];

test("the timeline keeps order, squeezes long silences and never jumps on a missing stamp", () => {
  const timeline = buildTimeline(items, { idleCap: 4000 });
  assert.deepEqual(timeline.entries.map(entry => entry.item.id), ["u1", "t1", "t2", "a1", "x"], "by seq, optimistic items left out");
  assert.equal(timeline.duration, 3600 * 1000, "recorded span is the real hour");
  assert.equal(timeline.replayDuration, 2000 + 3000 + 4000, "the hour of silence plays as a 4 s pause");
  assert.equal(timeline.entries[4].rt, timeline.entries[3].rt, "an item without a timestamp appears with its neighbour");
});

test("visible items and the recorded clock follow the playhead", () => {
  const timeline = buildTimeline(items, { idleCap: 4000 });
  assert.equal(visibleCount(timeline, -1), 0);
  assert.equal(visibleCount(timeline, 0), 1);
  assert.equal(visibleCount(timeline, 5000), 3);
  assert.equal(visibleCount(timeline, 9000), 5);
  assert.equal(recordedAt(timeline, 5000), T0 + 5000);
  assert.equal(playbackMs(timeline, 60), 150);
});

test("scrubber marks carry their kind and errors stand out", () => {
  const marks = timelineMarks(buildTimeline(items));
  assert.deepEqual(marks.map(mark => mark.tone), ["user", "tool", "error", "reply", "reply"]);
  assert.ok(marks.every(mark => mark.at >= 0 && mark.at <= 1));
});

test("spans read like a person would say them", () => {
  assert.equal(formatSpan(12_000), "12s");
  assert.equal(formatSpan(185_000), "3m 05s");
  assert.equal(formatSpan(8_040_000), "2h 14m");
  assert.equal(buildTimeline([]).replayDuration, 0);
});
