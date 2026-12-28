// A long recording, cut where nobody is speaking, so each part stays under what the speech service takes at once and no
// word is split. The parts come back in order and together are exactly the recording.
const FRAME_S = 0.1;   // loudness is measured over this much sound
const PAUSE_S = 0.4;   // the cut goes in the middle of the quietest stretch this long

/** Where to cut a 16-bit recording between `from` and `to` (in samples): the middle of its quietest stretch. */
export function quietestCut(pcm, from, to, rate = 16000) {
  const frame = Math.round(FRAME_S * rate), span = Math.round(PAUSE_S / FRAME_S);
  const loud = [];
  for (let at = from; at + frame <= to; at += frame) {
    let sum = 0;
    for (let i = at; i < at + frame; i++) sum += Math.abs(pcm[i]);
    loud.push(sum);
  }
  if (loud.length < span) return to;
  let best = 0, least = Infinity;
  for (let i = 0; i + span <= loud.length; i++) {
    let sum = 0;
    for (let j = i; j < i + span; j++) sum += loud[j];
    if (sum <= least) { least = sum; best = i; }  // the latest of equals: longer parts, fewer of them
  }
  return from + Math.round((best + span / 2) * frame);
}

/** The recording in parts of at most `max` samples, each cut at a pause in the last `look` samples before that. */
export function splitAtPauses(pcm, max, look, rate = 16000) {
  const parts = [];
  let at = 0;
  while (pcm.length - at > max) {
    const cut = quietestCut(pcm, at + max - look, at + max, rate);
    parts.push(pcm.subarray(at, cut));
    at = cut;
  }
  parts.push(pcm.subarray(at));
  return parts;
}

/**
 * Several final answers of one dictation as one: their segments in order, so a spoken command still works across a cut.
 * A single answer comes back unchanged.
 */
export function joinAnswers(answers) {
  if (answers.length < 2) return answers[0];
  const last = answers.at(-1);
  const segments = answers.flatMap(answer => answer.segments?.length ? answer.segments : answer.stable ? [{ type: "text", text: answer.stable }] : []);
  return {
    ...last, segments,
    stable: answers.map(answer => answer.stable).filter(Boolean).join(" "),
    ...(typeof last.text === "string" ? { text: answers.map(answer => answer.text || "").filter(Boolean).join(" ") } : {}),
    fixes: answers.flatMap(answer => answer.fixes || []),
    route_note: answers.map(answer => answer.route_note).find(Boolean) || "",
    redecode: false,  // the French check only holds the last stretch
    revision: null,
  };
}
