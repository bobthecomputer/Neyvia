// Which recorded picture belongs to a replay step (idea 58). Pure; NxReplayStep renders it.
// - exact: the screen recorder itself tied the picture to this action (keyframe.action === the recorder entry id, or
//   the entry's kf names the picture), in the run recorded for this chat.
// - approximate: a picture from the same recorded run taken after this step began and before the next step began.
//   It is labelled as approximate; exact evidence stays missing.
// - none: no picture inside this step's own span, a picture from before the step (it belongs to an earlier step), or a
//   picture whose recorded build/source identity differs from the step's. Each says why.

export const STEP_KINDS = ["diff", "approval", "question", "screen-action"];
export const isStep = item => STEP_KINDS.includes(item.kind) || item.kind === "tool" && !["read", "search"].includes(item.data?.category);

const identity = row => row?.build || row?.sourceIdentity || row?.source_identity || null;

export function stepPicture({ run, keyframes = [], step, nextAt = null, chatRun = true }) {
  if (!run || !chatRun) return { kind: "none", why: "No screen recording belongs to this chat." };
  const item = step.item || {};
  if (item.kind === "screen-action") {
    const entry = item.data || {};
    const frame = keyframes.find(row => row.action != null && row.action === entry.id) || (entry.kf ? keyframes.find(row => row.id === entry.kf) : null);
    if (frame) return { kind: "exact", frame, why: "Recorded for this action by the screen recorder." };
  }
  const start = step.at, end = nextAt ?? Infinity;
  const inSpan = [...keyframes].filter(row => row.t * 1000 >= start && row.t * 1000 < end).sort((a, b) => a.t - b.t);
  const wanted = identity(item.data);
  const usable = wanted ? inSpan.filter(row => !identity(row) || identity(row) === wanted) : inSpan;
  if (inSpan.length && !usable.length) return { kind: "none", why: "The pictures in this step were recorded from a different build, so none is shown as matching." };
  if (usable.length) {
    const frame = usable[0];
    const built = wanted && identity(frame) === wanted;
    return { kind: "approximate", frame, why: `Same recorded run, taken during this step${built ? " from the same build" : ""}; the recorder did not tie it to this action${built ? "" : " and no build identity was recorded with it"}, so exact evidence is missing.` };
  }
  const earlier = keyframes.some(row => row.t * 1000 < start);
  return { kind: "none", why: earlier ? "No picture was recorded during this step; earlier pictures belong to earlier steps." : "No picture was recorded during this step." };
}
