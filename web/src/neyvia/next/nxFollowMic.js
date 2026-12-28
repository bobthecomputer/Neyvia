// The Mac's microphone can change while someone is dictating: the iPad's microphone is switched on a few seconds after
// the mic button here is pressed, and the recording stayed on the Mac's own camera microphone (24 Dec: a whole dictation
// recorded the room). The service says which microphone macOS uses now; a recording on another one moves over.
export const CHECK_MS = 1000;

export const micLabel = stream => stream?.getAudioTracks?.()[0]?.label || "";

/** Is `label` (as the window names it) the microphone macOS calls `name`? Unknown names never count as a change. */
export function onOtherMic(label, name) {
  return Boolean(label && name) && label !== name && !label.startsWith(name) && !name.startsWith(label);
}

/**
 * Keep one open mic {stream, source, context} on the microphone in use. open() resolves to a new stream, nodes() lists
 * what the source feeds. The old microphone keeps recording until the new one is really open. Returns stop().
 */
export function followMic({ mic, nodes, open, current, every = CHECK_MS }) {
  let stopped = false, timer = 0, refused = "";
  const step = async () => {
    let name = "";
    try { name = await current(); } catch { /* the service is busy: ask again */ }
    const was = micLabel(mic.stream);
    if (stopped || name === refused || !onOtherMic(was, name)) return;
    let stream;
    try { stream = await open(); } catch { refused = name; return; }
    const now = micLabel(stream);
    if (stopped || onOtherMic(now, name)) {
      if (!stopped) refused = name;  // the window doesn't offer that one: stay, and don't try every second
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    const source = mic.context.createMediaStreamSource(stream);
    const old = { stream: mic.stream, source: mic.source };
    for (const node of nodes()) source.connect(node);
    mic.stream = stream; mic.source = source; refused = "";
    try { old.source.disconnect(); } catch { /* already */ }
    old.stream.getTracks().forEach(track => track.stop());
  };
  const loop = () => { timer = setTimeout(() => void step().finally(() => { if (!stopped) loop(); }), every); };
  loop();
  return () => { stopped = true; clearTimeout(timer); };
}
