// Keep one image request in flight. New frames replace the waiting frame, never
// cancel the current decode: a faster stream must not starve the first image.
export function frameLoader(load, publish, failed) {
  let pending = null, busy = false, closed = false;
  const drain = () => {
    if (busy || closed || !pending) return;
    const next = pending;
    pending = null;
    busy = true;
    Promise.resolve().then(() => load(next)).then(
      () => { if (!closed) publish(next); },
      error => { if (!closed) failed(error); },
    ).finally(() => { busy = false; drain(); });
  };
  return { push(frame) { pending = frame; drain(); }, close() { closed = true; pending = null; } };
}
